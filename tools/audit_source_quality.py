"""Read-only public-source and career-vacancy evidence audit.

Produces aggregate diagnostics only. Collection, outbound requests, subscription
state, publication receipts, credentials, and source journals are untouched.
A source being fetched or a provider's active flag does not independently
verify an open or funded vacancy.
"""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

STATUS_FIELDS = ("successful", "empty", "failed", "partial", "skipped")


def _object(root: Path, path: str) -> dict[str, Any]:
    value = json.loads((root / path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return value


def _records(root: Path, path: str) -> list[dict[str, Any]]:
    output = []
    for line in (root / path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        if not isinstance(item, dict):
            raise ValueError(f"Expected an object record in {path}")
        output.append(item)
    return output


def _instant(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return date.astimezone(UTC) if date.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _safe_link(value: Any) -> bool:
    if not isinstance(value, str) or not value or any(c.isspace() for c in value):
        return False
    try:
        parsed = urlsplit(value)
        return (parsed.scheme in ("http", "https") and bool(parsed.hostname)
                and not parsed.username and not parsed.password and parsed.port != 0)
    except ValueError:
        return False


def _review_key(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    value = unicodedata.normalize("NFKD", value).casefold()
    ascii_text = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", ascii_text).strip()


def _possible_crossposts(public: list[dict[str, Any]]) -> list[list[int]]:
    """Conservative *review candidates*, never automatic vacancy identity merges.

    Same normalized title and employer can still describe independent
    requisitions (e.g. MIT Sloan faculty posts); employer ATS identities are
    needed before hiding anything. Return numeric public IDs, not URLs.
    """
    groups: dict[tuple[str, str], list[tuple[int, str]]] = {}
    for row in public:
        if type(row.get("id")) is not int or not _safe_link(row.get("apply_url")):
            continue
        institution = _review_key(row.get("institution"))
        title = _review_key(row.get("title"))
        if not institution or not title:
            continue
        groups.setdefault((institution, title), []).append(
            (row["id"], str(row["apply_url"]))
        )
    candidates = []
    for entries in groups.values():
        if len(entries) > 1 and len({url for _, url in entries}) > 1:
            candidates.append(sorted({identifier for identifier, _ in entries}))
    return sorted(candidates, key=lambda ids: (-len(ids), ids))



def _linkedin_job_url(value: Any) -> bool:
    """Recognize an actual LinkedIn advert, not a URL mentioning LinkedIn."""
    if not isinstance(value, str):
        return False
    try:
        link = urlsplit(value)
        return (
            link.scheme == "https"
            and (link.hostname or "").lower() in {"linkedin.com", "www.linkedin.com"}
            and re.fullmatch(r"/jobs/view/[0-9]+/?", link.path) is not None
        )
    except ValueError:
        return False


def _linkedin_public_evidence(
    root: Path, public: list[dict[str, Any]], clock: datetime,
) -> dict[str, Any]:
    """Reconcile *views* of an immutable journal; flag conflicts, never suppress.

    An old decision can change after reclassification. Reject/public conflict
    means "requires evidence review", NOT that a sent vacancy should be deleted.
    """
    postings = [r for r in public if _linkedin_job_url(r.get("source_url"))]
    journal_path, seen_path = root / "data/listings.ndjson", root / "data/seen.ndjson"
    if not journal_path.exists() or not seen_path.exists():
        return {"available": False, "public_linkedin_origin": len(postings)}
    journal = _records(root, "data/listings.ndjson")
    decisions = _records(root, "data/seen.ndjson")
    by_id = {r.get("id"): r for r in journal}
    seen_by_listing: dict[str, list[dict[str, Any]]] = {}
    for record in decisions:
        reference = record.get("listing_url_hash")
        if isinstance(reference, str) and record.get("source") == "linkedin":
            seen_by_listing.setdefault(reference, []).append(record)
    rejected_public: list[dict[str, Any]] = []
    missing_journal_ids = []
    older_than_seven = missing_deadline = original_link = unreachable = 0
    for row in postings:
        identifier = row["id"]
        historical = by_id.get(identifier)
        if historical is None or historical.get("source_url") != row["source_url"]:
            missing_journal_ids.append(identifier)
            continue
        observed = _instant(historical.get("last_seen_at"))
        older_than_seven += int(
            observed is not None and clock - observed > timedelta(days=7)
        )
        unreachable += int(not historical.get("last_verified_at"))
        missing_deadline += int(not row.get("deadline"))
        original_link += int(_linkedin_job_url(row.get("apply_url")))
        rejected = sorted({
            str(candidate.get("reason") or "unknown")[:100]
            for candidate in seen_by_listing.get(historical.get("url_hash"), [])
            if candidate.get("decision") == "rejected"
        })
        if rejected:
            rejected_public.append({"id": identifier, "reasons": rejected})
    groups = [
        ids for ids in _possible_crossposts(postings)
        if len(ids) > 1
    ]
    checkpoints: dict[str, Any] = {}
    for name, filename in (
        ("economics", "data/linkedin_econ_search_state.json"),
        ("life_sciences", "data/linkedin_life_search_state.json"),
    ):
        if not (root / filename).exists():
            continue
        saved = _object(root, filename)
        queries = saved.get("queries", {})
        spool = saved.get("spool", {})
        if not isinstance(queries, dict) or not isinstance(spool, dict):
            raise ValueError("Malformed LinkedIn checkpoint")
        status = Counter(
            str(item.get("status") or "unknown") for item in queries.values()
            if isinstance(item, dict)
        )
        old_cards = sum(
            (observed := _instant(item.get("observed_at"))) is not None
            and clock - observed > timedelta(days=7)
            for item in spool.values() if isinstance(item, dict)
        )
        checkpoints[name] = {
            "checkpointed_queries": len(queries),
            "query_statuses": dict(sorted(status.items())),
            "replay_candidates": len(spool),
            "replay_last_observed_older_than_seven_days": old_cards,
            "provider_block_until": saved.get("access_blocked_until"),
        }
    return {
        "available": True,
        "public_linkedin_origin": len(postings),
        "public_apply_on_linkedin": original_link,
        "public_missing_deadline": missing_deadline,
        "public_last_seen_older_than_seven_days": older_than_seven,
        "public_without_successfully_fetched_detail": unreachable,
        "public_missing_or_mismatched_journal_ids": sorted(missing_journal_ids),
        "public_with_rejected_latest_decision_review_only": sorted(
            rejected_public, key=lambda item: item["id"]
        ),
        "same_title_employer_review_groups_not_proven_duplicates": groups,
        "checkpoints": checkpoints,
        "limitations": [
            "no LinkedIn HTTP requests or private delivery actions performed",
            "last_verified_at only means a readable page was reached",
            "a rejected latest decision may follow a previously accepted posting",
            "same-title records require official requisition evidence before merging",
        ],
    }


def _counts(items: Any) -> dict[str, int]:
    if not isinstance(items, dict):
        raise ValueError("Source health status counts must be a map")
    numbers = {}
    for k in ("total", *STATUS_FIELDS):
        value = items.get(k, 0)
        if type(value) is not int or value < 0:
            raise ValueError("Invalid nonnegative source health count")
        numbers[k] = value
    return numbers


def recurring_degradation(runs: list[dict[str, Any]]) -> dict[str, int]:
    """Count consecutive degraded checks newest first, ignoring rotation gaps."""
    counts: Counter[str] = Counter()
    stopped: set[str] = set()
    for run in runs[:30]:
        for name, result in (run.get("source_stats") or {}).items():
            if name in stopped or not isinstance(result, dict):
                continue
            status = result.get("status")
            if status in {"failed", "partial"}:
                counts[name] += 1
            elif status in {"successful", "empty"}:
                stopped.add(name)
    return dict(sorted((k, v) for k, v in counts.items() if v >= 3))


def audit(root: Path, *, now: datetime | None = None,
          expected_run_id: str = "") -> dict[str, Any]:
    """Return safe aggregate facts plus explicit structural/operational findings.

    In particular, never merge rotating history with latest-run summaries.
    An aged observation or elapsed deadline is not proof of a closed vacancy.
    """
    clock = now or datetime.now(UTC)
    if clock.tzinfo is None:
        raise ValueError("Audit clock must be timezone-aware")
    clock = clock.astimezone(UTC)
    health = _object(root, "docs/data/health.json")
    career_health = _object(root, "data/career_health.json")
    life_health = _object(root, "data/life_sources_health.json")
    dashboard = _object(root, "docs/data/listings.json")
    career_rows = _records(root, "data/career_jobs.ndjson")
    findings: set[str] = set()
    observations: set[str] = set()

    last_run = health.get("last_run")
    if not isinstance(last_run, dict):
        raise ValueError("No last_run object in public health")
    general_sources = _counts(last_run.get("sources"))
    published_sources = _counts(health.get("source_summary"))
    if (general_sources != published_sources
            or general_sources["total"] != sum(general_sources[k] for k in STATUS_FIELDS)):
        findings.add("general:source-count-mismatch")
    generated = _instant(health.get("generated_at"))
    if generated is None:
        findings.add("general:invalid-health-timestamp")
    if generated and generated > clock + timedelta(minutes=2):
        findings.add("general:health-time-in-future")
    if generated and clock - generated > timedelta(hours=8):
        observations.add("general:published-health-over-8h")
    if general_sources["failed"] or general_sources["partial"]:
        observations.add("general:degraded-sources")
    if general_sources["skipped"]:
        observations.add("general:skipped-sources")
    current_run_id = str(last_run.get("run_id") or "")
    if expected_run_id and current_run_id != expected_run_id:
        observations.add("general:trigger-run-without-matching-checkpoint")

    career_source_rows = career_health.get("sources")
    if not isinstance(career_source_rows, dict):
        raise ValueError("Career source-health map missing")
    statuses = Counter()
    blocked_without_fetch = rechecks = 0
    for entry in career_source_rows.values():
        if not isinstance(entry, dict):
            raise ValueError("Malformed career source-health entry")
        state = str(entry.get("status") or "unknown")
        statuses[state] += 1
        if state == "blocked_robots":
            blocked_without_fetch += int(entry.get("fetched") == 0)
            rechecks += int(_instant(entry.get("next_robots_check_at")) is not None)
    if statuses.get("blocked_robots", 0):
        observations.add("career:blocked-by-site-policy")
    if statuses.get("failed", 0) or statuses.get("partial", 0):
        observations.add("career:degraded-providers")

    keys = Counter(str(x.get("key") or "") for x in career_rows)
    urls = Counter(str(x.get("url") or "") for x in career_rows)
    duplicate_keys = sum(v - 1 for v in keys.values() if v > 1)
    duplicate_urls = sum(v - 1 for v in urls.values() if v > 1)
    unsafe = sum(not _safe_link(x.get("url")) for x in career_rows)
    if duplicate_keys or not all(keys):
        findings.add("career:duplicate-keys" if duplicate_keys else "career:missing-keys")
    if unsafe:
        findings.add("career:unsafe-application-urls")
    if duplicate_urls:
        observations.add("career:duplicate-application-urls-need-identity-review")

    availability = {"unknown": 0, "provider_marked_active": 0, "closed": 0}
    funding_unverified = 0
    funding_applicable_rows = 0
    deadline_missing = deadline_elapsed = seen_old = seen_invalid = 0
    types = Counter()
    for item in career_rows:
        status = str(item.get("availability") or "unknown").lower()
        label = "provider_marked_active" if status == "active" else (
            "closed" if status == "closed" else "unknown")
        availability[label] += 1
        category = str(item.get("category") or "unspecified")
        types[category] += 1
        # Funding verification is a doctoral-specific claim. General analyst
        # roles must not be counted as unfunded or funding-unverified PhDs.
        if category == "life_sciences_phd":
            funding_applicable_rows += 1
            funding_unverified += int(item.get("funding_status") != "verified")
        last_seen = _instant(item.get("last_seen_at") or item.get("first_seen_at"))
        if last_seen is None:
            seen_invalid += 1
        elif clock - last_seen > timedelta(days=7):
            seen_old += 1
        deadline = item.get("deadline")
        if not deadline:
            deadline_missing += 1
        elif isinstance(deadline, str):
            try:
                deadline_elapsed += int(datetime.fromisoformat(deadline[:10]).date() < clock.date())
            except ValueError:
                pass
    if availability["unknown"]:
        observations.add("career:availability-not-independently-verified")
    if funding_unverified:
        observations.add("career:funding-unverified")

    life_observations = life_health.get("sources")
    latest_life = life_health.get("summary_this_run")
    if not isinstance(life_observations, dict) or not isinstance(latest_life, dict):
        raise ValueError("Life source health maps missing")
    seen_statuses = Counter()
    historical_partial = 0
    checked_at = _instant(life_health.get("checked_at"))
    if checked_at is None:
        findings.add("life:invalid-check-timestamp")
    for item in life_observations.values():
        if not isinstance(item, dict):
            raise ValueError("Malformed life source-health entry")
        status = str(item.get("status") or "unknown")
        seen_statuses[status] += 1
        if status in ("partial", "failed") and _instant(item.get("last_checked_at")) != checked_at:
            historical_partial += 1
    checked_count = life_health.get("checked_this_run")
    if type(checked_count) is not int or checked_count < 0:
        raise ValueError("Invalid life source check count")
    if (any(type(v) is not int or v < 0 for v in latest_life.values())
            or sum(latest_life.values()) != checked_count):
        findings.add("life:latest-run-count-mismatch")
    if historical_partial:
        observations.add("life:historic-partial-observations")
    if latest_life.get("partial", 0) or latest_life.get("failed", 0):
        observations.add("life:latest-run-degraded")
    catalogue = life_health.get("catalogue")
    if not isinstance(catalogue, dict):
        raise ValueError("Life source catalogue missing")
    if (any(type(catalogue.get(k)) is not int for k in ("total", "enabled", "disabled"))
            or catalogue["total"] != catalogue["enabled"] + catalogue["disabled"]):
        findings.add("life:catalogue-count-mismatch")

    public = dashboard.get("listings")
    if not isinstance(public, list) or any(not isinstance(x, dict) for x in public):
        raise ValueError("Dashboard listing records missing or malformed")
    public_ids = [str(x.get("id") or "") for x in public]
    if len(set(public_ids)) != len(public_ids) or not all(public_ids):
        findings.add("public:duplicate-or-missing-ids")
    roles = Counter(str(x.get("kind") or "unspecified") for x in public)
    unknown_visas = sum(str(x.get("visa") or "unknown") == "unknown" for x in public)
    missing_public_deadlines = sum(not x.get("deadline") for x in public)
    bad_public_links = sum(not _safe_link(x.get("apply_url")) for x in public)
    if bad_public_links:
        findings.add("public:unsafe-application-urls")
    crossposts = _possible_crossposts(public)
    if crossposts:
        observations.add("public:crosspost-review-candidates-not-proven-duplicates")
    linkedin = _linkedin_public_evidence(root, public, clock)
    if linkedin.get("available"):
        if linkedin["public_missing_or_mismatched_journal_ids"]:
            findings.add("linkedin:public-orphan-journal-identity")
        if linkedin["public_with_rejected_latest_decision_review_only"]:
            observations.add("linkedin:rejected-public-needs-evidence-review")
        if linkedin["same_title_employer_review_groups_not_proven_duplicates"]:
            observations.add("linkedin:same-title-mirrors-require-requisition-check")
        if linkedin["public_last_seen_older_than_seven_days"]:
            observations.add("linkedin:stale-last-observation")

    return {
        "schema_version": 1,
        "audited_at": clock.isoformat().replace("+00:00", "Z"),
        "general": {
            "published_at": health.get("generated_at"), "run_id": current_run_id,
            "trigger_checkpoint_matches": not expected_run_id or current_run_id == expected_run_id,
            "outcome": str(last_run.get("outcome") or "unknown"),
            "sources": general_sources,
            "source_errors": last_run.get("source_errors", 0),
        },
        "career": {
            "rows": len(career_rows), "categories": dict(sorted(types.items())),
            "availability": availability, "verified_open_count": 0,
            "funding_applicable_rows": funding_applicable_rows,
            "funding_unverified": funding_unverified,
            "deadline_missing": deadline_missing,
            "deadline_elapsed_not_proof_closed": deadline_elapsed,
            "last_seen_older_than_7d": seen_old,
            "last_seen_missing_or_invalid": seen_invalid,
            "duplicate_key_rows": duplicate_keys,
            "duplicate_url_rows": duplicate_urls,
            "unsafe_application_url_rows": unsafe,
        },
        "career_sources": {
            "checked_at": career_health.get("checked_at"),
            "statuses": dict(sorted(statuses.items())),
            "blocked_without_fetch": blocked_without_fetch,
            "next_policy_rechecks_known": rechecks,
        },
        "linkedin": linkedin,
        "life_sciences": {
            "checked_at": life_health.get("checked_at"),
            "catalogue": {k: catalogue.get(k) for k in ("total", "enabled", "disabled")},
            "checked_this_run": checked_count,
            "summary_this_run": latest_life,
            "observation_statuses": dict(sorted(seen_statuses.items())),
            "historical_partial_observations": historical_partial,
        },
        "public_dashboard": {
            "visible_listings": len(public), "roles": dict(sorted(roles.items())),
            "visa_unknown": unknown_visas, "deadlines_missing": missing_public_deadlines,
            "possible_crosspost_groups": len(crossposts),
            "possible_crosspost_rows": sum(len(ids) for ids in crossposts),
            "possible_crosspost_id_groups": crossposts[:25],
        },
        "degraded_three_or_more_checks": recurring_degradation(health.get("runs") or []),
        "integrity_findings": sorted(findings),
        "operational_observations": sorted(observations),
        "limitations": [
            "read-only offline audit: no direct application-URL availability verification",
            "provider-marked active is not independently verified open",
            "absence of a deadline is unknown; elapsed deadline is not proof of closure",
            "rotating life source observations were not checked in the same run",
            "historical records and publication receipts were not modified",
            "same-title/employer clusters are review candidates, not confirmed duplicates",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--strict", action="store_true",
                        help="Fail only on structural integrity problems, not provider outages")
    parser.add_argument("--expected-run-id", default="", help="Optional completed pipeline run ID")
    args = parser.parse_args(argv)
    try:
        result = audit(args.root, expected_run_id=args.expected_run_id)
    except (OSError, ValueError, TypeError):
        # Paths/URLs from payloads must never be printed to Actions logs.
        print("::error::Source-quality audit rejected missing or malformed committed inputs")
        return 1
    report = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report, encoding="utf-8")
    print(report, end="")
    repeated = len(result["degraded_three_or_more_checks"])
    if repeated:
        print(f"::warning::{repeated} sources degraded on at least three consecutive checks")
    if result["integrity_findings"] and args.strict:
        print("::error::Source-quality structural integrity findings require investigation")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
