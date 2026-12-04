"""Durable programme routes, scoped calendar evidence and fresh announcements."""
from __future__ import annotations

import unittest
from datetime import UTC, datetime

from tools.update_phd_admissions import collect_official_deadline, investigate_official_pages

NOW = datetime(2026, 12, 1, tzinfo=UTC)
BONN = "https://www.econ.uni-bonn.de/bgse/en/doctoral-program/program-overview"
BONN_HOME = "https://www.econ.uni-bonn.de/bgse/en"
BONN_NEWS = (
    "https://www.econ.uni-bonn.de/de/nachrichten/"
    "apply-now-bgse-application-portal-open-for-2027-intake"
)
BONN_PROGRAMME = """
<h1>The BGSE Program is a Structured Graduate Program in Economics (MSc/PhD)</h1>
<p>Our program prepares you for independent academic research. It is the gateway
to our Doctoral Program in Economics.</p>
<a href="/bgse/en/apply-now">Apply Now</a>
"""
BONN_INDEX = f"""
<h1>Bonn Graduate School of Economics</h1>
<a href="{BONN_NEWS}">Apply Now: BGSE Application Portal Open for 2027 Intake</a>
<a href="https://evil.example/en/news/apply-now-bgse-application-portal-open-for-2028-intake">
Apply Now: BGSE Application Portal Open for 2028 Intake</a>
"""
BONN_ARTICLE = """
<h1>Apply Now: BGSE Application Portal Open for 2027 Intake</h1>
<p>Are you interested in pursuing a PhD in Economics at the University of Bonn?</p>
<p>Applications for the 2027 intake of the Bonn Graduate School of Economics
(BGSE) are now being accepted.</p>
<p>Application deadline: January 15, 2027</p>
"""
HANKEN = "https://www.hanken.fi/en/apply/application/phd-programme"
HANKEN_SCOPE = "https://www.hanken.fi/en/apply/programmes/phd-programme"
HANKEN_CAL = HANKEN + "/application-step-step"
HANKEN_MAIN = """
<h1>Apply to the PhD programme</h1><h2>PhD main admission round</h2>
<p>Application period: 8.12.2026-8.1.2027 at 23:59</p>
"""
HANKEN_PROGRAMME = """
<h1>The PhD programme</h1><h2>Majors</h2>
<p>You can earn a doctoral degree at Hanken in the following majors:</p>
<ul><li>Accounting (Helsinki and Vaasa)</li><li>Economics (Helsinki)</li></ul>
"""
HANKEN_DATES = """
<h1>Application step-by-step</h1>
<p>Below you find step-by-step instructions on how to apply in the Hanken PhD Programme.</p>
<h2>Important dates</h2><ul><li>Application opens – 8 December 2026</li>
<li>Application closes – 8 January 2027 at 23:59 (UTC+2)</li>
<li>Attachment deadline – 15 January 2027 at 23:59 (UTC+2)</li></ul>
"""
LISBON = "https://www.iseg.ulisboa.pt/secretaria/en/applications/doctoral-applications/"
LISBON_SCOPE = "https://www.iseg.ulisboa.pt/en/study/phd/economics/"
LISBON_PROGRAMME = f"""
<h1>Economics</h1><p>The PhD in Economics at ISEG.</p>
<a href="{LISBON}">Application Information</a>
"""
LISBON_DATES = """
<h1>PhD applications</h1><p>PhD applications are made through the ISEG website.</p>
<h2>Scheduling of Applications 2027/2028</h2>
<table><tr><th>Phases</th><th>Home</th><th>End</th><th>Ranking*</th>
<th>Registration</th></tr>
<tr><td>1st phase</td><td>December 2, 2026, starting at 10:00 a.m., Lisbon time</td>
<td>January 27, 2027 until 17:00, Lisbon time</td><td>until February 12, 2027</td>
<td>10 days in a row after approval of candidacy</td></tr>
<tr><td>2nd phase</td><td>January 27, 2027, starting at 17:01, Lisbon time</td>
<td>March 31, 2027 until 17:00, Lisbon time</td><td>until April 16, 2027</td>
<td>10 days in a row after approval of candidacy</td></tr>
<tr><td>3rd phase</td><td>March 31st 2027 from 17:01, Lisbon time</td>
<td>May 18, 2027 until 17:00, Lisbon time</td><td>until May 31, 2027</td>
<td>10 days in a row after approval of candidacy</td></tr>
<tr><td>4th phase**</td><td>June 2, 2027</td><td>June 16, 2027 until 17:00,
Lisbon time</td><td>until June 25, 2027</td><td>5 days after approval</td></tr></table>
<p>Payment of the application fee and submission of documents must be made by
the last day of the application phase.</p>
"""
KCL = "https://www.kcl.ac.uk/business/research/phd-pages/phd-home"
KCL_SCOPE = "https://www.kcl.ac.uk/study/postgraduate-research/areas/economics-research-phd"
KCL_CAL = KCL_SCOPE + "/how-to-apply"
KCL_PROGRAMME = """
<h1>Economics Research Mphil/PhD</h1>
<p>King's Business School invites applications in Economics Studies.</p>
"""
KCL_DATES = """
<h1>How to apply</h1>
<p>Select Economics Research MPhil/PhD (Full Time).</p>
<h2>Application closing date guidance</h2>
<p>There will be two application rounds for the single starting point of October 2027.</p>
<h3>Round 1</h3><ul><li>October 2027 entry – Application deadline for all applicants:
1 December 2026</li></ul>
<h3>Round 2</h3><ul><li>October 2027 entry – Application deadline for all applicants:
1 June 2027</li></ul>
<p>Any application received after 1 December 2026 will automatically be considered
for the second round.</p>
"""


def check(root, pages, *, now=NOW, denied=(), budget=3):
    requested = []

    def fetch(url):
        requested.append(url)
        if url not in pages:
            raise OSError("not in fixture")
        return pages[url], url

    result = investigate_official_pages(
        root, now=now, fetch_html=fetch,
        robots_allowed=lambda url: url not in denied, max_pages=budget,
    )
    return result, requested


class DurableCalendarRecoveryTests(unittest.TestCase):
    def test_bonn_discovers_current_announcement_from_durable_landing(self):
        pages = {BONN: BONN_PROGRAMME, BONN_HOME: BONN_INDEX, BONN_NEWS: BONN_ARTICLE}
        result, requested = check(BONN, pages)
        self.assertEqual(result["deadline_iso"], "2027-01-15")
        self.assertEqual(result["evidence_url"], BONN_NEWS)
        self.assertEqual(requested, [BONN, BONN_HOME, BONN_NEWS])
        for bad in (
            BONN_ARTICLE.replace("January 15, 2027", "January 15"),
            BONN_ARTICLE.replace("PhD in Economics", "PhD in Mathematics"),
            BONN_ARTICLE.replace("Application deadline", "Funding deadline"),
        ):
            self.assertNotEqual(
                check(BONN, {**pages, BONN_NEWS: bad})[0]["status"], "verified",
            )
        self.assertNotEqual(check(BONN, pages, denied=(BONN_NEWS,))[0]["status"], "verified")

    def test_bonn_identical_repeated_title_is_not_another_programme(self):
        title = "Apply Now: BGSE Application Portal Open for 2027 Intake"
        article = BONN_ARTICLE.replace(title, f"{title} {title}")
        pages = {BONN: BONN_PROGRAMME, BONN_HOME: BONN_INDEX, BONN_NEWS: article}
        self.assertEqual(check(BONN, pages)[0]["deadline_iso"], "2027-01-15")
        mixed = article.replace(f"{title} {title}", f"{title} Another programme")
        self.assertNotEqual(
            check(BONN, {**pages, BONN_NEWS: mixed})[0]["status"], "verified",
        )

    def test_bonn_discovers_future_intake_without_constant_date_or_url(self):
        news = BONN_NEWS.replace("2027", "2028")
        result, requested = check(BONN, {
            BONN: BONN_PROGRAMME,
            BONN_HOME: BONN_INDEX.replace(BONN_NEWS, news).replace("2027 Intake", "2028 Intake"),
            news: BONN_ARTICLE.replace("2027", "2028"),
        }, now=datetime(2027, 12, 1, tzinfo=UTC))
        self.assertEqual(result["deadline_iso"], "2028-01-15")
        self.assertIn(news, requested)

    def test_hanken_requires_major_and_consistent_main_round_calendar(self):
        pages = {HANKEN: HANKEN_MAIN, HANKEN_SCOPE: HANKEN_PROGRAMME, HANKEN_CAL: HANKEN_DATES}
        result, requested = check(HANKEN, pages)
        self.assertEqual(result["deadline_iso"], "2027-01-08")
        self.assertEqual(result["evidence_url"], HANKEN_CAL)
        self.assertEqual(len(requested), 3)
        for name, bad in (
            ("wrong major", {**pages, HANKEN_SCOPE: HANKEN_PROGRAMME.replace(
                "Economics (Helsinki)", "Finance",
            )}),
            ("yearless close", {**pages, HANKEN_CAL: HANKEN_DATES.replace(
                "8 January 2027", "8 January",
            )}),
            ("inconsistent close", {**pages, HANKEN: HANKEN_MAIN.replace(
                "8.1.2027", "9.1.2027",
            )}),
        ):
            with self.subTest(case=name):
                observed, requested = check(HANKEN, bad)
                self.assertNotEqual(
                    observed["status"], "verified",
                    f"{name}: {observed!r}; requests={requested!r}",
                )
        self.assertNotEqual(check(HANKEN, pages, budget=2)[0]["status"], "verified")

    def test_lisbon_uses_application_end_and_excludes_conditional_fourth_phase(self):
        pages = {LISBON: LISBON_DATES, LISBON_SCOPE: LISBON_PROGRAMME}
        result, _ = check(LISBON, pages)
        self.assertEqual(result["deadline_iso"], "2027-01-27")
        self.assertEqual(result["evidence_url"], LISBON)
        self.assertEqual(
            check(LISBON, pages, now=datetime(2027, 1, 28, tzinfo=UTC))[0]["deadline_iso"],
            "2027-03-31",
        )
        self.assertNotEqual(
            check(LISBON, pages, now=datetime(2027, 5, 19, tzinfo=UTC))[0]["status"],
            "verified",
        )
        self.assertNotEqual(check(LISBON, {
            **pages, LISBON: LISBON_DATES.replace(
                "January 27, 2027 until", "January 27 until",
            ),
        })[0]["status"], "verified")
        self.assertNotEqual(check(LISBON, pages, denied=(LISBON_SCOPE,))[0]["status"], "verified")

    def test_kcl_uses_next_formal_round_not_a_funding_cutoff(self):
        pages = {KCL: "<h1>Doctoral programmes</h1>", KCL_SCOPE: KCL_PROGRAMME,
                 KCL_CAL: KCL_DATES}
        result, _ = check(KCL, pages)
        self.assertEqual(result["deadline_iso"], "2026-12-01")
        self.assertEqual(
            check(KCL, pages, now=datetime(2026, 12, 2, tzinfo=UTC))[0]["deadline_iso"],
            "2027-06-01",
        )
        self.assertNotEqual(check(KCL, {
            **pages, KCL_CAL: KCL_DATES.replace("1 June 2027", "1 June"),
        })[0]["status"], "verified")
        self.assertNotEqual(
            collect_official_deadline(KCL_DATES, now=NOW, source_url=KCL_CAL)[0], "verified",
        )
