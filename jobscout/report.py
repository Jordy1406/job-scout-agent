"""Daily report and the one-command daily run (Job Hunter Lite, phase 5).

    python -m jobscout report [--send]   # summary from the local store; --send also posts it to Telegram
    python -m jobscout daily             # guardrail check -> scan -> prepare -> Telegram cards -> report

Every number in the report is read from SQLite (opportunities, health_log); nothing is estimated. The daily run never
applies or sends an application: its last step is a report to Jordy's own chat.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from jobscout import db
from jobscout.master import ROOT

FOLLOW_UP_DAYS = 7


def since(hours: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


def build(con: sqlite3.Connection, hours: int = 24) -> str:
    t0 = since(hours)
    counts = dict(con.execute("SELECT status, COUNT(*) FROM opportunities GROUP BY status").fetchall())
    scans = con.execute("SELECT step, status, items, notes FROM health_log WHERE step LIKE 'scan:%' AND at >= ? "
                        "ORDER BY id", (t0,)).fetchall()
    new_rel = con.execute("SELECT COUNT(*) FROM opportunities WHERE created_at >= ? AND status != 'LOW_MATCH'",
                          (t0,)).fetchone()[0]
    new_all = con.execute("SELECT COUNT(*) FROM opportunities WHERE created_at >= ?", (t0,)).fetchone()[0]
    waiting = con.execute("SELECT id, role, company_name FROM opportunities WHERE status IN ('PREPARED', "
                          "'PENDING_REVIEW') ORDER BY id").fetchall()
    due = con.execute("SELECT id, role, company_name, updated_at FROM opportunities WHERE status = 'APPLIED_BY_JORDY' "
                      "AND updated_at <= ? ORDER BY updated_at", (since(24 * FOLLOW_UP_DAYS),)).fetchall()
    replies = con.execute("SELECT id, role, company_name, status FROM opportunities WHERE status IN "
                          "('REPLIED', 'INTERVIEW') AND updated_at >= ?", (t0,)).fetchall()
    errors = con.execute("SELECT step, notes FROM health_log WHERE status = 'ERROR' AND at >= ?", (t0,)).fetchall()
    gaps = Counter()
    for (reasons,) in con.execute("SELECT score_reasons FROM opportunities WHERE score_reasons IS NOT NULL"):
        for r in json.loads(reasons):
            if r.startswith("gaps: ") and r != "gaps: none":
                gaps.update(g.strip() for g in r[6:].split(","))

    lines = [f"🌙 Laporan Job Hunter ({hours} jam terakhir)", ""]
    if scans:
        latest = {}                                    # one entry per source: its most recent scan in the window
        for s, st, n, notes in scans:
            latest[s.split(":", 1)[1]] = (st, n, notes)
        lines.append("🔎 Scan terakhir: " + ", ".join(
            f"{src} {n} ({(notes or '').split(',')[0]})" if st == "OK" else f"{src} ERROR"
            for src, (st, n, notes) in latest.items()))
    else:
        lines.append("🔎 Scan: tidak ada scan dalam periode ini")
    lines += [f"🆕 Lowongan baru: {new_all} (relevan: {new_rel})",
              f"📦 Menunggu review kamu: {len(waiting)}"]
    lines += [f"   • #{i} {r} · {c}" for i, r, c in waiting[:8]]
    lines.append(f"📨 Sudah kamu lamar: {counts.get('APPLIED_BY_JORDY', 0)} · balasan: {counts.get('REPLIED', 0)} · "
                 f"interview: {counts.get('INTERVIEW', 0)}")
    if replies:
        lines += ["📬 Balasan baru:"] + [f"   • #{i} {c} ({r}): {s}" for i, r, c, s in replies]
    if due:
        lines += [f"⏰ Belum ada balasan setelah {FOLLOW_UP_DAYS} hari (pertimbangkan follow-up):"]
        lines += [f"   • #{i} {r} · {c} (dilamar {u[:10]})" for i, r, c, u in due]
    if gaps:
        lines.append("📚 Gap skill paling sering diminta: " + ", ".join(f"{g} ({n})" for g, n in gaps.most_common(5)))
    if errors:
        lines += ["⚠️ Error:"] + [f"   • {s}: {n}" for s, n in errors[:5]]
    lines += ["", "Tidak ada lamaran atau email yang dikirim otomatis."]
    return "\n".join(lines)


def last_daily_age_hours(con: sqlite3.Connection) -> float | None:
    row = con.execute("SELECT (julianday('now') - julianday(MAX(at))) * 24 FROM health_log "
                      "WHERE step = 'daily' AND status = 'OK'").fetchone()
    return None if row[0] is None else float(row[0])


def daily(send_telegram: bool = True, if_stale_hours: float = 0) -> int:
    """Each step runs even if an earlier one failed; failures go to health_log and into the report.

    if_stale_hours > 0: skip when a successful daily run finished less than that many hours ago. The log-on trigger
    uses it to catch up a run missed while the laptop slept, without running twice."""
    from jobscout import portfolio_sync, prepare, scan, telegram
    db_path = ROOT / "out" / "hunter.sqlite"
    if if_stale_hours:
        age = last_daily_age_hours(db.connect(db_path))
        if age is not None and age < if_stale_hours:
            print(f"[daily] skipped: last successful run {age:.1f} h ago (< {if_stale_hours} h)")
            return 0
    steps = [("sync-portfolio", lambda: portfolio_sync.run()), ("scan", lambda: scan.run()),
             ("prepare", lambda: prepare.run(limit=5))]
    env = telegram.load_env()
    tg_ready = send_telegram and env.get("TELEGRAM_BOT_TOKEN") and env.get("TELEGRAM_CHAT_ID")
    for name, fn in steps:
        try:
            code = fn()
            print(f"[daily] {name}: exit {code}")
        except Exception as exc:  # noqa: BLE001
            db.log(db.connect(db_path), f"daily:{name}", "ERROR", notes=f"{type(exc).__name__}: {exc}"[:300])
            print(f"[daily] {name}: ERROR {exc}")
    con = db.connect(db_path)
    text = build(con)
    print(text)
    if tg_ready:
        try:
            tg = telegram.Telegram(env["TELEGRAM_BOT_TOKEN"])
            n = telegram.notify(tg, env["TELEGRAM_CHAT_ID"], con, ROOT / "out" / "applications")
            tg.call("sendMessage", chat_id=env["TELEGRAM_CHAT_ID"], text=build(con))
            print(f"[daily] telegram: {n} card(s) + report sent")
        except Exception as exc:  # noqa: BLE001
            db.log(con, "daily:telegram", "ERROR", notes=f"{type(exc).__name__}"[:300])
            print(f"[daily] telegram: ERROR {type(exc).__name__}")
    db.log(con, "daily", "OK")
    return 0


def run(send: bool = False, db_path: Path = ROOT / "out" / "hunter.sqlite") -> int:
    from jobscout import telegram
    con = db.connect(db_path)
    text = build(con)
    print(text)
    if send:
        env = telegram.load_env()
        telegram.Telegram(env.get("TELEGRAM_BOT_TOKEN", "")).call(
            "sendMessage", chat_id=env.get("TELEGRAM_CHAT_ID", ""), text=text)
        print("\n(sent to Telegram)")
    return 0
