"""Current Sciences Po doctoral calendar: dates, rounds and programme scope."""
from __future__ import annotations

import unittest
from datetime import UTC, datetime

from tools.update_phd_admissions import collect_official_deadline

URL = "https://www.sciencespo.fr/ecole-recherche/en/admissions/phd/"
NOW = datetime(2026, 12, 4, tzinfo=UTC)
HTML = """
<h1>PhD Admissions</h1>
<h2>Deadlines</h2>
<p>The admission campaign for the 2027 intake will open mid-October.</p>
<p>To be assessed, your application must be complete and submitted no later than
the deadline for the programme concerned (11:59 p.m., Paris time):</p>
<ul>
<li>26 January 2027 at 11:59 p.m. (Paris time), for an admission decision at the
end of March 2027. Candidates applying for the ENS doctoral contract must
make sure to apply during this session.</li>
<li>18 May 2027 at 11:59 p.m. (Paris time), for an admission decision at the end of June 2027.</li>
</ul>
<h3>Interview schedule for doctoral contracts</h3>
<p>Possible (online) interviews for Law doctoral contracts: 5 March 2027
for the first session and 9 June 2027 for the second session.</p>
<h2>Application assessment criteria</h2>
<ul><li>Economics, Law and Political Science: prior agreement from a research
supervisor is not required in order to apply.</li></ul>
"""


class SciencesPoCalendarTests(unittest.TestCase):
    def test_next_general_application_round(self):
        for now, expected in (
            (NOW, "2027-01-26"),
            (datetime(2027, 1, 27, tzinfo=UTC), "2027-05-18"),
        ):
            with self.subTest(now=now):
                self.assertEqual(
                    collect_official_deadline(HTML, now=now, source_url=URL)[:2],
                    ("verified", expected),
                )

    def test_does_not_inherit_other_programmes_or_interview_dates(self):
        for html in (
            HTML.replace("Economics, Law and Political Science", "Law and Political Science"),
            HTML.replace("26 January 2027", "26 January"),
            HTML.replace("18 May 2027", "18 May 2026"),
            HTML.replace("no later than", "after"),
            HTML.replace("18 May 2027", "18 January 2027"),
        ):
            with self.subTest(html=html):
                self.assertNotEqual(
                    collect_official_deadline(html, now=NOW, source_url=URL)[0], "verified",
                )
        self.assertNotEqual(
            collect_official_deadline(
                HTML, now=datetime(2027, 5, 19, tzinfo=UTC), source_url=URL,
            )[0], "verified",
        )
