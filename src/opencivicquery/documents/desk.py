"""Answers the two document tools: it picks the reader of a source, turns what the reader brings
into rows, and says in every answer what is missing."""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import partial
from importlib import import_module
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from opencivicquery import PROJECT_URL
from opencivicquery.documents.passages import MAX_PHRASES, Found, Shown, find, phrases
from opencivicquery.documents.text import extract
from opencivicquery.documents.types import (
    NATIONAL,
    Document,
    DocumentSource,
    DocumentText,
    Listed,
    Publisher,
    Raw,
    SourceReader,
)
from opencivicquery.models import Completeness, SourceQueryResult
from opencivicquery.sources.base import Lookup, PreparedLookup, SourceError, SourceQueryError
from opencivicquery.sources.public_archive import schema_hash

if TYPE_CHECKING:
    from opencivicquery.documents.city_files import FileStore

LIST_SECONDS = 19.0
"""A caller may take a longer silence for a dead server. A reader stops after about 15."""
READ_SECONDS = 170.0
DEFAULT_DAYS = 30
PART_CHARACTERS = 30_000
MAX_ID_LENGTH = 600
MAX_PROGRAM_LENGTH = 100

READS_AT_ONCE = 6
"""Files up to 37 MB are held in memory while they become text, and a server has 1 GB."""
LARGE_BYTES = 5 * 1024 * 1024
"""Only one file above this becomes text at a time."""
FILE_THREADS = 2
"""Work with files has its own threads, so slow files hold up nothing else in the server."""
KEPT_TEXTS = 6
KEPT_SECONDS = 600.0

Readers = Mapping[str, Callable[[], SourceReader]]


def site_readers(
    *,
    govinfo_api_key: str | None,
    store: Callable[[], FileStore],
    legistar_turn: Callable[[], Awaitable[None]] | None = None,
) -> Readers:
    """How to build each reader that a source can name. Nothing is loaded before it is used.
    legistar_turn: waits until the older Legistar tools and this one may send a request."""

    def built(module: str, name: str, **given: Any) -> Callable[[], SourceReader]:
        path = f"opencivicquery.documents.readers.{module}"
        return lambda: getattr(import_module(path), name)(**given)

    return {
        "captions": built("captions", "CaptionsReader"),
        "council": built("council", "CouncilReader", shared_turn=legistar_turn),
        "court_opinions": built("court_opinions", "CourtOpinionsReader", api_key=govinfo_api_key),
        "sitemap": built("sitemap", "SitemapReader"),
        "case_page": built("case_page", "CasePageReader"),
        "city_copy": lambda: built("city_copy", "CityCopyReader", store=store())(),
    }


@dataclass(frozen=True)
class _Opened:
    """A document with what the answers about it need."""

    text: DocumentText
    title: str
    url: str
    whole_text: bool


_SOURCE_FIELDS = (
    *("source", "name", "area", "publisher", "site", "kind", "needs_words", "has_attachments"),
    *("whole_text", "most_passages", "why", "url", "note", "checked_on"),
)
_DOCUMENT_FIELDS = (
    *("document_id", "key", "url", "title", "published_by", "author", "date", "ready"),
    *("whole_text", "has_attachments", "title_date", "introduced"),
)
_PASSAGE_FIELDS = ("text", "matches", "title", "published_on", "made_on", "url")
_PART_FIELDS = ("text", "start", "end", "title", "published_on", "made_on", "url")

_AUTHOR_RULE = (
    "published_by and site say where a document stands, which is not who wrote it. Name an author "
    "only when the document or its title names one. Where author is unknown, say that it is."
)
_GROUP_RULE = (
    "{site} is the site of a group. Name the group beside whatever you take from it, and do not "
    "report what it says as an established fact."
)
_CAPTION_RULE = (
    "These are live captions. Names and numbers can be misheard and speakers are rarely named. "
    "Check a quote against the video before it is used."
)
_QUOTED_RULE = "This document is quoted and not returned whole. Link its url for the rest."


class DocumentDesk:
    def __init__(self, sources: Sequence[DocumentSource], readers: Readers) -> None:
        self._sources = {(source.area, source.key): source for source in sources}
        self._build = readers
        self._readers: dict[str, SourceReader] = {}
        self._reads = asyncio.Semaphore(READS_AT_ONCE)
        self._large = asyncio.Lock()
        self._threads = ThreadPoolExecutor(FILE_THREADS, thread_name_prefix="documents")
        self._kept: OrderedDict[str, tuple[float, _Opened]] = OrderedDict()

    async def close(self) -> None:
        self._threads.shutdown(wait=False, cancel_futures=True)
        for reader in self._readers.values():
            await reader.close()

    def _reader(self, source: DocumentSource) -> SourceReader:
        if source.reader not in self._readers:
            self._readers[source.reader] = self._build[source.reader]()
        return self._readers[source.reader]

    # Lists ---------------------------------------------------------------------------------

    def list(
        self,
        *,
        place: str,
        source: str | None = None,
        since: str | None = None,
        until: str | None = None,
        words: Sequence[str] | None = None,
        within: str | None = None,
        cursor: int = 0,
        program: str | None = None,
    ) -> PreparedLookup:
        area = "_".join(place.lower().replace("-", " ").replace("_", " ").split())
        areas = sorted({area for area, _ in self._sources})
        if area not in areas:
            known = ", ".join(areas) or "no place"
            raise _invalid(f"This server reads documents for: {known}.", "place")
        if source is None and within is None:
            return self._list_sources(area, program)
        locator = None
        if within is not None:
            chosen, locator = self._split(within, "within")
            if source not in {None, chosen.key} or not chosen.has_attachments:
                raise _invalid(
                    "Give the document_id of a row of this source that has_attachments.", "within"
                )
        else:
            chosen = self._source(area, source or "")
        last = _day(until, "until") if until else datetime.now(UTC).date()
        first = _day(since, "since") if since else last - timedelta(days=DEFAULT_DAYS)
        if first > last:
            raise _invalid("since must not be after until.", "since")
        if cursor < 0:
            raise _invalid("Give the cursor from next_query_args unchanged.", "cursor")
        wanted: list[str] = []
        if chosen.needs_words and within is None:
            if not words:
                raise _invalid(
                    f"{chosen.name} are found through a search. Give 1 to {MAX_PHRASES} phrases.",
                    "words",
                )
            wanted = [phrase.words for phrase in phrases(words)]
        arguments = {
            "place": area,
            "source": chosen.key,
            "since": first.isoformat(),
            "until": last.isoformat(),
            "words": wanted,
            "within": within,
            "cursor": cursor,
            "program": program,
        }

        # The cursor also carries whether an earlier part of the list had gaps, for the last part.
        place_in_list, earlier_gaps = divmod(cursor, 2)

        async def run() -> Lookup:
            listed = await self._reader(chosen).list(
                chosen, since=first, until=last, words=wanted, within=locator, cursor=place_in_list
            )
            if listed.next_cursor == place_in_list:
                raise SourceError(f"The list of {chosen.key} does not move on from {place_in_list}")
            unused = bool(words) and not wanted
            return self._listed(chosen, listed, arguments, bool(earlier_gaps), unused)

        return PreparedLookup(host=_name(chosen), arguments=arguments, run=run)

    def _list_sources(self, area: str, program: str | None) -> PreparedLookup:
        async def run() -> Lookup:
            shown = [source for source in self._sources.values() if source.area == area]
            if area != NATIONAL:
                shown += [source for source in self._sources.values() if source.area == NATIONAL]
            rows = [_source_row(source) for source in shown]
            return Lookup(
                result=SourceQueryResult(
                    dataset_id=f"{area}/sources",
                    dataset_name="Sources of the document tools",
                    domain=urlsplit(PROJECT_URL).hostname or "",
                    source_url=f"{PROJECT_URL}/tree/main/document_sources",
                    query=f"list the document sources of {area}",
                    rows=rows,
                    returned_row_count=len(rows),
                    completeness=Completeness.COMPLETE,
                    schema_sha256=schema_hash("document_sources", _SOURCE_FIELDS),
                ),
                row_grain="One row is one source that list_civic_documents can list.",
                warnings=[],
            )

        return PreparedLookup(host=area, arguments={"place": area, "program": program}, run=run)

    def _listed(
        self,
        source: DocumentSource,
        listed: Listed,
        arguments: Mapping[str, Any],
        earlier_gaps: bool,
        words_unused: bool,
    ) -> Lookup:
        rows = [_document_row(source, document) for document in listed.documents]
        within = arguments["within"]
        # Nothing is missing of days that are still to come.
        until = min(arguments["until"], datetime.now(UTC).date().isoformat())
        behind = not within and any(
            day and day[:10] < until for day in (listed.through, listed.copied_at)
        )
        warnings = []
        if listed.next_cursor is not None:
            warnings.append("More documents follow. Repeat the call with next_query_args.")
        if listed.gaps:
            warnings.append(f"This list has gaps. {' '.join(map(_sentence, listed.gaps))}")
        if earlier_gaps:
            warnings.append("Earlier parts of this list named gaps. They count for the whole list.")
        if listed.through:
            warnings.append(
                f"{source.site} says that its list is complete up to {listed.through}."
                f"{' What came later may be missing.' if behind else ''}"
            )
        if listed.copied_at:
            warnings.append(
                f"This comes from a copy of {source.site} made at {listed.copied_at}."
                f"{' What came later is missing.' if behind else ''}"
            )
        if words_unused and within:
            warnings.append("The words were not used: attachments are listed without a search.")
        elif words_unused:
            warnings.append(
                "The words were not used: this source has no search. Look into the documents one "
                "by one."
            )
        if not within and any(not row["date"] for row in rows):
            warnings.append("A document without a date in the list may lie outside the range.")
        if not rows and listed.next_cursor is None:
            warnings.append(
                "Nothing was listed. This shows only what the site lists under these conditions."
            )
        words = " or ".join(f'"{phrase}"' for phrase in arguments["words"])
        what = (
            f"what belongs to {within}"
            if within
            else f"{_name(source)} from {arguments['since']} to {arguments['until']}"
        )
        gaps_next = 1 if listed.gaps or earlier_gaps else 0
        domain, address = _place(source.url)
        return Lookup(
            result=SourceQueryResult(
                dataset_id=_name(source),
                dataset_name=source.name,
                domain=domain,
                source_url=address,
                query=(
                    f"list {what}{f' with {words}' if words else ''}, cursor {arguments['cursor']}"
                ),
                rows=rows,
                returned_row_count=len(rows),
                completeness=(
                    Completeness.TRUNCATED
                    if listed.next_cursor is not None
                    else Completeness.LIMITED
                    if listed.gaps or earlier_gaps or behind
                    else Completeness.COMPLETE
                ),
                source_updated_at=listed.copied_at or listed.through or None,
                schema_sha256=schema_hash("documents", _DOCUMENT_FIELDS),
                next_query_args=(
                    {"cursor": listed.next_cursor * 2 + gaps_next}
                    if listed.next_cursor is not None
                    else None
                ),
            ),
            row_grain=f"One row is one document ({source.kind}) that {source.site} lists.",
            warnings=warnings,
            rules=_rules(source),
            facts={
                "source": _source_row(source),
                "gaps": list(listed.gaps),
                "through": listed.through,
                "copied_at": listed.copied_at,
            },
        )

    # Reading ---------------------------------------------------------------------------------

    def read(
        self,
        *,
        document_id: str,
        words: Sequence[str] | None = None,
        start: int = 0,
        program: str | None = None,
    ) -> PreparedLookup:
        source, locator = self._split(document_id, "document_id")
        if words is not None and not words:
            raise _invalid(
                f"Give 1 to {MAX_PHRASES} phrases in words, or leave words out to read the text.",
                "words",
            )
        wanted = phrases(words) if words else ()
        if start < 0:
            raise _invalid("Give start only as next_query_args returned it.", "start")
        arguments = {
            "document_id": document_id,
            "words": [phrase.words for phrase in wanted],
            "start": start,
            "program": program,
        }

        async def run() -> Lookup:
            opened = await self._open(document_id, source, locator)
            if not wanted and not opened.whole_text:
                raise SourceQueryError(
                    "This document is quoted and not returned whole. Give words to get the "
                    f"passages around them, or open {opened.url or 'the original'}.",
                    code="EXCERPTS_ONLY",
                    argument="words",
                )
            facts: dict[str, Any] = {
                "title": opened.title,
                "published_on": opened.text.published_on,
                "made_on": opened.text.made_on,
                "url": opened.url,
            }
            if not wanted:
                shown = await self._in_thread(partial(Shown, opened.text, home=opened.url))
                return self._part(source, document_id, opened, shown, start, facts)
            found = await self._in_thread(
                partial(
                    find,
                    opened.text,
                    wanted,
                    start=start,
                    most=source.most_passages,
                    quoted=not opened.whole_text,
                )
            )
            rows = [
                {
                    "text": passage.text,
                    "matches": [
                        {
                            "start": match.start,
                            "end": match.end,
                            "word": match.word,
                            **_marked(opened.text, match.at),
                        }
                        for match in passage.matches
                    ],
                    **facts,
                }
                for passage in found.passages
            ]
            looked_for = " or ".join(f'"{phrase.words}"' for phrase in wanted)
            return self._answer(
                source,
                document_id,
                opened,
                query=f"read {document_id} around {looked_for}, start {start}",
                rows=rows,
                fields=_PASSAGE_FIELDS,
                grain="One row is one passage of the document around the words looked for.",
                cut=found.shown < found.places or found.next_start is not None,
                next_start=found.next_start,
                warnings=_said(found, opened.whole_text),
            )

        return PreparedLookup(host=_name(source), arguments=arguments, run=run)

    def _part(
        self,
        source: DocumentSource,
        document_id: str,
        opened: _Opened,
        shown: Shown,
        start: int,
        facts: dict[str, Any],
    ) -> Lookup:
        text = shown.text
        if start >= len(text):
            raise _invalid("The document ends before this character.", "start")
        end = start + PART_CHARACTERS
        if end < len(text):
            space = text.rfind(" ", start + 1, end + 1)
            end = space if space > 0 else end
        else:
            end = len(text)
        after = end + 1 if text[end : end + 1] == " " else end
        row = {
            "text": text[start:end],
            "start": start,
            "end": end,
            **_marked(opened.text, shown.at(start)),
            **facts,
        }
        return self._answer(
            source,
            document_id,
            opened,
            query=f"read {document_id}, start {start}",
            rows=[row],
            fields=_PART_FIELDS,
            grain="One row is one part of the text of the document.",
            cut=end < len(text),
            next_start=after if end < len(text) else None,
            warnings=(
                ["The text goes on. Repeat the call with next_query_args."]
                if end < len(text)
                else []
            ),
        )

    def _answer(
        self,
        source: DocumentSource,
        document_id: str,
        opened: _Opened,
        *,
        query: str,
        rows: list[dict[str, Any]],
        fields: tuple[str, ...],
        grain: str,
        cut: bool,
        next_start: int | None,
        warnings: list[str],
    ) -> Lookup:
        rules = _rules(source)
        if opened.text.marked_by == "seconds":
            rules.append(_CAPTION_RULE)
        if not opened.whole_text:
            rules.append(_QUOTED_RULE)
        unread = _unread(opened.text)
        copied_at = opened.text.copied_at
        if unread:
            warnings.append(unread)
        if copied_at:
            warnings.append(f"The words come from a copy of {source.site} made at {copied_at}.")
        if rows and opened.text.made_on:
            warnings.append(
                "made_on is the day that the PDF gives for itself. A template keeps its own day, "
                "so it is no proof of when the document was written."
            )
        domain, address = _place(opened.url or source.url)
        return Lookup(
            result=SourceQueryResult(
                dataset_id=document_id,
                dataset_name=opened.title or source.name,
                domain=domain,
                source_url=address,
                query=query,
                rows=rows,
                returned_row_count=len(rows),
                completeness=(
                    Completeness.TRUNCATED
                    if cut
                    else Completeness.LIMITED
                    if unread
                    else Completeness.COMPLETE
                ),
                source_updated_at=copied_at or None,
                schema_sha256=schema_hash("document", fields),
                next_query_args={"start": next_start} if next_start is not None else None,
            ),
            row_grain=grain,
            warnings=warnings,
            rules=rules,
            facts={"source": _source_row(source), "copied_at": copied_at},
        )

    async def _open(self, document_id: str, source: DocumentSource, locator: str) -> _Opened:
        """The words of a document. The last few stay for a while, so that somebody can read on
        or look for other words without another download."""
        until, opened = self._kept.get(document_id, (0.0, None))
        if opened is not None and time.monotonic() < until:
            self._kept.move_to_end(document_id)
            return opened
        async with self._reads:
            got = await self._reader(source).fetch(source, locator)
            if isinstance(got, Raw):
                text = await self._extract(got)
                title, url, whole = text.title or got.title, got.url, got.whole_text
            else:
                text, title, url, whole = got, got.title, got.url, None
        opened = _Opened(text, title, url, source.whole_text if whole is None else whole)
        self._kept[document_id] = (time.monotonic() + KEPT_SECONDS, opened)
        self._kept.move_to_end(document_id)
        while len(self._kept) > KEPT_TEXTS:
            self._kept.popitem(last=False)
        return opened

    async def _extract(self, raw: Raw) -> DocumentText:
        if len(raw.body) <= LARGE_BYTES:
            return await self._in_thread(partial(extract, raw))
        await self._large.acquire()
        work = asyncio.get_running_loop().run_in_executor(self._threads, extract, raw)

        def finished(done: asyncio.Future[DocumentText]) -> None:
            self._large.release()
            if not done.cancelled():
                done.exception()  # Nobody may be waiting for it any more.

        work.add_done_callback(finished)
        # A call that is given up leaves its thread at work, and the next large file waits for it.
        return await asyncio.shield(work)

    async def _in_thread[Result](self, work: Callable[[], Result]) -> Result:
        return await asyncio.get_running_loop().run_in_executor(self._threads, work)

    # Names -----------------------------------------------------------------------------------

    def _source(self, area: str, key: str) -> DocumentSource:
        """A source of the area, or a national one, which every place may ask for."""
        for candidate in ((area, key), (NATIONAL, key)):
            if candidate in self._sources:
                return self._sources[candidate]
        keys = sorted(key for named, key in self._sources if named in {area, NATIONAL})
        raise _invalid(f"The sources for {area} are: {', '.join(keys)}.", "source")

    def _split(self, document_id: str, argument: str) -> tuple[DocumentSource, str]:
        area, _, rest = document_id.partition("/")
        key, _, locator = rest.partition("/")
        source = self._sources.get((area, key))
        if source is None or not locator or len(document_id) > MAX_ID_LENGTH:
            raise _invalid("Give a document_id as list_civic_documents returned it.", argument)
        return source, locator


def _name(source: DocumentSource) -> str:
    return f"{source.area}/{source.key}"


def _invalid(message: str, argument: str) -> SourceQueryError:
    return SourceQueryError(message, code="INVALID_QUERY_ARGUMENT", argument=argument)


def _day(value: str, argument: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise _invalid(f"Give {argument} as a date, YYYY-MM-DD.", argument) from exc


def _place(url: str) -> tuple[str, str]:
    """The host of an address, and the address."""
    url = url or f"{PROJECT_URL}/tree/main/document_sources"
    return urlsplit(url).hostname or "", url


def _sentence(words: str) -> str:
    words = words.strip()
    return words if words.endswith((".", "!", "?")) else f"{words}."


def _said(found: Found, whole_text: bool) -> list[str]:
    """What an answer with passages leaves out."""
    if not found.places:
        return ["The words were not found. Other forms, such as a plural, were not looked for."]
    said = []
    if found.next_start is not None:
        said.append("More passages follow. Repeat the call with next_query_args.")
    if found.shown < found.places:
        why = "Only some passages of a document of this source are given"
        said.append(
            f"{why if whole_text else 'This document is quoted'}: {found.shown} of {found.places} "
            "places are shown."
        )
    return said


def _rules(source: DocumentSource) -> list[str]:
    if source.note:
        return [source.note, _AUTHOR_RULE]
    if source.publisher is Publisher.GROUP:
        return [_GROUP_RULE.format(site=source.site), _AUTHOR_RULE]
    return [_AUTHOR_RULE]


def _source_row(source: DocumentSource) -> dict[str, Any]:
    return {
        "source": source.key,
        "name": source.name,
        "area": source.area,
        "publisher": source.publisher.value,
        "site": source.site,
        "kind": source.kind,
        "needs_words": source.needs_words,
        "has_attachments": source.has_attachments,
        "whole_text": source.whole_text,
        "most_passages": source.most_passages,
        "why": source.why,
        "url": source.url,
        "note": source.note,
        "checked_on": source.checked_on.isoformat(),
    }


def _document_row(source: DocumentSource, document: Document) -> dict[str, Any]:
    whole = document.whole_text
    return {
        "document_id": f"{_name(source)}/{document.locator}",
        "key": document.key,
        "url": document.url,
        "title": document.title,
        "published_by": document.published_by,
        "author": document.author,
        "date": document.date,
        "ready": document.ready,
        "whole_text": source.whole_text if whole is None else whole,
        "has_attachments": document.has_attachments,
        "title_date": document.title_date,
        "introduced": document.introduced,
    }


def _marked(text: DocumentText, at: int | None) -> dict[str, int]:
    return {} if at is None else {text.marked_by: at}


def _unread(text: DocumentText) -> str:
    """Says which pages of a PDF gave no words."""
    if text.marked_by != "page":
        return ""
    ends = [mark.start for mark in text.marks[1:]] + [len(text.text)]
    blank = [
        str(mark.value) for mark, end in zip(text.marks, ends, strict=True) if mark.start >= end
    ]
    if not blank:
        return ""
    more = f" and {len(blank) - 20} more" if len(blank) > 20 else ""
    return (
        f"{len(blank)} of {len(text.marks)} pages hold no words that can be read, because they "
        f"are blank or scans: {', '.join(blank[:20])}{more}."
    )
