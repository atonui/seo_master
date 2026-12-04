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


def page(path, status=200, issues=(), **fields):
    return PageAudit(url=f"https://example.com{path}", status_code=status, issue_codes=list(issues), **fields)


def run(search=(), ga=(), pages=(), previous=None):
    return analyze_report(list(search), list(ga), crawl(*pages), ReportingSettings(), previous_search_rows=previous)


def by_code(findings):
    return {finding.code: finding for finding in findings}


# Website crawl

def test_noindex_page_becomes_a_finding():
    assert codes([page("/parts", issues=["noindex"], indexable=False)]) == ["technical_not_indexable"]


def test_crawl_issues_are_grouped_into_one_finding_per_issue_type():
    pages = [page(f"/p{i}", issues=["missing_description"]) for i in range(40)]
    findings = run(pages=pages)
    assert [finding.code for finding in findings] == ["technical_missing_description"]
    finding = findings[0]
    assert finding.title == "40 pages missing a meta description"
    assert finding.evidence[0].metric == "affected pages" and finding.evidence[0].value == 40
    assert len(finding.evidence) == 1 + 25
    assert "first 25 are listed" in finding.summary
    assert len({item.id for item in finding.evidence}) == len(finding.evidence)


def test_every_on_page_issue_the_crawler_reports_becomes_a_finding():
    pages = [
        page("/a", issues=["redirected", "missing_title", "missing_description", "missing_canonical", "multiple_h1"]),
        page("/b", issues=["missing_h1", "cross_host_canonical"]),
    ]
    assert sorted(codes(pages)) == sorted([
        "technical_redirected", "technical_missing_title", "technical_missing_description", "technical_missing_canonical", "technical_multiple_h1",
        "technical_missing_h1", "technical_cross_host_canonical",
    ])


def test_http_error_pages_are_not_also_reported_for_missing_tags():
    # The crawler does not parse error pages, so it also marks them noindex and missing every tag.
    error_issues = ["http_error", "non_indexable_status", "noindex", "missing_title", "missing_description", "missing_canonical", "missing_h1"]
    findings = run(pages=[page("/gone", 404, error_issues, indexable=False), page("/down", 500, error_issues, indexable=False)])
    assert [finding.code for finding in findings] == ["technical_http_error"]
    assert [item.value for item in findings[0].evidence] == [2, 500, 404]


def test_non_html_and_unreachable_pages_do_not_report_missing_tags():
    pages = [
        page("/brochure.pdf", issues=["non_html", "missing_title", "missing_description", "missing_canonical", "missing_h1"]),
        page("/slow", None, ["request_failed"], indexable=False),
    ]
    assert codes(pages) == []


def test_crawler_issue_codes_used_by_analysis_exist_in_the_crawler():
    from pathlib import Path
    from app.services.analysis import CRAWL_CHECKS
    crawler_source = (Path(__file__).resolve().parents[2] / "app" / "connectors" / "site_crawler.py").read_text(encoding="utf-8")
    for issue_code, *_ in CRAWL_CHECKS:
        assert f'"{issue_code}"' in crawler_source, issue_code


def test_duplicate_titles_and_descriptions_are_grouped_by_shared_text():
    pages = [
        page("/a", title="Spare Parts | Sparestracker", description="Find parts."),
        page("/b", title="spare parts |  sparestracker", description="Find parts."),
        page("/c", title="Tractor Parts", description="Other text."),
        page("/hidden", title="Spare Parts | Sparestracker", indexable=False, issues=["noindex"]),
    ]
    found = by_code(run(pages=pages))
    assert found["technical_duplicate_title"].evidence[0].value == 2
    assert {item.label for item in found["technical_duplicate_title"].evidence[1:]} == {"https://example.com/a", "https://example.com/b"}
    assert found["technical_duplicate_description"].evidence[0].value == 2


def test_long_titles_and_descriptions_report_their_length():
    found = by_code(run(pages=[page("/a", title="x" * 70, description="y" * 200), page("/b", title="short", description="fine")]))
    assert [item.value for item in found["technical_title_too_long"].evidence] == [1, 70]
    assert [item.value for item in found["technical_description_too_long"].evidence] == [1, 200]


# Search Console

def row(query, page_path, impressions, clicks, position, day=DAY):
    return SearchRow(date=day, query=query, page=f"https://example.com{page_path}", clicks=clicks, impressions=impressions, ctr=clicks / impressions if impressions else 0, position=position)


def test_query_just_off_page_one_is_a_near_page_one_opportunity():
    findings = run(search=[row("brake pads", "/brakes", 400, 3, 13.0), row("brake pads", "/other", 50, 0, 18.0)])
    assert [finding.code for finding in findings] == ["search_striking_distance"]
    evidence = {item.metric: item for item in findings[0].evidence}
    assert evidence["impressions"].value == 450
    assert evidence["page with most impressions"].label == "https://example.com/brakes"


def test_page_one_and_deep_rankings_are_not_near_page_one():
    findings = run(search=[row("on page one", "/a", 500, 50, 4.0), row("too deep", "/b", 500, 0, 35.0)])
    assert "search_striking_distance" not in {finding.code for finding in findings}


def test_search_findings_are_capped_and_keep_the_largest_queries():
    rows = [row(f"query {i}", "/p", 100 + i, 0, 15.0) for i in range(20)]
    findings = run(search=rows)
    assert len(findings) == 8
    assert findings[0].evidence[0].value == 119


def test_two_pages_sharing_a_query_are_reported_as_competing():
    findings = run(search=[row("alternators", "/alternators", 300, 20, 5.0), row("alternators", "/blog/alternators", 200, 10, 7.0), row("alternators", "/tiny", 5, 0, 30.0)])
    found = by_code(findings)["search_competing_pages"]
    assert {item.label for item in found.evidence if item.metric == "page impressions for this query"} == {"https://example.com/alternators", "https://example.com/blog/alternators"}


def test_one_dominant_page_is_not_competing():
    findings = run(search=[row("alternators", "/alternators", 950, 80, 3.0), row("alternators", "/blog", 50, 0, 9.0)])
    assert "search_competing_pages" not in {finding.code for finding in findings}


def test_page_losing_clicks_against_the_previous_period_is_reported():
    previous = [row("parts", "/parts", 1000, 100, 3.0, date(2026, 9, 1)), row("other", "/steady", 500, 40, 4.0, date(2026, 9, 1))]
    current = [row("parts", "/parts", 900, 40, 6.0), row("other", "/steady", 500, 38, 4.0)]
    found = by_code(run(search=current, previous=previous))
    decline = found["search_declining_page"]
    assert "60% fewer" in decline.summary
    assert {item.metric: item.value for item in decline.evidence}["clicks in previous period"] == 100
    assert [finding.code for finding in run(search=current, previous=previous)].count("search_declining_page") == 1


def test_page_that_disappears_from_search_is_reported_as_declining():
    previous = [row("parts", "/retired", 400, 30, 5.0, date(2026, 9, 1))]
    decline = by_code(run(search=[], previous=previous))["search_declining_page"]
    assert {item.metric: item.value for item in decline.evidence}["clicks"] == 0


def test_no_declining_findings_without_previous_period():
    current = [row("parts", "/parts", 900, 0, 6.0)]
    assert "search_declining_page" not in {finding.code for finding in run(search=current)}


def test_small_click_drops_are_ignored():
    previous = [row("parts", "/parts", 300, 15, 3.0, date(2026, 9, 1))]
    current = [row("parts", "/parts", 300, 5, 3.0)]
    assert "search_declining_page" not in {finding.code for finding in run(search=current, previous=previous)}


# GA4

def ga(page_path, sessions, rate):
    return GA4Row(date=DAY, landing_page=page_path, session_source_medium="google / organic", sessions=sessions, engagement_rate=rate)


def test_landing_page_well_below_site_engagement_is_reported():
    rows = [ga("/", 400, 0.7), ga("/parts", 300, 0.65), ga("/pricing", 100, 0.3), ga("/tiny", 10, 0.0), ga("(not set)", 200, 0.0)]
    findings = [finding for finding in run(ga=rows) if finding.code == "ga4_low_engagement_landing"]
    assert [finding.evidence[0].label for finding in findings] == ["/pricing"]
    assert findings[0].evidence[1].value == 0.3


def test_event_rows_do_not_count_as_landing_sessions():
    rows = [ga("/", 400, 0.7), GA4Row(date=DAY, event_name="invite_submit", event_count=500)]
    assert run(ga=rows) == []


def test_findings_are_ordered_by_priority():
    findings = run(
        search=[row("brake pads", "/brakes", 400, 3, 13.0)],
        pages=[page("/a", issues=["missing_h1"]), page("/gone", 404, ["http_error"], indexable=False)],
    )
    assert [finding.code for finding in findings] == ["technical_http_error", "search_striking_distance", "technical_missing_h1"]


def test_evidence_ids_are_unique_across_a_full_report():
    previous = [row("parts", "/parts", 1000, 100, 3.0, date(2026, 9, 1))]
    findings = run(
        search=[row("parts", "/parts", 900, 2, 6.0), row("parts", "/parts-2", 300, 1, 8.0), row("brake pads", "/brakes", 400, 3, 13.0)],
        ga=[ga("/", 400, 0.7), ga("/pricing", 100, 0.2)],
        pages=[page("/a", issues=["missing_h1", "missing_description"], title="Same", description="Same"), page("/b", title="Same", description="Same")],
        previous=previous,
    )
    ids = [item.id for finding in findings for item in finding.evidence]
    assert len(ids) == len(set(ids))
    assert len({finding.code for finding in findings}) >= 8


def test_ignored_pages_are_left_out_of_every_crawl_check():
    pages = [
        page("/forgot-password", issues=["noindex", "missing_description"], indexable=False),
        page("/account/settings", issues=["missing_canonical"]),
        page("/pricing", issues=["missing_description"]),
    ]
    findings = analyze_report([], [], crawl(*pages), ReportingSettings(crawl_ignore_paths=["/forgot-password", "/account/*"]))
    assert [finding.code for finding in findings] == ["technical_missing_description"]
    assert findings[0].evidence[0].value == 1
    assert findings[0].evidence[1].label == "https://example.com/pricing"


def test_ignoring_pages_does_not_hide_search_findings():
    rows = [row("brake pads", "/forgot-password", 400, 3, 13.0)]
    findings = analyze_report(rows, [], crawl(), ReportingSettings(crawl_ignore_paths=["/forgot-password"]))
    assert [finding.code for finding in findings] == ["search_striking_distance"]
