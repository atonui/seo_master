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
