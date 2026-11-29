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
                                    rss_recent_limit=10), None)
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
