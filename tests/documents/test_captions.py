from __future__ import annotations

from datetime import date

import httpx
import pytest

from opencivicquery.documents.readers.captions import CaptionsReader
from opencivicquery.documents.types import Raw
from opencivicquery.sources.base import SourceQueryError

from .sites import Clock, Pretended, clock_fixture, saved, source  # noqa: F401

SOURCE = source("captions", client="sanfrancisco", main_view=10)
BASE = "https://sanfrancisco.granicus.com"
RANGE = {"since": date(2026, 1, 1), "until": date(2026, 12, 31), "words": [], "within": None}


def _answer(request: httpx.Request) -> httpx.Response:
    view = request.url.params.get("view_id")
    if view == "10":
        return httpx.Response(200, text=saved("captions_board.html"))
    if view == "7":
        return httpx.Response(200, text=saved("captions_committee.html"))
    if view == "190":
        return httpx.Response(200, text='<table id="archive"></table>')
    if view == "6":
        return httpx.Response(200, text="<html>We are down for maintenance</html>")
    if view == "20":
        return httpx.Response(500)
    raise AssertionError(request.url)


@pytest.mark.asyncio
async def test_the_meetings_of_every_body(clock: Clock) -> None:
    pretended = Pretended(clock, _answer)
    listed = await CaptionsReader(pretended.client).list(SOURCE, **RANGE, cursor=0)

    first = listed.documents[0]
    assert (first.key, first.locator, first.date) == ("53799", "10-53799", "2026-12-15")
    assert first.url == f"{BASE}/MediaPlayer.php?view_id=10&clip_id=53799"
    assert first.title == "Board of Supervisors, meeting of 2026-12-15"
    assert first.published_by == "Board of Supervisors"
    # The second meeting of the committee has no captions yet.
    assert [one.ready for one in listed.documents] == [True, True, True, True, False]
    assert {one.published_by for one in listed.documents[3:]} == {"Budget and Finance Committee"}
    # The press conferences of the mayor and the city's own programs are no meetings.
    assert pretended.paths == [
        f"/ViewPublisher.php?view_id={view}" for view in ("10", "7", "190", "20", "6")
    ]
    assert listed.gaps == (
        "The meeting list of Planning Commission failed. "
        "sanfrancisco.granicus.com answered HTTP 500. Try again later.",
        "The meeting list of Board of Appeals failed. "
        "The video archive shows no table of meetings. "
        "Its pages may have changed, so open the original site instead.",
    )
    assert listed.next_cursor is None


@pytest.mark.asyncio
async def test_only_the_days_asked_for(clock: Clock) -> None:
    reader = CaptionsReader(Pretended(clock, _answer).client)
    days = RANGE | {"since": date(2026, 12, 8), "until": date(2026, 12, 10)}
    listed = await reader.list(SOURCE, **days, cursor=0)
    board = [one for one in listed.documents if one.published_by == "Board of Supervisors"]
    assert [one.date for one in board] == ["2026-12-10", "2026-12-08"]


@pytest.mark.asyncio
async def test_a_list_in_parts_misses_no_body(clock: Clock) -> None:
    def slowly(request: httpx.Request) -> httpx.Response:
        clock.now += 4
        return _answer(request)

    pretended, cursor, keys, cursors = Pretended(clock, slowly), 0, [], []
    while cursor is not None:
        began = clock()
        listed = await CaptionsReader(pretended.client).list(SOURCE, **RANGE, cursor=cursor)
        assert clock() - began <= 19
        keys += [one.key for one in listed.documents]
        cursor = listed.next_cursor
        cursors.append(cursor)
    whole = await CaptionsReader(Pretended(clock, _answer).client).list(SOURCE, **RANGE, cursor=0)
    assert (keys, len(cursors) > 1) == ([one.key for one in whole.documents], True)


@pytest.mark.asyncio
async def test_a_recording_without_a_date_is_named_as_a_gap(clock: Clock) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        response = _answer(request)
        return httpx.Response(response.status_code, text=response.text.replace("12/10/26", "soon"))

    listed = await CaptionsReader(Pretended(clock, answer).client).list(SOURCE, **RANGE, cursor=0)
    assert "Recordings of Board of Supervisors without a date were left out: 1." in listed.gaps


@pytest.mark.asyncio
@pytest.mark.parametrize("page", ["", "<html>Hello</html>"])
async def test_an_archive_without_its_menu_is_an_error(clock: Clock, page: str) -> None:
    reader = CaptionsReader(Pretended(clock, lambda request: httpx.Response(200, text=page)).client)
    with pytest.raises(SourceQueryError, match="no list of meeting bodies"):
        await reader.list(SOURCE, **RANGE, cursor=0)


@pytest.mark.asyncio
async def test_the_captions_of_one_meeting(clock: Clock) -> None:
    pretended = Pretended(clock, lambda request: httpx.Response(200, content=b"WEBVTT\n\n"))
    raw = await CaptionsReader(pretended.client).fetch(SOURCE, "10-53799")
    assert raw == Raw(b"WEBVTT\n\n", "text/vtt", f"{BASE}/MediaPlayer.php?view_id=10&clip_id=53799")
    assert pretended.paths == ["/videos/53799/captions.vtt"]


@pytest.mark.asyncio
@pytest.mark.parametrize("locator", ["", "10", "10-1/../2", "10-0", "10-1\n", "10-١", "a-1"])
async def test_a_made_up_locator_sends_nothing(clock: Clock, locator: str) -> None:
    pretended = Pretended(clock, _answer)
    with pytest.raises(SourceQueryError) as caught:
        await CaptionsReader(pretended.client).fetch(SOURCE, locator)
    assert (caught.value.code, pretended.requests) == ("INVALID_QUERY_ARGUMENT", [])


@pytest.mark.asyncio
async def test_a_cursor_that_nobody_gave(clock: Clock) -> None:
    for cursor in (-1, 99):
        with pytest.raises(SourceQueryError) as caught:
            await CaptionsReader(Pretended(clock, _answer).client).list(
                SOURCE, **RANGE, cursor=cursor
            )
        assert caught.value.argument == "cursor"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "words"),
    [
        (httpx.Response(500, text="<html>"), "no captions for recording 9999999"),
        (httpx.Response(200, text="<html>Scheduled maintenance</html>"), "Try again later"),
    ],
)
async def test_no_captions_came(clock: Clock, answer: httpx.Response, words: str) -> None:
    reader = CaptionsReader(Pretended(clock, lambda request: answer).client)
    with pytest.raises(SourceQueryError, match=words) as caught:
        await reader.fetch(SOURCE, "10-9999999")
    assert caught.value.code == "SOURCE_UNAVAILABLE"
