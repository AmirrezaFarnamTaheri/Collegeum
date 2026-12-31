"""GradAB general funding cutoff and narrow year-round scholarship exception."""

import json
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

import pytest

from predoc_pipeline.core.official_call_rules import receipt_key
from predoc_pipeline.publish.official_calls import _message, call_key, eligible_calls
from tools.update_official_calls import extract_call, validate_sources

NOW = datetime(2026, 12, 3, 12, tzinfo=UTC)
URL = "https://iab.de/en/gradab/application/"
HTML = """<h1>Application for the Graduate Programme</h1>
<h2>Doctoral scholarships</h2><p>The Institute for Employment Research (IAB)
and the School of Business, Economics and Society of the University of Erlangen-Nuremberg (FAU)
offer a joint doctoral programme in labour market research in cooperation with TU Dortmund.
The scholarship provides financial support of 1,650 euros per month.</p>
<h2>Applications from persons with disabilities</h2>
<p>We provide an extra scholarship for applicants with a certificate of severe disability.
We accept applications for this extra scholarship all year round.</p>
<h2>Schedule 2026/2027</h2><ul><li>Commencement of the programme: 1 October 2027</li>
<li>Start of application period: 1 Dec 2026 (applications before that date are not accepted,
except for applications of severely disabled candidates)</li>
<li>Application deadline: 14 March 2027 (there is no deadline for applications
of severely disabled candidates)</li>
<li>Personal interviews: April 2027</li></ul>"""


def source():
    data = json.loads(Path("config/official_phd_calls_sources.json").read_text(encoding="utf-8"))
    return next(s for s in data["sources"] if s["id"] == "iab-gradab-doctoral-scholarships")


def row(html=HTML, now=NOW):
    return extract_call(html, url=URL, source=source(), now=now)


def catalog(value):
    return {"kind": "official_phd_call_observations", "version": 1, "calls": [value]}


def test_gradab_regular_deadline_is_not_overwritten_by_exception_or_start():
    value = row()
    assert value["status"] == "verified"
    assert value["intake_year"] == 2027
    assert value["deadline_iso"] == "2027-03-14"
    assert value["deadline_kind"] == "scholarship"
    assert value["deadline_exception"]["eligibility_scope"] == "severe_disability_certificate"
    assert value["deadline_exception"]["deadline_kind"] == "year_round"
    assert eligible_calls(catalog(value), now=NOW) == [value]
    text, _ = _message(value)
    assert "14 Mar 2027" in text
    assert "certificate of severe disability" in text
    assert "general deadline above still applies" in text


def test_exception_does_not_make_expired_regular_call_publishable():
    later = datetime(2027, 3, 15, 12, tzinfo=UTC)
    value = row(now=later)
    assert value["status"] == "closed"
    assert value["deadline_exception"]["deadline_kind"] == "year_round"
    assert eligible_calls(catalog(value), now=later) == []


def test_missing_or_unscoped_exception_cannot_create_rolling_claim():
    value = row(HTML.replace("a certificate of severe disability", "excellent academic results"))
    assert value["deadline_exception"] is None
    assert value["deadline_iso"] == "2027-03-14"
    value["deadline_exception"] = {
        "eligibility_scope": "all_applicants",
        "deadline_kind": "year_round",
        "evidence_url": URL,
        "evidence_excerpt": "Applications are accepted all year round.",
    }
    assert eligible_calls(catalog(value), now=NOW) == []


def test_changed_schedule_and_conflicting_deadlines_fail_closed():
    for html in [
        HTML.replace("1 October 2027", "1 October"),
        HTML + "<p>Application deadline: 15 March 2027</p>",
        HTML.replace("Doctoral scholarships", "Doctoral admissions"),
    ]:
        assert row(html)["status"] != "verified"


def test_exception_does_not_change_receipt_identity_or_replay_a_call():
    value = row()
    previous = {**value, "deadline_exception": None}
    key = call_key(previous)
    assert call_key(value) == key
    assert receipt_key(value, {key: previous}) == key
    altered = deepcopy(value)
    altered["deadline_exception"]["evidence_excerpt"] += " Additional wording."
    assert eligible_calls(catalog(value) | {"calls": [value, altered]}, now=NOW) == []


def test_special_deadline_profile_is_restricted_to_reviewed_source():
    cfg = {"kind": "official_phd_call_sources", "version": 1, "sources": [source()]}
    validate_sources(cfg)
    cfg["sources"][0]["url"] = "https://example.edu/admissions/"
    with pytest.raises(ValueError):
        validate_sources(cfg)
