"""Read official public B-ite career searches without executing the site's JavaScript.

ZEW embeds a public jobs widget in its HTML. The listing itself loads via the
provider's read-only search endpoint; no postings are present in the raw HTML.
The public browser client key is discovered from ZEW's published widget script,
rather than stored as a credential or hardcoded into our repository.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from ..config import SourceConfig
from ..http import HttpClient
from ..models import JobPostSchema
from ..utils.dates import parse_iso_datetime
from ..utils.text import clean_ws, html_to_text, normalize_title, truncate
from .base import BaseScraper, register
from .public_access import PublicAccess

_KEY = re.compile(r"""\bkey\s*:\s*["']([a-fA-F0-9]{40})["']""")
_ID = re.compile(r"[a-f0-9]{40}", re.I)
_PATH = re.compile(r"/jobposting/[a-f0-9]{40,41}/?$", re.I)
_SEARCH_API = "https://jobs.b-ite.com/api/v1/postings/search"
_WIDGET_HOST = "cs-assets.b-ite.com"

_HELMHOLTZ_KEY = re.compile(r"""var\s+apiKey\s*=\s*['"]([a-fA-F0-9]{40})['"]""")
_HELMHOLTZ_EN = (
    "https://cs-assets.b-ite.com/helmholtz-zentrum-muenchen/"
    "jobs-api/main-listing-en.js"
)
_HELMHOLTZ_DE = (
    "https://cs-assets.b-ite.com/helmholtz-zentrum-muenchen/"
    "jobs-api/main-listing-de.js"
)
_HELMHOLTZ_SITE = "https://www.helmholtz-munich.de/en/career/jobs"
_HELMHOLTZ_DE_SITE = "https://www.helmholtz-munich.de/karriere/stellenangebote"
_HELMHOLTZ_JOB_HOST = "jobs.helmholtz-muenchen.de"
_HELMHOLTZ_COHORTS = (
    ("main-listing-en", "Homepage_englisch", "en",
     _HELMHOLTZ_EN, _HELMHOLTZ_SITE),
    ("main-listing-de", "Homepage_deutsch", "de",
     _HELMHOLTZ_DE, _HELMHOLTZ_DE_SITE),
)

_MPI_PROFILES = {
    "mpi_behavioral": {
        "url": "https://www.econ.mpg.de/en/vacancies",
        "widget_url": "https://cs-assets.b-ite.com/max-gemeinschaftsguetern/jobs-api/max-listing.min.js",
        "job_host": "career.coll.mpg.de",
    },
    "mpi_geoanthropology": {
        "url": "https://www.gea.mpg.de/12033/job-offers",
        "widget_url": "https://cs-assets.b-ite.com/max-planck-institute-for-the-science-of-human-history/jobs-api/main-listing-en.js",
        "job_host": "bewerbermanagement.net",
    },
}



def _public_helmholtz_field(value: object) -> str:
    """Use individual employer metadata only when its type is unambiguous."""
    if isinstance(value, str):
        return clean_ws(value)[:240]
    if isinstance(value, list) and len(value) <= 20 and all(
        isinstance(item, str) for item in value
    ):
        return clean_ws(", ".join(part for part in value if part.strip()))[:240]
    return ""



def _valid_posting_url(url: object, host: str, job_id: str) -> bool:
    """Reject third-party/redirect links; require the provider's exact job identity."""
    if not isinstance(url, str) or not url or any(c.isspace() for c in url):
        return False
    try:
        parts = urlsplit(url)
        path = parts.path
        return (
            parts.scheme == "https"
            and parts.hostname == host
            and parts.username is None
            and parts.password is None
            and parts.port in (None, 443)
            and not parts.query
            and not parts.fragment
            and bool(_PATH.fullmatch(path))
            and path.removeprefix("/jobposting/").lower().startswith(job_id.lower())
        )
    except ValueError:
        return False


@register
class BiteJobsScraper(BaseScraper):
    """Parse the same public search response used by ZEW's B-ite embedded widget."""

    type_name = "bite_jobs"

    def __init__(self, cfg: SourceConfig, http: HttpClient):
        super().__init__(cfg, http)
        self._public_access = PublicAccess(http)

    @property
    def requires_verified_detail(self) -> bool:
        return self.opt("site_profile") in _MPI_PROFILES

    async def _fetch_mpi(self, profile: str) -> list[Any]:
        contract = _MPI_PROFILES[profile]
        if (any(self.opt(key) != value for key, value in contract.items())
                or self.opt("api_url") != _SEARCH_API or self.cfg.field_implied):
            raise ValueError("Unreviewed MPI public widget configuration")
        self.verified_empty_evidence = False
        response = await self._public_access.request("GET", contract["widget_url"])
        if str(response.url) != contract["widget_url"]:
            raise ValueError("MPI public widget redirected away from reviewed endpoint")
        script = response.text
        if profile == "mpi_behavioral":
            key = re.search(r'\br=["\']([a-f0-9]{40})["\']', script)
            valid = "__BiteJobsApiV4Loaded" in script and "filters:{channel:0}" in script
        else:
            key = _KEY.search(script)
            valid = 'api("main-listing-en", 0, "en")' in script
        if not key or not valid:
            raise ValueError("MPI public widget identity or channel changed")
        rows: list[Any] = []
        seen: set[str] = set()
        offset = 0
        for _ in range(5):
            payload = {"key": key.group(1), "channel": 0, "locale": "en",
                       "sort": {"by": "title", "order": "asc"}, "page": {"offset": offset}}
            try:
                response = await self._public_access.request("POST", _SEARCH_API, json=payload)
                data = response.json()
            except Exception as exc:
                if not rows:
                    raise
                self.discovery_fetch_errors.append(type(exc).__name__)
                break
            page = data.get("page") if isinstance(data, dict) else None
            batch = data.get("jobPostings") if isinstance(data, dict) else None
            if (not isinstance(page, dict) or type(page.get("total")) is not int
                    or page["total"] < 0 or type(page.get("offset")) is not int
                    or page.get("offset") != offset or not isinstance(batch, list)
                    or len(batch) > 200 or offset + len(batch) > page["total"]):
                self.discovery_parse_errors.append("Invalid MPI public vacancy pagination")
                break
            ids = [row.get("id") for row in batch if isinstance(row, dict)]
            if (len(ids) != len(batch) or any(not isinstance(i, str) for i in ids)
                    or len(set(ids)) != len(ids) or seen.intersection(ids)):
                self.discovery_parse_errors.append("Conflicting or repeated MPI vacancy page")
                break
            seen.update(identity for identity in ids if isinstance(identity, str))
            rows.extend(batch)
            offset += len(batch)
            if offset == page["total"]:
                self.verified_empty_evidence = not rows
                return rows
            if not batch:
                self.discovery_parse_errors.append("Incomplete MPI vacancy pagination")
                break
        else:
            self.discovery_limits.append("MPI public vacancy page cap reached")
        return rows

    async def fetch_detail(self, post: JobPostSchema) -> str | None:
        profile = self.opt("site_profile")
        if profile not in _MPI_PROFILES:
            return await super().fetch_detail(post)
        from .institute_jobs import _sections
        post.extra.pop("official_detail_verified", None)
        post.extra["official_detail_failure_stage"] = "parse"
        contract = _MPI_PROFILES[profile]
        identity = post.extra.get("bite_job_id", "")
        if (not isinstance(identity, str) or not _ID.fullmatch(identity)
                or not _valid_posting_url(post.url, contract["job_host"], identity)):
            raise ValueError("MPI advert identity differs from official widget")
        post.extra["official_detail_failure_stage"] = "fetch"
        response = await self._public_access.request("GET", post.url)
        post.extra["official_detail_failure_stage"] = "parse"
        final = str(response.url)
        if not _valid_posting_url(final, contract["job_host"], identity):
            raise ValueError("MPI advert redirected to a different vacancy")
        soup = BeautifulSoup(response.text, "lxml")
        titles = soup.select(".__bjp-jobofferWrapper h1")
        bodies = soup.select(".__bjp-content" if profile == "mpi_behavioral" else ".__bjp-content--left")
        if len(titles) != 1 or len(bodies) != 1:
            raise ValueError("MPI advert layout changed")
        if normalize_title(titles[0].get_text(" ")) != normalize_title(post.title):
            raise ValueError("MPI advert title differs from official widget")
        subject = _sections(bodies[0], {"your tasks", "your profile", "tasks", "profile"})
        content = html_to_text(str(bodies[0]), max_chars=20000)
        if len(content) < 120 or len(subject) < 60:
            raise ValueError("MPI advert lacks duties and requirements")
        post.extra.update(official_detail_verified=True,
                          official_subject_text=f"{post.title}\n{subject}", final_url=final)
        post.extra.pop("official_detail_failure_stage", None)
        return f"{post.title}\n{content}"

    async def _fetch_helmholtz(self) -> list[Any]:
        """Read both publisher-declared job cohorts without duplicate identities.

        The employer's public B-ite widget exposes the API key, locale,
        listing channel, recruitment filter and exact official vacancy host.
        A successful page with only staff roles is not a PhD match.
        """
        if (
            self.opt("widget_url") != _HELMHOLTZ_EN
            or self.opt("url") != _HELMHOLTZ_SITE
            or self.opt("origin") != _HELMHOLTZ_SITE
            or self.opt("api_url") != _SEARCH_API
            or self.opt("job_host") != _HELMHOLTZ_JOB_HOST
        ):
            raise ValueError("Unexpected Helmholtz B-ite public source configuration")
        max_pages = int(self.opt("max_pages", 3))
        if max_pages < 1 or max_pages > 10:
            raise ValueError("Helmholtz B-ite max_pages must be 1..10")

        self.verified_empty_evidence = False
        unique: dict[str, Any] = {}
        valid_cohorts = 0
        for name, category, locale, widget, origin in _HELMHOLTZ_COHORTS:
            try:
                script = await self.http.get_text(widget)
            except Exception as exc:  # noqa: BLE001 - other language may still work
                self.discovery_fetch_errors.append(type(exc).__name__)
                continue
            public_key = _HELMHOLTZ_KEY.search(script)
            required_call = f'api("{name}", 0, "homepage", "{category}", "{locale}",'
            if public_key is None or required_call not in script:
                self.discovery_parse_errors.append(
                    "Helmholtz public recruitment widget contract changed"
                )
                continue
            offset = 0
            cohort_valid = False
            for _ in range(max_pages):
                payload = {
                    "key": public_key.group(1), "channel": 0,
                    "locale": locale,
                    "sort": {"by": "title", "order": "asc"},
                    "filter": {
                        "locale": {"in": ["en", "de"]},
                        "custom.Zuordnung": {"in": [category]},
                    },
                    "origin": origin, "page": {"offset": offset},
                }
                try:
                    data = await self.http.post_json(_SEARCH_API, payload)
                except Exception as exc:  # noqa: BLE001 - retain valid other pages
                    self.discovery_fetch_errors.append(type(exc).__name__)
                    break
                if not isinstance(data, dict) or not isinstance(
                    data.get("jobPostings"), list
                ):
                    self.discovery_parse_errors.append(
                        "Invalid Helmholtz public recruitment response"
                    )
                    break
                page = data.get("page")
                if not isinstance(page, dict):
                    self.discovery_parse_errors.append("Missing Helmholtz pagination")
                    break
                total = page.get("total")
                if (
                    type(total) is not int or total < 0
                    or type(page.get("offset")) is not int
                    or page["offset"] != offset
                ):
                    self.discovery_parse_errors.append(
                        "Invalid Helmholtz pagination metadata"
                    )
                    break
                cohort_valid = True
                batch = data["jobPostings"]
                for item in batch:
                    # Invalid objects remain visible to the common parser,
                    # rather than disappearing as a false healthy-empty feed.
                    identity = item.get("id") if isinstance(item, dict) else None
                    key = identity if isinstance(identity, str) else (
                        f"invalid-{len(unique)}"
                    )
                    if key not in unique:
                        unique[key] = item
                offset += len(batch)
                if offset >= total:
                    break
                if not batch:
                    self.discovery_parse_errors.append(
                        "Incomplete Helmholtz pagination"
                    )
                    break
            else:
                self.discovery_limits.append("Helmholtz B-ite page cap reached")
            if cohort_valid:
                valid_cohorts += 1

        if not valid_cohorts:
            raise ValueError("No valid public Helmholtz recruitment cohort")
        # A true empty season must be confirmed by BOTH official cohorts.
        # A partial outage, malformed response or exhausted pagination
        # is never downgraded to a benign empty index.
        self.verified_empty_evidence = bool(
            valid_cohorts == len(_HELMHOLTZ_COHORTS)
            and not unique
            and not self.discovery_fetch_errors
            and not self.discovery_parse_errors
            and not self.discovery_limits
        )
        return list(unique.values())

    async def fetch_raw_postings(self) -> list[Any]:
        profile = self.opt("site_profile")
        if profile in _MPI_PROFILES:
            return await self._fetch_mpi(profile)
        if profile == "helmholtz_munich":
            return await self._fetch_helmholtz()
        if profile not in (None, "zew"):
            raise ValueError("Unknown B-ite source profile")
        widget = self.opt("widget_url")
        api = self.opt("api_url", _SEARCH_API)
        origin = self.opt("origin")
        category = self.opt("category")
        if (
            not isinstance(widget, str)
            or not widget.startswith("https://cs-assets.b-ite.com/")
            or not widget.endswith(".js")
            or api != _SEARCH_API
            or not isinstance(origin, str)
            or not origin.startswith("https://www.zew.de/")
            or not isinstance(category, str)
            or not re.fullmatch(r"[a-z0-9-]+", category)
        ):
            raise ValueError("Invalid B-ite public source configuration")

        script = await self.http.get_text(widget)
        key = _KEY.search(script)
        if key is None:
            self.discovery_parse_errors.append("Missing B-ite public widget key")
            raise ValueError("B-ite public widget configuration unavailable")

        max_pages = int(self.opt("max_pages", 10))
        if max_pages < 1 or max_pages > 100:
            raise ValueError("B-ite max_pages must be between 1 and 100")

        rows: list[Any] = []
        offset = 0
        seen_ids: set[str] = set()
        for _ in range(max_pages):
            payload = {
                "key": key.group(1),
                "channel": 0,
                "locale": "de",
                "sort": {"by": "startsOn", "order": "desc"},
                "filter": {
                    "custom.zuordnung_homepage": {"in": [category]},
                    "locale": {"in": ["*"]},
                },
                "origin": origin,
                "page": {"offset": offset},
            }
            try:
                data = await self.http.post_json(api, payload)
            except Exception as exc:
                self.discovery_fetch_errors.append(type(exc).__name__)
                if not rows:
                    raise
                break
            if not isinstance(data, dict) or not isinstance(data.get("jobPostings"), list):
                self.discovery_parse_errors.append("Invalid B-ite search response")
                break
            page = data.get("page")
            if not isinstance(page, dict):
                self.discovery_parse_errors.append("Missing B-ite pagination metadata")
                break
            total = page.get("total")
            if (type(total) is not int or total < 0 or
                    type(page.get("offset")) is not int or page["offset"] != offset):
                self.discovery_parse_errors.append("Inconsistent B-ite pagination metadata")
                break
            batch = data["jobPostings"]
            ids = {
                p["id"] for p in batch if isinstance(p, dict)
                and isinstance(p.get("id"), str)
            }
            if seen_ids.intersection(ids):
                self.discovery_parse_errors.append("Repeated B-ite pagination page")
                break
            seen_ids.update(ids)
            rows.extend(batch)
            offset += len(batch)
            if offset >= total:
                return rows
            if not batch:
                self.discovery_parse_errors.append("Incomplete B-ite pagination result")
                break
        else:
            self.discovery_limits.append("B-ite pagination cap reached")
        return rows

    def parse_postings(self, raw_data: list[Any]) -> list[JobPostSchema]:
        profile = self.opt("site_profile")
        expected = (
            _MPI_PROFILES[profile]["job_host"] if profile in _MPI_PROFILES
            else _HELMHOLTZ_JOB_HOST if profile == "helmholtz_munich"
            else "jobs.zew.de"
        )
        host = self.opt("job_host", expected)
        if host != expected:
            raise ValueError("Unexpected B-ite vacancy hostname")
        posts = []
        for item in raw_data:
            if not isinstance(item, dict):
                self.discovery_parse_errors.append("Invalid B-ite vacancy object")
                continue
            job_id, url, title = item.get("id"), item.get("url"), item.get("title")
            if (
                not isinstance(job_id, str)
                or not _ID.fullmatch(job_id)
                or not _valid_posting_url(url, host, job_id)
                or not isinstance(title, str)
                or not title.strip()
            ):
                self.discovery_parse_errors.append("Invalid B-ite vacancy identity or link")
                continue
            starts_on, ends_on = item.get("startsOn"), item.get("endsOn")
            if (starts_on is not None and not isinstance(starts_on, str)
                    or ends_on is not None and not isinstance(ends_on, str)):
                self.discovery_parse_errors.append("Invalid B-ite vacancy dates")
                continue
            custom = item.get("custom") or {}
            if not isinstance(custom, dict):
                self.discovery_parse_errors.append("Invalid B-ite vacancy metadata")
                continue
            description = item.get("description")
            summary = (
                truncate(html_to_text(description), 500)
                if isinstance(description, str) else ""
            )
            deadline = parse_iso_datetime(ends_on)
            employer_fields: dict[str, str] = {}
            if profile == "helmholtz_munich":
                # Individual posting custom fields are stronger evidence
                # than an institution-wide default. Never stringify unknown
                # metadata types or apply this profile to ZEW.
                for origin, target in (
                    ("place", "location"),
                    ("Institut", "department"),
                    ("Forschungsbereich", "fields_of_research"),
                ):
                    field = _public_helmholtz_field(custom.get(origin))
                    if field:
                        employer_fields[target] = field
            try:
                posts.append(self.make(
                    title=title, url=url,
                    date_posted=parse_iso_datetime(starts_on),
                    deadline=deadline,
                    deadline_text=f"Employer listing ends {deadline:%d %b %Y}" if deadline else None,
                    description_snippet=summary,
                    extra={"bite_job_id": job_id},
                    **employer_fields,
                ))
            except (TypeError, ValueError, OverflowError):
                self.discovery_parse_errors.append("Unparseable B-ite vacancy")
        return posts
