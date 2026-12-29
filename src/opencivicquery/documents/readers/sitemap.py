"""The articles that a site's own sitemap lists under some of its sections."""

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
    not_the_file,
    not_there,
)
from opencivicquery.documents.types import Document, DocumentSource, Listed, Raw

PART = 100
"""Articles in one part of a list."""

_ENTRY = re.compile(r"<url>(.*?)</url>", re.S)
_PUBLISHED = re.compile(r'"datePublished"\s*:\s*"[0-9]{4}-|"article:published_time"')
"""checked 2026-12-29: each of 24 articles of the two sites, from 2018 to 2026, says its day."""
_PLACE = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")
_CHANGED = re.compile(r"<lastmod>\s*([0-9]{4}-[0-9]{2}-[0-9]{2})")
_PATH = re.compile(r"[a-z0-9-]+(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)+/?")
_DATED = re.compile(r"[^/]+/([0-9]{4})[-/]([0-9]{1,2})[-/]([0-9]{1,2})(?:[-/]|\Z)")
_LISTING = re.compile(r"[^/]+/(?:(?:tag|category)/.*|[0-9]{1,4}/?)")
"""A page that only lists articles: those with one tag, or the next page of a section."""


def _title(path: str) -> str:
    """The last part of the address in words. The page itself has the real title."""
    name = re.sub(r"^[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}-", "", path.rstrip("/").rsplit("/", 1)[-1])
    name = " ".join(name.replace("-", " ").split())
    return name[:1].upper() + name[1:]


class SitemapReader:
    hosts = frozenset({"growsf.org", "indivisiblesf.org"})

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._site = Site(self.hosts, client)
        self._listed: dict[str, frozenset[str]] = {}
        """What the sitemap of a host listed when it was last read here."""

    async def _entries(self, source: DocumentSource, seconds: float | None) -> dict[str, str]:
        """The path of each article with the day it was last changed, or ""."""
        host = source.settings["host"]
        page = (await self._site.get(f"https://{host}/sitemap.xml", seconds=seconds)).text()
        prefix, sections = f"https://{host}/", set(source.settings["sections"])
        entries = {}
        for entry in _ENTRY.findall(page):
            place = _PLACE.search(entry)
            address = html.unescape(place[1]) if place else ""
            path = address.removeprefix(prefix)
            if path == address or path.split("/")[0] not in sections or _LISTING.fullmatch(path):
                continue
            if _PATH.fullmatch(path):
                changed_on = _CHANGED.search(entry)
                entries[path] = changed_on[1] if changed_on else ""
        if not any(_DATED.match(path) for path in entries):
            raise changed(f"The sitemap of {host} lists no dated articles.")
        self._listed[host] = frozenset(entries)
        return entries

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
        host = source.settings["host"]
        found = []
        for path, changed_on in (await self._entries(source, Part().left())).items():
            stamp = _DATED.match(path)
            day = iso_day(*stamp.groups()) if stamp else ""
            if day:
                wanted = since.isoformat() <= day <= until.isoformat()
            else:
                # Only the page tells its day, which is not after its last change.
                wanted = not changed_on or changed_on >= since.isoformat()
            if wanted:
                found.append((day, path))
        # The newest first: an article that appears between two parts moves the others back, and
        # one of them comes twice, but none is missed.
        found.sort(reverse=True)
        begin = cursor_within(cursor, len(found))
        documents = [
            Document(
                key=path,
                locator=path,
                url=f"https://{host}/{path}",
                title=_title(path),
                published_by=source.site,
                date=day,
            )
            for day, path in found[begin : begin + PART]
        ]
        end = begin + PART
        return Listed(documents, end if end < len(found) else None)

    async def fetch(self, source: DocumentSource, locator: str) -> Raw:
        host = source.settings["host"]
        if not _PATH.fullmatch(locator) or locator.split("/")[0] not in source.settings["sections"]:
            raise not_ours()
        if locator not in self._listed.get(host, ()):
            await self._entries(source, None)
            if locator not in self._listed[host]:
                raise not_there(host)
        url = f"https://{host}/{locator}"
        answer = await self._site.get(url)
        if not _PUBLISHED.search(answer.text()):
            raise not_the_file(host)
        return Raw(answer.body, answer.content_type, url)

    async def close(self) -> None:
        await self._site.close()
