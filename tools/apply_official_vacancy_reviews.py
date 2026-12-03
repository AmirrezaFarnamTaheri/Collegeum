"""Apply reviewed employer evidence to existing listing identities, offline.

No vacancy is inserted, reopened or sent. The journal's identities and delivery
receipts are compared before any atomic replacement. Public exports are rebuilt
separately by the existing ``dashboard`` command.
"""
from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from typing import Any

from predoc_pipeline.core.db import Database, init
from predoc_pipeline.core.official_vacancy import load_official_evidence

_PRESERVED = (
    "id", "url_hash", "source", "source_url", "first_seen_at", "status", "published_at",
    "closed_at", "closed_reason", "expired_at", "telegram_message_id", "x_post_id",
    "telegram_delivery_revision", "telegram_delivery_state", "telegram_delivery_state_revision",
)


def reconcile(records: list[dict[str, Any]], reviews: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return a corrected complete journal or fail before modifying the caller."""
    original = {row["id"]: row for row in records}
    if len(original) != len(records):
        raise ValueError("duplicate journal IDs")
    review_ids: set[int] = set()
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "review.db"
        init(path)
        with Database(path) as db:
            db.import_rows(records)
            for review in reviews:
                ident = review["listing_id"]
                if ident in review_ids:
                    raise ValueError("duplicate review IDs")
                review_ids.add(ident)
                row = db.listing(ident)
                if row is None or row["url_hash"] != review["url_hash"]:
                    raise ValueError(f"review does not match durable listing {ident}")
                evidence = load_official_evidence(review["evidence"])
                if evidence is None or evidence["method"] != "reviewed_official_source":
                    raise ValueError("reviewed employer evidence is required")
                if load_official_evidence(row["official_evidence"]) != evidence:
                    db.apply_official_evidence(ident, evidence)
            results = db.export_rows()
    if set(original) != {row["id"] for row in results}:
        raise ValueError("review changed journal membership")
    for row in results:
        for field in _PRESERVED:
            if row.get(field) != original[row["id"]].get(field):
                raise ValueError(f"review changed protected {field} for listing {row['id']}")
    # Leave unrelated records byte-equivalent at serialization, including older
    # optional-schema omissions, instead of introducing a mass migration diff.
    by_id = {row["id"]: row for row in results}
    return [by_id[row["id"]] if row["id"] in review_ids else row for row in records]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", type=Path, default=Path("data/listings.ndjson"))
    parser.add_argument("--reviews", type=Path,
                        default=Path("config/official_vacancy_reviews.json"))
    parser.add_argument("--write", action="store_true",
                        help="Atomically write reviewed corrections")
    args = parser.parse_args(argv)
    records = [json.loads(line) for line in args.journal.read_text(encoding="utf-8").splitlines()
               if line.strip()]
    reviews = json.loads(args.reviews.read_text(encoding="utf-8"))["reviews"]
    results = reconcile(records, reviews)
    changes = sum(left != right for left, right in zip(records, results, strict=True))
    if args.write and changes:
        staged = args.journal.with_suffix(args.journal.suffix + ".tmp")
        staged.write_text("".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n"
                                  for row in results), encoding="utf-8")
        staged.replace(args.journal)
    print(json.dumps({"journal_rows": len(results), "reviewed": len(reviews),
                      "changed": changes, "written": args.write and changes > 0}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
