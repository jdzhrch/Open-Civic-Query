"""Helpers for the tests of the readers: a pretended site and a clock that only moves when asked."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from opencivicquery.documents.readers import site
from opencivicquery.documents.types import DocumentSource, Publisher
from opencivicquery.sources import sfgovtv
from opencivicquery.sources.http import LookupPacing

FIXTURES = Path(__file__).parent / "fixtures"


def saved(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def source(reader: str, publisher: Publisher = Publisher.GOVERNMENT, **settings: Any):
    return DocumentSource(
        key="source",
        area="here",
        name="A source",
        publisher=publisher,
        site="A site",
        kind="document",
        reader=reader,
        checked_on=date(2026, 12, 29),
        settings=settings,
    )


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(name="clock", autouse=True)
def clock_fixture(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(site, "time", SimpleNamespace(monotonic=clock))
    monkeypatch.setattr(asyncio, "sleep", clock.sleep)
    monkeypatch.setattr(site, "_LANES", {})
    monkeypatch.setattr(
        sfgovtv, "_PACING", LookupPacing("SFGovTV archive", clock=clock, sleep=clock.sleep)
    )
    return clock


class Pretended:
    """Answers requests with a function of the test and remembers them with their time."""

    def __init__(self, clock: Clock, answer: Callable[[httpx.Request], httpx.Response]) -> None:
        self.requests: list[httpx.Request] = []
        self.times: list[float] = []

        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            self.times.append(clock())
            return answer(request)

        self.client = httpx.AsyncClient(transport=httpx.MockTransport(handle))

    @property
    def paths(self) -> list[str]:
        return [request.url.raw_path.decode() for request in self.requests]
