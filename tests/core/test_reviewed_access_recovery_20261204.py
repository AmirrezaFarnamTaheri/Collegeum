"""Reviewed access recoveries are one-off, fresh and URL-bound, never policy overrides."""
from __future__ import annotations

import unittest
from datetime import UTC, datetime

from tools.update_phd_admissions import recovered_source_indices

NOW = datetime(2026, 12, 4, 18, tzinfo=UTC)
URL = "https://econ.example.edu/phd/admissions"


def row(**overrides):
    return {"programme_id": "example-economics-phd", "official_programme_url": URL,
            "status": "robots_unavailable", "checked_at": "2026-11-29T12:00:00Z",
            **overrides}


def review(**overrides):
    return {"programme_id": "example-economics-phd", "official_programme_url": URL,
            "checked_at": "2026-12-04T16:00:00Z",
            "observed_status": "verified",
            "observed_url": URL,
            **overrides}


class ReviewedAccessRecoveryTests(unittest.TestCase):
    def test_only_one_newer_review_of_recovered_access_is_eligible(self):
        for state in ("robots_unavailable", "fetch_failed"):
            self.assertEqual(recovered_source_indices(
                [row(status=state)], [review()], now=NOW,
            ), [0])
        self.assertEqual(recovered_source_indices(
            [row(checked_at="2026-12-04T17:00:00Z")], [review()], now=NOW,
        ), [])

    def test_cannot_override_denied_or_inaccessible_source(self):
        self.assertEqual(recovered_source_indices(
            [row(status="robots_disallowed")], [review()], now=NOW,
        ), [])
        for state in ("robots_disallowed", "robots_unavailable", "fetch_failed"):
            with self.assertRaises(ValueError):
                recovered_source_indices([row()], [review(observed_status=state)], now=NOW)

    def test_aged_future_or_changed_review_does_not_override_rotation(self):
        for proof in (
            review(checked_at="2026-12-01T12:00:00Z"),
            review(checked_at="2026-12-05T12:00:00Z"),
            review(official_programme_url=URL + "/old"),
        ):
            self.assertEqual(recovered_source_indices([row()], [proof], now=NOW), [])
        with self.assertRaises(ValueError):
            recovered_source_indices(
                [row()], [review(observed_url="https://unrelated.example.org/phd")], now=NOW,
            )
        with self.assertRaises(ValueError):
            recovered_source_indices([row()], [review(), review()], now=NOW)
