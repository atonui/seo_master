from datetime import date, datetime, timezone

from app.schemas.audit import CrawlResult, PageAudit
from app.schemas.google import GA4Row, SearchRow
from app.schemas.metrics import ReportingSettings
from app.services.analysis import analyze_report


DAY = date(2026, 10, 1)


def crawl(*pages):
    return CrawlResult(pages=list(pages), complete=True, retrieved_at=datetime.now(timezone.utc))


def codes(pages):
    return [finding.code for finding in analyze_report([], [], crawl(*pages), ReportingSettings())]


def test_high_impressions_low_ctr_creates_click_opportunity():
    findings = analyze_report(
        [SearchRow(date=DAY, query="used tractor parts", clicks=8, impressions=1200, ctr=8 / 1200, position=4.0)],
        [], crawl(), ReportingSettings(),
    )
    assert len(findings) == 1
    assert findings[0].code == "search_low_ctr"
    assert findings[0].evidence[0].value == 1200


def test_low_search_sample_is_inconclusive():
    findings = analyze_report(
        [SearchRow(date=DAY, query="rare part", clicks=0, impressions=30, ctr=0.0, position=5.0)],
        [], crawl(), ReportingSettings(),
    )
    assert findings == []


def test_missing_invite_event_mapping_never_claims_zero_conversions():
    findings = analyze_report(
        [], [GA4Row(date=DAY, sessions=80)], crawl(), ReportingSettings(),
    )
    assert all("conversion" not in finding.summary.casefold() for finding in findings)


def test_aggregate_search_row_is_not_mistaken_for_a_query():
    row = SearchRow(date=DAY, clicks=0, impressions=300, ctr=0.0, position=2.0, is_aggregate=True)
    assert analyze_report([row], [], crawl(), ReportingSettings()) == []


def test_noindex_page_becomes_a_finding():
    page = PageAudit(url="https://example.com/parts", status_code=200, indexable=False, h1_count=1, issue_codes=["noindex"])
    assert codes([page]) == ["technical_not_indexable"]


def test_every_on_page_issue_the_crawler_reports_becomes_a_finding():
    issue_codes = ["redirected", "missing_title", "missing_description", "missing_canonical", "multiple_h1"]
    pages = [
        PageAudit(url="https://example.com/a", status_code=200, issue_codes=issue_codes),
        PageAudit(url="https://example.com/b", status_code=200, issue_codes=["missing_h1", "cross_host_canonical"]),
    ]
    assert sorted(codes(pages)) == sorted([
        "technical_redirected", "technical_missing_title", "technical_missing_description", "technical_missing_canonical", "technical_multiple_h1",
        "technical_missing_h1", "technical_cross_host_canonical",
    ])


def test_http_error_page_gets_one_finding_not_a_cascade_of_on_page_issues():
    # The crawler does not parse error pages, so it also marks them noindex and missing every tag.
    page = PageAudit(url="https://example.com/gone", status_code=404, indexable=False, issue_codes=[
        "http_error", "non_indexable_status", "noindex", "missing_title", "missing_description", "missing_canonical", "missing_h1",
    ])
    findings = analyze_report([], [], crawl(page), ReportingSettings())
    assert [finding.code for finding in findings] == ["technical_http_error"]
    assert findings[0].evidence[0].value == 404


def test_non_html_and_unreachable_pages_do_not_report_missing_tags():
    pages = [
        PageAudit(url="https://example.com/brochure.pdf", status_code=200, issue_codes=["non_html", "missing_title", "missing_description", "missing_canonical", "missing_h1"]),
        PageAudit(url="https://example.com/slow", status_code=None, indexable=False, issue_codes=["request_failed"]),
    ]
    assert codes(pages) == []


def test_crawler_issue_codes_used_by_analysis_exist_in_the_crawler():
    from pathlib import Path
    from app.services.analysis import ON_PAGE_CHECKS
    crawler_source = (Path(__file__).resolve().parents[2] / "app" / "connectors" / "site_crawler.py").read_text(encoding="utf-8")
    for issue_code, *_ in ON_PAGE_CHECKS:
        assert f'"{issue_code}"' in crawler_source, issue_code
