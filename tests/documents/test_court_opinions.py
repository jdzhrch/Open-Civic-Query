from __future__ import annotations

import json
from datetime import date

import httpx
import pytest

from opencivicquery.documents.readers.court_opinions import CourtOpinionsReader
from opencivicquery.documents.types import NotFound, Publisher
from opencivicquery.sources.base import SourceQueryError

from .sites import Clock, Pretended, clock_fixture, source  # noqa: F401

SOURCE = source("court_opinions", Publisher.COURT)
KEY = "test-key-0123456789"
PACKAGE = "USCOURTS-cand-3_25-cv-09473"
RANGE = {"since": date(2026, 1, 1), "until": date(2026, 12, 31), "within": None, "cursor": 0}
WORDS = ["Bay Paper", "baypaper.org"]
OPINION = {
    "title": "Claros v. Albarran et al",
    "packageId": PACKAGE,
    "granuleId": f"{PACKAGE}-4",
    "governmentAuthor": ["United States District Court Northern District of California"],
    "dateIssued": "2026-08-14",
    "collectionCode": "USCOURTS",
}


def _reader(pretended: Pretended, key: str | None = KEY) -> CourtOpinionsReader:
    return CourtOpinionsReader(pretended.client, api_key=key)


def _found(count: int, *results: dict) -> httpx.Response:
    return httpx.Response(200, json={"count": count, "results": list(results)})


@pytest.mark.asyncio
async def test_opinions_with_one_of_the_phrases(clock: Clock) -> None:
    pretended = Pretended(clock, lambda request: _found(1, OPINION))
    listed = await _reader(pretended).list(SOURCE, **RANGE, words=WORDS)
    (only,) = listed.documents
    assert only.key == only.locator == f"{PACKAGE}-4"
    assert only.url == f"https://www.govinfo.gov/content/pkg/{PACKAGE}/pdf/{PACKAGE}-4.pdf"
    assert (only.title, only.date) == ("Claros v. Albarran et al", "2026-08-14")
    assert only.published_by == "United States District Court Northern District of California"
    assert listed.gaps == ()

    (request,) = pretended.requests
    assert str(request.url) == "https://api.govinfo.gov/search"
    assert json.loads(request.content)["query"] == (
        "collection:(USCOURTS) and publishdate:range(2026-01-01,2026-12-31) "
        'and ("Bay Paper" or "baypaper.org")'
    )


@pytest.mark.asyncio
async def test_none_and_too_many(clock: Clock) -> None:
    nothing = await _reader(Pretended(clock, lambda request: _found(0))).list(
        SOURCE, **RANGE, words=WORDS
    )
    assert (nothing.documents, nothing.gaps) == ([], ())
    many = await _reader(Pretended(clock, lambda request: _found(1200, OPINION))).list(
        SOURCE, **RANGE, words=WORDS
    )
    assert many.gaps == ("GovInfo counts 1200 opinions and gave the latest 1.",)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (httpx.Response(200, json={"count": 1, "results": []}), None),
        (httpx.Response(200, json={"results": []}), "SOURCE_ERROR"),
        (httpx.Response(200, text="<html>"), "SOURCE_ERROR"),
        (httpx.Response(401, json={"error": {"message": KEY}}), "SOURCE_ACCESS_DENIED"),
        (httpx.Response(429), "SOURCE_RATE_LIMITED"),
        (httpx.Response(503), "SOURCE_UNAVAILABLE"),
    ],
)
async def test_a_search_that_failed(clock: Clock, answer: httpx.Response, code: str | None) -> None:
    reader = _reader(Pretended(clock, lambda request: answer))
    if code is None:
        assert (await reader.list(SOURCE, **RANGE, words=WORDS)).gaps
        return
    with pytest.raises(SourceQueryError) as caught:
        await reader.list(SOURCE, **RANGE, words=WORDS)
    assert caught.value.code == code
    assert KEY not in str(caught.value) + str(caught.value.tool_error())


@pytest.mark.asyncio
async def test_no_key_and_no_words_send_nothing(clock: Clock) -> None:
    pretended = Pretended(clock, lambda request: _found(0))
    with pytest.raises(SourceQueryError) as caught:
        await _reader(pretended, None).list(SOURCE, **RANGE, words=WORDS)
    assert caught.value.code == "SOURCE_NOT_CONFIGURED"
    with pytest.raises(SourceQueryError) as caught:
        await _reader(pretended).list(SOURCE, **RANGE, words=[])
    assert (caught.value.argument, pretended.requests) == ("words", [])


@pytest.mark.asyncio
async def test_an_opinion_comes_from_the_public_site_without_the_key(clock: Clock) -> None:
    pretended = Pretended(
        clock,
        lambda request: (
            httpx.Response(200, content=b"%PDF-", headers={"content-type": "application/pdf"})
            if request.url.path.endswith("-4.pdf")
            else httpx.Response(302, headers={"location": "https://www.govinfo.gov/error"})
        ),
    )
    raw = await _reader(pretended).fetch(SOURCE, f"{PACKAGE}-4")
    assert raw.url == f"https://www.govinfo.gov/content/pkg/{PACKAGE}/pdf/{PACKAGE}-4.pdf"
    assert str(pretended.requests[0].url) == raw.url
    assert KEY not in str(pretended.requests[0].headers)
    with pytest.raises(NotFound):
        await _reader(pretended).fetch(SOURCE, f"{PACKAGE}-999")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "locator", ["", PACKAGE + "-x", "BILLS-119hr1-1", "USCOURTS-a-../../x-1", PACKAGE + "-4\n"]
)
async def test_a_made_up_locator_sends_nothing(clock: Clock, locator: str) -> None:
    pretended = Pretended(clock, lambda request: _found(0))
    with pytest.raises(SourceQueryError) as caught:
        await _reader(pretended).fetch(SOURCE, locator)
    assert (caught.value.code, pretended.requests) == ("INVALID_QUERY_ARGUMENT", [])


@pytest.mark.asyncio
async def test_an_error_page_is_not_an_opinion(clock: Clock) -> None:
    pretended = Pretended(clock, lambda request: httpx.Response(200, text="<p>Maintenance</p>"))
    with pytest.raises(SourceQueryError) as caught:
        await _reader(pretended).fetch(SOURCE, f"{PACKAGE}-4")
    assert caught.value.code == "SOURCE_UNAVAILABLE"
