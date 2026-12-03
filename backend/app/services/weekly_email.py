from datetime import date
from html import escape

from app.schemas.metrics import MetricDelta
from app.schemas.report import ReportDetail
from app.services.email_sender import Email


MAX_EMAIL_FINDINGS = 5

# metric -> (label, format, higher is better)
HEADLINE_METRICS: dict[str, tuple[str, str, bool]] = {
    "clicks": ("Search clicks", "count", True),
    "impressions": ("Search impressions", "count", True),
    "ctr": ("Search CTR", "percent", True),
    "average_position": ("Average position (lower is better)", "position", False),
    "sessions": ("Sessions", "count", True),
    "engagement_rate": ("Engagement rate", "percent", True),
    "cta_clicks": ("CTA clicks", "count", True),
    "invite_submissions": ("Invitation submissions", "count", True),
}


def weekly_summary_email(report: ReportDetail, app_name: str, public_base_url: str) -> Email:
    rows = _headline_rows(report.comparison)
    top = report.findings[:MAX_EMAIL_FINDINGS]
    recommendation_for = {index: next((rec for rec in report.recommendations if rec.finding == finding), None) for index, finding in enumerate(top)}
    link = f"{public_base_url}/" if public_base_url else ""
    count = report.finding_count
    subject = f"{app_name}: weekly report for {report.date_range} ({count} finding{'s' if count != 1 else ''})"
    note = _status_note(report)

    text = [f"Weekly report for {report.date_range}", ""]
    if note:
        text += [note, ""]
    if rows:
        text.append("Compared with the previous week:")
        text += [f"- {label}: {value} ({change})" for label, value, change, _ in rows]
    else:
        text.append("No week-on-week comparison is available for this report.")
    text.append("")
    if top:
        text.append(f"Top findings ({len(top)} of {count}):")
        for index, finding in enumerate(top):
            text.append(f"{index + 1}. {finding.title}")
            text.append(f"   {finding.summary}")
            rec = recommendation_for[index]
            if rec:
                text.append(f"   Suggested action: {rec.suggested_action}")
    else:
        text.append("No high-confidence issues were found this week.")
    if link:
        text += ["", f"Open the full report with its evidence: {link}"]

    metric_rows = "".join(
        f'<tr><td style="padding:6px 12px 6px 0">{escape(label)}</td><td style="padding:6px 12px 6px 0;font-weight:600">{escape(value)}</td>'
        f'<td style="padding:6px 0;color:{color}">{escape(change)}</td></tr>'
        for label, value, change, color in rows
    )
    finding_items = ""
    for index, finding in enumerate(top):
        rec = recommendation_for[index]
        action = f'<p style="margin:6px 0 0;padding:8px 10px;background:#f4f7f1;border-left:2px solid #739477"><strong>Suggested action:</strong> {escape(rec.suggested_action)}</p>' if rec else ""
        finding_items += f'<li style="margin:0 0 14px"><strong>{escape(finding.title)}</strong><br><span style="color:#56635a">{escape(finding.summary)}</span>{action}</li>'
    html = (
        '<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.5;color:#20281f;max-width:640px">'
        f'<h1 style="font-size:20px;margin:0 0 4px">Weekly report</h1><p style="margin:0 0 16px;color:#5f6b62">{escape(report.date_range)}</p>'
        + (f'<p style="padding:10px 12px;background:#fff7e4;border:1px solid #efe1b4;color:#75612e">{escape(note)}</p>' if note else "")
        + ('<h2 style="font-size:16px;margin:18px 0 6px">Compared with the previous week</h2>'
           f'<table style="border-collapse:collapse">{metric_rows}</table>' if rows else '<p>No week-on-week comparison is available for this report.</p>')
        + (f'<h2 style="font-size:16px;margin:18px 0 6px">Top findings ({len(top)} of {count})</h2><ol style="padding-left:20px">{finding_items}</ol>'
           if top else '<p>No high-confidence issues were found this week.</p>')
        + (f'<p style="margin-top:20px"><a href="{escape(link, quote=True)}" style="color:#355b42;font-weight:600">Open the full report with its evidence</a></p>' if link else "")
        + "</div>"
    )
    return Email(subject=subject, text="\n".join(text), html=html)


def weekly_failure_email(start: date, end: date, reason: str, app_name: str, public_base_url: str) -> Email:
    week = f"{start.isoformat()} to {end.isoformat()}"
    hint = "Open the app and reconnect Google, then run the report again." if _is_authorization_problem(reason) else "Check the weekly report service's logs in Railway, then run the report again from the app."
    link = f"{public_base_url}/" if public_base_url else ""
    text = [f"The weekly report for {week} could not be produced.", "", f"Reason: {reason}", "", hint]
    if link:
        text += ["", link]
    html = (
        '<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.5;color:#20281f;max-width:640px">'
        f'<h1 style="font-size:20px;margin:0 0 12px">Weekly report failed</h1><p>The weekly report for {escape(week)} could not be produced.</p>'
        f'<p style="padding:10px 12px;background:#fff0ed;border:1px solid #f0d4cc;color:#8d4939">{escape(reason)}</p><p>{escape(hint)}</p>'
        + (f'<p><a href="{escape(link, quote=True)}" style="color:#355b42;font-weight:600">Open the app</a></p>' if link else "")
        + "</div>"
    )
    return Email(subject=f"{app_name}: weekly report failed for {week}", text="\n".join(text), html=html)


def test_email(app_name: str, public_base_url: str) -> Email:
    text = f"This is a test message from {app_name}. Weekly report summaries will arrive at this address."
    return Email(subject=f"{app_name}: test email", text=text + (f"\n\n{public_base_url}/" if public_base_url else ""),
                 html=f'<p style="font-family:Arial,Helvetica,sans-serif;font-size:14px">{escape(text)}</p>')


def _headline_rows(comparison: list[MetricDelta]) -> list[tuple[str, str, str, str]]:
    by_metric = {item.metric: item for item in comparison}
    rows = []
    for metric, (label, kind, higher_is_better) in HEADLINE_METRICS.items():
        item = by_metric.get(metric)
        if item is None:
            continue
        rows.append((label, _format(item.current_value, kind), *_change(item, kind, higher_is_better)))
    return rows


def _format(value: float, kind: str) -> str:
    if kind == "percent":
        return f"{value:.1%}"
    if kind == "position":
        return f"{value:.1f}"
    return f"{value:,.0f}"


def _change(item: MetricDelta, kind: str, higher_is_better: bool) -> tuple[str, str]:
    if item.status == "no_baseline":
        return "no previous data", "#7c877e"
    if kind == "percent":
        points = item.absolute_change * 100
        text = f"{points:+.1f} points"
    elif kind == "position":
        text = f"{item.absolute_change:+.1f}"
    else:
        text = f"{item.percent_change:+.0f}%" if item.percent_change is not None else f"{item.absolute_change:+,.0f}"
    if abs(item.absolute_change) < 1e-9:
        return "no change", "#7c877e"
    improved = (item.absolute_change > 0) == higher_is_better
    return text, "#43754b" if improved else "#9a5541"


def _status_note(report: ReportDetail) -> str | None:
    if report.status == "partial":
        return "Some source data was incomplete, so treat this report as partial." + (f" {report.warning}" if report.warning else "")
    return None


def _is_authorization_problem(reason: str) -> bool:
    text = reason.casefold()
    return any(word in text for word in ("reconnect", "authoriz", "connect the owner google"))
