"""Prepare reproducible review queues without changing any publication or receipt."""
from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from predoc_pipeline.boards.config import load_preferences
from predoc_pipeline.core.urls import publication_identity
from predoc_pipeline.routing import Router
from predoc_pipeline.state import read_journal

OUTPUT = Path("build/review")


def _csv(name, fields, rows):
    # Avoid spreadsheet formula evaluation in scraped strings.
    def safe(value):
        text = str(value or "")
        return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text

    with (OUTPUT / name).open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(fields)
        for row in rows:
            writer.writerow([safe(row.get(k)) for k in fields])


def sample(rows, key, size=150):
    def rank(row):
        return hashlib.sha256(("collegeum-december:" + key(row)).encode()).digest()

    return sorted(rows, key=rank)[:size]


def main():
    health = json.loads(Path("docs/data/health.json").read_text("utf8"))
    seen = read_journal("data/seen.ndjson")
    records = read_journal("data/listings.ndjson")
    public = json.loads(Path("docs/data/listings.json").read_text("utf8"))["listings"]
    unique = {publication_identity(r["apply_url"]): r for r in public}
    rejected = [r for r in seen if r["decision"] == "rejected"]
    runs = health["runs"]
    starts = sorted(datetime.fromisoformat(r["started_at"]) for r in runs)
    counts = Counter(r["outcome"] for r in runs)
    router = Router(load_preferences("config/preferences.toml"))
    publications = [r for r in records if (r.get("published_at") or "") >= "2026-11-01"]
    for row in publications:
        row["current_route"] = router.channel_for_row(row).value
    stats = {
        "current_route_by_telegram_receipt": dict(Counter(
            r["current_route"] + ("_with_id" if r["telegram_message_id"] else "_no_id")
            for r in publications
        )),
        "as_of": health["generated_at"], "outcomes": dict(counts),
        "gaps_over_8h": sum((b - a).total_seconds() > 28800
                            for a, b in zip(starts, starts[1:], strict=False)),
        "funnel": {k: sum(r.get(k, 0) for r in runs)
                   for k in ("ingested", "gated", "extracted", "duplicates", "published")},
        "decisions": dict(Counter(r["decision"] for r in seen)),
        "rejection_reasons": dict(Counter(r.get("reason") or "unknown" for r in rejected)),
        "public": len(public), "distinct_routes": len(unique),
        "missing_deadline": sum(not r["deadline"] for r in public),
        "pending_open": sum(r["status"] == "pending" and not r["closed_at"] for r in records),
        "source_summary": health["source_summary"],
    }
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    OUTPUT.mkdir(parents=True, exist_ok=True)
    label = ["eligible", "date_correct", "reviewer", "official_evidence", "notes"]
    _csv("published.csv", ["id", "title", "institution", "apply_url", "deadline", *label],
         sample(unique.values(), lambda r: publication_identity(r["apply_url"])))
    # The seen journal intentionally omits raw adverts. Recover exact source
    # captures separately before labelling. Missing evidence is never a negative.
    _csv("rejected.csv", ["url_hash", "source", "first_seen_at", *label],
         sample(rejected, lambda r: r["url_hash"]))
    _csv("independent.csv", ["official_url", "provider_id", "published_at", "discovered_at",
                             "deadline", *label], [])
    pending = []
    observed = datetime.fromisoformat(health["generated_at"])
    for row in records:
        if row["status"] != "pending" or row["closed_at"]:
            continue
        age = observed - datetime.fromisoformat(row["first_seen_at"])
        # A later verified read resolves the deferral; its old reason is history.
        reason = row.get("deferred_reason")
        if (row.get("last_verified_at") or "") > (row.get("deferred_at") or ""):
            reason = None
        pending.append({
            **row, "age_days": str(max(0, age.days)),
            "next_action": {
                "current_policy": "Review eligibility under current preferences",
                "unconfirmed_404": "Recheck the original advert after the hold",
                "unverified_availability": "Confirm availability before publication",
                "provider_access": "Match a permitted employer advert",
            }.get(reason, "Check source policy and verify the advert"),
        })
    _csv("pending.csv", ["id", "source", "institution", "title", "apply_url",
                         "first_seen_at", "age_days", "last_verified_at",
                         "deadline", "deferred_at", "deferred_reason", "next_action"], pending)
    _csv("undated.csv", ["id", "institution", "title", "apply_url", "first_seen_at",
                         "last_verified_at", "start_date", "start_term"],
         [r for r in public if not r["deadline"]])
    _csv("sources.csv", ["source", "status", "last_attempt_at", "last_successful_at"],
         [{"source": k, **v} for k, v in health["sources"].items()
          if v["status"] in {"failed", "partial"}])
    _csv(
        "receipts.csv",
        [
            "id",
            "source",
            "published_at",
            "telegram_delivery_state",
            "telegram_receipt",
            "x_receipt",
            "current_route",
            "historical_route",
            "reviewed",
        ],
        [
            {
                **r,
                "telegram_receipt": str(bool(r["telegram_message_id"])),
                "x_receipt": str(bool(r["x_post_id"])),
            }
            for r in publications
        ],
    )


if __name__ == "__main__":
    main()
