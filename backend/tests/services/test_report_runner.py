from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session

from app.connectors import google_auth
from app.db import Base
from app.models.connection import GoogleConnection
from app.models.report import SavedReport
from app.schemas.google import ConnectorResult
from app.services import report_runner


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def test_equal_date_windows_and_report_persistence(db, monkeypatch):
    stamp = datetime.now(timezone.utc)
    db.add(GoogleConnection(id=1, owner_email="owner@example.com", encrypted_credentials="x", search_console_site="sc-domain:sparestracker.com"))
    db.commit()
    monkeypatch.setattr(report_runner, "GoogleApiClient", lambda db: object())
    calls = []
    def fake_query(api, site, start, end):
        calls.append((start, end))
        return ConnectorResult(data=[], retrieved_at=stamp, complete=True)
    monkeypatch.setattr(report_runner, "query_search_performance", fake_query)
    detail = report_runner.run_report(db, date(2026, 9, 1), date(2026, 9, 28))
    assert detail.date_range == "2026-09-01 to 2026-09-28"
    assert db.scalar(select(func.count()).select_from(SavedReport)) == 1
    row = db.get(SavedReport, detail.id)
    assert row.start_date == date(2026, 9, 1)
    assert row.end_date == date(2026, 9, 28)
    assert calls == [(date(2026, 9, 1), date(2026, 9, 28)), (date(2026, 8, 4), date(2026, 8, 31))]
    assert detail.funnel.status == "setup_needed"


def test_failed_sync_preserves_last_good_report(db, monkeypatch):
    db.add(GoogleConnection(id=1, owner_email="owner@example.com", encrypted_credentials="x", search_console_site="sc-domain:sparestracker.com"))
    db.add(SavedReport(start_date=date(2026, 8, 1), end_date=date(2026, 8, 28), status="ready", finding_count=0, source_timestamps={}, data={}))
    db.commit()
    monkeypatch.setattr(report_runner, "GoogleApiClient", lambda db: object())
    monkeypatch.setattr(report_runner, "query_search_performance", lambda *args: (_ for _ in ()).throw(google_auth.GoogleApiError("timeout", "Google timed out")))
    with pytest.raises(report_runner.ReportRunError):
        report_runner.run_report(db, date(2026, 9, 1), date(2026, 9, 28))
    assert db.scalar(select(func.count()).select_from(SavedReport)) == 1


def test_reconnect_required_stops_before_sync(db):
    db.add(GoogleConnection(id=1, owner_email="owner@example.com", encrypted_credentials="x", reconnect_required=True, search_console_site="sc-domain:sparestracker.com"))
    db.commit()
    with pytest.raises(report_runner.ReportRunError, match="reconnect"):
        report_runner.run_report(db, date(2026, 9, 1), date(2026, 9, 28))


def _search_report(db, monkeypatch, previous_complete=True, recommendations=lambda findings: [], suggested_actions=True):
    from app.core.config import Settings
    from app.schemas.google import SearchRow
    monkeypatch.setattr(report_runner, "get_settings", lambda: Settings(suggested_actions=suggested_actions))
    stamp = datetime.now(timezone.utc)
    db.add(GoogleConnection(id=1, owner_email="owner@example.com", encrypted_credentials="x", search_console_site="sc-domain:sparestracker.com"))
    db.commit()
    monkeypatch.setattr(report_runner, "GoogleApiClient", lambda db: object())
    def fake_query(api, site, start, end):
        current = start == date(2026, 9, 1)
        clicks = 40 if current else 100
        rows = [SearchRow(date=start, query="parts", page="https://example.com/parts", clicks=clicks, impressions=1000, ctr=clicks / 1000, position=3.0)]
        return ConnectorResult(data=rows, retrieved_at=stamp, complete=current or previous_complete)
    monkeypatch.setattr(report_runner, "query_search_performance", fake_query)
    monkeypatch.setattr(report_runner, "generate_recommendations", recommendations)
    return report_runner.run_report(db, date(2026, 9, 1), date(2026, 9, 28))


def test_declining_pages_use_the_previous_period_when_both_are_complete(db, monkeypatch):
    detail = _search_report(db, monkeypatch)
    assert "search_declining_page" in {finding.code for finding in detail.findings}


def test_declining_pages_are_skipped_when_the_previous_period_is_incomplete(db, monkeypatch):
    detail = _search_report(db, monkeypatch, previous_complete=False)
    assert "search_declining_page" not in {finding.code for finding in detail.findings}
    assert detail.status == "partial"


def test_report_warns_when_some_findings_lack_suggested_actions(db, monkeypatch):
    detail = _search_report(db, monkeypatch)
    assert detail.finding_count >= 1
    assert detail.status == "partial"
    assert f"Suggested actions are missing for {detail.finding_count} of {detail.finding_count} findings." in detail.warning


def test_suggested_actions_are_off_by_default_and_never_call_the_model(db, monkeypatch):
    from app.core.config import Settings
    assert Settings().suggested_actions is False
    def must_not_run(findings):
        raise AssertionError("the model must not be called")
    detail = _search_report(db, monkeypatch, recommendations=must_not_run, suggested_actions=False)
    assert detail.finding_count >= 1
    assert detail.recommendations == []
    assert detail.status == "ready" and detail.warning is None


def test_failed_suggested_actions_mark_the_report_partial_when_turned_on(db, monkeypatch):
    def fail(findings):
        raise RuntimeError("expired key")
    detail = _search_report(db, monkeypatch, recommendations=fail)
    assert detail.status == "partial"
    assert "Suggested actions are unavailable (RuntimeError)." in detail.warning
