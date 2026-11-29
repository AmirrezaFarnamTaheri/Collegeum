"""Keep scarce admissions research visits on meaningful doctoral pages."""

from datetime import UTC, datetime

from tools.update_phd_admissions import collect_official_deadline, select_official_links

NOW = datetime(2026, 11, 29, 9, tzinfo=UTC)


def test_navigation_variants_and_masters_programmes_do_not_consume_budget():
    root = "https://example.edu/phd/economics"
    html = """
    <a href="/phd/economics?menu-collapse=abc">PhD Economics admissions</a>
    <a href="/phd/economics#requirements">PhD Economics admissions</a>
    <a href="/masters-programs/economics/admissions">Economics admissions</a>
    <a href="/grande-ecole-masters/doubles-diplomes/admission">Admission</a>
    <a href="/phd/economics/application-deadlines">Application deadlines</a>
    <a href="/phd/economics/funding">PhD funding</a>
    """
    assert select_official_links(html, root, max_links=2) == [
        root + "/application-deadlines", root + "/funding",
    ]


def test_meaningful_query_and_phd_track_masters_route_are_preserved():
    root = "https://example.edu/phd-track/economics"
    html = """
    <a href="/masters-programs/economic-analysis/admission">Application</a>
    <a href="/apply?programme=economics">PhD application</a>
    """
    assert set(select_official_links(html, root, max_links=2)) == {
        "https://example.edu/masters-programs/economic-analysis/admission",
        "https://example.edu/apply?programme=economics",
    }


def test_sciences_po_calendar_label_in_bold_paragraph():
    page = """
    <h1>PhD Admissions</h1><h2>Deadlines</h2>
    <p>The admission campaign for the 2027 intake will open mid-October.</p>
    <p><strong>Admissions timeline</strong></p>
    <p>To be assessed, your application must be complete and submitted
    no later than the deadline for the programme concerned (11:59 p.m., Paris time):</p>
    <ul><li>26 January 2027 at 11:59 p.m. (Paris time), for an admission decision
    at the end of March 2027.</li>
    <li>18 May 2027 at 11:59 p.m. (Paris time), for an admission decision
    at the end of June 2027.</li></ul>
    <p><strong>Interview schedule for doctoral contracts</strong></p>
    <p>Possible interviews on 5 March 2027.</p>
    <h2>Application assessment criteria</h2>
    <li>Economics, Law and Political Science: prior agreement from a research
    supervisor is not required in order to apply.</li>
    """
    url = "https://www.sciencespo.fr/ecole-recherche/en/admissions/phd/"
    assert collect_official_deadline(page, now=NOW, source_url=url)[:2] == (
        "verified", "2027-01-26",
    )
    assert collect_official_deadline(
        page.replace("18 May 2027", "18 May"), now=NOW, source_url=url,
    )[0] != "verified"


DAL = "https://apply.dal.ca/portal/program-explorer?cmd=details_page&program=PHD-ECON"
DAL_HTML = """
<h1>Economics (PhD)</h1><h2>Faculty of Science, Doctoral Degree</h2>
<h2>When &amp; How to Apply</h2>
<p>Check the table below for upcoming application terms, deadlines, and direct links to apply.</p>
<table>
<tr><th>Term</th><th>Application Opens</th><th>International Applicant Deadline</th>
<th>Canadian Applicant Deadline</th></tr>
<tr><td>2026 September</td><td>Sunday, June 1, 2025</td>
<td>Wednesday, December 31, 2025</td><td>Wednesday, December 31, 2025</td></tr>
<tr><td>2027 September</td><td>Apply Now</td>
<td>Sunday, January 31, 2027</td><td>Sunday, January 31, 2027</td></tr>
</table>
"""


def test_dalhousie_current_economics_phd_directory_deadline():
    assert collect_official_deadline(DAL_HTML, now=NOW, source_url=DAL)[:2] == (
        "verified", "2027-01-31",
    )


def test_dalhousie_does_not_borrow_other_programme_or_applicant_cutoff():
    for page, url in (
        (DAL_HTML.replace("Economics (PhD)", "Economics (MA)"), DAL),
        (DAL_HTML, DAL.replace("PHD-ECON", "MA-ECON")),
        (DAL_HTML.replace("Sunday, January 31, 2027</td></tr>",
                          "Monday, February 1, 2027</td></tr>"), DAL),
        (DAL_HTML.replace("Sunday, January 31, 2027", "January 31"), DAL),
    ):
        assert collect_official_deadline(page, now=NOW, source_url=url)[0] != "verified"
