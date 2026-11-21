"""Job Hunter Lite, phase 4: Telegram cards and buttons, Gmail drafts (offline: fake Telegram, fake IMAP)."""

import json
import sqlite3
from email import message_from_bytes, policy

import httpx

from jobscout import db, gmail_draft, telegram


class FakeBotAPI:
    """Records Bot API calls; answers like Telegram."""

    def __init__(self, updates=None):
        self.calls, self.updates = [], updates or []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        self.calls.append((method, request))
        result = self.updates if method == "getUpdates" else {"message_id": len(self.calls)}
        return httpx.Response(200, json={"ok": True, "result": result})

    def methods(self):
        return [m for m, _ in self.calls]


def _setup(tmp_path, status="PREPARED"):
    con = db.connect(tmp_path / "h.sqlite")
    db.add_opportunity(con, url="https://jobs.example.com/7", company="Acme", role="SDET",
                       pipeline_type="REMOTE_JOB", source="Test")
    con.execute("UPDATE opportunities SET status = ?, cv_version = 'SDET_Remote'", (status,))
    con.commit()
    folder = tmp_path / "apps" / "2026-11-21_1_acme"
    folder.mkdir(parents=True)
    (folder / "card.md").write_text("- Not in your CV (do not add...): Cypress\n", encoding="utf-8")
    (folder / "CV.pdf").write_bytes(b"%PDF cv")
    (folder / "Cover_Letter_acme.pdf").write_bytes(b"%PDF letter")
    return con, tmp_path / "apps"


def _tg(api):
    return telegram.Telegram("TEST:TOKEN", httpx.Client(transport=httpx.MockTransport(api)))


def test_notify_sends_card_with_buttons_and_both_pdfs_once(tmp_path):
    con, apps = _setup(tmp_path)
    api = FakeBotAPI()
    assert telegram.notify(_tg(api), "42", con, apps) == 1
    assert api.methods() == ["sendMessage", "sendDocument", "sendDocument"]
    body = json.loads(api.calls[0][1].content)
    assert body["chat_id"] == "42" and "Gap: Cypress" in body["text"] and "https://jobs.example.com/7" in body["text"]
    buttons = [b["callback_data"] for row in json.loads(body["reply_markup"])["inline_keyboard"] for b in row]
    assert buttons == ["ready:1", "skip:1", "applied:1"]                  # no draft button without Gmail settings
    assert telegram.notify(_tg(api), "42", con, apps) == 0                # a card is sent only once


def test_buttons_only_change_status_and_only_for_my_chat(tmp_path):
    con, _ = _setup(tmp_path)
    api = FakeBotAPI()
    tg = _tg(api)
    mine = {"callback_query": {"id": "q1", "data": "applied:1", "message": {"chat": {"id": 42}}}}
    other = {"callback_query": {"id": "q2", "data": "skip:1", "message": {"chat": {"id": 999}}}}
    assert telegram.handle_update(other, "42", con, tg) == "ignored: other chat"
    assert con.execute("SELECT status FROM opportunities").fetchone()[0] == "PREPARED"
    assert telegram.handle_update(mine, "42", con, tg) == "#1 → APPLIED_BY_JORDY"
    assert api.methods() == ["answerCallbackQuery"]                        # no message, mail or form was sent


def test_status_command_reports_counts(tmp_path):
    con, _ = _setup(tmp_path)
    api = FakeBotAPI()
    reply = telegram.handle_update({"message": {"chat": {"id": 42}, "text": "/status"}}, "42", con, _tg(api))
    assert "PREPARED: 1" in reply and "APPLIED_BY_JORDY: 0" in reply


def test_api_errors_do_not_leak_the_token():
    def api(request):
        return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})
    try:
        _tg(api).call("getMe")
    except RuntimeError as exc:
        assert "Unauthorized" in str(exc) and "TEST:TOKEN" not in str(exc)


def test_load_env_reads_keys(tmp_path, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    p = tmp_path / ".env"
    p.write_text("# comment\nTELEGRAM_BOT_TOKEN='abc'\nTELEGRAM_CHAT_ID=42\n", encoding="utf-8")
    assert telegram.load_env(p) == {"TELEGRAM_BOT_TOKEN": "abc", "TELEGRAM_CHAT_ID": "42"}


class FakeIMAP:
    instances = []

    def __init__(self, host):
        self.host, self.appended = host, []
        FakeIMAP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, user, pw):
        self.user = user

    def append(self, mailbox, flags, date, data):
        self.appended.append((mailbox, flags, data))

    def send(self, *a):                                 # an IMAP connection cannot send mail; make sure we never try
        raise AssertionError("must not send")


def test_gmail_draft_is_appended_to_drafts_with_attachments_and_no_recipient(tmp_path):
    _, apps = _setup(tmp_path)
    msg = gmail_draft.draft_for_pack(apps / "2026-11-21_1_acme", "SDET", "Acme", "me@example.com", "app-pw",
                                     imap_factory=FakeIMAP)
    imap = FakeIMAP.instances[-1]
    [(mailbox, flags, data)] = imap.appended
    mail = message_from_bytes(data, policy=policy.default)
    assert mailbox == '"[Gmail]/Drafts"' and flags == r"\Draft" and mail["To"] == ""
    assert sorted(p.get_filename() for p in mail.iter_attachments()) == ["CV.pdf", "Cover_Letter_acme.pdf"]
    assert "Isi penerimanya lalu kirim sendiri" in msg


def test_a_late_button_press_still_counts_and_gets_a_message(tmp_path):
    """Found live on 2026-11-21: Telegram refuses answerCallbackQuery for a press older than a few seconds."""
    con, _ = _setup(tmp_path)
    calls = []

    def api(request):
        method = request.url.path.rsplit("/", 1)[-1]
        calls.append(method)
        if method == "answerCallbackQuery":
            return httpx.Response(400, json={"ok": False, "description": "Bad Request: query is too old"})
        return httpx.Response(200, json={"ok": True, "result": {}})
    upd = {"callback_query": {"id": "q", "data": "skip:1", "message": {"chat": {"id": 42}}}}
    assert telegram.handle_update(upd, "42", con, _tg(api)) == "#1 → IGNORED"
    assert calls == ["answerCallbackQuery", "sendMessage"]
    assert con.execute("SELECT status FROM opportunities").fetchone()[0] == "IGNORED"


def test_one_failing_update_does_not_stop_the_others(tmp_path):
    con, _ = _setup(tmp_path)
    updates = [{"update_id": 1, "callback_query": {"id": "a", "data": "applied:1", "message": {"chat": {"id": 42}}}},
               {"update_id": 2, "message": {"chat": {"id": 42}, "text": "/status"}}]
    sent = []

    def api(request):
        method = request.url.path.rsplit("/", 1)[-1]
        if method == "getUpdates":
            body = json.loads(request.content or b"{}")
            return httpx.Response(200, json={"ok": True, "result": [] if body.get("offset") else updates})
        if method == "answerCallbackQuery":
            return httpx.Response(400, json={"ok": False, "description": "query is too old"})
        body = json.loads(request.content or b"{}")
        if method == "sendMessage" and body.get("text", "").startswith("✔"):
            raise httpx.ConnectError("reset")            # the fallback message for update 1 cannot be sent
        sent.append(body.get("text", ""))
        return httpx.Response(200, json={"ok": True, "result": {}})
    telegram.poll(_tg(api), "42", con, once=True)
    assert any("Status lowongan" in t for t in sent)    # /status was still answered
    assert con.execute("SELECT status FROM health_log WHERE step = 'bot' ORDER BY id").fetchall()[0] == ("ERROR",)
