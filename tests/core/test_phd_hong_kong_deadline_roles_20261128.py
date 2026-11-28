"""Hong Kong doctoral application rounds must not borrow funding or clearing dates."""
import unittest
from datetime import UTC, datetime

from tools.update_phd_admissions import collect_official_deadline

NOW = datetime(2026, 11, 28, tzinfo=UTC)
CUHK = "https://admission.econ.cuhk.edu.hk/pg/phd-economics/"
HKBU = (
    "https://gs.hkbu.edu.hk/programmes/"
    "doctor-of-philosophy-department-of-accountancy-economics-and-finance"
)


def cuhk(regular="1st December 2026", fellowship="1st December 2026", extra=""):
    return (
        "<h1>Doctor of Philosophy (PhD) in ECONOMICS</h1>"
        "<h2>ADMISSIONS</h2><h3>APPLICATION TIMELINE</h3>"
        "<p>Applicants should submit applications through the online "
        "admission system from 1 September 2026.</p>"
        "<div>Application Deadline:</div>"
        f"<div>HKPFS applications: 11:59am</div><div>{fellowship}</div>"
        f"<div>Non-HKPFS applications: 11:59pm</div><div>{regular}</div>"
        + extra
        + "<h3>Guaranteed Assistantship</h3>"
        "<p>Submission deadline of confidential recommendation letter "
        "of our programme is Dec 4, 2026.</p>"
    )


def hkbu(regular="1 December 2026", fellowship="1 December 2026", extra=""):
    return (
        "<h1>Doctor of Philosophy (Department of Accountancy, Economics and Finance)</h1>"
        "<p>School of Business</p><p>Year of Entry 2027 September</p>"
        "<p>Cut Off Date 15 Apr 2027</p>"
        "<p>Important Application Dates for Academic Year 2027/28</p>"
        "<table><tr><th></th><th>Regular Research Postgraduate Programmes</th>"
        "<th>Hong Kong PhD Fellowship Scheme</th></tr>"
        "<tr><td>Application Start Date</td><td>1 September 2026</td>"
        "<td>1 September 2026</td></tr>"
        f"<tr><td>Application Deadline</td><td>{regular}</td><td>{fellowship}</td></tr>"
        "<tr><td>Clearing Round</td><td>15 April 2027</td><td>-</td></tr>"
        + extra + "</table><h3>Economics</h3>"
    )


class HongKongDeadlineRolesTests(unittest.TestCase):
    def check(self, html, url, now=NOW):
        return collect_official_deadline(html, source_url=url, now=now)

    def test_cuhk_distinct_clocks_same_day_ignore_reference_deadline(self):
        status, day, evidence = self.check(cuhk(), CUHK)
        self.assertEqual((status, day), ("verified", "2026-12-01"))
        self.assertIn("Non-HKPFS", evidence)
        self.assertNotIn("Dec 4", evidence)

    def test_cuhk_regular_application_date_not_fellowship_date(self):
        self.assertEqual(
            self.check(cuhk(fellowship="30 November 2026"), CUHK)[:2],
            ("verified", "2026-12-01"),
        )

    def test_cuhk_missing_stale_or_conflicting_regular_date_fails_closed(self):
        for html in (
            cuhk(regular="1 December"),
            cuhk(regular="1 December 2025"),
            cuhk(regular="TBA"),
            cuhk().replace("Non-HKPFS applications:", "Reference submissions:"),
            cuhk().replace("Doctor of Philosophy (PhD) in ECONOMICS",
                           "Master of Science in ECONOMICS"),
            cuhk(extra="<div>Non-HKPFS applications: 11:59pm 2 December 2026</div>"),
        ):
            with self.subTest(html=html):
                self.assertNotEqual(self.check(html, CUHK)[0], "verified")
        self.assertNotEqual(
            self.check(cuhk(), CUHK, datetime(2026, 12, 2, tzinfo=UTC))[0],
            "verified",
        )

    def test_hkbu_regular_round_not_clearing_round_or_fellowship(self):
        status, day, evidence = self.check(hkbu(fellowship="30 November 2026"), HKBU)
        self.assertEqual((status, day), ("verified", "2026-12-01"))
        self.assertIn("Regular Research Postgraduate", evidence)
        self.assertNotIn("15 April", evidence)

    def test_hkbu_missing_stale_closed_or_conflicting_regular_dates_fail_closed(self):
        for html in (
            hkbu(regular="1 December"),
            hkbu(regular="1 December 2025"),
            hkbu(regular="TBA"),
            hkbu().replace("Year of Entry 2027 September",
                           "CLOSED Year of Entry 2026 September"),
            hkbu().replace("Department of Accountancy, Economics and Finance",
                           "Department of Accountancy and Finance"),
            hkbu(extra="<tr><td>Application Deadline</td><td>2 December 2026</td>"
                       "<td>1 December 2026</td></tr>"),
        ):
            with self.subTest(html=html):
                self.assertNotEqual(self.check(html, HKBU)[0], "verified")
        self.assertNotEqual(
            self.check(hkbu(), HKBU, datetime(2026, 12, 2, tzinfo=UTC))[0],
            "verified",
        )

    def test_same_markup_on_unrelated_hosts_is_not_evidence(self):
        for html, url in (
            (cuhk(), CUHK.replace("admission.econ.cuhk.edu.hk", "example.edu")),
            (hkbu(), HKBU.replace("gs.hkbu.edu.hk", "example.edu")),
        ):
            with self.subTest(url=url):
                self.assertNotEqual(self.check(html, url)[0], "verified")


if __name__ == "__main__":
    unittest.main()
