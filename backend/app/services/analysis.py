from collections import defaultdict
import hashlib

from app.schemas.audit import CrawlResult, PageAudit
from app.schemas.google import GA4Row, SearchRow
from app.schemas.metrics import ReportingSettings
from app.schemas.recommendation import Evidence, Finding


MIN_QUERY_IMPRESSIONS = 100
LOW_CTR = 0.02


def analyze_report(search_rows: list[SearchRow], ga_rows: list[GA4Row], crawl: CrawlResult, settings: ReportingSettings) -> list[Finding]:
    """Produce conservative, source-linked candidate findings from supplied report data."""
    del ga_rows, settings  # No conversion finding is emitted until its event is mapped.
    findings: list[Finding] = []
    query_rows: dict[str, list[SearchRow]] = defaultdict(list)
    for row in search_rows:
        if not row.is_aggregate and row.query:
            query_rows[row.query].append(row)
    for query, rows in sorted(query_rows.items()):
        impressions = sum(row.impressions for row in rows)
        clicks = sum(row.clicks for row in rows)
        if impressions < MIN_QUERY_IMPRESSIONS:
            continue
        ctr = clicks / impressions if impressions else 0.0
        avg_position = sum(row.position * row.impressions for row in rows) / impressions
        if ctr >= LOW_CTR or avg_position > 10:
            continue
        period = _period(row.date.isoformat() for row in rows)
        key = _safe_id(query)
        findings.append(Finding(
            code="search_low_ctr", title="Search result gets impressions but few clicks",
            summary=f'“{query}” received {impressions} impressions and {clicks} clicks ({ctr:.1%} CTR), at average position {avg_position:.1f}.',
            source="Google Search Console",
            evidence=[
                Evidence(id=f"gsc:{key}:impressions", metric="impressions", value=impressions, period=period, source="Google Search Console", label=query),
                Evidence(id=f"gsc:{key}:clicks", metric="clicks", value=clicks, period=period, source="Google Search Console", label=query),
                Evidence(id=f"gsc:{key}:ctr", metric="click-through rate", value=round(ctr, 6), period=period, source="Google Search Console", label=query),
                Evidence(id=f"gsc:{key}:position", metric="average position", value=round(avg_position, 2), period=period, source="Google Search Console", label=query),
            ], limitations=["CTR varies by query intent and search result features; this finding does not establish a cause."],
        ))

    for page in crawl.pages:
        findings.extend(_page_findings(page))
    return findings


CRAWL_SOURCE = "Sparestracker website crawl"
JS_LIMITATION = "A crawler can miss content rendered only by client-side JavaScript."

# Crawler issue code -> (finding code, title, limitation). Order sets the finding order per page.
ON_PAGE_CHECKS: tuple[tuple[str, str, str, str], ...] = (
    ("noindex", "technical_not_indexable", "Page is marked non-indexable", "Check whether this page is meant to be excluded from search before changing it."),
    ("missing_title", "technical_missing_title", "Page is missing a title", JS_LIMITATION),
    ("missing_description", "technical_missing_description", "Page is missing a meta description", JS_LIMITATION),
    ("missing_h1", "technical_missing_h1", "Page is missing an H1 heading", JS_LIMITATION),
    ("multiple_h1", "technical_multiple_h1", "Page has more than one H1 heading", JS_LIMITATION),
    ("missing_canonical", "technical_missing_canonical", "Page has no canonical URL", JS_LIMITATION),
    ("cross_host_canonical", "technical_cross_host_canonical", "Page's canonical URL points to another site", "The canonical may be intentional, for example on syndicated content."),
    ("redirected", "technical_redirected", "Crawled URL redirects to another URL", "A redirect is not an error; it matters when internal links or the sitemap point at the redirecting URL."),
)


def _page_findings(page: PageAudit) -> list[Finding]:
    issues = set(page.issue_codes)
    key = _safe_id(page.url)
    findings: list[Finding] = []
    if page.status_code is not None and page.status_code >= 400:
        # The page body was not audited, so its on-page issue codes are not meaningful.
        findings.append(Finding(
            code="technical_http_error", title="Page returns an HTTP error",
            summary=f"{page.url} returned HTTP {page.status_code} during the crawl, so search engines cannot index it.",
            source=CRAWL_SOURCE,
            evidence=[Evidence(id=f"crawl:{key}:http_status", metric="HTTP status", value=page.status_code, period="crawl time", source=CRAWL_SOURCE, label=page.url)],
            limitations=["The page may have been temporarily unavailable during the crawl."],
        ))
        return findings
    audited = page.status_code is not None and "non_html" not in issues
    for issue_code, code, title, limitation in ON_PAGE_CHECKS:
        if issue_code not in issues or (not audited and issue_code != "redirected"):
            continue
        findings.append(Finding(
            code=code, title=title, summary=f"{page.url} has a crawler-detected {title.casefold()} issue.",
            source=CRAWL_SOURCE,
            evidence=[Evidence(id=f"crawl:{key}:{issue_code}", metric=issue_code, value=True, period="crawl time", source=CRAWL_SOURCE, label=page.url)],
            limitations=[limitation],
        ))
    if page.broken_links:
        findings.append(Finding(
            code="technical_broken_links", title="Page links to URLs that returned errors",
            summary=f"{page.url} contains {len(page.broken_links)} link(s) that returned an error during the crawl.",
            source=CRAWL_SOURCE,
            evidence=[Evidence(id=f"crawl:{key}:broken_links", metric="broken link count", value=len(page.broken_links), period="crawl time", source=CRAWL_SOURCE, label=page.url)],
            limitations=["The linked URL may have been temporarily unavailable during the crawl."],
        ))
    return findings


def _period(days) -> str:
    values = sorted(days)
    return values[0] if len(values) == 1 else f"{values[0]} to {values[-1]}"


def _safe_id(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]
