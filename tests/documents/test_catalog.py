"""The lists of document sources and how a deployment names them."""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from opencivicquery.config import ConfigurationError, load_deployment
from opencivicquery.documents.catalog import READERS, read_sources
from opencivicquery.documents.desk import site_readers
from opencivicquery.documents.types import Publisher

LIST: dict[str, Any] = {
    "area": "bay_city",
    "name": "Bay City",
    "sources": [
        {
            "key": "meetings",
            "name": "Council meetings",
            "publisher": "government",
            "site": "Bay City TV",
            "kind": "meeting captions",
            "reader": "captions",
            "checked_on": "2026-12-29",
        },
        {
            "key": "club",
            "name": "Articles of the Bay Club",
            "publisher": "group",
            "site": "Bay Club",
            "kind": "article",
            "reader": "sitemap",
            "checked_on": "2026-12-29",
            "whole_text": False,
            "most_passages": 2,
            "why": "Its articles cite local reporting.",
            "settings": {"host": "club.example.org"},
        },
    ],
}


def changed(number: int = 0, **entry: Any) -> dict[str, Any]:
    document = copy.deepcopy(LIST)
    document["sources"][number].update(entry)
    return document


def test_a_list_becomes_sources() -> None:
    meetings, club = read_sources(LIST)

    assert (meetings.area, meetings.key, meetings.reader) == ("bay_city", "meetings", "captions")
    assert meetings.whole_text and not meetings.needs_words and meetings.most_passages is None
    assert meetings.checked_on.isoformat() == "2026-12-29"
    assert club.publisher is Publisher.GROUP
    assert club.settings["host"] == "club.example.org"


@pytest.mark.parametrize(
    ("document", "reason"),
    [
        (changed(reader="telepathy"), "no reader telepathy"),
        (changed(1, why=" "), "why this group's site"),
        (changed(most_passage=2), "no most_passage"),
        (changed(1, most_passages=0), "at least 1"),
        (changed(key="Meetings/2026"), "small letters"),
        (changed(publisher="somebody"), "publisher"),
        ({**LIST, "source": []}, "an area, a name and sources"),
        (None, "an area, a name and sources"),
    ],
)
def test_a_wrong_list_is_refused(document: Any, reason: str) -> None:
    with pytest.raises(ValueError, match=reason):
        read_sources(document)


@pytest.fixture
def deployment(tmp_path: Path, write_deployment: Callable[..., Path]) -> Callable[..., Path]:
    def write(*lists: Any) -> Path:
        names = []
        for number, document in enumerate(lists):
            path = tmp_path / f"list-{number}.yaml"
            path.write_text(yaml.safe_dump(document))
            names.append(str(path))
        return write_deployment(document_sources=names)

    return write


def test_a_deployment_names_its_lists(deployment: Callable[..., Path]) -> None:
    elsewhere = {**LIST, "area": "hill_city"}
    bundle = load_deployment(deployment(LIST, elsewhere))

    assert [(source.area, source.key) for source in bundle.document_sources] == [
        ("bay_city", "meetings"),
        ("bay_city", "club"),
        ("hill_city", "meetings"),
        ("hill_city", "club"),
    ]


def test_a_changed_list_changes_the_hash(deployment: Callable[..., Path]) -> None:
    before = load_deployment(deployment(LIST)).config_sha256
    assert load_deployment(deployment(LIST)).config_sha256 == before
    assert load_deployment(deployment(changed(site="Bay TV"))).config_sha256 != before


def test_two_sources_with_one_name_are_refused(deployment: Callable[..., Path]) -> None:
    with pytest.raises(ConfigurationError, match="bay_city/meetings"):
        load_deployment(deployment(LIST, LIST))


@pytest.mark.parametrize("document", [changed(reader="telepathy"), {**LIST, "sources": ["x"]}])
def test_a_deployment_with_a_wrong_list_does_not_start(
    document: Any, deployment: Callable[..., Path]
) -> None:
    with pytest.raises(ConfigurationError, match="Invalid document sources"):
        load_deployment(deployment(document))


@pytest.mark.parametrize("name", ["public.yaml", "local.yaml"])
def test_the_shipped_lists_load(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENCIVICQUERY_SOCRATA_APP_TOKEN", "test-token")
    root = Path(__file__).resolve().parents[2]
    sources = load_deployment(root / "deployments" / name).document_sources

    assert {source.area for source in sources} == {"san_francisco", "national"}
    assert all(source.why for source in sources if source.publisher is Publisher.GROUP)


def test_every_reader_that_a_list_may_name_can_be_built() -> None:
    assert set(site_readers(govinfo_api_key=None, store=dict)) == READERS  # type: ignore[arg-type]
