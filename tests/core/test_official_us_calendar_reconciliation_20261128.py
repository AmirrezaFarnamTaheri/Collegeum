"""Current-cycle official calendars: group, degree, applicant and date roles."""
from datetime import UTC, datetime
import unittest

from tools.update_phd_admissions import collect_official_deadline

NOW = datetime(2026, 11, 28, tzinfo=UTC)
PRINCETON = "https://gradschool.princeton.edu/admission-onboarding/prepare/application-deadlines"
RUTGERS = "https://grad.admissions.rutgers.edu/GraduateProgram/Detail.aspx?id=a501U0000004gNmQAI"
COLUMBIA = "https://www.gsas.columbia.edu/content/economics-phd"


def princeton(groups, year=2026, include_year=True):
    year_note = (
        f"<p>While the application is for Fall {year + 1} enrollment, all associated "
        f"deadlines fall within the {year} calendar year (e.g., November 15, {year}).</p>"
        if include_year else ""
    )
    return (
        "<h1>Application Deadlines</h1>" + year_note
        + "<table><tr><th>Deadline</th><th>Fields of Study</th></tr>"
        + "".join(
            f"<tr><td>{day}</td><td><ul>"
            + "".join(f"<li>{field}</li>" for field in fields)
            + "</ul></td></tr>"
            for day, fields in groups
        )
        + "</table>"
    )


def rutgers(rows, title="Economics (PHD) New Brunswick"):
    return (
        f"<h1>{title}</h1><h2>Deadlines</h2>"
        "<table><tr><th></th><th>U.S.</th><th>Non-U.S.</th></tr>"
        + "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>"
                  for row in rows)
        + "</table><h2>The School of Graduate Studies - New Brunswick</h2>"
    )


def columbia(value, title="Economics, PhD", label="Deadline for Fall Admission:"):
    return (
        f"<h1>{title}</h1><h2>Application Requirements</h2>"
        f"<table><tr><th>{label}</th><td>{value}</td></tr>"
        "<tr><th>Letters of Recommendation:</th><td>3</td></tr></table>"
    )


class OfficialUSCalendarTests(unittest.TestCase):
    def extract(self, html, url, now=NOW):
        return collect_official_deadline(html, source_url=url, now=now)

    def test_princeton_economics_exact_subject_and_explicit_calendar_year(self):
        page = princeton([("November 15*", ["Psychology"]),
                          ("December 1", ["Economics", "History"]),
                          ("December 15", ["Finance", "Applied Economics"])])
        status, day, excerpt = self.extract(page, PRINCETON)
        self.assertEqual((status, day), ("verified", "2026-12-01"))
        self.assertIn("December 1, 2026", excerpt)
        self.assertIn("Economics", excerpt)

    def test_princeton_subject_can_move_in_later_cycle(self):
        page = princeton([("December 15", ["Economics"])], year=2027)
        self.assertEqual(self.extract(page, PRINCETON, datetime(2027, 11, 1, tzinfo=UTC))[:2],
                         ("verified", "2027-12-15"))

    def test_princeton_rejects_yearless_stale_wrong_or_conflicting_groups(self):
        for page, url in (
            (princeton([("December 1", ["Economics"])], include_year=False), PRINCETON),
            (princeton([("December 1", ["Economics"])], year=2025), PRINCETON),
            (princeton([("December 1", ["Applied Economics"])]), PRINCETON),
            (princeton([("December 1, 2027", ["Economics"])]), PRINCETON),
            (princeton([("December 1", ["Economics"])]), PRINCETON.replace(
                "gradschool.princeton.edu", "other.example.edu")),
            (princeton([("December 31", ["Economics"]), ("December 1", ["Economics"])]),
             PRINCETON),
        ):
            with self.subTest(page=page, url=url):
                self.assertNotEqual(self.extract(page, url)[0], "verified")

    def test_rutgers_exact_current_fall_and_both_applicant_groups(self):
        rows = [("Fall 2026", "Jan 15, 2026", "Jan 15, 2026"),
                ("Fall 2027", "Jan 15, 2027", "Jan 15, 2027"),
                ("Fall 2028", "Jan 15, 2028", "Jan 15, 2028")]
        self.assertEqual(self.extract(rutgers(rows), RUTGERS)[:2],
                         ("verified", "2027-01-15"))

    def test_rutgers_incomplete_or_conflicting_current_rows_fail_closed(self):
        current = ("Fall 2027", "Jan 15, 2027", "Jan 15, 2027")
        for rows, title, url in (
            ([("Fall 2028", "Jan 15, 2028", "Jan 15, 2028")],
             "Economics (PHD) New Brunswick", RUTGERS),
            ([("Fall 2027", "Jan 15, 2027", "Jan 20, 2027")],
             "Economics (PHD) New Brunswick", RUTGERS),
            ([current, ("Fall 2027", "Jan 15, 2027", "TBA")],
             "Economics (PHD) New Brunswick", RUTGERS),
            ([current, ("Fall 2027", "Jan 18, 2027", "Jan 18, 2027")],
             "Economics (PHD) New Brunswick", RUTGERS),
            ([current], "Economics (MA) New Brunswick", RUTGERS),
            ([current], "Economics (PHD) Newark", RUTGERS),
            ([current], "Economics (PHD) New Brunswick", RUTGERS.replace("4gNmQAI", "4gLxQAI")),
        ):
            with self.subTest(rows=rows, title=title, url=url):
                self.assertNotEqual(self.extract(rutgers(rows, title), url)[0], "verified")

    def test_columbia_us_numeric_date_only_from_economics_phd_fall_deadline(self):
        status, day, excerpt = self.extract(columbia("12/3/2026"), COLUMBIA)
        self.assertEqual((status, day), ("verified", "2026-12-03"))
        self.assertIn("2026-12-03", excerpt)
        for page, url in (
            (columbia("12/3"), COLUMBIA),
            (columbia("12/3/2025"), COLUMBIA),
            (columbia("12/3/2026", title="Economics, MA"), COLUMBIA),
            (columbia("12/3/2026", label="Funding deadline:"), COLUMBIA),
            (columbia("12/3/2026"), COLUMBIA.replace("www.gsas.columbia.edu", "other.example.edu")),
        ):
            with self.subTest(page=page, url=url):
                self.assertNotEqual(self.extract(page, url)[0], "verified")


if __name__ == "__main__":
    unittest.main()
