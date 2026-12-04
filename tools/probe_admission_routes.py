"""Read-only, bounded diagnostics for known official admissions source failures.

The production checker owns every request, timeout and robots decision. This
probe records response identity and rejection stages without fetching blocked
redirects, changing publication state, or storing complete source documents.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit

if __package__:
    from . import update_phd_admissions as checker
else:
    import update_phd_admissions as checker

TARGETS = {
    "us-university-of-hawaii-at-manoa-economics-phd": "https://www.economics.hawaii.edu/grad/prospective.html",
    "se-uppsala-university-economics-phd": "https://www.uu.se/en/department/economics/education/phd-programme-in-economics/applications-and-admissions",
    "us-washington-state-university-economics-phd": "https://gradschool.wsu.edu/degrees/doctor-of-philosophy-economics/",
    "se-lund-university-economics-phd": "https://www.lusem.lu.se/organisation/department-economics/doctoral-studies-department-economics/application-phd-programme-economics",
    "us-colorado-state-university-economics-phd": "https://economics.colostate.edu/graduate/graduate-admissions-and-funding/",
    "uk-aston-university-economics-phd": "https://www.aston.ac.uk/study/courses/phd-aston-business-school",
    "jp-tohoku-university-economics-phd": "https://www.econ.tohoku.ac.jp/en/gpem/gpem-admission",
    "in-christ-university-economics-phd": "https://brc.christuniversity.in/courses/ODYz",
    "ca-concordia-university-economics-phd": "https://www.concordia.ca/academics/graduate/economics-phd.html?share=1",
    "br-fgv-epge-brazilian-school-of-economics-and-finance-economics-phd": "https://www.epge.fgv.br/en/graduate/doctorate-and-masters-in-economics/admission",
    "pt-nova-school-of-business-and-economics-economics-phd": "https://www.novasbe.unl.pt/en/programs/apply/phds/admission",
    "us-southern-methodist-university-economics-phd": "https://www.smu.edu/dedman/academics/departments/economics/graduate/phd/apply",
    "uk-swansea-university-economics-phd": "https://www.swansea.ac.uk/postgraduate/research/social-sciences/economics/phd-mphil-economics/#how-to-apply=is-expanded",
    "us-washington-university-in-st-louis-economics-phd": "https://gradstudies.artsci.washu.edu/browse/economics",
    "ca-york-university-economics-phd": "https://futurestudents.yorku.ca/graduate/programs/economics",
    "de-university-of-hohenheim-economics-phd": "https://wiso.uni-hohenheim.de/en/doctoral-program",
    "ca-carleton-university-economics-phd": "https://carleton.ca/economics/phd-requirements-for-international-applicants/",
    "za-university-of-pretoria-economics-phd": "https://www.up.ac.za/economics/postgraduate-studies-0",
    "cn-fudan-university-economics-phd": "https://econ.fudan.edu.cn/en/About/Introduction.htm",
    "th-national-institute-of-development-administration-economics-phd": "https://nida.ac.th/en/phd/economics/",
    "ip_paris": "https://www.ip-paris.fr/en/education/phd-track/phd-track-economics",
    "ip_paris_calendar": "https://www.ip-paris.fr/en/education/graduate-programs/phd-track",
    "qmul": "https://www.qmul.ac.uk/sef/postgraduate/phd/mres/",
    "qmul_mres": "https://www.qmul.ac.uk/postgraduate/taught/coursefinder/courses/economics-2-years-mres/index.html",
    "sse_scope": "https://www.hhs.se/education/phd/economics/",
    "tse": "https://www.tse-fr.eu/doctoral-program",
    "jonkoping": "https://ju.se/en/about-us/jonkoping-international-business-school/research/doctoral-programmes/phd-programme-in-economics"
}
INTEREST = re.compile(
    r"deadline|application (?:period|opens|closes|window)|join the programme|"
    r"supervis|formal applications|admissions timeline|apply now|"
    r"経済学研究科|博士後期課程|出願期間|一般選抜|冬季選抜", re.I,
)


def public_url(value: str) -> str:
    """Never include query strings, userinfo, fragments or private headers."""
    try:
        parts = urlsplit(value)
        return urlunsplit((parts.scheme, parts.hostname or "", parts.path[:300], "", ""))
    except ValueError:
        return "<invalid URL>"


def body_summary(data: bytes, url: str) -> dict:
    if urlsplit(url).path == "/robots.txt":
        policy = checker.urllib.robotparser.RobotFileParser()
        try:
            checker.parse_official_robots(data, policy)
            valid = True
        except ValueError:
            valid = False
        return {"bytes": len(data), "kind": "robots", "valid_policy": valid}
    html = data.decode("utf-8", errors="replace")
    problem = checker.official_html_response_problem(html, max_bytes=checker.MAX_HTML_BYTES)
    summary = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
               "integrity_problem": problem}
    if not problem:
        parsed = checker.PageText()
        parsed.feed(html[:checker.MAX_HTML_BYTES])
        summary["headings"] = parsed.headings[:8]
        # Capture bounded local structure, including link-split punctuation and
        # multi-line calendar rows, without persisting complete source pages.
        route = urlsplit(url).path
        if any(marker in route for marker in (
            "/mgse/", "apply-now-phd", "/admissions/phd/", "phd-track",
            "/sef/postgraduate/phd/", "economics-2-years-mres", "doctoral-program",
        )):
            interesting = re.compile(
                r"Application Fast Facts|application (?:tool|portal)|Formal applications|"
                r"have two periods|First period|Second period|Admissions timeline|"
                r"admissions? campaign|no later than|admission decision|"
                r"application period|academic year|application deadline|funding stream|"
                r"Economics, Law and Political Science|Interview schedule", re.I,
            )
            blocks = parsed.tagged_blocks
            indexes = {j for i, (_, value) in enumerate(blocks) if interesting.search(value)
                       for j in range(max(0, i - 1), min(len(blocks), i + 4))}
            summary["calendar_context"] = [
                [blocks[i][0], blocks[i][1][:480]] for i in sorted(indexes)[:65]
            ]
        if "/admissions/graduate/schedule" in route:
            blocks = parsed.tagged_blocks
            for i, (tag, value) in enumerate(blocks):
                if tag == "h3" and value == "経済学研究科":
                    end = next((j for j in range(i + 1, len(blocks))
                                if blocks[j][0] == "h3"), len(blocks))
                    summary["economics_schedule"] = blocks[i:min(end, i + 120)]
                    # Capture only the economics table's public labels, cell spans
                    # and text, not the surrounding page or unrelated programmes.
                    summary["economics_table_markup"] = [
                        re.sub(r"<(?!/?(?:table|tr|th|td|br)\b)[^>]+>", "", table,
                               flags=re.I)[:4500]
                        for table in re.findall(r"<table\b[^>]*>.*?</table>", html,
                                                flags=re.I | re.S)
                        if "早期修了プログラム" in table and "一般選抜" in table
                        and "出願期間" in table
                    ][:2]
                    break
        summary["markers"] = [
            {"tag": tag, "text": value[:180]} for tag, value in parsed.tagged_blocks
            if INTEREST.search(value)
        ][:24]
    return summary


def inspect(url: str, now: datetime) -> dict:
    requests = []
    redirects = []
    original_read = checker._read_url
    original_redirect = checker.OfficialOnlyRedirect

    class TracedRedirect(original_redirect):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            redirects.append({"source": public_url(req.full_url), "target": public_url(newurl),
                              "status": code})
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    def traced_read(source, **kwargs):
        item = {"url": public_url(source)}
        requests.append(item)
        try:
            status, data, final = original_read(source, **kwargs)
        except (OSError, ValueError, UnicodeError) as error:
            item["error"] = type(error).__name__
            if isinstance(error, HTTPError):
                item["status"] = error.code
            elif isinstance(error, URLError):
                item["reason_type"] = type(error.reason).__name__
            elif isinstance(error, ValueError) and str(error) in {
                "unsafe_redirect", "robots_disallowed_redirect", "response_too_large",
            }:
                item["reason"] = str(error)
            raise
        item.update(status=status, final_url=public_url(final),
                    body=body_summary(data, final))
        return status, data, final

    with patch.object(checker, "_read_url", traced_read), patch.object(
        checker, "OfficialOnlyRedirect", TracedRedirect,
    ):
        result = checker.check_official_url(url, now=now)
    return {
        "source": public_url(url), "status": result["status"],
        "deadline_iso": result.get("deadline_iso"),
        "investigated_urls": [public_url(u) for u in result.get("investigated_urls", [])],
        "requests": requests, "redirects": redirects,
    }


def main():
    now = datetime.now(UTC)
    results = {name: inspect(url, now) for name, url in TARGETS.items()}
    report = {"checked_at": now.isoformat(), "sources": results}
    path = Path("build/admissions-route-probe.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
