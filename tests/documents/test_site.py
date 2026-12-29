from __future__ import annotations

import asyncio

import httpx
import pytest

from opencivicquery.documents.readers.site import Part, Site, iso_day, phrases
from opencivicquery.documents.types import Document, NotFound
from opencivicquery.sources import sfgovtv
from opencivicquery.sources.base import SourceError, SourceQueryError

from .sites import Clock, Pretended, clock_fixture  # noqa: F401

HOST = "example.org"


def _site(pretended: Pretended, host: str = HOST) -> Site:
    return Site(frozenset({host}), pretended.client)


@pytest.mark.asyncio
async def test_one_request_a_second_under_one_name(clock: Clock) -> None:
    pretended = Pretended(clock, lambda request: httpx.Response(200, text="ok"))
    # Two readers of one host take turns as well.
    await asyncio.gather(*(_site(pretended).get(f"https://{HOST}/{number}") for number in range(4)))
    assert pretended.times == [1000.0, 1001.0, 1002.0, 1003.0]
    assert {request.headers["user-agent"] for request in pretended.requests} == {
        "OpenCivicQuery/0.1.0"
    }


@pytest.mark.asyncio
async def test_another_host_is_never_asked(clock: Clock) -> None:
    pretended = Pretended(clock, lambda request: httpx.Response(200))
    for url in ("https://elsewhere.org/", f"https://{HOST}@elsewhere.org/", f"https://{HOST}:8/"):
        with pytest.raises(SourceError):
            await _site(pretended).get(url)
    assert pretended.requests == []


@pytest.mark.parametrize(
    ("status", "location", "code"),
    [
        (404, "", "NOT_FOUND"),
        (410, "", "NOT_FOUND"),
        (404, "https://[no address]", "NOT_FOUND"),
        (302, "/gone?why=1", "NOT_FOUND"),
        (302, "https://elsewhere.org/gone", "SOURCE_UNAVAILABLE"),
        (301, "/new", "SOURCE_UNAVAILABLE"),
        (403, "", "SOURCE_UNAVAILABLE"),
        (500, "", "SOURCE_UNAVAILABLE"),
    ],
)
@pytest.mark.asyncio
async def test_status_codes(clock: Clock, status: int, location: str, code: str) -> None:
    pretended = Pretended(
        clock, lambda request: httpx.Response(status, headers={"location": location})
    )
    with pytest.raises(SourceQueryError) as caught:
        await _site(pretended).get(f"https://{HOST}/", gone="/gone")
    assert (caught.value.code, caught.value.http_status) == (code, status)
    assert isinstance(caught.value, NotFound) is (code == "NOT_FOUND")
    assert len(pretended.requests) == 1


@pytest.mark.parametrize("host", [HOST, sfgovtv.SFGOVTV_HOST])
@pytest.mark.asyncio
async def test_a_site_that_asks_for_a_pause_gets_one(clock: Clock, host: str) -> None:
    pretended = Pretended(clock, lambda request: httpx.Response(429))
    for _ in range(3):
        with pytest.raises(SourceQueryError) as caught:
            await _site(pretended, host).get(f"https://{host}/")
        assert caught.value.code == "SOURCE_RATE_LIMITED"
    assert len(pretended.requests) == 1
    clock.now += 60
    with pytest.raises(SourceQueryError):
        await _site(pretended, host).get(f"https://{host}/")
    assert len(pretended.requests) == 2


@pytest.mark.asyncio
async def test_a_wait_that_does_not_fit_is_refused(clock: Clock) -> None:
    pretended = Pretended(clock, lambda request: httpx.Response(200))
    site = _site(pretended)
    await site.get(f"https://{HOST}/", pause=10)
    with pytest.raises(SourceQueryError) as caught:
        await site.get(f"https://{HOST}/", pause=10, seconds=5)
    assert caught.value.code == "SOURCE_BUSY"
    # The one that was refused holds no turn.
    await site.get(f"https://{HOST}/", pause=10, seconds=15)
    assert pretended.times == [1000.0, 1010.0]


@pytest.mark.asyncio
async def test_the_video_archive_shares_the_turns_of_the_older_tools(clock: Clock) -> None:
    host = sfgovtv.SFGOVTV_HOST
    pretended = Pretended(clock, lambda request: httpx.Response(200))
    site = _site(pretended, host)
    async with sfgovtv._PACING._lock:
        # An older tool is reading.
        with pytest.raises(SourceQueryError) as caught:
            await site.get(f"https://{host}/", seconds=0.01)
    assert (caught.value.code, pretended.requests) == ("SOURCE_BUSY", [])
    await site.get(f"https://{host}/")
    await site.get(f"https://{host}/")
    assert pretended.times[1] - pretended.times[0] == 1


@pytest.mark.asyncio
async def test_a_slow_answer_ends_in_time(clock: Clock) -> None:
    never = asyncio.Event()

    async def handle(request: httpx.Request) -> httpx.Response:
        await never.wait()
        return httpx.Response(200)

    site = Site(frozenset({HOST}), httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    with pytest.raises(SourceQueryError) as caught:
        await site.get(f"https://{HOST}/", seconds=0.01)
    assert caught.value.code == "SOURCE_TIMEOUT"


# --- Parts of a list ------------------------------------------------------------------------


def _document(key: str) -> Document:
    return Document(key=key, locator=key, url=key, title=key)


async def _walk(clock: Clock, unit_seconds: dict[str, float], errors: dict[str, str]) -> list:
    units, cursor, parts = list(unit_seconds), 0, []

    while cursor is not None:
        part = Part()

        async def read(unit: str) -> tuple[list[Document], list[str]]:
            clock.now += unit_seconds[unit]
            if unit in errors:
                raise SourceQueryError(f"{unit} failed.", code=errors[unit])
            return [_document(unit)], []

        listed = await part.of(units, cursor, read, name=str, each=3)
        parts.append(([one.key for one in listed.documents], listed.next_cursor, listed.gaps))
        cursor = listed.next_cursor
    return parts


@pytest.mark.asyncio
async def test_a_list_goes_on_where_its_time_ended(clock: Clock) -> None:
    assert await _walk(clock, {"a": 5, "b": 5, "c": 5, "d": 5}, {}) == [
        (["a", "b", "c"], 3, ()),
        (["d"], None, ()),
    ]


@pytest.mark.asyncio
async def test_what_failed_is_a_gap_and_what_came_too_late_comes_next(clock: Clock) -> None:
    assert await _walk(clock, {"a": 1, "b": 1, "c": 1}, {"b": "SOURCE_UNAVAILABLE"}) == [
        (["a", "c"], None, ("b failed. b failed.",))
    ]
    # One that is too slow begins the next part, and only there, with all the time, it is a gap.
    assert await _walk(clock, {"a": 1, "b": 14, "c": 1}, {"b": "SOURCE_TIMEOUT"}) == [
        (["a"], 1, ()),
        ([], 2, ("b failed. b failed.",)),
        (["c"], None, ()),
    ]


@pytest.mark.asyncio
async def test_a_busy_site_is_never_a_gap(clock: Clock) -> None:
    with pytest.raises(SourceQueryError) as caught:
        await _walk(clock, {"a": 1, "b": 1}, {"b": "SOURCE_BUSY"})
    assert caught.value.code == "SOURCE_BUSY"


@pytest.mark.asyncio
async def test_a_list_that_failed_as_a_whole_raises(clock: Clock) -> None:
    with pytest.raises(SourceQueryError, match="b failed"):
        await _walk(clock, {"a": 1, "b": 1}, dict.fromkeys("ab", "SOURCE_UNAVAILABLE"))


def test_phrases_carry_no_search_syntax() -> None:
    assert phrases(['Bay  Paper" or "x', "Bay Paper", "baypaper.org", "Bay Paper", ' " ']) == [
        '"Bay Paper or x"',
        '"Bay Paper"',
        '"baypaper.org"',
    ]
    with pytest.raises(SourceQueryError):
        phrases([' " '])


def test_days() -> None:
    assert (iso_day("26", "6", "23"), iso_day("2026", "02", "30")) == ("2026-06-23", "")


@pytest.mark.asyncio
async def test_requests_that_wait_when_the_site_asks_for_a_pause_stay_here(clock: Clock) -> None:
    turn, real = asyncio.Event(), clock.sleep

    async def sleep(seconds: float) -> None:
        await turn.wait()
        await real(seconds)

    asyncio.sleep = sleep  # The clock fixture puts the real one back.
    pretended = Pretended(clock, lambda request: httpx.Response(429))
    site = _site(pretended)
    asked = [asyncio.create_task(site.get(f"https://{HOST}/{number}")) for number in range(12)]
    while len(pretended.requests) < 1:
        await asyncio.wait(asked, timeout=0.001)
    turn.set()
    errors = await asyncio.gather(*asked, return_exceptions=True)
    assert [error.code for error in errors] == ["SOURCE_RATE_LIMITED"] * 12
    assert len(pretended.requests) == 1


@pytest.mark.asyncio
async def test_a_turn_shared_with_other_tools(clock: Clock) -> None:
    waited: list[float] = []

    async def turn() -> None:
        waited.append(clock())

    pretended = Pretended(clock, lambda request: httpx.Response(200))
    await Site(frozenset({HOST}), pretended.client, shared_turn=turn).get(f"https://{HOST}/")
    assert waited == pretended.times

    async def never() -> None:
        await asyncio.Event().wait()

    site = Site(frozenset({HOST}), pretended.client, shared_turn=never)
    with pytest.raises(SourceQueryError) as caught:
        await site.get(f"https://{HOST}/", seconds=1.01)
    assert (caught.value.code, len(pretended.requests)) == ("SOURCE_BUSY", 1)
