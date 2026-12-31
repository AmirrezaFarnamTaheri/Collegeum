"""Funding exceptions stay scoped and expire with their official baseline."""
from __future__ import annotations

import shutil
import unittest

from tests.integration.test_phd_admissions_ui import ROOT, run_admissions


def run_funding(assertions: str) -> None:
    page = (ROOT / "docs/index.html").read_text(encoding="utf-8")
    source = "// Official funding calls are not vacancies" + page.split(
        "// Official funding calls are not vacancies", 1,
    )[1].split("    fetch('data/official_phd_calls.json'", 1)[0]
    fixture = """
const formatDate = admissionsDate;
const call = {kind: 'phd_scholarship', deadline_kind: 'scholarship',
  status: 'verified', deadline_iso: '2027-03-14', checked_at: row.checked_at,
  institution: 'Institute for Employment Research', country_code: 'DE',
  title: 'GradAB Doctoral Scholarships', official_url: row.evidence_url,
  evidence_url: row.evidence_url, location_evidence_url: row.evidence_url,
  evidence_excerpt: 'Application deadline: 14 March 2027', location_evidence: 'Germany',
  deadline_exception: {eligibility_scope: 'severe_disability_certificate',
    deadline_kind: 'year_round', evidence_url: row.evidence_url,
    evidence_excerpt: 'Applicants with a certificate of severe disability ' +
      'may apply for this extra scholarship all year round.'}};
"""
    run_admissions(source + fixture + assertions)


@unittest.skipUnless(shutil.which("node"), "Node is needed for dashboard verification")
class OfficialFundingUiTests(unittest.TestCase):
    def test_scoped_year_round_exception_never_changes_regular_deadline(self):
        run_funding("""
officialCallRows = [call];
renderOfficialCalls();
const content = $('#official-calls-results').innerHTML;
assert.match(content, /Scholarship deadline: 14 Mar 2027/);
assert.match(content, /certificate of severe disability/);
assert.match(content, /all year round/);
officialCallRows = [{...call, deadline_exception: {...call.deadline_exception,
  eligibility_scope: 'all_applicants'}}];
renderOfficialCalls();
assert.doesNotMatch($('#official-calls-results').innerHTML, /all year round/);
officialCallRows = [{...call, deadline_exception: {...call.deadline_exception,
  evidence_url: 'https://other.example/policy'}}];
renderOfficialCalls();
assert.doesNotMatch($('#official-calls-results').innerHTML, /all year round/);
clock = Date.parse('2027-03-15T00:00:00Z');
officialCallRows = [{...call, checked_at: '2027-03-14T12:00:00Z'}];
renderOfficialCalls();
assert.match($('#official-calls-summary').textContent, /^0 current funding opportunities/);
assert.doesNotMatch($('#official-calls-results').innerHTML, /all year round/);
""")

    def test_open_page_removes_stale_calls_and_rejects_bad_calendar_dates(self):
        run_funding("""
officialCallRows = [{...call, checked_at: '2026-11-10T12:00:00Z'}];
renderOfficialCalls();
assert.match($('#official-calls-summary').textContent, /^1 current funding opportunity/);
clock += 1;
refreshOfficialCalls();
assert.match($('#official-calls-summary').textContent, /^0 current funding opportunities/);
assert.equal(verifiedOfficialCall({...call, deadline_iso: '2027-02-30'}), false);
assert.equal(verifiedOfficialCall({...call, checked_at: '2026-11-24'}), false);
""")


if __name__ == "__main__":
    unittest.main()
