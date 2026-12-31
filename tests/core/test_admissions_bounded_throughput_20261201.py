"""Keep recovery work bounded, fair and deterministic under parallel I/O."""
from __future__ import annotations

import json
import threading
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tools.update_phd_admissions import EXTRACTOR_REVISION, refresh, refresh_inconclusive

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 1, tzinfo=UTC)
STAMP = NOW.isoformat().replace("+00:00", "Z")


def catalogues():
    seeds = json.loads((ROOT / "config/phd_admissions_seeds.json").read_text(encoding="utf-8"))
    public = json.loads((ROOT / "docs/data/phd_admissions.json").read_text(encoding="utf-8"))
    for row in public["programmes"]:
        row.update(
            status="robots_unavailable", checked_at=STAMP,
            deadline_iso=None, evidence_url=None, evidence_excerpt=None,
            official_details={}, investigated_urls=[],
            extractor_revision=EXTRACTOR_REVISION,
        )
    return seeds, public


class BoundedThroughputTests(unittest.TestCase):
    def test_revision_backlog_does_not_starve_due_access_or_verified_checks(self):
        seeds, public = catalogues()
        rows = public["programmes"]
        for row in rows[:30]:
            row.update(status="no_explicit_deadline", extractor_revision="old")
        old = (NOW - timedelta(days=12)).isoformat()
        rows[30].update(status="robots_unavailable", checked_at=old)
        rows[31].update(status="fetch_failed", checked_at=old)
        rows[32].update(
            status="verified", checked_at=old, deadline_iso="2027-01-15",
            evidence_url=rows[32]["official_programme_url"],
            evidence_excerpt="Economics PhD application deadline: January 15, 2027",
        )
        seen = []

        def fetch(url, *, now):
            seen.append(url)
            return {"status": "no_explicit_deadline"}

        result = refresh(seeds, public, now=NOW, batch_size=12, fetcher=fetch)
        self.assertEqual(len(seen), 12)
        for row in rows[30:33]:
            self.assertIn(row["official_programme_url"], seen)
        self.assertNotIn(rows[33]["official_programme_url"], seen)
        self.assertEqual(result["programmes"][32]["status"], "no_explicit_deadline")

    def test_parallel_recovery_serializes_www_and_bare_host_and_matches_serial(self):
        seeds, public = catalogues()
        urls = [
            "https://www.alpha.example.edu/first",
            "https://alpha.example.edu/second",
            "https://beta.example.edu/first",
            "https://gamma.example.edu/first",
        ]
        for index, url in enumerate(urls):
            seeds["programmes"][index]["official_programme_url"] = url
            # A synthetic host cannot retain real programme policy evidence.
            public["programmes"][index].pop("admissions_profile", None)
            public["programmes"][index].update(
                status="no_explicit_deadline", official_programme_url=url,
            )

        def outcome(url):
            return {
                "status": "verified", "deadline_iso": "2027-01-15",
                "evidence_url": url, "evidence_excerpt": "Economics PhD application deadline",
                "investigated_urls": [url],
            }

        expected = refresh_inconclusive(
            seeds, public, now=NOW, batch_size=4,
            fetcher=lambda url, **_: outcome(url),
        )
        lock = threading.Lock()
        rendezvous = threading.Barrier(2, timeout=5)
        active = set()
        visited = []
        collisions = []

        def fetch(url, *, now):
            host = url.split("/")[2].removeprefix("www.")
            with lock:
                if host in active:
                    collisions.append(host)
                active.add(host)
                visited.append(url)
            try:
                # The first alpha and beta checks must overlap. A serialized
                # or per-URL scheduler would violate one of these contracts.
                if url in (urls[0], urls[2]):
                    rendezvous.wait()
                return outcome(url)
            finally:
                with lock:
                    active.discard(host)

        actual = refresh_inconclusive(
            seeds, public, now=NOW, batch_size=4, fetcher=fetch, workers=2,
        )
        self.assertEqual(actual, expected)
        self.assertEqual(collisions, [])
        self.assertCountEqual(visited, urls)
        self.assertLess(visited.index(urls[0]), visited.index(urls[1]))

    def test_reject_invalid_worker_limits(self):
        seeds, public = catalogues()
        for workers in (0, 5, True):
            with self.subTest(workers=workers), self.assertRaises(ValueError):
                refresh(seeds, public, now=NOW, batch_size=4, workers=workers)

    def test_full_workflow_opts_into_bounded_parallel_recovery(self):
        workflow = (ROOT / ".github/workflows/phd-admissions-refresh.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("--workers 4", workflow)
        self.assertIn("--include-due-unresolved", workflow)
