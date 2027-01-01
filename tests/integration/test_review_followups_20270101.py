"""Regression tests for the CodeRabbit findings on PR #276."""

import asyncio
import csv
import json
from pathlib import Path

import httpx
import pytest

from predoc_pipeline.boards.http import FetchError, HttpClient
from predoc_pipeline.core.health import public_failure
from predoc_pipeline.core.urls import provider_vacancy_identity
from tools import review_snapshot


def test_transport_failures_stay_classifiable():
    def refuse(request):
        raise httpx.ConnectError("[Errno 111] Connection refused", request=request)

    async def fetch():
        async with HttpClient(max_retries=0, default_min_interval=0,
                              transport=httpx.MockTransport(refuse)) as client:
            await client.request("GET", "https://example.edu/jobs")

    with pytest.raises(FetchError) as failure:
        asyncio.run(fetch())
    assert public_failure(failure.value) == "All connection attempts failed"


def test_greenhouse_identity_survives_anchors_and_escaping():
    plain = provider_vacancy_identity("https://boards.greenhouse.io/fiprep/jobs/42")
    assert plain == "greenhouse:fiprep:42"
    for url in ("https://boards.greenhouse.io/%66iprep/jobs/42",
                "https://boards.greenhouse.io/fiprep/jobs/42#app"):
        assert provider_vacancy_identity(url) == plain
    for url in ("https://boards.greenhouse.io/fiprep/jobs/42#/jobs/43",
                "https://boards.greenhouse.io/fiprep%2Fjobs%2F42"):
        assert provider_vacancy_identity(url) is None


def test_snapshot_drops_a_deferral_resolved_by_a_later_read(tmp_path, monkeypatch):
    def row(ident, verified):
        return {"id": ident, "status": "pending", "closed_at": "", "published_at": "",
                "first_seen_at": "2026-12-01T00:00:00+00:00",
                "deferred_at": "2026-12-10T00:00:00+00:00",
                "deferred_reason": "unconfirmed_404", "last_verified_at": verified}

    (tmp_path / "docs/data").mkdir(parents=True)
    (tmp_path / "data").mkdir()
    (tmp_path / "config").mkdir()
    (tmp_path / "docs/data/health.json").write_text(json.dumps({
        "generated_at": "2026-12-31T00:00:00+00:00", "source_summary": {}, "sources": {},
        "runs": [{"started_at": "2026-12-30T00:00:00+00:00", "outcome": "ok"}],
    }), "utf-8")
    (tmp_path / "docs/data/listings.json").write_text('{"listings": []}', "utf-8")
    (tmp_path / "data/seen.ndjson").write_text("", "utf-8")
    (tmp_path / "data/listings.ndjson").write_text("".join(
        json.dumps(item) + "\n" for item in (
            row("resolved", "2026-12-20T00:00:00+00:00"),
            row("held", "2026-12-05T00:00:00+00:00"),
        )
    ), "utf-8")
    source = Path(__file__).resolve().parents[2] / "config/preferences.toml"
    (tmp_path / "config/preferences.toml").write_bytes(source.read_bytes())
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(review_snapshot, "OUTPUT", tmp_path / "out")

    review_snapshot.main()

    with (tmp_path / "out/pending.csv").open(encoding="utf-8-sig", newline="") as handle:
        actions = {r["id"]: r["next_action"] for r in csv.DictReader(handle)}
    assert actions["held"] == "Recheck the original advert after the hold"
    assert actions["resolved"] == "Check source policy and verify the advert"
