"""Job Hunter Lite, phase 1: master CV, fact-check guardrail, SQLite store, evidence check (offline)."""

from pathlib import Path

import pytest

from jobscout import db, guardrail
from jobscout.master import EXAMPLE, LOCAL, load, verify_evidence

MASTER = load(EXAMPLE)
ALLOWED = guardrail.allowed_from(MASTER)


def kinds(text):
    return [(v.kind, v.value) for v in guardrail.check(text, ALLOWED)]


def test_example_master_loads_and_lists_skills():
    assert MASTER.profile.name == "Alex Example"
    assert {"Playwright", "pytest", "K6"} <= MASTER.all_skills()


def test_text_using_only_master_facts_passes():
    text = ("QA Engineer, 4+ years. Cut regression time by 30% with 120 Playwright tests. "
            "Agent demo: 10 scenarios, 3 runs each, pass^3 8/10. Python, SQL, K6. Remote (GMT+7). Jan 2022 – Present.")
    assert kinds(text) == []


def test_invented_percentage_is_rejected():
    assert kinds("Cut regression time by 45% with Playwright.") == [("percent", "45%")]


def test_real_ratio_does_not_let_an_invented_one_through():
    assert kinds("pass^3 8/10") == []
    assert kinds("pass^3 9/10") == [("ratio", "9/10")]


def test_invented_count_is_rejected():
    assert kinds("Wrote 500 automated tests in Python.") == [("number", "500")]


def test_tool_not_in_master_is_rejected_but_known_tools_pass():
    assert kinds("Evaluated answers with Ragas and Playwright.") == [("tool", "Ragas")]
    assert kinds("Built Cypress suites.") == [("tool", "Cypress")]
    assert kinds("Playwright, pytest and K6.") == []


def test_names_with_digits_and_letter_dates_are_not_claims():
    # K6, pass@1, pass^3 are names; "21 November 2026" is a letter date
    assert kinds("Jakarta, 21 November 2026. K6 load tests; pass@1 and pass^3 metrics.") == []


def test_go_no_go_is_not_the_go_language():
    assert kinds("rated the agent no-go; a go/no-go review") == []


def test_comma_decimal_matches_dot_decimal():
    m = load(EXAMPLE).model_copy(deep=True)
    m.portfolio[0].numbers.append("2.1%")
    a = guardrail.allowed_from(m)
    assert guardrail.check("flaky rate 2,1%", a) == [] and guardrail.check("flaky rate 2.1 %", a) == []


def test_opportunity_dedup_and_status_rules(tmp_path):
    con = db.connect(tmp_path / "h.sqlite")
    assert db.add_opportunity(con, url="https://jobs.example.com/1/", company="Acme", role="SDET", pipeline_type="REMOTE_JOB")
    assert not db.add_opportunity(con, url="https://jobs.example.com/1", company="acme", role="SDET ", pipeline_type="REMOTE_JOB")
    assert db.add_opportunity(con, url="https://jobs.example.com/2", company="Acme", role="SDET", pipeline_type="REMOTE_JOB")
    with pytest.raises(Exception):     # there is no "auto-applied" status: applying is Jordy's action
        con.execute("UPDATE opportunities SET status = 'APPLIED' WHERE id = 1")


def test_evidence_check_flags_a_quote_that_is_gone(tmp_path):
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "README.md").write_text("Result: pass^3 8 / 10 on the demo.", encoding="utf-8")
    assert [e["status"] for e in verify_evidence(MASTER, tmp_path)] == ["ok"]
    (tmp_path / "demo" / "README.md").write_text("Result: pass^3 7 / 10 after a rerun.", encoding="utf-8")
    assert [e["status"] for e in verify_evidence(MASTER, tmp_path)] == ["quote not found"]


@pytest.mark.skipif(not (LOCAL.exists() and Path(r"D:\CV_ALL").exists()), reason="needs Jordy's local master and CV folder")
def test_every_finished_document_passes_the_guardrail():
    from jobscout.portfolio_sync import pdf_text
    allowed = guardrail.allowed_from(load(LOCAL))
    docs = sorted(Path(r"D:\CV_ALL").rglob("*.pdf"))
    assert docs
    failing = {p.name: guardrail.check(pdf_text(p), allowed) for p in docs}
    assert {k: v for k, v in failing.items() if v} == {}
