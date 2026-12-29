"""What every part of the document tools agrees on: what a source is, what one document is, how
its words are kept, and what the reader of a source has to offer.

The tools find documents and passages. What a passage means for somebody's work, which passage
belongs to which story, and what is kept, is left to the caller.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date
from enum import StrEnum
from typing import Any, Literal, Protocol

from opencivicquery.sources.base import SourceQueryError

NATIONAL = "national"
"""The area of sources that cover the whole country."""


class Publisher(StrEnum):
    """Whose site a source is. It says nothing about who wrote a document that stands there."""

    GOVERNMENT = "government"
    COURT = "court"
    GROUP = "group"


@dataclass(frozen=True)
class DocumentSource:
    """One line of a list in document_sources/."""

    key: str
    """Callers remember it, so it never changes."""
    area: str
    name: str
    """For a person: "Civil Grand Jury reports and responses"."""
    publisher: Publisher
    site: str
    """For a person: where the documents stand, such as "SFGovTV"."""
    kind: str
    """What one document is, such as "meeting captions"."""
    reader: str
    """The name of a reader in documents/readers/."""
    checked_on: date
    settings: Mapping[str, Any] = field(default_factory=dict)
    """What this reader needs to know about this source, such as a list page."""
    needs_words: bool = False
    """The site's own search finds the documents, so a list needs words to look for."""
    has_attachments: bool = False
    """Its documents carry others. They are listed with `within`."""
    whole_text: bool = True
    """False: its documents are quoted and never returned whole."""
    most_passages: int | None = None
    """At most this many passages of one document, whatever is asked."""
    why: str = ""
    """For a group's site: why it is read."""
    url: str = ""
    """The page where a person finds the same list."""
    note: str = ""
    """What somebody has to know before they use what stands there, such as who writes it. It goes
    with every answer and takes the place of the general sentence about a group's site."""


@dataclass(frozen=True)
class Document:
    """One thing that can be looked into: the captions of a meeting, an attachment, an article."""

    key: str
    """Unique within its source and the same every time, so a caller knows what it has read."""
    locator: str
    """What the reader needs to open it again, without any memory of the list. It becomes part of
    the document_id, comes back from callers, and is checked against a strict pattern."""
    url: str
    """The original, for a person."""
    title: str
    """What it is, without its text: "Board of Supervisors, meeting of 2026-11-03"."""
    published_by: str = ""
    """The body or group whose page it stands on."""
    date: str = ""
    """YYYY-MM-DD as the list tells, or "" when only the document can tell."""
    author: str = ""
    """ "unknown" for an attachment whose title does not say who wrote it; otherwise empty."""
    ready: bool = True
    """False: listed, but there is nothing to read yet."""
    whole_text: bool | None = None
    """Overrides the source: False for a letter among a council's own files, True for a bill."""
    has_attachments: bool = False
    title_date: str = ""
    """A day that the title of an attachment gives. It can differ from the day it was filed."""
    introduced: str = ""
    """The day the file that carries an attachment was introduced."""


@dataclass(frozen=True)
class Listed:
    """One part of a list. next_cursor says where the next part begins, None that this was the
    last one. A part takes about fifteen seconds at most."""

    documents: Sequence[Document]
    next_cursor: int | None = None
    gaps: tuple[str, ...] = ()
    """What could not be listed, one sentence each, for a person."""
    through: str = ""
    """The day up to which the source itself says it is complete, when it says so."""
    copied_at: str = ""
    """When the daily copy was made, for a source that is read from one."""


@dataclass(frozen=True)
class Raw:
    """A file as the site sent it."""

    body: bytes
    content_type: str
    url: str
    """The original, for a person, the same as Document.url."""
    title: str = ""
    """The title that the site sends with the file."""
    whole_text: bool | None = None
    """Whether this one file may be returned whole, where the reader can tell from what the site
    sends and not from anything a caller said. None: the source decides."""


@dataclass(frozen=True)
class TextLink:
    """A link behind the words between start and end."""

    start: int
    end: int
    url: str


@dataclass(frozen=True)
class Mark:
    """Where a page of a PDF or a cue of the captions begins in the text."""

    start: int
    value: int


@dataclass(frozen=True)
class DocumentText:
    """The words of a document with every run of white space made one space."""

    text: str
    marks: tuple[Mark, ...] = ()
    marked_by: Literal["page", "seconds", ""] = ""
    links: tuple[TextLink, ...] = ()
    title: str = ""
    """The title that the document itself gives."""
    published_on: str = ""
    """YYYY-MM-DD as a web page says it was published."""
    made_on: str = ""
    """YYYY-MM-DD a PDF says it was made. A guess at best: a template keeps its own day."""
    url: str = ""
    """The original, for a person, where a reader returns the words themselves and no file."""
    copied_at: str = ""
    """When the words were copied, for a document that comes from the daily copy."""

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, stored: Mapping[str, Any]) -> DocumentText:
        return cls(
            **{
                **stored,
                "marks": tuple(Mark(**one) for one in stored.get("marks", ())),
                "links": tuple(TextLink(**one) for one in stored.get("links", ())),
            }
        )


class NoText(SourceQueryError):
    """The document opened and holds no words: a scan, an empty caption file."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="NO_TEXT")


class NotFound(SourceQueryError):
    """The site says that the document does not exist (any more)."""

    def __init__(self, message: str, *, http_status: int | None = 404) -> None:
        super().__init__(message, code="NOT_FOUND", http_status=http_status)


class SourceReader(Protocol):
    """Reads one kind of site. It builds every address itself from the source's settings and a
    locator that passed its pattern, never follows a redirect to another host, sends at most one
    request a second to a host, and keeps nothing between two calls that a second instance of the
    server would miss."""

    hosts: frozenset[str]

    async def list(
        self,
        source: DocumentSource,
        *,
        since: date,
        until: date,
        words: Sequence[str],
        within: str | None,
        cursor: int,
    ) -> Listed:
        """The documents dated in the range, and those without a day. words: phrases of which one
        has to occur, for a source that needs them; ignored by the others. within: the locator of
        a document whose attachments are wanted, itself first. Raises SourceQueryError when the
        whole list failed; what failed in part is a gap."""
        ...

    async def fetch(self, source: DocumentSource, locator: str) -> Raw | DocumentText:
        """The document itself. Raises NotFound, NoText, or another SourceQueryError."""
        ...

    async def close(self) -> None: ...
