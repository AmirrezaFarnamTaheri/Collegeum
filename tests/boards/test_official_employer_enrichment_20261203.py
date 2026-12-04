"""Bounded official follow-up must prove employer and vacancy identity."""
import asyncio

import httpx
import pytest

from predoc_pipeline.boards.config import EnrichConfig
from predoc_pipeline.boards.heuristics import Enricher
from predoc_pipeline.boards.http import HttpClient
from predoc_pipeline.boards.models import JobPostSchema
from predoc_pipeline.boards.scrapers.base import generic_fetch_detail

DISCOVERY = "https://www.academics.com/jobs/doctoral-monetary-economics-1234567"
OFFICIAL = "https://tu-dresden.de/jobs/w26-278"
TEXT = """<main><h1>Doctoral Position in Monetary Economics</h1>
<p>Technical University of Dresden. Reference w26-278.</p>
<p>Research on monetary economics and financial stability. Master's degree required.</p>
<p>Application deadline: 16 December 2026. Very good German and English required.</p>
</main>"""


def run_enrichment(official_body=TEXT, robots="User-agent: *\nAllow: /", redirect=None,
                   title="Doctoral Position in Monetary Economics"):
    calls = []

    def respond(request):
        calls.append(str(request.url))
        if str(request.url) == DISCOVERY:
            return httpx.Response(200, text=f'<main><h1>{title}</h1>'
                                  f'<a href="{OFFICIAL}">Official advert w26-278</a></main>')
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=robots)
        if str(request.url) == OFFICIAL:
            if redirect:
                return httpx.Response(302, headers={"Location": redirect})
            return httpx.Response(200, text=official_body)
        raise AssertionError(f"Unapproved request: {request.url}")

    post = JobPostSchema(title=title, url=DISCOVERY,
                         source="academics_com", institution="Technical University of Dresden")

    async def work():
        async with HttpClient(transport=httpx.MockTransport(respond), default_min_interval=0,
                              max_retries=0) as client:
            class Scraper:
                http = client

                async def fetch_detail(self, candidate):
                    return await generic_fetch_detail(client, candidate)

            await Enricher(EnrichConfig()).enrich_many([(Scraper(), post)])
    asyncio.run(work())
    return post, calls


def test_linked_employer_advert_enriches_without_changing_discovery_identity():
    post, calls = run_enrichment()
    assert post.url == DISCOVERY and post.source == "academics_com"
    assert post.extra["official_evidence"]["source_url"] == OFFICIAL
    assert post.extra["official_evidence"]["identity"]["match_basis"] == "employer_and_title"
    assert post.extra["final_url"] == OFFICIAL
    assert "German and English" in post.extra["detail_text"]
    assert post.deadline.isoformat() == "2026-12-16"
    assert calls == [DISCOVERY, "https://tu-dresden.de/robots.txt", OFFICIAL]


def test_same_employer_unrelated_advert_is_not_authoritative():
    post, calls = run_enrichment(official_body=TEXT.replace(
        "Doctoral Position in Monetary Economics", "Postdoctoral Position in Chemistry",
    ))
    assert OFFICIAL in calls
    assert not post.extra.get("official_evidence")


def test_robots_denial_does_not_request_official_advert():
    post, calls = run_enrichment(robots="User-agent: *\nDisallow: /jobs/")
    assert OFFICIAL not in calls
    assert not post.extra.get("official_evidence")


def test_official_redirect_cannot_escape_employer_allowlist():
    post, calls = run_enrichment(redirect="https://unrelated.example.com/private")
    assert all("unrelated.example.com" not in url for url in calls)
    assert not post.extra.get("official_evidence")


def test_http200_challenge_robots_does_not_grant_permission():
    post, calls = run_enrichment(robots="<html><title>Login</title></html>")
    assert OFFICIAL not in calls
    assert not post.extra.get("official_evidence")


def test_incompatible_roles_cannot_share_official_eligibility():
    from predoc_pipeline.boards.official_employer import _matching_title

    assert not _matching_title("Predoctoral Position in Monetary Economics",
                               "Doctoral Position in Monetary Economics")
    assert not _matching_title("Research Assistant in Monetary Economics",
                               "Doctoral Position in Monetary Economics")


@pytest.mark.parametrize("postdoc", ["Post-doctoral", "Post doctoral", "Post-Doc"])
def test_spaced_postdoctoral_role_cannot_enrich_a_similar_doctoral_advert(postdoc):
    title = "Doctoral Researcher in Climate Risk Economics and Data Science"
    heading = title.replace("Doctoral", postdoc)
    post, _ = run_enrichment(
        official_body=TEXT.replace("Doctoral Position in Monetary Economics", heading),
        title=title,
    )
    assert not post.extra.get("official_evidence")


def test_directory_with_multiple_adverts_cannot_supply_single_vacancy_facts():
    post, _ = run_enrichment(official_body=TEXT + "<h1>Doctoral Position in Chemistry</h1>")
    assert not post.extra.get("official_evidence")


def test_official_robot_identity_matches_every_request_including_retry():
    from predoc_pipeline.boards.official_employer import OfficialEmployerEnricher

    observed = []
    attempts = 0

    def respond(request):
        nonlocal attempts
        observed.append(request.headers["User-Agent"])
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: Collegeum\nAllow: /\n\n"
                                           "User-agent: *\nDisallow: /\n")
        attempts += 1
        return httpx.Response(503) if attempts == 1 else httpx.Response(200, text=TEXT)

    async def work():
        post = JobPostSchema(title="Doctoral Position in Monetary Economics", url=DISCOVERY,
                             source="academics_com", institution="TU Dresden",
                             extra={"official_candidate_urls": [OFFICIAL]})
        async with HttpClient(transport=httpx.MockTransport(respond), default_min_interval=0,
                              max_retries=1, backoff_base=0) as client:
            await OfficialEmployerEnricher(EnrichConfig()).enrich(client, post)
    asyncio.run(work())
    assert len(observed) == 3
    assert all(agent.startswith("Collegeum/") for agent in observed)


def test_employer_robots_redirect_must_stay_on_original_origin():
    from predoc_pipeline.boards.official_employer import OfficialEmployerEnricher

    calls = []

    def respond(request):
        calls.append(str(request.url))
        if str(request.url) == "https://tu-dresden.de/robots.txt":
            return httpx.Response(302, headers={
                "Location": "https://jobs.tu-dresden.de/robots.txt",
            })
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        return httpx.Response(200, text=TEXT)

    async def work():
        post = JobPostSchema(title="Doctoral Position in Monetary Economics", url=DISCOVERY,
                             source="academics_com", institution="TU Dresden",
                             extra={"official_candidate_urls": [OFFICIAL]})
        async with HttpClient(transport=httpx.MockTransport(respond), default_min_interval=0,
                              max_retries=0) as client:
            await OfficialEmployerEnricher(EnrichConfig()).enrich(client, post)
        assert not post.extra.get("official_evidence")

    asyncio.run(work())
    assert calls == ["https://tu-dresden.de/robots.txt"]


@pytest.mark.parametrize("status", [401, 403, 429])
def test_employer_denial_stops_other_candidates_in_same_run(status):
    from predoc_pipeline.boards.official_employer import OfficialEmployerEnricher

    calls = []
    second = "https://tu-dresden.de/jobs/w26-279"

    def respond(request):
        calls.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        if str(request.url) == OFFICIAL:
            return httpx.Response(status)
        return httpx.Response(200, text=TEXT)

    async def work():
        enricher = OfficialEmployerEnricher(EnrichConfig())
        posts = [
            JobPostSchema(title="Doctoral Position in Monetary Economics",
                          url=DISCOVERY + str(i), source="academics_com",
                          institution="TU Dresden", extra={"official_candidate_urls": [url]})
            for i, url in enumerate([OFFICIAL, second])
        ]
        async with HttpClient(transport=httpx.MockTransport(respond), default_min_interval=0,
                              max_retries=1, backoff_base=0) as client:
            for post in posts:
                await enricher.enrich(client, post)
        assert all(not post.extra.get("official_evidence") for post in posts)

    asyncio.run(work())
    assert calls == ["https://tu-dresden.de/robots.txt", OFFICIAL]
