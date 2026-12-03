from fastapi.testclient import TestClient

from app.api import settings as settings_api
from app.core.auth import SESSION_COOKIE, make_session
from app.main import app


def client(monkeypatch, **env):
    monkeypatch.setenv("OWNER_EMAIL", "owner@example.com")
    monkeypatch.setenv("SESSION_SIGNING_KEY", "test-only-session-signing-key")
    for key in ("EMAIL_PROVIDER", "EMAIL_FROM", "RESEND_API_KEY", "EMAIL_TO"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    test_client = TestClient(app)
    test_client.cookies.set(SESSION_COOKIE, make_session("owner@example.com", "test-only-session-signing-key"))
    return test_client


def test_email_status_and_test_send_when_off(monkeypatch):
    c = client(monkeypatch)
    assert c.get("/api/settings/email").json() == {"enabled": False, "provider": None, "recipient": None}
    assert c.post("/api/settings/email/test").status_code == 409


def test_test_send_uses_configured_provider(monkeypatch):
    sent = []
    monkeypatch.setattr(settings_api, "send_email", lambda settings, email: sent.append((settings.email_recipient, email.subject)))
    c = client(monkeypatch, EMAIL_PROVIDER="resend", EMAIL_FROM="reports@example.com", RESEND_API_KEY="re_test")
    assert c.get("/api/settings/email").json() == {"enabled": True, "provider": "resend", "recipient": "owner@example.com"}
    assert c.post("/api/settings/email/test").status_code == 204
    assert sent == [("owner@example.com", "Sparestracker Marketing Agent: test email")]


def test_test_send_reports_provider_errors(monkeypatch):
    from app.services.email_sender import EmailError
    def refuse(settings, email):
        raise EmailError("The email service rejected the message (HTTP 403): Domain is not verified")
    monkeypatch.setattr(settings_api, "send_email", refuse)
    c = client(monkeypatch, EMAIL_PROVIDER="resend", EMAIL_FROM="reports@example.com", RESEND_API_KEY="re_test")
    response = c.post("/api/settings/email/test")
    assert response.status_code == 502 and "Domain is not verified" in response.json()["detail"]


def test_email_endpoints_require_owner(monkeypatch):
    c = client(monkeypatch)
    c.cookies.clear()
    assert c.get("/api/settings/email").status_code == 401
    assert c.post("/api/settings/email/test").status_code == 401
