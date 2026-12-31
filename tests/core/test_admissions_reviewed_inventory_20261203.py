"""Reviewed admissions inventory: public scope, closed calls, and receipt continuity."""
from __future__ import annotations

import gzip
import json
import unittest
from datetime import UTC, datetime
from pathlib import Path

from predoc_pipeline.core.admissions_intelligence import (
    MAX_PROGRAMME_BYTES,
    catalogue_within_budget,
    legacy_delivery_key,
    resolve_claim,
    validate_community_reports,
)
from predoc_pipeline.core.official_admissions_evidence import eligible_official_admissions_rows

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 3, 18, tzinfo=UTC)


class ReviewedInventoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalogue = json.loads(gzip.decompress(
            (ROOT / "tests/fixtures/admissions-20261204.json.gz").read_bytes()
        ))
        cls.rows = {row["programme_id"]: row for row in cls.catalogue["programmes"]}
        cls.names = {row["institution"]: row for row in cls.rows.values()}

    def test_inventory_migrates_all_original_receipts_and_adds_twelve_programmes(self):
        self.assertGreaterEqual(len(self.rows), 462)
        migrated = [row for row in self.rows.values() if row.get("legacy_delivery_key")]
        self.assertEqual(len(migrated), 450)
        self.assertTrue(all(row["legacy_delivery_key"] == legacy_delivery_key(row)
                            for row in migrated))

    def test_hec_public_exception_is_limited_to_country_round_and_intake(self):
        row = self.names["HEC Paris"]
        for field in ("tests.gre.exemption", "tests.gmat.exemption", "tests.english.exemption"):
            self.assertIsNotNone(resolve_claim(row, field, now=NOW, context={
                "intake": "2027", "round": "1", "applicant_country_code": "IR",
            }))
            self.assertIsNone(resolve_claim(row, field, now=NOW, context={
                "intake": "2027", "round": "2", "applicant_country_code": "IR",
            }))
            self.assertIsNone(resolve_claim(row, field, now=NOW, context={
                "intake": "2027", "round": "1", "applicant_country_code": "DE",
            }))
        self.assertEqual(len(row["admissions_profile"]["deadlines"]), 3)

    def test_named_public_requirements_are_independent_policies(self):
        cases = [
            ("Berlin School of Economics", "tests.gre", "recommended", {"intake": "2027"}),
            ("Halle Institute for Economic Research (IWH)", "tests.gre", "recommended", {}),
            ("Max Planck Institute for the Study of Societies",
             "tests.english", "not_required", {}),
            ("Kiel Institute for the World Economy",
             "tests.gre", "recommended", {"intake": "2027"}),
            ("RFBerlin", "tests.english", "required", {"intake": "2027"}),
            ("Queen Mary University of London", "tests.submission_stage", "after_application", {}),
        ]
        for name, field, expected, context in cases:
            with self.subTest(programme=name, field=field):
                actual = resolve_claim(self.names[name], field, context=context, now=NOW)
                self.assertIsNotNone(actual)
                self.assertEqual(actual["value"], expected)

    def test_gradab_current_intake_amount_and_non_guaranteed_job_are_explicit(self):
        row = self.rows["de-iab-fau-gradab"]
        amount = resolve_claim(row, "funding.amount", context={"intake": "2027"}, now=NOW)
        self.assertIn("1,650", amount["value"])
        self.assertIn("130", amount["value"])
        guarantee = resolve_claim(row, "funding.guarantee", context={"intake": "2027"}, now=NOW)
        self.assertIn("not guaranteed", guarantee["value"])

    def test_shared_routes_retain_distinct_institute_programmes(self):
        programme_ids = ("de-mpi-innovation-economics", "de-mpi-tax-public-economics",
                         "de-ifo-doctoral-economics")
        shared = self.names["LMU Munich"]["application_route_id"]
        for programme in programme_ids:
            row = self.rows[programme]
            self.assertEqual(row["application_route_id"], shared)
            self.assertIsNone(row["deadline_iso"])
            self.assertNotEqual(row["status"], "verified")

    def test_joint_closed_call_has_one_degree_two_hosts_and_dependent_forms(self):
        row = self.rows["hk-hku-mpidr-population-studies"]
        profile = row["admissions_profile"]
        self.assertEqual(profile["deadlines"][0]["status"], "historical")
        self.assertEqual(profile["deadlines"][0]["date"], "2026-12-01")
        self.assertEqual(profile["deadlines"][0]["scope"]["intake"], "2027/2028")
        self.assertEqual(sum(p["role"] == "degree_awarding" for p in profile["partners"]), 1)
        self.assertEqual(sum(p["role"] == "host" for p in profile["partners"]), 2)
        self.assertEqual(profile["application_routes"][1]["dependencies"], ["hku-form-a"])
        self.assertNotIn(row, eligible_official_admissions_rows(self.catalogue, now=NOW))

    def test_pending_calls_and_unverified_structure_do_not_become_current_policy(self):
        for programme in ("de-imprs-spce", "de-imprs-population-health-data"):
            self.assertIsNone(self.rows[programme]["deadline_iso"])
        barcelona = self.names["Barcelona School of Economics"]
        self.assertEqual(barcelona["admissions_profile"]["programme_type"], "doctoral_track")

    def test_no_private_nhh_exemption_or_unreviewed_report_is_published(self):
        nhh = self.names["NHH Norwegian School of Economics"]
        self.assertFalse(any(c["field"].endswith(".exemption")
                             for c in nhh["admissions_profile"]["claims"]))
        feed = json.loads(
            (ROOT / "docs/data/admissions_community_reports.json").read_text(encoding="utf-8")
        )
        validate_community_reports(feed, set(self.rows))
        self.assertEqual(feed["reports"], [])

    def test_iwh_application_route_and_liser_training_are_distinct(self):
        iwh = self.rows["de-iwh-doctoral-economics"]
        self.assertIn("jobs.iwh-halle.de", iwh["official_partner_urls"][0])
        self.assertIn("de-iwh-dpe-2027-job-01", [
            route["id"] for route in iwh["admissions_profile"]["application_routes"]
        ])
        liser = self.rows["lu-liser-doctoral-training"]
        self.assertEqual(liser["admissions_profile"]["programme_type"], "research_training")
        self.assertEqual(liser["status"], "no_explicit_deadline")
        self.assertIsNone(liser["deadline_iso"])
        self.assertNotIn(liser, eligible_official_admissions_rows(
            self.catalogue, now=datetime(2026, 12, 4, 10, tzinfo=UTC),
        ))
        self.assertNotEqual(liser["application_route_id"],
                            self.names["University of Luxembourg"]["application_route_id"])

    def test_byte_budget_prevents_unbounded_individual_records(self):
        self.assertFalse(catalogue_within_budget([{"description": "x" * MAX_PROGRAMME_BYTES}]))
        self.assertTrue(catalogue_within_budget(list(self.rows.values())))


if __name__ == "__main__":
    unittest.main()
