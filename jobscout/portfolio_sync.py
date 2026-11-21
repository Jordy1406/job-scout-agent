"""`python -m jobscout sync-portfolio`: check the master CV against its evidence and the finished documents.

1. Every portfolio metric's evidence quote must still be in the public repo README it came from.
2. Every PDF in the CV folder (default D:\\CV_ALL: CVs, resumes, cover letters) must pass the fact-check guardrail:
   no number or tool that is not in the master CV.
3. Portfolio items are written to the local SQLite store; the run is logged in health_log.
A markdown report goes to out/portfolio_sync_<date>.md. Exit code 1 if anything is stale or a document fails.
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

from pypdf import PdfReader

from jobscout import db, guardrail
from jobscout.master import ROOT, load, verify_evidence

CV_DIR = Path(os.getenv("CV_DIR", r"D:\CV_ALL"))
REPOS_ROOT = ROOT.parent


def pdf_text(path: Path) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)


def run(cv_dir: Path = CV_DIR, out_dir: Path = ROOT / "out", db_path: Path = ROOT / "out" / "hunter.sqlite",
        master_path: Path | None = None) -> int:
    master = load(master_path)
    allowed = guardrail.allowed_from(master)
    evidence = verify_evidence(master, REPOS_ROOT)
    docs = sorted(cv_dir.rglob("*.pdf")) if cv_dir.exists() else []
    results = [(p, guardrail.check(pdf_text(p), allowed)) for p in docs]

    con = db.connect(db_path)
    n_items = db.sync_portfolio(con, master, evidence)
    stale = [e for e in evidence if e["status"] != "ok"]
    failed = [(p, v) for p, v in results if v]
    status = "OK" if not stale and not failed and docs else ("WARNING" if docs else "ERROR")
    db.log(con, "sync-portfolio", status, items=len(docs),
           notes=f"{n_items} portfolio items, {len(evidence) - len(stale)}/{len(evidence)} evidence ok, "
                 f"{len(docs) - len(failed)}/{len(docs)} documents pass")

    lines = [f"# Portfolio sync, {date.today().isoformat()}", "",
             f"Master CV version {master.version}: {len(master.experience)} jobs, {n_items} portfolio items, "
             f"{len(master.all_skills())} skills.", "",
             f"## Evidence in public repos: {len(evidence) - len(stale)}/{len(evidence)} quotes found", "",
             "| Item | File | Status |", "|---|---|---|"]
    lines += [f"| {e['item']} | `{e['file']}` | {e['status']} |" for e in evidence]
    lines += ["", f"## Documents in `{cv_dir}`: {len(docs) - len(failed)}/{len(docs)} pass the guardrail", ""]
    if not docs:
        lines.append("No PDF found.")
    for p, v in results:
        rel = p.relative_to(cv_dir)
        lines.append(f"- {'✅' if not v else '❌'} `{rel}`" + ("" if not v else f": {len(v)} violation(s)"))
        lines += [f"  - {x.kind} `{x.value}` in \"…{x.context}…\"" for x in v]
    out_dir.mkdir(parents=True, exist_ok=True)
    report = out_dir / f"portfolio_sync_{date.today().isoformat()}.md"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\nreport -> {report}\ndb -> {db_path}")
    return 0 if status == "OK" else 1
