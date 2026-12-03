"""Validate the public, reviewed admissions report feed without network access.

This command never accepts raw email exports or uploads evidence. Moderators
prepare deidentified summaries locally after obtaining publication consent;
normal repository review is the publication gate.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from predoc_pipeline.core.admissions_intelligence import (  # noqa: E402
    read_catalogue,
    validate_community_reports,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports", type=Path,
                        default=ROOT / "docs/data/admissions_community_reports.json")
    parser.add_argument("--catalogue", type=Path, default=ROOT / "docs/data/phd_admissions.json")
    args = parser.parse_args(argv)
    try:
        catalogue = read_catalogue(args.catalogue)
        report = read_catalogue(args.reports)
        validate_community_reports(report, {
            row["programme_id"] for row in catalogue["programmes"] if row.get("programme_id")
        })
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))
    print(f"Admissions community reports: {len(report['reports'])} approved summaries validated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
