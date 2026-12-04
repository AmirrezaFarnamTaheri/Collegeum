"""Official source permissions apply before every redirected network request."""

import asyncio

import httpx
import pytest

from predoc_pipeline.boards.http import FetchError, HttpClient
from predoc_pipeline.boards.scrapers.public_access import PublicAccess

ORIGIN = "https://jobs.liser.lu"


def run_request(respond, url=ORIGIN + "/search/"):
    calls = []

    def record(request):
        calls.append(request)
        return respond(request)

    async def work():
        async with HttpClient(
            transport=httpx.MockTransport(record), default_min_interval=0, max_retries=0,
        ) as client:
            return await PublicAccess(client).request("GET", url)

    return work, calls


def test_redirect_to_disallowed_path_stops_before_fetching_it():
    def respond(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private/")
        if request.url.path == "/search/":
            return httpx.Response(302, headers={"Location": "/private/job/123"})
        return httpx.Response(200, text="Restricted vacancy")

    work, calls = run_request(respond)
    with pytest.raises(FetchError, match="robots"):
        asyncio.run(work())
    assert [str(call.url) for call in calls] == [ORIGIN + "/robots.txt", ORIGIN + "/search/"]


def test_redirect_to_another_host_requires_its_own_robots_permission():
    def respond(request):
        if request.url.path == "/robots.txt":
            policy = "Disallow: /" if request.url.host == "ats.example.org" else "Allow: /"
            return httpx.Response(200, text="User-agent: *\n" + policy)
        if request.url.host == "jobs.liser.lu":
            return httpx.Response(302, headers={"Location": "https://ats.example.org/job/123"})
        return httpx.Response(200, text="Restricted vacancy")

    work, calls = run_request(respond)
    with pytest.raises(FetchError, match="robots"):
        asyncio.run(work())
    assert [str(call.url) for call in calls] == [
        ORIGIN + "/robots.txt", ORIGIN + "/search/", "https://ats.example.org/robots.txt",
    ]


@pytest.mark.parametrize("body", ["", " ", "Service unavailable", '{"login": true}',
                                 "<!doctype html><title>Login</title>"])
def test_unavailable_robots_body_does_not_grant_vacancy_permission(body):
    def respond(request):
        return httpx.Response(200, text=body if request.url.path == "/robots.txt" else "Advert")

    work, calls = run_request(respond)
    with pytest.raises(FetchError, match="robots"):
        asyncio.run(work())
    assert [str(call.url) for call in calls] == [ORIGIN + "/robots.txt"]


def test_permitted_redirect_keeps_descriptive_identity_and_cached_policy():
    def respond(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: Collegeum\nAllow: /\n\n"
                                           "User-agent: *\nDisallow: /")
        if request.url.path == "/search/":
            return httpx.Response(302, headers={"Location": "/job/123"})
        return httpx.Response(200, text="Public vacancy")

    work, calls = run_request(respond)
    response = asyncio.run(work())
    assert response.text == "Public vacancy"
    assert [str(call.url) for call in calls] == [
        ORIGIN + "/robots.txt", ORIGIN + "/search/", ORIGIN + "/job/123",
    ]
    assert all(call.headers["User-Agent"].startswith("Collegeum/") for call in calls)


def test_robots_redirect_cannot_borrow_permission_from_another_origin():
    def respond(request):
        if request.url.host == "jobs.liser.lu":
            return httpx.Response(302, headers={"Location": "https://other.example.org/robots.txt"})
        return httpx.Response(200, text="User-agent: *\nAllow: /")

    work, calls = run_request(respond)
    with pytest.raises(FetchError, match="robots"):
        asyncio.run(work())
    assert [str(call.url) for call in calls] == [ORIGIN + "/robots.txt"]
