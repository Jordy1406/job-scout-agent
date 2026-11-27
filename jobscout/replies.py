"""Read HR replies from Gmail, read-only (Job Hunter Lite, phase 5).

    python -m jobscout replies [--days 14]

Opens INBOX with IMAP in read-only mode (messages stay unread, nothing is moved or deleted), looks only at mail from
the last N days whose sender domain or subject matches a company Jordy has applied to or is reviewing, and sorts each
match into INTERVIEW (an invitation), REPLIED (any other answer, including a rejection) or nothing. Only the local
store changes. No mail is sent; a follow-up is suggested in the report, and Jordy writes it.

.env: GMAIL_USER and GMAIL_APP_PASSWORD (Google app password).
"""

from __future__ import annotations

import email
import imaplib
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.header import decode_header, make_header
from email.utils import parseaddr

from jobscout import db

INTERVIEW = re.compile(r"\b(interview|schedule a (call|chat)|next step|availability|calendly|technical (test|"
                       r"assessment)|take-home|wawancara|jadwal)\b", re.I)
REJECTION = re.compile(r"\b(unfortunately|not (to )?(move|moving) forward|other candidates|position has been filled|"
                       r"regret|tidak dapat melanjutkan|belum dapat)\b", re.I)


@dataclass
class Mail:
    sender: str
    subject: str
    body: str


def _decode(v) -> str:
    return str(make_header(decode_header(v or "")))


def _company_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower().split("(")[0])


def classify(mail: Mail) -> str | None:
    text = f"{mail.subject}\n{mail.body[:4000]}"
    if REJECTION.search(text):
        return "REPLIED"
    if INTERVIEW.search(text):
        return "INTERVIEW"
    return "REPLIED"


def match(mail: Mail, companies: dict[str, int]) -> int | None:
    domain = parseaddr(mail.sender)[1].split("@")[-1].lower()
    hay = re.sub(r"[^a-z0-9]", "", f"{domain} {mail.subject}".lower())
    for key, opp_id in companies.items():
        if len(key) >= 3 and key in hay:
            return opp_id
    return None


def fetch(user: str, app_password: str, days: int, imap_factory=imaplib.IMAP4_SSL) -> list[Mail]:
    out = []
    with imap_factory("imap.gmail.com") as imap:
        imap.login(user, app_password)
        imap.select("INBOX", readonly=True)               # read-only: flags are not changed
        since = (datetime.now() - timedelta(days=days)).strftime("%d-%b-%Y")
        _, data = imap.search(None, f'(SINCE "{since}")')
        for num in (data[0] or b"").split()[-300:]:
            _, parts = imap.fetch(num, "(BODY.PEEK[])")     # PEEK: does not mark as read
            msg = email.message_from_bytes(parts[0][1])
            body = ""
            for part in msg.walk():
                if part.get_content_type() == "text/plain":
                    body = (part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8",
                                                                         errors="replace")
                    break
            out.append(Mail(_decode(msg.get("From")), _decode(msg.get("Subject")), body))
    return out


def apply(con: sqlite3.Connection, mails: list[Mail]) -> list[tuple[int, str, str]]:
    companies = {_company_key(c): i for i, c in con.execute(
        "SELECT id, company_name FROM opportunities WHERE status IN ('PENDING_REVIEW', 'APPLIED_BY_JORDY', 'REPLIED')")}
    changes = []
    for m in mails:
        opp = match(m, companies)
        if opp is None:
            continue
        new = classify(m)
        cur = con.execute("SELECT status FROM opportunities WHERE id = ?", (opp,)).fetchone()[0]
        if cur == "INTERVIEW" or (cur == new):
            continue
        con.execute("UPDATE opportunities SET status = ?, updated_at = datetime('now') WHERE id = ?", (new, opp))
        changes.append((opp, new, m.subject[:80]))
    con.commit()
    db.log(con, "replies", "OK", items=len(mails), notes=f"{len(changes)} status change(s)")
    return changes
