"""Files become words, with the place of every page, cue and link."""

from __future__ import annotations

import shutil
import time
from typing import Any

import pytest

from opencivicquery.documents import text as text_module
from opencivicquery.documents.text import POPPLER, _placed, _SameWords, extract, printed_at
from opencivicquery.documents.types import DocumentText, NoText, Raw, TextLink
from opencivicquery.sources.base import SourceQueryError

STORY = "https://baypaper.org/2026/05/dog-court"
needs_poppler = pytest.mark.skipif(
    not all(map(shutil.which, POPPLER)), reason="poppler is not installed"
)


def pdf(
    *pages: list[tuple[int, int, str]],
    links: dict[int, list[tuple[tuple[int, int, int, int], str]]] | None = None,
    made: str = "D:20260504093000-07'00'",
) -> bytes:
    """A small PDF: for each page its lines as (x, y, words), and links as (box, address)."""
    objects = [b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>"]
    kids = []
    for number, lines in enumerate(pages, 1):
        drawn = "".join(f"BT /F1 10 Tf {x} {y} Td ({words}) Tj ET\n" for x, y, words in lines)
        objects.append(f"<< /Length {len(drawn)} >>\nstream\n{drawn}endstream".encode())
        contents = len(objects)
        behind = []
        for box, url in (links or {}).get(number, []):
            place = " ".join(map(str, box))
            objects.append(
                f"<< /Type /Annot /Subtype /Link /Rect [{place}] /Border [0 0 0] "
                f"/A << /S /URI /URI ({url}) >> >>".encode()
            )
            behind.append(f"{len(objects)} 0 R")
        objects.append(
            f"<< /Type /Page /Parent PAGES /MediaBox [0 0 612 792] /Contents {contents} 0 R "
            f"/Resources << /Font << /F1 1 0 R >> >> /Annots [{' '.join(behind)}] >>".encode()
        )
        kids.append(f"{len(objects)} 0 R")
    objects.append(f"<< /Type /Pages /Count {len(kids)} /Kids [{' '.join(kids)}] >>".encode())
    tree = len(objects)
    objects.append(f"<< /Type /Catalog /Pages {tree} 0 R >>".encode())
    objects.append(f"<< /CreationDate ({made}) >>".encode())
    body = b"%PDF-1.4\n"
    places = []
    for number, one in enumerate(objects, 1):
        places.append(len(body))
        body += b"%d 0 obj\n%s\nendobj\n" % (number, one.replace(b"PAGES", b"%d 0 R" % tree))
    table = b"".join(b"%010d 00000 n \n" % place for place in places)
    return (
        body
        + b"xref\n0 %d\n0000000000 65535 f \n%s" % (len(objects) + 1, table)
        + b"trailer << /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
        % (len(objects) + 1, len(objects) - 1, len(objects), len(body))
    )


PAGES = (
    [
        (72, 700, "The dog court heard a case."),
        (72, 680, "See "),
        (96, 680, "this story"),
        (156, 680, " and one more here."),
    ],
    [],
    [(72, 700, "Third page.")],
)
LINKS = {
    # "this story", and a picture without words at the foot of the third page.
    1: [((96, 677, 156, 690), STORY)],
    3: [((400, 100, 500, 200), "https://example.org/picture")],
}


def read(body: bytes, kind: str = "application/pdf", url: str = "https://example.org/a") -> Any:
    return extract(Raw(body, kind, url))


def behind(document: DocumentText) -> list[tuple[str, str]]:
    return [(document.text[link.start : link.end], link.url) for link in document.links]


@needs_poppler
def test_a_pdf_keeps_its_pages_and_the_words_in_front_of_its_links() -> None:
    document = read(pdf(*PAGES, links=LINKS))

    assert document.text == (
        "The dog court heard a case. See this story and one more here. Third page."
    )
    assert document.marked_by == "page"
    third = document.text.index("Third")
    assert [(mark.start, mark.value) for mark in document.marks] == [(0, 1), (third, 2), (third, 3)]
    (words, story), (nothing, picture) = behind(document)
    assert (words, story) == ("this story", STORY)
    assert (nothing, picture) == ("", "https://example.org/picture")
    assert document.links[1].start == len(document.text)  # the end of its page
    assert document.made_on == "2026-05-04"
    assert DocumentText.from_json(document.to_json()) == document


@needs_poppler
def test_a_link_that_is_no_address_is_left_out() -> None:
    places = [((72, 698, 100, 710), "https://[insert link here]"), LINKS[1][0]]
    document = read(pdf(*PAGES, links={1: places}))
    assert behind(document) == [("this story", STORY)]


@needs_poppler
def test_a_link_over_two_lines_is_one_link() -> None:
    lines = [(72, 700, "Read "), (102, 700, "the whole long"), (72, 688, "story"), (102, 688, ".")]
    boxes = [((102, 697, 186, 710), STORY), ((72, 685, 102, 697), STORY)]
    document = read(pdf(lines, links={1: boxes}))

    assert document.text == "Read the whole long story."
    assert behind(document) == [("the whole long story", STORY)]


@needs_poppler
def test_a_link_stands_where_the_page_prints_its_address() -> None:
    """The line under the text has words that the two readings of a page write differently, or
    the address of the link goes on in the next line."""
    lines = [
        (72, 700, "The jail is cold."),
        (72, 400, "37 A memo about recent coverage;"),
        (72, 388, "https://baypaper.org/2026/05/"),
        (72, 376, "dog-court"),
        (72, 100, "Another sentence."),
    ]
    picture = ((400, 380, 500, 390), STORY)
    document = read(pdf(lines, links={1: [picture]}))
    assert behind(document) == [("baypaper.org/2026/05/ dog-court", STORY)]


def test_a_link_ends_behind_its_last_word_and_not_at_a_longer_address() -> None:
    page = "At https://baypaper.org/2026/05/dogs the now-closed RV park. Instead of it"
    words = "At https://baypaper.org/2026/05/dogs the now-closed RV park . Instead of it"
    home = "https://baypaper.org/"
    park = words.index("RV park")
    placed = _placed(words, [TextLink(park, park + 7, STORY)], page, [STORY, home])

    ((start, end),) = placed[STORY]
    assert page[start:end] == "RV park"
    # The address of the home page is printed only as a part of another one.
    assert placed[home] == [(len(page), len(page))]


def test_an_address_is_known_in_every_way_that_a_page_prints_it() -> None:
    url = "https://www.baypaper.org/2026/05/dog%20court/?utm_source=mail"
    for printed in (
        url,
        "baypaper.org/2026/05/dog%20court",
        "BayPaper.org/2026/05/dog court/",
        "https://baypaper.org/2026/05/ dog%20court",
        "baypaper.org/2026/05/ 12 dog%20court",
    ):
        assert len(printed_at(f"See {printed}. Then", url)) == 1, printed
    gate = f"https://gate.example.com/v2/___{STORY}___.YXA"
    assert printed_at(f"See {STORY}", gate)
    assert not printed_at("See baypaper.org/2026/05 and baypaper.org", url)


def test_one_letter_for_two_does_not_move_a_link() -> None:
    same = _SameWords("It is about a \ufb01lthy jail", "It is about a filthy jail")
    assert same.of(TextLink(14, 19, STORY)) == (14, 20)


def test_no_page_and_no_address_takes_forever() -> None:
    began = time.perf_counter()
    for body in (b"<title>" * 30_000, b"<title" * 30_000, b"<b>" * 30_000 + b"</i>" * 30_000):
        assert read(b"<html>words here " + body, "text/html").title == ""
    assert not printed_at("1 " * 50_000, "https://a.example/" + "1" * 150 + "x")
    _SameWords(". " * 4_000, ". " * 4_000)
    assert time.perf_counter() - began < 10


def test_a_page_beyond_any_article_is_refused() -> None:
    with pytest.raises(SourceQueryError, match="larger"):
        read(b"<p>" + b"word " * 1_100_000, "text/html")


def test_without_poppler_a_pdf_is_still_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(text_module, "POPPLER", ("no-such-tool",))
    document = read(pdf(*PAGES, links=LINKS))

    assert "See this story and one more here." in document.text
    assert [mark.value for mark in document.marks] == [1, 2, 3]
    assert [link.url for link in document.links] == [STORY, "https://example.org/picture"]
    assert document.links[0].start == document.text.index(" Third")
    assert document.made_on == "2026-05-04"


@pytest.mark.parametrize("tools", [POPPLER, ("no-such-tool",)])
def test_a_scan_has_no_text_and_a_broken_file_is_something_else(
    tools: tuple[str, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(text_module, "POPPLER", tools)
    with pytest.raises(NoText):
        read(pdf([], []))
    with pytest.raises(SourceQueryError) as caught:
        read(b"%PDF-1.7\nnothing that follows is a PDF")
    assert caught.value.code == "SOURCE_ERROR"


PAGE = f"""<!doctype html><html><head><title>Dogs &amp; courts</title>
<meta content="2026-05-04T09:30:00-07:00" property="article:published_time">
<script>var a = "<p>no words</p>";</script><style>p {{}}</style></head><body>
<p hidden>Not shown <a href="/hidden">either</a></p>
<p>As <a href="{STORY}">Bay&nbsp;Paper
   reported.</a> More <a href="/two">at home</a>,<a href="mailto:a@example.org">write</a></p>
<div style="display: none">Nor this</div><p>End<br>here <a href="//example.net/x">one <a
href="https://example.net/y">two</a></p></body></html>"""


def test_a_web_page_keeps_what_a_reader_sees() -> None:
    document = read(PAGE.encode(), "text/html; charset=utf-8", "https://example.org/dogs/1")

    assert document.text == (
        "Dogs & courts As Bay Paper reported. More at home,write End here one two"
    )
    assert document.title == "Dogs & courts"
    assert document.published_on == "2026-05-04"
    assert document.marked_by == ""
    assert behind(document) == [
        ("Bay Paper reported.", STORY),
        ("at home", "https://example.org/two"),
        ("one ", "https://example.net/x"),
        ("two", "https://example.net/y"),
    ]


def test_the_day_can_stand_in_the_data_of_a_page() -> None:
    page = '<script type="application/ld+json">{"datePublished": "2026-02-03T10:00"}</script><p>Hi'
    assert read(page.encode(), "text/html").published_on == "2026-02-03"
    assert read(b"<p>Hi</p>", "text/html").published_on == ""


@pytest.mark.parametrize(
    ("body", "kind"),
    [
        ("<p>café</p>".encode("cp1252"), "text/html; charset=ISO-8859-1"),
        (b'<meta charset="windows-1252"><p>caf\xe9</p>', "text/html"),
        ("<p>café</p>".encode(), "text/html; charset=hex"),
        ("<p>café</p>".encode(), "text/html; charset=nonsense"),
        ("café".encode(), "text/plain"),
        ("<p>café</p>".encode(), ""),
    ],
)
def test_the_charset_is_the_one_that_a_browser_takes(body: bytes, kind: str) -> None:
    assert read(body, kind).text == "café"


CAPTIONS = """WEBVTT

NOTE a remark

00:00:02.968 --> 00:00:04.360
. >> GOOD MORNING &amp; WELCOME

1
01:10.360 --> 01:12.000 align:start
<v Clerk>BAY
PAPER

00:01:14.000 --> 00:01:15.000


01:00:00.000 --> 01:00:01.000
THE END
"""


@pytest.mark.parametrize("body", [CAPTIONS, CAPTIONS.replace("\n", "\r\n"), "\ufeff" + CAPTIONS])
def test_captions_keep_the_second_of_each_cue(body: str) -> None:
    document = read(body.encode(), "text/vtt")

    assert document.text == ". >> GOOD MORNING & WELCOME BAY PAPER THE END"
    assert document.marked_by == "seconds"
    end = document.text.index("THE END")
    assert [(mark.start, mark.value) for mark in document.marks] == [
        (0, 2),
        (document.text.index("BAY"), 70),
        (end, 74),
        (end, 3600),
    ]


@pytest.mark.parametrize(
    ("body", "kind"),
    [
        (b"", "text/vtt"),
        (b"WEBVTT\n\n", "text/vtt"),
        (b" \n ", "text/plain"),
        (b"PK\x03\x04 a word file", "application/octet-stream"),
        (b"\x89PNG", "image/png"),
    ],
)
def test_a_file_without_words(body: bytes, kind: str) -> None:
    with pytest.raises(NoText) as caught:
        read(body, kind)
    assert caught.value.code == "NO_TEXT"


@pytest.mark.parametrize(
    ("body", "kind", "url"),
    [
        (b"<html><p>Something went wrong</p>", "text/vtt", "https://example.org/a"),
        (b"<html><p>Something went wrong</p>", "application/pdf", "https://example.org/a"),
        (b"<html><p>Something went wrong</p>", "text/html", "https://example.org/a.pdf"),
        (b"", "application/pdf", "https://example.org/a"),
        (b"<title>Just a moment...</title><p>Verify", "text/html", "https://example.org/a"),
        (b"<html><script>load()</script></html>", "text/html", "https://example.org/a"),
    ],
)
def test_a_wrong_answer_of_a_site_never_passes_for_a_document_without_words(
    body: bytes, kind: str, url: str
) -> None:
    with pytest.raises(SourceQueryError) as caught:
        read(body, kind, url)
    assert caught.value.code in {"SOURCE_ERROR", "SOURCE_UNAVAILABLE"}
