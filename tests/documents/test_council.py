from __future__ import annotations

import asyncio
import html
from datetime import date, datetime
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from opencivicquery.documents.desk import site_readers
from opencivicquery.documents.readers import council
from opencivicquery.documents.readers.council import CouncilReader, government_wrote
from opencivicquery.documents.types import NotFound
from opencivicquery.sources.base import SourceError, SourceQueryError
from opencivicquery.sources.legistar import Legistar

from .sites import Clock, Pretended, clock_fixture, saved, source  # noqa: F401

LEGISTAR = Path(__file__).parents[1] / "fixtures" / "legistar"
SITE = "https://sfgov.legistar.com"
BY_WORDS = source("council", client="sfgov", body="Board of Supervisors", find_by="words")
BY_TITLE = source(
    "council",
    client="sfgov",
    body="Board of Supervisors",
    find_by="title",
    title="housing",
    type="Hearing",
)
YEAR = {"since": date(2026, 1, 1), "until": date(2026, 12, 29), "within": None, "cursor": 0}
FILE = "file-7992689-ABE81E06-D572-4870-96D8-5709CB2A841F"
FORM = "ctl00$ContentPlaceHolder1$"
BEFORE = (
    "The words of files from before 2025 were not searched. "
    "search_legislation finds those files by title or number."
)


@pytest.fixture(autouse=True)
def december(monkeypatch: pytest.MonkeyPatch) -> None:
    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: ANN001, ANN206
            return cls(2026, 12, 29, tzinfo=tz)

    monkeypatch.setattr(council, "datetime", Fixed)


def _posted(request: httpx.Request) -> dict[str, str]:
    fields = parse_qs(request.content.decode(), keep_blank_values=True)
    return {name: values[0] for name, values in fields.items()}


def _search_page(phrase: str, span: str) -> str:
    page = saved("council_search.html").replace("&quot;baypaper.org&quot;", html.escape(phrase), 1)
    return page.replace('value="This Year"', f'value="{span}"', 1)


def _search(request: httpx.Request) -> httpx.Response:
    if request.method == "GET":
        page = (LEGISTAR / "legislation_form.html").read_text()
        current = "<p>information is current through 12/4/2026.<br />"
        return httpx.Response(200, text=page + current)
    fields = _posted(request)
    # The site reads the year from here. With only the name in the box it stays at "This Year".
    span = fields["ctl00_ContentPlaceHolder1_lstYears_ClientState"].split('"')[3]
    return httpx.Response(200, text=_search_page(fields[f"{FORM}txtSearch"], span))


# --- Files that contain a phrase --------------------------------------------------------------


@pytest.mark.asyncio
async def test_files_that_contain_a_phrase(clock: Clock) -> None:
    pretended = Pretended(clock, _search)
    listed = await CouncilReader(pretended.client).list(BY_WORDS, **YEAR, words=["Bay Paper"])
    assert [(one.key, one.date, one.introduced) for one in listed.documents] == [
        ("260543", "2026-05-19", "2026-05-19"),
        # Introduced before the range and found because something in it is new.
        ("250761", "", "2025-07-15"),
        ("200777", "", "2020-07-14"),
    ]
    first = listed.documents[0]
    assert first.locator == "file-8037411-97AF9537-4526-4F9A-92E9-61FA716FC0B7"
    assert first.url == (
        f"{SITE}/LegislationDetail.aspx?ID=8037411&GUID=97AF9537-4526-4F9A-92E9-61FA716FC0B7"
    )
    assert first.title.startswith("Legislative file 260543: Ordinance amending the Police Code")
    assert first.title.endswith("…") and len(first.title) < 230
    assert (first.published_by, first.has_attachments) == ("Board of Supervisors", True)
    assert (listed.through, listed.gaps, listed.next_cursor) == ("2026-12-04", (), None)

    fields = _posted(pretended.requests[1])
    assert fields[f"{FORM}txtSearch"] == '"Bay Paper"'
    assert fields[f"{FORM}chkAttachments"] == "on"
    assert all("cookie" not in request.headers for request in pretended.requests)


@pytest.mark.asyncio
async def test_each_phrase_and_each_year(clock: Clock) -> None:
    pretended = Pretended(clock, _search)
    days = YEAR | {"since": date(2024, 12, 29)}
    listed = await CouncilReader(pretended.client).list(
        BY_WORDS, **days, words=["Bay Paper", "baypaper.org"]
    )
    asked = [_posted(request) for request in pretended.requests[1:]]
    assert [(one[f"{FORM}txtSearch"], one[f"{FORM}lstYears"]) for one in asked] == [
        ('"Bay Paper"', "This Year"),
        ('"baypaper.org"', "This Year"),
        ('"Bay Paper"', "Last Year"),
        ('"baypaper.org"', "Last Year"),
    ]
    assert len(listed.documents) == 3
    assert listed.gaps == (BEFORE,)


@pytest.mark.asyncio
async def test_ten_slow_searches_come_in_parts(clock: Clock) -> None:
    def slowly(request: httpx.Request) -> httpx.Response:
        clock.now += 4
        return _search(request)

    pretended, cursor, parts = Pretended(clock, slowly), 0, 0
    while cursor is not None:
        began = clock()
        listed = await CouncilReader(pretended.client).list(
            BY_WORDS,
            **YEAR | {"since": date(2024, 6, 1), "cursor": cursor},
            words=[f"name {n}" for n in range(5)],
        )
        # The last part must not look complete either.
        assert BEFORE in listed.gaps
        assert clock() - began < 20
        parts, cursor = parts + 1, listed.next_cursor
    asked = [_posted(one)[f"{FORM}txtSearch"] for one in pretended.requests if one.content]
    assert (asked, parts > 1) == ([f'"name {n}"' for n in range(5)] * 2, True)


@pytest.mark.asyncio
async def test_years_that_the_site_cannot_search_in_time(clock: Clock) -> None:
    pretended = Pretended(clock, _search)
    days = YEAR | {"since": date(2020, 1, 1), "until": date(2021, 1, 1)}
    with pytest.raises(SourceQueryError) as caught:
        await CouncilReader(pretended.client).list(BY_WORDS, **days, words=["Bay Paper"])
    assert (caught.value.argument, pretended.requests) == ("until", [])
    assert "use search_legislation" in str(caught.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("change", "gap"),
    [
        (("3 records", "7 records"), "the site counts 7 files and shows 3"),
        (("3 records", "100 records"), "the site counts 100 files and shows 3"),
    ],
)
async def test_files_that_the_site_holds_back_are_a_gap(
    clock: Clock, change: tuple[str, str], gap: str
) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=_search(request).text.replace(*change))

    listed = await CouncilReader(Pretended(clock, answer).client).list(
        BY_WORDS, **YEAR, words=["Bay Paper"]
    )
    assert len(listed.documents) == 3 and gap in listed.gaps[0]


@pytest.mark.asyncio
async def test_a_full_page_may_hide_more(clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(council, "MOST_SHOWN", 3)
    listed = await CouncilReader(Pretended(clock, _search).client).list(
        BY_WORDS, **YEAR, words=["Bay Paper"]
    )
    assert "at most 3 for one search" in listed.gaps[0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        ('value="This Year"', 'value="All Years"'),
        ("&quot;Bay Paper&quot;", ""),
        ("3 records", ""),
        ("gridMain_ctl00", "gridOther"),
        ("LegislationDetail.aspx", "Elsewhere.aspx"),
    ],
)
async def test_a_page_that_changed_never_passes_for_a_result(
    clock: Clock, change: tuple[str, str]
) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        page = _search(request).text
        return httpx.Response(200, text=page if request.method == "GET" else page.replace(*change))

    with pytest.raises(SourceQueryError) as caught:
        await CouncilReader(Pretended(clock, answer).client).list(
            BY_WORDS, **YEAR, words=["Bay Paper"]
        )
    assert caught.value.code == "SOURCE_ERROR"


# --- Files with a title ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_files_with_a_title_and_a_type(clock: Clock) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        name = "legislation_form.html"
        if request.method == "POST":
            asked = f"{FORM}btnSearch" in _posted(request)
            name = "legislation_results.html" if asked else "legislation_advanced.html"
        return httpx.Response(200, text=(LEGISTAR / name).read_text())

    pretended = Pretended(clock, answer)
    days = YEAR | {"since": date(2026, 10, 1), "until": date(2026, 11, 26)}
    everything = {}
    for kind in ("Hearing", "Resolution"):
        kept = source("council", **{**BY_TITLE.settings, "type": kind})
        listed = await CouncilReader(pretended.client).list(kept, **days, words=[])
        everything[kind] = [one.key for one in listed.documents]
        assert all(one.has_attachments and one.date == one.introduced for one in listed.documents)
    assert everything == {"Hearing": [], "Resolution": ["261267", "261262"]}


# --- One file and what is attached to it -------------------------------------------------------


@pytest.mark.asyncio
async def test_a_file_comes_first_and_then_what_is_attached(clock: Clock) -> None:
    pretended = Pretended(
        clock, lambda request: httpx.Response(200, text=saved("council_file.html"))
    )
    listed = await CouncilReader(pretended.client).list(
        BY_WORDS, **YEAR | {"within": FILE}, words=[]
    )
    file, *attached = listed.documents
    assert (file.key, file.locator, file.date) == ("260434", FILE, "2026-04-21")
    assert file.published_by == "Stephen Sherrill, Bilal Mahmood, Rafael Mandelman"
    assert file.title.startswith("Legislative file 260434: Hearing on the Vicious")
    assert [
        (one.title, one.date, one.title_date, one.author, one.whole_text) for one in attached
    ] == [
        (f"Legislative file 260434: {title}", day, title_day, author, False)
        for title, day, title_day, author in (
            ("FYI Referral 042726", "", "2026-04-27", "unknown"),
            ("Bay Paper Article 031926", "", "2026-03-19", "unknown"),
            ("Comm Pkt 052126", "2026-05-21", "2026-05-21", "unknown"),
            ("Public Correspondence", "", "", "unknown"),
            ("SFPD Presentation 052126", "", "2026-05-21", ""),
            ("Comm Pkt 072326", "2026-07-23", "2026-07-23", "unknown"),
        )
    ]
    assert (
        attached[0].key
        == attached[0].url
        == (f"{SITE}/View.ashx?M=F&ID=15417158&GUID=D164BCA8-B658-4D98-B233-2D250AB697A3")
    )
    assert attached[0].locator == "attachment-15417158-D164BCA8-B658-4D98-B233-2D250AB697A3"
    assert {(one.introduced, one.published_by) for one in attached} == {
        ("2026-04-21", "Board of Supervisors")
    }
    assert listed.gaps == ()


@pytest.mark.asyncio
async def test_an_attachment_in_another_form_is_a_gap(clock: Clock) -> None:
    page = saved("council_file.html").replace("ID=15417158&GUID=D164BCA8", "ID=15417158&GUID=X")
    listed = await CouncilReader(
        Pretended(clock, lambda request: httpx.Response(200, text=page)).client
    ).list(BY_WORDS, **YEAR | {"within": FILE}, words=[])
    assert len(listed.documents) == 6
    assert listed.gaps == ("1 attachments of file 260434 could not be read.",)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("page", "error"),
    [("Invalid parameters!", "NOT_FOUND"), ("<html>Hello</html>", "SOURCE_ERROR")],
)
async def test_a_file_that_is_not_there(clock: Clock, page: str, error: str) -> None:
    reader = CouncilReader(Pretended(clock, lambda request: httpx.Response(200, text=page)).client)
    with pytest.raises(SourceQueryError) as caught:
        await reader.list(BY_WORDS, **YEAR | {"within": FILE}, words=[])
    assert caught.value.code == error
    if error == "NOT_FOUND":
        with pytest.raises(NotFound):
            await reader.fetch(BY_WORDS, FILE)


# --- What may be returned whole -----------------------------------------------------------------


@pytest.mark.parametrize(
    "title",
    [
        "Leg Ver1",
        "Leg Dig Ver2",
        "Leg Final",
        "CGJ Report 060926",
        "BLA Rpt 111826",
        "Budget and Legislative Analyst Report 111826",
        "Dept Responses 080726",
        "SHF Response 080726",
        "Updated HOC Response 092226",
        "SDOB Response 100226 post passage",
        "Planning Response 100126",
    ],
)
def test_what_the_government_wrote(title: str) -> None:
    assert government_wrote(title)


@pytest.mark.parametrize(
    "title",
    [
        "",
        "Comm Pkt 052126",
        "Board Pkt 111026",
        "CGJ Letters 060526",
        "CGJ Press Release",
        "Comment Ltrs",
        "Public Correspondence",
        "Bay Paper Article 031926",
        "AECOM Presentation 111826",
        "AECOM Response 111826",
        "Appellant Response 010126",
        "Dept Responses and Public Comment 080726",
        "CGJ Report and Letters 060926",
        "CGJ Report 060926 clippings",
        "Legal Letter",
        "Re: Leg Ver1",
        "Lease L-13295",
        "Letter on the CGJ Report 060926",
        "Bay Paper on DA Response 061526",
    ],
)
def test_what_is_only_quoted(title: str) -> None:
    assert not government_wrote(title)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("disposition", "title", "whole"),
    [
        ('inline;filename="CGJ Report 060926.pdf"', "CGJ Report 060926", True),
        ('inline;filename="CGJ Letters 060526.pdf"', "CGJ Letters 060526", False),
        ('inline;filename="CGJ Report; Letters.pdf"', "CGJ Report; Letters", False),
        ("inline", "", False),
        ("", "", False),
    ],
)
async def test_the_site_says_what_an_attachment_is(
    clock: Clock, disposition: str, title: str, whole: bool
) -> None:
    headers = {"content-type": "application/pdf", "content-disposition": disposition}
    pretended = Pretended(
        clock, lambda request: httpx.Response(200, content=b"%PDF-", headers=headers)
    )
    raw = await CouncilReader(pretended.client).fetch(
        BY_WORDS, "attachment-15567285-AA6D5010-8A12-4869-82D7-31EF3BC3A3AA"
    )
    assert (raw.title, raw.whole_text) == (title, whole)
    assert raw.url == f"{SITE}{pretended.paths[0]}"
    assert raw.url.endswith("View.ashx?M=F&ID=15567285&GUID=AA6D5010-8A12-4869-82D7-31EF3BC3A3AA")


@pytest.mark.asyncio
async def test_an_attachment_that_is_gone(clock: Clock) -> None:
    gone = httpx.Response(302, headers={"location": "/Confirmation.aspx?M1=Gone"})
    with pytest.raises(NotFound):
        await CouncilReader(Pretended(clock, lambda request: gone).client).fetch(
            BY_WORDS, "attachment-1-AA6D5010-8A12-4869-82D7-31EF3BC3A3AA"
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "locator",
    ["", "file-1", FILE + "&x=1", FILE + "\n", "attachment-0-" + FILE[-36:], "whole-1-x"],
)
async def test_a_made_up_locator_sends_nothing(clock: Clock, locator: str) -> None:
    pretended = Pretended(clock, _search)
    reader = CouncilReader(pretended.client)
    with pytest.raises(SourceQueryError) as caught:
        await reader.fetch(BY_WORDS, locator)
    assert caught.value.code == "INVALID_QUERY_ARGUMENT"
    with pytest.raises(SourceQueryError):
        await reader.list(BY_WORDS, **YEAR | {"within": locator or "x"}, words=[])
    assert pretended.requests == []


@pytest.mark.asyncio
async def test_another_city_needs_its_host_named_first(clock: Clock) -> None:
    pretended = Pretended(clock, _search)
    other = source("council", **{**BY_WORDS.settings, "client": "elsewhere"})
    with pytest.raises(SourceError, match="not a host"):
        await CouncilReader(pretended.client).list(other, **YEAR, words=["Bay Paper"])
    assert pretended.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locator", "code"),
    [
        ("attachment-15567285-AA6D5010-8A12-4869-82D7-31EF3BC3A3AA", "SOURCE_UNAVAILABLE"),
        (FILE, "SOURCE_ERROR"),
    ],
)
async def test_an_error_page_is_not_the_document(clock: Clock, locator: str, code: str) -> None:
    page = "\r\n<!DOCTYPE html><title>Scheduled maintenance</title>"
    pretended = Pretended(clock, lambda request: httpx.Response(200, text=page))
    with pytest.raises(SourceQueryError) as caught:
        await CouncilReader(pretended.client).fetch(BY_WORDS, locator)
    assert caught.value.code == code


@pytest.mark.asyncio
async def test_one_clock_with_the_older_tools(
    clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    older = Legistar()
    monkeypatch.setattr(asyncio.get_running_loop(), "time", clock, raising=False)
    pretended = Pretended(
        clock, lambda request: httpx.Response(200, text=saved("council_file.html"))
    )
    build = site_readers(govinfo_api_key=None, store=dict, legistar_turn=older._wait_for_request)[
        "council"
    ]
    reader = build()
    reader._site._http._client = pretended.client
    await older._wait_for_request()
    began = clock()
    await reader.fetch(BY_WORDS, FILE)
    await older._wait_for_request()
    assert (pretended.times[0] - began, clock() - pretended.times[0]) == (1, 1)
    await older.close()
