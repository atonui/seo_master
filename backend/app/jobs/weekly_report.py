import logging
import sys
from collections.abc import Callable
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.db import SessionLocal
from app.core.config import Settings, get_settings
from app.core.deployment import validate_production_settings
from app.models.report import SavedReport
from app.services.email_sender import Email, EmailError, email_enabled, send_email
from app.services.report_runner import REPORT_DATA_LAG_DAYS, ReportRunError, run_report
from app.services.weekly_email import weekly_failure_email, weekly_summary_email


NAIROBI = ZoneInfo("Africa/Nairobi")
logger = logging.getLogger("app.jobs.weekly_report")


def completed_week(today: date | None = None) -> tuple[date, date]:
    """Return the latest Monday-to-Sunday week whose data Google has finished processing.

    Search Console and GA4 lag by a few days, so the week must end at least
    REPORT_DATA_LAG_DAYS before today. Run on Monday, this picks the week before last;
    run on Thursday or later, it picks the week that just ended.
    """
    local_today = today or datetime.now(NAIROBI).date()
    latest_complete_day = local_today - timedelta(days=REPORT_DATA_LAG_DAYS)
    end = latest_complete_day - timedelta(days=(latest_complete_day.weekday() + 1) % 7)
    start = end - timedelta(days=6)
    return start, end


def run_weekly_report() -> int:
    settings = get_settings()
    validate_production_settings(settings)
    db = SessionLocal()
    start, end = completed_week()
    try:
        existing = db.scalars(select(SavedReport).where(SavedReport.start_date == start, SavedReport.end_date == end)).all()
        if any(row.status == "ready" for row in existing):
            logger.info("Weekly report for %s to %s already exists; nothing to do", start, end)
            return 0
        logger.info("Running weekly report for %s to %s", start, end)
        report = run_report(db, start, end)
        # The new report supersedes earlier partial reports for the same week.
        for row in existing:
            db.delete(row)
        db.commit()
        if report.status == "ready":
            logger.info("Weekly report %s saved with %d findings", report.id, report.finding_count)
        else:
            logger.warning("Weekly report %s saved as %s: %s", report.id, report.status, report.warning)
        _log_findings(report)
    except (ReportRunError, ValueError) as exc:
        db.rollback()
        logger.error("Weekly report for %s to %s failed: %s", start, end, exc)
        _notify(settings, lambda: weekly_failure_email(start, end, str(exc), settings.app_name, settings.public_base_url))
        return 1
    except Exception as exc:
        db.rollback()
        logger.exception("Weekly report for %s to %s failed unexpectedly", start, end)
        reason = f"An unexpected error occurred ({type(exc).__name__}). The service logs have the details."
        _notify(settings, lambda: weekly_failure_email(start, end, reason, settings.app_name, settings.public_base_url))
        return 1
    finally:
        db.close()
    return 0 if _notify(settings, lambda: weekly_summary_email(report, settings.app_name, settings.public_base_url)) else 1


def _log_findings(report) -> None:
    findings = getattr(report, "findings", None) or []
    for index, finding in enumerate(findings, start=1):
        logger.info("Finding %d/%d [%s] %s: %s", index, len(findings), finding.code, finding.title, finding.summary)


def _notify(settings: Settings, build: Callable[[], Email]) -> bool:
    """Send an email if email is configured. Returns False only when sending was attempted and failed."""
    if not email_enabled(settings):
        logger.info("Email is not configured; no weekly email was sent")
        return True
    email = build()
    try:
        send_email(settings, email)
    except EmailError as exc:
        logger.error("Could not send \"%s\": %s", email.subject, exc)
        return False
    logger.info("Sent \"%s\"", email.subject)
    return True


def configure_logging() -> None:
    # Railway marks everything written to stderr as an error, so routine progress goes to stdout.
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(levelname)s %(name)s: %(message)s", force=True)


if __name__ == "__main__":
    configure_logging()
    raise SystemExit(run_weekly_report())
