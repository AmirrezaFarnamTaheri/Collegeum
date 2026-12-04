"""Read-only institute probe: fixed cohort and evidence-based health."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from predoc_pipeline.boards.collector import SourceResult
from predoc_pipeline.boards.config import load_board_sources
from tools import probe_institute_sources as probe


def test_probe_cohort_excludes_disabled_and_unreviewed_profiles():
    sources = load_board_sources("config/sources.toml")
    selected, skipped = probe.select_cohort(sources)
    assert len(selected) == len(probe.COHORT)
    assert not skipped
    assert all(s.enabled for s in selected)
    assert all(s.name in probe.COHORT for s in selected)
    assert all(s.type in ("institute_jobs", "bite_jobs") for s in selected)
    first = selected[0]
    first.enabled = False
    selected, skipped = probe.select_cohort(sources)
    assert first not in selected
    assert skipped[first.name]["status"] == "disabled_not_requested"


def test_probe_never_promotes_unverified_empty_or_unsampled_details(monkeypatch):
    scraper = SimpleNamespace(
        cfg=SimpleNamespace(may_be_empty=False),
        discovery_fetch_errors=[],
        discovery_parse_errors=[],
        discovery_limits=[],
        verified_empty_evidence=False,
    )
    result = SourceResult(scraper)
    monkeypatch.setattr(probe, "_scrape_all", AsyncMock(return_value=[result]))
    assert asyncio.run(probe.probe_one(scraper))["status"] == "empty_unconfirmed"
    scraper.verified_empty_evidence = True
    assert asyncio.run(probe.probe_one(scraper))["status"] == "verified_empty"
    result.skipped = True
    assert asyncio.run(probe.probe_one(scraper))["status"] == "guidance_or_deferred"
    result.skipped = False
    result.ok = False
    assert asyncio.run(probe.probe_one(scraper))["status"] == "discovery_failed"


def test_probe_details_are_bounded_and_require_verification_marker(monkeypatch):
    posts = [
        SimpleNamespace(extra={"official_detail_verified": True}),
        SimpleNamespace(extra={}),
        SimpleNamespace(extra={"official_detail_verified": True}),
    ]
    scraper = SimpleNamespace(
        cfg=SimpleNamespace(may_be_empty=False),
        discovery_fetch_errors=[],
        discovery_parse_errors=[],
        discovery_limits=[],
        fetch_detail=AsyncMock(return_value="advert"),
    )
    result = SourceResult(scraper, posts=posts)
    monkeypatch.setattr(probe, "_scrape_all", AsyncMock(return_value=[result]))
    report = asyncio.run(probe.probe_one(scraper))
    assert report["status"] == "details_partial"
    assert report["jobs"] == 3
    assert report["details_sampled"] == 2
    assert report["details_verified"] == 1
    assert scraper.fetch_detail.await_count == 2
