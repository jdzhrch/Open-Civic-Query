"""LegiScan tools, against a fake API with invented records in LegiScan's documented shape.

No response here comes from LegiScan: every id, name, number, and text is made up, laid out
as the LegiScan API User Manual (2025-06-05) documents each operation.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from mcp import Client

from opencivicquery import mcp_server
from opencivicquery.audit import AuditLogger
from opencivicquery.config import RuntimeSettings
from opencivicquery.logging_redaction import install as install_log_redaction
from opencivicquery.models import Completeness, QueryResponse
from opencivicquery.sources import legiscan as legiscan_module
from opencivicquery.sources.base import Lookup, SourceError, SourceQueryError
from opencivicquery.sources.legiscan import (
    ATTRIBUTION,
    LICENSE_URL,
    MONTHLY_QUERY_LIMIT,
    LegiScan,
    _Cache,
    congress_number,
    validate_bill,
)

KEY = "TestKey4c1d2e3f4a5b6c7d8e9f0a1b2"
TODAY = date(2026, 12, 13)
US_SESSION = 9001
CA_SESSION = 9201
IN_SESSION = 9301


def pdf(pages: list[str | None]) -> bytes:
    """A small PDF with one line of text on each page; None makes a page without text."""
    objects: list[bytes] = []
    kids = " ".join(f"{4 + 2 * index} 0 R" for index in range(len(pages)))
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for index, text in enumerate(pages):
        objects.append(
            (
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * index} 0 R >>"
            ).encode()
        )
        if text is None:
            stream = b"0 0 m 100 100 l S"
        else:
            escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode()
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


def session(session_id: int, start: int, end: int, name: str, **flags: int) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "state_id": 52,
        "year_start": start,
        "year_end": end,
        "prefile": flags.get("prefile", 0),
        "sine_die": 0,
        "prior": flags.get("prior", 0),
        "special": flags.get("special", 0),
        "session_tag": "Regular Session",
        "session_title": f"{start}-{end} Session",
        "session_name": name,
        "dataset_hash": "0" * 32,
    }


def person(people_id: int, name: str, party: str, district: str) -> dict[str, Any]:
    return {
        "people_id": people_id,
        "person_hash": "abcd1234",
        "party_id": "1",
        "party": party,
        "role_id": 1,
        "role": "Rep",
        "name": name,
        "first_name": name.split()[0],
        "middle_name": "",
        "last_name": name.split()[-1],
        "suffix": "",
        "nickname": "",
        "district": district,
    }


def text_entry(doc_id: int, day: str, kind: str, type_id: int, mime: str, size: int) -> dict:
    return {
        "doc_id": doc_id,
        "date": day,
        "type": kind,
        "type_id": type_id,
        "mime": mime,
        "mime_id": {"text/html": 1, "application/pdf": 2, "application/msword": 4}[mime],
        "url": f"https://legiscan.com/US/text/HB1/id/{doc_id}",
        "state_link": f"https://www.congress.gov/example/{doc_id}.pdf",
        "text_size": size,
        "text_hash": "0" * 32,
    }


def vote(roll_call_id: int, day: str, desc: str, chamber: str, yea: int, nay: int) -> dict:
    return {
        "roll_call_id": roll_call_id,
        "date": day,
        "desc": desc,
        "yea": yea,
        "nay": nay,
        "nv": 0,
        "absent": 0,
        "total": yea + nay,
        "passed": 1,
        "chamber": chamber,
        "chamber_id": 1,
        "url": f"https://legiscan.com/US/rollcall/HB1/id/{roll_call_id}",
        "state_link": f"https://clerk.house.gov/example/{roll_call_id}",
    }


def us_bill(**changes: Any) -> dict[str, Any]:
    bill = {
        "bill_id": 7000001,
        "change_hash": "1" * 32,
        "session_id": US_SESSION,
        "session": session(US_SESSION, 2025, 2026, "119th Congress"),
        "url": "https://legiscan.com/US/bill/HB1/2025",
        "state_link": "https://www.congress.gov/bill/119th-congress/house-bill/1",
        "completed": 1,
        "status": 4,
        "status_date": "2025-07-04",
        "progress": [{"date": "2025-01-03", "event": 1}],
        "state": "US",
        "state_id": 52,
        "bill_number": "HB1",
        "bill_type": "B",
        "bill_type_id": "1",
        "body": "H",
        "body_id": 1,
        "current_body": "S",
        "current_body_id": 2,
        "title": "Example Infrastructure Act",
        "description": "To invent an example for tests.",
        "history": [
            {"date": "2025-01-03", "action": "Introduced in House", "chamber": "H"},
            {"date": "2025-07-04", "action": "Became Public Law", "chamber": "H"},
        ],
        "sponsors": [
            {
                **person(101, "Avery Example", "D", "HD-ZZ-1"),
                "sponsor_type_id": 1,
                "sponsor_order": 1,
                "committee_sponsor": 0,
                "committee_id": "0",
            },
            {
                **person(102, "Blake Sample", "R", "HD-ZZ-2"),
                "sponsor_type_id": 2,
                "sponsor_order": 2,
                "committee_sponsor": 0,
                "committee_id": "0",
            },
        ],
        "texts": [
            text_entry(5000001, "2025-01-03", "Introduced", 1, "application/pdf", 2000),
            text_entry(5000002, "2025-07-04", "Enrolled", 5, "text/html", 3000),
            text_entry(5000003, "2025-08-01", "Fiscal Note", 7, "application/pdf", 900),
        ],
        "votes": [
            vote(6000002, "2025-07-01", "Senate: On Passage", "S", 2, 1),
            vote(6000001, "2025-05-22", "House: On Passage", "H", 2, 1),
        ],
        "amendments": [],
        "supplements": [],
        "calendar": [],
    }
    bill.update(changes)
    return bill


def state_bill(state: str, session_id: int, bill_id: int, number: str, **changes: Any) -> dict:
    bill = {
        "bill_id": bill_id,
        "session_id": session_id,
        "state": state,
        "bill_number": number,
        "title": f"Example {state} bill",
        "description": "Invented for tests.",
        "url": f"https://legiscan.com/{state}/bill/{number}/2025",
        "state_link": f"https://legislature.example.gov/{state}/{number}",
        "status": 1,
        "status_date": "2025-02-01",
        "body": "A",
        "current_body": "A",
        "sponsors": [],
        "history": [],
        "votes": [],
        "texts": [
            {
                **text_entry(bill_id * 10, "2025-02-01", "Introduced", 1, "application/pdf", 900),
                "url": f"https://legiscan.com/{state}/text/{number}/id/{bill_id * 10}",
                "state_link": f"https://legislature.example.gov/{state}/{number}.pdf",
            }
        ],
    }
    bill.update(changes)
    return bill


HTML_DOCUMENT = (
    "<html><head><title>Hidden title</title><style>p {}</style></head><body>"
    "<p>SECTION 1. This Act may be cited as the Example Infrastructure Act.</p>"
    "<p>SEC. 2. Grants &amp; loans for invented roads.</p></body></html>"
)


class FakeLegiScan:
    """Answers each operation from invented records, and records every request."""

    def __init__(self) -> None:
        self.sent: list[httpx.Request] = []
        self.bills: dict[int, dict[str, Any]] = {
            7000001: us_bill(),
            7000002: us_bill(
                bill_id=7000002,
                bill_number="HR1",
                title="Example House resolution",
                votes=[],
                texts=[],
            ),
            6900001: us_bill(bill_id=6900001, session_id=8001, votes=[]),
            7100001: state_bill("CA", CA_SESSION, 7100001, "AB1"),
            7200001: state_bill("IN", IN_SESSION, 7200001, "SB0544"),
        }
        self.documents: dict[int, dict[str, Any]] = {
            5000001: self.document(5000001, "application/pdf", pdf(["Introduced text."])),
            5000002: self.document(5000002, "text/html", HTML_DOCUMENT.encode()),
            71000010: self.document(
                71000010, "application/pdf", pdf(["SECTION 1. California example.", "Page two."])
            ),
            72000010: self.document(72000010, "application/pdf", pdf(["Indiana example."])),
        }
        self.roll_calls = {
            6000001: [(101, 1, "Yea"), (102, 1, "Yea"), (103, 2, "Nay")],
            6000002: [(201, 1, "Yea"), (202, 1, "Yea"), (999, 2, "Nay")],
        }
        self.overrides: dict[str, Callable[[httpx.Request], httpx.Response]] = {}

    @staticmethod
    def document(doc_id: int, mime: str, data: bytes) -> dict[str, Any]:
        return {
            "doc_id": doc_id,
            "bill_id": 0,
            "date": "2025-07-04",
            "type": "Enrolled",
            "type_id": 5,
            "mime": mime,
            "mime_id": 1 if mime == "text/html" else 2,
            "text_size": len(data),
            "text_hash": "0" * 32,
            "doc": base64.b64encode(data).decode(),
        }

    def ops(self) -> list[str]:
        return [request.url.params["op"] for request in self.sent]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.sent.append(request)
        assert request.url.host == "api.legiscan.com"
        assert request.url.params["key"] == KEY
        op = request.url.params["op"]
        if op in self.overrides:
            return self.overrides[op](request)
        ident = int(request.url.params.get("id", "0"))
        if op == "getSessionList":
            state = request.url.params["state"]
            sessions = {
                "US": [
                    session(US_SESSION, 2025, 2026, "119th Congress"),
                    session(8001, 2023, 2024, "118th Congress", prior=1),
                    session(9101, 2027, 2028, "120th Congress", prefile=1),
                ],
                "CA": [
                    session(CA_SESSION, 2025, 2026, "2025-2026 Regular Session"),
                    session(9202, 2025, 2025, "2025 First Extraordinary Session", special=1),
                ],
                "IN": [session(IN_SESSION, 2025, 2025, "2025 Regular Session")],
            }[state]
            return httpx.Response(200, json={"status": "OK", "sessions": sessions})
        if op == "getMasterListRaw":
            numbers = {
                US_SESSION: [(7000001, "HB1"), (7000002, "HR1"), (7000003, "SB5")],
                8001: [(6900001, "HB1")],
                CA_SESSION: [(7100001, "AB1"), (7100002, "SB79")],
                IN_SESSION: [(7200001, "SB0544")],
            }[ident]
            listing: dict[str, Any] = {"session": {"session_id": ident}}
            for index, (bill_id, number) in enumerate(numbers):
                listing[str(index)] = {
                    "bill_id": bill_id,
                    "number": number,
                    "change_hash": "2" * 32,
                }
            return httpx.Response(200, json={"status": "OK", "masterlist": listing})
        if op == "getBill":
            return httpx.Response(200, json={"status": "OK", "bill": self.bills[ident]})
        if op == "getRollCall":
            votes = [
                {"people_id": pid, "vote_id": vid, "vote_text": text}
                for pid, vid, text in self.roll_calls[ident]
            ]
            record = {"roll_call_id": ident, "bill_id": 7000001, "votes": votes}
            return httpx.Response(200, json={"status": "OK", "roll_call": record})
        if op == "getSessionPeople":
            people = [
                person(101, "Avery Example", "D", "HD-ZZ-1"),
                person(102, "Blake Sample", "R", "HD-ZZ-2"),
                person(103, "Casey Model", "I", "HD-ZZ-3"),
                person(201, "Dana Mock", "D", "SD-ZZ"),
                person(202, "Emery Stub", "R", "SD-YY"),
            ]
            body = {"session": {"session_id": ident}, "people": people}
            return httpx.Response(200, json={"status": "OK", "sessionpeople": body})
        if op == "getBillText":
            return httpx.Response(200, json={"status": "OK", "text": self.documents[ident]})
        if op == "getSearch":
            results: dict[str, Any] = {
                "summary": {
                    "page": "1 of 3",
                    "range": "1 - 2",
                    "relevancy": "100% - 90%",
                    "count": 120,
                    "page_current": 1,
                    "page_total": 3,
                }
            }
            for index, (bill_id, number, title) in enumerate(
                [(7000001, "HB1", "Example Infrastructure Act"), (7000003, "SB5", "Example")]
            ):
                results[str(index)] = {
                    "relevance": 100 - index * 10,
                    "state": "US",
                    "bill_number": number,
                    "bill_id": bill_id,
                    "change_hash": "3" * 32,
                    "url": f"https://legiscan.com/US/bill/{number}/2025",
                    "text_url": f"https://legiscan.com/US/text/{number}/2025",
                    "research_url": f"https://legiscan.com/US/research/{number}/2025",
                    "last_action_date": "2025-07-04",
                    "last_action": "Became Public Law",
                    "title": title,
                }
            return httpx.Response(200, json={"status": "OK", "searchresult": results})
        raise AssertionError(f"unexpected op {op}")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make(fake: FakeLegiScan, clock: Clock | None = None, key: str | None = KEY) -> LegiScan:
    return LegiScan(
        api_key=key,
        client=httpx.AsyncClient(transport=httpx.MockTransport(fake)),
        clock=clock or Clock(),
        today=lambda: TODAY,
    )


async def run(prepared: Any) -> Lookup:
    return await prepared.run()


def everything(found: Lookup) -> str:
    return json.dumps(found.result.model_dump(mode="json")) + json.dumps(
        [found.warnings, found.rules, found.row_grain]
    )


def test_bill_numbers_follow_legiscan_and_congress() -> None:
    assert validate_bill("H.R. 1", "US") == ("H.R. 1", ("HB", 1, ""))
    assert validate_bill("hr1", "US")[1] == ("HB", 1, "")
    assert validate_bill("S. 5", "US")[1] == ("SB", 5, "")
    assert validate_bill("H.Res. 10", "US")[1] == ("HR", 10, "")
    assert validate_bill("H.J.Res. 7", "US")[1] == ("HJR", 7, "")
    assert validate_bill("S.Con.Res. 2", "US")[1] == ("SCR", 2, "")
    assert validate_bill("HB 1", "US")[1] == ("HB", 1, "")
    assert validate_bill("SB 544", "IN")[1] == validate_bill("sb0544", "IN")[1]
    assert validate_bill("HR 5", "PA")[1] == ("HR", 5, "")
    assert congress_number("HB1") == "H.R. 1"
    assert congress_number("SR12") == "S.Res. 12"
    assert congress_number("XB1") is None
    for bad, state in (("A 1", "US"), ("Bill one", "CA"), ("", "CA"), ("HB " + "1" * 30, "CA")):
        with pytest.raises(SourceQueryError) as caught:
            validate_bill(bad, state)
        assert caught.value.argument == "bill"


@pytest.mark.asyncio
async def test_a_congress_bill_carries_sponsors_votes_members_and_attribution() -> None:
    fake = FakeLegiScan()
    legiscan = make(fake)

    found = await run(legiscan.get_congress_bill(bill="H.R. 1"))

    assert fake.ops() == [
        "getSessionList",
        "getMasterListRaw",
        "getBill",
        "getSessionPeople",
        "getRollCall",
        "getRollCall",
    ]
    row = found.result.rows[0]
    assert row["number"] == "H.R. 1" and row["legiscan_number"] == "HB1"
    assert row["session"] == "2025-2026 Session (119th Congress)"
    assert row["status"] == "Passed"
    assert row["origin_chamber"] == "House" and row["current_chamber"] == "Senate"
    assert [s["sponsor_type"] for s in row["sponsors"]] == ["Primary Sponsor", "Co-Sponsor"]
    assert row["official_url"] == "https://www.congress.gov/bill/119th-congress/house-bill/1"
    assert [v["roll_call_id"] for v in row["votes"]] == [6000001, 6000002]
    house = row["votes"][0]
    assert house["chamber"] == "House" and house["passed"] is True
    assert [(m["name"], m["vote"]) for m in house["members"]] == [
        ("Avery Example", "Yea"),
        ("Blake Sample", "Yea"),
        ("Casey Model", "Nay"),
    ]
    assert row["votes"][1]["members"][2] == {
        "name": None,
        "party": None,
        "district": None,
        "vote": "Nay",
        "people_id": 999,
    }
    assert found.result.completeness == Completeness.COMPLETE
    assert found.result.query_url is None
    assert "key" not in found.result.query
    assert found.result.query.startswith("https://api.legiscan.com/?op=getBill&id=7000001")
    text = "\n".join(found.warnings)
    assert f"{ATTRIBUTION} ({LICENSE_URL})" in text
    assert "Congress is the source of record" in text
    assert "This lookup spent 6 LegiScan queries" in text
    assert f"{MONTHLY_QUERY_LIMIT:,} a month" in text
    assert "1 member vote is not tied" in text
    assert "newest regular session that has begun" in text
    assert ATTRIBUTION in found.rules[-1] and LICENSE_URL in found.rules[-1]
    assert KEY not in everything(found)

    again = await run(legiscan.get_congress_bill(bill="HR 1"))
    assert len(fake.sent) == 6
    assert "This lookup spent 0 LegiScan queries" in "\n".join(again.warnings)
    await legiscan.close()


@pytest.mark.asyncio
async def test_a_house_resolution_is_not_the_house_bill_of_the_same_number() -> None:
    fake = FakeLegiScan()
    legiscan = make(fake)

    found = await run(legiscan.get_congress_bill(bill="H.Res. 1"))

    row = found.result.rows[0]
    assert row["number"] == "H.Res. 1" and row["legiscan_bill_id"] == 7000002
    assert "LegiScan holds no roll call for this bill." in found.warnings
    assert "getRollCall" not in fake.ops() and "getSessionPeople" not in fake.ops()
    await legiscan.close()


@pytest.mark.asyncio
async def test_member_votes_past_the_cap_leave_the_earliest_roll_calls_with_tallies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(legiscan_module, "MAX_MEMBER_VOTES", 4)
    fake = FakeLegiScan()
    legiscan = make(fake)

    found = await run(legiscan.get_congress_bill(bill="H.R. 1"))

    house, senate = found.result.rows[0]["votes"]
    assert house["members"] is None and house["yea"] == 2
    assert len(senate["members"]) == 3
    assert fake.ops().count("getRollCall") == 1
    assert found.result.completeness == Completeness.TRUNCATED
    assert found.warnings[0].startswith("PARTIAL: this bill has more member votes")
    await legiscan.close()


@pytest.mark.asyncio
async def test_a_search_of_congress_names_bills_as_congress_does() -> None:
    fake = FakeLegiScan()
    legiscan = make(fake)

    found = await run(legiscan.search_congress_bills(text="  example   roads "))

    assert fake.ops() == ["getSessionList", "getSearch"]
    sent = fake.sent[-1].url.params
    assert sent["id"] == str(US_SESSION) and sent["query"] == "example roads"
    rows = found.result.rows
    assert [(r["number"], r["legiscan_number"]) for r in rows] == [
        ("H.R. 1", "HB1"),
        ("S. 5", "SB5"),
    ]
    assert found.result.completeness == Completeness.TRUNCATED
    assert found.warnings[0].startswith("PARTIAL: LegiScan counts 120 matching bills")
    assert "key" not in found.result.query
    assert KEY not in everything(found)
    await run(legiscan.search_congress_bills(text="example roads"))
    assert len(fake.sent) == 2
    await legiscan.close()


@pytest.mark.asyncio
async def test_a_year_picks_the_session_that_covers_it() -> None:
    fake = FakeLegiScan()
    legiscan = make(fake)

    found = await run(legiscan.get_congress_bill(bill="H.R. 1", year=2024))

    assert found.result.rows[0]["legiscan_bill_id"] == 6900001
    assert found.result.rows[0]["session"] == "2023-2024 Session (118th Congress)"
    assert fake.sent[1].url.params["id"] == "8001"
    assert "the regular session that covers 2024" in "\n".join(found.warnings)
    with pytest.raises(SourceQueryError) as caught:
        await run(legiscan.get_congress_bill(bill="H.R. 1", year=2001))
    assert caught.value.argument == "year"
    assert "from 2023 to 2028" in caught.value.public_message
    await legiscan.close()


@pytest.mark.asyncio
async def test_a_state_year_prefers_the_regular_session_and_names_the_special_one() -> None:
    fake = FakeLegiScan()
    legiscan = make(fake)

    found = await run(legiscan.get_bill_text(state="ca", bill="AB 1", year=2025))

    note = next(w for w in found.warnings if w.startswith("This answer reads"))
    assert f"session_id {CA_SESSION}" in note
    assert "2025 First Extraordinary Session" in note
    await legiscan.close()


@pytest.mark.asyncio
async def test_a_bill_not_in_the_master_list_is_not_found_without_reading_a_bill() -> None:
    fake = FakeLegiScan()
    legiscan = make(fake)

    with pytest.raises(SourceQueryError) as caught:
        await run(legiscan.get_congress_bill(bill="H.R. 99999"))

    error = caught.value
    assert error.code == "NOT_FOUND" and error.argument == "bill"
    assert "LegiScan lists no Congress bill H.R. 99999" in error.public_message
    assert "H.R., H.Res., S." in error.public_message
    assert "This lookup spent 2 LegiScan queries" in error.public_message
    assert fake.ops() == ["getSessionList", "getMasterListRaw"]
    await legiscan.close()


@pytest.mark.asyncio
async def test_the_newest_text_is_read_and_a_fiscal_note_is_not_a_version() -> None:
    fake = FakeLegiScan()
    legiscan = make(fake)

    found = await run(legiscan.get_bill_text(state="US", bill="H.R. 1"))

    row = found.result.rows[0]
    assert fake.sent[-1].url.params["op"] == "getBillText"
    assert fake.sent[-1].url.params["id"] == "5000002"
    assert row["text_type"] == "Enrolled" and row["text_date"] == "2025-07-04"
    assert row["text"] == (
        "SECTION 1. This Act may be cited as the Example Infrastructure Act.\n"
        "SEC. 2. Grants & loans for invented roads."
    )
    assert row["text_cut"] is False and row["text_unread_reason"] is None
    assert row["official_url"] == "https://www.congress.gov/example/5000002.pdf"
    assert row["legiscan_url"] == "https://legiscan.com/US/text/HB1/id/5000002"
    assert found.result.completeness == Completeness.COMPLETE
    assert legiscan_module.TEXT_FORMAT_WARNING in found.warnings
    assert legiscan_module.TEXT_RULE in found.rules
    assert KEY not in everything(found)
    await legiscan.close()


@pytest.mark.asyncio
async def test_a_state_pdf_text_is_extracted_and_numbers_match_without_zeros() -> None:
    fake = FakeLegiScan()
    legiscan = make(fake)

    california = await run(legiscan.get_bill_text(state="CA", bill="ab 1"))
    indiana = await run(legiscan.get_bill_text(state="IN", bill="SB 544"))

    assert california.result.rows[0]["text"] == "SECTION 1. California example.\nPage two."
    assert california.result.rows[0]["number"] == "AB1"
    assert "the California Legislature's own records" in "\n".join(california.warnings)
    assert indiana.result.rows[0]["legiscan_number"] == "SB0544"
    assert indiana.result.rows[0]["text"] == "Indiana example."
    await legiscan.close()


@pytest.mark.asyncio
async def test_a_long_text_is_cut_and_says_how_much_it_holds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(legiscan_module, "MAX_TEXT", 40)
    fake = FakeLegiScan()
    fake.documents[71000010] = fake.document(
        71000010, "application/pdf", pdf([f"Page {n} holds some words." for n in range(1, 9)])
    )
    legiscan = make(fake)

    found = await run(legiscan.get_bill_text(state="CA", bill="AB 1"))

    row = found.result.rows[0]
    assert row["text_cut"] is True
    assert row["text"].startswith("Page 1 holds some words.")
    assert len(row["text"]) <= 40
    assert found.result.completeness == Completeness.TRUNCATED
    assert found.warnings[0].startswith("PARTIAL: the text is longer than one answer holds")
    assert "from 2 of the PDF's 8 pages" in found.warnings[0]
    await legiscan.close()


@pytest.mark.parametrize(
    ("document", "reason"),
    [
        (pdf([None, None]), "no text that can be extracted"),
        (b"%PDF-1.4 damaged", "could not be read as text"),
        (b"<html><body><script>x()</script></body></html>", "HTML document holds no text"),
    ],
)
@pytest.mark.asyncio
async def test_an_unreadable_document_comes_with_links_and_the_reason(
    document: bytes, reason: str
) -> None:
    fake = FakeLegiScan()
    mime = "text/html" if document.startswith(b"<html") else "application/pdf"
    fake.documents[71000010] = fake.document(71000010, mime, document)
    legiscan = make(fake)

    found = await run(legiscan.get_bill_text(state="CA", bill="AB 1"))

    row = found.result.rows[0]
    assert row["text"] is None and reason in row["text_unread_reason"]
    assert row["official_url"] == "https://legislature.example.gov/CA/AB1.pdf"
    assert found.result.completeness == Completeness.TRUNCATED
    assert found.rules[0] == legiscan_module.NO_TEXT_RULE
    assert any(w.startswith("This answer holds no bill text:") for w in found.warnings)
    await legiscan.close()


@pytest.mark.asyncio
async def test_a_word_or_oversized_text_is_not_fetched() -> None:
    fake = FakeLegiScan()
    word = text_entry(71000011, "2025-03-01", "Amended", 3, "application/msword", 900)
    fake.bills[7100001]["texts"].append(word)
    legiscan = make(fake)

    found = await run(legiscan.get_bill_text(state="CA", bill="AB 1"))

    assert "getBillText" not in fake.ops()
    assert "application/msword" in found.result.rows[0]["text_unread_reason"]

    fake.bills[7100001]["texts"] = [
        text_entry(71000012, "2025-03-01", "Amended", 3, "application/pdf", 40 * 1024 * 1024)
    ]
    legiscan = make(fake)
    found = await run(legiscan.get_bill_text(state="CA", bill="AB 1"))
    assert "getBillText" not in fake.ops()
    assert "40 MB" in found.result.rows[0]["text_unread_reason"]
    await legiscan.close()


@pytest.mark.asyncio
async def test_a_bill_without_text_says_so_and_is_complete() -> None:
    fake = FakeLegiScan()
    legiscan = make(fake)

    found = await run(legiscan.get_bill_text(state="US", bill="H.Res. 1"))

    row = found.result.rows[0]
    assert row["text"] is None and row["text_type"] is None
    assert row["text_unread_reason"] == "LegiScan lists no text for this bill."
    assert found.result.completeness == Completeness.COMPLETE
    assert any(w.startswith("LegiScan lists no text for this bill yet") for w in found.warnings)
    await legiscan.close()


@pytest.mark.asyncio
async def test_bad_arguments_are_refused_before_any_request() -> None:
    fake = FakeLegiScan()
    legiscan = make(fake)

    for call, argument in (
        (lambda: legiscan.get_bill_text(state="XX", bill="AB 1"), "state"),
        (lambda: legiscan.get_bill_text(state="CA", bill="1"), "bill"),
        (lambda: legiscan.get_congress_bill(bill="AB 1"), "bill"),
        (lambda: legiscan.get_congress_bill(bill="H.R. 1", year=1800), "year"),
        (lambda: legiscan.get_congress_bill(bill="H.R. 1", year=True), "year"),
        (lambda: legiscan.search_congress_bills(text="   "), "text"),
        (lambda: legiscan.search_congress_bills(text="a‮b"), "text"),
    ):
        with pytest.raises(SourceQueryError) as caught:
            call()
        assert caught.value.argument == argument
    assert fake.sent == []
    await legiscan.close()


@pytest.mark.parametrize(
    "key", [None, "", "  ", "abc def", "abc&op=getBill", "Short123", "A1b2C3d4E5f6G7h8&x"]
)
def test_a_missing_or_malformed_key_is_never_sent(key: str | None) -> None:
    fake = FakeLegiScan()
    legiscan = make(fake, key=key)

    with pytest.raises(SourceQueryError) as caught:
        legiscan.get_congress_bill(bill="H.R. 1")

    assert caught.value.code == "SOURCE_NOT_CONFIGURED"
    assert fake.sent == []
    if key and key.strip():
        assert key.strip() not in caught.value.public_message


@pytest.mark.parametrize(
    ("response", "code"),
    [
        (
            httpx.Response(
                200,
                json={"status": "ERROR", "alert": {"message": "Query limit exceeded for key"}},
            ),
            "SOURCE_RATE_LIMITED",
        ),
        (httpx.Response(429, text="Too Many Requests"), "SOURCE_RATE_LIMITED"),
        (
            httpx.Response(
                200, json={"status": "ERROR", "alert": {"message": f"Unknown key {KEY}"}}
            ),
            "QUERY_REJECTED",
        ),
        (
            httpx.Response(
                200,
                json={"status": "ERROR", "alert": {"message": f"Unknown key {KEY.lower()}"}},
            ),
            "QUERY_REJECTED",
        ),
        (
            httpx.Response(
                200,
                json={"status": "ERROR", "alert": {"message": f"Unknown key {KEY.upper()}"}},
            ),
            "QUERY_REJECTED",
        ),
        (
            httpx.Response(
                200,
                json={
                    "status": "ERROR",
                    "alert": {"message": "Search query exceeds maximum length"},
                },
            ),
            "QUERY_REJECTED",
        ),
        (httpx.Response(503, text=f"down for {KEY}"), "SOURCE_UNAVAILABLE"),
    ],
)
@pytest.mark.asyncio
async def test_refusals_name_the_limit_or_the_reason_without_the_key(
    response: httpx.Response, code: str
) -> None:
    fake = FakeLegiScan()
    fake.overrides["getSessionList"] = lambda request: response
    legiscan = make(fake)

    with pytest.raises(SourceQueryError) as caught:
        await run(legiscan.get_bill_text(state="CA", bill="AB 1"))

    error = caught.value
    assert error.code == code
    if code == "SOURCE_RATE_LIMITED":
        assert f"{MONTHLY_QUERY_LIMIT:,} queries a month" in error.public_message
    if code == "QUERY_REJECTED":
        assert error.public_message.startswith("LegiScan refused the request: ")
        assert error.public_message.endswith(
            "This lookup spent 1 LegiScan query of the key's monthly allowance before it stopped."
        )
    if response.status_code == 429:
        assert "Wait a minute" in error.public_message
    text = str(error) + json.dumps(error.tool_error()) + repr(error)
    assert KEY.lower() not in text.lower()
    await legiscan.close()


@pytest.mark.asyncio
async def test_a_network_failure_carries_neither_the_key_nor_the_http_error() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}", request=request)

    fake = FakeLegiScan()
    fake.overrides["getSessionList"] = broken
    legiscan = make(fake)

    with pytest.raises(SourceError) as caught:
        await run(legiscan.search_congress_bills(text="roads"))

    error = caught.value
    assert KEY not in str(error) and KEY not in repr(error)
    assert error.__cause__ is None and error.__context__ is None
    await legiscan.close()


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"doc": "not base64 at all!"}, "sent the document damaged"),
        ({"doc": None}, "answered without the document"),
        ({"doc_id": 1}, "answered with another document"),
    ],
)
@pytest.mark.asyncio
async def test_a_damaged_answer_for_a_document_comes_with_links_and_the_reason(
    change: dict[str, Any], reason: str
) -> None:
    fake = FakeLegiScan()
    fake.documents[71000010] = {**fake.documents[71000010], **change}
    legiscan = make(fake)

    found = await run(legiscan.get_bill_text(state="CA", bill="AB 1"))

    row = found.result.rows[0]
    assert row["text"] is None and reason in row["text_unread_reason"]
    assert row["official_url"] == "https://legislature.example.gov/CA/AB1.pdf"
    assert found.result.completeness == Completeness.TRUNCATED
    await legiscan.close()


@pytest.mark.asyncio
async def test_an_answer_past_the_size_cap_comes_with_links_and_counts_its_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(legiscan_module, "MAX_RESPONSE_BYTES", 2_000)
    fake = FakeLegiScan()
    fake.documents[71000010] = fake.document(71000010, "application/pdf", pdf(["x" * 3_000]))
    legiscan = make(fake)

    found = await run(legiscan.get_bill_text(state="CA", bill="AB 1"))

    assert "larger than the 16 MB" in found.result.rows[0]["text_unread_reason"]
    assert "This lookup spent 4 LegiScan queries" in "\n".join(found.warnings)
    await legiscan.close()


@pytest.mark.asyncio
async def test_a_readable_copy_wins_among_copies_of_the_newest_date() -> None:
    fake = FakeLegiScan()
    html = text_entry(71000011, "2025-03-01", "Amended", 3, "text/html", 900)
    word = text_entry(71000012, "2025-03-01", "Amended", 3, "application/msword", 900)
    fake.bills[7100001]["texts"] += [html, word]
    fake.documents[71000011] = fake.document(71000011, "text/html", b"<p>Amended text.</p>")
    legiscan = make(fake)

    found = await run(legiscan.get_bill_text(state="CA", bill="AB 1"))

    assert found.result.rows[0]["text"] == "Amended text."
    assert fake.sent[-1].url.params["id"] == "71000011"
    await legiscan.close()


@pytest.mark.asyncio
async def test_roll_calls_without_totals_still_stop_at_the_cap() -> None:
    fake = FakeLegiScan()
    votes = [
        {**vote(6000100 + n, f"2025-06-{n + 1:02d}", "Senate: Amendment", "S", 0, 0), "total": 0}
        for n in range(20)
    ]
    fake.bills[7000001]["votes"] = votes
    fake.roll_calls.update({6000100 + n: [(201, 1, "Yea")] for n in range(20)})
    legiscan = make(fake)

    found = await run(legiscan.get_congress_bill(bill="H.R. 1"))

    assert fake.ops().count("getRollCall") == 1
    assert found.result.completeness == Completeness.TRUNCATED
    await legiscan.close()


@pytest.mark.asyncio
async def test_a_failure_after_spending_says_how_many_queries_it_spent() -> None:
    fake = FakeLegiScan()
    fake.bills[7000001] = us_bill(bill_id=7000099)
    legiscan = make(fake)

    with pytest.raises(SourceQueryError) as caught:
        await run(legiscan.get_congress_bill(bill="H.R. 1"))

    assert caught.value.code == "SOURCE_ERROR"
    assert "This lookup spent 3 LegiScan queries" in caught.value.public_message
    await legiscan.close()


@pytest.mark.asyncio
async def test_a_read_outlives_a_lookup_that_ran_out_of_time_and_blocks_no_other() -> None:
    fake = FakeLegiScan()
    gate = asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response:
        await gate.wait()
        document = fake.documents[int(request.url.params["id"])]
        return httpx.Response(200, json={"status": "OK", "text": document})

    fake.overrides["getBillText"] = slow
    legiscan = make(fake)

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(run(legiscan.get_bill_text(state="CA", bill="AB 1")), 0.05)
    other = await asyncio.wait_for(run(legiscan.search_congress_bills(text="roads")), 1)
    gate.set()
    found = await run(legiscan.get_bill_text(state="CA", bill="AB 1"))

    assert other.result.rows
    assert found.result.rows[0]["text"] == "SECTION 1. California example.\nPage two."
    assert fake.ops().count("getBillText") == 1
    assert "This lookup spent 0 LegiScan queries" in "\n".join(found.warnings)
    await legiscan.close()


@pytest.mark.asyncio
async def test_each_answer_is_kept_for_its_refresh_time() -> None:
    fake = FakeLegiScan()
    clock = Clock()
    legiscan = make(fake, clock)

    await run(legiscan.get_bill_text(state="CA", bill="AB 1"))
    assert fake.ops() == ["getSessionList", "getMasterListRaw", "getBill", "getBillText"]

    clock.now += 3600
    await run(legiscan.get_bill_text(state="CA", bill="AB 1"))
    assert fake.ops()[4:] == ["getMasterListRaw"]

    clock.now += 2 * 3600
    await run(legiscan.get_bill_text(state="CA", bill="AB 1"))
    assert fake.ops()[5:] == ["getMasterListRaw", "getBill"]

    clock.now += 24 * 3600
    await run(legiscan.get_bill_text(state="CA", bill="AB 1"))
    assert fake.ops()[7:] == ["getSessionList", "getMasterListRaw", "getBill"]
    await legiscan.close()


@pytest.mark.asyncio
async def test_two_lookups_at_once_spend_one_query_for_what_they_share() -> None:
    fake = FakeLegiScan()
    legiscan = make(fake)

    await asyncio.gather(
        run(legiscan.get_bill_text(state="CA", bill="AB 1")),
        run(legiscan.get_bill_text(state="CA", bill="AB 1")),
    )

    assert fake.ops() == ["getSessionList", "getMasterListRaw", "getBill", "getBillText"]
    await legiscan.close()


def test_the_cache_keeps_its_newest_entries_and_drops_expired_ones() -> None:
    cache = _Cache(2, 10.0)
    cache.put("a", 1, 0.0)
    cache.put("b", 2, 0.0)
    assert cache.get("a", 1.0) == 1
    cache.put("c", 3, 1.0)
    assert cache.get("b", 1.0) is None
    assert cache.get("a", 1.0) == 1 and cache.get("c", 1.0) == 3
    assert cache.get("a", 10.0) is None
    forever = _Cache(1, None)
    forever.put("x", 1, 0.0)
    assert forever.get("x", 1e12) == 1


@pytest.mark.asyncio
async def test_the_tools_keep_the_key_out_of_answers_snapshots_audits_and_logs(
    monkeypatch: pytest.MonkeyPatch,
    write_deployment: Callable[..., Path],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = FakeLegiScan()
    api_client = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    monkeypatch.setattr(
        mcp_server,
        "LegiScan",
        lambda **kwargs: LegiScan(client=api_client, today=lambda: TODAY, **kwargs),
    )
    audit_name = f"test-legiscan-audit-{tmp_path.name}"
    monkeypatch.setattr(
        mcp_server, "AuditLogger", lambda stream=None: AuditLogger(logging.getLogger(audit_name))
    )
    settings = RuntimeSettings(
        config_path=write_deployment(),
        snapshot_backend="local",
        snapshot_path=tmp_path / "snapshots",
        tools=("search_congress_bills", "get_congress_bill", "get_bill_text", "get_snapshot"),
        legiscan_api_key=KEY,
    )
    caplog.set_level(logging.DEBUG)
    # main() installs the redaction before the first request; this test does the same.
    install_log_redaction()
    server = mcp_server.create_server(settings)
    question = {"reporter_question": "What does the example act say?"}
    try:
        async with Client(server, mode="legacy") as client:
            listed = {tool.name for tool in (await client.list_tools()).tools}
            results = [
                await client.call_tool("search_congress_bills", {"text": "roads", **question}),
                await client.call_tool("get_congress_bill", {"bill": "H.R. 1", **question}),
                await client.call_tool(
                    "get_bill_text", {"state": "US", "bill": "H.R. 1", **question}
                ),
                await client.call_tool("get_congress_bill", {"bill": "H.R. 404", **question}),
            ]
    finally:
        await api_client.aclose()

    assert listed == set(settings.tools)
    assert [result.is_error for result in results] == [False, False, False, True]
    for result in results[:3]:
        QueryResponse.model_validate(result.structured_content)
        assert result.structured_content["snapshot"]["uri"]
    assert results[3].structured_content["error"]["code"] == "NOT_FOUND"
    assert any("api.legiscan.com" in record.getMessage() for record in caplog.records)
    text = json.dumps([result.structured_content for result in results]) + caplog.text
    text += "".join(record.getMessage() for record in caplog.records)
    text += "".join(path.read_text() for path in (tmp_path / "snapshots").rglob("*.json"))
    assert KEY not in text
    events = [
        json.loads(record.getMessage()) for record in caplog.records if record.name == audit_name
    ]
    assert [event["action"] for event in events] == [
        "search_congress_bills",
        "get_congress_bill",
        "get_bill_text",
        "get_congress_bill",
    ]
    assert all(request.url.params["key"] == KEY for request in fake.sent)
