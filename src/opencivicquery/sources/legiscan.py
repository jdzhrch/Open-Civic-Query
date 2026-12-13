"""LegiScan API: bills and votes of Congress, and the text of any legislature's bills.

LegiScan LLC compiles the records of Congress and of state legislatures and serves them at
api.legiscan.com. These tools read it only with the user's own API key: a free Public API
key is registered for personal, internal, non-commercial use, so the tools are offered only
where settings.tools names them, and the public deployment never offers them.

LegiScan takes the key only in the query string. It is added to each request at the last
moment and never enters a query, a URL, a row, a warning, or an error that leaves this
module. The HTTP client's own log line for a request carries the full URL, and the log
redaction filter that main() installs replaces the key there. The host is fixed; the caller
supplies only a state's two-letter code, search words, a bill number, and a year, each
checked before any request.

Every request spends one query of the key's monthly allowance, and LegiScan answers a request
made sooner than its refresh guidance from its own cache while still counting it. So each
process keeps every answer in memory for that long, in caches of bounded size, and finds a
bill number in its session's master list, read at most once an hour, rather than by search.

API documentation: https://api.legiscan.com/dl/LegiScan_API_User_Manual.pdf
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import io
import json
import re
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
from pydantic import SecretStr
from pypdf import PdfReader

from opencivicquery.models import Completeness, SourceQueryResult
from opencivicquery.sources.base import (
    Lookup,
    PreparedLookup,
    SourceError,
    SourceQueryError,
    SourceResponseTooLarge,
)
from opencivicquery.sources.http import FixedHostClient
from opencivicquery.sources.openstates import STATES
from opencivicquery.sources.sfgov import clean_text, html_to_text

LEGISCAN_HOST = "api.legiscan.com"
SOURCE_NAME = "LegiScan API"
_API = f"https://{LEGISCAN_HOST}/"
MANUAL_URL = "https://api.legiscan.com/dl/LegiScan_API_User_Manual.pdf"
API_PAGE_URL = "https://legiscan.com/legiscan"
LICENSE_URL = "https://creativecommons.org/licenses/by/4.0"
ATTRIBUTION = "LegiScan API data by LegiScan LLC, licensed under CC BY 4.0"
MONTHLY_QUERY_LIMIT = 10_000
# checked 2026-12-13: LegiScan's account page for a free Public API key states a limit of
# 10,000 queries a month. The API User Manual dated 2025-06-05 gives public service keys
# 30,000 a month; the account page governs.

# official: LegiScan API User Manual (2025-06-05), "API Operations": getSessionList is
# refreshed daily, getMasterList, getMasterListRaw, and getSearch every hour, getBill every
# three hours, and getSessionPeople weekly; getBillText and getRollCall are static. A request
# sooner than that is answered with unchanged cached data and still spends a query.
SESSION_LIST_SECONDS = 24 * 3600.0
MASTER_LIST_SECONDS = 3600.0
SEARCH_SECONDS = 3600.0
BILL_SECONDS = 3 * 3600.0
PEOPLE_SECONDS = 7 * 24 * 3600.0
# Our own bounds on what each process keeps. A master list of Congress holds thousands of
# bills, so few master lists are kept.
SESSION_LIST_ENTRIES = 64
MASTER_LIST_ENTRIES = 8
SEARCH_ENTRIES = 64
BILL_ENTRIES = 64
ROLL_CALL_ENTRIES = 256
PEOPLE_ENTRIES = 8
TEXT_ENTRIES = 16

SEARCH_PAGE_SIZE = 50
# official: the manual, "getSearch": results come 50 to a page.
MAX_MEMBER_VOTES = 800
# Our own bound on member-by-member votes in one answer, the same as for Open States. A House
# roll call holds up to 435 member votes and a Senate roll call 100, so 800 covers a House
# roll call and three Senate roll calls; each roll call read also spends a query.
FULL_HOUSE = 435
MAX_TEXT = 30_000
# Our own bound on bill text in one answer, counted as the answer writes it: a character
# outside ASCII counts six or twelve, since answers escape it. It matches the 30,000
# characters of message text one MuckRock answer holds, a cap set after a longer answer was
# too long for Claude to read in one piece. 30,000 ASCII characters are about 4,500 words.
MAX_DOCUMENT_BYTES = 16 * 1024 * 1024
# Our own bound on a text document to fetch, by the size getBill lists for it. LegiScan sends
# the document base64 encoded, a third larger, so the response cap allows for that.
MAX_RESPONSE_BYTES = MAX_DOCUMENT_BYTES * 4 // 3 + 1024 * 1024
MAX_TEXT_LENGTH = 200
MAX_BILL_LENGTH = 24
MAX_STATE_LENGTH = 30
EARLIEST_YEAR = 1990
LATEST_YEAR = 2100

CONGRESS = "US"
_CONGRESS_INPUT = {
    "HR": "HB",
    "HB": "HB",
    "S": "SB",
    "SB": "SB",
    "HRES": "HR",
    "SRES": "SR",
    "SR": "SR",
    "HJRES": "HJR",
    "HJR": "HJR",
    "SJRES": "SJR",
    "SJR": "SJR",
    "HCONRES": "HCR",
    "HCR": "HCR",
    "SCONRES": "SCR",
    "SCR": "SCR",
}
_CONGRESS_NAMES = {
    "HB": "H.R.",
    "SB": "S.",
    "HR": "H.Res.",
    "SR": "S.Res.",
    "HJR": "H.J.Res.",
    "SJR": "S.J.Res.",
    "HCR": "H.Con.Res.",
    "SCR": "S.Con.Res.",
}
# official: the manual's getBill example numbers a Maryland Senate bill SB181, with body S
# and bill_type B, and its Bill Types table writes a bill B, a resolution R, a joint
# resolution JR, and a concurrent resolution CR. By that scheme LegiScan numbers a House bill
# of Congress, H.R. 1, as HB1, and a House resolution, H.Res. 1, as HR1. A caller writes
# Congress's own numbers, so HR 1 means the bill H.R. 1; LegiScan's own forms are accepted
# too, except HR, which Congress uses for its bills.

# official: the manual's Static Values tables.
_STATUS = {
    0: "N/A",
    1: "Introduced",
    2: "Engrossed",
    3: "Enrolled",
    4: "Passed",
    5: "Vetoed",
    6: "Failed",
}
_SPONSOR_TYPES = {0: "Sponsor", 1: "Primary Sponsor", 2: "Co-Sponsor", 3: "Joint Sponsor"}
_VOTES = {1: "Yea", 2: "Nay", 3: "NV", 4: "Absent"}
_NOT_BILL_TEXT = frozenset({7, 8, 12, 13})
# Text types 7, 8, 12, and 13 are a fiscal note, an analysis, a veto message, and a veto
# response: documents about a bill, never a version of its text.
_HTML_MIME_ID = 1
_PDF_MIME_ID = 2
_CHAMBERS = {"H": "House", "S": "Senate", "J": "Joint"}

# The manual gives no key length. A key shorter than 16 characters could match ordinary
# text, such as a bill number, and the redaction would then garble answers.
_API_KEY = re.compile(r"[A-Za-z0-9]{16,128}")
_STATE_CODE = re.compile(r"[A-Za-z]{2}")
_NUMBER = re.compile(r"([A-Z]{1,10})0*([0-9]{1,6})([A-Z]{0,2})")
_SQUEEZE = re.compile(r"[\s.\-]")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_LIMIT = re.compile(
    r"\b(?:query|queries|monthly|month|api|key|usage)\b\W+(?:\w+\W+){0,2}?(?:limit|quota)\b"
    r"|\b(?:limit|quota)\b\W+(?:\w+\W+){0,2}?(?:reached|exceeded|exhausted|met|hit)\b"
    r"|\bquota\b",
    re.IGNORECASE,
)
_UNSAFE = frozenset({"Cc", "Cf", "Cs", "Co", "Cn"})
_JOINERS = "‌‍"
_LINK_BREAKERS = frozenset("()[]<>\"'`\\ ")

SEARCH_FIELDS = (
    "number",
    "legiscan_number",
    "title",
    "last_action_date",
    "last_action",
    "relevance",
    "legiscan_url",
    "legiscan_bill_id",
)
BILL_FIELDS = (
    "number",
    "legiscan_number",
    "session",
    "title",
    "description",
    "status",
    "status_date",
    "origin_chamber",
    "current_chamber",
    "sponsors",
    "history",
    "texts",
    "votes",
    "official_url",
    "legiscan_url",
    "legiscan_bill_id",
)
TEXT_FIELDS = (
    "state",
    "number",
    "legiscan_number",
    "session",
    "title",
    "text_type",
    "text_date",
    "text_mime",
    "text",
    "text_cut",
    "text_unread_reason",
    "official_url",
    "legiscan_url",
    "bill_official_url",
    "bill_legiscan_url",
    "legiscan_bill_id",
)

NO_KEY_MESSAGE = (
    "The LegiScan tools need your own LegiScan API key, and this server has none. Get a free "
    f"key on LegiScan's API page, {API_PAGE_URL}, then enter it in the Claude Desktop "
    "extension's settings as LegiScan API key, or set OPENCIVICQUERY_LEGISCAN_API_KEY."
)
SEARCH_WORDS_WARNING = (
    "LegiScan's full text search engine matched these words in each bill's record, and ranks "
    "the bills by relevance. A match does not show that a bill is about the topic, so read a "
    "bill with get_congress_bill or get_bill_text before you describe it."
)
SEARCH_ORDER_WARNING = "Rows come most relevant first, as LegiScan ranks them."
STATUS_WARNING = (
    "status is LegiScan's own label for how far the bill has gone: Introduced, Engrossed, "
    "Enrolled, Passed, Vetoed, or Failed. Read history for what happened and when."
)
VOTE_OPTION_WARNING = (
    "LegiScan records each member's vote as Yea, Nay, NV (not voting or abstaining), or "
    "Absent (absent or excused). A roll call's not_voting and absent counts are members who "
    "did not vote yes or no; report them as such."
)
TEXT_FORMAT_WARNING = (
    "This is the document's text without its formatting. Bills often print the words they "
    "strike from current law in strikethrough and the words they add in italics or "
    "underline, and plain text cannot tell them apart. Text taken from a PDF can also keep "
    "line numbers and page headers. Check the official document, official_url, before you "
    "quote what a bill adds or removes."
)
TEXT_RULE = (
    "Quote bill text only from the text field, and say which version it is, with its type "
    "and date. Do not describe what a bill does from its title alone."
)
NO_TEXT_RULE = (
    "BILL TEXT UNREAD. Say that this tool could not read the bill's text, give the reason "
    "from the warnings, and link official_url. Do not infer what the bill says from its title."
)


def _place(code: str) -> str:
    return "Congress" if code == CONGRESS else STATES[code].place


def _body(code: str) -> str:
    return "Congress" if code == CONGRESS else STATES[code].body


def _own(code: str) -> str:
    return "Congress" if code == CONGRESS else STATES[code].own


def _name(code: str) -> str:
    return "Congress" if code == CONGRESS else STATES[code].name


def _compiler_warning(code: str) -> str:
    return (
        f"{ATTRIBUTION} ({LICENSE_URL}). LegiScan compiles these records from {_body(code)}'s "
        f"own records, and {_own(code)} is the source of record. LegiScan can lag it, so "
        "confirm a bill's status, text, and any vote you report on the official page, "
        "official_url."
    )


def _legiscan_rule(code: str) -> str:
    return (
        f"Name LegiScan as the compiler and credit it in these words: {ATTRIBUTION}, with the "
        f"license link {LICENSE_URL}. Name {_body(code)} as the source of record, give the "
        "session with every bill number, and link each official_url. Where one is null, link "
        f"legiscan_url and say that LegiScan gave no link to {_own(code)}'s page."
    )


def _search_rule() -> str:
    return (
        f"Name LegiScan as the compiler and credit it in these words: {ATTRIBUTION}, with the "
        f"license link {LICENSE_URL}. Name Congress as the source of record, give the Congress "
        "with every bill number, and link each bill's legiscan_url. For Congress's own page, "
        "read the bill with get_congress_bill."
    )


def _spend_note(count: int) -> str:
    queries = "query" if count == 1 else "queries"
    return (
        f"This lookup spent {count} LegiScan {queries}; a free Public API key allows "
        f"{MONTHLY_QUERY_LIMIT:,} a month. A lookup that repeats one within LegiScan's refresh "
        "times reuses this server's copy of the answer and spends none."
    )


def _invalid(argument: str, message: str) -> SourceQueryError:
    return SourceQueryError(
        message, code="INVALID_QUERY_ARGUMENT", argument=argument, public_message=message
    )


def validate_state(value: Any) -> str:
    """The two-letter code in capitals, US for Congress, or raise."""
    text = value.strip() if isinstance(value, str) and len(value) <= MAX_STATE_LENGTH else ""
    code = text.upper() if _STATE_CODE.fullmatch(text) else ""
    if code != CONGRESS and code not in STATES:
        raise _invalid(
            "state",
            "Give state as US for Congress, or the two-letter postal code of a state: "
            + ", ".join(STATES)
            + ".",
        )
    return code


def _number_key(text: str) -> tuple[str, int, str] | None:
    """A bill number as letters, number, and suffix, ignoring spaces, dots, hyphens, case, and
    leading zeros, so that SB 544, sb0544, and S.B. 544 are one number."""
    match = _NUMBER.fullmatch(_SQUEEZE.sub("", text.upper()))
    if match is None:
        return None
    return match.group(1), int(match.group(2)), match.group(3)


def validate_bill(value: Any, code: str) -> tuple[str, tuple[str, int, str]]:
    """The bill number as given, tidied, and its key in LegiScan's numbering, or raise."""
    example = "H.R. 1 or S. 5" if code == CONGRESS else "AB 1 or SB 79 in California"
    if not isinstance(value, str) or len(value) > MAX_BILL_LENGTH:
        raise _invalid("bill", f"Give bill as a bill number, such as {example}.")
    text = " ".join(unicodedata.normalize("NFKC", value).split())
    key = _number_key(text) if text else None
    if key is None:
        raise _invalid("bill", f"Give bill as a bill number, such as {example}.")
    if code == CONGRESS:
        prefix = _CONGRESS_INPUT.get(key[0])
        if prefix is None:
            raise _invalid(
                "bill",
                "Give a bill of Congress as Congress numbers it: H.R., S., H.Res., S.Res., "
                "H.J.Res., S.J.Res., H.Con.Res., or S.Con.Res., then the number, such as "
                "H.R. 1.",
            )
        key = (prefix, key[1], key[2])
    return text, key


def validate_year(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise _invalid("year", "Give year as a whole year, such as 2025.")
    if not EARLIEST_YEAR <= value <= LATEST_YEAR:
        raise _invalid("year", f"Give year from {EARLIEST_YEAR} to {LATEST_YEAR}.")
    return value


def validate_words(value: Any) -> str:
    message = (
        f"Give text as at most {MAX_TEXT_LENGTH} characters of words to search for, such as "
        "broadband grants."
    )
    if not isinstance(value, str):
        raise _invalid("text", message)
    text = " ".join(unicodedata.normalize("NFKC", value[: MAX_TEXT_LENGTH * 4]).split())
    if (
        not text
        or len(text) > MAX_TEXT_LENGTH
        or any(unicodedata.category(c) in _UNSAFE for c in text)
    ):
        raise _invalid("text", message)
    return text


def congress_number(number: str) -> str | None:
    """Congress's own form of a LegiScan number of Congress, such as H.R. 1 for HB1."""
    key = _number_key(number)
    name = _CONGRESS_NAMES.get(key[0]) if key else None
    if key is None or name is None:
        return None
    return f"{name} {key[1]}{key[2]}"


def _shown(code: str, number: str) -> str:
    return (congress_number(number) or number) if code == CONGRESS else number


def _int(value: Any) -> int | None:
    """A whole number given as a number or as digits, or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        return int(value.strip())
    return None


def _text(value: Any) -> str | None:
    """Source text with control and format characters removed, or None."""
    if not isinstance(value, str):
        return None
    kept = "".join(c for c in value if unicodedata.category(c) not in _UNSAFE or c in _JOINERS)
    return " ".join(kept.split()) or None


def _day(value: Any) -> str | None:
    """An ISO date, or None for a missing one such as LegiScan's 0000-00-00."""
    if not isinstance(value, str) or not _DATE.fullmatch(value[:10]):
        return None
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return None


def _link(value: Any, host: str | None = None) -> str | None:
    """A plain web address, on the named host when one is given, or None."""
    if (
        not isinstance(value, str)
        or len(value) > 2000
        or any(c in _LINK_BREAKERS for c in value)
        or any(unicodedata.category(c) in _UNSAFE for c in value)
    ):
        return None
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return None
    name = parts.hostname or ""
    if (
        parts.scheme not in {"http", "https"}
        or not _DOMAIN.fullmatch(name)
        or (host is not None and name != host)
        or port is not None
        or parts.username is not None
    ):
        return None
    return value


def _chamber(value: Any) -> str | None:
    text = _text(value)
    return _CHAMBERS.get(text.upper(), text) if text else None


def _legiscan_link(value: Any) -> str | None:
    return _link(value, "legiscan.com")


def _schema_hash(kind: str, fields: tuple[str, ...]) -> str:
    return hashlib.sha256(
        json.dumps({"kind": kind, "fields": list(fields)}, separators=(",", ":")).encode()
    ).hexdigest()


def _call_text(op: str, params: list[tuple[str, str]]) -> str:
    """One request as a link without the key, for the answer's query."""
    return f"{_API}?{urlencode([('op', op), *params])}"


def _weight(character: str) -> int:
    """How many characters an answer spends to write this one."""
    if character.isascii():
        return 2 if character in '"\\\n\r\t' else 1
    return 12 if ord(character) > 0xFFFF else 6


def _fit(text: str, budget: int) -> tuple[str, bool]:
    """The start of a text that fits the budget as an answer writes it, and whether it was
    cut."""
    used = 0
    for index, character in enumerate(text):
        used += _weight(character)
        if used > budget:
            return text[:index].rstrip(), True
    return text, False


def _pdf_text(data: bytes) -> dict[str, Any]:
    """The text of a PDF up to MAX_TEXT, read page by page until the budget is spent."""
    parts: list[str] = []
    used = 0
    read = 0
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            return _unread("The PDF is encrypted, so its text cannot be read.")
        pages = len(reader.pages)
        for page in reader.pages:
            piece = clean_text(page.extract_text())
            read += 1
            if piece:
                used += sum(_weight(c) for c in piece) + (2 if parts else 0)
                parts.append(piece)
            if used > MAX_TEXT:
                break
    except Exception:
        # pypdf raises many kinds of error on a damaged or unusual file.
        return _unread("The PDF could not be read as text.")
    if not parts:
        return _unread(
            "The PDF holds no text that can be extracted; it may be a scan of printed pages."
        )
    text, cut = _fit("\n".join(parts), MAX_TEXT)
    return {"text": text, "cut": cut, "reason": None, "pages": pages, "pages_read": read}


def _html_text(data: bytes) -> dict[str, Any]:
    try:
        html = data.decode("utf-8")
    except UnicodeDecodeError:
        html = data.decode("cp1252", errors="replace")
    full = html_to_text(html)
    if not full:
        return _unread("The HTML document holds no text.")
    text, cut = _fit(full, MAX_TEXT)
    return {"text": text, "cut": cut, "reason": None, "pages": None, "pages_read": None}


def _unread(reason: str) -> dict[str, Any]:
    return {"text": None, "cut": False, "reason": reason, "pages": None, "pages_read": None}


def _kind(mime: Any, mime_id: Any) -> str | None:
    label = mime.strip().lower() if isinstance(mime, str) else ""
    number = _int(mime_id)
    if label == "text/html" or (not label and number == _HTML_MIME_ID):
        return "html"
    if label == "application/pdf" or (not label and number == _PDF_MIME_ID):
        return "pdf"
    return None


def _alert(payload: Any) -> str | None:
    """LegiScan's own reason for an ERROR, tidied and capped at 300 characters, or None."""
    if not isinstance(payload, dict):
        return None
    alert = payload.get("alert")
    message = alert.get("message") if isinstance(alert, dict) else alert
    text = _text(message)
    return text[:300] if text else None


def _limit_error(alert: str | None, status: int) -> SourceQueryError:
    if alert:
        said = f"LegiScan refused the request, and its answer points to a query limit: {alert}"
    else:
        said = (
            f"LegiScan refused the request as too many (HTTP {status}). Wait a minute and try "
            "once more."
        )
    return SourceQueryError(
        f"LegiScan query limit: {alert or f'HTTP {status}'}",
        code="SOURCE_RATE_LIMITED",
        http_status=status if status != 200 else None,
        public_message=(
            said + f" A free LegiScan Public API key allows {MONTHLY_QUERY_LIMIT:,} queries a "
            "month. If this key has used them, these tools work again when LegiScan resets "
            "the monthly allowance."
        ),
    )


def _sessions(payload: dict[str, Any], code: str) -> list[dict[str, Any]]:
    items = payload.get("sessions")
    if not isinstance(items, list):
        raise SourceError(f"The {SOURCE_NAME} returned a session list without sessions")
    sessions = []
    for item in items:
        if not isinstance(item, dict):
            continue
        session_id = _int(item.get("session_id"))
        start = _int(item.get("year_start"))
        end = _int(item.get("year_end"))
        if not session_id or not start or not end or end < start:
            continue
        sessions.append(
            {
                "session_id": session_id,
                "year_start": start,
                "year_end": end,
                "special": bool(_int(item.get("special"))),
                "prefile": bool(_int(item.get("prefile"))),
                "title": _session_title(item, start, end),
            }
        )
    if not sessions:
        raise SourceQueryError(
            f"LegiScan listed no sessions for {code}",
            code="NOT_FOUND",
            argument="state",
            public_message=f"LegiScan lists no sessions for {_place(code)}.",
        )
    return sessions


def _session_title(item: dict[str, Any], start: int, end: int) -> str:
    """The session's title, with its own name beside it when that says more, as in a
    Congress's number."""
    title = _text(item.get("session_title"))
    name = _text(item.get("session_name"))
    if title and name and name.lower() not in title.lower():
        return f"{title} ({name})"
    return title or name or f"{start}-{end}"


def _master_index(payload: dict[str, Any]) -> dict[tuple[str, int, str], tuple[int, str]]:
    """Each bill number of a master list, by its key, with the bill's id and number."""
    listing = payload.get("masterlist")
    if isinstance(listing, dict):
        items = listing.values()
    elif isinstance(listing, list):
        items = listing
    else:
        raise SourceError(f"The {SOURCE_NAME} returned a master list without bills")
    index: dict[tuple[str, int, str], tuple[int, str]] = {}
    for item in items:
        # A master list can carry the session's own record beside the bills; it has no
        # bill_id and is skipped.
        if not isinstance(item, dict):
            continue
        bill_id = _int(item.get("bill_id"))
        number = _text(item.get("number"))
        key = _number_key(number) if number else None
        if bill_id and number and key:
            index.setdefault(key, (bill_id, number))
    return index


def _people_index(payload: dict[str, Any], session_id: int) -> dict[int, dict[str, Any]]:
    record = payload.get("sessionpeople")
    people = record.get("people") if isinstance(record, dict) else None
    if not isinstance(people, list):
        raise SourceError(f"The {SOURCE_NAME} returned a session people list without people")
    session = record.get("session") if isinstance(record, dict) else None
    if isinstance(session, dict) and _int(session.get("session_id")) not in {None, session_id}:
        raise SourceError(f"The {SOURCE_NAME} returned the people of another session")
    index = {}
    for person in people:
        people_id = _int(person.get("people_id")) if isinstance(person, dict) else None
        if people_id:
            index[people_id] = {
                "name": _text(person.get("name")),
                "party": _text(person.get("party")),
                "district": _text(person.get("district")),
            }
    return index


def _sponsors(items: Any) -> list[dict[str, Any]]:
    sponsors = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        sponsors.append(
            {
                "name": _text(item.get("name")),
                "party": _text(item.get("party")),
                "role": _text(item.get("role")),
                "district": _text(item.get("district")),
                "sponsor_type": _SPONSOR_TYPES.get(_int(item.get("sponsor_type_id"))),
                "sponsor_order": _int(item.get("sponsor_order")),
                "committee_sponsor": bool(_int(item.get("committee_sponsor"))),
                "people_id": _int(item.get("people_id")),
            }
        )
    return sponsors


def _history(items: Any) -> list[dict[str, Any]]:
    return [
        {
            "date": _day(item.get("date")),
            "action": _text(item.get("action")),
            "chamber": _chamber(item.get("chamber")),
        }
        for item in (items if isinstance(items, list) else [])
        if isinstance(item, dict)
    ]


def _text_versions(items: Any) -> list[dict[str, Any]]:
    versions = []
    for item in items if isinstance(items, list) else []:
        doc_id = _int(item.get("doc_id")) if isinstance(item, dict) else None
        if not doc_id:
            continue
        versions.append(
            {
                "doc_id": doc_id,
                "date": _day(item.get("date")),
                "type": _text(item.get("type")),
                "type_id": _int(item.get("type_id")),
                "mime": _text(item.get("mime")),
                "mime_id": _int(item.get("mime_id")),
                "size": _int(item.get("text_size")),
                "official_url": _link(item.get("state_link")),
                "legiscan_url": _legiscan_link(item.get("url")),
            }
        )
    return versions


def _votes(items: Any) -> list[dict[str, Any]]:
    votes = []
    for item in items if isinstance(items, list) else []:
        roll_call_id = _int(item.get("roll_call_id")) if isinstance(item, dict) else None
        if not roll_call_id:
            continue
        passed = _int(item.get("passed"))
        votes.append(
            {
                "roll_call_id": roll_call_id,
                "date": _day(item.get("date")),
                "description": _text(item.get("desc")),
                "chamber": _chamber(item.get("chamber")),
                "yea": _int(item.get("yea")),
                "nay": _int(item.get("nay")),
                "not_voting": _int(item.get("nv")),
                "absent": _int(item.get("absent")),
                "total": _int(item.get("total")),
                "passed": None if passed is None else bool(passed),
                "official_url": _link(item.get("state_link")),
                "legiscan_url": _legiscan_link(item.get("url")),
                "members": None,
            }
        )
    votes.sort(key=lambda vote: (vote["date"] or "", vote["roll_call_id"]))
    return votes


def _member_plan(votes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The roll calls whose members this answer reads: the newest first, while their member
    votes fit MAX_MEMBER_VOTES, and always the newest one."""
    chosen: list[dict[str, Any]] = []
    used = 0
    for vote in reversed(votes):
        # A roll call without a total counts as a full House, so a bill whose roll calls
        # lack totals still stops at the cap.
        size = vote["total"] or FULL_HOUSE
        if chosen and used + size > MAX_MEMBER_VOTES:
            break
        chosen.append(vote)
        used += size
    return chosen


class _Cache:
    """A bounded in-memory cache whose entries expire after a fixed time, or never."""

    def __init__(self, entries: int, seconds: float | None) -> None:
        self._entries = entries
        self._seconds = seconds
        self._items: OrderedDict[Any, tuple[float, Any]] = OrderedDict()

    def get(self, key: Any, now: float) -> Any:
        item = self._items.get(key)
        if item is None:
            return None
        stored, value = item
        if self._seconds is not None and now - stored >= self._seconds:
            del self._items[key]
            return None
        self._items.move_to_end(key)
        return value

    def put(self, key: Any, value: Any, now: float) -> None:
        self._items[key] = (now, value)
        self._items.move_to_end(key)
        while len(self._items) > self._entries:
            self._items.popitem(last=False)


class _Spend:
    """The queries one lookup has sent to LegiScan."""

    def __init__(self) -> None:
        self.count = 0


class LegiScan:
    """Read Congress's bills and votes, and any legislature's bill text, through LegiScan."""

    host = LEGISCAN_HOST

    def __init__(
        self,
        *,
        api_key: str | None,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.monotonic,
        today: Callable[[], date] = lambda: datetime.now(UTC).date(),
    ) -> None:
        key = api_key.strip() if api_key else ""
        self._api_key = SecretStr(key) if key else None
        # A key of other characters is never sent: it could reach a log or an error in a
        # form the redaction does not recognize.
        self._key_usable = bool(_API_KEY.fullmatch(key))
        self._http = FixedHostClient(
            source_name=SOURCE_NAME, client=client, max_response_bytes=MAX_RESPONSE_BYTES
        )
        self._clock = clock
        self._today = today
        self._session_lists = _Cache(SESSION_LIST_ENTRIES, SESSION_LIST_SECONDS)
        self._masters = _Cache(MASTER_LIST_ENTRIES, MASTER_LIST_SECONDS)
        self._searches = _Cache(SEARCH_ENTRIES, SEARCH_SECONDS)
        self._bills = _Cache(BILL_ENTRIES, BILL_SECONDS)
        self._roll_calls = _Cache(ROLL_CALL_ENTRIES, None)
        self._people = _Cache(PEOPLE_ENTRIES, PEOPLE_SECONDS)
        self._texts = _Cache(TEXT_ENTRIES, None)
        # A lookup that needs what another lookup is reading waits for that read instead of
        # spending a second query. Reads of different records run side by side.
        self._reading: dict[tuple[int, Any], asyncio.Task[Any]] = {}
        # The manual says keys are case-insensitive, so LegiScan may echo one in any case.
        self._key_pattern = re.compile(re.escape(key), re.IGNORECASE) if key else None

    def _scrub(self, text: str) -> str:
        if self._key_pattern is None:
            return text
        return self._key_pattern.sub("[redacted]", text)

    def _secret(self) -> str:
        return self._api_key.get_secret_value() if self._api_key is not None else ""

    def _redact(self, value: Any) -> Any:
        """Remove the key from every string in a JSON value."""
        if isinstance(value, str):
            return self._scrub(value)
        if isinstance(value, list):
            return [self._redact(item) for item in value]
        if isinstance(value, dict):
            return {key: self._redact(item) for key, item in value.items()}
        return value

    def _require_key(self) -> None:
        if self._api_key is None:
            raise SourceQueryError(
                "No LegiScan API key configured",
                code="SOURCE_NOT_CONFIGURED",
                public_message=NO_KEY_MESSAGE,
            )
        if not self._key_usable:
            raise SourceQueryError(
                "The LegiScan API key is not 16 to 128 letters and digits",
                code="SOURCE_NOT_CONFIGURED",
                public_message=(
                    "The LegiScan API key in this server's settings is not a LegiScan key, "
                    "which is 16 or more letters and digits, so it was not sent. Copy the key "
                    f"again from LegiScan's API page, {API_PAGE_URL}."
                ),
            )

    async def _call(self, op: str, params: list[tuple[str, str]], spend: _Spend) -> dict[str, Any]:
        """Send one Pull API request and return its answer, or raise an error without the key."""
        failure: SourceError | None = None
        try:
            status, content = await self._http.send(
                "GET", _API, params=[("key", self._secret()), ("op", op), *params]
            )
        except SourceQueryError as exc:
            failure = SourceQueryError(
                self._scrub(str(exc)),
                code=exc.code,
                http_status=exc.http_status,
                public_message=self._scrub(exc.public_message),
            )
        except SourceError as exc:
            failure = type(exc)(self._scrub(str(exc)))
            if isinstance(exc, SourceResponseTooLarge):
                # LegiScan answered, so the query was spent.
                spend.count += 1
        if failure is not None:
            # Raised outside the handler, so no chained HTTP error, whose request holds the
            # URL with the key, travels with it.
            raise failure
        spend.count += 1
        try:
            payload = json.loads(content) if content else None
        except (ValueError, RecursionError):
            payload = None
        payload = self._redact(payload)
        alert = _alert(payload)
        # The manual documents no form for a refusal over the monthly limit, so a refusal that
        # speaks of a query or key limit, a quota, or a limit reached is reported as the limit.
        if status == 429 or (alert is not None and _LIMIT.search(alert)):
            raise _limit_error(alert, status)
        if status != 200:
            if status in {401, 403}:
                code, public = "SOURCE_ACCESS_DENIED", f"LegiScan refused the key (HTTP {status})."
            else:
                code, public = (
                    "SOURCE_UNAVAILABLE",
                    f"The LegiScan API could not complete the request (HTTP {status}).",
                )
            raise SourceQueryError(
                f"LegiScan HTTP {status}: {alert or ''}",
                code=code,
                http_status=status,
                public_message=public,
            )
        if not isinstance(payload, dict):
            raise SourceError(f"The {SOURCE_NAME} returned a body that is not a JSON object")
        if payload.get("status") == "ERROR":
            # official: the manual, "Status Response": a failure has status ERROR and may
            # carry an alert message.
            raise SourceQueryError(
                f"LegiScan {op} ERROR: {alert}",
                code="QUERY_REJECTED",
                public_message=(
                    f"LegiScan refused the request: {alert}"
                    if alert
                    else "LegiScan refused the request and gave no reason."
                ),
            )
        if payload.get("status") != "OK":
            raise SourceError(f"The {SOURCE_NAME} returned an answer without status OK")
        return payload

    async def _cached(self, cache: _Cache, key: Any, fetch: Callable[[], Awaitable[Any]]) -> Any:
        found = cache.get(key, self._clock())
        if found is not None:
            return found
        slot = (id(cache), key)
        task = self._reading.get(slot)
        if task is None:
            task = asyncio.create_task(self._fill(cache, key, slot, fetch))
            task.add_done_callback(_settle)
            self._reading[slot] = task
        # A lookup that runs out of time stops waiting, and the read goes on, so the query
        # it spent still fills the cache for the next lookup.
        return await asyncio.shield(task)

    async def _fill(
        self, cache: _Cache, key: Any, slot: tuple[int, Any], fetch: Callable[[], Awaitable[Any]]
    ) -> Any:
        try:
            found = await fetch()
            cache.put(key, found, self._clock())
            return found
        finally:
            self._reading.pop(slot, None)

    async def _session_list(self, code: str, spend: _Spend) -> list[dict[str, Any]]:
        async def fetch() -> list[dict[str, Any]]:
            payload = await self._call("getSessionList", [("state", code)], spend)
            return _sessions(payload, code)

        return await self._cached(self._session_lists, code, fetch)

    async def _master(
        self, session_id: int, spend: _Spend
    ) -> dict[tuple[str, int, str], tuple[int, str]]:
        # getMasterListRaw holds the same bill_id and number as getMasterList without titles
        # and descriptions, so the list of a whole Congress stays small enough to read.
        async def fetch() -> dict[tuple[str, int, str], tuple[int, str]]:
            payload = await self._call("getMasterListRaw", [("id", str(session_id))], spend)
            return _master_index(payload)

        return await self._cached(self._masters, session_id, fetch)

    async def _bill(self, bill_id: int, spend: _Spend) -> dict[str, Any]:
        async def fetch() -> dict[str, Any]:
            payload = await self._call("getBill", [("id", str(bill_id))], spend)
            bill = payload.get("bill")
            if not isinstance(bill, dict) or _int(bill.get("bill_id")) != bill_id:
                raise SourceError(f"The {SOURCE_NAME} returned a different bill")
            return bill

        return await self._cached(self._bills, bill_id, fetch)

    async def _roll_call(self, roll_call_id: int, spend: _Spend) -> list[dict[str, Any]]:
        async def fetch() -> list[dict[str, Any]]:
            payload = await self._call("getRollCall", [("id", str(roll_call_id))], spend)
            record = payload.get("roll_call")
            if not isinstance(record, dict) or _int(record.get("roll_call_id")) != roll_call_id:
                raise SourceError(f"The {SOURCE_NAME} returned a different roll call")
            votes = record.get("votes")
            if not isinstance(votes, list):
                raise SourceError(f"The {SOURCE_NAME} returned a roll call without votes")
            return [item for item in votes if isinstance(item, dict)]

        return await self._cached(self._roll_calls, roll_call_id, fetch)

    async def _session_people(self, session_id: int, spend: _Spend) -> dict[int, dict[str, Any]]:
        async def fetch() -> dict[int, dict[str, Any]]:
            payload = await self._call("getSessionPeople", [("id", str(session_id))], spend)
            return _people_index(payload, session_id)

        return await self._cached(self._people, session_id, fetch)

    async def _document(self, doc_id: int, spend: _Spend) -> dict[str, Any]:
        async def fetch() -> dict[str, Any]:
            payload = await self._call("getBillText", [("id", str(doc_id))], spend)
            record = payload.get("text")
            if not isinstance(record, dict) or _int(record.get("doc_id")) != doc_id:
                return _unread("LegiScan answered with another document.")
            encoded = record.get("doc")
            if not isinstance(encoded, str):
                return _unread("LegiScan answered without the document.")
            try:
                data = base64.b64decode("".join(encoded.split()), validate=True)
            except (binascii.Error, ValueError):
                return _unread("LegiScan sent the document damaged.")
            kind = _kind(record.get("mime"), record.get("mime_id"))
            if kind == "pdf":
                # pypdf is slow on long files, so it runs off the event loop.
                return await asyncio.to_thread(_pdf_text, data)
            if kind == "html":
                return await asyncio.to_thread(_html_text, data)
            mime = _text(record.get("mime")) or "of another type"
            return _unread(f"The document is {mime}, and this tool reads only HTML and PDF.")

        try:
            return await self._cached(self._texts, doc_id, fetch)
        except SourceResponseTooLarge:
            return _unread(
                f"LegiScan's copy of the document is larger than the "
                f"{MAX_DOCUMENT_BYTES // 1024 // 1024} MB this tool reads."
            )

    def _pick_session(
        self, sessions: list[dict[str, Any]], year: int | None, code: str
    ) -> tuple[dict[str, Any], str]:
        """The session a lookup reads, and the sentence that says why."""
        ordered = sorted(sessions, key=lambda s: (s["year_start"], s["session_id"]), reverse=True)
        if year is not None:
            covering = [s for s in ordered if s["year_start"] <= year <= s["year_end"]]
            if not covering:
                raise _invalid(
                    "year",
                    f"LegiScan lists no session of {_place(code)} that covers {year}. Its "
                    f"sessions run from {min(s['year_start'] for s in sessions)} to "
                    f"{max(s['year_end'] for s in sessions)}.",
                )
            regular = [s for s in covering if not s["special"]]
            chosen = (regular or covering)[0]
            why = f"the {'regular ' if regular else ''}session that covers {year}"
            others = [s["title"] for s in covering if s is not chosen]
            if others:
                why += (
                    f". LegiScan also lists {'; '.join(others)} for {year}, which this tool "
                    "does not read"
                )
            return chosen, why
        this_year = self._today().year
        begun = [
            s
            for s in ordered
            if s["year_start"] <= this_year and not s["prefile"] and not s["special"]
        ]
        if not begun:
            raise _invalid(
                "year",
                f"LegiScan lists no regular session of {_place(code)} as begun, so give year.",
            )
        return begun[0], "the newest regular session that has begun"

    async def _find_bill(
        self,
        code: str,
        key: tuple[str, int, str],
        shown: str,
        year: int | None,
        spend: _Spend,
    ) -> tuple[dict[str, Any], str, dict[str, Any]]:
        """The session, why it was chosen, and the bill's record, or a not-found error."""
        sessions = await self._session_list(code, spend)
        session, why = self._pick_session(sessions, year, code)
        index = await self._master(session["session_id"], spend)
        found = index.get(key)
        if found is None:
            letters = sorted({k[0] for k in index})
            named = [
                _CONGRESS_NAMES.get(letter, letter) if code == CONGRESS else letter
                for letter in letters[:12]
            ]
            listed = (
                f" Its bills in that session are numbered with {', '.join(named)}." if named else ""
            )
            raise SourceQueryError(
                f"No {code} bill {shown} in LegiScan session {session['session_id']}",
                code="NOT_FOUND",
                argument="bill",
                public_message=(
                    f"LegiScan lists no {_name(code)} bill {shown} in {session['title']}."
                    f"{listed} Give year to read another session."
                ),
            )
        bill_id = found[0]
        record = await self._bill(bill_id, spend)
        state = record.get("state")
        if (
            not isinstance(state, str)
            or state.upper() != code
            or _int(record.get("session_id")) != session["session_id"]
        ):
            raise SourceError(f"The {SOURCE_NAME} returned a bill of another session")
        return session, why, record

    def _session_note(self, session: dict[str, Any], why: str, code: str) -> str:
        return (
            f"This answer reads LegiScan's session {session['title']} of {_place(code)} "
            f"(session_id {session['session_id']}), {why}. Give year to read another "
            "session; the same number names a different bill in each session."
        )

    def search_congress_bills(self, *, text: str, year: int | None = None) -> PreparedLookup:
        """Validate one search of Congress's bills without touching the network."""
        self._require_key()
        words = validate_words(text)
        asked = validate_year(year)
        arguments = {"text": words, "year": asked}

        async def run(spend: _Spend) -> Lookup:
            sessions = await self._session_list(CONGRESS, spend)
            session, why = self._pick_session(sessions, asked, CONGRESS)
            params = [("id", str(session["session_id"])), ("query", words)]

            async def fetch() -> dict[str, Any]:
                return await self._call("getSearch", params, spend)

            payload = await self._cached(self._searches, (session["session_id"], words), fetch)
            rows, count = _search_rows(payload)
            warnings = []
            if count > len(rows):
                warnings.append(
                    f"PARTIAL: LegiScan counts {count} matching bills; this answer holds the "
                    f"{len(rows)} it ranks most relevant. Narrow the search to see others."
                )
            warnings.append(self._session_note(session, why, CONGRESS))
            warnings += [
                SEARCH_WORDS_WARNING,
                SEARCH_ORDER_WARNING,
                _compiler_warning(CONGRESS),
                _spend_note(spend.count),
            ]
            result = SourceQueryResult(
                dataset_id=f"legiscan/us/search/{session['session_id']}",
                dataset_name=(
                    f"Bills of Congress, {session['title']}, from LegiScan's search: {count} match"
                ),
                domain=LEGISCAN_HOST,
                source_url=MANUAL_URL,
                query=_call_text("getSearch", params),
                query_url=None,
                rows=rows,
                returned_row_count=len(rows),
                completeness=(
                    Completeness.TRUNCATED if count > len(rows) else Completeness.COMPLETE
                ),
                schema_sha256=_schema_hash("legiscan-search", SEARCH_FIELDS),
            )
            no_match = (
                "NO BILLS MATCHED. Say that LegiScan's search returned no bill of Congress "
                f"for these words in {session['title']}. Do not say that no such bill exists."
            )
            return Lookup(
                result=result,
                row_grain=(
                    "One bill or resolution of the U.S. Congress in one Congress. The same "
                    "number names a different measure in other Congresses."
                ),
                warnings=warnings,
                rules=([no_match] if count == 0 else []) + [_search_rule()],
                escalations=["NO_BILLS_MATCHED"] if count == 0 else [],
            )

        return PreparedLookup(host=LEGISCAN_HOST, arguments=arguments, run=_counted(run))

    def get_congress_bill(self, *, bill: str, year: int | None = None) -> PreparedLookup:
        """Validate one read of a bill of Congress without touching the network."""
        self._require_key()
        shown, key = validate_bill(bill, CONGRESS)
        asked = validate_year(year)
        arguments = {"bill": shown, "year": asked}

        async def run(spend: _Spend) -> Lookup:
            session, why, record = await self._find_bill(CONGRESS, key, shown, asked, spend)
            row = _bill_row(record, CONGRESS, session)
            planned = _member_plan(row["votes"])
            calls = [_call_text("getBill", [("id", str(row["legiscan_bill_id"]))])]
            unmatched = 0
            if planned:
                people = await self._session_people(session["session_id"], spend)
                calls.append(_call_text("getSessionPeople", [("id", str(session["session_id"]))]))
                for vote in planned:
                    items = await self._roll_call(vote["roll_call_id"], spend)
                    calls.append(_call_text("getRollCall", [("id", str(vote["roll_call_id"]))]))
                    members = []
                    for item in items:
                        people_id = _int(item.get("people_id"))
                        person = people.get(people_id) if people_id else None
                        unmatched += person is None
                        members.append(
                            {
                                "name": person["name"] if person else None,
                                "party": person["party"] if person else None,
                                "district": person["district"] if person else None,
                                "vote": _text(item.get("vote_text"))
                                or _VOTES.get(_int(item.get("vote_id"))),
                                "people_id": people_id,
                            }
                        )
                    vote["members"] = members
            skipped = len(row["votes"]) - len(planned)
            warnings = []
            if skipped:
                warnings.append(
                    f"PARTIAL: this bill has more member votes than one answer holds, so "
                    f"{skipped} of its {len(row['votes'])} roll calls, the earliest, come with "
                    "their tallies but without how each member voted (members is null). Each "
                    "one's official_url or legiscan_url lists them."
                )
            warnings.append(self._session_note(session, why, CONGRESS))
            if row["official_url"] is None:
                warnings.append(
                    "LegiScan gave no link to Congress's page for this bill; link its "
                    "legiscan_url, and say so."
                )
            if not row["votes"]:
                warnings.append("LegiScan holds no roll call for this bill.")
            if unmatched:
                warnings.append(
                    f"{unmatched} member vote{'s are' if unmatched != 1 else ' is'} not tied to "
                    "a member LegiScan lists for this Congress, so name, party, and district "
                    "are null; people_id is LegiScan's id for the member."
                )
            warnings += [
                STATUS_WARNING,
                VOTE_OPTION_WARNING,
                "For the text of a version, use get_bill_text with state US; texts lists each "
                "version with its official document link.",
                _compiler_warning(CONGRESS),
                _spend_note(spend.count),
            ]
            number = row["number"]
            result = SourceQueryResult(
                dataset_id=(f"legiscan/us/bills/{session['session_id']}/{row['legiscan_number']}"),
                dataset_name=f"Congress {number} ({session['title']}) from LegiScan",
                domain=LEGISCAN_HOST,
                source_url=row["official_url"] or row["legiscan_url"] or MANUAL_URL,
                query="; ".join(calls),
                query_url=None,
                rows=[row],
                returned_row_count=1,
                completeness=Completeness.TRUNCATED if skipped else Completeness.COMPLETE,
                schema_sha256=_schema_hash("legiscan-bill", BILL_FIELDS),
            )
            return Lookup(
                result=result,
                row_grain=(
                    "One bill or resolution of the U.S. Congress in one Congress, with its "
                    "sponsors, every recorded action, its text versions, and each roll call "
                    "with how each member voted."
                ),
                warnings=warnings,
                rules=[_legiscan_rule(CONGRESS)],
            )

        return PreparedLookup(host=LEGISCAN_HOST, arguments=arguments, run=_counted(run))

    def get_bill_text(self, *, state: str, bill: str, year: int | None = None) -> PreparedLookup:
        """Validate one read of a bill's newest text without touching the network."""
        self._require_key()
        code = validate_state(state)
        shown, key = validate_bill(bill, code)
        asked = validate_year(year)
        arguments = {"state": code, "bill": shown, "year": asked}

        async def run(spend: _Spend) -> Lookup:
            session, why, record = await self._find_bill(code, key, shown, asked, spend)
            core = _bill_row(record, code, session)
            versions = [
                version
                for version in _text_versions(record.get("texts"))
                if version["type_id"] not in _NOT_BILL_TEXT
            ]
            # Among copies of the newest date, an HTML copy comes first, then a PDF.
            newest = max(
                versions,
                key=lambda v: (
                    v["date"] or "",
                    {"html": 2, "pdf": 1}.get(_kind(v["mime"], v["mime_id"]) or "", 0),
                    v["doc_id"],
                ),
                default=None,
            )
            calls = [_call_text("getBill", [("id", str(core["legiscan_bill_id"]))])]
            document = None
            if newest is None:
                reason = "LegiScan lists no text for this bill."
            elif _kind(newest["mime"], newest["mime_id"]) is None:
                reason = (
                    f"The newest text is {newest['mime'] or 'a document of another type'}, and "
                    "this tool reads only HTML and PDF."
                )
            elif newest["size"] is not None and newest["size"] > MAX_DOCUMENT_BYTES:
                reason = (
                    f"The newest text is a document of {newest['size'] / 1024 / 1024:.0f} MB, "
                    f"more than the {MAX_DOCUMENT_BYTES // 1024 // 1024} MB this tool reads."
                )
            else:
                document = await self._document(newest["doc_id"], spend)
                calls.append(_call_text("getBillText", [("id", str(newest["doc_id"]))]))
                reason = document["reason"]
            row = {
                "state": code,
                "number": core["number"],
                "legiscan_number": core["legiscan_number"],
                "session": core["session"],
                "title": core["title"],
                "text_type": newest["type"] if newest else None,
                "text_date": newest["date"] if newest else None,
                "text_mime": newest["mime"] if newest else None,
                "text": document["text"] if document else None,
                "text_cut": bool(document and document["cut"]),
                "text_unread_reason": reason,
                "official_url": newest["official_url"] if newest else None,
                "legiscan_url": newest["legiscan_url"] if newest else None,
                "bill_official_url": core["official_url"],
                "bill_legiscan_url": core["legiscan_url"],
                "legiscan_bill_id": core["legiscan_bill_id"],
            }
            warnings = []
            unread = newest is not None and row["text"] is None
            if row["text_cut"] and document is not None:
                pages = (
                    f", from {document['pages_read']} of the PDF's {document['pages']} pages"
                    if document["pages"]
                    else ""
                )
                warnings.append(
                    "PARTIAL: the text is longer than one answer holds, and this answer holds "
                    f"its start, about {MAX_TEXT:,} characters{pages}. Open official_url for "
                    "the rest."
                )
            if unread:
                where = (
                    "Open official_url for the document."
                    if row["official_url"]
                    else "Open legiscan_url for the document."
                )
                warnings.append(f"This answer holds no bill text: {reason} {where}")
            if newest is None:
                warnings.append(
                    f"LegiScan lists no text for this bill yet. Check {_own(code)}'s page, "
                    "bill_official_url, for one."
                )
            else:
                warnings.append(
                    "This is the newest text version LegiScan lists for this bill: "
                    f"{newest['type'] or 'a version of unnamed type'}, dated "
                    f"{newest['date'] or 'with no date'}. A bill's latest text does not by itself "
                    "establish the law now in force."
                )
            if row["text"] is not None:
                warnings.append(TEXT_FORMAT_WARNING)
            if newest is not None and row["official_url"] is None:
                warnings.append(
                    f"LegiScan gave no link to {_own(code)}'s copy of this text; link its "
                    "legiscan_url, and say so."
                )
            warnings += [
                self._session_note(session, why, code),
                _compiler_warning(code),
                _spend_note(spend.count),
            ]
            result = SourceQueryResult(
                dataset_id=(
                    f"legiscan/{code.lower()}/texts/{session['session_id']}/"
                    f"{core['legiscan_number']}"
                ),
                dataset_name=(
                    f"{_name(code)} {core['number']} ({session['title']}) newest text from "
                    "LegiScan"
                    + (", unread" if unread else ", none listed" if newest is None else "")
                ),
                domain=LEGISCAN_HOST,
                source_url=(
                    row["official_url"]
                    or row["legiscan_url"]
                    or row["bill_official_url"]
                    or row["bill_legiscan_url"]
                    or MANUAL_URL
                ),
                query="; ".join(calls),
                query_url=None,
                rows=[row],
                returned_row_count=1,
                completeness=(
                    Completeness.TRUNCATED if unread or row["text_cut"] else Completeness.COMPLETE
                ),
                schema_sha256=_schema_hash("legiscan-text", TEXT_FIELDS),
            )
            return Lookup(
                result=result,
                row_grain=(
                    f"The newest text version of one bill or resolution of {_body(code)} in one "
                    "session, as plain text."
                ),
                warnings=warnings,
                rules=([NO_TEXT_RULE] if unread else [TEXT_RULE] if row["text"] else [])
                + [_legiscan_rule(code)],
                escalations=["BILL_TEXT_UNREAD"] if unread else [],
            )

        return PreparedLookup(host=LEGISCAN_HOST, arguments=arguments, run=_counted(run))

    async def close(self) -> None:
        for task in list(self._reading.values()):
            task.cancel()
        await self._http.close()


def _settle(task: asyncio.Task[Any]) -> None:
    """Take a read's error when no lookup waits for it any more, so asyncio logs nothing."""
    if not task.cancelled():
        task.exception()


def _counted(body: Callable[[_Spend], Awaitable[Lookup]]) -> Callable[[], Awaitable[Lookup]]:
    """Run a lookup, and when it fails after spending queries, say how many."""

    async def run() -> Lookup:
        spend = _Spend()
        failure: SourceQueryError | None = None
        try:
            return await body(spend)
        except SourceQueryError as exc:
            if not spend.count:
                raise
            failure = SourceQueryError(
                str(exc),
                code=exc.code,
                argument=exc.argument,
                http_status=exc.http_status,
                public_message=f"{exc.public_message} {_failed_spend(spend.count)}",
                retry_after_seconds=exc.retry_after_seconds,
            )
        except SourceError as exc:
            if not spend.count:
                raise
            failure = SourceQueryError(
                str(exc),
                code="SOURCE_ERROR",
                public_message=(
                    "OpenCivicQuery could not obtain a usable response from LegiScan. "
                    + _failed_spend(spend.count)
                ),
            )
        raise failure

    return run


def _failed_spend(count: int) -> str:
    return (
        f"This lookup spent {count} LegiScan quer{'y' if count == 1 else 'ies'} of the key's "
        "monthly allowance before it stopped."
    )


def _search_rows(payload: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    result = payload.get("searchresult")
    summary = result.get("summary") if isinstance(result, dict) else None
    count = _int(summary.get("count")) if isinstance(summary, dict) else None
    if not isinstance(result, dict) or count is None:
        raise SourceError(f"The {SOURCE_NAME} returned a search without its count")
    entries = sorted(
        ((int(key), item) for key, item in result.items() if key.isascii() and key.isdigit()),
        key=lambda pair: pair[0],
    )
    rows = []
    for _, item in entries:
        if not isinstance(item, dict):
            raise SourceError(f"The {SOURCE_NAME} returned a malformed search result")
        state = item.get("state")
        number = _text(item.get("bill_number"))
        bill_id = _int(item.get("bill_id"))
        if not isinstance(state, str) or state.upper() != CONGRESS or not number or not bill_id:
            raise SourceError(f"The {SOURCE_NAME} returned a search result outside Congress")
        rows.append(
            {
                "number": congress_number(number) or number,
                "legiscan_number": number,
                "title": _text(item.get("title")),
                "last_action_date": _day(item.get("last_action_date")),
                "last_action": _text(item.get("last_action")),
                "relevance": _int(item.get("relevance")),
                "legiscan_url": _legiscan_link(item.get("url")),
                "legiscan_bill_id": bill_id,
            }
        )
    if len(rows) > SEARCH_PAGE_SIZE or len(rows) > count or (count > 0 and not rows):
        raise SourceError(f"The {SOURCE_NAME} returned a search that does not add up")
    if len({row["legiscan_bill_id"] for row in rows}) < len(rows):
        raise SourceError(f"The {SOURCE_NAME} returned the same bill twice")
    return rows, count


def _bill_row(record: dict[str, Any], code: str, session: dict[str, Any]) -> dict[str, Any]:
    number = _text(record.get("bill_number"))
    bill_id = _int(record.get("bill_id"))
    if not number or not bill_id or _number_key(number) is None:
        raise SourceError(f"The {SOURCE_NAME} returned a bill without a usable number")
    row = {
        "number": _shown(code, number),
        "legiscan_number": number,
        "session": session["title"],
        "title": _text(record.get("title")),
        "description": _text(record.get("description")),
        "status": _STATUS.get(_int(record.get("status"))),
        "status_date": _day(record.get("status_date")),
        "origin_chamber": _chamber(record.get("body")),
        "current_chamber": _chamber(record.get("current_body")),
        "sponsors": _sponsors(record.get("sponsors")),
        "history": _history(record.get("history")),
        "texts": [
            {
                "date": version["date"],
                "type": version["type"],
                "mime": version["mime"],
                "official_url": version["official_url"],
                "legiscan_url": version["legiscan_url"],
            }
            for version in _text_versions(record.get("texts"))
        ],
        "votes": _votes(record.get("votes")),
        "official_url": _link(record.get("state_link")),
        "legiscan_url": _legiscan_link(record.get("url")),
        "legiscan_bill_id": bill_id,
    }
    return {field: row[field] for field in BILL_FIELDS}
