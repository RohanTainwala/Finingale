# Daily Position Brief: engine

Runs on GitHub Actions from this folder and writes to the private Cloudflare
R2 bucket `finingale-briefs`. The page at finingale.com/briefs (signed in with
Cloudflare Access) uploads the evening positions and downloads the reports.
This folder is not served on finingale.com (see `.assetsignore`).

| Workflow | When | What |
|---|---|---|
| Briefs - collect filings and news | Every 15 min, 07:30 to midnight IST | Stores every NSE filing and news headline. Reads no positions. |
| Briefs - morning reports | 06:30 IST Mon to Fri (backup 07:15) | One last collection, then one PDF per account and a zip of all of them |
| Briefs - check sources | By hand | Tests every source once |

**Secrets** (Settings → Secrets and variables → Actions): `R2_ACCOUNT_ID`,
`R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`. Optional:
`ANTHROPIC_API_KEY` (two-line summaries of major filings), `MARKETAUX_API_KEY`
(wider news; also set `enabled: true` in `config.yaml`).

**Privacy.** Positions and reports live only in R2, never in this repository.
The workflows set `FININGALE_QUIET=1`, so the public run logs show counts only:
no account names, symbols or sheet contents, including in error messages.
Details of any sheet problems are on finingale.com/briefs.

**What each report contains.** Page 1: headline numbers, key takeaways, a
day-move heatmap with 1-month changes, a two-week calendar (results, record
dates, board meetings), activity by holding and company size. Then one card per
holding (3-month chart, 20-day range, RSI, scanner setups, filings and news with
summaries), deals, sector and market news, and upcoming events. Summaries and
takeaways are written by fixed rules in `desk/rules.py` from the filing text and
exchange data (no AI): a template is filled only when its pattern matches, so
nothing is invented. The same document is the PDF and the on-screen "View".

**Links.** Every link is opened when the reports are made (`desk/links.py`).
NSE documents that don't open are replaced with the company's NSE page; news
stories that are gone (404) lose their link and show the source name.

**Calendar page.** Each run also writes `calendar.json` (next 30 days, all held
stocks, no account names), shown at finingale.com/briefs/calendar.html with an
embedded TradingView economic calendar. Third-party code runs only on that page,
never on the page that shows positions.

**Sources.** NSE corporate-filing RSS feeds and Indian business-news RSS feeds
(`config.yaml`); prices are Yahoo Finance daily closes using the daily
scanner's code (`desk/vendor/scan.py`); company sizes come from the scanner's
AMFI list (`tools/scanner/amfi-mcap.csv`); NSE's daily F&O ban list and bulk
and block deal files (`desk/desklists.py`).

**Testing offline.**
```
pip install -r requirements.txt
python tests/test_desk.py
FININGALE_STORAGE_DIR=/tmp/briefs-store python cloud_run.py reports --fixture sample_data --now "2026-12-15 06:30"
```
(`sample_data/` is made-up data for tests. Put a positions file at
`/tmp/briefs-store/positions/latest` first, e.g. `sample_data/positions_sample.csv`.)
