# Runbook: the SF.gov daily copy

The public instance answers its SF.gov tools from a daily copy. This runbook covers
making that copy. The README section "The daily copy on the public instance" says what the
copy holds and how answers from it read.

## What runs

```bash
uv run opencivicquery sfgov-copy --bucket <snapshot-bucket>
```

The command runs once a day on a maintainer's computer. It reads, for each agency in
`DEFAULT_AGENCIES` in `src/opencivicquery/sources/sfgov_copy.py`, the agency's news pages,
the text of each, and the agency's meeting pages with their agenda text and attached files.
It writes one compressed file, `sfgov-copy/current.json.gz`, to the bucket the server keeps
its snapshots in. The bucket's lifecycle rule deletes only `temporary/`, so the copy stays
until the next run replaces it. The server reads it again every ten minutes.

After that file is written, the same command brings in the PDFs of the sources in
`document_sources/` that have `reader: city_copy` and `pages`: today the reports of the Budget
and Legislative Analyst and the supervisors' newsletters. It reads their list pages on
`www.sf.gov`, downloads from `media.api.sf.gov` each PDF dated since 2026-01-01 that it has not
stored yet, and writes the words of each as `sfgov-copy/documents/<source>/<file name>.json.gz`.
`sfgov-copy/documents/index.json.gz` says what the pages list and which of it is stored. It is
written again after every PDF, so a run that stops halfway goes on from there the next day. No
PDF stays on the computer. A run that names agencies with `--agency` leaves the PDFs out.

It sends one request a second under the server's own identity. The first run reads every
news page's text. Later runs read text only for news pages that are new or whose title,
date, type, or summary changed, and read every meeting page again in lists of 50. The first
run downloads every listed PDF, a little over 100 files of up to several megabytes; later runs
only new ones.

## Before the first run

0. Install poppler, which turns the PDFs into text: `brew install poppler`. Without it the
   command leaves the PDFs out, says so, and exits with status 1.
1. Give the computer a credential that can read and write objects under `sfgov-copy/` in the
   bucket. It needs no right to list them.
   The safest is a service account of its own whose only role is on objects under
   `sfgov-copy/` (an IAM condition on the bucket, `resource.name.startsWith(...)`). The
   command uses Google's Application Default Credentials, or, with `--key-stdin`, a service
   account key it reads as JSON from standard input, so the key never has to sit in a file.
   On macOS the key can live in the login Keychain, base64-encoded:

   ```bash
   # Prints nothing; the key passes from gcloud to the Keychain through a pipe.
   gcloud iam service-accounts keys create /dev/stdout --iam-account=<service-account> \
     | base64 | tr -d '\n' \
     | { read -r key; printf 'add-generic-password -U -s <item> -a <account> -w %s\n' "$key" \
         | security -i; }
   ```

   and each run reads it back:

   ```bash
   security find-generic-password -s <item> -w | base64 --decode \
     | uv run opencivicquery sfgov-copy --bucket <snapshot-bucket> --key-stdin
   ```
2. Count what the first run will fetch. This sends four light requests per agency, reads the
   list pages of the PDFs, and writes nothing:

   ```bash
   uv run opencivicquery sfgov-copy --path /tmp/sfgov-plan --plan
   ```

3. Try a small sample into a local folder, which never replaces the server's copy:

   ```bash
   uv run opencivicquery sfgov-copy --path /tmp/sfgov-sample --sample 3
   ```

4. Run it for real with `--bucket`. A run prints one line per agency and the number of
   requests it sent.

## Every day

`operations/sfgov-copy.launchd.plist` is a macOS launchd job that runs the command once a
day with the key from the Keychain, as above. Point it at a clone kept only for this job,
so it never runs unfinished work, and run `uv sync --frozen --no-dev` in that clone once.
The job sets its own `PATH`, because launchd's leaves out `/opt/homebrew/bin`, where poppler is.
Replace the five `__PLACEHOLDER__` values, with the Keychain item's name in
`__KEYCHAIN_ITEM__`, save it as
`~/Library/LaunchAgents/org.opencivicquery.sfgov-copy.plist`, and load it with:

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/org.opencivicquery.sfgov-copy.plist
```

launchd runs a missed job when the computer wakes. The Keychain must be unlocked, which it
is while the user is logged in. To run it once now and to stop it:

```bash
launchctl kickstart gui/$(id -u)/org.opencivicquery.sfgov-copy
launchctl bootout gui/$(id -u)/org.opencivicquery.sfgov-copy
```

To revoke the credential, delete the service account's key (or the account) in Google
Cloud and the Keychain item with `security delete-generic-password -s <item>`.

## Bringing the job's clone up to date

The clone takes new code only when somebody does this. The steps also work when the history on
GitHub was rewritten since the clone was made and `git pull` refuses to merge the two.

1. Look that the job is not running (`state = not running`) and that nobody changed files in the
   clone (the second command prints nothing):

   ```bash
   launchctl print gui/$(id -u)/org.opencivicquery.sfgov-copy | grep "state ="
   git -C <clone> status --short
   ```

2. Note the commit the clone is on, for the way back. Then move it to the published main branch
   and install what that needs:

   ```bash
   git -C <clone> rev-parse HEAD
   git -C <clone> fetch origin
   git -C <clone> checkout -B main origin/main
   uv sync --directory <clone> --frozen --no-dev
   ```

3. Try it on a scratch folder. This reads three pages of each agency and three PDFs of each
   source, and leaves the bucket alone:

   ```bash
   uv run --directory <clone> --frozen --no-dev opencivicquery sfgov-copy \
     --path /tmp/sfgov-sample --sample 3
   ```

4. When `operations/sfgov-copy.launchd.plist` changed too, make the same change in
   `~/Library/LaunchAgents/org.opencivicquery.sfgov-copy.plist` and load the job again. For a job
   from before the PDFs, the change is the `PATH`:

   ```bash
   JOB=~/Library/LaunchAgents/org.opencivicquery.sfgov-copy.plist
   /usr/libexec/PlistBuddy -c "Add :EnvironmentVariables dict" \
     -c "Add :EnvironmentVariables:PATH string /opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin" \
     "$JOB"
   plutil -lint "$JOB"
   launchctl bootout gui/$(id -u)/org.opencivicquery.sfgov-copy
   launchctl bootstrap gui/$(id -u) "$JOB"
   ```

5. Start one run with `launchctl kickstart`, as above, and read the end of the log.

The way back is `git -C <clone> checkout -B main <the commit noted in step 2>` and the same
`uv sync`. The older code writes `current.json.gz` in the same format and leaves
`sfgov-copy/documents/` alone, so the server then answers from the texts stored last, with their
date.

## When something goes wrong

- The command exits with status 1 when an agency could not be read. That agency keeps its
  pages from the previous copy, with their older date, and answers say that date.
- An HTTP 429 answer stops the run at once. The agencies not yet read keep their previous
  pages. The next day's run tries again.
- When no agency could be read and there is no earlier copy, `current.json.gz` is not written.
- A PDF that cannot be downloaded or read stays in the index as waiting and is tried again on
  the next run, and the command exits with status 1. After five in a row that the site does not
  hand out, or an HTTP 429 answer, the run ends there.
- A PDF that its page lists and that answers 404 is a gap too, and tried again on the next run.
  That alone is no failure of the run.
- A scan without words is noted once and not downloaded again.
- A list page that cannot be read, or that lists no PDF, keeps its files from the last run, and
  the document tools name the page as a gap. That alone is no failure of the run: a district
  can be without newsletters for months.
- A file that its page no longer lists stays in the index once it is stored or found to be a
  scan, so a page that starts a new year loses nothing. A file that was never read leaves it.
- After a change that makes better text out of a PDF, raise `format` of `CityIndex` in
  `src/opencivicquery/documents/city_files.py`. The next run then reads every listed PDF
  again and starts a new index, without the files that their pages no longer list. The server
  reads only its own format, so deploy it at the same time.
- A copy the server cannot read is logged on the server, and the server keeps the last copy
  it read. A copy the command cannot read is replaced by a full read on its next run.
- One news page whose text cannot be read is skipped and tried again the next day. Five in a
  row stop that agency's read, which then keeps its previous pages.
- The copy carries a format number, and the server reads only the format its own code
  writes; it keeps the last copy it read until it gets one it can read. After a change to
  the format, bring the job's clone up to date, as above, once the server that reads the new
  format is deployed. A run that finds an earlier format reads everything again.

Answers from the copy say the date it was taken, so a copy that stopped updating shows in
every answer.
