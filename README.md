# OpenCivicQuery

OpenCivicQuery lets your AI assistant look up government records and other primary sources, and show evidence an editor can check. It is an MCP server, so reporters can ask in plain language from Claude, ChatGPT, or any other MCP client.

It reads city and county meetings, agendas and member votes from Legistar; datasets on every Socrata open data portal, such as 311 complaints, permits, evictions, police incidents and campaign money; San Francisco’s city website, records requests, meeting video captions, Budget and Legislative Analyst reports, election results and school board agendas; New York City contracts and payments; state bills and votes; bills of Congress and bill text; federal court opinions; federal awards; SEC filings; nonprofit tax filings; and Census estimates and an address’s census geography. It also reads what some documents say, such as San Francisco’s civil grand jury reports, supervisors’ newsletters and the articles of two San Francisco advocacy groups.

When it reads a document, the answer says where the document was published and what kind it is, such as a civil grand jury report or an advocacy group’s article. An advocacy group’s article shows what the group said. Check for yourself whether it’s true.

Status: early development. The interface may change.

## Why the answers can be checked

Every answer that contains a number comes with:

- the counting unit, so “170 eviction notices” never turns into “170 evictions”;
- a completeness flag, so a truncated result is never reported as a total;
- the exact query, and a public link that reruns it, when the source gives one;
- the source’s last update time, when the source gives one;
- an evidence snapshot that freezes the rows behind the figure.

These rules live in the server and travel with every response, so they hold in any client, with or without an extra skill or prompt.

## Source packs

Anyone can query any dataset on any Socrata portal. A **source pack** adds what the raw data does not say: what one row means, how to count it, and the traps. For example, the New York City pack records that restaurant inspection rows are violation citations, so counting rows overstates the number of restaurants.

Packs cover San Francisco, New York City, and Cook County, Illinois. The court-related profiles include New York City’s administrative hearing summonses (OATH), Housing Court cases of the city’s housing agency (HPD Housing Litigations), and executed evictions, and the Cook County State’s Attorney’s intake, disposition, and sentencing records, which the office stopped updating at the end of 2024.

Datasets without a pack still work. Their responses carry a warning that the row unit is unknown.

The New York City pack also documents City Record notices, city payroll, CCRB officers,
allegations and penalties, conflicts of interest enforcement, HPD complaints, violations,
registrations and contacts, ACRIS property records, PLUTO tax lots, and eLobbyist reports.

## Describe a Socrata dataset

`describe_dataset` returns a dataset’s columns with the descriptions in the portal’s
metadata, its last update time, and what a source pack documents about it. It also lists
the files the publisher attached, with a link to each.

Many datasets leave some columns without a description and attach a data dictionary
instead. When a column has no description and an attached xlsx or pdf file is named as a
data dictionary, `describe_dataset` reads that one file in the same call. Such names hold
dictionary, metadata, or data description, or start with DD_ or MD_; a name that holds
dictionary is read first. A dictionary of up to 16,000 characters comes back whole. A
longer one, such as PLUTO’s 55-page PDF, comes back as a note that gives its length, with
the link. The answer names the file, and its text stays apart from the column
descriptions, since it is the publisher’s file and the metadata did not say it. Columns
that Socrata adds itself, whose field names start with a colon, do not count as
undescribed.

A portal answers a file link with a redirect to its file store. The server follows that
redirect once, by hand, and only over HTTPS to the one store host
`sa-core-blob-storage-us-east-1-fedramp-prod.s3-fips.us-east-1.amazonaws.com`, without the
Socrata app token. It reads at most 4 MB, parses the file off the event loop, refuses an
XML part that declares a document type, and gives up after five seconds. When the file is
missing, unreadable, or slow, the description still arrives, and the dictionary’s note says
that it was not read and links to it. A docx or zip file is listed and not read. Nothing is
stored.

## Search and page through Socrata results

`query_dataset` accepts `full_text` to search [Socrata’s index across fields](https://dev.socrata.com/docs/queries/search.html).
It matches rows that hold every word, in any order and in any field, and it uses word
stems; quotes do not make a phrase. On a large table it is the fast way to find a name or an
address: on 2026-12-26, on New York City’s 311 table, it counted one address in 0.5 seconds,
where an exact match took 2.2 seconds and `upper(...) like '%...%'` took 14.2, since that
reads every row. Because it looks in every field, it found 1,071 rows to the exact match’s
1,065, so check which field matched before you count. Use a date range, an exact value, or
a prefix to narrow a query if the portal cannot complete a large scan.

To page through results, set `order_by` on the first request. End the order with a
unique tie breaker, such as `:id` for ungrouped source rows. If the answer gives
`next_query_args`, apply those arguments to the original request and keep its filters
and order. Each page keeps its own snapshot and remains part of the result set. Live
pages can overlap or miss rows if the source changes. The cap is 5,000 rows per call
and 1,000,000 rows for the starting offset. Narrow the filters if you reach that offset.

For `IN (...)` filters, the `where` clause can hold up to 8,000 characters. Batch size
depends on the length of the IDs and how many rows each ID can match. Start with small
batches and page through each batch if it reaches the row ceiling.

## Which portals it reaches

Any portal the Socrata catalog lists. Dataset counts below come from the catalog on 2026-10-27 and change often.

| Level | Examples (datasets) |
|---|---|
| City | New York (2,406), Chicago (924), Austin (710), San Francisco (668), Los Angeles (361), Dallas (342), Oakland (313), Cambridge MA (281), Baton Rouge (240), New Orleans (209), Kansas City MO (198), Seattle (147), Buffalo (139), Providence (122) |
| County | Cook IL (523), Montgomery MD (471), King WA (268), Santa Clara CA (131) |
| State | Maryland (1,546), Washington (1,070), New York (1,035), Texas (830), Connecticut (654), Colorado (639), Oregon (539), Pennsylvania (352) |
| Federal | CDC (1,084), Department of Transportation (459), HealthData.gov (147) |

Some large publishers use other platforms and are not reachable yet, including Boston, Washington DC, Philadelphia, Denver, Baltimore, San Jose, Los Angeles County, and the states of California and Massachusetts.

Current packs: San Francisco (`packs/us-ca-san-francisco.yaml`), New York City (`packs/us-ny-new-york-city.yaml`), and Cook County, Illinois (`packs/us-il-cook-county.yaml`). To add a city, see [Contributing a source pack](#contributing-a-source-pack).

## Census Geocoder

The `geocode_address` tool sends one U.S. street address to the [Census Geocoder](https://geocoding.geo.census.gov/geocoder/) and returns each matched address with approximate coordinates and the census geographies that contain it: state, county, county subdivision, place, census tract, 2020 census block, and congressional and state legislative districts. It works nationwide and needs no key. Reporters use it to join an address in a records query to census figures for its tract or county.

Its answers carry the same evidence as a dataset query: a public link that reruns the lookup, warnings, presentation rules, and a snapshot. The warnings come from the Census Bureau’s own documentation or the source’s own responses:

- The coordinates are interpolated along the street’s address range, so they are approximate.
- The geocoder can match an address spelled differently from the input, and a short address can match several places. When it does, the assistant asks which one is meant.
- No match does not mean the address does not exist. The Census Bureau lists non-residential addresses, new construction, changed addresses, missing address ranges, demolished housing, and confidentiality under Title 13 as causes.
- The geographies are the current ones. Data from an earlier survey or census may use different boundaries.
- District layers name their own term, such as the 120th Congress, and can describe districts for a term that has not begun. The assistant names the layer beside any district.

The tool uses the current benchmark and vintage only. Addresses are limited to 100 characters, the geocoder’s own limit. Lookups count toward the same usage caps as queries.

## Census data

`get_census_data` pulls American Community Survey 5-year estimates from the Census Bureau’s [Census Data API](https://www.census.gov/data/developers/data-sets/acs-5year.html) for any geography the API serves, from a single county to every tract in one. Each answer keeps the API’s own values and labels, names the margins of error and annotation codes a reader must not drop, and freezes the result as a citable snapshot. The server needs a free Census Data API key in `OPENCIVICQUERY_CENSUS_API_KEY`; the key is never part of a link, a snapshot, or a log line, so a reader who reruns a query adds their own. This product uses the Census Bureau Data API but is not endorsed or certified by the Census Bureau.

## Meeting records from Legistar

Many cities and counties publish their meetings through Granicus [Legistar](https://webapi.legistar.com/Home/Examples). Four tools read its public Web API, which most jurisdictions leave open without a key:

- `find_meetings` lists the meetings of a council, committee, board, or commission in a date range, with agenda and minutes PDF links, the minutes status, and the meeting page.
- `get_meeting_items` lists one meeting’s agenda items with the action, result, tally, mover, and seconder the clerk recorded.
- `get_item_votes` lists each member’s recorded vote on one item.
- `search_legislation` finds ordinances, resolutions, and reports by words in the title or by file number, with a link to each one’s page.

For the words inside a San Francisco file and its attachments, see [Documents and what they say](#documents-and-what-they-say).

The caller names a Legistar client, the first part of the jurisdiction’s Legistar address, such as `oakland` for oakland.legistar.com. Requests go to `webapi.legistar.com`; the client name is checked against a strict pattern before it becomes part of the path. For a client whose API copy is stale or cannot answer, the tools also read that client’s own public pages, as described below. Answers carry the same evidence as a dataset query, and the warnings come from the Legistar documentation or the source’s own responses: the API returns only records the clerk marked public, records can change after retrieval and minutes carry a status such as DRAFT, an empty result or tally does not mean nothing happened, and the legislation search matches text inside longer words. Replies are capped at 1,000 records, Legistar’s own limit, and a full page is reported as truncated.

Some jurisdictions, including New York City and Philadelphia, require their own Legistar token. A server can hold one per jurisdiction in `OPENCIVICQUERY_LEGISTAR_TOKEN_<CLIENT>`, such as `OPENCIVICQUERY_LEGISTAR_TOKEN_NYC`; it goes only into the outgoing request, never into a link, a snapshot, or a log line, and the answer says that a reader needs a token of their own to rerun the link. The tools return the agenda and minutes links and leave meeting video and captions to the jurisdiction’s own site.

A jurisdiction’s API copy can stop updating while its website stays current. San Francisco’s API copy (client `sfgov`) holds no matter introduced after September 2020, and its events resource answers every request with a settings error. So `search_legislation` also asks for the client’s newest matter. When that is more than 180 days old, or the API answers with a settings error, the tools read the client’s public Legistar pages instead and say so first in the answer. When the pages cannot be read, `search_legislation` returns the API’s older copy under a warning that names the date it stops and says to try again, and the other tools return an error that says the site could not be read just now.

San Francisco’s unauthenticated API can also refuse requests with HTTP 403 before the tools can check the copy or read a settings error. For `sfgov`, all four tools use the same public pages in that case. If the pages cannot be read either, the tools report that the source is unavailable.

For such a client the tools read four more page types on `https://<client>.legistar.com`. The Web API stays the source everywhere else.

- `search_legislation` runs the site’s advanced search on the title and the introduction dates and, when the text holds a digit, on the file or enactment number as well. It returns each matter’s file number, type, status, title, and introduced and final-action dates. It then opens the pages of the first ten matters for their sponsors. A search for one file number also returns that matter’s action history: the date, body, action, and result of each step, with the IDs of its meeting and its action.
- `get_meeting_items` reads one meeting’s page, which has one row for each action recorded on a legislative file, with file number, action, and result. A file with two actions at the meeting fills two rows, so the answer says to count files by distinct file number. It needs the meeting’s GUID as `event_guid`, which `find_meetings` and a matter’s action history both return.
- `get_item_votes` reads the meeting’s page to confirm that the item belongs to it, then reads the action’s page for each member’s vote.

The limits are stated in each answer. The search page shows 100 matters per view and the tool reads the first view, so a search with more matches is marked truncated and the answer gives the page’s own count. Matter pages past the tenth are not read, and each row says in `DetailPageRead` whether its page was. The search page cuts titles at about 600 characters. The meeting page says which view it shows; in the “Legislation only” view, procedural items stay in the agenda file. A page built differently from the ones checked, such as a grid without the expected columns or an action page without a vote table, is treated as unread and never as an empty result. Page reading has a 25-second budget inside a 50-second budget for the whole call, and each server process reads pages for one call at a time. Across all clients, API requests and public page requests start at least one second apart per server process and follow no redirect. The page budgets include that wait. An ID or GUID taken from a page is checked against a strict pattern before it is used, and no other address from a page is ever requested.

The request sequence and the page landmarks are adapted from [python-legistar-scraper](https://github.com/opencivicdata/python-legistar-scraper), under its BSD license; the notice is kept in `src/opencivicquery/sources/legistar_pages.py`. The library is not a dependency: it turns off certificate checks, follows redirects, and brings its own HTTP stack, which this server’s host rules do not allow.

When the events resource answers with such a settings error or refuses an unauthenticated `sfgov` request with HTTP 403, `find_meetings` reads the client’s public calendar page, `https://<client>.legistar.com/Calendar.aspx`, instead. The server reads only that client’s own Legistar site. The page takes its year, body and sort order from cookies that the site itself sets, shows 100 meetings per view, and lists each meeting’s agenda and minutes files and meeting page. The tool reads at most two calendar years per call, up to the page’s Next Year view, each year newest first and, when that view may continue past the start of the range, oldest first. A view counts as possibly continued when it has a pager or a full page of rows. Dates that neither view reaches, and dates past next year, are named in a warning, and the result is then marked truncated. The calendar page does not give agenda items, member votes, or the minutes status. Each meeting row carries its `EventId` and `EventGuid`, which `get_meeting_items` and `get_item_votes` take to read the meeting’s own page. Only links to the client’s own Legistar site are kept. The tool reports a source error when the page cannot be read, shows a different year, body selection or order than the one asked for, has a malformed row, or takes longer than its own 25-second budget, which ends before the service’s deadline. Each server process reads one calendar at a time, so a public instance does not load a city’s site with parallel page requests.

## SEC filings

`find_sec_filings` lists one company’s filings from the SEC’s [EDGAR submissions API](https://www.sec.gov/search-filings/edgar-application-programming-interfaces), newest first, with links to each filing index and main document. It accepts a ticker, a CIK, or an exact EDGAR company name, and when a name is not exact it returns candidates with their CIKs and picks none. The SEC asks every automated client to declare a contact, so set `OPENCIVICQUERY_SEC_CONTACT`; without it the tool refuses to run. Requests are spaced to stay under the SEC’s limit of 10 a second.

Candidate suggestions also match company names across differences in punctuation or spaces. Use
the candidate’s CIK to confirm which filer you mean.

The warnings come from the SEC’s own pages or the source’s own responses: EDGAR’s recent block holds at least a year or 1,000 filings, and a search that reaches further back is reported as partial; a company’s list includes filings others submit about it, such as insiders’ Form 4; form types match exactly, so 10-K leaves out 10-K/A; and a related company, such as a predecessor, can file under its own CIK. A row shows that a filing exists and says nothing about what it says.

## Federal awards

`search_federal_awards` searches federal prime awards on [USAspending.gov](https://www.usaspending.gov/): contracts, grants, loans, direct payments, and other assistance, by keyword, recipient, or the state and county where the work is done. Each result keeps USAspending’s own field names and links every award to its public page. The source answers only POST requests, so the response records the exact request body in place of a rerunnable link. The warnings state the official caveats that change how the numbers read: an award appears when it had activity in the date range, amounts are obligations for the whole award, Defense contracts are published 90 days late, and subawards are not included.

When you give a recipient, OpenCivicQuery keeps rows whose recipient name contains the
whole search words or whose UEI or DUNS matches exactly. Confirm the legal entity and its
identifier before you cite or total amounts. The tool checks the awards on the page it
reads. If USAspending reports more pages, the tool marks the result partial even if
none of the awards on that page pass the check.

A call returns at most 100 awards, sorted by award amount from high to low, or by subsidy
cost for loans. A partial answer states how many awards USAspending counts for the filters
and gives `next_query_args` with the next `page` and the `limit` to repeat. That
count comes before the recipient check, so it can include awards of other recipients. If
the count is unavailable, the answer says so. Paging stops before the 10,000th award,
because USAspending no longer reports correctly there whether more awards follow; narrow
the filters to reach the rest. USAspending breaks off some long answers; the tool then
reads the same awards in smaller requests and says so.

## New York City contracts and payments

`search_nyc_contracts` searches the contracts of New York City agencies on [Checkbook NYC](https://www.checkbooknyc.com/), the City Comptroller’s site. It filters by a full contract ID, a procurement ID (PIN), the agency’s three-digit code, a vendor code, or the city fiscal year in which contracts were registered, for registered or pending contracts and for expense, revenue, or all contracts. Rows give the vendor, agency, purpose, original and current amounts, amount spent, version, start, end, and registration dates, award method, contract type, and procurement ID (PIN), in Checkbook’s own field names.

The server reads one path, `/api` on `www.checkbooknyc.com`, which takes an XML request body by POST and answers in XML, as the [interface reference](https://github.com/NYCComptroller/Checkbook/blob/master/source/web/modules/custom/checkbook_api/src/HTMLDocumenation/contracts.html) in the Comptroller’s repository describes. It needs no key, never follows a redirect, runs one lookup at a time per process with at least one second between requests, and pauses for 60 seconds after HTTP 429. The contract and payment tools share that one queue, and each request waits up to 35 seconds for an answer. Every value a caller gives passes a strict pattern and is escaped before it enters the request body. The response records that body as the query, since there is no rerunnable link. An answer that is not the interface’s XML is reported as the source being unavailable, and nothing is retried.

Checkbook matches a contract ID as the start of an ID, so the tool keeps exact matches only. The interface has no vendor name filter. `vendor_name` keeps the rows, among those the other filters return, whose vendor name holds the words as whole words (the subcontractor’s name on a subcontractor row), and the answer lists the distinct vendor names it kept. With `vendor_name`, each call checks up to 2,000 rows and returns at most `limit` matches; when it reaches `limit` first, the next page starts at the row after the last match. A vendor code matches the vendor as a prime vendor or as a subcontractor. Registered expense contracts fill one row for the prime vendor and one for each subcontractor, so contracts are counted by distinct ID. Without a fiscal year, each contract shows its latest registered version; with one, the rows are contracts registered that year as they stood then. The interface does not list a contract’s amendments one by one, and it reports no update time. When Checkbook counts more rows than one call reads, the answer is partial and gives `next_query_args` with the offset of the next page.

Checkbook matches a PIN exactly, as the notice or the contract gives it. It may hold a contract’s current version under the PIN with an amendment suffix: on 2026-12-26, PIN 00226W0002001A002 found contract CT100220268801960 at version 12 and 00226W0002001 found nothing, while 85626W0045001 found CT185620268807164 at version 5. An answer with no match for a PIN says so, and the tool does not try other forms of the PIN.

`search_nyc_spending` searches the payments of New York City agencies on Checkbook NYC, as the [spending interface reference](https://github.com/NYCComptroller/Checkbook/blob/master/source/web/modules/custom/checkbook_api/src/HTMLDocumenation/spending.html) describes them: checks and electronic funds transfers, by full contract ID, the start of a capital project code, the start of the payee’s name, the agency’s three-digit code, and the city fiscal year in which the payment was issued. A search by payee or agency needs a fiscal year; on 2026-12-26 one over all years failed on Checkbook’s side. Checkbook files a capital contract payment under the agency whose budget pays, so an agency that manages projects for others, such as the Department of Design and Construction (850), can show no capital payments; `capital_project` or `contract_id` finds them. A capital project code begins with three digits, and Checkbook matches every code that begins with the value given: 850SANDRESM1 found 186 payment rows for fiscal 2025 under the codes 850SANDRESM1100, 850SANDRESM1CD2, and 14 others, and the answer lists the codes it found. Rows give the issue date, amount, payee, contract ID, agency, department, budget code, expense category, spending category, capital project, and document ID, in Checkbook’s own field names. One row is one line of a payment, and one payment can fill several rows with the same document ID, some of them identical, so payments are counted by distinct document ID and a total keeps every row. Rows come largest amount first, not by date. Rows with `sub_vendor` Yes are payments to a subcontractor under the prime contractor in `associated_prime_vendor`, and they are totaled apart from the city’s own payments. Checkbook matches `payee_name` without regard to capitals at the start of the payee’s name or of a later word in it, and the answer lists the payee names it found, since one company can be paid under several names. Payments carry the contract ID, not the PIN. They cover every spending category, payroll included, and leave out NYCEDC and NYCHA, which Checkbook keeps apart.

## State legislature bills

Two tools read bills of state legislatures from [Open States](https://docs.openstates.org/api-v3/), which compiles each legislature’s own records for the 50 states, the District of Columbia, and Puerto Rico. Both take a required `state`, the two-letter postal code, such as `CA`, `NY`, `DC`, or `PR`; any other value gets an error that lists the valid codes. `search_state_bills` finds bills in one session by words, by the member who sponsored them, or by an action on or after a date, and returns Open States’ count of matches with the first 20, most recent action first. With role `author`, a sponsor search asks for the member’s lead sponsorships, by the classification each legislature’s records give a lead sponsor: `author` in California and Indiana, `sponsor` in Colorado, Nevada, and Wyoming, and `primary`, Open States’ usual mark, in every other state. Its Indiana scraper writes `sponsor` for the member who carries a bill in the second chamber, and role `author` leaves those bills out, so the Indiana answer says to search with role `any` to find every bill the member led. Outside California the answer names the classification it kept. A legislature’s record can still mark a lead sponsor another way, so a search with role `author` outside California that finds no bill says to search again with role `any`. `get_state_bill` returns one bill’s sponsors, every recorded action, and each roll call with its tally and how each member voted. It takes the bill number as the search shows it. A hyphen between the letters and the digits counts as a space, so HB-1234 reads as HB 1234, and DC’s B 26-0001 keeps the hyphen between its digits. Without a session the tools use the newest regular session that Open States lists as begun for that state, and say so. A session has begun once its start date has come on the date where the legislature meets, so at 7 p.m. on December 6 in Sacramento a California session that starts on December 7 has not begun, although the date in UTC is already December 7. A session counts as special when Open States classifies it `special` or, with no classification, when its name says Special, Called, or Extraordinary. Every other session counts as regular, since states classify regular sessions differently: California’s are `primary`, Texas’s are `regular`, and Georgia’s and DC’s have no classification. When no regular session has begun, the tools use the newest session that has, and the answer says it is a special session.

Each row’s `legislature_url` links the bill’s page on the legislature’s own site, which is the record. The link comes from the sources Open States lists for the bill, and only a page on that legislature’s own hosts counts. A built-in table names those hosts for each state, from the bill and vote sources in Open States’ scrapers: leginfo.legislature.ca.gov for California, nysenate.gov and nyassembly.gov for New York, and dccouncil.gov for DC, for example. A host counts when it equals an entry or is a subdomain of one, and a state missing from the table gets no link. Data interfaces on those hosts never count: a host or path with api, graphql, webservices, solarapi, or .asmx, a path with a json or xml segment, such as Delaware’s /json/BillDetail/ interface, and links to .xml or .json files, such as New York’s Open Legislation API. The path is checked after its percent escapes are decoded, so /%61pi/ counts as /api/. A link with no digit in its path, query, or fragment does not count either, because a page that opens one bill or one vote names it by a bill number, a session year, or a record id. Digits in a query parameter that picks a session, a year, or a page of results, such as session=2026, do not count, since such a parameter narrows a listing. Such a link opens a home page or a listing, such as Alabama’s listing page https://alaleg.gov/legislation?session=current or the home page of Rhode Island’s status site, https://status.rilegislature.gov/. When no source passes, the row keeps its Open States page in `openstates_url`, and the answer says that Open States gave no legislature link. A roll call’s `source_url` follows the same rule. California answers name the California Legislature, and DC answers name the Council of the District of Columbia and its own record.

The API needs a free key in `OPENCIVICQUERY_OPENSTATES_API_KEY`, which the server sends only in a request header and never in a link or a snapshot. A free key allows 250 requests a day, counted in UTC, and 10 a minute, for the whole server, so a lookup sends at most two Open States requests: the bill search or the bill, and, once every six hours per process and state, that state’s list of sessions with the time Open States last updated one of its bills, which answers give as their update time. Each state’s session list is read under its own lock, so a slow read for one state does not hold up lookups for another. Each server process also keeps to 10 requests a minute itself, and refuses the eleventh without sending it. When the day’s allowance is used up, the tools say it resets at midnight UTC. The warnings come from Open States’ documentation or the source’s own responses. A sponsor name is compared exactly as each legislature records it: California records surnames, and New York records full names, so a New York search needs a sponsor’s full name, such as Brian Kavanagh. A sponsor search with no match says so and suggests the name as `get_state_bill` lists it, or the member’s Open States person id. A text search with no match says that a zero does not show that no such bill exists, because Open States’ search index can miss a whole session. The other warnings say that the action date filter has no end date, option other in a roll call counts members who did not vote yes or no, and a roll call is dated by its day where the legislature meets, so an evening floor vote that Open States records after midnight UTC keeps its local date. Some states’ roll calls carry real UTC times, such as Ohio’s 2025-06-26T00:36:00+00:00, the evening of June 25 in Columbus. Others, such as Texas’s, Georgia’s, and New York’s, carry plain dates, which are kept as given. A roll call that Open States dates with only a year, or a year and month, keeps that date and gets a warning, and a search row with an unusual bill number, such as HB 1 & 2, is kept as Open States gives it, so one odd record does not fail a whole answer. A built-in table gives each legislature’s standard offset from UTC and whether its seat keeps daylight saving time (Arizona, Hawaii, and Puerto Rico do not), so the server needs no time zone database. Open States’ hearing records for California are incomplete, so no hearing tool is offered.

The tools’ descriptions do not offer bill text or the text of any state’s codes. Bill text is read for California only; for other states the single-bill tool returns no text and says so. California bill text comes from leginfo.legislature.ca.gov; when that page refuses the request, the answer gives the process records and says the text is missing. For that text, the tool reads `/faces/billTextClient.xhtml` on `leginfo.legislature.ca.gov` over HTTPS. The session and bill number determine `bill_id`; the tool supplies no historical version selector and follows no redirect. Each server process reads one text page at a time, with at least one second between requests and a ten-second budget for the queue and page read. A separate connection carries no Open States key. The response includes the full operative text, the page link, its version header, and the text retrieval time. Strikeouts keep double tildes and italics keep asterisks. The digest and navigation stay out of the text. The evidence snapshot holds both requests and the text. If the text page cannot be read, the process records remain available and the answer is partial with null text. The source update time describes Open States only; the latest bill text does not by itself establish the law now in force. Where the LegiScan tools are offered, `get_bill_text` reads the text of a bill in any state, as [Congress bills and bill text from LegiScan](#congress-bills-and-bill-text-from-legiscan) describes.

## Congress bills and bill text from LegiScan

Three tools read [LegiScan](https://legiscan.com/legiscan), which compiles the records of Congress and of every state legislature. Open States stays the source for state bill records; LegiScan adds bills of Congress with their votes, and bill text for Congress and every state.

- `search_congress_bills` finds bills of Congress in one session by words, and returns LegiScan’s count of matches with the first 50, best match first. A longer result is marked partial.
- `get_congress_bill` returns one bill of Congress: its sponsors, every action, each text version, and each roll call with its tally and how each member voted. It takes the number as Congress writes it, such as H.R. 1, S. 5, H.Res. 10, or S.J.Res. 3, and the answer gives LegiScan’s own number too. LegiScan writes H.R. 1 as HB1 and H.Res. 1 as HR1, so HR 1 means the bill H.R. 1.
- `get_bill_text` returns the text of the newest version of one bill in Congress (`US`), a state, DC, or Puerto Rico, with the version’s type and date, the official document link, and the LegiScan page.

A server offers these tools only when it has a LegiScan API key in `OPENCIVICQUERY_LEGISCAN_API_KEY` in LegiScan’s form, 16 to 128 letters and digits, the same check the tools make before they send it. A value of another form, such as a placeholder, offers none of them, and the server logs a warning without the value. The hosted server offers them with its operator’s key, so every user of the hosted server shares that key’s allowance of 10,000 queries a month. Anyone who runs their own server sets their own key. LegiScan gives free Public API keys for personal, non-commercial use, and the Claude Desktop extension takes one in its settings, as [LegiScan in the extension](#legiscan-in-the-extension) describes. The `OPENCIVICQUERY_TOOLS` setting limits these tools like any other: when it is set, the server offers them only where it names them, and a server that names one without a key, or with a key of another form, refuses to start. This repository holds no LegiScan response; the tests use invented records in the shape that LegiScan’s API User Manual documents.

LegiScan’s interface takes the key in the link, as `key=` in the query string. The key never reaches an answer, a snapshot, an audit log, or an error. Each answer’s query lists the LegiScan calls without the key, `query_url` stays empty, errors are rebuilt without the HTTP library’s exception, and the server’s log filter replaces the key in HTTP request log lines. An error message from LegiScan loses the key in any letter case, and the whole message is withheld when the key shows in it once percent escapes, HTML character references, hex, or base64 are undone. The tools read `api.legiscan.com` only and follow no redirect.

Without a year the tools read the newest regular session that LegiScan does not mark as prefiling. LegiScan’s prefile flag says whether a session has opened. A session’s first year says little about that: California’s 2027-2028 session opened on December 7, 2026. With a year, `get_bill_text` reads the regular session that covers it, and when LegiScan lists more than one session for that year, such as Texas’s 2025 regular session and its two special sessions, each with its own HB 1, the answer names the others with their session ids. When the bill is not in the regular session of that year, the answer that it was not found names the year’s other sessions with their session ids, so a bill of a special session can be read next. `session` takes a session’s name as LegiScan lists it, such as 2025 2nd Special Session, or its session id as a number or as text, and reads that session. Every answer names the session it read. A bill number may be letters alone, as in Michigan’s House Joint Resolution A, which LegiScan numbers HJRA.

A lookup spends few queries. A bill number resolves to LegiScan’s bill id through the session’s master list in its raw form, `getMasterListRaw`, which holds only numbers and ids and stays small for Congress. Each server process keeps LegiScan’s answers in memory for as long as LegiScan’s refresh guidance allows: the session list a day, the master list and a search an hour, a bill three hours, the session’s members a week, and a roll call or a text document with no time limit, since LegiScan never changes them. Only usable answers are kept. A text document is kept under its own id and its bill’s id, so a document kept for one bill never answers for another. A refusal, a search whose count does not match its rows, a bill record whose id, state, session, or number differs from the one the master list named, a document of another bill, a document that could not be read, and a PDF with pages whose text could not be read are not kept, so the next lookup asks again. A bill record or document of another bill is an error. The first text lookup of a bill spends four queries, and a bill of Congress with three roll calls spends seven on first read and none for the next hour. Every answer says how many queries it spent, and so does an error that comes after LegiScan answered. The count covers the lookup itself: an earlier lookup that ran out of time may already have spent queries whose answers this one reuses, and a repeat within the refresh times spends again when the process has dropped its copy to make room for newer answers. A bill’s member votes stop at 800, newest roll calls first; older roll calls keep their tallies, and the answer is partial. When LegiScan reports that the key reached its limit, the tool says so and names the monthly limit.

Bill text comes from LegiScan’s copy of the official document. The newest version is the one with the latest date and, among versions of one date, the highest document id, since LegiScan numbers documents as it adds them; the format never decides which version is newest. Copies of that version in other formats, with the same date and type, are read HTML first, then PDF. When one copy cannot be read, the tool reads the next copy and says so: an empty HTML page, a short HTML note that says the HTML copy is not available and sends the reader to the PDF, or an error from LegiScan in place of the document, such as Document not found. Only such a note counts; a short bill whose text merely names PDF keeps its text, and so does any text with a section number or an enacting or resolving clause. When no copy can be read, the answer gives each copy’s reason with the official document link and the LegiScan page. An error that says the key reached its query limit still stops the lookup. HTML becomes plain text, decoded by its byte order mark, then the charset its MIME type names, then a meta charset outside HTML comments, then UTF-8, with Windows-1252 last. As the WHATWG Encoding Standard says, a page that declares ISO-8859-1, Latin-1, or US-ASCII is read as Windows-1252, and a charset name that is unknown or names no text encoding, such as base64, is passed over. pypdf extracts the text of a PDF page by page. A page that holds no text that can be extracted, such as a scanned page, or fewer than 20 letters, such as only a page number or a running header, counts as a page without text: the answer names the page, leaves its few characters out, and is partial. An answer holds about 30,000 characters of text, some 4,500 words and the same cap as MuckRock’s message text, and says when it cut the text and how many pages it read. Strikeouts and italics are lost, and a PDF’s line numbers can appear in the text. An answer holds no text for a document in another format, a document larger than 16 MB by its listed size or by its actual bytes, a scan with no text layer, or a damaged file; it gives the reason, the official link, and the LegiScan page instead. Fiscal notes, analyses, and veto messages are not bill versions, so the tool skips them. The answer gives the bill’s LegiScan title beside its description, the bill’s own longer title, and warns that for a long bill the title can name only one section or title inside it.

Every answer names LegiScan as the compiler with “LegiScan API data by LegiScan LLC, licensed under CC BY 4.0” and a link to https://creativecommons.org/licenses/by/4.0, and names Congress or the state legislature as the source of record, with a link to the official page when LegiScan gives one. A LegiScan link counts as official only on Congress’s sites (congress.gov, govinfo.gov, clerk.house.gov, and senate.gov) or on the legislature’s own hosts, from the table the state bill tools use, and only when it opens the record’s own page by the rule those tools apply to their links: one function checks both. A listing of a session’s bills, such as `https://alaleg.gov/legislation?session=2026`, a home page, and a data interface, such as an `api`, `json`, or `xml` path or a `.json` or `.xml` file, do not count. Any other link is left out, and the answer links the LegiScan page and says so.

## Nonprofit tax filings

`search_nonprofits` finds tax-exempt organizations by name in ProPublica’s [Nonprofit Explorer API](https://projects.propublica.org/nonprofits/api), which republishes the IRS list of exempt organizations, and returns each match’s EIN, city, and state. `get_nonprofit_filings` lists one organization’s Form 990, 990-EZ, and 990-PF filings, newest tax period first, with total revenue, expenses, assets, and liabilities where the IRS annual extract holds them, and a link to each filed document. The API needs no key. The warnings come from ProPublica’s documentation or the source’s own responses: the search also matches city names, a tax period is the month the fiscal year ended, the summary figures come from different lines on each form type, and the latest years often have only the filed document. ProPublica’s data terms require publications that use the data to cite ProPublica, so every answer carries that rule.

Apply `next_query_args` to the original name and state to read the next page of up to 25
organizations. Each page has its own evidence snapshot. Narrow the search if it reaches
ProPublica’s 10,000-result cap.

## San Francisco’s city website

Four tools read the content interface behind [SF.gov](https://www.sf.gov/), San Francisco’s city website, at `api.sf.gov`. It needs no key.

- `find_sfgov_news` lists one agency’s news pages, or every agency’s, in a date range, with each page’s date, type label, summary, and public link.
- `find_sfgov_meetings` lists the meeting pages of a board, commission, or department for a date range, with the page link, which carries the agenda, the files staff attached with their headings, such as minutes, and video links.
- `search_sfgov` finds pages by words in the title, or files in the document library by words in the title or description.
- `get_sfgov_page` returns the text of one news or meeting page: a news page’s body, or a meeting page’s overview and agenda items.

The caller names an agency exactly as SF.gov does, such as `Office of the Mayor` or `Police Commission`. A name that is not exact returns the names that match, and the tool never picks one. SF.gov publishes no documentation for the interface, so the caveats come from the interface’s own responses, and each answer says so. The interface cannot filter by a date range. The news tool therefore reads the 500 newest items and reports a range it could not reach as partial. The meeting tool reads up to 496 of a body’s pages and keeps the ones whose dates reach into the range; a page that covers a span of days, such as a notice that no meeting takes place for several weeks, is kept for any day of the span, and a page with no readable date is listed last in every answer with a warning. SF.gov has no minutes field, so the tool returns the attached files under the headings staff wrote and leaves it to the reader to check which file is the minutes of that meeting. A title search cannot be limited to one agency. The list and search tools read only English pages; `get_sfgov_page` reads a translated page when given its page_id and says so. Its text leaves out the files attached to single agenda items, which stay on the public page. The Board of Supervisors and its committees publish their meetings through Legistar, so use `find_meetings` with client `sfgov` for those.

The server reads the content interface behind www.sf.gov on one host, `api.sf.gov`, and identifies itself as OpenCivicQuery. It returns links to documents, public pages, and video without requesting them. Each server process runs one SF.gov lookup at a time with at most one request a second; a lookup that waits more than 20 seconds behind others is refused before it sends anything. When the site answers HTTP 429, the tool retries nothing, that process sends the site nothing for the next 60 seconds, and the answer comes from the daily copy where the process has one, or is an error that says to try again in a minute. These limits hold per process, so a deployment with two instances can send twice as much.

### The daily copy on the public instance

On the public instance, the four SF.gov tools answer from a daily copy. The copy holds the English news pages, with their text, and the meeting pages, with their agenda text and attached files, of nine agencies: the Office of the Mayor, the Controller’s Office, the Board of Supervisors, the Department of Public Health, the City Attorney, Homelessness and Supportive Housing, the Police Commission, the San Francisco Health Commission, and the Board of Appeals. Every answer from the copy names the date the copy was taken and the agencies it covers, says what it leaves out, and is marked limited, never complete. It ends with a sentence that points to the Claude Desktop extension for live results that cover every agency. An agency outside the copy gets an error that lists the agencies it covers.

The same run stores the text of Budget and Legislative Analyst reports and supervisors’ newsletters that SF.gov lists, from 2026 on, for [the document tools](#documents-and-what-they-say).

A maintainer’s computer makes the copy once a day with `opencivicquery sfgov-copy` and writes it to the server’s snapshot storage under `sfgov-copy/`. It reads with the same identity and pace as the tools, one request a second. After the first run it fetches only news pages that are new or whose listing changed, so the news and meeting pages take about 50 requests a day. The reports and newsletters add a dozen list pages and each new file, which the computer turns into text and does not keep. `operations/sfgov-copy.md` is the runbook.

## SF.gov on Claude Desktop

The OpenCivicQuery extension for Claude Desktop runs up to eleven tools on your own computer: the four SF.gov tools, two MuckRock tools, three LegiScan tools, and the two snapshot tools. Its SF.gov answers are live and cover every agency on SF.gov. The SF.gov and snapshot tools need only Claude Desktop on macOS or Windows: Claude Desktop installs the extension’s Python and packages itself. The MuckRock tools need a free MuckRock account, and the LegiScan tools need a free LegiScan key. Without a key, the extension offers eight tools. Evidence snapshots are saved under `~/.opencivicquery/snapshots`.

To install it:

1. Download [`opencivicquery-sfgov.mcpb`](https://github.com/jdzhrch/Open-Civic-Query/releases/latest/download/opencivicquery-sfgov.mcpb), the file of the latest release, or build it as shown below. Every version keeps this file name; its version is inside the file.
2. Double-click the file, or drag it into the Claude Desktop window. You can also open Settings, Extensions, Advanced settings, Install Extension, and choose the file.
3. Click Install, then ask a question about an SF.gov agency, such as “What did the Mayor’s office announce last week?”

### MuckRock in the extension

The extension runs two MuckRock tools. [MuckRock](https://www.muckrock.com/) files public records requests for its users and publishes each request, the messages with the agency, and the files the agency sent, so a reporter can find a record someone already obtained.

- `search_muckrock_requests` lists requests filed with the agencies of one city or county by words in the request title (every word must appear; MuckRock searches titles only), MuckRock status, and submission date. It searches every local jurisdiction in the state whose MuckRock name starts with the place words; San Francisco has more than one. MuckRock lists the lowest request numbers first, roughly oldest first, and offers no other order, so a long result shows the earliest requests and says so; set a submission date to reach recent ones.
- `get_muckrock_request` reads one request: its text, agency, status, the messages with the agency, oldest first, and the files the agency sent, each with a link to the file and to its DocumentCloud page.

Reading the MuckRock API needs a MuckRock account, and each newsroom uses its own; a free account is enough. Enter the username and password in Claude Desktop under Settings, Extensions, OpenCivicQuery. Claude Desktop keeps the password in the system’s secure storage and passes both to the extension when it starts. Without them the SF.gov tools work and the MuckRock tools say how to add an account. The hosted server never offers the MuckRock tools: they are offered only when the `OPENCIVICQUERY_TOOLS` setting names them, which the extension does.

The tools sign in at `accounts.muckrock.com`, read the API on `www.muckrock.com` with an identifiable User-Agent, and return links to request pages and files without requesting them. MuckRock allows 15 API requests a minute per account, so the extension runs one MuckRock lookup at a time, a search names at most ten agencies it has not seen before, and one request lookup reads at most eight message file lists and says when it left some unread; after an HTTP 429 the extension sends MuckRock nothing for a minute and retries nothing. A request whose agency MuckRock does not show to ordinary accounts keeps its agency unnamed and links MuckRock’s short address for the request. MuckRock reports no total for a search, so a long result is marked partial. Answers replace email addresses and phone numbers in request and message text with a marker and leave out user ids. One answer carries at most 30,000 characters of message text: short messages keep all their text, long ones share the rest, and no message keeps more than 4,000 characters. It lists at most 50 files. An answer with shortened text or files left out is marked partial and points to the request page for the rest. Every answer puts its rows last, after the warnings, the rules and the snapshot, so a client that reads only the start of a long answer still has the evidence.

### LegiScan in the extension

The extension runs the three [LegiScan tools](#congress-bills-and-bill-text-from-legiscan) with the user’s own LegiScan API key. Enter the key in Claude Desktop under Settings, Extensions, OpenCivicQuery. Claude Desktop keeps it in the system’s secure storage and passes it to the extension as `OPENCIVICQUERY_LEGISCAN_API_KEY`, and the extension offers the LegiScan tools only when the setting holds a key in LegiScan’s form, 16 to 128 letters and digits, the same check the tools make before they send it. Lookups in the extension spend that user’s own queries.

The extension is not packed into the Claude plugin. Claude Code loads only `python`, `node`, and `binary` bundles from a plugin, so a plugin copy would need uv installed on each computer, and chat on the web, in the desktop app, and on mobile does not load a plugin’s local servers. The plugin’s skill tells the assistant to prefer the extension’s live tools whenever they are present.

A Claude Team or Enterprise owner can offer it to every member: open Organization settings, Connectors, and the Desktop tab; click Add custom extension and choose the file; then open its menu under Custom team extensions and choose Add to team. Members then install it with one click. For a new version, raise the version in `extensions/sfgov-desktop/manifest.json`, rebuild, and use Upload new version from the same menu.

To build the file from this repository:

```bash
uv run python scripts/build_sfgov_extension.py --validate --smoke
```

The file lands in `dist/` as `opencivicquery-sfgov.mcpb`. `--validate` checks the manifest with the official MCPB tool and needs Node.js; `--smoke` unpacks the file, starts its server, and lists its tools. Each version is published as a release tagged `sfgov-desktop-v<version>`, with the file attached under exactly that name, and that release must be the repository’s Latest release: answers from the public instance’s daily copy link to `releases/latest/download/opencivicquery-sfgov.mcpb`. Publish any other release with `--latest=false`, and publish the extension’s release before deploying a server that links to it.

Every tool except `pin_snapshot` declares itself read-only, so clients such as Claude’s Cowork can run it without asking each time. A lookup still saves an evidence snapshot: on the hosted server, temporary snapshots are deleted after 90 days, while the extension keeps them under `~/.opencivicquery/snapshots` until you delete them.

## San Francisco public records requests

Many San Francisco departments take public records requests on one [NextRequest portal](https://sanfrancisco.nextrequest.com/requests) and publish the requests, their history, and the documents they release. Two tools read it, so a reporter can find a record that someone already obtained before filing a new request.

- `search_records_requests` lists published requests, newest request date first, at most 100 a call, by words in the request text (every word must appear, with no operators), department, request date, and open or closed. Department words match every portal department whose name holds them, so `Public Health` covers each of the department’s divisions, and the answer names them.
- `get_records_request` reads one request: its full text, department, status, the documents the portal lists as released with a link to each document’s page, and its public history, including the department’s reason for closing it.

The server reads the JSON interface behind the portal’s own pages on one host, `sanfrancisco.nextrequest.com`, needs no key, and identifies itself as OpenCivicQuery. It returns links to request and document pages without requesting them, and it does not open or copy the documents. The portal publishes no documentation for the interface, so the caveats come from the interface’s own responses. The portal lists only requests a department filed there and published: the Police Department and the Sheriff’s Office run their own portals, and some departments take requests by email. Requests and documents carry retention dates on the portal, so older ones can disappear; each listed document shows its date. A closed request with no documents can mean a denial, no records, records sent only to the requester, or an answer sent another way, and answers say so. Rows leave out the portal’s requester and staff contact fields, replace email addresses and phone numbers in request and history text with a marker, and keep only the date from a history event’s byline. History event text is capped the same way: at most 30,000 characters in one answer, short events whole, no event over 4,000 characters. An answer lists at most 50 documents and gives the portal’s count of the rest. An answer with shortened text or documents left out is marked partial. Names and street addresses that a requester wrote into the request stay as the portal publishes them, and every answer tells the assistant not to repeat them.

## San Francisco meeting videos and captions

`find_sfgovtv_videos` reads `/ViewPublisher.php?view_id=<id>` on
`sanfrancisco.granicus.com`. Pick one of the 82 named archives and filter by meeting date
and words in the meeting name. An exact archive name takes priority over a partial name.
The tool lists the newest 20 matches by default, up to 100 per call. Counts refer to
readable video listings that match the filters. The answer is partial if the tool
skips rows that lack a usable video link for that archive. It returns links to the video,
agenda, minutes if available, and caption file. The search never opens those links.

`get_sfgovtv_transcript` reads `/videos/<clip_id>/captions.vtt` on the same host. It
reads cues in file order and returns passages of about a minute. Use `start_time`
(`HH:MM:SS`) to begin at the first cue at or after that time. The answer provides a
time to resume when the 30,000-character limit interrupts the read. The resume time
has one-second precision, so the next call can repeat cues near the boundary. Phrase searches
match consecutive whole words across cues and ignore case and punctuation. The tool
merges overlapping or adjacent passages and reports occurrence and passage counts
separately. Live captions can misspell words or mishear names and numbers. Check each
quote against the video. A missing file leaves caption availability uncertain.

For each archive host, the server runs one lookup at a time per process, leaves at least
one second between requests, and pauses for 60 seconds after HTTP 429. A lookup leaves
the queue after 20 seconds if it cannot start. The video and caption tools read at most
8 MB per response.

## San Francisco Budget and Legislative Analyst reports

`search_budget_analyst_reports` reads `/budget-legislative-analyst-reports` on
`sfbos.archive.sf.gov`. It searches report titles and archive section years and gives the
newest 50 matches by default, up to 200 per call. Dates use `YYYY-MM-DD` or `YYYY-MM`
according to the listing’s precision. The date is empty if the listing provides neither.
Items without a section year remain in searches without year filters. The tool returns
PDF links and never opens them. The answer gives the newest readable listing date and
points to SF.gov for possible newer reports. If the tool cannot read a report entry,
the answer gives the skipped item count and marks the result partial. It reads at most
4 MB per response. For the text of reports from 2026 on, see
[Documents and what they say](#documents-and-what-they-say).

## San Francisco election results

`find_sf_election_results` reads `/results/<YYYYMMDD>w/detail.html` on
`sfelections.org`. It tries `detail.php` if the first path returns HTTP 404.
It lists release IDs and returns report file links. Both election tools default to the
newest vote count release. Use `release_id` for a specific release or `release_date`
for the latest release on that date. A pre-election zero report requires an explicit
selection. The results page also gives access to ballot images and documentation.
`get_sf_election_summary` reads the same detail page, then reads
`/results/<YYYYMMDD>/data/<release_id>/summary.xml` on
`www.sfelections.org` only if the selected release lists that exact link. It returns
registration, turnout, precinct counts, total votes, and votes and percentages for each
choice. It includes undervotes, overvotes, and the vote-for count when the XML gives them.
Named write-ins break down the aggregate write-in count when the XML lists them.
The 30,000-character row limit cuts whole contests and reports their names. The file
names a local measure by letter, such as MEASURE K, and a state measure by number; a
`contest` search for Proposition K or Prop K also finds MEASURE K, and a search that
matches nothing lists the contests in the file. `find_sf_election_results` lists
report files only and says to call `get_sf_election_summary` for the counts. A
preliminary release gives an unofficial count. Ranked-choice summary votes are first
choices. Use the same release’s ranked-choice rounds to establish the winner.

The server caps each response at 8 MB, runs one lookup at a time per process, leaves
at least one second between requests, and pauses for 60 seconds after HTTP 429.
A lookup leaves the queue after 20 seconds if it cannot start.

## SFUSD Board of Education meetings

`find_sfusd_board_meetings` and `get_sfusd_board_agenda` send read-only form posts to
`BD-GetMeetingsList?open` and `BD-GetAgenda?open` under
`https://go.boarddocs.com/ca/sfusd/Board.nsf/`. The meeting search returns the
newest 20 matches by default, up to 100. The agenda gives category and item names,
action types, and attachment flags. The tools return a link to each meeting and to
each agenda item for the reader to open; an item’s page shows its description and
its attached files. They read the agenda list only. Item details and attachments stay
on BoardDocs.

The server caps each response at 8 MB, runs one lookup at a time per process, leaves
at least one second between requests, and pauses for 60 seconds after HTTP 429.
A lookup leaves the queue after 20 seconds if it cannot start.

## Federal court opinions

`search_court_opinions` searches the [United States Courts Opinions](https://www.govinfo.gov/app/collection/uscourts) collection on GovInfo, which holds opinions from selected federal courts, generally from 2004 on. Each search returns GovInfo’s count of matching opinion documents, the top-ranked page with public GovInfo links, and caveats about coverage, ranking, and dates. It needs a free api.data.gov key in `OPENCIVICQUERY_GOVINFO_API_KEY`, which the server sends only in a request header and never in a link or a snapshot. To read what an opinion says, use the document tools below.

## Documents and what they say

Two tools look inside the documents of named sources. The first finds a document and the second reads it.

- `list_civic_documents` takes a place, `san_francisco` or `national`. Without a source it lists the sources it can read there and the national ones. With one it lists that source’s documents in a date range, or in the last 30 days when the call gives no dates. Each source comes with the page where a person finds its list and, where it matters, a note on who writes what stands there. A row that has attachments can be opened with `within`, which lists them.
- `read_civic_document` takes a document’s ID from that list and up to ten phrases, and returns the passages around them, each with its page in a PDF or its time in a meeting’s captions. Without phrases it returns the text from the beginning, up to 30,000 characters a call, for the documents it may return whole. That text shows the address of a link to another site behind its words, as “(link to …)”. A link that a PDF page gives no words for follows as “Also on page 3 (link to …)”.

| Where it is published | Documents | What comes back |
|---|---|---|
| SFGovTV | Captions of San Francisco’s board, committee and commission meetings | Passages or the whole text |
| The San Francisco Board of Supervisors’ legislation site | Legislative files and their attachments, and hearings on civil grand jury reports with the reports and the responses | Passages. The whole text too when the title shows that the government wrote it, such as legislation, a grand jury report, an analyst report or a department’s response |
| SF.gov, through [the daily copy](#the-daily-copy-on-the-public-instance) | Budget and Legislative Analyst reports and supervisors’ newsletters from 2026 on, and City Attorney announcements | Passages or the whole text |
| GovInfo | Federal court opinions | Passages or the whole text |
| [GrowSF](https://growsf.org/) and [Indivisible SF](https://indivisiblesf.org/), two San Francisco advocacy groups | Articles on the group’s own site | Up to two passages of each article |
| The [case page](https://www.aclunorcal.org/cases/pablo-sequen-v-albarran/) of the ACLU of Northern California | Motions, briefs and orders in Pablo Sequen v. Albarran, the case about arrests at immigration courts | Passages or the whole text |

Letters, news articles and meeting packets attached to legislation, and the groups’ articles, are quoted with a link. The more places a phrase has in such a document, the shorter each quote. The quotes in one answer hold at most half of the text, though a text of a few lines can come back whole. When some places are left out, the answer says how many of how many it shows.

Only legislation and court opinions have a search across documents, so a list of them needs words to look for. The words of legislative files can be searched for this year and last year; `search_legislation` finds older files by title or number. The other sources are listed by date, and each document has to be opened to know what it says. Words given to such a list are not used, and the answer says so.

Each answer says whose site a document is on, a government’s, a court’s or a group’s, and what kind of document it is. That does not say who wrote it. A legislative file can hold a resident’s letter or a news clipping, so when an attachment’s title does not name the writer, the row gives the author as unknown.

Phrases match whole words and ignore case. A phrase is also found when a line break or a page number splits it, and a web address is also found in the links behind a document’s words. Other forms of a word, such as a plural, are not looked for. A scanned file has no words to search, a meeting’s caption file can be empty, and Word, Excel and image files are not read; the tool says so. When only some pages of a PDF have no words, the answer names them. A list names what it could not read and is then marked limited. It is also marked limited when the source or the daily copy ends before the last day asked for. The Board of Supervisors’ legislation site can run weeks behind, so this is usual for legislation and grand jury hearings, and the answer gives the date the site says it is current through. Not every supervisor posts newsletters.

The server builds every address itself from a fixed list of sources and never requests one a caller supplies. Each server process sends a site at most one request a second. A large meeting packet can take up to 170 seconds to read. The server keeps no library of documents. It stores the texts in the daily copy and, as with every answer, an evidence snapshot of what it returned, and it holds the last few texts it read in memory for ten minutes, so somebody can read on without another download.

On a server of your own, the sources on SF.gov need a daily copy made with `opencivicquery sfgov-copy`. PDFs are read faster when [poppler](https://poppler.freedesktop.org/) is installed, as it is in the Docker image.

In these two tools `reporter_question` is optional. A program that asks without a person can give its name in `program`, which goes into the audit log. The Claude Desktop extension does not offer these tools.

To add a source, see [Contributing a document source](#contributing-a-document-source).

## Install

A public instance runs without login at `https://opencivicquery-1040721507408.us-west1.run.app/mcp`. The plugin connects to it and adds the **Ask Open Data** skill, which teaches the assistant how to turn a reporter’s question into a countable one, compare periods, and hand back evidence an editor can check.

For a first try, the [walkthrough](https://jdzhrch.github.io/Open-Civic-Query/walkthrough.html) connects the public instance to a free Claude account and asks five questions about one San Francisco ordinance. Each step has a screenshot.

### Claude: the plugin

The plugin has three parts: the skill, a connection to the server, and a connection to [CourtListener](https://www.courtlistener.com/help/mcp/)’s official connector for court records. Claude installs the skill with the plugin, but the OpenCivicQuery connection has to exist as a connector before the plugin can use it. CourtListener’s connector is listed in Claude’s connector directory; each person signs in to it with a free CourtListener account the first time it is used. CourtListener’s terms forbid sharing one account’s tokens across users, so the server does not proxy it.

1. **Add the connector.** In Claude’s left sidebar, click Plugins, then Add, then Add custom connector. Paste the URL above and click Continue. The sign-in method shows No sign-in. Click Add. On Team and Enterprise, an Owner adds it first in Organization settings, Connectors, and each member then connects it. The [walkthrough](https://jdzhrch.github.io/Open-Civic-Query/walkthrough.html) shows each click with a screenshot.
2. **Install the plugin.**
   - **Claude desktop app (paid plans):** in the left sidebar, click Plugins, then Add, then Add marketplace, and enter `jdzhrch/Open-Civic-Query`. Then install OpenCivicQuery.
   - **Claude Code:** run `/plugin marketplace add jdzhrch/Open-Civic-Query`, then `/plugin install opencivicquery@opencivicquery`.
   - **Organization-wide sync:** Claude’s organization sync accepts only private or internal repositories, so it cannot sync this public one directly. An organization that wants central distribution can keep a private copy of this repository and sync that. Sync runs when a pull request that raises the plugin version merges into the default branch.

### Claude: connection only

In Claude on the web or desktop, add the connector as in step 1 above: in the left sidebar, click Plugins, then Add, then Add custom connector, and paste the URL. The server’s own rules still apply; the skill is not included.

### ChatGPT

- **Business or Enterprise workspace:** an admin creates a custom app (MCP connector) with the URL above and no authentication, and copies its app ID (`asdk_app_...`). Then build the plugin package and publish it to the workspace:

  ```bash
  uv run python scripts/build_chatgpt_plugin.py --app-id asdk_app_YOUR_APP_ID
  ```

  The package in `dist/` holds the same skill as the Claude plugin. For a new version, rebuild and publish again; members do not reinstall.
- **Individual accounts:** add the URL as a custom connector in developer mode. The skill is not included.

The hosted instance caps each direct caller, such as Claude Code or a script, at 3,000 calls a day per IP address, on top of a server-wide daily cap. Claude and ChatGPT connectors reach the server from the vendors’ own addresses on behalf of many users, so their calls count only toward the server-wide cap. Audit logs record a salted hash of the caller’s IP address, never the IP address itself. They do record the street addresses sent to the geocoder, as they record every query. For heavy use, run your own copy.

## Quickstart: run it on your computer

You need [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/jdzhrch/Open-Civic-Query.git
cd Open-Civic-Query
uv sync
```

Some tools need a free key or contact first. Without them, the census data, court opinions, state bill, and SEC filing tools refuse to run, and the LegiScan tools are not offered. New York City’s Legistar needs its own token. See [Configuration](#configuration) for each setting.

### Claude Code

```bash
claude mcp add opencivicquery \
  -e OPENCIVICQUERY_CONFIG_PATH="$PWD/deployments/local.yaml" \
  -e OPENCIVICQUERY_TRANSPORT=stdio \
  -e OPENCIVICQUERY_SNAPSHOT_PATH="$HOME/.opencivicquery/snapshots" \
  -- uv --directory "$PWD" run opencivicquery-server
```

### Claude Desktop

Add this to `claude_desktop_config.json`, with your own paths:

```json
{
  "mcpServers": {
    "opencivicquery": {
      "command": "uv",
      "args": ["--directory", "/path/to/opencivicquery", "run", "opencivicquery-server"],
      "env": {
        "OPENCIVICQUERY_CONFIG_PATH": "/path/to/opencivicquery/deployments/local.yaml",
        "OPENCIVICQUERY_TRANSPORT": "stdio",
        "OPENCIVICQUERY_SNAPSHOT_PATH": "/path/to/snapshots"
      }
    }
  }
}
```

Then ask, for example: “How many residential evictions were executed in New York City in 2025, by borough?”

The local setup uses no login and no Socrata app token. Socrata serves token-less requests from a shared pool, which is enough for one person.

## Run it as a web service

ChatGPT and hosted Claude connectors need a public HTTPS address. Run the HTTP transport:

```bash
cp .env.example .env   # then edit
uv run opencivicquery-server
```

The MCP endpoint is `/mcp` and the health check is `/health`. The `Dockerfile` builds an image for Cloud Run or any container host.

This is a query-only service. Independent GET event streams at the MCP endpoint return HTTP 405 with `Allow: POST`, including requests from older clients. Normal POST initialization and tool calls work; so do health checks, OAuth discovery, and the local stdio transport. The service does not provide idle change-notification subscriptions. A server that scales to zero may take longer to answer the first request after an idle period.

## Configuration

A deployment file in `deployments/` sets:

| Setting | Meaning |
|---|---|
| `socrata.portals` | `any` for every Socrata portal, or a list of domains |
| `socrata.app_token_env` | Environment variable that holds a Socrata app token. Use one on any shared instance. |
| `limits.daily_requests` | Calls that reach a data source or read a snapshot, per UTC day, per server process |
| `limits.per_portal_per_minute` | Calls to one portal in any rolling minute, per server process |
| `limits.per_client_daily` | Calls one client may make per UTC day, per server process. A client is one IPv4 address or one IPv6 /64. Leave it out for a local install. |
| `limits.client_address` | Required with `per_client_daily`. `peer` reads the connection address; `x-forwarded-for-last` reads the last `X-Forwarded-For` entry. Use the second only behind exactly one proxy that appends the client address, as Cloud Run does. |
| `limits.shared_networks`, `limits.shared_networks_files` | Address ranges that carry many users at once, such as hosted AI connectors. Their calls skip the per-client cap and meet only the server-wide caps. Files use the `{"prefixes": [...]}` format that OpenAI publishes. |
| `packs` | Source pack files to load |
| `document_sources` | Lists of sources for the document tools, such as `../document_sources/san-francisco.yaml`, relative to the deployment file. Without any, the document tools have nothing to read. |
| `access` | Who may sign in, used only when login is on |

Environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `OPENCIVICQUERY_CONFIG_PATH` | required | Deployment file |
| `OPENCIVICQUERY_AUTH_MODE` | `open` | `open` (no login) or `oauth` (Google sign-in) |
| `OPENCIVICQUERY_TRANSPORT` | `http` | `http` or `stdio` |
| `OPENCIVICQUERY_HOST` | `127.0.0.1` | HTTP bind address. The Docker image sets `0.0.0.0`. |
| `OPENCIVICQUERY_SNAPSHOT_BACKEND` | `local` | `local` or `gcs` |
| `OPENCIVICQUERY_SNAPSHOT_PATH` | `~/.opencivicquery/snapshots` | Folder for local snapshots |
| `OPENCIVICQUERY_SNAPSHOT_BUCKET` | | Bucket for Cloud Storage snapshots |
| `OPENCIVICQUERY_SEC_CONTACT` | | Name and email the SEC asks every automated client to declare. Without it, `find_sec_filings` refuses to run. |
| `OPENCIVICQUERY_CENSUS_API_KEY` | | Free Census Data API key. Without it, the census data tool refuses to run. |
| `OPENCIVICQUERY_LEGISTAR_TOKEN_<CLIENT>` | | Legistar token for one jurisdiction that requires one, such as `OPENCIVICQUERY_LEGISTAR_TOKEN_NYC`. Underscores in the client name stand for hyphens. |
| `OPENCIVICQUERY_GOVINFO_API_KEY` | | Free api.data.gov key for GovInfo. Without it, the court opinions tool refuses to run, and the document tools cannot list court opinions. |
| `OPENCIVICQUERY_OPENSTATES_API_KEY` | | Free Open States key. Without it, the state bill tools refuse to run. |
| `OPENCIVICQUERY_MUCKROCK_USERNAME`, `OPENCIVICQUERY_MUCKROCK_PASSWORD` | | A newsroom’s own MuckRock account, which the Claude Desktop extension passes from its settings. Without them, the MuckRock tools say how to add one. |
| `OPENCIVICQUERY_LEGISCAN_API_KEY` | | LegiScan API key, 16 to 128 letters and digits. With it, the server offers the three LegiScan tools; without it, or with a value of another form, the server does not offer them. The hosted server uses its operator’s key, and the Claude Desktop extension passes the user’s own key from its settings. |
| `OPENCIVICQUERY_TOOLS` | | Comma-separated tool names. When set, the server offers only these tools. The Claude Desktop extension uses it. The MuckRock tools are offered only when this setting names them, never by default. The LegiScan tools also need `OPENCIVICQUERY_LEGISCAN_API_KEY` in LegiScan’s form, and a server that names one without such a key refuses to start. |

Login is off by default. A newsroom that wants per-reporter attribution can turn on Google sign-in; see `deployments/newsroom-with-login.example.yaml` and the OAuth variables in `.env.example`. A deployment file with an `access` section refuses to start while login is off, so a forgotten setting never opens a private instance to everyone.

The usage caps count per process and reset when that process restarts. Concurrent instances have separate counters, and repeated restarts can reset the allowance again within the same day. The platform’s instance ceiling limits concurrent capacity; it does not impose a hard daily usage or spending limit.

The public settings allow 300 calls per portal per rolling minute per server process. All
callers on that process share the allowance. `PORTAL_RATE_LIMITED` includes
`retry_after_seconds`, the earliest time to retry based on the current window. A 429
from Socrata has a separate `SOURCE_RATE_LIMITED` code and includes the source’s wait
time when the source provides one.

The per-client cap raises the cost of abuse; it does not prevent it. Someone with ten addresses, or one IPv6 block, can still use up the server process’s daily allowance. Watch actual usage and billing. The caps set no guaranteed budget.

## Contributing a source pack

1. Pick datasets reporters ask about. Find them with the `search_datasets` tool or on the portal.
2. Check each dataset against live data before you write anything: what one row represents, whether a unique key holds, which time field to use, and which values are missing or odd.
3. Write the profile: `row_grain`, `counting_guidance`, and `caveats`. Every statement must come from the agency’s own dataset or field description, or from a live query you ran, and nothing you inferred goes in. Put the basis in a comment beside each statement: `# official: <where>` or `# checked <date>: <what the query showed>`. A test fails when a statement has no basis. When the data contradicts the documentation, record what the query showed.
4. Set `checked_on` to the date you checked.
5. Add the pack to a deployment file and run the tests.

## Contributing a document source

The document tools read the sources listed in `document_sources/`, one file for each place and one for the whole country.

1. Pick a source that publishes its own words: a government, a court, or a group on its own site. News reports about others and social media stay out. A group’s site is added when newsrooms use it and a web search misses much of it, and its entry says so in `why`.
2. Add an entry to the place’s file. `key` is what callers remember a source by, so it never changes. `publisher` says whose site it is, `kind` what one document is, `url` where a person finds the list, and `reader` which reader opens it. Use `note` for what a reporter must know before quoting, such as who writes what stands there; it goes with every answer.
3. Pick the reader: `captions` for meeting captions on Granicus, `council` for legislation on Legistar, `court_opinions` for GovInfo, `sitemap` for articles that a site lists in its sitemap, `case_page` for the filings a case page links, and `city_copy` for the daily copy of SF.gov. The readers are in `src/opencivicquery/documents/readers/`. Each one asks only the sites in its own `hosts`, so a source on a new site needs its host added there, and a site of another kind needs a new reader.
4. Set `whole_text: false` where the documents may only be quoted, and `most_passages` to limit how many passages come back.
5. Check the source against the live site and set `checked_on` to that date. For a new place, also name its file under `document_sources` in a deployment file. Then run the tests.

## Plugin development

The skill lives in `plugins/opencivicquery/skills/ask-open-data/`. Its reference `where-else-to-look.md` covers records the tools cannot reach. It sets the order of help: the tools answer first, then the reporter is pointed to another tool that says it covers the record, and last to the source itself and its channel. It lists other organizations’ tools, such as state court dockets, meeting transcripts, and connectors for Congress and federal data, and the sources’ own channels, such as records requests and press offices of federal and California agencies, with what each holds, how to get access, and its published price; for some San Francisco websites it gives the steps a reporter follows by hand, and for others it names the tool or dataset that already holds the same records. Every entry names a dated source, and a test enforces it. A second reference, `san-francisco-request-channels.md`, lists the records-request and press channels of 59 San Francisco agencies, role-based only, each with the official page it came from and the date it was checked. Both the Claude plugin and the ChatGPT package use it, and the version in `plugins/opencivicquery/.claude-plugin/plugin.json` applies to both. Raise that version with every change to the skill or the connection.

## Development

```bash
uv sync
uv run pytest
uv run ruff check src tests
```

After you change dependencies, regenerate the pinned requirements:

```bash
uv export --frozen --no-dev --no-emit-project --format requirements.txt --output-file requirements.txt
```

## License

MIT. See `LICENSE`. The Legistar page reading adapts parts of python-legistar-scraper, whose BSD license notice is reproduced in `src/opencivicquery/sources/legistar_pages.py`.
