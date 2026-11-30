"""`python -m jobscout prepare`: an application pack per relevant posting, for Jordy to review (Job Hunter Lite, phase 3).

For each NEW opportunity in the store (or one --id):
1. Pick the CV version with explainable rules (on-site/Jakarta, Indonesian posting, LLM-eval wording, AI wording,
   automation wording) and copy that finished PDF from the CV folder (default D:\\CV_ALL).
2. List the posting's tools Jordy has (from the master CV) and the ones he does not: gaps are shown, never added.
3. Build the cover letter from the template for that version; the posting only fills {role} and {company}.
4. Fact-check the letter body with the guardrail. A letter that fails is NOT rendered; the card says why.
5. Render the letter to PDF and write card.md (posting, link, why this CV, gaps, guardrail result, checklist).
6. Set the status to PREPARED. Nothing is sent: the card ends with the original link, and applying is Jordy's step.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml

from jobscout import db, guardrail
from jobscout.master import ROOT, MasterCV, load
from jobscout.sources import short_location, slug

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
LETTERS_LOCAL = ROOT / "portfolio_base" / "letters.local.yaml"
LETTERS_EXAMPLE = ROOT / "portfolio_base" / "letters.example.yaml"

CV_FILES = {
    "AI_QA_Remote": "1_AI_QA_Remote/CV/Jordy_Dwi_Prakoso_CV_AI_QA_Remote.pdf",
    "SDET_Remote": "2_SDET_Remote/CV/Jordy_Dwi_Prakoso_CV_SDET_Remote.pdf",
    "LLM_Eval_Remote": "3_LLM_Eval_Remote/CV/Jordy_Dwi_Prakoso_CV_LLM_Eval_Remote.pdf",
    "OnSite_Jakarta": "4_OnSite_Jakarta/CV/Jordy_Dwi_Prakoso_CV_OnSite_Jakarta.pdf",
    "OnSite_Jakarta_ID": "4_OnSite_Jakarta/CV/Jordy_Dwi_Prakoso_CV_OnSite_Jakarta_ID.pdf",
    "Freelance_AI_QA": "5_Freelance/CV/Jordy_Dwi_Prakoso_CV_Freelance_AI_QA.pdf",
}

EVAL = re.compile(r"\b(llm evaluation|ai evaluation|ai safety|evals?\b|evaluation (framework|harness|pipeline)|benchmark(s|ing)?|red[- ]team|"
                  r"model (quality|behaviou?r)|ai safety|rlhf|annotation guidelines|llm-as-(a-)?judge)", re.I)
AI = re.compile(r"\b(llm|large language model|genai|generative ai|ai (agent|feature|product|model)s?|machine learning|"
                r"\bml\b|rag\b|prompt|chatbot|copilot|ai-powered|artificial intelligence)", re.I)
AUTOMATION = re.compile(r"\b(playwright|selenium|cypress|appium|webdriver|test automation|automation framework|"
                        r"ci/cd|api testing|performance testing|load testing|sdet|pytest|robot framework)", re.I)
INDONESIAN = re.compile(r"\b(dan|yang|untuk|dengan|kami|anda|pengalaman|minimal|tahun|kerja|lowongan|kualifikasi)\b",
                        re.I)


@dataclass
class Choice:
    version: str
    reasons: list[str] = field(default_factory=list)


def choose_cv(title: str, description: str, pipeline_type: str) -> Choice:
    text = f"{title}\n{description}"
    if pipeline_type == "FREELANCE":
        return Choice("Freelance_AI_QA", ["freelance / project posting"])
    if pipeline_type == "ONSITE_JOB":
        words = INDONESIAN.findall(description[:3000])
        if len(words) >= 8:
            return Choice("OnSite_Jakarta_ID", [f"on-site in Jakarta; posting is in Indonesian ({len(words)} common words)"])
        return Choice("OnSite_Jakarta", ["on-site or hybrid in Jakarta"])
    n_eval, n_ai, n_auto = (len(r.findall(text)) for r in (EVAL, AI, AUTOMATION))
    counts = f"(eval {n_eval}, AI {n_ai}, automation {n_auto} mentions)"
    if EVAL.search(title) or n_eval >= 3:
        return Choice("LLM_Eval_Remote", [f"role is about evaluating models {counts}"])
    if AI.search(title) or n_ai >= max(3, n_auto):
        return Choice("AI_QA_Remote", [f"AI/LLM product testing {counts}"])
    return Choice("SDET_Remote", [f"test automation role {counts}"])


def tools_in(text: str) -> set[str]:
    low = text.lower()
    return {t for t in guardrail.TOOL_VOCAB if guardrail._has_tool(low, t)}


def skill_fit(description: str, master: MasterCV) -> tuple[list[str], list[str]]:
    allowed = guardrail.allowed_from(master).tools
    asked = tools_in(description)
    return sorted(t for t in asked if t.lower() in allowed), sorted(t for t in asked if t.lower() not in allowed)


def load_letters() -> dict:
    path = LETTERS_LOCAL if LETTERS_LOCAL.exists() else LETTERS_EXAMPLE
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _inline(text: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(text))


def letter_html(tpl: dict, role: str, company: str, master: MasterCV) -> str:
    c = master.profile.contact
    contact = " &nbsp;|&nbsp; ".join(html.escape(x) for x in [tpl["location"], *c.values()])
    parts, bullets = [], []
    for line in tpl["body"].strip().splitlines():
        if line.startswith("- "):
            bullets.append(f"<li>{_inline(line[2:])}</li>")
            continue
        if bullets:
            parts.append("<ul>" + "".join(bullets) + "</ul>")
            bullets = []
        parts.append(f"<p>{_inline(line)}</p>")
    if bullets:
        parts.append("<ul>" + "".join(bullets) + "</ul>")
    opening = html.escape(tpl["opening"].format(role=role, company=company))
    css = ("@page{size:A4;margin:18mm 20mm}body{font-kerning:none;font-variant-numeric:tabular-nums;"
           "font-family:Arial,Helvetica,sans-serif;font-size:10.5pt;line-height:1.5;color:#111;margin:0}"
           "h1{font-size:19pt;margin:0 0 2px}.t{font-weight:bold;margin:0 0 3px}.c{font-size:9.4pt;padding-bottom:8px;"
           "border-bottom:1.2px solid #111;margin-bottom:18px}p{margin:0 0 11px}ul{margin:0 0 11px;padding-left:18px}"
           "li{margin:0 0 4px}")
    return (f"<!doctype html><html><head><meta charset='utf-8'><style>{css}</style></head><body>"
            f"<h1>{html.escape(master.profile.name.upper())}</h1><div class='t'>{html.escape(tpl['title'])}</div>"
            f"<div class='c'>{contact}</div><p>Jakarta, {date.today().strftime('%d %B %Y')}</p><p>{opening}</p>"
            f"{''.join(parts)}<p>{html.escape(tpl['closing'])}<br><b>{html.escape(master.profile.name.split(',')[0])}"
            f"</b></p></body></html>")


def body_text(tpl: dict) -> str:
    """What the guardrail checks: the template's own words (the opening only repeats the posting's title/company)."""
    return f"{tpl['title']}\n{tpl['location']}\n{tpl['body']}"


def render_pdf(html_text: str, pdf: Path) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="jobscout-"))
    src = tmp / "letter.html"
    src.write_text(html_text, encoding="utf-8")
    subprocess.run([EDGE, "--headless=new", "--disable-gpu", f"--user-data-dir={tmp / 'p'}", "--no-pdf-header-footer",
                    f"--print-to-pdf={pdf}", src.as_uri()], check=True, capture_output=True, timeout=120)
    for _ in range(60):
        if pdf.exists() and pdf.stat().st_size:
            return
        time.sleep(1)
    raise RuntimeError(f"PDF not written: {pdf}")


def prepare_one(con, row: dict, master: MasterCV, letters: dict, cv_dir: Path, out_root: Path,
                render=render_pdf) -> dict:
    choice = choose_cv(row["role"], row["description"] or "", row["pipeline_type"])
    have, gaps = skill_fit(row["description"] or "", master)
    tpl = letters[choice.version]
    violations = guardrail.check(body_text(tpl), guardrail.allowed_from(master))
    folder = out_root / f"{date.today().isoformat()}_{row['id']}_{slug(row['company_name'])}"
    folder.mkdir(parents=True, exist_ok=True)
    cv_src = cv_dir / CV_FILES[choice.version]
    cv_ok = cv_src.exists()
    if cv_ok:
        shutil.copy2(cv_src, folder / cv_src.name)
    letter_name = f"Cover_Letter_{slug(row['company_name'])}.pdf"
    if not violations:
        render(letter_html(tpl, row["role"], row["company_name"], master), folder / letter_name)
    relevance = json.loads(row["relevance"] or "[]")
    ok = cv_ok and not violations
    card = [
        f"# {row['role']} · {row['company_name']}", "",
        f"- **Original posting:** {row['apply_url']} (via {row['source']})",
        f"- **Location:** {short_location(row['location'] or '') or 'not stated'} · **Published:** {row['published_at'] or 'unknown'}"
        + (f" · **Pay:** about USD {row['salary_usd_month']:,.0f}/month" if row["salary_usd_month"] else ""),
        f"- **Why it passed the filter:** {'; '.join(relevance)}", "",
        f"## CV: {choice.version}", "", f"- {'; '.join(choice.reasons)}",
        f"- File: `{cv_src.name}`" + ("" if cv_ok else f" — **missing in {cv_dir}**"), "",
        "## Skills the posting names", "",
        f"- You have: {', '.join(have) or 'none detected'}",
        f"- Not in your CV (do not add; mention in the interview only if you have learned it): "
        f"{', '.join(gaps) or 'none'}", "",
        "## Cover letter", "",
        (f"- `{letter_name}` rendered; guardrail: **pass** (every number and tool is in the master CV)" if not violations
         else "- **Not rendered: the guardrail rejected the template:** "
              + "; ".join(f"{v.kind} `{v.value}`" for v in violations)), "",
        "## Before you apply (your steps)", "",
        "1. Open the original posting and check it is still open and really open to Indonesia.",
        "2. Read the letter; add one sentence about the company if you like.",
        "3. Apply on the original site with the files in this folder, then set the status to APPLIED_BY_JORDY.",
    ]
    (folder / "card.md").write_text("\n".join(card) + "\n", encoding="utf-8")
    if ok:
        con.execute("UPDATE opportunities SET status = 'PREPARED', cv_version = ?, score_reasons = ?, "
                    "updated_at = datetime('now') WHERE id = ?",
                    (choice.version, json.dumps(choice.reasons + [f"gaps: {', '.join(gaps) or 'none'}"]), row["id"]))
        con.commit()
    return {"id": row["id"], "version": choice.version, "folder": folder, "ok": ok, "gaps": gaps,
            "violations": violations}


def run(ids: list[int] | None = None, limit: int = 10, cv_dir: Path = Path(r"D:\CV_ALL"),
        db_path: Path = ROOT / "out" / "hunter.sqlite", out_root: Path = ROOT / "out" / "applications",
        master_path: Path | None = None, render=render_pdf) -> int:
    con = db.connect(db_path)
    con.row_factory = __import__("sqlite3").Row
    if ids:
        rows = con.execute(f"SELECT * FROM opportunities WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()
    else:
        rows = con.execute("SELECT * FROM opportunities WHERE status = 'NEW' ORDER BY published_at DESC LIMIT ?",
                           (limit,)).fetchall()
    master, letters = load(master_path), load_letters()
    results = [prepare_one(con, dict(r), master, letters, cv_dir, out_root, render) for r in rows]
    for r in results:
        print(f"{'OK  ' if r['ok'] else 'FAIL'} #{r['id']} {r['version']:18} gaps: {', '.join(r['gaps']) or '-'}"
              f"  -> {r['folder']}")
    db.log(con, "prepare", "OK" if all(r["ok"] for r in results) else "WARNING", items=len(results),
           notes=f"{sum(r['ok'] for r in results)}/{len(results)} prepared")
    print(f"\n{sum(r['ok'] for r in results)}/{len(results)} application packs prepared. Nothing was sent.")
    return 0 if all(r["ok"] for r in results) else 1
