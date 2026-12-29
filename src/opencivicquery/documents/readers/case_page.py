"""The filings that one page about a court case links as PDFs."""

from __future__ import annotations

import html
import re
from collections.abc import Sequence
from datetime import date

import httpx

from opencivicquery.documents.readers.site import (
    Part,
    Site,
    changed,
    cursor_within,
    iso_day,
    not_ours,
    not_there,
    pdf_only,
)
from opencivicquery.documents.types import Document, DocumentSource, Listed, Raw

_UPLOADS = "/app/uploads/"
_FILE = re.compile(r"(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9][A-Za-z0-9_.,()+-]*\.pdf", re.I)
_YEAR_FIRST = re.compile(r"(?<![0-9])([0-9]{4})[._-]([0-9]{1,2})[._-]([0-9]{1,2})(?![0-9])[._ -]*")
_YEAR_LAST = re.compile(r"(?<![0-9])([0-9]{1,2})[._-]([0-9]{1,2})[._-]([0-9]{4}|[0-9]{2})(?![0-9])")


def _day(name: str) -> str:
    """The day in a file name: 2026.01.29, 09.18.25 or 6.23.26."""
    for match in _YEAR_FIRST.finditer(name):
        if day := iso_day(*match.groups()):
            return day
    for match in _YEAR_LAST.finditer(name):
        if day := iso_day(match[3], match[1], match[2]):
            return day
    return ""


def _title(name: str) -> str:
    stem = _YEAR_FIRST.sub("", name[:-4], count=1) or name[:-4]
    return " ".join(re.sub(r"[-_]", " ", stem).split())


class CasePageReader:
    hosts = frozenset({"www.aclunorcal.org"})

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._site = Site(self.hosts, client)
        self._linked: dict[str, frozenset[str]] = {}
        """What the page of a source linked when it was last read here."""

    async def _files(
        self, source: DocumentSource, seconds: float | None
    ) -> tuple[list[str], list[str]]:
        """The files below the uploads folder that the page links, and those with a name that
        this reader does not open."""
        host, pause = source.settings["host"], source.settings["pause_seconds"]
        answer = await self._site.get(
            f"https://{host}{source.settings['page']}", seconds=seconds, pause=pause
        )
        link = re.compile(
            rf"(?:https://{re.escape(host)}|[\"']){_UPLOADS}([^\"'<>?#\s]+\.pdf)", re.I
        )
        linked = list(dict.fromkeys(html.unescape(name) for name in link.findall(answer.text())))
        files = [name for name in linked if _FILE.fullmatch(name)]
        if not files:
            raise changed("The case page links no documents.")
        self._linked[source.key] = frozenset(files)
        return files, [name for name in linked if name not in files]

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
        if within is not None:
            raise not_ours()
        cursor_within(cursor, 0)
        files, odd = await self._files(source, Part().left())
        documents = []
        for file in files:
            name = file.rsplit("/", 1)[-1]
            day = _day(name)
            if not day or since.isoformat() <= day <= until.isoformat():
                url = f"https://{source.settings['host']}{_UPLOADS}{file}"
                documents.append(
                    Document(
                        key=url,
                        locator=file,
                        url=url,
                        title=_title(name),
                        published_by=source.settings["published_by"],
                        date=day,
                    )
                )
        return Listed(
            documents,
            gaps=tuple(f"The file {name} has a name that is not read here." for name in odd),
        )

    async def fetch(self, source: DocumentSource, locator: str) -> Raw:
        if not _FILE.fullmatch(locator):
            raise not_ours()
        if locator not in self._linked.get(source.key, ()):
            await self._files(source, None)
            if locator not in self._linked[source.key]:
                raise not_there("The case page")
        url = f"https://{source.settings['host']}{_UPLOADS}{locator}"
        answer = await self._site.get(url, pause=source.settings["pause_seconds"])
        pdf_only(answer, source.settings["host"])
        return Raw(answer.body, answer.content_type, url)

    async def close(self) -> None:
        await self._site.close()
