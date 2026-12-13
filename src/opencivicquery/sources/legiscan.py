"""LegiScan API: bills and votes of Congress, and the text of any legislature's bills.

LegiScan LLC compiles the records of Congress and of state legislatures and serves them at
api.legiscan.com. These tools read it with the API key of whoever runs the server: the
hosted server offers them with its operator's key, which every user of that server shares,
and a server someone runs for themselves, such as the Claude Desktop extension, offers them
with that person's own key. A server without a key does not offer them.

LegiScan takes the key only in the query string. It is added to each request at the last
moment and never enters a query, a URL, a row, a warning, or an error that leaves this
module. The HTTP client's own log line for a request carries the full URL, and the log
redaction filter that main() installs replaces the key there. The host is fixed; the caller
supplies only a state's two-letter code, search words, a bill number, a year, and a session,
each checked before any request.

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
import codecs
import hashlib
import io
import json
import re
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from datetime import date
from html import unescape
from typing import Any
from urllib.parse import unquote, urlencode, urlsplit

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
from opencivicquery.sources.openstates import LEGISLATURE_DOMAINS, STATES, record_page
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
MAX_SESSION_LENGTH = 120
LISTED_SESSIONS = 8
# Our own bound on the sessions an error lists when a session name matches none.
PLACEHOLDER_TEXT = 500
# Our own bound: an HTML copy whose whole text is shorter than this, says that the copy is not
# available, and sends the reader to a PDF is a note in place of the text. LegiScan's public
# page for one Texas bill's HTML text held only such a note (checked 2026-12-13). A text that
# merely names PDF, as a bill about publishing records can, is the bill's own text.
MIN_PAGE_LETTERS = 20
# Our own bound: a PDF page with fewer letters than this counts as a page without text. A page
# of bill text holds hundreds of letters, while a page number, a running header such as H.B.
# No. 1, or a stamp such as Page 2 of 5 holds fewer than 20; a scanned page can carry such a
# line as text while its own words stay in the image.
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
_FORMAT_ORDER = {"html": 0, "pdf": 1}
_CHAMBERS = {"H": "House", "S": "Senate", "J": "Joint"}
CONGRESS_DOMAINS = ("congress.gov", "govinfo.gov", "clerk.house.gov", "senate.gov")
# Congress's own sites for a bill, its text, and its roll calls: Congress.gov, GovInfo, the
# Clerk of the House, and the Senate. A host matches when it equals an entry or ends with a
# dot and the entry, as Open States' table of each legislature's hosts does for a state.

# The manual gives no key length. A key shorter than 16 characters could match ordinary
# text, such as a bill number, and the redaction would then garble answers.
_API_KEY = re.compile(r"[A-Za-z0-9]{16,128}")
_STATE_CODE = re.compile(r"[A-Za-z]{2}")
_NUMBER = re.compile(r"([A-Z]{1,10})0*([0-9]{1,6})([A-Z]{0,2})")
_LETTERED = re.compile(r"[A-Z]{3,6}")
# A bill designated by letters alone: Michigan letters its joint resolutions, and LegiScan
# writes House Joint Resolution A of 2025 as HJRA (legiscan.com/MI/bill/HJRA/2025, checked
# 2026-12-13). Michigan goes from A to Z, then AA, so six letters cover a prefix of up to
# four and the letters after it.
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
_HEX_RUN = re.compile(r"[0-9A-Fa-f]{32,}")
_BASE64_RUN = re.compile(r"[A-Za-z0-9+/_-]{20,}={0,2}")
_META_CHARSET = re.compile(
    rb"<meta[^>]{0,500}?charset\s*=\s*[\"']?\s*([A-Za-z0-9_.:-]{1,40})", re.IGNORECASE
)
_COMMENT = re.compile(rb"<!--(?:>|->|.*?(?:-->|\Z))", re.DOTALL)
# official: the HTML Standard, "prescan a byte stream", skips a comment up to the first > that
# two hyphens precede, and those can be the hyphens that open it, as in <!-->.
_NOT_AVAILABLE = re.compile(
    r"\bnot\s+(?:currently\s+|yet\s+)?(?:available|provided|supported|displayed|viewable)\b"
    r"|\bunavailable\b|\bcannot\s+be\s+(?:displayed|shown|viewed)\b|\bno\s+html\b",
    re.IGNORECASE,
)
_TO_PDF = re.compile(
    r"\b(?:see|view|use|open|read|consult|refer\s+to|download|click)\b[^.]{0,80}?\bpdf\b"
    r"|\bpdf\s+(?:version|copy|format|file|document|link|is\s+available|available)\b",
    re.IGNORECASE,
)
_PDF_ONLY = re.compile(
    r"\b(?:only|solely)\s+(?:available\s+)?(?:in|as)\s+(?:an?\s+)?pdf\b"
    r"|\bavailable\s+only\s+(?:in|as)\s+(?:an?\s+)?pdf\b"
    r"|\bpdf\s+(?:(?:format|form|version)\s+)?only\b",
    re.IGNORECASE,
)
_BILL_WORDING = re.compile(
    r"\b(?:section|sec\.)\s*[0-9]|\benact(?:ed|s)?\b|\bresolved\b|\bwhereas\b|\ban\s+act\b",
    re.IGNORECASE,
)
# A bill's own text carries a section number, an enacting clause such as Be it enacted or
# The people of the State of California do enact, a resolving clause, a whereas clause, or
# a title that begins An act; a note in place of the text carries none of them.
_WINDOWS_1252 = frozenset({"iso8859-1", "ascii"})
# official: the WHATWG Encoding Standard, "Encodings": the labels iso-8859-1, latin1, and
# us-ascii, among others, name windows-1252, so a page that declares one of them is read as
# Windows-1252. These are the names Python's codec registry gives those labels.
_BOMS = (
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)
# official: the WHATWG Encoding Standard, "decode": a byte order mark names UTF-8, UTF-16LE,
# or UTF-16BE and wins over any declared encoding. The HTML Standard, "prescan a byte
# stream", reads a meta charset in the first 1024 bytes, and a meta that names UTF-16 means
# UTF-8, since a page the prescan can read is not UTF-16.
WITHHELD_MESSAGE = "[LegiScan's message is withheld because it held the API key in an encoded form]"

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
    "description",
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
    "The LegiScan tools need a LegiScan API key, and this server has none. Get a free "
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
TITLE_WARNING = (
    "title is LegiScan's short title for the bill, and for a long bill it can be the name of "
    "only one section or title inside it. description holds the bill's own longer title. Give "
    "the two side by side, and read the text before you say what the bill does."
)
# checked 2026-12-13: LegiScan titled one long reconciliation bill of the 119th Congress with
# the short title of a single subtitle, while its description held the bill's official title.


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
        f"{MONTHLY_QUERY_LIMIT:,} a month. An earlier lookup that ran out of time may already "
        "have spent queries for this answer, and this count leaves them out. A lookup that "
        "repeats one within LegiScan's refresh times usually reuses this server's copy of the "
        "answer and spends none, and it spends again when this server has dropped that copy "
        "to make room for newer answers."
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


def usable_key(value: str | None) -> bool:
    """Whether a value has the form of a LegiScan API key, so that the tools may send it."""
    return bool(value) and _API_KEY.fullmatch(value.strip()) is not None


def _number_key(text: str) -> tuple[str, int, str] | None:
    """A bill number as letters, number, and suffix, ignoring spaces, dots, hyphens, case, and
    leading zeros, so that SB 544, sb0544, and S.B. 544 are one number. A number of letters
    alone, such as HJR A, keeps its letters together with -1 for the number."""
    squeezed = _SQUEEZE.sub("", text.upper())
    match = _NUMBER.fullmatch(squeezed)
    if match is not None:
        return match.group(1), int(match.group(2)), match.group(3)
    if _LETTERED.fullmatch(squeezed):
        return squeezed, -1, ""
    return None


def validate_bill(value: Any, code: str) -> tuple[str, tuple[str, int, str]]:
    """The bill number as given, tidied, and its key in LegiScan's numbering, or raise."""
    example = (
        "H.R. 1 or S. 5"
        if code == CONGRESS
        else "AB 1 or SB 79 in California, or HJR A in Michigan"
    )
    if not isinstance(value, str) or len(value) > MAX_BILL_LENGTH:
        raise _invalid("bill", f"Give bill as a bill number, such as {example}.")
    text = " ".join(unicodedata.normalize("NFKC", value).split())
    key = _number_key(text) if text else None
    if key is None:
        raise _invalid("bill", f"Give bill as a bill number, such as {example}.")
    if code == CONGRESS:
        prefix = _CONGRESS_INPUT.get(key[0])
        if prefix is None or key[1] < 0:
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


def validate_session(value: Any) -> str | None:
    """A session's name or session_id as given, tidied, or None, or raise."""
    if value is None:
        return None
    message = (
        "Give session as a session's name as LegiScan lists it, such as 2025 1st Special "
        "Session, or as its session_id, as an answer names it."
    )
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return str(value)
    if not isinstance(value, str) or len(value) > MAX_SESSION_LENGTH:
        raise _invalid("session", message)
    text = " ".join(unicodedata.normalize("NFKC", value).split())
    if not text or any(unicodedata.category(c) in _UNSAFE for c in text):
        raise _invalid("session", message)
    return text


def _fold(text: str | None) -> str:
    return " ".join(unicodedata.normalize("NFKC", text or "").casefold().split())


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


def _official_link(value: Any, code: str) -> str | None:
    """LegiScan's state_link when it opens the record's own page on Congress's sites or the
    legislature's own hosts, by the same rule as Open States' links, or None. LegiScan could
    link a page elsewhere, a listing of a whole session, or a data interface, and only the
    record's own page on the legislature's hosts is the official record."""
    domains = CONGRESS_DOMAINS if code == CONGRESS else LEGISLATURE_DOMAINS.get(code, ())
    return record_page(value, domains)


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
    """The text of a PDF up to MAX_TEXT, read page by page until the budget is spent, and the
    numbers of the pages read that hold no text. A page with fewer than MIN_PAGE_LETTERS
    letters, such as one whose only text is its page number, counts as a page without text,
    and its few characters stay out of the text."""
    parts: list[str] = []
    blank: list[int] = []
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
            if piece and sum(c.isalpha() for c in piece) >= MIN_PAGE_LETTERS:
                used += sum(_weight(c) for c in piece) + (2 if parts else 0)
                parts.append(piece)
            else:
                blank.append(read)
            if used > MAX_TEXT:
                break
    except Exception:
        # pypdf raises many kinds of error on a damaged or unusual file.
        return _unread("The PDF could not be read as text.")
    if not parts:
        return _unread(
            "The PDF holds no text that can be extracted beyond a page number or a few words "
            "on a page; it may be a scan of printed pages."
        )
    text, cut = _fit("\n".join(parts), MAX_TEXT)
    return {
        "text": text,
        "cut": cut,
        "reason": None,
        "pages": pages,
        "pages_read": read,
        "blank_pages": blank,
    }


def _encoding(name: str | None) -> str | None:
    """Python's name for a character encoding, with ISO-8859-1 and US-ASCII read as
    Windows-1252, or None for a name Python does not know."""
    try:
        found = codecs.lookup(name).name if name else None
    except LookupError:
        return None
    return "cp1252" if found in _WINDOWS_1252 else found


def _charset(mime: Any) -> str | None:
    """The charset parameter of a MIME type such as text/html; charset=utf-8, or None."""
    if not isinstance(mime, str):
        return None
    for parameter in mime.split(";")[1:]:
        name, _, value = parameter.partition("=")
        if name.strip().lower() == "charset":
            return value.strip().strip("\"'") or None
    return None


def _meta_encoding(data: bytes) -> str | None:
    """The encoding a meta element names in the first 1024 bytes, outside comments, or None.
    A meta that names UTF-16 or UTF-32 means UTF-8."""
    meta = _META_CHARSET.search(_COMMENT.sub(b"", data[:1024]))
    found = _encoding(meta.group(1).decode("ascii")) if meta else None
    if found is not None and found.startswith(("utf-16", "utf-32")):
        return "utf-8"
    return found


def _decode_html(data: bytes, mime: Any) -> str:
    """An HTML document's characters, by its byte order mark, then the charset its MIME type
    names, then a meta charset, then UTF-8, with Windows-1252 last. A charset name that
    Python does not know, or whose codec does not turn bytes into text, such as base64, is
    passed over as if no charset were named."""
    for mark, name in _BOMS:
        if data.startswith(mark):
            return data[len(mark) :].decode(name, errors="replace")
    for declared in (_encoding(_charset(mime)), _meta_encoding(data)):
        if declared is None:
            continue
        try:
            return data.decode(declared, errors="replace")
        except (LookupError, UnicodeError):
            # base64 and other codecs of bytes to bytes raise LookupError here, and codecs
            # such as idna and undefined raise UnicodeError even with errors="replace".
            continue
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _placeholder(text: str) -> bool:
    """Whether an HTML copy's whole text is a short note in place of the bill's text: one that
    says the copy is not available and sends the reader to a PDF, or says the text comes only
    as a PDF, without the wording of a bill's own text."""
    return (
        len(text) < PLACEHOLDER_TEXT
        and _BILL_WORDING.search(text) is None
        and (
            (_NOT_AVAILABLE.search(text) is not None and _TO_PDF.search(text) is not None)
            or _PDF_ONLY.search(text) is not None
        )
    )


def _html_text(data: bytes, mime: Any = None) -> dict[str, Any]:
    full = html_to_text(_decode_html(data, mime))
    if not full:
        return _unread("The HTML document holds no text.")
    if _placeholder(full):
        return _unread(
            "The HTML copy holds only a short note that says it is not available and sends "
            "the reader to the PDF copy."
        )
    text, cut = _fit(full, MAX_TEXT)
    return {"text": text, "cut": cut, "reason": None, "pages": None, "pages_read": None}


def _unread(reason: str) -> dict[str, Any]:
    return {"text": None, "cut": False, "reason": reason, "pages": None, "pages_read": None}


def _kind(mime: Any, mime_id: Any) -> str | None:
    label = mime.split(";", 1)[0].strip().lower() if isinstance(mime, str) else ""
    number = _int(mime_id)
    if label == "text/html" or (not label and number == _HTML_MIME_ID):
        return "html"
    if label == "application/pdf" or (not label and number == _PDF_MIME_ID):
        return "pdf"
    return None


def _alert(payload: Any) -> str | None:
    """LegiScan's own reason for an ERROR, tidied, or None."""
    if not isinstance(payload, dict):
        return None
    alert = payload.get("alert")
    message = alert.get("message") if isinstance(alert, dict) else alert
    return _text(message)


def _decodings(text: str) -> list[str]:
    """The text and the forms it takes once its reversible encodings are undone. Percent
    escapes and HTML character references are undone up to three times, and each run of hex
    digits or of base64 is decoded. A secret that hides in any of these encodings shows in one
    of the forms."""
    forms = [text]
    for _ in range(3):
        plain = unescape(unquote(forms[-1]))
        if plain == forms[-1]:
            break
        forms.append(plain)
    decoded: list[str] = []
    for form in forms:
        for run in _HEX_RUN.findall(form):
            for start in (0, 1):
                piece = run[start:]
                piece = piece[: len(piece) // 2 * 2]
                decoded.append(bytes.fromhex(piece).decode("latin-1"))
        for run in _BASE64_RUN.findall(form):
            body = run.rstrip("=")
            for start in range(4):
                piece = body[start:]
                piece += "=" * (-len(piece) % 4)
                for altchars in (b"+/", b"-_"):
                    try:
                        data = base64.b64decode(piece, altchars=altchars, validate=True)
                    except (binascii.Error, ValueError):
                        continue
                    decoded.append(data.decode("latin-1"))
    return forms + decoded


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
                "names": {
                    _fold(_text(item.get("session_title"))),
                    _fold(_text(item.get("session_name"))),
                }
                - {""},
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


def _text_versions(items: Any, code: str) -> list[dict[str, Any]]:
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
                "official_url": _official_link(item.get("state_link"), code),
                "legiscan_url": _legiscan_link(item.get("url")),
            }
        )
    return versions


def _votes(items: Any, code: str) -> list[dict[str, Any]]:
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
                "official_url": _official_link(item.get("state_link"), code),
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


def _too_large() -> dict[str, Any]:
    return _unread(
        f"LegiScan's copy of the document is larger than the "
        f"{MAX_DOCUMENT_BYTES // 1024 // 1024} MB this tool reads."
    )


def _session_label(session: dict[str, Any]) -> str:
    return f"{session['title']} (session_id {session['session_id']})"


def _match_session(ordered: list[dict[str, Any]], wanted: str, code: str) -> dict[str, Any]:
    """The one session a name or session_id names, or raise with sessions to choose from."""
    if wanted.isascii() and wanted.isdigit():
        found = [s for s in ordered if s["session_id"] == int(wanted)]
    else:
        folded = _fold(wanted)
        found = [s for s in ordered if folded == _fold(s["title"]) or folded in s["names"]]
    if len(found) == 1:
        return found[0]
    listed = "; ".join(_session_label(s) for s in (found or ordered)[:LISTED_SESSIONS])
    if found:
        message = (
            f"More than one session of {_place(code)} goes by {wanted}: {listed}. Give the "
            "session_id of the one to read."
        )
    else:
        message = (
            f"LegiScan lists no session of {_place(code)} named {wanted}. Its newest sessions "
            f"are {listed}. Give one of these names or session_ids."
        )
    raise _invalid("session", message)


def _check_bill(
    record: Any, bill_id: int, code: str, session_id: int, key: tuple[str, int, str]
) -> None:
    """Raise unless a bill's record is the bill a master list named: the same id, state,
    session, and number."""
    if not isinstance(record, dict) or _int(record.get("bill_id")) != bill_id:
        raise SourceError(f"The {SOURCE_NAME} returned a different bill")
    state = record.get("state")
    if (
        not isinstance(state, str)
        or state.upper() != code
        or _int(record.get("session_id")) != session_id
    ):
        raise SourceError(f"The {SOURCE_NAME} returned a bill of another session")
    number = _text(record.get("bill_number"))
    if number is None or _number_key(number) != key:
        raise SourceError(f"The {SOURCE_NAME} returned a bill with another number")


def _newest_copies(versions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The copies of a bill's newest text version, in the order to read them.

    The newest version is the entry with the latest date and, among entries of one date, the
    highest doc_id, since LegiScan numbers each document as it adds it. So when LegiScan adds
    an Enrolled PDF after an Introduced HTML of the same day, the PDF is newer, whatever its
    format. Its copies
    are the entries of the same date and type in another format, the newest of each, and they
    are read HTML first, then PDF, then any other format.
    """
    if not versions:
        return []
    newest = max(versions, key=lambda v: (v["date"] or "", v["doc_id"]))
    copies: dict[str, dict[str, Any]] = {}
    for version in sorted(versions, key=lambda v: v["doc_id"], reverse=True):
        if (version["date"], version["type_id"], version["type"]) != (
            newest["date"],
            newest["type_id"],
            newest["type"],
        ):
            continue
        form = _kind(version["mime"], version["mime_id"]) or _fold(version["mime"])
        copies.setdefault(form, version)
    return sorted(
        copies.values(),
        key=lambda v: _FORMAT_ORDER.get(_kind(v["mime"], v["mime_id"]) or "", len(_FORMAT_ORDER)),
    )


def _ranges(numbers: list[int]) -> str:
    """Page numbers written as runs, such as 2, 5-7."""
    runs: list[list[int]] = []
    for number in numbers:
        if runs and number == runs[-1][1] + 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def _copy_label(version: dict[str, Any]) -> str:
    kind = _kind(version["mime"], version["mime_id"])
    return kind.upper() if kind else (version["mime"] or "unnamed format")


def _title_warnings(row: dict[str, Any]) -> list[str]:
    title, description = row["title"], row["description"]
    if title and description and _fold(title) != _fold(description):
        return [TITLE_WARNING]
    return []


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


class _NotKept(Exception):  # noqa: N818
    """A document answer to give once and keep out of the cache: one this tool could not read,
    or read only in part, which a later lookup may read whole after LegiScan sends it whole."""

    def __init__(self, result: dict[str, Any]) -> None:
        super().__init__(result["reason"])
        self.result = result


class LegiScan:
    """Read Congress's bills and votes, and any legislature's bill text, through LegiScan."""

    host = LEGISCAN_HOST

    def __init__(
        self,
        *,
        api_key: str | None,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        key = api_key.strip() if api_key else ""
        self._api_key = SecretStr(key) if key else None
        # A key of other characters is never sent: it could reach a log or an error in a
        # form the redaction does not recognize.
        self._key_usable = usable_key(key)
        self._http = FixedHostClient(
            source_name=SOURCE_NAME, client=client, max_response_bytes=MAX_RESPONSE_BYTES
        )
        self._clock = clock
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

    def _scrub_error(self, text: str) -> str:
        """An error's text without the key in any letter case, or a notice in its place when
        the key shows in it once its percent escapes, HTML character references, hex, or
        base64 are undone."""
        text = self._scrub(text)
        secret = self._secret().lower()
        if secret and any(secret in form.lower() for form in _decodings(text[:20_000])):
            return WITHHELD_MESSAGE
        return text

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
                self._scrub_error(str(exc)),
                code=exc.code,
                http_status=exc.http_status,
                public_message=self._scrub_error(exc.public_message),
            )
        except SourceError as exc:
            failure = type(exc)(self._scrub_error(str(exc)))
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
        # The whole alert is checked before the cut, so the cut never leaves part of an
        # encoded key.
        alert = self._scrub_error(alert)[:300] if alert else None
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

    async def _bill(
        self, bill_id: int, code: str, session_id: int, key: tuple[str, int, str], spend: _Spend
    ) -> dict[str, Any]:
        """The bill's record, checked against the bill the master list named: its id, state,
        session, and number. A record that differs is an error and is not kept."""

        async def fetch() -> dict[str, Any]:
            payload = await self._call("getBill", [("id", str(bill_id))], spend)
            bill = payload.get("bill")
            _check_bill(bill, bill_id, code, session_id, key)
            return bill

        record = await self._cached(self._bills, bill_id, fetch)
        _check_bill(record, bill_id, code, session_id, key)
        return record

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

    async def _document(self, doc_id: int, bill_id: int, spend: _Spend) -> dict[str, Any]:
        """One text document's text, or why it cannot be read.

        Only a document whose text was read whole is kept, under its doc_id and its bill's id,
        so a document kept for one bill never answers for another. One that is damaged,
        missing, too large, or without text, a PDF with pages that hold no text, and an error
        from LegiScan in place of the document are not kept, so a later lookup reads it again.
        A document of another bill is an error.
        """

        async def fetch() -> dict[str, Any]:
            try:
                payload = await self._call("getBillText", [("id", str(doc_id))], spend)
            except SourceQueryError as exc:
                if exc.code != "QUERY_REJECTED":
                    # The query limit, a refused key, and a failed connection stop the lookup.
                    raise
                # LegiScan answered with status ERROR, such as Document not found, so another
                # copy of the version may still be read.
                raise _NotKept(
                    _unread(
                        "LegiScan answered with an error in place of the document. "
                        f"{exc.public_message.rstrip('.')}."
                    )
                ) from None
            record = payload.get("text")
            if (
                not isinstance(record, dict)
                or _int(record.get("doc_id")) != doc_id
                or _int(record.get("bill_id")) != bill_id
            ):
                raise SourceError(f"The {SOURCE_NAME} answered with a document of another bill")
            encoded = record.get("doc")
            if not isinstance(encoded, str):
                raise _NotKept(_unread("LegiScan answered without the document."))
            try:
                data = base64.b64decode("".join(encoded.split()), validate=True)
            except (binascii.Error, ValueError):
                raise _NotKept(_unread("LegiScan sent the document damaged.")) from None
            if len(data) > MAX_DOCUMENT_BYTES:
                # The size LegiScan lists for a document can be wrong, so the bytes count.
                raise _NotKept(_too_large())
            mime = record.get("mime")
            kind = _kind(mime, record.get("mime_id"))
            if kind == "pdf":
                # pypdf is slow on long files, so it runs off the event loop.
                result = await asyncio.to_thread(_pdf_text, data)
            elif kind == "html":
                result = await asyncio.to_thread(_html_text, data, mime)
            else:
                named = _text(mime) or "of another type"
                result = _unread(f"The document is {named}, and this tool reads only HTML and PDF.")
            if result["text"] is None or result.get("blank_pages"):
                raise _NotKept(result)
            return result

        try:
            return await self._cached(self._texts, (doc_id, bill_id), fetch)
        except _NotKept as exc:
            return exc.result
        except SourceResponseTooLarge:
            return _too_large()

    def _pick_session(
        self,
        sessions: list[dict[str, Any]],
        year: int | None,
        code: str,
        wanted: str | None = None,
        offer_session: bool = False,
    ) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
        """The session a lookup reads, the sentence that says why, and the year's other
        sessions.

        A session that the caller names, by its name or session_id, comes first. A year reads
        the regular session that covers it, and names the other sessions of that year with
        their ids; they come back as the third value, empty unless a year chose the session.
        Without either, the newest regular session that LegiScan does not mark as prefiling:
        LegiScan's flag says whether a session has opened, and a session's first year can
        come before or after it opens, as California's 2027-2028 session opened in December
        2026.
        """
        ordered = sorted(sessions, key=lambda s: (s["year_start"], s["session_id"]), reverse=True)
        if wanted is not None:
            chosen = _match_session(ordered, wanted, code)
            if year is not None and not chosen["year_start"] <= year <= chosen["year_end"]:
                raise _invalid(
                    "year",
                    f"LegiScan's session {chosen['title']} of {_place(code)} runs from "
                    f"{chosen['year_start']} to {chosen['year_end']}, which does not cover "
                    f"{year}. Give the session alone.",
                )
            return chosen, "the session asked for", []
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
            others = [s for s in covering if s is not chosen]
            if others:
                listed = "; ".join(_session_label(s) for s in others)
                why += f". LegiScan also lists {listed} for {year}" + (
                    ", and the same number can name another bill in each. To read one of them, "
                    "give its name or session_id as session"
                    if offer_session
                    else ", which this tool does not read"
                )
            return chosen, why, others
        current = [s for s in ordered if not s["prefile"] and not s["special"]]
        if not current:
            raise _invalid(
                "year",
                f"LegiScan lists no regular session of {_place(code)} past prefiling, so give "
                "year.",
            )
        why = "the newest regular session that LegiScan does not mark as prefiling"
        return current[0], why, []

    async def _find_bill(
        self,
        code: str,
        key: tuple[str, int, str],
        shown: str,
        year: int | None,
        spend: _Spend,
        wanted: str | None = None,
    ) -> tuple[dict[str, Any], str, dict[str, Any]]:
        """The session, why it was chosen, and the bill's record, or a not-found error."""
        sessions = await self._session_list(code, spend)
        offer = code != CONGRESS
        session, why, others = self._pick_session(sessions, year, code, wanted, offer)
        index = await self._master(session["session_id"], spend)
        found = index.get(key)
        if found is None:
            letters = sorted({k[0] for k in index if k[1] >= 0})
            named = [
                _CONGRESS_NAMES.get(letter, letter) if code == CONGRESS else letter
                for letter in letters[:12]
            ]
            listed = (
                f" Its bills in that session are numbered with {', '.join(named)}." if named else ""
            )
            if offer and others:
                # A year read its regular session, and the bill may be one of a special
                # session of the same year, which the caller can name by its session_id.
                labels = "; ".join(_session_label(s) for s in others)
                advice = (
                    f" LegiScan also lists {labels} for {year}. To look for the bill in one "
                    "of them, give its name or session_id as session."
                )
            else:
                advice = f" Give year{' or session' if offer else ''} to read another session."
            raise SourceQueryError(
                f"No {code} bill {shown} in LegiScan session {session['session_id']}",
                code="NOT_FOUND",
                argument="bill",
                public_message=(
                    f"LegiScan lists no {_name(code)} bill {shown} in {session['title']}."
                    f"{listed}{advice}"
                ),
            )
        record = await self._bill(found[0], code, session["session_id"], key, spend)
        return session, why, record

    def _session_note(
        self, session: dict[str, Any], why: str, code: str, offer_session: bool = False
    ) -> str:
        return (
            f"This answer reads LegiScan's session {session['title']} of {_place(code)} "
            f"(session_id {session['session_id']}), {why}. Give year"
            f"{' or session' if offer_session else ''} to read another session; the same "
            "number names a different bill in each session."
        )

    def search_congress_bills(self, *, text: str, year: int | None = None) -> PreparedLookup:
        """Validate one search of Congress's bills without touching the network."""
        self._require_key()
        words = validate_words(text)
        asked = validate_year(year)
        arguments = {"text": words, "year": asked}

        async def run(spend: _Spend) -> Lookup:
            sessions = await self._session_list(CONGRESS, spend)
            session, why, _ = self._pick_session(sessions, asked, CONGRESS)
            params = [("id", str(session["session_id"])), ("query", words)]

            async def fetch() -> dict[str, Any]:
                payload = await self._call("getSearch", params, spend)
                # The search is read once here, so one that does not add up raises and is
                # not kept.
                _search_rows(payload)
                return payload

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
                    "LegiScan gave no link to Congress's own page for this bill; link its "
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
            warnings += _title_warnings(row)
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

    def get_bill_text(
        self, *, state: str, bill: str, year: int | None = None, session: str | None = None
    ) -> PreparedLookup:
        """Validate one read of a bill's newest text without touching the network."""
        self._require_key()
        code = validate_state(state)
        shown, key = validate_bill(bill, code)
        asked = validate_year(year)
        wanted = validate_session(session)
        arguments = {"state": code, "bill": shown, "year": asked, "session": wanted}
        offer = code != CONGRESS

        async def run(spend: _Spend) -> Lookup:
            chosen, why, record = await self._find_bill(code, key, shown, asked, spend, wanted)
            core = _bill_row(record, code, chosen)
            versions = [
                version
                for version in _text_versions(record.get("texts"), code)
                if version["type_id"] not in _NOT_BILL_TEXT
            ]
            copies = _newest_copies(versions)
            calls = [_call_text("getBill", [("id", str(core["legiscan_bill_id"]))])]
            document = None
            newest = copies[0] if copies else None
            failed: list[tuple[dict[str, Any], str]] = []
            # Each copy of the newest version is tried in turn until one reads, so a blank
            # HTML copy or a note that points to the PDF gives way to the PDF.
            for copy in copies:
                if _kind(copy["mime"], copy["mime_id"]) is None:
                    reason = (
                        f"The newest text is {copy['mime'] or 'a document of another type'}, and "
                        "this tool reads only HTML and PDF."
                    )
                elif copy["size"] is not None and copy["size"] > MAX_DOCUMENT_BYTES:
                    reason = (
                        f"The newest text is a document of {copy['size'] / 1024 / 1024:.0f} MB, "
                        f"more than the {MAX_DOCUMENT_BYTES // 1024 // 1024} MB this tool reads."
                    )
                else:
                    found = await self._document(copy["doc_id"], core["legiscan_bill_id"], spend)
                    calls.append(_call_text("getBillText", [("id", str(copy["doc_id"]))]))
                    if found["text"] is not None:
                        document, newest = found, copy
                        break
                    reason = found["reason"]
                failed.append((copy, reason))
            if newest is None:
                reason = "LegiScan lists no text for this bill."
            elif document is not None:
                reason = None
            elif len(failed) == 1:
                reason = failed[0][1]
            else:
                reason = " ".join(f"{_copy_label(c)} copy: {r}" for c, r in failed)
            row = {
                "state": code,
                "number": core["number"],
                "legiscan_number": core["legiscan_number"],
                "session": core["session"],
                "title": core["title"],
                "description": core["description"],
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
            blank = (document or {}).get("blank_pages") or []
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
            if blank:
                several = len(blank) > 1
                warnings.append(
                    f"PARTIAL: {'pages' if several else 'page'} {_ranges(blank)} of the PDF "
                    f"{'hold' if several else 'holds'} no text that this tool can extract, or "
                    "only a page number or a few words, as a scanned page or an image would, "
                    f"so the text here leaves {'them' if several else 'it'} out. Open "
                    f"official_url to read {'those pages' if several else 'that page'}."
                )
            if unread:
                where = (
                    "Open official_url for the document."
                    if row["official_url"]
                    else "Open legiscan_url for the document."
                )
                warnings.append(f"This answer holds no bill text: {reason} {where}")
            elif document is not None and failed:
                skipped = "; ".join(f"the {_copy_label(c)} copy: {r}" for c, r in failed)
                warnings.append(
                    f"This text comes from the {_copy_label(newest)} copy of the newest "
                    f"version, since another copy of it could not be read ({skipped})"
                )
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
            warnings += _title_warnings(row)
            if row["text"] is not None:
                warnings.append(TEXT_FORMAT_WARNING)
            if newest is not None and row["official_url"] is None:
                warnings.append(
                    f"LegiScan gave no link to {_own(code)}'s own copy of this text; link its "
                    "legiscan_url, and say so."
                )
            warnings += [
                self._session_note(chosen, why, code, offer),
                _compiler_warning(code),
                _spend_note(spend.count),
            ]
            partial = unread or row["text_cut"] or bool(blank)
            result = SourceQueryResult(
                dataset_id=(
                    f"legiscan/{code.lower()}/texts/{chosen['session_id']}/"
                    f"{core['legiscan_number']}"
                ),
                dataset_name=(
                    f"{_name(code)} {core['number']} ({chosen['title']}) newest text from "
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
                completeness=Completeness.TRUNCATED if partial else Completeness.COMPLETE,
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
            for version in _text_versions(record.get("texts"), code)
        ],
        "votes": _votes(record.get("votes"), code),
        "official_url": _official_link(record.get("state_link"), code),
        "legiscan_url": _legiscan_link(record.get("url")),
        "legiscan_bill_id": bill_id,
    }
    return {field: row[field] for field in BILL_FIELDS}
