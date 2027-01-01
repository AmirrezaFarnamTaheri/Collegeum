"""The ETL orchestrator.

Lifecycle of one candidate, in the order the stages actually run:

    seen? -> gate -> budget -> extract -> coerce -> threshold -> preferences
          -> dedupe -> INSERT(pending) -> still open? -> broadcast -> mark published

and, once per run, for listings already sent: re-check the preferences, and
re-visit a few links every day so filled positions drop off /positions and the
dashboard.

Two orderings here differ from the reviewed implementation and both are
correctness fixes, not preferences.

**The seen-check runs before extraction, not after.** The reviewed pipeline
sent every ingested item to the model and only then checked whether it was a
duplicate. Feeds re-serve the same entries every day, so that design pays a
model request per listing per day, forever. With a daily request quota as the
binding constraint, it exhausts the budget on re-reading yesterday's postings
and never reaches today's. Checking ``seen_items`` first makes spend
proportional to genuinely new items.

**The row is inserted before the broadcast, not after.** The reviewed code
broadcast first and inserted second, so a crash in between left a message in
the channel with no record of it -- and the next run would send it again. Here
the row goes in as ``pending``, the broadcast happens, and success flips it to
``published``. A crash leaves a recoverable pending row, which the next run
loads before broadcasting. An uncertain remote acceptance still requires
reconciliation; inserting first does not establish exactly-once delivery.
"""

from __future__ import annotations

import faulthandler
import hashlib
import json
import os
import re
import sys
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, cast

from . import state
from .boards.config import Preferences, load_board_sources, load_preferences
from .core import gating
from .core.db import Database
from .core.db import init as init_db
from .core.dedupe import Deduplicator
from .core.health import public_failure, source_error_count, source_status, source_summary
from .core.hygiene import repair_listings
from .core.output_quality import application_url_issue, authentication_page_text
from .core.ratelimit import QuotaExceeded
from .core.textproc import truncate
from .core.timeparse import format_ts, parse_datetime, utcnow
from .core.urls import url_hash
from .extract import ExtractionError, RateLimited, build_extractor
from .extract.heuristic import UNKNOWN_INSTITUTION, HeuristicExtractor, _deadline_iso
from .ingest.career import idle_career_health, poll_career
from .ingest.collectors import gather
from .ingest.http import PoliteClient
from .ingest.life_sciences import poll_life_sciences
from .ingest.rotation import load_rotation, save_rotation, scheduled_sources
from .ingest.sources import load_sources
from .logging_setup import get_logger
from .models import CoercionError, ExtractionResult, PredocListing, RawItem, coerce
from .models import salary_value_is_artifact as _implausible_salary
from .policy import Policy
from .publish.admissions import publish_official_admissions
from .publish.feedback import FeedbackStore
from .publish.official_calls import official_calls_health, publish_official_calls
from .publish.telegram import (
    TelegramClient,
    TelegramError,
    render_card,
    render_historical_card,
    render_keyboard,
)
from .publish.telegram_intents import GitHubIntentReserver, enforce_production_reservation
from .routing import Channel, Router
from .settings import Settings

log = get_logger(__name__)

__all__ = ["RunStats", "run", "EXIT_OK", "EXIT_PARTIAL", "EXIT_FATAL"]

EXIT_OK = 0
EXIT_PARTIAL = 1  # completed, but some items landed in the dead-letter queue
EXIT_FATAL = 2  # could not complete


@dataclass
class RunStats:
    run_id: str = ""
    ingested: int = 0
    already_seen: int = 0
    gated: int = 0
    extracted: int = 0
    low_confidence: int = 0
    duplicates: int = 0
    refreshed: int = 0
    published: int = 0
    errors: int = 0
    source_errors: int = 0
    sources: dict[str, int] = field(default_factory=dict)
    llm_calls: int = 0
    quota_stopped: bool = False
    stalled: bool = False  # an extraction batch was abandoned
    expired: int = 0
    not_wanted: int = 0  # failed config/preferences.toml (region, field, employer...)
    closed_before_send: int = 0  # link dead / "position filled" when checked just before sending
    closed_found: int = 0  # sent earlier, found filled/closed on a later re-check
    refiltered: int = 0  # sent earlier, no longer matches the (edited) preferences
    outcome: str = "ok"
    gate_reasons: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _run_id() -> str:
    return os.environ.get("GITHUB_RUN_ID") or uuid.uuid4().hex[:12]


def _listing_row(
    listing: PredocListing,
    *,
    source: str,
    signature: bytes | None,
    hints: dict[str, Any] | None = None,
) -> dict[str, Any]:
    hints = hints or {}
    return {
        "url_hash": url_hash(listing.apply_url),
        "apply_url": listing.apply_url,
        "source_url": listing.source_url,
        "source": source,
        "title": listing.title,
        "institution": listing.institution,
        "principal_investigator": listing.principal_investigator,
        "country": listing.location.country,
        "city": listing.location.city,
        "is_remote": int(listing.location.is_remote),
        "duration_years": listing.duration_years,
        "deadline": format_ts(listing.deadline) if listing.deadline else None,
        "disciplines": json.dumps([d.value for d in listing.disciplines]),
        "visa_sponsorship_status": listing.visa_sponsorship_status.value,
        "summary": listing.summary,
        "language": listing.language,
        "model_confidence": listing.model_confidence,
        "rule_score": listing.rule_score,
        "confidence": listing.confidence,
        "signature": signature,
        "first_seen_at": None,
        "last_seen_at": None,
        "status": "pending",
        "deadline_note": listing.deadline_note,
        "visa_note": listing.visa_note,
        # What the job board said about department / research fields: kept so
        # the daily preference re-check sees what the first check saw.
        "department": hints.get("department"),
        "fields": hints.get("fields"),
        "salary_min": listing.salary_min,
        "salary_max": listing.salary_max,
        "salary_currency": listing.salary_currency,
        "salary_period": listing.salary_period,
        "salary_raw": listing.salary_raw,
        "tools_required": json.dumps(listing.tools_required),
        "tools_preferred": json.dumps(listing.tools_preferred),
        "min_degree": listing.min_degree,
        "degree_note": listing.degree_note,
        "start_term": listing.start_term,
        "start_date": listing.start_date,
        "official_evidence": hints.get("official_evidence"),
    }


def _listing_from_row(row: Any) -> PredocListing:
    """Rebuild a domain object from a stored row, for republishing."""
    from .core.timeparse import parse_datetime
    from .models import Discipline, Location, VisaStatus, sanitize_summary

    raw_disc = row.get("disciplines") if isinstance(row, dict) else row["disciplines"]
    if isinstance(raw_disc, list):
        disc_names = raw_disc
    elif isinstance(raw_disc, str):
        try:
            disc_names = json.loads(raw_disc or "[]")
        except (ValueError, TypeError):
            disc_names = []
    else:
        disc_names = []
    disciplines = [Discipline(d) for d in disc_names if d in Discipline._value2member_map_] or [
        Discipline.OTHER
    ]

    def _get(key: str) -> Any:
        try:
            return row[key]
        except (KeyError, IndexError):
            return None

    raw_req = _get("tools_required")
    if isinstance(raw_req, list):
        tools_req = raw_req
    elif isinstance(raw_req, str):
        try:
            tools_req = json.loads(raw_req or "[]")
        except (ValueError, TypeError):
            tools_req = []
    else:
        tools_req = []

    raw_pref = _get("tools_preferred")
    if isinstance(raw_pref, list):
        tools_pref = raw_pref
    elif isinstance(raw_pref, str):
        try:
            tools_pref = json.loads(raw_pref or "[]")
        except (ValueError, TypeError):
            tools_pref = []
    else:
        tools_pref = []

    clean_summary = sanitize_summary(
        row["summary"] or "",
        title=row["title"],
        institution=row["institution"],
        pi=row["principal_investigator"],
    )

    return PredocListing(
        title=row["title"],
        institution=row["institution"],
        principal_investigator=row["principal_investigator"],
        location=Location(
            country=row["country"] or "",
            city=row["city"],
            is_remote=bool(row["is_remote"]),
        ),
        duration_years=row["duration_years"],
        deadline=parse_datetime(row["deadline"]),
        disciplines=disciplines,
        visa_sponsorship_status=VisaStatus(row["visa_sponsorship_status"]),
        summary=clean_summary,
        language=row["language"] or "en",
        apply_url=row["apply_url"],
        source_url=row["source_url"],
        model_confidence=row["model_confidence"] or 0.0,
        rule_score=row["rule_score"] or 0.0,
        confidence=row["confidence"] or 0.0,
        deadline_note=_get("deadline_note"),
        visa_note=_get("visa_note"),
        salary_min=_get("salary_min"),
        salary_max=_get("salary_max"),
        salary_currency=_get("salary_currency"),
        salary_period=_get("salary_period"),
        salary_raw=_get("salary_raw"),
        tools_required=tools_req,
        tools_preferred=tools_pref,
        min_degree=_get("min_degree"),
        degree_note=_get("degree_note"),
        start_term=_get("start_term"),
        start_date=_get("start_date"),
    )


# Each request is already bounded; a batch that outlives this has stalled.
EXTRACTION_BATCH_SECONDS = 600.0


@contextmanager
def _extraction_pool(workers: int, stats: RunStats) -> Iterator[ThreadPoolExecutor]:
    """A thread pool that does not wait for workers once the batch has stalled."""
    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        yield pool
    finally:
        pool.shutdown(wait=not stats.stalled, cancel_futures=stats.stalled)


def _finished_in_time(futures: list[Future[Any]], stats: RunStats) -> Iterator[Future[Any]]:
    """Yield finished extractions; give up on a stalled batch and say where it hung.

    Unfinished items are not marked as seen, so the next run retries them.
    """
    try:
        yield from as_completed(futures, timeout=EXTRACTION_BATCH_SECONDS)
    except FutureTimeout:
        stats.stalled = True
        stats.errors += 1
        stats.outcome = "partial"
        log.error("extraction_stalled", unfinished=sum(not f.done() for f in futures))
        if sys.__stderr__ is not None:
            faulthandler.dump_traceback(file=sys.__stderr__, all_threads=True)


def _merge_hints(result: ExtractionResult, hints: dict[str, Any]) -> ExtractionResult:
    """Fill what a model missed with what the job-board scraper already knew."""
    if not hints.get("board"):
        return result
    update: dict[str, Any] = {}
    if not result.institution and hints.get("institution"):
        update["institution"] = hints["institution"]
    if not result.country and hints.get("country") not in (None, "Europe", "Other"):
        update["country"] = hints["country"]
    # A configured country alone cannot resolve cities such as Durham or Cambridge.
    # Require the matching city, state, country and ZIP on the board as well.
    city = (result.city or "").strip()
    if city and hints.get("country") == "United States" and re.fullmatch(
        rf"{re.escape(city)},\s*[A-Z]{{2}},\s*US(?:A)?,?\s+\d{{5}}(?:-\d{{4}})?",
        str(hints.get("location") or "").strip(), re.I,
    ):
        update["country"] = "United States"
    if not result.deadline and hints.get("deadline"):
        update["deadline"] = _deadline_iso(hints["deadline"])
    if not result.principal_investigator and hints.get("pi"):
        update["principal_investigator"] = hints["pi"]
    if not result.application_url and hints.get("final_url"):
        update["application_url"] = hints["final_url"]
    if not result.visa_note and hints.get("visa_note"):
        update["visa_note"] = hints["visa_note"]
    return result.model_copy(update=update) if update else result


def _meaningful_refresh_facts(facts: dict[str, Any]) -> dict[str, Any]:
    """Do not downgrade reviewed facts when a later extraction has no answer.

    A published requirement such as a verified master's degree cannot be
    erased by a later model response of "unstated". Explicit corrections
    remain possible through the existing reviewed fact-refresh mechanism.
    """
    return {
        key: value for key, value in facts.items()
        if value not in (None, "", "[]", "unknown")
        and not (key == "min_degree" and isinstance(value, str)
                 and value.strip().casefold() == "unstated")
    }


def _really_same(db: Database, other_id: int, listing: PredocListing, item: RawItem) -> bool:
    """Veto a near-duplicate match that is really two different jobs.

    Cross-posting happens *between* boards. Two postings on the same board
    with different addresses are two jobs (Stockholm University often has
    several "Research assistant in economics" posts at once), and two named
    supervisors who differ mean two jobs too.
    """
    other = db.listing(other_id)
    if other is None:
        return True
    if item.hints.get("board") and other["source"] == item.source:
        from .core.urls import canonicalize_url

        if canonicalize_url(other["source_url"]) != canonicalize_url(item.source_url):
            return False
    mine, theirs = (
        _surnames(listing.principal_investigator),
        _surnames(other["principal_investigator"]),
    )
    # "Jane Doe" vs "J. Doe", or "A. Smith, J. Doe" vs "Jane Doe": same people.
    return not (mine and theirs and not mine & theirs)


def _surnames(names: str | None) -> set[str]:
    parts = re.split(r",|;|&|\band\b", names or "", flags=re.IGNORECASE)
    return {p.split()[-1].strip(".").lower() for p in parts if p.split()}


def _official_refresh_matches(
    db: Database, existing: Any, listing: PredocListing, item: RawItem,
    official: dict[str, Any],
) -> bool:
    """Employer authority does not prove that two adverts are the same vacancy."""
    from .core.identity import normalize_institution
    from .core.official_vacancy import load_official_evidence
    from .core.urls import canonicalize_url

    def cohorts(title: str, summary: str) -> set[str]:
        years = set(re.findall(r"\b20\d{2}\b", title))
        for pattern in (r"\b(?:intake|cohort|entry)\s+(20\d{2})\b",
                        r"\b(20\d{2})\s+(?:intake|cohort|entry)\b"):
            years.update(re.findall(pattern, summary, re.I))
        return years

    old_years = cohorts(existing["title"], existing["summary"] or "")
    new_years = cohorts(listing.title, listing.summary)
    if old_years and new_years and old_years != new_years:
        return False
    proof = official["identity"]
    if proof.get("discovery_url") and (
        canonicalize_url(proof["discovery_url"]) != canonicalize_url(item.source_url)
    ):
        return False
    saved_proof = load_official_evidence(existing["official_evidence"])
    if saved_proof and proof.get("requisition_id"):
        saved_identity = saved_proof["identity"]
        if saved_identity.get("requisition_id"):
            # A matching employer requisition is stronger than the heuristic
            # same-board URL veto: employers can move or repost the same job.
            # Explicit conflicting cohort evidence was rejected above.
            return bool(saved_identity["requisition_id"] == proof["requisition_id"]
                        and saved_identity["employer_domain"] == proof["employer_domain"])
    if not _really_same(db, int(existing["id"]), listing, item):
        return False
    # A reused admissions/careers page has no vacancy-specific identity. A
    # numbered advert/reference or a matching employer requisition is needed.
    def specific(url: str) -> bool:
        from urllib.parse import urlsplit

        parsed = urlsplit(url)
        return bool(re.search(r"\d{3,}", parsed.path + "?" + parsed.query))

    if (canonicalize_url(existing["source_url"]) == canonicalize_url(item.source_url)
            and specific(item.source_url)):
        return True
    return (
        canonicalize_url(existing["apply_url"]) == canonicalize_url(official["source_url"])
        and specific(official["source_url"])
        and existing["title"].strip().casefold() == listing.title.strip().casefold()
        and normalize_institution(existing["institution"])
        == normalize_institution(listing.institution)
    )


def _dedupe_institution(listing: PredocListing, item: RawItem) -> str:
    """Two unrelated "Research Assistant" posts with no named employer are not duplicates."""
    if listing.institution == UNKNOWN_INSTITUTION:
        return f"unknown-{url_hash(item.source_url)[:12]}"
    return listing.institution


def _clear_stale_salary(
    db: Database,
    listing_id: int,
    stored: Any,
    listing: PredocListing,
    facts: dict[str, Any],
) -> None:
    """Erase a stored salary that the corrected parser would never produce.

    The refresh path drops ``None`` values on purpose, so a fixed parser
    cannot overwrite a value it has since learned is wrong. This restores that
    ability: when the advert still quotes a salary but the stored bounds look
    like a year or an out-of-range number, the stored bounds are cleared so
    the corrected value (or the absence of one) is what the journal records.
    """
    raw = str(stored["salary_raw"] or listing.salary_raw or "")
    # Only a bound that is still wrong may be cleared: a bound the new
    # extraction replaced with a real amount is corrected by the refresh
    # itself, and a bound that was always plausible must survive.
    stale: list[str] = []
    for column, fresh in (("salary_min", listing.salary_min),
                           ("salary_max", listing.salary_max)):
        if fresh is not None:
            continue
        if _implausible_salary(stored[column], raw):
            stale.append(column)
    if not stale:
        return
    if not raw:
        # Without the advert's own words there is no evidence that the stored
        # number is a misparse. A transient parse failure must not erase a
        # salary that may well be correct.
        return
    columns = list(stale)
    remaining_amount = any(
        facts.get(column, stored[column]) is not None
        for column in ("salary_min", "salary_max") if column not in stale
    )
    if not remaining_amount:
        # Metadata belongs to both bounds. Preserve it when one valid bound
        # survives, or when the new extraction observed it independently.
        columns.extend(
            column for column in ("salary_currency", "salary_period")
            if facts.get(column) is None
        )
    db.clear_listing_facts(listing_id, columns)
    for column in columns:
        facts.pop(column, None)
    log.info("stale_salary_cleared", listing_id=listing_id, columns=columns)


def _pre_extract(
    item: RawItem,
    *,
    db: Database,
    stats: RunStats,
    policy: Policy | None = None,
) -> tuple[gating.GateResult, str, str] | None:
    """Evaluate seen-check and pre-extraction gating for one item."""
    source_key = url_hash(item.source_url)
    # The verdict also depends on title and structured collector evidence.
    # Version the digest so legacy text-only verdicts are reconsidered once.
    evidence = json.dumps(
        {"text": item.text, "title": item.title, "apply_url_hint": item.apply_url_hint,
         "hints": item.hints},
        sort_keys=True, ensure_ascii=False, default=str,
    )
    evidence_hash = hashlib.sha256(evidence.encode("utf-8")).hexdigest()
    # A rejected vacancy must be eligible for reconsideration when the rules
    # change. Previous candidate-v3 hashes covered only scraped evidence,
    # making old PhD/postdoc/discipline rejections effectively permanent.
    policy_fingerprint = policy.decision_fingerprint if policy else "no-policy"
    digest = f"candidate-v4:{policy_fingerprint}:{evidence_hash}"
    board = bool(item.hints.get("board"))

    # A previously published (or still pending) vacancy can be explicitly
    # withdrawn on its original board. Record the closure on the listing, not
    # solely in seen_items, so that the website and retry queue reflect it now.
    # A single HTTP 404 is weaker evidence and needs a second-day observation.
    if board and item.hints.get("reject") == "filled-or-closed":
        existing = db.listing_by_url(item.source_url)
        if existing is not None and not existing["closed_at"]:
            closed_listing_id = int(existing["id"])
            evidence = str(item.hints.get("closed_reason") or "")
            if "HTTP 404" in evidence:
                if db.observe_http_404(closed_listing_id):
                    db.mark_closed(closed_listing_id, "confirmed HTTP 404 on separate days")
                    stats.closed_found += 1
            else:
                db.mark_closed(
                    closed_listing_id, evidence or "board reports vacancy filled or closed"
                )
                if existing["status"] == "published":
                    stats.closed_found += 1
                else:
                    stats.closed_before_send += 1

    seen = db.seen(source_key)
    prior = (seen["content_hash"] or "") if seen is not None else ""
    same_candidate = prior == f"candidate-v3:{evidence_hash}" or (
        prior.startswith("candidate-v4:") and prior.endswith(f":{evidence_hash}")
    )
    if seen is not None and (prior == digest or same_candidate) and not (
        _extraction_retry_due(seen, digest)
    ):
        # Every v3 rejection predates the policy-version field, not just
        # PhD/postdoc decisions. Reconsider each old rejection once under the
        # current policy; retain the fast path for previously accepted listings.
        reconsider = seen["decision"] == "rejected" and (
            prior.startswith("candidate-v3:")
            or (prior.startswith("candidate-v4:") and prior != digest)
        )
        if not reconsider:
            stats.already_seen += 1
            listing_id = seen["listing_id"]
            if listing_id is None:
                # Safe provenance recovery only for an exact URL identity.
                original = db.listing_by_url_hash(source_key)
                listing_id = int(original["id"]) if original is not None else None
            if prior != digest:
                db.mark_seen(
                    source_key, source=item.source, decision=seen["decision"],
                    reason=seen["reason"] or "", content_hash=digest,
                    listing_id=listing_id,
                )
            if listing_id:
                db.touch_listing(int(listing_id))
            return None

    if item.hints.get("reject"):
        # The board collector already read the job page and found a reason
        # (filled, wrong field, US, PhD required...). Record it; no extraction.
        reason = f"board:{item.hints['reject']}"
        stats.not_wanted += 1
        stats.gate_reasons[reason] = stats.gate_reasons.get(reason, 0) + 1
        db.mark_seen(
            source_key,
            source=item.source,
            decision="rejected",
            reason=reason,
            content_hash=digest,
        )
        return None

    allow_phd = not policy.prefs.filters.exclude_phd_positions if policy and policy.prefs else True
    gate = gating.evaluate(
        item.text,
        title=item.title,
        url=item.source_url,
        known_vacancy=board,
        allow_phd=allow_phd,
        allow_postdoc=True,
    )
    if not gate.passed:
        stats.gated += 1
        stats.gate_reasons[gate.reason] = stats.gate_reasons.get(gate.reason, 0) + 1
        db.mark_seen(
            source_key,
            source=item.source,
            decision="rejected",
            reason=gate.reason,
            content_hash=digest,
        )
        return None

    return gate, source_key, digest


def _post_extract(
    item: RawItem,
    *,
    gate_score: float,
    gate_lang: str,
    source_key: str,
    digest: str,
    result: Any,
    db: Database,
    deduper: Deduplicator,
    settings: Settings,
    stats: RunStats,
    policy: Policy | None = None,
) -> PredocListing | None:
    """Coerce, check policy, deduplicate, and persist an extracted listing."""
    if result is None:
        return None

    stats.extracted += 1
    result = _merge_hints(result, item.hints)

    try:
        listing = coerce(
            result,
            source_url=item.source_url,
            rule_score=gate_score,
            language=gate_lang,
            fallback_summary=item.text,
            confidence=gating.blend_confidence(
                result.confidence, gate_score, weight=settings.model_confidence_weight
            ),
        )
    except CoercionError as exc:
        stats.gated += 1
        reason = f"model:{result.rejection_reason or 'rejected'}"
        stats.gate_reasons[reason] = stats.gate_reasons.get(reason, 0) + 1
        db.mark_seen(
            source_key,
            source=item.source,
            decision="rejected",
            reason=str(exc)[:200],
            content_hash=digest,
        )
        return None

    from .core.official_vacancy import load_official_evidence

    official = load_official_evidence(item.hints.get("official_evidence"))
    if official:
        facts = official["facts"]
        domain_fields = {key: value for key, value in facts.items()
                         if key in PredocListing.model_fields}
        location = listing.location.model_dump()
        location.update({key: value for key, value in facts.items()
                         if key in {"country", "city", "is_remote"}})
        listing = PredocListing.model_validate(
            {**listing.model_dump(), **domain_fields, "location": location},
        )

    broken_link = application_url_issue(listing.apply_url)
    if broken_link or authentication_page_text(listing.summary) or authentication_page_text(
        item.text
    ):
        stats.gated += 1
        reason = f"unusable-application-link:{broken_link or 'authentication-page-content'}"
        stats.gate_reasons[reason] = stats.gate_reasons.get(reason, 0) + 1
        db.mark_seen(
            source_key, source=item.source, decision="rejected",
            reason=reason, content_hash=digest,
        )
        return None

    # The board date-only gate compares calendar days. An advertised cutoff
    # can be earlier today; never send or persist a newly discovered listing
    # once its exact UTC deadline has already passed.
    if listing.deadline is not None and listing.deadline <= utcnow():
        stats.gated += 1
        reason = "expired-at-extraction"
        stats.gate_reasons[reason] = stats.gate_reasons.get(reason, 0) + 1
        db.mark_seen(
            source_key, source=item.source, decision="rejected",
            reason=reason, content_hash=digest,
        )
        return None

    if (listing.apply_url and gating._EXCLUDED_URL_RX.search(listing.apply_url)) or (
        listing.source_url and gating._EXCLUDED_URL_RX.search(listing.source_url)
    ):
        stats.gated += 1
        stats.gate_reasons["not-a-vacancy"] = stats.gate_reasons.get("not-a-vacancy", 0) + 1
        db.mark_seen(
            source_key,
            source=item.source,
            decision="rejected",
            reason="not-a-vacancy",
            content_hash=digest,
        )
        return None

    allow_phd = not policy.prefs.filters.exclude_phd_positions if policy and policy.prefs else True
    title_gate = gating.evaluate(
        "", title=listing.title, known_vacancy=True,
        allow_phd=allow_phd, allow_postdoc=True,
    )
    if not title_gate.passed:
        stats.gated += 1
        reason = f"title:{title_gate.reason.removeprefix('reject:')}"
        stats.gate_reasons[reason] = stats.gate_reasons.get(reason, 0) + 1
        db.mark_seen(
            source_key,
            source=item.source,
            decision="rejected",
            reason=reason,
            content_hash=digest,
        )
        return None

    if listing.confidence < settings.confidence_threshold:
        stats.low_confidence += 1
        db.mark_seen(
            source_key,
            source=item.source,
            decision="rejected",
            reason=f"low-confidence:{listing.confidence:.2f}",
            content_hash=digest,
        )
        return None

    if policy is not None:
        trust_model = False if getattr(result, "is_heuristic_fallback", False) else None
        why = policy.check(listing, item, trust_model_fields=trust_model)
        if why:
            stats.not_wanted += 1
            reason = f"preferences:{why}"
            stats.gate_reasons[reason] = stats.gate_reasons.get(reason, 0) + 1
            db.mark_seen(
                source_key,
                source=item.source,
                decision="rejected",
                reason=reason,
                content_hash=digest,
            )
            return None

    # Tier 1: exact canonical application URL or source URL.
    apply_key = url_hash(listing.apply_url)
    existing = db.listing_by_url_hash(apply_key)
    if existing is None and listing.source_url:
        existing = db.listing_by_url(listing.source_url)
    if existing is None and listing.apply_url and listing.apply_url != listing.source_url:
        existing = db.listing_by_url(listing.apply_url)

    if existing is not None:
        if official and not _official_refresh_matches(db, existing, listing, item, official):
            stats.gated += 1
            reason = "official-identity-conflict"
            stats.gate_reasons[reason] = stats.gate_reasons.get(reason, 0) + 1
            db.mark_seen(source_key, source=item.source, decision="rejected", reason=reason,
                         content_hash=digest)
            return None
        stats.duplicates += 1
        if official:
            db.apply_official_evidence(int(existing["id"]), official)
            stats.refreshed += 1
        # Only refresh the exact application identity. A shared programme or
        # publisher URL alone does not establish the same vacancy/cohort.
        if (existing["url_hash"] == apply_key
                and existing["title"].strip().casefold() == listing.title.strip().casefold()
                and existing["institution"].strip().casefold()
                == listing.institution.strip().casefold()
                and _really_same(db, int(existing["id"]), listing, item)):
            facts = _listing_row(listing, source=item.source, signature=None, hints=item.hints)
            for key in ("url_hash", "apply_url", "source_url", "source", "first_seen_at",
                        "last_seen_at", "status", "signature", "official_evidence"):
                facts.pop(key)
            # Partial extraction must not erase previously observed nullable facts.
            facts = _meaningful_refresh_facts(facts)
            # ...but a *corrected* extraction must be able to replace a value
            # that was previously wrong. Clear a stored bound only when its
            # salary text establishes a parse artefact, such as a calendar
            # year read as an amount.
            # Otherwise the fixed parser returns None, None is dropped as
            # "not observed", and the wrong number survives forever.
            _clear_stale_salary(db, int(existing["id"]), existing, listing, facts)
            db.refresh_listing_facts(int(existing["id"]), facts)
            stats.refreshed += 1
        db.add_alternate_source(int(existing["id"]), listing.source_url)
        db.mark_seen(
            source_key,
            source=item.source,
            decision="duplicate",
            reason="url",
            content_hash=digest,
            listing_id=int(existing["id"]),
        )
        return None

    # Tiers 2 and 3.
    dedupe_text = Deduplicator.text_for(listing.title, listing.summary)
    dedupe_inst = _dedupe_institution(listing, item)
    signature = Deduplicator.signature(dedupe_text, deduper.num_perm)
    duplicate = deduper.find(
        text=dedupe_text,
        institution=dedupe_inst,
        title=listing.title,
        principal_investigator=listing.principal_investigator,
        deadline=listing.deadline,
        signature=signature,
    )
    if duplicate is not None and not _really_same(db, duplicate.listing_id, listing, item):
        duplicate = None
    if duplicate is not None:
        stats.duplicates += 1
        db.add_alternate_source(duplicate.listing_id, listing.source_url)
        db.mark_seen(
            source_key,
            source=item.source,
            decision="duplicate",
            reason=duplicate.tier,
            content_hash=digest,
            listing_id=duplicate.listing_id,
        )
        log.info(
            "duplicate",
            tier=duplicate.tier,
            score=round(duplicate.score, 3),
            against=duplicate.listing_id,
        )
        return None

    listing_id = db.insert_listing(
        _listing_row(
            listing,
            source=item.source,
            signature=signature.to_bytes() if signature else None,
            hints=item.hints,
        )
    )
    deduper.add(
        listing_id,
        text=dedupe_text,
        institution=dedupe_inst,
        title=listing.title,
        principal_investigator=listing.principal_investigator,
        deadline=listing.deadline,
        signature=signature,
    )
    db.mark_seen(
        source_key,
        source=item.source,
        decision="accepted",
        content_hash=digest,
        listing_id=listing_id,
    )
    listing.__dict__["_listing_id"] = listing_id  # carried to the broadcast step
    listing.__dict__["_page_read"] = bool(item.hints.get("enriched"))
    return listing


_EXTRACT_RETRY_PREFIX = "extract-retry-v1|"
_MAX_EXTRACT_RETRIES = 3


def _extraction_retry_due(
    seen: Any, digest: str, *, now: datetime | None = None,
) -> bool:
    """Only failed extractions may retry: new evidence resets the budget."""
    if seen is None or seen["decision"] != "extract_error":
        return False
    if seen["content_hash"] != digest:
        return True
    raw = str(seen["reason"] or "")
    if not raw.startswith(_EXTRACT_RETRY_PREFIX):
        return False  # an invalid checkpoint must never cause unlimited spend
    try:
        attempt_text, due_text = raw[len(_EXTRACT_RETRY_PREFIX):].split("|", 1)
        attempts = int(attempt_text)
        retry_at = parse_datetime(due_text)
    except (TypeError, ValueError):
        return False
    return bool(
        0 < attempts < _MAX_EXTRACT_RETRIES and retry_at is not None
        and (now or utcnow()) >= retry_at
    )


def _record_extraction_failure(
    db: Database, item: RawItem, source_key: str, digest: str,
) -> None:
    """Persist a short retry checkpoint in the already-journalled seen table."""
    previous = db.seen(source_key)
    # A duplicate failure in the same batch is one attempt, not another retry.
    if (previous is not None and previous["decision"] == "extract_error"
            and previous["content_hash"] == digest
            and not _extraction_retry_due(previous, digest)):
        return
    attempts = 1
    if (previous is not None and previous["decision"] == "extract_error"
            and previous["content_hash"] == digest):
        raw = str(previous["reason"] or "")
        if raw.startswith(_EXTRACT_RETRY_PREFIX):
            try:
                attempts = min(
                    _MAX_EXTRACT_RETRIES,
                    int(raw[len(_EXTRACT_RETRY_PREFIX):].split("|", 1)[0]) + 1,
                )
            except ValueError:
                attempts = _MAX_EXTRACT_RETRIES
    retry_after = utcnow() + timedelta(hours=8 * 2 ** (attempts - 1))
    db.mark_seen(
        source_key, source=item.source, decision="extract_error",
        reason=f"{_EXTRACT_RETRY_PREFIX}{attempts}|{format_ts(retry_after)}",
        content_hash=digest,
    )


def _process(
    item: RawItem,
    *,
    db: Database,
    extractor: Any,
    deduper: Deduplicator,
    settings: Settings,
    stats: RunStats,
    policy: Policy | None = None,
) -> PredocListing | None:
    """Run one candidate through the funnel. Returns a listing to broadcast."""
    pre = _pre_extract(item, db=db, stats=stats, policy=policy)
    if pre is None:
        return None
    gate, source_key, digest = pre

    try:
        result = extractor.extract(
            text=item.text, source_url=item.source_url, title=item.title, hints=item.hints
        )
    except RateLimited:
        raise
    except QuotaExceeded:
        raise
    except ExtractionError as exc:
        stats.errors += 1
        _record_extraction_failure(db, item, source_key, digest)
        db.log_dlq(
            run_id=stats.run_id,
            stage="extract",
            source=item.source,
            source_url=item.source_url,
            payload=truncate(item.text, 2000),
            error=str(exc),
        )
        return None

    return _post_extract(
        item,
        gate_score=gate.score,
        gate_lang=gate.language,
        source_key=source_key,
        digest=digest,
        result=result,
        db=db,
        deduper=deduper,
        settings=settings,
        stats=stats,
        policy=policy,
    )


def _publish_to_x(
    x_client: Any,
    listing_id: int,
    listing: PredocListing,
    db: Database,
    stats: RunStats,
) -> str | None:
    row = db.listing(listing_id)
    if row is not None and row["x_post_id"]:
        return str(row["x_post_id"])
    try:
        tweet_id = x_client.post_listing(listing)
        db.mark_x_published(listing_id, tweet_id)
        log.info("x_published", listing_id=listing_id, tweet_id=tweet_id)
        return cast(str, tweet_id)
    except Exception as exc:
        stats.errors += 1
        retry = "deferred"
        if getattr(exc, "uncertain", False):
            retry = "uncertain"
        elif getattr(exc, "permanent", False):
            retry = "permanent"
        db.record_x_attempt(listing_id, retry, getattr(exc, "reset_ts", None))
        db.log_dlq(
            run_id=stats.run_id,
            stage="publish_x",
            source=listing.source_url,
            source_url=listing.source_url,
            payload=truncate(listing.title, 300),
            error=str(exc),
        )
        log.warning("x_publish_failed", listing_id=listing_id, error=str(exc))
        return None


def _retry_x_publications(
    x_client: Any,
    settings: Settings,
    db: Database,
    stats: RunStats,
    prefs: Preferences,
    policy: Policy,
    feedback: FeedbackStore,
    router: Router,
    *,
    skip: set[int],
    transport: Any = None,
) -> None:
    """Recover independent X delivery without changing website publication history."""
    if x_client is None or settings.x_retry_limit == 0:
        return
    from .core.urls import provider_vacancy_identity

    candidates = []
    active = db.active_listings()
    posted = {provider_vacancy_identity(row["apply_url"]) for row in db.published_listings()
              if row["x_post_id"]}
    for row in sorted(active, key=lambda r: (
        r["x_last_attempt_at"] or "", r["first_seen_at"], r["id"],
    )):
        lid = int(row["id"])
        if lid in skip or row["x_post_id"] or row["url_hash"] in feedback.hidden:
            continue
        if (
            row["x_retry_state"] == "permanent"
            or (row["x_retry_after"] or 0) > utcnow().timestamp()
        ):
            continue
        key = provider_vacancy_identity(row["apply_url"])
        if key and key in posted:
            continue
        if policy.check_stored(row):
            continue
        listing = _listing_from_row(row)
        if listing.deadline is not None and listing.deadline < utcnow():
            continue
        if router.channel_for(listing) is not Channel.WEB:
            continue
        if row["x_retry_state"] == "uncertain":
            resolved = getattr(x_client, "listing_resolved", None)
            if not resolved or resolved(listing) is not True:
                continue
        if key:
            posted.add(key)
        db.record_x_attempt(lid, "checking")
        candidates.append((lid, listing))
        if len(candidates) >= settings.x_retry_limit:
            break
    candidates = _verify_before_sending(candidates, prefs, db, stats, transport)
    for lid, listing in candidates:
        _publish_to_x(x_client, lid, listing, db, stats)


def _group_broadcast_candidates(
    listings: list[tuple[int, PredocListing]], db: Database,
) -> tuple[list[tuple[int, PredocListing]], dict[int, list[int]]]:
    """Group connected URL aliases before considering any send or receipt."""
    from .core.urls import publication_identity as canonicalize_url

    message_by_url: dict[str, int] = {}
    uncertain_urls: set[str] = set()
    stored_group_by_url: dict[str, int] = {}
    for group_id, group in enumerate(db.publication_alias_groups()):
        message_id = next((int(row["telegram_message_id"]) for row in group
                           if row["telegram_message_id"]), None)
        uncertain = any(row["status"] == "delivery-uncertain" for row in group)
        for row in group:
            for value in (row["apply_url"], row["source_url"]):
                if key := canonicalize_url(value or ""):
                    stored_group_by_url[key] = group_id
                    if message_id is not None:
                        message_by_url[key] = message_id
                    elif uncertain:
                        uncertain_urls.add(key)

    parents: dict[int, int] = {}
    order: dict[int, int] = {}
    candidates: dict[int, PredocListing] = {}
    owner_by_url: dict[str, int] = {}
    owner_by_stored_group: dict[int, int] = {}
    receipts: dict[int, int] = {}
    own_receipts: set[int] = set()
    held_members: set[int] = set()

    def representative_of(listing_id: int) -> int:
        while parents[listing_id] != listing_id:
            parents[listing_id] = parents[parents[listing_id]]
            listing_id = parents[listing_id]
        return listing_id

    for lid, listing in listings:
        parents.setdefault(lid, lid)
        order.setdefault(lid, len(order))
        candidates.setdefault(lid, listing)
        keys = tuple(dict.fromkeys(
            key for value in (listing.apply_url, listing.source_url)
            if (key := canonicalize_url(value))
        ))
        connected = {representative_of(lid)}
        connected.update(representative_of(owner_by_url[key]) for key in keys
                         if key in owner_by_url)
        stored_groups = {stored_group_by_url[key] for key in keys if key in stored_group_by_url}
        connected.update(representative_of(owner_by_stored_group[group]) for group in stored_groups
                         if group in owner_by_stored_group)
        representative = min(connected, key=order.__getitem__)
        for other in connected:
            parents[other] = representative
        for key in keys:
            owner_by_url[key] = representative
        for stored_group_id in stored_groups:
            owner_by_stored_group[stored_group_id] = representative
        if any(key in uncertain_urls for key in keys):
            held_members.add(lid)

        stored = db.listing(lid)
        if stored is not None and stored["telegram_message_id"]:
            receipts[lid] = int(stored["telegram_message_id"])
            own_receipts.add(lid)
            continue
        message_id = next((message_by_url[key] for key in keys if key in message_by_url), None)
        if message_id is None:
            existing = db.listing_by_url(listing.apply_url) if listing.apply_url else None
            if existing is None and listing.source_url:
                existing = db.listing_by_url(listing.source_url)
            if existing is not None and existing["telegram_message_id"]:
                message_id = int(existing["telegram_message_id"])
        if message_id is not None:
            receipts[lid] = message_id

    groups: dict[int, list[int]] = {}
    for lid in candidates:
        groups.setdefault(representative_of(lid), []).append(lid)

    kept: list[tuple[int, PredocListing]] = []
    aliases: dict[int, list[int]] = {}
    for representative, members in groups.items():
        message_id = next((receipts[lid] for lid in members if lid in receipts), None)
        if message_id is not None:
            # A later candidate can connect a queued group to a prior receipt.
            # Wait until grouping is complete so that group is never re-sent.
            with db.transaction():
                for lid in members:
                    if lid not in own_receipts:
                        db.mark_published(lid, message_id)
            log.info("skip_delivered_duplicate_group", listing_ids=members)
            continue
        if any(lid in held_members for lid in members):
            with db.transaction():
                for lid in members:
                    db.mark_status(lid, "delivery-uncertain", inherited_hold=True)
            log.info("skip_uncertain_duplicate_group", listing_ids=members)
            continue
        kept.append((representative, candidates[representative]))
        aliases[representative] = [lid for lid in members if lid != representative]
    return kept, aliases


def _vacancy_intent_keys(
    db: Database, listing: PredocListing, related_ids: tuple[int, ...],
) -> tuple[str, ...]:
    """Reserve every known connected URL, not only a mutable representative.

    A stale runner may recover a different URL alias for the same vacancy.
    Keeping immutable reservations for both source and apply URLs means any
    overlapping alias still blocks a repeat Telegram post after a crash.
    """
    urls = [listing.apply_url, listing.source_url]
    for lid in related_ids:
        row = db.listing(lid)
        if row is not None:
            urls.extend((row["apply_url"], row["source_url"]))
    keys = tuple(sorted({url_hash(url)[:32] for url in urls if url}))
    if not keys:
        raise OSError("Cannot reserve a Telegram vacancy without stable URLs")
    return keys


def _vacancy_intent_operation(
    db: Database, lid: int, *, historical: bool = False,
) -> str:
    """Only an operator-verified absence creates a new reservation generation."""
    row = db.listing(lid)
    if row is None:
        raise OSError("Cannot reserve an unknown Telegram vacancy")
    column = (
        "telegram_delivery_state_revision" if historical else "telegram_delivery_revision"
    )
    revision = int(row[column] or 0)
    reviewed = (
        db.telegram_state(lid) == "not_attempted"
        if historical else row["status"] == "pending"
    )
    return f"verified_absent:{revision}" if reviewed and revision > 0 else "initial"


def _broadcast(
    listings: list[tuple[int, PredocListing]],
    telegram: TelegramClient | None,
    settings: Settings,
    db: Database,
    stats: RunStats,
    *,
    router: Router | None = None,
    x_client: Any | None = None,
    feedback: FeedbackStore | None = None,
    digest_page_size: int = 6,
    sleep: Any = None,
    reserve_intent: Callable[[str, str, str], None] | None = None,
) -> None:
    """Deliver accepted listings to the channel the router picks for each.

    Web listings (US, PhD/postdoc, banks, international organizations, firms) are
    published by the dashboard export and posted to X when configured. Telegram
    listings (non-US predocs) always receive independent cards and receipts.
    Channel Save callbacks create private per-user bookmarks.
    """
    if not listings:
        return

    # Keep legacy digest_page_size/feedback arguments for existing callers,
    # but every public vacancy now gets an independent card and receipt.
    include_feedback = bool(
        settings.telegram_feedback_buttons and settings.feedback_encryption_key
    )
    status_of = feedback.status if feedback is not None else (lambda _h: None)
    send_kw: dict[str, Any] = {"sleep": sleep} if sleep else {}

    # A later observation may close or correct an earlier acceptance. Never
    # transfer a successful page check to a different application URL.
    pending = {int(row["id"]): row for row in db.pending_listings()}
    refreshed = []
    for lid, candidate in listings:
        row = pending.get(lid)
        if row is None or row["apply_url"] != candidate.apply_url:
            continue
        refreshed.append((lid, _listing_from_row(row)))
    kept, aliases = _group_broadcast_candidates(refreshed, db)

    def still_eligible(lid: int) -> bool:
        for member in (lid, *aliases.get(lid, [])):
            latest = db.listing(member)
            if latest is None or dict(latest) != dict(pending[member]):
                return False
            deadline = parse_datetime(latest["deadline"])
            if deadline and deadline < utcnow():
                return False
        return True

    def record_delivery(
        listing_id: int, status: str, message_id: int | None = None,
        x_post_id: str | None = None,
    ) -> None:
        # Persist the whole group atomically. In particular, no pending alias
        # may escape a delivery-uncertain hold and resend the same vacancy.
        with db.transaction():
            for related_id in (listing_id, *aliases.get(listing_id, [])):
                if status == "published":
                    db.mark_published(related_id, message_id, x_post_id=x_post_id)
                else:
                    db.mark_status(related_id, status)

    listings = kept
    if not listings:
        return

    web: list[tuple[int, PredocListing]] = []
    cards: list[tuple[int, PredocListing]] = []
    for lid, listing in listings:
        target = web if router is not None and router.channel_for(listing) is Channel.WEB else cards
        target.append((lid, listing))
    listings = cards

    # The website is regenerated from the database on every run, so a web listing
    # is live once it is marked published. X is best effort: a failed post is
    # logged to the dead-letter table and does not hold the listing back.
    for listing_id, listing in web:
        if not still_eligible(listing_id):
            continue
        x_post_id = _publish_to_x(x_client, listing_id, listing, db, stats) if x_client else None
        record_delivery(listing_id, "published", x_post_id=x_post_id)
        stats.published += 1
        log.info(
            "published_web", listing_id=listing_id, institution=truncate(listing.institution, 60)
        )

    if not listings:
        return
    if telegram is None:
        for listing_id, _ in listings:
            record_delivery(listing_id, "unpublished")
        log.warning("telegram_not_configured", held=len(listings))
        return
    if settings.telegram_git_durable_intents_enabled and reserve_intent is None:
        raise OSError("Durable Telegram vacancy reservations are unavailable")
    enforce_production_reservation(reserve_intent)

    hashes = {lid: url_hash(listing.apply_url) for lid, listing in listings}

    for listing_id, listing in listings:
        if not still_eligible(listing_id):
            continue
        if reserve_intent is not None:
            try:
                operation = _vacancy_intent_operation(db, listing_id)
                for key in _vacancy_intent_keys(
                    db, listing, (listing_id, *aliases.get(listing_id, [])),
                ):
                    reserve_intent("vacancies", key, operation)
            except (OSError, ValueError) as exc:
                stats.errors += 1
                record_delivery(listing_id, "delivery-uncertain")
                log.error("telegram_vacancy_durable_reservation_failed",
                          listing_id=listing_id, reason=type(exc).__name__)
                continue
        keyboard = render_keyboard(
            listing, url_hash=hashes[listing_id], channel_favorites=True,
            feedback=include_feedback,
            status=status_of(hashes[listing_id]) if include_feedback else None,
        )
        if not still_eligible(listing_id):
            continue
        try:
            # Fail visibly instead of silently publishing a card with missing
            # actions after Telegram rejects its keyboard.
            message_id = telegram.send_message(
                chat_id=settings.telegram_public_channel_id,
                html=render_card(listing),
                keyboard=keyboard,
                **send_kw,
            )
        except TelegramError as exc:
            stats.errors += 1
            db.log_dlq(
                run_id=stats.run_id,
                stage="publish",
                source=listing.source_url,
                source_url=listing.source_url,
                payload=truncate(listing.title, 300),
                error=str(exc),
            )
            if reserve_intent is not None or getattr(exc, "uncertain", False):
                # Every reserved send, including a known Telegram rejection,
                # needs reconciliation before another intent is authorized.
                record_delivery(listing_id, "delivery-uncertain")
                log.error("telegram_card_needs_reconciliation", listing_id=listing_id)
                if _chat_level(exc):
                    _telegram_setup_problem(settings, exc)
                    return
                continue
            if _chat_level(exc):
                # Bad token, bot blocked, "chat not found": no message can get
                # through. Keep everything pending for the next run.
                _telegram_setup_problem(settings, exc)
                return
            if exc.permanent:
                record_delivery(listing_id, "undeliverable")
            continue

        if type(message_id) is not int or not 0 < message_id < 2**63:
            stats.errors += 1
            record_delivery(listing_id, "delivery-uncertain")
            log.error("telegram_card_invalid_receipt", listing_id=listing_id)
            continue
        record_delivery(listing_id, "published", message_id)
        stats.published += 1
        log.info(
            "published",
            listing_id=listing_id,
            institution=truncate(listing.institution, 60),
            confidence=round(listing.confidence, 2),
        )


def _publish_non_us_econ_phds(
    db: Database,
    telegram: TelegramClient | None,
    settings: Settings,
    stats: RunStats,
    router: Router,
    prefs: Preferences,
    *,
    fresh_ids: set[int],
    hidden: set[str] | None = None,
    verify: bool = True,
    transport: Any = None,
    reserve_intent: Callable[[str, str, str], None] | None = None,
) -> None:
    """Backfill previously web-published Economics PhDs without altering web/X receipts.

    The journal is authoritative across runner restarts. Unknown delivery is
    never an implicit retry. A bounded historical batch is resumed next cycle.
    """
    if not settings.telegram_non_us_econ_phd_enabled:
        return
    if telegram is None:
        log.warning("telegram_phd_no_channel_credentials")
        return
    # Public PhD announcements use the SAME configured Predoc channel.
    # Channel Save callbacks do not require an optional bot username.

    from .core.output_quality import suppressed_public_alias
    policy = Policy(prefs)
    # Reuse existing alias graph so historical mirrors cannot be sent twice.
    candidates: list[tuple[int, PredocListing]] = []
    members_by_id: dict[int, tuple[int, ...]] = {}
    for group in db.publication_alias_groups():
        # A confirmed or unresolved send by any mirror controls the whole group.
        confirmed = next((row["telegram_message_id"] for row in group
                          if row["telegram_message_id"]), None)
        if confirmed is not None:
            for row in group:
                if (db.telegram_state(row["id"]) != "confirmed"
                        and row["status"] == "published"):
                    db.record_telegram_delivery(row["id"], "confirmed", message_id=int(confirmed))
            continue
        if any(db.telegram_state(row["id"]) in {"uncertain", "permanent_failure"}
               or row["status"] == "delivery-uncertain" for row in group):
            continue
        # An owner-hidden mirror suppresses the entire alias group.
        if hidden and any(row["url_hash"] in hidden for row in group):
            continue
        for row in group:
            if row["status"] != "published" or row["closed_at"] or row["expired_at"]:
                continue
            if suppressed_public_alias(row["url_hash"]) or policy.check_stored(row):
                continue
            if application_url_issue(row["apply_url"]):
                continue
            if authentication_page_text(row["summary"] or ""):
                continue
            if db.telegram_state(row["id"]) not in {"not_attempted", "pending"}:
                continue
            try:
                listing = _listing_from_row(row)
            except (TypeError, ValueError):
                continue
            if not router.telegram_phd_eligible(listing):
                continue
            if listing.deadline is not None and listing.deadline < utcnow():
                continue
            candidates.append((int(row["id"]), listing))
            members_by_id[int(row["id"])] = tuple(int(member["id"]) for member in group)
            break  # send at most one advert per alias component
        if len(candidates) >= settings.telegram_non_us_econ_phd_backfill_limit:
            break

    if not candidates:
        return
    # Fetch official advert links before broadcast; do not infer that a 200
    # proves funding or an open position. Evidence of closure is excluded.
    if verify:
        candidates = _verify_before_sending(candidates, prefs, db, stats, transport)
    if not candidates:
        return
    if settings.telegram_git_durable_intents_enabled and reserve_intent is None:
        raise OSError("Durable historical PhD reservations are unavailable")
    enforce_production_reservation(reserve_intent)
    # Historical (previously web-published) records must not be presented as new.
    for historical in (True, False):
        selected = [(lid, job) for lid, job in candidates
                    if (lid not in fresh_ids) == historical]
        if not selected:
            continue
        for lid, job in selected:
            operation = _vacancy_intent_operation(db, lid, historical=True)
            db.record_telegram_delivery(lid, "pending")
            if reserve_intent is not None:
                try:
                    for key in _vacancy_intent_keys(
                        db, job, members_by_id.get(lid, (lid,)),
                    ):
                        reserve_intent("vacancies", key, operation)
                except (OSError, ValueError) as exc:
                    stats.errors += 1
                    db.record_telegram_delivery(lid, "uncertain")
                    log.error("telegram_phd_durable_reservation_failed",
                              listing_id=lid, reason=type(exc).__name__)
                    continue
            try:
                receipt = telegram.send_message(
                    chat_id=settings.telegram_public_channel_id,
                    html=render_historical_card(job) if historical else render_card(job),
                    keyboard=render_keyboard(
                        job, url_hash=url_hash(job.apply_url), channel_favorites=True,
                        feedback=False,
                    ),
                )
            except TelegramError as exc:
                stats.errors += 1
                if reserve_intent is not None or exc.uncertain:
                    db.record_telegram_delivery(lid, "uncertain")
                elif exc.permanent and not _chat_level(exc):
                    db.record_telegram_delivery(lid, "permanent_failure")
                if _chat_level(exc):
                    log.warning("telegram_phd_channel_unavailable", error=str(exc))
                    return
                log.warning("telegram_phd_backfill_failed", listing_id=lid,
                            uncertain=exc.uncertain, error=str(exc))
                continue
            if type(receipt) is not int or not 0 < receipt < 2**63:
                stats.errors += 1
                db.record_telegram_delivery(lid, "uncertain")
                log.error("telegram_phd_invalid_receipt", listing_id=lid)
                continue
            db.record_telegram_delivery(lid, "confirmed", message_id=receipt)
            stats.published += 1
            log.info("telegram_phd_published", listing_id=lid,
                     historical=historical, message_id=receipt)


def _chat_level(exc: TelegramError) -> bool:
    """Errors about the chat or the bot, not about one message."""
    text = str(exc).lower()
    return exc.status in (401, 403, 404) or "chat not found" in text or "bot was blocked" in text


def _telegram_setup_problem(settings: Settings, exc: TelegramError) -> None:
    log.error(
        "telegram_setup_problem",
        error=str(exc),
        channel_id=settings.telegram_public_channel_id,
        advice=(
            "Telegram refused the message. Check TELEGRAM_BOT_TOKEN and "
            "TELEGRAM_PUBLIC_CHANNEL_ID, and press Start in your chat with the bot. "
            "Nothing was lost: the positions will be sent on the next run."
        ),
    )


def _recover_pending(
    accepted: list[tuple[int, PredocListing]],
    db: Database,
    policy: Policy,
    stats: RunStats,
    hidden: set[str],
) -> list[tuple[int, PredocListing]]:
    """Recover unsent records only when they still pass the current policy.

    Do not turn temporary preference exclusions into permanent closure. Once
    preferences relax, the original pending record can be reconsidered.
    """
    current = dict(accepted)
    pending = {int(row["id"]): row for row in db.pending_listings()}
    recovered = []
    for listing_id in dict.fromkeys([*current, *pending]):
        row = pending.get(listing_id)
        if row is None or row["url_hash"] in hidden or url_hash(row["apply_url"]) in hidden:
            continue
        reason = policy.check_stored(row)
        if reason:
            stats.not_wanted += 1
            key = f"pending:{reason}"
            stats.gate_reasons[key] = stats.gate_reasons.get(key, 0) + 1
            db.defer_pending(listing_id, "current_policy")
            log.info("pending_filtered_by_current_policy", listing_id=listing_id, reason=reason)
            continue
        listing = _listing_from_row(row)
        fresh = current.get(listing_id)
        if (fresh and fresh.apply_url == listing.apply_url
                and fresh.__dict__.get("_page_read")):
            listing.__dict__["_page_read"] = True
        recovered.append((listing_id, listing))
    return recovered


def _verify_before_sending(
    candidates: list[tuple[int, PredocListing]],
    prefs: Preferences,
    db: Database,
    stats: RunStats,
    transport: Any = None,
) -> list[tuple[int, PredocListing]]:
    """Open the link of every listing whose page this run did not read.

    Feed items, and pending rows from earlier runs, may point at an advert
    that has since been filled (a bit.ly link that now answers 410, a page
    reading "this position has been filled"). Those are dropped here.
    """
    suspect_ids = {
        lid for lid, _ in candidates
        if (stored := db.listing(lid)) is not None
        and stored["missing_404_observations"]
    }
    if not prefs.enrich.fetch_details and not suspect_ids:
        return candidates
    from .boards.collector import check_links

    todo = {
        lid: (
            listing.title,
            listing.apply_url,
            listing.deadline.date() if listing.deadline else None,
        )
        for lid, listing in candidates
        if lid in suspect_ids or (
            prefs.enrich.fetch_details and not listing.__dict__.get("_page_read")
        )
    }
    verified_open: set[int] = set()
    skipped_provider: set[int] = set()
    verdicts = check_links(
        todo, prefs.http, concurrency=prefs.enrich.detail_concurrency,
        transport=transport, verified_open=verified_open,
        skipped_provider=skipped_provider,
    )
    if todo:
        log.info(
            "pre_send_link_checks", selected=len(todo),
            provider_deferred=len(skipped_provider), details_reached=len(verified_open),
        )
    kept = []
    for lid, listing in candidates:
        if lid in skipped_provider:
            # Never authorize a new send from an intentionally unverified
            # access-restricted provider URL. Preserve pending/receipt state.
            db.defer_pending(lid, "provider_access")
            log.warning("delivery_deferred_provider_access", listing_id=lid)
            continue
        reason = verdicts.get(lid)
        if reason and "HTTP 404" in reason:
            if db.observe_http_404(lid):
                db.mark_closed(lid, "confirmed HTTP 404 on separate days")
                stats.closed_before_send += 1
            else:
                db.defer_pending(lid, "unconfirmed_404")
                log.warning("delivery_deferred_unconfirmed_404", listing_id=lid)
            continue
        if reason:
            db.mark_closed(lid, reason)
            stats.closed_before_send += 1
            log.info("closed_before_send", listing_id=lid, reason=reason)
            continue
        if lid in verified_open:
            db.clear_http_404(lid)
        elif lid in todo:
            stored = db.listing(lid)
            if stored is not None and (stored["missing_404_observations"] or 0):
                # Network failure does not disprove the prior 404. Do not
                # publish until availability is actually re-established.
                db.defer_pending(lid, "unverified_availability")
                log.warning("delivery_deferred_unverified_availability", listing_id=lid)
                continue
        if lid in todo:
            if lid in verified_open:
                db.mark_verified_open(lid)
            elif lid not in skipped_provider:
                db.mark_checked(lid)
        kept.append((lid, listing))
    return kept


def _recheck_published(
    db: Database, prefs: Preferences, stats: RunStats, transport: Any = None
) -> None:
    """Re-visit a few sent listings a day; mark the filled ones closed."""
    cfg = prefs.enrich
    if not (cfg.fetch_details and cfg.recheck_open_jobs):
        return
    from .boards.collector import check_links

    rows = db.due_for_recheck(cfg.recheck_every_days, cfg.recheck_max_per_run)
    todo = {}
    for r in rows:
        when = parse_datetime(r["deadline"])
        todo[int(r["id"])] = (r["title"], r["apply_url"], when.date() if when else None)
    verified_open: set[int] = set()
    skipped_provider: set[int] = set()
    verdicts = check_links(
        todo, prefs.http, concurrency=cfg.detail_concurrency,
        transport=transport, verified_open=verified_open,
        skipped_provider=skipped_provider,
    )
    for lid, reason in verdicts.items():
        if reason and "HTTP 404" in reason:
            if db.observe_http_404(lid):
                db.mark_closed(lid, "confirmed HTTP 404 on separate days")
                stats.closed_found += 1
            else:
                db.mark_checked(lid)
            continue
        if reason:
            db.mark_closed(lid, reason)
            stats.closed_found += 1
            log.info("closed_on_recheck", listing_id=lid, reason=reason)
        else:
            if lid in verified_open:
                db.clear_http_404(lid)
                db.mark_verified_open(lid)
            elif lid not in skipped_provider:
                # A failed fetch remains an *attempt* for bounded retry cadence.
                db.mark_checked(lid)
    if todo:
        log.info(
            "published_recheck_summary", selected=len(todo),
            provider_deferred=len(skipped_provider), details_reached=len(verified_open),
            closed=sum(bool(reason) for reason in verdicts.values()),
        )


def _refilter_published(
    db: Database,
    policy: Policy,
    feedback: FeedbackStore,
    stats: RunStats,
    skip: set[int] | None = None,
) -> None:
    """Apply today's preferences to listings sent by earlier runs."""
    skip = skip or set()
    for row in db.active_listings():
        if int(row["id"]) in skip:
            continue  # judged a minute ago with the same rules and more context
        if feedback.status(row["url_hash"]) in ("valid", "applied"):
            continue  # you confirmed it yourself: don't second-guess
        why = policy.check_stored(row)
        if why:
            db.mark_closed(int(row["id"]), f"no longer matches your preferences ({why})")
            stats.refiltered += 1


def run(
    settings: Settings | None = None,
    *,
    only_sources: set[str] | None = None,
    dry_run: bool | None = None,
    limit: int | None = None,
    board_transport: Any = None,
    telegram_client: Any = None,
    x_client: Any = None,
    sync_telegram: bool = True,
) -> RunStats:
    """Execute one full cycle. Never raises for per-item failures.

    ``board_transport`` / ``telegram_client`` let tests replace the network.
    """
    settings = settings or Settings()
    dry_run = settings.dry_run if dry_run is None else dry_run
    stats = RunStats(run_id=_run_id())
    log.info("run_start", run_id=stats.run_id, dry_run=dry_run)

    # The public channel is independent of private subscriber feedback.
    # Never poll/acknowledge private updates unless their marks can be saved
    # under the original Fernet key. Without it, polling may advance the
    # durable update cursor while discarding private opt-ins and callbacks.
    if sync_telegram and not dry_run and settings.telegram_bot_token and settings.owner_ids:
        if not settings.feedback_encryption_key:
            log.warning(
                "telegram_private_sync_skipped",
                reason="feedback encryption key not injected into this run",
                public_channel="unaffected",
            )
        else:
            try:
                from .publish.bot import telegram_sync

                telegram_sync(settings, http_client=telegram_client)
            except Exception as exc:  # never let the chat side stop the run
                log.warning("telegram_sync_failed", error=str(exc))

    # Simulations rebuild committed state in an isolated database. Provider
    # access restrictions and cooldowns still apply during discovery.
    if dry_run:
        db = Database(":memory:")
    else:
        init_db(settings.db_path)
        db = Database(settings.db_path)
    run_row = db.start_run(stats.run_id)
    source_stats: dict[str, Any] = {}
    state_ready = False  # never overwrite the committed journal from an unrestored DB

    try:
        restored = state.restore_if_needed(db, settings.state_path, settings.seen_state_path)
        if restored:
            log.info("state_restored", listings=restored)
        state.restore_runs(db, settings.health_json)
        state_ready = True

        prefs = load_preferences(settings.preferences_config)
        feedback = FeedbackStore.from_settings(settings)
        sources = load_sources(settings.sources_config)
        scheduled_registry: set[str] | None = None
        rotation_at = None
        if settings.source_rotation_enabled and only_sources is None and not dry_run:
            rotation_at = utcnow()  # checkpoint the selection slot, not gather finish
            scheduled_registry = scheduled_sources(
                [*sources, *load_board_sources(settings.sources_config)],
                timestamp=rotation_at,
                history=load_rotation(settings.source_rotation_path),
            )
            log.info("source_cohort_selected", count=len(scheduled_registry))
        unverified = [s.name for s in sources if s.enabled and not s.verified]
        if unverified:
            log.warning("unverified_sources", names=unverified[:10])

        with PoliteClient(
            user_agent=settings.http_user_agent,
            timeout=settings.http_timeout_seconds,
            per_host_delay=settings.per_host_delay_seconds,
            respect_robots=settings.respect_robots_txt,
            store=db,
        ) as client:
            items, source_stats = gather(
                settings,
                sources,
                client,
                only=only_sources,
                scheduled_registry=scheduled_registry,
                prefs=prefs,
                known=lambda url: db.knows_url(url_hash(url)),
                board_transport=board_transport,
            )

        if scheduled_registry is not None:
            save_rotation(
                settings.source_rotation_path, scheduled_registry, timestamp=rotation_at,
            )
        stats.ingested = len(items)
        stats.sources = source_summary(source_stats)
        stats.source_errors = source_error_count(source_stats)
        log.info("ingest_complete", items=len(items), sources=len(source_stats))

        if limit:
            items = items[:limit]
        if dry_run:
            stats.outcome = "dry-run"
            allow_phd = not prefs.filters.exclude_phd_positions if prefs else True
            for item in items[:25]:
                gate = gating.evaluate(
                    item.text,
                    title=item.title,
                    url=item.source_url,
                    known_vacancy=bool(item.hints.get("board")),
                    allow_phd=allow_phd,
                    allow_postdoc=True,
                )
                log.info(
                    "dry_run_item",
                    source=item.source,
                    url=item.source_url,
                    passes_gate=gate.passed and not item.hints.get("reject"),
                    reason=item.hints.get("reject") or gate.reason,
                    score=gate.score,
                )
            return stats

        failures = _record_discovery_failures(db, stats.run_id, source_stats)
        if failures:
            log.warning(
                "discovery_failures_recorded",
                failing_sources=failures, source_errors=stats.source_errors,
            )

        if settings.enable_career_feeds and feedback.key:
            needs_iran = feedback.wants_career("iran")
            needs_remote = feedback.wants_career("remote")
            if needs_iran or needs_remote:
                try:
                    with PoliteClient(
                        user_agent=settings.http_user_agent,
                        timeout=settings.http_timeout_seconds,
                        per_host_delay=settings.per_host_delay_seconds,
                        respect_robots=settings.respect_robots_txt,
                        store=db,
                    ) as career_client:
                        count, errors = poll_career(
                            settings.career_state_path, client=career_client,
                            needs_iran=needs_iran, needs_remote=needs_remote,
                            health_path=settings.career_health_path,
                        )
                    log.info("career_sources_polled", added=count, errors=len(errors))
                    for error in errors:
                        stats.errors += 1
                        db.log_dlq(
                            run_id=stats.run_id, stage="career-poll", source="career",
                            source_url="", payload="", error=error,
                        )
                except Exception:
                    stats.errors += 1
                    log.exception("career_feed_poll_failed")
            else:
                idle_career_health(settings.career_health_path)

            if feedback.wants_life_sciences():
                try:
                    added, life_errors = poll_life_sciences(
                        settings.career_state_path,
                        sources_path=settings.life_sciences_sources_config,
                        http_config=prefs.http,
                        rotation_path=settings.life_sciences_rotation_path,
                        health_path=settings.life_sciences_health_path,
                    )
                    log.info(
                        "life_sciences_sources_polled",
                        added=added, errors=len(life_errors),
                    )
                    for error in life_errors:
                        stats.errors += 1
                        db.log_dlq(
                            run_id=stats.run_id, stage="life-sciences-poll",
                            source="life_sciences", source_url="",
                            payload="", error=error,
                        )
                except Exception:
                    stats.errors += 1
                    log.exception("life_sciences_feed_poll_failed")

        telegram = (
            TelegramClient(bot_token=settings.telegram_bot_token, client=telegram_client)
            if settings.telegram_configured
            else None
        )
        if x_client is None and settings.x_broadcast_configured:
            try:
                from .publish.x import XClient

                x_client = XClient.from_settings(settings)
            except Exception as exc:
                log.warning("x_client_init_failed", error=str(exc))
                x_client = None

        try:
            deduper = Deduplicator(
                jaccard_threshold=settings.dedupe_jaccard_threshold,
                fuzzy_threshold=settings.dedupe_fuzzy_threshold,
                deadline_window_days=settings.dedupe_deadline_window_days,
            )
            deduper.seed(db.recent_listings(settings.dedupe_lookback_days))
            log.info("dedupe_seeded", records=len(deduper), banding=deduper.banding)

            accepted: list[tuple[int, PredocListing]] = []
            sent_now: set[int] = set()
            with build_extractor(settings, store=db, prefs=prefs) as extractor:
                is_heuristic = isinstance(extractor, HeuristicExtractor)
                decision_inputs = {
                    key: getattr(settings, key) for key in type(settings).model_fields
                    if key.endswith("_model") or key in {
                        "extraction_backend", "confidence_threshold", "model_confidence_weight",
                        "llm_max_input_chars",
                    }
                }
                decision_inputs["extractor"] = type(extractor).__name__
                decision_inputs["evidence_revision"] = "2026-12-31"
                policy = Policy(
                    prefs, trust_model_fields=not is_heuristic, extraction=decision_inputs,
                )
                if is_heuristic or settings.extraction_concurrency <= 1:
                    for item in items:
                        try:
                            listing = _process(
                                item,
                                db=db,
                                extractor=extractor,
                                deduper=deduper,
                                settings=settings,
                                stats=stats,
                                policy=policy,
                            )
                        except (QuotaExceeded, RateLimited) as exc:
                            stats.quota_stopped = True
                            stats.outcome = "quota-stopped"
                            log.warning("quota_stopped", error=str(exc))
                            break
                        except Exception as exc:
                            stats.errors += 1
                            log.exception("item_failed", source=item.source)
                            db.log_dlq(
                                run_id=stats.run_id,
                                stage="process",
                                source=item.source,
                                source_url=item.source_url,
                                payload=truncate(item.text, 1500),
                                error=repr(exc),
                            )
                            continue
                        if listing is not None:
                            accepted.append((listing.__dict__["_listing_id"], listing))
                else:
                    def _do_extract(
                        raw_item: RawItem, gate_score: float, gate_lang: str, skey: str, dig: str
                    ) -> tuple[
                        RawItem, float, str, str, str, ExtractionResult | None, Exception | None,
                    ]:
                        log.info("extract_started", source=raw_item.source,
                                 url=raw_item.source_url)
                        try:
                            res = extractor.extract(
                                text=raw_item.text,
                                source_url=raw_item.source_url,
                                title=raw_item.title,
                                hints=raw_item.hints,
                            )
                            return raw_item, gate_score, gate_lang, skey, dig, res, None
                        except Exception as exc:
                            return raw_item, gate_score, gate_lang, skey, dig, None, exc

                    batch_size = max(1, settings.extraction_concurrency * 2)
                    item_iter = iter(items)
                    stop_pipeline = False
                    submitted_this_run: set[tuple[str, str]] = set()

                    while not stop_pipeline and not stats.stalled:
                        to_submit: list[tuple[RawItem, float, str, str, str]] = []
                        while len(to_submit) < batch_size:
                            try:
                                item = next(item_iter)
                            except StopIteration:
                                break

                            pre = _pre_extract(item, db=db, stats=stats, policy=policy)
                            if pre is None:
                                continue
                            gate, source_key, digest = pre
                            key = (source_key, digest)
                            if key in submitted_this_run:
                                stats.already_seen += 1
                                continue
                            submitted_this_run.add(key)
                            to_submit.append((item, gate.score, gate.language, source_key, digest))

                        if not to_submit:
                            break

                        workers = min(len(to_submit), settings.extraction_concurrency)
                        with _extraction_pool(workers, stats) as pool:
                            futures = [
                                pool.submit(_do_extract, it, score, lang, skey, dig)
                                for it, score, lang, skey, dig in to_submit
                            ]
                            for fut in _finished_in_time(futures, stats):
                                if fut.cancelled():
                                    continue
                                it, score, lang, skey, dig, result, extraction_error = fut.result()

                                if extraction_error is not None:
                                    if isinstance(extraction_error, (QuotaExceeded, RateLimited)):
                                        stats.quota_stopped = True
                                        stats.outcome = "quota-stopped"
                                        log.warning("quota_stopped", error=str(extraction_error))
                                        stop_pipeline = True
                                        for f in futures:
                                            f.cancel()
                                        # Drain workers already running: their completed
                                        # results still consume quota and must be saved.
                                        continue
                                    stats.errors += 1
                                    if isinstance(extraction_error, ExtractionError):
                                        _record_extraction_failure(db, it, skey, dig)
                                    log.warning("extract_failed", source=it.source,
                                                error=type(extraction_error).__name__)
                                    db.log_dlq(
                                        run_id=stats.run_id,
                                        stage="extract",
                                        source=it.source,
                                        source_url=it.source_url,
                                        payload=truncate(it.text, 2000),
                                        error=str(extraction_error),
                                    )
                                    continue

                                if result is None:
                                    continue

                                try:
                                    listing = _post_extract(
                                        it,
                                        gate_score=score,
                                        gate_lang=lang,
                                        source_key=skey,
                                        digest=dig,
                                        result=result,
                                        db=db,
                                        deduper=deduper,
                                        settings=settings,
                                        stats=stats,
                                        policy=policy,
                                    )
                                except Exception as exc:
                                    stats.errors += 1
                                    log.exception("item_failed", source=it.source)
                                    db.log_dlq(
                                        run_id=stats.run_id,
                                        stage="process",
                                        source=it.source,
                                        source_url=it.source_url,
                                        payload=truncate(it.text, 1500),
                                        error=repr(exc),
                                    )
                                    continue

                                if listing is not None:
                                    accepted.append((listing.__dict__["_listing_id"], listing))
                stats.llm_calls = getattr(extractor, "calls", 0)

            # Earlier unsent rows must satisfy *today's* rules before retry.
            # Filtering is reversible: leave excluded rows pending rather than
            # incorrectly treating an employer/region preference as closure.
            hidden = feedback.hidden
            accepted = _recover_pending(accepted, db, policy, stats, hidden)
            accepted = _verify_before_sending(accepted, prefs, db, stats, board_transport)
            sent_now = {lid for lid, _ in accepted}
            router = Router(prefs)
            # Use one reviewed-main token for *all* public Telegram sends,
            # including individual vacancies and historical PhD backfills.
            # Missing or unavailable credentials must fail closed.
            durable_reserve = None
            durable_outcome = None
            if telegram is not None and settings.telegram_git_durable_intents_enabled:
                try:
                    store = GitHubIntentReserver.from_environment()
                    durable_reserve = store.reserve
                    durable_outcome = store.record_outcome
                except OSError as exc:
                    stats.errors += 1
                    log.error("telegram_durable_reservation_unavailable", error=str(exc))

            try:
                _broadcast(
                    accepted,
                    telegram,
                    settings,
                    db,
                    stats,
                    router=router,
                    x_client=x_client,
                    feedback=feedback,
                    digest_page_size=prefs.telegram.digest_page_size,
                    reserve_intent=durable_reserve,
                )
            except (ValueError, OSError) as exc:
                stats.errors += 1
                log.error("telegram_vacancy_reservation_unavailable",
                          error=type(exc).__name__)
            try:
                _publish_non_us_econ_phds(
                    db, telegram, settings, stats, router, prefs,
                    fresh_ids=sent_now, hidden=hidden, transport=board_transport,
                    reserve_intent=durable_reserve,
                )
            except (ValueError, OSError) as exc:
                stats.errors += 1
                log.error("telegram_historical_phd_reservation_unavailable",
                          error=type(exc).__name__)
            # General PhD admissions are NOT vacancy rows. They are broadcast
            # from independently corroborated official university observations,
            # with separate delivery receipts, never via listings or X.
            try:
                publish_official_admissions(
                    settings.phd_admissions_catalog_path,
                    settings.phd_admissions_delivery_path,
                    telegram=telegram,
                    chat_id=settings.telegram_public_channel_id,
                    enabled=settings.telegram_phd_admissions_enabled,
                    max_messages=settings.telegram_phd_admissions_max_per_run,
                    now=utcnow(),
                    reserve_intent=durable_reserve,
                    record_outcome=durable_outcome,
                )
            except (ValueError, OSError) as exc:
                # An unreadable receipt ledger is a hard no-send condition,
                # but must never discard already collected vacancy state.
                stats.errors += 1
                log.error("telegram_phd_admissions_journal_unavailable",
                          error=str(exc))

            # Each current official PhD funding call has its own identity and
            # at-most-once receipt; it is not a generic admission or vacancy.
            try:
                publish_official_calls(
                    settings.official_calls_catalog_path,
                    settings.official_calls_delivery_path,
                    telegram=telegram,
                    chat_id=settings.telegram_public_channel_id,
                    enabled=settings.telegram_official_calls_enabled,
                    max_messages=settings.telegram_official_calls_max_per_run,
                    now=utcnow(),
                    reserve_intent=durable_reserve,
                    record_outcome=durable_outcome,
                )
            except (ValueError, OSError) as exc:
                stats.errors += 1
                log.error("telegram_official_calls_journal_unavailable", error=str(exc))

            _retry_x_publications(
                x_client, settings, db, stats, prefs, policy, feedback, router,
                skip=sent_now, transport=board_transport,
            )
        finally:
            if telegram is not None:
                telegram.close()
            if x_client is not None and hasattr(x_client, "close"):
                x_client.close()

        _refilter_published(db, policy, feedback, stats, skip=sent_now)
        _recheck_published(db, prefs, stats, board_transport)
        stats.expired = db.expire_past_deadline(grace_days=settings.expiry_grace_days)
        log.info("stored_listings_repaired", **repair_listings(db))
        db.prune()

        dlq_rows = [dict(row) for row in db.dlq_for_run(stats.run_id)]
        Path(settings.dlq_path).write_text(
            json.dumps(dlq_rows, indent=2, ensure_ascii=False), encoding="utf-8"
        )

        if (stats.errors or stats.source_errors) and stats.outcome == "ok":
            stats.outcome = "partial"

        if settings.telegram_webhook_enabled and sync_telegram:
            try:
                from .publish.cloud import sync_cloud

                state.write_journal(db, settings.state_path)
                sync_cloud(settings)
                feedback = FeedbackStore.from_settings(settings)
                hidden = feedback.hidden
            except Exception:
                stats.errors += 1
                if stats.outcome == "ok":
                    stats.outcome = "partial"
                log.exception("telegram_webhook_sync_failed")

        journal = state.write_journal(db, settings.state_path)
        router = Router(prefs)
        dashboard = state.export_dashboard(
            db, settings.dashboard_json, hidden=hidden, router=router
        )
        state.export_feed(
            db, settings.feed_path, site_url=settings.site_url, hidden=hidden, router=router
        )

        _maybe_alert(db, settings, stats, source_stats, prefs)
        if (stats.errors or stats.source_errors) and stats.outcome == "ok":
            stats.outcome = "partial"

        log.info(
            "run_complete",
            **{k: v for k, v in stats.as_dict().items() if k != "gate_reasons"},
            journal=journal,
            dashboard=dashboard,
        )
        return stats

    except Exception:
        stats.outcome = "fatal"
        log.exception("run_failed", run_id=stats.run_id)
        raise
    finally:
        db.finish_run(run_row, {**stats.as_dict(), "outcome": stats.outcome}, source_stats)
        if state_ready and not dry_run:
            # Also after a crash: whatever was sent must be in the committed
            # journal, or the next run (fresh database) would send it again.
            try:
                state.write_journal(db, settings.state_path)
                state.write_seen(db, settings.seen_state_path)
            except Exception:  # pragma: no cover
                log.exception("journal_write_failed")
        if not dry_run:
            # After finish_run, so the run history includes this run.
            try:
                state.export_health(
                    db, settings.health_json, stats=stats.as_dict(),
                    preserve_existing=not state_ready,
                )
                # A green source refresh does not imply any Telegram delivery.
                # Expose distinct checked/eligible/unpublished/confirmed counts.
                health_path = Path(settings.health_json)
                health = json.loads(health_path.read_text(encoding="utf-8"))
                health["official_calls"] = official_calls_health(
                    settings.official_calls_catalog_path,
                    settings.official_calls_delivery_path,
                    now=utcnow(),
                )
                temporary = health_path.with_name(health_path.name + ".tmp")
                temporary.write_text(
                    json.dumps(health, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8",
                )
                temporary.replace(health_path)
            except Exception:  # pragma: no cover - never mask the real outcome
                log.exception("health_export_failed")
        db.close()


def _record_discovery_failures(
    db: Database, run_id: str, source_stats: dict[str, Any],
) -> int:
    """Keep bounded, sanitized source failures in the run's DLQ artifact.

    A broken scraper is a genuine operational failure even when the accepted
    job pipeline finishes. Do not copy arbitrary HTTP bodies, response URLs,
    or credentials to durable/public diagnostics.
    """
    count = 0
    for name, info in source_stats.items():
        if name.startswith("_") or not isinstance(info, dict):
            continue
        if source_status(info) not in ("failed", "partial"):
            continue
        messages = info.get("messages") or []
        reason = public_failure(messages[0] if messages else "Source request failed")
        db.log_dlq(
            run_id=run_id, stage="discovery", source=str(name)[:100],
            source_url="", payload="", error=reason,
        )
        count += 1
    return count


def _maybe_alert(
    db: Database,
    settings: Settings,
    stats: RunStats,
    source_stats: dict[str, Any],
    prefs: Preferences | None = None,
) -> None:
    """Notify the maintainer about silence and about sources that keep failing.

    Silent failure is the characteristic way an unattended scraper dies: the
    workflow stays green while every source returns nothing. Two triggers here
    catch that -- a run of zero-publish days, and a source that has failed (or
    returned nothing although it normally has postings) N runs in a row. Small
    department pages marked ``may_be_empty`` are allowed to be empty.
    """
    from .alerts import notify_admin
    from .core.db import _source_failed

    messages: list[str] = []
    empty_runs = db.consecutive_empty_runs() + (0 if stats.published else 1)
    over = empty_runs - settings.empty_run_alert_threshold
    if over >= 0 and over % 7 == 0 and not stats.published:
        messages.append(
            f"{empty_runs} consecutive runs published nothing. "
            f"Last run ingested {stats.ingested} items, "
            f"{stats.gated} gated, {stats.errors} errors."
        )

    threshold = prefs.telegram.alert_on_source_failures if prefs else 3
    if threshold:
        previous = db.source_failure_streaks()
        failing = []
        for name, data in source_stats.items():
            if not isinstance(data, dict) or name.startswith("_"):
                continue
            streak = previous.get(name, 0) + 1 if _source_failed(data) else 0
            # Alert when the streak reaches the threshold, then weekly while it lasts.
            if streak >= threshold and (streak - threshold) % 7 == 0:
                note = (data.get("messages") or [""])[0] or "returned 0 postings"
                failing.append(f"{name} ({str(note)[:80]})")
        if failing:
            messages.append(
                f"{len(failing)} source(s) failing for {threshold}+ runs in a row: "
                + "; ".join(failing[:10])
            )

    if stats.quota_stopped:
        messages.append("Stopped early: model request budget exhausted.")

    for message in messages:
        if not notify_admin(settings, message) and settings.telegram_operational_alerts_enabled:
            # An alert that could not be delivered is a failed run, not a
            # quiet one. When alerts are disabled, no delivery was requested;
            # the warning from notify_admin is sufficient and must not turn a
            # deliberately alert-free run into a failed run.
            stats.errors += 1
            log.error("alert_not_delivered", message=message)
