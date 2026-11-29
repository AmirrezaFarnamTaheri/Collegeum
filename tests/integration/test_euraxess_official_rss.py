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
        assert source.opt("rss_recent_limit") == 10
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
