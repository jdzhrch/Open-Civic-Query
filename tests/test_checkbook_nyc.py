from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from opencivicquery.models import Completeness
from opencivicquery.sources.base import SourceQueryError
from opencivicquery.sources.checkbook_nyc import (
    CHECKBOOK_HOST,
    FISCAL_YEAR_WARNING,
    LATEST_VERSION_WARNING,
    MAX_RESPONSE_BYTES,
    NO_MATCH_WARNING,
    PENDING_WARNING,
    SUB_VENDOR_WARNING,
    VENDOR_CODE_WARNING,
    VENDOR_NAME_SCAN_ROWS,
    VENDOR_NAME_WARNING,
    CheckbookNyc,
)
from opencivicquery.sources.http import LookupPacing

# Values trimmed from live answers on 2026-12-11.
PRIME = {
    "prime_contract_id": "CT185020221402086",
    "document_code": "CT1",
    "parent_contract_id": "-",
    "vendor_record_type": "Prime Vendor",
    "prime_vendor": "IPC RESILIENCY PARTNERS",
    "sub_vendor": "-",
    "prime_contracting_agency": "Department of Design and Construction",
    "prime_contract_purpose": "East Side Coastal Resiliency - Area 1, Manhattan",
    "prime_contract_original_amount": "1272221100.00",
    "prime_contract_current_amount": "1410699113.08",
    "prime_vendor_spent_to_date": "1073771395.86",
    "prime_contract_version": "130",
    "prime_contract_start_date": "2021-08-16",
    "prime_contract_end_date": "2027-11-25",
    "prime_contract_registration_date": "2021-08-16",
    "prime_contract_award_method": "COMPETITIVE BID",
    "prime_contract_type": "CONSTRUCTION",
    "prime_contract_industry": "Construction Services",
    "prime_contract_pin": "85022B8018KXLC068",
    "prime_contract_apt_pin": "8502021RC0001C",
    "prime_oca_number": "",
    "sub_contract_reference_id": "-",
    "sub_contract_original_amount": "0.00",
    "sub_contract_current_amount": "0.00",
    "sub_vendor_paid_to_date": "0.00",
    "sub_contract_status": "-",
}
SUB = PRIME | {
    "vendor_record_type": "Sub Vendor",
    "sub_vendor": "IC FIRESTOP LLC",
    "prime_contract_original_amount": "0.00",
    "prime_contract_current_amount": "0.00",
    "prime_contract_version": "1",
}
PENDING = {
    "contract_id": "CTR85020221402086",
    "document_code": "CT1",
    "parent_contract_id": "",
    "prime_vendor": "IPC RESILIENCY PARTNERS",
    "agency": "Department of Design and Construction",
    "purpose": "EAST SIDE COASTAL RESILIENCY - AREA 1, MANHATTAN",
    "original_amount": "1272221100.00",
    "current_amount": "1410699113.08",
    "version": "183",
    "original_modified": "Modified",
    "start_date": "2021-08-13",
    "end_date": "2026-08-13",
    "received_date": "2026-12-03",
    "award_method": "COMPETITIVE BID",
    "contract_type": "CONSTRUCTION",
    "industry": "Construction Services",
    "pin": "85022B8018KXLC068",
    "apt_pin": "8502021RC0001C",
    "oca_number": "",
}


def answer(rows: list[dict[str, str]], count: int | None = None) -> httpx.Response:
    def element(name: str, value: str) -> str:
        escaped = value.replace("&", "&amp;").replace("<", "&lt;")
        return f"<{name}>{escaped}</{name}>" if value else f"<{name}/>"

    transactions = "".join(
        "<transaction>" + "".join(element(k, v) for k, v in row.items()) + "</transaction>"
        for row in rows
    )
    body = (
        '<?xml version="1.0"?>\n<response><status><result>success</result></status>'
        "<request_criteria/><result_records>"
        f"<record_count>{len(rows) if count is None else count}</record_count>"
        f"<contract_transactions>{transactions}</contract_transactions>"
        "</result_records></response>"
    )
    return httpx.Response(200, content=body.encode(), headers={"content-type": "application/xml"})


def failure(description: str) -> httpx.Response:
    body = (
        '<?xml version="1.0"?>\n<response><status><result>failure</result><messages><message>'
        f"<code>1001</code><description>{description}</description></message></messages>"
        "</status><request_criteria/></response>"
    )
    return httpx.Response(200, content=body.encode())


class Clock:
    now = 0.0

    def read(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


def source_answering(response: httpx.Response | Exception) -> tuple[CheckbookNyc, list]:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if isinstance(response, Exception):
            raise response
        return response

    clock = Clock()
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    pacing = LookupPacing("Test Checkbook", clock=clock.read, sleep=clock.sleep)
    return CheckbookNyc(client=client, pacing=pacing), requests


@pytest.mark.asyncio
async def test_the_request_is_one_escaped_xml_post_to_the_fixed_path() -> None:
    source, requests = source_answering(answer([PRIME, SUB]))

    prepared = source.search_contracts(contract_id="ct185020221402086", limit=10)
    assert requests == []
    found = await prepared.run()

    [request] = requests
    assert prepared.host == CHECKBOOK_HOST
    assert request.method == "POST"
    assert str(request.url) == "https://www.checkbooknyc.com/api"
    assert request.headers["content-type"] == "application/xml"
    assert request.headers["user-agent"].startswith("OpenCivicQuery/")
    body = request.content.decode()
    assert body.startswith("<request><type_of_data>Contracts</type_of_data>")
    assert "<records_from>1</records_from><max_records>10</max_records>" in body
    assert "<name>contract_id</name><type>value</type><value>CT185020221402086</value>" in body
    assert "<name>status</name><type>value</type><value>registered</value>" in body
    assert "<column>year</column>" not in body
    assert found.result.query == body
    assert found.result.query_url is None
    assert found.result.completeness == Completeness.COMPLETE
    assert found.result.next_query_args is None
    assert [row["vendor_record_type"] for row in found.result.rows] == [
        "Prime Vendor",
        "Sub Vendor",
    ]
    assert found.result.rows[0]["prime_oca_number"] is None
    assert SUB_VENDOR_WARNING in found.warnings
    assert LATEST_VERSION_WARNING in found.warnings


@pytest.mark.asyncio
async def test_contract_id_keeps_only_exact_matches_of_the_prefix_search() -> None:
    other = PRIME | {"prime_contract_id": "CT1850202214020861"}
    source, _ = source_answering(answer([PRIME, other]))

    found = await source.search_contracts(contract_id="CT185020221402086").run()

    assert [row["prime_contract_id"] for row in found.result.rows] == ["CT185020221402086"]
    assert any("left out 1 rows whose ID only starts with it" in w for w in found.warnings)


@pytest.mark.asyncio
async def test_more_rows_mark_the_result_partial_with_the_next_offset() -> None:
    source, requests = source_answering(answer([PRIME, SUB], count=141))

    found = await source.search_contracts(contract_id="CT185020221402086", limit=2).run()

    assert found.result.completeness == Completeness.TRUNCATED
    assert found.result.next_query_args == {"offset": 2}
    assert found.warnings[0].startswith("Partial result: Checkbook counts 141 rows")
    assert "offset 2" in found.warnings[0]

    source, requests = source_answering(answer([SUB], count=141))
    found = await source.search_contracts(
        contract_id="CT185020221402086", limit=2, offset=2
    ).run()
    assert "<records_from>3</records_from>" in requests[0].content.decode()
    assert found.result.next_query_args == {"offset": 3}
    assert any(w.startswith("This page skips the first 2 rows") for w in found.warnings)


@pytest.mark.asyncio
async def test_vendor_name_keeps_whole_words_and_lists_the_names_it_kept() -> None:
    brandeis = PRIME | {"prime_contract_id": "CT1", "prime_vendor": "BRANDEIS UNIVERSITY"}
    liro = PRIME | {"prime_contract_id": "CT2", "prime_vendor": "LIRO ENGINEERS INC"}
    liro_sub = SUB | {"prime_contract_id": "CT3", "sub_vendor": "LiRO Program & Construction"}
    under_liro = SUB | {"prime_contract_id": "CT2", "prime_vendor": "LIRO ENGINEERS INC"}
    rows = [row | {"year": "2026"} for row in (brandeis, liro, liro_sub, SUB, under_liro)]
    source, requests = source_answering(answer(rows, count=1491))

    found = await source.search_contracts(
        agency_code="850", fiscal_year=2026, vendor_name="  liro ", limit=5
    ).run()

    body = requests[0].content.decode()
    assert "liro" not in body.lower()
    assert "<column>year</column>" in body
    assert [row["prime_contract_id"] for row in found.result.rows] == ["CT2", "CT3"]
    assert VENDOR_NAME_WARNING in found.warnings
    assert any("Left out 3 of the 5 rows checked" in w for w in found.warnings)
    assert "<max_records>2000</max_records>" in body
    [names] = [w for w in found.warnings if "distinct vendor" in w]
    assert "LIRO ENGINEERS INC; LiRO Program & Construction" in names
    assert "IPC RESILIENCY" not in names
    assert "and 2 of those passed the vendor name check" in found.warnings[0]
    assert found.result.completeness == Completeness.TRUNCATED
    assert FISCAL_YEAR_WARNING in found.warnings
    assert found.rules[0].startswith("Before you total or attribute amounts")


@pytest.mark.asyncio
async def test_vendor_code_warns_that_it_also_matches_subcontractors() -> None:
    source, requests = source_answering(answer([PRIME]))

    found = await source.search_contracts(vendor_code="0000631395").run()

    assert "<value>0000631395</value>" in requests[0].content.decode()
    assert VENDOR_CODE_WARNING in found.warnings
    assert any("1 distinct vendor name: IPC RESILIENCY PARTNERS" in w for w in found.warnings)


@pytest.mark.asyncio
async def test_pending_rows_use_their_own_fields_and_warning() -> None:
    source, requests = source_answering(answer([PENDING]))

    found = await source.search_contracts(status="pending", agency_code="850").run()

    body = requests[0].content.decode()
    assert "<column>original_modified</column>" in body
    assert "<column>prime_contract_id</column>" not in body
    assert found.result.rows[0]["original_modified"] == "Modified"
    assert found.result.dataset_id == "contracts/pending/expense"
    assert PENDING_WARNING in found.warnings
    assert SUB_VENDOR_WARNING not in found.warnings


@pytest.mark.asyncio
async def test_no_match_leads_the_warnings() -> None:
    source, _ = source_answering(answer([], count=0))

    found = await source.search_contracts(agency_code="850", fiscal_year=2017).run()

    assert found.warnings[0] == NO_MATCH_WARNING
    assert found.result.completeness == Completeness.COMPLETE


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"vendor_name": "LIRO"},
        {"agency_code": "85"},
        {"agency_code": "8 50"},
        {"agency_code": "850</value>"},
        {"contract_id": "CT1%"},
        {"contract_id": "CT1_8502"},
        {"contract_id": "CT1<x/>"},
        {"vendor_code": "0000631395&x"},
        {"vendor_code": "A" * 21},
        {"agency_code": "850", "vendor_name": "ab"},
        {"agency_code": "850", "vendor_name": "LI​RO"},
        {"agency_code": "850", "status": "active"},
        {"agency_code": "850", "category": "payroll"},
        {"agency_code": "850", "status": "pending", "fiscal_year": 2026},
        {"agency_code": "850", "fiscal_year": 26},
        {"agency_code": "850", "fiscal_year": True},
        {"agency_code": "850", "limit": 0},
        {"agency_code": "850", "limit": 201},
        {"agency_code": "850", "offset": -1},
    ],
)
def test_an_invalid_search_never_reaches_the_source(arguments: dict[str, Any]) -> None:
    source, requests = source_answering(answer([PRIME]))

    with pytest.raises(SourceQueryError) as error:
        source.search_contracts(**arguments)

    assert error.value.code == "INVALID_QUERY_ARGUMENT"
    assert requests == []


@pytest.mark.asyncio
async def test_the_source_reason_for_a_refusal_reaches_the_caller() -> None:
    source, _ = source_answering(
        failure("Invalid value 'active' is provided for 'status'.")
    )

    with pytest.raises(SourceQueryError) as error:
        await source.search_contracts(agency_code="850").run()

    assert error.value.code == "QUERY_REJECTED"
    assert "Invalid value 'active'" in error.value.public_message


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "status"),
    [
        (
            httpx.Response(
                200,
                content=b'<html><head><title>Page</title>'
                b"</head><body></body></html>",
            ),
            None,
        ),
        (httpx.Response(503, content=b"busy"), 503),
        (httpx.Response(301, headers={"location": "https://example.org/"}), 301),
        (httpx.Response(200, content=b"\xff\xfe"), None),
        (httpx.Response(200, content=b"<?xml version='1.0'?><response><status>"), None),
        (
            httpx.Response(
                200,
                content=b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x "y">]><response/>',
            ),
            None,
        ),
        (httpx.Response(200, content=b'<?xml version="1.0"?><other/>'), None),
    ],
)
async def test_an_unusable_answer_is_reported_as_unavailable_once(
    response: httpx.Response, status: int | None
) -> None:
    source, requests = source_answering(response)

    with pytest.raises(SourceQueryError) as error:
        await source.search_contracts(agency_code="850").run()

    assert error.value.code == "SOURCE_UNAVAILABLE"
    assert error.value.http_status == status
    assert "Nothing was retried" in error.value.public_message
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_a_failed_connection_is_reported_as_unavailable() -> None:
    source, requests = source_answering(httpx.ConnectError("refused"))

    with pytest.raises(SourceQueryError) as error:
        await source.search_contracts(agency_code="850").run()

    assert error.value.code == "SOURCE_UNAVAILABLE"
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_a_stalled_source_is_a_timeout() -> None:
    source, _ = source_answering(httpx.ReadTimeout("slow"))

    with pytest.raises(SourceQueryError) as error:
        await source.search_contracts(agency_code="850").run()

    assert error.value.code == "SOURCE_TIMEOUT"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        b'<?xml version="1.0"?><response><status><result>success</result></status></response>',
        b'<?xml version="1.0"?><response><status><result>odd</result></status></response>',
    ],
)
async def test_a_malformed_success_is_reported_as_unavailable(body: bytes) -> None:
    source, _ = source_answering(httpx.Response(200, content=body))

    with pytest.raises(SourceQueryError) as error:
        await source.search_contracts(agency_code="850").run()

    assert error.value.code == "SOURCE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_a_counted_page_without_rows_is_reported_as_unavailable() -> None:
    source, _ = source_answering(answer([], count=5))

    with pytest.raises(SourceQueryError) as error:
        await source.search_contracts(agency_code="850").run()

    assert error.value.code == "SOURCE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_a_byte_order_mark_or_declared_latin1_body_still_parses() -> None:
    latin = (
        '<?xml version="1.0" encoding="ISO-8859-1"?><response><status><result>success'
        "</result></status><result_records><record_count>1</record_count>"
        "<contract_transactions><transaction><contract_id>CT1</contract_id>"
        "<prime_vendor>CAF\u00c9 SA</prime_vendor></transaction></contract_transactions>"
        "</result_records></response>"
    ).encode("latin-1")
    source, _ = source_answering(httpx.Response(200, content=latin))
    found = await source.search_contracts(agency_code="850", category="revenue").run()
    assert found.result.rows[0]["prime_vendor"] == "CAF\u00c9 SA"

    bom = b"\xef\xbb\xbf" + answer([PRIME]).content
    source, _ = source_answering(httpx.Response(200, content=bom))
    found = await source.search_contracts(agency_code="850").run()
    assert found.result.returned_row_count == 1


@pytest.mark.asyncio
async def test_a_missing_filter_field_limits_the_result() -> None:
    row = {key: value for key, value in PRIME.items() if key != "prime_vendor"}
    source, _ = source_answering(answer([row]))

    found = await source.search_contracts(agency_code="850", vendor_name="IPC").run()

    assert found.result.completeness == Completeness.LIMITED
    assert found.warnings[0].startswith("Checkbook omitted these fields")


@pytest.mark.asyncio
async def test_lookups_run_one_at_a_time_and_pause_after_429() -> None:
    source, requests = source_answering(httpx.Response(429))
    first = source.search_contracts(agency_code="850")
    second = source.search_contracts(agency_code="850")

    results = await asyncio.gather(first.run(), second.run(), return_exceptions=True)

    assert len(requests) == 1
    assert all(isinstance(result, SourceQueryError) for result in results)
    with pytest.raises(SourceQueryError) as error:
        source.search_contracts(agency_code="850")
    assert error.value.code == "SOURCE_RATE_LIMITED"


def liro_page() -> list[dict[str, str]]:
    """Ten rows in source order: matches at positions 2, 4, 5, 7, and 9 (zero-based)."""
    other = PRIME | {"prime_vendor": "HAKS ENGINEERS"}
    liro = PRIME | {"prime_vendor": "LIRO ENGINEERS INC"}
    return [
        other | {"prime_contract_id": f"CT{index}"}
        if index not in {2, 4, 5, 7, 9}
        else liro | {"prime_contract_id": f"CT{index}"}
        for index in range(10)
    ]


@pytest.mark.asyncio
async def test_a_vendor_name_search_reads_the_scan_size_whatever_the_limit() -> None:
    assert VENDOR_NAME_SCAN_ROWS == 2_000
    source, requests = source_answering(answer(liro_page()))

    found = await source.search_contracts(agency_code="850", vendor_name="LIRO", limit=10).run()

    assert "<max_records>2000</max_records>" in requests[0].content.decode()
    assert [row["prime_contract_id"] for row in found.result.rows] == [
        "CT2", "CT4", "CT5", "CT7", "CT9",
    ]
    assert found.result.completeness == Completeness.COMPLETE
    assert any("Left out 5 of the 10 rows checked" in w for w in found.warnings)

    source, requests = source_answering(answer(liro_page()))
    await source.search_contracts(agency_code="850", limit=7).run()
    assert "<max_records>7</max_records>" in requests[0].content.decode()


@pytest.mark.asyncio
async def test_a_vendor_name_search_stops_at_limit_and_pages_from_the_next_row() -> None:
    source, requests = source_answering(answer(liro_page(), count=110))

    found = await source.search_contracts(
        agency_code="850", vendor_name="LIRO", limit=2, offset=100
    ).run()

    assert "<records_from>101</records_from>" in requests[0].content.decode()
    assert [row["prime_contract_id"] for row in found.result.rows] == ["CT2", "CT4"]
    # The second match is the fifth row of the page, so the call counts rows 101 to 105.
    assert found.result.next_query_args == {"offset": 105}
    assert found.result.completeness == Completeness.TRUNCATED
    assert "read rows 101 to 105, and 2 of those passed the vendor name check" in (
        found.warnings[0]
    )
    assert "stopped at the limit of 2 rows" in found.warnings[0]
    assert any("Left out 3 of the 5 rows checked" in w for w in found.warnings)


@pytest.mark.asyncio
async def test_the_next_page_after_a_cut_neither_skips_nor_repeats_a_match() -> None:
    page = liro_page()
    pages = []

    for offset in (0, 5, 8):
        source, _ = source_answering(answer(page[offset:], count=offset + len(page[offset:])))
        found = await source.search_contracts(
            agency_code="850", vendor_name="LIRO", limit=2, offset=offset
        ).run()
        pages.append(found)

    kept = [row["prime_contract_id"] for found in pages for row in found.result.rows]
    assert kept == ["CT2", "CT4", "CT5", "CT7", "CT9"]
    assert [found.result.next_query_args for found in pages] == [
        {"offset": 5},
        {"offset": 8},
        None,
    ]


@pytest.mark.asyncio
async def test_a_page_that_fills_limit_on_its_last_row_is_not_cut() -> None:
    source, _ = source_answering(answer(liro_page()[:5], count=5))

    found = await source.search_contracts(agency_code="850", vendor_name="LIRO", limit=2).run()

    assert found.result.next_query_args is None
    assert found.result.completeness == Completeness.COMPLETE


@pytest.mark.asyncio
async def test_an_answer_over_the_size_cap_is_reported_as_unavailable() -> None:
    assert MAX_RESPONSE_BYTES == 8 * 1024 * 1024
    big = b'<?xml version="1.0"?><response>' + b" " * MAX_RESPONSE_BYTES + b"</response>"
    source, requests = source_answering(httpx.Response(200, content=big))

    with pytest.raises(SourceQueryError) as error:
        await source.search_contracts(agency_code="850").run()

    assert error.value.code == "SOURCE_UNAVAILABLE"
    assert "larger than the 8 MB" in error.value.public_message
    assert "Nothing was retried" in error.value.public_message
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_an_answer_between_the_shared_and_own_caps_is_read() -> None:
    rows = [PRIME | {"prime_contract_purpose": "x" * 3000}] * 1500
    response = answer(rows)
    assert 4 * 1024 * 1024 < len(response.content) < MAX_RESPONSE_BYTES
    source, _ = source_answering(response)

    found = await source.search_contracts(agency_code="850", limit=200).run()

    assert found.result.returned_row_count == 200
