from datetime import date, timedelta
from types import SimpleNamespace

from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session

from app.db import Base
from app.models.report import SavedReport
from app.services import report_runner
from app.jobs import weekly_report


def test_weekly_job_on_thursday_reports_the_week_that_just_ended():
    assert weekly_report.completed_week(date(2026, 10, 22)) == (date(2026, 10, 12), date(2026, 10, 18))


def test_weekly_job_never_includes_days_inside_the_data_lag():
    # On Monday the week that just ended is still being processed by Google.
    assert weekly_report.completed_week(date(2026, 10, 19)) == (date(2026, 10, 5), date(2026, 10, 11))
    assert weekly_report.completed_week(date(2026, 10, 20)) == (date(2026, 10, 5), date(2026, 10, 11))
    assert weekly_report.completed_week(date(2026, 10, 21)) == (date(2026, 10, 12), date(2026, 10, 18))
    for offset in range(14):
        today = date(2026, 10, 19) + timedelta(days=offset)
        start, end = weekly_report.completed_week(today)
        assert start.weekday() == 0 and end.weekday() == 6
        assert (today - end).days >= report_runner.REPORT_DATA_LAG_DAYS
        assert (today - end).days < report_runner.REPORT_DATA_LAG_DAYS + 7


def test_duplicate_weekly_job_is_idempotent_and_closes_database(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = []
    closed = []
    def session_factory():
        session = Session(engine)
        sessions.append(session)
        original_close = session.close
        def close():
            closed.append(True)
            original_close()
        session.close = close
        return session
    monkeypatch.setattr(weekly_report, "SessionLocal", session_factory)
    monkeypatch.setattr(weekly_report, "completed_week", lambda: (date(2026, 10, 12), date(2026, 10, 18)))
    runs = []
    def fake_run(session, start, end):
        runs.append((start, end))
        row = SavedReport(start_date=start, end_date=end, status="ready", finding_count=0, source_timestamps={}, data={})
        session.add(row)
        session.commit()
        return SimpleNamespace(id=row.id, status=row.status, finding_count=0, warning=None)
    monkeypatch.setattr(weekly_report, "run_report", fake_run)
    assert weekly_report.run_weekly_report() == 0
    assert weekly_report.run_weekly_report() == 0
    assert len(runs) == 1
    assert len(closed) == 2
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(SavedReport)) == 1
    engine.dispose()


def test_job_returns_failure_and_closes_session(monkeypatch):
    class FakeSession:
        closed = False
        def scalars(self, query): return []
        def rollback(self): pass
        def close(self): self.closed = True
    session = FakeSession()
    monkeypatch.setattr(weekly_report, "SessionLocal", lambda: session)
    monkeypatch.setattr(weekly_report, "completed_week", lambda: (date(2026, 10, 12), date(2026, 10, 18)))
    monkeypatch.setattr(weekly_report, "run_report", lambda *args: (_ for _ in ()).throw(report_runner.ReportRunError("failure")))
    assert weekly_report.run_weekly_report() == 1
    assert session.closed


def test_new_run_replaces_partial_report_for_the_same_week(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    week = (date(2026, 10, 12), date(2026, 10, 18))
    with Session(engine) as session:
        session.add(SavedReport(start_date=week[0], end_date=week[1], status="partial", finding_count=0, source_timestamps={}, data={}, warning="GA4 data is incomplete."))
        session.commit()
    monkeypatch.setattr(weekly_report, "SessionLocal", lambda: Session(engine))
    monkeypatch.setattr(weekly_report, "completed_week", lambda: week)
    statuses = iter(["partial", "ready"])
    def fake_run(session, start, end):
        row = SavedReport(start_date=start, end_date=end, status=next(statuses), finding_count=0, source_timestamps={}, data={})
        session.add(row)
        session.commit()
        return SimpleNamespace(id=row.id, status=row.status, finding_count=0, warning=None)
    monkeypatch.setattr(weekly_report, "run_report", fake_run)
    for expected in ("partial", "ready"):
        assert weekly_report.run_weekly_report() == 0
        with Session(engine) as session:
            rows = session.scalars(select(SavedReport)).all()
            assert [row.status for row in rows] == [expected]
    engine.dispose()


def test_failed_run_keeps_the_earlier_partial_report_and_logs(monkeypatch, caplog):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    week = (date(2026, 10, 12), date(2026, 10, 18))
    with Session(engine) as session:
        session.add(SavedReport(start_date=week[0], end_date=week[1], status="partial", finding_count=0, source_timestamps={}, data={}))
        session.commit()
    monkeypatch.setattr(weekly_report, "SessionLocal", lambda: Session(engine))
    monkeypatch.setattr(weekly_report, "completed_week", lambda: week)
    monkeypatch.setattr(weekly_report, "run_report", lambda *args: (_ for _ in ()).throw(report_runner.ReportRunError("Google authorization expired; reconnect the account")))
    with caplog.at_level("ERROR", logger="app.jobs.weekly_report"):
        assert weekly_report.run_weekly_report() == 1
    assert "Google authorization expired" in caplog.text
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(SavedReport)) == 1
    engine.dispose()


def test_unexpected_error_is_logged_and_returns_failure(monkeypatch, caplog):
    class FakeSession:
        closed = False
        def scalars(self, query): return []
        def rollback(self): pass
        def close(self): self.closed = True
    session = FakeSession()
    monkeypatch.setattr(weekly_report, "SessionLocal", lambda: session)
    monkeypatch.setattr(weekly_report, "completed_week", lambda: (date(2026, 10, 12), date(2026, 10, 18)))
    monkeypatch.setattr(weekly_report, "run_report", lambda *args: (_ for _ in ()).throw(KeyError("boom")))
    with caplog.at_level("ERROR", logger="app.jobs.weekly_report"):
        assert weekly_report.run_weekly_report() == 1
    assert "failed unexpectedly" in caplog.text
    assert session.closed


def _email_job(monkeypatch, run, send=None):
    from app.core.config import Settings
    sent = []
    monkeypatch.setattr(weekly_report, "get_settings", lambda: Settings(owner_email="owner@example.com", email_provider="resend", email_from="reports@example.com", resend_api_key="re_test", public_base_url="https://growth.example.com"))
    monkeypatch.setattr(weekly_report, "send_email", send or (lambda settings, email: sent.append(email)))
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    monkeypatch.setattr(weekly_report, "SessionLocal", lambda: Session(engine))
    monkeypatch.setattr(weekly_report, "completed_week", lambda: (date(2026, 10, 12), date(2026, 10, 18)))
    monkeypatch.setattr(weekly_report, "run_report", run)
    return sent


def _detail(session, start, end):
    from datetime import datetime, timezone
    from app.schemas.report import ReportDetail
    row = SavedReport(start_date=start, end_date=end, status="ready", finding_count=0, source_timestamps={}, data={})
    session.add(row)
    session.commit()
    return ReportDetail(id=row.id, created_at=datetime.now(timezone.utc), date_range=f"{start} to {end}", status="ready", finding_count=0, source_timestamps={})


def test_successful_run_emails_the_summary(monkeypatch):
    sent = _email_job(monkeypatch, _detail)
    assert weekly_report.run_weekly_report() == 0
    assert [email.subject for email in sent] == ["Sparestracker Marketing Agent: weekly report for 2026-10-12 to 2026-10-18 (0 findings)"]


def test_failed_run_emails_an_alert(monkeypatch):
    sent = _email_job(monkeypatch, lambda *args: (_ for _ in ()).throw(report_runner.ReportRunError("Google authorization expired; reconnect the account")))
    assert weekly_report.run_weekly_report() == 1
    assert "failed" in sent[0].subject and "reconnect Google" in sent[0].text


def test_existing_ready_report_sends_nothing(monkeypatch):
    sent = _email_job(monkeypatch, _detail)
    assert weekly_report.run_weekly_report() == 0
    assert weekly_report.run_weekly_report() == 0
    assert len(sent) == 1


def test_email_failure_keeps_the_report_and_fails_the_job(monkeypatch, caplog):
    from app.services.email_sender import EmailError
    def refuse(settings, email):
        raise EmailError("The email service rejected the message (HTTP 403)")
    _email_job(monkeypatch, _detail, send=refuse)
    with caplog.at_level("ERROR", logger="app.jobs.weekly_report"):
        assert weekly_report.run_weekly_report() == 1
    assert "HTTP 403" in caplog.text


def test_job_logs_every_finding(monkeypatch, caplog):
    from datetime import datetime, timezone
    from app.schemas.recommendation import Evidence, Finding
    from app.schemas.report import ReportDetail
    finding = Finding(code="technical_not_indexable", title="2 pages marked non-indexable", summary="2 crawled pages are marked non-indexable.", source="crawl",
                      evidence=[Evidence(id="crawl:technical_not_indexable:count", metric="affected pages", value=2, period="crawl time", source="crawl")])
    def run(session, start, end):
        row = SavedReport(start_date=start, end_date=end, status="ready", finding_count=1, source_timestamps={}, data={})
        session.add(row)
        session.commit()
        return ReportDetail(id=row.id, created_at=datetime.now(timezone.utc), date_range=f"{start} to {end}", status="ready", finding_count=1, source_timestamps={}, findings=[finding])
    _email_job(monkeypatch, run)
    with caplog.at_level("INFO", logger="app.jobs.weekly_report"):
        assert weekly_report.run_weekly_report() == 0
    assert "Finding 1/1 [technical_not_indexable] 2 pages marked non-indexable: 2 crawled pages are marked non-indexable." in caplog.text


def test_job_logging_goes_to_stdout():
    import logging, sys
    root = logging.getLogger()
    saved = (root.handlers[:], root.level)
    try:
        weekly_report.configure_logging()
        streams = [getattr(handler, "stream", None) for handler in root.handlers]
        assert sys.stdout in streams and sys.stderr not in streams
    finally:
        root.handlers[:], _ = saved[0], root.setLevel(saved[1])
