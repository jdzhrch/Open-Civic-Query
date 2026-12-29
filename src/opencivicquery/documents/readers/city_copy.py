"""The city's own files and announcements, from the daily copy.

A daily job stores the words of the PDFs that a source's list pages name
(`documents/city_files.py`) and the news pages of some agencies (`sources/sfgov_copy.py`). This
reader lists and returns what is stored, and sends no request to the site.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import date
from typing import Any

import httpx

from opencivicquery.documents.city_files import (
    FILES,
    FIRST_DAY,
    INDEX_OBJECT,
    NAME,
    CityFiles,
    CityIndex,
    FileStore,
    decode_index,
    text_object,
    unpack,
)
from opencivicquery.documents.types import (
    Document,
    DocumentSource,
    DocumentText,
    Listed,
    NoText,
    NotFound,
    Raw,
)
from opencivicquery.sources.base import SourceError, SourceQueryError
from opencivicquery.sources.sfgov import _same_name
from opencivicquery.sources.sfgov_copy import (
    COPY_CACHE_SECONDS,
    COPY_OBJECT,
    CopyAgency,
    CopyNews,
    SfGovCopy,
    decode_copy,
)

logger = logging.getLogger(__name__)

PART = 100
"""Documents in one part of a list."""


def _unavailable(message: str) -> SourceQueryError:
    return SourceQueryError(message, code="SOURCE_UNAVAILABLE")


def _only_news(data: bytes) -> SfGovCopy:
    """The copy without its meeting pages and their files, which are most of it."""
    return decode_copy(data).model_copy(update={"meetings": [], "documents": []})


class CityCopyReader:
    hosts: frozenset[str] = frozenset()
    """It asks no site."""

    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        store: FileStore,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """client: every reader is offered one, and this one has no use for it."""
        self._store = store
        self._clock = clock
        self._held: dict[str, tuple[float, Any]] = {}
        self._lock = asyncio.Lock()

    async def _load(self, name: str, decode: Callable[[bytes], Any]) -> Any:
        """A stored object, read again after ten minutes. The last one that could be read stays
        in use while a newer one cannot; its own date tells how old it is."""
        async with self._lock:
            until, value = self._held.get(name, (0.0, None))
            if value is not None and self._clock() < until:
                return value
            try:
                data = await self._store.read(name)
                if data is not None:
                    value = await asyncio.to_thread(decode, data)
            except Exception:
                logger.warning("%s could not be read", name, exc_info=True)
            if value is None:
                raise _unavailable(
                    "The daily copy of SF.gov cannot be read right now. Try again later."
                )
            self._held[name] = (self._clock() + COPY_CACHE_SECONDS, value)
            return value

    async def _files(self, source: DocumentSource) -> CityFiles:
        index: CityIndex = await self._load(INDEX_OBJECT, decode_index)
        if source.key not in index.sources:
            raise _unavailable(
                f"The daily copy does not hold {source.name} yet. Ask again tomorrow."
            )
        return index.sources[source.key]

    async def _news(self, source: DocumentSource) -> tuple[CopyAgency, list[CopyNews]]:
        copy: SfGovCopy = await self._load(COPY_OBJECT, _only_news)
        for agency in copy.agencies:
            if _same_name(agency.title, source.settings["news_of"]):
                return agency, [item for item in copy.news if item.agency_id == agency.page_id]
        raise _unavailable(f"The daily copy does not hold {source.name}.")

    async def list(
        self,
        source: DocumentSource,
        *,
        since: date,
        until: date,
        words: Sequence[str] = (),
        within: str | None = None,
        cursor: int = 0,
    ) -> Listed:
        listing = self._list_news if "news_of" in source.settings else self._list_files
        documents, gaps, copied_at = await listing(source, since)
        first, last = since.isoformat(), until.isoformat()
        inside = [one for one in documents if not one.date or first <= one.date <= last]
        waiting = [one.title for one in inside if not one.ready]
        if waiting:
            more = f" and {len(waiting) - 5} more" if len(waiting) > 5 else ""
            gaps.append(
                f"Listed on SF.gov, and their words are not in the daily copy: "
                f"{'; '.join(waiting[:5])}{more}."
            )
        end = cursor + PART
        return Listed(
            documents=inside[cursor:end],
            next_cursor=end if end < len(inside) else None,
            gaps=tuple(gaps),
            copied_at=copied_at,
        )

    async def _list_files(
        self, source: DocumentSource, since: date
    ) -> tuple[list[Document], list[str], str]:
        held = await self._files(source)
        gaps = list(held.gaps)
        if held.older and since < FIRST_DAY:
            gaps.append(f"Files dated before {FIRST_DAY} are not in the daily copy.")
        documents = [
            Document(
                key=file.name,
                locator=file.name,
                url=FILES + file.name,
                title=file.title,
                published_by=file.published_by,
                date=file.day,
                ready=file.state != "waiting",
            )
            for file in held.files
        ]
        return documents, gaps, held.read_at.isoformat()

    async def _list_news(
        self, source: DocumentSource, since: date
    ) -> tuple[list[Document], list[str], str]:
        agency, news = await self._news(source)
        gaps = []
        if not agency.news_complete:
            gaps.append(
                f"The daily copy holds {len(news)} of the {agency.news_total} news pages that "
                f"SF.gov lists for {agency.title}."
            )
        documents = [
            Document(
                key=str(item.page_id),
                locator=str(item.page_id),
                url=item.page_url,
                title=item.title,
                published_by=source.settings["published_by"],
                date=item.date.isoformat(),
                ready=item.text is not None,
            )
            for item in sorted(news, key=lambda item: (item.date, item.page_id), reverse=True)
        ]
        return documents, gaps, agency.copied_at.isoformat()

    async def fetch(self, source: DocumentSource, locator: str) -> Raw | DocumentText:
        if "news_of" in source.settings:
            return await self._news_text(source, locator)
        held = await self._files(source)
        file = next((file for file in held.files if file.name == locator), None)
        if file is None or not re.fullmatch(NAME, locator):
            place = f"open {FILES}{locator}, or " if re.fullmatch(NAME, locator) else ""
            raise NotFound(
                f"The daily copy holds no such file of {source.name}. To find it, {place}"
                "list the source again."
            )
        url = FILES + file.name
        if file.state == "no_text":
            raise NoText(f"The PDF holds no words. It is probably a scan. Open {url} to see it.")
        data = (
            await self._store.read(text_object(source.key, file.name))
            if file.state == "stored"
            else None
        )
        if data is None:
            raise _unavailable(
                f"SF.gov lists this file, and the daily copy does not hold its words. Open {url}, "
                "or ask again tomorrow."
            )
        try:
            text = DocumentText.from_json(await asyncio.to_thread(unpack, data))
        except (TypeError, SourceError) as exc:
            raise _unavailable(
                f"The daily copy of this file cannot be read right now. Open {url}."
            ) from exc
        return replace(text, url=url, title=file.title)

    async def _news_text(self, source: DocumentSource, locator: str) -> DocumentText:
        agency, news = await self._news(source)
        item = next((item for item in news if str(item.page_id) == locator), None)
        if item is None:
            raise NotFound(
                f"The daily copy holds no such page of {source.name}. List the source again."
            )
        if item.text is None:
            raise _unavailable(
                f"The daily copy does not hold the words of this page. Open {item.page_url}, or "
                "ask again tomorrow."
            )
        if not item.text:
            raise NoText(f"The page holds no text. Open {item.page_url} to see it.")
        # The page shows its title and summary above the text.
        parts = [item.title, item.abstract or "", item.text]
        return DocumentText(
            text=" ".join(" ".join(parts).split()),
            title=item.title,
            published_on=item.date.isoformat(),
            url=item.page_url,
            copied_at=(item.text_read_at or agency.copied_at).isoformat(),
        )

    async def close(self) -> None:
        return None
