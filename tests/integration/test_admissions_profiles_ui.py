"""Applicant-facing policy filters keep official evidence and scope together."""
from __future__ import annotations

import json
import shutil
import unittest

from tests.integration.test_phd_admissions_ui import ROOT, run_admissions

PROFILE_SETUP = """
const proof = (extra = {}) => ({kind: 'official_public', url: row.evidence_url,
  excerpt: 'Official admissions requirements', checked_at: row.checked_at, ...extra});
const claim = (field, value, scope = {}, extra = {}) => ({field, value,
  label: value, scope, evidence: proof(), ...extra});
const deadline = (date, kind = 'application', scope = {}) => ({date, kind,
  label: kind + ' deadline', scope, status: 'current',
  evidence: proof({excerpt: 'Application deadline: ' + date})});
const profiled = {...row, programme_id: 'current-economics-phd',
  programme_name: 'Economics PhD', application_route_id: 'current-direct',
  official_partner_urls: ['https://partner.edu/joint-phd'],
  admissions_profile: {version: 1, programme_type: 'phd', claims: [
    claim('tests.gre', 'required'), claim('tests.gmat', 'optional'),
    claim('tests.english', 'required'),
    claim('tests.gre.exemption', 'not_required',
      {intake: '2027', round: '1', applicant_country_codes: ['IR']},
      {label: 'Iranian citizens in the first round only'}),
    claim('funding.type', 'scholarship', {intake: '2027'}),
    claim('eligibility.degree', 'master'),
  ], deadlines: [deadline('2027-01-15', 'application', {intake: '2027', round: '1'}),
    deadline('2027-02-15', 'funding', {intake: '2027'}),
    deadline('2028-01-15', 'application', {intake: '2028', round: '1'})],
  partners: [], application_routes: []}};
"""


def run_profile(assertions: str) -> None:
    run_admissions(PROFILE_SETUP + assertions)


@unittest.skipUnless(shutil.which("node"), "Node is needed to execute dashboard functions")
class AdmissionsProfileUiTests(unittest.TestCase):
    def test_policy_precedence_uses_narrower_conditions_and_preserves_cross_scope_conflicts(self):
        run_profile("""
profiled.admissions_profile.claims = [claim('tests.gre', 'required'),
  claim('tests.gre', 'recommended', {applicant_country_codes: ['IR', 'TR']}),
  claim('tests.gre.exemption', 'not_required', {applicant_country_codes: ['IR']})];
assert.equal(admissionsResolveTest(profiled, 'tests.gre',
  {applicant_country: 'IR'}), 'not_required');
assert.equal(admissionsResolveTest(profiled, 'tests.gre',
  {applicant_country: 'TR'}), 'recommended');
profiled.admissions_profile.claims = [
  claim('tests.gre.exemption', 'not_required', {intake: '2027', round: '1'}),
  claim('tests.gre', 'required', {applicant_country_codes: ['IR']})];
assert.equal(admissionsResolveTest(profiled, 'tests.gre',
  {intake: '2027', round: '1', applicant_country: 'IR'}), null);
phdAdmissions = [profiled];
$('#phd-admissions-intake').value = '2027';
$('#phd-admissions-round').value = '1';
$('#phd-admissions-applicant-country').value = 'IR';
$('#phd-admissions-exemption').value = 'applicable';
renderAdmissions();
assert.match($('#phd-admissions-summary').textContent, /^0 programmes/);
""")

    def test_exemption_needs_every_named_scope_and_conflicts_are_not_guessed(self):
        run_profile("""
assert.equal(admissionsResolveTest(profiled, 'tests.gre', {}), 'required');
const context = {intake: '2027', round: '1', applicant_country: 'IR'};
assert.equal(admissionsResolveTest(profiled, 'tests.gre', context), 'not_required');
for (const changed of [{intake: '2028'}, {round: '2'}, {applicant_country: 'DE'},
  {intake: ''}, {round: ''}, {applicant_country: ''}]) {
  assert.equal(admissionsResolveTest(profiled, 'tests.gre', {...context, ...changed}),
    'required', JSON.stringify(changed));
}
profiled.admissions_profile.claims.push(claim('tests.gre', 'optional'));
assert.equal(admissionsResolveTest(profiled, 'tests.gre', {}), null);
""")

    def test_intake_filter_never_borrows_a_different_intakes_funding(self):
        run_profile("""
phdAdmissions = [profiled];
$('#phd-admissions-funding').value = 'scholarship';
$('#phd-admissions-intake').value = '2028';
renderAdmissions();
assert.match($('#phd-admissions-summary').textContent, /^0 programmes/);
assert.match($('#phd-admissions-results').innerHTML, /No programmes match/);
$('#phd-admissions-intake').value = '2027';
$('#phd-admissions-intake').handlers.input();
assert.match($('#phd-admissions-summary').textContent, /^1 programme/);
assert.match($('#phd-admissions-results').innerHTML, /2027-02-15/);
assert.doesNotMatch($('#phd-admissions-results').innerHTML, /2028-01-15/);
$('#phd-admissions-degree').value = 'bachelor';
renderAdmissions();
assert.match($('#phd-admissions-summary').textContent, /^0 programmes/);
""")

    def test_controls_resolve_gre_gmat_english_and_exemption_independently(self):
        run_profile("""
phdAdmissions = [profiled];
$('#phd-admissions-gre').value = 'not_required';
renderAdmissions();
assert.match($('#phd-admissions-summary').textContent, /^0 programmes/);
$('#phd-admissions-intake').value = '2027';
$('#phd-admissions-round').value = '1';
$('#phd-admissions-applicant-country').value = 'IR';
$('#phd-admissions-gmat').value = 'optional';
$('#phd-admissions-english').value = 'required';
$('#phd-admissions-exemption').value = 'applicable';
renderAdmissions();
assert.match($('#phd-admissions-summary').textContent, /^1 programme/);
assert.match($('#phd-admissions-results').innerHTML, /Iranian citizens/);
assert.match($('#phd-admissions-results').innerHTML, /2027 intake/);
assert.match($('#phd-admissions-results').innerHTML, /Round 1/);
assert.match($('#phd-admissions-results').innerHTML, /For selected application: GRE: Not required/);
$('#phd-admissions-round').value = '2';
renderAdmissions();
assert.match($('#phd-admissions-summary').textContent, /^0 programmes/);
""")

    def test_only_fresh_public_evidence_from_reviewed_hosts_can_drive_filters(self):
        run_profile("""
const good = claim('funding.type', 'scholarship');
for (const change of [
  {kind: 'private_correspondence'}, {url: 'https://example.edu.evil.test/policy'},
  {url: 'http://example.edu/policy'}, {url: 'https://user:pass@example.edu/policy'},
  {url: 'https://example.edu:444/policy'}, {excerpt: ''},
  {checked_at: '2026-11-24'}, {checked_at: '2026-11-31T12:00:00Z'},
  {checked_at: '2026-11-24T24:00:00Z'}, {checked_at: '2026-11-24T13:00:00Z'},
  {checked_at: '2026-11-01T12:00:00Z'}
]) {
  const candidate = {...profiled, admissions_profile: {...profiled.admissions_profile,
    claims: [{...good, evidence: proof(change)}]}};
  assert.equal(admissionsClaims(candidate).length, 0, JSON.stringify(change));
}
const partner = {...profiled, admissions_profile: {...profiled.admissions_profile,
  claims: [{...good, evidence: proof({url: 'https://partner.edu/funding'})}]}};
assert.equal(admissionsClaims(partner).length, 1);
partner.official_partner_urls = [];
assert.equal(admissionsClaims(partner).length, 0);
""")

    def test_joint_locations_routes_and_historical_dates_stay_distinct(self):
        run_profile(r"""
const joint = {...profiled, institution: 'Joint University', country_code: 'HK',
  deadline_iso: null, status: 'no_explicit_deadline',
  admissions_profile: {...profiled.admissions_profile, programme_type: 'joint_phd',
    claims: [], deadlines: [{...deadline('2026-02-01'), status: 'historical'}],
    partners: [{name: 'Degree University', role: 'degree_awarding', country_code: 'HK',
      evidence: proof()}, {name: 'Research Institute', role: 'host', country_code: 'DE',
      evidence: proof({url: 'https://partner.edu/joint-phd'})}],
    application_routes: [{id: 'university', name: 'University admission',
      url: 'https://example.edu/apply', dependencies: [], evidence: proof()},
      {id: 'institute', name: 'Institute application', url: 'https://partner.edu/apply',
        dependencies: ['university'], evidence: proof({url: 'https://partner.edu/joint-phd'})}]}};
phdAdmissions = [joint];
$('#phd-admissions-country').value = 'DE';
renderAdmissions();
const card = $('#phd-admissions-results').innerHTML;
assert.match($('#phd-admissions-summary').textContent, /^1 programme · 0 verified deadlines/);
assert.match(card, /Germany/);
assert.match(card, /Hong Kong/);
assert.match(card, /Historical/);
assert.match(card.replace(/<details[\s\S]*?<\/details>/g, ''), /Previous call closed/);
assert.match(card, /Degree awarding/);
assert.match(card, /Institute application/);
assert.match(card, /Requires.*University admission/);
assert.doesNotMatch(card, /class="status verified"/);
$('#phd-admissions-status').value = 'verified';
renderAdmissions();
assert.match($('#phd-admissions-summary').textContent, /^0 programmes/);
""")

    def test_programme_identity_keeps_two_tracks_and_detail_state_separate(self):
        run_profile("""
phdAdmissions = [profiled, {...profiled, programme_id: 'current-finance-phd',
  programme_name: 'Finance PhD'}];
$('#phd-admissions-search').value = 'phd';
$('#phd-admissions-results').querySelectorAll = () => [
  {dataset: {programme: 'current-finance-phd'}}];
renderAdmissions();
const card = $('#phd-admissions-results').innerHTML;
assert.match($('#phd-admissions-summary').textContent, /^2 programmes/);
assert.match(card, /Economics PhD/);
assert.match(card, /Finance PhD/);
assert.match(card, /data-programme="current-finance-phd" open>/);
assert.doesNotMatch(card, /data-programme="current-economics-phd" open>/);
""")

    def test_scoped_claims_expire_while_page_is_open(self):
        run_profile("""
profiled.admissions_profile.claims = [claim('funding.type', 'scholarship', {},
  {evidence: proof({checked_at: '2026-11-10T12:00:00Z'})})];
phdAdmissions = [profiled];
$('#phd-admissions-funding').value = 'scholarship';
renderAdmissions();
assert.match($('#phd-admissions-summary').textContent, /^1 programme/);
clock += 1;
refreshAdmissionsEvidence();
assert.match($('#phd-admissions-summary').textContent, /^0 programmes/);
""")

    def test_selected_intake_does_not_display_unscoped_legacy_funding(self):
        run_profile("""
profiled.official_details = {funding_note: {value: 'Legacy 2027 funding only',
  checked_at: row.checked_at, evidence_url: row.evidence_url,
  evidence_excerpt: 'Funding award for the 2027 intake'}};
phdAdmissions = [profiled];
$('#phd-admissions-intake').value = '2028';
renderAdmissions();
assert.match($('#phd-admissions-summary').textContent, /^1 programme/);
assert.doesNotMatch($('#phd-admissions-results').innerHTML, /Legacy 2027 funding only/);
assert.doesNotMatch($('#phd-admissions-results').innerHTML, /Scholarship/);
""")

    def test_community_reports_require_consent_and_review_and_never_change_policies(self):
        run_profile("""
const report = {id: 'report-1', programme_id: profiled.programme_id, field: 'tests.gre',
  value: 'not_required', summary: 'The applicant received an individual test waiver.',
  scope: {intake: '2027'}, report_kind: 'individual_decision',
  review_status: 'approved', publication_consent: true, reviewed_at: row.checked_at};
phdAdmissions = [profiled];
admissionsCommunityReports = [report];
renderAdmissionsCommunity();
const content = $('#admissions-community-results').innerHTML;
assert.match(content, /Individual decision/);
assert.match(content, /2027 intake/);
assert.match(content, /individual test waiver/);
assert.equal(admissionsResolveTest(profiled, 'tests.gre', {}), 'required');
for (const change of [{publication_consent: false}, {review_status: 'pending'},
  {reviewed_at: '2026-11-25T12:00:00Z'}, {email: 'private@example.test'},
  {summary: 'Contact private@example.test'}, {raw_evidence: 'Private email'}]) {
  admissionsCommunityReports = [{...report, ...change}];
  renderAdmissionsCommunity();
  assert.match($('#admissions-community-results').innerHTML,
    /No reviewed applicant experiences/, JSON.stringify(change));
}
admissionsCommunityReports = [];
renderAdmissionsCommunity();
assert.match($('#admissions-community-results').innerHTML, /No reviewed applicant experiences/);
""")

    def test_community_report_privacy_checks_cover_every_displayed_scope_label(self):
        run_profile("""
const report = {id: 'report-1', programme_id: profiled.programme_id, field: 'tests.gre',
  value: 'not_required', summary: 'An applicant received an individual test waiver.',
  scope: {intake: '2027'}, report_kind: 'individual_decision',
  review_status: 'approved', publication_consent: true, reviewed_at: row.checked_at};
phdAdmissions = [profiled];
const identifying = ['private@example.org', 'https://example.org/private-application',
  'Call +98 912 345 6789', 'Applicant number 1234567'];
for (const value of identifying) {
  for (const field of ['summary', 'value', 'applicant_group', 'round', 'application_route']) {
    const change = ['summary', 'value'].includes(field) ? {[field]: value} :
      {scope: {[field]: value}};
    admissionsCommunityReports = [{...report, ...change}];
    renderAdmissionsCommunity();
    assert.match($('#admissions-community-results').innerHTML,
      /No reviewed applicant experiences/, field + ': ' + value);
  }
}
for (const change of [{field: 'unknown.private.notes'}, {summary: 'x'.repeat(301)},
  {value: 'x'.repeat(251)}, {id: 'Invalid report id'},
  {scope: {applicant_group: 'x'.repeat(121)}}]) {
  admissionsCommunityReports = [{...report, ...change}];
  renderAdmissionsCommunity();
  assert.match($('#admissions-community-results').innerHTML,
    /No reviewed applicant experiences/, JSON.stringify(change));
}
""")

    def test_untrusted_markup_is_escaped_in_every_profile_section(self):
        run_profile(r"""
profiled.programme_name = '<script>programme()</script>';
profiled.admissions_profile.claims.push(claim('funding.amount', '<img src=x onerror=unsafe()>',
  {}, {label: '<script>label()</script>'}));
profiled.admissions_profile.application_routes = [{id: 'bad', name: 'Unsafe link',
  url: 'javascript:unsafe()', dependencies: [], evidence: proof()}];
phdAdmissions = [profiled];
renderAdmissions();
const card = $('#phd-admissions-results').innerHTML;
assert.match(card, /&lt;script&gt;programme\(\)&lt;\/script&gt;/);
assert.match(card, /&lt;img src=x onerror=unsafe\(\)&gt;/);
assert.doesNotMatch(card, /<script>|<img|javascript:|Unsafe link/);
""")

    def test_production_funding_is_not_carried_to_another_intake(self):
        public = json.loads((ROOT / "docs/data/phd_admissions.json").read_text(encoding="utf-8"))
        run_admissions("phdAdmissions = " + json.dumps(public["programmes"]) + ";\n" + """
const scoped = phdAdmissions.filter(programme => programme.admissions_profile?.claims?.some(
  item => item.field === 'funding.type' && item.scope?.intake === '2027'));
assert.ok(scoped.length, 'Production catalogue needs evidenced, scoped funding');
for (const programme of scoped) {
  const funding = programme.admissions_profile.claims.find(
    item => item.field === 'funding.type' && item.scope?.intake === '2027');
  clock = Date.parse(funding.evidence.checked_at);
  assert.equal(admissionsMatchingClaims(programme, 'funding.type',
    {intake: '2028'}).some(item => item === funding), false, programme.institution);
}
""")


if __name__ == "__main__":
    unittest.main()
