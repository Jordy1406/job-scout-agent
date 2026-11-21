"""`python -m jobscout scan`: collect postings from public sources, pre-filter, de-duplicate, store in SQLite.

    python -m jobscout scan                      # all enabled sources in sources.yaml
    python -m jobscout scan --only remotive      # one source
    python -m jobscout scan --to-inbox 10        # also write the 10 newest relevant postings to inbox/ for scoring
                                                 # with the local model: python -m jobscout run inbox/

Writes out/scan_<date>.md (relevant new postings, each with its source credited and the original link). Applying is
never automatic: links point to the original posting, and Jordy decides.
"""

from __future__ import annotations

import time
from datetime import date
from pathlib import Path

import httpx
import yaml

from jobscout import db, relevance
from jobscout.master import ROOT
from jobscout.sources import UA, fetch, slug


def load_profile_min() -> float:
    p = ROOT / "profile.local.yaml" if (ROOT / "profile.local.yaml").exists() else ROOT / "profile.yaml"
    return float(yaml.safe_load(p.read_text(encoding="utf-8"))["target"]["min_salary_usd_month"])


def run(only: list[str] | None = None, to_inbox: int = 0, db_path: Path = ROOT / "out" / "hunter.sqlite",
        out_dir: Path = ROOT / "out", config: Path = ROOT / "sources.yaml", http: httpx.Client | None = None) -> int:
    cfg = yaml.safe_load(config.read_text(encoding="utf-8"))
    rates = yaml.safe_load((ROOT / "rates.yaml").read_text(encoding="utf-8"))
    min_usd = load_profile_min()
    con = db.connect(db_path)
    own_http = http is None
    http = http or httpx.Client(headers=UA, timeout=60, follow_redirects=True,
                                event_hooks={"response": [lambda r: r.raise_for_status()]})
    per_source, fresh = [], []
    try:
        for name, sc in cfg.items():
            if not sc.get("enabled", True) or (only and name not in only):
                continue
            if name in ("greenhouse", "lever", "ashby") and not sc.get("boards"):
                continue
            t0 = time.time()
            try:
                postings = fetch(name, sc, http)
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                db.log(con, f"scan:{name}", "ERROR", notes=f"{type(exc).__name__}: {exc}")
                per_source.append((name, "error", 0, 0, 0, str(exc)[:80]))
                print(f"ERROR {name}: {exc}")
                continue
            new = relevant = 0
            for p in postings:
                if not p.url or not p.title:
                    continue
                v = relevance.judge(p, min_usd, rates)
                added = db.add_opportunity(
                    con, url=p.url, company=p.company or "(unknown)", role=p.title, pipeline_type=v.pipeline_type,
                    source=p.source, status="NEW" if v.relevant else "LOW_MATCH", location=p.location,
                    salary_usd_month=v.salary_usd, published_at=p.published, relevance=v.reasons,
                    description=p.description[:20000])
                new += added
                relevant += v.relevant
                if added and v.relevant:
                    fresh.append((p, v))
            db.log(con, f"scan:{name}", "OK", items=len(postings),
                   notes=f"{new} new, {relevant} relevant, {time.time() - t0:.1f}s")
            per_source.append((name, "ok", len(postings), new, relevant, ""))
            print(f"OK    {name}: {len(postings)} postings, {new} new, {relevant} relevant")
    finally:
        if own_http:
            http.close()

    fresh.sort(key=lambda pv: pv[0].published, reverse=True)
    stamp = date.today().isoformat()
    lines = [f"# Job scan, {stamp}", "",
             "Sources are public APIs and feeds; each posting links to the original, and applying happens there.", "",
             "| Source | Status | Postings | New | Relevant |", "|---|---|---:|---:|---:|"]
    lines += [f"| {n} | {s}{(': ' + e) if e else ''} | {a} | {b} | {c} |" for n, s, a, b, c, e in per_source]
    lines += ["", f"## New relevant postings: {len(fresh)}", ""]
    for p, v in fresh:
        lines.append(f"- **{p.title}**, {p.company} · {p.location or 'location not stated'} · "
                     f"[original posting]({p.url}) · via {p.source}" + (f" · {p.published}" if p.published else ""))
        lines.append(f"  - {'; '.join(v.reasons)}")
    if to_inbox:
        inbox = ROOT / "inbox"
        inbox.mkdir(exist_ok=True)
        for p, _ in fresh[:to_inbox]:
            f = inbox / f"scan_{stamp}_{slug(p.company)}_{slug(p.title)}.txt"
            f.write_text(f"Link: {p.url}\nSumber: {p.source}\n\n{p.title}\n{p.company}\nLocation: {p.location}\n"
                         f"Salary: {p.salary_text or 'not stated'}\n\n{p.description}\n", encoding="utf-8")
        lines += ["", f"{min(to_inbox, len(fresh))} posting(s) written to inbox/ for `python -m jobscout run inbox/`."]
    out_dir.mkdir(parents=True, exist_ok=True)
    report = out_dir / f"scan_{stamp}.md"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n{len(fresh)} new relevant postings\nreport -> {report}\ndb -> {db_path}")
    return 0 if any(s == "ok" for _, s, *_ in per_source) else 1
