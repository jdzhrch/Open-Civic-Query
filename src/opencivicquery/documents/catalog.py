"""The lists of document sources: which sites are read, and what is known about each."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import fields
from typing import Any

from pydantic import TypeAdapter

from opencivicquery.documents.types import DocumentSource, Publisher

READERS = frozenset({"captions", "council", "court_opinions", "sitemap", "case_page", "city_copy"})
"""The names that a source may give as its reader. desk.py builds the readers."""

_KEY = re.compile(r"[a-z][a-z0-9_]*")
_FIELDS = {field.name for field in fields(DocumentSource)} - {"area"}
_SOURCE = TypeAdapter(DocumentSource)


def read_sources(parsed: Any) -> list[DocumentSource]:
    """The sources of one file in document_sources/. Raises ValueError where it is wrong."""
    if not isinstance(parsed, Mapping) or set(parsed) != {"area", "name", "sources"}:
        raise ValueError("a list of sources has an area, a name and sources")
    return [_source(str(parsed["area"]), entry) for entry in parsed["sources"]]


def _source(area: str, entry: Mapping[str, Any]) -> DocumentSource:
    unknown = set(entry) - _FIELDS
    if unknown:
        raise ValueError(f"a source has no {', '.join(sorted(unknown))}")
    source = _SOURCE.validate_python({**entry, "area": area})
    name = f"{area}/{source.key}"
    if not _KEY.fullmatch(area) or not _KEY.fullmatch(source.key):
        raise ValueError(f"{name}: an area and a key have small letters, digits and _ only")
    if source.reader not in READERS:
        raise ValueError(f"{name}: there is no reader {source.reader}")
    if source.publisher is Publisher.GROUP and not source.why.strip():
        raise ValueError(f"{name}: say why this group's site is read")
    if source.most_passages is not None and source.most_passages < 1:
        raise ValueError(f"{name}: most_passages is at least 1")
    return source


def refuse_doubles(sources: list[DocumentSource]) -> None:
    seen = set()
    for source in sources:
        if (source.area, source.key) in seen:
            raise ValueError(f"two sources are called {source.area}/{source.key}")
        seen.add((source.area, source.key))
