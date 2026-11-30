"""Command line.

    python -m jobscout run inbox/                       # every .txt/.md file in inbox/ (posting text Jordy pasted)
    python -m jobscout run --url https://...            # one URL, fetched only if robots.txt allows
Writes out/jobs_<date>.csv (Jobs_Remote columns, UTF-8 with BOM for Excel) and out/log_<date>.jsonl (every field,
reason and model attempt). Nothing is written to the tracker itself: Jordy reviews and imports the CSV.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import date
from pathlib import Path

import httpx
import yaml

from jobscout.extract import ExtractionError, extract, load_profile
from jobscout.fetch import NotAllowed, fetch_url, read_inbox_file
from jobscout.model import TRACKER_COLUMNS, JobRow
from jobscout.patterns import find_location, find_salary, find_timezone, requires_phd, years_required
from jobscout.rules import overlap_with_wib, salary_supported, salary_usd_month, score
from jobscout.tracker import Tracker, normalize_link

ROOT = Path(__file__).resolve().parents[1]
TRACKER = Path(os.getenv("TRACKER_PATH", ROOT.parent / "00-hub" / "AI_Quality_Career_Tracker.xlsx"))


def build_row(text: str, link: str, source: str, ex, tracker: Tracker, rates: dict, profile_min: float,
              row_id: str, profile_years: int = 5) -> tuple[JobRow, dict]:
    flags, notes, origin = [], [], {}
    # facts: a rule that matches the text wins over the model
    rule_salary = find_salary(text)
    if rule_salary is not None:
        salary, origin["salary"] = rule_salary, "rule"
    elif ex.salary is not None and salary_supported(ex.salary, text):
        salary, origin["salary"] = ex.salary, "model"
    else:
        if ex.salary is not None:
            flags.append("salary numbers from the model are not in the posting: ignored")
        salary, origin["salary"] = None, "none"
    tz = find_timezone(text) or ex.timezone
    origin["timezone"] = "rule" if find_timezone(text) else ("model" if ex.timezone else "none")
    rule_remote, rule_accepts = find_location(text)
    remote = rule_remote if rule_remote is not None else ex.remote
    accepts = rule_accepts or ex.accepts_indonesia
    origin["accepts_indonesia"] = "rule" if rule_accepts else "model"
    # guardrails on the model's judgement
    skill, odds = ex.skill_match, ex.odds
    yrs = years_required(text)
    if yrs is not None and yrs > profile_years + 1 and odds > 2:
        notes.append(f"peluang dibatasi {odds}->2: minta {yrs}+ tahun (profil {profile_years})")
        odds = 2
    if requires_phd(text):
        if odds > 1:
            notes.append(f"peluang dibatasi {odds}->1: wajib PhD")
            odds = 1
        if skill > 3:
            notes.append(f"skill dibatasi {skill}->3: peran riset (PhD)")
            skill = 3
    usd, how = salary_usd_month(salary, rates)
    overlap, tz_how = overlap_with_wib(tz)
    s, prio = score(skill, usd, overlap, odds, accepts, tracker.weights)
    if usd is not None and usd < profile_min:
        flags.append(f"BELOW MINIMUM: ~USD {usd}/month < USD {profile_min:.0f} (Rp18 jt)")
    if remote is False:
        flags.append("NOT REMOTE")
    if accepts == "Tidak":
        flags.append("does not accept candidates in Indonesia")
    notes[:0] = [f"[job-scout {date.today()}] skill {skill}/5: {ex.skill_match_reason}",
                 f"peluang {odds}/5: {ex.odds_reason}"]
    notes.append(f"gaji ({origin['salary']}): {how}; zona ({origin['timezone']}): {tz_how}")
    if flags:
        notes.insert(0, "⚠ " + "; ".join(flags))
    stage = "Skip" if any(f.startswith(("BELOW MINIMUM", "NOT REMOTE", "does not accept")) for f in flags) else "Lead"
    row = JobRow(id=row_id, found=date.today().isoformat(), source=source, company=ex.company, position=ex.position,
                 link=link, work_type=ex.work_type, legal_status=ex.legal_status, accepts_indonesia=accepts,
                 timezone=tz, overlap_wib=overlap, salary_usd_month=usd, skill_match=skill, odds=odds, score=s,
                 priority=prio, stage=stage, notes=" | ".join(notes))
    return row, {"flags": flags, "origin": origin, "salary_calc": how, "overlap_calc": tz_how,
                 "extracted": ex.model_dump()}


def telegram_cmd(args) -> int:
    from jobscout import db as store
    from jobscout import gmail_draft, telegram
    env = telegram.load_env()
    tg = telegram.Telegram(env.get("TELEGRAM_BOT_TOKEN", ""))
    if args.cmd == "telegram-setup":
        chats = telegram.setup(tg)
        if not chats:
            print("No messages yet: open your bot in Telegram, send it 'hi', then run this again.")
        for cid, name in chats:
            print(f"chat id {cid} ({name}) -> put TELEGRAM_CHAT_ID={cid} in .env")
        return 0
    chat_id = env.get("TELEGRAM_CHAT_ID", "")
    if not chat_id:
        raise SystemExit("TELEGRAM_CHAT_ID is not set in .env (run: python -m jobscout telegram-setup).")
    db_path, apps = telegram.default_paths()
    con = store.connect(db_path)
    has_gmail = bool(env.get("GMAIL_USER") and env.get("GMAIL_APP_PASSWORD"))
    if args.cmd == "notify":
        n = telegram.notify(tg, chat_id, con, apps, with_draft=has_gmail)
        print(f"{n} card(s) sent to Telegram. Nothing was applied or emailed.")
        return 0

    def make_draft(opp_id: int) -> str:
        if not has_gmail:
            return "Draf Gmail belum diatur: isi GMAIL_USER dan GMAIL_APP_PASSWORD di .env."
        role, company = con.execute("SELECT role, company_name FROM opportunities WHERE id = ?", (opp_id,)).fetchone()
        return gmail_draft.draft_for_pack(telegram.pack_folder(opp_id, apps), role, company,
                                          env["GMAIL_USER"], env["GMAIL_APP_PASSWORD"])
    print("Bot is listening (Ctrl+C to stop).")
    telegram.poll(tg, chat_id, con, make_draft, once=args.once)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="jobscout")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("inbox", nargs="?", type=Path, help="folder with pasted postings (.txt/.md)")
    r.add_argument("--url", action="append", default=[], help="posting URL (robots.txt is respected)")
    r.add_argument("--out", type=Path, default=ROOT / "out")
    s = sub.add_parser("sync-portfolio", help="check master CV evidence and every PDF in the CV folder")
    s.add_argument("--cv-dir", type=Path, default=None, help="folder with CVs/resumes/cover letters (default D:\\CV_ALL)")
    c = sub.add_parser("check-claims", help="fact-check one text or PDF file against the master CV")
    c.add_argument("file", type=Path)
    sc = sub.add_parser("scan", help="collect postings from public job APIs/feeds into the local store")
    sc.add_argument("--only", action="append", default=None, help="source name from sources.yaml (repeatable)")
    sc.add_argument("--to-inbox", type=int, default=0, help="write the N newest relevant postings to inbox/")
    pr = sub.add_parser("prepare", help="build an application pack (CV + fact-checked letter + card) per posting")
    pr.add_argument("--id", type=int, action="append", default=None, help="opportunity id (repeatable)")
    pr.add_argument("--limit", type=int, default=10, help="newest NEW postings to prepare (default 10)")
    pr.add_argument("--cv-dir", type=Path, default=Path(r"D:\CV_ALL"))
    rp = sub.add_parser("report", help="daily summary from the local store")
    rp.add_argument("--send", action="store_true", help="also post it to Telegram")
    dl = sub.add_parser("daily", help="guardrail check, scan, prepare, Telegram cards and report in one run")
    dl.add_argument("--if-stale", type=float, default=0, metavar="HOURS",
                    help="skip if a successful run finished less than HOURS ago (catch-up at log-on)")
    rl = sub.add_parser("replies", help="read HR replies from Gmail (read-only) and update statuses")
    rl.add_argument("--days", type=int, default=14)
    sub.add_parser("telegram-setup", help="print the chat ids that messaged your bot (for TELEGRAM_CHAT_ID)")
    sub.add_parser("notify", help="send a Telegram card per prepared application pack")
    b = sub.add_parser("bot", help="listen for Telegram buttons and /status")
    b.add_argument("--once", action="store_true", help="process pending updates once and exit")
    args = ap.parse_args(argv)

    if args.cmd == "report":
        from jobscout import report
        return report.run(args.send)
    if args.cmd == "daily":
        from jobscout import report
        return report.daily(if_stale_hours=args.if_stale)
    if args.cmd == "replies":
        from jobscout import db as store
        from jobscout import replies, telegram
        env = telegram.load_env()
        if not (env.get("GMAIL_USER") and env.get("GMAIL_APP_PASSWORD")):
            raise SystemExit("GMAIL_USER / GMAIL_APP_PASSWORD are not set in .env (see 00-hub/plans/SETUP_TELEGRAM_GMAIL.md).")
        con = store.connect(ROOT / "out" / "hunter.sqlite")
        changes = replies.apply(con, replies.fetch(env["GMAIL_USER"], env["GMAIL_APP_PASSWORD"], args.days))
        for opp, status, subject in changes:
            print(f"#{opp} -> {status}: {subject}")
        print(f"{len(changes)} status change(s). Mail was read only; nothing was sent, moved or marked read.")
        return 0
    if args.cmd in ("telegram-setup", "notify", "bot"):
        return telegram_cmd(args)
    if args.cmd == "prepare":
        from jobscout import prepare
        return prepare.run(args.id, args.limit, args.cv_dir)
    if args.cmd == "scan":
        from jobscout import scan
        return scan.run(args.only, args.to_inbox)

    if args.cmd == "sync-portfolio":
        from jobscout import portfolio_sync
        return portfolio_sync.run(args.cv_dir or portfolio_sync.CV_DIR)
    if args.cmd == "check-claims":
        from jobscout import guardrail, master, portfolio_sync
        text = (portfolio_sync.pdf_text(args.file) if args.file.suffix.lower() == ".pdf"
                else args.file.read_text(encoding="utf-8"))
        found = guardrail.check(text, guardrail.allowed_from(master.load()))
        for v in found:
            print(f"REJECT {v.kind} {v.value!r}: ...{v.context}...")
        print("PASS: every number and tool is in the master CV" if not found else f"{len(found)} violation(s)")
        return 0 if not found else 1

    tracker = Tracker(TRACKER)
    rates = yaml.safe_load((ROOT / "rates.yaml").read_text(encoding="utf-8"))
    # profile.local.yaml (git-ignored, full details) wins over the public profile.yaml
    profile_path = ROOT / "profile.local.yaml" if (ROOT / "profile.local.yaml").exists() else ROOT / "profile.yaml"
    profile_cfg = yaml.safe_load(profile_path.read_text(encoding="utf-8"))
    profile = load_profile(profile_path)
    min_usd = float(profile_cfg["target"]["min_salary_usd_month"])

    inputs = []
    if args.inbox:
        for f in sorted(args.inbox.glob("*")):
            if f.suffix.lower() in (".txt", ".md") and f.name.lower() != "readme.md":
                inputs.append(("file", f.name, *read_inbox_file(f)))
    with httpx.Client(timeout=300) as http:
        for url in args.url:
            try:
                inputs.append(("url", url, fetch_url(url), url, "Lainnya"))
            except (NotAllowed, httpx.HTTPError) as exc:
                print(f"SKIP {url}: {exc}")

        args.out.mkdir(parents=True, exist_ok=True)
        stamp = date.today().isoformat()
        rows, seen, log = [], set(), []
        for kind, name, text, link, source in inputs:
            entry = {"input": name, "kind": kind, "link": link}
            dup = tracker.duplicate_of(link) or (link and normalize_link(link) in seen and "this batch")
            if dup:
                entry["result"] = f"duplicate of {dup}: not added"
                print(f"DUP  {name}: {entry['result']}")
                log.append(entry)
                continue
            try:
                ex, trace = extract(text, profile, http)
            except (ExtractionError, httpx.HTTPError) as exc:
                entry["result"] = f"extraction failed: {exc}"
                print(f"FAIL {name}: {exc}")
                log.append(entry)
                continue
            row, details = build_row(text, link, source, ex, tracker, rates, min_usd, tracker.next_id(len(rows)),
                                     int(profile_cfg["experience"]["years_total"]))
            rows.append(row)
            seen.add(normalize_link(link)) if link else None
            entry.update(result="added", row=row.model_dump(), **details, model_trace=trace)
            log.append(entry)
            print(f"OK   {row.id} {row.company} | {row.position} | skill {row.skill_match} odds {row.odds} "
                  f"| USD {row.salary_usd_month} | score {row.score} {row.priority} | {row.stage}")

    csv_path, log_path = args.out / f"jobs_{stamp}.csv", args.out / f"log_{stamp}.jsonl"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(TRACKER_COLUMNS)
        w.writerows(r.as_tracker() for r in rows)
    with open(log_path, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(e, ensure_ascii=False, default=str) + "\n" for e in log)
    print(f"\n{len(rows)} rows -> {csv_path}\nlog -> {log_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
