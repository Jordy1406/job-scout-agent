# job-scout-agent

A local agent that turns job postings I give it into rows for my career tracker. It extracts the fields, converts
pay to USD per month, rates fit and odds with reasons, scores each lead with the tracker's own formula, flags what
fails my criteria (remote, at least Rp18 million / month ≈ USD 1,000), and skips links already in the tracker.
Everything runs on a local model, so the cost is $0. It never applies to anything; it writes a CSV for me to review.

> **Status:** P7-01/02 done; P7-03 (accuracy against 30 of my own scores) waits for my labels. 29 offline tests.
> Live run on 4 fictional postings: a fitting remote role scored 96 (A); a low-pay role and a US-only PhD role were
> marked *Skip* with the reason; a link already in the tracker was rejected as a duplicate.

## 1. The problem

Scoring job leads by hand is slow and inconsistent: pay in lakh per year, dollars per hour or rupiah per month; time
zones written five ways; "remote" that turns out to mean "US only". I also want each score to come with a reason,
because a score without one is hard to check.

## 2. How it works

```mermaid
flowchart LR
  I["inbox/*.txt (pasted)<br/>or --url (robots.txt checked)"] --> M["llama3.2:3b<br/>JSON schema (Pydantic)<br/>1 repair retry"]
  I --> R["rules: salary, time zone,<br/>location limits, seniority"]
  M --> B["build row"]
  R -->|override where matched| B
  B --> S["tracker formula<br/>(weights from Settings)"]
  T[(career tracker<br/>read-only)] --> S
  T --> D{"duplicate link?"}
  S --> D
  D -- new --> C["out/jobs_DATE.csv<br/>(Jobs_Remote columns)"]
  D -- dup --> X[skipped]
  B --> L["out/log_DATE.jsonl<br/>fields, origin, reasons"]
```

| Field | Who decides |
|---|---|
| Company, position, work type, legal status | model (schema-validated) |
| Salary → USD/month | **rule** when the text has a known pattern (LPA, Rp … juta, $…/hr, USD … per month …); otherwise the model, but only if its numbers appear in the posting |
| Time zone, WIB overlap | **rule** (UTC±h, EST/IST/…, names such as "India Standard Time"); otherwise the model |
| Remote / accepts candidates in Indonesia | **rule** for explicit limits ("US only", "authorized to work in the US") or openness ("worldwide", "APAC"); otherwise the model |
| Skill match 1–5, odds 1–5 + reasons | model, with **guardrails**: years required > 6 → odds ≤ 2; PhD required → odds 1, skill ≤ 3 |
| Score 0–100, priority A/B/C | **code**, the same formula as the tracker (`Jobs_Remote!O:P`), including Excel's rounding |
| Stage | `Skip` when below the minimum pay, not remote, or not open to Indonesia; otherwise `Lead` |

## 3. Running it

```bash
python -m venv .venv && .venv\Scripts\activate && pip install -r requirements.txt
# Ollama with llama3.2:3b; the tracker at ../00-hub/AI_Quality_Career_Tracker.xlsx (or TRACKER_PATH)
python -m jobscout run inbox/                 # one .txt per posting; optional first lines "Link: ..." "Sumber: ..."
python -m jobscout run --url https://...      # fetched only if the site's robots.txt allows it
python -m jobscout.evaluate labels/manual.csv out/log_<date>.jsonl   # P7-03, once the labels exist
pytest                                        # 29 offline tests (model mocked)
```

Review `out/jobs_<date>.csv`, then paste the rows you want into the Jobs_Remote sheet. Real postings in `inbox/` are
git-ignored; `inbox/samples/` holds four fictional ones.

## 4. Results

**First live run (2026-11-14) failed, and the failure shaped the design.** With the plain Pydantic schema, llama3.2:3b
returned salary, time zone, remote and location as `null` for all three postings, and rated a PhD-only senior role
5/5. Fixes: every field is required in the schema sent to the model, rule-based readers handle the patterned facts,
and guardrails cap the model's judgement on seniority. Second run on the same postings:

| Posting (fictional) | USD/month | Skill | Odds | Score | Stage |
|---|---:|---:|---:|---:|---|
| AI QA Engineer, remote APAC, USD 2,000–2,800/month | 2,800 | 5 | 4 | **96 A** | Lead |
| Junior QA Tester, 3–5 LPA | 473 | 2 | 3 | 55 B | **Skip** (below minimum) |
| Senior ML Eval Scientist, US only, PhD, $180–220k/yr | 18,333 | 3 (capped) | 1 (capped) | **0** | **Skip** (not open to Indonesia) |
| Link already in the tracker (J002) | — | — | — | — | duplicate, not added |

Still wrong in that run: "Full-time employee" was extracted as legal status "Belum jelas", and the model's skill
reasons are sometimes generic. P7-03 will measure how often, against my own scores.

## 5. Design decisions

- **Rules first for patterned facts, the model for reading.** Pay, time zones and location limits follow a few
  patterns; a regex is deterministic and testable, and a 3B model was not reliable at them.
- **The tracker stays the source of truth.** Weights, the target pay and existing links are read from it, so changing
  `Settings!B6` changes the agent's scoring too. The agent never writes to the tracker.
- **Evidence over trust.** A salary from the model is dropped unless its numbers appear in the posting. Each fact's
  origin (rule / model / none) and each reason are logged.
- **Respect sites.** Default input is pasted text. URLs are fetched only when robots.txt allows it, one page at a
  time, with an identifying user agent.

## 6. Limitations

- Small local model: field extraction and the 1–5 judgements are noisy. Measured in P7-03, not assumed.
- The rule readers cover common English, Indonesian and Indian salary formats, not every one; unmatched text falls back
  to the model or stays empty.
- Currency rates are a static file (`rates.yaml`, 14 Nov 2026).
- Only four fictional postings tested so far.

## 7. Job Hunter Lite, phase 1: a fact-check guardrail for application documents

The next version of this agent will prepare a CV and cover letter per job. Before any of that, one rule has to hold:
**a tailored document may not contain a number or a tool that is not true.** Phase 1 builds that check.

- **Master CV** (`portfolio_base/master_cv.local.json`, git-ignored because it holds contact details; a fictional
  [`master_cv.example.json`](portfolio_base/master_cv.example.json) has the same shape). Every portfolio metric
  carries an **evidence quote** from the public repo it comes from; work metrics are marked self-reported.
- **Guardrail** ([`jobscout/guardrail.py`](jobscout/guardrail.py)), deterministic on purpose: percentages, ratios and
  plain numbers are checked separately (a true "12/12" does not let an invented "9/12" through), and naming a tool
  from a vocabulary of ~80 testing and engineering tools that is not in the master's skills is a violation.
- **`python -m jobscout sync-portfolio`** checks every evidence quote against the repos and every PDF in the CV
  folder (default `D:\CV_ALL`, or `--cv-dir`) against the guardrail, stores the portfolio items in SQLite
  (`out/hunter.sqlite`) and logs the run. **`python -m jobscout check-claims FILE`** checks one document.
- **SQLite store** ([`jobscout/db.py`](jobscout/db.py)) for the later phases. There is no automatic "applied"
  status: `APPLIED_BY_JORDY` is the only one, because applying stays a human action.

**First run (21 Nov 2026):** 12/12 evidence quotes found in the five portfolio READMEs; 18/18 documents in the CV
folder pass (5 CV versions + Indonesian CV, 6 resumes, 6 cover letters). The first run did not pass, and both
failures were real findings:

1. `no-go` was read as the Go language. "Go" is too ambiguous to check; only "Golang" is.
2. **In the cover letters, "11/15" came out of the PDF as "1 1/15"**: kerning split the glyphs, so a text extractor
   (and possibly an ATS) read a different number. The guardrail flagged a ratio that was not in the master. The fix
   was in the documents, not the check: kerning is now off in every CV, resume and letter, and all 18 pass.

Tests: 12 offline tests for phase 1 (invented %, ratio, count and tool rejected; names like K6 and pass@1 and letter
dates not treated as claims; dedup; evidence that disappeared from a README is flagged) plus one test that runs the
guardrail over the real documents when they are present.

Phases 2–5 (sources with public APIs only, CV selection per job, Telegram review, Gmail **drafts**, nightly report)
follow the reviewed plan; there is no auto-apply, no stealth scraping and no mass email in any phase.

## 8. Job Hunter Lite, phase 2: collecting postings from public sources

`python -m jobscout scan` reads the sources in [`sources.yaml`](sources.yaml), pre-filters each posting with explainable
rules ([`jobscout/relevance.py`](jobscout/relevance.py): role, location, pay; no model call), de-duplicates and stores
everything in the local SQLite store, and writes `out/scan_<date>.md` with the new relevant postings.
`--to-inbox N` hands the newest N to the existing local-model scoring (`python -m jobscout run inbox/`).

| Source | Access | Terms we follow |
|---|---|---|
| Remote OK, Remotive, Jobicy | public JSON API | credit the source, keep the original job link |
| We Work Remotely | public RSS (robots.txt allows) | link to the original |
| Himalayas | public JSON API, cursor paging | link to the original |
| Greenhouse, Lever, Ashby | public job-board APIs of companies listed in `sources.yaml` | only boards I list |

Not used, on purpose: LinkedIn, Indeed, Glassdoor and other sites behind logins or bot protection. No proxies, no
headless browsers, no automatic applications.

**First real scan (21 Nov 2026):** 374 postings from 5 sources, **4 relevant** (remote QA/test roles open to
Indonesia). What the first run taught the filter:

- "Linguistic Tester" passed as a QA role and "Cyprus" counted as an unclear region. Both are fixed and tested: a
  single named country now limits the role.
- **Remotive's API returns the same 16 delayed sample jobs whatever the category or search**, so it adds almost
  nothing. It stays enabled (one request) and is documented here rather than worked around.
- Most volume is irrelevant by design (general remote boards); the yield will come from the company boards once I
  list them.

Tests: 10 offline tests with fictional samples (parsers, false-friend titles, single-country limits, Jakarta on-site,
pay below target, dedup across scans, a failing source logged while the others continue).

## 9. Job Hunter Lite, phase 3: an application pack per posting, for review

`python -m jobscout prepare` (or `--id N`) turns each relevant posting in the store into a folder in
`out/applications/` with three files, and nothing else happens:

| File | What it is |
|---|---|
| the CV PDF | one of the finished versions (AI QA, SDET, LLM Eval, on-site Jakarta in English or Indonesian, freelance), chosen by explainable rules: on-site/Jakarta, Indonesian wording, model-evaluation wording, AI-product wording, otherwise automation |
| `Cover_Letter_<company>.pdf` | the letter template for that version; the posting fills only the role and company. The template is **fact-checked first**: a letter with a number or tool that is not in the master CV is not rendered |
| `card.md` | the original link and source, why the posting passed the filter, why this CV, the tools the posting names that I have and the **gaps** (never added to the CV), the guardrail result, and my steps |

Status moves to `PREPARED`. There is no step that sends or submits anything: the card ends with "apply on the
original site", and only I can set `APPLIED_BY_JORDY`.

**First run (21 Nov 2026):** 4/4 packs prepared, all with the SDET CV (automation-heavy postings), letters pass the
guardrail. The gaps it surfaced are useful on their own: Kubernetes and Gatling/TestNG for the Upgrade roles;
AWS/Azure, Kubernetes, Terraform and CircleCI for Canonical.

Tests: 6 offline tests (CV choice for six kinds of posting, gap detection, letter filling, a full pack with a fake
renderer, a letter with an invented "45%" and "Ragas" refused and left unrendered, every real template passing).

## 10. Job Hunter Lite, phase 4: review on my phone

Telegram Bot API over httpx (no new dependency); settings in `.env` (git-ignored).

| Command | What it does |
|---|---|
| `python -m jobscout telegram-setup` | prints the chat id that messaged the bot, for `TELEGRAM_CHAT_ID` |
| `python -m jobscout notify` | one card per prepared pack (role, company, CV version, gaps, original link) plus the CV and letter PDFs, with buttons; each card is sent once |
| `python -m jobscout bot` | listens for buttons and `/status`; acts only on my chat id |

The buttons only change the status in the local store: **ready** (`PENDING_REVIEW`), **skip** (`IGNORED`) and
**applied** (`APPLIED_BY_JORDY`, which records that I applied myself on the original site). With `GMAIL_USER` and a
Google **app password** in `.env`, a fourth button saves a **Gmail draft** with both PDFs attached and an empty
recipient, appended over IMAP to Drafts. There is no code path that sends a message, an email or a form.

Tests: 6 offline tests with a fake Bot API and a fake IMAP server: a card and both PDFs are sent once; buttons from
another chat are ignored; a button press makes exactly one call (the button answer); `/status` counts; an API error
message never contains the token; a draft lands in Drafts with no recipient and both attachments.
**Live check (21 Nov 2026):** 4 cards with both PDFs reached my phone; the buttons moved all 4 postings to
`PENDING_REVIEW`. The live run found two bugs the fakes had not: Telegram refuses a button answer after a few
seconds, so a press made while the bot was not running crashed it; and the crash left the remaining updates
unconfirmed. Now a late press gets a chat message instead, each update is isolated, processed updates are confirmed,
and network drops are retried (3 tries, token never in the error). Both cases have regression tests (8 in total).

## 11. Job Hunter Lite, phase 5: running it every day

| Command | What it does |
|---|---|
| `python -m jobscout report [--send]` | summary from the store: scans, new and relevant postings, packs waiting for review, replies, applications with no answer after 7 days, the most requested skill gaps, errors |
| `python -m jobscout daily` | guardrail check of the CV folder → scan → prepare (up to 5) → Telegram cards → report; each step runs even if one fails, and failures appear in the report |
| `python -m jobscout replies [--days 14]` | reads Gmail **read-only** (IMAP `readonly`, `BODY.PEEK`, so nothing is marked read, moved or deleted), matches mail to companies in my pipeline and moves them to `INTERVIEW` or `REPLIED` |
| `scripts/schedule.ps1 [-Install / -Remove]` | Windows Task Scheduler: `daily` at 07:00 and 13:00 and the bot at log-on, as my user, without elevated rights; without a switch it only shows what it would create |

**First daily run (28 Nov 2026):** guardrail 18/18 documents and 12/12 evidence quotes; 360 new postings from 5
sources, 0 relevant; the report reached Telegram. The run also found that **Jobicy now ignores its `tag` filter**
(every tag returned the same general feed) while `geo` still works, so Jobicy now asks for roles open to APAC and
"anywhere". The honest conclusion from two weeks of general boards: almost all useful leads will come from the
company boards I list in `sources.yaml`.

Tests: 4 offline tests (report numbers come from the store; the mail reader opens INBOX read-only with PEEK and never
changes flags; replies only move companies already in my pipeline and a second read changes nothing; Jobicy region
queries).

## 12. Next steps

1. P7-03: I score 30 real postings by hand (`labels/manual_TEMPLATE.csv`), then run `jobscout.evaluate`. Fix the
   prompt or the rules where it misses most, and measure again.
2. Use it weekly for lead scouting (replaces manual step E-01).
3. List 10–30 target companies' Greenhouse/Lever/Ashby boards in `sources.yaml`.

Dependencies: pydantic, httpx, openpyxl (reads the tracker), pyyaml (profile and rates), pypdf (reads finished PDFs
for the guardrail), pytest.
