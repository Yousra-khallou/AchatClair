"""SMTP email helpers for test delivery and automatic control-alert notifications."""

from __future__ import annotations

import os
import smtplib
import ssl
import threading
import time
from contextlib import contextmanager
from email.message import EmailMessage
from html import escape


_worker_lock = threading.Lock()
_worker_started = False


@contextmanager
def _database_connection(database_url: str):
    """Close polling connections explicitly; psycopg2's connection context only commits or rolls back."""
    import psycopg2

    connection = psycopg2.connect(database_url, connect_timeout=5)
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def _send_message(message: EmailMessage) -> None:
    """Use the configured SMTP transport for both test and alert messages."""
    host = os.getenv("SMTP_HOST", "smtp.gmail.com")
    port = int(os.getenv("SMTP_PORT", "465"))
    username = os.getenv("SMTP_USERNAME", "").strip()
    password = os.getenv("SMTP_PASSWORD", "").strip()
    if not username or not password:
        raise RuntimeError("SMTP_USERNAME and SMTP_PASSWORD must be configured.")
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


def send_alert_email(alert: dict) -> None:
    """Send one persisted control alert with its rule, evidence, and recommended action."""
    username = os.getenv("SMTP_USERNAME", "").strip()
    recipients = [item.strip() for item in os.getenv("ALERT_EMAIL_RECIPIENTS", "").split(",") if item.strip()]
    if not recipients:
        raise RuntimeError("ALERT_EMAIL_RECIPIENTS is not configured.")

    case_name = str(alert.get("reference_dossier") or "Unknown case")
    rule = str(alert.get("code_regle") or "Control alert")
    severity = str(alert.get("severite") or "warning").upper()
    issue = str(alert.get("message_anomalie") or "A discrepancy requires review.")
    files = alert.get("documents") or []
    values = alert.get("valeurs_comparees") or {}
    action = str(alert.get("action_recommandee") or "Review the source documents.")
    delta = alert.get("ecart_valeur")
    unit = alert.get("unite_ecart") or ""
    evidence = ", ".join(f"{key}: {value}" for key, value in values.items()) if isinstance(values, dict) else str(values)

    message = EmailMessage()
    message["Subject"] = f"AchatClair · {severity} {rule} · {case_name}"
    message["From"] = username
    message["To"] = ", ".join(recipients)
    message.set_content(
        f"AchatClair detected a purchase-control alert.\n\nCase: {case_name}\nRule: {rule}\n"
        f"Severity: {severity}\nIssue: {issue}\nDocuments: {', '.join(files) or 'Not linked'}\n"
        f"Compared values: {evidence or 'Not recorded'}\nDifference: {delta if delta is not None else '—'} {unit}\n"
        f"Recommended action: {action}\n\nReview this alert in the AchatClair dashboard."
    )
    message.add_alternative(
        "<!doctype html><html><body style='margin:0;background:#f1f0e9;font-family:Arial,sans-serif;color:#18343a'>"
        "<div style='max-width:640px;margin:28px auto;background:#fffefa;border:1px solid #e3e9e3;border-radius:16px;overflow:hidden'>"
        "<div style='padding:20px 24px;background:#174b45;color:white;font-size:12px;letter-spacing:2px'>ACHATCLAIR · PURCHASE CONTROL</div>"
        "<div style='padding:24px'><div style='font-size:22px;font-weight:700'>Control alert detected</div>"
        f"<p><b>{escape(rule)}</b> · {escape(severity)}</p><p>{escape(issue)}</p>"
        f"<p><b>Case:</b> {escape(case_name)}<br><b>Documents:</b> {escape(', '.join(files) or 'Not linked')}</p>"
        f"<p><b>Compared values:</b> {escape(evidence or 'Not recorded')}<br>"
        f"<b>Difference:</b> {escape(str(delta) if delta is not None else '—')} {escape(str(unit))}</p>"
        f"<div style='padding:14px;background:#e7f2ed;border-radius:10px'><b>Recommended action:</b> {escape(action)}</div>"
        "<p style='color:#788883;font-size:12px'>Review the alert and source documents in the AchatClair dashboard.</p>"
        "</div></div></body></html>",
        subtype="html",
    )
    _send_message(message)


def _ensure_delivery_table(database_url: str) -> None:
    """Create a durable de-duplication ledger and baseline existing alerts once."""
    import psycopg2

    with _database_connection(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass('prod.alert_email_delivery')")
            is_new = cursor.fetchone()[0] is None
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS prod.alert_email_delivery (
                    alert_id UUID PRIMARY KEY REFERENCES prod.alerte_controle(id) ON DELETE CASCADE,
                    status VARCHAR(20) NOT NULL CHECK (status IN ('baseline','sending','sent','failed')),
                    attempts INT NOT NULL DEFAULT 0,
                    last_error TEXT,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    sent_at TIMESTAMPTZ
                )
            """)
            if is_new:
                # English: alerts that predate the notifier are not emailed as a surprise backlog.
                cursor.execute("""
                    INSERT INTO prod.alert_email_delivery(alert_id, status)
                    SELECT id, 'baseline' FROM prod.alerte_controle
                    ON CONFLICT (alert_id) DO NOTHING
                """)


def _claim_alert(database_url: str, alert_id: str) -> bool:
    """Atomically reserve a new alert so multiple Streamlit sessions cannot email it twice."""
    import psycopg2

    with _database_connection(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute("""
                INSERT INTO prod.alert_email_delivery(alert_id, status, attempts)
                VALUES (%s, 'sending', 1)
                ON CONFLICT (alert_id) DO UPDATE
                   SET status='sending', attempts=prod.alert_email_delivery.attempts + 1,
                       updated_at=CURRENT_TIMESTAMP, last_error=NULL
                 WHERE prod.alert_email_delivery.status='failed'
                   AND prod.alert_email_delivery.attempts < 5
                   AND prod.alert_email_delivery.updated_at < CURRENT_TIMESTAMP - INTERVAL '1 minute'
                RETURNING alert_id
            """, (alert_id,))
            return cursor.fetchone() is not None


def _poll_new_alerts(database_url: str) -> None:
    """Email newly stored critical/warning alerts and retain delivery state in PostgreSQL."""
    import psycopg2
    from psycopg2.extras import RealDictCursor

    _ensure_delivery_table(database_url)
    with _database_connection(database_url) as connection:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute("""
                SELECT a.id::text AS id, a.code_regle, a.severite, a.message_anomalie,
                       a.ecart_valeur, a.unite_ecart, a.valeurs_comparees, a.action_recommandee,
                       c.reference_dossier,
                       COALESCE(array_agg(DISTINCT d.fichier_nom) FILTER (WHERE d.fichier_nom IS NOT NULL), ARRAY[]::text[]) AS documents
                FROM prod.alerte_controle a
                JOIN prod.rapprochement_execution e ON e.id=a.execution_id
                JOIN prod.dossier_achat c ON c.id=e.dossier_id
                LEFT JOIN prod.alerte_ligne al ON al.alerte_id=a.id
                LEFT JOIN prod.document d ON d.id=al.document_id
                LEFT JOIN prod.alert_email_delivery sent ON sent.alert_id=a.id
                WHERE a.severite IN ('critical','warning') AND sent.alert_id IS NULL
                GROUP BY a.id, c.reference_dossier
                ORDER BY MIN(e.date_execution), a.id
            """)
            alerts = [dict(row) for row in cursor.fetchall()]

    for alert in alerts:
        alert_id = alert.pop("id")
        if not _claim_alert(database_url, alert_id):
            continue
        try:
            send_alert_email(alert)
        except Exception as exc:
            status, error = "failed", str(exc)[:2000]
            print(f"AchatClair email notification failed for {alert_id}: {error}")
        else:
            status, error = "sent", None
            print(f"AchatClair email notification sent for {alert_id}.")
        with _database_connection(database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute("""
                    UPDATE prod.alert_email_delivery SET status=%s, last_error=%s,
                           updated_at=CURRENT_TIMESTAMP,
                           sent_at=CASE WHEN %s='sent' THEN CURRENT_TIMESTAMP ELSE sent_at END
                    WHERE alert_id=%s
                """, (status, error, status, alert_id))


def start_alert_email_worker(database_url: str, interval_seconds: int = 20) -> None:
    """Legacy optional poller retained for reference; production dispatch happens after pipeline commits."""
    global _worker_started
    if not database_url:
        return
    with _worker_lock:
        if _worker_started:
            return
        _worker_started = True

    def run() -> None:
        while True:
            try:
                _poll_new_alerts(database_url)
            except Exception as exc:
                print(f"AchatClair alert-email worker is waiting for PostgreSQL/SMTP: {exc}")
            time.sleep(interval_seconds)

    threading.Thread(target=run, name="achatclair-alert-email", daemon=True).start()


def prepare_alert_notifications(database_url: str) -> None:
    """Baseline historical alerts before a new pipeline run creates notifications."""
    _ensure_delivery_table(database_url)


def send_pending_alert_notifications(database_url: str) -> None:
    """Send unsent critical/warning alerts after the pipeline has committed them."""
    _poll_new_alerts(database_url)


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
