"""Send a real SMS — through Brevo or MSG91 (sms.provider in config.yaml).

  brevo  — Brevo transactional SMS API. Needs BREVO_API_KEY (a v3 API key from
           Brevo -> SMTP & API -> API Keys; the SMTP key used for email does
           NOT work here) and SMS credits on the account.
  msg91  — MSG91 (India). Needs MSG91_AUTHKEY, an approved sender ID and, for
           Indian numbers, the DLT template ID the message text is registered
           under (sms.msg91_dlt_template_id).

Confirmation-gated, because a text message can't be unsent.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from .confirmation import confirm_action
from .registry import humaira_tool

_BREVO_API = "https://api.brevo.com/v3/transactionalSMS/sms"
_MSG91_API = "https://api.msg91.com/api/sendhttp.php"


def _normalize_number(number: str, default_country: str) -> str:
    digits = re.sub(r"[^\d+]", "", number or "")
    if digits.startswith("+"):
        return digits
    digits = digits.lstrip("0")
    cc = re.sub(r"\D", "", default_country or "")
    return f"+{cc}{digits}" if cc and not digits.startswith(cc) else f"+{digits}"


def _send_brevo(settings, number: str, message: str) -> str:
    key = os.environ.get(settings.get("sms.brevo_api_key_env", "BREVO_API_KEY"), "")
    if not key:
        return ("SMS via Brevo isn't set up: add BREVO_API_KEY (a Brevo v3 API key) to .env "
                "and make sure the Brevo account has SMS credits.")
    sender = (settings.get("sms.sender") or "Humaira")[:11]
    payload = json.dumps({
        "type": "transactional", "unicodeEnabled": True,
        "sender": sender, "recipient": number, "content": message,
    }).encode("utf-8")
    req = urllib.request.Request(
        _BREVO_API, data=payload, method="POST",
        headers={"api-key": key, "Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace") or "{}")
        left = body.get("remainingCredits")
        return f"Text sent to {number}." + (f" ({left:g} SMS credits left.)" if isinstance(left, (int, float)) else "")
    except urllib.error.HTTPError as e:
        return f"Brevo refused the SMS ({e.code}): {e.read().decode('utf-8', 'replace')[:300]}"
    except Exception as e:
        return f"Couldn't send the SMS via Brevo: {e}"


def _send_msg91(settings, number: str, message: str) -> str:
    key = os.environ.get(settings.get("sms.msg91_authkey_env", "MSG91_AUTHKEY"), "")
    if not key:
        return "SMS via MSG91 isn't set up: add MSG91_AUTHKEY to .env."
    sender = (settings.get("sms.msg91_sender") or settings.get("sms.sender") or "HUMAIR")[:6]
    params = {
        "authkey": key,
        "mobiles": number.lstrip("+"),
        "message": message,
        "sender": sender,
        "route": str(settings.get("sms.msg91_route", 4)),   # 4 = transactional
        "country": re.sub(r"\D", "", str(settings.get("sms.default_country_code", "91"))) or "91",
        "unicode": "1",
    }
    dlt = (settings.get("sms.msg91_dlt_template_id") or "").strip()
    if dlt:
        params["DLT_TE_ID"] = dlt
    try:
        with urllib.request.urlopen(_MSG91_API + "?" + urllib.parse.urlencode(params), timeout=20) as resp:
            body = resp.read().decode("utf-8", "replace").strip()
        # Success is a bare request id; errors come back as JSON with "type":"error".
        if body.startswith("{") and '"error"' in body.lower():
            return f"MSG91 refused the SMS: {body[:300]}"
        return f"Text sent to {number} via MSG91 (request {body[:40]})."
    except urllib.error.HTTPError as e:
        return f"MSG91 refused the SMS ({e.code}): {e.read().decode('utf-8', 'replace')[:300]}"
    except Exception as e:
        return f"Couldn't send the SMS via MSG91: {e}"


@humaira_tool(is_risky=True)
def send_sms(to: str, message: str) -> str:
    """Send a text message (SMS) to a phone number (via Brevo or MSG91, per
    config). Asks the user to confirm first.

    Args:
        to: Phone number, ideally with country code (e.g. "+919876543210").
        message: The text to send (keep it under 160 characters if possible).
    """
    from ..config import get_settings

    settings = get_settings()
    provider = (settings.get("sms.provider") or "brevo").strip().lower()
    number = _normalize_number(to, settings.get("sms.default_country_code", "91"))
    if not confirm_action(f"send a text message to {number} saying: {message}"):
        return "Cancelled — the user did not confirm sending the SMS."
    if provider == "msg91":
        return _send_msg91(settings, number, message)
    return _send_brevo(settings, number, message)
