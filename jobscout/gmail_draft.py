"""Gmail drafts over IMAP (optional, Job Hunter Lite phase 4). A draft is only ever APPENDED to the Drafts folder:
this module has no code path that sends mail, and the recipient is left empty for Jordy to fill in.

.env (git-ignored): GMAIL_USER and GMAIL_APP_PASSWORD (a Google app password, created by Jordy in his Google account;
never his normal password). Without them the Telegram "Draf Gmail" button explains how to set it up.
"""

from __future__ import annotations

import imaplib
import time
from email.message import EmailMessage
from pathlib import Path

DRAFTS = '"[Gmail]/Drafts"'


def build(subject: str, body: str, attachments: list[Path], sender: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, "", subject
    msg.set_content(body)
    for p in attachments:
        msg.add_attachment(p.read_bytes(), maintype="application", subtype="pdf", filename=p.name)
    return msg


def save_draft(msg: EmailMessage, user: str, app_password: str, imap_factory=imaplib.IMAP4_SSL) -> None:
    with imap_factory("imap.gmail.com") as imap:
        imap.login(user, app_password)
        imap.append(DRAFTS, r"\Draft", imaplib.Time2Internaldate(time.time()), msg.as_bytes())


def draft_for_pack(folder: Path, role: str, company: str, user: str, app_password: str,
                   imap_factory=imaplib.IMAP4_SSL) -> str:
    pdfs = sorted(folder.glob("*.pdf"))
    body = (f"Dear Hiring Team,\n\nPlease find attached my CV and cover letter for the {role} role at {company}.\n\n"
            "Best regards,\nJordy Dwi Prakoso\n")
    save_draft(build(f"Application: {role} – Jordy Dwi Prakoso", body, pdfs, user), user, app_password, imap_factory)
    return f"Draf Gmail dibuat untuk {company} ({len(pdfs)} lampiran). Isi penerimanya lalu kirim sendiri."
