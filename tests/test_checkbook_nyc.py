from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from opencivicquery.models import Completeness
from opencivicquery.service import UPSTREAM_DEADLINE_SECONDS
from opencivicquery.sources.base import SourceQueryError
from opencivicquery.sources.checkbook_nyc import (
    CAPITAL_AGENCY_WARNING,
    CHECKBOOK_HOST,
    FISCAL_YEAR_WARNING,
    LATEST_VERSION_WARNING,
    MAX_RESPONSE_BYTES,
    NO_MATCH_WARNING,
    PAYEE_NAME_WARNING,
    PENDING_WARNING,
    PIN_NO_MATCH_WARNING,
    PROJECT_SPACES_WARNING,
    SPENDING_FIELDS,
    SPENDING_NO_MATCH_WARNING,
    SPENDING_ORDER_WARNING,
    SPENDING_ROW_GRAIN,
    SPENDING_SUB_VENDOR_WARNING,
    SUB_VENDOR_WARNING,
    TIMEOUT_SECONDS,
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
# Values trimmed from live answers on 2026-12-26: a payment under CT105720258804024, and a
# subcontractor payment in agency 850's fiscal 2025 rows.
CHECK = {
    "issue_date": "2024-12-18",
    "check_amount": "52662.50",
    "payee_name": "WINGGLEE LLC",
    "contract_id": "CT105720258804024",
    "agency": "Fire Department",
    "department": "EMERGENCY MEDICAL SERV-OTPS",
    "budget_code": "9217 (EMS OPERATIONS OTPS)",
    "expense_category": "MEDICAL,SURGICAL & LAB SUPPLY",
    "expense_category_code": "1070",
    "spending_category": "Contracts",
    "capital_project": "",
    "document_id": "20250258040-1-DSB-EFT",
    "fiscal_year": "2025",
    "contract_purpose": "Purchase of Mucosal Atomizers FIRE & EMS",
    "sub_vendor": "No",
    "associated_prime_vendor": "N/A",
    "sub_contract_reference_id": "",
}
SUB_PAYMENT = CHECK | {
    "issue_date": "2024-07-29",
    "check_amount": "1977406.02",
    "payee_name": "American Structural Works A Joint Venture Comprised of GCCOM",
    "contract_id": "CT185020221402086",
    "agency": "Department of Design and Construction",
    "department": "N/A",
    "expense_category": "N/A",
    "capital_project": "N/A",
    "document_id": "N/A",
    "sub_vendor": "Yes",
    "associated_prime_vendor": "IPC RESILIENCY PARTNERS",
}
# A capital payment shaped after the live answers for code 850SANDRESM1 on 2026-12-26, filed
# under the agency whose budget pays; the other fields are CHECK's.
CAPITAL = CHECK | {
    "agency": "Department of Citywide Administrative Services",
    "spending_category": "Capital Contracts",
    "capital_project": "850SANDRESM1100",
}
CAPITAL_CD2 = CAPITAL | {"capital_project": "850SANDRESM1CD2"}


def answer(
    rows: list[dict[str, str]],
    count: int | None = None,
    rows_element: str = "contract_transactions",
) -> httpx.Response:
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
        f"<{rows_element}>{transactions}</{rows_element}>"
        "</result_records></response>"
    )
    return httpx.Response(200, content=body.encode(), headers={"content-type": "application/xml"})


def spending(rows: list[dict[str, str]], count: int | None = None) -> httpx.Response:
    return answer(rows, count, rows_element="spending_transactions")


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
    assert PIN_NO_MATCH_WARNING not in found.warnings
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


@pytest.mark.asyncio
async def test_checkbook_waits_longer_than_the_shared_timeout_and_inside_the_deadline() -> None:
    # Payment requests took up to 31 seconds on 2026-12-14. A request that starts after the
    # longest wait in the host queue must still end before the lookup's deadline.
    assert TIMEOUT_SECONDS > 31
    assert LookupPacing.QUEUE_WAIT_SECONDS + TIMEOUT_SECONDS < UPSTREAM_DEADLINE_SECONDS
    source = CheckbookNyc()
    try:
        assert source._http._client.timeout.read == TIMEOUT_SECONDS
    finally:
        await source.close()


@pytest.mark.asyncio
async def test_a_pin_is_one_exact_request_in_capitals() -> None:
    row = PRIME | {"prime_contract_pin": "00226W0002001A002"}
    source, requests = source_answering(answer([row]))

    prepared = source.search_contracts(pin=" 00226w0002001a002 ")
    found = await prepared.run()

    [request] = requests
    body = request.content.decode()
    assert "<name>pin</name><type>value</type><value>00226W0002001A002</value>" in body
    assert prepared.arguments["pin"] == "00226W0002001A002"
    assert found.result.rows[0]["prime_contract_pin"] == "00226W0002001A002"
    assert PIN_NO_MATCH_WARNING not in found.warnings


@pytest.mark.asyncio
async def test_a_pin_that_finds_nothing_says_checkbook_may_hold_a_suffixed_version() -> None:
    source, requests = source_answering(answer([], count=0))

    found = await source.search_contracts(pin="00226W0002001").run()

    assert len(requests) == 1
    assert "<value>00226W0002001</value>" in requests[0].content.decode()
    assert found.warnings[:2] == [NO_MATCH_WARNING, PIN_NO_MATCH_WARNING]
    assert "A002" in PIN_NO_MATCH_WARNING


@pytest.mark.asyncio
async def test_a_pin_also_searches_pending_contracts() -> None:
    source, requests = source_answering(answer([PENDING]))

    await source.search_contracts(status="pending", pin="85022B8018KXLC068").run()

    body = requests[0].content.decode()
    assert "<name>status</name><type>value</type><value>pending</value>" in body
    assert "<name>pin</name><type>value</type><value>85022B8018KXLC068</value>" in body


@pytest.mark.parametrize(
    "pin",
    ["AB", "A" * 33, "85626W0045001%", "85626W_0045001", "85626W 0045001", "85626W0045001</value>"],
)
def test_an_invalid_pin_never_reaches_the_source(pin: str) -> None:
    source, requests = source_answering(answer([PRIME]))

    with pytest.raises(SourceQueryError) as error:
        source.search_contracts(pin=pin)

    assert error.value.code == "INVALID_QUERY_ARGUMENT"
    assert error.value.argument == "pin"
    assert requests == []


@pytest.mark.asyncio
async def test_spending_by_contract_is_one_escaped_post_with_named_columns() -> None:
    source, requests = source_answering(spending([CHECK]))

    prepared = source.search_spending(contract_id="ct105720258804024", limit=20)
    assert requests == []
    found = await prepared.run()

    [request] = requests
    body = request.content.decode()
    assert prepared.host == CHECKBOOK_HOST
    assert request.method == "POST"
    assert str(request.url) == "https://www.checkbooknyc.com/api"
    assert request.headers["user-agent"].startswith("OpenCivicQuery/")
    assert body.startswith("<request><type_of_data>Spending</type_of_data>")
    assert "<records_from>1</records_from><max_records>20</max_records>" in body
    assert "<name>contract_id</name><type>value</type><value>CT105720258804024</value>" in body
    assert "<name>status</name>" not in body
    assert "<name>fiscal_year</name>" not in body
    assert all(f"<column>{field}</column>" in body for field in SPENDING_FIELDS)
    assert found.result.query == body
    assert found.result.query_url is None
    assert found.result.dataset_id == "spending/citywide"
    assert found.result.completeness == Completeness.COMPLETE
    row = found.result.rows[0]
    assert (row["issue_date"], row["check_amount"], row["payee_name"]) == (
        "2024-12-18",
        "52662.50",
        "WINGGLEE LLC",
    )
    assert row["expense_category"] == "MEDICAL,SURGICAL & LAB SUPPLY"
    assert row["capital_project"] is None
    assert found.row_grain == SPENDING_ROW_GRAIN
    assert SPENDING_ORDER_WARNING in found.warnings
    assert SPENDING_SUB_VENDOR_WARNING not in found.warnings
    assert PAYEE_NAME_WARNING not in found.warnings
    assert any("distinct document_id" in rule for rule in found.rules)


@pytest.mark.asyncio
async def test_spending_keeps_only_exact_contract_ids_and_every_line() -> None:
    longer = CHECK | {"contract_id": "CT1057202588040241"}
    # Two lines of one payment can match in every field returned.
    source, _ = source_answering(spending([CHECK, CHECK, longer]))

    found = await source.search_spending(contract_id="CT105720258804024").run()

    assert [row["contract_id"] for row in found.result.rows] == ["CT105720258804024"] * 2
    assert any("left out 1 rows whose ID only starts with it" in w for w in found.warnings)


@pytest.mark.asyncio
async def test_spending_by_payee_lists_payee_names_and_sends_the_name() -> None:
    source, requests = source_answering(spending([CHECK], count=28))

    found = await source.search_spending(
        payee_name="  wingglee ", agency_code="057", fiscal_year=2025, limit=1
    ).run()

    body = requests[0].content.decode()
    assert "<name>payee_name</name><type>value</type><value>wingglee</value>" in body
    assert "<name>agency_code</name><type>value</type><value>057</value>" in body
    assert "<name>fiscal_year</name><type>value</type><value>2025</value>" in body
    assert PAYEE_NAME_WARNING in found.warnings
    assert any("1 distinct payee name: WINGGLEE LLC" in w for w in found.warnings)
    assert found.rules[0].startswith("Before you total or attribute amounts")
    assert found.result.completeness == Completeness.TRUNCATED
    assert found.result.next_query_args == {"offset": 1}
    assert found.warnings[0].startswith("Partial result: Checkbook counts 28 payment rows")


@pytest.mark.asyncio
async def test_a_payee_name_with_an_ampersand_is_escaped() -> None:
    source, requests = source_answering(spending([CHECK]))

    await source.search_spending(payee_name="A & B", fiscal_year=2025).run()

    assert "<value>A &amp; B</value>" in requests[0].content.decode()


@pytest.mark.asyncio
async def test_spending_pages_from_the_offset() -> None:
    source, requests = source_answering(spending([CHECK], count=15440))

    found = await source.search_spending(
        agency_code="850", fiscal_year=2025, limit=1, offset=200
    ).run()

    assert "<records_from>201</records_from><max_records>1</max_records>" in (
        requests[0].content.decode()
    )
    assert found.result.next_query_args == {"offset": 201}
    [note] = [w for w in found.warnings if w.startswith("This page skips the first 200 rows")]
    assert "a repeated row is not proof of overlap" in note


@pytest.mark.asyncio
async def test_subcontractor_payments_get_their_own_warning() -> None:
    source, _ = source_answering(spending([CHECK, SUB_PAYMENT]))

    found = await source.search_spending(agency_code="850", fiscal_year=2025).run()

    assert SPENDING_SUB_VENDOR_WARNING in found.warnings
    assert [row["sub_vendor"] for row in found.result.rows] == ["No", "Yes"]
    assert any("sub_vendor Yes" in rule for rule in found.rules)


@pytest.mark.asyncio
async def test_no_payment_leads_the_spending_warnings() -> None:
    source, _ = source_answering(spending([], count=0))

    found = await source.search_spending(
        payee_name="GLEE", agency_code="057", fiscal_year=2025
    ).run()

    assert found.warnings[0] == SPENDING_NO_MATCH_WARNING
    assert found.result.completeness == Completeness.COMPLETE


@pytest.mark.asyncio
async def test_a_counted_payment_page_without_rows_is_reported_as_unavailable() -> None:
    source, _ = source_answering(spending([], count=20))

    with pytest.raises(SourceQueryError) as error:
        await source.search_spending(agency_code="002", fiscal_year=2025).run()

    assert error.value.code == "SOURCE_UNAVAILABLE"
    assert "counted 20 rows and returned none" in error.value.public_message


@pytest.mark.asyncio
async def test_a_spending_answer_read_as_contracts_finds_no_rows() -> None:
    # The two answers name their rows differently, so neither parse reads the other's rows.
    source, _ = source_answering(answer([CHECK], count=1))

    with pytest.raises(SourceQueryError) as error:
        await source.search_spending(contract_id="CT105720258804024").run()

    assert error.value.code == "SOURCE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_a_missing_contract_id_field_limits_a_payment_search_by_contract() -> None:
    row = {key: value for key, value in CHECK.items() if key != "contract_id"}
    source, _ = source_answering(spending([row]))

    found = await source.search_spending(agency_code="057", fiscal_year=2025).run()
    assert found.result.completeness == Completeness.COMPLETE
    assert found.warnings[0] == "Checkbook omitted these fields from one or more rows: contract_id."

    source, _ = source_answering(spending([row]))
    found = await source.search_spending(contract_id="CT105720258804024").run()
    assert found.result.rows == []
    assert found.result.completeness == Completeness.LIMITED
    assert "Left out 1 rows that carried no contract ID." in found.warnings
    assert not any("only starts with it" in w for w in found.warnings)


@pytest.mark.asyncio
async def test_contract_and_payment_lookups_share_one_queue() -> None:
    clock = Clock()
    stamps: list[tuple[str, float]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        kind = "spending" if b"<type_of_data>Spending" in request.content else "contracts"
        stamps.append((kind, clock.now))
        await asyncio.sleep(0)
        return spending([CHECK]) if kind == "spending" else answer([PRIME])

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    pacing = LookupPacing("Test Checkbook", clock=clock.read, sleep=clock.sleep)
    source = CheckbookNyc(client=client, pacing=pacing)

    await asyncio.gather(
        source.search_spending(contract_id="CT105720258804024").run(),
        source.search_contracts(agency_code="850").run(),
    )

    assert [kind for kind, _ in stamps] == ["spending", "contracts"]
    assert stamps[1][1] - stamps[0][1] >= 1


@pytest.mark.asyncio
async def test_a_429_on_payments_pauses_contract_lookups_too() -> None:
    source, requests = source_answering(httpx.Response(429))

    with pytest.raises(SourceQueryError):
        await source.search_spending(contract_id="CT105720258804024").run()

    assert len(requests) == 1
    with pytest.raises(SourceQueryError) as error:
        source.search_contracts(agency_code="850")
    assert error.value.code == "SOURCE_RATE_LIMITED"


@pytest.mark.asyncio
async def test_a_spending_403_is_reported_as_unavailable_and_not_retried() -> None:
    source, requests = source_answering(httpx.Response(403, content=b"Forbidden"))

    with pytest.raises(SourceQueryError) as error:
        await source.search_spending(contract_id="CT105720258804024").run()

    assert error.value.code == "SOURCE_UNAVAILABLE"
    assert error.value.http_status == 403
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_capital_project_sends_the_code_in_capitals_and_lists_the_codes() -> None:
    source, requests = source_answering(spending([CAPITAL, CAPITAL_CD2, CAPITAL]))

    found = await source.search_spending(capital_project=" 850sandresm1 ").run()

    body = requests[0].content.decode()
    assert (
        "<name>capital_project_code</name><type>value</type><value>850SANDRESM1</value>" in body
    )
    assert "<name>fiscal_year</name>" not in body
    assert len(found.result.rows) == 3
    [note] = [w for w in found.warnings if w.startswith("Checkbook matches capital_project")]
    assert "payment rows under every code that begins with 850SANDRESM1" in note
    assert "2 distinct codes: 850SANDRESM1100; 850SANDRESM1CD2." in note
    assert CAPITAL_AGENCY_WARNING not in found.warnings


@pytest.mark.asyncio
async def test_more_than_twenty_capital_project_codes_are_counted_past_the_list() -> None:
    rows = [CAPITAL | {"capital_project": f"850SANDRESM1{n:03d}"} for n in range(23)]
    source, _ = source_answering(spending(rows, count=186))

    found = await source.search_spending(capital_project="850SANDRESM1", fiscal_year=2025).run()

    [note] = [w for w in found.warnings if w.startswith("Checkbook matches capital_project")]
    assert "23 distinct codes: 850SANDRESM1000;" in note
    assert "850SANDRESM1019; and 3 more." in note
    assert "850SANDRESM1020" not in note
    assert found.result.completeness == Completeness.TRUNCATED


@pytest.mark.asyncio
async def test_a_capital_project_code_keeps_its_inner_spaces() -> None:
    row = CAPITAL | {"capital_project": "841HBKBQE   019"}
    source, requests = source_answering(spending([row]))

    found = await source.search_spending(capital_project="841hbkbqe   019").run()

    assert "<value>841HBKBQE   019</value>" in requests[0].content.decode()
    assert any("1 distinct code: 841HBKBQE   019." in w for w in found.warnings)


@pytest.mark.asyncio
async def test_a_capital_project_with_a_space_that_finds_nothing_says_why() -> None:
    source, _ = source_answering(spending([], count=0))

    found = await source.search_spending(capital_project="841HBKBQE 019").run()

    assert found.warnings[:2] == [SPENDING_NO_MATCH_WARNING, PROJECT_SPACES_WARNING]
    assert not any("distinct code" in w for w in found.warnings)

    source, _ = source_answering(spending([], count=0))
    found = await source.search_spending(capital_project="850SANDRESM9").run()
    assert found.warnings[0] == SPENDING_NO_MATCH_WARNING
    assert PROJECT_SPACES_WARNING not in found.warnings


@pytest.mark.asyncio
async def test_three_digits_of_a_capital_project_need_no_fiscal_year() -> None:
    source, requests = source_answering(spending([CAPITAL], count=218015))

    found = await source.search_spending(capital_project="850", limit=1).run()

    assert "<value>850</value>" in requests[0].content.decode()
    assert found.result.next_query_args == {"offset": 1}


@pytest.mark.asyncio
async def test_capital_project_narrows_an_agency_or_payee_search() -> None:
    source, requests = source_answering(spending([CAPITAL]))

    found = await source.search_spending(
        capital_project="850", agency_code="856", payee_name="WINGGLEE", fiscal_year=2025
    ).run()

    body = requests[0].content.decode()
    assert "<name>capital_project_code</name><type>value</type><value>850</value>" in body
    assert "<name>agency_code</name><type>value</type><value>856</value>" in body
    assert found.warnings.count(CAPITAL_AGENCY_WARNING) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("rows", [[CHECK], [CAPITAL], []])
async def test_every_agency_search_says_where_capital_payments_are_filed(
    rows: list[dict[str, str]],
) -> None:
    source, _ = source_answering(spending(rows))

    found = await source.search_spending(agency_code="850", fiscal_year=2025).run()

    assert found.warnings.count(CAPITAL_AGENCY_WARNING) == 1
    assert "capital_project or contract_id" in CAPITAL_AGENCY_WARNING


@pytest.mark.asyncio
async def test_a_search_without_agency_code_leaves_out_the_capital_filing_note() -> None:
    source, _ = source_answering(spending([CHECK]))

    found = await source.search_spending(contract_id="CT105720258804024").run()

    assert CAPITAL_AGENCY_WARNING not in found.warnings
    assert not any(w.startswith("Checkbook matches capital_project") for w in found.warnings)


@pytest.mark.parametrize(
    ("arguments", "argument"),
    [
        ({}, None),
        ({"fiscal_year": 2025}, None),
        ({"payee_name": "WINGGLEE"}, "fiscal_year"),
        ({"agency_code": "850"}, "fiscal_year"),
        ({"capital_project": "850", "agency_code": "856"}, "fiscal_year"),
        ({"capital_project": "850SANDRESM1", "payee_name": "WINGGLEE"}, "fiscal_year"),
        ({"capital_project": "SANDRESM1"}, "capital_project"),
        ({"capital_project": "85"}, "capital_project"),
        ({"capital_project": "850SAND%"}, "capital_project"),
        ({"capital_project": "850SAND_RESM"}, "capital_project"),
        ({"capital_project": "850SAND<x/>"}, "capital_project"),
        ({"capital_project": "850SAND\tRESM"}, "capital_project"),
        ({"capital_project": "850SANDRESM1.00"}, "capital_project"),
        ({"capital_project": "850SANDRESM11000"}, "capital_project"),
        ({"capital_project": "８５０SANDRESM1"}, "capital_project"),
        ({"capital_project": "   "}, "capital_project"),
        ({"capital_project": 850}, "capital_project"),
        ({"payee_name": "WI", "fiscal_year": 2025}, "payee_name"),
        ({"payee_name": "   ", "fiscal_year": 2025}, "payee_name"),
        ({"payee_name": "WING.*", "fiscal_year": 2025}, "payee_name"),
        ({"payee_name": "WING(GLEE)", "fiscal_year": 2025}, "payee_name"),
        ({"payee_name": "-WINGGLEE", "fiscal_year": 2025}, "payee_name"),
        ({"payee_name": "WING​GLEE", "fiscal_year": 2025}, "payee_name"),
        ({"payee_name": "A" * 101, "fiscal_year": 2025}, "payee_name"),
        ({"payee_name": 5, "fiscal_year": 2025}, "payee_name"),
        ({"contract_id": "CT1%"}, "contract_id"),
        ({"contract_id": "CT1<x/>"}, "contract_id"),
        ({"agency_code": "85", "fiscal_year": 2025}, "agency_code"),
        ({"agency_code": "850", "fiscal_year": 25}, "fiscal_year"),
        ({"agency_code": "850", "fiscal_year": True}, "fiscal_year"),
        ({"contract_id": "CT105720258804024", "limit": 201}, "limit"),
        ({"contract_id": "CT105720258804024", "offset": -1}, "offset"),
    ],
)
def test_an_invalid_spending_search_never_reaches_the_source(
    arguments: dict[str, Any], argument: str | None
) -> None:
    source, requests = source_answering(spending([CHECK]))

    with pytest.raises(SourceQueryError) as error:
        source.search_spending(**arguments)

    assert error.value.code == "INVALID_QUERY_ARGUMENT"
    assert error.value.argument == argument
    assert requests == []
