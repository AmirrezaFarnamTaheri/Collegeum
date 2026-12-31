"""Replay the public MPI widgets without storing their browser client keys."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from predoc_pipeline.boards.config import load_board_sources
from predoc_pipeline.boards.scrapers.bite_jobs import BiteJobsScraper

KEY = "a" * 40


def cfg(name):
    return next(s for s in load_board_sources("config/sources.toml") if s.name == name)


class Http:
    def __init__(self, profile, *, total=None, duplicate=False):
        self.profile, self.total, self.duplicate = profile, total, duplicate
        self.calls = []

    def set_host_interval(self, url, seconds):
        pass

    async def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if url.endswith("/robots.txt"):
            text = "User-agent: *\nAllow: /"
        elif url.endswith(".js"):
            text = (
                f'var r="{KEY}"; filters:{{channel:0}}; __BiteJobsApiV4Loaded'
                if self.profile == "behavioral"
                else f'key: "{KEY}"; api("main-listing-en", 0, "en");'
            )
        elif "postings/search" in url:
            data = json.loads(
                Path(
                    f"tests/fixtures/boards/institutes_20261203/{self.profile}_api.json"
                ).read_text(encoding="utf-8")
            )
            if self.total is not None:
                data["page"]["total"] = self.total
                if self.total == 0:
                    data["jobPostings"] = []
            if kwargs["json"]["page"]["offset"]:
                data["page"]["offset"] = kwargs["json"]["page"]["offset"]
            return httpx.Response(200, json=data, request=httpx.Request(method, url))
        else:
            text = Path(
                f"tests/fixtures/boards/institutes_20261203/{self.profile}_detail.html"
            ).read_text(encoding="utf-8")
        return httpx.Response(200, text=text, request=httpx.Request(method, url))


@pytest.mark.parametrize(
    ("profile", "name", "count"),
    [("behavioral", "mpi_behavioral_economics", 1), ("gea", "mpi_geoanthropology", 4)],
)
def test_exact_public_widget_jobs_and_matching_details(profile, name, count):
    http = Http(profile)
    s = BiteJobsScraper(cfg(name), http)
    posts, total = asyncio.run(s.run())
    assert total == len(posts) == count
    assert s.requires_verified_detail
    assert not s.discovery_parse_errors
    p = posts[0]
    text = asyncio.run(s.fetch_detail(p))
    assert text and p.extra["official_detail_verified"]
    assert p.extra["official_subject_text"]
    assert "About us" not in p.extra["official_subject_text"]
    assert p.deadline is not None


def test_mpi_zero_count_is_explicit_and_repeated_pages_fail():
    s = BiteJobsScraper(cfg("mpi_behavioral_economics"), Http("behavioral", total=0))
    assert asyncio.run(s.run()) == ([], 0)
    assert s.verified_empty_evidence
    s = BiteJobsScraper(cfg("mpi_behavioral_economics"), Http("behavioral", total=10))
    posts, _ = asyncio.run(s.run())
    assert len(posts) == 1 and s.discovery_parse_errors
    assert not s.verified_empty_evidence


def test_other_employer_host_is_rejected_even_with_matching_id():
    s = BiteJobsScraper(cfg("mpi_behavioral_economics"), Http("behavioral"))
    data = json.loads(
        Path("tests/fixtures/boards/institutes_20261203/behavioral_api.json").read_text(encoding="utf-8")
    )
    data["jobPostings"][0]["url"] = data["jobPostings"][0]["url"].replace(
        "career.coll.mpg.de", "evil.example"
    )
    assert s.parse_postings(data["jobPostings"]) == []
    assert s.discovery_parse_errors


def test_mpi_detail_requires_id_even_when_provider_url_is_valid():
    http = Http("behavioral")
    s = BiteJobsScraper(cfg("mpi_behavioral_economics"), http)
    posts, _ = asyncio.run(s.run())
    posts[0].extra.pop("bite_job_id")
    with pytest.raises(ValueError, match="identity"):
        asyncio.run(s.fetch_detail(posts[0]))
    assert not posts[0].extra.get("official_detail_verified")


def test_mpi_widget_redirect_and_boolean_pagination_fail_closed():
    for corrupt in ("redirect", "offset"):
        http = Http("behavioral")
        base_request = http.request

        async def request(method, url, *, underlying=base_request, variant=corrupt, **kwargs):
            response = await underlying(method, url, **kwargs)
            if variant == "redirect" and url.endswith(".js"):
                return httpx.Response(
                    200,
                    text=response.text,
                    request=httpx.Request(method, "https://evil.example/widget.js"),
                )
            if variant == "offset" and "postings/search" in url:
                payload = response.json()
                payload["page"]["offset"] = False
                return httpx.Response(200, json=payload, request=httpx.Request(method, url))
            return response

        http.request = request
        s = BiteJobsScraper(cfg("mpi_behavioral_economics"), http)
        if corrupt == "redirect":
            with pytest.raises(Exception, match="widget"):
                asyncio.run(s.run())
        else:
            assert asyncio.run(s.run()) == ([], 0)
            assert s.discovery_parse_errors
        assert not getattr(s, "verified_empty_evidence", False)
