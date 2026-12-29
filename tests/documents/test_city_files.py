"""The daily job's part: the list pages, the downloads, what is stored, and what survives."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest

from opencivicquery.documents import city_files
from opencivicquery.documents.city_files import (
    INDEX_OBJECT,
    BucketFiles,
    CityIndex,
    CityWeb,
    LocalFiles,
    day_of,
    decode_index,
    files_on,
    pack,
    plan_files,
    sync_files,
    text_object,
    unpack,
)
from opencivicquery.documents.types import (
    DocumentSource,
    DocumentText,
    NoText,
    Publisher,
    Raw,
)
from opencivicquery.sources.base import SourceError
from opencivicquery.sources.sfgov_copy import COPY_OBJECT

NOW = datetime(2026, 12, 29, 13, 30, tzinfo=UTC)
LATER = datetime(2026, 12, 30, 13, 30, tzinfo=UTC)

ANALYST = DocumentSource(
    key="analyst",
    area="san_francisco",
    name="Budget and Legislative Analyst reports",
    publisher=Publisher.GOVERNMENT,
    site="SF.gov",
    kind="report",
    reader="city_copy",
    checked_on=date(2026, 12, 29),
    settings={
        "published_by": "Budget and Legislative Analyst",
        "pages": ["/budget-and-legislative-analyst-bla"],
    },
)
NEWSLETTERS = DocumentSource(
    key="newsletters",
    area="san_francisco",
    name="Supervisors’ newsletters",
    publisher=Publisher.GOVERNMENT,
    site="SF.gov",
    kind="newsletter",
    reader="city_copy",
    checked_on=date(2026, 12, 29),
    settings={
        "published_by": "District {n} supervisor",
        "pages": ["/district-{n}-newsletters"],
        "n": [1, 2, 3, 6],
    },
)


def item(number: int, name: str, label: str) -> str:
    """A list entry in the markup of the live pages of 2026-12-29."""
    return (
        f'<li class="mb-12" data-block-key="k{number}"><a class="cursor-pointer text-primary600" '
        f'data-id="{number}" data-linktype="document" href="/documents/{number}/{name}">{label}'
        "</a></li>"
    )


def listing(*items: str) -> str:
    return f'<html><body><a href="/topics">Topics</a><ul>{"".join(items)}</ul></body></html>'


PAGES = {
    "/budget-and-legislative-analyst-bla": listing(
        item(71920, "BLA.Pharmacy_Closures.120726.pdf", "December 7, 2026 - Pharmacy Closures"),
        item(55582, "Policy_Analysis_Housing_Incentives.pdf", "May 5, 2026 - Housing"),
    ),
    "/district-1-newsletters": listing(
        item(65081, "bos-d01-newsletter102826.pdf", "10/28 - Your Vote is Your Voice"),
    ),
    "/district-2-newsletters": listing(
        item(73441, "bos-d02-newsletter122126.pdf", "12/21 (PDF)"),
        item(54759, "bos-d02-newsletter041726.pdf", "04/17 (PDF)"),
    ),
    "/district-3-newsletters": listing(),
}
ALL = {
    "BLA.Pharmacy_Closures.120726.pdf",
    "Policy_Analysis_Housing_Incentives.pdf",
    "bos-d01-newsletter102826.pdf",
    "bos-d02-newsletter122126.pdf",
    "bos-d02-newsletter041726.pdf",
}
SCAN = "bos-d02-newsletter041726.pdf"

Answer = Callable[[httpx.Request], httpx.Response | None]


class City:
    """The two city hosts. Anything else fails the test."""

    def __init__(self, pages: dict[str, str] | None = None, override: Answer | None = None):
        self.pages = dict(PAGES if pages is None else pages)
        self.override = override
        self.requests: list[httpx.Request] = []

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.method == "GET" and request.url.scheme == "https"
        if self.override and (special := self.override(request)):
            return special
        if request.url.host == "www.sf.gov":
            page = self.pages.get(request.url.path)
            return httpx.Response(200, text=page) if page else httpx.Response(404)
        assert request.url.host == "media.api.sf.gov"
        name = request.url.path.removeprefix("/documents/")
        return httpx.Response(200, content=b"%PDF-1.7 " + name.encode())

    def web(self) -> CityWeb:
        client = httpx.AsyncClient(transport=httpx.MockTransport(self.answer))
        return CityWeb(client, pause=0)

    @property
    def downloads(self) -> list[str]:
        return [
            request.url.path.split("/")[-1]
            for request in self.requests
            if request.url.host == "media.api.sf.gov"
        ]


def extract(raw: Raw) -> DocumentText:
    name = raw.body.removeprefix(b"%PDF-1.7 ").decode()
    if name == SCAN:
        raise NoText("a scan")
    return DocumentText(text=f"The words of {name}", marked_by="page")


async def run(store, city: City, sources=(ANALYST, NEWSLETTERS), now=NOW, **more) -> bool:
    return await sync_files(sources, store, city.web(), extract, now=lambda: now, **more)


async def index_of(store) -> CityIndex:
    data = await store.read(INDEX_OBJECT)
    assert data is not None
    return decode_index(data)


def states(index: CityIndex) -> dict[str, str]:
    return {file.name: file.state for held in index.sources.values() for file in held.files}


@pytest.mark.parametrize(
    ("label", "name", "day"),
    [
        ("December 7, 2026 - Pharmacies", "BLA.Pharmacy_Closures.120726.pdf", "2026-12-07"),
        ("May 5, 2026 - Housing", "Policy_Analysis_Housing_Incentives.pdf", "2026-05-05"),
        ("12/21 (PDF)", "bos-d02-newsletter122126.pdf", "2026-12-21"),
        ("08/04 - Outside Lands", "bos-d01-newsletter080526.pdf", "2026-08-05"),
        ("05/04", "bos-d05-newsletter050426_KbZiX9m.pdf", "2026-05-04"),
        ("05/18 Town Hall", "bos-d04-newsletter051826townhall.pdf", "2026-05-18"),
        ("01/30 - PG&E Update", "Supervisor_Chan_013026_Newsletter_4ys4enX.pdf", "2026-01-30"),
        ("12/07/2026", "a.pdf", "2026-12-07"),
        ("February 30, 2026", "a.pdf", ""),
        ("Report", "Policy_993326.pdf", ""),
        ("January 12", "news-01122026.pdf", ""),
        ("", "20261221-news.pdf", ""),
        ("", "a.pdf", ""),
    ],
)
def test_the_day_of_a_file(label: str, name: str, day: str) -> None:
    assert day_of(label, name) == day


def test_links_that_are_no_pdf_of_the_city_are_named_and_never_requested() -> None:
    page = listing(
        item(1, "good_120126.pdf", "12/01"),
        '<a href="https://example.org/documents/evil_120126.pdf">Elsewhere</a>',
        '<a href="https://media.api.sf.gov/documents/direct_120226.PDF">12/02</a>',
        '<a href="/documents/2/..%2F..%2Fx.pdf">Odd</a>',
        '<a href="/documents/3/minutes.docx">Minutes</a>',
        '<a href="http://[broken/documents/x.pdf">Broken</a>',
        '<a href="/documents/4/undated.pdf"><span>No</span> <b>day</b></a>',
    )

    files, gaps = files_on(page, "District 1 supervisor", "/district-1-newsletters")

    assert [(file.name, file.day) for file in files] == [
        ("good_120126.pdf", "2026-12-01"),
        ("direct_120226.PDF", "2026-12-02"),
        ("undated.pdf", ""),
    ]
    assert files[2].title == "District 1 supervisor: No day"
    assert [gap.split(": ", 1)[1] for gap in gaps] == [
        "“Elsewhere” is not a PDF on SF.gov.",
        "“Odd” is not a PDF on SF.gov.",
        "“Minutes” is not a PDF on SF.gov.",
        "“Broken” is not a PDF on SF.gov.",
        "“No day” has no date on the page.",
    ]


@pytest.mark.asyncio
async def test_a_first_run_stores_every_text_and_names_the_gaps(tmp_path: Path) -> None:
    store, city = LocalFiles(tmp_path), City()

    assert await run(store, city)

    index = await index_of(store)
    assert states(index) == {name: "no_text" if name == SCAN else "stored" for name in ALL}
    held = index.sources["newsletters"]
    assert held.read_at == NOW
    assert [file.day for file in held.files] == ["2026-12-21", "2026-10-28", "2026-04-17"]
    assert held.files[0].title == "District 2 supervisor: 12/21 (PDF)"
    assert held.gaps == [
        "District 3 supervisor: the page lists no PDFs.",
        "District 6 supervisor: www.sf.gov answered 404.",
    ]
    data = await store.read(text_object("newsletters", "bos-d02-newsletter122126.pdf"))
    assert data is not None
    assert DocumentText.from_json(unpack(data)) == DocumentText(
        text="The words of bos-d02-newsletter122126.pdf",
        marked_by="page",
        copied_at=NOW.isoformat(),
    )
    assert {request.headers["user-agent"] for request in city.requests} == {"OpenCivicQuery/0.1.0"}
    assert not list(tmp_path.rglob("*.partial")) and not (tmp_path / COPY_OBJECT).exists()


@pytest.mark.asyncio
async def test_a_later_run_downloads_only_what_is_new(tmp_path: Path) -> None:
    store = LocalFiles(tmp_path)
    await run(store, City())
    pages = PAGES | {
        "/district-3-newsletters": listing(item(9, "bos-d03-newsletter122926.pdf", "12/29"))
    }
    city = City(pages)

    assert await run(store, city, now=LATER)

    assert city.downloads == ["bos-d03-newsletter122926.pdf"]
    index = await index_of(store)
    assert set(states(index)) == ALL | {"bos-d03-newsletter122926.pdf"}
    assert index.sources["analyst"].read_at == LATER


@pytest.mark.asyncio
async def test_a_run_cut_off_halfway_goes_on_the_next_day(tmp_path: Path) -> None:
    store = LocalFiles(tmp_path)

    def cut(request: httpx.Request) -> None:
        if request.url.path.endswith("bos-d01-newsletter102826.pdf"):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        await run(store, City(override=cut))
    city = City()

    assert await run(store, city)

    assert city.downloads == ["bos-d01-newsletter102826.pdf", SCAN]
    assert "waiting" not in states(await index_of(store)).values()


@pytest.mark.asyncio
async def test_one_bad_file_leaves_the_rest_standing_and_is_tried_again(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = LocalFiles(tmp_path)
    bad = "bos-d02-newsletter122126.pdf"

    def check(request: httpx.Request) -> httpx.Response | None:
        if request.url.path.endswith(bad):
            return httpx.Response(200, text="<html>Just a moment...</html>")
        return None

    assert not await run(store, City(override=check))
    assert states(await index_of(store))[bad] == "waiting"
    assert f"{bad}: media.api.sf.gov sent something else than a PDF" in capsys.readouterr().out

    city = City()
    assert await run(store, city)
    assert city.downloads == [bad]


@pytest.mark.asyncio
async def test_a_pdf_that_breaks_the_reader_does_not_stop_the_others(tmp_path: Path) -> None:
    store = LocalFiles(tmp_path)

    def fragile(raw: Raw) -> DocumentText:
        if b"122126" in raw.body:
            raise ZeroDivisionError
        return DocumentText(text="Words")

    assert not await sync_files([NEWSLETTERS], store, City().web(), fragile)

    found = states(await index_of(store))
    assert found.pop("bos-d02-newsletter122126.pdf") == "waiting"
    assert set(found.values()) == {"stored"}


@pytest.mark.asyncio
async def test_a_page_that_fails_keeps_its_earlier_files(tmp_path: Path) -> None:
    store = LocalFiles(tmp_path)
    await run(store, City())
    pages = PAGES | {"/district-2-newsletters": "<html>Just a moment...</html>"}
    del pages["/district-1-newsletters"]
    city = City(pages | {"/district-3-newsletters": listing(item(1, "x122826.pdf", "12/28"))})

    assert await run(store, city, now=LATER)

    held = (await index_of(store)).sources["newsletters"]
    assert {file.name for file in held.files} == {
        "x122826.pdf",
        "bos-d01-newsletter102826.pdf",
        "bos-d02-newsletter122126.pdf",
        SCAN,
    }
    assert city.downloads == ["x122826.pdf"]
    assert held.read_at == LATER and len(held.gaps) == 3


@pytest.mark.asyncio
async def test_a_source_that_fails_as_a_whole_keeps_its_files_and_their_date(
    tmp_path: Path,
) -> None:
    store = LocalFiles(tmp_path)
    await run(store, City())
    before = await index_of(store)

    assert not await run(store, City({}), now=LATER)

    assert await index_of(store) == before


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "asked"), [(429, 1), (403, 5), (302, 5)])
async def test_the_run_ends_when_the_site_stops_answering(
    tmp_path: Path, status: int, asked: int
) -> None:
    many = listing(*(item(n, f"n{n:02}_12{n:02}26.pdf", "x") for n in range(10, 20)))
    city = City(
        {**PAGES, "/district-1-newsletters": many},
        lambda request: httpx.Response(status) if request.url.host.startswith("media") else None,
    )

    assert not await run(LocalFiles(tmp_path), city, sources=[NEWSLETTERS, ANALYST])

    assert len(city.downloads) == asked
    assert city.requests[-1].url.host == "media.api.sf.gov"


@pytest.mark.asyncio
async def test_files_that_are_gone_do_not_end_the_run(tmp_path: Path) -> None:
    gone = [item(n, f"n{n:02}_12{n:02}26.pdf", "x") for n in range(10, 20)]
    last = item(1, "n01_120126.pdf", "x")
    city = City(
        {"/budget-and-legislative-analyst-bla": listing(*gone, last)},
        lambda request: httpx.Response(404) if "/n1" in request.url.path else None,
    )

    assert await run(LocalFiles(tmp_path), city, sources=[ANALYST])

    assert len(city.downloads) == 11
    found = states(await index_of(LocalFiles(tmp_path)))
    assert found.pop("n01_120126.pdf") == "stored" and set(found.values()) == {"waiting"}


@pytest.mark.asyncio
async def test_a_page_that_starts_a_new_year_loses_nothing_that_was_read(tmp_path: Path) -> None:
    store = LocalFiles(tmp_path)
    unread = "bos-d02-newsletter122126.pdf"
    await run(
        store,
        City(override=lambda r: httpx.Response(404) if r.url.path.endswith(unread) else None),
    )
    pages = PAGES | {"/district-2-newsletters": listing(item(9, "x010527.pdf", "01/05"))}
    city = City(pages)

    assert await run(store, city, now=LATER)

    held = states(await index_of(store))
    assert held["x010527.pdf"] == "stored" and held[SCAN] == "no_text"
    assert unread not in held and city.downloads == ["x010527.pdf"]
    pages["/district-2-newsletters"] = listing(item(9, "y010627.pdf", "01/06"))
    await run(store, City(pages))
    assert states(await index_of(store)) == {**held, "y010627.pdf": "stored"}


@pytest.mark.asyncio
async def test_a_slow_down_on_a_list_page_ends_the_run(tmp_path: Path) -> None:
    city = City(override=lambda request: httpx.Response(429))

    assert not await run(LocalFiles(tmp_path), city)

    assert len(city.requests) == 1 and not list(tmp_path.rglob("*.gz"))


@pytest.mark.asyncio
async def test_redirects_are_not_followed(tmp_path: Path) -> None:
    city = City(
        override=lambda request: httpx.Response(302, headers={"location": "https://example.org/"})
    )

    assert not await run(LocalFiles(tmp_path), city)

    assert {request.url.host for request in city.requests} == {"www.sf.gov"}


@pytest.mark.asyncio
async def test_files_from_before_the_first_day_are_counted_and_left_out(tmp_path: Path) -> None:
    page = listing(
        item(1, "new.pdf", "January 1, 2026 - New"),
        item(2, "old.pdf", "December 31, 2025 - Old"),
        item(3, "undated.pdf", "Undated"),
    )
    store, city = LocalFiles(tmp_path), City({"/budget-and-legislative-analyst-bla": page})

    await run(store, city, sources=[ANALYST])

    held = (await index_of(store)).sources["analyst"]
    assert [file.name for file in held.files] == ["new.pdf", "undated.pdf"] == city.downloads
    assert held.older == 1


@pytest.mark.asyncio
async def test_a_sample_leaves_the_rest_waiting_and_a_plan_writes_nothing(tmp_path: Path) -> None:
    store, city = LocalFiles(tmp_path), City()

    rows = await plan_files([ANALYST, NEWSLETTERS], store, city.web())

    assert [(row["files"], row["to_download"]) for row in rows] == [(2, 2), (3, 3)]
    assert not city.downloads and not list(tmp_path.rglob("*.gz"))

    await run(store, city, sample=1)
    assert sorted(states(await index_of(store)).values()) == ["stored"] * 2 + ["waiting"] * 3


@pytest.mark.asyncio
async def test_a_damaged_or_older_index_starts_over(tmp_path: Path) -> None:
    store = LocalFiles(tmp_path)
    for data in (b"damaged", pack({"format": 0, "sources": {}}), pack({"format": 1, "x": 1})):
        await store.write(INDEX_OBJECT, data)
        city = City()
        assert await run(store, city)
        assert set(city.downloads) == ALL


@pytest.mark.asyncio
async def test_requests_are_a_second_apart() -> None:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    client = httpx.AsyncClient(transport=httpx.MockTransport(City().answer))
    web = CityWeb(client, sleep=sleep)
    await web.page("/district-1-newsletters")
    await web.file("a.pdf")
    await web.file("b.pdf")

    assert waits[0] == 0 and all(0.9 < wait <= 1 for wait in waits[1:])


@pytest.mark.asyncio
async def test_nothing_is_written_outside_the_own_prefix(tmp_path: Path) -> None:
    for store in (LocalFiles(tmp_path), BucketFiles("b", client=Client({}))):
        with pytest.raises(SourceError):
            await store.write(COPY_OBJECT, b"x")
    assert not list(tmp_path.iterdir())


class Blob:
    def __init__(self, objects: dict[str, bytes], name: str) -> None:
        self.objects, self.name = objects, name

    def download_as_bytes(self) -> bytes:
        from google.api_core.exceptions import Forbidden

        if self.name not in self.objects:
            raise Forbidden("does not have storage.objects.list access")
        return self.objects[self.name]

    def upload_from_string(self, data: bytes, content_type: str) -> None:
        assert content_type == "application/gzip"
        self.objects[self.name] = data


class Client:
    """A bucket seen with a key that may not list: a missing object answers 403."""

    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects = objects

    def bucket(self, name: str) -> Client:
        return self

    def blob(self, name: str) -> Blob:
        return Blob(self.objects, name)


@pytest.mark.asyncio
async def test_a_key_that_may_not_list_is_enough() -> None:
    objects = {COPY_OBJECT: b"the copy"}
    store, city = BucketFiles("bucket", client=Client(objects)), City()

    assert await run(store, city)

    assert objects.pop(COPY_OBJECT) == b"the copy"
    assert len(objects) == 1 + len(ALL) - 1
    assert all(name.startswith("sfgov-copy/documents/") for name in objects)
    again = City()
    assert await run(store, again)
    assert again.downloads == []


@pytest.mark.asyncio
async def test_a_storage_failure_is_not_taken_for_an_empty_copy(tmp_path: Path) -> None:
    class Down(LocalFiles):
        async def read(self, name: str) -> bytes | None:
            raise ConnectionError("no network")

    city = City()
    with pytest.raises(ConnectionError):
        await run(Down(tmp_path), city)
    assert city.requests == []


def test_an_oversized_object_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(city_files, "MAX_UNPACKED_BYTES", 10)
    with pytest.raises(SourceError, match="larger"):
        unpack(pack({"text": "x" * 100}))
    with pytest.raises(SourceError, match="unpacked"):
        unpack(b"{}")
    assert json.dumps(unpack(pack({}))) == "{}"
