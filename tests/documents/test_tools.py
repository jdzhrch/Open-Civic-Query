"""The two document tools as a client sees them, and the older tools beside them."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from pydantic import SecretStr
from starlette.testclient import TestClient

from opencivicquery import mcp_server
from opencivicquery.audit import AuditLogger
from opencivicquery.config import RuntimeSettings
from opencivicquery.documents.types import Document, Listed, NoText, Raw
from opencivicquery.mcp_server import create_server
from opencivicquery.sources.base import SourceQueryError

BEFORE = json.loads((Path(__file__).parent / "tools_before.json").read_text())
NEW = {"list_civic_documents", "read_civic_document"}
REPORTS = {"place": "san_francisco", "source": "analyst"}
READ = {"document_id": "san_francisco/analyst/1", "words": ["Bay Paper"]}


class FakeReader:
    hosts = frozenset({"example.org"})

    def __init__(self) -> None:
        self.answer: Listed | Raw | Exception | float = Listed([])

    async def _given(self) -> Any:
        if isinstance(self.answer, float):
            await asyncio.sleep(self.answer)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    async def list(self, source: Any, **asked: Any) -> Any:
        return await self._given()

    async def fetch(self, source: Any, locator: str) -> Any:
        return await self._given()

    async def close(self) -> None: ...


@pytest.fixture
def reader(monkeypatch: pytest.MonkeyPatch) -> FakeReader:
    fake = FakeReader()

    class Every(dict[str, Callable[[], FakeReader]]):
        def __missing__(self, name: str) -> Callable[[], FakeReader]:
            return lambda: fake

    monkeypatch.setattr(mcp_server, "site_readers", lambda **_: Every())
    return fake


@pytest.fixture
def settings(local_config_path: Path, tmp_path: Path) -> RuntimeSettings:
    return RuntimeSettings(config_path=local_config_path, snapshot_path=tmp_path)


@pytest.fixture
def audit(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> Any:
    name = "test.documents.audit"
    monkeypatch.setattr(
        mcp_server, "AuditLogger", lambda stream=None: AuditLogger(logging.getLogger(name))
    )
    caplog.set_level(logging.INFO, logger=name)
    return lambda: [json.loads(one.message) for one in caplog.records if one.name == name]


async def call(settings: RuntimeSettings, tool: str, arguments: dict[str, Any]) -> Any:
    async with Client(create_server(settings)) as client:
        return await client.call_tool(tool, arguments)


@pytest.mark.asyncio
async def test_the_older_tools_are_listed_as_before(settings: RuntimeSettings) -> None:
    """tools_before.json holds a hash of each tool as a client saw it before the document tools
    came. When an older tool changes on purpose, change its line there."""
    keyed = settings.model_copy(update={"legiscan_api_key": SecretStr("Abc123" * 3)})
    async with Client(create_server(keyed)) as client:
        listed = {
            tool.name: tool.model_dump(mode="json") for tool in (await client.list_tools()).tools
        }
    now = {
        name: hashlib.sha256(json.dumps(tool, sort_keys=True).encode()).hexdigest()[:16]
        for name, tool in listed.items()
    }

    assert len(BEFORE) == 37
    assert set(now) == set(BEFORE) | NEW
    assert {name: now[name] for name in BEFORE} == BEFORE


@pytest.mark.asyncio
async def test_the_new_tools_need_no_question(settings: RuntimeSettings) -> None:
    async with Client(create_server(settings)) as client:
        listed = {tool.name: tool for tool in (await client.list_tools()).tools}

    assert listed["list_civic_documents"].input_schema["required"] == ["place"]
    assert listed["read_civic_document"].input_schema["required"] == ["document_id"]
    for name in NEW:
        assert listed[name].annotations.read_only_hint is True


@pytest.mark.asyncio
async def test_the_sources_are_listed(settings: RuntimeSettings, reader: FakeReader) -> None:
    result = await call(settings, "list_civic_documents", {"place": "san_francisco"})
    rows = result.structured_content["rows"]

    assert not result.is_error
    assert rows[0]["source"] == "meetings" and rows[-1]["area"] == "national"
    assert all(row["why"] for row in rows if row["publisher"] == "group")


@pytest.mark.asyncio
async def test_an_answer_has_the_usual_shape(
    settings: RuntimeSettings, reader: FakeReader, audit: Any, tmp_path: Path
) -> None:
    document = Document("k", "1", "https://example.org/1", "One", date="2026-05-04")
    reader.answer = Listed([document], 100, ("One page did not open.",))
    answer = (
        await call(settings, "list_civic_documents", {**REPORTS, "program": "night watch"})
    ).structured_content

    assert answer["methodology"]["source"]["source"] == "analyst"
    assert answer["methodology"]["gaps"] == ["One page did not open."]
    assert {"through", "copied_at", "row_grain"} <= set(answer["methodology"])
    assert (answer["completeness"], answer["next_query_args"]) == ("truncated", {"cursor": 201})
    assert list(answer)[-1] == "rows"
    assert answer["presentation_rules"]
    assert answer["snapshot"]["uri"]
    (event,) = audit()
    assert (event["action"], event["status"]) == ("list_civic_documents", "success")
    assert event["arguments"]["program"] == "night watch"
    assert event["reporter_question"] is None

    reader.answer = Raw(b"The Bay Paper wrote.", "text/plain", "https://example.org/1")
    answer = (
        await call(settings, "read_civic_document", {**READ, "reporter_question": "Who wrote?"})
    ).structured_content
    snapshot = next(tmp_path.rglob(f"{answer['snapshot']['snapshot_id']}*")).read_text()

    assert answer["rows"][0]["matches"] == [{"start": 4, "end": 13, "word": "Bay Paper"}]
    assert json.loads(snapshot)["rows"] == answer["rows"]
    assert audit()[-1]["reporter_question"] == "Who wrote?"


@pytest.mark.parametrize(
    ("tool", "arguments", "answer", "code"),
    [
        ("read_civic_document", READ, NoText("A scan."), "NO_TEXT"),
        (
            "read_civic_document",
            {"document_id": "san_francisco/growsf/news/1"},
            Raw(b"An article.", "text/plain", "https://example.org/1"),
            "EXCERPTS_ONLY",
        ),
        ("read_civic_document", {"document_id": "no such"}, None, "INVALID_QUERY_ARGUMENT"),
        ("read_civic_document", {**READ, "words": []}, None, "INVALID_QUERY_ARGUMENT"),
        ("list_civic_documents", {**REPORTS, "since": "May"}, None, "INVALID_QUERY_ARGUMENT"),
        ("list_civic_documents", {"place": "elsewhere"}, None, "INVALID_QUERY_ARGUMENT"),
        (
            "list_civic_documents",
            REPORTS,
            SourceQueryError("The site is down.", code="SOURCE_UNAVAILABLE", http_status=503),
            "SOURCE_UNAVAILABLE",
        ),
    ],
)
@pytest.mark.asyncio
async def test_errors_have_the_usual_shape(
    settings: RuntimeSettings,
    reader: FakeReader,
    audit: Any,
    tool: str,
    arguments: dict[str, Any],
    answer: Any,
    code: str,
) -> None:
    reader.answer = answer
    result = await call(settings, tool, arguments)

    assert result.is_error
    error = result.structured_content["error"]
    assert set(error) == {"code", "message", "argument", "http_status"}
    assert error["code"] == code
    assert audit()[-1]["error_type"] == code


@pytest.mark.parametrize(
    ("tool", "arguments", "limit"),
    [
        ("list_civic_documents", REPORTS, "LIST_SECONDS"),
        ("read_civic_document", READ, "READ_SECONDS"),
    ],
)
@pytest.mark.asyncio
async def test_a_silent_site_ends_in_an_answer(
    settings: RuntimeSettings,
    reader: FakeReader,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    arguments: dict[str, Any],
    limit: str,
) -> None:
    assert mcp_server.LIST_SECONDS < 20 and mcp_server.READ_SECONDS == 170
    monkeypatch.setattr(mcp_server, limit, 0.05)
    reader.answer = 5.0
    result = await call(settings, tool, arguments)
    assert result.structured_content["error"]["code"] == "SOURCE_TIMEOUT"


def test_a_program_can_ask_over_plain_http(settings: RuntimeSettings, reader: FakeReader) -> None:
    app = create_server(settings).streamable_http_app(
        json_response=True, stateless_http=True, host="127.0.0.1"
    )
    question = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "list_civic_documents", "arguments": REPORTS},
    }
    headers = {"Accept": "application/json, text/event-stream"}
    with TestClient(app, base_url="http://127.0.0.1:8080") as client:
        answer = client.post("/mcp", json=question, headers=headers)

    assert answer.status_code == 200
    result = answer.json()["result"]
    assert result["structuredContent"]["rows"] == []
    assert not result.get("isError")
