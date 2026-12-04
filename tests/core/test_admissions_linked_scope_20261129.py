"""Verify linked official programme identity and application dates in one check."""
from __future__ import annotations

import unittest
from datetime import UTC, datetime

from tools.update_phd_admissions import collect_official_deadline, investigate_official_pages

NOW = datetime(2026, 11, 29, tzinfo=UTC)
HKU = "https://fbeo.fbe.hku.hk/phd/admissions/admission-application-and-tuition-fee"
HKU_SCOPE = "https://fbeo.fbe.hku.hk/phd/programmes/fields-of-study"
HKU_DATE = """
<h1>Admission, Application and Tuition Fee</h1>
<p>The Faculty of Business and Economics, University of Hong Kong (HKU Business
School) admits outstanding students to our full-time PhD programme, focusing on
one of the six distinct fields of study.</p>
<h6>Admission Schedule</h6>
<p>The application for admission 2027/28 opens on September 1, 2026 and the
Main Round application is available through December 1, 2026.
Applications received after this date will not normally be considered.</p>
"""
HKU_FIELDS = """
<h1>Fields of Study</h1>
<p>Research postgraduate students will focus their academic experiences in one
of the six distinct fields of study.</p>
<table><tr><th>Field of Study</th><th>Major Research Areas</th></tr>
<tr><td>Accounting</td><td>Financial reporting</td></tr>
<tr><td>Economics</td><td>Econometrics and microeconomics</td></tr></table>
"""
LINGNAN = "https://www.ln.edu.hk/rpg/admission/list-of-programmes"
LINGNAN_CAL = "https://www.ln.edu.hk/rpg/admission/application-for-admission"
LINGNAN_SCOPE = """
<h1>List of Programmes</h1>
<p>Lingnan University offers the following research postgraduate programmes at
master's (Master of Philosophy, MPhil) and/or doctoral levels (Doctor of
Philosophy, PhD) in the following disciplines:</p>
<ul><li>MPhil/PhD in Economics</li><li>MPhil/PhD in Psychology</li></ul>
"""
LINGNAN_DATE = """
<h1>Application for Admission</h1><h2>ADMISSION IN 2027-28 ACADEMIC YEAR</h2>
<p>For admission to MPhil/PhD programmes through Direct Admissions, applicants
please select Direct Admissions (2027-28) in the Online Admission System.</p>
<table><tr><th></th><th>Application Period<sup>1</sup></th></tr>
<tr><td>Main Round<sup>*</sup></td>
<td>1 September 2026 to 15 January 2027<br>(Hong Kong Time 11:59 p.m.)</td></tr>
<tr><td>1st Clearing Round</td><td>16 January to 30 April 2027</td></tr></table>
<p>Applications will be considered for the 1st Clearing Round subject to
availability of places.</p>
"""
BARCELONA = "https://www.ub.edu/school-economics/phd-in-economics/"
BARCELONA_CAL = "https://www.ub.edu/school-economics/apply-now-phd/"
BARCELONA_SCOPE = "<h1>PhD in Economics</h1><p>University of Barcelona</p>"
BARCELONA_DATE = """
<p>PhD in Economics</p><h1>How to apply?</h1><h2>Academic year 2027-2028</h2>
<p>Expressions of Interest from Prospective PhD in Economics Candidates:</p>
<p>From October 19 to December 11, 2026, the PhD in Economics programme
welcomes Expressions of Interest from prospective candidates.</p>
<p>Formal applications for the 2027-2028 academic year</p>
<p>Applications for the 2027-2028 academic year have two periods:</p>
<p>First period: From February 15 to February 25, 2027.
Resolutions on April 6, 2027.</p>
<p>Second period: From February 26 to April 22, 2027.
Resolutions on June 1, 2027.</p>
<p>To apply for the doctoral programme in Economics at the University of Barcelona,
the candidate must follow two steps: Application Form and References Form.</p>
"""


def check(root, pages, *, now=NOW, denied=()):
    def fetch(url):
        if url not in pages:
            raise OSError("not in fixture")
        return pages[url], url

    return investigate_official_pages(
        root, now=now, fetch_html=fetch,
        robots_allowed=lambda url: url not in denied, max_pages=2,
    )


class LinkedScopeTests(unittest.TestCase):
    def test_hku_requires_current_economics_field_and_main_round(self):
        result = check(HKU, {HKU: HKU_DATE, HKU_SCOPE: HKU_FIELDS})
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["deadline_iso"], "2026-12-01")
        self.assertEqual(result["evidence_url"], HKU)
        self.assertIn(HKU_SCOPE, result["investigated_urls"])
        for pages in (
            {HKU: HKU_DATE},
            {HKU: HKU_DATE, HKU_SCOPE: HKU_FIELDS.replace(
                ">Economics<", ">Applied Economics<"
            )},
            {HKU: HKU_DATE.replace("December 1, 2026", "December 1"),
             HKU_SCOPE: HKU_FIELDS},
        ):
            self.assertNotEqual(check(HKU, pages)["status"], "verified")
        self.assertNotEqual(
            check(HKU, {HKU: HKU_DATE, HKU_SCOPE: HKU_FIELDS},
                  denied=(HKU_SCOPE,))["status"], "verified",
        )

    def test_lingnan_uses_direct_main_round_not_conditional_clearing(self):
        pages = {LINGNAN: LINGNAN_SCOPE, LINGNAN_CAL: LINGNAN_DATE}
        result = check(LINGNAN, pages)
        self.assertEqual(result["deadline_iso"], "2027-01-15")
        self.assertEqual(result["evidence_url"], LINGNAN_CAL)
        self.assertNotEqual(
            check(LINGNAN, pages, now=datetime(2027, 1, 16, tzinfo=UTC))["status"],
            "verified",
        )
        self.assertNotEqual(check(LINGNAN, {
            LINGNAN: LINGNAN_SCOPE.replace("MPhil/PhD in Economics", "MPhil in Economics"),
            LINGNAN_CAL: LINGNAN_DATE,
        })["status"], "verified")

    def test_barcelona_uses_formal_next_application_period_not_eoi(self):
        pages = {BARCELONA: BARCELONA_SCOPE, BARCELONA_CAL: BARCELONA_DATE}
        first = check(BARCELONA, pages)
        self.assertEqual(first["deadline_iso"], "2027-02-25")
        self.assertEqual(first["evidence_url"], BARCELONA_CAL)
        second = check(BARCELONA, pages, now=datetime(2027, 2, 26, tzinfo=UTC))
        self.assertEqual(second["deadline_iso"], "2027-04-22")
        self.assertNotEqual(check(BARCELONA, {
            BARCELONA: BARCELONA_SCOPE,
            BARCELONA_CAL: BARCELONA_DATE.replace("February 25, 2027", "February 25"),
        })["status"], "verified")

    def test_barcelona_two_periods_in_one_paragraph(self):
        calendar = BARCELONA_DATE.replace(
            "Resolutions on April 6, 2027.</p>\n<p>Second period:",
            "Resolutions on April 6, 2027.<br>Second period:",
        )
        pages = {BARCELONA: BARCELONA_SCOPE, BARCELONA_CAL: calendar}
        self.assertEqual(check(BARCELONA, pages)["deadline_iso"], "2027-02-25")
        self.assertEqual(
            check(BARCELONA, pages, now=datetime(2027, 2, 26, tzinfo=UTC))["deadline_iso"],
            "2027-04-22",
        )

    def test_calendar_alone_does_not_promote_shared_programme_deadline(self):
        for url, html in ((HKU, HKU_DATE), (LINGNAN_CAL, LINGNAN_DATE)):
            self.assertNotEqual(
                collect_official_deadline(html, now=NOW, source_url=url)[0], "verified",
            )
