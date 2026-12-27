"""Read the user's email inbox over IMAP (Gmail, Hostinger, etc.).

Read-only: lists recent messages, reads a full message, or searches. Configure
the email address + IMAP host in config.yaml and the app password in .env.
"""

from __future__ import annotations

import email
import imaplib
import os
from email.header import decode_header

from .registry import humaira_tool


def _decode(value: str | None) -> str:
    if not value:
        return ""
    parts = []
    for text, enc in decode_header(value):
        if isinstance(text, bytes):
            parts.append(text.decode(enc or "utf-8", "replace"))
        else:
            parts.append(text)
    return "".join(parts).strip()


def _connect():
    from ..config import get_settings

    settings = get_settings()
    host = settings.get("email.imap_host", "imap.gmail.com")
    address = settings.get("email.address", "")
    password = os.environ.get(settings.get("email.password_env", "EMAIL_PASSWORD"), "").replace(" ", "")
    if not (address and password):
        return None, "Inbox reading isn't set up — add email.address in config.yaml and the app password in .env."
    try:
        conn = imaplib.IMAP4_SSL(host, timeout=20)
        conn.login(address, password)
        return conn, None
    except Exception as e:
        return None, f"Couldn't sign in to the mailbox: {e}"


def _body_text(msg) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in str(part.get("Content-Disposition")):
                payload = part.get_payload(decode=True)
                if payload:
                    return payload.decode(part.get_content_charset() or "utf-8", "replace").strip()
        return "(no plain-text body)"
    payload = msg.get_payload(decode=True)
    return payload.decode(msg.get_content_charset() or "utf-8", "replace").strip() if payload else ""


@humaira_tool()
def check_email(count: int = 5, unread_only: bool = False) -> str:
    """List the most recent emails in the inbox (sender, subject, date).

    Args:
        count: How many recent emails to list.
        unread_only: If True, only list unread messages.
    """
    conn, err = _connect()
    if err:
        return err
    try:
        conn.select("INBOX")
        criteria = "UNSEEN" if unread_only else "ALL"
        _, data = conn.search(None, criteria)
        ids = data[0].split()
        if not ids:
            return "No unread emails." if unread_only else "Your inbox looks empty."
        ids = ids[-max(1, count):]
        lines = []
        for msg_id in reversed(ids):
            _, msg_data = conn.fetch(msg_id, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
            msg = email.message_from_bytes(msg_data[0][1])
            frm = _decode(msg.get("From"))
            subj = _decode(msg.get("Subject")) or "(no subject)"
            lines.append(f"From {frm} — {subj}")
        header = "Unread emails:" if unread_only else "Recent emails:"
        return header + "\n" + "\n".join(lines)
    finally:
        try:
            conn.logout()
        except Exception:
            pass


@humaira_tool()
def read_latest_email() -> str:
    """Read the full text of the most recent email in the inbox."""
    conn, err = _connect()
    if err:
        return err
    try:
        conn.select("INBOX")
        _, data = conn.search(None, "ALL")
        ids = data[0].split()
        if not ids:
            return "Your inbox is empty."
        _, msg_data = conn.fetch(ids[-1], "(RFC822)")
        msg = email.message_from_bytes(msg_data[0][1])
        frm = _decode(msg.get("From"))
        subj = _decode(msg.get("Subject")) or "(no subject)"
        body = _body_text(msg)
        if len(body) > 2000:
            body = body[:2000] + "\n...(truncated)"
        return f"From: {frm}\nSubject: {subj}\n\n{body}"
    finally:
        try:
            conn.logout()
        except Exception:
            pass


@humaira_tool()
def search_email(query: str, count: int = 5) -> str:
    """Search the inbox for emails matching text (sender, subject, or body).

    Args:
        query: What to search for.
        count: Max results to return.
    """
    conn, err = _connect()
    if err:
        return err
    try:
        conn.select("INBOX")
        _, data = conn.search(None, "TEXT", f'"{query}"')
        ids = data[0].split()
        if not ids:
            return f"No emails found matching '{query}'."
        lines = []
        for msg_id in reversed(ids[-max(1, count):]):
            _, msg_data = conn.fetch(msg_id, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])")
            msg = email.message_from_bytes(msg_data[0][1])
            lines.append(f"From {_decode(msg.get('From'))} — {_decode(msg.get('Subject')) or '(no subject)'}")
        return f"Emails matching '{query}':\n" + "\n".join(lines)
    finally:
        try:
            conn.logout()
        except Exception:
            pass
