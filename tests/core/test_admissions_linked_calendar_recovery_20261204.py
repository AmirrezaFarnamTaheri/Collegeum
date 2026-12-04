"""Live-layout regressions and reviewed access-recovery selection."""
from __future__ import annotations

import unittest
from datetime import UTC, datetime

from tools.update_phd_admissions import collect_official_deadline, investigate_official_pages

NOW = datetime(2026, 12, 4, tzinfo=UTC)
IP = "https://www.ip-paris.fr/en/education/phd-track/phd-track-economics"
IP_CAL = "https://www.ip-paris.fr/en/education/graduate-programs/phd-track"
IP_SCOPE = """
<h1>PhD track in Economics</h1>
<p>Course duration: 5 years (2 years Master's + 3 years PhD)</p>
<p>The program heavily relies on advanced quantitative methods for both
theoretical and empirical analysis.</p>
"""
IP_DATES = """
<h1>PhD Track</h1>
<p>For the 2027–2028 academic year, the application period for the PhD Track
Program runs from October 28, 2026 to January 14, 2027, via the IP Paris
online application platform.</p>
<h3>Discover below all the PhD Tracks Programs:</h3>
<h3><a href="/en/education/phd-track/phd-track-economics">Economics</a></h3>
"""
UPPSALA = ("https://www.uu.se/en/department/economics/education/"
           "phd-programme-in-economics/applications-and-admissions")
UPPSALA_HTML = """
<h1>Applications and admissions to the PhD programme</h1>
<h2>Apply today</h2>
<p>The application period for our PhD positions in Economics is now open.</p>
<p>The application period opens 1 December, and the deadline for submitting
your application is 15 January 2027 .</p>
<h2>Application procedure</h2>
<h3>Reference letters</h3>
<p>Letters should be sent no later than the application deadline, 15 January 2027.</p>
<h2>Application and admission schedule</h2>
<ul><li>The application portal opens on 1 December.</li>
<li>The application deadline is 15 January 2027.</li>
<li>The first admissions notification is sent out in February.</li></ul>
"""


def check(pages, *, denied=(), now=NOW):
    def fetch(url):
        if url not in pages:
            raise OSError("not in fixture")
        return pages[url], url

    return investigate_official_pages(
        IP, now=now, fetch_html=fetch, robots_allowed=lambda url: url not in denied,
        max_pages=2,
    )


class FurtherCalendarTests(unittest.TestCase):
    def test_ip_paris_uses_the_phd_track_calendar_not_the_masters_calendar(self):
        pages = {IP: IP_SCOPE, IP_CAL: IP_DATES}
        result = check(pages)
        self.assertEqual(result["deadline_iso"], "2027-01-14")
        self.assertEqual(result["evidence_url"], IP_CAL)
        self.assertEqual(result["investigated_urls"], [IP, IP_CAL])
        self.assertNotEqual(check(pages, denied=(IP_CAL,))["status"], "verified")
        self.assertNotEqual(
            collect_official_deadline(IP_DATES, now=NOW, source_url=IP_CAL)[0],
            "verified",
        )
        for changed in (
            IP_DATES.replace("PhD Track\nProgram", "Master's Program"),
            IP_DATES.replace("January 14, 2027", "January 14"),
            IP_DATES.replace("January 14, 2027", "January 14, 2028"),
            IP_DATES.replace('href="/en/education/phd-track/phd-track-economics"',
                             'href="/en/education/phd-track/phd-track-physics"'),
        ):
            with self.subTest(changed=changed):
                self.assertNotEqual(check({IP: IP_SCOPE, IP_CAL: changed})["status"],
                                    "verified")
        self.assertNotEqual(
            check({IP: IP_SCOPE.replace("in Economics", "in Physics"),
                   IP_CAL: IP_DATES})["status"], "verified",
        )

    def test_uppsala_current_deadline_is_independently_repeated(self):
        self.assertEqual(
            collect_official_deadline(UPPSALA_HTML, now=NOW, source_url=UPPSALA)[:2],
            ("verified", "2027-01-15"),
        )
        for changed in (
            UPPSALA_HTML.replace("PhD positions in Economics", "PhD positions in History"),
            UPPSALA_HTML.replace("The application deadline is 15 January 2027",
                                 "The application deadline is 16 January 2027"),
            UPPSALA_HTML.replace("The application deadline is 15 January 2027",
                                 "The application deadline is 15 January"),
            UPPSALA_HTML.replace("deadline for submitting", "deadline for reviewing"),
        ):
            with self.subTest(changed=changed):
                self.assertNotEqual(
                    collect_official_deadline(changed, now=NOW, source_url=UPPSALA)[0],
                    "verified",
                )
        self.assertNotEqual(
            collect_official_deadline(
                UPPSALA_HTML, now=datetime(2027, 1, 16, tzinfo=UTC), source_url=UPPSALA,
            )[0], "verified",
        )
