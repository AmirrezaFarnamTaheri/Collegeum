"""A stalled extraction batch is abandoned instead of freezing the run."""

from __future__ import annotations

import threading

from predoc_pipeline import pipeline


def test_stalled_batch_is_abandoned(monkeypatch):
    monkeypatch.setattr(pipeline, "EXTRACTION_BATCH_SECONDS", 0.2)
    stats = pipeline.RunStats()
    release = threading.Event()
    try:
        with pipeline._extraction_pool(2, stats) as pool:
            futures = [pool.submit(lambda: "done"), pool.submit(release.wait, 30)]
            finished = [f.result() for f in pipeline._finished_in_time(futures, stats)]
        assert not release.is_set()  # leaving the pool did not wait for the worker
    finally:
        release.set()
    assert finished == ["done"]
    assert stats.stalled and stats.outcome == "partial" and stats.errors == 1


def test_healthy_batch_is_untouched():
    stats = pipeline.RunStats()
    with pipeline._extraction_pool(1, stats) as pool:
        futures = [pool.submit(lambda: 1)]
        assert [f.result() for f in pipeline._finished_in_time(futures, stats)] == [1]
    assert not stats.stalled and stats.outcome == "ok"
