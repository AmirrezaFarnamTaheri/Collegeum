"""Official bounded EURAXESS RSS discovery contract."""
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from predoc_pipeline.boards.config import load_board_sources
from predoc_pipeline.ingest.life_sciences import load_life_sources

ROOT = Path(__file__).resolve().parents[2]


def test_euraxess_uses_official_rss_for_both_pipelines():
    boards = load_board_sources(ROOT / "config/sources.toml")
    life = load_life_sources(ROOT / "config/life_sciences.toml")
    sources = [s for s in boards + life if s.enabled and
               (s.name == "euraxess" or s.name.startswith("life_euraxess"))]
    assert len(sources) == 7
    for source in sources:
        assert source.type == "rss"
        assert source.opt("allowed_link_hosts") == ["euraxess.ec.europa.eu"]
        assert source.opt("rss_recent_limit") == 20
        assert source.opt("rss_recent_window_days") == 15
        assert source.opt("rss_cached_results_possible") is True
        assert source.opt("poll_interval_hours") == 12
        assert source.min_interval >= 3
        assert not source.field_implied
        for url in source.opt("urls"):
            parts = urlsplit(url)
            assert parts.scheme == "https"
            assert parts.hostname == "euraxess.ec.europa.eu"
            assert parts.path == "/job-feed/extra"
            query = parse_qs(parts.query)
            assert query["keywords"]
            assert query["positions"] in (
                ["php_positions"], ["research_support_positions"], ["other_positions"]
            )


def test_recent_feed_limit_is_observable_without_dropping_candidates():
    from predoc_pipeline.boards.config import SourceConfig
    from predoc_pipeline.boards.scrapers.rss import RSSScraper

    scraper = RSSScraper(SourceConfig(name="euraxess", type="rss",
                                    rss_recent_limit=10,
                                    allowed_link_hosts=["euraxess.ec.europa.eu"]), None)
    items = "".join(
        f"<item><title>PhD {i}</title>"
        f"<link>https://euraxess.ec.europa.eu/jobs/{i}</link></item>"
        for i in range(10)
    )
    posts = scraper.parse_postings([
        f"<rss version='2.0'><channel><title>Jobs</title>{items}</channel></rss>"
    ])
    assert len(posts) == 10
    assert scraper.discovery_limits
    assert scraper.search_diagnostics["coverage"] == "bounded_recent_feed"
    assert scraper.search_diagnostics["saturated_feeds"] == 1


def test_probe_counts_unique_vacancies_and_reports_cap(tmp_path):
    from types import SimpleNamespace

    from tools.probe_life_sciences_sources import check_sources

    config = tmp_path / "life_sciences.toml"
    config.write_text(
        '[[board]]\nname = "life_euraxess"\ntype = "rss"\n'
        'urls = ["https://euraxess.ec.europa.eu/job-feed/extra?keywords=genomics", '
        '"https://euraxess.ec.europa.eu/job-feed/extra?keywords=epigenetics"]\n'
        'allowed_link_hosts = ["euraxess.ec.europa.eu"]\n'
        'rss_recent_limit = 10\nquery_result_diversity_required = true\n',
        encoding="utf-8",
    )
    links = [
        "https://euraxess.ec.europa.eu/jobs/123?tracking=1",
        "https://euraxess.ec.europa.eu/jobs/123/",
        "https://evil.example/jobs/456",
    ] * 3 + ["https://euraxess.ec.europa.eu/jobs/search"]
    items = "".join(
        f"<item><title>PhD</title><link>{link}</link></item>" for link in links
    )
    xml = f"<rss version='2.0'><channel><title>Jobs</title>{items}</channel></rss>"

    class Client:
        def get(self, url, *, use_cache=False):
            return SimpleNamespace(status=200, ok=True, text=xml)

    observed = check_sources(Client(), config, limit=1)["sources"]["life_euraxess"]
    assert observed["vacancy_links"] == 1
    assert observed["query_result_signal"] == "identical_nonempty"
    assert observed["status"] == "partial"
    assert observed["coverage"] == "bounded_recent_feed"
    assert observed["saturated_feeds"] == 2
    assert "/jobs/123" not in str(observed)


def test_incomplete_rss_fetch_does_not_diagnose_identical_queries():
    from predoc_pipeline.boards.config import SourceConfig
    from predoc_pipeline.boards.scrapers.rss import RSSScraper

    scraper = RSSScraper(
        SourceConfig(name="euraxess", type="rss", rss_recent_limit=10,
                     allowed_link_hosts=["euraxess.ec.europa.eu"],
                     query_result_diversity_required=True,
                     urls=["https://example.org/a", "https://example.org/b",
                           "https://example.org/c"]),
        None,
    )
    xml = ("<rss version='2.0'><channel><title>Jobs</title>"
           "<item><title>PhD</title>"
           "<link>https://euraxess.ec.europa.eu/jobs/123</link></item></channel></rss>")
    scraper.parse_postings([xml, xml])
    assert not scraper.discovery_limits


def test_euraxess_cached_identical_results_are_observation_not_failure():
    from predoc_pipeline.boards.config import SourceConfig
    from predoc_pipeline.boards.scrapers.rss import RSSScraper

    scraper = RSSScraper(SourceConfig(
        name="euraxess", type="rss", rss_recent_limit=20,
        rss_recent_window_days=15, rss_cached_results_possible=True,
        query_result_diversity_required=True,
        allowed_link_hosts=["euraxess.ec.europa.eu"],
        urls=["https://example.org/a", "https://example.org/b"],
    ), None)
    items = "".join(
        f"<item><title>PhD {i}</title><link>https://euraxess.ec.europa.eu/jobs/{i}</link></item>"
        for i in range(19)
    )
    xml = f"<rss version='2.0'><channel><title>Jobs</title>{items}</channel></rss>"
    posts = scraper.parse_postings([xml, xml])
    assert len(posts) == 38
    assert not scraper.discovery_limits
    assert scraper.search_diagnostics["identical_nonempty_results"] is True
    assert scraper.search_diagnostics["advertised_response_limit"] == 20
    assert scraper.search_diagnostics["advertised_window_days"] == 15
    assert "advertised_daily_limit" not in scraper.search_diagnostics
    assert scraper.search_diagnostics["saturated_feeds"] == 0


def test_euraxess_original_link_retained_separately_from_numeric_identity():
    from predoc_pipeline.boards.config import SourceConfig
    from predoc_pipeline.boards.scrapers.rss import RSSScraper

    original = "https://euraxess.ec.europa.eu/jobs/123/?z=2&amp;a=1"
    scraper = RSSScraper(SourceConfig(
        name="euraxess", type="rss", rss_recent_limit=20,
        rss_recent_window_days=15, rss_cached_results_possible=True,
        allowed_link_hosts=["euraxess.ec.europa.eu"],
    ), None)
    xml = ("<rss version='2.0'><channel><title>Jobs</title>"
           f"<item><title>PhD</title><link>{original}</link></item></channel></rss>")
    post, = scraper.parse_postings([xml])
    assert post.url == "https://euraxess.ec.europa.eu/jobs/123"
    assert post.extra["euraxess_vacancy_url"] == original.replace("&amp;", "&")


def test_euraxess_scheduled_poll_interval_is_twelve_hours():
    from datetime import UTC, datetime, timedelta

    from predoc_pipeline.boards.config import SourceConfig
    from predoc_pipeline.ingest.rotation import scheduled_sources

    source = SourceConfig(name="euraxess", type="rss", poll_interval_hours=12)
    start = datetime(2026, 12, 2, 0, tzinfo=UTC)
    history = {"attempts": {"euraxess": start.isoformat()}}
    for hours in (0, 4, 8, 11):
        assert scheduled_sources([source], timestamp=start + timedelta(hours=hours),
                                 history=history) == set()
    assert scheduled_sources([source], timestamp=start + timedelta(hours=12),
                             history=history) == {"euraxess"}


def test_euraxess_probe_fetches_exact_provider_url_but_deduplicates_numeric_id(tmp_path):
    from types import SimpleNamespace

    from tools.probe_life_sciences_sources import check_sources

    config = tmp_path / "life_sciences.toml"
    feed_url = "https://euraxess.ec.europa.eu/job-feed/extra?keywords=genomics"
    original = "https://euraxess.ec.europa.eu/jobs/123/?z=2&a=1"
    config.write_text(
        '[[board]]\nname = "life_euraxess"\ntype = "rss"\n'
        f'url = "{feed_url}"\n'
        'allowed_link_hosts = ["euraxess.ec.europa.eu"]\n'
        'rss_recent_limit = 20\nrss_recent_window_days = 15\n'
        'rss_cached_results_possible = true\n',
        encoding="utf-8",
    )
    xml = (
        "<rss version='2.0'><channel><title>Jobs</title>"
        f"<item><title>PhD</title><link>{original.replace('&', '&amp;')}</link></item>"
        "<item><title>PhD</title><link>https://euraxess.ec.europa.eu/jobs/123</link></item>"
        "</channel></rss>"
    )
    calls = []

    class Client:
        def get(self, url, *, use_cache=False):
            calls.append(url)
            return SimpleNamespace(status=200, ok=True, text=xml)

    report = check_sources(Client(), config, limit=1, detail_sample_limit=1)
    observed = report["sources"]["life_euraxess"]
    assert calls == [feed_url, original]
    assert observed["vacancy_links"] == 1
    assert observed["detail_probe"]["sampled"] == 1
    assert "/jobs/123" not in str(observed)
