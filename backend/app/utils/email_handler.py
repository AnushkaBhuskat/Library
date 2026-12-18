import os
import ssl
import uuid
import logging
import smtplib
import threading
from pathlib import Path
from typing import Optional
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.utils import make_msgid, formatdate
from dotenv import load_dotenv

_ENV_PATH = Path(__file__).resolve().parent.parent.parent / ".env"
if _ENV_PATH.exists():
    load_dotenv(_ENV_PATH, override=False)

_PLACEHOLDER_VALUES = {"none", "null", "todo", "change_me", "", "your_email@gmail.com"}
_THREAD_STATE = threading.local()


def is_valid_config_val(val: str | None) -> bool:
    if not val:
        return False
    val_str = str(val).strip().lower()
    return val_str not in _PLACEHOLDER_VALUES


def _parse_bool_env(name: str) -> Optional[bool]:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return None
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _get_smtp_config() -> dict:
    """Read and normalize SMTP settings from environment variables."""
    host = (os.getenv("SMTP_HOST") or "smtp.gmail.com").strip()
    try:
        port = int((os.getenv("SMTP_PORT") or "587").strip())
    except ValueError:
        port = 587

    try:
        timeout = int((os.getenv("SMTP_TIMEOUT") or "15").strip())
    except ValueError:
        timeout = 15

    user = (os.getenv("SMTP_USER") or os.getenv("MAIL_FROM") or "").strip()
    password = (os.getenv("SMTP_PASSWORD") or os.getenv("MAIL_PASSWORD") or "").strip()
    # Google displays 16-char Gmail App Passwords in 4-char space-separated groups.
    if password and "gmail" in host.lower():
        password = password.replace(" ", "")

    mail_from = (os.getenv("MAIL_FROM") or user or "noreply@cetguru.com").strip()
    mail_from_name = (os.getenv("MAIL_FROM_NAME") or "Smart Library").strip()

    explicit_ssl = _parse_bool_env("SMTP_USE_SSL")
    use_ssl = explicit_ssl if explicit_ssl is not None else (port == 465)

    configured = is_valid_config_val(user) and is_valid_config_val(password)
    return {
        "host": host,
        "port": port,
        "timeout": timeout,
        "user": user,
        "password": password,
        "mail_from": mail_from,
        "mail_from_name": mail_from_name,
        "use_ssl": use_ssl,
        "explicit_ssl": explicit_ssl,
        "configured": configured,
    }


_INITIAL_CFG = _get_smtp_config()
SMTP_HOST = _INITIAL_CFG["host"]
SMTP_PORT = _INITIAL_CFG["port"]
SMTP_USER = _INITIAL_CFG["user"] or None
SMTP_PASSWORD = _INITIAL_CFG["password"] or None
MAIL_FROM = _INITIAL_CFG["mail_from"]
MAIL_FROM_NAME = _INITIAL_CFG["mail_from_name"]
EMAIL_CONFIGURED = _INITIAL_CFG["configured"]

if not EMAIL_CONFIGURED:
    logging.warning(
        "[email_handler] SMTP configuration missing or incomplete (SMTP_USER / SMTP_PASSWORD). "
        "Emails will not be delivered until configured."
    )


def get_last_email_error() -> Optional[str]:
    """Return the last email error recorded on the current thread, if any."""
    return getattr(_THREAD_STATE, "last_error", None)


def _set_last_email_error(err: Optional[str]) -> None:
    _THREAD_STATE.last_error = err


def _smtp_deliver(
    host: str,
    port: int,
    timeout: int,
    use_ssl: bool,
    user: str,
    password: str,
    mail_from: str,
    recipient_email: str,
    raw_message: str,
) -> None:
    tls_context = ssl.create_default_context()
    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=timeout, context=tls_context) as server:
            server.ehlo()
            server.login(user, password)
            server.sendmail(mail_from, [recipient_email], raw_message)
        return

    with smtplib.SMTP(host, port, timeout=timeout) as server:
        server.ehlo()
        if server.has_extn("starttls"):
            server.starttls(context=tls_context)
            server.ehlo()
        server.login(user, password)
        server.sendmail(mail_from, [recipient_email], raw_message)


def send_html_email(
    recipient_email: str,
    subject: str,
    html_content: str,
    plain_content: str = "",
    raise_on_error: bool = False,
) -> bool:
    """
    Send a multipart HTML email over configured SMTP (STARTTLS or SSL).
    Returns False (or raises RuntimeError when raise_on_error=True) if SMTP is
    unconfigured or delivery fails.
    """
    _set_last_email_error(None)

    if not recipient_email or not recipient_email.strip():
        err_msg = "No recipient email specified."
        _set_last_email_error(err_msg)
        logging.warning(f"[email_handler] {err_msg}")
        if raise_on_error:
            raise ValueError(err_msg)
        return False

    recipient_email = recipient_email.strip()
    cfg = _get_smtp_config()

    if not cfg["configured"]:
        err_msg = (
            "SMTP credentials are not configured on the server "
            "(missing SMTP_USER / SMTP_PASSWORD or MAIL_FROM / MAIL_PASSWORD)."
        )
        _set_last_email_error(err_msg)
        logging.error(f"[email_handler] {err_msg}")
        if raise_on_error:
            raise RuntimeError(err_msg)
        return False

    msg_domain = cfg["mail_from"].split("@")[-1] if "@" in cfg["mail_from"] else "smartlibrary.edu"
    msg = MIMEMultipart("alternative")
    msg["From"] = f"{cfg['mail_from_name']} <{cfg['mail_from']}>"
    msg["To"] = recipient_email
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=msg_domain)
    msg["X-Entity-Ref-ID"] = str(uuid.uuid4())

    if plain_content:
        msg.attach(MIMEText(plain_content, "plain", "utf-8"))
    msg.attach(MIMEText(html_content, "html", "utf-8"))
    raw_message = msg.as_string()

    try:
        try:
            _smtp_deliver(
                host=cfg["host"],
                port=cfg["port"],
                timeout=cfg["timeout"],
                use_ssl=cfg["use_ssl"],
                user=cfg["user"],
                password=cfg["password"],
                mail_from=cfg["mail_from"],
                recipient_email=recipient_email,
                raw_message=raw_message,
            )
        except (OSError, TimeoutError, smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected) as conn_err:
            # If Gmail STARTTLS on 587 is blocked or dropped, retry once over implicit SSL port 465.
            if cfg["host"].lower() == "smtp.gmail.com" and cfg["port"] == 587 and cfg["explicit_ssl"] is None:
                logging.warning(
                    f"[email_handler] SMTP {cfg['host']}:587 failed ({conn_err}); retrying SSL on port 465."
                )
                _smtp_deliver(
                    host=cfg["host"],
                    port=465,
                    timeout=cfg["timeout"],
                    use_ssl=True,
                    user=cfg["user"],
                    password=cfg["password"],
                    mail_from=cfg["mail_from"],
                    recipient_email=recipient_email,
                    raw_message=raw_message,
                )
            else:
                raise

        logging.info(f"[email_handler] Email successfully sent to {recipient_email}: {subject}")
        return True
    except smtplib.SMTPAuthenticationError as e:
        err_msg = (
            f"SMTP authentication failed for {cfg['user']} on {cfg['host']}:{cfg['port']} "
            f"(for Gmail, use a 16-character App Password): {e}"
        )
    except (OSError, TimeoutError, smtplib.SMTPConnectError) as e:
        err_msg = (
            f"Could not connect to SMTP server {cfg['host']}:{cfg['port']} ({e}). "
            f"Note: Render free web services block outbound ports 25, 465, and 587; "
            f"use port 2525 with an SMTP relay or a paid Render instance."
        )
    except Exception as e:
        err_msg = f"SMTP delivery failed via {cfg['host']}:{cfg['port']}: {e}"

    _set_last_email_error(err_msg)
    logging.error(f"[email_handler] Failed sending to {recipient_email}: {err_msg}")
    if raise_on_error:
        raise RuntimeError(err_msg)
    return False


def send_otp_email(recipient_email: str, otp_code: str, raise_on_error: bool = False) -> bool:
    cfg = _get_smtp_config()
    sender_name = cfg["mail_from_name"]
    subject = "Smart Library - Password Reset OTP Code"
    plain_text = f"""Hello,

Your Smart Library password reset verification code is: {otp_code}

This code is valid for 15 minutes. If you did not request a password reset, please ignore this email.

Regards,
{sender_name} Team
"""
    html_text = f"""
    <div style="font-family: Arial, sans-serif; max-width: 500px; margin: 0 auto; padding: 20px; border: 1px solid #E2E8F0; border-radius: 12px; background: #ffffff;">
        <h2 style="color: #1E3A8A; margin-bottom: 8px;">Smart Library System</h2>
        <p style="color: #475569; font-size: 14px;">Password Reset Verification Code</p>
        <div style="margin: 24px 0; padding: 16px; background: #EFF6FF; border-left: 4px solid #2563EB; border-radius: 8px; text-align: center;">
            <span style="font-size: 32px; font-weight: bold; letter-spacing: 6px; color: #1D4ED8;">{otp_code}</span>
        </div>
        <p style="color: #64748B; font-size: 13px;">This code is valid for 15 minutes. If you did not request this, please ignore this email.</p>
        <hr style="border: none; border-top: 1px solid #F1F5F9; margin: 20px 0;" />
        <p style="color: #94A3B8; font-size: 11px; text-align: center;">&copy; Smart Library Management System</p>
    </div>
    """
    return send_html_email(
        recipient_email,
        subject,
        html_text,
        plain_text,
        raise_on_error=raise_on_error,
    )
