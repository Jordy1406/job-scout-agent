"""Telegram review cards for prepared application packs (Job Hunter Lite, phase 4). Plain Bot API over httpx.

    python -m jobscout telegram-setup   # after you message your bot once: prints your chat id for .env
    python -m jobscout notify           # one card per PREPARED pack: summary, CV + letter PDFs, buttons
    python -m jobscout bot              # listens for button presses and /status (Ctrl+C to stop)

.env (git-ignored): TELEGRAM_BOT_TOKEN from @BotFather, TELEGRAM_CHAT_ID from telegram-setup.
Only messages and buttons from TELEGRAM_CHAT_ID are acted on. Buttons change the status in the local store; none of
them applies or sends anything. "Applied" records that Jordy applied himself, on the original site.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path

import httpx

from jobscout import db
from jobscout.master import ROOT
from jobscout.sources import short_location

API = "https://api.telegram.org/bot{token}/{method}"
BUTTONS = {          # callback action -> (label, new status)
    "ready": ("✅ Siap, saya lamar", "PENDING_REVIEW"),
    "applied": ("📨 Sudah saya lamar", "APPLIED_BY_JORDY"),
    "skip": ("⏭ Lewati", "IGNORED"),
    "draft": ("📧 Draf Gmail", None),
}


def load_env(path: Path = ROOT / ".env") -> dict:
    env = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return {**env, **{k: v for k, v in os.environ.items() if k.startswith(("TELEGRAM_", "GMAIL_"))}}


class Telegram:
    def __init__(self, token: str, http: httpx.Client | None = None):
        if not token:
            raise SystemExit("TELEGRAM_BOT_TOKEN is not set in .env (create a bot with @BotFather first).")
        self.token = token
        self.http = http or httpx.Client(timeout=70)

    def call(self, method: str, files=None, retries: int = 3, **params) -> dict:
        url = API.format(token=self.token, method=method)
        for attempt in range(retries):
            try:
                if files:
                    for f in files.values():          # rewind file handles before a retry
                        f[1].seek(0)
                r = (self.http.post(url, data=params, files=files) if files else self.http.post(url, json=params))
                break
            except (httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError) as exc:
                if attempt == retries - 1:
                    # the exception text can contain the URL, and the URL contains the token
                    raise RuntimeError(f"Telegram {method}: network error after {retries} tries "
                                       f"({type(exc).__name__})") from None
                time.sleep(2 ** attempt)
        body = r.json()
        if not body.get("ok"):
            # never echo the URL: it contains the token
            raise RuntimeError(f"Telegram {method} failed: {body.get('description', r.status_code)}")
        return body["result"]


def card_text(row: sqlite3.Row, card_md: str) -> str:
    gaps = next((ln.split(":", 1)[1].strip() for ln in card_md.splitlines() if ln.startswith("- Not in your CV")), "")
    return (f"🧾 #{row['id']} {row['role']}\n🏢 {row['company_name']} · {short_location(row['location'] or '') or 'lokasi tidak disebut'}\n"
            f"📄 CV: {row['cv_version']}\n⚠️ Gap: {gaps or '-'}\n🔗 {row['apply_url']}\n(via {row['source']})\n\n"
            "Cek dulu lowongan aslinya. Tombol hanya mengubah status; tidak ada yang dikirim.")


def keyboard(opp_id: int, with_draft: bool) -> str:
    row1 = [{"text": BUTTONS[a][0], "callback_data": f"{a}:{opp_id}"} for a in ("ready", "skip")]
    row2 = [{"text": BUTTONS["applied"][0], "callback_data": f"applied:{opp_id}"}]
    if with_draft:
        row2.append({"text": BUTTONS["draft"][0], "callback_data": f"draft:{opp_id}"})
    return json.dumps({"inline_keyboard": [row1, row2]})


def pack_folder(opp_id: int, apps: Path) -> Path | None:
    found = sorted(apps.glob(f"*_{opp_id}_*"))
    return found[-1] if found else None


def notify(tg: Telegram, chat_id: str, con: sqlite3.Connection, apps: Path, with_draft: bool = False) -> int:
    """One card per PREPARED pack not sent before (tracked in health_log notes as notified:<id>)."""
    con.row_factory = sqlite3.Row
    sent_ids = {int(n.split(":", 1)[1]) for (n,) in con.execute(
        "SELECT notes FROM health_log WHERE step = 'notify' AND notes LIKE 'notified:%'")}
    n = 0
    for row in con.execute("SELECT * FROM opportunities WHERE status = 'PREPARED' ORDER BY id"):
        if row["id"] in sent_ids:
            continue
        folder = pack_folder(row["id"], apps)
        if folder is None:
            continue
        card = (folder / "card.md").read_text(encoding="utf-8")
        tg.call("sendMessage", chat_id=chat_id, text=card_text(row, card), disable_web_page_preview=True,
                reply_markup=keyboard(row["id"], with_draft))
        for pdf in sorted(folder.glob("*.pdf")):
            with open(pdf, "rb") as f:
                tg.call("sendDocument", files={"document": (pdf.name, f, "application/pdf")}, chat_id=chat_id)
        db.log(con, "notify", "OK", items=1, notes=f"notified:{row['id']}")
        n += 1
    return n


def status_text(con: sqlite3.Connection) -> str:
    counts = dict(con.execute("SELECT status, COUNT(*) FROM opportunities GROUP BY status").fetchall())
    order = ["NEW", "PREPARED", "PENDING_REVIEW", "APPLIED_BY_JORDY", "REPLIED", "INTERVIEW", "IGNORED", "LOW_MATCH"]
    last = con.execute("SELECT step, status, notes, at FROM health_log WHERE step LIKE 'scan:%' "
                       "ORDER BY id DESC LIMIT 1").fetchone()
    lines = ["📊 Status lowongan"] + [f"• {s}: {counts.get(s, 0)}" for s in order]
    if last:
        lines.append(f"\nScan terakhir: {last[0]} {last[1]} ({last[2]}) {last[3]} UTC")
    return "\n".join(lines)


def handle_update(upd: dict, chat_id: str, con: sqlite3.Connection, tg: Telegram, make_draft=None) -> str:
    """Apply one update; returns what happened (for logs and tests). Foreign chats are ignored."""
    if "callback_query" in upd:
        q = upd["callback_query"]
        if str(q["message"]["chat"]["id"]) != str(chat_id):
            return "ignored: other chat"
        action, _, opp = q["data"].partition(":")
        if action not in BUTTONS or not opp.isdigit():
            return "ignored: unknown button"
        label, new_status = BUTTONS[action]
        if action == "draft":
            msg = make_draft(int(opp)) if make_draft else "Draf Gmail belum diatur (GMAIL_USER/GMAIL_APP_PASSWORD)."
        else:
            con.execute("UPDATE opportunities SET status = ?, updated_at = datetime('now') WHERE id = ?",
                        (new_status, int(opp)))
            con.commit()
            msg = f"#{opp} → {new_status}"
        try:            # Telegram accepts a button answer only within seconds; a late press gets a message instead
            tg.call("answerCallbackQuery", callback_query_id=q["id"], text=msg[:190])
        except RuntimeError:
            tg.call("sendMessage", chat_id=chat_id, text=f"✔ {msg}")
        db.log(con, "bot", "OK", items=1, notes=f"{action}:{opp}")
        return msg
    m = upd.get("message") or {}
    if str((m.get("chat") or {}).get("id")) != str(chat_id):
        return "ignored: other chat"
    text = (m.get("text") or "").strip().lower()
    if text.startswith("/status"):
        reply = status_text(con)
    else:
        reply = "Perintah: /status. Kartu lowongan datang dari `python -m jobscout notify`."
    tg.call("sendMessage", chat_id=chat_id, text=reply)
    return reply


def poll(tg: Telegram, chat_id: str, con: sqlite3.Connection, make_draft=None, once: bool = False) -> None:
    offset = None
    while True:
        updates = tg.call("getUpdates", timeout=0 if once else 50, **({"offset": offset} if offset else {}))
        for u in updates:
            offset = u["update_id"] + 1
            try:            # one bad update must not stop the bot or block the ones after it
                print(handle_update(u, chat_id, con, tg, make_draft))
            except Exception as exc:  # noqa: BLE001
                print(f"update {u['update_id']} failed: {type(exc).__name__}: {exc}")
                db.log(con, "bot", "ERROR", notes=f"update {u['update_id']}: {type(exc).__name__}")
        if once and offset:  # confirm what was processed so it is not delivered again
            tg.call("getUpdates", offset=offset, timeout=0)
        if once:
            return


def setup(tg: Telegram) -> list[tuple[str, str]]:
    """Chat ids that have messaged the bot (send it any message first)."""
    seen = {}
    for u in tg.call("getUpdates", timeout=0):
        chat = (u.get("message") or {}).get("chat") or {}
        if chat:
            seen[str(chat["id"])] = chat.get("first_name") or chat.get("title") or ""
    return list(seen.items())


def default_paths() -> tuple[Path, Path]:
    return ROOT / "out" / "hunter.sqlite", ROOT / "out" / "applications"
