from __future__ import annotations

from datetime import date

import httpx
import pytest

from opencivicquery.documents.readers.sitemap import SitemapReader
from opencivicquery.documents.types import NotFound, Publisher
from opencivicquery.sources.base import SourceQueryError

from .sites import Clock, Pretended, clock_fixture, saved, source  # noqa: F401

SOURCE = source(
    "sitemap", Publisher.GROUP, host="indivisiblesf.org", sections=["blog", "call-scripts"]
)
ARTICLE = '<script>{"datePublished":"2026-09-01T10:00:00-0700"}</script><p>An article</p>'
RANGE = {"since": date(2026, 1, 1), "until": date(2026, 12, 31), "words": [], "within": None}


def _answer(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/sitemap.xml":
        return httpx.Response(200, text=saved("sitemap.xml"))
    return httpx.Response(200, text=ARTICLE, headers={"content-type": "text/html"})


@pytest.mark.asyncio
async def test_the_articles_of_the_sections(clock: Clock) -> None:
    listed = await SitemapReader(Pretended(clock, _answer).client).list(SOURCE, **RANGE, cursor=0)
    assert [(one.key, one.date) for one in listed.documents] == [
        ("blog/2026/09/01/sfo-no-action-to-restrain-ice", "2026-09-01"),
        ("call-scripts/2026/1/3/all-mocs-no-war-on-venezuela", "2026-01-03"),
        # Two whose address gives no day, changed since the range began. The one last changed in
        # 2025, the one of 2024, the section itself and the page of a tag are left out.
        ("call-scripts/oppose-fisa-reauthorization", ""),
        ("blog/the-rhetoric-game-a-guide-to-messaging-and-debate", ""),
    ]
    first = listed.documents[0]
    assert first.locator == first.key
    assert first.url == f"https://indivisiblesf.org/{first.key}"
    assert (first.title, first.published_by) == ("Sfo no action to restrain ice", "A site")
    assert listed.next_cursor is None


@pytest.mark.asyncio
async def test_parts_of_a_hundred(clock: Clock) -> None:
    entries = "".join(
        f"<url><loc>https://growsf.org/news/2026-03-{1 + n % 28:02d}-story-{n}/</loc></url>"
        for n in range(230)
    )
    growsf = source("sitemap", host="growsf.org", sections=["news"])
    pretended = Pretended(clock, lambda request: httpx.Response(200, text=entries))
    keys, cursor, sizes = [], 0, []
    while cursor is not None:
        listed = await SitemapReader(pretended.client).list(growsf, **RANGE, cursor=cursor)
        keys += [one.key for one in listed.documents]
        sizes.append(len(listed.documents))
        cursor = listed.next_cursor
    assert (sizes, len(set(keys))) == ([100, 100, 30], 230)


@pytest.mark.asyncio
async def test_an_article_opens_only_when_the_sitemap_lists_it(clock: Clock) -> None:
    pretended = Pretended(clock, _answer)
    reader = SitemapReader(pretended.client)
    path = "blog/2026/09/01/sfo-no-action-to-restrain-ice"
    raw = await reader.fetch(SOURCE, path)
    assert (raw.url, raw.content_type) == (f"https://indivisiblesf.org/{path}", "text/html")
    # The sitemap is not read again for one that it is known to list.
    await reader.fetch(SOURCE, path)
    assert pretended.paths == ["/sitemap.xml", f"/{path}", f"/{path}"]
    with pytest.raises(NotFound, match="Call list_civic_documents again"):
        await reader.fetch(SOURCE, "blog/2026/09/01/something-else")
    assert pretended.paths[3:] == ["/sitemap.xml"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "locator",
    ["", "about", "blog", "admin/2026/1/1/x", "blog/../admin", "blog//x", "blog/x?y=1", "/blog/x"],
)
async def test_a_made_up_locator_sends_nothing(clock: Clock, locator: str) -> None:
    pretended = Pretended(clock, _answer)
    with pytest.raises(SourceQueryError) as caught:
        await SitemapReader(pretended.client).fetch(SOURCE, locator)
    assert (caught.value.code, pretended.requests) == ("INVALID_QUERY_ARGUMENT", [])


@pytest.mark.asyncio
@pytest.mark.parametrize("page", ["", "<sitemapindex></sitemapindex>", "<html>moved</html>"])
async def test_a_sitemap_without_articles_is_an_error(clock: Clock, page: str) -> None:
    pretended = Pretended(clock, lambda request: httpx.Response(200, text=page))
    with pytest.raises(SourceQueryError, match="lists no dated articles"):
        await SitemapReader(pretended.client).list(SOURCE, **RANGE, cursor=0)


@pytest.mark.asyncio
async def test_an_error_page_is_not_an_article(clock: Clock) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/sitemap.xml":
            return _answer(request)
        return httpx.Response(200, text="<title>Scheduled maintenance</title>")

    with pytest.raises(SourceQueryError) as caught:
        await SitemapReader(Pretended(clock, answer).client).fetch(
            SOURCE, "blog/2026/09/01/sfo-no-action-to-restrain-ice"
        )
    assert caught.value.code == "SOURCE_UNAVAILABLE"
