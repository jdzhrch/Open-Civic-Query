"""Passages around phrases, and what a program finds in them that looks a second time."""

from __future__ import annotations

import random
import re
import time
from collections import Counter
from typing import Any

import pytest

from opencivicquery.documents import passages as passages_module
from opencivicquery.documents.passages import Found, find, phrases
from opencivicquery.documents.types import DocumentText, Mark, TextLink
from opencivicquery.sources.base import SourceQueryError

STORY = "https://baypaper.org/2026/05/dog-court"
FILLER = "The committee heard the report of the clerk and voted to continue the item. "


def looked_up(text: DocumentText | str, *words: str, **given: Any) -> Found:
    document = text if isinstance(text, DocumentText) else DocumentText(" ".join(text.split()))
    return find(document, phrases(words), **given)


def matched(found: Found) -> list[str]:
    return [
        passage.text[match.start : match.end]
        for passage in found.passages
        for match in passage.matches
    ]


# What counts as a match --------------------------------------------------------------------


@pytest.mark.parametrize(
    "written",
    [
        "Bay Paper",
        "BAY PAPER",
        "Bay 28 Paper",
        "Bay 12 13 14 Paper",
        "Bay. Paper",
        "Bay, - Paper",
        "Bay-Paper",
        "Bay_Paper",
        "baypaper",
        "@baypaper",
    ],
)
def test_a_broken_name_is_found(written: str) -> None:
    text = f"Read it in the {written} (May 4) again."
    found = looked_up(text, "Bay Paper")

    assert matched(found) == [written.removeprefix("@")]
    assert found.passages[0].text == text
    assert found.passages[0].matches[0].word == "Bay Paper"
    assert found.passages[0].matches[0].at is None


@pytest.mark.parametrize(
    "written",
    ["Bay Papers", "Subbay Paper", "Bay of Paper", "Bay 1234567890123 Paper", "Bay ..... Paper"],
)
def test_other_words_are_not_the_name(written: str) -> None:
    assert looked_up(f"See {written} here", "Bay Paper") == Found()


@pytest.mark.parametrize(
    ("phrase", "text"),
    [
        ("District 1", "District 1"),
        ("District 1", "DISTRICT, 1"),
        ("District 1", "District1"),
        ("District 1", "District-1"),
        ("Prop 1", "Prop 1, 2026"),
        ("Prop 1 funds", "Prop 1 funds"),
        ("Prop 1 funds", "Prop 1 28 funds"),
        ("May 4", "May 4,2026"),
        ("May 2026", "May 2026.12"),
        ("1 2 3 4 5", "1-2-3-4-5"),
        ("48 Bays", "48 28 Bays"),
        ("500 units", "500 units"),
        ("5,000 units", "5,000 units"),
        ("$5", "$5"),
        ("$5", "US$ 5."),
        ("over $5 million", "over $5 million"),
    ],
)
def test_a_number_in_a_phrase_is_found(phrase: str, text: str) -> None:
    assert len(matched(looked_up(f"See {text} here", phrase))) == 1


@pytest.mark.parametrize(
    ("phrase", "text"),
    [
        ("District 1", "District 11"),
        ("District 1", "District 10 1"),
        ("District 5", "District 15"),
        ("Prop 1", "Prop 12"),
        ("Prop 1", "Prop 21"),
        ("Prop 1", "Prop 1,000"),
        ("Prop 1 funds", "Prop 12 funds"),
        ("Prop 1 funds", "Prop 11 funds"),
        ("File 26067", "File 260675"),
        ("File 26067", "File 126067"),
        ("48 Bays", "148 Bays"),
        ("48 Bays", "482 Bays"),
        ("500 units", "1,500 units"),
        ("5,000 units", "15,000 units"),
        ("$5", "$5,000"),
        ("$5", "$5.50"),
        ("$5", "$15"),
        ("$5", "page 5"),
        ("over $5 million", "over $15 million"),
        ("over $5 million", "over $5.5 million"),
        ("over $5 million", "over 5 million"),
    ],
)
def test_another_number_is_not_the_one_in_a_phrase(phrase: str, text: str) -> None:
    assert looked_up(f"See {text} here", phrase) == Found()


def test_an_address_is_matched_as_it_stands() -> None:
    text = "See www.baypaper.org/2026 or baypaper org or tips@baypaper.org. Not baypaper.organic"
    assert matched(looked_up(text, "baypaper.org")) == ["baypaper.org", "baypaper.org"]


def test_a_match_inside_a_longer_one_is_told_once() -> None:
    found = looked_up("See baypaper.org and Bay Paper", "Bay Paper", "baypaper.org")
    assert [match.word for match in found.passages[0].matches] == ["baypaper.org", "Bay Paper"]


@pytest.mark.parametrize(
    "words",
    [
        [],
        [" "],
        ["..."],
        ["the"],
        ["Of The"],
        ["x" * 201],
        ["a _b _c _d _e"],
        [f"name {number}" for number in range(11)],
    ],
)
def test_words_that_are_no_search_are_refused(words: list[str]) -> None:
    with pytest.raises(SourceQueryError) as caught:
        phrases(words)
    assert (caught.value.code, caught.value.argument) == ("INVALID_QUERY_ARGUMENT", "words")


def test_no_phrase_takes_forever() -> None:
    zeros = DocumentText(" ".join(["0"] * 100_000))
    letters = DocumentText(" ".join(["a"] * 100_000))
    began = time.perf_counter()

    assert find(zeros, phrases([" ".join(["0"] * 90) + " 1"])) == Found()
    assert find(zeros, phrases([" ".join(["0"] * 90) + " b"])) == Found()
    assert find(DocumentText("_" * 100_000), phrases(["a _b _c _d"])) == Found()
    assert find(letters, phrases([" ".join(["a"] * 90) + " b"])) == Found()
    assert time.perf_counter() - began < 10


# Links -------------------------------------------------------------------------------------


def linked(text: str, words: str, url: str = STORY) -> DocumentText:
    start = text.index(words)
    return DocumentText(text, links=(TextLink(start, start + len(words), url),))


@pytest.mark.parametrize(
    ("text", "words", "shown"),
    [
        ("They read the story. Then", "the story", f"the story (link to {STORY}). Then"),
        ("They read the story! Then", "the story!", f"the story (link to {STORY})! Then"),
        ("They read the story", "story", f"the story (link to {STORY})"),
        ("Bay Paper wrote", "Bay Paper", f"Bay Paper (link to {STORY}) wrote"),
    ],
)
def test_a_hidden_address_is_printed_behind_its_words(text: str, words: str, shown: str) -> None:
    (passage,) = looked_up(linked(text, words), "baypaper.org").passages

    assert shown in passage.text
    assert passage.text[passage.matches[0].start : passage.matches[0].end] == "baypaper.org"


@pytest.mark.parametrize(
    "words", [STORY, "baypaper.org/2026/05/dog-court", "BayPaper.org/2026/05/ dog-court"]
)
def test_an_address_that_the_words_show_is_not_printed_again(words: str) -> None:
    (passage,) = looked_up(linked(f"See {words} here", words), "baypaper.org").passages
    assert "(link to" not in passage.text


def test_an_address_that_a_line_break_cuts_in_the_name_is_printed() -> None:
    words = "https://baypap er.org/2026/05/dog-court"
    assert len(matched(looked_up(linked(f"See {words} here", words), "baypaper.org"))) == 1


def test_only_an_address_is_looked_for_in_links() -> None:
    other = "https://example.org/bay-paper-reports"
    assert looked_up(linked("See this here", "this", other), "Bay Paper") == Found()
    # An email gateway puts its own address in front of the real one.
    gate = f"https://gate.example.com/v2/___{STORY}___.YXA"
    assert matched(looked_up(linked("See this", "this", gate), "baypaper.org")) == ["baypaper.org"]


def test_a_match_tells_its_page_also_behind_printed_addresses() -> None:
    text = "One link here. Bay Paper here. A Bay Paper there"
    second, third = text.index("Bay"), text.index("A Bay")
    links = (TextLink(4, 8, STORY), TextLink(second, second + 9, STORY + "/2"))
    document = DocumentText(text, (Mark(0, 1), Mark(second, 2), Mark(third, 3)), "page", links)
    (passage,) = looked_up(document, "Bay Paper", "baypaper.org").passages

    assert [(match.word, match.at) for match in passage.matches] == [
        ("baypaper.org", 1),
        ("Bay Paper", 2),
        ("baypaper.org", 2),
        ("Bay Paper", 3),
    ]


def test_a_link_without_words_is_one_of_its_page_and_of_no_sentence() -> None:
    text = "The first page ends in a third page here"
    third = text.index("third")
    marks = (Mark(0, 1), Mark(third, 2), Mark(third, 3))
    links = (TextLink(third - 1, third - 1, STORY), TextLink(third, third, STORY + "/2"))
    (passage,) = looked_up(DocumentText(text, marks, "page", links), "baypaper.org").passages

    assert passage.text == (
        f"The first page ends in a >> Also on page 1 (link to {STORY}) >> "
        f">> Also on page 2 (link to {STORY}/2) >> third page here"
    )
    assert [match.at for match in passage.matches] == [1, 2]
    assert second_look(passage.text)[0][0] == "baypaper.org"


def test_a_long_address_is_not_cut_in_a_quote() -> None:
    url = "https://gate.example.com/___" + STORY + "/" + "x" * 900
    text = FILLER * 60 + "Look at this. " + FILLER * 60
    (passage,) = looked_up(linked(text, "this", url), "baypaper.org", quoted=True).passages
    assert f"(link to {url})" in passage.text


# The size of passages ------------------------------------------------------------------------


def test_a_passage_reaches_a_thousand_characters_and_cuts_no_word() -> None:
    text = (FILLER * 40 + "Bay Paper " + FILLER * 40).strip()
    (passage,) = looked_up(text, "Bay Paper").passages
    match = passage.matches[0]

    assert 1_000 <= match.start < 1_020
    assert 1_000 <= len(passage.text) - match.end < 1_020
    assert f" {passage.text} " in text


def test_captions_reach_further_behind_a_match() -> None:
    text = (FILLER * 40 + "Bay Paper " + FILLER * 40).strip()
    document = DocumentText(text, (Mark(0, 5),), "seconds")
    (passage,) = looked_up(document, "Bay Paper").passages
    assert 1_700 <= len(passage.text) - passage.matches[0].end < 1_720
    assert passage.matches[0].at == 5


@pytest.mark.parametrize(("apart", "count"), [(1_900, 1), (2_100, 2)])
def test_stretches_that_touch_are_one_passage(apart: int, count: int) -> None:
    text = "Bay Paper " + (FILLER * 40)[:apart].strip() + " Bay Paper"
    found = looked_up(text, "Bay Paper")
    assert len(found.passages) == count
    assert len(matched(found)) == 2


def test_a_source_may_allow_only_some_passages() -> None:
    found = looked_up(("Bay Paper " + FILLER * 40) * 5, "Bay Paper", most=2)
    assert len(found.passages) == 2
    assert (found.shown, found.places, found.next_start) == (2, 5, None)


def test_a_quoted_document_keeps_every_place_with_less_around_it() -> None:
    letter = "Dear Supervisors, I read in the Bay Paper " + FILLER * 20 + "Yours, a neighbor. "
    alone = looked_up(FILLER * 200 + "Bay Paper " + FILLER * 200, "Bay Paper", quoted=True)
    packet = looked_up(letter * 15, "Bay Paper", quoted=True)

    assert 2_000 < len(alone.passages[0].text) <= 2_300
    assert (packet.shown, packet.places, len(packet.passages)) == (15, 15, 15)
    assert sum(len(passage.text) for passage in packet.passages) <= len(letter) * 3
    assert all(len(passage.text) < 600 for passage in packet.passages)


def test_a_word_on_every_line_gives_half_of_a_quoted_document() -> None:
    text = "Bay Paper and so much more. " * 1_000
    found = looked_up(text, "Bay Paper", quoted=True)
    given = sum(len(passage.text) for passage in found.passages)
    assert 0.45 * len(text) < given <= len(text) / 2
    assert 450 < found.shown < found.places == 1_000


def test_places_in_the_words_come_before_hidden_addresses() -> None:
    menu, story = "Bay menu ", "A story here. "
    text = (
        menu + FILLER * 60 + menu + FILLER * 60 + story + FILLER * 60 + "The Bay Paper. " + FILLER
    )
    first, second = 0, text.index(menu, 5)
    links = (
        TextLink(first, first + 3, "https://baypaper.org/"),
        TextLink(second, second + 3, "https://baypaper.org"),
        TextLink(text.index("story"), text.index("story") + 5, STORY),
    )
    document = DocumentText(text.strip(), links=links)
    found = looked_up(document, "Bay Paper", "baypaper.org", quoted=True, most=2)

    assert (found.shown, found.places) == (2, 4)
    assert STORY in found.passages[0].text
    assert "The Bay Paper." in found.passages[1].text


def test_a_short_quoted_document_gives_2500_characters() -> None:
    found = looked_up("city " + (FILLER + "city ") * 60, "city", quoted=True)
    assert 2_000 < sum(len(passage.text) for passage in found.passages) <= 2_500


@pytest.mark.parametrize("most", [None, 2])
def test_what_is_quoted_stands_in_the_document(most: int | None) -> None:
    for seed in range(150):
        document = made_up(seed, seed % 2 == 0)
        words = (*NAMES, *HOSTS)
        whole = looked_up(document, *words)
        found = looked_up(document, *words, quoted=True, most=most)
        every = [(match.word, match.at) for one in whole.passages for match in one.matches]
        shown = [(match.word, match.at) for one in found.passages for match in one.matches]
        given = sum(len(passage.text) for passage in found.passages)
        share = 2 if most is None else 5

        assert found.places == len(every) and found.shown == len(shown)
        assert not Counter(shown) - Counter(every), seed
        assert given <= max(2_500, len(document.text) / share)
        assert all(len(passage.text) <= 2_700 for passage in found.passages)
        assert most is None or len(found.passages) <= most
        text = with_addresses(document)
        assert all(passage.text in text for passage in found.passages), seed
        later = looked_up(document, *words, quoted=True, most=most, start=1_000)
        assert set(later.passages) <= set(found.passages)


@pytest.mark.parametrize("gap", [1, 60])
def test_what_does_not_fit_comes_with_the_next_answer(
    gap: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(passages_module, "ROOM", 9_000)
    text = " ".join(f"Bay Paper {FILLER * gap}no{number}" for number in range(400 // gap + 5))
    seen: list[str] = []
    start: int | None = 0
    while start is not None:
        found = looked_up(text, "Bay Paper", start=start)
        assert sum(len(passage.text) for passage in found.passages) <= 9_000 + 2 * 1_100
        seen += matched(found)
        assert found.next_start is None or found.next_start > start
        start = found.next_start
    assert len(seen) == text.count("Bay Paper")


def test_a_short_quoted_text_is_cut_around_the_match_and_not_in_front_of_it() -> None:
    text = "Dear board, " + "w " * 300 + "the Bay Paper reported this today. Thank you."
    found = looked_up(text, "Bay Paper", quoted=True)
    assert matched(found) == ["Bay Paper"]
    assert len(found.passages[0].text) <= 400


def test_a_long_address_never_leaves_a_quoted_letter_without_a_passage() -> None:
    url = "https://gate.example.com/___" + STORY + "/" + "x" * 300
    for size in (0, 2, 4, 8, 16):
        document = linked(FILLER * size + "I read it here today. " + FILLER * size, "here", url)
        (passage,) = looked_up(document, "baypaper.org", quoted=True).passages
        assert f"here (link to {url})" in passage.text


def test_matches_that_share_a_word_both_stay_whole() -> None:
    text = "Bay Paper City Hall " * 300
    words = ("Bay Paper", "Paper City", "City Hall")
    for found in (looked_up(text, *words), looked_up(text, *words, quoted=True)):
        assert Counter(found_words(found)) == Counter(matched_words(found))
    assert len(looked_up(text, *words, quoted=True).passages) > 1


def found_words(found: Found) -> list[str]:
    return [match.word.lower() for one in found.passages for match in one.matches]


def matched_words(found: Found) -> list[str]:
    return [words.lower() for words in matched(found)]


def test_every_passage_holds_its_matches() -> None:
    """Texts of every length, with matches anywhere, side by side, overlapping, and in long
    addresses."""
    chance = random.Random(20261229)
    wanted = phrases(["Bay Paper", "Paper City", "baypaper.org"])
    patterns = {phrase.words: phrase.pattern for phrase in wanted}
    named = ["Bay Paper", "Bay Paper City", "baypaper.org/a", "Bay 28 Paper", "Bay Paper Bay Paper"]
    for number in range(1_500):
        size = chance.randrange(200, 6_000)
        words = [chance.choice(["item", "w" * 9, "é", "x" * 130, "of"]) for _ in range(size // 7)]
        for _ in range(chance.randrange(1, 7)):
            words.insert(chance.randrange(len(words) + 1), chance.choice(named))
        text = " ".join(words)[:size].strip()
        links = []
        for _ in range(chance.randrange(3)):
            begin = chance.randrange(len(text))
            url = f"https://baypaper.org/{'x' * chance.choice([0, 9, 300, 3_000])}"
            links.append(TextLink(begin, min(len(text), begin + 9), url))
        document = DocumentText(text, links=tuple(sorted(links, key=lambda link: link.start)))
        quoted, most = chance.random() < 0.7, chance.choice([None, 2])
        found = find(document, wanted, quoted=quoted, most=most)

        assert bool(found.passages) is bool(found.places), number
        for passage in found.passages:
            assert passage.matches, number
            for match in passage.matches:
                there = passage.text[match.start : match.end]
                assert patterns[match.word].fullmatch(there), (number, match, there)
        if quoted and found.passages:
            sizes = [len(passage.text) for passage in found.passages]
            allowed = max(400, len(text) // 2)
            assert sum(sizes) <= allowed + max(sizes), number


# A program that looks again --------------------------------------------------------------------

NAMES = ("Bay Paper", "The Hill Local", "7 Corners")
HOSTS = ("baypaper.org", "hilllocal.com")
AROUND = 700
SENTENCE = 300
STOPS = (". ", "? ", "! ", ">>")


def second_pattern() -> re.Pattern[str]:
    """The rule by which such a program decides what names an outlet."""
    parts = [re.escape(host) for host in HOSTS]
    for name in NAMES:
        words = re.findall(r"\w+", name)
        suffix = r"(?!\s+(?:\d|union\b))" if words[-1].lower() == "local" else ""
        parts.append(r"(?:[\s\d]{1,12}|[\W_]{1,4})".join(map(re.escape, words)) + suffix)
        parts.append(re.escape("".join(words)))
    return re.compile(rf"(?<!\w)(?:{'|'.join(parts)})(?!\w)", re.IGNORECASE)


def second_look(text: str) -> list[tuple[str, str]]:
    """Its hits: one for each sentence, with 700 characters on both sides."""
    found, stop = [], 0
    for match in second_pattern().finditer(text):
        if match.start() < stop:
            continue
        ends = [text.find(end, match.end(), match.end() + SENTENCE) for end in STOPS]
        ends = [end for end in ends if end >= 0]
        stop = min(ends) + 1 if ends else match.end() + SENTENCE
        around = text[max(0, match.start() - AROUND) : match.end() + AROUND]
        found.append((match[0], around.strip()))
    return found


def with_addresses(document: DocumentText) -> str:
    """The whole text with every hidden address of an outlet printed behind its words."""
    text = document.text
    for link in sorted(document.links, key=lambda link: link.start, reverse=True):
        words = text[link.start : link.end]
        if any(host in link.url for host in HOSTS) and link.url.split("//")[1] not in words:
            end = link.start + len(words.rstrip().rstrip(".?!"))
            text = f"{text[:end]} (link to {link.url}){text[end:]}"
    return text


def made_up(seed: int, spoken: bool) -> DocumentText:
    """A long text that names two outlets in every broken way, close together and far apart."""
    chance = random.Random(seed)
    gaps = [" ", " 28 ", ". ", " - ", ", ", "-", "_", " 1 2 3 ", "", " .. ", " of ", " 28. ", "/"]
    text, marks, links = "", [], []
    for number in range(chance.randrange(20, 120)):
        marks.append(Mark(len(text), number * 7 + 1))
        for _ in range(chance.randrange(0, 45)):
            text += chance.choice(
                ["item ", "vote. ", "x" * 130 + " ", "bay ", "Paper ", "4 ", "é? "]
            )
        kind = chance.randrange(6)
        if kind < 3:
            words = chance.choice(
                ["Bay Paper", "THE HILL LOCAL", "the Hill Local", "7 Corners"]
            ).split()
            text += chance.choice(gaps).join(words)
            text += chance.choice([" ", ". ", " 261 ", "'s ", "s ", ") ", " union "])
        elif kind == 3:
            text += chance.choice(["baypaper.org/2026/a ", "www.hilllocal.com ", "xbaypaper.org "])
        elif kind == 4:
            begin = len(text)
            text += chance.choice(["this story.", "here", "Bay Paper", "baypaper.org/2026/z"])
            url = chance.choice(["baypaper.org/2026/z", "hilllocal.com/b", "example.org/c"])
            links.append(TextLink(begin, len(text), f"https://{url}"))
            text += chance.choice([" ", ". "])
    text += chance.choice(["Bay Paper", "baypaper.org", "The Hill Local", "end"])
    return DocumentText(
        re.sub(r"\s", " ", text),
        tuple(marks),
        "seconds" if spoken else "page",
        tuple(links),
    )


@pytest.mark.parametrize("spoken", [False, True])
def test_a_second_look_at_the_passages_finds_what_it_finds_in_the_whole_text(spoken: bool) -> None:
    """Every place, once, with the same 700 characters around it."""
    places = several = 0
    for seed in range(300):
        document = made_up(seed, spoken)
        whole = second_look(with_addresses(document))
        found = looked_up(document, *NAMES, *HOSTS)
        assert found.next_start is None
        again = [hit for passage in found.passages for hit in second_look(passage.text)]

        assert again == whole, seed
        places += len(whole)
        several += len(found.passages) > 1
    assert places > 3_000 and several > 30


def test_a_short_letter_is_quoted_by_half_at_most() -> None:
    letter = " ".join(f"Neighbor number {word} wrote to the board." for word in range(36))
    text = DocumentText(text=letter)
    for words in (["board"], ["Neighbor", "board", "wrote to"], ["number 20"]):
        found = find(text, phrases(words), quoted=True)
        assert found.passages
        assert sum(len(one.text) for one in found.passages) <= len(letter) // 2
        few = find(text, phrases(words), quoted=True, most=2)
        assert few.passages
        assert sum(len(one.text) for one in few.passages) <= len(letter) // 2
