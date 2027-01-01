"""Recheck previously reviewed official URLs without promoting claims or updating clocks."""
from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from http.client import HTTPException
from pathlib import Path

from tools.update_phd_admissions import PUBLIC, check_official_url, read_catalogue


def review_queue(programmes, now):
    """Report expired and soon-expiring evidence without a network request."""
    from predoc_pipeline.core.admissions_intelligence import FRESHNESS

    queue = []
    for row in programmes:
        for claim in row.get("admissions_profile", {}).get("claims", []):
            evidence = claim["evidence"]
            seen = datetime.fromisoformat(evidence["checked_at"])
            expires = seen + FRESHNESS
            if seen > now:
                status = "future_check"
            elif expires < now:
                status = "expired"
            elif expires <= now + timedelta(days=3):
                status = "due_soon"
            else:
                continue
            queue.append({
                "programme_id": row["programme_id"], "field": claim["field"],
                "scope": claim["scope"], "source": evidence["url"],
                "method": evidence.get("review_method", "automatic"),
                "checked_at": seen.astimezone(UTC).isoformat(),
                "expires_at": expires.astimezone(UTC).isoformat(), "status": status,
            })
    return sorted(queue, key=lambda x: (x["expires_at"], x["programme_id"], x["field"]))


def recheck(programmes, check, now):
    observations = {}
    rows = []
    for row in programmes:
        for claim in row.get("admissions_profile", {}).get("claims", []):
            evidence = claim["evidence"]
            if evidence.get("review_method") != "manual":
                continue
            url = evidence["url"]
            if url not in observations:
                try:
                    observations[url] = check(url, now=now)
                except (HTTPException, OSError) as exc:
                    observations[url] = {"status": f"unavailable:{type(exc).__name__}"}
            fresh = observations[url]
            candidates = fresh.get("admissions_profile", {}).get("claims", [])
            matched = any(
                other["field"] == claim["field"] and other["scope"] == claim["scope"]
                and other["value"] == claim["value"] and other["evidence"]["url"] == url
                for other in candidates
            )
            rows.append({
                "programme_id": row["programme_id"], "field": claim["field"],
                "source": url, "previously_reviewed": evidence["checked_at"],
                "page_result": fresh["status"], "same_scoped_value_found": matched,
            })
    return {"checked_at": now.isoformat(), "distinct_urls": len(observations), "claims": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue", action="store_true", help="Offline review queue only")
    programmes = read_catalogue(PUBLIC)["programmes"]
    now = datetime.now(UTC)
    if parser.parse_args().queue:
        print(json.dumps({"as_of": now.isoformat(), "claims": review_queue(programmes, now)},
                         indent=2))
        raise SystemExit(0)
    report = recheck(programmes, check_official_url, now)
    output = Path("build/admissions-recheck.json")
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    print(f"Checked {report['distinct_urls']} routes for {len(report['claims'])} manual claims")
