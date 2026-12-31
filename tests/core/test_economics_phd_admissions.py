"""Contract and offline regression tests for official Economics PhD admissions monitoring."""
from __future__ import annotations

import json
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

from tools.update_phd_admissions import (
    collect_official_deadline,
    eligible_for_check,
    refresh,
    validate_catalogues,
)

ROOT = Path(__file__).resolve().parents[2]


class EconomicsPhDAdmissionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seeds = json.loads(
            (ROOT / "config/phd_admissions_seeds.json").read_text(encoding="utf-8")
        )
        cls.public = json.loads(
            (ROOT / "docs/data/phd_admissions.json").read_text(encoding="utf-8")
        )

    def test_expanded_official_programme_leads_preserved(self):
        self.assertGreaterEqual(len(self.seeds["programmes"]), 450)
        self.assertEqual(len(self.public["programmes"]), len(self.seeds["programmes"]))
        validate_catalogues(self.seeds, self.public)
        keys = [(p["institution"].casefold(), p["country_code"])
                for p in self.seeds["programmes"]]
        self.assertEqual(len(keys), len(set(keys)))
        for entry in self.seeds["programmes"]:
            with self.subTest(programme=entry["institution"]):
                url = urlparse(entry["official_programme_url"])
                self.assertIn(url.scheme, ("https", "http"))
                self.assertTrue(url.netloc)
                self.assertNotIn("deadline", entry)
                self.assertNotIn("deadline_guidance", entry)

    def test_missing_kuleuven_and_wrong_tilburg_masters_lead_corrected(self):
        seeds = {row["institution"]: row for row in self.seeds["programmes"]}
        observations = {row["institution"]: row for row in self.public["programmes"]}
        self.assertEqual(seeds["KU Leuven"]["country_code"], "BE")
        self.assertEqual(
            seeds["KU Leuven"]["official_programme_url"],
            "https://feb.kuleuven.be/research/economics/PHD/phdcall",
        )
        self.assertIn(
            "/graduate-school/phd-economics/admission",
            seeds["Tilburg University"]["official_programme_url"],
        )
        self.assertNotIn(
            "/education/masters",
            seeds["Tilburg University"]["official_programme_url"],
        )
        self.assertEqual(seeds["University of Padua"]["country_code"], "IT")
        self.assertIn("/phd-calls-and-admissions",
                      seeds["University of Padua"]["official_programme_url"])
        # Subsequent scheduled checks may legitimately change the initial
        # unverified status.  Never require a frozen status in regression tests.
        for institution in ("KU Leuven", "University of Padua", "Tilburg University"):
            row = observations[institution]
            self.assertEqual(
                row["official_programme_url"],
                seeds[institution]["official_programme_url"],
            )
            if row["status"] == "verified":
                for field in ("deadline_iso", "checked_at", "evidence_url", "evidence_excerpt"):
                    self.assertTrue(row[field], (institution, field))
            else:
                self.assertIsNone(row["deadline_iso"])

    def test_upstream_is_only_a_lead_not_deadline_authority(self):
        self.assertEqual(self.seeds["source"]["license"], "MIT")
        self.assertEqual(self.seeds["source"]["upstream_commit"],
                         "49604886769441a11c1e79ab7d1fab68ba5b3d36")
        self.assertEqual(self.public["kind"], "economics_phd_admissions_observations")
        self.assertEqual(self.public["scope"], "official_programme_sources_only")
        self.assertIs(self.public["source"]["deadline_values_reused"], False)
        for entry in self.public["programmes"]:
            self.assertNotIn("deadline_guidance", entry)
            self.assertNotIn("published", entry)
            if entry["status"] != "verified":
                self.assertIsNone(entry["deadline_iso"])
            if entry["status"] == "verified":
                self.assertTrue(entry["evidence_url"])
                self.assertTrue(entry["evidence_excerpt"])
                self.assertTrue(entry["checked_at"])

    def test_ambiguous_or_yearless_deadlines_are_never_verified(self):
        now = datetime(2026, 11, 19, tzinfo=UTC)
        samples = [
            "PhD in Economics Application deadline: 15 December.",
            "PhD in Economics: Rolling admissions.",
            "Economics PhD deadline: 1 December 2026; domestic deadline: 15 January 2027.",
            "Statistics PhD deadline: December 20, 2026. Economics is also offered here.",
            "Economics PhD deadline was December 1, 2025.",
        ]
        for html in samples:
            with self.subTest(html=html):
                status, date, excerpt = collect_official_deadline(html, now=now)
                self.assertNotEqual(status, "verified")
                self.assertIsNone(date)

    def test_explicit_current_year_deadline_has_source_context(self):
        now = datetime(2026, 11, 19, tzinfo=UTC)
        cases = [
            ("<h1>Economics PhD admission</h1>"
             "<p>Applications deadline: December 15, 2026.</p>", "2026-12-15"),
            ("<p>Economics doctoral applications deadline: 10 January 2027.</p>",
             "2027-01-10"),
        ]
        for html, expected in cases:
            with self.subTest(html=html):
                status, date, excerpt = collect_official_deadline(html, now=now)
                self.assertEqual(status, "verified")
                self.assertEqual(date, expected)
                self.assertIn("deadline", excerpt.lower())

    def test_official_admissions_period_uses_closing_not_open_or_documents(self):
        now = datetime(2026, 11, 19, tzinfo=UTC)
        university_html = """
            <h1>Aalto Doctoral Programme in Business, Economics and Finance</h1>
            <h2>Application instructions 2027</h2>
            <p>Admission schedule 2027: Application period opens on
            8 December 2026 at 09:00 (UTC+2) and closes on
            5 January 2027 at 23:59 (UTC+2).</p>
            <p>After submitting your application by the deadline on
            5 January 2027, attach electronic application documents
            before the document deadline on 12 January 2027.</p>
            <p>Admission decisions are published 19 February 2027.</p>
        """
        status, deadline, evidence = collect_official_deadline(
            university_html, now=now
        )
        self.assertEqual(status, "verified")
        self.assertEqual(deadline, "2027-01-05")
        self.assertIn("5 January 2027", evidence)

    def test_official_applicant_categories_cannot_be_silently_collapsed(self):
        now = datetime(2026, 11, 19, tzinfo=UTC)
        university_html = """
            <h1>PhD in Economics admissions</h1>
            <p>International application deadline: 15 December 2026.</p>
            <p>Domestic application deadline: 10 January 2027.</p>
        """
        status, deadline, evidence = collect_official_deadline(
            university_html, now=now
        )
        self.assertEqual(status, "ambiguous_deadline")
        self.assertIsNone(deadline)
        self.assertIsNone(evidence)

    def test_official_document_only_date_is_not_application_deadline(self):
        now = datetime(2026, 11, 19, tzinfo=UTC)
        university_html = """
            <h1>Economics PhD admissions</h1>
            <p>The supporting document deadline is 12 January 2027.</p>
            <p>Application closing date: please refer to the portal.</p>
        """
        status, deadline, _ = collect_official_deadline(
            university_html, now=now
        )
        self.assertNotEqual(status, "verified")
        self.assertIsNone(deadline)

    def test_official_long_form_programme_deadline_is_not_dropped(self):
        """Institutional pages often put programme + intake between label and date."""
        now = datetime(2026, 11, 19, tzinfo=UTC)
        institutional_html = """
          <h1>Application</h1>
          <p>The application deadline to the Berlin School of Economics
          PhD Program for the autumn 2027 intake is January 15, 2027.</p>
          <p>An information session will take place on December 2, 2026.</p>
          <p>Interviews will take place on March 3, 2027.</p>
          <p>Recommendation letters must reach the school by January 19, 2027.</p>
        """
        status, deadline, evidence = collect_official_deadline(
            institutional_html, now=now
        )
        self.assertEqual(status, "verified")
        self.assertEqual(deadline, "2027-01-15")
        self.assertIn("January 15, 2027", evidence)

    def test_applicant_document_or_interview_date_is_not_mistaken_for_application(self):
        now = datetime(2026, 11, 19, tzinfo=UTC)
        institutional_html = """
          <h1>Application</h1>
          <p>The supporting-document deadline to Berlin School of Economics
          PhD Program for autumn 2027 intake is January 19, 2027.</p>
          <p>The interview date to Berlin School of Economics PhD Program
          is March 3, 2027.</p>
        """
        status, deadline, evidence = collect_official_deadline(
            institutional_html, now=now
        )
        self.assertNotEqual(status, "verified")
        self.assertIsNone(deadline)
        self.assertIsNone(evidence)

    def test_checks_multiple_times_daily_without_rechecking_fresh_sources(self):
        workflow = (ROOT / ".github/workflows/phd-admissions-refresh.yml").read_text(
            encoding="utf-8"
        )
        schedules = [line for line in workflow.splitlines() if line.strip().startswith(
            '- cron:'
        )]
        self.assertEqual(len(schedules), 4, schedules)
        self.assertTrue(all('17' in entry for entry in schedules))
        now = datetime(2026, 11, 19, tzinfo=UTC)

        def fetch(_url: str, *, now: datetime) -> dict:
            return {"status": "no_explicit_deadline"}

        first = refresh(self.seeds, self.public, now=now, batch_size=25, fetcher=fetch)
        later = refresh(self.seeds, first, now=now + timedelta(hours=6),
                        batch_size=25, fetcher=fetch)
        first_ids = {
            index for index, row in enumerate(first["programmes"])
            if row["checked_at"] == now.isoformat().replace("+00:00", "Z")
        }
        second_ids = {
            index for index, row in enumerate(later["programmes"])
            if row["checked_at"] == (now + timedelta(hours=6)).isoformat().replace(
                "+00:00", "Z"
            )
        }
        self.assertEqual(len(first_ids), 25)
        self.assertEqual(len(second_ids), 25)
        self.assertFalse(first_ids & second_ids)

    def test_stale_verified_evidence_is_not_current(self):
        now = datetime(2026, 11, 19, tzinfo=UTC)
        self.assertTrue(eligible_for_check(
            {"status": "verified", "checked_at": "2026-10-25T00:00:00Z"}, now=now
        ))
        self.assertFalse(eligible_for_check(
            {"status": "verified", "checked_at": "2026-11-18T00:00:00Z"}, now=now
        ))

    def test_missed_daily_workflows_do_not_skip_never_checked_programmes(self):
        now = datetime(2026, 11, 19, tzinfo=UTC)
        # This test proves scheduler fairness, not the number of programmes
        # already checked by live cron. The committed observations evolve
        # daily and must not make the test fail once enough have been checked.
        unchecked = json.loads(json.dumps(self.public))
        for row in unchecked["programmes"]:
            row.update(status="unverified", checked_at=None, deadline_iso=None,
                       evidence_url=None, evidence_excerpt=None,
                       official_details={}, investigated_urls=[])
        validate_catalogues(self.seeds, unchecked)
        def fetch(_url: str, *, now: datetime) -> dict:
            return {"status": "no_explicit_deadline"}
        first = refresh(self.seeds, unchecked, now=now, batch_size=25,
                        fetcher=fetch)
        baseline_checked = {
            i for i, item in enumerate(unchecked["programmes"])
            if item["checked_at"] is not None
        }
        first_checked = {
            i for i, item in enumerate(first["programmes"])
            if i not in baseline_checked and item["checked_at"] is not None
        }
        self.assertEqual(len(first_checked), 25)
        # GitHub may drop schedules for days. Never revisit previously checked
        # sources ahead of the unvisited programme leads.
        later = refresh(self.seeds, first, now=now + timedelta(days=11),
                        batch_size=25, fetcher=fetch)
        newly_checked = {
            i for i, item in enumerate(later["programmes"])
            if i not in baseline_checked and i not in first_checked
            and item["checked_at"] is not None
        }
        self.assertEqual(len(newly_checked), 25)
        self.assertTrue(all(
            later["programmes"][i]["checked_at"] ==
            first["programmes"][i]["checked_at"]
            for i in first_checked
        ))

    def test_expired_observation_is_withdrawn_without_waiting_for_manual_approval(self):
        now = datetime(2027, 1, 5, tzinfo=UTC)
        old = json.loads(json.dumps(self.public))
        index = 0
        old["programmes"][index].update(
            status="verified", checked_at="2026-12-01T03:17:00Z",
            deadline_iso="2026-12-15",
            evidence_url=old["programmes"][index]["official_programme_url"],
            evidence_excerpt="Economics PhD applications deadline 15 December 2026",
            official_details={}, investigated_urls=[],
        )
        validate_catalogues(self.seeds, old)
        updated = refresh(self.seeds, old, now=now, batch_size=25, selected_indices=[],
                          fetcher=lambda url, now: {"status": "no_explicit_deadline"})
        changed = updated["programmes"][index]
        self.assertEqual(changed["status"], "stale")
        self.assertIsNone(changed["deadline_iso"])
        self.assertIsNone(changed["evidence_url"])

    def test_dashboard_is_native_and_never_mixes_vacancy_feed(self):
        page = (ROOT / "docs/index.html").read_text(encoding="utf-8")
        for text in (
            'href="#phd-admissions"', 'id="phd-admissions"',
            'data/phd_admissions.json', 'id="phd-admissions-search"',
            'id="phd-admissions-country"', 'id="phd-admissions-more"',
            "Date unconfirmed", "Admission details",
            "licenses/econ-grad-app-deadlines-MIT.txt",
        ):
            self.assertIn(text, page)
        self.assertIn("function renderAdmissions()", page)
        self.assertNotIn("listings = listings.concat(admissions", page)

    def test_daily_refresh_is_automatic_but_not_broadcasting(self):
        workflow = (ROOT / ".github/workflows/phd-admissions-refresh.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("schedule:", workflow)
        self.assertIn("tools/update_phd_admissions.py", workflow)
        self.assertIn("contents: write", workflow)
        self.assertNotIn("telegram_bot_token", workflow.lower())
        self.assertNotIn("predoc-pipeline", workflow.lower())
        pages = (ROOT / ".github/workflows/pages.yml").read_text(encoding="utf-8")
        self.assertIn("phd-admissions-refresh", pages)
        self.assertIn("phd_admissions.json", pages)
        self.assertIn("econ-grad-app-deadlines-MIT.txt", pages)

    def test_recovery_runs_only_after_trusted_main_scheduled_sync(self):
        workflow = (ROOT / ".github/workflows/phd-admissions-refresh.yml").read_text(
            encoding="utf-8"
        )
        # A missed GitHub cron must not permanently strand new institutions.
        self.assertIn("workflow_run:", workflow)
        self.assertIn('workflows: ["telegram-sync"]', workflow)
        self.assertIn("types: [completed]", workflow)
        self.assertIn("github.event.workflow_run.head_repository.full_name", workflow)
        self.assertIn("github.event.workflow_run.head_branch == 'main'", workflow)
        self.assertIn("github.event.workflow_run.event == 'schedule'", workflow)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", workflow)
        self.assertIn("github.event.workflow_run.name == 'telegram-sync'", workflow)
        self.assertIn("github.event_name == 'workflow_run'", workflow)
        self.assertIn("cancel-in-progress: false", workflow)
        self.assertNotIn("actions: write", workflow)
        self.assertNotIn("TELEGRAM_BOT_TOKEN", workflow)
        self.assertNotIn("GH_TOKEN", workflow)

    def test_parser_change_rechecks_readable_negative_without_retrying_blocked(self):
        now = datetime(2026, 11, 19, tzinfo=UTC)
        sample = json.loads(json.dumps(self.public))
        recent = (now - timedelta(hours=1)).isoformat().replace("+00:00", "Z")
        # This case isolates parser rechecks when there are no newly
        # adopted leads. A separate regression tests the higher-priority
        # never-checked programmes on a trusted source update.
        for row in sample["programmes"]:
            row.update(
                status="no_explicit_deadline", checked_at=recent,
                deadline_iso=None, evidence_url=None, evidence_excerpt=None,
                official_details={}, investigated_urls=[],
                extractor_revision="old-fixture-extractor",
            )
        readable = sample["programmes"][0]
        blocked = sample["programmes"][1]
        readable.update(status="no_explicit_deadline", checked_at=recent)
        blocked.update(status="robots_disallowed", checked_at=recent)
        seen = []

        def fetch(url: str, *, now: datetime) -> dict:
            seen.append(url)
            return {"status": "no_explicit_deadline"}

        refreshed = refresh(
            self.seeds, sample, now=now, batch_size=25, fetcher=fetch,
            recheck_no_explicit=True,
        )
        self.assertEqual(len(seen), 25)
        self.assertIn(readable["official_programme_url"], seen)
        self.assertNotIn(blocked["official_programme_url"], seen)
        self.assertEqual(
            refreshed["programmes"][0]["checked_at"],
            now.isoformat().replace("+00:00", "Z"),
        )
        self.assertEqual(refreshed["programmes"][1]["checked_at"], recent)

        workflow = (ROOT / ".github/workflows/phd-admissions-refresh.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("--recheck-no-explicit", workflow)
        self.assertIn("github.event_name", workflow)

    def test_source_facts_fail_validation_when_unattributed_or_external(self):
        corrupted = json.loads(json.dumps(self.public))
        row = corrupted["programmes"][0]
        row["investigated_urls"] = [row["official_programme_url"]]
        row["official_details"] = {
            "tuition": {
                "value": "No tuition fees",
                "evidence_url": "https://admissions-aggregator.example/fees",
                "evidence_excerpt": "No tuition fees",
                "checked_at": row["checked_at"],
            },
        }
        with self.assertRaises(ValueError):
            validate_catalogues(self.seeds, corrupted)

    def test_trusted_source_update_enriches_existing_verified_admissions(self):
        now = datetime(2026, 11, 19, 12, 0, tzinfo=UTC)
        # Explicitly remove the extracted details from a local fixture.
        # This regression must survive real catalogue enrichment over time.
        sample = json.loads(json.dumps(self.public))
        verified = [
            row for row in sample["programmes"]
            if row["status"] == "verified"
        ]
        self.assertTrue(verified)
        for row in verified:
            row["official_details"] = {}
            row["extractor_revision"] = "old-fixture-extractor"
        urls = {row["official_programme_url"] for row in verified}
        checked = []

        def fetch(url: str, *, now: datetime) -> dict:
            checked.append(url)
            if url in urls:
                old = next(
                    row for row in verified
                    if row["official_programme_url"] == url
                )
                return {
                    "status": "verified",
                    "deadline_iso": old["deadline_iso"],
                    "evidence_url": old["evidence_url"],
                    "evidence_excerpt": old["evidence_excerpt"],
                    "official_details": {
                        "tuition": {
                            "value": "No tuition fees",
                            "evidence_url": old["evidence_url"],
                            "evidence_excerpt": "Official university: no tuition fees",
                            "checked_at": now.isoformat().replace("+00:00", "Z"),
                        },
                    },
                    "investigated_urls": [old["evidence_url"]],
                }
            return {"status": "no_explicit_deadline"}

        # Newly repaired official links take priority over detail refreshes.
        # Preserve a verified-maintenance allowance while giving readable
        # missing deadlines the rest of the bounded batch.
        batch_size = 40
        new_links = sum(
            row["status"] == "unverified" and row["checked_at"] is None
            for row in sample["programmes"]
        )
        result = refresh(
            self.seeds, sample, now=now, batch_size=batch_size,
            fetcher=fetch, recheck_no_explicit=True,
        )
        enriched = urls.intersection(checked)
        readable_count = sum(
            row["status"] in {"no_explicit_deadline", "ambiguous_deadline"}
            and row["checked_at"] is not None for row in sample["programmes"]
        )
        remaining = max(0, batch_size - new_links)
        reserve = max(1, remaining // 4) if remaining >= 2 else 0
        expected = min(len(urls), max(reserve, remaining - readable_count))
        self.assertEqual(len(enriched), expected)
        for row in result["programmes"]:
            if row["official_programme_url"] in enriched:
                self.assertEqual(row["official_details"]["tuition"]["value"],
                                 "No tuition fees")

    def test_trusted_extractor_upgrade_rechecks_verified_with_existing_old_details(self):
        now = datetime(2026, 11, 19, 13, 0, tzinfo=UTC)
        original = json.loads(json.dumps(self.public))
        old_check = (now - timedelta(days=1)).isoformat().replace("+00:00", "Z")
        # Keep the complete seed inventory, but control every observation's
        # state so a growing live verified count cannot consume this batch.
        for row in original["programmes"]:
            row.update(
                status="no_explicit_deadline", checked_at=old_check,
                deadline_iso=None, evidence_url=None, evidence_excerpt=None,
                official_details={}, investigated_urls=[],
                extractor_revision="old-fixture-extractor",
            )
        # Put the two verified records at the end of the inventory. They must
        # still receive a maintenance slot alongside readable negative observations.
        earlier = original["programmes"][-2:]
        for row in earlier:
            evidence_url = row["official_programme_url"]
            row.update(
                status="verified", deadline_iso="2027-01-15",
                evidence_url=evidence_url,
                evidence_excerpt="Economics PhD application deadline: January 15, 2027.",
                investigated_urls=[evidence_url],
                official_details={
                    "tuition": {
                        "value": "No tuition fees",
                        "evidence_url": evidence_url,
                        "evidence_excerpt": "Official university: no tuition fees",
                        "checked_at": old_check,
                    },
                },
            )
            self.assertFalse(eligible_for_check(row, now=now))
        validate_catalogues(self.seeds, original)
        expected = {row["official_programme_url"] for row in earlier}
        checked = []

        def fetch(url: str, *, now: datetime) -> dict:
            checked.append(url)
            if url in expected:
                old = next(row for row in earlier if row["official_programme_url"] == url)
                return {
                    "status": "verified", "deadline_iso": old["deadline_iso"],
                    "evidence_url": old["evidence_url"],
                    "evidence_excerpt": old["evidence_excerpt"],
                    "official_details": {},
                    "investigated_urls": [old["evidence_url"]],
                }
            return {"status": "no_explicit_deadline"}

        refreshed = refresh(
            self.seeds, original, now=now, batch_size=25,
            fetcher=fetch, recheck_no_explicit=True,
        )
        self.assertEqual(len(checked), 25)
        self.assertEqual(set(checked), expected | {
            row["official_programme_url"] for row in original["programmes"][:23]
        })
        self.assertEqual(len(refreshed["programmes"]), len(self.seeds["programmes"]))
        stamp = now.isoformat().replace("+00:00", "Z")
        self.assertEqual(sum(row["checked_at"] == stamp
                             for row in refreshed["programmes"]), 25)
        for row in refreshed["programmes"]:
            if row["official_programme_url"] in expected:
                self.assertFalse(row["official_details"])
                self.assertEqual(row["status"], "verified")
                self.assertEqual(row["checked_at"], stamp)

    def test_large_verified_cohort_cannot_starve_readable_deadline_recovery(self):
        now = datetime(2026, 11, 28, 18, 0, tzinfo=UTC)
        catalogue = json.loads(json.dumps(self.public))
        recent = (now - timedelta(hours=1)).isoformat().replace("+00:00", "Z")
        for i, row in enumerate(catalogue["programmes"]):
            row.update(
                status="robots_unavailable", checked_at=recent,
                deadline_iso=None, evidence_url=None, evidence_excerpt=None,
                official_details={}, investigated_urls=[],
                extractor_revision="old-fixture",
            )
            if i < 60:
                row.update(
                    status="verified", deadline_iso="2027-01-15",
                    evidence_url=row["official_programme_url"],
                    evidence_excerpt="Economics PhD application deadline: January 15, 2027.",
                )
            elif i < 120:
                row.update(status="no_explicit_deadline")
        verified = {row["official_programme_url"] for row in catalogue["programmes"][:60]}
        readable = {row["official_programme_url"] for row in catalogue["programmes"][60:120]}
        checked = []

        def fetch(url, *, now):
            checked.append(url)
            if url in verified:
                return {
                    "status": "verified", "deadline_iso": "2027-01-15",
                    "evidence_url": url,
                    "evidence_excerpt": "Economics PhD application deadline: January 15, 2027.",
                }
            return {"status": "no_explicit_deadline"}

        updated = refresh(
            self.seeds, catalogue, now=now, batch_size=25, fetcher=fetch,
            recheck_no_explicit=True,
        )
        self.assertEqual(len(set(checked)), 25)
        self.assertEqual(len(set(checked) & verified), 6)
        self.assertEqual(len(set(checked) & readable), 19)
        self.assertEqual(sum(row["status"] == "verified" for row in updated["programmes"]), 60)
        self.assertTrue(set(checked) <= verified | readable)

        checked.clear()
        refresh(
            self.seeds, updated, now=now + timedelta(hours=1),
            batch_size=25, fetcher=fetch, recheck_no_explicit=True,
        )
        # A subsequent push should prefer old-revision sources to sources
        # already rechecked with the current extractor.
        first_stamp = now.isoformat().replace("+00:00", "Z")
        first_urls = {row["official_programme_url"] for row in updated["programmes"]
                      if row["checked_at"] == first_stamp}
        self.assertEqual(len(set(checked)), 25)
        self.assertFalse(set(checked) & first_urls)

    def test_single_slot_push_prefers_readable_missing_deadline(self):
        now = datetime(2026, 11, 28, 18, 0, tzinfo=UTC)
        catalogue = json.loads(json.dumps(self.public))
        recent = (now - timedelta(hours=1)).isoformat().replace("+00:00", "Z")
        for row in catalogue["programmes"]:
            row.update(
                status="robots_disallowed", checked_at=recent,
                deadline_iso=None, evidence_url=None, evidence_excerpt=None,
                official_details={}, investigated_urls=[], extractor_revision="old-fixture",
            )
        verified, readable = catalogue["programmes"][:2]
        verified.update(
            status="verified", deadline_iso="2027-01-15",
            evidence_url=verified["official_programme_url"],
            evidence_excerpt="Economics PhD application deadline: January 15, 2027.",
        )
        readable.update(status="no_explicit_deadline")
        checked = []

        def fetch(url, *, now):
            checked.append(url)
            return {"status": "no_explicit_deadline"}

        refresh(self.seeds, catalogue, now=now, batch_size=1,
                recheck_no_explicit=True, fetcher=fetch)
        self.assertEqual(checked, [readable["official_programme_url"]])

    def test_initial_source_changes_bootstrap_without_refresh_commit_loop(self):
        workflow = (ROOT / ".github/workflows/phd-admissions-refresh.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("  push:", workflow)
        self.assertIn("branches: [main]", workflow)
        self.assertIn('"tools/update_phd_admissions.py"', workflow)
        self.assertIn('"config/phd_admissions_seeds.json"', workflow)
        self.assertNotIn('"docs/data/phd_admissions.json"', workflow)

    def test_mit_license_and_official_only_policy_documented(self):
        notice = (ROOT / "docs/licenses/econ-grad-app-deadlines-MIT.txt").read_text(
            encoding="utf-8"
        )
        self.assertIn("Copyright (c) 2026 Paul L. Tran", notice)
        self.assertIn("The above copyright notice and this permission notice", notice)
        self.assertIn("THE SOFTWARE IS PROVIDED", notice)
        docs = (ROOT / "docs/ECON_PHD_ADMISSIONS.md").read_text(encoding="utf-8")
        self.assertIn("official", docs.lower())
        self.assertIn("not", docs.lower())


if __name__ == "__main__":
    unittest.main()
