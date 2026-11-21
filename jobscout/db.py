"""Local SQLite store for Job Hunter Lite (phase 1: schema and portfolio items). Free and local instead of Supabase.

Tables:
  opportunities   one row per job/lead, unique hash of normalised URL + company + title (a re-posted role with a new
                  URL is a new row; the same URL is never stored twice)
  portfolio_items the case studies from the master CV, with their verified metrics (embeddings come in phase 2)
  health_log      what each step did: counts, errors, cost (always 0 here)
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from jobscout.master import MasterCV

SCHEMA = """
CREATE TABLE IF NOT EXISTS opportunities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hash_id TEXT UNIQUE NOT NULL,
    pipeline_type TEXT NOT NULL CHECK (pipeline_type IN ('REMOTE_JOB', 'ONSITE_JOB', 'FREELANCE')),
    company_name TEXT NOT NULL,
    role TEXT NOT NULL,
    source TEXT,
    apply_url TEXT,
    match_score INTEGER,
    score_reasons TEXT,
    cv_version TEXT,
    status TEXT NOT NULL DEFAULT 'NEW'
        CHECK (status IN ('NEW', 'LOW_MATCH', 'PENDING_REVIEW', 'PREPARED', 'APPLIED_BY_JORDY', 'REPLIED',
                          'INTERVIEW', 'IGNORED')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS portfolio_items (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    summary TEXT NOT NULL,
    metrics_verified TEXT NOT NULL,
    evidence_status TEXT NOT NULL,
    synced_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS health_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    step TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('OK', 'WARNING', 'ERROR')),
    items INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0,
    notes TEXT,
    at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    return con


def opportunity_hash(url: str, company: str, role: str) -> str:
    key = "|".join(" ".join(x.lower().split()) for x in (url.rstrip("/"), company, role))
    return hashlib.sha256(key.encode()).hexdigest()[:32]


def add_opportunity(con: sqlite3.Connection, *, url: str, company: str, role: str, pipeline_type: str,
                    source: str = "") -> bool:
    """Insert a new opportunity; False if it is already there (duplicate)."""
    cur = con.execute(
        "INSERT OR IGNORE INTO opportunities (hash_id, pipeline_type, company_name, role, source, apply_url) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (opportunity_hash(url, company, role), pipeline_type, company, role, source, url))
    con.commit()
    return cur.rowcount == 1


def sync_portfolio(con: sqlite3.Connection, master: MasterCV, evidence: list[dict]) -> int:
    by_item: dict[str, list[str]] = {}
    for e in evidence:
        by_item.setdefault(e["item"], []).append(e["status"])
    for item in master.portfolio:
        statuses = by_item.get(item.id, [])
        status = "no evidence" if not statuses else ("ok" if all(s == "ok" for s in statuses) else "stale")
        con.execute("INSERT OR REPLACE INTO portfolio_items (id, title, category, summary, metrics_verified, "
                    "evidence_status) VALUES (?, ?, ?, ?, ?, ?)",
                    (item.id, item.title, item.category, item.summary, json.dumps(item.numbers), status))
    con.commit()
    return len(master.portfolio)


def log(con: sqlite3.Connection, step: str, status: str, items: int = 0, notes: str = "") -> None:
    con.execute("INSERT INTO health_log (step, status, items, notes) VALUES (?, ?, ?, ?)", (step, status, items, notes))
    con.commit()
