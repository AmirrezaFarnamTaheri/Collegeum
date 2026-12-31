"""Offline evidence contract for public Collegeum quality audits (stdlib)."""
import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from tools.audit_source_quality import audit, main

NOW = datetime(2026, 11, 3, 10, 0, tzinfo=UTC)


def fixture(root: Path, *, career_rows=None, career_sources=None, life=None,
            general=None, dashboard=None):
    (root / "data").mkdir(parents=True)
    (root / "docs/data").mkdir(parents=True)
    rows = career_rows if career_rows is not None else [
        {"key": "career:1", "url": "https://example.org/jobs/1", "category": "life_sciences_phd",
         "funding_status": "unverified", "first_seen_at": "2026-11-01T10:00:00Z",
         "last_seen_at": "2026-11-01T10:00:00Z"},
    ]
    (root / "data/career_jobs.ndjson").write_text(
        "".join(json.dumps(x) + "\n" for x in rows), encoding="utf-8")
    career = {"checked_at": "2026-11-03T09:00:00Z", "sources": career_sources or {
        "jobinja": {"status": "blocked_robots", "fetched": 0,
                    "next_robots_check_at": "2026-11-09T18:16:06Z"},
        "irantalent": {"status": "empty", "fetched": 1},
    }}
    (root / "data/career_health.json").write_text(json.dumps(career), encoding="utf-8")
    life = life or {"checked_at": "2026-11-03T09:00:00Z",
                    "catalogue": {"total": 40, "enabled": 2, "disabled": 38},
                    "checked_this_run": 1,
                    "summary_this_run": {"discovered": 1, "partial": 0},
                    "sources": {
                        "life_a": {
                            "status": "discovered", "last_checked_at": "2026-11-03T09:00:00Z"
                        },
                        "life_b": {"status": "partial", "detail_failures": 2,
                                   "last_checked_at": "2026-11-02T05:00:00Z"},
                    }}
    (root / "data/life_sources_health.json").write_text(json.dumps(life), encoding="utf-8")
    general = general or {"generated_at": "2026-10-01T09:00:00Z",
                          "last_run": {"run_id": "12345", "outcome": "ok", "source_errors": 0,
                                       "sources": {"total": 3, "successful": 2,
                                                   "empty": 0, "failed": 0,
                                                   "partial": 0, "skipped": 1}},
                          "source_summary": {"total": 3, "successful": 2,
                                             "empty": 0, "failed": 0,
                                             "partial": 0, "skipped": 1}}
    (root / "docs/data/health.json").write_text(json.dumps(general), encoding="utf-8")
    dashboard = dashboard or {"listings": [
        {"id": 7, "kind": "predoc", "apply_url": "https://example.edu/position/7",
         "deadline": None, "visa": "unknown"}]}
    (root / "docs/data/listings.json").write_text(json.dumps(dashboard), encoding="utf-8")


class SourceQualityTests(unittest.TestCase):
    def test_unknown_and_provider_active_are_not_independently_verified_open(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixture(root, career_rows=[
                {"key": "career:1", "url": "https://example.org/jobs/1",
                 "category": "life_sciences_phd", "funding_status": "unverified",
                 "last_seen_at": "2026-11-01T00:00:00Z"},
                {"key": "career:2", "url": "https://example.org/jobs/2", "availability": "active",
                 "category": "research_analyst", "last_seen_at": "2026-10-20T00:00:00Z",
                 "deadline": "2026-10-31"},
            ])
            report = audit(root, now=NOW)
            career = report["career"]
            self.assertEqual(career["availability"], {
                "unknown": 1, "provider_marked_active": 1, "closed": 0})
            self.assertEqual(career["verified_open_count"], 0)
            # Only the doctoral record requires funding verification; the
            # research analyst remains outside that doctoral denominator.
            self.assertEqual(career["funding_applicable_rows"], 1)
            self.assertEqual(career["funding_unverified"], 1)
            self.assertEqual(career["last_seen_older_than_7d"], 1)
            self.assertEqual(career["deadline_elapsed_not_proof_closed"], 1)
            self.assertEqual(report["integrity_findings"], [])

    def test_historical_life_partials_are_not_counted_as_this_run(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixture(root)
            report = audit(root, now=NOW)
            life = report["life_sciences"]
            self.assertEqual(life["checked_this_run"], 1)
            self.assertEqual(life["observation_statuses"]["partial"], 1)
            self.assertEqual(life["summary_this_run"]["partial"], 0)
            self.assertEqual(life["catalogue"]["enabled"], 2)
            self.assertEqual(life["historical_partial_observations"], 1)
            self.assertIn("life:historic-partial-observations", report["operational_observations"])

    def test_blocked_provider_is_never_marked_empty_or_retried_early(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixture(root)
            report = audit(root, now=NOW)
            self.assertEqual(report["career_sources"]["statuses"],
                             {"blocked_robots": 1, "empty": 1})
            self.assertEqual(report["career_sources"]["blocked_without_fetch"], 1)
            self.assertEqual(report["career_sources"]["next_policy_rechecks_known"], 1)
            self.assertIn("career:blocked-by-site-policy", report["operational_observations"])
            self.assertEqual(report["integrity_findings"], [])

    def test_duplicate_keys_or_invalid_urls_fail_without_exposing_job_urls(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixture(root, career_rows=[
                {"key": "career:repeat", "url": "https://example.org/jobs/a",
                 "category": "research_analyst"},
                {"key": "career:repeat", "url": "https://example.org/jobs/b",
                 "category": "research_analyst"},
                {"key": "career:third", "url": "https://user:password@example.org/secret",
                 "category": "research_analyst"},
            ])
            report = audit(root, now=NOW)
            self.assertEqual(report["career"]["duplicate_key_rows"], 1)
            self.assertEqual(report["career"]["unsafe_application_url_rows"], 1)
            self.assertIn("career:duplicate-keys", report["integrity_findings"])
            self.assertIn("career:unsafe-application-urls", report["integrity_findings"])
            self.assertNotIn("secret", json.dumps(report))
            self.assertNotIn("password", json.dumps(report))

    def test_source_counts_mismatch_is_integrity_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            general = {"generated_at": "2026-11-03T09:00:00Z",
                       "last_run": {"run_id": "123", "outcome": "ok",
                                    "sources": {"total": 5, "successful": 2, "empty": 0,
                                                "failed": 0, "partial": 0, "skipped": 1}},
                       "source_summary": {"total": 5, "successful": 2, "empty": 0,
                                          "failed": 0, "partial": 0, "skipped": 1}}
            fixture(root, general=general)
            report = audit(root, now=NOW)
            self.assertIn("general:source-count-mismatch", report["integrity_findings"])

    def test_malformed_inputs_fail_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixture(root)
            (root / "data/life_sources_health.json").write_text("[]", encoding="utf-8")
            with self.assertRaises(ValueError):
                audit(root, now=NOW)

    def test_cli_strict_sets_failure_exit_only_on_structural_defects(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixture(root)
            dest = root / "build/report.json"
            self.assertEqual(main(["--root", str(root), "--output", str(dest), "--strict"]), 0)
            self.assertTrue(dest.exists())
            self.assertEqual(json.loads(dest.read_text(encoding="utf-8"))["integrity_findings"], [])
            broken = root / "data/career_jobs.ndjson"
            broken.write_text(broken.read_text(encoding="utf-8") * 2, encoding="utf-8")
            self.assertEqual(main(["--root", str(root), "--output", str(dest), "--strict"]), 2)

    def test_same_title_employer_crossposts_are_review_only_not_auto_merged(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixture(root, dashboard={"listings": [
                {"id": 222, "kind": "postdoc", "title":
                 "Postdoctoral Research Fellow in Climate and Environmental Governance",
                 "institution": "UiT, The Arctic University of Norway",
                 "apply_url": "https://www.linkedin.com/jobs/view/4477002506"},
                {"id": 233, "kind": "postdoc", "title":
                 "Postdoctoral Research Fellow in Climate and Environmental Governance",
                 "institution": "UiT- The Arctic University of Norway",
                 "apply_url": "https://www.linkedin.com/jobs/view/4477783880"},
                {"id": 235, "kind": "postdoc", "title":
                 "Postdoctoral Research Fellow in Climate and Environmental Governance",
                 "institution": "UiT The Arctic University of Norway",
                 "apply_url": "https://www.linkedin.com/jobs/view/4478230740"},
                {"id": 11, "kind": "predoc", "title": "Pre-Doctoral Technical Associate",
                 "institution": "MIT Sloan School of Management",
                 "apply_url": "https://example.edu/jobs/associate-A"},
                {"id": 12, "kind": "predoc", "title": "Pre-Doctoral Technical Associate",
                 "institution": "MIT Sloan School of Management",
                 "apply_url": "https://example.edu/jobs/associate-B"},
                {"id": 17, "kind": "postdoc", "title": "Arctic Aquatic Ecology",
                 "institution": "UiT The Arctic University of Norway",
                 "apply_url": "https://example.edu/jobs/different-requisition"},
            ]})
            report = audit(root, now=NOW)
            public = report["public_dashboard"]
            self.assertEqual(public["visible_listings"], 6)
            self.assertEqual(public["possible_crosspost_groups"], 2)
            self.assertEqual(public["possible_crosspost_rows"], 5)
            self.assertEqual(public["possible_crosspost_id_groups"], [[222, 233, 235], [11, 12]])
            self.assertEqual(report["integrity_findings"], [])
            self.assertIn("public:crosspost-review-candidates-not-proven-duplicates",
                          report["operational_observations"])
            self.assertTrue(any("not confirmed duplicates" in x for x in report["limitations"]))

    def test_review_only_crosspost_candidates_require_distinct_links_and_employer(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixture(root, dashboard={"listings": [
                {"id": 1, "kind": "predoc", "title": "Research Assistant",
                 "institution": "University A", "apply_url": "https://a.edu/jobs/1"},
                {"id": 2, "kind": "predoc", "title": "Research Assistant",
                 "institution": "University B", "apply_url": "https://b.edu/jobs/2"},
                {"id": 3, "kind": "predoc", "title": "Research Assistant",
                 "institution": "University A", "apply_url": "https://a.edu/jobs/1"},
            ]})
            result = audit(root, now=NOW)
            self.assertEqual(result["public_dashboard"]["possible_crosspost_groups"], 0)
            self.assertEqual(result["public_dashboard"]["possible_crosspost_id_groups"], [])

    def test_readonly_workflow_follows_production_and_uses_trusted_main(self):
        workflow = (Path(__file__).resolve().parents[2] /
                    ".github/workflows/source-quality-audit.yml").read_text(encoding="utf-8")
        for expected in ('workflows: ["predoc-pipeline"]', "types: [completed]",
                         "github.event.workflow_run.head_branch == 'main'",
                         "github.event.workflow_run.head_repository.full_name == github.repository",
                         "contents: read", "persist-credentials: false",
                         "ref: main", "--strict", "actions/upload-artifact@"):
            self.assertIn(expected, workflow)
        self.assertNotIn("contents: write", workflow)
        self.assertNotIn("actions: write", workflow)
        self.assertNotIn("git push", workflow)


    def test_linkedin_reconciliation_is_read_only_and_flags_rejected_public(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            url1 = "https://www.linkedin.com/jobs/view/4489844974"
            url2 = "https://www.linkedin.com/jobs/view/4484763054"
            fixture(root, dashboard={"listings": [
                {"id": 42, "source_url": url1, "apply_url": url1,
                 "institution": "Example University",
                 "title": "Research Associate", "kind": "research"},
                {"id": 43, "source_url": url2, "apply_url": url2,
                 "institution": "Example-University",
                 "title": "Research Associate", "kind": "research"},
            ]})
            records = [
                {"id": 42, "url_hash": "a" * 64, "source_url": url1,
                 "last_seen_at": "2026-10-15T00:00:00Z", "last_checked_at":
                 "2026-11-03T00:00:00Z"},
                {"id": 43, "url_hash": "b" * 64, "source_url": url2,
                 "last_seen_at": "2026-11-02T00:00:00Z"},
            ]
            seen = [
                {"source": "linkedin", "listing_url_hash": "a" * 64,
                 "decision": "rejected", "reason": "board:wrong-field-detail"},
                {"source": "linkedin", "listing_url_hash": "b" * 64,
                 "decision": "accepted", "reason": ""},
            ]
            listing_file = root / "data/listings.ndjson"
            seen_file = root / "data/seen.ndjson"
            listing_file.write_text(
                "".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
            seen_file.write_text(
                "".join(json.dumps(r) + "\n" for r in seen), encoding="utf-8")
            before = (listing_file.read_bytes(), seen_file.read_bytes())
            report = audit(root, now=NOW)
            linkedin = report["linkedin"]
            self.assertEqual(linkedin["public_linkedin_origin"], 2)
            self.assertEqual(linkedin["public_apply_on_linkedin"], 2)
            self.assertEqual(linkedin["public_last_seen_older_than_seven_days"], 1)
            self.assertEqual(linkedin["public_without_successfully_fetched_detail"], 2)
            self.assertEqual(
                linkedin["public_with_rejected_latest_decision_review_only"],
                [{"id": 42, "reasons": ["board:wrong-field-detail"]}],
            )
            self.assertEqual(
                linkedin["same_title_employer_review_groups_not_proven_duplicates"],
                [[42, 43]],
            )
            self.assertEqual(
                before, (listing_file.read_bytes(), seen_file.read_bytes()))
            self.assertIn("linkedin:rejected-public-needs-evidence-review",
                          report["operational_observations"])




if __name__ == "__main__":
    unittest.main()
