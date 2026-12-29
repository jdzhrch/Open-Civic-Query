"""What the readers of live sites share: one paced, fixed-host way to ask for a page, and the
time that one part of a list may take."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from opencivicquery import __version__
from opencivicquery.documents.types import Document, Listed, NotFound
from opencivicquery.sources import sfgovtv
from opencivicquery.sources.base import SourceError, SourceQueryError
from opencivicquery.sources.http import FixedHostClient

NAME = f"OpenCivicQuery/{__version__}"
"""The name that every reader gives."""
MAX_BYTES = 64 * 1024 * 1024
"""The largest attachments seen are packets of 37 MB."""
PART_SECONDS = 15.0
LONGEST_WAIT = 20.0
"""A request that would wait longer than this for its turn is refused instead."""
PAUSE_AFTER_429 = 60.0


def busy(site: str) -> SourceQueryError:
    return SourceQueryError(
        f"{site} is being read for others right now. Try again shortly.", code="SOURCE_BUSY"
    )


def changed(message: str) -> SourceQueryError:
    """A site answered with something that this server cannot read as expected."""
    return SourceQueryError(
        f"{message} Its pages may have changed, so open the original site instead.",
        code="SOURCE_ERROR",
    )


def is_page(body: bytes) -> bool:
    """Whether a web page came. In place of a file it is an error page, whatever its status."""
    return body[:1024].lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<")


def pdf_only(answer: Answer, site: str) -> Answer:
    if b"%PDF-" not in answer.body[:1024]:
        raise not_the_file(site)
    return answer


def not_the_file(site: str) -> SourceQueryError:
    return SourceQueryError(
        f"{site} sent something else in place of the document. Try again later.",
        code="SOURCE_UNAVAILABLE",
    )


def said(error: Exception) -> str:
    """The error as a sentence."""
    message = error.public_message if isinstance(error, SourceQueryError) else str(error)
    return f"{message.rstrip('.')}."


def iso_day(year: str, month: str, day: str) -> str:
    """YYYY-MM-DD, or "" when there is no such day. A year of two digits is one of this century."""
    try:
        return date(int(year) + (2000 if len(year) == 2 else 0), int(month), int(day)).isoformat()
    except ValueError:
        return ""


class _Lane:
    """The turns at one host, the same for every reader in this process."""

    def __init__(self) -> None:
        self.next = 0.0
        self.paused_until = 0.0

    async def turn(self, site: str, pause: float, seconds: float) -> None:
        now = time.monotonic()
        self.check(site)
        start = max(now, self.next)
        if start - now > min(seconds, LONGEST_WAIT):
            raise busy(site)
        self.next = start + pause
        if start > now:
            await asyncio.sleep(start - now)
            # The site may have asked for a pause since.
            self.check(site)

    def check(self, site: str) -> None:
        if time.monotonic() < self.paused_until:
            raise _slow_down(site)

    def rest(self) -> None:
        self.paused_until = time.monotonic() + PAUSE_AFTER_429


_LANES: dict[str, _Lane] = {}


def _slow_down(site: str) -> SourceQueryError:
    return SourceQueryError(
        f"{site} asked this server to slow down. Try again in a minute.",
        code="SOURCE_RATE_LIMITED",
        http_status=429,
    )


async def take_turn(host: str, site: str, *, pause: float, seconds: float) -> None:
    """Wait until this process may ask the host again, or refuse when that takes too long."""
    await _LANES.setdefault(host, _Lane()).turn(site, pause, seconds)


@dataclass(frozen=True)
class Answer:
    body: bytes
    content_type: str
    headers: httpx.Headers

    def text(self) -> str:
        return self.body.decode("utf-8", "replace")


class Site:
    """Asks the hosts of one reader, never another one, and never follows a redirect."""

    def __init__(
        self,
        hosts: frozenset[str],
        client: httpx.AsyncClient | None,
        *,
        shared_turn: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        """shared_turn: waits for a turn that other tools take as well."""
        self._hosts = hosts
        self._shared_turn = shared_turn
        self._http = FixedHostClient(
            source_name="site", client=client, max_response_bytes=MAX_BYTES, user_agent=NAME
        )

    async def get(
        self,
        url: str,
        *,
        form: dict[str, str] | None = None,
        seconds: float | None = None,
        pause: float = 1.0,
        gone: str = "",
    ) -> Answer:
        """The answer to one request. seconds: what is left for it, the wait for its turn
        included. gone: where the site redirects a request for something it does not have."""
        host = urlsplit(url).netloc
        if host not in self._hosts:
            raise SourceError(f"{host} is not a host of this reader")
        left = LONGEST_WAIT if seconds is None else seconds
        sent = False

        async def ask() -> Answer:
            nonlocal sent
            sent = True
            return await self._ask(url, host, form, gone)

        try:
            async with asyncio.timeout(seconds):
                if host == sfgovtv.SFGOVTV_HOST:
                    # The older tools read this host as well, and take turns with this one.
                    run: Callable[[], Awaitable[Any]] = ask
                    return await sfgovtv._PACING.prepare(host, {}, run).run()
                await take_turn(host, host, pause=pause, seconds=left)
                if self._shared_turn is not None:
                    try:
                        async with asyncio.timeout(left):
                            await self._shared_turn()
                    except TimeoutError as error:
                        raise busy(host) from error
                    _LANES[host].check(host)
                try:
                    return await ask()
                except SourceQueryError as error:
                    if error.http_status == 429:
                        _LANES[host].rest()
                        raise _slow_down(host) from error
                    raise
        except TimeoutError as error:
            if not sent:
                raise busy(host) from error
            raise SourceQueryError(
                f"{host} did not answer in time. Try again.", code="SOURCE_TIMEOUT"
            ) from error

    async def _ask(self, url: str, host: str, form: dict[str, str] | None, gone: str) -> Answer:
        try:
            status, headers, body = await self._http.send_with_headers(
                "GET" if form is None else "POST", url, form_body=form, headers={"Accept": "*/*"}
            )
        except SourceQueryError as error:
            raise SourceQueryError(
                f"{host} did not answer in time. Try again.", code=error.code
            ) from error
        except SourceError as error:
            raise SourceQueryError(
                f"{host} could not be read. Try again later.", code="SOURCE_UNAVAILABLE"
            ) from error
        if status == 200:
            return Answer(body, headers.get("content-type", ""), headers)
        try:
            target = urlsplit(urljoin(url, headers.get("location", "")))
        except ValueError:
            target = urlsplit("")  # The site sent no address that can be read.
        if status in {404, 410} or (
            gone and 300 <= status < 400 and (target.netloc, target.path) == (host, gone)
        ):
            raise not_there(host, http_status=status)
        raise SourceQueryError(
            f"{host} answered HTTP {status}. Try again later.",
            code="SOURCE_UNAVAILABLE",
            http_status=status,
        )

    async def close(self) -> None:
        await self._http.close()


class Part:
    """The time that one part of a list has."""

    def __init__(self) -> None:
        self._ends = time.monotonic() + PART_SECONDS

    def left(self) -> float:
        return max(0.0, self._ends - time.monotonic())

    async def of[Unit](
        self,
        units: Sequence[Unit],
        cursor: int,
        read: Callable[[Unit], Awaitable[tuple[list[Document], list[str]]]],
        *,
        name: Callable[[Unit], str],
        each: float,
    ) -> Listed:
        """Read one unit after another from the cursor on, as long as another one, which takes
        `each` seconds, still fits. A unit that fails is a gap, and one that only came too late
        is where the next part begins."""
        documents: dict[str, Document] = {}
        gaps: list[str] = []
        failed: SourceError | None = None
        succeeded = False
        if self.left() < each:
            raise SourceQueryError("The site is slow right now. Try again.", code="SOURCE_TIMEOUT")
        for number in range(cursor, len(units)):
            first = number == cursor
            if not first and self.left() < each:
                return Listed(list(documents.values()), number, tuple(gaps))
            try:
                found, missing = await read(units[number])
            except SourceError as error:
                code = getattr(error, "code", "")
                if code in {"SOURCE_BUSY", "SOURCE_RATE_LIMITED", "SOURCE_TIMEOUT"} and not first:
                    return Listed(list(documents.values()), number, tuple(gaps))
                if code in {"SOURCE_BUSY", "SOURCE_RATE_LIMITED"}:
                    raise
                failed = error
                gaps.append(f"{name(units[number])} failed. {said(error)}")
                continue
            succeeded = True
            documents.update((one.key, one) for one in found)
            gaps += missing
        if failed is not None and not succeeded and cursor == 0:
            raise failed
        return Listed(list(documents.values()), None, tuple(gaps))


def cursor_within(cursor: int, length: int) -> int:
    if not 0 <= cursor <= length:
        raise SourceQueryError(
            "Give the cursor from next_query_args unchanged.",
            code="INVALID_QUERY_ARGUMENT",
            argument="cursor",
        )
    return cursor


def not_there(site: str, *, http_status: int | None = 404) -> NotFound:
    return NotFound(
        f"{site} does not have this document, or no longer. Call list_civic_documents again and "
        "take a document_id from there.",
        http_status=http_status,
    )


def not_ours() -> SourceQueryError:
    return SourceQueryError(
        "Give a document_id exactly as list_civic_documents returned it.",
        code="INVALID_QUERY_ARGUMENT",
        argument="document_id",
    )


def phrases(words: Sequence[str]) -> list[str]:
    """Each phrase in quotation marks, so that no part of it acts as search syntax."""
    clean = (" ".join(word.replace('"', " ").replace("\\", " ").split()) for word in words)
    found = [f'"{phrase}"' for phrase in dict.fromkeys(clean) if phrase]
    if not found:
        raise SourceQueryError(
            "Give at least one phrase to look for in words.",
            code="INVALID_QUERY_ARGUMENT",
            argument="words",
        )
    return found
