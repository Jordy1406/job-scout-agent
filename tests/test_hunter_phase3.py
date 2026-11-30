"""Job Hunter Lite, phase 3: CV choice, skill gaps, fact-checked letters and application packs (offline)."""

import json
import sqlite3

import yaml

from jobscout import db, prepare
from jobscout.master import EXAMPLE, load

MASTER = load(EXAMPLE)
LETTERS = yaml.safe_load(open("portfolio_base/letters.example.yaml", encoding="utf-8"))


def test_cv_choice_follows_the_posting():
    assert prepare.choose_cv("Senior QA Automation Engineer", "Selenium, Playwright, CI/CD, API testing",
                             "REMOTE_JOB").version == "SDET_Remote"
    assert prepare.choose_cv("QA Engineer, AI Assistant", "Test our LLM chatbot and RAG features",
                             "REMOTE_JOB").version == "AI_QA_Remote"
    assert prepare.choose_cv("AI Evaluation Engineer", "build evals and benchmarks; red-team models",
                             "REMOTE_JOB").version == "LLM_Eval_Remote"
    assert prepare.choose_cv("QA Engineer", "Hybrid in our Jakarta office", "ONSITE_JOB").version == "OnSite_Jakarta"
    indo = ("Kami mencari QA dengan pengalaman minimal 3 tahun untuk tim yang bekerja dengan aplikasi mobile dan web, "
            "kualifikasi: paham test automation dan kerja tim yang baik untuk lowongan ini")
    assert prepare.choose_cv("QA Engineer", indo, "ONSITE_JOB").version == "OnSite_Jakarta_ID"
    assert prepare.choose_cv("Test project", "", "FREELANCE").version == "Freelance_AI_QA"


def test_skill_fit_splits_what_jordy_has_from_gaps():
    have, gaps = prepare.skill_fit("We use Playwright, Python, Cypress and Kubernetes.", MASTER)
    assert have == ["Playwright", "Python"] and gaps == ["Cypress", "Kubernetes"]


def test_letter_fills_only_role_and_company():
    html = prepare.letter_html(LETTERS["SDET_Remote"], "QA Engineer II", "Acme", MASTER)
    assert "I am applying for the QA Engineer II role at Acme." in html and "{role}" not in html


def _store(tmp_path):
    con = db.connect(tmp_path / "h.sqlite")
    db.add_opportunity(con, url="https://jobs.example.com/1", company="Acme", role="Senior SDET",
                       pipeline_type="REMOTE_JOB", source="Test", relevance=["QA/test/eval role"],
                       description="Playwright and Cypress in CI/CD; API testing.")
    con.row_factory = sqlite3.Row
    return con, dict(con.execute("SELECT * FROM opportunities").fetchone())


def test_pack_is_prepared_and_nothing_is_sent(tmp_path):
    con, row = _store(tmp_path)
    cv_dir = tmp_path / "cv"
    (cv_dir / "2_SDET_Remote" / "CV").mkdir(parents=True)
    (cv_dir / prepare.CV_FILES["SDET_Remote"]).write_bytes(b"%PDF-1.4 fake")
    rendered = []
    r = prepare.prepare_one(con, row, MASTER, LETTERS, cv_dir, tmp_path / "apps",
                            render=lambda html, pdf: (rendered.append(pdf), pdf.write_bytes(b"%PDF")))
    assert r["ok"] and r["version"] == "SDET_Remote" and r["gaps"] == ["Cypress"]
    files = sorted(p.name for p in r["folder"].iterdir())
    assert files == ["Cover_Letter_acme.pdf", "Jordy_Dwi_Prakoso_CV_SDET_Remote.pdf", "card.md"]
    card = (r["folder"] / "card.md").read_text(encoding="utf-8")
    assert "https://jobs.example.com/1" in card and "guardrail: **pass**" in card and "Cypress" in card
    status, version, reasons = con.execute("SELECT status, cv_version, score_reasons FROM opportunities").fetchone()
    assert (status, version) == ("PREPARED", "SDET_Remote") and "gaps: Cypress" in json.loads(reasons)[-1]


def test_a_letter_with_an_invented_number_is_not_rendered(tmp_path):
    con, row = _store(tmp_path)
    bad = {k: dict(v) for k, v in LETTERS.items()}
    bad["SDET_Remote"]["body"] = "I cut regression time by 45% with Ragas."
    rendered = []
    r = prepare.prepare_one(con, row, MASTER, bad, tmp_path / "cv", tmp_path / "apps",
                            render=lambda html, pdf: rendered.append(pdf))
    assert not r["ok"] and rendered == []
    assert {(v.kind, v.value) for v in r["violations"]} == {("percent", "45%"), ("tool", "Ragas")}
    assert "Not rendered: the guardrail rejected" in (r["folder"] / "card.md").read_text(encoding="utf-8")
    assert con.execute("SELECT status FROM opportunities").fetchone()[0] == "NEW"


def test_every_real_letter_template_passes_the_guardrail():
    import pytest
    from jobscout import guardrail
    from jobscout.master import LOCAL
    if not (LOCAL.exists() and prepare.LETTERS_LOCAL.exists()):
        pytest.skip("needs Jordy's local master and letters")
    allowed = guardrail.allowed_from(load(LOCAL))
    letters = yaml.safe_load(prepare.LETTERS_LOCAL.read_text(encoding="utf-8"))
    assert {k: guardrail.check(prepare.body_text(t), allowed) for k, t in letters.items()} == {k: [] for k in letters}


def test_ai_evaluation_and_safety_titles_get_the_llm_eval_cv():
    assert prepare.choose_cv("AI Safety Specialist", "red-team chat models", "REMOTE_JOB").version == "LLM_Eval_Remote"
    assert prepare.choose_cv("AI Evaluation Engineer", "", "REMOTE_JOB").version == "LLM_Eval_Remote"
