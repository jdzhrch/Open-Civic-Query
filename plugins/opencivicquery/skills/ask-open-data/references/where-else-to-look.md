# Where else to look

The OpenCivicQuery and CourtListener tools reach free, public records that a machine may read. Many records a lead depends on sit elsewhere: behind a subscription, behind a per-page fee, or on a public website that refuses or forbids automated access. This file lists those channels so a reporter knows where a record may be and how to get it, and can tell a source which channel to check. For some websites reporters name, it also says which tool already reaches the same records.

The file holds two kinds of entries. Some are other tools: services, websites, and connectors for AI assistants that other organizations run, which describe themselves as covering government records. The rest are the sources themselves: courts, agencies, and their own websites, records-request channels, and press offices.

Every entry comes from the pages named in its Source lines, checked on the date shown. Prices change. Coverage claims are the vendor's own.

## How to use this file

- **Help in this order.** First, answer from the OpenCivicQuery and CourtListener tools. Second, where they cannot, and another tool says it covers the record, point the reporter to that tool. Last, point the reporter to the source itself and its channel. Use this file for the second and third steps, or when the reporter asks where else a record might be.
- **An Other tools line in a source's entry** names the tool entries in this file that describe coverage of the same kind of record. Give those tools before the source's own channel, and give both.
- **When a reporter names a website, look for it here before you say the tools cannot reach it.** An entry with a **The tools reach** line names the tool or the dataset that holds the same records. Find a dataset with `search_datasets` and read it with `describe_dataset` before you query it. Answer from that source, say which one you used, and then say what stays out of reach.
- **Say that OpenCivicQuery did not search the channel.** Never say a channel holds a specific record. Say what kind of records it describes itself as holding.
- **For each channel, give** what it holds, how a reporter gets access with every limit the entry lists, the published price, the date the entry was checked, and the link. When a price comes from a dated document, give that document's date too. When the price is not published, say so.
- **Where an entry gives Steps, pass them on:** the page to open, what to type or select, and which file to download. A reporter can download a file and give it to you to read. When the reporter asks you to do the lookup and you can work in their own browser, do it there: the reporter signs in and completes any CAPTCHA, and you do the rest. If the entry says the site's terms forbid automated use, tell the reporter first and let them decide. Where an entry says never to fetch a site, leave it to the reporter.
- **List every entry that fits the record type.** Entry order is not a ranking. Say which entry fits the reporter's need best and why, going by what each one holds, its access, and its price.
- **For a connector that runs on the reporter's own computer,** pass on what its entry says it needs, such as Node.js or the uv tool and a free key.
- **Where an entry says a site allows search by hand,** say so together with that entry's access limits. Never suggest a way around a CAPTCHA, a login, or a block on programs. Where a site's terms forbid automated use, follow the Steps rule above.
- **Three entries look up a named person:** the San Francisco Superior Court case lookup, the Sheriff's jail custody lookup, and the ICE Online Detainee Locator.
- **Where an entry suggests questions to ask,** pass them on with the agency's channel. For San Francisco agencies, the records-request and press channels are in [san-francisco-request-channels.md](san-francisco-request-channels.md). For federal, state, and other local agencies, the general routes are under "Government agencies" below.

## Federal court dockets and filings

CourtListener holds federal filings only when someone has added them to its RECAP Archive. These channels reach the rest.

### PACER
- **Holds:** dockets and documents from every federal district, bankruptcy, and appellate court, and a national case index.
- **Access:** a PACER account, for the registrant's own use.
- **Cost:** $0.10 a page, capped at $3 a document; transcripts have no cap; opinions are free; fees are waived when a user's charges are $30 or less in a quarter; searches are billed even when nothing matches. From 2027-01-01 the rate is $0.12 a page and the waiver $40.
- **Source:** https://pacer.uscourts.gov/pacer-pricing-how-fees-work (checked 2026-11-20, page)
- **Source:** https://www.uscourts.gov/sites/default/files/document/appendix_02_-_epa_fy2027.pdf (checked 2026-11-20, page)
- **Source:** https://pacer.uscourts.gov/policy-procedures (checked 2026-11-20, page)

### CourtListener RECAP Fetch
- **Holds:** any PACER docket or document the reporter buys through it, which it then adds to CourtListener.
- **Access:** the reporter's own CourtListener account and PACER login. The reporter still pays PACER.
- **Cost:** PACER's fees.
- **Source:** https://wiki.free.law/c/courtlistener/help/api/rest/v4/recap (checked 2026-11-20, page)

### Bloomberg Law
- **Holds:** federal and state court dockets, searchable by case, party, court, judge, filing, and keyword, with filing downloads and docket alerts. Has a Claude connector.
- **Access:** Bloomberg Law sign-in.
- **Cost:** not stated on the connector page.
- **Source:** https://claude.com/connectors/bloomberg-law (checked 2026-11-20, page)

### Midpage
- **Holds:** federal dockets retrieved from PACER on demand. Has a Claude connector.
- **Access:** a Midpage account.
- **Cost:** Professional $100 a month, Law Student $25 a month, with $25 a month in PACER credit per user and usage billing beyond it.
- **Source:** https://www.midpage.ai/pricing (checked 2026-11-20, page)
- **Source:** https://www.midpage.ai/blog/ask-your-ai-about-any-federal-case-midpage-now-retrieves-pacer-dockets-on-demand (checked 2026-11-20, page)

### Docket Alarm (part of Clio)
- **Holds:** court dockets, docket updates, case alerts, and documents. It describes complete PACER coverage of every federal district and appellate court, the Supreme Court, and state courts in more than 45 states. It says some state courts, mostly in California, charge for some documents.
- **Access:** a Docket Alarm account.
- **Cost:** free for 5 actions a week, without PACER documents; $39.99 a month plus per-use fees such as $4 a document; or $99 a user a month flat, with PACER and state court document fees billed separately.
- **Source:** https://www.docketalarm.com/pricing (checked 2026-11-20, page)
- **Source:** https://www.docketalarm.com/ (checked 2026-12-11, page)

### PacerMonitor
- **Holds:** federal dockets and documents from PACER.
- **Access:** a PacerMonitor account. The Enterprise and API plans also need the reporter's PACER credentials.
- **Cost:** Plus $49 a month and 15 cents a page; Professional $99 a month and 10 cents a page; Enterprise $499 a month for 15 users; a free account pays $5 a document.
- **Source:** https://pacermonitor.com/pricing (checked 2026-11-20, page)

### U.S. District Court for the Northern District of California
- **Holds:** its dockets and filings, in PACER. Its website also publishes three free lists: a feed of new docket entries, the filings of the last seven days, and a Cases of Interest list. Their links lead into PACER.
- **Access:** a PACER account for dockets and documents; the three lists open without a login.
- **Cost:** PACER's fees, in the PACER entry above; the lists are free.
- **The tools reach:** the opinions and orders the court publishes as opinions, through `search_court_opinions` (GovInfo), and the dockets and filings in CourtListener's RECAP Archive, through CourtListener's connector. The filings in Pablo Sequen v. Albarran that the ACLU of Northern California posts are read by `list_civic_documents` and `read_civic_document`. Filings nobody has added to RECAP stay in PACER.
- **Source:** https://ecf.cand.uscourts.gov/cgi-bin/rss_outside.pl (checked 2026-11-26, live)
- **Source:** https://cand.uscourts.gov/cases-e-filing/cases/recently-filed-case-documents (checked 2026-11-26, live)
- **Source:** https://cand.uscourts.gov/cases-e-filing/cases/cases-of-interest (checked 2026-11-26, live)

## State court records

NYSCEF's terms forbid automated access, and New York's eCourts sites block automated clients. Bloomberg Law and Docket Alarm, under federal court dockets above, also describe state court coverage.

### Trellis
- **Holds:** state court dockets; its coverage table lists 44 states and the District of Columbia. Has a Claude connector.
- **Access:** a Trellis account. A free account works up to an unstated limit, then needs the paid plan.
- **Cost:** the paid plan (Lawyer Entry + Judge Analytics) is priced on Trellis's website.
- **Source:** https://support.trellis.law/trellis-law-mcp-technical-documentation (checked 2026-11-20, page)

### UniCourt
- **Holds:** cases from what it describes as more than 5,000 state and federal courts in 46 states.
- **Access:** a UniCourt account; its API only through an Enterprise agreement.
- **Cost:** Personal $59, Professional $199, Premium $399 a month; court document fees pass through.
- **Source:** https://unicourt.com/pricing (checked 2026-11-20, page)
- **Source:** https://visit.unicourt.com/court-data-api (checked 2026-11-20, page)

### judyrecords
- **Holds:** court cases; its Full-Text API covers what it describes as more than 750 million cases.
- **Access:** search on its website. Programs may use only its API, priced by its sales team.
- **Cost:** API price not published.
- **Source:** https://www.judyrecords.com/api (checked 2026-11-20, live)

### New York State courts
- **Holds:** NYSCEF holds documents e-filed in courts that take part in NYSCEF; WebCivil and the other eCourts services look up cases.
- **Access:** search by hand on NYSCEF and eCourts, both reached from nycourts.gov. NYSCEF's terms forbid bots and data mining, and both block automated clients.
- **Cost:** not stated.
- **The tools reach:** no case records. For housing cases in New York City, two city datasets hold related records, through `query_dataset`: "Evictions" (6z8x-wfk4), executed evictions since 2017 with the court index number, and "Housing Litigations" (59kj-x8nc), cases that involve HPD.
- **Other tools:** the New York housing court extract below, a free de-identified copy of landlord and tenant cases.
- **Source:** https://iappscontent.courts.state.ny.us/NYSCEF/live/termsOfUse.htm (checked 2026-11-20, live)

### New York housing court extract (OCA Data Collective)
- **Holds:** landlord and tenant cases of New York State's local civil courts, New York City's included, filed from 2016 on: causes of action, events, motions, decisions, judgments, and warrants with the dates they were issued and executed. It comes from the Office of Court Administration without names. Town and village courts are not in it.
- **Access:** CSV files on public links, with no sign-in, updated weekly. A case's court index number is replaced by a random number, so it cannot be looked up in eCourts, and a property is located only by city and ZIP code. The files are under a Creative Commons license for noncommercial use (CC BY-NC-SA 4.0) and ask for a credit line, which the README gives; a newsroom should decide whether that covers its use. Sealed cases drop out of later copies.
- **Cost:** free.
- **Steps:** open https://github.com/housing-data-coalition/oca and, under CSV Files, download oca_warrants (about 280 MB) and oca_index (about 530 MB) for each case's court, filing date, type, and status. The tables share indexnumberid. The data dictionary is in docs/csv-data-dictionary. Download a fresh copy before publishing.
- **The tools reach:** the city's executed evictions, "Evictions" (6z8x-wfk4), through `query_dataset`, with the court's real index number. The two share a field: the city's docket_number and the extract's enforcementofficerdocketnumber. No page checked says they are the same number, but on 2026-12-26 104,289 of 127,047 residential rows in the city's data (82%) had a warrant in the extract with the same docket number, leading zeros aside, and the same execution date, almost always exactly one. The share runs from 64% to 94% by year, so a row without a match does not show that no case exists.
- **Source:** https://raw.githubusercontent.com/housing-data-coalition/oca/master/README.md (checked 2026-12-26, page)
- **Source:** https://raw.githubusercontent.com/housing-data-coalition/oca/master/docs/csv-data-dictionary/oca_warrants.csv (checked 2026-12-26, page)
- **Source:** https://raw.githubusercontent.com/housing-data-coalition/oca/master/docs/oca-extract-info.pdf (checked 2026-12-26, page)
- **Source:** https://raw.githubusercontent.com/wiki/nycdb/nycdb/Dataset:-OCA-Housing-Court-Records.md (checked 2026-12-26, page)
- **Source:** https://oca-2-dev.s3.amazonaws.com/public/oca_warrants.csv (checked 2026-12-26, live)
- **Source:** https://data.cityofnewyork.us/api/views/6z8x-wfk4.json (checked 2026-12-26, live)

### Texas: re:SearchTX
- **Holds:** public state court cases statewide.
- **Access:** registration. Registered members of the public do not see residential evictions filed in justice courts or guardianship cases, and they pay document fees.
- **Cost:** document fees apply; amounts not confirmed.
- **Source:** https://www.tarrantcountytx.gov/content/dam/main/county-clerk/TXSupremeCourtTechStandards2026.pdf (checked 2026-11-20, page)

### Illinois: re:SearchIL
- **Holds:** state court cases. The public may view documents only in arbitration, eminent domain, law, law magistrate, municipal corporation, and tax cases, plus reviewing courts. Criminal, eviction, guardianship, probate, and family documents are open remotely only to Illinois lawyers and legal services providers.
- **Access:** registration.
- **Cost:** $0.10 a page, up to $3 a document (policy revised effective 2022-06-01).
- **Source:** https://efile.illinoiscourts.gov/wp-content/uploads/2022/10/Remote_Access_Policy.pdf (checked 2026-11-20, page)

### Wisconsin: WCCA
- **Holds:** Wisconsin circuit court case records.
- **Access:** machine download through a paid agreement (form Rev. 08/2022) that forbids sharing the access and requires the subscriber to update anything it published within 7 days of new data.
- **Cost:** $12,500 for 12 months.
- **Source:** https://www.wicourts.gov/courts/resources/docs/RESTagreementpaid.pdf (checked 2026-11-20, live)

### Virginia Court Data
- **Holds:** an unofficial, anonymized bulk copy of Virginia circuit and general district court cases through 2024. It says journalists can request the full data.
- **Access:** download from its website.
- **Cost:** none shown.
- **Source:** https://virginiacourtdata.org/ (checked 2026-11-20, live)

### California: San Francisco Superior Court
- **Holds:** registers of actions for civil, family law, probate, and small claims cases filed from 1987 on, with many filed civil documents such as complaints and rulings; calendars and registers of actions for criminal cases; case calendars up to 120 days ahead; and tentative rulings.
- **Access:** search by hand. Every lookup sends the visitor through a CAPTCHA first, and the Judicial Council's terms forbid bots and data mining. Civil cases are found by case number or by a party's last and first name, criminal cases by case number or attorney name. An unlawful detainer (eviction) case needs the access code from the notice to defendants, or the names of one plaintiff and one defendant with the full premises address exactly as on the complaint. Criminal documents are not open remotely under California Rules of Court rule 2.503(c), and neither are family, juvenile, guardianship, mental health, or civil harassment records. Viewing a paper file at the courthouse requires leaving a government photo ID with the clerk.
- **Cost:** viewing online is free. Copies by request go through the court's GovQA portal (account required) at $0.50 a page. A file at least two years old may be stored off-site, with a $6 retrieval fee and at least 15 business days' notice.
- **Steps:** open https://sf.courts.ca.gov/online-services and choose Case Query. The civil lookup is https://webapps.sftc.org/ci/CaseInfo.dll and the criminal lookup is https://webapps.sftc.org/crimportal/crimportal.dll; both open on the CAPTCHA.
- **The tools reach:** no case records. CourtListener does not hold California trial court dockets. The court's criminal data dashboards give aggregate counts only.
- **Other tools:** Trellis, UniCourt, Docket Alarm, and Bloomberg Law describe state court coverage; none of the pages checked names this court.
- **Ask:** the court's media mailbox, in the request channels file. Questions worth sending: whether a case file exists that the online lookup does not show, and whether the court would provide calendars, registers of actions, and indexes in bulk, which rule 2.503(g) allows. The Civil Records Division takes records requests through GovQA and lists CCCRecordsDepartment@sftc.org and 415-551-3802.
- **Source:** https://sf.courts.ca.gov/online-services (checked 2026-11-26, page)
- **Source:** https://webapps.sftc.org/ci/CaseInfo.dll (checked 2026-11-26, live)
- **Source:** https://sf.courts.ca.gov/divisions/civil-division/civil-records (checked 2026-11-26, page)
- **Source:** https://sf.courts.ca.gov/system/files/news/criminal-portal-announcement.pdf (checked 2026-11-25, page)
- **Source:** https://www.courts.ca.gov/11529.htm (checked 2026-11-25, page)
- **Source:** https://sf.courts.ca.gov/divisions/criminal/criminal-data-dashboards (checked 2026-11-25, page)

## Laws, codes, and case law

### San Francisco Municipal Code (American Legal Publishing)
- **Holds:** the San Francisco Charter and the city's codes, such as the Planning, Administrative, Police, and Health codes.
- **Access:** read in a browser. Code pages answer programs with a challenge page.
- **Cost:** free in a browser.
- **Steps:** open https://codelibrary.amlegal.com/codes/san_francisco/latest/overview, pick the code, then the article and section, or search for a section number or a phrase.
- **The tools reach:** the ordinances that amend the code, in San Francisco's Legistar, through `search_legislation` with client sfgov. An ordinance shows the change, not the consolidated code.
- **Ask:** the Clerk of the Board of Supervisors, through the board's mailbox in the request channels file: whether an amendment has taken effect, and whether the online code includes it.
- **Source:** https://codelibrary.amlegal.com/codes/san_francisco/latest/overview (checked 2026-11-26, live)
- **Source:** https://codelibrary.amlegal.com/codes/san_francisco/latest/sf_planning/0-0-0-17829 (checked 2026-11-25, live)

### Justia
- **Holds:** republished court opinions, dockets, and state and federal codes, including the California codes.
- **Access:** read in a browser. Its pages refuse programs.
- **Cost:** free.
- **The tools reach:** federal court opinions, through `search_court_opinions` (GovInfo), and federal and state case law and federal dockets, through CourtListener's connector. No tool reaches state code text. The official California code text is on leginfo.legislature.ca.gov, which a reporter reads in a browser, and the California Supreme Court and Courts of Appeal post their published opinions as PDFs on courts.ca.gov.
- **Source:** https://law.justia.com/codes/california/code-pen/part-1/title-11-5/section-422/ (checked 2026-11-26, live)
- **Source:** https://leginfo.legislature.ca.gov/ (checked 2026-11-26, live)
- **Source:** https://courts.ca.gov/opinions/publishedcitable-opinions (checked 2026-11-26, live)

### FindLaw
- **Holds:** republished state codes, federal and state court opinions, and plain-language legal explainers.
- **Access:** read in a browser. Its pages refuse plain program requests.
- **Cost:** free.
- **The tools reach:** the same as for Justia: GovInfo for federal opinions, and CourtListener for case law and federal dockets. FindLaw's code pages can lag the official text: a California Penal Code page was marked current as of 2026-01-01 when checked. Quote code text from leginfo.legislature.ca.gov. The explainers are not records, and no tool replaces them.
- **Source:** https://codes.findlaw.com/ca/penal-code/pen-sect-422/ (checked 2026-11-25, page)

## Immigration court

### TRAC Immigration
- **Holds:** immigration court and enforcement data tools: new proceedings, outcomes, backlog, representation, asylum and bond decisions, asylum decisions by judge, and ICE detention, detainers, and facilities. Each tool shows how recent its data is; some stopped updating between 2017 and 2024. The San Francisco immigration court is one court in the filters. TRAC builds its figures from EOIR records it obtains under FOIA.
- **Access:** a reporter reads it directly. The immigration tools opened without a login when checked. Its terms forbid bots, scripts, and scraping, bar building a database from its data, and bar exposing TRAC data through an AI system, so never fetch it. Reproducing a table or graph requires crediting TRAC with its full web address.
- **Cost:** opening the immigration tools is free. Paid: TRAC's fee schedule lists licenses for TRACFed and its Judge Information Center, and its subscription for news organizations costs $470 one-time setup, then a yearly fee by daily circulation: up to 150,000 is $1,465; 150,001 to 300,000 is $2,225; 300,001 to 600,000 is $3,120; 600,001 to 900,000 is $4,370. The pages checked do not say which immigration tools, if any, need a paid license.
- **Steps:** open https://tracreports.org/immigration/tools/, pick the tool that fits the question, then filter by state, court, hearing location, or nationality.
- **The tools reach:** nothing. For one person's case status, see EOIR's ACIS below.
- **Ask:** the Executive Office for Immigration Review for official counts, and TRAC for how it computed a figure.
- **Source:** https://tracreports.org/immigration/tools/ (checked 2026-11-26, page)
- **Source:** https://tracreports.org/phptools/immigration/backlog/ (checked 2026-11-25, live)
- **Source:** https://tracreports.org/notices/fee_schedule.html (checked 2026-11-25, page)
- **Source:** https://tracreports.org/notices/fee_site.html (checked 2026-11-20, page)
- **Source:** https://tracreports.org/terms/ (checked 2026-11-25, page)

### EOIR case status (ACIS)
- **Holds:** the status of one immigration court case.
- **Access:** lookup by hand with the person's A-number and nationality; the site uses a CAPTCHA.
- **Cost:** free.
- **Source:** https://acis.eoir.justice.gov/en/ (checked 2026-11-20, live)

## Elections and campaign finance

### San Francisco Department of Elections results
- **Holds:** official results for San Francisco elections back to 1995. For recent elections the reports include a Statement of the Vote by precinct, district, and neighborhood, in PDF and Excel, and a Cast Vote Record of ballot-level data, in JSON. The rounds of ranked-choice contests for city offices are published on the same election pages. File sets for older elections were not checked.
- **Access:** the election pages on sfelections.org. Election-night and canvass reports are preliminary, and the final report is the certified one.
- **Cost:** free, no login.
- **Steps:** open https://www.sf.gov/results, which lists certified results by election date from 2026 back to 1995, and follow the election's link to its page on sfelections.org, such as https://www.sfelections.org/results/20241105w/index.html for November 5, 2024. The address pattern changes by year, so start from the list. For results by precinct, district, or neighborhood, download the Statement of the Vote in Excel. For ballot-level analysis, download the Cast Vote Record. For the rounds of a ranked-choice contest, use the ranked-choice results on the same election page. State and federal contests in San Francisco also appear in the California Secretary of State's Statement of Vote, a free official source with county tables in PDF and XLSX for each statewide election; it has no city contests.
- **The tools reach:** `find_sf_election_results` lists each release's report files with links, and `get_sf_election_summary` reads a release's summary: registration, turnout, and votes and percents for each contest, with a warning on ranked-choice contests and on counts that are not final. Statements of the Vote by precinct, ranked-choice rounds, and Cast Vote Records are returned as links and not read. DataSF holds precinct boundaries and a history of ballot measures since 1907.
- **Ask:** the department lists no media contact; its general mailbox, in the request channels file, takes records requests. Questions worth sending: whether past elections have the same precinct files, and when results for a contest are final.
- **Source:** https://www.sf.gov/results (checked 2026-11-26, page)
- **Source:** https://www.sf.gov/november-5-2024-presidential-general-election-results-reporting-schedule (checked 2026-11-26, page)
- **Source:** https://www.sfelections.org/results/20241105w/index.html (checked 2026-11-26, live)
- **Source:** https://www.sos.ca.gov/elections/prior-elections/statewide-election-results (checked 2026-11-26, page)
- **Source:** https://sfelections.org/results/20261103w/detail.html (checked 2026-11-29, live)

### Ballotpedia
- **Holds:** encyclopedia pages on candidates, officeholders, elections, results, and ballot measures across the country, republished from official records.
- **Access:** read in a browser; the site refuses programs. Its data interface needs an API key from a paid package.
- **Cost:** free to read. The data interface's price is not published.
- **Steps:** open https://ballotpedia.org/San_Francisco,_California, or search the site for the candidate, the office, or the measure.
- **The tools reach:** for San Francisco candidates and committees, the Ethics Commission's campaign finance datasets on DataSF; see the Ethics Commission entry below. Official results come from the Department of Elections entry above.
- **Ask:** Ballotpedia is not an agency. Confirm a fact taken from it with the agency that produced the record, usually the Department of Elections or the Ethics Commission.
- **Source:** https://ballotpedia.org/San_Francisco,_California (checked 2026-11-26, live)
- **Source:** https://developer.ballotpedia.org/ (checked 2026-11-25, page)

### San Francisco Ethics Commission website
- **Holds:** the commission's press releases, audits, reports, agendas and minutes, enforcement settlements, and dashboards of campaign finance data.
- **Access:** its website, free. OpenCivicQuery does not read it.
- **Cost:** free.
- **The tools reach:** most of its data, on DataSF through `query_dataset`. Campaign finance: "Campaign Finance - Transactions", "Campaign Finance - Summary Totals", "Campaign Finance - Filings Received by SFEC", "Campaign Finance - San Francisco Campaign Filers", and "Campaign Finance - Public Funds Approved"; the commission's dashboards draw on these datasets. Lobbyists and campaign consultants: the commission's lobbyist and campaign consultant datasets. Fines: "Ethics Commission Enforcement Penalties Issued", one row per case with its date, respondents, violations, penalty, and a link to the settlement PDF. "Campaign Finance - Filers With Delinquent Campaign Filings" stopped updating in 2022. A search of all portals also returns "Campaign Finance Penalty Notices", which is Oregon's; never use it for San Francisco. The text of press releases, audits, minutes, and settlement PDFs stays out of reach: give the reporter the website and the settlement link from the dataset row.
- **Other tools:** CivicBand, under Public meeting transcripts below, describes campaign finance records for some municipalities.
- **Ask:** the commission lists no media contact; records requests go through the city's portal, in the request channels file.
- **Source:** https://sfethics.org/ (checked 2026-11-26, live)
- **Source:** https://sfethics.org/disclosures/campaign-finance-disclosure/campaign-finance-disclosure-data (checked 2026-11-26, page)
- **Source:** https://sfethics.org/disclosures/lobbyist-disclosure/lobbyist-disclosure-data (checked 2026-11-26, page)

## Property, permits, and planning

### San Francisco Assessor-Recorder recorded documents
- **Holds:** recorded documents such as deeds, deeds of trust, reconveyances, and liens, from 1990 on, indexed by party name, document number, document type, and Assessor's Parcel Number (block and lot). It does not search by street address. Records from before January 1, 1990 can be searched only at City Hall, room 190.
- **Access:** the search opens behind a disclaimer the visitor must accept. Viewing documents online needs a registered account with ID verification.
- **Cost:** viewing online is free after registration. A guest can buy an online copy for $1.81 a document plus a $2 card service fee. In person or by mail, a copy is $9.70 for the first page and $0.39 for each further page; certification adds $1.00.
- **Steps:** open https://recorder.sfgov.org/ and search by name, document number, document type, or block and lot.
- **The tools reach:** DataSF, to turn an address into a block and lot first: the parcels dataset of active and retired parcels (address ranges, block, lot) and "Assessor Historical Secured Property Tax Rolls" (property location, parcel number, assessed values, and the last sale date on the roll). The roll shows values and a sale date, not the owner or the recorded documents.
- **Other tools:** Regrid, below, describes parcel and ownership data nationwide. Its pages do not describe recorded documents such as deeds.
- **Ask:** the Office of the Assessor-Recorder, assessor@sfgov.org or 628-652-8100. Questions worth sending: whether the index of names and dates can be searched without registration, and whether the office offers a bulk index or a data subscription.
- **Source:** https://recorder.sfgov.org/ (checked 2026-11-26, live)
- **Source:** https://www.sf.gov/get-copies-recorded-documents (checked 2026-11-26, page)

### Regrid
- **Holds:** parcel records, which it describes as more than 160 million with full US coverage. Its Enhanced Ownership data adds owner names, mailing addresses, and deeded ownership details.
- **Access:** the Regrid Property App, with an account; a REST API; and a connector for AI assistants at https://support.regrid.com/mcp. Without a Regrid API token the connector answers only about fields and coverage. Live parcel records need a token and are billed per record. Regrid asks users to turn off model training or data sharing in their AI account first.
- **Cost:** API plan prices are not published on the pages checked. An API sandbox is free for 30 days.
- **Source:** https://regrid.com/api (checked 2026-12-11, page)
- **Source:** https://regrid.com/mcp (checked 2026-12-11, page)

### Shovels
- **Holds:** building permits, which it describes as more than 217 million from more than 4,150 jurisdictions, with contractors and properties.
- **Access:** the Shovels Online web app to search, filter, and export; an API; a command-line tool; and a Google Sheets add-on. The free plan has no downloads.
- **Cost:** Free, $0 a month for 500 credits and one year of history; Basic $599 a month; Pro $999 a month; Enterprise by quote. One credit is one record.
- **Source:** https://www.shovels.ai/ (checked 2026-12-11, page)
- **Source:** https://www.shovels.ai/pricing (checked 2026-12-11, page)

### Accela Citizen Access (San Francisco Planning)
- **Holds:** San Francisco Planning Department records, each with its attachments, such as plans and letters, and its processing timeline.
- **Access:** record pages and the Planning search open in a browser without a login. Whether every attachment opens without a login was not checked.
- **Cost:** free.
- **Steps:** open https://aca-prod.accela.com/ccsf/Cap/CapHome.aspx?module=Planning&TabName=Planning and search for the record.
- **The tools reach:** the records themselves, on DataSF through `query_dataset`: "Planning Department Records - Projects" and "Planning Department Records - Non-Projects", with record type, description, status, address, block and lot, open and close dates, and assigned planner. Building permits are not in this Accela system: use the DataSF datasets "Building Permits" and "PermitSF Permitting Data". Attachments and timelines stay out of reach: give the reporter the record's page.
- **Ask:** the Planning Department's press office, in the request channels file.
- **Source:** https://aca-prod.accela.com/ccsf/Cap/CapHome.aspx?module=Planning&TabName=Planning (checked 2026-11-26, live)

## Jail custody

### San Francisco Sheriff's jail custody lookup
- **Holds:** a lookup of who is in San Francisco County Jail custody now. A match shows the booking date, booking number, SF number, total bond, next court date, and court department. A person no longer in custody does not appear.
- **Access:** search by hand for a named person, by first and last name (at least two letters each) or by an exact SF number or booking number. It has no list or browse mode and no documented data feed.
- **Cost:** free, no account.
- **Steps:** open https://sfsheriff.com/find-person-jail. Use this address without www: the www address redirects to the homepage.
- **The tools reach:** the DataSF dataset "Sheriff Jail Bookings", which counts bookings by month and demographic group. It holds monthly bookings, not a jail population count, and no person-level fields. The daily jail population appears only as a figure on the Sheriff's Office homepage, and no archive of it as data was found.
- **Ask:** the Sheriff's Office press line or records portal, in the request channels file. Questions worth sending: the jail population on a past date, and whether daily population figures are kept as data.
- **Source:** https://sfsheriff.com/find-person-jail (checked 2026-11-26, live)
- **Source:** https://sfsheriff.com/ (checked 2026-11-25, page)

## School board meetings

### San Francisco Board of Education (BoardDocs)
- **Holds:** San Francisco Unified School District Board of Education agendas, attached documents such as resolutions, budget presentations, school plans, labor contracts, and reports, and the board's minutes.
- **Access:** BoardDocs; attached documents open in a browser.
- **Cost:** free, no login.
- **Steps:** open the district's calendar page, https://www.sfusd.edu/about-sfusd/board-education/board-meeting-calendar-and-agendas, which lists each meeting with a short agenda and a link to the full agenda on BoardDocs. Pick the meeting, then the agenda item; attached documents open from the item.
- **The tools reach:** `find_sfusd_board_meetings` lists the board's meetings since 2017, and `get_sfusd_board_agenda` reads a meeting's agenda: categories, items, action type, and whether an item has an attachment. Attached documents and minutes are not read. Video of meetings with live captions is on SFGovTV, at https://sanfrancisco.granicus.com/ViewPublisher.php?view_id=47; `find_sfgovtv_videos` with the body SFUSD Board of Education lists them, and `get_sfgovtv_transcript` reads what was said.
- **Ask:** the Board of Education Office, boardoffice@sfusd.edu or (415) 241-6427. Records requests go to the district's records mailbox, in the request channels file.
- **Source:** https://www.sfusd.edu/about-sfusd/board-education/board-meeting-calendar-and-agendas (checked 2026-11-26, page)
- **Source:** https://go.boarddocs.com/ca/sfusd/Board.nsf/Public (checked 2026-11-29, live)
- **Source:** https://sanfrancisco.granicus.com/ViewPublisher.php?view_id=47 (checked 2026-11-26, live)

## Public meeting transcripts

OpenCivicQuery reads Legistar meeting records, such as agenda items, actions, and votes. For San Francisco it also reads the live captions of meetings on SFGovTV (`find_sfgovtv_videos`, then `get_sfgovtv_transcript`); live captions are not checked and rarely name speakers, so a quote must be checked against the video. For other places, and for San Francisco records these tools do not read, these services hold meeting transcripts, agendas, minutes, or summaries.

### Hamlet
- **Holds:** meeting transcripts tied to speakers and video; it describes more than 94,000 searchable meetings in more than 1,700 cities and counties.
- **Access:** an account. Its homepage offers a paid service for teams, a free alert signup, and an API. Its connector for Claude and ChatGPT, Hamlet MCP, is in private preview and is set up on a call.
- **Cost:** not published.
- **Source:** https://www.myhamlet.com/ (checked 2026-12-11, page)

### CivicBand
- **Holds:** agendas and minutes from what it describes as 1,243 municipalities in the United States and Canada, about 16 million pages, and campaign finance records for 109 of them.
- **Access:** its website: search, or browse by place or on a map. The page showed no sign-in.
- **Cost:** no price shown; the site asks for donations.
- **Source:** https://civic.band (checked 2026-12-11, page)

### MyTown
- **Holds:** plain-English summaries of agendas and minutes from what it describes as 7,148 US cities, counties, and school districts, with links to the official records. It says the summaries are machine-written and must be checked against the linked records, and that coverage is uneven.
- **Access:** its website, by ZIP code, search, or state; a free download of the whole set; a JSON API; and mytown-mcp, a connector for AI assistants that runs on the reporter's computer and needs Python 3.10 or later and the uv tool.
- **Cost:** the website, the download, and the connector are free. No other price is published.
- **Source:** https://mytown.theboringparts.com (checked 2026-12-11, page)
- **Source:** https://pypi.org/pypi/mytown-mcp/json (checked 2026-12-11, page)

### OpenCity Record
- **Holds:** city meetings, votes, ordinances, transcripts, and permits, with each answer citing its meeting. Its states page lists all 50 states, with 330 cities in California.
- **Access:** a connector for AI assistants at https://mcp.opencityrecord.org, added in Claude as a custom connector, with a free account. Reading the website is free.
- **Cost:** Free, one city and 50 credits a month, without speaker names; Resident $9 a month for up to 3 cities; Statewide $79 a month for one state; Pro $149 a month for any 10 states; Premium $499 a month for all states. Paid plans have a 30-day trial that needs a card.
- **Source:** https://opencityrecord.org/mcp (checked 2026-12-11, page)
- **Source:** https://opencityrecord.org/states (checked 2026-12-11, page)

### Quorum Local Government
- **Holds:** meetings of all counties and of cities of 3,000 or more people, with agendas and transcripts from what it describes as more than 12,500 sources, and contact data for local officials. School boards are a separate product.
- **Access:** through a demo request or the sales team.
- **Cost:** not published.
- **Source:** https://www.quorum.us/products/local-government/ (checked 2026-12-11, page)

### LocalLens
- **Holds:** annotated meeting transcripts and summaries; its county filters cover 19 states. American Public Media owns it.
- **Access:** an account.
- **Cost:** Starter $20, Professional $38, Advanced $59 a month; Enterprise by quote.
- **Source:** https://locallens.io/ (checked 2026-11-20, page)

### GatherGov
- **Holds:** meeting transcripts, agendas, and minutes; it describes coverage of more than 10,000 jurisdictions and offers a transcript API.
- **Access:** an account; it says to start for free.
- **Cost:** not published.
- **Source:** https://gathergov.com/api (checked 2026-11-20, page)

### citymeetings.nyc
- **Holds:** New York City Council and Charter Revision Commission meetings, divided into segments with AI and human review.
- **Access:** its website.
- **Cost:** not stated.
- **Source:** https://citymeetings.nyc/ (checked 2026-11-20, page)

### CivicSearch
- **Holds:** searchable transcript snippets, with timestamps, of meetings that 613 places post on YouTube.
- **Access:** search by hand on its website. It publishes no API.
- **Cost:** free.
- **Source:** https://civicsearch.org/ (checked 2026-11-20, live)

### Documenters
- **Holds:** notes on public meetings.
- **Access:** its website. Its terms forbid automated extraction without permission.
- **Cost:** free.
- **Source:** https://www.documenters.org/terms-of-service/ (checked 2026-11-20, page)

## Other tools for federal, legislative, company, and social media records

These tools describe coverage of records that the agency entries below point to.

### Congress.gov MCP server (cyanheads)
- **Holds:** Congress.gov data: bills, amendments, laws, roll call votes, members, committees, hearings, nominations, committee reports, the Congressional Record, and CRS reports, plus the Senate's vote feed.
- **Access:** a connector for AI assistants, with a public hosted copy at https://congressgov.caseyjhand.com/mcp. Without a key it uses a shared demo key, limited to 30 requests an hour and 50 a day; a free api.data.gov key raises the limit.
- **Cost:** free; open source (Apache 2.0).
- **Source:** https://raw.githubusercontent.com/cyanheads/congressgov-mcp-server/main/README.md (checked 2026-12-11, page)

### CongressMCP
- **Holds:** bills and full bill text, votes, members, committees, hearings, nominations, and the Congressional Record, through the Congress.gov and GovInfo interfaces.
- **Access:** a connector for AI assistants that runs on the reporter's computer, started with the uv tool. It needs a free Congress.gov API key.
- **Cost:** no price published; the data interfaces are free. Its license is the Sustainable Use License.
- **Source:** https://pypi.org/pypi/congressmcp/json (checked 2026-12-11, page)

### LegiScan MCP server (sh-patterson)
- **Holds:** LegiScan's legislative data for all 50 states and Congress: bills with sponsors, history, and texts; roll call votes with each legislator's position; legislators; and full-text search.
- **Access:** a connector for AI assistants that runs on the reporter's computer through Node.js. It needs a free LegiScan account and API key; LegiScan's free Public API allows 10,000 queries a month. OpenCivicQuery's own LegiScan tools, `search_congress_bills`, `get_congress_bill`, and `get_bill_text`, use the same kind of key. The hosted server offers them with its operator's key, and all its users share that key's 10,000 queries a month. Someone who runs their own server sets their own key, and the Claude Desktop extension offers them once a reporter enters their own key.
- **Cost:** free; open source (MIT license).
- **Source:** https://raw.githubusercontent.com/sh-patterson/legiscan-mcp/main/README.md (checked 2026-12-11, page)
- **Source:** https://legiscan.com/legiscan (checked 2026-12-13, page)

### BillTrack50
- **Holds:** legislation in all 50 states, Congress, and the Washington, D.C. council, and state and federal regulations.
- **Access:** its website, which refused programs when checked; read it in a browser. It also sells an API to its raw data.
- **Cost:** not published on the pages checked.
- **Source:** https://www.billtrack50.com/llms.txt (checked 2026-12-11, page)

### Federal Register MCP
- **Holds:** Federal Register documents since 1994: proposed and final rules, notices, executive orders, and comment periods.
- **Access:** a connector for AI assistants that runs on the reporter's computer and needs Python 3.10 or later and the uv tool. No API key.
- **Cost:** free; open source (MIT license).
- **Source:** https://pypi.org/pypi/federal-register-mcp/json (checked 2026-12-11, page)

### US Government Open Data MCP (lzinga)
- **Holds:** more than 40 federal data interfaces, among them Congress.gov, the Federal Register, Justice Department news, Census, and the Bureau of Labor Statistics.
- **Access:** a connector for AI assistants that runs on the reporter's computer and needs Node.js 22 or later. More than 20 interfaces need no key; the rest use free keys.
- **Cost:** free; open source (MIT license).
- **Source:** https://raw.githubusercontent.com/lzinga/us-gov-open-data-mcp/main/README.md (checked 2026-12-11, page)

### USAFacts Data MCP
- **Holds:** data from what it describes as more than 20 government sources, among them the Bureau of Labor Statistics, Census, CDC, FEC, Treasury, and USAspending. It started with economic data.
- **Access:** a hosted connector for AI assistants at https://data.mcp.usafacts.org/mcp, with no key or token. It is in beta, with no service commitments.
- **Cost:** free.
- **Source:** https://usafacts.org/mcp/ (checked 2026-12-11, page)

### BLS Labor MCP server (cyanheads)
- **Holds:** Bureau of Labor Statistics series on jobs, unemployment, wages, and inflation, from surveys such as CPI, CPS, CES, JOLTS, PPI, and OEWS.
- **Access:** a connector for AI assistants, with a public hosted copy at https://bls-labor.caseyjhand.com/mcp. Without a key it allows 25 requests a day; a free BLS key allows 500.
- **Cost:** free; open source (Apache 2.0).
- **Source:** https://raw.githubusercontent.com/cyanheads/bls-labor-mcp-server/main/README.md (checked 2026-12-11, page)

### OpenCorporates
- **Holds:** company records from what it describes as more than 140 government registries and other official sources. Its list of registers includes the California Secretary of State.
- **Access:** search on its website; the pages checked do not say whether search is free. The API and bulk data are paid. It offers free access at scale for public-benefit projects, including investigative journalists, on request.
- **Cost:** API Essentials £2,250 a year or £225 a month; Starter £6,600 a year; Basic £12,000 a year; Enterprise and bulk data by quote.
- **Source:** https://opencorporates.com (checked 2026-12-11, page)
- **Source:** https://opencorporates.com/pricing/ (checked 2026-12-11, page)
- **Source:** https://opencorporates.com/registers (checked 2026-12-11, page)

### Scoutpost
- **Holds:** monitoring for journalists. Its scouts watch public sources on a schedule and keep what they find in a searchable knowledge base. Social Scout tracks social media accounts, including deleted posts; its price list names Instagram, X, TikTok, LinkedIn, and Facebook. Civic Scout watches councils, agendas, minutes, and PDFs.
- **Access:** its web app, with an account; also a connector for AI assistants at https://www.scoutpost.ai/mcp, a REST API, and a command-line tool.
- **Cost:** Free, $0 a month for 100 credits; Pro $10 a month for 1,000 credits; Team $50 a month for 5,000 shared credits plus 1,000 a seat. A Social Scout run on X costs 2 credits. Civic Scout needs Pro or Team and costs about 10 credits a run.
- **Source:** https://www.scoutpost.ai/overview.txt (checked 2026-12-11, page)
- **Source:** https://www.scoutpost.ai/pricing.txt (checked 2026-12-11, page)
- **Source:** https://www.scoutpost.ai/docs (checked 2026-12-11, page)

## Government agencies

When a record sits with an agency that no tool reads, send the reporter to the agency itself. These entries give the route for each level of government and apply in any US city. San Francisco's own channels are in [san-francisco-request-channels.md](san-francisco-request-channels.md).

### Federal agencies: records requests (FOIA)
- **Holds:** records of executive branch agencies, open to request under the Freedom of Information Act. FOIA does not reach Congress or the federal courts.
- **Access:** a written request that reasonably describes the records. Each agency handles its own records, and in large departments such as Justice each component handles its own; no central office answers for all of them. FOIA.gov's National FOIA Portal takes requests for most agencies and lists each agency's own route. ICE takes requests only through the SecureRelease portal (agency Department of Homeland Security, component ICE), never by email or mail. The National Archives splits requests in two: records transferred to the Archives follow its archival FOIA guide, and the Archives' own records go to FOIA@nara.gov. A reporter can ask for expedited processing when the public urgently needs the information, and for a fee waiver; each must be asked for in the request.
- **Cost:** no fee to file. An agency may charge for search and copies; there is usually no charge for the first two hours of search or the first 100 pages.
- **Steps:** open https://www.foia.gov/agency-search.html, pick the agency and, where asked, the component, and follow its instructions.
- **Ask:** the agency's FOIA Requester Service Center, about a pending request.
- **Source:** https://www.foia.gov/how-to.html (checked 2026-12-11, page)
- **Source:** https://www.foia.gov/faq.html (checked 2026-12-11, page)
- **Source:** https://www.justice.gov/oip/make-foia-request-doj (checked 2026-12-11, page)
- **Source:** https://www.ice.gov/foia/submit-request (checked 2026-12-11, page)
- **Source:** https://www.archives.gov/foia (checked 2026-12-11, page)

### Federal agencies: press offices and websites
- **Holds:** each agency's own reports, guidance, data pages, and press releases. Its newsroom or media page names the press office. Some agencies run their own document search, such as the Department of Energy's OpenNet, which holds references to about 512,000 documents, over 130,000 with full text, including information declassified after FOIA requests, and FDA's list of import alerts.
- **Access:** free in a browser. USA.gov's A to Z index gives each agency's official website and general contact; it does not list press contacts. Some agency sites refuse programs, so read them in a browser.
- **Cost:** free.
- **Steps:** find the agency at https://www.usa.gov/agency-index, open its website, and look for a page called Newsroom, Media, or Press.
- **The tools reach:** Census estimates (`get_census_data`), federal contracts and grants (`search_federal_awards`), SEC filings (`find_sec_filings`), nonprofits' IRS filings (`search_nonprofits`, `get_nonprofit_filings`), and federal court opinions (`search_court_opinions`). Agency websites are not read.
- **Other tools:** for Bureau of Labor Statistics and Census data and Justice Department news, USAFacts Data MCP, BLS Labor MCP server, and US Government Open Data MCP, above.
- **Ask:** the agency's press office, found on its newsroom page.
- **Source:** https://www.usa.gov/agency-index (checked 2026-12-11, page)
- **Source:** https://www.osti.gov/opennet/ (checked 2026-12-11, live)
- **Source:** https://www.accessdata.fda.gov/cms_ia/ialist.html (checked 2026-12-11, live)

### Federal rules, notices, and presidential documents
- **Holds:** the Federal Register, the official daily publication of federal rules, proposed rules, and notices, with executive orders and other presidential documents, from 1995 on; and the Compilation of Presidential Documents, the official record of what the White House Press Secretary releases (speeches and remarks, news conferences, statements on bill signings and vetoes, proclamations, executive orders, and nominations), from 1993 on. The White House website posts presidential actions and statements as they come out.
- **Access:** free on GovInfo, the Government Publishing Office's site. The Federal Register comes out each weekday, updated by 6 a.m.
- **Cost:** free.
- **Steps:** the Federal Register is at https://www.govinfo.gov/app/collection/fr and presidential documents at https://www.govinfo.gov/app/collection/cpd. The White House posts at https://www.whitehouse.gov/presidential-actions/ and https://www.whitehouse.gov/briefings-statements/.
- **The tools reach:** none of these.
- **Other tools:** Federal Register MCP and US Government Open Data MCP, above.
- **Source:** https://www.govinfo.gov/help/fr (checked 2026-12-11, page)
- **Source:** https://www.govinfo.gov/help/cpd (checked 2026-12-11, page)
- **Source:** https://www.whitehouse.gov/presidential-actions/ (checked 2026-12-11, live)
- **Source:** https://www.whitehouse.gov/briefings-statements/ (checked 2026-12-11, live)

### Congress: bills, hearings, and members' offices
- **Holds:** every published version of House and Senate bills from 1993 on; hearing transcripts that committees send to GovInfo, from 1995 on; committee websites with schedules and testimony; and each member's own website.
- **Access:** free. A hearing transcript can appear two months to two years after the hearing, and some committees do not send theirs to GovInfo; for those, try the committee's website.
- **Cost:** free.
- **Steps:** bills are at https://www.govinfo.gov/app/collection/bills and hearings at https://www.govinfo.gov/app/collection/chrg. Committee sites are listed at https://www.house.gov/committees and https://www.senate.gov/committees/index.htm. Members are listed at https://www.house.gov/representatives and https://www.senate.gov/senators/senators-contact.htm, with links to their own sites.
- **The tools reach:** state legislatures' bills in all 50 states, DC, and Puerto Rico (`search_state_bills`, `get_state_bill`). The LegiScan tools (`search_congress_bills`, `get_congress_bill`, `get_bill_text`) read bills of Congress, their roll calls, and bill text. The hosted server offers them with its operator's LegiScan key, and a server someone runs for themselves needs its own key. No tool reads hearings or members' offices.
- **Other tools:** Congress.gov MCP server, CongressMCP, LegiScan MCP server, BillTrack50, and US Government Open Data MCP, above.
- **Ask:** the member's or the committee's press office, on its own website.
- **Source:** https://www.govinfo.gov/help/bills (checked 2026-12-11, page)
- **Source:** https://www.govinfo.gov/help/chrg (checked 2026-12-11, page)
- **Source:** https://www.house.gov/committees (checked 2026-12-11, page)
- **Source:** https://www.senate.gov/committees/index.htm (checked 2026-12-11, page)
- **Source:** https://www.house.gov/representatives (checked 2026-12-11, page)
- **Source:** https://www.senate.gov/senators/senators-contact.htm (checked 2026-12-11, page)

### Officials' posts on social media
- **Holds:** posts that an official makes on a social media account.
- **Access:** read the post on the account page in a browser. OpenCivicQuery does not read social media. A post is not a formal action: an executive order or proclamation appears in the Federal Register and the Compilation of Presidential Documents, the official record of what the White House Press Secretary releases, and a local action appears in the body's own records.
- **Cost:** free to read.
- **Other tools:** Scoutpost, above, describes tracking social media accounts, including deleted posts.
- **Ask:** the official's press office: whether the post states a policy, and where the formal record is.
- **Source:** https://www.govinfo.gov/help/cpd (checked 2026-12-11, page)

### ICE Online Detainee Locator
- **Holds:** a lookup of people held in ICE detention.
- **Access:** search by hand for a named person: by A-number and country of birth, or by first and last name and country of birth. The page needs a browser.
- **Cost:** free.
- **Steps:** open https://locator.ice.gov/odls/.
- **The tools reach:** nothing. For immigration court and detention figures, see TRAC Immigration above.
- **Ask:** ICE's records portal, in the FOIA entry above, or ICE's newsroom at https://www.ice.gov/newsroom.
- **Source:** https://locator.ice.gov/odls/ (checked 2026-12-11, live)
- **Source:** https://www.usa.gov/agencies/u-s-immigration-and-customs-enforcement (checked 2026-12-11, page)

### IRS Tax Exempt Organization Search
- **Holds:** a tax-exempt organization's status and filings: Form 990 series returns, Form 990-N e-Postcards, Publication 78 data on which groups can receive deductible gifts, the list of automatic revocations, and determination letters. The same data sets can be downloaded in bulk.
- **Access:** search by hand by EIN or name. The search page refused program requests when checked; open it in a browser.
- **Cost:** free.
- **Steps:** open https://apps.irs.gov/app/eos/ and choose the data set from the list.
- **The tools reach:** Form 990 filings, through `search_nonprofits` and `get_nonprofit_filings`, which read ProPublica's Nonprofit Explorer, a third-party copy of IRS data. Revocations, determination letters, and Publication 78 data are not read.
- **Source:** https://www.irs.gov/charities-non-profits/search-for-tax-exempt-organizations (checked 2026-12-11, page)
- **Source:** https://www.irs.gov/charities-non-profits/tax-exempt-organization-search-bulk-data-downloads (checked 2026-12-11, page)

### California state agencies: records requests
- **Holds:** records of state departments, boards, and commissions, open to request under the California Public Records Act, which also covers cities, counties, and districts.
- **Access:** send the request to the agency that holds the record; no central office handles state requests. Each agency posts its own route. Examples: the Department of Corrections and Rehabilitation takes requests through its own GovQA portal and says it does not hold local police reports or court files; the Department of Justice (Attorney General) takes them through an online form and has 10 days to decide whether it will release records, with a possible 14 day extension.
- **Cost:** set by each agency. The Department of Justice charges 10 cents a page for copies, and its full cost when it must extract data.
- **Steps:** find the agency at https://www.ca.gov/departments/list/ and look on its site for a Public Records Act page. Corrections: https://californiacdcr.govqa.us/WEBAPP/_rs/SupportHome.aspx. Justice: https://oag.ca.gov/contact/publicrecords_form.
- **Ask:** the agency's public records coordinator, named on its records page.
- **Source:** https://www.ca.gov/departments/list/ (checked 2026-12-11, page)
- **Source:** https://www.cdcr.ca.gov/pra/ (checked 2026-12-11, page)
- **Source:** https://oag.ca.gov/consumers/general/pra (checked 2026-12-11, page)

### California state agencies: press offices and websites
- **Holds:** each agency's reports, data, and news. The Governor's newsroom posts press releases, media advisories, executive orders, and proclamations. Some agencies run their own data portals, such as the Department of Tax and Fee Administration's.
- **Access:** free in a browser. Each agency's newsroom or media page names its press contact. The Governor's contact page offers a web form, mail, and (916) 445-2841, none labeled for media.
- **Cost:** free.
- **Steps:** find the agency at https://www.ca.gov/departments/list/. Governor: https://www.gov.ca.gov/newsroom/.
- **The tools reach:** California bills and votes (`search_state_bills` and `get_state_bill` with state CA). Agency websites and the tax data portal are not read.
- **Source:** https://www.ca.gov/departments/list/ (checked 2026-12-11, page)
- **Source:** https://www.gov.ca.gov/newsroom/ (checked 2026-12-11, page)
- **Source:** https://www.gov.ca.gov/contact/ (checked 2026-12-11, page)
- **Source:** https://cdtfa.ca.gov/dataportal/ (checked 2026-12-11, live)

### California Secretary of State business search
- **Holds:** corporations, limited liability companies, and limited partnerships registered in California: name, entity number, registration date, status, addresses, and agent for service of process, with free uncertified PDF copies of filings such as Statements of Information.
- **Access:** search by hand on bizfile Online. The search page refused program requests when checked; open it in a browser.
- **Cost:** search and uncertified copies are free. Certified copies and certificates of status are $5.00 each (order form instructions revised 03/2026).
- **Steps:** open https://bizfileonline.sos.ca.gov/search/business and search by entity name or number. Entity numbers issued recently include the letter B.
- **The tools reach:** nothing.
- **Other tools:** OpenCorporates, above.
- **Source:** https://www.sos.ca.gov/business-programs/bizfile (checked 2026-12-11, page)
- **Source:** https://bpd.cdn.sos.ca.gov/pdf/be-records-requests.pdf (checked 2026-12-11, page)

### Other states, cities, counties, and districts
- **Holds:** records, meetings, and news of other state governments and of local bodies: cities, counties, school districts, transit agencies, and special districts.
- **Access:** each body takes records requests under its own state's public records law, usually on a page called Public Records Request, through a portal or a mailbox. Press contacts are on its newsroom or media page. USA.gov's state pages give each state's website, governor, and major agencies, and its local government page links a directory of cities and counties for each state.
- **Cost:** set by each body.
- **Steps:** open https://www.usa.gov/state-governments or https://www.usa.gov/local-governments and pick the state.
- **The tools reach:** meetings, agenda items, votes, and legislation where the body publishes through Legistar (`find_meetings` and the other Legistar tools, with the body's Legistar client name); bills and votes of each state's legislature (`search_state_bills`, `get_state_bill`); datasets on open data portals (`search_datasets`); and, where the MuckRock tools are available, requests others filed through MuckRock (`search_muckrock_requests`). For meeting transcripts, agendas, and minutes, see the Public meeting transcripts section above.
- **Source:** https://www.usa.gov/state-governments (checked 2026-12-11, page)
- **Source:** https://www.usa.gov/local-governments (checked 2026-12-11, page)

## San Francisco city websites

### San Francisco Board of Supervisors
- **Holds:** the board's legislation, meetings, agendas, minutes, and roll call votes on its Legistar site; the board's pages on SF.gov, with a profile page for each supervisor; and the board's former website, archived on 2026-04-20 at sfbos.archive.sf.gov. The old address sfbos.org now leads to the SF.gov page.
- **Access:** free, no login.
- **Cost:** free.
- **Steps:** legislation at https://sfgov.legistar.com/Legislation.aspx, meetings at https://sfgov.legistar.com/Calendar.aspx, and the board's page at https://www.sf.gov/departments--board-supervisors.
- **The tools reach:** meetings, agenda items, votes, and legislation through `find_meetings`, `get_meeting_items`, `get_item_votes`, and `search_legislation` with client sfgov; what was said, through `find_sfgovtv_videos` and `get_sfgovtv_transcript`; Budget and Legislative Analyst reports, through `search_budget_analyst_reports`; the text of legislation, civil grand jury reports, and, from 2026 on, analyst reports and supervisors' newsletters, and passages from other attachments, through `list_civic_documents` and `read_civic_document`; and the board's SF.gov news, through `find_sfgov_news`.
- **Other tools:** for meetings, Hamlet, CivicBand, MyTown, and Quorum Local Government, under Public meeting transcripts above.
- **Ask:** the board's mailbox, board.of.supervisors@sfgov.org, which takes records requests for the board and for each supervisor's office. Each supervisor's office contact is in the request channels file.
- **Source:** https://sfgov.legistar.com/Legislation.aspx (checked 2026-12-11, live)
- **Source:** https://www.sf.gov/departments--board-supervisors (checked 2026-12-11, page)
- **Source:** https://sfbos.archive.sf.gov/home (checked 2026-12-11, live)

### San Francisco department and commission websites
- **Holds:** what each department publishes: reports, plans, notices, and commission agendas and minutes. Most departments publish on SF.gov; when a department moved there, its old site was archived and its old address now leads to SF.gov (as for the Assessor-Recorder and the Office of Resilience and Capital Planning). These run their own sites: the SFMTA, with its Board of Directors agendas and archive; Planning, with Planning Commission agendas and minutes back to 1998; the Public Utilities Commission; Public Works; Recreation and Park, at recpark.sf.gov; SFUSD; the Treasurer and Tax Collector; the Office of Community Investment and Infrastructure; Zuckerberg San Francisco General Hospital; the Airport, with Airport Commission agendas, minutes, and recordings; and the Housing Authority. The Department of Building Inspection's Permit and Complaint Tracking System looks up building, electrical, plumbing, and boiler permits and complaints, back to the 1980s, by address, permit or complaint number, or keyword. City datasets are on DataSF. The HOPE SF site is run by the Partnership for HOPE SF, housed at the San Francisco Foundation; no city department runs it.
- **Access:** free in a browser.
- **Cost:** free.
- **The tools reach:** SF.gov news, meeting pages, and documents (`find_sfgov_news`, `find_sfgov_meetings`, `search_sfgov`, `get_sfgov_page`); meeting video and captions on SFGovTV, including the Planning Commission, the SFMTA Board, and the Housing Authority Board (`find_sfgovtv_videos`, `get_sfgovtv_transcript`); and DataSF datasets (`query_dataset`), such as "Department of Building Inspection Complaints (All Divisions)". Departments' own sites and the tracking system are not read.
- **Other tools:** for commission meetings, Hamlet, CivicBand, MyTown, and Quorum Local Government, under Public meeting transcripts above; for building permits, Shovels, under Property, permits, and planning above.
- **Ask:** the department's channels in the request channels file.
- **Source:** https://www.sf.gov/ (checked 2026-12-11, live)
- **Source:** https://www.sfmta.com/sfmta-board-directors (checked 2026-12-11, page)
- **Source:** https://sfplanning.org/planning-commission (checked 2026-12-11, page)
- **Source:** https://www.sfpuc.gov/ (checked 2026-12-11, live)
- **Source:** https://sfpublicworks.org/ (checked 2026-12-11, live)
- **Source:** https://recpark.sf.gov/ (checked 2026-12-11, live)
- **Source:** https://www.sfusd.edu/ (checked 2026-12-11, live)
- **Source:** https://sftreasurer.org/ (checked 2026-12-11, live)
- **Source:** https://sfocii.org/ (checked 2026-12-11, live)
- **Source:** https://www.zuckerbergsanfranciscogeneral.org/ (checked 2026-12-11, live)
- **Source:** https://www.flysfo.com/about/airport-commission/agendas-minutes-recordings (checked 2026-12-11, page)
- **Source:** https://sfha.org/ (checked 2026-12-11, live)
- **Source:** https://dbiweb02.sfgov.org/dbipts/ (checked 2026-12-11, live)
- **Source:** https://data.sf.gov/ (checked 2026-12-11, live)
- **Source:** https://www.hope-sf.org/ (checked 2026-12-11, page)
