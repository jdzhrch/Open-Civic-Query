from __future__ import annotations

import asyncio

import httpx
import pytest

from opencivicquery.sources import legistar as legistar_module
from opencivicquery.sources.base import SourceQueryError
from opencivicquery.sources.legistar import LEGISTAR_HOST, Legistar, PageStatusError


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["oakland", "sfgov", "nyc", "phila", "another-city"])
async def test_the_request_identity_applies_to_every_client(name: str) -> None:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        source = Legistar(client=client, tokens={"nyc": "test-token"})
        found = await source.find_meetings(
            client=name, start_date="2026-11-01", end_date="2026-11-30"
        ).run()

    (request,) = requests
    assert request.url.host == LEGISTAR_HOST
    assert request.headers["User-Agent"].startswith("Mozilla/5.0 ")
    assert (request.url.params.get("token") == "test-token") is (name == "nyc")
    assert "test-token" not in repr(found)


@pytest.mark.asyncio
async def test_concurrent_api_and_page_requests_share_the_one_second_interval() -> None:
    assert legistar_module.REQUEST_INTERVAL_SECONDS == 1.0
    starts: list[float] = []
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        starts.append(asyncio.get_running_loop().time())
        requests.append(request)
        if request.url.host == LEGISTAR_HOST:
            return httpx.Response(200, json=[])
        if "cookie" in request.headers:
            return httpx.Response(403)
        return httpx.Response(
            200, text="<html></html>", headers={"Set-Cookie": "Setting-60-Calendar Year=2026"}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        source = Legistar(client=client)
        answers = await asyncio.gather(
            source._get("oakland", "events", {}),
            source._calendar_prefix("https://sfgov.legistar.com/Calendar.aspx"),
            source._calendar_page(
                "sfgov", "https://sfgov.legistar.com/Calendar.aspx", "60", "2026", True
            ),
            source._page("nyc", "MeetingDetail.aspx"),
            source._page("phila", "Legislation.aspx", form={"search": "housing"}),
            return_exceptions=True,
        )

    assert len(requests) == 5
    assert all(later - earlier >= 0.99 for earlier, later in zip(starts, starts[1:], strict=False))
    assert all(request.headers["User-Agent"].startswith("Mozilla/5.0 ") for request in requests)
    assert isinstance(answers[2], PageStatusError)
    assert not any(isinstance(answer, BaseException) for answer in [*answers[:2], *answers[3:]])


@pytest.mark.asyncio
async def test_a_request_that_times_out_in_the_queue_sends_nothing_and_releases_its_turn() -> None:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        source = Legistar(client=client)
        await source._get("oakland", "events", {})
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.02):
                await source._get("sfgov", "events", {})
        assert len(requests) == 1
        await asyncio.wait_for(source._get("nyc", "events", {}), timeout=2)

    assert [request.url.path for request in requests] == ["/v1/oakland/events", "/v1/nyc/events"]


@pytest.mark.asyncio
async def test_a_token_refusal_still_stops_at_the_api() -> None:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(403)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        source = Legistar(client=client, tokens={"nyc": "test-token"})
        with pytest.raises(SourceQueryError) as caught:
            await source.find_meetings(
                client="nyc", start_date="2026-11-01", end_date="2026-11-30"
            ).run()

    assert caught.value.code == "TOKEN_REJECTED"
    assert len(requests) == 1
    assert requests[0].url.host == LEGISTAR_HOST
