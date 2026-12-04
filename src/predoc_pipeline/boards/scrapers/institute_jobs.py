"""Reviewed public institute vacancy indexes, with mandatory matching advert evidence.

Each profile has an exact public index and a vacancy identity grammar. An index,
programme description, empty JavaScript shell, or employer biography never supplies
job eligibility. Robots/access failures stop requests; unsupported ATS routes stay
quarantined in the registry instead of becoming successful empty coverage.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from ..config import SourceConfig
from ..http import HttpClient
from ..models import JobPostSchema
from ..utils.dates import extract_deadline
from ..utils.text import clean_ws, html_to_text, normalize_title, truncate
from .base import BaseScraper, SourceSkipped, register
from .public_access import PublicAccess

# These are reviewed first-party index contracts, not caller-provided arbitrary URLs.
_PROFILES: dict[str, dict[str, str]] = {
    "liser": {
        "url": "https://jobs.liser.lu/search/",
        "marker": "Search results",
        "cards": "#searchresults tr.data-row",
        "link": "a.jobTitle-link[href]",
        "title": "a.jobTitle-link",
        "body": '[itemprop="description"]',
        "heading": "h1",
    },
    "rfberlin": {
        "url": "https://www.rfberlin.com/careers/",
        "marker": "Our open vacancies",
        "cards": 'section:has(> a[href*="/job/"])',
        "link": 'a[href*="/job/"]',
        "title": "h5",
        "body": "article.type-job",
        "heading": ".h-rounded-box h3",
    },
    "mpidr": {
        "url": "https://www.demogr.mpg.de/en/career_6122/jobs_fellowships_1910/",
        "marker": "Open Positions",
        "cards": ".career-position",
        "link": ".position-name a[href]",
        "title": ".position-name",
        "body": ".box-page-content",
        "heading": ".box-page-content h1",
    },
    "iab": {
        "url": "https://iab.de/karriere/",
        "marker": "",
        "cards": ".karriere-result .overview-result-item",
        "link": "a.title[href]",
        "title": "a.title",
        "body": "",
        "heading": "",
    },
    "diw": {
        "url": "https://www.diw.de/de/diw_01.c.618535.de/karriere/stellenangebote.html",
        "marker": "",
        "cards": 'li.teaser_item:has(a[href*="position,id="])',
        "link": "h4 a[href]",
        "title": "h4",
        "body": "",
        "heading": "",
    },
    "vatt": {
        "url": "https://valtiolle.fi/fi/tyopaikat/valtion-taloudellinen-tutkimuskeskus-vatt/",
        "marker": "",
        "cards": "basic-job-card",
        "link": "",
        "title": "",
        "body": "main#app-content",
        "heading": "h1",
    },
    "ifn": {
        "url": "https://www.ifn.se/en/careers/",
        "marker": "Research career at IFN",
        "cards": "article a[href]",
        "link": "",
        "title": "",
        "body": "article#article",
        "heading": "article#article h1",
    },
    "wifo": {
        "url": "https://www.wifo.ac.at/en/latest-news/career/",
        "marker": "Current vacancies",
        "cards": 'h5:has(a[href*="/en/news/"]), article:has(h5 > a[href*="/en/news/"])',
        "link": "a[href]",
        "title": "h5",
        "body": ".text.content-area",
        "heading": "h1",
    },
    "mpi_innovation": {
        "url": "https://www.ip.mpg.de/en/the-institute/employment-opportunities",
        "marker": "Employment Opportunities",
        "cards": ".text.block p:has(a.download)",
        "link": "a.download[href]",
        "title": "strong",
        "body": "",
        "heading": "",
    },
    "mpi_tax": {
        "url": "https://www.tax.mpg.de/en/institute/job_offers",
        "marker": "Job Offers",
        "cards": 'a[href$="Jobs_StudentAssistantECO.pdf"]',
        "link": "",
        "title": "",
        "body": "",
        "heading": "",
    },
}
_UUID = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
_PATHS = {
    "liser": ("jobs.liser.lu", r"/job/[^/]+/([1-9]\d{5,14})/?"),
    "rfberlin": ("www.rfberlin.com", r"/job/([a-z0-9]+(?:-[a-z0-9]+)*)/?"),
    "mpidr": (
        "www.demogr.mpg.de",
        r"/en/career_6122/jobs_fellowships_1910/[a-z0-9_]+_([1-9]\d{3,8})/?",
    ),
    "vatt": ("valtiolle.fi", r"/fi/tyopaikat/[a-z0-9-]+-([1-9]\d{3,8})/?"),
    "ifn": (
        "www.ifn.se",
        r"/(?:en/careers|(?:en/)?(?:news|nyheter)/20\d{2})/([a-z0-9-]*(?:assistant|forskningsassistent|doctoral|phd)[a-z0-9-]*)/?",
    ),
    "wifo": ("www.wifo.ac.at", r"/en/news/(wifo-is-looking-for-[a-z0-9-]+)/?"),
    "mpi_innovation": (
        "www.ip.mpg.de",
        r"/fileadmin/ipmpg/content/stellenangebote/(MPI_IER_permanent_Job_Opening_ResearchAssistants_EN|NetZeroLab_JobOpening_ResearchAssistants_2024)\.pdf",
    ),
    "mpi_tax": ("www.tax.mpg.de", r"/fileadmin/TAX/docs/all/jobs/(Jobs_StudentAssistantECO)\.pdf"),
}
_RESEARCH_ROLE = re.compile(
    r"\b(?:Ph\.?D\.?|Prae-?Doc|Pre-?Doc|research\s+(?:assistant|associate|officer)|economist|doctoral|scientific\s+assistant)\b",
    re.I,
)


def institute_identity(profile: str, url: str) -> str | None:
    """Return only a specific reviewed vacancy identity, never an index identity."""
    try:
        p = urlsplit(url)
        if (
            p.scheme != "https"
            or p.port not in (None, 443)
            or p.username
            or p.password
            or any(c.isspace() for c in url)
            or re.search(r"%2f|%5c", p.path, re.I)
            or "/.." in p.path
        ):
            return None
        if profile == "iab":
            m = re.fullmatch(r"/posting/([1-9]\d{5,12})", p.fragment)
            return (
                m[1]
                if (
                    p.hostname == "recruiting.arbeitsagentur.de"
                    and p.path == "/ba-karriere/stellensuche/index.html"
                    and not p.query
                    and m
                )
                else None
            )
        if profile == "diw":
            m = re.fullmatch(
                rf"position,id=({_UUID}),jobportalid=7d51b858-e466-400d-8696-5e01d3b26140",
                p.fragment,
            )
            return (
                m[1]
                if (
                    p.hostname == "diwberl.pi-asp.de"
                    and p.path in ("/bewerber-web/", "//bewerber-web/")
                    and p.query == "company=DIW-FIRMA-ID&tenant=&lang=D"
                    and m
                )
                else None
            )
        host, pattern = _PATHS[profile]
        m = re.fullmatch(pattern, p.path)
        return m[1] if p.hostname == host and not p.query and not p.fragment and m else None
    except (ValueError, KeyError):
        return None


def _sections(body: Tag, labels: set[str]) -> str:
    """Keep role/project/requirements sections; ignore institutional marketing."""
    selected: list[str] = []
    active = False
    for node in body.descendants:
        if isinstance(node, Tag) and node.name in {"h2", "h3", "h4", "h5"}:
            active = clean_ws(node.get_text(" ")).casefold().rstrip(":").strip() in labels
        elif (
            isinstance(node, str)
            and active
            and node.parent
            and node.parent.name not in {"script", "style"}
        ):
            selected.append(str(node))
    return clean_ws(" ".join(selected))


@register
class InstituteJobsScraper(BaseScraper):
    type_name = "institute_jobs"
    requires_verified_detail = True

    def __init__(self, cfg: SourceConfig, http: HttpClient):
        super().__init__(cfg, http)
        self.verified_empty_evidence = False
        self._access = PublicAccess(http)

    def _profile(self) -> tuple[str, dict[str, str]]:
        name = self.opt("site_profile")
        if (
            name not in _PROFILES
            or self.opt("url") != _PROFILES[name]["url"]
            or self.opt("urls")
            or self.cfg.field_implied
        ):
            raise ValueError("Unreviewed institute source configuration")
        return name, _PROFILES[name]

    async def _request(self, url: str) -> Any:
        return await self._access.request("GET", url)

    async def fetch_raw_postings(self) -> list[Any]:
        _, profile = self._profile()
        response = await self._request(profile["url"])
        if str(response.url).rstrip("/") != profile["url"].rstrip("/"):
            raise ValueError("Official institute index redirected away from approved endpoint")
        return [(profile["url"], response.text)]

    def parse_postings(self, raw_data: list[Any]) -> list[JobPostSchema]:
        name, profile = self._profile()
        self.verified_empty_evidence = False
        if len(raw_data) != 1 or raw_data[0][0] != profile["url"]:
            raise ValueError("Expected exactly one reviewed institute index")
        soup = BeautifulSoup(raw_data[0][1], "lxml")
        if profile["marker"] and profile["marker"] not in soup.get_text(" ", strip=True):
            raise ValueError("Official institute index marker missing")
        cards: list[Tag] = list(soup.select(profile["cards"]))
        if len(cards) > 200:
            self.discovery_limits.append("Institute vacancy card cap reached")
            cards = cards[:200]
        if soup.select('[rel="next"], .pagination a.next, .pagination a[aria-label="Next"]'):
            self.discovery_limits.append("Additional institute vacancy pages require review")
        if name == "vatt":
            tags = soup.select_one("job-search-tags[tags]")
            try:
                filters = json.loads(str(tags["tags"])) if tags else {}
            except (TypeError, ValueError):
                filters = {}
            employer = next(iter(filters.values()), None) if isinstance(filters, dict) else None
            if (
                not isinstance(filters, dict)
                or len(filters) != 1
                or not isinstance(employer, dict)
                or employer.get("ext_id") != "222"
            ):
                raise ValueError("VATT employer filter missing or changed")
            total = soup.select_one("ip-pagination[total]")
            empty = soup.select_one("ip-empty-state")
            if total and total.get("total") == "0":
                if cards or not empty or "Ei tuloksia" not in empty.get_text(" ", strip=True):
                    raise ValueError("Conflicting or incomplete VATT zero-result evidence")
                self.verified_empty_evidence = True
                return []
            if not cards:
                raise ValueError("VATT has no verified vacancies or zero-result evidence")
            if total and total.get("next"):
                self.discovery_limits.append("VATT pagination cap reached")
        posts: dict[str, JobPostSchema] = {}
        conflicts: set[str] = set()
        for card in cards:
            anchor = card if not profile["link"] else card.select_one(profile["link"])
            title_node = (
                card
                if not profile["title"]
                else (card if card.name == profile["title"] else card.select_one(profile["title"]))
            )
            if name == "vatt":
                href, title = card.get("url"), card.get("title")
                if card.get("organisation-title") != "Valtion taloudellinen tutkimuskeskus VATT":
                    self.discovery_parse_errors.append("Foreign employer in VATT results")
                    continue
            else:
                href = anchor.get("href") if anchor else None
                title = clean_ws(title_node.get_text(" ")) if title_node else ""
            if not isinstance(href, str) or not isinstance(title, str) or not title:
                self.discovery_parse_errors.append("Institute vacancy title or link missing")
                continue
            url = urljoin(profile["url"], href)
            identity = institute_identity(name, url)
            if not identity:
                # Reviewed PDF sources and directory monitors deliberately
                # ignore non-vacancy links, never fabricate a job from prose.
                if name not in {"ifn", "mpi_innovation", "mpi_tax", "wifo"}:
                    self.discovery_parse_errors.append("Invalid institute vacancy identity")
                continue
            if name == "wifo" and not _RESEARCH_ROLE.search(title):
                continue
            if name == "vatt" and card.get("ext-id") != identity:
                self.discovery_parse_errors.append("VATT vacancy identity mismatch")
                continue
            if identity in posts:
                if normalize_title(posts[identity].title) != normalize_title(title):
                    conflicts.add(identity)
                    self.discovery_parse_errors.append(
                        "Conflicting titles for institute vacancy identity"
                    )
                continue
            post = self.make(
                title=title,
                url=url,
                description_snippet=truncate(card.get_text(" ", strip=True), 500),
                extra={
                    "official_requisition_id": identity,
                    "official_detail_required": True,
                    "official_original_url": url,
                },
            )
            posts[identity] = post
        for identity in conflicts:
            posts.pop(identity, None)
        if not posts and not self.discovery_parse_errors:
            if name in {"ifn", "wifo"}:
                raise SourceSkipped("Official careers guidance has no verified current vacancy")
            raise ValueError("Official vacancy index lacks jobs and verified zero-result evidence")
        return list(posts.values())

    async def fetch_detail(self, post: JobPostSchema) -> str | None:
        name, profile = self._profile()
        post.extra.pop("official_detail_verified", None)
        post.extra.pop("official_subject_text", None)
        post.extra["official_detail_failure_stage"] = "parse"
        url = str(post.extra.get("official_original_url") or post.url)
        identity = institute_identity(name, url)
        if not identity or identity != post.extra.get("official_requisition_id"):
            raise ValueError("Institute advert identity differs from listing")
        post.extra["official_detail_failure_stage"] = "fetch"
        response = await self._request(url)
        post.extra["official_detail_failure_stage"] = "parse"
        final = str(response.url)
        if institute_identity(name, final) != identity:
            raise ValueError("Institute advert redirected to a different vacancy")
        if name in {"iab", "diw"}:
            # Current public ATS access is denied. A future JS shell is not
            # a verified advert; an explicitly reviewed adapter is required.
            raise ValueError("Institution ATS detail contract is not publicly verified")
        if name in {"mpi_innovation", "mpi_tax"}:
            from ...utils.pdf import extract_pdf_text, is_pdf

            if not is_pdf(response.content, response.headers.get("content-type", ""), final):
                raise ValueError("Expected the reviewed institutional vacancy PDF")
            content = extract_pdf_text(response.content, max_chars=20000) or ""
            if not re.search(r"research\s+assistant|studentische\s+hilfskr", content[:1500], re.I):
                raise ValueError("Institutional PDF is not the expected assistant advert")
            # The first institutional overview is outside the actual job.
            # Keep the department/job requirements, including enrolment,
            # without allowing the institute's name to establish the field.
            start = re.search(r"Student\s+Research\s+Assistants?", content, re.I)
            subject = content[start.start() :] if start else content
        else:
            soup = BeautifulSoup(response.text, "lxml")
            headings, bodies = soup.select(profile["heading"]), soup.select(profile["body"])
            if len(headings) != 1 or len(bodies) != 1:
                raise ValueError("Institute advert heading or content boundary changed")
            title = clean_ws(headings[0].get_text(" "))
            if normalize_title(title) != normalize_title(post.title):
                raise ValueError("Institute advert title differs from listing")
            body = bodies[0]
            for node in body.select(
                "nav, footer, script, style, form, .related-posts, .further-news"
            ):
                node.decompose()
            content = html_to_text(str(body), max_chars=20000)
            if name == "liser":
                subject = _sections(body, {"project description", "your role", "your profile"})
            elif name == "rfberlin":
                subject = _sections(
                    body,
                    {
                        "what you will do",
                        "what you bring",
                        "it helps if you have",
                        "requirements",
                        "your profile",
                        "the position",
                        "program overview",
                        "how to apply",
                        "application process",
                        "enrollment and supervision",
                    },
                )
            else:
                subject = content
        if len(content) < 120 or len(subject) < 60:
            raise ValueError("Institute advert has no substantive duties or requirements")
        deadline, deadline_text = extract_deadline(content)
        if deadline:
            post.deadline, post.deadline_text = deadline, deadline_text
        post.extra.update(
            official_detail_verified=True,
            official_subject_text=f"{post.title}\n{subject}",
            final_url=final,
        )
        post.extra.pop("official_detail_failure_stage", None)
        return f"{post.title}\n{content}"
