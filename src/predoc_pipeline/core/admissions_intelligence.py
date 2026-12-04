"""Bounded, public-source admissions facts with explicit applicant/cycle scope.

This module has no network or optional dependencies. Unknown facts stay absent;
private decisions and community reports never become official policy.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

MAX_CATALOGUE_BYTES = 64 * 1024 * 1024
MAX_PROGRAMME_BYTES = 64 * 1024
MAX_CLAIMS = 48
MAX_DEADLINES = 16
MAX_PARTNERS = 8
MAX_ROUTES = 8
MAX_PARTNER_URLS = 8
MAX_REPORTS = 1000
FRESHNESS = timedelta(days=14)
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9._-]{0,119}\Z")
TEST_VALUES = {"required", "recommended", "optional", "not_required"}
CLAIM_FIELDS = {
    "tests.gre", "tests.gmat", "tests.english", "tests.english.minimum_score",
    "tests.english.accepted_tests", "tests.english.exemption", "tests.gre.exemption",
    "tests.gmat.exemption", "tests.submission_stage", "eligibility.degree",
    "eligibility.credits", "eligibility.grades", "eligibility.prerequisites",
    "funding.type", "funding.amount", "funding.currency", "funding.duration",
    "funding.gross_net", "funding.guarantee", "references.count",
    "references.submission_stage", "fees.application", "fees.waiver", "tuition",
    "programme.duration", "programme.structure", "programme.locations",
}
DEADLINE_KINDS = {"application", "priority", "funding", "reference", "documents",
                  "enrollment", "other"}
PROGRAMME_TYPES = {"phd", "joint_phd", "doctoral_track", "integrated_masters_phd",
                   "research_training", "unknown"}


def official_host(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username
                or parsed.password or parsed.port not in (None, 443)):
            return None
    except ValueError:
        return None
    return parsed.hostname.casefold().removeprefix("www.")


def timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else None


def legacy_delivery_key(row: dict[str, Any]) -> str:
    return hashlib.sha256(
        f"{row['country_code']}|{row['institution'].strip().casefold()}".encode(),
    ).hexdigest()[:32]


def programme_identity(row: dict[str, Any]) -> tuple[str, str]:
    """Explicit stable programme IDs distinguish routes at one institution."""
    programme = row.get("programme_id")
    if isinstance(programme, str) and IDENTIFIER.fullmatch(programme):
        return str(row["country_code"]), programme
    return str(row["country_code"]), str(row["institution"]).strip().casefold()


def programme_delivery_key(row: dict[str, Any]) -> str:
    if not row.get("programme_id"):
        return legacy_delivery_key(row)
    country, programme = programme_identity(row)
    return hashlib.sha256(f"programme-v1|{country}|{programme}".encode()).hexdigest()[:32]


def delivery_keys(row: dict[str, Any]) -> tuple[str, ...]:
    """Read legacy receipts only for the original migrated programme.

    The seed/observation validator requires this reviewed migration alias to
    agree on both sides. New tracks must not claim their sibling's old receipt.
    """
    current = programme_delivery_key(row)
    old = row.get("legacy_delivery_key")
    if old == legacy_delivery_key(row) and old != current:
        return current, old
    return (current,)


def catalogue_within_budget(rows: object) -> bool:
    """Resource bounds are bytes per record and total bytes, not 500 schools."""
    if not isinstance(rows, list):
        return False
    total = 0
    for row in rows:
        if not isinstance(row, dict):
            return False
        try:
            size = len(json.dumps(row, ensure_ascii=False).encode("utf-8"))
        except (TypeError, ValueError, RecursionError):
            return False
        if size > MAX_PROGRAMME_BYTES:
            return False
        total += size
        if total > MAX_CATALOGUE_BYTES:
            return False
    return True


def read_catalogue(path: str | Path) -> Any:
    """Reject oversized files before JSON allocation."""
    with Path(path).open("rb") as handle:
        raw = handle.read(MAX_CATALOGUE_BYTES + 1)
    if len(raw) > MAX_CATALOGUE_BYTES:
        raise ValueError("Admissions catalogue exceeds the 64 MiB input budget")
    return json.loads(raw)


def _text(value: object, limit: int, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"Invalid admissions {field}")
    return value


def validate_scope(scope: object) -> None:
    if not isinstance(scope, dict) or set(scope) - {
        "intake", "round", "applicant_country_codes", "applicant_group", "application_route",
    }:
        raise ValueError("Invalid admissions scope")
    for field in ("round", "applicant_group", "application_route"):
        if field in scope:
            _text(scope[field], 120, "scope " + field)
    if "intake" in scope and (
        not isinstance(scope["intake"], str)
        or not re.fullmatch(r"20\d{2}(?:/20\d{2})?", scope["intake"])
    ):
        raise ValueError("Intake must be an explicitly evidenced year")
    countries = scope.get("applicant_country_codes", [])
    if (not isinstance(countries, list) or not 0 <= len(countries) <= 32
            or any(not isinstance(code, str) or not re.fullmatch(r"[A-Z]{2}", code)
                   for code in countries)
            or len(countries) != len(set(countries))
            or ("applicant_country_codes" in scope and not countries)):
        raise ValueError("Invalid applicant country scope")


def _hosts(row: dict[str, Any]) -> set[str]:
    return {host for url in [row.get("official_programme_url"),
                            *row.get("official_partner_urls", [])]
            if (host := official_host(url))}


def validate_evidence(evidence: object, *, row: dict[str, Any]) -> None:
    required = {"url", "excerpt", "checked_at", "kind"}
    if (not isinstance(evidence, dict) or not required <= set(evidence)
            or set(evidence) - required - {"review_method"}):
        raise ValueError("Missing field-level public evidence")
    if "review_method" in evidence and evidence["review_method"] != "manual":
        raise ValueError("Unknown public evidence review method")
    if evidence["kind"] != "official_public":
        raise ValueError("Private or community evidence is not public policy")
    if official_host(evidence["url"]) not in _hosts(row):
        raise ValueError("Unapproved official partner evidence host")
    _text(evidence["excerpt"], 500, "evidence excerpt")
    if timestamp(evidence["checked_at"]) is None:
        raise ValueError("Missing aware evidence check timestamp")


def validate_profile(row: dict[str, Any], seed: dict[str, Any] | None = None) -> None:
    """Validate opt-in v1 profiles without breaking older reviewed catalogues."""
    for field in ("programme_id", "application_route_id"):
        value = row.get(field)
        if value is not None and (not isinstance(value, str) or not IDENTIFIER.fullmatch(value)):
            raise ValueError("Invalid " + field)
    if "programme_name" in row:
        _text(row["programme_name"], 180, "programme name")
    partners = row.get("official_partner_urls", [])
    if (not isinstance(partners, list) or len(partners) > MAX_PARTNER_URLS
            or any(official_host(url) is None for url in partners)):
        raise ValueError("Invalid reviewed official partner URLs")
    if "legacy_delivery_key" in row and row["legacy_delivery_key"] != legacy_delivery_key(row):
        raise ValueError("Legacy delivery alias must preserve this institution's receipt")
    if seed is not None:
        for field in ("programme_id", "programme_name", "application_route_id",
                      "official_partner_urls", "legacy_delivery_key"):
            if row.get(field) != seed.get(field):
                raise ValueError("Reviewed programme identity/hosts differ from seeds")
    profile = row.get("admissions_profile")
    if profile is None:
        return
    if (not isinstance(profile, dict) or profile.get("version") != 1
            or set(profile) - {"version", "programme_type", "claims", "deadlines", "partners",
                               "application_routes"}
            or profile.get("programme_type") not in PROGRAMME_TYPES):
        raise ValueError("Invalid admissions profile")
    for field, cap in (("claims", MAX_CLAIMS), ("deadlines", MAX_DEADLINES),
                       ("partners", MAX_PARTNERS), ("application_routes", MAX_ROUTES)):
        values = profile.get(field, [])
        if not isinstance(values, list) or len(values) > cap:
            raise ValueError("Unbounded admissions " + field)
        for item in values:
            if not isinstance(item, dict):
                raise ValueError("Malformed admissions " + field)
            validate_evidence(item.get("evidence"), row=row)
            if field == "claims":
                if set(item) != {"field", "value", "label", "scope", "evidence"}:
                    raise ValueError("Unknown claim fields")
                if item["field"] not in CLAIM_FIELDS:
                    raise ValueError("Unsupported admissions claim")
                _text(item["value"], 250, "claim value")
                _text(item["label"], 300, "claim label")
                validate_scope(item["scope"])
                if (item["field"] in {"tests.gre", "tests.gmat", "tests.english"}
                        and item["value"] not in TEST_VALUES):
                    raise ValueError("Unknown test requirement status")
                if item["field"].endswith(".exemption") and item["value"] != "not_required":
                    raise ValueError("Exemption must be separate from deferred submission")
            elif field == "deadlines":
                if set(item) != {"kind", "date", "label", "scope", "status", "evidence"}:
                    raise ValueError("Unknown deadline fields")
                if (item["kind"] not in DEADLINE_KINDS
                        or item["status"] not in {"current", "historical"}):
                    raise ValueError("Unknown deadline role/status")
                if (not isinstance(item["date"], str)
                        or not re.fullmatch(r"20\d{2}-\d{2}-\d{2}", item["date"])):
                    raise ValueError("Invalid explicit deadline")
                try:
                    date.fromisoformat(item["date"])
                except (TypeError, ValueError) as exc:
                    raise ValueError("Invalid explicit deadline") from exc
                _text(item["label"], 180, "deadline label")
                validate_scope(item["scope"])
            elif field == "partners":
                if set(item) != {"name", "role", "country_code", "evidence"}:
                    raise ValueError("Unknown partner fields")
                _text(item["name"], 180, "partner name")
                if item["role"] not in {"host", "degree_awarding", "partner"}:
                    raise ValueError("Invalid programme partner role")
                if not re.fullmatch(r"[A-Z]{2}", str(item["country_code"])):
                    raise ValueError("Invalid partner country")
            else:
                if set(item) != {"id", "name", "url", "dependencies", "evidence"}:
                    raise ValueError("Unknown application route fields")
                if not isinstance(item["id"], str) or not IDENTIFIER.fullmatch(item["id"]):
                    raise ValueError("Invalid application route identity")
                _text(item["name"], 180, "application route name")
                if official_host(item["url"]) not in _hosts(row):
                    raise ValueError("Unapproved application route host")
                dependencies = item["dependencies"]
                if (not isinstance(dependencies, list) or len(dependencies) > MAX_ROUTES
                        or any(not isinstance(dep, str) or not IDENTIFIER.fullmatch(dep)
                               for dep in dependencies)):
                    raise ValueError("Invalid application route dependency")
    routes = profile.get("application_routes", [])
    route_ids = {route["id"] for route in routes}
    if len(route_ids) != len(routes) or any(
        dep not in route_ids or dep == route["id"]
        for route in routes for dep in route["dependencies"]
    ):
        raise ValueError("Unknown or duplicate application route dependency")
    # Cyclic application requirements are not a usable applicant route.
    pending = {route["id"]: set(route["dependencies"]) for route in routes}
    while pending:
        ready = {key for key, dependencies in pending.items() if not dependencies}
        if not ready:
            raise ValueError("Cyclic application route dependencies")
        pending = {key: dependencies - ready for key, dependencies in pending.items()
                   if key not in ready}


def scope_matches(scope: dict[str, Any], context: dict[str, Any]) -> bool:
    for key, value in scope.items():
        if key == "applicant_country_codes":
            if context.get("applicant_country_code") not in value:
                return False
        elif context.get(key) != value:
            return False
    return True


def scope_is_narrower(narrower: dict[str, Any], broader: dict[str, Any]) -> bool:
    """True only when every applicant covered by the first scope fits the second.

    An extra intake/round condition cannot override a citizenship rule unless
    it also retains that citizenship condition. A smaller country set can be
    more specific even when both scopes contain the same number of fields.
    """
    strict = len(narrower) > len(broader)
    for key, value in broader.items():
        if key not in narrower:
            return False
        if key == "applicant_country_codes":
            actual, expected = set(narrower[key]), set(value)
            if not actual <= expected:
                return False
            strict = strict or actual < expected
        elif narrower[key] != value:
            return False
    return strict


def resolve_claim(
    row: dict[str, Any], field: str, *, context: dict[str, Any], now: datetime,
) -> dict[str, Any] | None:
    """Resolve public policy only inside its evidenced intake/applicant scope.

    A current scoped source supersedes a general source only after every
    condition matches. Equal-scope contradictions remain unknown.
    """
    try:
        validate_profile(row)
    except (ValueError, TypeError, KeyError):
        return None
    if now.tzinfo is None:
        return None
    claims = row.get("admissions_profile", {}).get("claims", [])
    choices: list[dict[str, Any]] = []
    for claim in claims:
        checked = timestamp(claim["evidence"]["checked_at"])
        if (claim["field"] != field or checked is None or checked > now
                or now - checked > FRESHNESS or not scope_matches(claim["scope"], context)):
            continue
        choices.append(claim)
    if not choices:
        return None
    best = [item for item in choices if not any(
        scope_is_narrower(other["scope"], item["scope"]) for other in choices
    )]
    if len({item["value"] for item in best}) != 1:
        return None
    return max(best, key=lambda item: item["evidence"]["checked_at"])


def validate_community_reports(payload: object, programme_ids: set[str]) -> None:
    """Only reviewed, consented, deidentified summaries enter the public feed.

    Raw emails, screenshots, names, contact details, account identifiers and
    internal moderation notes have no public field and are rejected outright.
    """
    if (not isinstance(payload, dict) or set(payload) != {"version", "kind", "reports"}
            or payload["version"] != 1
            or payload["kind"] != "reviewed_admissions_community_reports"):
        raise ValueError("Unknown community report schema")
    reports = payload["reports"]
    if not isinstance(reports, list) or len(reports) > MAX_REPORTS:
        raise ValueError("Unbounded community reports")
    seen = set()
    for report in reports:
        if not isinstance(report, dict) or set(report) != {
            "id", "programme_id", "field", "value", "summary", "scope", "report_kind",
            "review_status", "publication_consent", "reviewed_at",
        }:
            raise ValueError("Private or unsupported report fields")
        if (not isinstance(report["id"], str) or not IDENTIFIER.fullmatch(report["id"])
                or report["id"] in seen or report["programme_id"] not in programme_ids):
            raise ValueError("Unknown programme or report identity")
        seen.add(report["id"])
        if (report["field"] not in CLAIM_FIELDS
                or report["report_kind"] not in {"individual_decision", "community_report"}
                or report["review_status"] != "approved"
                or report["publication_consent"] is not True
                or timestamp(report["reviewed_at"]) is None):
            raise ValueError("Report requires explicit consent and completed human review")
        validate_scope(report["scope"])
        public_text = [_text(report[key], limit, "community " + key)
                       for key, limit in (("summary", 300), ("value", 250))]
        # Scope labels are rendered alongside the summary and need the same
        # deidentification review; they are not private moderator metadata.
        public_text.extend(value for value in report["scope"].values() if isinstance(value, str))
        for value in public_text:
            if (re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", value)
                    or re.search(r"https?://|\b(?:student|applicant|passport)\s*(?:id|number)\b",
                                 value, re.I)
                    or re.search(r"(?<!\d)\+?\d[\d ()-]{8,}\d(?!\d)", value)):
                raise ValueError("Identifying details are forbidden in public summaries")
