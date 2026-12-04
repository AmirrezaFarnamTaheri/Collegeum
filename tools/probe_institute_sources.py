"""Read-only, bounded acceptance probe for the reviewed institute adapters.

No journals, delivery state, secrets, publishers, or alerts are read or written.
Only the fixed enabled cohort with its reviewed parser profiles is requested.
A successful discovery is not evidence that every advert or candidate qualifies.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from predoc_pipeline.boards.collector import _scrape_all, build_http
from predoc_pipeline.boards.config import HttpConfig, SourceConfig, load_board_sources
from predoc_pipeline.boards.scrapers import SCRAPERS, BaseScraper

COHORT = {
    "wifo_austria_jobs": ("institute_jobs", "wifo"),
    "liser_luxembourg_jobs": ("institute_jobs", "liser"),
    "vatt_finland_jobs": ("institute_jobs", "vatt"),
    "rfberlin_research": ("institute_jobs", "rfberlin"),
    "ifn_stockholm_research": ("institute_jobs", "ifn"),
    "mpi_demographic_research": ("institute_jobs", "mpidr"),
    "mpi_innovation_competition": ("institute_jobs", "mpi_innovation"),
    "mpi_behavioral_economics": ("bite_jobs", "mpi_behavioral"),
    "mpi_geoanthropology": ("bite_jobs", "mpi_geoanthropology"),
}
MAX_DETAILS = 2


def select_cohort(
    sources: list[SourceConfig],
) -> tuple[list[SourceConfig], dict[str, dict[str, Any]]]:
    """Never use collector's explicit-name bypass for a disabled source."""
    registered = {source.name: source for source in sources}
    selected = []
    skipped = {}
    for name, contract in COHORT.items():
        source = registered.get(name)
        if source is None or (source.type, source.opt("site_profile")) != contract:
            skipped[name] = {"status": "config_mismatch", "jobs": 0}
        elif not source.enabled:
            skipped[name] = {"status": "disabled_not_requested", "jobs": 0}
        else:
            selected.append(source)
    return selected, skipped


async def probe_one(scraper: BaseScraper) -> dict[str, Any]:
    result = (await _scrape_all([scraper], 1, 60))[0]
    jobs = len(result.posts)
    report = {
        "jobs": jobs,
        "failure_stage": result.failure_stage,
        "failure_counts": result.as_stats()["failure_counts"],
        "details_sampled": 0,
        "details_verified": 0,
        "details_unverified": 0,
    }
    if not result.ok:
        return {**report, "status": "discovery_failed"}
    if result.skipped:
        return {**report, "status": "guidance_or_deferred"}
    if not jobs:
        status = (
            "verified_empty" if getattr(scraper, "verified_empty_evidence", False)
            else "empty_unconfirmed"
        )
        return {**report, "status": status}
    for post in result.posts[:MAX_DETAILS]:
        report["details_sampled"] += 1
        try:
            detail = await asyncio.wait_for(scraper.fetch_detail(post), timeout=20)
        except Exception:  # noqa: BLE001 - record failure, never leak response contents
            detail = None
        if detail and post.extra.get("official_detail_verified"):
            report["details_verified"] += 1
        else:
            report["details_unverified"] += 1
    status = "details_partial" if report["details_unverified"] else "sample_verified"
    return {**report, "status": status}


async def probe_institutes(registry: Path) -> dict[str, Any]:
    selected, reports = select_cohort(load_board_sources(registry))
    cfg = HttpConfig(timeout=12, max_retries=0, default_min_interval=1.5)
    async with build_http(cfg) as http:
        for source in selected:
            reports[source.name] = await probe_one(SCRAPERS[source.type](source, http))
    return {
        "checked_at": datetime.now(UTC).isoformat(),
        "scope": "read_only_discovery_and_bounded_detail_sample",
        "detail_sample_limit_per_source": MAX_DETAILS,
        "sources": reports,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("build/institute-probe.json"))
    args = parser.parse_args()
    report = asyncio.run(probe_institutes(Path("config/sources.toml")))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    args.output.write_text(data, encoding="utf-8")
    print(data, end="")


if __name__ == "__main__":
    main()
