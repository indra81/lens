"""Email alerts through the Gmail API, sent as a Google Workspace user.

Same setup as x-download-videos: a service account with domain-wide delegation for the
gmail.send scope (Workspace admin → Security → API controls → Domain-wide delegation)
signs in as GMAIL_SENDER. Without ALERT_EMAIL_TO, GMAIL_SENDER or the key file nothing is sent.
"""

import base64
import json
import logging
import os
import time
from email.mime.text import MIMEText

import httpx
import jwt

from app.config import settings

log = logging.getLogger(__name__)

SCOPE = "https://www.googleapis.com/auth/gmail.send"
SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"


def is_configured() -> bool:
    return bool(settings.alert_email_to and settings.gmail_sender
                and os.path.isfile(settings.gmail_service_account_file))


def _access_token() -> str:
    with open(settings.gmail_service_account_file) as f:
        account = json.load(f)
    now = int(time.time())
    assertion = jwt.encode(
        {
            "iss": account["client_email"],
            "sub": settings.gmail_sender,  # the Workspace user the mail is sent as
            "scope": SCOPE,
            "aud": account["token_uri"],
            "iat": now,
            "exp": now + 3600,
        },
        account["private_key"],
        algorithm="RS256",
        headers={"kid": account.get("private_key_id")},
    )
    r = httpx.post(
        account["token_uri"],
        data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()["access_token"]


def send_email(subject: str, body: str) -> bool:
    """Sends one email to ALERT_EMAIL_TO. Never raises: an alert must not break the caller."""
    if not is_configured():
        log.info("email not configured, not sent: %s", subject)
        return False
    try:
        message = MIMEText(body)
        message["to"] = settings.alert_email_to
        message["from"] = settings.gmail_sender
        message["subject"] = f"[{settings.app_name}] {subject}"
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
        r = httpx.post(SEND_URL, json={"raw": raw},
                       headers={"Authorization": f"Bearer {_access_token()}"}, timeout=30)
        r.raise_for_status()
        log.info("email sent: %s", subject)
        return True
    except Exception as exc:  # noqa: BLE001
        log.error("email not sent (%s): %s", subject, exc)
        return False


if __name__ == "__main__":  # python -m app.mailer: sends a test email
    logging.basicConfig(level=logging.INFO)
    raise SystemExit(0 if send_email("Test email", "Email alerts from the worker work.") else 1)
