from __future__ import annotations

from datetime import date

import httpx
import pytest

from opencivicquery.documents.readers.case_page import CasePageReader, _day
from opencivicquery.documents.types import NotFound, Publisher
from opencivicquery.sources.base import SourceQueryError

from .sites import Clock, Pretended, clock_fixture, saved, source  # noqa: F401

SOURCE = source(
    "case_page",
    Publisher.GROUP,
    host="www.aclunorcal.org",
    page="/cases/a-case/",
    published_by="A case, a group's archive",
    pause_seconds=10,
)
UPLOADS = "https://www.aclunorcal.org/app/uploads/"
RANGE = {"since": date(2025, 1, 1), "until": date(2026, 12, 31), "words": [], "within": None}


def _answer(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/cases/a-case/":
        return httpx.Response(200, text=saved("case_page.html"))
    return httpx.Response(200, content=b"%PDF-", headers={"content-type": "application/pdf"})


@pytest.mark.asyncio
async def test_every_filing_that_the_page_links(clock: Clock) -> None:
    listed = await CasePageReader(Pretended(clock, _answer).client).list(SOURCE, **RANGE, cursor=0)
    assert [(one.key, one.date, one.title) for one in listed.documents] == [
        (f"{UPLOADS}2025/10/Sequen-ruling_6.23.26.pdf", "2026-06-23", "Sequen ruling 6.23.26"),
        (
            f"{UPLOADS}2025/12/Courthouse-arrests-complaint_09.18.25_0.pdf",
            "2025-09-18",
            "Courthouse arrests complaint 09.18.25 0",
        ),
        (
            f"{UPLOADS}2026/03/2026.01.29-0175-MOTION-for-Partial-Summary-Judgment-12H-Waiver.pdf",
            "2026-01-29",
            "0175 MOTION for Partial Summary Judgment 12H Waiver",
        ),
        (
            f"{UPLOADS}2025/10/2025.11.24-137-Order-Granting-Motion-to-Sever.pdf",
            "2025-11-24",
            "137 Order Granting Motion to Sever",
        ),
    ]
    assert listed.documents[0].locator == "2025/10/Sequen-ruling_6.23.26.pdf"
    assert listed.documents[0].published_by == "A case, a group's archive"
    assert (listed.gaps, listed.next_cursor) == ((), None)


@pytest.mark.asyncio
async def test_days_outside_the_range_stay_out_and_no_day_stays_in(clock: Clock) -> None:
    page = saved("case_page.html") + "".join(
        f"<a href='/app/uploads/2026/12/{name}'>x</a>" for name in ("Exhibit-A.pdf", "%2e%2e.pdf")
    )
    reader = CasePageReader(Pretended(clock, lambda request: httpx.Response(200, text=page)).client)
    listed = await reader.list(SOURCE, **RANGE | {"since": date(2026, 6, 1)}, cursor=0)
    assert [(one.title, one.date) for one in listed.documents] == [
        ("Sequen ruling 6.23.26", "2026-06-23"),
        ("Exhibit A", ""),
    ]
    assert listed.gaps == ("The file 2026/12/%2e%2e.pdf has a name that is not read here.",)


@pytest.mark.parametrize(
    ("name", "day"),
    [
        ("2026.01.29-0172-Final.pdf", "2026-01-29"),
        ("complaint_09.18.25_0.pdf", "2025-09-18"),
        ("ruling_6.23.26.pdf", "2026-06-23"),
        ("ruling-6-23-2026.pdf", "2026-06-23"),
        ("0189-REPLY-ISO-176-Mtn.pdf", ""),
        ("2026.13.40-x.pdf", ""),
        ("Case-3.25.cv.09473.pdf", ""),
        ("x.pdf", ""),
    ],
)
def test_the_day_in_a_name(name: str, day: str) -> None:
    assert _day(name) == day


@pytest.mark.asyncio
async def test_a_filing_opens_only_when_the_page_links_it_ten_seconds_apart(clock: Clock) -> None:
    pretended = Pretended(clock, _answer)
    reader = CasePageReader(pretended.client)
    raw = await reader.fetch(SOURCE, "2025/10/Sequen-ruling_6.23.26.pdf")
    assert (raw.body, raw.url) == (b"%PDF-", f"{UPLOADS}2025/10/Sequen-ruling_6.23.26.pdf")
    await reader.fetch(SOURCE, "2025/12/Courthouse-arrests-complaint_09.18.25_0.pdf")
    with pytest.raises(NotFound):
        await reader.fetch(SOURCE, "2025/10/Members.pdf")
    assert pretended.times == [1000.0, 1010.0, 1020.0, 1030.0]
    assert pretended.paths[-1] == "/cases/a-case/"


@pytest.mark.asyncio
@pytest.mark.parametrize("locator", ["", "../x.pdf", "2025/../../x.pdf", "2025/x.php", "/x.pdf"])
async def test_a_made_up_locator_sends_nothing(clock: Clock, locator: str) -> None:
    pretended = Pretended(clock, _answer)
    with pytest.raises(SourceQueryError) as caught:
        await CasePageReader(pretended.client).fetch(SOURCE, locator)
    assert (caught.value.code, pretended.requests) == ("INVALID_QUERY_ARGUMENT", [])


@pytest.mark.asyncio
async def test_a_page_without_filings_is_an_error(clock: Clock) -> None:
    pretended = Pretended(clock, lambda request: httpx.Response(200, text="<p>New site</p>"))
    with pytest.raises(SourceQueryError, match="links no documents"):
        await CasePageReader(pretended.client).list(SOURCE, **RANGE, cursor=0)


@pytest.mark.asyncio
async def test_an_error_page_is_not_a_filing(clock: Clock) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        page = saved("case_page.html") if request.url.path == "/cases/a-case/" else "<p>Wait</p>"
        return httpx.Response(200, text=page)

    with pytest.raises(SourceQueryError) as caught:
        await CasePageReader(Pretended(clock, answer).client).fetch(
            SOURCE, "2025/10/Sequen-ruling_6.23.26.pdf"
        )
    assert caught.value.code == "SOURCE_UNAVAILABLE"
