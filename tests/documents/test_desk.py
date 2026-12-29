"""Rows, gaps, limits and refusals of the two document tools, against readers that touch no site."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from opencivicquery.documents import desk as desk_module
from opencivicquery.documents.desk import DocumentDesk
from opencivicquery.documents.types import (
    Document,
    DocumentSource,
    DocumentText,
    Listed,
    Mark,
    NotFound,
    Publisher,
    Raw,
    TextLink,
)
from opencivicquery.models import Completeness
from opencivicquery.sources.base import Lookup, SourceError, SourceQueryError

FILLER = "The committee heard the report of the clerk and voted to continue the item. "


def source(key: str, area: str = "bay_city", **given: Any) -> DocumentSource:
    return DocumentSource(
        **{
            "key": key,
            "area": area,
            "name": f"The {key}",
            "publisher": Publisher.GOVERNMENT,
            "site": "Bay City",
            "kind": "report",
            "reader": "fake",
            "checked_on": date(2026, 12, 29),
            **given,
        }
    )


SOURCES = [
    source("reports", url="https://city.example.org/reports"),
    source("files", needs_words=True, has_attachments=True),
    source("club", publisher=Publisher.GROUP, whole_text=False, most_passages=2, why="Cited."),
    source("opinions", "national", publisher=Publisher.COURT, needs_words=True),
]


class FakeReader:
    hosts = frozenset({"example.org"})

    def __init__(self) -> None:
        self.asked: list[dict[str, Any]] = []
        self.listed = Listed([])
        self.fetched: dict[str, Raw | DocumentText | Exception] = {}
        self.fetches: list[str] = []
        self.closed = False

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
        self.asked.append(
            {
                "source": source.key,
                "since": since.isoformat(),
                "until": until.isoformat(),
                "words": list(words),
                "within": within,
                "cursor": cursor,
            }
        )
        return self.listed

    async def fetch(self, source: DocumentSource, locator: str) -> Raw | DocumentText:
        self.fetches.append(locator)
        got = self.fetched.get(locator, NotFound("The site does not have it."))
        if isinstance(got, Exception):
            raise got
        return got

    async def close(self) -> None:
        self.closed = True


@pytest.fixture
def reader() -> FakeReader:
    return FakeReader()


@pytest.fixture
def desk(reader: FakeReader) -> DocumentDesk:
    return DocumentDesk(SOURCES, {"fake": lambda: reader})


async def listed(desk: DocumentDesk, **arguments: Any) -> Lookup:
    return await desk.list(**{"place": "bay_city", **arguments}).run()


async def read(desk: DocumentDesk, document_id: str, **arguments: Any) -> Lookup:
    return await desk.read(document_id=document_id, **arguments).run()


def page(words: str, **given: Any) -> Raw:
    return Raw(words.encode(), "text/plain", "https://example.org/a", **given)


# Lists -------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_place_alone_shows_its_sources_and_then_the_national_ones(
    desk: DocumentDesk, reader: FakeReader
) -> None:
    found = await listed(desk, place="Bay City")
    rows = found.result.rows

    assert [row["source"] for row in rows] == ["reports", "files", "club", "opinions"]
    assert rows[2] == {
        "source": "club",
        "name": "The club",
        "area": "bay_city",
        "publisher": "group",
        "site": "Bay City",
        "kind": "report",
        "needs_words": False,
        "has_attachments": False,
        "whole_text": False,
        "most_passages": 2,
        "why": "Cited.",
        "url": "",
        "note": "",
        "checked_on": "2026-12-29",
    }
    assert found.result.completeness is Completeness.COMPLETE
    assert [row["source"] for row in (await listed(desk, place="national")).result.rows] == [
        "opinions"
    ]
    assert reader.asked == []


@pytest.mark.asyncio
async def test_a_row_carries_what_opens_the_document_again(
    desk: DocumentDesk, reader: FakeReader
) -> None:
    reader.listed = Listed(
        [
            Document(
                key="k1",
                locator="2026/a b",
                url="https://docs.example.org/a",
                title="Report A",
                published_by="Controller",
                date="2026-05-04",
            ),
            Document("k2", "2", "https://docs.example.org/b", "Letter B", whole_text=False),
        ]
    )
    found = await listed(desk, source="reports", since="2026-05-01", until="2026-05-31")

    assert found.result.rows[0] == {
        "document_id": "bay_city/reports/2026/a b",
        "key": "k1",
        "url": "https://docs.example.org/a",
        "title": "Report A",
        "published_by": "Controller",
        "author": "",
        "date": "2026-05-04",
        "ready": True,
        "whole_text": True,
        "has_attachments": False,
        "title_date": "",
        "introduced": "",
    }
    assert found.result.rows[1]["whole_text"] is False
    assert found.result.source_url == "https://city.example.org/reports"
    assert found.result.domain == "city.example.org"
    assert found.result.completeness is Completeness.COMPLETE
    assert found.facts["source"]["source"] == "reports"
    assert (found.facts["gaps"], found.facts["through"], found.facts["copied_at"]) == ([], "", "")
    assert any("without a date" in warning for warning in found.warnings)
    assert reader.asked[0]["since"] == "2026-05-01"


@pytest.mark.asyncio
async def test_what_is_missing_stands_in_the_answer(desk: DocumentDesk, reader: FakeReader) -> None:
    document = Document("k", "1", "https://example.org/1", "One", date="2026-05-04")
    reader.listed = Listed([document], None, ("District 3: no page.",), "2026-05-01", "2026-05-02")
    found = await listed(desk, source="reports")

    assert found.result.completeness is Completeness.LIMITED
    assert found.facts["gaps"] == ["District 3: no page."]
    assert (found.facts["through"], found.facts["copied_at"]) == ("2026-05-01", "2026-05-02")
    said = " ".join(found.warnings)
    assert "District 3" in said and "2026-05-01" in said and "2026-05-02" in said

    reader.listed = Listed([document], 7, ("District 3: no page.",))
    found = await listed(desk, source="reports", cursor=3)
    assert found.result.completeness is Completeness.TRUNCATED
    assert [asked["cursor"] for asked in reader.asked] == [0, 1]

    # The last part has no gap of its own, and the list has.
    reader.listed = Listed([document])
    found = await listed(desk, source="reports", cursor=found.result.next_query_args["cursor"])
    assert reader.asked[-1]["cursor"] == 7
    assert found.result.completeness is Completeness.LIMITED
    assert any("Earlier parts" in warning for warning in found.warnings)

    reader.listed = Listed([document], 7)
    found = await listed(desk, source="reports")
    reader.listed = Listed([document])
    found = await listed(desk, source="reports", cursor=found.result.next_query_args["cursor"])
    assert (found.result.completeness, found.warnings) == (Completeness.COMPLETE, [])

    reader.listed = Listed([], 3)
    with pytest.raises(SourceError):
        await listed(desk, source="reports", cursor=6)


@pytest.mark.parametrize(
    ("given", "until", "completeness"),
    [
        ({"through": "2026-12-04"}, "2026-12-20", Completeness.LIMITED),
        ({"through": "2026-12-04"}, "2026-12-04", Completeness.COMPLETE),
        ({"copied_at": "2026-12-10T13:30:00+00:00"}, "2026-12-20", Completeness.LIMITED),
        ({"copied_at": "2026-12-10T13:30:00+00:00"}, "2026-12-10", Completeness.COMPLETE),
    ],
)
@pytest.mark.asyncio
async def test_a_list_that_ends_before_the_range_is_not_complete(
    desk: DocumentDesk,
    reader: FakeReader,
    given: dict[str, str],
    until: str,
    completeness: Completeness,
) -> None:
    reader.listed = Listed([], **given)
    found = await listed(desk, source="reports", since="2026-12-01", until=until)
    assert found.result.completeness is completeness
    assert found.result.source_updated_at == next(iter(given.values()))
    assert ("missing" in " ".join(found.warnings)) is (completeness is Completeness.LIMITED)


@pytest.mark.asyncio
async def test_days_to_come_are_not_missing(desk: DocumentDesk, reader: FakeReader) -> None:
    today = datetime.now(UTC).date()
    reader.listed = Listed([], through=today.isoformat())
    until = (today + timedelta(days=9)).isoformat()
    found = await listed(desk, source="reports", until=until)
    assert found.result.completeness is Completeness.COMPLETE


@pytest.mark.asyncio
async def test_gaps_read_as_sentences(desk: DocumentDesk, reader: FakeReader) -> None:
    reader.listed = Listed([], gaps=("District 3: no PDFs on the page", "District 6: gone."))
    found = await listed(desk, source="reports")
    assert "This list has gaps. District 3: no PDFs on the page. District 6: gone." in (
        found.warnings
    )


@pytest.mark.asyncio
async def test_days_default_to_the_last_thirty(desk: DocumentDesk, reader: FakeReader) -> None:
    await listed(desk, source="reports")
    await listed(desk, source="reports", until="2026-03-31")
    today = datetime.now(UTC).date()

    assert reader.asked[0]["until"] == today.isoformat()
    assert reader.asked[0]["since"] == (today - timedelta(days=30)).isoformat()
    assert reader.asked[1]["since"] == "2026-03-01"


@pytest.mark.asyncio
async def test_words_reach_only_a_source_that_needs_them(
    desk: DocumentDesk, reader: FakeReader
) -> None:
    await listed(desk, source="files", words=[' "Bay  Paper" ', "baypaper.org"])
    await listed(desk, source="reports", words=["the"])
    await listed(desk, source="opinions", words=["Bay Paper"])

    assert [asked["words"] for asked in reader.asked] == [
        ["Bay Paper", "baypaper.org"],
        [],
        ["Bay Paper"],
    ]
    found = await listed(desk, source="reports", words=["dog court"])
    assert any("words were not used: this source has no search" in one for one in found.warnings)
    assert not any("not used" in one for one in (await listed(desk, source="reports")).warnings)


@pytest.mark.asyncio
async def test_attachments_are_listed_without_words(desk: DocumentDesk, reader: FakeReader) -> None:
    reader.listed = Listed([Document("k", "1", "https://example.org/1", "One")])
    found = await listed(desk, within="bay_city/files/file-1-2", words=["dog court"])
    assert found.result.query == "list what belongs to bay_city/files/file-1-2, cursor 0"
    assert found.warnings == ["The words were not used: attachments are listed without a search."]
    await listed(desk, source="files", within="bay_city/files/file-1/2")
    assert [(asked["source"], asked["within"]) for asked in reader.asked] == [
        ("files", "file-1-2"),
        ("files", "file-1/2"),
    ]


@pytest.mark.parametrize(
    ("arguments", "argument"),
    [
        ({"place": "elsewhere"}, "place"),
        ({"place": ""}, "place"),
        ({"source": "nothing"}, "source"),
        ({"source": ""}, "source"),
        ({"source": "files"}, "words"),
        ({"source": "files", "words": []}, "words"),
        ({"source": "files", "words": ["the"]}, "words"),
        ({"source": "reports", "since": "May 4"}, "since"),
        ({"source": "reports", "until": "2026-02-30"}, "until"),
        ({"source": "reports", "since": "2026-05-04", "until": "2026-05-03"}, "since"),
        ({"source": "reports", "cursor": -1}, "cursor"),
        ({"within": "bay_city/reports/1"}, "within"),
        ({"source": "reports", "within": "bay_city/files/1"}, "within"),
        ({"within": "https://example.com/"}, "within"),
    ],
)
def test_a_wrong_list_call_is_refused_before_anything_is_asked(
    desk: DocumentDesk, reader: FakeReader, arguments: dict[str, Any], argument: str
) -> None:
    with pytest.raises(SourceQueryError) as caught:
        desk.list(**{"place": "bay_city", **arguments})
    assert (caught.value.code, caught.value.argument) == ("INVALID_QUERY_ARGUMENT", argument)
    assert reader.asked == []


def test_a_server_without_lists_says_so() -> None:
    with pytest.raises(SourceQueryError, match="no place"):
        DocumentDesk([], {}).list(place="bay_city")


# Reading -------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_words_give_passages(desk: DocumentDesk, reader: FakeReader) -> None:
    text = "One Bay Paper here."
    reader.fetched["1/2"] = DocumentText(
        text, (Mark(0, 3),), "page", made_on="2026-05-01", url="https://example.org/1.pdf"
    )
    found = await read(desk, "bay_city/reports/1/2", words=["Bay Paper"])

    assert found.result.rows == [
        {
            "text": text,
            "matches": [{"start": 4, "end": 13, "word": "Bay Paper", "page": 3}],
            "title": "",
            "published_on": "",
            "made_on": "2026-05-01",
            "url": "https://example.org/1.pdf",
        }
    ]
    assert found.result.completeness is Completeness.COMPLETE
    assert found.result.source_url == "https://example.org/1.pdf"
    assert any("made_on" in warning for warning in found.warnings)
    found = await read(desk, "bay_city/reports/1/2", words=["dog court"])
    assert found.warnings == [
        "The words were not found. Other forms, such as a plural, were not looked for."
    ]


@pytest.mark.asyncio
async def test_no_match_is_a_complete_answer(desk: DocumentDesk, reader: FakeReader) -> None:
    reader.fetched["1"] = page("Nothing of the kind.")
    found = await read(desk, "bay_city/reports/1", words=["Bay Paper"])
    assert (found.result.rows, found.result.completeness) == ([], Completeness.COMPLETE)
    assert found.result.next_query_args is None


@pytest.mark.asyncio
async def test_captions_give_seconds_and_a_warning_about_quotes(
    desk: DocumentDesk, reader: FakeReader
) -> None:
    body = b"WEBVTT\n\n00:01:10.000 --> 00:01:12.000\nTHE BAY PAPER WROTE\n"
    reader.fetched["1"] = Raw(body, "text/vtt", "https://example.org/player?clip=1")
    found = await read(desk, "bay_city/reports/1", words=["Bay Paper"])

    assert found.result.rows[0]["matches"][0]["seconds"] == 70
    assert found.result.rows[0]["url"] == "https://example.org/player?clip=1"
    assert any("against the video" in rule for rule in found.rules)


@pytest.mark.asyncio
async def test_a_whole_text_comes_in_parts(desk: DocumentDesk, reader: FakeReader) -> None:
    text = (FILLER * 1_000).strip()
    reader.fetched["1"] = DocumentText(text, (Mark(0, 1), Mark(40_000, 2)), "page")
    parts, start, pages = [], 0, []
    while True:
        found = await read(desk, "bay_city/reports/1", start=start)
        (row,) = found.result.rows
        assert len(row["text"]) <= 30_000 and text[row["start"] : row["end"]] == row["text"]
        parts.append(row["text"])
        pages.append(row["page"])
        if found.result.next_query_args is None:
            break
        assert found.result.completeness is Completeness.TRUNCATED
        start = found.result.next_query_args["start"]

    assert found.result.completeness is Completeness.COMPLETE
    assert " ".join(parts) == text
    assert pages == [1, 1, 2]
    assert reader.fetches == ["1"]
    with pytest.raises(SourceQueryError) as caught:
        await read(desk, "bay_city/reports/1", start=len(text))
    assert caught.value.argument == "start"


@pytest.mark.asyncio
async def test_a_text_without_spaces_still_ends(desk: DocumentDesk, reader: FakeReader) -> None:
    reader.fetched["1"] = DocumentText("字" * 60_001)
    found = await read(desk, "bay_city/reports/1", start=30_000)
    assert found.result.next_query_args == {"start": 60_000}


@pytest.mark.parametrize(
    ("key", "whole", "refused"),
    [
        ("reports", None, False),
        ("reports", True, False),
        ("reports", False, True),
        ("club", None, True),
        ("club", True, False),
    ],
)
@pytest.mark.asyncio
async def test_who_may_be_read_whole(
    desk: DocumentDesk, reader: FakeReader, key: str, whole: bool | None, refused: bool
) -> None:
    reader.fetched["1"] = page("A letter in the Bay Paper.", whole_text=whole, title="Letter")
    document_id = f"bay_city/{key}/1"
    found = await read(desk, document_id, words=["Bay Paper"])

    assert found.result.rows[0]["title"] == "Letter"
    assert any("not returned whole" in rule for rule in found.rules) is refused
    if not refused:
        assert (await read(desk, document_id)).result.rows[0]["text"].startswith("A letter")
        return
    for start in (0, 5):
        with pytest.raises(SourceQueryError) as caught:
            await read(desk, document_id, start=start)
        assert caught.value.code == "EXCERPTS_ONLY"


@pytest.mark.asyncio
async def test_a_group_gives_two_passages_and_is_named(
    desk: DocumentDesk, reader: FakeReader
) -> None:
    reader.fetched["1"] = page(("Bay Paper " + FILLER * 40) * 4)
    found = await read(desk, "bay_city/club/1", words=["Bay Paper"])

    assert len(found.result.rows) == 2
    assert found.result.completeness is Completeness.TRUNCATED
    assert found.result.next_query_args is None
    assert found.warnings[0] == "This document is quoted: 2 of 4 places are shown."
    assert "site of a group" in found.rules[0]
    found = await read(desk, "bay_city/club/1", words=["Bay Paper"], start=100)
    assert len(found.result.rows) == 1
    assert found.warnings[0] == "This document is quoted: 2 of 4 places are shown."


@pytest.mark.parametrize("key", ["club", "reports"])
@pytest.mark.asyncio
async def test_a_frequent_word_does_not_give_a_quoted_document(
    desk: DocumentDesk, reader: FakeReader, key: str
) -> None:
    text = FILLER.replace("report", "city report") * 200
    reader.fetched["1"] = page(text, whole_text=False)
    given = 0
    start: int | None = 0
    while start is not None:
        found = await read(desk, f"bay_city/{key}/1", words=["city"], start=start)
        given += sum(len(row["text"]) for row in found.result.rows)
        start = (found.result.next_query_args or {}).get("start")
    assert 0 < given <= len(text) / (5 if key == "club" else 2)
    assert found.result.completeness is Completeness.TRUNCATED
    assert "This document is quoted: " in found.warnings[0]


@pytest.mark.asyncio
async def test_what_a_source_says_about_itself_goes_with_every_answer(reader: FakeReader) -> None:
    note = "The page holds the filings of both sides."
    desk = DocumentDesk(
        [source("case", publisher=Publisher.GROUP, why="Cited.", note=note)],
        {"fake": lambda: reader},
    )
    reader.fetched["1"] = DocumentText("The Bay Paper", copied_at="2026-12-10T13:30:00+00:00")
    found = await read(desk, "bay_city/case/1", words=["Bay Paper"])

    assert found.rules[0] == (await listed(desk, source="case")).rules[0] == note
    assert not any("site of a group" in rule for rule in found.rules)
    assert found.result.source_updated_at == "2026-12-10T13:30:00+00:00"
    assert found.facts["copied_at"] == "2026-12-10T13:30:00+00:00"
    assert any("copy of Bay City made at 2026-12-10" in warning for warning in found.warnings)


@pytest.mark.asyncio
async def test_a_whole_text_shows_the_addresses_behind_words(
    desk: DocumentDesk, reader: FakeReader
) -> None:
    body = (
        '<p>A bus <a href="https://examiner.example.org/bus">broke down</a>, says '
        '<a href="/about">the city</a> on <a href="https://x.example.org/1">x.example.org/1</a>.'
    )
    reader.fetched["1"] = Raw(body.encode(), "text/html", "https://example.org/a")
    found = await read(desk, "bay_city/reports/1")
    assert found.result.rows[0]["text"] == (
        "A bus broke down (link to https://examiner.example.org/bus), says the city on "
        "x.example.org/1."
    )


@pytest.mark.asyncio
async def test_a_link_that_is_no_address_does_not_stop_the_reading(
    desk: DocumentDesk, reader: FakeReader
) -> None:
    links = (TextLink(0, 5, "https://[insert link here]"),)
    reader.fetched["1"] = DocumentText("Three pages", links=links)
    assert (await read(desk, "bay_city/reports/1")).result.rows[0]["text"] == "Three pages"


@pytest.mark.asyncio
async def test_pages_without_words_are_named(desk: DocumentDesk, reader: FakeReader) -> None:
    marks = (Mark(0, 1), Mark(6, 2), Mark(6, 3), Mark(11, 4))
    reader.fetched["1"] = DocumentText("Three pages", marks, "page")
    found = await read(desk, "bay_city/reports/1", words=["Bay Paper"])
    assert any("2 of 4 pages" in warning and "2, 4" in warning for warning in found.warnings)
    assert found.result.completeness is Completeness.LIMITED


@pytest.mark.parametrize(
    "document_id",
    ["", "x", "bay_city/reports", "bay_city/reports/", "bay_city/none/1", "https://example.com/a"],
)
def test_an_id_that_no_list_gave_is_refused(
    desk: DocumentDesk, reader: FakeReader, document_id: str
) -> None:
    with pytest.raises(SourceQueryError) as caught:
        desk.read(document_id=document_id)
    assert (caught.value.code, caught.value.argument) == ("INVALID_QUERY_ARGUMENT", "document_id")
    assert reader.fetches == []


@pytest.mark.asyncio
async def test_a_failure_is_not_remembered(desk: DocumentDesk, reader: FakeReader) -> None:
    with pytest.raises(NotFound):
        await read(desk, "bay_city/reports/1", words=["Bay Paper"])
    reader.fetched["1"] = page("The Bay Paper")
    assert (await read(desk, "bay_city/reports/1", words=["Bay Paper"])).result.rows


@pytest.mark.asyncio
async def test_only_the_last_texts_are_kept_and_not_for_long(
    desk: DocumentDesk, reader: FakeReader, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = [str(number) for number in range(desk_module.KEPT_TEXTS + 1)]
    for name in names:
        reader.fetched[name] = page("Words")
        await read(desk, f"bay_city/reports/{name}")
    await read(desk, f"bay_city/reports/{names[-1]}")
    assert reader.fetches == names
    await read(desk, "bay_city/reports/0")
    assert reader.fetches == [*names, "0"]

    monkeypatch.setattr(desk_module, "KEPT_SECONDS", -1.0)
    reader.fetches.clear()
    await read(desk, "bay_city/reports/1")
    await read(desk, "bay_city/reports/1")
    assert reader.fetches == ["1", "1"]


@pytest.mark.asyncio
async def test_large_files_become_text_one_after_another_even_when_a_call_is_given_up(
    desk: DocumentDesk, reader: FakeReader, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(desk_module, "LARGE_BYTES", 10)
    release, running, most = threading.Event(), [], []

    def slow(raw: Raw) -> DocumentText:
        running.append(raw)
        most.append(len(running))
        release.wait(5)
        running.remove(raw)
        return DocumentText("Words")

    monkeypatch.setattr(desk_module, "extract", slow)
    for name in ("1", "2", "3"):
        reader.fetched[name] = page(f"A large file {name}")
    calls = [
        asyncio.create_task(read(desk, f"bay_city/reports/{name}")) for name in ("1", "2", "3")
    ]
    while not running:
        await asyncio.sleep(0.01)
    calls[0].cancel()
    await asyncio.sleep(0.05)
    assert len(most) == 1
    release.set()
    done = await asyncio.gather(*calls, return_exceptions=True)

    assert isinstance(done[0], asyncio.CancelledError)
    assert [found.result.rows[0]["text"] for found in done[1:]] == ["Words", "Words"]
    assert most == [1, 1, 1]


@pytest.mark.asyncio
async def test_slow_files_leave_the_other_threads_free(
    desk: DocumentDesk, reader: FakeReader, monkeypatch: pytest.MonkeyPatch
) -> None:
    release, names = threading.Event(), set()

    def slow(raw: Raw) -> DocumentText:
        names.add(threading.current_thread().name)
        release.wait(5)
        return DocumentText("Words")

    monkeypatch.setattr(desk_module, "extract", slow)
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(1))
    calls = []
    for name in "123456":
        reader.fetched[name] = page("A slow file")
        calls.append(asyncio.create_task(read(desk, f"bay_city/reports/{name}")))
    await asyncio.sleep(0.05)
    async with asyncio.timeout(1):
        await asyncio.to_thread(lambda: None)
    release.set()
    await asyncio.gather(*calls)
    assert len(names) == desk_module.FILE_THREADS
    await desk.close()


def test_no_words_get_a_sentence(desk: DocumentDesk) -> None:
    with pytest.raises(SourceQueryError, match="or leave words out") as caught:
        desk.read(document_id="bay_city/reports/1", words=[])
    assert caught.value.argument == "words"


@pytest.mark.asyncio
async def test_a_reader_is_built_once_and_closed(reader: FakeReader) -> None:
    built = []
    desk = DocumentDesk(SOURCES, {"fake": lambda: built.append(1) or reader})
    assert built == []
    await listed(desk, source="reports")
    await listed(desk, source="reports")
    await desk.close()
    assert (built, reader.closed) == ([1], True)
