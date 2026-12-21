"""Email (SMTP / Gmail App Password) and WhatsApp (CallMeBot or Twilio) senders."""
from __future__ import annotations

import logging
import mimetypes
import smtplib
import ssl
import time
from email.message import EmailMessage
from pathlib import Path

import requests

log = logging.getLogger(__name__)


def send_email(cfg, subject: str, html: str, text: str, attachments: list[str] | None = None):
    host, port = cfg.e("SMTP_HOST", "smtp.gmail.com"), int(cfg.e("SMTP_PORT", "587"))
    user, pwd, to = cfg.e("SMTP_USER"), cfg.e("SMTP_APP_PASSWORD").replace(" ", ""), cfg.e("EMAIL_TO") or cfg.e("SMTP_USER")
    if not (user and pwd and to):
        raise RuntimeError("Email not configured: set SMTP_USER, SMTP_APP_PASSWORD, EMAIL_TO in .env")
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, user, to
    msg.set_content(text or "See HTML version.")
    msg.add_alternative(html, subtype="html")
    total = 0
    for a in attachments or []:
        p = Path(a)
        if not p.exists():
            continue
        data = p.read_bytes()
        total += len(data)
        if total > 20 * 1024 * 1024:  # Gmail limit is 25 MB
            log.warning("Attachment size limit reached, skipping %s", p.name)
            break
        ctype, _ = mimetypes.guess_type(p.name)
        maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=p.name)
    ctx = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=ctx, timeout=60) as s:
            s.login(user, pwd)
            s.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=60) as s:
            s.starttls(context=ctx)
            s.login(user, pwd)
            s.send_message(msg)
    log.info("Email sent to %s (%d attachments)", to, len(attachments or []))


def send_whatsapp(cfg, text: str):
    provider = (cfg.e("WHATSAPP_PROVIDER", "none") or "none").lower()
    if provider == "callmebot":
        _callmebot(cfg, text)
    elif provider == "twilio":
        _twilio(cfg, text)
    else:
        raise RuntimeError("WHATSAPP_PROVIDER is 'none': set callmebot or twilio in .env")


def _chunks(text: str, n: int):
    parts, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > n:
            parts.append(cur)
            cur = ""
        cur += line + "\n"
    if cur.strip():
        parts.append(cur)
    return parts


def _callmebot(cfg, text: str):
    phone, key = cfg.e("CALLMEBOT_PHONE"), cfg.e("CALLMEBOT_APIKEY")
    if not (phone and key):
        raise RuntimeError("Set CALLMEBOT_PHONE and CALLMEBOT_APIKEY in .env")
    for i, chunk in enumerate(_chunks(text, 900)):
        if i:
            time.sleep(4)  # CallMeBot rate-limits bursts
        r = requests.get("https://api.callmebot.com/whatsapp.php",
                         params={"phone": phone, "text": chunk, "apikey": key}, timeout=30)
        if r.status_code >= 400 or "error" in r.text.lower()[:200]:
            raise RuntimeError(f"CallMeBot error {r.status_code}: {r.text[:200]}")


def _twilio(cfg, text: str):
    sid, tok = cfg.e("TWILIO_ACCOUNT_SID"), cfg.e("TWILIO_AUTH_TOKEN")
    frm, to = cfg.e("TWILIO_WHATSAPP_FROM"), cfg.e("TWILIO_WHATSAPP_TO")
    if not all([sid, tok, frm, to]):
        raise RuntimeError("Set TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_WHATSAPP_FROM, TWILIO_WHATSAPP_TO")
    for chunk in _chunks(text, 1500):
        r = requests.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
                          data={"From": frm, "To": to, "Body": chunk}, auth=(sid, tok), timeout=30)
        if r.status_code >= 400:
            raise RuntimeError(f"Twilio error {r.status_code}: {r.text[:200]}")
