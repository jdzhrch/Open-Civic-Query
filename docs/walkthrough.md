# OpenCivicQuery walkthrough: one ordinance, five questions

This page shows one real session. A reporter opens a new free Claude account, connects OpenCivicQuery, and asks five questions about one San Francisco ordinance: file 261104, on evictions due to nuisance. Every answer below is a screenshot from that session.

OpenCivicQuery finds the records and the figures. Claude writes the answer and draws the chart.

- You need a Claude account. The free plan works.
- OpenCivicQuery needs no sign-in.
- The session ran on Dec. 12, 2026. Records change, so your answers will differ if you ask later.

## Step 0. Connect: paste one URL

1. In the left sidebar, click **Plugins**. At the top right, click **Add**, then **Add custom connector**.

   ![The Add menu on the Plugins page, with Add custom connector](walkthrough/00-2-add-menu.jpg)

2. Paste this URL and click **Continue**:

   ```
   https://opencivicquery-1040721507408.us-west1.run.app/mcp
   ```

3. The name fills in as OpenCivicQuery, and the sign-in method shows **No sign-in**. Click **Add**.

   ![The Add custom connector window. The name is OpenCivicQuery and the sign-in method is No sign-in.](walkthrough/00-4-name-no-sign-in.jpg)

4. Open a new chat. Click **+**, then **Plugins**, then **Connectors**. OpenCivicQuery is already on.

   ![The Connectors menu in a new chat. OpenCivicQuery is on.](walkthrough/00-6-connector-on-in-chat.jpg)

5. The first time Claude uses one of the tools, it asks you. Click **Allow once** or **Always allow**.

   ![Claude asks to use Search legislation from OpenCivicQuery](walkthrough/01-1-approval-prompt.jpg)

<sub>Optional: to stop these prompts, open OpenCivicQuery’s Permissions page (in the left sidebar, click **Plugins**, then **OpenCivicQuery**, then **Permissions**) and set Read-only tools to Always allow ([screenshot](walkthrough/00-8-read-only-always-allow.jpg)). If you leave a prompt unanswered, the question times out ([screenshot](walkthrough/01-2-approval-timed-out.jpg)).</sub>

How to tell it worked: the line at the top of each answer shows that Claude used OpenCivicQuery, for example “Used OpenCivicQuery integration” or “Query dataset.”

## Step 1. Where the ordinance stands: it cleared committee and awaits a final vote

Ask:

```
Where does San Francisco's proposed ordinance on evictions due to nuisance (file 261104) stand at the Board of Supervisors, and who sponsored it?
```

**What you’ll see.** The ordinance has cleared committee. Legistar, the meeting system many cities and counties use, lists its status as “Final Passage, Consent,” and there is no final vote yet. The answer names four sponsors: Supervisors Myrna Melgar, Danny Sauter, Jackie Fielder and Chyanne Chen. It sums up what the ordinance does and lists its history from Oct. 6 to Dec. 1. The Dec. 1 entry has no action recorded.

![Claude’s answer on the status and sponsors of file 261104](walkthrough/02-1-ordinance-answer-top.jpg)

**What to check.** The source is the Board’s public Legistar pages at sfgov.legistar.com. Legistar gives no update time, so the date in the answer is the day the tool read the pages. The answer links to the file’s page and gives an evidence snapshot, a saved copy of the records the tool read.

## Step 2. What people said at the hearing: quotes with timestamps you can check

Ask:

```
What did supervisors and members of the public say about this ordinance at the Land Use and Transportation Committee hearing on Nov. 16? Give me a few quotes with timestamps I can check against the video.
```

**What you’ll see.** Claude finds the hearing video on SFGovTV, San Francisco’s government TV channel. It runs 3 hours and 39 minutes. The word “nuisance” comes up in 25 caption passages. Claude sorts the quotes into opening remarks, opposition or concerns, and support. Each quote has a timestamp. In the opening remarks, a speaker says nuisance petitions rose 41% in one year.

![Claude’s answer with quotes and timestamps from the Nov. 16 hearing](walkthrough/03-1-hearing-answer-top.jpg)

**What to check.** The source is the video’s caption file. Captions are unverified and in all caps, and they rarely name the speaker. Claude names a speaker only when the captions do. Before you quote anyone, open the video at the timestamp and listen.

## Step 3. The 41% beside city notice data: a rise of about 29%, from 326 to 420 notices

Ask:

```
Speakers cited a 41% rise in nuisance evictions. Using the city's eviction notice data, how many nuisance eviction notices were filed with the Rent Board in fiscal year 2024-25 versus 2025-26?
```

**What you’ll see.** 326 notices in fiscal year 2024-25 and 420 in 2025-26, a rise of about 29%. Petitions and notices may not count the same thing. Claude lists three possible reasons for the gap with the 41% and doesn’t pick one. It suggests you get the Rent Board’s own report or ask its staff before you publish either number.

![Claude’s answer: 326 and 420 nuisance notices](walkthrough/04-1-data-check-top.jpg)

**What to check.** The source is the Eviction Notices dataset on DataSF, the city’s open data portal. Each count is a notice filed with the Rent Board. A notice doesn’t mean the tenant was evicted. The 29% is Claude’s own math, and it shows the formula. At the bottom, the answer gives the full query, a link to run it yourself and an evidence snapshot.

![The bottom of the answer: source, query, live link and evidence snapshot](walkthrough/04-3-data-check-query-evidence.jpg)

## Step 4. A chart: Claude draws seven fiscal years as a bar chart in the chat

Ask:

```
Make a bar chart of nuisance eviction notices by fiscal year, from 2019-20 through 2025-26, so I can see the longer trend.
```

**What you’ll see.** A bar chart in the chat, with a table of the seven figures under it: 333, 406, 461, 363, 289, 326 and 420. The free plan draws it too.

![A bar chart of nuisance eviction notices by fiscal year, 2019-20 to 2025-26](walkthrough/05-1-chart.jpg)

**What to check.** The bars match the table. The query and the snapshot are below the chart. The data is the same DataSF dataset as in Step 3. Claude notes that the pandemic eviction moratorium covers part of 2019-20 and all of 2020-21, so those years may not compare cleanly. It says it hasn’t tested this.

## Step 5. When a record isn’t online: Claude says so and tells you where to look

Ask:

```
How did each member of the Land Use and Transportation Committee vote when it sent the ordinance to the full board on Nov. 30?
```

**What you’ll see.** Legistar has no member-by-member vote for this action. It shows only the result, “Pass,” and that Supervisor Melgar made the motion. Claude also searches the captions of the Nov. 30 meeting video for a roll call and finds none. It suggests three places to look: the video, the committee’s minutes once the clerk posts them, or the Clerk of the Board.

![Claude’s answer that no member votes are recorded, with where to look next](walkthrough/06-1-no-votes-answer.jpg)

## Before you publish: three things for your editor

When an answer returns records, it ends with these three things:

- the exact query,
- a link to run it again, when the source offers one,
- an evidence snapshot.

Snapshots are temporary at first. Before you publish, ask Claude to pin the snapshot. Pinning saves data, so Claude asks your permission for this step.

## About this session

- It ran on Dec. 12, 2026, in a new free Claude account, with Sonnet 5.5.
- The questions never named the tool. Claude chose OpenCivicQuery on its own.
- This session did not pin a snapshot.

To use OpenCivicQuery in Claude Desktop, Claude Code or ChatGPT, see [Install](../README.md#install) in the README.
