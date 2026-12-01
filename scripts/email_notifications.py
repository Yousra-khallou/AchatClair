"""SMTP email helpers used by the Streamlit test-email action."""

from __future__ import annotations

import os
import smtplib
import ssl
from email.message import EmailMessage


def send_test_email() -> None:
    """Send a real test message; SMTP credentials are read only from environment variables."""
    host = os.getenv("SMTP_HOST", "smtp.gmail.com")
    port = int(os.getenv("SMTP_PORT", "465"))
    username = os.getenv("SMTP_USERNAME", "").strip()
    password = os.getenv("SMTP_PASSWORD", "").strip()
    recipients = [item.strip() for item in os.getenv("ALERT_EMAIL_RECIPIENTS", "").split(",") if item.strip()]

    missing = [label for label, value in (
        ("SMTP_USERNAME", username),
        ("SMTP_PASSWORD", password),
        ("ALERT_EMAIL_RECIPIENTS", recipients),
    ) if not value]
    if missing:
        raise RuntimeError("Set these variables in .env first: " + ", ".join(missing))

    message = EmailMessage()
    message["Subject"] = "AchatClair — Test alert email"
    message["From"] = username
    message["To"] = ", ".join(recipients)
    message.set_content(
        "This is a test email from AchatClair.\n\n"
        "It confirms that SMTP delivery is configured. No purchase alert was generated."
    )
    message.add_alternative(
        """<!doctype html><html><body style="margin:0;background:#f1f0e9;font-family:Arial,sans-serif;color:#18343a">
        <div style="max-width:620px;margin:32px auto;background:#fffefa;border:1px solid #e3e9e3;border-radius:16px;overflow:hidden">
          <div style="padding:22px 26px;background:#174b45;color:white;font-size:12px;letter-spacing:2px">ACHATCLAIR · PURCHASE CONTROL</div>
          <div style="padding:28px">
            <div style="font-size:22px;font-weight:700;margin-bottom:12px">Test email delivered</div>
            <p style="font-size:14px;line-height:1.65">This is a test message from AchatClair. It confirms that the email delivery settings are working.</p>
            <div style="margin-top:20px;padding:14px;background:#e7f2ed;border-radius:10px;color:#245a50;font-size:13px">No purchase alert was generated. This message was sent because you requested a test.</div>
          </div>
        </div></body></html>""",
        subtype="html",
    )

    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=20) as server:
            server.login(username, password)
            server.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=20) as server:
            server.ehlo()
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
            server.login(username, password)
            server.send_message(message)
