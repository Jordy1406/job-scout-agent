"""Job Hunter Lite, phase 5: daily report, read-only reply reader, Jobicy region queries (offline)."""

import json
from email.message import EmailMessage

import httpx

from jobscout import db, replies, report, sources


def _store(tmp_path):
    con = db.connect(tmp_path / "h.sqlite")
    for i, (company, status) in enumerate([("Acme", "PENDING_REVIEW"), ("Beta Labs", "APPLIED_BY_JORDY"),
                                           ("Gamma", "LOW_MATCH")], 1):
        db.add_opportunity(con, url=f"https://jobs.example.com/{i}", company=company, role="SDET",
                           pipeline_type="REMOTE_JOB", source="Test", status=status)
    con.execute("UPDATE opportunities SET score_reasons = ? WHERE id = 1", (json.dumps(["x", "gaps: Kubernetes, Cypress"]),))
    con.execute("UPDATE opportunities SET updated_at = datetime('now', '-9 days') WHERE id = 2")
    db.log(con, "scan:remoteok", "OK", items=100, notes="2 new")
    con.commit()
    return con


def test_report_counts_come_from_the_store(tmp_path):
    text = report.build(_store(tmp_path))
    assert "🔎 Scan terakhir: remoteok 100 (2 new)" in text
    assert "Lowongan baru: 3 (relevan: 2)" in text
    assert "Menunggu review kamu: 1" in text and "#1 SDET · Acme" in text
    assert "Belum ada balasan setelah 7 hari" in text and "#2 SDET · Beta Labs" in text
    assert "Kubernetes (1), Cypress (1)" in text
    assert text.endswith("Tidak ada lamaran atau email yang dikirim otomatis.")


def _mail(sender, subject, body):
    m = EmailMessage()
    m["From"], m["Subject"] = sender, subject
    m.set_content(body)
    return m.as_bytes()


class FakeIMAP:
    def __init__(self, host, mails=()):
        self.mails, self.calls = list(mails), []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, *a):
        self.calls.append("login")

    def select(self, box, readonly=False):
        self.calls.append(("select", box, readonly))
        return "OK", [b"1"]

    def search(self, charset, query):
        return "OK", [" ".join(str(i + 1) for i in range(len(self.mails))).encode()]

    def fetch(self, num, what):
        self.calls.append(("fetch", what))
        return "OK", [(b"", self.mails[int(num) - 1])]

    def store(self, *a):
        raise AssertionError("must not change flags")


def test_reader_is_read_only_and_does_not_mark_mail_as_read():
    imap = FakeIMAP("x", [_mail("hr@acme.io", "Your application", "Thanks!")])
    mails = replies.fetch("me@example.com", "pw", 14, imap_factory=lambda host: imap)
    assert mails[0].subject == "Your application"
    assert ("select", "INBOX", True) in imap.calls and ("fetch", "(BODY.PEEK[])") in imap.calls


def test_replies_move_status_only_for_companies_in_the_pipeline(tmp_path):
    con = _store(tmp_path)
    mails = [replies.Mail("Talent <talent@acme.io>", "Next steps: interview", "Please share your availability."),
             replies.Mail("jobs@betalabs.com", "Update on your application", "Unfortunately we will not move forward."),
             replies.Mail("news@gamma.com", "Interview tips", "newsletter"),          # Gamma is LOW_MATCH: ignored
             replies.Mail("friend@example.com", "hi", "hello")]
    changes = replies.apply(con, mails)
    assert {(i, s) for i, s, _ in changes} == {(1, "INTERVIEW"), (2, "REPLIED")}
    assert con.execute("SELECT status FROM opportunities WHERE id = 3").fetchone()[0] == "LOW_MATCH"
    assert replies.apply(con, mails) == []                       # a second read changes nothing


def test_jobicy_uses_region_queries_by_default():
    seen = []

    def api(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200, json={"jobs": []})
    sources.fetch("jobicy", {"count": 5}, httpx.Client(transport=httpx.MockTransport(api)))
    assert seen == [{"count": "5", "geo": "apac"}, {"count": "5", "geo": "anywhere"}]


def test_catch_up_run_is_skipped_when_a_recent_run_succeeded(tmp_path, monkeypatch):
    con = db.connect(tmp_path / "h.sqlite")
    assert report.last_daily_age_hours(con) is None
    db.log(con, "daily", "OK")
    assert report.last_daily_age_hours(con) < 0.1
    con.execute("UPDATE health_log SET at = datetime('now', '-30 hours') WHERE step = 'daily'")
    con.commit()
    assert 29.9 < report.last_daily_age_hours(con) < 30.1
