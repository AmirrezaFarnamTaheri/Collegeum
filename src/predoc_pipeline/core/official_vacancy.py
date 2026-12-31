"""Validated employer evidence and precedence, shared by ingestion and journals.

Only explicitly observed facts gain precedence. Receipt, identity and lifecycle
columns are deliberately outside this vocabulary. This module is stdlib-only.
"""
from __future__ import annotations

import json
import math
import re
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from .network_safety import validate_public_url
from .timeparse import format_ts, parse_datetime, utcnow

FACT_FIELDS = frozenset({
    "apply_url", "title", "institution", "principal_investigator", "country", "city",
    "is_remote", "duration_years", "deadline", "disciplines", "visa_sponsorship_status",
    "summary", "language", "deadline_note", "visa_note", "department", "fields",
    "salary_min", "salary_max", "salary_currency", "salary_period", "salary_raw",
    "tools_required", "tools_preferred", "min_degree", "degree_note", "start_term", "start_date",
})
_LIST_FIELDS = {"disciplines", "tools_required", "tools_preferred"}
_NUMBER_FIELDS = {"duration_years", "salary_min", "salary_max"}
_METHOD_RANK = {"linked_advert": 1, "reviewed_official_source": 2}
_PUBLIC_KEYS = {"schema_version", "status", "evidence_class", "method", "verified_at",
                "source_url", "identity", "facts", "content_sha256", "sources"}
_IDENTITY_KEYS = {"employer_domain", "requisition_id", "title", "match_basis", "discovery_url"}


def load_official_evidence(value: Any) -> dict[str, Any] | None:
    """Normalize a bounded public observation; malformed evidence fails closed."""
    if value is None or value == "":
        return None
    if isinstance(value, str):
        if len(value) > 48_000:
            raise ValueError("official evidence exceeds the storage limit")
        value = json.loads(value)
    if not isinstance(value, dict):
        raise ValueError("official evidence must be an object")
    if set(value) - _PUBLIC_KEYS:
        raise ValueError("official evidence contains non-public metadata")
    if len(json.dumps(value, ensure_ascii=False)) > 48_000:
        raise ValueError("official evidence exceeds the storage limit")
    if (value.get("schema_version") != 1 or value.get("status") != "verified"
            or value.get("evidence_class") != "official_employer"
            or value.get("method") not in _METHOD_RANK):
        raise ValueError("unsupported official evidence contract")
    stamp = value.get("verified_at")
    verified = parse_datetime(stamp) if isinstance(stamp, str) else None
    if (verified is None or not isinstance(stamp, str)
            or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", stamp)):
        raise ValueError("official evidence requires a UTC verification timestamp")
    if verified > utcnow() + timedelta(minutes=5):
        raise ValueError("official verification timestamp is in the future")
    identity = value.get("identity")
    if not isinstance(identity, dict) or not isinstance(identity.get("employer_domain"), str):
        raise ValueError("official evidence requires an employer identity")
    if set(identity) - _IDENTITY_KEYS or any(
        not isinstance(item, str) or len(item) > 1024 for item in identity.values()
    ):
        raise ValueError("official evidence contains invalid or non-public identity metadata")
    if identity.get("discovery_url"):
        validate_public_url(identity["discovery_url"], resolve_dns=False)
    domain = identity["employer_domain"].lower()
    source = value.get("source_url")
    if not isinstance(source, str):
        raise ValueError("official evidence requires a source URL")
    validate_public_url(source, resolve_dns=False)
    host = (urlsplit(source).hostname or "").lower()
    if not domain or not (host == domain or host.endswith("." + domain)):
        raise ValueError("official evidence URL does not belong to its employer")
    facts = value.get("facts")
    if not isinstance(facts, dict) or set(facts) - FACT_FIELDS:
        raise ValueError("official evidence contains non-fact listing fields")
    for key, fact in facts.items():
        if fact is None:
            continue  # explicit withdrawal, such as a replaced deadline
        if key in _LIST_FIELDS:
            if not isinstance(fact, list) or not all(isinstance(s, str) for s in fact):
                raise ValueError(f"invalid official {key}")
        elif key in _NUMBER_FIELDS:
            if type(fact) not in {int, float} or not math.isfinite(fact) or fact < 0:
                raise ValueError(f"invalid official {key}")
        elif key == "is_remote":
            if type(fact) not in {bool, int} or fact not in {0, 1}:
                raise ValueError("invalid official remote flag")
        elif not isinstance(fact, str) or len(fact) > 12_000:
            raise ValueError(f"invalid official {key}")
    if facts.get("apply_url"):
        validate_public_url(facts["apply_url"], resolve_dns=False)
        if facts["apply_url"] != source:
            raise ValueError("official application URL must be the verified advert")
    if facts.get("deadline") and parse_datetime(facts["deadline"]) is None:
        raise ValueError("invalid official deadline")
    digest = value.get("content_sha256")
    if digest is not None and (not isinstance(digest, str)
                               or not re.fullmatch(r"[a-f0-9]{64}", digest)):
        raise ValueError("invalid official content digest")
    sources = value.get("sources", [])
    if not isinstance(sources, list) or len(sources) > 8:
        raise ValueError("invalid official source proofs")
    for proof in sources:
        if (not isinstance(proof, dict)
                or set(proof) - {"url", "kind", "content_sha256", "joboffer_id"}
                or not isinstance(proof.get("url"), str)
                or proof.get("kind") not in {"public_advert_api", "public_employer_index",
                                              "official_advert", "official_document"}):
            raise ValueError("invalid or non-public source proof")
        validate_public_url(proof["url"], resolve_dns=False)
        if ("content_sha256" in proof and (not isinstance(proof["content_sha256"], str)
                or not re.fullmatch(r"[a-f0-9]{64}", proof["content_sha256"]))):
            raise ValueError("invalid official source digest")
        if ("joboffer_id" in proof and (type(proof["joboffer_id"]) is not int
                                       or proof["joboffer_id"] <= 0)):
            raise ValueError("invalid official source job identity")
    result = dict(value)
    result["verified_at"] = format_ts(parse_datetime(stamp))
    result["facts"] = dict(facts)
    return result


def preferred_official_evidence(local: Any, incoming: Any) -> dict[str, Any] | None:
    """Reviewed evidence outranks automation; newer comparable evidence wins.

    Equal-rank, equal-time disagreements need a new reviewed observation rather
    than an import-order-dependent overwrite.
    """
    left, right = load_official_evidence(local), load_official_evidence(incoming)
    if left is None or right is None:
        return left or right
    ranks = [(_METHOD_RANK[v["method"]], v["verified_at"]) for v in (left, right)]
    if ranks[0] == ranks[1]:
        if left["facts"] != right["facts"] or left["source_url"] != right["source_url"]:
            raise ValueError("conflicting official observations require review")
        return left
    return left if ranks[0] > ranks[1] else right


def sql_facts(evidence: dict[str, Any]) -> dict[str, Any]:
    """Translate the same public field types into the existing SQLite schema."""
    return {key: json.dumps(value) if key in _LIST_FIELDS else value
            for key, value in evidence["facts"].items()}


def reviewed_deadline_change(before: Any, after: Any) -> bool:
    """Only two comparable primary-source reviews can authorize a change notice."""
    old, new = load_official_evidence(before), load_official_evidence(after)
    if not old or not new or old["verified_at"] >= new["verified_at"]:
        return False
    for item in (old, new):
        facts = item["facts"]
        if (item["method"] != "reviewed_official_source"
                or not item.get("content_sha256") or not item["identity"].get("requisition_id")
                or not facts.get("deadline") or not facts.get("start_date")
                or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", facts["start_date"])
                or not parse_datetime(facts["start_date"])):
            return False
    return (
        old["source_url"] == new["source_url"]
        and old["identity"] == new["identity"]
        and old["facts"]["start_date"] == new["facts"]["start_date"]
        and old["content_sha256"] != new["content_sha256"]
        and parse_datetime(old["facts"]["deadline"]) != parse_datetime(new["facts"]["deadline"])
    )
