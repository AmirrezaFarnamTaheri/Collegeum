"""LMU's explicitly dated doctoral application window, not a course cutoff."""
import unittest
from datetime import UTC, datetime

from tools.update_phd_admissions import collect_official_deadline

NOW = datetime(2026, 12, 4, tzinfo=UTC)
LMU = "https://www.econ.lmu.de/en/faculty/mgse/program-application/"
HTML = """
<h1>All about the program</h1>
<h2>Application Fast Facts</h2>
<ul><li>Applications are only accepted through our online tool. The tool
will be open from December 2, 2026 until January 31, 2027.</li></ul>
<h2>Application Guide</h2>
<p>Our doctoral program requires knowledge in economics at master's level.</p>
<p>The GRE score report is sent directly to the MGSE.</p>
"""


class MunichApplicationWindowTests(unittest.TestCase):
    def test_explicit_window_selects_closing_date(self):
        self.assertEqual(
            collect_official_deadline(HTML, now=NOW, source_url=LMU)[:2],
            ("verified", "2027-01-31"),
        )

    def test_rejects_undated_reversed_and_conflicting_windows(self):
        for html in (
            HTML.replace("January 31, 2027", "January 31"),
            HTML.replace("December 2, 2026", "February 2, 2027"),
            HTML.replace("</ul>", "<li>Applications are only accepted through our "
                         "online tool. The tool will be open from December 2, 2026 "
                         "until February 28, 2027.</li></ul>"),
            HTML.replace("Application Fast Facts", "Master's Application Fast Facts"),
            HTML.replace("Applications are only accepted through our online tool.",
                         "Course registration is accepted through our online tool."),
        ):
            with self.subTest(html=html):
                self.assertNotEqual(
                    collect_official_deadline(html, now=NOW, source_url=LMU)[0],
                    "verified",
                )

    def test_markup_split_punctuation_keeps_the_application_role(self):
        html = HTML.replace("online tool.", '<a href="/tool">online tool</a>.')
        self.assertEqual(
            collect_official_deadline(html, now=NOW, source_url=LMU)[:2],
            ("verified", "2027-01-31"),
        )

    def test_live_flattened_application_facts_paragraph(self):
        html = HTML.replace(
            '<ul><li>', '<p>',
        ).replace(
            '</li></ul>', ' Our program is extremely competitive. Answers are in our FAQs.</p>',
        ).replace("online tool.", '<a href="/tool">online tool</a>.')
        self.assertEqual(
            collect_official_deadline(html, now=NOW, source_url=LMU)[:2],
            ("verified", "2027-01-31"),
        )
        self.assertNotEqual(
            collect_official_deadline(
                html.replace("FAQs.", "FAQs. New closing date: February 28, 2027."),
                now=NOW, source_url=LMU,
            )[0], "verified",
        )

    def test_expired_window_is_not_current(self):
        self.assertNotEqual(
            collect_official_deadline(
                HTML, now=datetime(2027, 2, 1, tzinfo=UTC), source_url=LMU,
            )[0],
            "verified",
        )
