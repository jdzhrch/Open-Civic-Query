"""The text of a data dictionary that a publisher attached to a Socrata dataset.

The files come from public portals and are untrusted. The readers here bound the bytes they
read and the text they keep, stop at a document type declaration in any XML part, which is
where entity expansion would start, and run off the event loop. A dictionary comes back
whole or not at all, and a file that cannot be read gives a plain reason instead of an error.
"""

from __future__ import annotations

import io
import posixpath
import re
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass

from pypdf import PdfReader

from opencivicquery.sources.sfgov import clean_text

READABLE_SUFFIXES = (".xlsx", ".pdf")
_DICTIONARY_NAME = re.compile(r"(?i:dictionary|metadata|data[\W_]?description)|^[DM]D(?:_|[A-Z])")
"""checked 2026-12-26 on the attachments of 240 of the most viewed datasets of six portals:
data dictionaries are named Data_Dictionary or DataDictionary, DD_ or MD_ followed by the
agency (DD_DOB_Violations, MDTLCCurrentBases), metadata (nynta_metadata), or data
description (EMS_incident_dispatch_data_description)."""

MAX_FILE_BYTES = 4 * 1024 * 1024
"""checked 2026-12-26: the largest dictionary seen, PLUTO's, is 0.7 MB."""
MAX_PART_BYTES = 4 * 1024 * 1024
"""One XML part of a workbook, uncompressed. The largest sheet seen holds 16 KB."""
MAX_WORKBOOK_BYTES = 12 * 1024 * 1024
"""All XML parts read from one workbook, uncompressed."""
MAX_PAGE_CONTENT_BYTES = 1024 * 1024
"""The drawing instructions of one PDF page, uncompressed, which text extraction works
through. checked 2026-12-26: the largest page in PLUTO's dictionary holds 61 KB. A small file
can hold far more, since one compressed stream can serve many pages."""
MAX_TEXT_CHARS = 16_000
"""A dictionary up to this many characters is returned whole, and reading stops as soon as
the text passes it. checked 2026-12-26 on 240 of the most viewed datasets of six portals: 30
dictionaries fit in 12,000 characters, and three of the four longer ones held 13,449 to
15,278."""

MAX_CONCURRENT_PARSES = 2
"""A parse that outlives its deadline keeps running in its thread, so at most this many run
at once per process. Another call finds no free place and is told the file was not read."""
_PARSES = threading.BoundedSemaphore(MAX_CONCURRENT_PARSES)

_HIDDEN_SHEET_STATES = frozenset({"hidden", "veryHidden"})


class Unreadable(Exception):
    """The file cannot be read as text. The message is a plain reason for the caller."""


class _TooLong(Exception):
    """The text passed MAX_TEXT_CHARS, so reading stops."""


@dataclass(frozen=True)
class Reading:
    text: str | None
    note: str


def looks_like_dictionary(file_name: str) -> bool:
    return bool(_DICTIONARY_NAME.search(file_name))


def readable_kind(file_name: str) -> str | None:
    lowered = file_name.lower()
    for suffix in READABLE_SUFFIXES:
        if lowered.endswith(suffix):
            return suffix[1:]
    return None


def read_dictionary(data: bytes, kind: str, deadline: float) -> Reading:
    """The whole text of a dictionary file, or a note when it is too long to return. Runs in
    a worker thread, and stops at the deadline, a time.monotonic() value, so that a thread
    the caller stopped waiting for ends soon after."""
    if not _PARSES.acquire(blocking=False):
        raise Unreadable("the server was busy reading other files")
    try:
        text = _Text(deadline)
        try:
            if kind == "xlsx":
                _xlsx_lines(data, text)
            elif kind == "pdf":
                _pdf_lines(data, text)
            else:
                raise Unreadable("this server reads only xlsx and pdf files")
        except _TooLong:
            pages = f" over {text.pages:,} pages" if text.pages else ""
            return Reading(
                text=None,
                note=(
                    f"The file holds more than {MAX_TEXT_CHARS:,} characters of text{pages}, "
                    "too long to return here. Open the link to read it."
                ),
            )
        if not text.lines:
            raise Unreadable("it holds no text that can be extracted; it may be a scan")
        return Reading(text="\n".join(text.lines), note="The whole text of the file.")
    finally:
        _PARSES.release()


class _Text:
    """Lines gathered from a file. Passing MAX_TEXT_CHARS raises _TooLong, and passing the
    deadline makes the file unreadable, so text cut short is never taken for the whole."""

    def __init__(self, deadline: float) -> None:
        self.lines: list[str] = []
        self.size = 0
        """The length of the lines joined by line breaks."""
        self.pages = 0
        self.deadline = deadline

    def check_time(self) -> None:
        if time.monotonic() > self.deadline:
            raise Unreadable("it took too long to read")

    def check_room(self, extra: int) -> None:
        if self.size + extra > MAX_TEXT_CHARS:
            raise _TooLong

    def add(self, line: str) -> None:
        self.check_time()
        extra = len(line) + (1 if self.lines else 0)
        self.check_room(extra)
        # A lone surrogate from a damaged file cannot be encoded as JSON later.
        self.lines.append(line.encode("utf-8", "replace").decode("utf-8"))
        self.size += extra


def _one_line(raw: str) -> str:
    cleaned = clean_text(raw)
    return " ".join(cleaned.split()) if cleaned else ""


# Workbooks -------------------------------------------------------------------------------


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _attribute(element: ET.Element, name: str) -> str | None:
    """An attribute by its local name, whatever its namespace."""
    for key, value in element.attrib.items():
        if _local(key) == name:
            return value
    return None


class _NoDocumentType(ET.TreeBuilder):
    """Builds the tree, and stops the parse at a document type declaration, before any
    entity it declares can expand. No workbook part needs one."""

    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        raise Unreadable("it declares a document type, which no workbook needs")


class _Workbook:
    def __init__(self, data: bytes) -> None:
        self.archive = zipfile.ZipFile(io.BytesIO(data))
        self.budget = MAX_WORKBOOK_BYTES

    def part(self, name: str) -> ET.Element | None:
        try:
            info = self.archive.getinfo(name)
        except KeyError:
            return None
        if info.file_size > MAX_PART_BYTES or info.file_size > self.budget:
            raise Unreadable("it expands to more than this server reads")
        with self.archive.open(info) as handle:
            raw = handle.read(MAX_PART_BYTES + 1)
        if len(raw) > MAX_PART_BYTES or len(raw) > self.budget:
            raise Unreadable("it expands to more than this server reads")
        self.budget -= len(raw)
        parser = ET.XMLParser(target=_NoDocumentType())
        parser.feed(raw)
        return parser.close()


def _cell_text(element: ET.Element | None) -> str:
    """Text runs of a shared string or an inline string, without phonetic guides."""
    if element is None:
        return ""
    parts: list[str] = []
    for child in element:
        tag = _local(child.tag)
        if tag == "t":
            parts.append(child.text or "")
        elif tag == "r":
            parts.extend(run.text or "" for run in child if _local(run.tag) == "t")
    return "".join(parts)


def _xlsx_lines(data: bytes, text: _Text) -> None:
    """One line per non-empty row of each visible sheet, cells joined by " | ", under a
    line naming the sheet. Hidden sheets, such as lists of choices for a form, are left out."""
    try:
        _read_workbook(_Workbook(data), text)
    except (Unreadable, _TooLong):
        raise
    except Exception as exc:
        # zipfile and the XML parser raise many kinds of error on a damaged file.
        raise Unreadable("it is not a readable xlsx file") from exc


def _read_workbook(book: _Workbook, text: _Text) -> None:
    workbook = book.part("xl/workbook.xml")
    relations = book.part("xl/_rels/workbook.xml.rels")
    if workbook is None or relations is None:
        raise Unreadable("it is not a readable xlsx file")
    targets: dict[str, str] = {}
    shared_path: str | None = None
    for relation in relations.iter():
        if _local(relation.tag) != "Relationship":
            continue
        target = relation.get("Target") or ""
        path = posixpath.normpath(target[1:] if target.startswith("/") else f"xl/{target}")
        targets[relation.get("Id") or ""] = path
        if (relation.get("Type") or "").endswith("/sharedStrings"):
            shared_path = path
    # Each shared string is cleaned once, however many cells point to it.
    strings: list[str] = []
    shared = book.part(shared_path) if shared_path else None
    for item in shared if shared is not None else []:
        if _local(item.tag) == "si":
            text.check_time()
            strings.append(_one_line(_cell_text(item)))
    for sheet in workbook.iter():
        if _local(sheet.tag) != "sheet" or sheet.get("state") in _HIDDEN_SHEET_STATES:
            continue
        path = targets.get(_attribute(sheet, "id") or "")
        root = book.part(path) if path else None
        if root is not None:
            _add_rows(root, strings, sheet.get("name"), text)


def _add_rows(root: ET.Element, strings: list[str], name: str | None, text: _Text) -> None:
    """Add a sheet's rows under a line naming it. A row is measured cell by cell, so a row
    of many cells that share one long string stops reading before it is built."""
    heading = f"Sheet: {name or 'unnamed'}"
    for row in root.iter():
        if _local(row.tag) != "row":
            continue
        text.check_time()
        cells: list[str] = []
        size = len(heading) + 1 if heading else 0
        for cell in row:
            if _local(cell.tag) != "c":
                continue
            kind = cell.get("t")
            value = next((child for child in cell if _local(child.tag) == "v"), None)
            if kind == "inlineStr":
                shown = _one_line(
                    _cell_text(next((c for c in cell if _local(c.tag) == "is"), None))
                )
            elif value is None or value.text is None:
                shown = ""
            elif kind == "s":
                index = int(value.text) if value.text.strip().isdigit() else -1
                shown = strings[index] if 0 <= index < len(strings) else ""
            else:
                shown = _one_line(value.text)
            if shown:
                cells.append(shown)
                size += len(shown) + 3
                text.check_room(size)
        if cells:
            if heading:
                text.add(heading)
                heading = ""
            text.add(" | ".join(cells))


# PDF files -------------------------------------------------------------------------------


def _pdf_lines(data: bytes, text: _Text) -> None:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise Unreadable("the PDF is encrypted")
        text.pages = len(reader.pages)
        for page in reader.pages:
            text.check_time()
            contents = page.get_contents()
            if contents is not None and len(contents.get_data()) > MAX_PAGE_CONTENT_BYTES:
                raise Unreadable("a page holds more than this server reads")
            for line in (clean_text(page.extract_text()) or "").splitlines():
                text.add(line)
    except (Unreadable, _TooLong):
        raise
    except Exception as exc:
        # pypdf raises many kinds of error on a damaged or unusual file.
        raise Unreadable("the PDF could not be read as text") from exc
