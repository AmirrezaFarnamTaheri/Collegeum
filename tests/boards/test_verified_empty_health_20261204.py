"""Verify the real VATT empty fixture through production collection statistics."""
from __future__ import annotations

from predoc_pipeline.boards.collector import SourceResult
from predoc_pipeline.core.db import _source_failed
from predoc_pipeline.core.health import public_source_stats, source_status

from tests.boards.test_institute_sources_20261203 import listing


def test_vatt_explicit_empty_is_exported_without_loosening_config():
    scraper, posts = listing("vatt_finland_jobs", "vatt")
    assert not scraper.cfg.may_be_empty
    result = SourceResult(scraper, posts=posts)
    stats = result.as_stats()
    assert stats["verified_empty_evidence"] is True
    assert stats["may_be_empty"] is False
    assert source_status(stats) == "empty"
    assert not _source_failed(stats)
    assert public_source_stats({"board:vatt": stats})["board:vatt"]["status"] == "empty"


def test_failed_or_nonempty_results_cannot_export_old_empty_evidence():
    scraper, posts = listing("vatt_finland_jobs", "vatt")
    assert not SourceResult(scraper, posts=posts, ok=False).as_stats().get(
        "verified_empty_evidence", False,
    )
    assert not SourceResult(scraper, posts=posts, skipped=True).as_stats().get(
        "verified_empty_evidence", False,
    )
    scraper.discovery_parse_errors.append("conflict")
    assert not SourceResult(scraper, posts=posts).as_stats().get(
        "verified_empty_evidence", False,
    )
