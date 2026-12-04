"""Programme identity and catalogue size must not silently erase admissions."""
from __future__ import annotations

import copy
import unittest
from datetime import UTC, datetime

from predoc_pipeline.core.official_admissions_evidence import (
    admission_delivery_key,
    eligible_official_admissions_rows,
)
from tools.ingestion_watchdog import evaluate_admissions_trigger

NOW = datetime(2026, 12, 3, 18, tzinfo=UTC)


def record(name: str = "Example University", programme: str = "economics") -> dict:
    return {
        "institution": name, "country_code": "DE", "programme_id": programme,
        "official_programme_url": "https://example.de/phd",
        "status": "verified", "checked_at": "2026-12-03T17:00:00Z",
        "deadline_iso": "2027-01-15", "evidence_url": "https://example.de/phd",
        "evidence_excerpt": "Economics PhD application deadline: January 15, 2027.",
    }


def catalog(rows: list[dict]) -> dict:
    return {
        "kind": "economics_phd_admissions_observations",
        "scope": "official_programme_sources_only",
        "source": {"deadline_values_reused": False}, "programmes": rows,
    }


class ProgrammeIdentityTests(unittest.TestCase):
    def test_more_than_500_valid_programmes_still_reach_the_evidence_gate(self):
        rows = [record(f"Institution {i}", f"programme-{i}") for i in range(501)]
        self.assertEqual(len(eligible_official_admissions_rows(catalog(rows), now=NOW)), 501)

    def test_separate_programmes_at_one_institution_have_separate_identities(self):
        first = record(programme="economics")
        second = record(programme="population-studies")
        self.assertNotEqual(admission_delivery_key(first), admission_delivery_key(second))
        eligible = eligible_official_admissions_rows(catalog([first, second]), now=NOW)
        self.assertEqual(len(eligible), 2)

    def test_one_programme_with_conflicting_current_dates_is_still_held(self):
        first = record()
        second = copy.deepcopy(first)
        second.update(deadline_iso="2027-02-15", evidence_excerpt=(
            "Economics PhD application deadline: February 15, 2027."
        ))
        self.assertEqual(eligible_official_admissions_rows(catalog([first, second]), now=NOW), [])

    def test_existing_receipt_does_not_trigger_recovery_after_identity_migration(self):
        original = record()
        old = dict(original)
        old.pop("programme_id")
        original["legacy_delivery_key"] = admission_delivery_key(old)
        ledger = {"version": 1, "deliveries": {original["legacy_delivery_key"]: {
            "state": "confirmed", "message_id": 24,
        }}}
        runs = [{"name": "predoc-pipeline", "head_branch": "main", "status": "completed",
                 "created_at": "2026-12-03T16:00:00Z"}]
        self.assertFalse(evaluate_admissions_trigger(
            catalog([original]), ledger, runs, now=NOW,
        ).dispatch)


if __name__ == "__main__":
    unittest.main()
