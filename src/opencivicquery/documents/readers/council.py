"""Legislative files on a council's Legistar site, and what is attached to them.

Files are found in two ways: by the site's own search over their text and attachments, and by a
title and a type. The search over text misses files, so what must not be missed is found by title.
"""

from __future__ import annotations

import calendar
import html
import json
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from opencivicquery.documents.readers.site import (
    Part,
    Site,
    changed,
    cursor_within,
    is_page,
    iso_day,
    not_ours,
    not_the_file,
    not_there,
    phrases,
    said,
)
from opencivicquery.documents.types import Document, DocumentSource, Listed, Raw
from opencivicquery.sources import legistar_pages as pages
from opencivicquery.sources.base import SourceError, SourceQueryError

EACH = 5.0
"""Seconds that one more search may need."""
MOST_SHOWN = 100
# checked 2026-12-29: a search for a common word showed "100 records" and no other page.
TITLE_CUT = 200

_CITY = ZoneInfo("America/Los_Angeles")
_GUID = r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}"
_FILE = re.compile(rf"file-([1-9][0-9]{{0,9}})-({_GUID})")
_ATTACHMENT = re.compile(rf"attachment-([1-9][0-9]{{0,9}})-({_GUID})")
_LINK = re.compile(
    rf'<a\s[^>]*href="View\.ashx\?M=F&(?:amp;)?ID=([1-9][0-9]{{0,9}})&(?:amp;)?GUID=({_GUID})"'
    r"[^>]*>(.*?)</a>",
    re.S,
)
_ANY_LINK = re.compile(r'href="View\.ashx\?M=F&')
_CURRENT = re.compile(r"current through ([0-9]{1,2})/([0-9]{1,2})/([0-9]{4})")
_NAMED = re.compile(r'filename="([^"]+)"', re.I)

_FORM = "ctl00$ContentPlaceHolder1$"
_FIELD = "ctl00_ContentPlaceHolder1_"

# --- What a title says ----------------------------------------------------------------

_MONTHS = list(calendar.month_name)[1:]
_LONG_DAY = re.compile(rf"\b({'|'.join(_MONTHS)})\s+([0-9]{{1,2}}),?\s+([0-9]{{4}})\b")
_SHORT_DAY = re.compile(r"\b([0-9]{1,2})/([0-9]{1,2})/([0-9]{4}|[0-9]{2})\b")
_STAMP = re.compile(r"\b([0-9]{2})([0-9]{2})([0-9]{2})\b")
_PACKET = re.compile(r"\b(?:Board|Comm|Cmte) Pkt ([0-9]{2})([0-9]{2})([0-9]{2})\b", re.I)

_OFFICE = (
    r"(?:Dept|Department|Mayor|Planning|MYR|CGJ|COB|BLA|ADM|ASR|BOS|CAT|CPC|DA|DBI|DCYF|DEM|DHR|DPA"
    r"|DPH|DPW|FIR|HOC|HRC|HSA|HSH|MOHCD|MTA|OCA|OEWD|PDR|PLN|POL|PRT|PUC|RPD|SDOB|SFCTA|SFFD"
    r"|SFMTA|SFPD|SFPL|SFPUC|SFUSD|SHF|TTX)"
)
"""How the clerk writes the city's offices. A name that is missing here is quoted, not returned
whole, which is the safe side."""
_OTHERS_IN_IT = re.compile(
    r"\b(?:Pkt|Packet|Corr\w*|Ltrs?|Letters?|Comments?|Articles?|Petitions?|Emails?)\b", re.I
)
_WRITTEN_BY_GOVERNMENT = re.compile(
    r"(?:Leg (?:Ver|Dig|Final)\w*(?: Ver\w*)?"
    r"|(?:CGJ|BLA|Budget (?:and|&) Legislative Analyst) (?:Report|Rpt)"
    rf"|(?:(?:Updated|Revised|Amended) )?{_OFFICE} Responses?)"
    # Behind it only a day or a note of the clerk. Anything else may be what somebody added.
    r"(?: (?:[0-9]{6}|[0-9]{1,2}|Final|Revised|Part|post passage))*"
)
_WRITER_NAMED = re.compile(rf"(?:(?:Updated|Revised|Amended) )?{_OFFICE} .+")


def government_wrote(title: str) -> bool:
    """Whether the title itself says that the government wrote all of the attachment: the
    legislation, a grand jury's or the analyst's report, an office's response."""
    return bool(_WRITTEN_BY_GOVERNMENT.fullmatch(title))


def _author(title: str) -> str:
    named = _WRITER_NAMED.fullmatch(title) and not _OTHERS_IN_IT.search(title)
    return "" if named or government_wrote(title) else "unknown"


def _title_day(title: str) -> str:
    if stamp := _STAMP.search(title):
        return iso_day(stamp[3], stamp[1], stamp[2])
    if long := _LONG_DAY.search(title):
        return iso_day(long[3], str(_MONTHS.index(long[1]) + 1), long[2])
    short = _SHORT_DAY.search(title)
    return iso_day(short[3], short[1], short[2]) if short else ""


def _packet_day(title: str) -> str:
    """The meeting a packet was made for. Its PDF can say a much earlier day."""
    stamp = _PACKET.search(title)
    return iso_day(stamp[3], stamp[1], stamp[2]) if stamp else ""


# --- The site's pages -------------------------------------------------------------------


def _read[**P, T](parse: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    """Call a parser of the Legistar pages, whose errors are not made for a caller."""
    try:
        return parse(*args, **kwargs)
    except pages.PageNotFound as error:
        raise not_there("The legislation site") from error
    except SourceError as error:
        raise changed(said(error)) from error


def _shown(page: str) -> tuple[pages._Page, str, str]:
    """The page of one file, its number and the day it was introduced."""
    shown = _read(pages._parse, page, None)
    number = shown.value("lblFile2")
    introduced = _read(pages._page_date, shown.value("lblIntroduced2"))
    if not number or not introduced:
        raise changed("The page of the file shows no number or no day of introduction.")
    return shown, number, introduced


def _through(page: str) -> str:
    stamp = _CURRENT.search(page)
    return iso_day(stamp[3], stamp[1], stamp[2]) if stamp else ""


def _found(client: str, page: str, phrase: str, span: str) -> tuple[list[dict[str, Any]], int]:
    """The rows of a simple search, and how many the site says there are."""
    shown = pages._parse(page, pages._SEARCH_GRID)
    if (shown.values.get(f"{_FIELD}txtSearch"), shown.values.get(f"{_FIELD}lstYears_Input")) != (
        phrase,
        span,
    ):
        # A page that ignored the form would pass for a result of this search.
        raise SourceError("The legislation site did not run the search that was asked for")
    table = shown.table()
    if shown.records is None or (not table and shown.empty_note != pages._NO_MATCH):
        raise SourceError("The legislation site showed no result for the search")
    rows = []
    for row in table:
        place = next(
            filter(
                None,
                (pages.reference(client, link, pages.MATTER_PATH) for link in row["File #"].links),
            ),
            None,
        )
        if place is None:
            raise SourceError("A row of the legislation site has no link to its file")
        rows.append(
            {
                "MatterId": place[0],
                "_guid": place[1],
                "MatterFile": row["File #"].text(),
                "MatterTitle": row["Title"].text(),
                "MatterIntroDate": pages._page_date(row["Introduced"].text()),
            }
        )
    return rows, shown.records


def _file(
    source: DocumentSource, number: str, name: str | None, place: tuple[int, str], introduced: str
) -> Document:
    name = " ".join((name or "").split())
    if len(name) > TITLE_CUT:
        name = name[:TITLE_CUT].rsplit(" ", 1)[0] + "…"
    client = source.settings["client"]
    return Document(
        key=number,
        locator=f"file-{place[0]}-{place[1]}",
        url=pages.page_url(client, pages.MATTER_PATH, *place),
        title=f"Legislative file {number}" + (f": {name}" if name else ""),
        published_by=source.settings["body"],
        date=introduced,
        has_attachments=True,
        introduced=introduced,
    )


class CouncilReader:
    hosts = frozenset({"sfgov.legistar.com"})

    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        shared_turn: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self._site = Site(self.hosts, client, shared_turn=shared_turn)

    async def list(
        self,
        source: DocumentSource,
        *,
        since: date,
        until: date,
        words: Sequence[str],
        within: str | None,
        cursor: int,
    ) -> Listed:
        part = Part()
        if within is not None:
            cursor_within(cursor, 0)
            return await self._within(source, within, part)
        if source.settings["find_by"] == "title":
            cursor_within(cursor, 0)
            return await self._by_title(source, since, until, part)
        return await self._by_words(source, since, until, phrases(words), cursor, part)

    async def _page(
        self, source: DocumentSource, part: Part, form: dict[str, str] | None = None
    ) -> str:
        url = f"{pages.site(source.settings['client'])}/{pages.SEARCH_PATH}"
        return (await self._site.get(url, form=form, seconds=part.left())).text()

    async def _by_words(
        self,
        source: DocumentSource,
        since: date,
        until: date,
        looked_for: list[str],
        cursor: int,
        part: Part,
    ) -> Listed:
        # checked 2026-12-29: the site takes 1 to 4 seconds for "This Year" and "Last Year", and
        # 20 to 30 for the same year given as a number. A year finds every file with something
        # new in it, also one that was introduced long before.
        this_year = datetime.now(_CITY).year
        spans = {this_year: "This Year", this_year - 1: "Last Year"}
        asked = range(min(until.year, this_year), since.year - 1, -1)
        units = [(phrase, year) for year in asked if year in spans for phrase in looked_for]
        if not units:
            raise SourceQueryError(
                f"The words of legislative files can be searched only for {this_year - 1} and "
                f"{this_year}. For older ones use search_legislation, which finds files by title "
                "or number, or give a since and an until in these two years.",
                code="INVALID_QUERY_ARGUMENT",
                argument="until",
            )
        cursor = cursor_within(cursor, len(units))
        start = await self._page(source, part)
        form = _read(pages.parse_search_form, start)
        through = _through(start)
        client = source.settings["client"]

        async def read(unit: tuple[str, int]) -> tuple[list[Document], list[str]]:
            phrase, year = unit
            fields = {
                **form.hidden,
                "__EVENTTARGET": f"{_FORM}btnSearch",
                "__EVENTARGUMENT": "",
                f"{_FORM}txtSearch": phrase,
                f"{_FORM}lstYears": spans[year],
                f"{_FIELD}lstYears_ClientState": json.dumps(
                    {"value": spans[year], "text": spans[year]}
                ),
                f"{_FORM}lstTypeBasic": "All Types",
                f"{_FORM}chkID": "on",
                f"{_FORM}chkText": "on",
                f"{_FORM}chkAttachments": "on",
            }
            page = await self._page(source, part, fields)
            rows, count = _read(_found, client, page, phrase, spans[year])
            documents = []
            for row in rows:
                introduced = row["MatterIntroDate"] or ""
                document = _file(
                    source,
                    row["MatterFile"],
                    row["MatterTitle"],
                    (row["MatterId"], row["_guid"]),
                    introduced,
                )
                if not since.isoformat() <= introduced <= until.isoformat():
                    # An older file with something new in it has no day of its own in the range.
                    document = replace(document, date="")
                documents.append(document)
            if len(rows) < count:
                return documents, [
                    f"For {phrase} in {year} the site counts {count} files and shows {len(rows)}."
                ]
            if count >= MOST_SHOWN:
                return documents, [
                    f"For {phrase} in {year} there may be more files: the site shows at most "
                    f"{MOST_SHOWN} for one search."
                ]
            return documents, []

        listed = await part.of(
            units,
            cursor,
            read,
            name=lambda unit: f"The search for {unit[0]} in {unit[1]}",
            each=EACH,
        )
        gaps = listed.gaps
        if since.year < this_year - 1:
            # Every part says so: a caller may look only at the last one.
            gaps += (
                f"The words of files from before {this_year - 1} were not searched. "
                "search_legislation finds those files by title or number.",
            )
        return Listed(listed.documents, listed.next_cursor, gaps, through)

    async def _by_title(
        self, source: DocumentSource, since: date, until: date, part: Part
    ) -> Listed:
        start = await self._page(source, part)
        form = _read(pages.parse_search_form, start)
        if not form.advanced:
            page = await self._page(source, part, _read(pages.switch_fields, form))
            form = _read(pages.parse_search_form, page)
        criteria = pages.Criteria(
            title=source.settings["title"],
            first=max(since, pages.EARLIEST_SEARCH_DATE),
            last=max(until, pages.EARLIEST_SEARCH_DATE),
        )
        page = await self._page(source, part, _read(pages.search_fields, form, criteria))
        client = source.settings["client"]
        results = _read(pages.parse_search_results, client, page, criteria)
        documents = [
            _file(
                source,
                row["MatterFile"],
                row["MatterTitle"],
                (row["MatterId"], row["_guid"]),
                row["MatterIntroDate"] or "",
            )
            for row in results.rows
            if row["MatterTypeName"] == source.settings["type"]
        ]
        gaps = ()
        if len(results.rows) < results.total:
            gaps = (f"The site counts {results.total} files and shows {len(results.rows)}.",)
        return Listed(documents, gaps=gaps, through=_through(start))

    async def _within(self, source: DocumentSource, locator: str, part: Part) -> Listed:
        match = _FILE.fullmatch(locator)
        if match is None:
            raise not_ours()
        client, place = source.settings["client"], (int(match[1]), match[2].upper())
        url = pages.page_url(client, pages.MATTER_PATH, *place)
        page = (await self._site.get(url, seconds=part.left())).text()
        shown, number, introduced = _shown(page)
        file = _file(source, number, shown.value("lblTitle2"), place, introduced)
        body = source.settings["body"]
        documents = {file.key: replace(file, published_by=shown.value("lblSponsors2") or body)}
        links = _LINK.findall(page)
        for record, guid, label in links:
            title = " ".join(html.unescape(re.sub(r"<[^>]+>", "", label)).split())
            address = f"{pages.site(client)}/View.ashx?M=F&ID={record}&GUID={guid}"
            documents[address] = Document(
                key=address,
                locator=f"attachment-{record}-{guid}",
                url=address,
                title=f"Legislative file {number}: {title}",
                published_by=body,
                date=_packet_day(title),
                author=_author(title),
                whole_text=government_wrote(title),
                title_date=_title_day(title),
                introduced=introduced,
            )
        missed = len(_ANY_LINK.findall(page)) - len(links)
        gaps = (f"{missed} attachments of file {number} could not be read.",) if missed else ()
        return Listed(list(documents.values()), gaps=gaps)

    async def fetch(self, source: DocumentSource, locator: str) -> Raw:
        client = source.settings["client"]
        if match := _FILE.fullmatch(locator):
            url = pages.page_url(client, pages.MATTER_PATH, int(match[1]), match[2])
            answer = await self._site.get(url)
            _shown(answer.text())
            return Raw(answer.body, answer.content_type, url)
        match = _ATTACHMENT.fullmatch(locator)
        if match is None:
            raise not_ours()
        url = f"{pages.site(client)}/View.ashx?M=F&ID={match[1]}&GUID={match[2]}"
        answer = await self._site.get(url, gone="/Confirmation.aspx")
        if is_page(answer.body):
            raise not_the_file("The legislation site")
        # The site names the file by the title that the page of the legislative file gives it.
        named = _NAMED.search(answer.headers.get("content-disposition", ""))
        title = re.sub(r"\.[A-Za-z0-9]{2,5}\Z", "", named[1]).strip() if named else ""
        return Raw(
            answer.body,
            answer.content_type,
            url,
            title=title,
            whole_text=government_wrote(title),
        )

    async def close(self) -> None:
        await self._site.close()
