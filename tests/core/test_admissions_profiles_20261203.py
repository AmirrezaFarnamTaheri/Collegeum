"""Scoped public admissions intelligence keeps dates and exceptions distinct."""
from __future__ import annotations

import copy
import unittest
from datetime import UTC, datetime

from predoc_pipeline.core.admissions_intelligence import (
    resolve_claim,
    validate_community_reports,
    validate_profile,
)
from tools.phd_admissions_profiles import refresh_profile
from tools.update_phd_admissions import investigate_official_pages

NOW = datetime(2026, 12, 3, 18, tzinfo=UTC)
URL = "https://example.de/economics-phd"


def evidence(excerpt="Public programme admissions requirements."):
    return {"url": URL, "excerpt": excerpt, "checked_at": "2026-12-03T17:00:00Z",
            "kind": "official_public"}


def claim(field, value, scope=None):
    return {"field": field, "value": value, "label": value,
            "scope": scope or {}, "evidence": evidence()}


def row(claims=None):
    return {"institution": "Example", "country_code": "DE", "programme_id": "example-phd",
            "official_programme_url": URL,
            "admissions_profile": {"version": 1, "programme_type": "phd",
                                   "claims": claims or [], "deadlines": [],
                                   "partners": [], "application_routes": []}}


class ProfileTests(unittest.TestCase):
    def investigate(self, html):
        return investigate_official_pages(
            URL, now=NOW, fetch_html=lambda url: (html, url),
            robots_allowed=lambda url: True, max_pages=1,
        )

    def test_priority_final_and_reference_dates_keep_their_roles(self):
        result = self.investigate("""<h1>Economics PhD</h1>
        <p>Priority application deadline: January 15, 2027.</p>
        <p>Final application deadline: March 15, 2027.</p>
        <p>Reference letters must be submitted by March 20, 2027.</p>""")
        profile = result.get("admissions_profile", {})
        dates = {(item["kind"], item["date"]) for item in profile.get("deadlines", [])}
        self.assertIn(("priority", "2027-01-15"), dates)
        self.assertIn(("application", "2027-03-15"), dates)
        self.assertIn(("reference", "2027-03-20"), dates)
        self.assertEqual(result["deadline_iso"], "2027-01-15")

    def test_country_specific_priority_date_is_not_promoted_to_general_deadline(self):
        result = self.investigate("""<h1>Economics PhD</h1>
        <p>Iranian applicants: priority application deadline: January 15, 2027.</p>
        <p>Final application deadline: March 15, 2027.</p>""")
        self.assertNotEqual(result["status"], "verified")
        self.assertIsNone(result["deadline_iso"])

    def test_refresh_never_restamps_unvisited_partner_evidence(self):
        previous = row([claim("funding.amount", "old amount")])["admissions_profile"]
        previous["claims"][0]["evidence"]["checked_at"] = "2026-10-01T00:00:00Z"
        current = row([claim("tests.gre", "optional")])["admissions_profile"]
        refreshed = refresh_profile(previous, current)
        updated = {**row(), "admissions_profile": refreshed}
        self.assertIsNone(resolve_claim(updated, "funding.amount", context={}, now=NOW))
        self.assertIsNotNone(resolve_claim(updated, "tests.gre", context={}, now=NOW))

    def test_test_requirements_are_local_to_each_named_test_clause(self):
        cases = [
            ("GRE is optional. IELTS scores are required.",
             {"tests.gre": "optional", "tests.english": "required"}),
            ("GRE scores are required. GMAT scores are not required.",
             {"tests.gre": "required", "tests.gmat": "not_required"}),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                result = self.investigate(f"<h1>Economics PhD</h1><p>{text}</p>")
                claims = result["admissions_profile"]["claims"]
                values = {c["field"]: c["value"] for c in claims}
                for field, value in expected.items():
                    self.assertEqual(values.get(field), value)

    def test_other_applicant_qualifiers_never_become_unscoped_test_policy(self):
        for text in ("For German applicants, GRE scores are not required.",
                     "GRE scores are required for non-EU applicants."):
            with self.subTest(text=text):
                result = self.investigate(f"<h1>Economics PhD</h1><p>{text}</p>")
                claims = result["admissions_profile"]["claims"]
                self.assertTrue(claims)
                self.assertTrue(all(c["scope"] for c in claims))

    def test_other_programme_section_cannot_supply_economics_requirements(self):
        result = self.investigate("""<h1>Economics PhD</h1>
        <p>GRE scores are optional.</p><h2>MBA admissions</h2>
        <p>GMAT scores are required for MBA applicants.</p>""")
        fields = {c["field"] for c in result["admissions_profile"]["claims"]}
        self.assertIn("tests.gre", fields)
        self.assertNotIn("tests.gmat", fields)

    def test_negated_funding_does_not_assert_available_support(self):
        for text in ("No scholarship is available.",
                     "The university does not offer a salary or stipend."):
            with self.subTest(text=text):
                result = self.investigate(f"<h1>Economics PhD</h1><p>{text}</p>")
                self.assertFalse(any(c["field"].startswith("funding.")
                                     for c in result["admissions_profile"]["claims"]))

    def test_successful_recheck_withdraws_old_exception_and_preserves_unvisited_partner(self):
        old = row([claim("tests.gre.exemption", "not_required", {"intake": "2027"}),
                   claim("funding.amount", "EUR 1,650")])["admissions_profile"]
        partner_url = "https://partner.de/funding"
        old["claims"][1]["evidence"]["url"] = partner_url
        current = row([claim("tests.gre", "required")])["admissions_profile"]
        result = refresh_profile(old, current, checked_urls=[URL])
        self.assertFalse(any(c["field"] == "tests.gre.exemption" for c in result["claims"]))
        funding = [c for c in result["claims"] if c["field"] == "funding.amount"]
        self.assertEqual(funding, [old["claims"][1]])

    def test_generic_recheck_preserves_manually_reviewed_structure_without_restamping(self):
        old = row([claim("programme.locations", "Two host institutions")])["admissions_profile"]
        old["claims"][0]["evidence"]["review_method"] = "manual"
        old["partners"] = [{
            "name": "Example University", "role": "degree_awarding", "country_code": "DE",
            "evidence": {**evidence(), "review_method": "manual"},
        }]
        old["application_routes"] = [{
            "id": "form-a", "name": "First application form", "url": URL,
            "dependencies": [], "evidence": {**evidence(), "review_method": "manual"},
        }, {
            "id": "form-b", "name": "Dependent application form", "url": URL,
            "dependencies": ["form-a"], "evidence": {**evidence(), "review_method": "manual"},
        }]
        original = copy.deepcopy(old)
        result = refresh_profile(old, row()["admissions_profile"], checked_urls=[URL])
        self.assertEqual(result, original)
        self.assertEqual(old, original)
        validate_profile({**row(), "admissions_profile": result})
        self.assertIsNone(resolve_claim(
            {**row(), "admissions_profile": result}, "programme.locations",
            context={}, now=datetime(2026, 12, 19, tzinfo=UTC),
        ))

    def test_automatic_recheck_does_not_keep_withdrawn_manual_waiver_or_conflicting_fact(self):
        old = row([
            claim("tests.gre.exemption", "not_required", {"intake": "2027"}),
            claim("funding.amount", "Old amount"),
        ])["admissions_profile"]
        for item in old["claims"]:
            item["evidence"]["review_method"] = "manual"
        current = row([claim("tests.gre", "required"),
                       claim("funding.amount", "New amount")])["admissions_profile"]
        result = refresh_profile(old, current, checked_urls=[URL])
        self.assertEqual(result["claims"], current["claims"])

    def test_evidence_method_is_explicit_and_bounded(self):
        item = row([claim("programme.locations", "Two hosts")])
        item["admissions_profile"]["claims"][0]["evidence"]["review_method"] = "manual"
        validate_profile(item)
        item["admissions_profile"]["claims"][0]["evidence"]["review_method"] = "unknown"
        with self.assertRaises(ValueError):
            validate_profile(item)

    def test_optional_gre_and_conditional_english_are_not_unconditional_exemptions(self):
        result = self.investigate("""<h1>Economics PhD</h1>
        <p>GRE scores are encouraged but not required.</p>
        <p>Applicants must submit TOEFL or IELTS scores.</p>
        <p>Applicants who completed at least one year of studies at an English-speaking
        university are exempt from the English language test.</p>
        <p>Two academic letters of recommendation are required.</p>""")
        claims = result.get("admissions_profile", {}).get("claims", [])
        self.assertTrue(any(c["field"] == "tests.gre" and c["value"] == "recommended"
                            for c in claims))
        self.assertTrue(any(c["field"] == "tests.english.exemption" and c["scope"]
                            for c in claims))
        self.assertTrue(any(c["field"] == "references.count" and c["value"] == "2"
                            for c in claims))

    def test_intake_specific_funding_overrides_general_only_for_that_intake(self):
        item = row([claim("funding.amount", "old general amount"),
                    claim("funding.amount", "2027 amount", {"intake": "2027"})])
        self.assertEqual(resolve_claim(item, "funding.amount", context={"intake": "2027"},
                                       now=NOW)["value"], "2027 amount")
        self.assertEqual(resolve_claim(item, "funding.amount", context={"intake": "2026"},
                                       now=NOW)["value"], "old general amount")

    def test_applicant_exception_requires_all_explicit_conditions(self):
        scoped = row([claim("tests.gre.exemption", "not_required", {
            "intake": "2027", "round": "1", "applicant_country_codes": ["IR"],
        })])
        self.assertIsNone(resolve_claim(scoped, "tests.gre.exemption", context={}, now=NOW))
        self.assertIsNone(resolve_claim(scoped, "tests.gre.exemption", context={
            "intake": "2027", "round": "2", "applicant_country_code": "IR",
        }, now=NOW))
        self.assertIsNotNone(resolve_claim(scoped, "tests.gre.exemption", context={
            "intake": "2027", "round": "1", "applicant_country_code": "IR",
        }, now=NOW))

    def test_same_scope_contradictions_and_private_claims_are_not_resolved(self):
        item = row([claim("tests.gre", "required"), claim("tests.gre", "optional")])
        self.assertIsNone(resolve_claim(item, "tests.gre", context={}, now=NOW))
        item["admissions_profile"]["claims"][0]["evidence"]["kind"] = "individual_decision"
        with self.assertRaises(ValueError):
            validate_profile(item)

    def test_country_subset_policy_supersedes_its_broader_country_group(self):
        item = row([
            claim("tests.gre", "required"),
            claim("tests.gre", "recommended", {"applicant_country_codes": ["IR", "TR"]}),
            claim("tests.gre", "optional", {"applicant_country_codes": ["IR"]}),
        ])
        resolved = resolve_claim(item, "tests.gre", context={"applicant_country_code": "IR"},
                                 now=NOW)
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved["value"], "optional")

    def test_incomparable_conditions_do_not_hide_a_policy_conflict(self):
        item = row([
            claim("tests.gre", "not_required", {"intake": "2027", "round": "1"}),
            claim("tests.gre", "required", {"applicant_country_codes": ["IR"]}),
        ])
        self.assertIsNone(resolve_claim(item, "tests.gre", context={
            "intake": "2027", "round": "1", "applicant_country_code": "IR",
        }, now=NOW))

    def test_partner_evidence_requires_a_reviewed_seed_host(self):
        item = row([claim("funding.type", "scholarship")])
        item["admissions_profile"]["claims"][0]["evidence"]["url"] = "https://partner.hk/call"
        with self.assertRaises(ValueError):
            validate_profile(item)
        item["official_partner_urls"] = ["https://partner.hk/call"]
        validate_profile(item, copy.deepcopy(item))
        with self.assertRaises(ValueError):
            validate_profile(item, {**item, "official_partner_urls": []})

    def test_public_community_feed_requires_review_consent_and_no_identifiers(self):
        report = {"id": "report-1", "programme_id": "example-phd", "field": "tests.gre",
                  "value": "optional", "summary": "One applicant reported an individual waiver.",
                  "scope": {"intake": "2027"}, "report_kind": "individual_decision",
                  "review_status": "approved", "publication_consent": True,
                  "reviewed_at": "2026-12-03T17:00:00Z"}
        feed = {"version": 1, "kind": "reviewed_admissions_community_reports", "reports": [report]}
        validate_community_reports(feed, {"example-phd"})
        for change in ({"publication_consent": False}, {"review_status": "pending"},
                       {"email": "private@example.org"},
                       {"summary": "Applicant contact private@example.org"}):
            with self.assertRaises(ValueError):
                validate_community_reports({**feed, "reports": [{**report, **change}]},
                                           {"example-phd"})

    def test_community_scope_cannot_publish_contacts_or_application_identifiers(self):
        report = {"id": "report-1", "programme_id": "example-phd", "field": "tests.gre",
                  "value": "optional", "summary": "An applicant reported an individual waiver.",
                  "scope": {}, "report_kind": "individual_decision",
                  "review_status": "approved", "publication_consent": True,
                  "reviewed_at": "2026-12-03T17:00:00Z"}
        for field in ("applicant_group", "round", "application_route"):
            for value in ("private@example.org", "https://example.org/private-application",
                          "Call +98 912 345 6789", "Applicant number 1234567"):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    validate_community_reports({
                        "version": 1, "kind": "reviewed_admissions_community_reports",
                        "reports": [{**report, "scope": {field: value}}],
                    }, {"example-phd"})


if __name__ == "__main__":
    unittest.main()
