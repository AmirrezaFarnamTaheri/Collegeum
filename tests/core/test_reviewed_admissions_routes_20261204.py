"""Reviewed roots are not arbitrary navigation links."""
from __future__ import annotations

import unittest
from datetime import UTC, datetime

from tools.update_phd_admissions import investigate_official_pages, select_official_links

NOW = datetime(2026, 12, 4, tzinfo=UTC)
LMU = "https://www.econ.lmu.de/en/faculty/mgse/program-application/"
HTML = """
<h1>All about the program</h1>
<h2>Application Fast Facts</h2>
<p>Applications are only accepted through our online tool. The tool will be
open from December 2, 2026 until January 31, 2027.</p>
<h2>Application Guide</h2><p>The doctoral programme is in economics.</p>
"""


class ReviewedRouteTests(unittest.TestCase):
    def test_exact_seed_with_faculty_path_is_actually_fetched(self):
        requests = []

        def fetch(url):
            requests.append(url)
            return HTML, url

        result = investigate_official_pages(
            LMU, now=NOW, fetch_html=fetch, robots_allowed=lambda _: True, max_pages=1,
        )
        self.assertEqual(requests, [LMU])
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["deadline_iso"], "2027-01-31")

    def test_reviewed_seed_still_obeys_robots(self):
        def fetch(_):
            self.fail("Denied route must not be fetched")

        result = investigate_official_pages(
            LMU, now=NOW, fetch_html=fetch, robots_allowed=lambda _: False, max_pages=1,
        )
        self.assertEqual(result["status"], "robots_disallowed")

    def test_explicit_root_does_not_authorise_non_html_or_action_paths(self):
        for suffix in ("/login", "/api/applications", "/doctoral.pdf", "/register"):
            root = "https://example.edu" + suffix

            def fetch(_):
                self.fail("Unsafe action or non-HTML route must not be fetched")

            with self.subTest(root=root):
                result = investigate_official_pages(
                    root, now=NOW, fetch_html=fetch, robots_allowed=lambda _: True,
                    max_pages=1,
                )
                self.assertEqual(result["status"], "unsafe_redirect")

    def test_generic_navigation_discovery_is_not_broadened(self):
        root = "https://example.edu/phd/economics"
        html = """
        <a href="/news/doctoral-admissions">PhD admission deadline</a>
        <a href="/faculty/economics/how-to-apply">PhD Economics application</a>
        <a href="/phd/economics/application">PhD application</a>
        """
        self.assertEqual(select_official_links(html, root),
                         [root + "/application"])

    def test_final_redirect_must_stay_on_safe_reviewed_route(self):
        for final in (
            "https://example.net/en/faculty/mgse/program-application/",
            "https://www.econ.lmu.de/en/faculty/other-programme",
            "https://www.econ.lmu.de/login",
        ):
            with self.subTest(final=final):
                result = investigate_official_pages(
                    LMU, now=NOW, fetch_html=lambda _, final=final: (HTML, final),
                    robots_allowed=lambda _: True, max_pages=1,
                )
                self.assertEqual(result["status"], "unsafe_redirect")

    def test_canonical_trailing_slash_and_www_alias_are_allowed(self):
        final = LMU.replace("www.", "").rstrip("/")
        result = investigate_official_pages(
            LMU, now=NOW, fetch_html=lambda _: (HTML, final),
            robots_allowed=lambda _: True, max_pages=1,
        )
        self.assertEqual(result["deadline_iso"], "2027-01-31")


class ReviewedAnnouncementTests(unittest.TestCase):
    def test_registered_bonn_news_path_bypasses_navigation_filter_only(self):
        root = "https://www.econ.uni-bonn.de/bgse/en/doctoral-program/program-overview"
        home = "https://www.econ.uni-bonn.de/bgse/en"
        news = ("https://www.econ.uni-bonn.de/en/news/"
                "apply-now-bgse-application-portal-open-for-2027-intake")
        pages = {
            root: ("<h1>The BGSE Program is a Structured Graduate Program in Economics (MSc/PhD)"
                   "</h1><p>Gateway to our Doctoral Program in Economics.</p>"),
            home: ('<h1>Bonn Graduate School of Economics</h1><a href="' + news +
                   '">Apply Now: BGSE Application Portal Open for 2027 Intake</a>'),
            news: ("<h1>Apply Now: BGSE Application Portal Open for 2027 Intake</h1>"
                   "<p>Are you interested in pursuing a PhD in Economics at the University of Bonn?"
                   "</p><p>Applications for the 2027 intake of the Bonn Graduate School of "
                   "Economics (BGSE) are now being accepted.</p>"
                   "<p>Application deadline: January 15, 2027</p>"),
        }
        requests = []

        def fetch(url):
            requests.append(url)
            return pages[url], url

        result = investigate_official_pages(
            root, now=NOW, fetch_html=fetch, robots_allowed=lambda _: True,
        )
        self.assertEqual(requests, [root, home, news])
        self.assertEqual(result["deadline_iso"], "2027-01-15")
        requests.clear()
        denied = investigate_official_pages(
            root, now=NOW, fetch_html=fetch, robots_allowed=lambda url: url != news,
        )
        self.assertNotEqual(denied["status"], "verified")
        self.assertNotIn(news, requests)
