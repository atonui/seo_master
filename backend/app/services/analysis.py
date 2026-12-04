from collections import defaultdict
from dataclasses import dataclass, field
import hashlib

from app.schemas.audit import CrawlResult, PageAudit
from app.schemas.google import GA4Row, SearchRow
from app.schemas.metrics import ReportingSettings
from app.schemas.recommendation import Evidence, Finding
from app.services.crawl_ignore import is_ignored


GSC = "Google Search Console"
GA4 = "Google Analytics 4"
CRAWL_SOURCE = "Sparestracker website crawl"

# Search thresholds. A query or page needs this many impressions before it is analysed at all.
MIN_QUERY_IMPRESSIONS = 100
LOW_CTR = 0.02
# "Near page one": ranking just off the first page of results.
STRIKING_DISTANCE = (10.0, 20.0)
# Declining pages: compared against the previous period of equal length.
MIN_PREVIOUS_PAGE_CLICKS = 20
MIN_CLICK_DROP_SHARE = 0.30
MIN_CLICK_DROP_ABSOLUTE = 10
# Competing pages: each page must hold this share of the query's impressions.
MIN_COMPETING_PAGE_SHARE = 0.20
MIN_COMPETING_PAGE_IMPRESSIONS = 20
# Landing page engagement, in GA4 sessions.
MIN_LANDING_SESSIONS = 50
ENGAGEMENT_GAP = 0.15
# On-page length guidance; search engines truncate by pixel width, so these are approximations.
MAX_TITLE_LENGTH = 65
MAX_DESCRIPTION_LENGTH = 160

# Bounds the report size and the recommendation request.
MAX_FINDINGS_PER_TYPE = 8
MAX_PAGES_PER_CRAWL_FINDING = 25

JS_LIMITATION = "A crawler can miss content rendered only by client-side JavaScript."
ANONYMIZED_QUERY_LIMITATION = "Search Console omits anonymized queries from query-level data, so page totals here can be lower than in the Search Console interface."

# Crawler issue code -> (finding code, title for N pages, limitation).
CRAWL_CHECKS: tuple[tuple[str, str, str, str], ...] = (
    ("noindex", "technical_not_indexable", "marked non-indexable", "Check whether these pages are meant to be excluded from search before changing them."),
    ("missing_title", "technical_missing_title", "missing a title", JS_LIMITATION),
    ("missing_description", "technical_missing_description", "missing a meta description", JS_LIMITATION),
    ("missing_h1", "technical_missing_h1", "missing an H1 heading", JS_LIMITATION),
    ("multiple_h1", "technical_multiple_h1", "using more than one H1 heading", JS_LIMITATION),
    ("missing_canonical", "technical_missing_canonical", "missing a canonical URL", JS_LIMITATION),
    ("cross_host_canonical", "technical_cross_host_canonical", "declaring a canonical URL on another site", "The canonical may be intentional, for example on syndicated content."),
    ("redirected", "technical_redirected", "redirecting to another URL", "A redirect is not an error; it matters when internal links or the sitemap point at the redirecting URL."),
)

# Lower sorts first: problems that block search traffic, then traffic changes and opportunities, then hygiene.
PRIORITY = {
    "technical_http_error": 0, "technical_not_indexable": 1, "search_declining_page": 2, "technical_cross_host_canonical": 3,
    "search_striking_distance": 4, "search_low_ctr": 5, "search_competing_pages": 6, "ga4_low_engagement_landing": 7,
    "technical_broken_links": 8, "technical_missing_title": 9, "technical_duplicate_title": 10, "technical_missing_description": 11,
    "technical_duplicate_description": 12, "technical_missing_h1": 13, "technical_title_too_long": 14, "technical_description_too_long": 15,
    "technical_missing_canonical": 16, "technical_multiple_h1": 17, "technical_redirected": 18,
}


def analyze_report(
    search_rows: list[SearchRow],
    ga_rows: list[GA4Row],
    crawl: CrawlResult,
    settings: ReportingSettings,
    *,
    previous_search_rows: list[SearchRow] | None = None,
) -> list[Finding]:
    """Produce conservative, source-linked candidate findings from supplied report data.

    previous_search_rows must only be supplied when both periods are complete, because
    declining-page findings compare them directly.
    """
    current = _search_stats(search_rows)
    findings: list[Finding] = []
    findings += _low_ctr(current)
    findings += _striking_distance(current)
    findings += _competing_pages(current)
    if previous_search_rows:
        findings += _declining_pages(current, _search_stats(previous_search_rows))
    findings += _low_engagement_landing_pages(ga_rows)
    findings += _crawl_findings([page for page in crawl.pages if not is_ignored(page.url, settings.crawl_ignore_paths)])
    return sorted(findings, key=lambda item: PRIORITY.get(item.code, len(PRIORITY)))


# Search Console ------------------------------------------------------------------------------

@dataclass
class _Stats:
    impressions: int = 0
    clicks: int = 0
    position_weight: float = 0.0
    dates: set[str] = field(default_factory=set)

    def add(self, row: SearchRow) -> None:
        self.impressions += row.impressions
        self.clicks += row.clicks
        self.position_weight += row.position * row.impressions
        self.dates.add(row.date.isoformat())

    @property
    def ctr(self) -> float:
        return self.clicks / self.impressions if self.impressions else 0.0

    @property
    def position(self) -> float:
        return self.position_weight / self.impressions if self.impressions else 0.0

    @property
    def period(self) -> str:
        return _period(self.dates)


@dataclass
class _SearchStats:
    queries: dict[str, _Stats]
    pages: dict[str, _Stats]
    query_pages: dict[str, dict[str, _Stats]]


def _search_stats(rows: list[SearchRow]) -> _SearchStats:
    queries: dict[str, _Stats] = defaultdict(_Stats)
    pages: dict[str, _Stats] = defaultdict(_Stats)
    query_pages: dict[str, dict[str, _Stats]] = defaultdict(lambda: defaultdict(_Stats))
    for row in rows:
        if row.is_aggregate:
            continue
        if row.query:
            queries[row.query].add(row)
        if row.page:
            pages[row.page].add(row)
        if row.query and row.page:
            query_pages[row.query][row.page].add(row)
    return _SearchStats(queries, pages, query_pages)


def _query_evidence(prefix: str, query: str, stats: _Stats) -> list[Evidence]:
    key = f"{prefix}:{_safe_id(query)}"
    return [
        Evidence(id=f"{key}:impressions", metric="impressions", value=stats.impressions, period=stats.period, source=GSC, label=query),
        Evidence(id=f"{key}:clicks", metric="clicks", value=stats.clicks, period=stats.period, source=GSC, label=query),
        Evidence(id=f"{key}:ctr", metric="click-through rate", value=round(stats.ctr, 6), period=stats.period, source=GSC, label=query),
        Evidence(id=f"{key}:position", metric="average position", value=round(stats.position, 2), period=stats.period, source=GSC, label=query),
    ]


def _top_page(search: _SearchStats, query: str) -> tuple[str, _Stats] | None:
    pages = search.query_pages.get(query)
    return max(pages.items(), key=lambda item: (item[1].impressions, item[0])) if pages else None


def _ranked_queries(search: _SearchStats, keep) -> list[tuple[str, _Stats]]:
    matches = [(query, stats) for query, stats in search.queries.items() if stats.impressions >= MIN_QUERY_IMPRESSIONS and keep(stats)]
    return sorted(matches, key=lambda item: (-item[1].impressions, item[0]))[:MAX_FINDINGS_PER_TYPE]


def _low_ctr(search: _SearchStats) -> list[Finding]:
    findings = []
    for query, stats in _ranked_queries(search, lambda s: s.ctr < LOW_CTR and s.position <= 10):
        findings.append(Finding(
            code="search_low_ctr", title="Search result gets impressions but few clicks",
            summary=f"“{query}” received {stats.impressions} impressions and {stats.clicks} clicks ({stats.ctr:.1%} CTR), at average position {stats.position:.1f}.",
            source=GSC, evidence=_query_evidence("gsc", query, stats),
            limitations=["CTR varies by query intent and search result features; this finding does not establish a cause."],
        ))
    return findings


def _striking_distance(search: _SearchStats) -> list[Finding]:
    low, high = STRIKING_DISTANCE
    findings = []
    for query, stats in _ranked_queries(search, lambda s: low < s.position <= high):
        evidence = _query_evidence("gsc-near", query, stats)
        top = _top_page(search, query)
        page_text = ""
        if top:
            page, page_stats = top
            evidence.append(Evidence(id=f"gsc-near:{_safe_id(query)}:top_page", metric="page with most impressions", value=page_stats.impressions, period=page_stats.period, source=GSC, label=page))
            page_text = f" The page shown most often is {page}."
        findings.append(Finding(
            code="search_striking_distance", title="Query ranks just off the first page",
            summary=f"“{query}” received {stats.impressions} impressions at average position {stats.position:.1f}, just below the first page of results.{page_text}",
            source=GSC, evidence=evidence,
            limitations=["Average position mixes every time the page was shown; individual rankings may vary widely.", ANONYMIZED_QUERY_LIMITATION],
        ))
    return findings


def _competing_pages(search: _SearchStats) -> list[Finding]:
    candidates = []
    for query, stats in search.queries.items():
        if stats.impressions < MIN_QUERY_IMPRESSIONS:
            continue
        pages = [
            (page, page_stats) for page, page_stats in search.query_pages.get(query, {}).items()
            if page_stats.impressions >= MIN_COMPETING_PAGE_IMPRESSIONS and page_stats.impressions / stats.impressions >= MIN_COMPETING_PAGE_SHARE
        ]
        if len(pages) >= 2:
            candidates.append((query, stats, sorted(pages, key=lambda item: (-item[1].impressions, item[0]))))
    findings = []
    for query, stats, pages in sorted(candidates, key=lambda item: (-item[1].impressions, item[0]))[:MAX_FINDINGS_PER_TYPE]:
        key = f"gsc-compete:{_safe_id(query)}"
        evidence = [Evidence(id=f"{key}:impressions", metric="impressions", value=stats.impressions, period=stats.period, source=GSC, label=query)]
        for page, page_stats in pages:
            page_key = f"{key}:{_safe_id(page)}"
            evidence.append(Evidence(id=f"{page_key}:impressions", metric="page impressions for this query", value=page_stats.impressions, period=page_stats.period, source=GSC, label=page))
            evidence.append(Evidence(id=f"{page_key}:position", metric="page average position for this query", value=round(page_stats.position, 2), period=page_stats.period, source=GSC, label=page))
        findings.append(Finding(
            code="search_competing_pages", title="Several pages compete for the same query",
            summary=f"{len(pages)} pages each received a meaningful share of the {stats.impressions} impressions for “{query}”.",
            source=GSC, evidence=evidence,
            limitations=["Several pages can rank for one query on purpose, for example a category page and a product page; this is only a problem if they target the same intent."],
        ))
    return findings


def _declining_pages(current: _SearchStats, previous: _SearchStats) -> list[Finding]:
    candidates = []
    for page, before in previous.pages.items():
        now = current.pages.get(page, _Stats())
        drop = before.clicks - now.clicks
        if before.clicks >= MIN_PREVIOUS_PAGE_CLICKS and drop >= MIN_CLICK_DROP_ABSOLUTE and drop / before.clicks >= MIN_CLICK_DROP_SHARE:
            candidates.append((page, before, now, drop))
    findings = []
    for page, before, now, drop in sorted(candidates, key=lambda item: (-item[3], item[0]))[:MAX_FINDINGS_PER_TYPE]:
        key = f"gsc-decline:{_safe_id(page)}"
        now_period = now.period if now.dates else "current period"
        evidence = [
            Evidence(id=f"{key}:clicks_current", metric="clicks", value=now.clicks, period=now_period, source=GSC, label=page),
            Evidence(id=f"{key}:clicks_previous", metric="clicks in previous period", value=before.clicks, period=before.period, source=GSC, label=page),
            Evidence(id=f"{key}:impressions_current", metric="impressions", value=now.impressions, period=now_period, source=GSC, label=page),
            Evidence(id=f"{key}:impressions_previous", metric="impressions in previous period", value=before.impressions, period=before.period, source=GSC, label=page),
        ]
        position_text = ""
        if now.impressions and before.impressions:
            evidence.append(Evidence(id=f"{key}:position_current", metric="average position", value=round(now.position, 2), period=now_period, source=GSC, label=page))
            evidence.append(Evidence(id=f"{key}:position_previous", metric="average position in previous period", value=round(before.position, 2), period=before.period, source=GSC, label=page))
            position_text = f" Average position moved from {before.position:.1f} to {now.position:.1f}."
        findings.append(Finding(
            code="search_declining_page", title="Page is losing search clicks",
            summary=f"{page} received {now.clicks} search clicks, down from {before.clicks} in the previous period ({drop / before.clicks:.0%} fewer).{position_text}",
            source=GSC, evidence=evidence,
            limitations=["Seasonal demand and Search Console reporting changes can cause drops without any change to the page.", ANONYMIZED_QUERY_LIMITATION],
        ))
    return findings


# GA4 -----------------------------------------------------------------------------------------

def _low_engagement_landing_pages(rows: list[GA4Row]) -> list[Finding]:
    sessions: dict[str, int] = defaultdict(int)
    engaged: dict[str, float] = defaultdict(float)
    dates: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        if row.landing_page is None or row.event_name is not None or row.sessions <= 0:
            continue
        sessions[row.landing_page] += row.sessions
        engaged[row.landing_page] += row.engagement_rate * row.sessions
        dates[row.landing_page].add(row.date.isoformat())
    total_sessions = sum(sessions.values())
    if not total_sessions:
        return []
    site_rate = sum(engaged.values()) / total_sessions
    all_dates = set().union(*dates.values())
    candidates = []
    for page, count in sessions.items():
        rate = engaged[page] / count
        if page.strip().casefold() in {"", "(not set)"} or count < MIN_LANDING_SESSIONS or site_rate - rate < ENGAGEMENT_GAP:
            continue
        candidates.append((page, count, rate))
    findings = []
    for page, count, rate in sorted(candidates, key=lambda item: (-item[1], item[0]))[:MAX_FINDINGS_PER_TYPE]:
        key = f"ga4-engagement:{_safe_id(page)}"
        period = _period(dates[page])
        findings.append(Finding(
            code="ga4_low_engagement_landing", title="Landing page has low engagement",
            summary=f"{page} started {count} sessions with a {rate:.0%} engagement rate, against {site_rate:.0%} across all landing pages.",
            source=GA4,
            evidence=[
                Evidence(id=f"{key}:sessions", metric="sessions", value=count, period=period, source=GA4, label=page),
                Evidence(id=f"{key}:engagement_rate", metric="engagement rate", value=round(rate, 4), period=period, source=GA4, label=page),
                Evidence(id=f"{key}:site_engagement_rate", metric="engagement rate across all landing pages", value=round(site_rate, 4), period=_period(all_dates), source=GA4, label="all landing pages"),
            ],
            limitations=["Engagement depends on why visitors arrive; a page that answers a question quickly can show low engagement and still do its job."],
        ))
    return findings


# Website crawl -------------------------------------------------------------------------------

def _crawl_findings(pages: list[PageAudit]) -> list[Finding]:
    findings: list[Finding] = []
    errors = [page for page in pages if page.status_code is not None and page.status_code >= 400]
    if errors:
        findings.append(_crawl_group(
            "technical_http_error", "returning an HTTP error", errors, "http_status", "HTTP status",
            lambda page: page.status_code, "search engines cannot index them",
            "A page may have been temporarily unavailable during the crawl.",
        ))
    # Error pages, non-HTML files and unreachable URLs were not parsed, so their on-page issue codes are not meaningful.
    audited = [page for page in pages if page.status_code is not None and page.status_code < 400 and "non_html" not in page.issue_codes]
    reachable = [page for page in pages if page.status_code is not None and page.status_code < 400]
    for issue_code, code, description, limitation in CRAWL_CHECKS:
        candidates = reachable if issue_code == "redirected" else audited
        affected = [page for page in candidates if issue_code in page.issue_codes]
        if affected:
            findings.append(_crawl_group(code, description, affected, issue_code, issue_code, lambda page: True, None, limitation))
    indexable = [page for page in audited if page.indexable]
    long_titles = [page for page in indexable if page.title and len(page.title) > MAX_TITLE_LENGTH]
    if long_titles:
        findings.append(_crawl_group(
            "technical_title_too_long", f"using a title longer than {MAX_TITLE_LENGTH} characters", long_titles, "title_length", "title length",
            lambda page: len(page.title or ""), "search results may cut the title short", "Search engines truncate titles by pixel width, so this character count is an approximation.",
        ))
    long_descriptions = [page for page in indexable if page.description and len(page.description) > MAX_DESCRIPTION_LENGTH]
    if long_descriptions:
        findings.append(_crawl_group(
            "technical_description_too_long", f"using a meta description longer than {MAX_DESCRIPTION_LENGTH} characters", long_descriptions, "description_length", "description length",
            lambda page: len(page.description or ""), "search results may cut the description short", "Search engines often rewrite or truncate descriptions regardless of length.",
        ))
    findings += _duplicates(indexable, "title", "technical_duplicate_title", "title")
    findings += _duplicates(indexable, "description", "technical_duplicate_description", "meta description")
    broken = [page for page in pages if page.broken_links]
    if broken:
        findings.append(_crawl_group(
            "technical_broken_links", "linking to URLs that returned errors", broken, "broken_links", "broken link count",
            lambda page: len(page.broken_links), None, "A linked URL may have been temporarily unavailable during the crawl.",
        ))
    return findings


def _crawl_group(code: str, description: str, pages: list[PageAudit], evidence_key: str, metric: str, value, consequence: str | None, limitation: str) -> Finding:
    pages = sorted(pages, key=lambda page: page.url)
    shown = pages[:MAX_PAGES_PER_CRAWL_FINDING]
    count = len(pages)
    subject = f"{count} crawled page{'s are' if count != 1 else ' is'}"
    summary = f"{subject} {description}" + (f", so {consequence}" if consequence else "") + "."
    if count > len(shown):
        summary += f" The first {len(shown)} are listed."
    evidence = [Evidence(id=f"crawl:{code}:count", metric="affected pages", value=count, period="crawl time", source=CRAWL_SOURCE)]
    evidence += [
        Evidence(id=f"crawl:{_safe_id(page.url)}:{evidence_key}", metric=metric, value=value(page), period="crawl time", source=CRAWL_SOURCE, label=page.url)
        for page in shown
    ]
    title = f"{count} page{'s' if count != 1 else ''} {description}"
    return Finding(code=code, title=title[0].upper() + title[1:], summary=summary, source=CRAWL_SOURCE, evidence=evidence, limitations=[limitation])


def _duplicates(pages: list[PageAudit], attribute: str, code: str, label: str) -> list[Finding]:
    groups: dict[str, list[PageAudit]] = defaultdict(list)
    for page in pages:
        text = (getattr(page, attribute) or "").strip()
        if text:
            groups[" ".join(text.casefold().split())].append(page)
    duplicated = sorted((group for group in groups.values() if len(group) > 1), key=lambda group: (-len(group), group[0].url))
    findings = []
    for group in duplicated[:MAX_FINDINGS_PER_TYPE]:
        text = (getattr(group[0], attribute) or "").strip()
        key = f"crawl-duplicate-{attribute}:{_safe_id(text.casefold())}"
        shown = sorted(group, key=lambda page: page.url)[:MAX_PAGES_PER_CRAWL_FINDING]
        evidence = [Evidence(id=f"{key}:count", metric=f"pages sharing this {label}", value=len(group), period="crawl time", source=CRAWL_SOURCE, label=text)]
        evidence += [Evidence(id=f"{key}:{_safe_id(page.url)}", metric=f"uses this {label}", value=True, period="crawl time", source=CRAWL_SOURCE, label=page.url) for page in shown]
        findings.append(Finding(
            code=code, title=f"{len(group)} pages share the same {label}",
            summary=f"{len(group)} indexable pages use the {label} “{text}”.",
            source=CRAWL_SOURCE, evidence=evidence,
            limitations=["Pages that are variants of one another, such as paginated lists, may share a " + label + " on purpose.", JS_LIMITATION],
        ))
    return findings


def _period(days) -> str:
    values = sorted(days)
    if not values:
        return "no data"
    return values[0] if len(values) == 1 else f"{values[0]} to {values[-1]}"


def _safe_id(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]
