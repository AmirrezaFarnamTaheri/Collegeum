from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from datetime import UTC, date, datetime
from pathlib import Path

from tools.programme_calendar import _start
from tools.recheck_admissions_claims import recheck
from tools.stage_dashboard import stage


class FollowupTests(unittest.TestCase):
    def test_calendar_requires_explicit_zone_and_exact_day(self):
        day = date(2027, 1, 5)
        now = datetime(2026, 12, 31, tzinfo=UTC)
        excerpt = "Opens 8 December 2026 at 09:00 (UTC+2) and closes 5 January 2027 at 23:59"
        self.assertEqual(_start(day, excerpt + " (UTC +2)", now), "DTSTART:20270105T215900Z")
        self.assertIsNone(_start(day, excerpt, now))
        for zone in (" UTC+05:30", " UTC +05:30", " UTC +17", " local time"):
            self.assertIsNone(_start(day, excerpt + zone, now))
        self.assertIsNone(_start(day, excerpt + " CET", datetime(2027, 1, 5, 23, tzinfo=UTC)))
        self.assertEqual(_start(day, "January 5, 2027, 11:59:59 p.m. EST", now),
                         "DTSTART:20270106T045959Z")
        self.assertEqual(_start(day, "5 January 2027", now), "DTSTART;VALUE=DATE:20270105")

    def test_collector_preserves_offsets_and_utc_rollover(self):
        from tools.update_phd_admissions import collect_official_deadline, cutoff_expired

        day = date(2027, 1, 5)
        now = datetime(2027, 1, 4, tzinfo=UTC)
        prefix = "Economics PhD application deadline: 5 January 2027 at 23:59:59 "
        for suffix in ("(UTC +", "(UTC +1", "UTC +", "UTC -"):
            self.assertIsNone(_start(day, prefix + suffix, now))
        for suffix, expected in (("(UTC + 2)", "215959"), ("(UTC +10)", "135959")):
            status, _, text = collect_official_deadline(prefix + suffix, now=now)
            self.assertEqual(status, "verified")
            self.assertEqual(_start(day, text, now), "DTSTART:20270105T" + expected + "Z")
        after = datetime(2027, 1, 6, 2, tzinfo=UTC)
        self.assertFalse(cutoff_expired(day, prefix + "EST", after))
        self.assertTrue(cutoff_expired(day, prefix + "CET", after))

    def test_staged_bundle_preserves_health_and_private_boundaries(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "data").mkdir()
            shutil.copyfile("docs/index.html", root / "index.html")
            raw = json.dumps({
                "status": "degraded", "last_run": {"errors": 2},
                "runs": [{"source_stats": {"a": {}}}, {"run_id": "older"}],
                "source_summary": {"failed": 1},
                "sources": {"a": {"status": "failed", "last_attempt_at": "yesterday"},
                            "b": {"status": "successful"}},
            })
            (root / "data/health.json").write_text(raw, encoding="utf8")
            stage(root)
            compact = json.loads((root / "data/status.json").read_text("utf8"))
            self.assertEqual((root / "data/health.json").read_text("utf8"), raw)
            self.assertEqual(compact["last_run"]["errors"], 2)
            self.assertEqual(set(compact["sources"]), {"a"})
            self.assertEqual(compact["sources"]["a"]["last_attempt_at"], "yesterday")
            html = (root / "index.html").read_text("utf8")
            for ext in ("js", "css"):
                asset, = root.glob("dashboard-*." + ext)
                self.assertIn(asset.name, html)
            self.assertIn("data/status.json", next(root.glob("*.js")).read_text("utf8"))

    def test_manual_claims_never_retimestamped(self):
        now = datetime(2026, 12, 31, tzinfo=UTC)
        evidence = {"review_method": "manual", "url": "https://example.edu", "checked_at": "old"}
        claim = {"field": "tests.gre", "value": "required", "scope": {}, "evidence": evidence}
        rows = [{"programme_id": "a", "admissions_profile": {"claims": [claim, claim]}}]
        calls = []

        def observe(url, now):
            calls.append(url)
            return {"status": "verified", "admissions_profile": {
                "claims": [{**claim, "scope": {"intake": "other"}}],
            }}

        report = recheck(rows, observe, now)
        self.assertEqual(calls, ["https://example.edu"])
        self.assertFalse(any(c["same_scoped_value_found"] for c in report["claims"]))
        self.assertEqual(evidence["checked_at"], "old")

        from http.client import IncompleteRead

        def interrupted(url, now):
            raise IncompleteRead(b"")

        report = recheck(rows, interrupted, now)
        self.assertEqual(report["claims"][0]["page_result"], "unavailable:IncompleteRead")

    def test_field_queue_uses_claim_clock_and_keeps_scope(self):
        from tools.recheck_admissions_claims import review_queue

        now = datetime(2026, 12, 31, tzinfo=UTC)
        claims = [{"field": "tests.gre", "scope": {"intake": str(day)}, "evidence": {
            "checked_at": f"2026-12-{day}T00:00:00Z", "url": "https://example.edu",
        }} for day in (30, 20, 17, 15)]
        queue = review_queue([{"programme_id": "p", "admissions_profile": {
            "claims": claims,
        }}], now)
        self.assertEqual([(r["scope"]["intake"], r["status"]) for r in queue],
                         [("15", "expired"), ("17", "due_soon"), ("20", "due_soon")])

    def test_stdlib_indel_scoring_matches_optional_backend(self):
        from unittest.mock import patch

        from predoc_pipeline.core import fuzzy

        for a, b, expected in (("", "", 100), ("", "b", 0), ("abc", "ab", 80),
                               ("ab", "ba", 50), ("café", "cafe", 75)):
            actual = fuzzy.ratio(a, b)
            with patch.object(fuzzy, "_rf", None):
                self.assertAlmostEqual(fuzzy.ratio(a, b), expected)
                self.assertAlmostEqual(fuzzy.ratio(b, a), actual)
                self.assertAlmostEqual(fuzzy.token_sort_ratio("b a", "a b"), 100)

    def test_provider_requisitions_ignore_tracking_but_keep_tenants_distinct(self):
        from predoc_pipeline.core.urls import provider_vacancy_identity as identity

        url = "https://boards.greenhouse.io/bfiprep/jobs/8037396003"
        key = identity(url)
        self.assertEqual(key, "greenhouse:bfiprep:8037396003")
        self.assertEqual(key, identity(url.replace("boards.", "job-boards.") + "?gh_src=one"))
        self.assertNotEqual(key, identity(url.replace("bfiprep", "other")))
        self.assertNotEqual(key, identity(url[:-1] + "4"))
        for bad in (url.replace(".io/", ".io.example/"), url + "/apply",
                    url.replace("https://", "https://user@"), "https://bit.ly/4exSHf8"):
            self.assertIsNone(identity(bad))
