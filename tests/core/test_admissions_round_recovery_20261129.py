"""Official dated admission rounds and bounded recovery of due failures."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tools.update_phd_admissions import collect_official_deadline, refresh_inconclusive

NOW = datetime(2026, 11, 29, 9, tzinfo=UTC)
ROOT = Path(__file__).resolve().parents[2]
HEC = "https://www.hec.edu/en/phd-program/admissions"
HEC_HTML = """
<h1>Admissions</h1><h2>Apply for the HEC PhD Program</h2>
<a href="/en/phd-program/research-areas/economics-and-decision-sciences">
Economics and decision sciences</a>
<p>You must select one specialization from our eight available areas.</p>
<h2>Timeline</h2>
<p>We offer two admissions rounds. There is no advantage to applying
in Round 1 or Round 2—both are considered equally.</p>
<h4>Round I</h4><ul>
<li>Application opens: July 1, 2026</li>
<li>Preferred deadline: December 18, 2026 midnight</li>
<li>Final deadline: January 4, 2027 midnight</li></ul>
<h4>Round II</h4><ul>
<li>Application opens: January 8, 2027</li>
<li>Deadline: April 20, 2027 midnight</li></ul>
<h4>Interviews &amp; decisions</h4>
<p>Interviews will be on May 15, 2027.</p>
"""


def test_hec_next_round_uses_hard_deadline_not_preferred_or_opening():
    status, day, excerpt = collect_official_deadline(HEC_HTML, now=NOW, source_url=HEC)
    assert (status, day) == ("verified", "2027-01-04")
    assert "Final deadline: January 4, 2027" in excerpt
    assert collect_official_deadline(
        HEC_HTML, now=datetime(2027, 1, 5, tzinfo=UTC), source_url=HEC
    )[:2] == ("verified", "2027-04-20")


def test_missing_or_conflicting_round_deadlines_remain_unconfirmed():
    for invalid in (
        HEC_HTML.replace("January 4, 2027 midnight", "January 4 midnight"),
        HEC_HTML.replace("April 20, 2027 midnight",
                         "April 20, 2027 midnight</li><li>Deadline: May 4, 2027"),
        HEC_HTML.replace("Economics and decision sciences", "Marketing"),
    ):
        assert collect_official_deadline(invalid, now=NOW, source_url=HEC)[0] != "verified"


def test_opt_in_full_recovery_also_checks_due_unresolved_access_failures():
    seeds = json.loads((ROOT / "config/phd_admissions_seeds.json").read_text())
    public = json.loads((ROOT / "docs/data/phd_admissions.json").read_text())
    recent = NOW.isoformat()
    old = (NOW - timedelta(days=12)).isoformat()
    for row in public["programmes"]:
        row.update(status="robots_unavailable", checked_at=recent, deadline_iso=None,
                   evidence_url=None, evidence_excerpt=None, official_details={},
                   investigated_urls=[])
    rows = public["programmes"]
    rows[0]["status"] = "no_explicit_deadline"
    rows[1].update(status="fetch_failed", checked_at=old)
    rows[2].update(status="unsafe_redirect", checked_at=old)
    rows[3].update(status="robots_unavailable", checked_at=old)
    rows[4].update(status="robots_disallowed", checked_at=old)
    seen = []

    def fetch(url, *, now):
        seen.append(url)
        return {"status": "no_explicit_deadline"}

    refresh_inconclusive(seeds, public, now=NOW, batch_size=2, fetcher=fetch,
                         include_due_unresolved=True)
    assert seen == [row["official_programme_url"] for row in rows[:5]]
