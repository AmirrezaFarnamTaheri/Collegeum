"""Generic RSS/Atom scraper (Inomics, The Economic Misfit, Substack job digests, jobs.ac.uk feeds...)."""
from __future__ import annotations

import calendar
import re
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urlsplit

import feedparser

from ...core.urls import euraxess_vacancy_identity
from ..models import JobPostSchema
from ..utils.dates import extract_deadline, parse_date
from ..utils.geo import detect_location
from ..utils.text import clean_ws, html_to_text, split_role_at_institution, truncate
from .base import BaseScraper, register


def _entry_date(entry: Any) -> date | None:
    for key in ("published_parsed", "updated_parsed"):
        st = entry[key] if key in entry else None
        if st:
            # feedparser normalises *_parsed to a UTC struct_time. timegm()
            # reads those fields as UTC, and the date is then taken in UTC as
            # well: the runner's own timezone must not move a posting to the
            # next day. Reading the fields as local time (mktime) and then
            # converting back happens to cancel out, but it breaks across a
            # DST boundary; naming the timezone removes the ambiguity.
            return datetime.fromtimestamp(calendar.timegm(st), tz=UTC).date()
    return parse_date(entry.get("published") or entry.get("updated"))


# Deliberately job-specific: employers' RSS descriptions may start with a
# headquarters address that is NOT the vacancy's actual workplace. Never
# choose the first country mentioned in an entire description.
_RSS_ROLE_BASED_IN = re.compile(
    r"\b(?:this|the|our)\s+(?:role|position|job|vacancy|post)\s+"
    r"(?:is|will\s+be)\s+(?:based|located)\s+in\s+"
    r"(?P<place>[^.;\n]{2,100})", re.I,
)
_RSS_WORKPLACE_LABEL = re.compile(
    r"\b(?:work\s+)?(?:location|workplace)\s*:\s*"
    r"(?P<place>[^.;\n]{2,100})", re.I,
)


def _rss_job_workplace(text: str) -> tuple[str | None, str | None]:
    """Return country and explicit job location, never employer headquarters."""
    for pattern in (_RSS_ROLE_BASED_IN, _RSS_WORKPLACE_LABEL):
        match = pattern.search(text)
        if match:
            location = clean_ws(match.group("place"))[:100]
            country, _ = detect_location(location)
            if country and country not in {"Europe", "Other"}:
                return country, location
    return None, None


def recent_vacancy_url(link: str, allowed_hosts: set[str]) -> str | None:
    """Normalize a trusted, numeric vacancy URL for bounded recent-feed sources."""
    if not isinstance(link, str) or not link or len(link) > 1024 or any(
        ord(char) <= 32 or ord(char) == 127 for char in link
    ):
        return None
    try:
        parsed = urlsplit(link)
        host = parsed.hostname
        if (
            parsed.scheme != "https" or not host
            or host.casefold() not in allowed_hosts
            or parsed.port not in (None, 443)
            or parsed.username is not None or parsed.password is not None
            or not re.fullmatch(r"/jobs/[0-9]+/?", parsed.path)
        ):
            return None
    except ValueError:
        return None
    if host == "euraxess.ec.europa.eu":
        return euraxess_vacancy_identity(link)
    return f"https://{host}{parsed.path.rstrip('/')}"


@register
class RSSScraper(BaseScraper):
    """Options:
    url / urls                 feed URL(s)
    include_url_contains       keep entries whose link contains any of these (e.g. ["/job/"])
    exclude_url_contains       drop entries whose link contains any of these
    categories_exclude         drop entries tagged with any of these categories (substring, case-insens.)
    title_format               "plain" | "role_at_institution" ("RA in X at LSE (UK)")
    infer_country_from_summary  only when an explicit job workplace appears in the item
    """

    type_name = "rss"

    async def fetch_raw_postings(self) -> list[Any]:
        # Certain employer RSS endpoints negotiate their representation by
        # User-Agent. A generic browser UA can receive a JavaScript/HTML
        # index instead of XML. Declare the named, transparent collector
        # identity only when explicitly configured for that feed.
        identity = self.opt("rss_user_agent")
        if not identity:
            return await self.fetch_each(self.http.get_text)
        if (
            not isinstance(identity, str) or len(identity) > 200
            or not identity.startswith("Collegeum-")
            or any(char in identity for char in (chr(13), chr(10)))
        ):
            raise ValueError("Invalid source-specific RSS bot identity")

        async def get(url: str) -> str:
            return await self.http.get_text(url, headers={
                "User-Agent": identity,
                "Accept": "application/rss+xml,application/xml;q=0.9,*/*;q=0.5",
            })
        return await self.fetch_each(get)

    def parse_postings(self, raw_data: list[Any]) -> list[JobPostSchema]:
        inc = [s.lower() for s in self.opt("include_url_contains", [])]
        exc = [s.lower() for s in self.opt("exclude_url_contains", [])]
        cat_exc = [s.lower() for s in self.opt("categories_exclude", [])]
        permitted_hosts = {
            host.casefold() for host in self.opt("allowed_link_hosts", [])
            if isinstance(host, str) and host
        }
        split_title = self.opt("title_format", "plain") == "role_at_institution"
        posts: list[JobPostSchema] = []
        recent_limit = self.opt("rss_recent_limit")
        saturated = 0
        cached_possible = self.opt("rss_cached_results_possible") is True
        observed: list[tuple[str, set[str]]] = []
        for index, xml in enumerate(raw_data):
            feed = feedparser.parse(xml)
            if not feed.version or (feed.bozo and not feed.entries):
                self.discovery_parse_errors.append("response is not a parseable RSS/Atom feed")
                continue
            if feed.bozo:
                self.discovery_parse_errors.append("malformed feed with recoverable entries")
            if recent_limit and len(feed.entries) >= recent_limit:
                saturated += 1
                self.discovery_limits.append("recent RSS feed reached its advertised cap")
            start = len(posts)
            for e in feed.entries:
                link = e.get("link") or ""
                original_link = link
                if recent_limit:
                    canonical = recent_vacancy_url(link, permitted_hosts)
                    if canonical is None:
                        self.discovery_parse_errors.append("recent feed entry lacks trusted vacancy identity")
                        continue
                    link = canonical
                elif permitted_hosts:
                    try:
                        parsed = urlsplit(link)
                        trusted = (
                            parsed.scheme == "https"
                            and parsed.hostname is not None
                            and parsed.hostname.casefold() in permitted_hosts
                            and parsed.port in (None, 443)
                            and parsed.username is None
                            and parsed.password is None
                        )
                    except ValueError:
                        trusted = False
                    if not trusted:
                        self.discovery_parse_errors.append(
                            "feed entry link host is not a trusted source hostname"
                        )
                        continue
                low = link.lower()
                if inc and not any(s in low for s in inc):
                    continue
                if exc and any(s in low for s in exc):
                    continue
                cats = [clean_ws(t.get("term", "")) for t in e.get("tags", []) or []]
                if cat_exc and any(c in cat.lower() for cat in cats for c in cat_exc):
                    continue
                title = clean_ws(e.get("title", ""))
                if not title or not link:
                    self.discovery_parse_errors.append("feed entry lacks title or link")
                    continue
                institution, location = None, None
                if split_title:
                    title, institution, location = split_role_at_institution(title)
                summary_html = e.get("summary") or e.get("description") or ""
                if e.get("content"):
                    summary_html = e["content"][0].get("value", summary_html)
                text = html_to_text(summary_html) if "<" in summary_html else clean_ws(summary_html)
                deadline, deadline_text = extract_deadline(text)
                country = None
                if self.opt("infer_country_from_summary", False) is True:
                    country, workplace = _rss_job_workplace(text)
                    if workplace:
                        location = workplace
                try:
                    post = self.make(
                        title=title, url=link, institution=institution or "",
                        location=location, country=country,
                        date_posted=_entry_date(e), deadline=deadline, deadline_text=deadline_text,
                        description_snippet=truncate(text, 600),
                        extra={
                            **({"categories": cats} if cats else {}),
                            **({"euraxess_vacancy_url": original_link}
                               if recent_limit and euraxess_vacancy_identity(original_link)
                               else {}),
                        },
                    )
                except (ValueError, OverflowError):
                    self.discovery_parse_errors.append("feed entry has invalid posting fields")
                    continue
                posts.append(post)
            observed.append((str(index), {post.url for post in posts[start:]}))
        if recent_limit:
            self.search_diagnostics = {
                "coverage": "bounded_recent_feed",
                "advertised_response_limit": recent_limit,
                "advertised_window_days": self.opt("rss_recent_window_days"),
                "cached_results_possible": cached_possible,
                "feeds_expected": len(self.urls()),
                "feeds_received": len(raw_data),
                "saturated_feeds": saturated,
            }
        if (
            self.opt("query_result_diversity_required") is True
            and len(observed) == len(self.urls())
            and len(raw_data) == len(self.urls())
        ):
            from ...core.query_result_diversity import identical_nonempty_query_results

            identical = identical_nonempty_query_results(observed)
            if recent_limit:
                self.search_diagnostics["identical_nonempty_results"] = identical
            if identical and not cached_possible:
                self.discovery_limits.append("identical nonempty RSS query results")
        return posts
