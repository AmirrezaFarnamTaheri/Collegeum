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
    seeds = json.loads((ROOT / "config/phd_admissions_seeds.json").read_text(encoding="utf-8"))
    public = json.loads((ROOT / "docs/data/phd_admissions.json").read_text(encoding="utf-8"))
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


def test_local_language_admissions_links_are_discovered_without_leaving_host():
    from tools.update_phd_admissions import select_official_links

    source = "https://example.edu/doctorado/economia"
    page = """
    <h1>Doctorado en Economía</h1>
    <a href="/doctorado/economia/convocatoria">Convocatoria e inscripción</a>
    <a href="/doctorado/economia/fechas">Plazo de presentación de solicitudes</a>
    <a href="/grado/admision">Admisión de grado</a>
    <a href="https://external.example/convocatoria">Convocatoria doctorado</a>
    <a href="/doctorado/economia/convocatoria.pdf">Convocatoria PDF</a>
    """
    assert set(select_official_links(page, source, max_links=2)) == {
        "https://example.edu/doctorado/economia/convocatoria",
        "https://example.edu/doctorado/economia/fechas",
    }


SCIENCES_PO = "https://www.sciencespo.fr/ecole-recherche/en/admissions/phd/"
SCIENCES_HTML = """
<h1>PhD Admissions</h1><h2>Deadlines</h2>
<p>The admission campaign for the 2027 intake will open mid-October.</p>
<h3>Admissions timeline</h3>
<p>To be assessed, your application must be complete and submitted
no later than the deadline for the programme concerned (11:59 p.m., Paris time):</p>
<ul>
<li>26 January 2027 at 11:59 p.m. (Paris time), for an admission decision
at the end of March 2027. Candidates applying for the ENS doctoral contract
must make sure to apply during this session.</li>
<li>18 May 2027 at 11:59 p.m. (Paris time), for an admission decision
at the end of June 2027.</li>
</ul><h3>Interview schedule for doctoral contracts</h3>
<p>Possible interviews: 5 March 2027.</p>
<h2>Application assessment criteria</h2>
<li>Economics, Law and Political Science: prior agreement from a research
supervisor is not required in order to apply.</li>
"""


def test_sciences_po_next_dated_round_is_not_interview_or_decision():
    assert collect_official_deadline(
        SCIENCES_HTML, now=NOW, source_url=SCIENCES_PO
    )[:2] == ("verified", "2027-01-26")
    assert collect_official_deadline(
        SCIENCES_HTML, now=datetime(2027, 1, 27, tzinfo=UTC), source_url=SCIENCES_PO
    )[:2] == ("verified", "2027-05-18")


def test_sciences_po_requires_economics_and_both_rounds():
    for invalid in (
        SCIENCES_HTML.replace("Economics, Law", "History, Law"),
        SCIENCES_HTML.replace("18 May 2027", "18 May"),
        SCIENCES_HTML.replace("Admissions timeline", "Interview timeline"),
    ):
        assert collect_official_deadline(
            invalid, now=NOW, source_url=SCIENCES_PO
        )[0] != "verified"
