"""The ``boards`` collector: job boards -> ``RawItem`` for the main pipeline.

Order of work for one run (all async, a few sources at a time):

1. scrape every enabled ``[[board]]`` source;
2. cheap title-level rules (role wording, excluded titles, employer type, field,
   region, expiry) -- rejects here cost nothing and are simply re-judged tomorrow;
3. prioritize unseen postings before previously judged URLs;
4. read posting pages within the detail budget (following bit.ly & co.): deadline, PI, visa
   rules, "PhD required", filled/closed wording, dead links, real location;
5. emit a ``RawItem`` per new posting. Postings that failed a page-level rule are
   emitted too, with ``hints["reject"]`` set, so the pipeline records the verdict
   while allowing later changes to be reconsidered.

Postings over the page-reading budget are *not* emitted; the next run picks them up.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from ..core.urls import is_linkedin_provider_url
from ..models import RawItem
from .config import HttpConfig, Preferences, SourceConfig, load_board_sources
from .filter import RelevanceFilter, Verdict
from .heuristics import Enricher, check_still_open
from .http import HttpClient
from .models import JobPostSchema
from .scrapers import SCRAPERS, BaseScraper, SourceSkipped
from .scrapers.base import DiscoveryFetchError, DiscoveryParseError, generic_fetch_detail
from .utils.text import truncate

log = logging.getLogger(__name__)

__all__ = ["BoardRun", "SourceResult", "collect_boards", "check_links", "build_http"]


@dataclass
class SourceResult:
    scraper: BaseScraper
    posts: list[JobPostSchema] = field(default_factory=list)
    ok: bool = True
    skipped: bool = False
    error: str | None = None
    failure_stage: str | None = None
    seconds: float = 0.0
    n_relevant: int = 0
    n_new: int = 0

    def as_stats(self) -> dict[str, Any]:
        stats = {
            "kind": "board",
            "items": len(self.posts),
            "raw": len(self.posts),
            "relevant": self.n_relevant,
            "new": self.n_new,
            "fetched": 1 if self.ok and not self.skipped else 0,
            "errors": max(len(self.scraper.discovery_fetch_errors)
                          + len(self.scraper.discovery_parse_errors)
                          + len(self.scraper.discovery_limits), 0 if self.ok else 1),
            "ok": self.ok,
            "skipped": self.skipped,
            "may_be_empty": self.scraper.cfg.may_be_empty,
            "seconds": round(self.seconds, 1),
            "messages": [self.error] if self.error else [],
            "failure_stage": self.failure_stage,
            "failure_counts": {
                "fetch": len(self.scraper.discovery_fetch_errors),
                "parse": len(self.scraper.discovery_parse_errors),
                "limit": len(self.scraper.discovery_limits),
            },
        }
        # A successful, explicitly corroborated empty index is not an outage.
        # Never trust a previous run, a failed/partial result, or a skipped fetch.
        if (self.ok and not self.skipped and not self.posts and not stats["errors"]
                and getattr(self.scraper, "verified_empty_evidence", False) is True):
            stats["verified_empty_evidence"] = True
        # A successful LinkedIn guest response is NOT proof of search
        # completeness. Preserve request/rotation/limit observations next
        # to the usual source health, without marking intentional rotation
        # as an outage or changing any publication identity.
        search = getattr(self.scraper, "search_diagnostics", None)
        if isinstance(search, dict):
            stats["search_diagnostics"] = search
        return stats


@dataclass
class BoardRun:
    items: list[RawItem] = field(default_factory=list)
    stats: dict[str, dict[str, Any]] = field(default_factory=dict)
    rejected: dict[str, int] = field(default_factory=dict)
    known: int = 0
    deferred: int = 0

    def reject(self, reason: str | None) -> None:
        key = reason or "?"
        self.rejected[key] = self.rejected.get(key, 0) + 1


def build_http(cfg: HttpConfig, transport: httpx.AsyncBaseTransport | None = None) -> HttpClient:
    return HttpClient(
        timeout=cfg.timeout,
        max_retries=cfg.max_retries,
        backoff_base=cfg.backoff_base,
        default_min_interval=cfg.default_min_interval,
        user_agents=cfg.user_agents or None,
        transport=transport,
    )


def select_sources(
    sources: list[SourceConfig], only: set[str] | None = None
) -> list[SourceConfig]:
    """Enabled sources, or the ones named in ``only`` (by name, group or type).

    ``only={"boards"}`` means every enabled board. Naming a disabled source
    explicitly still runs it (useful for testing a fix).
    """
    if not only or "boards" in only:
        return [s for s in sources if s.enabled]
    return [
        s for s in sources
        if s.name in only or (s.enabled and (s.group in only or s.type in only))
    ]


async def _scrape_all(
    scrapers: list[BaseScraper], max_concurrent: int, timeout: float
) -> list[SourceResult]:
    if max_concurrent <= 0:
        raise ValueError("source concurrency must be positive")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("source timeout must be finite and positive")
    sem = asyncio.Semaphore(max_concurrent)

    async def one(s: BaseScraper) -> SourceResult:
        async with sem:
            t0 = time.monotonic()
            res = SourceResult(s)
            # Cap slow/problematic endpoints without weakening the global safety limit.
            configured = s.cfg.source_timeout_seconds
            source_timeout = min(timeout, configured) if configured is not None else timeout
            try:
                res.posts, _ = await asyncio.wait_for(s.run(), timeout=source_timeout)
                if s.discovery_fetch_errors:
                    res.ok = False
                    res.failure_stage = "fetch"
                    res.error = f"{len(s.discovery_fetch_errors)} discovery endpoint(s) failed"
                if s.discovery_parse_errors:
                    res.ok = False
                    res.failure_stage = "fetch/parse" if s.discovery_fetch_errors else "parse"
                    note = f"{len(s.discovery_parse_errors)} payload(s) parsed incompletely"
                    res.error = f"{res.error}; {note}" if res.error else note
                if s.discovery_limits:
                    res.ok = False
                    res.failure_stage = (
                        f"{res.failure_stage}/limit" if res.failure_stage else "limit"
                    )
                    note = f"{len(s.discovery_limits)} discovery limit(s) reached"
                    res.error = f"{res.error}; {note}" if res.error else note
                if getattr(s, "intentionally_deferred", False):
                    # A scheduled LinkedIn source can replay safe, known cards
                    # without new provider access. Do not create a new DLQ event
                    # or mark a zero-request cooldown as a source outage.
                    res.skipped = True
                    diagnostic = getattr(s, "search_diagnostics", {})
                    res.error = (
                        "skipped: LinkedIn provider access cooldown"
                        if diagnostic.get("provider_cooldown_active") else
                        "skipped: no due LinkedIn search queries"
                    )
            except TimeoutError:
                res.ok, res.error = False, f"timed out after {source_timeout:g}s"
                res.failure_stage = "timeout"
            except SourceSkipped as exc:
                res.skipped, res.error = True, f"skipped: {exc}"
            except Exception as exc:  # noqa: BLE001 - one broken source must not sink the run
                res.ok, res.error = False, f"{type(exc).__name__}: {exc}"[:500]
                res.failure_stage = (
                    "fetch" if isinstance(exc, DiscoveryFetchError)
                    else "parse" if isinstance(exc, DiscoveryParseError) else "discovery"
                )
                log.warning("board %s failed: %s", s.name, res.error)
            res.seconds = time.monotonic() - t0
            log.info("board %-28s %4d postings %s", s.name, len(res.posts),
                     "(skipped)" if res.skipped else "" if res.ok else "FAILED")
            return res

    return list(await asyncio.gather(*(one(s) for s in scrapers)))


def _structured_text(post: JobPostSchema) -> str:
    """What the list page told us, as labelled lines (used when no page text exists)."""
    lines = [
        ("Institution", post.institution),
        ("Department", post.department),
        ("Location", post.location or post.country),
        ("Fields", post.fields_of_research),
        ("Deadline", post.deadline.isoformat() if post.deadline else post.deadline_text),
        ("Supervisor", post.pi_name),
    ]
    head = "\n".join(f"{k}: {v}" for k, v in lines if v)
    return "\n".join(x for x in (head, post.description_snippet) if x)


def to_raw_item(post: JobPostSchema, verdict: Verdict, *, detail: str = "",
                reject: str | None = None, enriched: bool = False) -> RawItem:
    final_url = post.extra.get("final_url") or ""
    apply_hint = final_url if final_url and final_url != post.url else None
    text = detail or _structured_text(post) or post.title
    hints: dict[str, Any] = {
        "board": True,
        "institution": post.institution or None,
        "department": post.department,
        "country": post.country,
        "country_basis": post.extra.get("official_country_basis"),
        "region": post.region,
        "location": post.location,
        "fields": post.fields_of_research,
        "deadline": post.deadline.isoformat() if post.deadline else None,
        "deadline_text": post.deadline_text,
        "pi": post.pi_name,
        "visa_note": post.visa_note,
        "field_implied": post.field_implied,
        "employer_required": bool(post.extra.get("employer_required")),
        "strong": verdict.strong,
        "score": verdict.score,
        "summary": truncate(post.description_snippet or "", 600),
        "final_url": final_url or None,
        "enriched": enriched,
        "reject": reject,
        "closed_reason": post.extra.get("closed_reason"),
        "official_evidence": post.extra.get("official_evidence"),
        "official_enrichment_status": post.extra.get("official_enrichment_status"),
    }
    return RawItem(
        source=post.source,
        source_url=post.extra.get("euraxess_vacancy_url") or post.url,
        title=post.title,
        text=text[:12000],
        apply_url_hint=apply_hint,
        hints={k: v for k, v in hints.items() if v not in (None, "")},
    )


def _is_duplicate_in_run(
    candidates: dict[str, tuple[SourceResult, JobPostSchema, Verdict]],
    by_url: dict[str, str],
    post: JobPostSchema,
    verdict: Verdict,
) -> bool:
    """True when `post` duplicates a posting already kept in this run.

    ``by_url`` can outlive its candidate: a duplicate URL under a second job id
    removes the earlier candidate, while ``by_url`` keeps a stale id under
    another URL key. Indexing ``candidates`` blindly then raises KeyError and
    fails the whole board, so the lookup is defensive.
    """
    other_id = by_url.get(post.url)
    if not other_id or other_id == post.job_id:
        return False
    prior = candidates.get(other_id)
    if prior is None:
        return False
    if verdict.score <= prior[2].score:
        return True
    del candidates[other_id]
    return False


async def _collect(
    sources: list[SourceConfig],
    prefs: Preferences,
    known: Callable[[str], bool],
    http: HttpClient,
) -> BoardRun:
    out = BoardRun()
    flt = RelevanceFilter(prefs.filters)
    scrapers: list[BaseScraper] = []
    for cfg in sources:
        if cfg.type not in SCRAPERS:
            out.stats[cfg.name] = {"kind": "board", "ok": False, "items": 0, "errors": 1,
                                   "messages": [f"unknown board type {cfg.type!r}"]}
            continue
        scraper = SCRAPERS[cfg.type](cfg, http)
        if cfg.type == "linkedin" and cfg.opt("checkpoint_path"):
            # The already-restored seen journal is authoritative. Once a
            # posting has a durable decision, no replay buffer should retain
            # it indefinitely and prevent fresh query discovery.
            register_known = getattr(scraper, "set_known_url", None)
            if callable(register_known):
                register_known(known)
        scrapers.append(scraper)
    if not scrapers:
        return out
    results = await _scrape_all(scrapers, prefs.http.max_concurrent_sources,
                                prefs.http.source_timeout)

    # ---- 1. title-level rules + region + canonical-URL duplicates -------------------
    candidates: dict[str, tuple[SourceResult, JobPostSchema, Verdict]] = {}
    # Same title/employer does not prove identical vacancies. Different URLs
    # may have separate supervisors, deadlines and applications; later, the
    # enriched deduper checks actual job identity before combining candidates.
    by_url: dict[str, str] = {}
    def release_filtered(res: SourceResult, post: JobPostSchema) -> None:
        release = getattr(res.scraper, "drop_filtered", None)
        if callable(release):
            release(post)

    for res in results:
        for post in res.posts:
            verdict = flt.evaluate(post)
            if not verdict.keep:
                out.reject(verdict.reason)
                release_filtered(res, post)
                continue
            flt.assign_region(post)
            ok, why = flt.region_ok(post)
            if not ok:
                out.reject(why)
                release_filtered(res, post)
                continue
            res.n_relevant += 1
            if _is_duplicate_in_run(candidates, by_url, post, verdict):
                out.reject("duplicate-in-run")
                continue
            by_url[post.url] = post.job_id
            prev = candidates.get(post.job_id)
            if not prev or verdict.score > prev[2].score:
                candidates[post.job_id] = (res, post, verdict)

    # ---- 2. unseen postings first, then refresh known URLs within the same budget --
    new_items = []
    known_items = []
    for item in candidates.values():
        if known(item[1].url):
            out.known += 1
            known_items.append(item)
        else:
            new_items.append(item)
    new_items.sort(key=lambda v: -v[2].score)
    known_items.sort(key=lambda v: -v[2].score)
    new_items.extend(known_items)

    # ---- 3. read each new posting's page -------------------------------------------
    enrich = prefs.enrich
    to_enrich = [(res.scraper, post) for res, post, _ in new_items][: enrich.max_details_per_run]
    enriched_ids = await Enricher(enrich).enrich_many(to_enrich)
    attempted = {p.job_id for _, p in to_enrich}

    # ---- 4. page-level rules --------------------------------------------------------
    for res, post, verdict in new_items:
        pid = post.job_id
        if enrich.fetch_details and pid not in attempted:
            out.deferred += 1  # over today's budget: the next run picks it up
            continue
        reason: str | None = None
        detail = post.extra.pop("detail_text", "")
        strong = verdict.strong
        requires_advert = getattr(res.scraper, "requires_verified_detail", False)
        if (
            requires_advert and not post.extra.get("official_detail_verified")
            and not post.extra.get("closed")
        ):
            # New exact-source contracts require the matching advert, even for
            # a strong predoc title. Preserve all legacy best-effort behavior.
            out.deferred += 1
            res.ok = False
            stage = post.extra.get("official_detail_failure_stage", "fetch")
            stage = stage if stage in {"fetch", "parse"} else "parse"
            res.failure_stage = res.failure_stage or stage
            res.error = (
                "Official advert has an elapsed start; candidate deferred"
                if post.extra.get("official_detail_failure_reason") == "past_start_unconfirmed"
                else "Official advert detail unverified; candidate deferred"
            )
            errors = (res.scraper.discovery_fetch_errors if stage == "fetch"
                      else res.scraper.discovery_parse_errors)
            errors.append("Official advert detail unverified")
            continue
        if post.extra.get("closed"):
            reason = "filled-or-closed"
        elif detail and any(rx.search(detail[:2000]) for rx in flt.emp_banned):
            reason = "excluded-employer"  # e.g. "J-PAL Europe" named only in the ad text
        elif pid in enriched_ids and detail:
            subject = post.extra.pop("official_subject_text", "") if requires_advert else detail
            field_v = flt.field_verdict_long(subject)
            if field_v == "unwanted":
                reason = "wrong-field-detail"
            elif (verdict.needs_field_check or requires_advert) and field_v != "wanted":
                reason = "no-field-in-detail"
        elif verdict.needs_field_check and not strong:
            out.deferred += 1  # page unreachable today and field unknown: retry tomorrow
            continue
        if not reason and prefs.filters.exclude_phd_positions and post.extra.get("phd_required") and not strong:
            reason = "requires-phd"
        if not reason:
            ok, why = flt.region_ok(post)  # the page may have revealed the location
            if not ok:
                reason = why
        if not reason:
            again = flt.evaluate(post)  # the page may have revealed a past deadline
            if not again.keep and again.reason in ("expired", "stale"):
                reason = again.reason
        if reason:
            out.reject(reason)
        else:
            res.n_new += 1
        if post.extra.get("closed"):
            post.extra["closed_reason"] = post.extra["closed"]
        out.items.append(
            to_raw_item(post, verdict, detail=detail, reject=reason, enriched=pid in enriched_ids)
        )

    for res in results:
        flush = getattr(res.scraper, "flush_checkpoint", None)
        if callable(flush):
            flush()
        out.stats[res.scraper.name] = res.as_stats()
    return out


def collect_boards(
    sources_config: str,
    prefs: Preferences,
    *,
    known: Callable[[str], bool] = lambda _url: False,
    only: set[str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> BoardRun:
    """Synchronous entry point used by ``ingest.collectors.gather``."""
    sources = select_sources(load_board_sources(sources_config), only)
    if not sources:
        return BoardRun()

    async def go() -> BoardRun:
        async with build_http(prefs.http, transport) as http:
            return await _collect(sources, prefs, known, http)

    return asyncio.run(go())


def verify_boards(
    sources_config: str, prefs: Preferences,
    *, transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, dict[str, Any]]:
    """Probe discovery through production adapters without gating or enrichment."""
    sources = select_sources(load_board_sources(sources_config))

    async def go() -> dict[str, dict[str, Any]]:
        stats: dict[str, dict[str, Any]] = {}
        async with build_http(prefs.http, transport) as http:
            scrapers = []
            for cfg in sources:
                if cfg.type not in SCRAPERS:
                    stats[cfg.name] = {"ok": False, "errors": 1, "items": 0,
                                       "messages": [f"unknown board type {cfg.type!r}"]}
                else:
                    scrapers.append(SCRAPERS[cfg.type](cfg, http))
            results = await _scrape_all(
                scrapers, prefs.http.max_concurrent_sources, prefs.http.source_timeout,
            )
            stats.update({result.scraper.name: result.as_stats() for result in results})
        return stats

    return asyncio.run(go())


# ------------------------------------------------------------------------------------
# Is it still open?  (before sending, and every few days after)
# ------------------------------------------------------------------------------------

class _Opener:
    """Opens any link the generic way: follows redirects, reads Workday via its API."""

    def __init__(self, http: HttpClient):
        self.http = http

    async def fetch_detail(self, post: JobPostSchema) -> str | None:
        return await generic_fetch_detail(self.http, post)


def check_links(
    links: dict[Any, tuple[Any, ...]],
    http_cfg: HttpConfig,
    *,
    concurrency: int = 6,
    transport: httpx.AsyncBaseTransport | None = None,
    verified_open: set[Any] | None = None,
    skipped_provider: set[Any] | None = None,
) -> dict[Any, str | None]:
    """``{key: (title, url[, deadline])}`` -> ``{key: reason it is filled/closed, or None}``.

    Passing the known deadline (a ``date``) stops a dated line such as "review
    of applications begins 15 Sep" from being mistaken for a passed deadline.

    A link that answers 404 produces ambiguous missing-page evidence, which
    pipeline callers confirm on a separate day before closing the listing.
    Explicit 410, clear closure text and Workday canApply=false are stronger
    closure evidence. Unreachable is not proof of closure.
    """
    if concurrency <= 0:
        raise ValueError("link-check concurrency must be positive")
    if not links:
        return {}

    async def go() -> dict[Any, str | None]:
        out: dict[Any, str | None] = {}
        sem = asyncio.Semaphore(concurrency)
        async with build_http(http_cfg, transport) as http:
            opener = _Opener(http)

            async def one(key: Any, title: str, url: str, deadline: Any = None) -> None:
                async with sem:
                    if is_linkedin_provider_url(url):
                        # No generic request can evade the LinkedIn adapter's
                        # provider restriction or inflate reachability evidence.
                        out[key] = None
                        if skipped_provider is not None:
                            skipped_provider.add(key)
                        return
                    post = JobPostSchema(title=title or "position", url=url, source="recheck",
                                         deadline=deadline)
                    try:
                        out[key] = await check_still_open(opener, post)
                        if out[key] is None and post.extra.get("recheck_reached"):
                            if verified_open is not None:
                                verified_open.add(key)
                    except Exception as exc:  # noqa: BLE001 - never fail a run over a recheck
                        log.info("recheck failed for %s: %s", url, exc)
                        out[key] = None

            await asyncio.gather(*(one(k, *value) for k, value in links.items()))
        return out

    return asyncio.run(go())
