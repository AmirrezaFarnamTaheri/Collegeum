"""Official university source layouts reviewed on 2026-11-29."""
from __future__ import annotations

from datetime import UTC, datetime

from tools.update_phd_admissions import collect_official_deadline

NOW = datetime(2026, 11, 29, tzinfo=UTC)
HARVARD = "https://gsas.harvard.edu/program/economics"
HARVARD_HTML = """
<h1>Economics</h1>
<p>Applicants apply to the PhD program in economics.</p>
<h2>APPLICATION DEADLINE</h2>
<dl><dt>Degrees Offered</dt><dd>Doctor of Philosophy (PhD)</dd>
<dt>Deadline</dt><dd>Dec 01, 2026 | 05:00 pm</dd></dl>
<h2>CONTACT</h2>
"""
AARHUS = "https://bss.au.dk/en/research/phd/application/assessment-procedure/"
AARHUS_HTML = """
<h1>Assessment procedure</h1>
<p>Applications will be assessed by an expert selection committee.</p>
<table><tr><th>Deadline</th><th>Assessment</th>
<th>Decision informed to applicants</th><th>Earliest start date*</th></tr>
<tr><td>7 September 2026</td><td>September-November</td>
<td>Expected late November</td><td>1 February 2027</td></tr>
<tr><td>1 February 2027</td><td>February-April</td>
<td>Expected late April</td><td>1 September 2027</td></tr></table>
<h2>Application deadline</h2>
<p>The general call is open for applications from 4 January 2027
to 1 February 2027 at 23.59 CET.</p>
"""
DAL = "https://apply.dal.ca/portal/program-explorer?cmd=details_page&program=PHD-ECON"
DAL_HTML = """
<h1>Economics (PhD)</h1><h2>Faculty of Science, Doctoral Degree</h2>
<h2>When &amp; How to Apply</h2>
<table><tr><th>Term</th><th>Application Opens</th>
<th>International Applicant Deadline</th><th>Canadian Applicant Deadline</th></tr>
<tr><td>2026 September</td><td>Sunday, June 1, 2025</td>
<td>Wednesday, December 31, 2025</td><td>Wednesday, December 31, 2025</td></tr>
<tr><td>2027 September</td><td>Apply Now</td>
<td>Sunday, January 31, 2027</td><td>Sunday, January 31, 2027</td></tr></table>
"""
CEMFI = "https://www.cemfi.es/programs/phd/admissions.asp"
CEMFI_HTML = """
<h1>Doctoral Program</h1><h2>Admission</h2>
<p>This information refers to the 2026-2027 admissions process.</p>
<p>Calendar. Applications are open from 16 November 2026 until 15 April 2027.
Early applications are strongly encouraged. The deadline to be eligible for
funding is 31 January 2027.</p>
<p>If you wish to be considered for admission to pursue your doctoral studies
at CEMFI, starting with the coursework stage, you need to submit the application
available here. Please note that different deadlines apply.</p>
"""


def test_harvard_explicit_economics_phd_deadline():
    assert collect_official_deadline(
        HARVARD_HTML, now=NOW, source_url=HARVARD
    )[:2] == ("verified", "2026-12-01")
    for bad in (
        HARVARD_HTML.replace("Doctor of Philosophy (PhD)", "Master of Arts"),
        HARVARD_HTML.replace("Dec 01, 2026", "Dec 01"),
        HARVARD_HTML.replace("<h1>Economics</h1>", "<h1>History</h1>"),
        HARVARD_HTML.replace("Dec 01, 2026 | 05:00 pm",
                             "Dec 01, 2026 | 05:00 pm or Dec 02, 2026"),
    ):
        assert collect_official_deadline(bad, now=NOW, source_url=HARVARD)[0] != "verified"


def test_aarhus_general_call_matches_assessment_table():
    assert collect_official_deadline(
        AARHUS_HTML, now=NOW, source_url=AARHUS
    )[:2] == ("verified", "2027-02-01")
    bad = AARHUS_HTML.replace("to 1 February 2027", "to 2 February 2027")
    assert collect_official_deadline(bad, now=NOW, source_url=AARHUS)[0] != "verified"


def test_dalhousie_dated_applicant_columns_not_opening_or_past_row():
    assert collect_official_deadline(
        DAL_HTML, now=NOW, source_url=DAL
    )[:2] == ("verified", "2027-01-31")
    for bad in (
        DAL_HTML.replace("<h1>Economics (PhD)</h1>", "<h1>Economics (MA)</h1>"),
        DAL_HTML.replace("<td>Sunday, January 31, 2027</td></tr>",
                         "<td>Monday, February 1, 2027</td></tr>"),
        DAL_HTML.replace("Sunday, January 31, 2027", "January 31"),
    ):
        assert collect_official_deadline(bad, now=NOW, source_url=DAL)[0] != "verified"
    assert collect_official_deadline(
        DAL_HTML, now=NOW, source_url=DAL.replace("PHD-ECON", "MA-ECON")
    )[0] != "verified"


def test_cemfi_coursework_admission_cutoff_is_not_funding_date():
    assert collect_official_deadline(
        CEMFI_HTML, now=NOW, source_url=CEMFI
    )[:2] == ("verified", "2027-04-15")
    for bad in (
        CEMFI_HTML.replace("15 April 2027", "15 April"),
        CEMFI_HTML.replace("Doctoral Program", "Master Program"),
        CEMFI_HTML.replace("starting with the coursework stage", "starting with the research stage"),
    ):
        assert collect_official_deadline(bad, now=NOW, source_url=CEMFI)[0] != "verified"
