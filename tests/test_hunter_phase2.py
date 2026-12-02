"""Job Hunter Lite, phase 2: source parsers, relevance pre-filter and the scan command (offline, fictional samples)."""

import json

import httpx
import yaml

from jobscout import db, relevance, scan, sources
from jobscout.sources import Posting

RATES = yaml.safe_load(open("rates.yaml", encoding="utf-8"))


def P(title, location="Worldwide", remote=True, salary="", desc=""):
    return Posting("Test", "1", title, "Acme", "https://jobs.example.com/1", location, remote, salary, "2026-11-21", desc)


# --- parsers ------------------------------------------------------------------------------------------------------

def test_remoteok_skips_the_legal_notice_and_keeps_the_original_link():
    data = [{"legal": "please link back"},
            {"id": 7, "position": "QA Engineer", "company": "Acme", "url": "https://remoteok.com/remote-jobs/7",
             "location": "Worldwide", "salary_min": 60000, "salary_max": 80000, "date": "2026-11-20T10:00:00+00:00",
             "description": "<p>Test <b>things</b></p>", "tags": ["qa"]}]
    [p] = sources.parse_remoteok(data)
    assert (p.source, p.title, p.url, p.published) == ("Remote OK", "QA Engineer", "https://remoteok.com/remote-jobs/7",
                                                        "2026-11-20")
    assert p.salary_text == "USD 60,000 - 80,000 per year" and "Test things" in p.description


def test_wwr_rss_splits_company_and_role():
    xml = """<rss><channel><item><title>Acme: Senior QA Engineer</title>
    <link>https://weworkremotely.com/remote-jobs/acme-senior-qa-engineer</link><region>Anywhere in the World</region>
    <pubDate>Fri, 21 Nov 2026 08:00:00 +0000</pubDate><description>&lt;p&gt;Hi&lt;/p&gt;</description>
    <category>Programming</category></item></channel></rss>"""
    [p] = sources.parse_wwr(xml)
    assert (p.company, p.title, p.location, p.published) == ("Acme", "Senior QA Engineer", "Anywhere in the World",
                                                              "2026-11-21")


def test_ats_boards_are_marked_and_lever_remote_flag_is_read():
    [g] = sources.parse_greenhouse({"jobs": [{"id": 1, "title": "SDET", "absolute_url": "https://x/1",
                                              "location": {"name": "Jakarta"}, "content": "&lt;p&gt;x&lt;/p&gt;"}]}, "acme")
    [l] = sources.parse_lever([{"id": "a", "text": "QA Engineer", "hostedUrl": "https://y/a", "workplaceType": "remote",
                                "categories": {"location": "Remote"}, "descriptionPlain": "x", "createdAt": 1763712000000}],
                              "acme")
    assert g.ats and g.location == "Jakarta" and g.source == "Greenhouse (acme)"
    assert l.ats and l.remote is True and l.published == "2025-11-21"


# --- relevance ----------------------------------------------------------------------------------------------------

def test_relevant_remote_qa_role_open_worldwide():
    v = relevance.judge(P("Senior QA Automation Engineer"), 1000, RATES)
    assert v.relevant and v.pipeline_type == "REMOTE_JOB"


def test_non_qa_titles_and_false_friends_are_rejected():
    for title in ("Senior Data Engineer", "QA Manager", "Finnish Tech Linguistic Tester", "Customer Success Manager"):
        assert not relevance.judge(P(title), 1000, RATES).relevant, title


def test_location_limits_are_rejected_including_a_single_country():
    assert not relevance.judge(P("QA Engineer", "US Only"), 1000, RATES).relevant
    assert not relevance.judge(P("QA Engineer", "Cyprus"), 1000, RATES).relevant
    assert relevance.judge(P("QA Engineer", "APAC"), 1000, RATES).relevant
    assert relevance.judge(P("QA Engineer", ""), 1000, RATES).relevant        # unstated: kept, marked "check"


def test_jakarta_onsite_role_is_kept_as_onsite():
    v = relevance.judge(P("Software Engineer in Test", "Jakarta, Indonesia", remote=False), 1000, RATES)
    assert v.relevant and v.pipeline_type == "ONSITE_JOB"


def test_pay_below_the_target_is_rejected_with_the_conversion_shown():
    v = relevance.judge(P("QA Engineer", salary="USD 6,000 per year"), 1000, RATES)
    assert not v.relevant and any("pay below target" in r for r in v.reasons)


# --- scan command with a fake HTTP transport ----------------------------------------------------------------------

def test_scan_stores_dedups_and_reports_with_attribution(tmp_path):
    feed = [{"legal": "x"},
            {"id": 1, "position": "QA Engineer", "company": "Acme", "url": "https://remoteok.com/remote-jobs/1",
             "location": "Worldwide", "description": "Remote, worldwide."},
            {"id": 2, "position": "Marketing Lead", "company": "Beta", "url": "https://remoteok.com/remote-jobs/2",
             "location": "Worldwide", "description": "Remote."}]
    http = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=feed)))
    cfg = tmp_path / "sources.yaml"
    cfg.write_text("remoteok: {enabled: true}\nremotive: {enabled: false}\n", encoding="utf-8")
    args = dict(db_path=tmp_path / "h.sqlite", out_dir=tmp_path, config=cfg, http=http)
    assert scan.run(**args) == 0
    con = db.connect(tmp_path / "h.sqlite")
    assert con.execute("SELECT role, status FROM opportunities ORDER BY id").fetchall() == [
        ("QA Engineer", "NEW"), ("Marketing Lead", "LOW_MATCH")]
    report = next(tmp_path.glob("scan_*.md")).read_text(encoding="utf-8")
    assert "via Remote OK" in report and "(https://remoteok.com/remote-jobs/1)" in report
    scan.run(**args)                                                 # second scan: nothing new
    assert con.execute("SELECT COUNT(*) FROM opportunities").fetchone() == (2,)
    assert "New relevant postings: 0" in next(tmp_path.glob("scan_*.md")).read_text(encoding="utf-8")


def test_a_failing_source_is_logged_and_the_scan_continues(tmp_path):
    def handler(req):
        if "remoteok" in str(req.url):
            return httpx.Response(503)
        return httpx.Response(200, text="<rss><channel></channel></rss>")
    http = httpx.Client(transport=httpx.MockTransport(handler))
    cfg = tmp_path / "sources.yaml"
    cfg.write_text("remoteok: {enabled: true}\nweworkremotely: {enabled: true}\n", encoding="utf-8")
    original = sources.fetch

    def fetch(name, c, h):                     # make 503 raise like a real client with raise_for_status
        if name == "remoteok":
            h.get("https://remoteok.com/api").raise_for_status()
        return original(name, c, h)
    scan.fetch = fetch
    try:
        assert scan.run(db_path=tmp_path / "h.sqlite", out_dir=tmp_path, config=cfg, http=http) == 0
    finally:
        scan.fetch = original
    logs = db.connect(tmp_path / "h.sqlite").execute("SELECT step, status FROM health_log ORDER BY id").fetchall()
    assert logs == [("scan:remoteok", "ERROR"), ("scan:weworkremotely", "OK")]


def test_subject_expert_evaluation_gigs_are_not_qa_roles():
    """2026-11-30: 'Physics & Chemistry - AI Evaluation Expert' passed as a QA role."""
    assert not relevance.judge(P("Physics & Chemistry - AI Evaluation Expert"), 1000, RATES).relevant
    assert relevance.judge(P("AI Safety Specialist"), 1000, RATES).relevant


def test_long_country_lists_are_shortened():
    many = ", ".join(["Albania", "Brazil", "Indonesia"] + [f"Country{i}" for i in range(40)])
    assert sources.short_location(many) == "43 countries incl. Indonesia"
    assert sources.short_location("Worldwide") == "Worldwide"


def test_unknown_lever_board_gives_a_clear_error():
    import pytest
    with pytest.raises(ValueError, match="Lever board 'nope' not found"):
        sources.parse_lever({"ok": False, "error": "Document not found"}, "nope")
