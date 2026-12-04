"""Doctoral entry through the exact Toulouse M2 ETE admissions calendar."""
from __future__ import annotations

import unittest
from datetime import UTC, datetime

from tools.update_phd_admissions import collect_official_deadline, investigate_official_pages

ROOT = "https://www.tse-fr.eu/doctoral-program"
CAL = "https://www.tse-fr.eu/master-economic-theory-and-econometrics"
NOW = datetime(2026, 12, 4, tzinfo=UTC)
SCOPE = """
<h1>Doctoral program</h1><h3>Application deadlines</h3>
<p>Applications must be made online on the TSE eCandidatures platform to the
M2 Economic Theory and Econometrics program. Any application submitted outside
of the dates of the recruitment campaigns will not be reviewed.</p>
<h3>First year</h3><p>The "Doctoral track" ( Master 2 ETE ) allows students to acquire
a thorough and advanced general training in economic theory.</p>
"""
DATES = """
<h1>Master in Economic Theory and Econometrics</h1>
<p>Application campaigns will take place:</p>
<ul>
<li>Fall campaign (Eiffel scholarship): October 22<sup>nd</sup>
to November 11<sup>th</sup> 2026</li>
<li>Winter campaign: January 11<sup>th</sup> to February 1<sup>st</sup> 2027</li>
<li>Spring campaign (for students who obtained a French higher education degree):
March 25<sup>th</sup> to April 13<sup>th</sup> 2027</li>
</ul>
"""


def check(scope=SCOPE, dates=DATES, now=NOW, denied=()):
    pages = {ROOT: scope, CAL: dates}
    return investigate_official_pages(
        ROOT, now=now, fetch_html=lambda url: (pages[url], url),
        robots_allowed=lambda url: url not in denied, max_pages=2,
    )


class ToulouseCalendarTests(unittest.TestCase):
    def test_exact_general_doctoral_entry_route(self):
        result = check()
        self.assertEqual(result["deadline_iso"], "2027-02-01")
        self.assertEqual(result["evidence_url"], CAL)
        self.assertEqual(result["investigated_urls"], [ROOT, CAL])
        self.assertEqual(collect_official_deadline(DATES, now=NOW, source_url=CAL)[0],
                         "no_explicit_deadline")

    def test_requires_both_scoped_pages_and_full_year(self):
        for scope, dates in (
            (SCOPE.replace("M2 Economic Theory and Econometrics", "M2 Finance"), DATES),
            (SCOPE.replace("Doctoral track", "Masters track"), DATES),
            (SCOPE, DATES.replace("Master in Economic Theory and Econometrics",
                                  "Master in Finance")),
            (SCOPE, DATES.replace("1<sup>st</sup> 2027", "1<sup>st</sup>")),
            (SCOPE, DATES.replace("Winter campaign:", "Winter campaign (French degrees only):")),
            (SCOPE, DATES.replace("</ul>",
                                  "<li>Winter campaign: January 11 to February 2 2027</li></ul>")),
        ):
            with self.subTest(scope=scope, dates=dates):
                self.assertNotEqual(check(scope, dates)["status"], "verified")
        self.assertNotEqual(check(denied=(CAL,))["status"], "verified")
        self.assertNotEqual(
            check(now=datetime(2027, 2, 2, tzinfo=UTC))["status"], "verified",
        )
