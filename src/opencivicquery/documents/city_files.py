"""The PDFs that San Francisco's website lists, as text in the daily copy.

`opencivicquery sfgov-copy` runs once a day on a maintainer's computer. After the agencies' pages
it reads the list pages of the sources with `reader: city_copy`, downloads each PDF it has not
stored yet, and writes the words of each as one object beside the copy. The index names what the
list pages held and which of it is stored. The server answers from these objects.

The index is the only list of them. It is written again after every document: a run that stops
halfway goes on from there the next day. A text that is stored stays in the index when its page
no longer lists the file.
"""

from __future__ import annotations

import asyncio
import gzip
import io
import json
import os
import re
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Annotated, Any, Literal, Protocol
from urllib.parse import urljoin, urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from opencivicquery import __version__
from opencivicquery.documents.types import DocumentSource, DocumentText, NoText, NotFound, Raw
from opencivicquery.sources.base import SourceError, SourceQueryError
from opencivicquery.sources.http import FixedHostClient

SITE = "https://www.sf.gov"
FILES = "https://media.api.sf.gov/documents/"
FILE_HOSTS = frozenset({"www.sf.gov", "sf.gov", "media.api.sf.gov", "api.sf.gov"})
# checked 2026-12-29: the list pages link /documents/<id>/<name> on www.sf.gov, and the file of
# that name stands under FILES.

PREFIX = "sfgov-copy/documents/"
INDEX_OBJECT = f"{PREFIX}index.json.gz"
FIRST_DAY = date(2026, 1, 1)
"""Files with an earlier day are not copied."""

NAME = r"[A-Za-z0-9_][A-Za-z0-9._-]{0,195}\.[Pp][Dd][Ff]"
"""A file name. It becomes part of an address, of an object name, and of a document_id."""

MAX_PAGE_BYTES = 4 * 1024 * 1024
MAX_FILE_BYTES = 100 * 1024 * 1024
# Our own bounds. Checked 2026-12-29: a list page came to about 220 KB, a newsletter to about 6 MB.
MAX_STORED_BYTES = 8 * 1024 * 1024
MAX_UNPACKED_BYTES = 40 * 1024 * 1024
# Our own bounds on one stored object, so a damaged one cannot exhaust a small server.
MAX_FAILURES_IN_A_ROW = 5
# Our own bound: one file that cannot be read is tried again the next day, but five in a row mean
# that the site stopped answering.

_MONTHS = (
    *("January", "February", "March", "April", "May", "June"),
    *("July", "August", "September", "October", "November", "December"),
)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CityFile(_Strict):
    name: str = Field(pattern=f"^{NAME}$")
    day: Annotated[str, Field(pattern=r"^(\d{4}-\d\d-\d\d)?$")]
    title: str
    published_by: str
    state: Literal["stored", "no_text", "waiting"] = "waiting"
    """no_text: a scan. waiting: listed, and not read yet or not readable so far."""


class CityFiles(_Strict):
    read_at: datetime
    """When a list page of the source was last read."""
    files: list[CityFile]
    """Newest first."""
    gaps: list[str] = []
    """What could not be listed at the last read, one sentence each."""
    older: int = 0
    """How many files on the list pages are left out because they are older than FIRST_DAY."""


class CityIndex(_Strict):
    format: Literal[1] = 1
    """An index of another format is refused, and the next run reads everything again. Raise it
    when the way a PDF becomes text gets better."""
    sources: dict[str, CityFiles] = {}


class FileStore(Protocol):
    """Named objects in the place where the server keeps its snapshots."""

    async def read(self, name: str) -> bytes | None: ...

    async def write(self, name: str, data: bytes) -> None: ...


def _may_write(name: str) -> None:
    """The copy that the older tools answer from lies next door. Nothing here may touch it."""
    if not name.startswith(PREFIX):
        raise SourceError("The city's files are written under their own prefix only")


class LocalFiles:
    def __init__(self, root: Path) -> None:
        self._root = root.expanduser().resolve()

    async def read(self, name: str) -> bytes | None:
        def load() -> bytes | None:
            try:
                return (self._root / name).read_bytes()
            except FileNotFoundError:
                return None

        return await asyncio.to_thread(load)

    async def write(self, name: str, data: bytes) -> None:
        _may_write(name)

        def save() -> None:
            path = self._root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            partial = path.with_name(path.name + ".partial")
            partial.write_bytes(data)
            os.replace(partial, path)

        await asyncio.to_thread(save)


class BucketFiles:
    def __init__(self, bucket_name: str, *, client: Any = None) -> None:
        from google.cloud import storage

        if not bucket_name or "/" in bucket_name:
            raise SourceError("Invalid bucket name for the city's files")
        self._bucket = (client or storage.Client()).bucket(bucket_name)

    async def read(self, name: str) -> bytes | None:
        from google.api_core.exceptions import Forbidden, NotFound

        try:
            return await asyncio.to_thread(self._bucket.blob(name).download_as_bytes)
        except (NotFound, Forbidden):
            # To a key that may not list, the storage answers 403 for an object that is missing.
            return None

    async def write(self, name: str, data: bytes) -> None:
        _may_write(name)
        await asyncio.to_thread(
            self._bucket.blob(name).upload_from_string, data, content_type="application/gzip"
        )


def file_store(
    *, backend: str, path: Path | None, bucket: str | None, client: Any = None
) -> FileStore:
    """The store that sits in the same place as the server's snapshots."""
    if backend == "gcs":
        return BucketFiles(bucket or "", client=client)
    if path is None:
        raise SourceError("A folder is required for the city's files")
    return LocalFiles(path)


def text_object(source: str, name: str) -> str:
    return f"{PREFIX}{source}/{name}.json.gz"


def pack(value: Mapping[str, Any]) -> bytes:
    return gzip.compress(json.dumps(value).encode("utf-8"), mtime=0)


def unpack(data: bytes) -> Any:
    if len(data) > MAX_STORED_BYTES:
        raise SourceError("A stored city file is larger than this server reads")
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as packed:
            raw = packed.read(MAX_UNPACKED_BYTES + 1)
        if len(raw) > MAX_UNPACKED_BYTES:
            raise SourceError("A stored city file is larger than this server reads")
        return json.loads(raw)
    except (OSError, EOFError, ValueError) as exc:
        raise SourceError("A stored city file could not be unpacked") from exc


def decode_index(data: bytes) -> CityIndex:
    try:
        return CityIndex.model_validate(unpack(data))
    except ValidationError as exc:
        raise SourceError("The index of the city's files is not in the expected form") from exc


# The daily read


class CityWeb:
    """GET on the two city hosts, at most one request a second."""

    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        pause: float = 1.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client or httpx.AsyncClient(timeout=60.0, follow_redirects=False)
        self._owns_client = client is None
        name = f"OpenCivicQuery/{__version__}"
        self._pages = FixedHostClient(
            source_name="www.sf.gov",
            client=self._client,
            max_response_bytes=MAX_PAGE_BYTES,
            user_agent=name,
        )
        self._files = FixedHostClient(
            source_name="media.api.sf.gov",
            client=self._client,
            max_response_bytes=MAX_FILE_BYTES,
            user_agent=name,
        )
        self._pause = pause
        self._sleep = sleep
        self._next = 0.0
        self.requests_sent = 0

    async def _get(self, http: FixedHostClient, url: str, accept: str) -> Raw:
        await self._sleep(max(0.0, self._next - time.monotonic()))
        self.requests_sent += 1
        try:
            status, headers, body = await http.send_with_headers(
                "GET", url, headers={"Accept": accept}
            )
        finally:
            self._next = time.monotonic() + self._pause
        if status in {404, 410}:
            raise NotFound(f"{http.source_name} answered {status}", http_status=status)
        if status != 200:
            raise SourceQueryError(
                f"{http.source_name} answered {status}",
                code="SOURCE_RATE_LIMITED" if status == 429 else "SOURCE_UNAVAILABLE",
                http_status=status,
            )
        return Raw(body=body, content_type=headers.get("content-type", ""), url=url)

    async def page(self, path: str) -> str:
        raw = await self._get(self._pages, SITE + path, "text/html")
        return raw.body.decode("utf-8", "replace")

    async def file(self, name: str) -> Raw:
        raw = await self._get(self._files, FILES + name, "application/pdf")
        if not raw.body.startswith(b"%PDF-"):
            raise SourceError("media.api.sf.gov sent something else than a PDF")
        return raw

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()


class _Links(HTMLParser):
    """Each link of a page with the words on it."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, list[str]]] = []
        self._open = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._open = True
            self.links.append((dict(attrs).get("href") or "", []))

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._open = False

    def handle_data(self, data: str) -> None:
        if self._open:
            self.links[-1][1].append(data)


def _day(year: str, month: int, day: str) -> str:
    try:
        return date(int(year) + (2000 if len(year) == 2 else 0), month, int(day)).isoformat()
    except ValueError:
        return ""


def day_of(label: str, name: str) -> str:
    """The day in the words of a link, "December 7, 2026" or "12/07/2026", or else the mailing
    day in a newsletter's file name, "bos-d02-newsletter122126.pdf". The words on a newsletter's
    link leave out the year, and the year above it on the page is sometimes wrong. Six digits
    inside a longer number are no day."""
    if named := re.search(rf"\b({'|'.join(_MONTHS)})\s+(\d{{1,2}}),?\s+(\d{{4}})\b", label):
        return _day(named[3], _MONTHS.index(named[1]) + 1, named[2])
    numbers = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4}|\d\d)\b", label) or re.search(
        r"(?<!\d)(\d\d)(\d\d)(\d\d)(?!\d)", name
    )
    return _day(numbers[3], int(numbers[1]), numbers[2]) if numbers else ""


def list_pages(source: DocumentSource) -> list[tuple[str, str]]:
    """Who publishes on each list page of a source, and the page's path."""
    settings = source.settings
    return [
        (settings["published_by"].format(n=n), path.format(n=n))
        for n in settings.get("n", [""])
        for path in settings["pages"]
    ]


def files_on(markup: str, publisher: str, path: str) -> tuple[list[CityFile], list[str]]:
    """The PDFs that a list page links, and a sentence for each link that is left out."""
    parser = _Links()
    parser.feed(markup)
    parser.close()
    files, gaps = [], []
    for href, words in parser.links:
        if "/documents/" not in href:
            continue
        label = " ".join("".join(words).split())
        try:
            address = urlsplit(urljoin(SITE + path, href))
            host = address.hostname
        except ValueError:
            address, host = urlsplit(""), None
        name = address.path.split("/")[-1]
        if host not in FILE_HOSTS or not re.fullmatch(NAME, name):
            gaps.append(f"{publisher}: “{label or name or href}” is not a PDF on SF.gov.")
            continue
        day = day_of(label, name)
        if not day:
            gaps.append(f"{publisher}: “{label or name}” has no date on the page.")
        title = f"{publisher}: {label or name}"
        files.append(CityFile(name=name, day=day, title=title, published_by=publisher))
    if not files:
        raise SourceError("the page lists no PDFs")
    return files, gaps


async def _list(
    source: DocumentSource, previous: CityFiles | None, web: CityWeb, now: Callable[[], datetime]
) -> CityFiles:
    """What the source's pages list today, and what is stored from before. A page that cannot be
    read keeps all its earlier files."""
    before = {file.name: file for file in previous.files} if previous else {}
    found: dict[str, CityFile] = {}
    gaps: list[str] = []
    unread: set[str] = set()
    read_one = False
    for publisher, path in list_pages(source):
        try:
            files, left_out = files_on(await web.page(path), publisher, path)
        except SourceError as exc:
            if getattr(exc, "code", None) == "SOURCE_RATE_LIMITED":
                raise
            unread.add(publisher)
            gaps.append(f"{publisher}: {str(exc).rstrip('.')}.")
            continue
        read_one = True
        gaps += left_out
        for file in files:
            if file.name in before:
                file.state = before[file.name].state
            found.setdefault(file.name, file)
    if not read_one:
        raise SourceError(" ".join(gaps))
    kept = [
        file
        for file in found.values()
        if not file.day or file.day >= FIRST_DAY.isoformat() or file.state != "waiting"
    ]
    older = len(found) - len(kept)
    kept += [
        file
        for file in before.values()
        if file.name not in found and (file.state != "waiting" or file.published_by in unread)
    ]
    kept.sort(key=lambda file: (file.day, file.name), reverse=True)
    return CityFiles(read_at=now(), files=kept, gaps=gaps, older=older)


async def read_index(store: FileStore) -> CityIndex:
    """The index of the last run, or an empty one where there is none that can be used."""
    data = await store.read(INDEX_OBJECT)
    if data is None:
        return CityIndex()
    try:
        return decode_index(data)
    except SourceError as exc:
        print(f"The index of the city's files could not be read ({exc}); this run starts over.")
        return CityIndex()


async def plan_files(
    sources: Sequence[DocumentSource], store: FileStore, web: CityWeb
) -> list[dict[str, Any]]:
    """Count what a run would download. Reads the list pages and writes nothing."""
    index = await read_index(store)
    rows = []
    for source in sources:
        read = await _list(source, index.sources.get(source.key), web, lambda: datetime.now(UTC))
        waiting = sum(file.state == "waiting" for file in read.files)
        rows.append({"source": source.name, "files": len(read.files), "to_download": waiting})
    return rows


async def sync_files(
    sources: Sequence[DocumentSource],
    store: FileStore,
    web: CityWeb,
    extract: Callable[[Raw], DocumentText],
    *,
    sample: int | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> bool:
    """Bring the files of each source up to date and print what happened. False when a file or a
    whole list could not be read. One list page that cannot be read, or a file that the site lists
    and does not have, is a gap of its source and no failure. Ends early when the site stops
    answering or asks to slow down."""
    index = await read_index(store)
    good = True

    async def save() -> None:
        await store.write(INDEX_OBJECT, pack(index.model_dump(mode="json")))

    for source in sources:
        try:
            read = await _list(source, index.sources.get(source.key), web, now)
        except SourceError as exc:
            print(f"{source.name}: the list could not be read; {exc}")
            good = False
            if getattr(exc, "code", None) == "SOURCE_RATE_LIMITED":
                break
            continue
        index.sources[source.key] = read
        await save()
        for gap in read.gaps:
            print(f"{source.name}: {gap}")
        stored = failed = in_a_row = 0
        stopped = False
        for file in [file for file in read.files if file.state == "waiting"][:sample]:
            unanswered = True
            try:
                raw = await web.file(file.name)
                unanswered = False
                text = await asyncio.to_thread(extract, raw)
            except NoText:
                file.state = "no_text"
            except NotFound as exc:
                print(f"{source.name}: {file.name}: {exc}")
                in_a_row = 0
                continue
            except Exception as exc:
                # Whatever is wrong with one PDF, the others still have their turn.
                print(f"{source.name}: {file.name}: {exc or type(exc).__name__}")
                failed += 1
                in_a_row = in_a_row + 1 if unanswered else 0
                limited = getattr(exc, "code", None) == "SOURCE_RATE_LIMITED"
                if limited or in_a_row >= MAX_FAILURES_IN_A_ROW:
                    stopped = True
                    break
                continue
            else:
                text = replace(text, copied_at=now().isoformat())
                await store.write(text_object(source.key, file.name), pack(text.to_json()))
                file.state = "stored"
                stored += 1
            in_a_row = 0
            await save()
        states = [file.state for file in read.files]
        print(
            f"{source.name}: {len(states)} files in the index, {stored} new; in the copy "
            f"{states.count('stored')}, scans without words {states.count('no_text')}, "
            f"not copied yet {states.count('waiting')}"
        )
        good = good and not failed
        if stopped:
            print("The site stopped answering, so the run ends here. The next one goes on.")
            break
    print(f"Requests sent for the files: {web.requests_sent}")
    return good
