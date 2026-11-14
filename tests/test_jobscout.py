"""Offline tests (no model): salary, time zones, tracker score, evidence check, duplicates, retry, row building."""

import json
from pathlib import Path

import httpx
import pytest
import yaml

from jobscout import extract as ex_mod
from jobscout.__main__ import TRACKER, build_row
from jobscout.extract import ExtractionError, extract
from jobscout.fetch import html_to_text
from jobscout.model import Extracted, Salary
from jobscout.rules import Weights, excel_round, overlap_with_wib, salary_supported, salary_usd_month, score, tz_offset
from jobscout.tracker import Tracker, normalize_link

ROOT = Path(__file__).resolve().parents[1]
RATES = yaml.safe_load((ROOT / "rates.yaml").read_text(encoding="utf-8"))


def test_salary_lpa_matches_the_tracker_note_for_j002():
    # J002 note in the tracker: "3-7 LPA ≈ $340-660/bln (asumsi ~88 INR/USD)"
    usd, how = salary_usd_month(Salary(min=3, max=7, currency="INR", period="year", multiplier=100000), RATES)
    assert 655 <= usd <= 665 and "INR" in how


def test_salary_idr_juta_hourly_and_missing():
    assert salary_usd_month(Salary(min=18, max=20, currency="IDR", period="month", multiplier=1_000_000), RATES)[0] == 1102
    assert salary_usd_month(Salary(min=25, max=40, currency="USD", period="hour"), RATES)[0] == 6400
    assert salary_usd_month(None, RATES)[0] is None
    assert salary_usd_month(Salary(min=10, currency="XYZ", period="month"), RATES)[0] is None


@pytest.mark.parametrize("tz, off", [("UTC+5:30", 5.5), ("GMT-3", -3), ("EST (New York)", -5), ("UTC+1", 1),
                                     ("WIB", 7), (None, None), ("somewhere", None)])
def test_tz_offset(tz, off):
    assert tz_offset(tz) == off


def test_overlap_with_wib():
    assert overlap_with_wib("UTC+7")[0] == 8
    assert overlap_with_wib("UTC+1")[0] == 2
    assert overlap_with_wib("PST")[0] == 0
    assert overlap_with_wib("Remote, anywhere (async)")[0] == 8
    assert overlap_with_wib(None)[0] is None


def test_score_reproduces_tracker_values():
    w = Weights()  # Settings as of 2026-11-14 (target USD 1,000)
    assert score(3, 660, 6, 2, "Ya", w) == (64, "B")                    # J002 in the tracker after the update
    assert score(5, 2000, 8, 5, "Tidak", w) == (0, "C")                 # does not accept Indonesia -> 0
    assert score(5, 2000, 8, 5, "Ya", w) == (100, "A")
    assert excel_round(62.5) == 63 and excel_round(62.4) == 62           # Excel rounding, not Python's


def test_salary_must_appear_in_the_posting():
    text = "Compensation: USD 2,500 - 3,000 per month, fully remote."
    assert salary_supported(Salary(min=2500, max=3000, currency="USD", period="month"), text)
    assert not salary_supported(Salary(min=4000, max=6000, currency="USD", period="month"), text)


def test_normalize_link_and_real_tracker_duplicates():
    assert normalize_link("https://www.Example.com/jobs/1/?utm_source=x#apply") == "example.com/jobs/1"
    t = Tracker(TRACKER)
    assert t.weights.target_pay == 1000
    j002 = "https://jobfound.org/job/productist-ai-is-hiring-for-ai-agents-engineer-india-india-1-november-2026"
    assert t.duplicate_of(j002 + "?utm_source=linkedin") == "J002"
    assert t.next_id().startswith("J") and int(t.next_id()[1:]) > 11


def sample_extracted(**over):
    base = dict(company="Fiktif AI", position="AI QA Engineer", work_type="Full-time", legal_status="Contractor",
                remote=True, accepts_indonesia="Ya", timezone="UTC+8",
                salary=Salary(min=1500, max=2000, currency="USD", period="month"),
                requirements=["LLM evaluation", "Python"], skill_match=5,
                skill_match_reason="LLM eval and Python match the profile closely.", odds=4,
                odds_reason="Mid-level role, remote APAC, English.")
    base.update(over)
    return Extracted(**base)


def test_build_row_flags_low_pay_and_marks_skip():
    t = Tracker(TRACKER)
    text = "Pay: 600 USD per month"
    ex = sample_extracted(salary=Salary(min=600, max=600, currency="USD", period="month"))
    row, details = build_row(text, "https://x.test/j", "Lainnya", ex, t, RATES, 1000, "J900")
    assert row.stage == "Skip" and "BELOW MINIMUM" in row.notes and row.salary_usd_month == 600


def test_build_row_drops_unsupported_salary():
    t = Tracker(TRACKER)
    row, details = build_row("No pay mentioned.", "", "Lainnya", sample_extracted(), t, RATES, 1000, "J901")
    assert row.salary_usd_month is None and any("not in the posting" in f for f in details["flags"])
    assert row.stage == "Lead"


def test_extract_retries_once_with_the_validation_error():
    good = sample_extracted().model_dump()
    replies = iter([json.dumps({"company": "x"}), json.dumps(good)])
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": next(replies)}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    out, trace = extract("posting text", "profile", client)
    assert out.company == "Fiktif AI" and len(trace["attempts"]) == 2
    assert "invalid" in seen[1]["messages"][-1]["content"]
    assert seen[0]["format"]["title"] == "Extracted" and seen[0]["options"]["temperature"] == 0


def test_extract_gives_up_after_two_invalid_outputs():
    client = httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"message": {"content": "{}"}})))
    with pytest.raises(ExtractionError):
        extract("posting", "profile", client)


def test_html_to_text_drops_scripts():
    assert html_to_text("<html><head><title>x</title></head><body><script>bad()</script><p>Hello</p>"
                        "<li>Python</li></body></html>").split() == ["Hello", "Python"]


# --- rule-based readers (added after the first live run) ------------------------------------------------------------

from jobscout.patterns import find_location, find_salary, find_timezone, requires_phd, years_required  # noqa: E402


@pytest.mark.parametrize("text, exp", [
    ("Compensation: USD 2,000 - 2,800 per month.", (2000, 2800, "USD", "month", 1)),
    ("Salary: 3-5 LPA.", (3, 5, "INR", "year", 100000)),
    ("Base salary $180,000 - $220,000 per year.", (180000, 220000, "USD", "year", 1)),
    ("Gaji Rp 18-20 juta per bulan", (18, 20, "IDR", "month", 1000000)),
    ("$25-40/hr contract", (25, 40, "USD", "hour", 1)),
    ("$120k-150k", (120, 150, "USD", "year", 1000)),
])
def test_find_salary(text, exp):
    s = find_salary(text)
    assert (s.min, s.max, s.currency, s.period, s.multiplier) == exp


def test_find_salary_none_without_currency_or_period():
    assert find_salary("We offer a competitive salary.") is None
    assert find_salary("Team of 25 people, founded 2019.") is None


def test_timezone_location_and_seniority():
    assert find_timezone("APAC time zones (UTC+8 preferred)") == "UTC+8"
    assert find_timezone("remote (India Standard Time, UTC+5:30)") == "UTC+5:30"
    assert find_timezone("Eastern Time (EST) core hours") == "EST"
    assert find_location("Remote within the United States only; must be authorized to work in the US")[1] == "Tidak"
    assert find_location("Fully remote, APAC time zones")[1] == "Ya"
    assert find_location("Hybrid role in Berlin") == (False, None)
    assert years_required("3+ years QA, 7+ years building evals") == 7
    assert requires_phd("Requirements: PhD in ML") and not requires_phd("PhD is a plus")


def test_build_row_rules_override_model_and_cap_senior_roles():
    t = Tracker(TRACKER)
    text = ("Remote within the United States only. EST core hours. PhD in ML, 7+ years. "
            "Base salary $180,000 - $220,000 per year.")
    ex = sample_extracted(salary=None, timezone=None, accepts_indonesia="Belum jelas", skill_match=5, odds=3)
    row, details = build_row(text, "", "Lainnya", ex, t, RATES, 1000, "J902")
    assert row.accepts_indonesia == "Tidak" and row.score == 0 and row.stage == "Skip"
    assert row.salary_usd_month == 18333 and details["origin"]["salary"] == "rule"
    assert row.skill_match == 3 and row.odds == 1 and "wajib PhD" in row.notes


# --- P7-03 evaluation maths (labels themselves are Jordy's) ----------------------------------------------------------

from jobscout.evaluate import agreement, evaluate, weighted_kappa  # noqa: E402


def test_weighted_kappa_and_agreement():
    assert weighted_kappa([1, 2, 3, 4, 5], [1, 2, 3, 4, 5]) == 1.0
    assert weighted_kappa([5, 4, 3, 2, 1], [1, 2, 3, 4, 5]) < 0
    a = agreement([3, 4, 5], [3, 5, 2])
    assert a["exact"] == 0.333 and a["within_1"] == 0.667 and a["mae"] == 1.33


def test_evaluate_matches_by_link(tmp_path):
    log = tmp_path / "log.jsonl"
    log.write_text("\n".join(json.dumps(e) for e in [
        {"result": "added", "link": "https://a.test/1", "row": {"skill_match": 4, "odds": 3, "notes": "n",
                                                                "work_type": "Full-time", "salary_usd_month": 2000}},
        {"result": "duplicate of J002: not added", "link": "https://b.test/2"}]), encoding="utf-8")
    labels = tmp_path / "manual.csv"
    labels.write_text("link,skill_match,odds,work_type,salary_usd_month\nhttps://www.a.test/1/,5,3,Full-time,2100\n"
                      "https://c.test/3,2,2,,\n", encoding="utf-8")
    out = evaluate(labels, log)
    assert (out["labels"], out["matched"]) == (2, 1)
    assert out["skill_match"]["mae"] == 1.0 and out["odds"]["exact"] == 1.0
    assert out["fields"]["work_type"]["accuracy"] == 1.0 and out["fields"]["salary_usd_month"]["accuracy"] == 1.0
