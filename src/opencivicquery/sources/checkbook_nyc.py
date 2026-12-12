"""Checkbook NYC: New York City contracts from the City Comptroller's data interface.

The interface takes one XML request body by POST at https://www.checkbooknyc.com/api and
answers in XML. It needs no key. The host and path are fixed, so no caller can steer a
request elsewhere, and every value a caller gives passes a strict pattern and is escaped
before it enters the request body.

Interface reference, in the Comptroller's open-source repository:
https://github.com/NYCComptroller/Checkbook/blob/master/source/web/modules/custom/checkbook_api/src/HTMLDocumenation/contracts.html
and the request configuration it reads:
https://github.com/NYCComptroller/Checkbook/blob/master/source/web/modules/custom/checkbook_api/src/config/contracts.json
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from typing import Any
from xml.sax.saxutils import escape

import httpx

from opencivicquery.models import Completeness, SourceQueryResult
from opencivicquery.sources.base import (
    Lookup,
    PreparedLookup,
    SourceQueryError,
    SourceResponseTooLarge,
    SourceUnreachable,
)
from opencivicquery.sources.http import FixedHostClient, LookupPacing

CHECKBOOK_HOST = "www.checkbooknyc.com"
_ENDPOINT = f"https://{CHECKBOOK_HOST}/api"
SITE_URL = f"https://{CHECKBOOK_HOST}/"
SOURCE_NAME = "Checkbook NYC data interface"
_PACING = LookupPacing(SOURCE_NAME)

DEFAULT_LIMIT = 50
MAX_LIMIT = 200
VENDOR_NAME_SCAN_ROWS = 2_000
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
# checked 2026-12-11: 2,000 rows of the Department of Design and Construction (850) with
# every requested field came to 3,598,223 bytes in 3.1 seconds. A vendor name search reads
# that many rows a call because the interface cannot filter by name; the 4 MB shared cap
# leaves too little room, so this source allows 8 MB.
# The interface allows up to 20,000 rows a request (XMLSearchCriteria.php,
# getMaxAllowedTransactionResults). A contract with many subcontractors fills one row per
# subcontractor; checked 2026-12-11: CT185020221402086 had 141 rows.
MAX_OFFSET = 1_000_000
# The same paging ceiling as query_dataset. The interface documents no limit on
# records_from; checked 2026-12-11: the largest count seen for one filter was 15,308 rows.
MIN_FISCAL_YEAR = 1990
MAX_FISCAL_YEAR = 2100
MIN_VENDOR_NAME_LENGTH = 3
MAX_VENDOR_NAME_LENGTH = 100
MAX_NAMES_LISTED = 20

STATUSES = ("registered", "pending")
CATEGORIES = ("expense", "revenue", "all")
# official: contracts.json requiredCriteria: status pending or registered; category expense,
# revenue, or all. checked 2026-12-11: status active returned error 1001, "Valid values are
# 'pending,registered'".

_AGENCY_CODE = re.compile(r"[0-9]{3}")
# official: contracts.html, agency_code "String - Maximum 3 characters", example 127.
# checked 2026-12-11: agency code 850 returned Department of Design and Construction rows.
_VENDOR_CODE = re.compile(r"[A-Za-z0-9]{1,20}")
# official: contracts.json, vendor_code maxLength 20; contracts.html example 0000631395.
_CONTRACT_ID = re.compile(r"[A-Z0-9]{3,32}")
# official: contracts.json, contract_id maxLength 32. The interface matches it as the start
# of an ID (columnTypes contract_number "like", which DataSetHandler.php turns into a
# wildcard on the right), and % and _ inside a value are wildcards too, so only letters and
# digits pass. checked 2026-12-11: CTA18502014720273, one character short, returned
# CTA185020147202731.

_PRIME_FIELDS = (
    "prime_contract_id",
    "document_code",
    "parent_contract_id",
    "vendor_record_type",
    "prime_vendor",
    "sub_vendor",
    "prime_contracting_agency",
    "prime_contract_purpose",
    "prime_contract_original_amount",
    "prime_contract_current_amount",
    "prime_vendor_spent_to_date",
    "prime_contract_version",
    "prime_contract_start_date",
    "prime_contract_end_date",
    "prime_contract_registration_date",
    "prime_contract_award_method",
    "prime_contract_type",
    "prime_contract_industry",
    "prime_contract_pin",
    "prime_contract_apt_pin",
    "prime_oca_number",
    "sub_contract_reference_id",
    "sub_contract_original_amount",
    "sub_contract_current_amount",
    "sub_vendor_paid_to_date",
    "sub_contract_status",
)
_REVENUE_FIELDS = (
    "contract_id",
    "document_code",
    "prime_vendor",
    "agency",
    "purpose",
    "original_amount",
    "current_amount",
    "version",
    "start_date",
    "end_date",
    "registration_date",
    "award_method",
    "contract_type",
    "industry",
    "pin",
    "apt_pin",
    "oca_number",
)
_PENDING_FIELDS = (
    "contract_id",
    "document_code",
    "parent_contract_id",
    "prime_vendor",
    "agency",
    "purpose",
    "original_amount",
    "current_amount",
    "version",
    "original_modified",
    "start_date",
    "end_date",
    "received_date",
    "award_method",
    "contract_type",
    "industry",
    "pin",
    "apt_pin",
    "oca_number",
)
# official: contracts.json displayConfiguration.xml.elementsColumn of contracts_active_expense
# (also _all), contracts_active_revenue, and contracts_pending. The column year exists only
# when a fiscal year is given. checked 2026-12-11: asking for year without fiscal_year
# returned error 1106.

ROW_GRAIN = {
    "prime": (
        "One row is one vendor on one registered contract: the prime vendor's row, whose "
        "vendor_record_type is Prime Vendor, and one row for each subcontractor, whose "
        "vendor_record_type is Sub Vendor. A contract with subcontractors fills several rows."
    ),
    "revenue": "One row is one registered revenue contract.",
    "pending": (
        "One row is one contract or contract amendment that has been submitted for "
        "registration and is not yet registered."
    ),
}
# official: contracts.json, contracts_active_expense reads
# all_agreement_transactions_by_prime_sub_vendor_datafeeds and sorts by vendor_record_type;
# contracts.html: "For pending contracts, the data is displayed for all versions of the
# contract." checked 2026-12-11: CTA185020147202731 returned one Prime Vendor row and five
# Sub Vendor rows.

SUB_VENDOR_WARNING = (
    "Count contracts by distinct contract ID, not by rows. A Sub Vendor row is a "
    "subcontract under the prime contract in prime_contract_id; its own amounts are in the "
    "sub_contract fields, and in the rows checked its prime amount fields read 0.00."
)
# checked 2026-12-11: every Sub Vendor row read in 13 requests carried 0.00 in
# prime_contract_current_amount and prime_contract_original_amount.

LATEST_VERSION_WARNING = (
    "Without a fiscal year, each contract appears once, in its latest registered version. "
    "The original amount is the amount when the contract was first registered, the current "
    "amount is its maximum after every registered amendment, and the version number counts "
    "its versions. Checkbook's interface does not list the amendments one by one."
)
# official: contracts.html, "If no year is provided in the search criteria, all years are
# considered and only the latest version of the contract will be displayed in the
# results." checked 2026-12-11: CTA185020147202731 returned version 12, original
# 2,997,000.00, current 7,147,194.63.

FISCAL_YEAR_WARNING = (
    "With a fiscal year, the rows are contracts registered in that city fiscal year (July 1 "
    "to June 30), as they stood that year. A contract registered in fiscal 2014 showed "
    "version 1 at its first amount for 2014, and version 12 without a fiscal year. A "
    "contract registered in fiscal 2022 did not appear for fiscal 2025, although it was "
    "amended later. Leave the fiscal year out for current amounts."
)
# official: ContractsUtil.php, checkbook_api_adjust_expense_contracts_params, sets
# registered_year_id to the requested year. checked 2026-12-11: CTA185020147202731 with
# fiscal_year 2014 returned version 1, 2,997,000.00; with 2017, no rows; CT185020221402086,
# registered 2021-08-16 and at version 130, returned no rows for fiscal_year 2025.

PENDING_WARNING = (
    "Pending rows are contracts and amendments submitted for registration that are not yet "
    "registered; original_modified says whether a row is an original contract or a "
    "modification, and each pending version can fill its own row. A pending contract ID "
    "can differ in form from the registered one, such as CTR85020221402086 pending and "
    "CT185020221402086 registered, so search a registered contract by its own ID."
)
# official: contracts.html, response columns for pending include original_modified, and
# "For pending contracts, the data is displayed for all versions of the contract." checked
# 2026-12-11: pending CTR85020221402086 (IPC RESILIENCY PARTNERS, current amount
# 1,410,699,113.08) and registered CT185020221402086 (same vendor and current amount).

AMOUNT_WARNING = (
    "The current amount is the most the contract allows, not money paid. Money paid to the "
    "prime vendor is in prime_vendor_spent_to_date, and to a subcontractor in "
    "sub_vendor_paid_to_date."
)
# official: contracts.json maps prime_contract_current_amount to prime_maximum_contract_amount
# and prime_vendor_spent_to_date to prime_rfed_amount.

COVERAGE_WARNING = (
    "These are contracts of citywide agencies. Contracts of other government entities, such "
    "as NYCEDC and NYCHA, are separate in Checkbook and not included. Registered contracts "
    "are those active since fiscal 2011."
)
# official: contracts.html lists Contracts_OGE and Contracts_NYCHA as other types of data;
# ContractsUtil.php sets is_active_eft_2011 for every status but pending.

VENDOR_CODE_WARNING = (
    "A vendor code matches the vendor as a prime vendor or as a subcontractor, so check "
    "vendor_record_type before you say the vendor held a contract."
)
# official: ContractsUtil.php, checkbook_api_adjust_expense_contracts_params, matches
# vendor_code against prime_vendor_code or sub_vendor_code.

VENDOR_NAME_WARNING = (
    "Checkbook's contract interface has no vendor name filter. OpenCivicQuery read the rows "
    "the other filters return and kept those whose vendor name contains the vendor_name "
    "words as whole words. On a Sub Vendor row the name checked is the subcontractor's, "
    "not the prime's. Checkbook records the name each contract version carried, so one "
    "company can appear under several spellings, "
    "such as & or AND, and a different company can share the words. Confirm which vendor "
    "the reporter means before you total amounts."
)
# checked 2026-12-11: status registered with a prime_vendor criterion returned error 1101,
# listing agency_code, vendor_code, contract_id, and others, without a vendor name. The
# Department of Design and Construction rows name LIRO PROGRAM & CONSTRUCTION MANAGEMENT, PC
# and LIRO PROGRAM AND CONSTRUCTION MANAGEMENT PE PC.

FRESHNESS_WARNING = (
    "Checkbook NYC's data interface reports no update time, so the date of this lookup is "
    "the only as-of date."
)

NO_MATCH_WARNING = (
    "No contract matched. Before you report that none exist, check the agency code, the "
    "vendor code or spelling, and the fiscal year, and try the other status."
)

_UNSAFE_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn"})


def _invalid(argument: str | None, message: str) -> SourceQueryError:
    return SourceQueryError(
        f"Invalid {argument or 'search'}",
        code="INVALID_QUERY_ARGUMENT",
        argument=argument,
        public_message=message,
    )


def _unavailable(reason: str, *, http_status: int | None = None) -> SourceQueryError:
    return SourceQueryError(
        f"{SOURCE_NAME}: {reason}",
        code="SOURCE_UNAVAILABLE",
        http_status=http_status,
        public_message=(
            "Checkbook NYC's data interface is not available right now "
            f"({reason}). Nothing was retried. Try again later, or ask the reporter to look "
            "the contract up on www.checkbooknyc.com."
        ),
    )


def _pattern(value: Any, argument: str, pattern: re.Pattern[str], message: str) -> str:
    text = value.strip() if isinstance(value, str) else None
    if text is None or not pattern.fullmatch(text):
        raise _invalid(argument, message)
    return text


def _vendor_words(value: Any) -> str:
    message = (
        f"Give vendor_name as {MIN_VENDOR_NAME_LENGTH} to {MAX_VENDOR_NAME_LENGTH} "
        "characters of plain text, such as Tutor Perini."
    )
    if not isinstance(value, str):
        raise _invalid("vendor_name", message)
    normalized = " ".join(value.split())
    if not MIN_VENDOR_NAME_LENGTH <= len(normalized) <= MAX_VENDOR_NAME_LENGTH or any(
        unicodedata.category(character) in _UNSAFE_CATEGORIES for character in normalized
    ):
        raise _invalid("vendor_name", message)
    return normalized


def _criterion(name: str, value: str) -> str:
    return (
        f"<criteria><name>{name}</name><type>value</type>"
        f"<value>{escape(value)}</value></criteria>"
    )


def request_body(
    *,
    status: str,
    category: str,
    fields: Sequence[str],
    offset: int,
    limit: int,
    fiscal_year: int | None = None,
    agency_code: str | None = None,
    vendor_code: str | None = None,
    contract_id: str | None = None,
) -> str:
    """The XML request body. Every value has passed a strict pattern and is escaped."""
    criteria = [_criterion("status", status), _criterion("category", category)]
    for name, value in (
        ("fiscal_year", None if fiscal_year is None else str(fiscal_year)),
        ("agency_code", agency_code),
        ("vendor_code", vendor_code),
        ("contract_id", contract_id),
    ):
        if value is not None:
            criteria.append(_criterion(name, value))
    columns = "".join(f"<column>{escape(field)}</column>" for field in fields)
    return (
        "<request><type_of_data>Contracts</type_of_data>"
        f"<records_from>{offset + 1}</records_from><max_records>{limit}</max_records>"
        f"<search_criteria>{''.join(criteria)}</search_criteria>"
        f"<response_columns>{columns}</response_columns></request>"
    )


def parse_response(content: bytes, fields: Sequence[str]) -> tuple[int, list[dict], list[str]]:
    """The record count, the rows with the requested fields, and fields some row lacked.

    A body that is not the interface's XML, such as an HTML page, means the source is
    unavailable. A failure status carries the interface's own reason.
    """
    lowered = content.lower()
    head = content.lstrip(b"\xef\xbb\xbf \t\r\n")[:200].lower()
    if not (head.startswith(b"<?xml") or head.startswith(b"<response")):
        raise _unavailable("it answered with a page instead of its XML")
    if b"<!doctype" in lowered or b"<!entity" in lowered:
        raise _unavailable("its XML carried a document or entity declaration")
    try:
        root = ET.fromstring(content)
    except (ET.ParseError, ValueError) as exc:
        raise _unavailable("it answered with unreadable XML") from exc
    if root.tag != "response":
        raise _unavailable("it answered with XML of another kind")
    result = (root.findtext("status/result") or "").strip()
    if result == "failure":
        reasons = " ".join(
            (message.findtext("description") or "").strip()
            for message in root.iterfind("status/messages/message")
        ).strip()
        raise SourceQueryError(
            f"{SOURCE_NAME} refused the request: {reasons}",
            code="QUERY_REJECTED",
            public_message=(
                f"Checkbook NYC refused the request: {reasons[:300]}"
                if reasons
                else "Checkbook NYC refused the request and gave no reason."
            ),
        )
    if result != "success":
        raise _unavailable("its XML gave no success or failure status")
    count_text = (root.findtext("result_records/record_count") or "").strip()
    if not count_text.isascii() or not count_text.isdigit():
        raise _unavailable("its XML gave no record count")
    rows: list[dict] = []
    missing: set[str] = set()
    for transaction in root.iterfind("result_records/contract_transactions/transaction"):
        values = {child.tag: (child.text or "").strip() for child in transaction}
        missing.update(field for field in fields if field not in values)
        rows.append({field: values.get(field) or None for field in fields})
    return int(count_text), rows, sorted(missing)


def _whole_words(name: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w){re.escape(name.casefold())}(?!\w)")


def _clean(name: Any) -> str | None:
    if not isinstance(name, str):
        return None
    collapsed = " ".join(name.split())
    return collapsed if collapsed and collapsed != "-" else None


def _row_vendor(row: dict, kind: str) -> str | None:
    """The vendor a row is about: on a Sub Vendor row the subcontractor, else the prime.

    A Sub Vendor row also carries the prime's name, but its amounts are the subcontract's,
    so matching it on the prime's name would credit subcontract dollars to the prime.
    """
    if kind == "prime" and row.get("vendor_record_type") == "Sub Vendor":
        return _clean(row.get("sub_vendor"))
    return _clean(row.get("prime_vendor"))


def _vendor_names(rows: Sequence[dict], kind: str) -> list[str]:
    """Distinct vendor names the rows are about, in order."""
    names: dict[str, None] = {}
    for row in rows:
        name = _row_vendor(row, kind)
        if name is not None:
            names.setdefault(name)
    return list(names)


class CheckbookNyc:
    """Search New York City contracts through Checkbook NYC's data interface."""

    host = CHECKBOOK_HOST

    def __init__(
        self, *, client: httpx.AsyncClient | None = None, pacing: LookupPacing = _PACING
    ) -> None:
        self._http = FixedHostClient(
            source_name=SOURCE_NAME, client=client, max_response_bytes=MAX_RESPONSE_BYTES
        )
        self._pacing = pacing

    def search_contracts(
        self,
        *,
        status: str = "registered",
        category: str = "expense",
        fiscal_year: int | None = None,
        agency_code: str | None = None,
        vendor_code: str | None = None,
        vendor_name: str | None = None,
        contract_id: str | None = None,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
    ) -> PreparedLookup:
        """Validate one search without touching the network and return it ready to run."""
        status = status.strip().lower() if isinstance(status, str) else status
        if status not in STATUSES:
            raise _invalid("status", "Choose status registered or pending.")
        category = category.strip().lower() if isinstance(category, str) else category
        if category not in CATEGORIES:
            raise _invalid("category", "Choose category expense, revenue, or all.")
        if fiscal_year is not None:
            if (
                isinstance(fiscal_year, bool)
                or not isinstance(fiscal_year, int)
                or not MIN_FISCAL_YEAR <= fiscal_year <= MAX_FISCAL_YEAR
            ):
                raise _invalid(
                    "fiscal_year",
                    "Give fiscal_year as a four-digit city fiscal year, such as 2026.",
                )
            if status == "pending":
                raise _invalid(
                    "fiscal_year",
                    "Pending contracts have no fiscal year filter. Leave fiscal_year out.",
                )
        agency = (
            None
            if agency_code is None
            else _pattern(
                agency_code,
                "agency_code",
                _AGENCY_CODE,
                "Give agency_code as the agency's three-digit Checkbook code, such as 850 for "
                "the Department of Design and Construction. It is the three digits after the "
                "document code at the start of a contract ID.",
            )
        )
        vendor = (
            None
            if vendor_code is None
            else _pattern(
                vendor_code,
                "vendor_code",
                _VENDOR_CODE,
                "Give vendor_code as the vendor's Checkbook code, up to 20 letters and digits, "
                "such as 0000631395.",
            )
        )
        contract = (
            None
            if contract_id is None
            else _pattern(
                contract_id.upper() if isinstance(contract_id, str) else contract_id,
                "contract_id",
                _CONTRACT_ID,
                "Give contract_id as the full Checkbook contract ID, letters and digits only, "
                "such as CT185020221402086.",
            )
        )
        name = None if vendor_name is None else _vendor_words(vendor_name)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
            raise _invalid("limit", f"Give limit as a whole number from 1 to {MAX_LIMIT}.")
        if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= MAX_OFFSET:
            raise _invalid("offset", f"Give offset as a whole number from 0 to {MAX_OFFSET}.")
        if agency is None and vendor is None and contract is None and fiscal_year is None:
            raise _invalid(
                None,
                "Give at least one of contract_id, agency_code, vendor_code, or fiscal_year. "
                "vendor_name only narrows the rows those filters return.",
            )

        kind = "pending" if status == "pending" else "revenue" if category == "revenue" else "prime"
        fields: tuple[str, ...] = {
            "prime": _PRIME_FIELDS,
            "revenue": _REVENUE_FIELDS,
            "pending": _PENDING_FIELDS,
        }[kind]
        if fiscal_year is not None:
            fields = (*fields, "year")
        id_field = "prime_contract_id" if kind == "prime" else "contract_id"
        vendor_fields = ("prime_vendor", "sub_vendor") if kind == "prime" else ("prime_vendor",)
        body = request_body(
            status=status,
            category=category,
            fields=fields,
            offset=offset,
            limit=VENDOR_NAME_SCAN_ROWS if name is not None else limit,
            fiscal_year=fiscal_year,
            agency_code=agency,
            vendor_code=vendor,
            contract_id=contract,
        )
        arguments = {
            "status": status,
            "category": category,
            "fiscal_year": fiscal_year,
            "agency_code": agency,
            "vendor_code": vendor,
            "vendor_name": name,
            "contract_id": contract,
            "limit": limit,
            "offset": offset,
        }

        async def run() -> Lookup:
            try:
                http_status, content = await self._http.send(
                    "POST",
                    _ENDPOINT,
                    content=body.encode(),
                    headers={
                        "Accept": "application/xml, text/xml",
                        "Content-Type": "application/xml",
                    },
                )
            except SourceUnreachable as exc:
                raise _unavailable("the connection failed") from exc
            except SourceResponseTooLarge as exc:
                raise _unavailable(
                    f"its answer was larger than the {MAX_RESPONSE_BYTES // (1024 * 1024)} MB "
                    "this server reads; narrow the filters"
                ) from exc
            if http_status != 200:
                raise _unavailable(f"HTTP {http_status}", http_status=http_status)
            total, read, missing = parse_response(content, fields)
            words = _whole_words(name) if name is not None else None
            # Keep rows in source order up to limit. A vendor name search reads more rows
            # than it returns, so when it fills limit it counts as having read only up to
            # the last row kept, and the next page starts right after that row.
            rows: list[dict] = []
            consumed = len(read)
            prefixed = no_id = other_vendor = 0
            for index, row in enumerate(read):
                if contract is not None and row.get(id_field) != contract:
                    if row.get(id_field) is None:
                        no_id += 1
                    else:
                        prefixed += 1
                    continue
                if words is not None and not (
                    (value := _row_vendor(row, kind)) is not None
                    and words.search(value.casefold())
                ):
                    other_vendor += 1
                    continue
                rows.append(row)
                if len(rows) == limit and index + 1 < len(read):
                    consumed = index + 1
                    break
            warnings: list[str] = []
            if prefixed:
                warnings.append(
                    "Checkbook matches contract_id as the start of an ID. OpenCivicQuery "
                    f"kept only exact matches and left out {prefixed} rows "
                    "whose ID only starts with it."
                )
            if no_id:
                warnings.append(f"Left out {no_id} rows that carried no contract ID.")
            if words is not None:
                warnings.append(VENDOR_NAME_WARNING)
                if other_vendor:
                    warnings.append(
                        f"Left out {other_vendor} of the {consumed - prefixed - no_id} rows "
                        f"checked, whose vendor names do not contain {name} as whole words."
                    )
            scanned_to = offset + consumed
            if not read and offset < total:
                raise _unavailable("it counted rows it did not return")
            more = scanned_to < total
            next_offset = scanned_to if more and scanned_to <= MAX_OFFSET else None
            if more:
                checks = [
                    check
                    for check, used in (("contract ID", contract), ("vendor name", words))
                    if used is not None
                ]
                passed = (
                    f", and {len(rows):,} of those passed the {' and '.join(checks)} check"
                    if checks
                    else ""
                )
                if consumed < len(read):
                    passed += f", where it stopped at the limit of {limit:,} rows"
                step = (
                    f"Call again with offset {next_offset} and the same filters for the next rows."
                    if next_offset is not None
                    else "The paging limit was reached. Narrow the filters."
                )
                warnings.insert(
                    0,
                    f"Partial result: Checkbook counts {total:,} rows for these filters. This "
                    f"call read rows {offset + 1:,} to {scanned_to:,}{passed}. {step}",
                )
            if offset:
                warnings.append(
                    f"This page skips the first {offset:,} rows. Checkbook orders rows by "
                    "contract ID and vendor type, which may not fix the place of every "
                    "subcontractor row, and the data can change between calls, so pages can "
                    "overlap or miss rows. Drop repeated rows before you total across pages."
                )
            if total and offset >= total:
                warnings.insert(
                    0, f"The offset {offset:,} is past the last of the {total:,} rows."
                )
            elif not rows and not more:
                warnings.insert(0, NO_MATCH_WARNING)
            if vendor is not None or words is not None:
                names = _vendor_names(rows, kind)
                if names:
                    listed = "; ".join(names[:MAX_NAMES_LISTED])
                    extra = len(names) - MAX_NAMES_LISTED
                    warnings.append(
                        f"The rows returned name {len(names)} distinct vendor "
                        f"{'name' if len(names) == 1 else 'names'}: {listed}"
                        + (f"; and {extra} more" if extra > 0 else "")
                        + ". Say which of them the figures cover."
                    )
            if vendor is not None and kind == "prime":
                warnings.append(VENDOR_CODE_WARNING)
            if kind == "prime":
                warnings.append(SUB_VENDOR_WARNING)
            if kind == "pending":
                warnings.append(PENDING_WARNING)
            elif fiscal_year is None:
                warnings.append(LATEST_VERSION_WARNING)
            else:
                warnings.append(FISCAL_YEAR_WARNING)
            if kind == "prime":
                warnings.append(AMOUNT_WARNING)
            warnings.append(COVERAGE_WARNING)
            if missing:
                warnings.insert(
                    0,
                    "Checkbook omitted these fields from one or more rows: "
                    f"{', '.join(missing)}.",
                )
            checked_fields = {id_field} if contract is not None else set()
            if words is not None:
                checked_fields.update(vendor_fields)
            filter_fields_missing = bool(checked_fields.intersection(missing))
            warnings.append(FRESHNESS_WARNING)
            completeness = Completeness.COMPLETE
            if more:
                completeness = Completeness.TRUNCATED
            elif filter_fields_missing:
                completeness = Completeness.LIMITED
            schema = {"fields": list(fields), "missing_fields": missing}
            label = {
                "prime": f"registered {category} contracts",
                "revenue": "registered revenue contracts",
                "pending": f"pending {category} contracts",
            }[kind]
            result = SourceQueryResult(
                dataset_id=f"contracts/{status}/{category}",
                dataset_name=f"Checkbook NYC: {label} of citywide agencies",
                domain=CHECKBOOK_HOST,
                source_url=SITE_URL,
                query=body,
                query_url=None,
                rows=rows,
                returned_row_count=len(rows),
                completeness=completeness,
                next_query_args={"offset": next_offset} if next_offset is not None else None,
                schema_sha256=hashlib.sha256(
                    json.dumps(schema, sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest(),
            )
            rules = [
                "Name Checkbook NYC, the New York City Comptroller's site, as the source, "
                "and give the contract ID beside every contract you describe.",
                "Count contracts by distinct contract ID, never by rows.",
            ]
            if vendor is not None or words is not None:
                rules.insert(
                    0,
                    "Before you total or attribute amounts, name the vendor names the "
                    "rows carry and confirm with the reporter which vendor is meant.",
                )
            return Lookup(result=result, row_grain=ROW_GRAIN[kind], warnings=warnings, rules=rules)

        return self._pacing.prepare(CHECKBOOK_HOST, arguments, run)

    async def close(self) -> None:
        await self._http.close()
