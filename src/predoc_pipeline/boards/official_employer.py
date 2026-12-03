"""Bounded follow-up of employer links found in aggregator vacancy adverts.

An employer domain alone is insufficient: the primary advert heading must
also match the discovered vacancy. No web search, inferred URL, login, proxy
rotation or access-gate workaround is used. An unavailable source is unknown.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup

from ..core.timeparse import format_ts
from ..ingest.http import _safe_robots_lines
from ..utils.pdf import extract_pdf_text, is_pdf
from .config import EnrichConfig
from .http import FetchError, HttpClient
from .models import JobPostSchema
from .utils.dates import extract_deadline
from .utils.text import html_to_text, normalize_title

# Domain suffixes are checked at a label boundary. The aliases are employer
# names, never arbitrary tokens such as "university" or "institute".
EMPLOYERS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("tu dresden", "technical university of dresden", "technische universitat dresden"),
     ("tu-dresden.de",)),
    (("tu darmstadt", "technische universitat darmstadt", "technical university of darmstadt"),
     ("tu-darmstadt.de",)),
    (("max planck", "max-planck"), ("mpg.de",)),
    (("diw berlin", "german institute for economic research"), ("diw.de",)),
    (("leibniz institute for economic research halle", "iwh", "halle institute"), ("iwh-halle.de",)),
    (("institute for employment research", "iab"), ("iab.de",)),
    (("kiel institute", "ifw kiel"), ("kielinstitut.de", "ifw-kiel.de")),
    (("liser", "luxembourg institute of socio"), ("liser.lu",)),
    (("ifo institute", "ifo institut"), ("ifo.de",)),
    (("rwi", "leibniz institute for economic research essen"), ("rwi-essen.de",)),
    (("r f berlin", "rfberlin", "rockwool foundation berlin"), ("rfberlin.com",)),
    (("ifn", "research institute of industrial economics"), ("ifn.se",)),
    (("potsdam institute for climate impact research", "pik"), ("pik-potsdam.de",)),
    (("wifo", "austrian institute of economic research"), ("wifo.ac.at",)),
    (("london school of economics",), ("lse.ac.uk",)),
    (("university of oxford",), ("ox.ac.uk",)),
    (("university of cambridge",), ("cam.ac.uk",)),
    (("university of zurich",), ("uzh.ch",)),
    (("eth zurich",), ("ethz.ch",)),
)
_AGGREGATORS = ("linkedin.com", "academics.com", "academics.de", "inomics.com",
                "euraxess.ec.europa.eu", "jobs.ac.uk", "academicpositions.com")
_MAX_TEXT = 24_000
_HEADERS = {"User-Agent": "Collegeum/1.0 (+https://github.com/AmirrezaFarnamTaheri/Collegeum)"}


def _words(text: str) -> str:
    import unicodedata

    ascii_text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", ascii_text.casefold()))


def employer_domains(institution: str) -> tuple[str, ...]:
    name = f" {_words(institution)} "
    return tuple(dict.fromkeys(domain for aliases, domains in EMPLOYERS
                              if any(f" {_words(alias)} " in name for alias in aliases)
                              for domain in domains))


def _host_matches(url: str, domains: tuple[str, ...]) -> bool:
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower()
        return (parsed.scheme == "https" and not parsed.username and not parsed.password
                and parsed.port in (None, 443)
                and any(host == domain or host.endswith("." + domain) for domain in domains))
    except ValueError:
        return False


def remember_employer_links(post: JobPostSchema, html: str, base_url: str) -> None:
    """Keep a bounded set of links from an advert for the later allowlist check."""
    if not _host_matches(post.url, _AGGREGATORS):
        return
    domains = employer_domains(post.institution)
    if not domains:
        return
    soup = BeautifulSoup(html, "lxml")
    for node in soup.select("nav, footer, aside, script, style, .similar-jobs"):
        node.decompose()
    body = (soup.select_one(".show-more-less-html__markup, .description__text")
            or soup.find("main") or soup.find("article") or soup)
    links = body.select("a[href]") + soup.select("a.apply-button[href], a.topcard__link[href]")
    found = []
    for node in links:
        url = urljoin(base_url, str(node.get("href") or ""))
        parts = urlsplit(url)
        if (parts.hostname or "").endswith("linkedin.com") and parts.path.startswith("/redir/"):
            url = parse_qs(parts.query).get("url", [url])[0]
        if _host_matches(url, domains) and url not in found:
            found.append(url)
        if len(found) == 8:
            break
    post.extra["official_candidate_urls"] = found


def _matching_title(discovered: str, heading: str) -> bool:
    left, right = normalize_title(discovered), normalize_title(heading)
    def role(title: str) -> str | None:
        for label, pattern in (
            ("postdoc", r"\bpost\s*doc"),
            ("predoc", r"\bpredoc"),
            ("doctoral", r"\b(?:phd|doctoral|doctorand|doktorand|promov)"),
            ("research_staff", r"\bresearch (?:assistant|associate)\b"),
        ):
            if re.search(pattern, title):
                return label
        return None

    # Similar subject words cannot turn a predoc/RA into a doctoral or postdoc
    # vacancy with different minimum qualifications and funding arrangements.
    if role(left) != role(right):
        return False
    stop = {"the", "and", "for", "with", "position", "research", "researcher", "associate",
            "assistant", "doctoral", "phd", "student", "predoctoral", "fellow", "postdoc"}
    a = {word for word in left.split() if len(word) > 2 and word not in stop}
    b = {word for word in right.split() if len(word) > 2 and word not in stop}
    if not a or not b:
        return False  # generic titles do not identify a unique vacancy
    return (left == right or len(a & b) >= 2 and len(a & b) / len(a | b) >= 0.75)


class OfficialEmployerEnricher:
    def __init__(self, cfg: EnrichConfig):
        self.cfg = cfg
        self.remaining = cfg.max_official_lookups_per_run
        self.policies: dict[str, RobotFileParser | None] = {}
        self.policy_locks: dict[str, asyncio.Lock] = {}

    async def _permit(self, http: HttpClient, url: str, domains: tuple[str, ...]) -> None:
        if not _host_matches(url, domains):
            raise FetchError("URL is outside the approved employer domains")
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        async with self.policy_locks.setdefault(origin, asyncio.Lock()):
            if origin not in self.policies:
                try:
                    response = await http.request("GET", origin + "/robots.txt",
                                                  allowed_hosts=domains, headers=_HEADERS)
                    parser = RobotFileParser()
                    parser.parse(_safe_robots_lines(response.content))
                    self.policies[origin] = parser
                except FetchError as exc:
                    if exc.status == 404:
                        parser = RobotFileParser()
                        parser.parse(["User-agent: *", "Allow: /"])
                        self.policies[origin] = parser
                    else:
                        self.policies[origin] = None
                except ValueError:
                    self.policies[origin] = None
        policy = self.policies[origin]
        if policy is None or not policy.can_fetch("Collegeum", url):
            raise FetchError("Official employer robots permission unavailable")

    async def enrich(self, http: HttpClient, post: JobPostSchema) -> str | None:
        if not self.cfg.official_employer_enrichment or not _host_matches(post.url, _AGGREGATORS):
            return None
        domains = employer_domains(post.institution)
        urls = post.extra.get("official_candidate_urls", [])
        if not domains or not urls:
            post.extra["official_enrichment_status"] = "no_matching_employer_link"
            return None
        if self.remaining <= 0:
            post.extra["official_enrichment_status"] = "budget_deferred"
            return None
        self.remaining -= 1
        post.extra["official_enrichment_status"] = "unverified"
        try:
            return await asyncio.wait_for(self._follow(http, post, domains, urls),
                                          timeout=self.cfg.official_timeout_seconds)
        except (FetchError, TimeoutError, ValueError):
            post.extra["official_enrichment_status"] = "unavailable"
            return None

    async def _follow(self, http: HttpClient, post: JobPostSchema,
                      domains: tuple[str, ...], urls: list[str]) -> str | None:
        async def permit(url: str) -> None:
            await self._permit(http, url, domains)

        for url in urls[:self.cfg.max_official_candidates]:
            if not _host_matches(url, domains):
                continue
            try:
                response = await http.request("GET", url, allowed_hosts=domains,
                                              url_policy=permit, headers=_HEADERS)
            except FetchError as exc:
                if exc.status == 404:
                    continue  # another directly linked advert can replace a removed URL
                raise
            final = str(response.url)
            if is_pdf(response.content, response.headers.get("content-type", ""), final):
                text = extract_pdf_text(response.content, max_chars=_MAX_TEXT + 1) or ""
                headings = [text[:500]]
            else:
                soup = BeautifulSoup(response.text, "lxml")
                headings = [node.get_text(" ", strip=True) for node in soup.select("h1")]
                # JSON-LD supplies the primary title on some ATS templates.
                for node in soup.select('script[type="application/ld+json"]'):
                    try:
                        item = json.loads(node.get_text())
                    except (ValueError, TypeError):
                        continue
                    if isinstance(item, dict) and item.get("@type") == "JobPosting":
                        headings.append(str(item.get("title") or ""))
                text = html_to_text(response.text)
            headings = list(dict.fromkeys(normalize_title(heading) for heading in headings))
            if (not text or len(text) > _MAX_TEXT or len(headings) != 1
                    or not any(_matching_title(post.title, heading) for heading in headings)):
                continue
            facts: dict[str, Any] = {"apply_url": final}
            deadline, raw = extract_deadline(text)
            if deadline:
                post.deadline, post.deadline_text = deadline, raw
                facts["deadline"] = deadline.isoformat() + "T23:59:59Z"
                facts["deadline_note"] = raw
            elif re.search(r"\b(?:open|remains open) until filled\b", text, re.I):
                post.deadline, post.deadline_text = None, "Open until filled"
                facts.update(deadline=None, deadline_note="Open until filled")
            domain = next(domain for domain in domains if _host_matches(final, (domain,)))
            post.extra["official_evidence"] = {
                "schema_version": 1, "status": "verified", "evidence_class": "official_employer",
                "method": "linked_advert", "source_url": final, "verified_at": format_ts(),
                "identity": {"employer_domain": domain, "title": post.title,
                             "match_basis": "employer_and_title", "discovery_url": post.url},
                "content_sha256": hashlib.sha256(response.content).hexdigest(), "facts": facts,
            }
            post.extra["final_url"] = final
            post.extra["official_enrichment_status"] = "verified"
            post.description_snippet = text[:600]
            return text
        return None
