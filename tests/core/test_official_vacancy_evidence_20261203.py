"""Employer corrections survive new inserts, stale caches and weaker observations."""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from predoc_pipeline.core.db import Database, init


def observation(**changes):
    row = {
        "id": 366, "url_hash": "permanent-bookmark-key", "source": "linkedin",
        "source_url": "https://www.linkedin.com/jobs/view/4487234384",
        "apply_url": "https://www.linkedin.com/jobs/view/4487234384",
        "title": "Doctoral Position in Monetary Economics", "institution": "TU Dresden",
        "country": "Germany", "summary": "Research in monetary economics.",
        "first_seen_at": "2026-11-05T12:21:20Z", "last_seen_at": "2026-11-08T20:30:35Z",
        "status": "published", "telegram_message_id": 119, "telegram_delivery_state": "confirmed",
        "telegram_delivery_revision": 2, "telegram_delivery_state_revision": 3,
        "published_at": "2026-11-05T12:22:18Z", "disciplines": ["Macroeconomics"],
    }
    row.update(changes)
    return row


def evidence(**changes):
    result = {
        "schema_version": 1, "status": "verified", "evidence_class": "official_employer",
        "method": "reviewed_official_source", "verified_at": "2026-12-03T12:00:00Z",
        "source_url": "https://tu-dresden.de/jobs/w26-278",
        "identity": {"employer_domain": "tu-dresden.de", "requisition_id": "w26-278"},
        "facts": {"apply_url": "https://tu-dresden.de/jobs/w26-278",
                  "deadline": "2026-12-16T22:59:59Z", "salary_raw": "65% E13 TV-L",
                  "degree_note": "Master's in economics or related field; German and English."},
    }
    result.update(changes)
    return result


class OfficialVacancyPersistence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "cache.db"
        init(self.path)
        self.db = Database(self.path)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_insert_persists_evidence_and_official_facts(self):
        row = observation(official_evidence=evidence())
        row["disciplines"] = json.dumps(row["disciplines"])
        ident = self.db.insert_listing(row)
        saved = self.db.listing(ident)
        self.assertEqual(json.loads(saved["official_evidence"]), evidence())
        self.assertEqual(saved["salary_raw"], "65% E13 TV-L")
        self.assertEqual(saved["apply_url"], evidence()["source_url"])

    def test_correction_keeps_identity_receipts_and_url_history(self):
        self.db.import_rows([observation()])
        before = dict(self.db.listing(366))
        self.db.apply_official_evidence(366, evidence())
        after = self.db.listing(366)
        for field in ("id", "url_hash", "source", "source_url", "first_seen_at", "status",
                      "published_at", "telegram_message_id", "telegram_delivery_revision",
                      "telegram_delivery_state", "telegram_delivery_state_revision"):
            self.assertEqual(before[field], after[field], field)
        self.assertEqual(self.db.listing_by_url(before["apply_url"])["id"], 366)
        self.assertEqual(self.db.listing_by_url(after["apply_url"])["id"], 366)
        self.assertIn(before["apply_url"], json.loads(after["alternate_sources"]))

    def test_newer_weak_refresh_cannot_erase_reviewed_facts(self):
        self.db.import_rows([observation()])
        self.db.apply_official_evidence(366, evidence())
        self.db.refresh_listing_facts(366, {"salary_raw": "Competitive", "deadline": None,
                                            "summary": "A newer aggregator summary."})
        self.assertEqual(self.db.listing(366)["salary_raw"], "65% E13 TV-L")
        self.assertEqual(self.db.listing(366)["deadline"], "2026-12-16T22:59:59Z")
        self.assertEqual(self.db.listing(366)["summary"], "A newer aggregator summary.")

    def test_reviewed_evidence_wins_in_both_import_orders(self):
        strong = observation(official_evidence=evidence(), last_seen_at="2026-12-03T12:00:00Z")
        weak = observation(deadline=None, salary_raw="Competitive",
                           last_seen_at="2026-12-04T00:00:00Z")
        for first, second in [(strong, weak), (weak, strong)]:
            with self.subTest(first="strong" if first is strong else "weak"):
                self.db.conn.execute("DELETE FROM listings")
                self.db.import_rows([copy.deepcopy(first)])
                self.db.import_rows([copy.deepcopy(second)])
                saved = self.db.listing(366)
                self.assertEqual(saved["deadline"], "2026-12-16T22:59:59Z")
                self.assertEqual(saved["apply_url"], evidence()["source_url"])
                self.assertEqual(saved["telegram_message_id"], 119)
                self.assertEqual(saved["last_seen_at"], "2026-12-04T00:00:00Z")

    def test_newer_auto_observation_cannot_replace_reviewed_correction(self):
        self.db.import_rows([observation()])
        self.db.apply_official_evidence(366, evidence())
        weaker = evidence(method="linked_advert", verified_at="2026-12-03T13:00:00Z")
        weaker["facts"]["salary_raw"] = "Other salary"
        self.db.apply_official_evidence(366, weaker)
        self.assertEqual(self.db.listing(366)["salary_raw"], "65% E13 TV-L")

    def test_journal_roundtrip_and_reject_identity_mutation(self):
        self.db.import_rows([observation()])
        self.db.apply_official_evidence(366, evidence())
        exported = self.db.export_rows()
        self.assertIsInstance(exported[0]["official_evidence"], dict)
        self.db.conn.execute("DELETE FROM listings")
        self.db.import_rows(exported)
        self.assertEqual(self.db.export_rows(), exported)
        bad = evidence()
        bad["facts"]["telegram_message_id"] = 999
        with self.assertRaises(ValueError):
            self.db.apply_official_evidence(366, bad)
        self.assertEqual(self.db.listing(366)["telegram_message_id"], 119)

    def test_future_or_private_evidence_is_rejected_before_publication(self):
        from predoc_pipeline.core.official_vacancy import load_official_evidence

        for extra in ({"verified_at": "2099-01-01T00:00:00Z"},
                      {"raw_correspondence": "private email"},
                      {"identity": {"employer_domain": "tu-dresden.de",
                                    "private_notes": "private email"}}):
            with self.subTest(extra=next(iter(extra))), self.assertRaises(ValueError):
                load_official_evidence(evidence(**extra))


if __name__ == "__main__":
    unittest.main()
