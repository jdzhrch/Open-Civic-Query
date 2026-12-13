"""Open States API v3: bills, sponsors, actions, and votes of state legislatures.

Open States compiles legislative records from each legislature's own data for the 50
states, the District of Columbia, and Puerto Rico, and serves them at v3.openstates.org.
The API needs a key. The key travels only in the X-API-KEY header, never in a URL, and
nothing this module returns or raises carries it. The host is fixed; the caller supplies
only a state's two-letter code, search words, a session, a sponsor's name, a date, and a
bill number, each checked before any request.

A free key allows 250 requests a day (counted in UTC) and 10 a minute for the whole server,
so a lookup sends at most two: the state's session list and update time, kept for six
hours per state, and the bill search or the bill itself.

Single-bill lookups for California also read the Legislature's current bill text on its
fixed text page. The text client has its own connection and never receives the Open States
key. Bills of other states come without text.

API documentation: https://docs.openstates.org/api-v3/
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
import unicodedata
from collections import deque
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any, NamedTuple
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

import httpx

from opencivicquery.models import Completeness, SourceQueryResult
from opencivicquery.sources.base import Lookup, PreparedLookup, SourceError, SourceQueryError
from opencivicquery.sources.http import FixedHostClient, source_reason
from opencivicquery.sources.leginfo import CaliforniaBillText, bill_text_url

OPENSTATES_HOST = "v3.openstates.org"
SOURCE_NAME = "Open States API"
_API = f"https://{OPENSTATES_HOST}"
DOCS_URL = "https://docs.openstates.org/api-v3/"
JURISDICTION_CACHE_SECONDS = 6 * 3600.0
SEARCH_PAGE_SIZE = 20
# checked 2026-11-27: per_page above 20 on /bills is refused by the API's own check; 20
# returned 20 rows with an exact total_items.
MAX_MEMBER_VOTES = 800
# Our own bound on member-by-member votes in one answer, so a bill with many roll calls does
# not outgrow what an assistant reads. checked 2026-11-27: SB 79 (2025-2026) had 10 roll
# calls with 229 member votes in all.
REQUESTS_PER_MINUTE = 10
# Open States' limit for a free key, for the whole server; this process keeps to it alone.
MAX_TEXT_LENGTH = 100
MAX_SPONSOR_LENGTH = 60
MAX_BILL_LENGTH = 24
MAX_STATE_LENGTH = 30


class Legislature(NamedTuple):
    """One state's legislature as these tools name it, with the clock where it meets."""

    name: str
    """The state, such as California, for titles."""
    place: str
    """The state in running text, such as the District of Columbia."""
    body: str
    """The legislature in running text, such as the California Legislature."""
    own: str
    """The legislature named again in a sentence that already named it, such as the Council
    for DC's."""
    utc_offset: int
    """Hours from UTC of standard time where the legislature meets."""
    dst: bool
    """Whether the seat of the legislature keeps daylight saving time."""


# official: Open States covers 52 jurisdictions, one for each state and two more for the
# District of Columbia and Puerto Rico (docs.openstates.org/api-v2/types). Its state
# metadata names each one's time zone as capital_tz (openstates-core,
# openstates/metadata/data/<state>.py, read 2026-12-13), and the standard offsets and
# daylight saving flags below follow it. North Dakota's entry, America/North_Dakota/Center,
# has kept Central time since 1992, the time of Bismarck. Indianapolis has kept daylight
# saving time since 2006, and Open States' Indiana sessions begin in 2009
# (openstates-scrapers, scrapers/in/__init__.py, read 2026-12-13).
_STATES: dict[str, tuple[str, int, bool]] = {
    "AK": ("Alaska", -9, True),
    "AL": ("Alabama", -6, True),
    "AR": ("Arkansas", -6, True),
    "AZ": ("Arizona", -7, False),
    "CA": ("California", -8, True),
    "CO": ("Colorado", -7, True),
    "CT": ("Connecticut", -5, True),
    "DC": ("District of Columbia", -5, True),
    "DE": ("Delaware", -5, True),
    "FL": ("Florida", -5, True),
    "GA": ("Georgia", -5, True),
    "HI": ("Hawaii", -10, False),
    "IA": ("Iowa", -6, True),
    "ID": ("Idaho", -7, True),
    "IL": ("Illinois", -6, True),
    "IN": ("Indiana", -5, True),
    "KS": ("Kansas", -6, True),
    "KY": ("Kentucky", -5, True),
    "LA": ("Louisiana", -6, True),
    "MA": ("Massachusetts", -5, True),
    "MD": ("Maryland", -5, True),
    "ME": ("Maine", -5, True),
    "MI": ("Michigan", -5, True),
    "MN": ("Minnesota", -6, True),
    "MO": ("Missouri", -6, True),
    "MS": ("Mississippi", -6, True),
    "MT": ("Montana", -7, True),
    "NC": ("North Carolina", -5, True),
    "ND": ("North Dakota", -6, True),
    "NE": ("Nebraska", -6, True),
    "NH": ("New Hampshire", -5, True),
    "NJ": ("New Jersey", -5, True),
    "NM": ("New Mexico", -7, True),
    "NV": ("Nevada", -8, True),
    "NY": ("New York", -5, True),
    "OH": ("Ohio", -5, True),
    "OK": ("Oklahoma", -6, True),
    "OR": ("Oregon", -8, True),
    "PA": ("Pennsylvania", -5, True),
    "PR": ("Puerto Rico", -4, False),
    "RI": ("Rhode Island", -5, True),
    "SC": ("South Carolina", -5, True),
    "SD": ("South Dakota", -6, True),
    "TN": ("Tennessee", -6, True),
    "TX": ("Texas", -6, True),
    "UT": ("Utah", -7, True),
    "VA": ("Virginia", -5, True),
    "VT": ("Vermont", -5, True),
    "WA": ("Washington", -8, True),
    "WI": ("Wisconsin", -6, True),
    "WV": ("West Virginia", -5, True),
    "WY": ("Wyoming", -7, True),
}
# official: openstates-core, openstates/metadata/data/dc.py and pr.py (read 2026-12-13)
# name these two legislatures. The California Legislature keeps its proper name, as these
# tools wrote it before they covered other states.
_BODIES = {
    "CA": ("California", "the California Legislature", "the Legislature"),
    "DC": (
        "the District of Columbia",
        "the Council of the District of Columbia",
        "the Council",
    ),
    "PR": ("Puerto Rico", "the Legislative Assembly of Puerto Rico", "the legislature"),
}
STATES: dict[str, Legislature] = {
    code: Legislature(
        name,
        *_BODIES.get(code, (name, f"the {name} legislature", "the legislature")),
        offset,
        dst,
    )
    for code, (name, offset, dst) in _STATES.items()
}

# The hosts of each legislature's own site, read from the bill and vote sources in Open
# States' scrapers (openstates-scrapers, scrapers/<state>/bills.py and the helpers it
# imports, read 2026-12-13) and from a live check on 2026-12-13, which saw nysenate.gov and
# nyassembly.gov, capitol.texas.gov, www.legis.ga.gov, legislature.mi.gov, apps.azleg.gov,
# lims.dccouncil.gov, sutra.oslpr.org, leginfo.legislature.ca.gov, and iga.in.gov. Each entry
# is the legislature's own domain, or its own name under a state's domain, such as
# legislature.mi.gov; a host matches when it equals an entry or ends with a dot and the
# entry. A state without an entry matches no host.
LEGISLATURE_DOMAINS: dict[str, tuple[str, ...]] = {
    "AK": ("akleg.gov",),
    "AL": ("alaleg.gov", "legislature.state.al.us"),
    "AR": ("arkleg.state.ar.us",),
    "AZ": ("azleg.gov",),
    "CA": ("leginfo.legislature.ca.gov",),
    "CO": ("leg.colorado.gov",),
    "CT": ("cga.ct.gov", "cga.state.ct.us"),
    "DC": ("dccouncil.gov",),
    "DE": ("legis.delaware.gov",),
    "FL": ("flsenate.gov", "myfloridahouse.gov", "flhouse.gov", "leg.state.fl.us"),
    "GA": ("legis.ga.gov",),
    "HI": ("capitol.hawaii.gov",),
    "IA": ("legis.iowa.gov",),
    "ID": ("legislature.idaho.gov",),
    "IL": ("ilga.gov",),
    "IN": ("iga.in.gov",),
    "KS": ("kslegislature.gov",),
    "KY": ("legislature.ky.gov",),
    "LA": ("legis.la.gov",),
    "MA": ("malegislature.gov",),
    "MD": ("mgaleg.maryland.gov",),
    "ME": ("legislature.maine.gov", "mainelegislature.org"),
    "MI": ("legislature.mi.gov",),
    "MN": ("revisor.mn.gov", "house.mn.gov", "senate.mn"),
    "MO": ("house.mo.gov", "senate.mo.gov"),
    "MS": ("ls.state.ms.us",),
    "MT": ("legmt.gov",),
    "NC": ("ncleg.gov",),
    "ND": ("ndlegis.gov", "legis.nd.gov"),
    "NE": ("nebraskalegislature.gov",),
    "NH": ("gc.nh.gov", "gencourt.state.nh.us"),
    "NJ": ("njleg.state.nj.us",),
    "NM": ("nmlegis.gov",),
    "NV": ("leg.state.nv.us",),
    "NY": ("nysenate.gov", "nyassembly.gov", "assembly.state.ny.us"),
    "OH": ("legislature.ohio.gov",),
    "OK": ("oklegislature.gov",),
    "OR": ("oregonlegislature.gov", "leg.state.or.us"),
    "PA": ("palegis.us", "legis.state.pa.us"),
    "PR": ("oslpr.org",),
    "RI": ("rilegislature.gov",),
    "SC": ("scstatehouse.gov",),
    "SD": ("sdlegislature.gov",),
    "TN": ("capitol.tn.gov",),
    # Texas roll calls come from the House and Senate journals.
    "TX": ("capitol.texas.gov", "journals.house.texas.gov", "journals.senate.texas.gov"),
    "UT": ("le.utah.gov",),
    "VA": ("lis.virginia.gov",),
    "VT": ("legislature.vermont.gov",),
    "WA": ("leg.wa.gov",),
    "WI": ("legis.wisconsin.gov",),
    "WV": ("wvlegislature.gov",),
    "WY": ("wyoleg.gov",),
}


def jurisdiction_id(state: str) -> str:
    """The Open Civic Data id that Open States gives a state's jurisdiction."""
    # official: abbr_to_jid in utils/common.py of openstates/openstates.org, the code of
    # open.pluralpolicy.com (read 2026-12-13): state:<code> for a state, district:dc for the
    # District of Columbia, and territory:pr for Puerto Rico. docs.openstates.org does not
    # spell the ids out.
    kind = {"DC": "district", "PR": "territory"}.get(state, "state")
    return f"ocd-jurisdiction/country:us/{kind}:{state.lower()}/government"


_API_KEY = re.compile(r"[A-Za-z0-9_-]{1,128}")
_STATE_CODE = re.compile(r"[A-Za-z]{2}")
_CA_SESSION = re.compile(r"[0-9]{8}( Special Session [0-9]{1,2})?")
_SESSION = re.compile(r"[0-9A-Za-z](?:[0-9A-Za-z .,_()-]{0,38}[0-9A-Za-z)])?")
# official: docs.openstates.org/data/session-naming: each state names its own sessions,
# short and preferably without spaces. Only a session Open States lists for the state is
# ever sent.
_CA_BILL = re.compile(r"(AB|SB|ACA|SCA|AJR|SJR|ACR|SCR|HR|SR)\s*0*([1-9][0-9]{0,4})", re.IGNORECASE)
# The measure types the California Legislature numbers: Assembly and Senate bills,
# constitutional amendments, joint, concurrent, and house resolutions. checked 2026-11-27:
# "SB 79" and "AB 1" returned bills; Open States stores the identifier with one space.
_BILL = re.compile(
    r"[A-Za-z]{1,10} ?[0-9A-Za-z][0-9A-Za-z-]{0,13}(?: (?:[0-9A-Za-z-]{1,14}|&)){0,4}"
)
# A measure number elsewhere: letters, then a number, as in HB 1, or letters alone after a
# joint resolution's letters, as in Michigan's HJR A. An ampersand stands alone between
# numbers, as in HB 1 & 2, so a number copied from a search row is accepted.
_STORED_BILL = re.compile(r"[A-Za-z0-9][A-Za-z0-9.()/'-]*(?: [A-Za-z0-9.()/'&-]+){0,7}")
_LETTER_HYPHEN = re.compile(r"(?<=[A-Za-z])-(?=[0-9])")
# HB-1234 is written HB 1234. A hyphen between digits stays, as in DC's B 26-0001.
_OPEN_STATES_BILL = re.compile(r"([A-Z]*)\s*0*([-\d]+)")
_OPEN_STATES_JOINT = re.compile(r"(SJR|HJR)\s*([A-Z]+)\s*$")
# official: fix_bill_id in openstates-core, openstates/utils/transformers.py (read
# 2026-12-13). Open States rewrites every bill identifier this way when it imports a bill,
# and the API rewrites a requested number the same way before it compares.
_PERSON_ID = re.compile(r"ocd-person/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_BILL_ID = re.compile(r"ocd-bill/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_SPONSOR = re.compile(r"[^\W\d_][^\W\d_ .'’-]*(?:[ .'’-]+[^\W\d_]+)*\.?")
_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_SECRET_QUERY = re.compile(r"(?:^|[&;])(?:api[_-]?key|key|token|access[_-]?token)=", re.IGNORECASE)
_API_NOTE = re.compile(r"\bapi\b", re.IGNORECASE)
_INTERFACE = re.compile(r"(?<![a-z])api(?![a-z])|graphql|webservices|solarapi|\.asmx(?![a-z])")
# Data interfaces on a legislature's own host: an api label or path segment, as in
# legislation.nysenate.gov/api/3 and api.iga.in.gov, GraphQL, web services such as
# wslwebservices.leg.wa.gov's .asmx pages, and solarapi. Matched on the lowercased host and
# path; api counts only apart from other letters, so capitol.texas.gov passes.
_DATA_FILE = re.compile(r"\.(?:xml|json)$")
_DATA_PATH = re.compile(r"(?:^|/)(?:json|xml)(?:/|$)")
# A json or xml path segment serves data, as in Delaware's
# legis.delaware.gov/json/BillDetail/GetRecentReportsByLegislationId (openstates-scrapers,
# scrapers/de/bills.py, read 2026-12-13).
_DIGIT = re.compile(r"[0-9]")
_LISTING_PARAM = re.compile(
    r"(?:session|sess|year|yr|term|biennium|page|pg)(?:[_-]?(?:id|no|num|number))?",
    re.IGNORECASE,
)
# A query parameter that picks a session, a year, or a page of results narrows a listing and
# does not name one record, as in https://alaleg.gov/legislation?session=2026.
_OPENSTATES_PAGES = frozenset({"openstates.org", "open.pluralpolicy.com"})
_SPECIAL_NAME = re.compile(r"\b(?:special|called|extraordinary)\b", re.IGNORECASE)
# checked 2026-12-13: Georgia's sessions carry no classification, and its 2026_ss is named
# "2026 Special Session"; DC's carry none either, as in 26, "26th Council Period (2025-2026)".
# California classifies its regular sessions primary, and Texas classifies its regular
# sessions regular, as in 89R, and its called sessions special.
_PARTIAL_DATE = re.compile(r"(?:19|20|21)[0-9]{2}(?:-(?:0[1-9]|1[0-2]))?")
_UNSAFE = frozenset({"Cc", "Cf", "Cs", "Co", "Cn"})
_JOINERS = "\u200c\u200d"
_LINK_BREAKERS = frozenset("()[]<>\"'`\\ ")

SEARCH_FIELDS = (
    "identifier",
    "session",
    "title",
    "chamber",
    "first_action_date",
    "latest_action_date",
    "latest_action_description",
    "latest_passage_date",
    "legislature_url",
    "openstates_url",
    "openstates_id",
)
BILL_FIELDS = (
    "identifier",
    "session",
    "title",
    "bill_text",
    "bill_text_url",
    "bill_text_version",
    "bill_text_retrieved_at",
    "chamber",
    "first_action_date",
    "latest_action_date",
    "latest_action_description",
    "latest_passage_date",
    "sponsors",
    "actions",
    "votes",
    "legislature_url",
    "openstates_url",
    "openstates_id",
    "openstates_updated_at",
)

BILL_TEXT_WARNING = (
    "When present, bill_text comes directly from the Legislature's current bill text page. Its "
    "bill_text_version repeats the page's header and bill_text_retrieved_at states when "
    "the text was read. The source update time describes Open States only. Double tildes "
    "mark strikeouts and asterisks mark italics; keep those marks when you quote a change. "
    "A bill's latest text does not by itself establish the law now in force."
)
BILL_TEXT_RULE = (
    "Cite bill_text_url and name bill_text_version when you quote the bill. If bill_text "
    "is null, say the text was not read and do not infer its contents from the title, "
    "actions, or votes."
)

SEARCH_WORDS_WARNING = (
    "text is matched against Open States' own search index of each bill, whose fields Open "
    "States does not document, so a match does not show what a bill does; read the bill "
    "before you count it. Text that looks like a bill number, such as SB 79 or HB 1, is "
    "matched as that number instead."
)


# checked 2026-11-27: q "SB 79" returned SB 79 of three sessions first, 15 matches in all.
# official: openstates/api-v3, api/bills.py (read 2026-12-13): text that starts with up to
# three letters and a number is compared with bill numbers, for every state.
def _sponsor_warning(code: str) -> str:
    return (
        "sponsor is compared exactly with each sponsor's name as Open States recorded it from "
        f"{STATES[code].own}, and two members can share one name."
    )


# official: openstates/api-v3, api/bills.py (read 2026-12-13): the name must equal the
# sponsorship's name, and sponsor_classification must equal the sponsorship's
# classification.
ROLE_WARNING = (
    "With role any, a match includes bills the member coauthored; with role author, only "
    "bills the member authored."
)
# checked 2026-11-27: sponsor Wiener matched 196 bills of 2025-2026, and 59 with
# sponsor_classification author; SB 79's sponsorships were Wiener (author), Wicks (principal
# coauthor), Haney and Lee (coauthor), each named by surname.
SPONSORSHIP_WARNING = (
    "A sponsor match counts every sponsorship Open States records for the member, as the "
    "bill's lead sponsor or as a cosponsor."
)
# checked 2026-12-13: California's sponsorships were classified author and other roles; New
# York's, Michigan's, and Ohio's primary and cosponsor; Texas's, Georgia's, Arizona's, and
# Puerto Rico's primary. Colorado's lead sponsors were classified sponsor (2026A HB 1345:
# every lead sponsor had classification sponsor and primary true), and Indiana's author
# (2026 SB 179: classification author, primary true). Open States' scrapers for Nevada and
# Wyoming also classify a lead sponsor sponsor, and Indiana's writes sponsor for some
# sponsorships too, which role author leaves out (openstates-scrapers, scrapers/nv, wy, and
# in/bills.py, read 2026-12-13).
LEAD_SPONSOR_CLASSIFICATION = "primary"
"""The classification role author asks for in a state missing from the table below."""
LEAD_SPONSOR_CLASSIFICATIONS = {
    "CA": "author",
    "IN": "author",
    "CO": "sponsor",
    "NV": "sponsor",
    "WY": "sponsor",
}


def lead_sponsor_classification(code: str) -> str:
    """The sponsorship classification that role author asks Open States for in a state."""
    return LEAD_SPONSOR_CLASSIFICATIONS.get(code, LEAD_SPONSOR_CLASSIFICATION)


def _lead_sponsor_zero_warning(code: str) -> str:
    return (
        "With role author, this search kept only sponsorships Open States classifies "
        f"{lead_sponsor_classification(code)}, and a legislature's record can mark a lead "
        "sponsor another way. Search again with role any before you say the member led no bill."
    )


# official: openstates-scrapers, scrapers/in/bills.py (read 2026-12-13): Indiana's scraper
# classifies a bill's authors author and its sponsors in the second chamber sponsor, and marks
# both primary.
_LEAD_SPONSOR_NOTES = {
    "IN": (
        " In Indiana, Open States classifies the member who carries a bill in the second "
        "chamber sponsor, so role author leaves out the bills the member carried there. To "
        "find every bill the member led, search with role any, which also lists the bills the "
        "member coauthored or cosponsored."
    ),
}


def _lead_sponsor_warning(code: str) -> str:
    return (
        f"For {STATES[code].place}, role author keeps the bills on which Open States classifies "
        f"the member's sponsorship {lead_sponsor_classification(code)}. Open States takes that "
        f"classification from {STATES[code].own}'s record, so read a bill's sponsors with "
        "get_state_bill before you call the member its lead sponsor."
        + _LEAD_SPONSOR_NOTES.get(code, "")
    )


# checked 2026-12-13: New York records sponsors by full name, and sponsor Kavanagh matched no
# bill of 2025-2026 although Brian Kavanagh is the primary sponsor of S 9571. California
# records surnames.
SPONSOR_NAME_WARNING = (
    "No bill matched this sponsor name. Names are compared exactly as each legislature "
    "records them: California records surnames, such as Wiener, and New York records full "
    "names, such as Brian Kavanagh. Try the name exactly as get_state_bill lists it in a "
    "bill's sponsors, or the member's Open States person id (ocd-person/...)."
)


def _empty_text_warning(code: str) -> str:
    # checked 2026-12-13: in DC's Council Period 26, text searches for rent, rental, and
    # Recognition matched no bill, while Period 25 matched 373 for housing and an
    # action_since search in Period 26 returned 1,748 bills.
    return (
        "A zero from a text search does not show that no such bill exists, because Open "
        "States' search index can miss a whole session. In a check on 2026-12-13, every text "
        "search in DC's Council Period 26 matched no bill, even for Recognition, a word in "
        "many titles, while Period 25 matched 373 bills for housing and a search of Period 26 "
        "by action_since returned 1,748. Search again by action_since or sponsor, or search "
        f"{STATES[code].own}'s own site."
    )


ACTION_SINCE_WARNING = (
    "action_since keeps bills whose latest action falls on or after that date. It has no end "
    "date, so a bill matches when any action came later than the period asked about; read "
    "the bill's actions before counting it in a window."
)
ORDER_WARNING = "Rows come with the most recent latest action first."


def _vote_option_warning(code: str) -> str:
    return (
        "In each roll call, counts uses Open States' options: yes, no, absent, abstain, not "
        "voting, paired, excused, and other. Option other counts members who did not vote yes "
        "or no and whom Open States did not file under another option. Report the tally from "
        f"counts and check {STATES[code].own}'s vote page, the vote's source_url, before "
        "quoting it."
    )


CALIFORNIA_OTHER_WARNING = (
    "In California's roll calls, option other covers members absent, abstaining, or not voting."
)
# official: VOTE_OPTION_CHOICES in openstates-core, openstates/data/common.py (read
# 2026-12-13). checked 2026-11-27: SB 79's roll calls used only the options yes, no, and
# other.
# checked 2026-11-27: SB 79's committee votes carried midnight Pacific time written in UTC
# (2025-04-22T07:00:00+00:00), and its Assembly floor vote carried 2025-09-12T01:01:05+00:00,
# 6:01 p.m. on 2025-09-11 in California, the date of the action "Read third time. Passed.
# (Ayes 43. Noes 19.)".


def _date_warning(code: str) -> str:
    state = STATES[code]
    return (
        f"A roll call's date is the day it took place in {state.place}, by local time where "
        f"{state.own} meets. Check it against the bill's actions"
        + (", which record each floor vote with its tally." if code == "CA" else ".")
    )


def _compiler_warning(code: str) -> str:
    state = STATES[code]
    record = (
        "its site, leginfo.legislature.ca.gov, is the record"
        if code == "CA"
        else f"{state.own}'s own record is the source of record"
    )
    return (
        f"Open States, a project of Plural, compiles these records from {state.body}'s own "
        f"data; {record}. Open States can lag it, so confirm a bill's current status and any "
        f"vote you report on {state.own}'s page, legislature_url."
    )


def _openstates_rule(code: str) -> str:
    return (
        f"Name Open States as the compiler and {STATES[code].body} as the source of record, "
        "give the session with every bill number, and link each bill's legislature_url. When "
        "a bill has none, link its openstates_url and say that Open States gave no link to "
        f"{STATES[code].own}'s page."
    )


def _no_link_note(code: str) -> str:
    return f"Open States gave no link to {STATES[code].own}'s page"


def _no_match_rule(code: str) -> str:
    return (
        f"NO BILLS MATCHED. Say that Open States returned no {STATES[code].name} bill for this "
        "search. Do not say that no such bill exists."
    )


def _no_text_warning(code: str, row: dict[str, Any]) -> str:
    own = STATES[code].own
    if row["legislature_url"] is not None:
        where = f"For the text, open {own}'s page, legislature_url."
    elif row["openstates_url"] is not None:
        where = (
            "This bill has no legislature_url, so for the text start from its Open States "
            "page, openstates_url."
        )
    else:
        where = f"For the text, search {own}'s own site."
    return (
        f"This tool offers no bill text for {STATES[code].place}, so bill_text and its fields "
        f"are null. {where}"
    )


def _no_text_rule(code: str) -> str:
    return (
        f"Say that this tool offers no bill text for {STATES[code].place}, and do not infer "
        "what a bill says from its title, actions, or votes."
    )


def _invalid(argument: str, message: str) -> SourceQueryError:
    return SourceQueryError(
        message, code="INVALID_QUERY_ARGUMENT", argument=argument, public_message=message
    )


def _plain(value: Any, argument: str, limit: int) -> str | None:
    """Normalized text with single spaces, or None for an empty value; raise on bad text."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise _invalid(argument, f"Give {argument} as text.")
    text = " ".join(unicodedata.normalize("NFKC", value[: limit * 4]).split())
    if not text:
        return None
    if len(text) > limit or any(unicodedata.category(c) in _UNSAFE for c in text):
        raise _invalid(argument, f"Give {argument} as at most {limit} characters of words.")
    return text


def validate_state(value: Any) -> str:
    """The state's two-letter postal code in capitals, or raise."""
    text = value.strip() if isinstance(value, str) and len(value) <= MAX_STATE_LENGTH else ""
    code = text.upper() if _STATE_CODE.fullmatch(text) else ""
    if code not in STATES:
        raise _invalid(
            "state",
            "Give state as the two-letter postal code of a state, DC, or Puerto Rico: "
            + ", ".join(STATES)
            + ".",
        )
    return code


def _open_states_number(text: str) -> str:
    """A bill number written the way Open States stores and compares it."""
    text = text.upper()
    if _OPEN_STATES_JOINT.match(text):
        return _OPEN_STATES_JOINT.sub(r"\1 \2", text, count=1).strip()
    return _OPEN_STATES_BILL.sub(r"\1 \2", text, count=1).strip()


def validate_bill(value: Any, state: str) -> str:
    """The bill number as Open States stores it, such as SB 79, or raise."""
    text = _plain(value, "bill", MAX_BILL_LENGTH)
    if text:
        text = _LETTER_HYPHEN.sub(" ", text, count=1)
    if state == "CA":
        match = _CA_BILL.fullmatch(text) if text else None
        if match is None:
            raise _invalid(
                "bill",
                "Give bill as a California measure number, such as SB 79, AB 1, or ACA 13.",
            )
        return f"{match.group(1).upper()} {int(match.group(2))}"
    number = _open_states_number(text) if text and _BILL.fullmatch(text) else ""
    if not _STORED_BILL.fullmatch(number) or not (
        any(c.isdigit() for c in number) or _OPEN_STATES_JOINT.fullmatch(number)
    ):
        raise _invalid(
            "bill",
            f"Give bill as the measure number exactly as search_state_bills shows it for "
            f"{STATES[state].place}; legislatures number bills in different ways, so search "
            "first if you do not have it.",
        )
    return number


def validate_session(value: Any, state: str) -> str | None:
    text = _plain(value, "session", 40)
    if text is None:
        return None
    if state == "CA":
        if not _CA_SESSION.fullmatch(text):
            raise _invalid(
                "session",
                "Give session as Open States names it, such as 20252026 for the 2025-2026 "
                "Regular Session or 20252026 Special Session 1.",
            )
    elif not _SESSION.fullmatch(text):
        raise _invalid(
            "session",
            f"Give session as Open States names it for {STATES[state].place}, or leave it out "
            "and the tool picks one and names it; an unknown session gets a list of recent "
            "ones.",
        )
    return text


def validate_sponsor(value: Any) -> str | None:
    text = _plain(value, "sponsor", MAX_SPONSOR_LENGTH)
    if text is None or _PERSON_ID.fullmatch(text):
        return text
    if not _SPONSOR.fullmatch(text):
        raise _invalid(
            "sponsor",
            "Give sponsor as the member's name exactly as the legislature records it, in "
            "letters with spaces, hyphens, periods, or apostrophes, such as Doe or Jane Doe, "
            "or as an Open States person id (ocd-person/...).",
        )
    return text


def validate_date(argument: str, value: Any) -> date | None:
    if value is None:
        return None
    text = value.strip() if isinstance(value, str) else ""
    if not _DATE.fullmatch(text):
        raise _invalid(argument, f"Give {argument} as YYYY-MM-DD.")
    try:
        day = date.fromisoformat(text)
    except ValueError as exc:
        raise _invalid(argument, f"{argument} is not a real calendar date.") from exc
    if not date(1990, 1, 1) <= day <= date(2100, 12, 31):
        raise _invalid(argument, f"Give {argument} between 1990-01-01 and 2100-12-31.")
    return day


def _session_pattern(state: str) -> re.Pattern[str]:
    return _CA_SESSION if state == "CA" else _SESSION


def _is_special(session: dict[str, Any]) -> bool:
    """Whether a session Open States lists is a special session.

    A session is special when Open States classifies it special, or, when it gives no
    classification, when its name says Special, Called, or Extraordinary. Every other session
    counts as regular, whatever its classification: California's are primary and Texas's are
    regular.
    """
    kind = session.get("classification")
    if isinstance(kind, str) and kind.strip():
        return kind.strip().lower() == "special"
    name = session.get("name")
    return isinstance(name, str) and _SPECIAL_NAME.search(name) is not None


def _session_note(chosen: dict[str, Any], code: str, done: str) -> str:
    """The warning that names the session a lookup chose because none was given."""
    place = STATES[code].place
    label = chosen["identifier"] + (f" ({chosen['name']})" if chosen["name"] else "")
    if chosen["special"]:
        return (
            f"No session was given, and Open States lists no regular session of {place} as "
            f"begun, so this {done} {label}, the newest session it lists as begun. That is a "
            "special session."
        )
    return (
        f"No session was given, so this {done} {label}, the newest regular session of "
        f"{place} that Open States lists as begun."
    )


def _schema_hash(kind: str, fields: tuple[str, ...]) -> str:
    return hashlib.sha256(
        json.dumps({"kind": kind, "fields": list(fields)}, separators=(",", ":")).encode()
    ).hexdigest()


def _text(value: Any) -> str | None:
    """Source text with control and format characters removed, or None."""
    if not isinstance(value, str):
        return None
    kept = "".join(c for c in value if unicodedata.category(c) not in _UNSAFE or c in _JOINERS)
    return " ".join(kept.split()) or None


def _nth_sunday(year: int, month: int, nth: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1))


def _local_date(moment: datetime, state: str) -> date:
    """The date of a moment where a state's legislature meets."""
    utc = moment.astimezone(UTC)
    return (utc + _utc_offset(utc, state)).date()


def _utc_offset(moment: datetime, state: str) -> timedelta:
    """The offset from UTC of the clock where a state's legislature meets, at a moment.

    Daylight time runs from 2 a.m. on the second Sunday of March to 2 a.m. on the first
    Sunday of November since 2007, and from the first Sunday of April to the last Sunday of
    October before then, where the legislature's seat keeps it. Written out here so the
    server needs no time zone database, which some of the systems it runs on lack.
    """
    legislature = STATES[state]
    utc = moment.astimezone(UTC)
    offset = legislature.utc_offset
    if legislature.dst:
        year = utc.year
        if year >= 2007:
            begins, ends = _nth_sunday(year, 3, 2), _nth_sunday(year, 11, 1)
        else:
            begins = _nth_sunday(year, 4, 1)
            ends = _nth_sunday(year, 10, 5)
            if ends.month != 10:
                ends -= timedelta(days=7)
        # 2 a.m. standard time, and 2 a.m. daylight time, written in UTC.
        start = datetime(begins.year, begins.month, begins.day, tzinfo=UTC) + timedelta(
            hours=2 - legislature.utc_offset
        )
        stop = datetime(ends.year, ends.month, ends.day, tzinfo=UTC) + timedelta(
            hours=1 - legislature.utc_offset
        )
        if start <= utc < stop:
            offset += 1
    return timedelta(hours=offset)


def _moment(value: Any) -> datetime | None:
    """An ISO time with its offset, or None."""
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


# New York's roll calls carry a bare date, YYYY-MM-DD (openstates-scrapers,
# scrapers/ny/bills.py, read 2026-12-13); California's carry a time with an offset.
# checked 2026-12-13: Ohio's roll calls carry real UTC times, such as
# 2025-06-26T00:36:00+00:00, the evening of June 25 in Columbus; Texas's, Georgia's, and New
# York's carry plain dates.
def _vote_day(value: Any, state: str) -> tuple[str, str, bool] | None:
    """A roll call's date where the legislature meets, a key that orders roll calls, and
    whether the date gives only a year or a year and month; or None.

    A time with an offset is moved to the legislature's clock. A bare date, or a time without
    an offset, is already the legislature's own record of the day and is kept as given, and
    so is a year, or a year and month, with no day.
    """
    moment = _moment(value)
    if moment is not None:
        return _local_date(moment, state).isoformat(), moment.astimezone(UTC).isoformat(), False
    if not isinstance(value, str) or len(value) > 40:
        return None
    if _PARTIAL_DATE.fullmatch(value):
        return value, "", True
    try:
        recorded = datetime.fromisoformat(value)
    except ValueError:
        return None
    return recorded.date().isoformat(), "", False


def _timestamp(value: Any) -> str | None:
    """An ISO time rewritten in a standard form, or None; source text never passes through."""
    moment = _moment(value)
    return moment.isoformat() if moment is not None else None


def _day(value: Any) -> str | None:
    """The date part of an ISO date or time, or None."""
    if not isinstance(value, str) or not _DATE.fullmatch(value[:10]):
        return None
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return None


def _link(value: Any, hosts: frozenset[str] | set[str] | None) -> str | None:
    """A plain web address on one of the named hosts, or on any named domain when hosts is
    None, or None."""
    if (
        not isinstance(value, str)
        or len(value) > 500
        or any(c in _LINK_BREAKERS for c in value)
        or any(unicodedata.category(c) in _UNSAFE for c in value)
    ):
        return None
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return None
    host = parts.hostname or ""
    if (
        parts.scheme not in {"http", "https"}
        or (host not in hosts if hosts is not None else not _DOMAIN.fullmatch(host))
        or port is not None
        or parts.username is not None
    ):
        return None
    return value


def on_domains(host: str, domains: tuple[str, ...]) -> bool:
    """Whether a host is one of the domains or a name under one of them."""
    return any(host == domain or host.endswith(f".{domain}") for domain in domains)


def _decoded(text: str) -> str:
    """Decode a text's percent escapes, again until none is left, at most three times, so
    that an escaped letter such as %61 in %61pi cannot hide a word from the checks."""
    for _ in range(3):
        plain = unquote(text)
        if plain == text:
            break
        text = plain
    return text


def _names_a_record(path: str, query: str, fragment: str) -> bool:
    """Whether a link can open one bill's or one vote's own page.

    Such a page names its record by a bill number, a session year, or a record id, and each
    of those holds a digit. A link with no digit in its path, query, or fragment opens a home
    page or a listing, and so does one whose only digits pick a session, a year, or a page of
    results in the query. checked 2026-12-13: Alabama's only bill source was the listing page
    https://alaleg.gov/legislation?session=current, and Rhode Island's was the status site's
    home page, https://status.rilegislature.gov/.
    """
    kept = " ".join(
        f"{name}={value}"
        for name, value in parse_qsl(query, keep_blank_values=True)
        if not _LISTING_PARAM.fullmatch(name.strip())
    )
    return _DIGIT.search(path + kept + fragment) is not None


# official: docs.openstates.org/api-v2/types: a bill's sources are the URLs Open States used
# in compiling it. checked 2026-11-27: every California bill's sources named a
# leginfo.legislature.ca.gov page.
def _legislature_page(source: Any, state: str) -> str | None:
    """The legislature's own page in one of a record's sources, or None."""
    if not isinstance(source, dict):
        return None
    return record_page(source.get("url"), LEGISLATURE_DOMAINS.get(state, ()), source.get("note"))


def record_page(value: Any, domains: tuple[str, ...], note: Any = None) -> str | None:
    """A link that opens one record's own page on the given domains, or None.

    The domains are a legislature's own hosts, from LEGISLATURE_DOMAINS, or Congress's sites.
    The state bill tools and the LegiScan tools both check their links here. A data interface
    on those hosts never counts: some states' sources list an interface address before the
    bill page, such as New York's Open Legislation API and Georgia's, which needs a token
    (openstates-scrapers, scrapers/ny/bills.py and scrapers/ga/bills.py, read 2026-12-13). A
    home page or a listing on those hosts does not count either, since it does not open the
    record's own page. A note that names an API, which Open States gives some sources, rules
    the link out too.
    """
    link = _link(value, None)
    if link is None:
        return None
    parts = urlsplit(link)
    host = parts.hostname or ""
    # The path is decoded first, since a server reads %61pi as api.
    path = _decoded(parts.path)
    lowered = path.lower()
    if (
        not on_domains(host, domains)
        or _INTERFACE.search(host) is not None
        or _INTERFACE.search(lowered) is not None
        or _DATA_FILE.search(lowered) is not None
        or _DATA_PATH.search(lowered) is not None
        or (isinstance(note, str) and _API_NOTE.search(note) is not None)
        or _SECRET_QUERY.search(_decoded(parts.query)) is not None
        or not _names_a_record(path, parts.query, _decoded(parts.fragment))
    ):
        return None
    return link


def _record_page(sources: Any, state: str) -> str | None:
    if not isinstance(sources, list):
        return None
    for source in sources:
        link = _legislature_page(source, state)
        if link is not None:
            return link
    return None


def _chamber(organization: Any) -> str | None:
    return _text(organization.get("name")) if isinstance(organization, dict) else None


def _person_id(person: Any) -> str | None:
    value = person.get("id") if isinstance(person, dict) else None
    return value if isinstance(value, str) and _PERSON_ID.fullmatch(value) else None


def _bill_core(record: Any, state: str) -> dict[str, Any]:
    """The fields a search row and a bill share, or raise SourceError.

    The bill number is kept as Open States gives it, without its control characters, even
    when it is unusual, such as HB 1 & 2, so one odd number does not fail a whole search. A
    single bill's number must still equal the number asked for.
    """
    if not isinstance(record, dict):
        raise SourceError(f"The {SOURCE_NAME} returned a bill that is not an object")
    bill_id = record.get("id")
    session = record.get("session")
    jurisdiction = record.get("jurisdiction")
    if (
        not isinstance(bill_id, str)
        or _BILL_ID.fullmatch(bill_id) is None
        or not isinstance(session, str)
        or _session_pattern(state).fullmatch(session) is None
        or (
            jurisdiction is not None
            and (
                not isinstance(jurisdiction, dict)
                or jurisdiction.get("id") != jurisdiction_id(state)
            )
        )
    ):
        raise SourceError(f"The {SOURCE_NAME} returned a bill without valid identifiers")
    return {
        "identifier": _text(record.get("identifier")),
        "session": session,
        "title": _text(record.get("title")),
        "chamber": _chamber(record.get("from_organization")),
        "first_action_date": _day(record.get("first_action_date")),
        "latest_action_date": _day(record.get("latest_action_date")),
        "latest_action_description": _text(record.get("latest_action_description")),
        "latest_passage_date": _day(record.get("latest_passage_date")),
        "legislature_url": _record_page(record.get("sources"), state),
        "openstates_url": _link(record.get("openstates_url"), _OPENSTATES_PAGES),
        "openstates_id": bill_id,
    }


def _sponsors(items: Any) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        raise SourceError(f"The {SOURCE_NAME} returned a bill without its sponsors")
    sponsors = []
    for item in items:
        if not isinstance(item, dict) or _text(item.get("name")) is None:
            raise SourceError(f"The {SOURCE_NAME} returned a malformed sponsor")
        person = item.get("person")
        sponsors.append(
            {
                "name": _text(item.get("name")),
                "full_name": _text(person.get("name")) if isinstance(person, dict) else None,
                "party": _text(person.get("party")) if isinstance(person, dict) else None,
                "role": _text(item.get("classification")),
                "primary": item.get("primary") is True,
                "person_id": _person_id(person),
            }
        )
    return sponsors


def _actions(items: Any) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        raise SourceError(f"The {SOURCE_NAME} returned a bill without its actions")
    actions = []
    for item in items:
        day = _day(item.get("date")) if isinstance(item, dict) else None
        if day is None or not isinstance(item.get("order"), int):
            raise SourceError(f"The {SOURCE_NAME} returned a malformed action")
        kinds = item.get("classification")
        actions.append(
            {
                "order": item["order"],
                "date": day,
                "chamber": _chamber(item.get("organization")),
                "description": _text(item.get("description")),
                "classification": [k for k in kinds if isinstance(k, str)]
                if isinstance(kinds, list)
                else [],
            }
        )
    return sorted(actions, key=lambda action: (action["date"], action["order"]))


def _count(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise SourceError(f"The {SOURCE_NAME} returned a malformed vote count")
    return value


def _votes(items: Any, state: str) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """Each roll call, earliest first, the roll calls whose member list disagrees with the
    tally, and the roll calls dated with only a year or a year and month."""
    if not isinstance(items, list):
        raise SourceError(f"The {SOURCE_NAME} returned a bill without its votes")
    votes = []
    disagree = []
    partial = []
    for item in items:
        when = _vote_day(item.get("start_date"), state) if isinstance(item, dict) else None
        counts = item.get("counts") if isinstance(item, dict) else None
        members = item.get("votes") if isinstance(item, dict) else None
        if when is None or not isinstance(counts, list) or not isinstance(members, list):
            raise SourceError(f"The {SOURCE_NAME} returned a malformed vote")
        day = when[0]
        tally: dict[str, int] = {}
        for count in counts:
            option = _text(count.get("option")) if isinstance(count, dict) else None
            if option is None:
                raise SourceError(f"The {SOURCE_NAME} returned a malformed vote count")
            tally[option] = tally.get(option, 0) + _count(count.get("value"))
        listed: dict[str, int] = {}
        member_rows = []
        for member in members:
            option = _text(member.get("option")) if isinstance(member, dict) else None
            if option is None:
                raise SourceError(f"The {SOURCE_NAME} returned a malformed member vote")
            listed[option] = listed.get(option, 0) + 1
            person = _person_id(member.get("voter"))
            member_rows.append(
                {"name": _text(member.get("voter_name")), "option": option, "person_id": person}
            )
        motion = _text(item.get("motion_text"))
        chamber = _chamber(item.get("organization"))
        if {k: v for k, v in tally.items() if v} != listed:
            disagree.append(f"{day} {chamber or ''} {(motion or '')[:80]}".strip())
        if when[2]:
            partial.append(f"{day} {chamber or ''} {(motion or '')[:80]}".strip())
        votes.append(
            {
                "order": when[:2],
                "date": day,
                "chamber": chamber,
                "motion": motion,
                "result": _text(item.get("result")),
                "counts": tally,
                "members": member_rows,
                "source_url": _record_page(item.get("sources"), state),
            }
        )
    votes.sort(key=lambda vote: vote.pop("order"))
    return votes, disagree, partial


def _cap_members(votes: list[dict[str, Any]]) -> int:
    """Keep member lists for the latest roll calls up to MAX_MEMBER_VOTES; return how many
    roll calls lost theirs."""
    room = MAX_MEMBER_VOTES
    dropped = 0
    for vote in reversed(votes):
        if len(vote["members"]) <= room:
            room -= len(vote["members"])
        else:
            vote["members"] = None
            dropped += 1
            room = 0
    return dropped


def _slow_down(reason: str) -> SourceQueryError:
    return SourceQueryError(
        f"Open States per-minute limit: {reason}",
        code="SOURCE_RATE_LIMITED",
        http_status=429,
        public_message=(
            "This server has sent Open States too many requests this minute. Wait a minute "
            "and try again."
        ),
    )


class _KeyedClient(FixedHostClient):
    """FixedHostClient that also sends the Open States key header on every request."""

    def __init__(self, *, api_key: str | None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        if api_key is not None:
            # official: docs.openstates.org/api-v3, the key goes in the X-API-KEY header or
            # the apikey parameter. The header keeps it out of every URL.
            self._headers = {**self._headers, "X-API-KEY": api_key}


class OpenStates:
    """Search and read state legislatures' bills through the Open States API."""

    host = OPENSTATES_HOST

    def __init__(
        self,
        *,
        api_key: str | None,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        bill_text: CaliforniaBillText | None = None,
    ) -> None:
        key = api_key.strip() if api_key else ""
        if key and not _API_KEY.fullmatch(key):
            raise ValueError(
                "The Open States API key must be letters, digits, hyphens, or underscores"
            )
        if client is not None and client.follow_redirects:
            # httpx keeps custom headers on a redirect to another host, so the key would
            # follow it there.
            raise ValueError("The Open States client must not follow redirects")
        self._api_key = key or None
        self._http = _KeyedClient(api_key=self._api_key, source_name=SOURCE_NAME, client=client)
        self._bill_text = bill_text or CaliforniaBillText()
        self._clock = clock
        self._now = now
        self._jurisdictions: dict[str, tuple[float, list[dict[str, Any]], str | None]] = {}
        self._sent: deque[float] = deque()
        # One lock per state, so a slow session read for one state never holds up another
        # state's lookups, while two lookups for one state still read its sessions once.
        self._locks: dict[str, asyncio.Lock] = {}

    def _redact(self, value: Any) -> Any:
        """Remove the key from every string in a JSON value."""
        if isinstance(value, str):
            return value.replace(self._api_key, "[redacted]") if self._api_key else value
        if isinstance(value, list):
            return [self._redact(item) for item in value]
        if isinstance(value, dict):
            return {key: self._redact(item) for key, item in value.items()}
        return value

    def _require_key(self) -> None:
        if self._api_key is None:
            raise SourceQueryError(
                "No Open States API key configured",
                code="SOURCE_NOT_CONFIGURED",
                public_message="This server has no Open States API key configured.",
            )

    async def _get(self, path: str, params: list[tuple[str, str]], *, what: str) -> Any:
        now = self._clock()
        while self._sent and now - self._sent[0] >= 60:
            self._sent.popleft()
        if len(self._sent) >= REQUESTS_PER_MINUTE:
            # Open States would refuse it, and a refused request may still count toward the
            # day's allowance, so it is never sent.
            raise _slow_down(f"local limit of {REQUESTS_PER_MINUTE} requests a minute")
        self._sent.append(now)
        status, content = await self._http.send("GET", f"{_API}{path}", params=params)
        try:
            payload = json.loads(content) if content else None
        except (ValueError, RecursionError):
            payload = None
        if status == 200:
            if not isinstance(payload, dict):
                raise SourceError(f"The {SOURCE_NAME} returned a body that is not a JSON object")
            return payload
        # Redact before source_reason shortens the text, so no part of the key survives.
        reason = source_reason(self._redact(payload)) or f"HTTP {status}"
        if status == 429:
            # The API's own limiter answers 429 with "exceeded limit of 250/day" or
            # "... 10/min" (source: openstates/api-v3, api/auth.py); its day is UTC.
            if "/min" in reason:
                raise _slow_down(reason)
            raise SourceQueryError(
                f"Open States HTTP 429: {reason}",
                code="SOURCE_RATE_LIMITED",
                http_status=429,
                public_message=(
                    "This server has used up its daily allowance of Open States requests. It "
                    "resets at midnight UTC; try again after that, tomorrow."
                    if "/day" in reason
                    else "Open States is refusing more requests from this server for now. "
                    "Try again in a minute; if it still refuses, the day's allowance is used "
                    "up, and it resets at midnight UTC."
                ),
            )
        if status in {401, 403}:
            code, public = (
                "SOURCE_ACCESS_DENIED",
                (f"Open States refused this server's API key (HTTP {status})."),
            )
        elif status == 404:
            code, public = "NOT_FOUND", f"Open States has no {what}."
        elif status in {400, 422}:
            code, public = "QUERY_REJECTED", f"Open States rejected the request: {reason}"
        else:
            code, public = (
                "SOURCE_UNAVAILABLE",
                (f"The Open States API could not complete the request (HTTP {status})."),
            )
        raise SourceQueryError(
            f"Open States HTTP {status}: {reason}",
            code=code,
            http_status=status,
            public_message=public,
        )

    async def _sessions(self, state: str) -> tuple[list[dict[str, Any]], str | None]:
        """A state's sessions and the time Open States last updated one of its bills, read
        at most once every six hours per state and process."""
        jid = jurisdiction_id(state)
        name = STATES[state].name
        lock = self._locks.get(state)
        if lock is None:
            lock = self._locks[state] = asyncio.Lock()
        async with lock:
            now = self._clock()
            cached = self._jurisdictions.get(state)
            if cached is not None and now - cached[0] < JURISDICTION_CACHE_SECONDS:
                return cached[1], cached[2]
            payload = await self._get(
                f"/jurisdictions/{jid}",
                [("include", "legislative_sessions")],
                what=f"record for {STATES[state].place}",
            )
            items = payload.get("legislative_sessions")
            if payload.get("id") != jid or not isinstance(items, list):
                raise SourceError(f"The {SOURCE_NAME} returned a malformed jurisdiction")
            pattern = _session_pattern(state)
            sessions = []
            for item in items:
                identifier = item.get("identifier") if isinstance(item, dict) else None
                if not isinstance(identifier, str) or not pattern.fullmatch(identifier):
                    continue
                sessions.append(
                    {
                        "identifier": identifier,
                        "name": _text(item.get("name")),
                        "special": _is_special(item),
                        "start_date": _day(item.get("start_date")),
                        "end_date": _day(item.get("end_date")),
                    }
                )
            if not sessions:
                raise SourceError(f"The {SOURCE_NAME} listed no {name} sessions")
            updated_at = _timestamp(payload.get("latest_bill_update"))
            self._jurisdictions[state] = (now, sessions, updated_at)
            return sessions, updated_at

    def _pick_session(
        self, sessions: list[dict[str, Any]], asked: str | None, state: str
    ) -> dict[str, Any]:
        recent = "; ".join(
            session["identifier"]
            for _, session in sorted(
                enumerate(sessions),
                key=lambda pair: (pair[1]["start_date"] or "", pair[0]),
                reverse=True,
            )[:5]
        )
        if asked is not None:
            for session in sessions:
                if session["identifier"] == asked:
                    return session
            raise _invalid(
                "session",
                f"Open States lists no {STATES[state].name} session {asked}. Recent sessions: "
                f"{recent}.",
            )
        # A session has begun once its start date has come where the legislature meets.
        today = _local_date(self._now(), state).isoformat()
        started = [s for s in sessions if s["start_date"] and s["start_date"] <= today]
        if not started:
            raise _invalid(
                "session",
                f"Open States dates no {STATES[state].name} session as begun, so give session. "
                f"Sessions it lists: {recent}.",
            )
        regular = [s for s in started if not s["special"]]
        return max(regular or started, key=lambda s: s["start_date"])

    def search_bills(
        self,
        *,
        state: str,
        text: str | None = None,
        session: str | None = None,
        sponsor: str | None = None,
        role: str = "any",
        action_since: str | None = None,
    ) -> PreparedLookup:
        """Validate one bill search without touching the network and return it."""
        self._require_key()
        code = validate_state(state)
        if role not in {"any", "author"}:
            raise _invalid("role", "Give role as any or author.")
        words = _plain(text, "text", MAX_TEXT_LENGTH)
        asked = validate_session(session, code)
        name = validate_sponsor(sponsor)
        since = validate_date("action_since", action_since)
        if role == "author" and name is None:
            raise _invalid(
                "role",
                "role author needs a sponsor: give the member's name or Open States person id, "
                "or leave role at any.",
            )
        arguments = {
            "state": code,
            "text": words,
            "session": asked,
            "sponsor": name,
            "role": role,
            "action_since": since.isoformat() if since else None,
        }
        legislature = STATES[code]

        async def run() -> Lookup:
            sessions, updated_at = await self._sessions(code)
            chosen = self._pick_session(sessions, asked, code)
            params = [("jurisdiction", jurisdiction_id(code)), ("session", chosen["identifier"])]
            if words:
                params.append(("q", words))
            if name:
                params.append(("sponsor", name))
                if role == "author":
                    # role author asks for the lead sponsor, by the classification each
                    # state's records give one, and primary, Open States' usual mark, in a
                    # state the table does not name.
                    params.append(("sponsor_classification", lead_sponsor_classification(code)))
            if since:
                params.append(("action_since", since.isoformat()))
            params += [
                ("sort", "latest_action_desc"),
                ("include", "sources"),
                ("per_page", str(SEARCH_PAGE_SIZE)),
                ("page", "1"),
            ]
            payload = await self._get("/bills", params, what="such search")
            results = payload.get("results")
            pagination = payload.get("pagination")
            total = pagination.get("total_items") if isinstance(pagination, dict) else None
            if (
                not isinstance(results, list)
                or isinstance(total, bool)
                or not isinstance(total, int)
                or len(results) > SEARCH_PAGE_SIZE
                or len(results) > total
                or (total > 0 and not results)
            ):
                raise SourceError(f"The {SOURCE_NAME} returned a search that does not add up")
            rows = []
            for record in results:
                row = _bill_core(record, code)
                if row["session"] != chosen["identifier"]:
                    raise SourceError(f"The {SOURCE_NAME} returned a bill of another session")
                rows.append({field: row[field] for field in SEARCH_FIELDS})
            if len({row["openstates_id"] for row in rows}) < len(rows):
                raise SourceError(f"The {SOURCE_NAME} returned the same bill twice")
            warnings = []
            if total > len(rows):
                warnings.append(
                    f"PARTIAL: Open States counts {total} matching bills; this answer holds "
                    f"the first {len(rows)}, most recent latest action first. Narrow the search "
                    "to see the rest."
                )
            if asked is None:
                warnings.append(_session_note(chosen, code, "searched"))
            if total == 0 and words:
                warnings.append(_empty_text_warning(code))
            if total == 0 and name and not _PERSON_ID.fullmatch(name):
                warnings.append(SPONSOR_NAME_WARNING)
            if total == 0 and name and role == "author" and code != "CA":
                warnings.append(_lead_sponsor_zero_warning(code))
            unlinked = [row["identifier"] for row in rows if row["legislature_url"] is None]
            if unlinked:
                # Only numbers of the usual form are repeated in the warning, so an odd
                # number from the source never becomes part of this tool's own words.
                named = [
                    number
                    for number in unlinked
                    if number and len(number) <= 40 and _STORED_BILL.fullmatch(number)
                ]
                listed = (
                    f" ({', '.join(named)})"
                    if len(named) == len(unlinked)
                    else f" (among them {', '.join(named)})"
                    if named
                    else ""
                )
                warnings.append(
                    f"{_no_link_note(code)} for {len(unlinked)} of these {len(rows)} bills"
                    f"{listed}; link each one's Open States page, openstates_url, and say so."
                )
            if words:
                warnings.append(SEARCH_WORDS_WARNING)
            if name and not _PERSON_ID.fullmatch(name):
                warnings.append(_sponsor_warning(code))
            if name and code == "CA":
                warnings.append(ROLE_WARNING)
            elif name and role == "author":
                warnings.append(_lead_sponsor_warning(code))
            elif name:
                warnings.append(SPONSORSHIP_WARNING)
            if since:
                warnings.append(ACTION_SINCE_WARNING)
            warnings += [ORDER_WARNING, _compiler_warning(code)]
            result = SourceQueryResult(
                dataset_id=f"openstates/{code.lower()}/bills/{chosen['identifier']}",
                dataset_name=(
                    f"{legislature.name} bills, {chosen['name'] or chosen['identifier']}, from "
                    f"Open States: {total} match"
                ),
                domain=OPENSTATES_HOST,
                source_url=DOCS_URL,
                query=f"{_API}/bills?{urlencode(params)}",
                query_url=None,
                rows=rows,
                returned_row_count=len(rows),
                completeness=(
                    Completeness.TRUNCATED if total > len(rows) else Completeness.COMPLETE
                ),
                source_updated_at=updated_at,
                schema_sha256=_schema_hash("bill-search", SEARCH_FIELDS),
            )
            return Lookup(
                result=result,
                row_grain=(
                    f"One {legislature.name} bill or resolution in one legislative session. "
                    "The same number recurs in other sessions as a different measure."
                ),
                warnings=warnings,
                rules=([_no_match_rule(code)] if total == 0 else []) + [_openstates_rule(code)],
                escalations=["NO_BILLS_MATCHED"] if total == 0 else [],
            )

        return PreparedLookup(host=OPENSTATES_HOST, arguments=arguments, run=run)

    def get_bill(self, *, state: str, bill: str, session: str | None = None) -> PreparedLookup:
        """Validate one bill read without touching the network and return it."""
        self._require_key()
        code = validate_state(state)
        number = validate_bill(bill, code)
        asked = validate_session(session, code)
        arguments = {"state": code, "bill": number, "session": asked}
        legislature = STATES[code]
        california = code == "CA"

        async def run() -> Lookup:
            sessions, updated_at = await self._sessions(code)
            chosen = self._pick_session(sessions, asked, code)
            path = (
                f"/bills/{code.lower()}/{quote(chosen['identifier'], safe='')}/"
                f"{quote(number, safe='')}"
            )
            params = [
                ("include", "sponsorships"),
                ("include", "actions"),
                ("include", "votes"),
                ("include", "sources"),
            ]
            try:
                record = await self._get(path, params, what="bill")
            except SourceQueryError as exc:
                if exc.code != "NOT_FOUND":
                    raise
                raise SourceQueryError(
                    f"No bill {number} in {chosen['identifier']}",
                    code="NOT_FOUND",
                    argument="bill",
                    http_status=404,
                    public_message=(
                        f"Open States has no {legislature.name} bill {number} in session "
                        f"{chosen['identifier']}."
                    ),
                ) from exc
            row = _bill_core(record, code)
            if row["identifier"] != number or row["session"] != chosen["identifier"]:
                raise SourceError(f"The {SOURCE_NAME} returned a different bill")
            row["sponsors"] = _sponsors(record.get("sponsorships"))
            row["actions"] = _actions(record.get("actions"))
            row["votes"], disagree, partial_dates = _votes(record.get("votes"), code)
            dropped = _cap_members(row["votes"])
            # Counted after the cap: only member lists this answer holds.
            unmatched = sum(
                member["person_id"] is None
                for vote in row["votes"]
                for member in vote["members"] or []
            )
            row["openstates_updated_at"] = _timestamp(record.get("updated_at"))
            row["bill_text_url"] = (
                bill_text_url(number, chosen["identifier"]) if california else None
            )
            row["bill_text"] = None
            row["bill_text_version"] = None
            row["bill_text_retrieved_at"] = None
            text_unread = False
            text_failure = ""
            if california:
                try:
                    current = await self._bill_text.read(number, chosen["identifier"])
                except (SourceError, TimeoutError) as exc:
                    text_unread = True
                    status = getattr(exc, "http_status", None)
                    if status is not None:
                        text_failure = f" The text page answered HTTP {status}."
                    elif (
                        isinstance(exc, TimeoutError)
                        or getattr(exc, "code", None) == "SOURCE_TIMEOUT"
                    ):
                        text_failure = " The text page did not answer within its time budget."
                else:
                    row["bill_text"] = current.text
                    row["bill_text_version"] = current.version
                    row["bill_text_retrieved_at"] = current.retrieved_at
            row = {field: row[field] for field in BILL_FIELDS}
            warnings = []
            if text_unread:
                warnings.append(
                    "PARTIAL: the Legislature's current bill text could not be read. "
                    "This answer retains Open States' authors, actions, and votes; "
                    "bill_text is null. Open bill_text_url for the text, or try again."
                    + text_failure
                )
            if dropped:
                warnings.append(
                    f"PARTIAL: this bill has more member votes than one answer holds, so "
                    f"{dropped} of its {len(row['votes'])} roll calls, the earliest, come with "
                    "their tallies but without how each member voted (members is null). The "
                    "vote's source_url lists them."
                )
            if asked is None:
                warnings.append(
                    _session_note(chosen, code, f"read {number} of")
                    + " The same number names a different bill in other sessions."
                )
            if row["legislature_url"] is None:
                warnings.append(
                    f"{_no_link_note(code)} for this bill; link its Open States page, "
                    "openstates_url, and say so."
                )
            if not california:
                warnings.append(_no_text_warning(code, row))
            if disagree:
                warnings.append(
                    "In these roll calls the member list does not add up to the tally: "
                    + "; ".join(disagree)
                    + ". Report the tally from counts and check the vote's source_url."
                )
            if partial_dates:
                warnings.append(
                    "Open States dates these roll calls with only a year, or a year and month, "
                    "and this answer keeps that date as given: "
                    + "; ".join(partial_dates)
                    + ". Find the day in the bill's actions or on the vote's source_url before "
                    "you report it."
                )
            if unmatched:
                warnings.append(
                    f"{unmatched} member vote{'s are' if unmatched != 1 else ' is'} not tied "
                    "to an Open States person record; the name given is the one in "
                    f"{legislature.own}'s record."
                )
            if not row["votes"]:
                warnings.append("Open States holds no roll call for this bill.")
            if california:
                warnings.append(BILL_TEXT_WARNING)
            warnings.append(_vote_option_warning(code))
            if california:
                warnings.append(CALIFORNIA_OTHER_WARNING)
            warnings += [_date_warning(code), _compiler_warning(code)]
            if california:
                dataset_name = (
                    f"California {number} ({chosen['name'] or chosen['identifier']}) from "
                    "Open States"
                    + (
                        ", current bill text unavailable"
                        if text_unread
                        else ", with current text from the California Legislature"
                    )
                )
                source_url = row["legislature_url"] or row["bill_text_url"]
                query = f"{_API}{path}?{urlencode(params)}; GET {row['bill_text_url']}"
            else:
                dataset_name = (
                    f"{legislature.name} {number} ({chosen['name'] or chosen['identifier']}) "
                    "from Open States, without bill text"
                )
                source_url = row["legislature_url"] or row["openstates_url"] or DOCS_URL
                query = f"{_API}{path}?{urlencode(params)}"
            grain = (
                f"One {legislature.name} bill or resolution in one legislative session, with "
                "its sponsors, every recorded action, and each roll call with how each member "
                "voted"
            )
            result = SourceQueryResult(
                dataset_id=f"openstates/{code.lower()}/bills/{chosen['identifier']}/{number}",
                dataset_name=dataset_name,
                domain=OPENSTATES_HOST,
                source_url=source_url,
                query=query,
                query_url=None,
                rows=[row],
                returned_row_count=1,
                completeness=(
                    Completeness.TRUNCATED if dropped or text_unread else Completeness.COMPLETE
                ),
                source_updated_at=updated_at,
                schema_sha256=_schema_hash("bill", BILL_FIELDS),
            )
            return Lookup(
                result=result,
                row_grain=grain
                + (
                    ", and the Legislature's current text when its page can be read."
                    if california
                    else "."
                ),
                warnings=warnings,
                rules=[BILL_TEXT_RULE if california else _no_text_rule(code)]
                + [_openstates_rule(code)],
                escalations=["CALIFORNIA_BILL_TEXT_UNREAD"] if text_unread else [],
            )

        return PreparedLookup(host=OPENSTATES_HOST, arguments=arguments, run=run)

    async def close(self) -> None:
        await self._http.close()
        await self._bill_text.close()
