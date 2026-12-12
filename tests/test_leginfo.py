from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from opencivicquery.sources import leginfo
from opencivicquery.sources.base import SourceError, SourceQueryError
from opencivicquery.sources.leginfo import CaliforniaBillText, bill_text_url, parse_bill_text

PAGE = (Path(__file__).parent / "fixtures/openstates/bill_text_sb79.html").read_text()
URL = bill_text_url("SB 79", "20252026")


@pytest.mark.parametrize(
    ("bill", "session", "identifier"),
    [
        ("SB 79", "20252026", "202520260SB79"),
        ("AB 1", "20232024 Special Session 2", "202320242AB1"),
        ("ACA 13", "20232024", "202320240ACA13"),
    ],
)
def test_the_text_address_uses_only_the_measure_and_session(
    bill: str, session: str, identifier: str
) -> None:
    assert bill_text_url(bill, session) == f"{leginfo.TEXT_URL}?bill_id={identifier}"


@pytest.mark.parametrize(
    ("bill", "session"),
    [("../../x", "20252026"), ("SB 79&version=old", "20252026"), ("SB 79", "https://evil.test")],
)
def test_bad_identifiers_cannot_become_a_text_address(bill: str, session: str) -> None:
    with pytest.raises(SourceError):
        bill_text_url(bill, session)


def test_the_body_keeps_sections_and_amendment_marks_without_the_digest_or_navigation() -> None:
    read = parse_bill_text(PAGE, URL)
    assert "SECTION 1." in read.text
    assert "~~old words~~" in read.text
    assert "*new words*" in read.text
    assert "SEC. 2. This final synthetic provision" in read.text
    assert "synthetic digest" not in read.text and "footer" not in read.text
    assert "AMENDED IN ASSEMBLY" in read.version
    assert read.url == URL


def test_resolutions_use_the_resolution_text_region() -> None:
    page = (
        PAGE.replace('id="bill"', 'class="Resolution"')
        .replace('<div class="Resolution">', '<span class="Resolution">')
        .replace("</div>\n<footer>", "</span>\n<footer>")
    )
    assert "final synthetic provision" in parse_bill_text(page, URL).text


@pytest.mark.parametrize(
    "page",
    [
        "<html><h1>Access Denied</h1><script>checkBrowser()</script></html>",
        PAGE.replace('id="bill"', 'id="digest-only"'),
        PAGE.replace("Senate Bill No. 79", "Assembly Bill No. 80"),
        PAGE.replace("</div>\n<footer>", "\n<footer>"),
        PAGE.replace("<footer>", '<div id="bill">Another body</div><footer>'),
    ],
)
def test_unread_or_wrong_bill_pages_never_count_as_bill_text(page: str) -> None:
    with pytest.raises(SourceError):
        parse_bill_text(page, URL)


def test_scripts_and_hidden_text_do_not_enter_the_body() -> None:
    page = PAGE.replace(
        "<h2>SECTION 1.</h2>",
        "<h2>SECTION 1.</h2><script>secretScript()</script><span hidden>hidden words</span>"
        '<span style="display: none">other hidden words</span>',
    )
    text = parse_bill_text(page, URL).text
    assert "secretScript" not in text and "hidden words" not in text


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def read(self) -> float:
        return self.now

    async def sleep(self, delay: float) -> None:
        self.now += delay


@pytest.mark.asyncio
async def test_text_reads_are_serial_and_one_second_apart_without_keys_or_version_selectors() -> (
    None
):
    clock = Clock()
    requests: list[httpx.Request] = []
    starts: list[float] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        starts.append(clock.now)
        return httpx.Response(200, text=PAGE)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        source = CaliforniaBillText(client=client, clock=clock.read, sleep=clock.sleep)
        await asyncio.gather(source.read("SB 79", "20252026"), source.read("SB 79", "20252026"))

    assert starts == [0, 1]
    assert all(request.method == "GET" and str(request.url) == URL for request in requests)
    assert all("X-API-KEY" not in request.headers for request in requests)
    assert all(request.headers["User-Agent"].startswith("Mozilla/5.0 ") for request in requests)


@pytest.mark.asyncio
async def test_redirects_do_not_leave_the_text_page_even_if_the_supplied_client_allows_them() -> (
    None
):
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/metadata"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), follow_redirects=True
    ) as client:
        with pytest.raises(SourceQueryError) as caught:
            await CaliforniaBillText(client=client).read("SB 79", "20252026")

    assert caught.value.http_status == 302
    assert len(requests) == 1 and str(requests[0].url) == URL


@pytest.mark.asyncio
async def test_a_rate_limit_pauses_text_requests_for_a_minute_without_retry() -> None:
    clock = Clock()
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(429) if len(requests) == 1 else httpx.Response(200, text=PAGE)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        source = CaliforniaBillText(client=client, clock=clock.read, sleep=clock.sleep)
        for _ in range(2):
            with pytest.raises(SourceQueryError):
                await source.read("SB 79", "20252026")
        assert len(requests) == 1
        clock.now = 60
        assert "SECTION 1." in (await source.read("SB 79", "20252026")).text


@pytest.mark.asyncio
async def test_a_stalled_read_ends_within_its_own_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(leginfo, "TEXT_TIMEOUT_SECONDS", 0.01)

    async def handle(_: httpx.Request) -> httpx.Response:
        await asyncio.Event().wait()
        raise AssertionError("The stalled read should have been cancelled")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(TimeoutError):
            await CaliforniaBillText(client=client).read("SB 79", "20252026")
