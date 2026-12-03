from datetime import date, datetime, timezone

from app.schemas.metrics import MetricDelta
from app.schemas.recommendation import Evidence, Finding, Recommendation
from app.schemas.report import ReportDetail
from app.services.weekly_email import weekly_failure_email, weekly_summary_email


def finding(n, query="brake pads"):
    return Finding(code="search_low_ctr", title=f"Finding {n}", summary=f"“{query}” received {n} impressions.", source="Google Search Console",
                   evidence=[Evidence(id=f"gsc:{n}:impressions", metric="impressions", value=n, period="2026-10-12 to 2026-10-18", source="Google Search Console", label=query)])


def report(findings=(), recommendations=(), comparison=(), status="ready", warning=None):
    return ReportDetail(id="r1", created_at=datetime(2026, 10, 22, tzinfo=timezone.utc), date_range="2026-10-12 to 2026-10-18", status=status,
                        finding_count=len(findings), source_timestamps={}, warning=warning, findings=list(findings), recommendations=list(recommendations), comparison=list(comparison))


def delta(metric, current, previous):
    change = current - previous
    return MetricDelta(metric=metric, current_value=current, previous_value=previous, absolute_change=change, percent_change=change / previous * 100 if previous else None, status="comparable" if previous else "no_baseline")


def test_summary_lists_headline_metrics_with_direction():
    email = weekly_summary_email(report(comparison=[delta("clicks", 120, 100), delta("ctr", 0.03, 0.04), delta("average_position", 6.0, 8.0), delta("landing_sessions:/", 50, 40)]), "Agent", "https://growth.example.com")
    assert email.subject == "Agent: weekly report for 2026-10-12 to 2026-10-18 (0 findings)"
    assert "- Search clicks: 120 (+20%)" in email.text
    assert "- Search CTR: 3.0% (-1.0 points)" in email.text
    assert "- Average position (lower is better): 6.0 (-2.0)" in email.text
    assert "landing_sessions" not in email.text
    # Position going down is an improvement, CTR going down is not.
    assert email.html.count("#43754b") == 2 and email.html.count("#9a5541") == 1
    assert "https://growth.example.com/" in email.text and 'href="https://growth.example.com/"' in email.html


def test_summary_includes_top_five_findings_with_their_actions():
    findings = [finding(n) for n in range(7)]
    rec = Recommendation(finding=findings[1], evidence=findings[1].evidence, suggested_action="Rewrite the page title.", measurement="CTR", confidence="medium")
    email = weekly_summary_email(report(findings, [rec]), "Agent", "")
    assert "Top findings (5 of 7):" in email.text
    assert "Finding 4" in email.text and "Finding 5" not in email.text
    assert email.text.count("Suggested action:") == 1 and "Rewrite the page title." in email.text


def test_untrusted_report_text_is_escaped_in_html():
    email = weekly_summary_email(report([finding(1, query='<script>alert("x")</script>')]), "Agent", "")
    assert "<script>" not in email.html
    assert "&lt;script&gt;" in email.html


def test_partial_report_and_missing_comparison_are_explained():
    email = weekly_summary_email(report(status="partial", warning="GA4 data is incomplete."), "Agent", "")
    assert "treat this report as partial. GA4 data is incomplete." in email.text
    assert "No week-on-week comparison is available" in email.text
    assert "No high-confidence issues were found this week." in email.text


def test_failure_email_points_to_reconnect_for_authorization_errors():
    email = weekly_failure_email(date(2026, 10, 12), date(2026, 10, 18), "Google authorization expired; reconnect the account", "Agent", "https://growth.example.com")
    assert email.subject == "Agent: weekly report failed for 2026-10-12 to 2026-10-18"
    assert "reconnect Google" in email.text
    other = weekly_failure_email(date(2026, 10, 12), date(2026, 10, 18), "Search Console timed out", "Agent", "")
    assert "logs in Railway" in other.text
