"""Turns a file into its words: a PDF, a web page, captions, or plain text.

`extract` needs nothing of the server, so the daily copy runs it from the command line. It
blocks while it works, and the server calls it in a thread.
"""

from __future__ import annotations

import bisect
import io
import re
import shutil
import subprocess
import tempfile
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import replace
from difflib import SequenceMatcher
from functools import lru_cache
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

from pypdf import PdfReader

from opencivicquery.documents.types import DocumentText, Mark, NoText, Raw, TextLink
from opencivicquery.sources.base import SourceQueryError

POPPLER = ("pdftotext", "pdfinfo", "pdftohtml")
MAX_PAGE_BYTES = 5 * 1024 * 1024
"""For a web page. checked 2026-12-29: the largest page read, a court case, has 1.4 MB."""
HEAD_CHARACTERS = 100_000
"""The title of a page stands in its first part."""
TOOL_SECONDS = 60
"""For one poppler program. checked 2026-12-29: 945 pages take pdftotext one second."""

_WORD = re.compile(r"\w")
_BOT_CHECK = re.compile(
    r"just a moment\.{3}|verify you are human|enable javascript and cookies to continue", re.I
)
_CUE = re.compile(r"^(?:(\d+):)?(\d\d):(\d\d)\.\d+ -->[^\n]*\n?", re.M)
_DAY = re.compile(r"\d{4}-\d\d-\d\d")
_OTHER_FILES = ("image/", "audio/", "video/", "application/vnd.", "application/msword")


def extract(raw: Raw) -> DocumentText:
    """The words of a file. Raises NoText when it holds none, and another SourceQueryError when
    it is not the file that was asked for or cannot be read."""
    kind = raw.content_type.split(";")[0].strip().lower()
    start = raw.body[:1024].lstrip()
    if b"%PDF-" in start and not start.startswith(b"<"):
        return _pdf(raw.body)
    if start.startswith((b"WEBVTT", b"\xef\xbb\xbfWEBVTT")):
        return _captions(raw.body)
    if kind == "text/vtt" and not start:
        raise NoText("The caption file is empty.")
    if kind in {"application/pdf", "text/vtt"} or raw.url.lower().endswith(".pdf"):
        raise _unusable("The site sent something else than the file that was asked for.")
    if kind.startswith(_OTHER_FILES) or start.startswith((b"PK\x03\x04", b"\xd0\xcf\x11\xe0")):
        raise NoText("The file is no PDF and no web page, and its words are not read here.")
    if len(raw.body) > MAX_PAGE_BYTES:
        raise _unusable("The page is larger than this server reads.")
    decoded = _decoded(raw)
    if "html" in kind or decoded.lstrip()[:1] == "<":
        return _page(decoded, raw.url)
    text = " ".join(decoded.split())
    if not _WORD.search(text):
        raise NoText("The file holds no words.")
    return DocumentText(text)


def _unusable(message: str) -> SourceQueryError:
    return SourceQueryError(message, code="SOURCE_ERROR")


def _joined(links: Iterable[TextLink]) -> tuple[TextLink, ...]:
    """In the order of the text, and one link where neighbors lead to the same address: a PDF
    holds one for every line of the words."""
    joined: list[TextLink] = []
    latest: dict[str, int] = {}
    for link in sorted(links, key=lambda link: (link.start, link.end)):
        before = joined[latest[link.url]] if link.url in latest else None
        if before and link.start <= before.end + 1:
            joined[latest[link.url]] = replace(before, end=max(before.end, link.end))
        else:
            latest[link.url] = len(joined)
            joined.append(link)
    return tuple(joined)


def host_of(url: str) -> str | None:
    """The host of an address on the web. None for anything else, such as a link that somebody
    left as "https://[insert link here]"."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    return parts.hostname if parts.scheme in {"http", "https"} else None


class _Flat:
    """Collects parts of a text with one space between two words, and says where each began."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.size = 0

    def add(self, words: str) -> int:
        """Where the words begin, or would begin when there are none."""
        words = " ".join(words.split())
        begin = self.size
        if words:
            self.parts.append(words)
            self.size += len(words) + 1
        return begin

    def text(self) -> str:
        return " ".join(self.parts)


# PDFs --------------------------------------------------------------------------------------


def _pdf(body: bytes) -> DocumentText:
    if not all(map(shutil.which, POPPLER)):
        pages, links, made_on = _with_pypdf(body)
    else:
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "file.pdf"
            file.write_bytes(body)
            pages, links, made_on = _with_poppler(file)
    flat = _Flat()
    marks = tuple(Mark(flat.add(page), number) for number, page in enumerate(pages, 1))
    text = flat.text()
    if not _WORD.search(text):
        raise NoText("The PDF holds no words. It is probably a scan.")
    return DocumentText(
        text=text,
        marks=marks,
        marked_by="page",
        links=_joined(
            TextLink(marks[number - 1].start + start, marks[number - 1].start + end, url)
            for number, start, end, url in links
        ),
        made_on=made_on,
    )


_PageLink = tuple[int, int, int, str]
"""The number of the page, start and end in its flattened words, and the address."""


def _with_poppler(file: Path) -> tuple[list[str], list[_PageLink], str]:
    facts = _run("pdfinfo", "-isodates", str(file))
    made = re.search(r"(?m)^CreationDate:\s*(\S{10})", facts)
    # Every page ends with a form feed.
    text = _run("pdftotext", "-layout", "-enc", "UTF-8", str(file), "-")
    pages = [" ".join(page.split()) for page in text.split("\f")[:-1]]
    listed: dict[int, list[str]] = defaultdict(list)
    addresses = _run("pdfinfo", "-url", "-enc", "UTF-8", str(file))
    for number, url in re.findall(r"(?m)^\s*(\d+)\s+\S+\s+(https?://.*\S)", addresses):
        if 0 < int(number) <= len(pages) and host_of(url):
            listed[int(number)].append(url)
    links = _behind_words(file, pages, listed) if listed else []
    return pages, links, made[1] if made and _DAY.fullmatch(made[1]) else ""


def _run(tool: str, *arguments: str) -> str:
    try:
        done = subprocess.run([tool, *arguments], capture_output=True, timeout=TOOL_SECONDS)
    except subprocess.TimeoutExpired as exc:
        raise _unusable("The PDF takes too long to read.") from exc
    if done.returncode:
        raise _unusable("The PDF cannot be read.")
    return done.stdout.decode("utf-8", "replace")


def _behind_words(file: Path, pages: list[str], listed: dict[int, list[str]]) -> list[_PageLink]:
    """The links of a PDF with the words they lie behind. pdftohtml ties the two together but
    breaks some words apart, so its words only show the place in those of pdftotext."""
    span = ("-f", str(min(listed)), "-l", str(max(listed)))
    drawing = ("-xml", "-stdout", "-i", "-hidden", "-enc", "UTF-8")
    markup = _run("pdftohtml", *drawing, *span, str(file))
    parts = re.split(r'<page number="(\d+)"[^>]*>', markup.partition("<outline>")[0])
    drawn = {int(number): part for number, part in zip(parts[1::2], parts[2::2], strict=True)}
    links: list[_PageLink] = []
    for number, urls in sorted(listed.items()):
        parser = _VisibleText()
        parser.feed(drawn.get(number, ""))
        parser.close()
        words, anchors = _flattened(parser.text.getvalue(), parser.links)
        links += [
            (number, start, end, url)
            for url, places in _placed(words, anchors, pages[number - 1], urls).items()
            for start, end in places
        ]
    return links


def _placed(
    words: str, anchors: list[TextLink], page: str, urls: list[str]
) -> dict[str, list[tuple[int, int]]]:
    """Where the links of a page lie. words and anchors: the page as pdftohtml gives it. A link
    lies behind its own words or where the page prints its address. One with neither, such as a
    picture, is a link of the page as a whole and gets the empty place at its end."""
    behind: dict[str, list[TextLink]] = {url: [] for url in urls}
    for anchor in anchors:
        if anchor.url in behind and _WORD.search(words[anchor.start : anchor.end]):
            behind[anchor.url].append(anchor)
    same = _SameWords(words, page)
    placed: dict[str, list[tuple[int, int]]] = {}
    for url, own in behind.items():
        printed = printed_at(page, url)
        found = [place for anchor in own if (place := same.of(anchor))]
        # Words that are the printed address itself count with it.
        places = [
            (start, end)
            for start, end in found
            if not any(start < stop and begin < end for begin, stop in printed)
        ]
        if len(places) < len(own) or not own:
            places += printed
        placed[url] = places or [(len(page), len(page))]
    return placed


class _SameWords:
    """Finds words of one reading of a page in the other, which has the same words in nearly the
    same order."""

    def __init__(self, words: str, page: str) -> None:
        # Without punctuation, which one of the two sets apart from the word before it.
        here = [match.span() for match in re.finditer(r"\w+", words)]
        self._there = [match.span() for match in re.finditer(r"\w+", page)]
        self._starts = [start for start, _ in here]
        ours = [_plain(words[start:end]) for start, end in here]
        theirs = [_plain(page[start:end]) for start, end in self._there]
        # Comparing the usual page is quick. A table of a few thousand equal cells would take
        # minutes, so frequent words of a long page do not count as signposts.
        matcher = SequenceMatcher(None, ours, theirs, autojunk=len(theirs) > 1_500)
        self._same = {
            block.a + step: block.b + step
            for block in matcher.get_matching_blocks()
            for step in range(block.size)
        }

    def of(self, link: TextLink) -> tuple[int, int] | None:
        first = bisect.bisect_left(self._starts, link.start)
        last = bisect.bisect_left(self._starts, link.end)
        found = [self._same[at] for at in range(first, last) if at in self._same]
        return (self._there[found[0]][0], self._there[found[-1]][1]) if found else None


def _plain(words: str) -> str:
    """Words as they compare: one of the two readings writes "fi" as a single letter."""
    return unicodedata.normalize("NFKC", words).replace("\u200b", "").lower()


_ENDS = r"(?!\w|[/.?=&#%-]\w)"
"""An address ends here and is not the beginning of a longer one."""


@lru_cache(maxsize=512)
def _address(url: str) -> re.Pattern[str]:
    """Finds an address where a text prints it, also broken over lines, which have numbers in a
    court paper, and without the scheme or what follows a question mark."""
    inner = re.search(r".https?:/+(.+?)(?:___|__;|\Z)", url)
    written = []
    # An email gateway hides the real address in its own.
    for address in [url, inner[1]] if inner else [url]:
        bare = re.sub(r"\Ahttps?://", "", address)
        short = re.split(r"[?#]", bare)[0]
        for one in (bare, unquote(bare), short, unquote(short)):
            one = "".join(one.removeprefix("www.").rstrip("/").split())
            if "." in one:
                # A line number stands only in front of a letter or a sign. In front of a digit
                # it could be a part of the address, and the search could take forever.
                breaks = (r"\s?" if char.isdigit() else r"(?:\s\d{1,2}\s|\s?)" for char in one[1:])
                rest = zip(breaks, map(re.escape, one[1:]), strict=True)
                written.append(re.escape(one[0]) + "".join(map("".join, rest)))
    return re.compile(rf"(?<!\w)(?:{'|'.join(dict.fromkeys(written)) or r'(?!)'}){_ENDS}", re.I)


def printed_at(text: str, url: str) -> list[tuple[int, int]]:
    """Where the text itself prints the address of a link."""
    return [match.span() for match in _address(url).finditer(text)]


def _with_pypdf(body: bytes) -> tuple[list[str], list[_PageLink], str]:
    """For an installation without poppler. It is much slower, and the links stand at the end of
    their page."""
    pages: list[str] = []
    links: list[_PageLink] = []
    try:
        reader = PdfReader(io.BytesIO(body))
        for number, page in enumerate(reader.pages, 1):
            words = " ".join(page.extract_text().split())
            pages.append(words)
            for annotation in page.annotations or []:
                url = (annotation.get_object().get("/A") or {}).get("/URI")
                if host_of(str(url)):
                    links.append((number, len(words), len(words), str(url)))
        made = reader.metadata.creation_date if reader.metadata else None
    except Exception as exc:
        # pypdf raises many kinds of error on a damaged file.
        raise _unusable("The PDF cannot be opened.") from exc
    return pages, links, made.date().isoformat() if made else ""


# Web pages ---------------------------------------------------------------------------------


class _VisibleText(HTMLParser):
    """All text that a reader could see: everything except scripts, styles, templates and
    elements marked hidden."""

    SKIP = frozenset({"script", "style", "template", "svg"})
    VOID = frozenset(
        {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param"}
        | {"source", "track", "wbr"}
    )
    BREAK = frozenset(
        {"p", "div", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6", "section"}
        | {"article", "blockquote", "figcaption", "header", "footer", "dd", "dt"}
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.text = io.StringIO()
        self.links: list[TextLink] = []
        self.published = ""
        self._anchor: tuple[str, int] | None = None
        self._stack: list[str] = []
        self._open: Counter[str] = Counter()
        self._hidden_at: int | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        if tag in self.VOID:
            if tag == "br":
                self.text.write("\n")
            named = values.get("property") or values.get("name")
            if tag == "meta" and named == "article:published_time" and not self.published:
                self.published = values.get("content", "")
            return
        self._stack.append(tag)
        self._open[tag] += 1
        style = values.get("style", "").replace(" ", "").lower()
        hidden = tag in self.SKIP or "hidden" in values or "display:none" in style
        if self._hidden_at is None and hidden:
            self._hidden_at = len(self._stack)
        if tag == "a":
            self._close_anchor()
            if self._hidden_at is None and values.get("href"):
                self._anchor = values["href"], self.text.tell()
        if tag in self.BREAK:
            self.text.write("\n")

    def handle_endtag(self, tag: str) -> None:
        if not self._open[tag]:
            return
        if tag == "a":
            self._close_anchor()
        closed = ""
        while closed != tag:
            closed = self._stack.pop()
            self._open[closed] -= 1
        if self._hidden_at is not None and len(self._stack) < self._hidden_at:
            self._hidden_at = None
        if tag in self.BREAK:
            self.text.write("\n")

    def handle_data(self, data: str) -> None:
        if self._hidden_at is None:
            self.text.write(data)

    def close(self) -> None:
        super().close()
        self._close_anchor()

    def _close_anchor(self) -> None:
        if self._anchor:
            url, start = self._anchor
            self.links.append(TextLink(start, self.text.tell(), url))
            self._anchor = None


def _page(markup: str, address: str) -> DocumentText:
    parser = _VisibleText()
    parser.feed(markup)
    parser.close()
    text, anchors = _flattened(parser.text.getvalue(), parser.links)
    if _BOT_CHECK.search(text[:350]):
        raise SourceQueryError(
            "The site sent a check for bots instead of the page.", code="SOURCE_UNAVAILABLE"
        )
    if not _WORD.search(text):
        # A page has words. Without any, something went wrong that may be right tomorrow.
        raise _unusable("The site sent an empty page.")
    links = []
    for link in anchors:
        try:
            url = urljoin(address, link.url.strip())
        except ValueError:
            continue
        if host_of(url):
            links.append(TextLink(link.start, link.end, url))
    said = re.search(r"\"datePublished\"\s*:\s*\"(\d{4}-\d\d-\d\d)", markup)
    published = _DAY.match(parser.published.strip())
    return DocumentText(
        text=text,
        links=_joined(links),
        title=_title(markup[:HEAD_CHARACTERS]),
        published_on=published[0] if published else said[1] if said else "",
    )


def _title(head: str) -> str:
    begin = re.search(r"<title\b[^<>]*>", head, re.I)
    if not begin:
        return ""
    end = re.compile(r"</title", re.I).search(head, begin.end())
    return " ".join(unescape(head[begin.end() : end.start()]).split()) if end else ""


def _flattened(raw: str, links: list[TextLink]) -> tuple[str, list[TextLink]]:
    """The text with every run of white space made one space, and the links moved along."""
    words = [match.span() for match in re.finditer(r"\S+", raw)]
    begins = [begin for begin, _ in words]
    flat, size = [], 0
    for begin, end in words:
        flat.append(size)
        size += end - begin + 1

    def moved(at: int) -> int:
        """A place inside a word stays there. One between two words goes to the end of the first."""
        word = bisect.bisect_right(begins, at) - 1
        if word < 0:
            return 0
        begin, end = words[word]
        return flat[word] + min(at, end) - begin

    placed = []
    for link in links:
        end = moved(link.end)
        # The start skips the white space before the first word of the link.
        begin = bisect.bisect_left(begins, link.start)
        inside = moved(link.start)
        if begin < len(words) and raw[link.start : begins[begin]].isspace():
            inside = flat[begin]
        placed.append(TextLink(min(inside, end), end, link.url))
    return " ".join(raw[begin:end] for begin, end in words), placed


def _decoded(raw: Raw) -> str:
    named = re.search(r"charset=[\"']?([\w-]+)", raw.content_type, re.I)
    if named:
        name = named[1]
    else:
        meta = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", raw.body[:4096], re.I)
        name = meta[1].decode("ascii", "ignore") if meta else "utf-8"
    # Browsers read pages labeled Latin-1 or ASCII as Windows-1252 (WHATWG encoding rules).
    if name.lower() in {"iso-8859-1", "latin-1", "latin1", "us-ascii", "ascii"}:
        name = "cp1252"
    try:
        return raw.body.decode(name, "replace")
    except (LookupError, UnicodeError):
        return raw.body.decode("utf-8", "replace")


# Captions ----------------------------------------------------------------------------------


def _captions(body: bytes) -> DocumentText:
    """The cues in file order, each marked with the second at which it begins."""
    flat = _Flat()
    marks = []
    raw = body.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")
    for cue in re.split(r"\n\s*\n", raw):
        time = _CUE.search(cue)
        if not time:
            continue
        words = unescape(re.sub(r"<[^<>]+>", "", cue[time.end() :]))
        hours, minutes, seconds = map(int, time.groups("0"))
        marks.append(Mark(flat.add(words), hours * 3600 + minutes * 60 + seconds))
    text = flat.text()
    if not _WORD.search(text):
        raise NoText("The caption file holds no words.")
    return DocumentText(text, tuple(marks), "seconds")
