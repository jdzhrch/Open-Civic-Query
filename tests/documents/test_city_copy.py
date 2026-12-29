"""What the hosted server lists and returns from the daily copy."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from opencivicquery.documents.city_files import (
    INDEX_OBJECT,
    CityFile,
    CityFiles,
    CityIndex,
    LocalFiles,
    pack,
    text_object,
)
from opencivicquery.documents.readers.city_copy import CityCopyReader
from opencivicquery.documents.types import (
    DocumentSource,
    DocumentText,
    Mark,
    NoText,
    NotFound,
    Publisher,
    TextLink,
)
from opencivicquery.sources.base import SourceQueryError
from opencivicquery.sources.sfgov_copy import (
    COPY_OBJECT,
    CopyAgency,
    CopyNews,
    SfGovCopy,
    encode_copy,
)

from .test_city_files import ANALYST, NEWSLETTERS

NOW = datetime(2026, 12, 29, 13, 30, tzinfo=UTC)
YEAR = {"since": date(2025, 12, 29), "until": date(2026, 12, 29)}
STORED = "bos-d02-newsletter122126.pdf"
SCAN = "bos-d02-newsletter041726.pdf"
WAITING = "bos-d01-newsletter102826.pdf"
WORDS = DocumentText(
    text="As the Bay Paper reported, rents rose.",
    marks=(Mark(0, 1),),
    marked_by="page",
    links=(TextLink(7, 16, "https://baypaper.org/rents"),),
    made_on="2026-12-20",
    copied_at="2026-12-22T13:30:00+00:00",
)

ATTORNEY = DocumentSource(
    key="attorney",
    area="san_francisco",
    name="City Attorney announcements",
    publisher=Publisher.GOVERNMENT,
    site="SF.gov",
    kind="announcement",
    reader="city_copy",
    checked_on=date(2026, 12, 29),
    settings={"published_by": "City Attorney", "news_of": "City Attorney"},
)


def newsletter(name: str, day: str, state: str) -> CityFile:
    return CityFile(
        name=name,
        day=day,
        title=f"District 2 supervisor: {day}",
        published_by="District 2 supervisor",
        state=state,
    )


def news(page_id: int, agency_id: int, day: date, text: str | None) -> CopyNews:
    return CopyNews(
        page_id=page_id,
        agency_id=agency_id,
        date=day,
        title=f"Announcement {page_id}",
        news_type="press_release",
        abstract="A summary",
        page_url=f"https://www.sf.gov/news-{page_id}",
        text=text,
        text_read_at=NOW if text is not None else None,
    )


def agency(page_id: int, title: str, complete: bool = True) -> CopyAgency:
    return CopyAgency(
        page_id=page_id,
        title=title,
        page_url=f"https://www.sf.gov/agency-{page_id}",
        copied_at=NOW,
        news_total=5,
        meetings_total=0,
        news_complete=complete,
        meetings_complete=True,
    )


def the_copy(complete: bool = True) -> bytes:
    return encode_copy(
        SfGovCopy(
            copied_at=NOW,
            agencies=[agency(1206, "City Attorney", complete), agency(7, "Office of the Mayor")],
            news=[
                news(88318, 1206, date(2026, 1, 6), "First line\nSecond line"),
                news(112227, 1206, date(2026, 12, 18), "The Bay Paper asked."),
                news(300, 1206, date(2026, 6, 1), None),
                news(301, 1206, date(2026, 6, 2), ""),
                news(302, 1206, date(2020, 6, 2), "Old"),
                news(400, 7, date(2026, 6, 2), "Of the mayor"),
            ],
            meetings=[],
            documents=[],
        )
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    held = CityFiles(
        read_at=NOW,
        files=[
            newsletter(STORED, "2026-12-21", "stored"),
            newsletter(WAITING, "2026-10-28", "waiting"),
            newsletter(SCAN, "2026-04-17", "no_text"),
            newsletter("undated.pdf", "", "stored"),
        ],
        gaps=["District 6 supervisor: www.sf.gov answered 404."],
        older=2,
    )
    index = CityIndex(sources={"newsletters": held})
    (tmp_path / "sfgov-copy/documents/newsletters").mkdir(parents=True)
    (tmp_path / INDEX_OBJECT).write_bytes(pack(index.model_dump(mode="json")))
    (tmp_path / text_object("newsletters", STORED)).write_bytes(pack(WORDS.to_json()))
    (tmp_path / COPY_OBJECT).write_bytes(the_copy())
    return tmp_path


def reader(root: Path, **more) -> CityCopyReader:
    return CityCopyReader(store=LocalFiles(root), **more)


@pytest.mark.asyncio
async def test_a_list_comes_from_the_index(root: Path) -> None:
    listed = await reader(root).list(NEWSLETTERS, **YEAR)

    assert [(one.key, one.date, one.ready) for one in listed.documents] == [
        (STORED, "2026-12-21", True),
        (WAITING, "2026-10-28", False),
        (SCAN, "2026-04-17", True),
        ("undated.pdf", "", True),
    ]
    first = listed.documents[0]
    assert first.locator == first.key
    assert first.url == f"https://media.api.sf.gov/documents/{STORED}"
    assert first.published_by == "District 2 supervisor"
    assert listed.copied_at == NOW.isoformat() and listed.next_cursor is None
    assert listed.gaps == (
        "District 6 supervisor: www.sf.gov answered 404.",
        "Files dated before 2026-01-01 are not in the daily copy.",
        "Listed on SF.gov, and their words are not in the daily copy: "
        "District 2 supervisor: 2026-10-28.",
    )


@pytest.mark.asyncio
async def test_a_range_keeps_both_its_days_and_what_has_no_day(root: Path) -> None:
    listed = await reader(root).list(NEWSLETTERS, since=date(2026, 4, 17), until=date(2026, 10, 28))

    assert [one.key for one in listed.documents] == [WAITING, SCAN, "undated.pdf"]
    assert not any("2026-01-01" in gap for gap in listed.gaps)


@pytest.mark.asyncio
async def test_a_gap_counts_only_what_lies_in_the_range(root: Path) -> None:
    files = [newsletter(f"n{n}.pdf", f"2026-{n:02}-01", "waiting") for n in range(1, 13)]
    index = CityIndex(sources={"newsletters": CityFiles(read_at=NOW, files=files)})
    (root / INDEX_OBJECT).write_bytes(pack(index.model_dump(mode="json")))
    held = reader(root)

    (few,) = (await held.list(NEWSLETTERS, since=date(2026, 9, 1), until=date(2026, 12, 29))).gaps
    (many,) = (await held.list(NEWSLETTERS, since=date(2026, 4, 1), until=date(2026, 12, 29))).gaps
    none = (await held.list(NEWSLETTERS, since=date(2026, 12, 2), until=date(2026, 12, 29))).gaps

    assert few.count("supervisor") == 4 and "more" not in few
    assert many.count("supervisor") == 5 and many.endswith(" and 4 more.")
    assert none == ()


@pytest.mark.asyncio
async def test_a_text_comes_back_as_it_was_stored_with_its_address(root: Path) -> None:
    url = f"https://media.api.sf.gov/documents/{STORED}"
    expected = replace(WORDS, url=url, title="District 2 supervisor: 2026-12-21")
    older = {name: value for name, value in WORDS.to_json().items() if name != "url"}

    assert await reader(root).fetch(NEWSLETTERS, STORED) == expected
    (root / text_object("newsletters", STORED)).write_bytes(pack(older))
    assert await reader(root).fetch(NEWSLETTERS, STORED) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locator", "error", "code", "advice"),
    [
        (SCAN, NoText, "NO_TEXT", f"/documents/{SCAN} "),
        (WAITING, SourceQueryError, "SOURCE_UNAVAILABLE", "or ask again tomorrow."),
        ("undated.pdf", SourceQueryError, "SOURCE_UNAVAILABLE", "/documents/undated.pdf,"),
        ("other.pdf", NotFound, "NOT_FOUND", "open https://media.api.sf.gov/documents/other.pdf,"),
        ("../../current.json.gz", NotFound, "NOT_FOUND", "To find it, list the source again."),
        ("", NotFound, "NOT_FOUND", "To find it, list the source again."),
    ],
)
async def test_what_cannot_be_returned_says_why(
    root: Path, locator: str, error: type[SourceQueryError], code: str, advice: str
) -> None:
    with pytest.raises(error) as caught:
        await reader(root).fetch(NEWSLETTERS, locator)
    assert caught.value.code == code and advice in caught.value.public_message


@pytest.mark.asyncio
async def test_a_damaged_text_can_be_tried_again(root: Path) -> None:
    for data in (b"damaged", pack({"unknown": 1})):
        (root / text_object("newsletters", STORED)).write_bytes(data)
        with pytest.raises(SourceQueryError) as caught:
            await reader(root).fetch(NEWSLETTERS, STORED)
        assert caught.value.code == "SOURCE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_without_a_copy_the_list_fails_and_is_not_empty(tmp_path: Path, root: Path) -> None:
    for source, where in ((NEWSLETTERS, tmp_path / "none"), (ATTORNEY, tmp_path / "none")):
        with pytest.raises(SourceQueryError) as caught:
            await reader(where).list(source, **YEAR)
        assert caught.value.code == "SOURCE_UNAVAILABLE"
    with pytest.raises(SourceQueryError, match="does not hold Budget"):
        await reader(root).list(ANALYST, **YEAR)


@pytest.mark.asyncio
async def test_announcements_come_from_the_existing_copy(root: Path) -> None:
    listed = await reader(root).list(ATTORNEY, **YEAR)

    assert [(one.key, one.date, one.ready) for one in listed.documents] == [
        ("112227", "2026-12-18", True),
        ("301", "2026-06-02", True),
        ("300", "2026-06-01", False),
        ("88318", "2026-01-06", True),
    ]
    assert listed.documents[0].url == "https://www.sf.gov/news-112227"
    assert listed.documents[0].title == "Announcement 112227"
    assert listed.documents[0].published_by == "City Attorney"
    assert listed.copied_at == NOW.isoformat()
    assert listed.gaps == (
        "Listed on SF.gov, and their words are not in the daily copy: Announcement 300.",
    )


@pytest.mark.asyncio
async def test_an_announcement_has_its_title_summary_and_text(root: Path) -> None:
    text = await reader(root).fetch(ATTORNEY, "88318")

    assert text == DocumentText(
        text="Announcement 88318 A summary First line Second line",
        title="Announcement 88318",
        published_on="2026-01-06",
        url="https://www.sf.gov/news-88318",
        copied_at=NOW.isoformat(),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locator", "code"),
    [("300", "SOURCE_UNAVAILABLE"), ("301", "NO_TEXT"), ("400", "NOT_FOUND"), ("x", "NOT_FOUND")],
)
async def test_an_announcement_that_cannot_be_returned(root: Path, locator: str, code: str) -> None:
    with pytest.raises(SourceQueryError) as caught:
        await reader(root).fetch(ATTORNEY, locator)
    assert caught.value.code == code


@pytest.mark.asyncio
async def test_an_agency_held_in_part_or_not_at_all_says_so(root: Path) -> None:
    (root / COPY_OBJECT).write_bytes(the_copy(complete=False))
    listed = await reader(root).list(ATTORNEY, **YEAR)
    assert listed.gaps[0] == (
        "The daily copy holds 5 of the 5 news pages that SF.gov lists for City Attorney."
    )

    settings = {"published_by": "Port", "news_of": "Port"}
    with pytest.raises(SourceQueryError, match="does not hold"):
        await reader(root).list(
            DocumentSource(**{**ATTORNEY.__dict__, "settings": settings}), **YEAR
        )


@pytest.mark.asyncio
async def test_a_long_list_comes_in_parts(root: Path) -> None:
    files = [newsletter(f"n{n}.pdf", "2026-05-01", "stored") for n in range(250)]
    index = CityIndex(sources={"newsletters": CityFiles(read_at=NOW, files=files)})
    (root / INDEX_OBJECT).write_bytes(pack(index.model_dump(mode="json")))
    seen, cursor = [], 0
    while cursor is not None:
        part = await reader(root).list(NEWSLETTERS, **YEAR, cursor=cursor)
        assert len(part.documents) <= 100
        seen += [one.key for one in part.documents]
        cursor = part.next_cursor

    assert seen == [file.name for file in files]


@pytest.mark.asyncio
async def test_a_new_copy_is_used_after_ten_minutes_and_a_broken_one_never(root: Path) -> None:
    now = 1000.0
    held = reader(root, clock=lambda: now)
    before = await held.list(NEWSLETTERS, **YEAR)

    (root / INDEX_OBJECT).write_bytes(b"damaged")
    now += 700
    assert await held.list(NEWSLETTERS, **YEAR) == before

    newer = CityIndex(sources={"newsletters": CityFiles(read_at=NOW, files=[])})
    (root / INDEX_OBJECT).write_bytes(pack(newer.model_dump(mode="json")))
    assert await held.list(NEWSLETTERS, **YEAR) == before
    now += 700
    assert (await held.list(NEWSLETTERS, **YEAR)).documents == []
