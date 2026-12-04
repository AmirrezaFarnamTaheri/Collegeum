"""Employer corrections prove the vacancy before retaining an existing receipt."""
from __future__ import annotations

import json
from unittest.mock import Mock

from predoc_pipeline.core.db import Database, init
from predoc_pipeline.core.dedupe import Deduplicator
from predoc_pipeline.core.timeparse import format_ts
from predoc_pipeline.core.urls import url_hash
from predoc_pipeline.models import ExtractionResult, RawItem
from predoc_pipeline.pipeline import RunStats, _process
from predoc_pipeline.settings import Settings

DISCOVERY = "https://www.academics.com/jobs/predoctoral-economics-1234567"
OTHER_DISCOVERY = "https://www.academics.com/jobs/predoctoral-economics-7654321"
OFFICIAL = "https://tu-dresden.de/jobs/w26-278"
SHARED_PROGRAMME = "https://tu-dresden.de/jobs/economics"
EMPLOYER = "Technical University of Dresden"


def candidate(url=DISCOVERY, title="Predoctoral Fellow in Economics 2027", official=None):
    hints = {"board": "test"}
    if official:
        hints["official_evidence"] = official
    return RawItem(
        source="board:test", source_url=url, title=title,
        text="We are hiring a paid predoctoral economics research fellow using Stata.",
        hints=hints,
    )


def extraction(item, apply_url):
    return ExtractionResult(
        is_vacancy=True, title=item.title, institution=EMPLOYER, country="Germany",
        application_url=apply_url, confidence=0.99,
        summary="Paid applied microeconomics research using Stata.",
    )


def evidence(discovery=DISCOVERY, official_url=OFFICIAL, note="Master's degree required."):
    return {
        "schema_version": 1, "status": "verified", "evidence_class": "official_employer",
        "method": "linked_advert", "verified_at": format_ts(), "source_url": official_url,
        "identity": {"employer_domain": "tu-dresden.de", "discovery_url": discovery,
                     "title": "Predoctoral Fellow in Economics",
                     "match_basis": "employer_and_title"},
        "facts": {"apply_url": official_url, "min_degree": "masters", "degree_note": note},
    }


def process(db, item, result):
    extractor = Mock()
    extractor.extract.return_value = result
    stats = RunStats()
    listing = _process(
        item, db=db, extractor=extractor, deduper=Deduplicator(),
        settings=Settings(_env_file=None, confidence_threshold=0.5), stats=stats,
    )
    return listing, stats


def test_shared_programme_cannot_apply_new_cohort_facts_to_old_receipt(tmp_path):
    path = tmp_path / "state.db"
    init(path)
    with Database(path) as db:
        old = candidate()
        listing, _ = process(db, old, extraction(old, SHARED_PROGRAMME))
        listing_id = listing.__dict__["_listing_id"]
        db.mark_published(listing_id, 123, x_post_id="456")
        before = dict(db.listing(listing_id))
        proof = evidence(OTHER_DISCOVERY, SHARED_PROGRAMME, "Only for the different 2028 cohort.")
        incoming = candidate(OTHER_DISCOVERY, "Predoctoral Fellow in Economics 2028", proof)
        result, stats = process(db, incoming, extraction(incoming, SHARED_PROGRAMME))
        after = dict(db.listing(listing_id))

        assert result is None
        assert after == before, "A different cohort must not mutate any old listing fact or receipt"
        assert db.counts()["listings"] == 1
        assert stats.refreshed == 0
        assert stats.gate_reasons.get("official-identity-conflict") == 1
        seen = db.seen(url_hash(OTHER_DISCOVERY))
        assert seen["decision"] == "rejected"
        assert seen["reason"] == "official-identity-conflict"
        assert seen["listing_id"] is None, "Rejected cohort cannot inherit an old receipt"


def test_stable_discovery_vacancy_enriches_without_replacing_identity_or_receipts(tmp_path):
    path = tmp_path / "state.db"
    init(path)
    with Database(path) as db:
        old = candidate()
        listing, _ = process(db, old, extraction(old, DISCOVERY))
        listing_id = listing.__dict__["_listing_id"]
        db.mark_published(listing_id, 123, x_post_id="456")
        before = dict(db.listing(listing_id))
        proof = evidence()
        incoming = candidate(official=proof)
        result, stats = process(db, incoming, extraction(incoming, DISCOVERY))
        after = dict(db.listing(listing_id))

        assert result is None
        assert stats.refreshed >= 1
        assert db.counts()["listings"] == 1
        assert after["apply_url"] == OFFICIAL
        assert after["min_degree"] == "masters"
        assert after["degree_note"] == proof["facts"]["degree_note"]
        assert json.loads(after["official_evidence"]) == proof
        for field in ("id", "url_hash", "source", "source_url", "first_seen_at", "status",
                      "published_at", "telegram_message_id", "x_post_id",
                      "telegram_delivery_revision", "telegram_delivery_state_revision"):
            assert after[field] == before[field], field
        assert db.listing_by_url(DISCOVERY)["id"] == listing_id
        assert db.listing_by_url(OFFICIAL)["id"] == listing_id


def test_new_listing_persists_official_proof_and_facts_through_production_path(tmp_path):
    path = tmp_path / "state.db"
    init(path)
    proof = evidence()
    item = candidate(official=proof)
    with Database(path) as db:
        listing, stats = process(db, item, extraction(item, DISCOVERY))
        assert listing is not None
        saved = db.listing(listing.__dict__["_listing_id"])
        assert json.loads(saved["official_evidence"]) == proof
        assert saved["apply_url"] == OFFICIAL
        assert saved["source_url"] == DISCOVERY
        assert saved["min_degree"] == "masters"
        assert saved["degree_note"] == proof["facts"]["degree_note"]
        assert saved["telegram_message_id"] is None
        assert stats.duplicates == 0
