"""Checkbook NYC: New York City contracts and payments from the Comptroller's data interface.

The interface takes one XML request body by POST at https://www.checkbooknyc.com/api and
answers in XML. It needs no key. The host and path are fixed, so no caller can steer a
request elsewhere, and every value a caller gives passes a strict pattern and is escaped
before it enters the request body.

Interface reference, in the Comptroller's open-source repository:
https://github.com/NYCComptroller/Checkbook/blob/master/source/web/modules/custom/checkbook_api/src/HTMLDocumenation/contracts.html
and the request configuration it reads:
https://github.com/NYCComptroller/Checkbook/blob/master/source/web/modules/custom/checkbook_api/src/config/contracts.json
For payments, the same folders hold spending.html and spending.json.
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
TIMEOUT_SECONDS = 35.0
# A lookup gets UPSTREAM_DEADLINE_SECONDS (60, service.py) in all, and it can first wait up
# to LookupPacing.QUEUE_WAIT_SECONDS (20) in this host's queue. A request that starts after
# the longest wait and runs to 35 seconds still leaves 5 seconds to save the snapshot. The
# shared 30 seconds is too short: payment requests took up to 31 seconds on 2026-12-14.
# checked 2026-12-26: payment requests took 1.7 to 10.6 seconds, contract requests 0.4 to 2.8.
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
MIN_PAYEE_NAME_LENGTH = 3
MAX_PAYEE_NAME_LENGTH = 100
# official: spending.json, payee_name maxLength 100; spending.html: "The search will return
# all results that match the first three letters of the vendor name."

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
_PIN = re.compile(r"[A-Z0-9]{3,32}")
# official: contracts.json maps pin to prime_pin (registered) or tracking_number (pending)
# with no column type, so DataSetHandler.php compares it whole: an exact match. Checkbook's
# PINs are in capitals, so a PIN is sent in capitals. checked 2026-12-26: 85626W0045001
# returned CT185620268807164 at version 5, with that PIN; status pending accepted the
# criterion and returned no rows for it.
_PAYEE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 &.,'/-]*")
# Letters, digits, and the punctuation of company names only. official: spending.json,
# payee_name maps to vendor_name with column type "contains", which DataSetHandler.php turns
# into a regular expression that matches the value at the start of the name or after a space.
MAX_CAPITAL_PROJECT_LENGTH = 15
_CAPITAL_PROJECT = re.compile(r"[0-9]{3}[A-Z0-9 -]{0,12}")
# Three digits, then capitals, digits, spaces, and hyphens. official: spending.json,
# capital_project_code maps to reporting_code with column type "like", a match at the start of
# a code where % and _ are wildcards, and maxLength 15; spending.html gives the example 040A000
# and the sample codes 039LQD122TEL001 and 801QWESTC 002. checked 2026-12-26: codes such as
# 850SANDRESM1100, 826WWMGT-18 002, 846P-3PDHBRC505, and 841HBKBQE   019; the codes on the 591
# rows read in four searches (agency 841 and codes 846, 850SANDRESM1, and 826WWMGT-18 002) held
# no other characters.
# 850SANDRESM1 found 753 rows over all years in 11.8 seconds and 186 in fiscal 2025 in 2.9,
# under 16 distinct codes such as 850SANDRESM1100 and 850SANDRESM1CD2;
# 850 found 13,964 for fiscal 2025 in 3.4, and SANDRESM1, without the 850, found none.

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

PIN_NO_MATCH_WARNING = (
    "Checkbook matches a PIN exactly, and it may hold a contract's current version under the "
    "PIN with an amendment suffix such as A002, so a PIN that finds nothing does not show that "
    "no contract exists. To look without the PIN, search by agency_code with vendor_code or "
    "vendor_name."
)
# checked 2026-12-26: PIN 00226W0002001 returned no rows, and 00226W0002001A002 returned
# CT100220268801960 at version 12.

SPENDING_FIELDS = (
    "issue_date",
    "check_amount",
    "payee_name",
    "contract_id",
    "agency",
    "department",
    "budget_code",
    "expense_category",
    "expense_category_code",
    "spending_category",
    "capital_project",
    "document_id",
    "fiscal_year",
    "contract_purpose",
    "sub_vendor",
    "associated_prime_vendor",
    "sub_contract_reference_id",
)
# official: spending.json displayConfiguration.xml.elementsColumn and rowElements.
# checked 2026-12-26: CT105720258804024 returned all seventeen, sub_contract_reference_id
# empty.

SPENDING_ROW_GRAIN = (
    "One row is one line of a payment. A check or electronic funds transfer the city issued "
    "(sub_vendor No) can fill several rows, one per line, with the same document_id; its "
    "lines can name different contracts or budget codes, and two lines can look identical. A "
    "row with sub_vendor Yes is a payment to a subcontractor under the prime contractor in "
    "associated_prime_vendor."
)
# official: spending.json reads checkbook:spending_transactions_all and sorts by check_amount
# and then disbursement_line_item_id; SpendingUtil.php sets sub_vendor Yes where
# is_prime_or_sub is S, and No where it is P. checked 2026-12-26: payment
# 20260202426-1-DSB-EFT filled two rows of CT105720258804024 (43,275.00 and 37.50);
# 20250430987-1-DSB-EFT filled rows of two contracts; 20250532490-1-DSB-EFT filled two rows
# of 4,989.00 that matched in every field returned.

SPENDING_SUB_VENDOR_WARNING = (
    "Rows with sub_vendor Yes are payments to a subcontractor under the prime contractor in "
    "associated_prime_vendor; their capital_project, department, document_id, and "
    "expense_category read N/A. Total them apart from the city's own payments (sub_vendor "
    "No), and say which a figure covers."
)
# official: SpendingUtil.php, checkbook_api_adjustSpendingDataSetResults and
# checkbook_api_adjustSpendingSql, set those four fields to N/A on a sub vendor row.

SPENDING_ORDER_WARNING = (
    "Checkbook lists payments by amount, largest first, not by date. Sort by issue_date "
    "before you describe a sequence of payments."
)
# official: spending.json sortColumn -check_amount, -disbursement_line_item_id. checked
# 2026-12-26: agency 850 for fiscal 2025 returned 2,168,885.96, then 1,977,406.02 and
# 1,496,835.67; the second and third were subcontractor payments, whose capital_project,
# department, document_id, and expense_category read N/A.

PAYEE_NAME_WARNING = (
    "Checkbook matched payee_name without regard to capitals at the start of the payee's "
    "name or of a later word in it; letters inside a word find nothing. The payee name is the "
    "name on the payment, which can differ from the vendor name on the contract, so one "
    "company can appear under several names, and a different company can share a word. "
    "Confirm which payee the reporter means before you total amounts."
)
# official: DataSetHandler.php, column type "contains" (see _PAYEE_NAME). checked 2026-12-26,
# agency 057 and fiscal 2025: wingglee returned 28 rows of WINGGLEE LLC, and GLEE none.
# Agency 002 and fiscal 2025: PERFORMANCES returned 20 rows, under GREAT PERFORMANCES/
# ARTISTS AS WAITRESSES INC. and GREAT PERFORMANCES ARTISTS AS WAITRESSES INC; the contract
# under PIN 00226W0002001A002 names the vendor GREAT PERFORMANCES ARTISTS AS WAITRESSES INC.

SPENDING_COVERAGE_WARNING = (
    "These are payments of citywide agencies in every spending category, such as contracts, "
    "capital contracts, payroll, and trust and agency, which spending_category names for each "
    "row. Payments of other government entities, such as NYCEDC and NYCHA, are separate in "
    "Checkbook and not included."
)
# official: spending.html, spending_category: "For total spending, the user shall not include
# the script for spending category in the request xml", and type_of_data lists Spending_OGE
# and Spending_NYCHA apart from Spending.

SPENDING_NO_MATCH_WARNING = (
    "No payment matched. Before you report that none were made, check the contract ID, the "
    "start of the payee name, the agency code, the start of the capital project code, and the "
    "fiscal year."
)

CAPITAL_AGENCY_WARNING = (
    "Checkbook files a capital contract payment under the agency whose budget pays, which can "
    "differ from the agency that manages the project and from the agency digits in the "
    "contract ID, so an agency that manages projects for others, such as the Department of "
    "Design and Construction (850), can show no capital payments; find those by "
    "capital_project or contract_id."
)
# checked 2026-12-26, fiscal 2025: agency 850 had 15,440 payment rows and none in Capital
# Contracts. The 13,964 Capital Contracts rows whose capital_project starts with 850 were filed
# under other agencies, such as Correction, Citywide Administrative Services, Environmental
# Protection, and Parks, and 99 of the first 100 carried contract IDs that start with CT1850.
# capital_project was filled on 100 of 100 Capital Contracts rows in each of five searches and
# empty on contract, payroll, and other rows. Agency 841's first 200 rows for fiscal 2025
# included Capital Contracts rows whose codes start with 850, and 35 carried contract IDs that
# start with CT1850.

PROJECT_SPACES_WARNING = (
    "A capital project code can hold several spaces in a row, such as 841HBKBQE   019, and a "
    "code typed with one space there matches nothing; search again with the part before the "
    "spaces, such as 841HBKBQE."
)
# checked 2026-12-26: agency 841 for fiscal 2025 returned the codes 841HBKBQE   019 and
# 841BRC231F  001.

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
            "the record up on www.checkbooknyc.com."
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
    pin: str | None = None,
) -> str:
    """The XML request body. Every value has passed a strict pattern and is escaped."""
    return _request(
        "Contracts",
        (
            ("status", status),
            ("category", category),
            ("fiscal_year", None if fiscal_year is None else str(fiscal_year)),
            ("agency_code", agency_code),
            ("vendor_code", vendor_code),
            ("contract_id", contract_id),
            ("pin", pin),
        ),
        fields,
        offset,
        limit,
    )


def spending_request_body(
    *,
    fields: Sequence[str],
    offset: int,
    limit: int,
    fiscal_year: int | None = None,
    agency_code: str | None = None,
    contract_id: str | None = None,
    payee_name: str | None = None,
    capital_project_code: str | None = None,
) -> str:
    """The XML request body for payments. Every value has passed a strict pattern."""
    return _request(
        "Spending",
        (
            ("fiscal_year", None if fiscal_year is None else str(fiscal_year)),
            ("agency_code", agency_code),
            ("contract_id", contract_id),
            ("payee_name", payee_name),
            ("capital_project_code", capital_project_code),
        ),
        fields,
        offset,
        limit,
    )


def _request(
    type_of_data: str,
    criteria: Sequence[tuple[str, str | None]],
    fields: Sequence[str],
    offset: int,
    limit: int,
) -> str:
    given = "".join(_criterion(name, value) for name, value in criteria if value is not None)
    columns = "".join(f"<column>{escape(field)}</column>" for field in fields)
    return (
        f"<request><type_of_data>{type_of_data}</type_of_data>"
        f"<records_from>{offset + 1}</records_from><max_records>{limit}</max_records>"
        f"<search_criteria>{given}</search_criteria>"
        f"<response_columns>{columns}</response_columns></request>"
    )


def parse_response(
    content: bytes, fields: Sequence[str], rows_element: str = "contract_transactions"
) -> tuple[int, list[dict], list[str]]:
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
    for transaction in root.iterfind(f"result_records/{rows_element}/transaction"):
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
            source_name=SOURCE_NAME,
            client=client,
            max_response_bytes=MAX_RESPONSE_BYTES,
            timeout_seconds=TIMEOUT_SECONDS,
        )
        # Contract and payment lookups share this pacing, so the host sees one request at a
        # time from this process whichever tool sends it.
        self._pacing = pacing

    async def _send(self, body: str) -> bytes:
        """POST one request body and return the answer, or raise why it is unusable."""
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
        return content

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
        pin: str | None = None,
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
        procurement_id = (
            None
            if pin is None
            else _pattern(
                pin.upper() if isinstance(pin, str) else pin,
                "pin",
                _PIN,
                "Give pin as the contract's procurement ID (PIN) exactly as a notice or "
                "Checkbook gives it, letters and digits only, such as 85626W0045001.",
            )
        )
        name = None if vendor_name is None else _vendor_words(vendor_name)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
            raise _invalid("limit", f"Give limit as a whole number from 1 to {MAX_LIMIT}.")
        if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= MAX_OFFSET:
            raise _invalid("offset", f"Give offset as a whole number from 0 to {MAX_OFFSET}.")
        if (
            agency is None
            and vendor is None
            and contract is None
            and procurement_id is None
            and fiscal_year is None
        ):
            raise _invalid(
                None,
                "Give at least one of contract_id, pin, agency_code, vendor_code, or "
                "fiscal_year. vendor_name only narrows the rows those filters return.",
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
            pin=procurement_id,
        )
        arguments = {
            "status": status,
            "category": category,
            "fiscal_year": fiscal_year,
            "agency_code": agency,
            "vendor_code": vendor,
            "vendor_name": name,
            "contract_id": contract,
            "pin": procurement_id,
            "limit": limit,
            "offset": offset,
        }

        async def run() -> Lookup:
            total, read, missing = parse_response(await self._send(body), fields)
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
                if procurement_id is not None:
                    warnings.insert(1, PIN_NO_MATCH_WARNING)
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

    def search_spending(
        self,
        *,
        contract_id: str | None = None,
        payee_name: str | None = None,
        agency_code: str | None = None,
        capital_project: str | None = None,
        fiscal_year: int | None = None,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
    ) -> PreparedLookup:
        """Validate one payment search without touching the network; return it ready to run."""
        contract = (
            None
            if contract_id is None
            else _pattern(
                contract_id.upper() if isinstance(contract_id, str) else contract_id,
                "contract_id",
                _CONTRACT_ID,
                "Give contract_id as the full Checkbook contract ID, letters and digits only, "
                "such as CT105720258804024.",
            )
        )
        payee = None
        if payee_name is not None:
            payee = " ".join(payee_name.split()) if isinstance(payee_name, str) else ""
            if not (
                MIN_PAYEE_NAME_LENGTH <= len(payee) <= MAX_PAYEE_NAME_LENGTH
                and _PAYEE_NAME.fullmatch(payee)
            ):
                raise _invalid(
                    "payee_name",
                    f"Give payee_name as the first {MIN_PAYEE_NAME_LENGTH} to "
                    f"{MAX_PAYEE_NAME_LENGTH} characters of the payee's name, in letters, "
                    "digits, spaces, and & . , ' / -, such as WINGGLEE.",
                )
        agency = (
            None
            if agency_code is None
            else _pattern(
                agency_code,
                "agency_code",
                _AGENCY_CODE,
                "Give agency_code as the paying agency's three-digit Checkbook code, such as "
                "057 for the Fire Department.",
            )
        )
        project = (
            None
            if capital_project is None
            else _pattern(
                capital_project.upper() if isinstance(capital_project, str) else capital_project,
                "capital_project",
                _CAPITAL_PROJECT,
                f"Give capital_project as the start of a capital project code, up to "
                f"{MAX_CAPITAL_PROJECT_LENGTH} characters: three digits, then capitals, digits, "
                "spaces, and hyphens as the code has them, such as 850SANDRESM1.",
            )
        )
        if fiscal_year is not None and (
            isinstance(fiscal_year, bool)
            or not isinstance(fiscal_year, int)
            or not MIN_FISCAL_YEAR <= fiscal_year <= MAX_FISCAL_YEAR
        ):
            raise _invalid(
                "fiscal_year", "Give fiscal_year as a four-digit city fiscal year, such as 2026."
            )
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
            raise _invalid("limit", f"Give limit as a whole number from 1 to {MAX_LIMIT}.")
        if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= MAX_OFFSET:
            raise _invalid("offset", f"Give offset as a whole number from 0 to {MAX_OFFSET}.")
        if contract is None and payee is None and agency is None and project is None:
            raise _invalid(
                None,
                "Give at least one of contract_id, capital_project, payee_name, or agency_code. "
                "fiscal_year only narrows them.",
            )
        if contract is None and fiscal_year is None and (payee is not None or agency is not None):
            raise _invalid(
                "fiscal_year",
                "Give fiscal_year with payee_name or agency_code. Checkbook failed on a search "
                "by payee and agency over all years.",
            )
        # checked 2026-12-26: payee_name WINGGLEE and agency 057 with no fiscal year got HTTP
        # 503 after 16.6 seconds, and wingglee with agency 057 for fiscal 2025 answered in 6.4.
        # Over all years, capital_project 850 answered in 7.6 seconds with a count of 218,015,
        # 850SANDRESM1 in 11.8 with 753 rows, and 826WWMGT-18 002 in 7.5 with 5 rows from
        # fiscal 2021 to 2026.

        body = spending_request_body(
            fields=SPENDING_FIELDS,
            offset=offset,
            limit=limit,
            fiscal_year=fiscal_year,
            agency_code=agency,
            contract_id=contract,
            payee_name=payee,
            capital_project_code=project,
        )
        arguments = {
            "contract_id": contract,
            "payee_name": payee,
            "agency_code": agency,
            "capital_project": project,
            "fiscal_year": fiscal_year,
            "limit": limit,
            "offset": offset,
        }

        async def run() -> Lookup:
            total, read, missing = parse_response(
                await self._send(body), SPENDING_FIELDS, "spending_transactions"
            )
            if not read and offset < total:
                raise _unavailable(f"it counted {total:,} rows and returned none")
            # official: spending.json, contract_id maps to reference_document_number with column
            # type "like", a match at the start of an ID, as for contracts.
            rows: list[dict] = []
            prefixed = no_id = 0
            for row in read:
                if contract is not None and row.get("contract_id") != contract:
                    if row.get("contract_id") is None:
                        no_id += 1
                    else:
                        prefixed += 1
                    continue
                rows.append(row)
            scanned_to = offset + len(read)
            more = scanned_to < total
            next_offset = scanned_to if more and scanned_to <= MAX_OFFSET else None
            warnings: list[str] = []
            if more:
                step = (
                    f"Call again with offset {next_offset} and the same filters for the next rows."
                    if next_offset is not None
                    else "The paging limit was reached. Narrow the filters."
                )
                warnings.append(
                    f"Partial result: Checkbook counts {total:,} payment rows for these filters. "
                    f"This call read rows {offset + 1:,} to {scanned_to:,}. {step}"
                )
            if prefixed:
                warnings.append(
                    "Checkbook matches contract_id as the start of an ID. OpenCivicQuery kept "
                    f"only exact matches and left out {prefixed} rows whose ID only starts "
                    "with it."
                )
            if no_id:
                warnings.append(f"Left out {no_id} rows that carried no contract ID.")
            if offset:
                warnings.append(
                    f"This page skips the first {offset:,} rows. Checkbook orders rows by "
                    "amount and then by line, and the data can change between calls, so pages "
                    "can overlap or miss rows. Two lines of one payment can look identical, so "
                    "a repeated row is not proof of overlap."
                )
            if total and offset >= total:
                warnings.insert(0, f"The offset {offset:,} is past the last of the {total:,} rows.")
            elif not rows and not more:
                warnings.insert(0, SPENDING_NO_MATCH_WARNING)
                if project is not None and " " in project:
                    warnings.insert(1, PROJECT_SPACES_WARNING)
            if payee is not None:
                warnings.append(PAYEE_NAME_WARNING)
                names = list(
                    dict.fromkeys(
                        name
                        for name in (_clean(row.get("payee_name")) for row in rows)
                        if name is not None
                    )
                )
                if names:
                    listed = "; ".join(names[:MAX_NAMES_LISTED])
                    extra = len(names) - MAX_NAMES_LISTED
                    warnings.append(
                        f"The rows returned name {len(names)} distinct payee "
                        f"{'name' if len(names) == 1 else 'names'}: {listed}"
                        + (f"; and {extra} more" if extra > 0 else "")
                        + ". Say which of them the figures cover."
                    )
            if project is not None:
                codes = list(
                    dict.fromkeys(
                        code
                        for code in (row.get("capital_project") for row in rows)
                        if code is not None and code != "N/A"
                    )
                )
                note = (
                    "Checkbook matches capital_project as the start of a code, so it returns "
                    f"payment rows under every code that begins with {project}."
                )
                if codes:
                    listed = "; ".join(codes[:MAX_NAMES_LISTED])
                    extra = len(codes) - MAX_NAMES_LISTED
                    note += (
                        f" The rows returned carry {len(codes)} distinct "
                        f"{'code' if len(codes) == 1 else 'codes'}: {listed}"
                        + (f"; and {extra} more" if extra > 0 else "")
                        + ". Say which of them the figures cover."
                    )
                warnings.append(note)
            if agency is not None:
                warnings.append(CAPITAL_AGENCY_WARNING)
            if any(row.get("sub_vendor") == "Yes" for row in rows):
                warnings.append(SPENDING_SUB_VENDOR_WARNING)
            warnings += [SPENDING_ORDER_WARNING, SPENDING_COVERAGE_WARNING]
            if missing:
                warnings.insert(
                    0,
                    "Checkbook omitted these fields from one or more rows: "
                    f"{', '.join(missing)}.",
                )
            warnings.append(FRESHNESS_WARNING)
            completeness = Completeness.COMPLETE
            if more:
                completeness = Completeness.TRUNCATED
            elif contract is not None and "contract_id" in missing:
                completeness = Completeness.LIMITED
            schema = {"fields": list(SPENDING_FIELDS), "missing_fields": missing}
            result = SourceQueryResult(
                dataset_id="spending/citywide",
                dataset_name="Checkbook NYC: payments of citywide agencies",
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
                "Name Checkbook NYC, the New York City Comptroller's site, as the source, and "
                "give the contract ID and issue date beside every payment you describe.",
                "Count the city's payments by distinct document_id, never by rows, and total "
                "check_amount over every row, keeping rows that look identical.",
                "Say whether a total includes payments to subcontractors (sub_vendor Yes).",
            ]
            if payee is not None:
                rules.insert(
                    0,
                    "Before you total or attribute amounts, name the payee names the rows "
                    "carry and confirm with the reporter which payee is meant.",
                )
            return Lookup(
                result=result, row_grain=SPENDING_ROW_GRAIN, warnings=warnings, rules=rules
            )

        return self._pacing.prepare(CHECKBOOK_HOST, arguments, run)

    async def close(self) -> None:
        await self._http.close()
