"""Federal court opinions on GovInfo that contain a phrase. The search goes through the API that
sources/govinfo.py uses, the opinion itself comes from the public site."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence
from datetime import date

import httpx

from opencivicquery.documents.readers.site import (
    Part,
    Site,
    cursor_within,
    not_ours,
    pdf_only,
    phrases,
    said,
    take_turn,
)
from opencivicquery.documents.types import Document, DocumentSource, Listed, Raw
from opencivicquery.sources.base import SourceError, SourceQueryError
from opencivicquery.sources.govinfo import COLLECTION, COURTS, GOVINFO_HOST, GovInfo

MOST = 1000
"""The most that the search service gives in one answer."""

_SITE = "www.govinfo.gov"
_LOCATOR = re.compile(r"(USCOURTS-[A-Za-z0-9]+-[A-Za-z0-9_][A-Za-z0-9_.-]*)-[0-9]{1,4}")


class CourtOpinionsReader:
    hosts = frozenset({GOVINFO_HOST, _SITE})

    def __init__(
        self, client: httpx.AsyncClient | None = None, *, api_key: str | None = None
    ) -> None:
        self._site = Site(frozenset({_SITE}), client)
        self._key = bool(api_key and api_key.strip())
        self._search = GovInfo(api_key=api_key, client=client)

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
        if not self._key:
            raise SourceQueryError(
                "This server has no GovInfo API key configured.", code="SOURCE_NOT_CONFIGURED"
            )
        body = {
            "offsetMark": "*",
            "pageSize": MOST,
            "query": (
                f"collection:({COLLECTION}) and publishdate:range({since},{until}) "
                f"and ({' or '.join(phrases(words))})"
            ),
            "sorts": [{"field": "publishdate", "sortOrder": "DESC"}],
        }
        part = Part()
        await take_turn(GOVINFO_HOST, "GovInfo", pause=1.0, seconds=part.left())
        try:
            async with asyncio.timeout(part.left()):
                count, rows = self._search._rows(await self._search._post(body), MOST, None)
        except TimeoutError as error:
            raise SourceQueryError(
                "GovInfo did not answer in time. Try again.", code="SOURCE_TIMEOUT"
            ) from error
        except SourceQueryError:
            raise
        except SourceError as error:
            raise SourceQueryError(
                f"{said(error)} Try again later.", code="SOURCE_ERROR"
            ) from error
        documents = [
            Document(
                key=row["granuleId"],
                locator=row["granuleId"],
                url=row["pdf_url"],
                title=row["title"] or row["case_number"],
                published_by=COURTS.get(row["court_code"], row["court_code"]),
                date=(row["dateIssued"] or "")[:10],
            )
            for row in rows
        ]
        gaps = (
            (f"GovInfo counts {count} opinions and gave the latest {len(rows)}.",)
            if count > len(rows)
            else ()
        )
        return Listed(documents, gaps=gaps)

    async def fetch(self, source: DocumentSource, locator: str) -> Raw:
        match = _LOCATOR.fullmatch(locator)
        if match is None:
            raise not_ours()
        url = f"https://{_SITE}/content/pkg/{match[1]}/pdf/{locator}.pdf"
        # The site sends a request for an opinion that it does not have to /error.
        answer = await self._site.get(url, gone="/error")
        pdf_only(answer, _SITE)
        return Raw(answer.body, answer.content_type, url)

    async def close(self) -> None:
        await self._search.close()
        await self._site.close()
