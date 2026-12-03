import smtplib

import httpx
import pytest

from app.core.config import Settings
from app.services import email_sender
from app.services.email_sender import Email, EmailError, email_configuration_problems, send_email


MESSAGE = Email(subject="Weekly report", text="Plain body", html="<p>HTML body</p>")


def resend_settings(**updates):
    return Settings(**{"owner_email": "owner@example.com", "email_provider": "resend", "email_from": "Reports <reports@example.com>", "resend_api_key": "re_test", **updates})


def test_email_off_has_no_configuration_problems():
    assert email_configuration_problems(Settings()) == []


def test_missing_sender_and_key_are_reported():
    problems = email_configuration_problems(Settings(owner_email="owner@example.com", email_provider="resend"))
    assert any("EMAIL_FROM" in problem for problem in problems)
    assert any("RESEND_API_KEY" in problem for problem in problems)


def test_header_injection_in_sender_is_rejected():
    assert email_configuration_problems(resend_settings(email_from="reports@example.com\nBcc: someone@example.org"))


def test_recipient_defaults_to_owner_and_can_be_overridden():
    assert resend_settings().email_recipient == "owner@example.com"
    assert resend_settings(email_to="team@example.com").email_recipient == "team@example.com"


def test_sending_while_email_is_off_raises():
    with pytest.raises(EmailError, match="not configured"):
        send_email(Settings(), MESSAGE)


def test_resend_request_carries_both_bodies(monkeypatch):
    calls = []
    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return httpx.Response(200, json={"id": "email_1"})
    monkeypatch.setattr(email_sender.httpx, "post", fake_post)
    send_email(resend_settings(), MESSAGE)
    url, kwargs = calls[0]
    assert url == "https://api.resend.com/emails"
    assert kwargs["headers"]["Authorization"] == "Bearer re_test"
    assert kwargs["json"] == {"from": "Reports <reports@example.com>", "to": ["owner@example.com"], "subject": "Weekly report", "text": "Plain body", "html": "<p>HTML body</p>"}


def test_resend_rejection_becomes_email_error(monkeypatch):
    monkeypatch.setattr(email_sender.httpx, "post", lambda url, **kwargs: httpx.Response(403, json={"message": "Domain is not verified"}))
    with pytest.raises(EmailError, match="HTTP 403.*Domain is not verified"):
        send_email(resend_settings(), MESSAGE)


def test_resend_network_failure_becomes_email_error(monkeypatch):
    def fail(url, **kwargs):
        raise httpx.ConnectTimeout("timed out")
    monkeypatch.setattr(email_sender.httpx, "post", fail)
    with pytest.raises(EmailError, match="ConnectTimeout"):
        send_email(resend_settings(), MESSAGE)


class FakeSMTP:
    instances: list["FakeSMTP"] = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.calls = host, port, []
        FakeSMTP.instances.append(self)

    def __enter__(self): return self
    def __exit__(self, *args): return False
    def starttls(self, context=None): self.calls.append("starttls")
    def login(self, user, password): self.calls.append(("login", user))
    def send_message(self, message): self.calls.append(("send", message["To"], message["Subject"], message.is_multipart()))


def smtp_settings(**updates):
    return Settings(**{"owner_email": "owner@example.com", "email_provider": "smtp", "email_from": "reports@example.com", "smtp_host": "smtp.example.com", "smtp_username": "user", "smtp_password": "pw", **updates})


def test_smtp_uses_starttls_login_and_multipart_message(monkeypatch):
    FakeSMTP.instances = []
    monkeypatch.setattr(email_sender.smtplib, "SMTP", FakeSMTP)
    send_email(smtp_settings(), MESSAGE)
    assert FakeSMTP.instances[0].calls == ["starttls", ("login", "user"), ("send", "owner@example.com", "Weekly report", True)]


def test_smtp_port_465_uses_implicit_tls(monkeypatch):
    FakeSMTP.instances = []
    monkeypatch.setattr(email_sender.smtplib, "SMTP_SSL", FakeSMTP)
    send_email(smtp_settings(smtp_port=465), MESSAGE)
    assert "starttls" not in FakeSMTP.instances[0].calls


def test_smtp_failure_becomes_email_error(monkeypatch):
    def refuse(*args, **kwargs):
        raise ConnectionRefusedError()
    monkeypatch.setattr(email_sender.smtplib, "SMTP", refuse)
    with pytest.raises(EmailError, match="ConnectionRefusedError"):
        send_email(smtp_settings(), MESSAGE)
