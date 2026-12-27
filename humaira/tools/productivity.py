"""High-reliability real-world task tools: compose email, schedule events.

These use direct pre-filled URLs (Gmail compose, Google Calendar) instead of
fragile screen-clicking, so they work every time. Set send=True to also submit
it (via the vision engine clicking Send/Save)."""

from __future__ import annotations

import os
import smtplib
import urllib.parse
from email.mime.text import MIMEText
from email.utils import formataddr

from .browser import open_in_chrome
from .confirmation import confirm_action
from .registry import humaira_tool


def _smtp_configured(settings) -> bool:
    host = settings.get("smtp.host", "")
    user = settings.get("smtp.user", "")
    from_email = settings.get("smtp.from_email", "") or user
    password = os.environ.get(settings.get("smtp.password_env", "SMTP_PASSWORD"), "")
    return bool(host and user and password and from_email)


def _send_via_smtp(settings, to: str, subject: str, body: str) -> str:
    """Send via SMTP (works with Brevo, Hostinger, Gmail, ...)."""
    host = settings.get("smtp.host", "")
    user = settings.get("smtp.user", "")
    from_email = settings.get("smtp.from_email", "") or user
    password = os.environ.get(settings.get("smtp.password_env", "SMTP_PASSWORD"), "")
    port = int(settings.get("smtp.port", 587))
    from_name = settings.get("smtp.from_name", "Humaira")
    recipients = [a.strip() for a in to.split(",") if a.strip()]

    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = formataddr((from_name, from_email))
    msg["To"] = ", ".join(recipients)

    try:
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, timeout=25)
        else:
            server = smtplib.SMTP(host, port, timeout=25)
            server.starttls()
        with server:
            server.login(user, password)
            server.sendmail(from_email, recipients, msg.as_string())
        return f"Email sent to {to} — subject '{subject}'."
    except Exception as e:
        return f"Couldn't send the email over SMTP: {e}"


@humaira_tool(is_risky=True)
def send_email(to: str, subject: str, body: str) -> str:
    """Actually SEND an email immediately via SMTP (Brevo/Hostinger — no
    browser). Sending is outward-facing and hard to undo, so it confirms the
    recipient first. If SMTP isn't configured, falls back to opening a
    pre-filled Gmail draft for the user to send.

    Args:
        to: Recipient email address(es), comma-separated.
        subject: The email subject line.
        body: The email body text.
    """
    from ..config import get_settings

    settings = get_settings()

    # No SMTP configured -> open a Gmail draft instead (still useful).
    if not _smtp_configured(settings):
        result = compose_email.call({"to": to, "subject": subject, "body": body})
        return result + " (Direct sending isn't set up yet, so I opened a Gmail draft instead.)"

    if not confirm_action(f"send an email to {to} with the subject '{subject}'"):
        return "Cancelled — the user did not confirm sending the email."

    return _send_via_smtp(settings, to, subject, body)


@humaira_tool()
def compose_email(to: str, subject: str, body: str, send: bool = False) -> str:
    """Open Gmail with a new email fully pre-filled (recipient, subject, body).
    Opens in Chrome where the user is signed in. By default it opens ready for
    a quick review; set send=True to also click Send automatically.

    Args:
        to: Recipient email address(es), comma-separated.
        subject: The email subject line.
        body: The email body text.
        send: If True, submit the email after composing. Default False (opens
            it ready to send so the user can glance at it first).
    """
    params = urllib.parse.urlencode(
        {"view": "cm", "fs": "1", "to": to, "su": subject, "body": body}
    )
    url = f"https://mail.google.com/mail/?{params}"
    open_in_chrome.call({"url": url})
    if not send:
        return (
            f"Opened Gmail with a draft to {to} — subject '{subject}'. "
            "It's ready; say 'send it' when you want it sent."
        )
    # Let Gmail's compose window load, then have the vision engine click Send.
    from ..config import get_settings
    from .. import vision
    import time

    time.sleep(4)
    result = vision.run_computer_task(
        "In the open Gmail compose window, click the blue Send button to send the email.",
        get_settings(),
    )
    return f"Composed and attempted to send the email to {to}. {result}"


@humaira_tool()
def create_calendar_event(
    title: str, start: str = "", end: str = "", details: str = "", location: str = ""
) -> str:
    """Open Google Calendar with a new event pre-filled (for scheduling
    meetings, interviews, reminders). Opens in Chrome; the user clicks Save.

    Args:
        title: Event title, e.g. "Interview with Acme Corp".
        start: Start time as "YYYY-MM-DD HH:MM" (24-hour) or empty to let the
            user pick.
        end: End time as "YYYY-MM-DD HH:MM" or empty.
        details: Notes/description for the event.
        location: Where the event is (address, video link, etc.).
    """
    def _fmt(dt: str) -> str:
        # "2026-07-20 14:00" -> "20260720T140000"
        dt = dt.strip().replace("-", "").replace(":", "").replace(" ", "T")
        return dt + "00" if len(dt) == 13 else dt

    query = {"action": "TEMPLATE", "text": title}
    if start and end:
        query["dates"] = f"{_fmt(start)}/{_fmt(end)}"
    if details:
        query["details"] = details
    if location:
        query["location"] = location
    url = "https://calendar.google.com/calendar/render?" + urllib.parse.urlencode(query)
    open_in_chrome.call({"url": url})
    return f"Opened Google Calendar with an event '{title}' pre-filled. Review and click Save."


@humaira_tool()
def whatsapp_message(to: str, message: str, send: bool = False) -> str:
    """Open a WhatsApp chat in Chrome (WhatsApp Web) with the message already
    typed, ready to send. Set send=True to also press Enter.

    Args:
        to: Phone number with country code (e.g. "+919876543210"); digits only
            also work (assumes India +91).
        message: The message text.
        send: If True, press Enter to send it after the chat loads.
    """
    import re

    digits = re.sub(r"\D", "", to or "")
    if not digits:
        return "I need the phone number to message."
    if not digits.startswith("91") and len(digits) == 10:
        digits = "91" + digits
    url = f"https://web.whatsapp.com/send?phone={digits}&text={urllib.parse.quote(message)}"
    result = open_in_chrome.call({"url": url})
    if not send:
        return (f"{result} WhatsApp is opening the chat with the message typed in; "
                "press Enter (or say 'send it') to send.")
    import time

    import pyautogui

    time.sleep(9)  # WhatsApp Web takes a while to load the chat
    pyautogui.press("enter")
    return f"Opened WhatsApp chat with {digits} and pressed Enter to send."
