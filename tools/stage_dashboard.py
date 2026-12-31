"""Produce separate cacheable Pages assets and a lightweight health view."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path


def compact_health(data: dict) -> dict:
    run = (data.get("runs") or [{}])[0]
    latest = data.get("last_run") or {}
    fields = ("generated_at", "status", "source_summary", "component_snapshots")
    summary = {k: data[k] for k in fields if k in data}
    summary["last_run"] = {k: latest.get(k) for k in ("outcome", "errors")}
    summary["runs"] = [{k: run.get(k) for k in ("finished_at", "outcome")}]
    if "failed" not in (summary.get("source_summary") or {}):
        summary["runs"][0]["source_stats"] = run.get("source_stats", {})
    summary["sources"] = {
        name: {
            k: source.get(k)
            for k in ("status", "last_successful_at", "last_attempt_at", "messages")
        }
        for name, source in data.get("sources", {}).items()
        if not run.get("source_stats") or name in run["source_stats"]
    }
    return summary


def stage(root: Path) -> None:
    index = root / "index.html"
    html = index.read_text("utf8")
    if html.count("<script>") != 2 or html.count("<style>") != 1:
        raise ValueError("Check dashboard script and style boundaries before staging")
    health = root / "data/health.json"
    payload = compact_health(json.loads(health.read_text("utf8")))
    (root / "data/status.json").write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf8"
    )
    for tag, extension in (("style", "css"), ("script", "js")):
        before, _, tail = html.rpartition(f"<{tag}>")
        body, end, after = tail.partition(f"</{tag}>")
        if not end or not body.strip():
            raise ValueError(f"Missing {tag} content")
        if tag == "script":
            if body.count("fetch('data/health.json'") != 1:
                raise ValueError("Dashboard health request changed")
            body = body.replace("fetch('data/health.json'", "fetch('data/status.json'")
        digest = hashlib.sha256(body.encode()).hexdigest()[:16]
        name = f"dashboard-{digest}.{extension}"
        (root / name).write_bytes(body.encode())
        link = (
            f'<script src="{name}"></script>'
            if tag == "script"
            else f'<link rel="stylesheet" href="{name}">'
        )
        html = before + link + after
    index.write_text(html, encoding="utf8")


if __name__ == "__main__":
    stage(Path(sys.argv[1]))
