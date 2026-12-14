"""Sends alerts and briefs to the desk's chat channels."""
from __future__ import annotations

import json
import os
import smtplib
from email.mime.text import MIMEText

import requests

DOT = {"high": "🔴", "medium": "🟠", "low": "⚪"}


def fmt_item(row, positions: dict) -> str:
    syms = json.loads(row["symbols"])
    tag = " · ".join(f"{s} ({positions[s].label})" for s in syms if s in positions) or ", ".join(syms)
    lines = [f"{DOT.get(row['level'], '•')} {tag} · {row['label']}", row["subject"]]
    if row["summary"]:
        lines.append(f"↳ {row['summary']}")
    if row["url"]:
        lines.append(row["url"])
    return "\n".join(lines)


def _chunks(text: str, limit: int) -> list[str]:
    out, cur = [], ""
    for block in text.split("\n\n"):
        if len(cur) + len(block) + 2 > limit and cur:
            out.append(cur.strip())
            cur = ""
        cur += block + "\n\n"
    if cur.strip():
        out.append(cur.strip())
    return out


def _secret(v: str) -> str:
    """Values written as env:NAME are read from the environment."""
    v = str(v or "")
    return os.environ.get(v[4:], "") if v.startswith("env:") else v


def desk_channels(cfg: dict) -> dict:
    """The desk's own channels, from config.yaml 'alerts' + environment variables."""
    a = cfg.get("alerts", {}) or {}
    return {"telegram_chat_id": "env:TELEGRAM_CHAT_ID" if a.get("telegram") else "",
            "slack_webhook": "env:SLACK_WEBHOOK_URL" if a.get("slack") else "",
            "teams_webhook": "env:TEAMS_WEBHOOK_URL" if a.get("teams") else "",
            "email": "env:ALERT_EMAIL_TO" if a.get("email") else ""}


def send(text: str, channels: dict, subject: str = "Finingale desk alert") -> list[str]:
    """Sends to every channel set in `channels`. Returns channel errors."""
    errors = []
    chat = _secret(channels.get("telegram_chat_id"))
    if chat:
        try:
            tok = os.environ["TELEGRAM_BOT_TOKEN"]
            for part in _chunks(text, 3800):
                requests.post(f"https://api.telegram.org/bot{tok}/sendMessage", timeout=20,
                              json={"chat_id": chat, "text": part,
                                    "disable_web_page_preview": True}).raise_for_status()
        except Exception as e:
            errors.append(f"telegram: {e}")
    hook = _secret(channels.get("slack_webhook"))
    if hook:
        try:
            for part in _chunks(text, 3500):
                requests.post(hook, json={"text": part}, timeout=20).raise_for_status()
        except Exception as e:
            errors.append(f"slack: {e}")
    hook = _secret(channels.get("teams_webhook"))
    if hook:
        try:
            # Teams "Workflows" webhook: post an Adaptive Card with the text.
            for part in _chunks(text, 3500):
                card = {"type": "message", "attachments": [{
                    "contentType": "application/vnd.microsoft.card.adaptive",
                    "content": {"type": "AdaptiveCard", "version": "1.4",
                                "body": [{"type": "TextBlock", "text": part, "wrap": True}]}}]}
                requests.post(hook, json=card, timeout=20).raise_for_status()
        except Exception as e:
            errors.append(f"teams: {e}")
    to = channels.get("email")
    to = [_secret(x) for x in (to if isinstance(to, list) else [to])]
    to = [x for x in to if x]
    if to:
        try:
            msg = MIMEText(text, "plain", "utf-8")
            msg["Subject"], msg["From"], msg["To"] = subject, os.environ.get("SMTP_USER", ""), ", ".join(to)
            with smtplib.SMTP(os.environ.get("SMTP_HOST", "smtp.office365.com"),
                              int(os.environ.get("SMTP_PORT", 587)), timeout=30) as s:
                s.starttls()
                s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASS"])
                s.send_message(msg)
        except Exception as e:
            errors.append(f"email: {e}")
    return errors


def send_html_email(to: list[str], subject: str, html_body: str, text_body: str) -> None:
    """One report as an email, ready to forward. Uses the SMTP_* settings."""
    from email.mime.multipart import MIMEMultipart
    msg = MIMEMultipart("alternative")
    msg["Subject"], msg["From"], msg["To"] = subject, os.environ.get("SMTP_FROM", os.environ["SMTP_USER"]), ", ".join(to)
    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    with smtplib.SMTP(os.environ.get("SMTP_HOST", "smtp.gmail.com"), int(os.environ.get("SMTP_PORT", 587)), timeout=30) as s:
        s.starttls()
        s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASS"])
        s.send_message(msg)
