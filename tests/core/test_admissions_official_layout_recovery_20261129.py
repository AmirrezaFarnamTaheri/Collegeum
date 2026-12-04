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


def test_cemfi_coursework_admission_cutoff_is_not_funding_date():
    assert collect_official_deadline(
        CEMFI_HTML, now=NOW, source_url=CEMFI
    )[:2] == ("verified", "2027-04-15")
    for bad in (
        CEMFI_HTML.replace("15 April 2027", "15 April"),
        CEMFI_HTML.replace("Doctoral Program", "Master Program"),
        CEMFI_HTML.replace("starting with the coursework stage",
                           "starting with the research stage"),
    ):
        assert collect_official_deadline(bad, now=NOW, source_url=CEMFI)[0] != "verified"


def test_aarhus_event_requires_economics_scope_and_explicit_application_cutoff():
    url = ("https://econ.au.dk/about-us/news-and-events/"
           "single-event-item/artikel/phd-information-meeting")
    html = """
    <h1>Are you ready to take the next step in your academic journey?</h1>
    <p>The PhD programme in Economics and Business Economics at Aarhus BSS
    offers an outstanding opportunity to advance your research skills.</p>
    <p>Next application deadline for PhD: 1 February 2027</p>
    <p>Learn more about Aarhus BSS Graduate School.</p>
    """
    assert collect_official_deadline(html, now=NOW, source_url=url)[:2] == (
        "verified", "2027-02-01",
    )
    for bad in (
        html.replace("Economics and Business Economics", "Political Science"),
        html.replace("Next application deadline for PhD:", "Information meeting:"),
        html.replace("1 February 2027", "1 February"),
    ):
        assert collect_official_deadline(bad, now=NOW, source_url=url)[0] != "verified"


def test_generic_aarhus_assessment_page_does_not_prove_economics_scope():
    url = "https://bss.au.dk/en/research/phd/application/assessment-procedure"
    html = """
    <h1>Assessment procedure</h1>
    <p>The general call is open for applications from 4 January 2027
    to 1 February 2027 at 23.59 CET.</p>
    """
    assert collect_official_deadline(html, now=NOW, source_url=url)[0] != "verified"


def test_aarhus_alternative_official_student_portal_route():
    url = ("https://studerende.au.dk/en/studies/subject-portals/business-administration/"
           "currently/events/event/artikel/information-meeting-about-the-phd-programme-in-economics-2")
    html = """
    <h1>Information meeting about the PhD programme in Economics</h1>
    <p>The PhD programme in Economics and Business Economics at Aarhus BSS
    offers an outstanding opportunity to advance your research skills.</p>
    <p>Next application deadline for PhD: 1 February 2027.</p>
    """
    assert collect_official_deadline(html, now=NOW, source_url=url)[:2] == (
        "verified", "2027-02-01",
    )
    assert collect_official_deadline(
        html.replace("Economics and Business Economics", "Political Science"),
        now=NOW, source_url=url,
    )[0] != "verified"
