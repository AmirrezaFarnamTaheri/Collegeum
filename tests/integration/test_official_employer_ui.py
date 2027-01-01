"""The listing dossier distinguishes employer proof from the discovery page."""
from __future__ import annotations

import shutil
import subprocess
import unittest

from tests.integration.test_phd_admissions_ui import ROOT


@unittest.skipUnless(shutil.which("node"), "Node is needed for dashboard verification")
class OfficialEmployerUiTests(unittest.TestCase):
    def test_dossier_keeps_official_and_discovery_links_separate(self):
        page = (ROOT / "docs/index.html").read_text(encoding="utf-8")
        proof = "function officialEmployerProof" + page.split(
            "function officialEmployerProof", 1,
        )[1].split("function linkedInDiscovery", 1)[0]
        modal = "function openModal" + page.split("function openModal", 1)[1].split(
            "function closeModal", 1,
        )[0]
        script = """
const assert = require('node:assert/strict');
const clock = Date.parse('2026-12-03T18:00:00Z');
Date.now = () => clock;
const nodes = new Map();
const $ = id => {
  if (!nodes.has(id)) nodes.set(id, {style: {}, textContent: '', innerHTML: '', hidden: false});
  return nodes.get(id);
};
const window = {location: {hash: ''}};
let currentModalListing = null;
const modal = {open: false, showModal() {this.open = true;}};
const esc = text => String(text).replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
}[char]));
const formatDate = raw => raw;
const formatSalary = item => item.salary_raw || '';
const formatDegree = value => value;
const deadlineBadge = () => ({cls: '', label: '31 Dec 2026', pip: '○'});
const unseenNote = () => '';
const linkedInDiscovery = () => false;
const item = {id: 42, title: 'Research Assistant', institution: 'Employer University',
  kind: 'predoc', sector: 'academic', source_url: 'https://aggregator.test/listing/42',
  apply_url: 'https://jobs.employer.edu/job/42', min_degree: 'masters',
  degree_note: 'Excellent written and spoken German and English.',
  official_evidence: {schema_version: 1, status: 'verified',
    evidence_class: 'official_employer', method: 'reviewed_official_source',
    source_url: 'https://jobs.employer.edu/job/42', verified_at: '2026-12-03T12:00:00Z',
    identity: {employer_domain: 'employer.edu'}, facts: {min_degree: 'masters'}}};
""" + proof + modal + r"""
openModal(item, {updateUrl: false});
assert.equal($('#modal-official-evidence').hidden, false);
assert.match($('#modal-official-evidence').innerHTML,
  /href="https:\/\/jobs.employer.edu\/job\/42"/);
assert.match($('#modal-official-evidence').innerHTML, /Employer source/);
assert.match($('#modal-official-evidence').innerHTML, /2026-12-03/);
assert.equal($('#modal-src-link').href, 'https://aggregator.test/listing/42');
assert.equal($('#modal-src-link').textContent, 'Discovery source');
assert.match($('#modal-grid').innerHTML, /German and English/);
assert.doesNotMatch($('#modal-grid').innerHTML, /Employer evidence/);
item.deadline = item.official_evidence.facts.deadline = '2026-12-31';
item.deadline_note = item.official_evidence.facts.deadline_note = 'Apply by December 31';
openModal(item, {updateUrl: false});
assert.match($('#modal-grid').innerHTML, /id="modal-deadline-value">[^<]*<\/span><br><small><a/);
delete item.official_evidence.facts.deadline;
item.official_evidence.facts.degree_note = item.degree_note;
openModal(item, {updateUrl: false});
assert.match($('#modal-grid').innerHTML, /Employer evidence · 2026-12-03/);
openModal({...item, min_degree: 'phd'}, {updateUrl: false});
assert.doesNotMatch($('#modal-grid').innerHTML, /Employer evidence/);
for (const change of [{status: 'unverified'}, {evidence_class: 'private_correspondence'},
  {source_url: 'javascript:unsafe()'}, {source_url: 'https://employer.edu.evil.test/job'},
  {source_url: 'https://user:pass@jobs.employer.edu/job'},
  {verified_at: '2026-12-04T12:00:00Z'}, {verified_at: '2026-11-31T12:00:00Z'}]) {
  const invalid = {...item, official_evidence: {...item.official_evidence, ...change}};
  assert.equal(officialEmployerProof(invalid), null, JSON.stringify(change));
  openModal(invalid, {updateUrl: false});
  assert.equal($('#modal-official-evidence').hidden, true);
  assert.doesNotMatch($('#modal-grid').innerHTML, /Employer evidence/);
  assert.doesNotMatch($('#modal-official-evidence').innerHTML, /Employer source/);
}
openModal({...item, official_evidence: null}, {updateUrl: false});
assert.equal($('#modal-src-link').textContent, 'Source page');
"""
        result = subprocess.run([shutil.which("node")], input=script,
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
