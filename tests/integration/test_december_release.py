import re
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from predoc_pipeline import cli, pipeline, state
from predoc_pipeline.core.db import Database
from predoc_pipeline.core.urls import publication_identity, url_hash
from predoc_pipeline.models import parse_salary
from tools.phd_admissions_profiles import extract_profile, remove_contradictions
from tools.programme_calendar import render

NOW = datetime(2026, 12, 31, tzinfo=UTC)


@pytest.mark.parametrize(("env", "args", "expected"), [
    ("true", [], True), ("false", ["--dry-run"], True), ("false", [], False),
])
def test_cli_mode(monkeypatch, env, args, expected):
    run = Mock(return_value=pipeline.RunStats(outcome="dry-run"))
    monkeypatch.setattr(cli, "configure_logging", lambda: None)
    monkeypatch.setattr(pipeline, "run", run)
    result = CliRunner().invoke(cli.app, ["run", *args], env={"DRY_RUN": env})
    assert result.exit_code == 0, (result.output, result.exception)
    assert run.call_args.kwargs["dry_run"] is expected


def test_admissions_contradictions():
    blocks = ["Economics PhD", "Either GMAT or GRE is required.", "The GRE cannot be waived.",
              "Master's Degree Not required", "The application fee cannot be waived."]
    parser = SimpleNamespace(headings=blocks[:1], tagged_blocks=[
        ("h1" if i == 0 else "p", value) for i, value in enumerate(blocks)
    ])
    profile = extract_profile(parser, evidence_url="https://example.edu/", now=NOW,
                              date_pattern=re.compile("never"), parse_date=lambda x: None,
                              programme_pattern=re.compile("Economics PhD"))
    # The choice is shown as one prerequisite, never as two required tests.
    assert [(c["field"], c["value"]) for c in profile["claims"]] == [
        ("eligibility.prerequisites", "GRE or GMAT required (either one)"),
        ("tests.gre", "required"),
    ]
    claim = profile["claims"][1]
    profile["claims"] = [claim]
    profile["claims"].append({**claim, "value": "not_required"})
    remove_contradictions(profile)
    assert profile["claims"] == [claim]


def test_calendar_revisions_and_withdrawals():
    row = {"programme_id": "one", "application_route_id": "shared"}
    public = {"programmes": [row, {**row, "programme_id": "two"}]}
    item = {"programme_id": "one", "current_deadline_confirmed": True,
            "institution": "École,\r\nBEGIN:BAD" * 8, "checked_at": NOW.isoformat(),
            "evidence_url": "https://example.edu/", "deadline_iso": "2027-01-02",
            "evidence_excerpt": "Application deadline 2 January 2027."}
    report = {"programmes": [item, {**item, "programme_id": "two"}]}
    first = render(public, report, NOW)
    assert all(len(line) <= 75 for line in first.split(b"\r\n"))
    assert b"\r\nBEGIN:BAD" not in first
    assert first.count(b"BEGIN:VEVENT") == 1
    for day in ("2027-01-04", "2027-01-01"):
        for record in report["programmes"]:
            record["deadline_iso"] = day
        updated = render(public, report, NOW)
        assert re.findall(b"UID:.*", first) == re.findall(b"UID:.*", updated)
        assert day.replace("-", "").encode() in updated
    report["programmes"][1]["evidence_excerpt"] = "International applicants only"
    assert b"VEVENT" not in render(public, report, NOW)
    report["programmes"][1]["evidence_excerpt"] = "Application deadline 1 January 2027."
    row["admissions_profile"] = {"deadlines": [{"kind": "documents"}]}
    assert b"VEVENT" not in render(public, report, NOW)
    for record in report["programmes"]:
        record["current_deadline_confirmed"] = False
    assert b"VEVENT" not in render(public, report, NOW)


def test_literal_alternate_and_journal(tmp_path):
    with Database(":memory:") as db:
        url = "https://example.org/1"
        lid = db.insert_listing({"url_hash": url_hash(url), "apply_url": url,
                                 "title": "Economics", "institution": "University",
                                 "source_url": url, "source": "feeds"})
        db.refresh_listing_facts(lid, {"deadline": "2027-01-03T00:00:00Z"})
        db.refresh_listing_facts(lid, {"deadline": "2027-01-04T00:00:00Z"})
        assert db.listing(lid)["previous_deadline"] == "2027-01-03T00:00:00Z"
        assert db.listing(lid)["deadline_changed_at"]
        db.add_alternate_source(lid, url)
        assert (
            not db.listing(lid)["alternate_sources"] or db.listing(lid)["alternate_sources"] == "[]"
        )
        db.add_alternate_source(lid, "https://example.org/a_b")
        assert db.listing_by_url("https://example.org/a_b")["id"] == lid
        assert db.listing_by_url("https://example.org/a%b") is None
        assert db.listing_by_url("https://example.org/aXb") is None
        for tag, body in [("etag", b"old"), (None, None)]:
            db.http_cache_put("key", url, etag=tag, last_modified=None,
                              body_hash=tag, status=200, body=body)
        assert db.http_cache_get("key")["body"] is None
        assert db.http_cache_get("key")["etag"] is None
    path = tmp_path / "example.ndjson"
    rows = [{"text": "first\u2028second\u0085third"}]
    state._write_lines(rows, path)
    assert state.read_journal(path) == rows
    assert publication_identity("https://inomics.com/job/old-1234567") == publication_identity(
        "https://inomics.com/job/new-1234567"
    )


def test_salary_period_and_range():
    assert parse_salary("€65,000 - €95,000 (including 13th month and double holiday pay)") == (
        65000, 95000, "EUR", None,
    )
    assert parse_salary("EUR 5,079.50 (14 times a year)")[3] is None
    assert parse_salary("Minimum: £38,000 maximum: £47,000 per year") == (
        38000, 47000, "GBP", "year",
    )


def test_model_requires_quotes_and_literal_destination():
    from predoc_pipeline.extract.evidence import grounded
    from predoc_pipeline.models import ExtractionResult

    quote = "Application deadline 15 January 2027."
    source = "https://example.edu/vacancy"
    raw = ExtractionResult(
        is_vacancy=True, confidence=0.9, deadline="2027-01-15", deadline_note=quote,
        min_degree="masters", degree_note="A masters degree is required.",
        salary_raw="EUR 9000", application_url="https://example.edu/apply",
    )
    result = grounded(raw, quote + " https://example.edu/apply-elsewhere", source)
    assert result.deadline == "2027-01-15"
    assert result.application_url is None
    assert result.salary_raw is result.min_degree is None
    assert grounded(raw, "Apply today", source).deadline is None
    assert grounded(raw, quote.replace("15", "25"), source).deadline is None


def test_rotating_provider_recovery_resets_failure_streak():
    from tools.audit_source_quality import recurring_degradation

    runs = [{"source_stats": {"board:a": {"status": status}}}
            for status in ("failed", "skipped", "partial", "failed", "successful", "failed")]
    assert recurring_degradation(runs) == {"board:a": 3}
    assert recurring_degradation(runs[1:]) == {}


def test_change_notifications_require_two_comparable_reviews_and_opt_in():
    from datetime import timedelta

    from predoc_pipeline.core.official_vacancy import reviewed_deadline_change
    from predoc_pipeline.publish.subscriptions import saved_deadlines
    from tests.core.test_official_vacancy_evidence_20261203 import evidence, observation

    now = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=2)
    old = evidence(content_sha256="a" * 64)
    old["verified_at"] = (now - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    old["facts"].update(start_date="2028-08-01",
                        deadline=(now + timedelta(days=6)).isoformat())
    new = {**old, "content_sha256": "b" * 64, "verified_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
           "facts": {**old["facts"], "deadline": (now + timedelta(days=3)).isoformat()}}
    assert reviewed_deadline_change(old, new)
    assert not reviewed_deadline_change(old, {**new, "content_sha256": old["content_sha256"]})
    assert not reviewed_deadline_change(old, {
        **new, "facts": {**new["facts"], "start_date": "2029-08-01"},
    })
    assert not reviewed_deadline_change(old, {**new, "identity": {
        **new["identity"], "requisition_id": "different",
    }})
    with Database(":memory:") as db:
        db.import_rows([observation(url_hash="a"*64, official_evidence=old)])
        db.apply_official_evidence(366, new)
        rows = [db.listing(366)]
        saved = ["a"*16]
        assert not saved_deadlines({}, rows, saved, set(), now)
        prefs = {"change_alerts": True}
        jobs = saved_deadlines(prefs, rows, saved, set(), now)
        assert len(jobs) == 1 and jobs[0]["key"].startswith("reminder:change:")
        with Database(":memory:") as cache:
            cache.import_rows([observation(url_hash="a"*64, official_evidence=old,
                                           last_seen_at="2030-01-01T00:00:00Z")])
            cache.import_rows(db.export_rows())
            assert saved_deadlines(prefs, [cache.listing(366)], saved, set(), now) == jobs
        later = now + timedelta(hours=1)
        review = {**new, "verified_at": later.strftime("%Y-%m-%dT%H:%M:%SZ")}
        db.apply_official_evidence(366, review)
        assert saved_deadlines(prefs, [db.listing(366)], saved, set(), later) == jobs
        assert not saved_deadlines(prefs, rows, [], set(), now)
        assert not saved_deadlines(prefs, rows, saved, {"a"*64}, now)
        assert not saved_deadlines(prefs, rows, saved, set(), now + timedelta(days=2))


def test_visa_quote_requires_consistent_polarity():
    from predoc_pipeline.extract.evidence import grounded
    from predoc_pipeline.models import ExtractionResult

    for note, claim, expected in (
        ("US citizenship is required.", "not_offered", "not_offered"),
        ("We are unable to sponsor visas.", "not_offered", "not_offered"),
        ("We can sponsor visas for the successful applicant.", "explicit", "explicit"),
        ("No visa sponsorship is available.", "not_offered", "not_offered"),
        ("Visa sponsorship is available with no restrictions.", "explicit", "explicit"),
        ("No visa sponsorship. We can sponsor visas.", "explicit", "unknown"),
        ("Visa sponsorship is available.", "explicit", "explicit"),
        ("Visa sponsorship is not available.", "explicit", "unknown"),
        ("Visa sponsorship is not available.", "not_offered", "not_offered"),
        ("Visa sponsorship available only in London.", "explicit", "unknown"),
        ("Visa sponsorship is available.", "not_offered", "unknown"),
    ):
        result = ExtractionResult(is_vacancy=True, confidence=0.9, visa_note=note,
                                  visa_sponsorship_status=claim)
        assert grounded(result, note, "https://example.edu").visa_sponsorship_status == expected


def test_board_location_disambiguates_durham_only_with_explicit_address():
    from predoc_pipeline.models import ExtractionResult
    from predoc_pipeline.pipeline import _merge_hints

    result = ExtractionResult(is_vacancy=True, confidence=0.9, city="Durham",
                              country="United Kingdom")
    hints = {"board": True, "country": "United States", "location": "Durham, NC, US, 27710"}
    assert _merge_hints(result, hints).country == "United States"
    for location in ("Durham", "Durham, UK", "Cambridge, MA, US, 02139"):
        assert _merge_hints(result, {**hints, "location": location}).country == "United Kingdom"


def test_replay_explicit_employer_address_on_equal_timestamp():
    from tests.core.test_official_vacancy_evidence_20261203 import observation

    row = observation(city="Durham", country="United Kingdom",
                      summary="Location: Durham, NC, US, 27710")
    with Database(":memory:") as db:
        db.import_rows([row])
        db.import_rows([{**row, "country": "United States"}])
        assert db.listing(366)["country"] == "United States"


def test_declared_feed_wins_over_anchor_and_malformed_links_are_ignored():
    from predoc_pipeline.ingest.discover import discover_in_html

    feeds = discover_in_html("""
        <a href="/feed#section">RSS</a>
        <a href="https://[bad/feed">broken</a>
        <link rel="alternate" type="application/rss+xml" href="javascript:feed">
        <link rel="notalternate" type="application/rss+xml" href="/other">
        <link rel="alternate" type="application/rss+xml; charset=utf-8"
              href="/feed" title="Vacancies">
        """, "https://example.edu/jobs")
    assert [(feed.url, feed.title) for feed in feeds] == [
        ("https://example.edu/feed", "Vacancies"),
    ]


def test_module_cli_initializes_and_lists_configured_sources(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    env = {**os.environ, "PYTHONPATH": str(root / "src"), "PYTHONUTF8": "1",
           "DB_PATH": str(tmp_path / "test.db")}

    def run(*args):
        return subprocess.run(
            [sys.executable, "-m", "predoc_pipeline", *args], cwd=tmp_path, env=env,
            capture_output=True, encoding="utf8", check=True, timeout=60,
        ).stdout

    assert "initialised database" in run("init")
    assert "listings=0" in run("stats")
    assert "duke_jobs" in run("sources", "list", "--config", str(root / "config/sources.toml"))
