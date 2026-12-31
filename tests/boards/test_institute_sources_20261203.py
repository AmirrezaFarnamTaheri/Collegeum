"""Reviewed institute contracts: identity, bounded evidence, empty and blocked states."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from predoc_pipeline.boards.config import load_board_sources
from predoc_pipeline.boards.http import FetchError
from predoc_pipeline.boards.scrapers import SCRAPERS
from predoc_pipeline.boards.scrapers.base import SourceSkipped

FIXTURES = Path("tests/fixtures/boards/institutes_20261203")


def cfg(name):
    return next(s for s in load_board_sources("config/sources.toml") if s.name == name)


class Pages:
    def __init__(self, pages=None, *, deny=False):
        self.pages = pages or {}
        self.requests = []
        self.deny = deny

    def set_host_interval(self, url, seconds):
        pass

    async def request(self, method, url, **kwargs):
        self.requests.append(url)
        if url.endswith("/robots.txt"):
            return httpx.Response(
                200,
                text="User-agent: *\nDisallow: /" if self.deny else "User-agent: *\nAllow: /",
                request=httpx.Request(method, url),
            )
        value = self.pages[url]
        if isinstance(value, Exception):
            raise value
        return httpx.Response(200, text=value, request=httpx.Request(method, url))


def scraper(name, pages=None, **kwargs):
    source = cfg(name)
    return SCRAPERS[source.type](source, Pages(pages, **kwargs))


def listing(name, key):
    s = scraper(name)
    posts = s.parse_postings(
        [(cfg(name).opt("url"), (FIXTURES / f"{key}_listing.html").read_text(encoding="utf-8"))]
    )
    return s, posts


def test_liser_uses_search_results_and_preserves_numeric_identity():
    s, posts = listing("liser_luxembourg_jobs", "liser")
    assert cfg(s.name).enabled and not cfg(s.name).field_implied
    assert len(posts) == 6
    assert len({p.extra["official_requisition_id"] for p in posts}) == 6
    assert all("/job/" in p.url and p.extra["official_detail_required"] for p in posts)


def test_discovery_rejects_directory_links_conflicting_ids_and_foreign_hosts():
    s = scraper("liser_luxembourg_jobs")
    base = cfg(s.name).opt("url")
    html = '<h1>Search results for "".</h1><table id="searchresults"><tr class="data-row"><td><a class="jobTitle-link" href="/job/Research-Assistant/123456789/">Research Assistant</a></td></tr><tr class="data-row"><td><a class="jobTitle-link" href="/job/Research-Officer/123456789/">Research Officer</a></td></tr><tr class="data-row"><td><a class="jobTitle-link" href="https://evil.example/job/Research-Assistant/987654321/">Research Assistant</a></td></tr></table>'
    assert s.parse_postings([(base, html)]) == []
    assert s.discovery_parse_errors


def test_liser_details_exclude_institute_biography_from_subject_evidence():
    s, posts = listing("liser_luxembourg_jobs", "liser")
    p = next(p for p in posts if p.extra["official_requisition_id"] == "1379317755")
    html = (FIXTURES / "liser_detail.html").read_text(encoding="utf-8")
    s.http.pages[p.extra["official_original_url"]] = html
    text = asyncio.run(s.fetch_detail(p))
    assert text and p.extra["official_detail_verified"]
    assert "Your Role" in p.extra["official_subject_text"]
    assert "About LISER" not in p.extra["official_subject_text"]
    assert "Cookie Consent" not in text


def test_mismatched_title_or_redirect_cannot_verify_details():
    s, posts = listing("liser_luxembourg_jobs", "liser")
    p = next(p for p in posts if p.extra["official_requisition_id"] == "1379317755")
    s.http.pages[p.extra["official_original_url"]] = (
        '<h1>Research Assistant</h1><span itemprop="description">'
        + "Economics research. " * 20
        + "</span>"
    )
    with pytest.raises(ValueError):
        asyncio.run(s.fetch_detail(p))
    assert not p.extra.get("official_detail_verified")


def test_vatt_empty_requires_same_employer_zero_total_and_notice():
    s, posts = listing("vatt_finland_jobs", "vatt")
    assert posts == [] and s.verified_empty_evidence
    html = (FIXTURES / "vatt_listing.html").read_text(encoding="utf-8")
    for wrong in [
        html.replace('"222"', '"223"'),
        html.replace('total="0"', 'total="2"'),
        html.replace("Ei tuloksia", "Loading"),
    ]:
        other = scraper("vatt_finland_jobs")
        with pytest.raises(ValueError):
            other.parse_postings([(cfg(other.name).opt("url"), wrong)])
        assert not other.verified_empty_evidence


def test_iab_and_diw_keep_real_fragment_ids_but_remain_blocked():
    for name, key, count in [("iab_germany_labour", "iab", 4), ("diw_berlin", "diw", 2)]:
        s, posts = listing(name, key)
        assert len(posts) == count
        assert all(p.extra["official_requisition_id"] for p in posts)
        assert not cfg(name).enabled
        assert "robots" in cfg(name).opt("note").lower()
        assert not s.verified_empty_evidence


def test_robots_denial_stops_before_job_fetch():
    s, posts = listing("liser_luxembourg_jobs", "liser")
    s.http.deny = True
    with pytest.raises(FetchError):
        asyncio.run(s.fetch_detail(posts[0]))
    assert s.http.requests == ["https://jobs.liser.lu/robots.txt"]
    with pytest.raises(FetchError):
        asyncio.run(s.fetch_detail(posts[1]))
    assert len(s.http.requests) == 1


def test_rfberlin_and_mpidr_discover_real_jobs_only():
    for name, key, count in [
        ("rfberlin_research", "rfberlin", 3),
        ("mpi_demographic_research", "mpidr", 3),
    ]:
        s, posts = listing(name, key)
        assert len(posts) == count
        assert s.requires_verified_detail
        assert all(p.url != cfg(name).opt("url") for p in posts)


def test_ifn_guidance_is_monitored_without_becoming_a_job_or_confirmed_zero():
    s = scraper("ifn_stockholm_research")
    html = (FIXTURES / "ifn_listing.html").read_text(encoding="utf-8")
    with pytest.raises(SourceSkipped, match="guidance"):
        s.parse_postings([(cfg(s.name).opt("url"), html)])
    assert not s.verified_empty_evidence


def test_wifo_broadens_role_discovery_without_admitting_pool_or_alerts():
    s = scraper("wifo_austria_jobs")
    base = cfg(s.name).opt("url")
    html = "<h1>Career at WIFO</h1><h2>Current vacancies</h2>" + "".join(
        f'<article><h5><a href="https://www.wifo.ac.at/en/news/{slug}/">{title}</a></h5></article>'
        for slug, title in [
            ("wifo-is-looking-for-a-research-assistant", "Research Assistant in Labour Economics"),
            ("wifo-is-looking-for-a-phd-candidate", "PhD Candidate, Prae-Doc"),
            ("wifo-is-looking-for-an-economist", "Don't miss any job offers"),
            ("wifo-applicant-pool", "WIFO Applicant Pool of Interest"),
        ]
    )
    posts = s.parse_postings([(base, html)])
    assert [p.title for p in posts] == [
        "Research Assistant in Labour Economics",
        "PhD Candidate, Prae-Doc",
    ]
    assert not s.discovery_parse_errors


def test_source_registry_includes_each_mpi_separately_and_explicit_restrictions():
    names = [
        "mpi_demographic_research",
        "mpi_study_societies",
        "mpi_behavioral_economics",
        "mpi_innovation_competition",
        "mpi_tax_public_finance",
        "mpi_geoanthropology",
        "pik_potsdam_research",
    ]
    for name in names:
        source = cfg(name)
        assert not source.field_implied
        assert source.opt("note")
    assert not cfg("pik_potsdam_research").enabled
    assert not cfg("mpi_study_societies").enabled


def test_tax_pdf_source_remains_disabled_when_documents_are_disallowed():
    assert not cfg("mpi_tax_public_finance").enabled
    assert "robots" in cfg("mpi_tax_public_finance").opt("note")


def test_rfberlin_doctoral_call_keeps_phases_and_application_requirements():
    s, posts = listing("rfberlin_research", "rfberlin")
    post = next(p for p in posts if p.extra["official_requisition_id"] == "phd-27")
    s.http.pages[post.extra["official_original_url"]] = (
        FIXTURES / "rfberlin_phd_detail.html"
    ).read_text(encoding="utf-8")
    asyncio.run(s.fetch_detail(post))
    assert post.extra["official_detail_verified"]
    subject = post.extra["official_subject_text"]
    assert "Semesters 1-3" in subject and "Semesters 4-10" in subject
    assert "German language skills are not required" in subject
    assert "Success Stories" not in subject


def test_innovation_pdf_preserves_enrolment_and_separate_vacancy_identities(monkeypatch):
    s, posts = listing("mpi_innovation_competition", "mpi_innovation")
    assert len(posts) == 2 and len({p.extra["official_requisition_id"] for p in posts}) == 2
    monkeypatch.setattr(
        "predoc_pipeline.utils.pdf.extract_pdf_text",
        lambda data, max_chars: (FIXTURES / "mpi_innovation_detail.txt").read_text(encoding="utf-8"),
    )
    original_request = s.http.request

    async def request(method, url, **kwargs):
        if url.endswith("/robots.txt"):
            return await original_request(method, url, **kwargs)
        return httpx.Response(
            200,
            content=b"%PDF-1.7 reviewed parser fixture",
            headers={"content-type": "application/pdf"},
            request=httpx.Request(method, url),
        )

    s.http.request = request
    post = next(p for p in posts if "MPI_IER" in p.extra["official_requisition_id"])
    asyncio.run(s.fetch_detail(post))
    assert post.extra["official_detail_verified"]
    assert "Enrolled at a German University" in post.extra["official_subject_text"]
    assert "Directors:" not in post.extra["official_subject_text"]
