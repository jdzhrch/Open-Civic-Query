from __future__ import annotations

import asyncio
import io
import json
import time
import zipfile
from typing import Any
from xml.sax.saxutils import escape

import httpx
import pytest
import respx

from opencivicquery.sources import data_dictionary
from opencivicquery.sources import socrata as socrata_module
from opencivicquery.sources.data_dictionary import (
    Reading,
    Unreadable,
    looks_like_dictionary,
    readable_kind,
)
from opencivicquery.sources.socrata import ATTACHMENT_STORAGE_HOST, SocrataNetwork

pytestmark = pytest.mark.respx(assert_all_called=False)

CATALOG = SocrataNetwork.catalog_url
VIEWS = "https://data.sf.gov/api/views/abcd-1234"
ASSET = "75cc4046-dd97-4857-a74a-7505d574c78f"
FILE_URL = f"https://data.sf.gov/api/views/abcd-1234/files/{ASSET}"
STORED = f"https://{ATTACHMENT_STORAGE_HOST}/blob/{ASSET}?X-Amz-Signature=abc"

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"


def xlsx(
    sheets: list[tuple[str, list[list[str]]]], *, hidden: frozenset[str] = frozenset()
) -> bytes:
    """A small workbook in the shape Excel writes: cells refer to shared strings."""
    strings: list[str] = []

    def shared(value: str) -> int:
        if value not in strings:
            strings.append(value)
        return strings.index(value)

    files: dict[str, str] = {}
    entries = []
    relations = []
    for number, (name, rows) in enumerate(sheets, start=1):
        state = ' state="hidden"' if name in hidden else ""
        entries.append(
            f'<sheet name="{escape(name)}" sheetId="{number + 6}"{state} r:id="rId{number}"/>'
        )
        relations.append(
            f'<Relationship Id="rId{number}" Type="{REL}/worksheet" '
            f'Target="worksheets/sheet{number}.xml"/>'
        )
        body = "".join(
            f'<row r="{index}">'
            + "".join(f'<c t="s"><v>{shared(cell)}</v></c>' for cell in row)
            + "</row>"
            for index, row in enumerate(rows, start=1)
        )
        files[f"xl/worksheets/sheet{number}.xml"] = (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<worksheet xmlns="{MAIN}"><sheetData>{body}</sheetData></worksheet>'
        )
    relations.append(
        f'<Relationship Id="rIdS" Type="{REL}/sharedStrings" Target="sharedStrings.xml"/>'
    )
    files["xl/workbook.xml"] = (
        f'<workbook xmlns="{MAIN}" xmlns:r="{REL}"><sheets>{"".join(entries)}</sheets></workbook>'
    )
    files["xl/_rels/workbook.xml.rels"] = (
        f'<Relationships xmlns="{PACKAGE}">{"".join(relations)}</Relationships>'
    )
    files["xl/sharedStrings.xml"] = (
        f'<sst xmlns="{MAIN}">'
        + "".join(f"<si><t>{escape(value)}</t></si>" for value in strings)
        + "</sst>"
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return out.getvalue()


def pdf(pages: list[list[str]]) -> bytes:
    """A small PDF with the given lines of text on each page."""
    objects: list[bytes] = []
    kids = " ".join(f"{4 + 2 * index} 0 R" for index in range(len(pages)))
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for index, lines in enumerate(pages):
        objects.append(
            (
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * index} 0 R >>"
            ).encode()
        )
        shown = " T* ".join(
            "(" + line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ") Tj"
            for line in lines
        )
        stream = f"BT /F1 10 Tf 12 TL 40 760 Td {shown} ET".encode()
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n"
    ).encode()
    return bytes(out)


def read_dictionary(data: bytes, kind: str) -> Reading:
    return data_dictionary.read_dictionary(data, kind, time.monotonic() + 60)


COLUMN_SHEET = (
    "Column Info",
    [
        ["Column Name", "Column Description"],
        ["Ticket Number", "A unique identifier for the summons"],
        ["Violation Location (Borough)", "The borough in which the alleged violation occurred"],
    ],
)


# Choosing a file -------------------------------------------------------------------------

DICTIONARY_NAMES = [
    "OATH_Hearings_Division_Case_Status_Data_Dictionary.xlsx",
    "FIR-0002_DataDictionary_fire-calls-for-service.xlsx",
    "pluto_datadictionary.pdf",
    "HVFHV Trip Data Data Dictionary.xlsx",
    "DD_DOB_Permit_Issuance_2019-07-29.xlsx",
    "DD_DOB_Violations_2019-03-19.xlsx",
    "DD_DOB_ECB_Violations_2019-07-10.xlsx",
    "DDTLCDrugTestLocations.xlsx",
    "MD_TLC_FHVBaseAggregateReport.xlsx",
    "MDTLCCurrentBases.xlsx",
    "EMS_incident_dispatch_data_description.xlsx",
    "Fire_incident_dispatch_data_description.xlsx",
    "nynta_metadata.pdf",
    "metadata_trafficspeeds.pdf",
    "property_database_2015_metadata.xlsx",
]
OTHER_NAMES = [
    "pluto_readme.pdf",
    "Open Data Changes January 2020.pdf",
    "New_York_City_Population_by_Borough__1950_-_2040.xlsx",
    "ParkingViolationCodes_Nov_2018.xlsx",
    "BIC_Trade_Waste_Hauler_Licensees2019.xlsx",
    "MassTRAC User Guide.pdf",
    "20180416_Dataset_Change_Notice_-_Police_Incidents.pdf",
    "Outbound_File_Specification.pdf",
    "FY2018_propdb.xlsx",
    "ReportCardDataNotes.xlsx",
]


@pytest.mark.parametrize(
    ("name", "dictionary"),
    [(name, True) for name in DICTIONARY_NAMES] + [(name, False) for name in OTHER_NAMES],
)
def test_a_dictionary_is_known_by_its_name(name: str, dictionary: bool) -> None:
    assert looks_like_dictionary(name) is dictionary


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("pluto_datadictionary.pdf", "pdf"),
        ("DD_DOB_Violations_2019-03-19.XLSX", "xlsx"),
        ("About_NYC_Restaurant_Inspection_Data.docx", None),
        ("Data Dictionary.zip", None),
    ],
)
def test_only_xlsx_and_pdf_files_are_read(name: str, kind: str | None) -> None:
    assert readable_kind(name) == kind


# Reading ---------------------------------------------------------------------------------


def test_a_workbook_is_returned_whole_without_hidden_sheets() -> None:
    data = xlsx(
        [
            ("Dataset Info", [["Dataset Name", "OATH Hearings"]]),
            COLUMN_SHEET,
            ("Options", [["Daily"]]),
        ],
        hidden=frozenset({"Options"}),
    )

    reading = read_dictionary(data, "xlsx")

    assert reading.note == "The whole text of the file."
    assert reading.text == (
        "Sheet: Dataset Info\nDataset Name | OATH Hearings\nSheet: Column Info\n"
        "Column Name | Column Description\n"
        "Ticket Number | A unique identifier for the summons\n"
        "Violation Location (Borough) | The borough in which the alleged violation occurred"
    )


def test_a_dictionary_up_to_the_limit_is_whole_and_a_longer_one_is_only_described(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lines = [f"Line {index:03d}" for index in range(10)]
    exact = len("\n".join(lines))
    monkeypatch.setattr(data_dictionary, "MAX_TEXT_CHARS", exact)

    whole = read_dictionary(pdf([lines]), "pdf")
    longer = read_dictionary(pdf([lines[:5], [*lines[5:], "x"]]), "pdf")

    assert whole.text == "\n".join(lines)
    assert longer.text is None
    assert longer.note == (
        f"The file holds more than {exact:,} characters of text over 2 pages, too long to "
        "return here. Open the link to read it."
    )


def test_reading_stops_once_the_text_passes_the_limit() -> None:
    long_value = "v" * 1_000_000
    data = xlsx([("Sheet", [[long_value] * 8 for _ in range(10)])])
    assert len(data) < 20_000

    started = time.perf_counter()
    reading = read_dictionary(data, "xlsx")

    assert time.perf_counter() - started < 3
    assert reading.text is None
    assert reading.note.startswith("The file holds more than 16,000 characters of text, too long")


def test_a_string_after_many_blanks_still_counts_toward_the_limit() -> None:
    data = xlsx([("Sheet", [[" " * 20_000 + "x" * 20_000]])])

    reading = read_dictionary(data, "xlsx")

    assert reading.text is None


def test_a_file_cut_short_is_never_returned_as_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(data_dictionary, "MAX_PAGE_CONTENT_BYTES", 200)
    short = ["Ticket Number is the summons number"]
    long = [f"Line {index} of a long page" for index in range(20)]

    with pytest.raises(Unreadable, match="a page holds more than this server reads"):
        read_dictionary(pdf([short, long]), "pdf")
    with pytest.raises(Unreadable, match="took too long"):
        data_dictionary.read_dictionary(xlsx([COLUMN_SHEET]), "xlsx", time.monotonic() - 1)


def test_a_document_type_declaration_stops_the_parse() -> None:
    bomb = (
        '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
        '<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]>'
        f'<sst xmlns="{MAIN}"><si><t>&lol2;</t></si></sst>'
    )
    out = io.BytesIO(xlsx([COLUMN_SHEET]))
    # A second entry of the same name is the one zipfile reads.
    with zipfile.ZipFile(out, "a") as archive, pytest.warns(UserWarning):
        archive.writestr("xl/sharedStrings.xml", bomb)

    with pytest.raises(Unreadable, match="declares a document type"):
        read_dictionary(out.getvalue(), "xlsx")


def test_a_part_that_expands_past_the_limit_is_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(data_dictionary, "MAX_PART_BYTES", 10_000)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        padded = f'<workbook xmlns="{MAIN}">' + " " * 50_000 + "</workbook>"
        archive.writestr("xl/workbook.xml", padded)

    assert len(out.getvalue()) < 10_000
    with pytest.raises(Unreadable, match="expands to more than this server reads"):
        read_dictionary(out.getvalue(), "xlsx")


@pytest.mark.parametrize(
    ("data", "kind", "reason"),
    [
        (b"PK\x03\x04 not really a zip", "xlsx", "not a readable xlsx file"),
        (b"%PDF-1.4 damaged", "pdf", "could not be read as text"),
        (pdf([[]]), "pdf", "holds no text"),
        (b"anything", "docx", "reads only xlsx and pdf"),
    ],
)
def test_a_damaged_or_empty_file_gives_a_plain_reason(data: bytes, kind: str, reason: str) -> None:
    with pytest.raises(Unreadable, match=reason):
        read_dictionary(data, kind)


def test_a_parse_waits_for_no_free_place() -> None:
    for _ in range(data_dictionary.MAX_CONCURRENT_PARSES):
        data_dictionary._PARSES.acquire()
    try:
        with pytest.raises(Unreadable, match="busy"):
            read_dictionary(xlsx([COLUMN_SHEET]), "xlsx")
    finally:
        for _ in range(data_dictionary.MAX_CONCURRENT_PARSES):
            data_dictionary._PARSES.release()


# Describe --------------------------------------------------------------------------------


def views(*, described: bool = False, attachments: Any = None) -> dict[str, Any]:
    columns = [
        {
            "name": "Ticket Number",
            "fieldName": "ticket_number",
            "dataTypeName": "text",
            **({"description": "From the metadata"} if described else {}),
        },
        # Socrata adds region columns without a description; they never call for a dictionary.
        {"name": "Region", "fieldName": ":@computed_region_abcd_1234", "dataTypeName": "number"},
    ]
    return {
        "id": "abcd-1234",
        "name": "Test Dataset",
        "domainCName": "data.sf.gov",
        "columns": columns,
        "metadata": {
            "attachments": (
                [
                    {
                        "filename": "Test_Data_Dictionary.xlsx",
                        "assetId": ASSET,
                        "name": "Test_Data_Dictionary.xlsx",
                    }
                ]
                if attachments is None
                else attachments
            )
        },
    }


def portal(respx_mock: respx.MockRouter, metadata: dict[str, Any]) -> None:
    respx_mock.get(CATALOG, params={"limit": "1"}).mock(
        return_value=httpx.Response(
            200,
            json={"results": [{"resource": {"id": "x"}, "metadata": {"domain": "data.sf.gov"}}]},
        )
    )
    # Escaped as a portal sends it, so a lone surrogate arrives as \\ud800.
    body = json.dumps(metadata).encode()
    respx_mock.get(VIEWS).mock(return_value=httpx.Response(200, content=body))


def network() -> SocrataNetwork:
    return SocrataNetwork(app_token="app-token", portals=None, max_attempts=1)


async def describe() -> Any:
    source = network()
    try:
        return await source.describe("data.sf.gov", "abcd-1234")
    finally:
        await source.close()


@pytest.mark.asyncio
async def test_describe_reads_the_dictionary_through_one_redirect_without_the_token(
    respx_mock: respx.MockRouter,
) -> None:
    portal(respx_mock, views())
    first = respx_mock.get(FILE_URL).mock(
        return_value=httpx.Response(303, headers={"Location": STORED})
    )
    stored = respx_mock.get(STORED).mock(
        return_value=httpx.Response(200, content=xlsx([COLUMN_SHEET]))
    )

    description = await describe()

    link = f"{FILE_URL}?filename=Test_Data_Dictionary.xlsx"
    assert [(item.name, item.url) for item in description.attachments] == [
        ("Test_Data_Dictionary.xlsx", link)
    ]
    dictionary = description.data_dictionary
    assert dictionary is not None
    assert (dictionary.file_name, dictionary.url, dictionary.note) == (
        "Test_Data_Dictionary.xlsx",
        link,
        "The whole text of the file.",
    )
    assert "Ticket Number | A unique identifier for the summons" in (dictionary.text or "")
    # The publisher's words stay apart from the field's own description.
    assert description.fields[0].description is None
    assert first.call_count == stored.call_count == 1
    for route in (first, stored):
        assert "x-app-token" not in route.calls.last.request.headers
        assert route.calls.last.request.headers["user-agent"].startswith("OpenCivicQuery/")
    assert str(stored.calls.last.request.url) == STORED


@pytest.mark.asyncio
async def test_describe_lists_attachments_and_reads_nothing_when_every_column_is_described(
    respx_mock: respx.MockRouter,
) -> None:
    portal(
        respx_mock,
        views(
            described=True,
            attachments=[
                {"filename": "Old Data Dictionary.pdf", "blobId": "B0E1C9C3"},
                {"filename": "../bad id.pdf", "assetId": "../etc"},
                {"name": "Notes on the data.docx", "assetId": "a-1"},
                {"filename": "Broken\ud800 name.xlsx", "assetId": "a-2"},
                "not an attachment",
            ],
        ),
    )
    files = respx_mock.route(path__regex=r"/files/")
    storage = respx_mock.route(host=ATTACHMENT_STORAGE_HOST)

    description = await describe()

    assert [(item.name, item.url) for item in description.attachments] == [
        (
            "Old Data Dictionary.pdf",
            "https://data.sf.gov/api/views/abcd-1234/files/B0E1C9C3"
            "?filename=Old%20Data%20Dictionary.pdf",
        ),
        (
            "Notes on the data.docx",
            "https://data.sf.gov/api/views/abcd-1234/files/a-1?filename=Notes%20on%20the%20data.docx",
        ),
        (
            "Broken? name.xlsx",
            "https://data.sf.gov/api/views/abcd-1234/files/a-2?filename=Broken%3F%20name.xlsx",
        ),
    ]
    assert description.data_dictionary is None
    assert not files.called and not storage.called


@pytest.mark.asyncio
async def test_a_name_that_says_dictionary_is_read_first(respx_mock: respx.MockRouter) -> None:
    portal(
        respx_mock,
        views(
            attachments=[
                {"filename": "nynta_metadata.pdf", "assetId": "a-1"},
                {"filename": "Test_Data_Dictionary.xlsx", "assetId": ASSET},
            ]
        ),
    )
    metadata = respx_mock.route(path__regex=r"/files/a-1")
    respx_mock.get(FILE_URL).mock(return_value=httpx.Response(303, headers={"Location": STORED}))
    respx_mock.get(STORED).mock(return_value=httpx.Response(200, content=xlsx([COLUMN_SHEET])))

    description = await describe()

    assert description.data_dictionary is not None
    assert description.data_dictionary.file_name == "Test_Data_Dictionary.xlsx"
    assert not metadata.called


@pytest.mark.asyncio
async def test_a_dictionary_in_another_format_is_listed_and_not_read(
    respx_mock: respx.MockRouter,
) -> None:
    portal(respx_mock, views(attachments=[{"filename": "Data_Dictionary.docx", "assetId": ASSET}]))
    files = respx_mock.route(path__regex=r"/files/")

    description = await describe()

    assert [item.name for item in description.attachments] == ["Data_Dictionary.docx"]
    assert description.data_dictionary is None
    assert not files.called


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "location",
    [
        "https://elsewhere.example.com/blob",
        f"http://{ATTACHMENT_STORAGE_HOST}/blob",
        f"https://{ATTACHMENT_STORAGE_HOST}:8443/blob",
        f"https://user@{ATTACHMENT_STORAGE_HOST}/blob",
        f"https://{ATTACHMENT_STORAGE_HOST}.elsewhere.example.com/blob",
        f"https://{ATTACHMENT_STORAGE_HOST}@elsewhere.example.com/blob",
        "/relative/blob",
        "",
    ],
)
async def test_a_redirect_anywhere_but_the_storage_host_over_https_is_never_followed(
    respx_mock: respx.MockRouter, location: str
) -> None:
    portal(respx_mock, views())
    respx_mock.get(FILE_URL).mock(return_value=httpx.Response(302, headers={"Location": location}))
    elsewhere = respx_mock.route(host__regex=r"elsewhere|^sa-core")

    description = await describe()

    dictionary = description.data_dictionary
    assert dictionary is not None and dictionary.text is None
    assert dictionary.note == (
        "The data dictionary was not read: the portal sent it from an address this server "
        "does not read. Open the link to read it."
    )
    assert not elsewhere.called


@pytest.mark.asyncio
async def test_a_second_redirect_is_never_followed(respx_mock: respx.MockRouter) -> None:
    portal(respx_mock, views())
    respx_mock.get(FILE_URL).mock(return_value=httpx.Response(303, headers={"Location": STORED}))
    respx_mock.get(STORED).mock(
        return_value=httpx.Response(
            302, headers={"Location": f"https://{ATTACHMENT_STORAGE_HOST}/again"}
        )
    )
    again = respx_mock.get(f"https://{ATTACHMENT_STORAGE_HOST}/again")

    description = await describe()

    assert description.data_dictionary is not None
    assert "the file store answered HTTP 302" in description.data_dictionary.note
    assert not again.called


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("first", "stored", "reason"),
    [
        (httpx.Response(404), None, "the portal answered HTTP 404"),
        (httpx.ConnectError("refused"), None, "it could not be fetched or read"),
        (
            httpx.Response(303, headers={"Location": STORED}),
            httpx.Response(200, content=b"PK\x03\x04 damaged"),
            "it is not a readable xlsx file",
        ),
        (
            httpx.Response(303, headers={"Location": STORED}),
            httpx.Response(200, headers={"Content-Length": str(5 * 1024 * 1024)}, content=b""),
            "it is larger than 4 MB",
        ),
        (
            httpx.Response(303, headers={"Location": STORED}),
            httpx.Response(200, content=b"\0" * (4 * 1024 * 1024 + 1)),
            "it is larger than 4 MB",
        ),
    ],
)
async def test_a_missing_or_unreadable_dictionary_never_fails_describe(
    respx_mock: respx.MockRouter, first: Any, stored: Any, reason: str
) -> None:
    portal(respx_mock, views())
    respx_mock.get(FILE_URL).mock(side_effect=[first])
    if stored is not None:
        respx_mock.get(STORED).mock(return_value=stored)

    description = await describe()

    dictionary = description.data_dictionary
    assert dictionary is not None
    assert dictionary.text is None
    assert dictionary.note.startswith(f"The data dictionary was not read: {reason}")
    assert dictionary.note.endswith("Open the link to read it.")
    assert dictionary.url == f"{FILE_URL}?filename=Test_Data_Dictionary.xlsx"


@pytest.mark.asyncio
async def test_a_slow_dictionary_delays_describe_only_to_its_deadline(
    respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(socrata_module, "DICTIONARY_DEADLINE_SECONDS", 0.2)
    portal(respx_mock, views())

    async def hang(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(30)
        return httpx.Response(200)

    respx_mock.get(FILE_URL).mock(side_effect=hang)

    started = time.perf_counter()
    description = await describe()

    assert time.perf_counter() - started < 5
    assert description.data_dictionary is not None
    assert description.data_dictionary.note == (
        "The data dictionary was not read: it took longer than 0.2 seconds. "
        "Open the link to read it."
    )


@pytest.mark.asyncio
async def test_a_slow_parse_runs_off_the_event_loop_and_is_abandoned_at_the_deadline(
    respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(socrata_module, "DICTIONARY_DEADLINE_SECONDS", 0.3)
    portal(respx_mock, views())
    respx_mock.get(FILE_URL).mock(return_value=httpx.Response(303, headers={"Location": STORED}))
    respx_mock.get(STORED).mock(return_value=httpx.Response(200, content=xlsx([COLUMN_SHEET])))

    def slow(*args: Any) -> Any:
        time.sleep(1.0)
        raise AssertionError("abandoned")

    monkeypatch.setattr(socrata_module, "read_dictionary", slow)
    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.02)
            ticks += 1

    running = asyncio.create_task(ticker())
    description = await describe()
    running.cancel()

    assert ticks >= 5
    assert description.data_dictionary is not None
    assert "it took longer than 0.3 seconds" in description.data_dictionary.note
