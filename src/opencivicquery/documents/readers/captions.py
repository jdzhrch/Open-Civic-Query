"""Live captions of the meetings on a city's Granicus video archive.

The archive has one page for each body. It lists all recordings of the body, the newest first, and
takes about a second, so one part of a list covers as many bodies as fit in its time.
"""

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
)
from opencivicquery.documents.types import Document, DocumentSource, Listed, Raw
from opencivicquery.sources.base import SourceQueryError
from opencivicquery.sources.sfgovtv import SFGOVTV_HOST

EACH = 3.0
"""Seconds that one more body may need, its turn included."""

_LOCATOR = re.compile(r"([1-9][0-9]{0,6})-([1-9][0-9]{0,6})")
_BODY = re.compile(r'<a href="[^"]*ViewPublisher\.php\?view_id=([1-9][0-9]{0,6})">([^<]+)</a>')
_ROW = re.compile(r'<tr class="(?:odd|even)".*?</tr>', re.S)
_CLIP = re.compile(r"clip_id=([1-9][0-9]{0,6})\b")
_DAY = re.compile(r"(?<![0-9/])([0-9]{1,2})/([0-9]{1,2})/([0-9]{4}|[0-9]{2})(?![0-9/])")


def _bodies(page: str) -> list[tuple[str, str]]:
    """The view number and name of each body: the first two groups of the menu, the board with
    its committees and the commissions. The others hold press conferences and programs."""
    _, found, menu = page.partition('<ul id="nav2">')
    # The items of the menu itself begin with a hard space, those of its groups do not.
    groups = menu.split("<li>&nbsp;")[1:3] if found else []
    # A group's own link repeats one of the bodies in it, so each view is taken by its last name.
    views = {view: html.unescape(name).strip() for view, name in _BODY.findall("".join(groups))}
    return list(views.items())


class CaptionsReader:
    hosts = frozenset({SFGOVTV_HOST})

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._site = Site(self.hosts, client)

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
        part = Part()
        main = str(source.settings["main_view"])
        board = (await self._site.get(self._view(source, main), seconds=part.left())).text()
        bodies = _bodies(board)
        if main not in dict(bodies):
            raise changed("The video archive shows no list of meeting bodies.")

        async def read(unit: tuple[str, str]) -> tuple[list[Document], list[str]]:
            view, body = unit
            page = board
            if view != main:
                answer = await self._site.get(self._view(source, view), seconds=part.left())
                page = answer.text()
            return self._meetings(source, page, view, body, since, until)

        return await part.of(
            bodies,
            cursor_within(cursor, len(bodies)),
            read,
            name=lambda unit: f"The meeting list of {unit[1]}",
            each=EACH,
        )

    def _meetings(
        self, source: DocumentSource, page: str, view: str, body: str, since: date, until: date
    ) -> tuple[list[Document], list[str]]:
        rows = _ROW.findall(page)
        if not rows and 'id="archive"' not in page:
            raise changed("The video archive shows no table of meetings.")
        documents, undated = [], 0
        for row in rows:
            clip = _CLIP.search(row)
            if clip is None:
                continue
            stamp = _DAY.search(row)
            day = iso_day(stamp[3], stamp[1], stamp[2]) if stamp else ""
            if not day:
                undated += 1
            elif since.isoformat() <= day <= until.isoformat():
                documents.append(
                    Document(
                        key=clip[1],
                        locator=f"{view}-{clip[1]}",
                        url=self._player(source, view, clip[1]),
                        title=f"{body}, meeting of {day}",
                        published_by=body,
                        date=day,
                        ready="TranscriptViewer" in row,
                    )
                )
        return documents, [
            f"Recordings of {body} without a date were left out: {undated}."
        ] if undated else []

    async def fetch(self, source: DocumentSource, locator: str) -> Raw:
        match = _LOCATOR.fullmatch(locator)
        if match is None:
            raise not_ours()
        view, clip = match.groups()
        try:
            answer = await self._site.get(f"{self._base(source)}/videos/{clip}/captions.vtt")
        except SourceQueryError as error:
            if error.http_status != 500:
                raise
            # checked 2026-12-29: this is also the answer for a recording that does not exist.
            raise SourceQueryError(
                f"The video archive gives no captions for recording {clip}. If the document_id "
                "came from list_civic_documents, try again later; otherwise take one from there.",
                code=error.code,
                http_status=500,
            ) from error
        if answer.body and not answer.text().lstrip("\ufeff").startswith("WEBVTT"):
            raise not_the_file("The video archive")
        return Raw(answer.body, "text/vtt", self._player(source, view, clip))

    @staticmethod
    def _base(source: DocumentSource) -> str:
        return f"https://{source.settings['client']}.granicus.com"

    def _view(self, source: DocumentSource, view: str) -> str:
        return f"{self._base(source)}/ViewPublisher.php?view_id={view}"

    def _player(self, source: DocumentSource, view: str, clip: str) -> str:
        return f"{self._base(source)}/MediaPlayer.php?view_id={view}&clip_id={clip}"

    async def close(self) -> None:
        await self._site.close()
