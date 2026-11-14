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

## 7. Next steps

1. P7-03: I score 30 real postings by hand (`labels/manual_TEMPLATE.csv`), then run `jobscout.evaluate`. Fix the
   prompt or the rules where it misses most, and measure again.
2. Use it weekly for lead scouting (replaces manual step E-01).

Dependencies: pydantic, httpx, openpyxl (reads the tracker), pyyaml (profile and rates), pytest.
