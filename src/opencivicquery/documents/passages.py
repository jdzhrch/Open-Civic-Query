"""Finds phrases in the words of a document and cuts out the passages around them.

A program may look for the same phrases again in what comes back, so a passage holds enough on
both sides of a match, and no match is dropped without a sign. A document that may not be returned
whole is quoted: less around each match, and only a part of the text in all.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise

from opencivicquery.documents.text import host_of, printed_at
from opencivicquery.documents.types import DocumentText, TextLink
from opencivicquery.sources.base import SourceQueryError

MAX_PHRASES = 10
MAX_PHRASE_LENGTH = 200
BEFORE = 1_000
AFTER = 1_000
AFTER_CAPTION = 1_700
"""Captions name a speaker only when they hand over, often long after the words."""
ROOM = 200_000
"""Characters of passages in one answer. What does not fit comes with the next one."""

QUOTED_AROUND = (1_000, 500, 250, 150)
"""Characters on each side of a match in a quoted document. Less is taken while the passages
together hold more than a fifth of its text."""
QUOTED_LEAST = 2_500
"""They may hold this many characters where a fifth is less, and never more than half."""
QUOTED_FLOOR = 400
"""One place of a very short document needs this much, even where it is more than half."""
QUOTED_PASSAGE = 2_700

_MONEY = "$€£"
_PART = re.compile(rf"[{_MONEY}]\d\w*|\w+")
"""A word of a phrase. An amount of money keeps its sign."""

_COMMON_WORDS = """
a about after all also an and any are as at be been but by can could did do does for from had has
have he her his how i if in into is it its may more my no not of on one or our out she should so
some such than that the their them there these they this to up was we were what when which who
will with would you your
"""
_COMMON = frozenset(_COMMON_WORDS.split())
"""Alone they are no search, and their passages would add up to the whole document."""


@dataclass(frozen=True)
class Phrase:
    words: str
    pattern: re.Pattern[str]
    is_address: bool
    """A phrase with a dot and no space, which is also looked for in the addresses of links."""


def phrases(words: Sequence[str]) -> tuple[Phrase, ...]:
    """The phrases of a call, each once, or a SourceQueryError that says what is wrong."""
    cleaned = dict.fromkeys(" ".join(one.replace('"', " ").split()) for one in words)
    if not 1 <= len(cleaned) <= MAX_PHRASES:
        raise _refused(f"Give 1 to {MAX_PHRASES} phrases in words.")
    return tuple(_phrase(one) for one in cleaned)


def _refused(message: str) -> SourceQueryError:
    return SourceQueryError(message, code="INVALID_QUERY_ARGUMENT", argument="words")


def _phrase(words: str) -> Phrase:
    parts = re.findall(r"\w+", words)
    if not parts:
        raise _refused("Each phrase needs a letter or a digit.")
    if len(words) > MAX_PHRASE_LENGTH:
        raise _refused(f"A phrase has at most {MAX_PHRASE_LENGTH} characters.")
    if all(part.lower() in _COMMON for part in parts):
        raise _refused(f"“{words}” stands in nearly every document. Look for something rarer.")
    if "." in words and " " not in words:
        address = re.compile(rf"(?<!\w){re.escape(words)}(?!\w)", re.IGNORECASE)
        return Phrase(words, address, True)
    if sum(part.startswith("_") for part in parts) > 3:
        # Each could begin at several places of a drawn line, and many could take forever.
        raise _refused("A phrase has at most three words that begin with an underscore.")
    parts = _PART.findall(words)
    pattern = _written(parts[0])
    for before, part in pairwise(parts):
        pattern += _gap(before, part) + _written(part)
    written_as_one = "".join(map(_written, parts))
    first, last = parts[0], parts[-1]
    # "500 units" is not in "1,500 units", and "Prop 1" or "$5" not in "Prop 1,000" or "$5,000".
    front = "" if first[0] in _MONEY else r"(?<!\w)"
    front += r"(?<!\d,)" if re.fullmatch(r"\d{3}", first) else ""
    back = r"(?!\w)"
    back += r"(?!,\d{3}(?!\d))" if re.search(r"\d\Z", last) else ""
    back += r"(?!\.\d)" if last[0] in _MONEY else ""
    return Phrase(
        words,
        re.compile(f"{front}(?:{pattern}|{written_as_one}){back}", re.IGNORECASE),
        False,
    )


def _written(part: str) -> str:
    return (
        rf"{re.escape(part[0])}\s?{re.escape(part[1:])}" if part[0] in _MONEY else re.escape(part)
    )


def _gap(before: str, part: str) -> str:
    """What may stand between two words of a phrase. Captions and PDFs break a name apart with
    line numbers and punctuation. Digits beside a number would make it another number, so
    "District 1" is not in "District 11", and "Prop 1 funds" not in "Prop 12 funds"."""
    if re.match(r"\d", part) or part[0] in _MONEY:
        return r"[\W_]{1,4}"
    # The part in front of [\W_] leaves plain white space to the first half, so there is one way
    # to read each gap.
    whole_number = r"(?!\d)" if re.search(r"\d\Z", before) else ""
    return rf"{whole_number}(?:[\s\d]{{1,12}}|(?!\s+[^\W_])[\W_]{{1,4}})"


@dataclass(frozen=True)
class Match:
    start: int
    """In the text of its passage."""
    end: int
    word: str
    """The phrase as it was asked for."""
    at: int | None
    """The page of a PDF or the second of captions."""


@dataclass(frozen=True)
class Passage:
    text: str
    matches: tuple[Match, ...]


@dataclass(frozen=True)
class Found:
    passages: tuple[Passage, ...] = ()
    places: int = 0
    """How often the phrases stand in the document."""
    shown: int = 0
    """How many of these places the passages hold, those of later answers included."""
    next_start: int | None = None
    """Where to look on when the passages did not fit in one answer."""


@dataclass
class _Stretch:
    start: int
    end: int
    needed: int
    """Where its last match ends, with the address that the match lies in."""
    matches: list[tuple[int, int, str]]


def find(
    document: DocumentText,
    wanted: Sequence[Phrase],
    *,
    start: int = 0,
    most: int | None = None,
    quoted: bool = False,
) -> Found:
    """The passages around the phrases, in the order of the text. start: a next_start of an
    earlier answer for the same phrases. most: at most so many passages. quoted: the document may
    not be returned whole. What is shown is chosen for the whole document, so reading on from a
    start gives no more than that."""
    shown = Shown(document, wanted)
    matches = _matches(shown.text, wanted)
    if quoted:
        chosen = _quoted(shown, matches, most, len(document.text))
    else:
        after = AFTER_CAPTION if document.marked_by == "seconds" else AFTER
        chosen = _stretches(shown, matches, BEFORE, after, ROOM)[:most]
    passages: list[Passage] = []
    next_start = None
    room = ROOM
    for stretch in chosen:
        if stretch.start < start:
            continue
        room -= stretch.end - stretch.start
        if passages and room < 0:
            next_start = stretch.start
            break
        passages.append(
            Passage(
                text=shown.text[stretch.start : stretch.end].rstrip(),
                matches=tuple(
                    Match(begin - stretch.start, end - stretch.start, word, shown.at(begin))
                    for begin, end, word in stretch.matches
                ),
            )
        )
    return Found(tuple(passages), len(matches), sum(len(one.matches) for one in chosen), next_start)


def _stretches(
    shown: Shown, matches: Sequence[tuple[int, int, str]], before: int, after: int, longest: int
) -> list[_Stretch]:
    """The text around each match. Stretches that touch become one, as long as it is not longer
    than the longest that is allowed. Only what stands around a match is ever cut: a stretch
    holds each of its matches whole, and a hidden address that one lies in with the word before
    it, even where that is longer."""
    text = shown.text
    stretches: list[_Stretch] = []
    for match in matches:
        first, needed = shown.whole(match)
        if needed - first > max(longest, QUOTED_PASSAGE):
            first, needed = match[0], max(match[1], min(needed, match[0] + longest))
        begin = min(first, _word_start(text, match[0] - before))
        end = max(needed, _word_end(text, match[1] + after))
        last = stretches[-1] if stretches else None
        if last and begin <= last.end:
            if needed <= last.end or needed - last.start <= longest:
                last.end = max(last.end, _cut(text, needed, min(end, last.start + longest)))
                last.needed = max(last.needed, needed)
                last.matches.append(match)
                continue
            last.end = max(last.needed, min(last.end, first))
            begin = min(first, last.end + (text[last.end : last.end + 1] == " "))
        room = max(longest, needed - first)
        if end - begin > room:
            # Half of what is left goes in front, or more where less stands behind.
            spare = room - (needed - first)
            earliest = first - max(spare // 2, spare - (end - needed))
            if earliest > begin:
                begin = text.find(" ", earliest - 1, first) + 1 or first
            end = _cut(text, needed, min(end, begin + room))
        stretches.append(_Stretch(begin, end, needed, [match]))
    return stretches


def _cut(text: str, needed: int, end: int) -> int:
    """The end, or the last one before it that cuts no word. What is needed stays."""
    if end <= needed or end >= len(text) or text[end] == " ":
        return max(needed, end)
    return max(needed, text.rfind(" ", needed, end))


def _quoted(
    shown: Shown, matches: Sequence[tuple[int, int, str]], most: int | None, size: int
) -> list[_Stretch]:
    """The passages of a document of this size that may not be returned whole. A fifth of its text
    is aimed at with less around each place. Places are left out only where a source allows a few
    passages, or where even the shortest would add up to more than half. One place always stays."""
    half = max(QUOTED_FLOOR, size // 2)
    fifth = min(half, max(QUOTED_LEAST, size // 5))
    stretches: list[_Stretch] = []
    for around in QUOTED_AROUND:
        stretches = _stretches(shown, matches, around, around, min(QUOTED_PASSAGE, fifth))
        if most is not None:
            stretches = _best(shown, stretches, most)
        if _length(stretches) <= fifth:
            return stretches
    if most is not None:
        while len(stretches) > 1 and _length(stretches) > fifth:
            stretches = _best(shown, stretches, len(stretches) - 1)
    elif _length(stretches) > half:
        ranked = sorted(matches, key=lambda match: (shown.rank(match), match))

        def first(count: int) -> list[_Stretch]:
            around = QUOTED_AROUND[-1]
            return _stretches(shown, sorted(ranked[:count]), around, around, QUOTED_PASSAGE)

        fits = bisect.bisect_right(
            range(len(ranked)), half, key=lambda count: _length(first(count))
        )
        stretches = first(max(1, fits - 1))
        for stretch in stretches:
            # A place that was left out can stand beside one that was not.
            begin = bisect.bisect_left(matches, stretch.start, key=lambda match: match[0])
            end = bisect.bisect_right(matches, stretch.end, key=lambda match: match[1])
            stretch.matches = list(matches[begin:end])
    return stretches


def _length(stretches: Sequence[_Stretch]) -> int:
    return sum(stretch.end - stretch.start for stretch in stretches)


def _best(shown: Shown, stretches: list[_Stretch], most: int) -> list[_Stretch]:
    """As many as are allowed, those with a place in the words of the text first."""
    ranked = sorted(stretches, key=lambda one: (min(map(shown.rank, one.matches)), one.start))
    return sorted(ranked[:most], key=lambda stretch: stretch.start)


def _matches(text: str, wanted: Sequence[Phrase]) -> list[tuple[int, int, str]]:
    """Every place that holds a phrase, without those that lie inside a longer one."""
    places = sorted(
        (
            (*match.span(), phrase.words)
            for phrase in wanted
            for match in phrase.pattern.finditer(text)
        ),
        key=lambda place: (place[0], -place[1]),
    )
    kept: list[tuple[int, int, str]] = []
    for place in places:
        if not kept or place[1] > kept[-1][1]:
            kept.append(place)
    return kept


def _word_start(text: str, at: int) -> int:
    """The place itself, or a little before it, so that no word is cut."""
    if at <= 0:
        return 0
    space = text.rfind(" ", max(0, at - 100), at)
    if space >= 0:
        return space + 1
    # A text without spaces, such as a Chinese one, still has punctuation.
    return next((one for one in range(at, max(0, at - 100), -1) if not _inside_word(text, one)), at)


def _word_end(text: str, at: int) -> int:
    if at >= len(text):
        return len(text)
    space = text.find(" ", at, at + 100)
    if space >= 0:
        return space
    stop = min(len(text), at + 100)
    return next((one for one in range(at, stop) if not _inside_word(text, one)), at)


def _inside_word(text: str, at: int) -> bool:
    return re.fullmatch(r"\w\w", text[at - 1 : at + 1]) is not None


@dataclass(frozen=True)
class _Printed:
    """An address that was added to the text."""

    start: int
    end: int
    added: int
    """How much was added up to its end."""
    page: int | None
    """For a link of a page as a whole: which one."""


class Shown:
    """The text of a document with hidden addresses printed behind their words: those that hold a
    phrase, or without phrases every one that leads away from the site of the document (home)."""

    def __init__(
        self, document: DocumentText, wanted: Sequence[Phrase] | None = None, *, home: str = ""
    ) -> None:
        self._marks = document.marks
        self._mark_starts = [mark.start for mark in document.marks]
        self._printed: list[_Printed] = []
        source = document.text
        self._length = len(source)
        phrases = [phrase.pattern for phrase in wanted or () if phrase.is_address]
        site = host_of(home)
        places: dict[tuple[int, str], int | None] = {}
        for link in document.links:
            words = source[link.start : link.end]
            if wanted is None:
                hidden = host_of(link.url) not in {site, None} and not printed_at(words, link.url)
            else:
                looked_for = [pattern for pattern in phrases if pattern.search(link.url)]
                shows = bool(looked_for and printed_at(words, link.url))
                hidden = any(not (shows and pattern.search(words)) for pattern in looked_for)
            if not hidden:
                continue
            if document.marked_by == "page" and not words:
                first, last = self._pages(link.start)
                where = f"page {first}" if first == last else f"one of the pages {first} to {last}"
                address = f" >> Also on {where} (link to {link.url}) >>"
                at = min(link.start, len(source))
                # Behind the last word before a page without words, not in front of the next one.
                places[at - (source[at - 1 : at] == " "), address] = first
            else:
                places[_before_stop(source, link), f" (link to {link.url})"] = None
        parts, done, added = [], 0, 0
        for (at, address), page in sorted(
            places.items(), key=lambda one: (one[0][0], bool(one[1]))
        ):
            parts += [source[done:at], address]
            start = at + added
            done, added = at, added + len(address)
            self._printed.append(_Printed(start, start + len(address), added, page))
        self.text = "".join([*parts, source[done:]])

    def _pages(self, at: int) -> tuple[int, int]:
        """The page of a link that lies behind no words: its place is the end of the page, or the
        beginning of a page without words, which the page after it shares."""
        sharing = [mark.value for mark in self._marks if mark.start == at]
        if not sharing:
            number = self._marks[bisect.bisect_right(self._mark_starts, at) - 1].value
            return number, number
        # The last one that begins here has the words that follow, unless the text ends.
        blank = sharing[:-1] if at < self._length else sharing
        return (blank or sharing)[0], (blank or sharing)[-1]

    def whole(self, match: tuple[int, int, str]) -> tuple[int, int]:
        """From where to where a match reaches: with all of the printed address that it lies in
        and the word in front of that."""
        last = bisect.bisect_right(self._printed, match[0], key=lambda one: one.start) - 1
        if last < 0 or match[0] >= self._printed[last].end:
            return match[0], match[1]
        printed = self._printed[last]
        near = max(0, printed.start - 100)
        word = max(near, self.text.rfind(" ", near, printed.start) + 1)
        return word, max(match[1], printed.end)

    def rank(self, match: tuple[int, int, str]) -> int:
        """What a place tells, the most first: the words of the text, the hidden address of an
        article, the hidden address of a home page, which is often only a menu."""
        if self.whole(match)[0] == match[0]:
            return 0
        return 1 if re.match(r"/[^\s)?#/_]", self.text[match[1] : match[1] + 2]) else 2

    def at(self, place: int) -> int | None:
        """The page or the second of a place in the new text."""
        if not self._marks:
            return None
        last = bisect.bisect_right(self._printed, place, key=lambda one: one.start) - 1
        if last >= 0:
            printed = self._printed[last]
            if place < printed.end:
                if printed.page is not None:
                    return printed.page
                place = printed.end  # A place inside an address belongs to the words before it.
            place -= printed.added
        return self._marks[max(0, bisect.bisect_right(self._mark_starts, place) - 1)].value


def _before_stop(text: str, link: TextLink) -> int:
    return link.start + len(text[link.start : link.end].rstrip().rstrip(".?!"))
