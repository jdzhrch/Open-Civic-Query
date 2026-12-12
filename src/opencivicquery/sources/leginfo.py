"""Current California bill text from one fixed Legislature page.

Requests go only to leginfo.legislature.ca.gov/faces/billTextClient.xhtml. The bill
number and session determine the query; no URL from another source or a page is read.
One request runs at a time, with at least one second between requests.
"""

from __future__ import annotations

import asyncio
import re
import time
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from opencivicquery.sources.base import SourceError, SourceQueryError
from opencivicquery.sources.http import FixedHostClient

LEGINFO_HOST = "leginfo.legislature.ca.gov"
TEXT_URL = f"https://{LEGINFO_HOST}/faces/billTextClient.xhtml"
TEXT_TIMEOUT_SECONDS = 10.0
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_SESSION = re.compile(r"([0-9]{8})(?: Special Session ([1-9][0-9]?))?")
_BILL = re.compile(r"(AB|SB|ACA|SCA|AJR|SJR|ACR|SCR|HR|SR) ([1-9][0-9]{0,4})")
_MEASURE_ID = re.compile(r"[0-9]{9,10}(AB|SB|ACA|SCA|AJR|SJR|ACR|SCR|HR|SR)([1-9][0-9]{0,4})")
_LABELS = {
    "AB": "Assembly Bill",
    "SB": "Senate Bill",
    "ACA": "Assembly Constitutional Amendment",
    "SCA": "Senate Constitutional Amendment",
    "AJR": "Assembly Joint Resolution",
    "SJR": "Senate Joint Resolution",
    "ACR": "Assembly Concurrent Resolution",
    "SCR": "Senate Concurrent Resolution",
    "HR": "House Resolution",
    "SR": "Senate Resolution",
}
_VOID = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
_BLOCKS = frozenset({"p", "div", "section", "li", "tr", "h1", "h2", "h3", "h4", "blockquote"})
_HIDDEN = frozenset({"script", "style", "noscript", "template", "iframe", "select"})


def bill_text_url(bill: str, session: str) -> str:
    measure, sitting = _BILL.fullmatch(bill), _SESSION.fullmatch(session)
    if measure is None or sitting is None:
        raise SourceError("The California bill text request has invalid identifiers")
    identifier = f"{sitting[1]}{sitting[2] or '0'}{measure[1]}{measure[2]}"
    return f"{TEXT_URL}?{urlencode({'bill_id': identifier})}"


def _clean(parts: list[str]) -> str:
    text = "".join(parts)
    text = "".join(
        char
        for char in text
        if char in "\n\t" or unicodedata.category(char) not in {"Cc", "Cf", "Cs", "Co", "Cn"}
    )
    return "\n".join(line for raw in text.splitlines() if (line := " ".join(raw.split())))


class _BillPage(HTMLParser):
    """Read the bill header and operative text, with inline amendment marks.

    Open States uses div#bill or span.Resolution for California text:
    https://github.com/openstates/openstates-core/blob/main/openstates/fulltext/__init__.py
    The header is separate from digesttext, the Legislative Counsel's digest.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: dict[str, list[str]] = {"header": [], "text": []}
        self.roots: dict[str, int] = {"header": 0, "text": 0}
        self.closed: set[str] = set()
        self.stack: list[tuple[str, str | None, bool, str, bool]] = []
        self.malformed = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        region = self.stack[-1][1] if self.stack else None
        hidden = self.stack[-1][2] if self.stack else False
        style = re.sub(r"\s+", "", values.get("style") or "").lower()
        hidden = (
            hidden
            or tag in _HIDDEN
            or "hidden" in values
            or (
                values.get("aria-hidden") == "true"
                or "display:none" in style
                or "visibility:hidden" in style
            )
        )
        root = False
        if not hidden and region is None:
            if values.get("id") == "bill_header":
                region, root = "header", True
            # These selectors identify the operative text, not the digest or navigation.
            elif (tag == "div" and values.get("id") == "bill") or (
                tag == "span" and "Resolution" in (values.get("class") or "").split()
            ):
                region, root = "text", True
            if root:
                self.roots[region] += 1
        marker = ""
        if region is not None and not hidden:
            if tag in _BLOCKS or tag in {"br", "hr"}:
                self.parts[region].append("\n")
            classes = (values.get("class") or "").lower().split()
            if (
                tag in {"strike", "s", "del"}
                or "line-through" in style
                or any(name in {"strikeout", "deleted", "amendout"} for name in classes)
            ):
                marker = "~~"
            elif tag in {"i", "em"}:
                marker = "*"
            elif tag == "ins":
                marker = "[Added text: "
            self.parts[region].append(marker)
        if tag not in _VOID:
            self.stack.append((tag, region, hidden, "]" if tag == "ins" else marker, root))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID:
            return
        match = next(
            (i for i in range(len(self.stack) - 1, -1, -1) if self.stack[i][0] == tag), None
        )
        if match is None:
            return
        ended = self.stack[match:]
        del self.stack[match:]
        for name, region, hidden, marker, root in reversed(ended):
            if region is not None and not hidden:
                if name != tag:
                    self.malformed = True
                self.parts[region].append(marker)
                if name in _BLOCKS:
                    self.parts[region].append("\n")
                if root:
                    self.closed.add(region)

    def handle_data(self, data: str) -> None:
        if self.stack:
            _, region, hidden, _, _ = self.stack[-1]
            if region is not None and not hidden:
                self.parts[region].append(data)


@dataclass(frozen=True)
class BillText:
    text: str
    version: str
    url: str
    retrieved_at: str


def parse_bill_text(html: str, url: str) -> BillText:
    page = _BillPage()
    page.feed(html)
    page.close()
    expected = parse_qs(urlsplit(url).query)["bill_id"][0]
    header, text = _clean(page.parts["header"]), _clean(page.parts["text"])
    measure = _MEASURE_ID.fullmatch(expected)
    label_matches = measure is not None and re.search(
        rf"\b(?:{_LABELS[measure[1]]}\s+(?:No\.?\s*)?|{measure[1]}\s*-?\s*){measure[2]}\b",
        header,
        re.IGNORECASE,
    )
    if (
        page.malformed
        or page.roots != {"header": 1, "text": 1}
        or page.closed != {"header", "text"}
        or not label_matches
        or not header
        or not text
    ):
        raise SourceError("The California bill page did not contain the requested bill text")
    return BillText(text, header, url, datetime.now(UTC).isoformat())


class CaliforniaBillText:
    """Read current text without a version selector and keep requests one second apart."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._http = FixedHostClient(
            source_name="California Legislature bill text",
            client=client,
            user_agent=USER_AGENT,
            timeout_seconds=TEXT_TIMEOUT_SECONDS,
        )
        self._clock = clock
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self._next_request_at = 0.0
        self._paused_until = 0.0

    async def read(self, bill: str, session: str) -> BillText:
        url = bill_text_url(bill, session)
        async with asyncio.timeout(TEXT_TIMEOUT_SECONDS), self._lock:
            if self._clock() < self._paused_until:
                raise SourceQueryError(
                    "California bill text requests are paused. Try again in a minute.",
                    code="SOURCE_RATE_LIMITED",
                )
            wait = self._next_request_at - self._clock()
            if wait > 0:
                await self._sleep(wait)
            try:
                status, content = await self._http.send("GET", url, headers={"Accept": "text/html"})
                if status == 429:
                    self._paused_until = self._clock() + 60
                if status != 200:
                    raise SourceQueryError(
                        f"The California bill text page answered HTTP {status}.",
                        code="SOURCE_RATE_LIMITED" if status == 429 else "SOURCE_UNAVAILABLE",
                        http_status=status,
                    )
                try:
                    html = content.decode("utf-8-sig")
                except UnicodeDecodeError as exc:
                    raise SourceError("The California bill text page was not UTF-8") from exc
                return parse_bill_text(html, url)
            finally:
                self._next_request_at = self._clock() + 1

    async def close(self) -> None:
        await self._http.close()
