from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import parseaddr
import smtplib
import ssl

import httpx

from app.core.config import Settings


RESEND_URL = "https://api.resend.com/emails"
PROVIDERS = {"resend", "smtp"}


class EmailError(RuntimeError):
    pass


@dataclass(frozen=True)
class Email:
    subject: str
    text: str
    html: str


def email_configuration_problems(settings: Settings) -> list[str]:
    """Return what is missing or wrong in the email settings; empty when email is off or ready."""
    provider = settings.email_provider
    if not provider:
        return []
    problems = []
    if provider not in PROVIDERS:
        return [f"EMAIL_PROVIDER must be one of: {', '.join(sorted(PROVIDERS))}"]
    if not _is_address(settings.email_from):
        problems.append("EMAIL_FROM must be an email address, optionally with a display name")
    if not _is_address(settings.email_recipient):
        problems.append("EMAIL_TO or OWNER_EMAIL must be an email address")
    if provider == "resend" and not settings.resend_api_key:
        problems.append("RESEND_API_KEY is required when EMAIL_PROVIDER is resend")
    if provider == "smtp" and not settings.smtp_host:
        problems.append("SMTP_HOST is required when EMAIL_PROVIDER is smtp")
    return problems


def email_enabled(settings: Settings) -> bool:
    return bool(settings.email_provider)


def send_email(settings: Settings, email: Email) -> None:
    problems = email_configuration_problems(settings)
    if not email_enabled(settings):
        raise EmailError("Email is not configured; set EMAIL_PROVIDER to turn it on")
    if problems:
        raise EmailError("; ".join(problems))
    if settings.email_provider == "resend":
        _send_resend(settings, email)
    else:
        _send_smtp(settings, email)


def _send_resend(settings: Settings, email: Email) -> None:
    try:
        response = httpx.post(
            RESEND_URL,
            headers={"Authorization": f"Bearer {settings.resend_api_key}"},
            json={"from": settings.email_from, "to": [settings.email_recipient], "subject": email.subject, "text": email.text, "html": email.html},
            timeout=15.0,
        )
    except httpx.HTTPError as exc:
        raise EmailError(f"Could not reach the email service ({type(exc).__name__})") from exc
    if response.status_code >= 400:
        try:
            detail = str(response.json().get("message", ""))[:200]
        except ValueError:
            detail = ""
        raise EmailError(f"The email service rejected the message (HTTP {response.status_code}){': ' + detail if detail else ''}")


def _send_smtp(settings: Settings, email: Email) -> None:
    message = EmailMessage()
    message["Subject"] = email.subject
    message["From"] = settings.email_from
    message["To"] = settings.email_recipient
    message.set_content(email.text)
    message.add_alternative(email.html, subtype="html")
    context = ssl.create_default_context()
    try:
        if settings.smtp_port == 465:
            client = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=15, context=context)
        else:
            client = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15)
        with client:
            if settings.smtp_port != 465 and settings.smtp_starttls:
                client.starttls(context=context)
            if settings.smtp_username:
                client.login(settings.smtp_username, settings.smtp_password)
            client.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        raise EmailError(f"Could not send email through SMTP ({type(exc).__name__})") from exc


def _is_address(value: str) -> bool:
    _, address = parseaddr(value)
    local, _, domain = address.partition("@")
    return bool(local and "." in domain and "\n" not in value and "\r" not in value)
