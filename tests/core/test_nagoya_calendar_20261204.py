"""Nagoya City University: expand the official doctoral table's actual spans."""
from __future__ import annotations

import unittest
from datetime import UTC, datetime

from tools.update_phd_admissions import collect_official_deadline, investigate_official_pages

NOW = datetime(2026, 12, 4, tzinfo=UTC)
URL = "https://www.nagoya-cu.ac.jp/admissions/graduate/schedule/"
ROOT = "https://www.nagoya-cu.ac.jp/english/faculty/admissions/econ/"
HTML = """
<h1>大学院入学試験日程</h1>
<h2>令和8年度(2026年度)実施 大学院募集日程</h2>
<h3>経済学研究科</h3>
<div>博士後期課程</div>
<table>
<tr><td colspan="4">募集人員</td><td>出願期間(注1)</td><td>試験日</td><td>合格発表</td></tr>
<tr><td colspan="2">令和8年10月1日入学</td><td colspan="2">若干名(注5)</td>
<td>令和8年5月21日から5月28日</td><td>令和8年6月27日</td><td>令和8年7月17日</td></tr>
<tr><td rowspan="3">令和9年4月1日入学</td><td rowspan="2">早期修了プログラム</td>
<td>夏季選抜</td><td rowspan="2">若干名</td><td>令和8年7月16日から7月23日</td>
<td>令和8年8月29日</td><td>令和8年9月18日</td></tr>
<tr><td>冬季選抜</td><td rowspan="2">令和9年1月21日から1月27日</td>
<td rowspan="2">令和9年2月13日</td><td>令和9年3月4日</td></tr>
<tr><td>一般選抜</td><td colspan="2">5名（一般選抜・早期修了プログラムとあわせて）</td>
<td>令和9年3月4日</td></tr>
</table>
<div>外国人研究生</div><table><tr><td>令和9年1月21日から1月27日</td></tr></table>
<h3>人間文化研究科</h3>
"""


class NagoyaCalendarTests(unittest.TestCase):
    def test_explicit_reiwa_date_for_general_doctoral_selection(self):
        result = collect_official_deadline(HTML, now=NOW, source_url=URL)
        self.assertEqual(result[:2], ("verified", "2027-01-27"))
        self.assertIn("令和9年1月21日から1月27日", result[2])
        self.assertIn("2027-01-27", result[2])

    def test_requires_economics_later_doctoral_phase_and_general_selection(self):
        for html in (
            HTML.replace("経済学研究科", "医学研究科"),
            HTML.replace("博士後期課程", "博士前期課程"),
            HTML.replace("<td>一般選抜</td>", "<td>研究生</td>"),
            HTML.replace('<td rowspan="2">令和9年1月21日から1月27日</td>',
                         '<td>令和9年1月21日から1月27日</td>'),
            HTML.replace("令和9年1月21日から1月27日", "1月21日から1月27日"),
            HTML.replace("令和9年1月21日から1月27日", "令和9年1月28日から1月27日"),
        ):
            with self.subTest(html=html):
                self.assertNotEqual(
                    collect_official_deadline(html, now=NOW, source_url=URL)[0], "verified",
                )

    def test_expired_date_is_not_current(self):
        self.assertNotEqual(
            collect_official_deadline(
                HTML, now=datetime(2027, 1, 28, tzinfo=UTC), source_url=URL,
            )[0], "verified",
        )

    def test_reviewed_english_seed_reserves_japanese_calendar_visit(self):
        pages = {ROOT: "<h1>Graduate School of Economics</h1>", URL: HTML}
        requested = []

        def fetch(url):
            requested.append(url)
            if url not in pages:
                raise OSError("not in fixture")
            return pages[url], url

        result = investigate_official_pages(
            ROOT, now=NOW, fetch_html=fetch, robots_allowed=lambda _: True, max_pages=2,
        )
        self.assertEqual(requested, [ROOT, URL])
        self.assertEqual(result["deadline_iso"], "2027-01-27")
        self.assertEqual(result["evidence_url"], URL)
        denied = investigate_official_pages(
            ROOT, now=NOW, fetch_html=fetch, robots_allowed=lambda url: url != URL, max_pages=2,
        )
        self.assertNotEqual(denied["status"], "verified")
