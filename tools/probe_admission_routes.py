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
    "lmu": "https://www.econ.lmu.de/en/faculty/mgse/program-application/",
    "aarhus": (
        "https://studerende.au.dk/en/studies/subject-portals/business-administration/"
        "currently/events/event/artikel/information-meeting-about-the-phd-programme-in-economics-2"
    ),
    "bonn": "https://www.econ.uni-bonn.de/bgse/en/doctoral-program/program-overview",
    "barcelona": "https://www.ub.edu/school-economics/phd-in-economics/",
    "sciences_po": "https://www.sciencespo.fr/ecole-recherche/en/admissions/phd/",
    "kiel": (
        "https://www.uni-kiel.de/en/wiso/faculty/doctorate-habilitation/"
        "doctoral-programme-quantitative-economics/structure-and-sequence"
    ),
    "nagoya": "https://www.nagoya-cu.ac.jp/admissions/graduate/schedule/",
    "jonkoping": (
        "https://ju.se/en/about-us/jonkoping-international-business-school/"
        "research/doctoral-programmes"
    ),
    "sse": "https://www.hhs.se/education/phd/economics/economics-application/",
    "gsefm": "https://www.gsefm.eu/applicants/application-dossiers-and-deadlines",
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
        return {"bytes": len(data), "kind": "robots"}
    html = data.decode("utf-8", errors="replace")
    problem = checker.official_html_response_problem(html, max_bytes=checker.MAX_HTML_BYTES)
    summary = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
               "integrity_problem": problem}
    if not problem:
        parsed = checker.PageText()
        parsed.feed(html[:checker.MAX_HTML_BYTES])
        summary["headings"] = parsed.headings[:8]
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
