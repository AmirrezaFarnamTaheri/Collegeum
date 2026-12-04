"""Verified empty observations survive the collector/health/alert boundary."""
from __future__ import annotations

import unittest

from predoc_pipeline.core.db import _source_failed
from predoc_pipeline.core.health import public_source_stats, source_error_count, source_status


class EmptyEvidenceTests(unittest.TestCase):
    def test_explicit_current_empty_is_not_failure(self):
        data = {"ok": True, "items": 0, "fetched": 1, "errors": 0,
                "may_be_empty": False, "verified_empty_evidence": True}
        self.assertEqual(source_status(data), "empty")
        self.assertFalse(_source_failed(data))
        self.assertEqual(source_error_count({"board:vatt": data}), 0)
        exported = public_source_stats({"board:vatt": data})["board:vatt"]
        self.assertIs(exported["verified_empty_evidence"], True)
        self.assertEqual(exported["status"], "empty")

    def test_only_successful_boolean_evidence_can_prove_empty(self):
        data = {"ok": True, "items": 0, "fetched": 1, "errors": 0,
                "may_be_empty": False}
        for change in (
            {}, {"verified_empty_evidence": "true"}, {"verified_empty_evidence": 1},
            {"verified_empty_evidence": True, "ok": False},
            {"verified_empty_evidence": True, "errors": 1},
        ):
            with self.subTest(change=change):
                observation = {**data, **change}
                self.assertEqual(source_status(observation), "failed")
                self.assertTrue(_source_failed(observation))

    def test_nonempty_and_skipped_status_precedence(self):
        data = {"ok": True, "items": 0, "fetched": 1, "errors": 0,
                "may_be_empty": False, "verified_empty_evidence": True}
        self.assertEqual(source_status({**data, "skipped": True}), "skipped")
        self.assertEqual(source_status({**data, "items": 1}), "successful")
        self.assertEqual(source_status({**data, "items": 1, "errors": 1}), "partial")
