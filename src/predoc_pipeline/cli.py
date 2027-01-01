"""Command-line interface.

Every command that touches the database or the network degrades gracefully:
missing credentials produce a clear error rather than a stack trace, and
``--dry-run`` is available wherever it makes sense so a maintainer can see what
would happen before spending a model call or sending a message.
"""

from __future__ import annotations

import faulthandler
import os
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

import typer

from .boards.config import load_preferences
from .core.db import Database
from .core.db import init as init_db
from .core.timeparse import format_ts
from .ingest.discover import discover_in_html
from .ingest.http import PoliteClient
from .ingest.sources import load_sources
from .logging_setup import configure as configure_logging
from .logging_setup import get_logger
from .routing import Router
from .settings import Settings

app = typer.Typer(
    name="predoc-pipeline",
    help="Discover academic and career opportunities and publish personalized alerts.",
    no_args_is_help=True,
)
sources_app = typer.Typer(help="Manage the source registry (config/sources.toml).")
app.add_typer(sources_app, name="sources")

log = get_logger(__name__)

_DEFAULT_PRIVATE_BATCH = Path("data/.private_delivery_batch.json")


def _settings() -> Settings:
    configure_logging()
    return Settings()


@app.command()
def run(
    dry_run: bool | None = typer.Option(
        None, help="Ingest and gate, but call no model and send nothing."
    ),
    only: str | None = typer.Option(
        None,
        help="Comma-separated collectors ('boards,feeds') or board sources ('cemfi,linkedin').",
    ),
    limit: int | None = typer.Option(None, help="Process at most this many ingested items."),
    sync_private: bool = typer.Option(
        False, "--sync-private/--no-private-sync",
        help="Also poll private Telegram updates (normally handled by telegram-sync).",
    ),
) -> None:
    """Run one full cycle: ingest, gate, extract, dedupe, publish."""
    from .pipeline import EXIT_FATAL, EXIT_OK
    from .pipeline import run as run_pipeline

    settings = _settings()
    if not Path(settings.sources_config).is_file():
        raise typer.BadParameter(
            f"Missing registry {settings.sources_config}. Run from a checkout or unpack "
            "the matching source distribution with its config directory."
        )
    only_set = {s.strip() for s in only.split(",")} if only else None
    # A run that freezes anywhere prints every thread's position before the
    # workflow's time limit ends it.
    dump_after = float(os.environ.get("PIPELINE_STALL_DUMP_SECONDS") or 0)
    if dump_after > 0:
        faulthandler.dump_traceback_later(dump_after)
    try:
        stats = run_pipeline(
            settings, only_sources=only_set, limit=limit,
            dry_run=settings.dry_run if dry_run is None else dry_run,
            sync_telegram=sync_private,
        )
    except Exception as exc:  # pragma: no cover - top-level safety net
        typer.secho(f"fatal: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(EXIT_FATAL) from exc

    typer.echo(
        f"ingested={stats.ingested} gated={stats.gated} extracted={stats.extracted} "
        f"duplicates={stats.duplicates} published={stats.published} errors={stats.errors} "
        f"llm_calls={stats.llm_calls} outcome={stats.outcome}"
    )
    faulthandler.cancel_dump_traceback_later()
    if getattr(stats, "stalled", False):
        # State is already saved. A normal exit would wait on the stuck thread.
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(EXIT_OK if stats.outcome in ("ok", "dry-run", "partial") else 1)
    raise typer.Exit(EXIT_OK if stats.outcome in ("ok", "dry-run", "partial") else 1)


@app.command()
def init() -> None:
    """Create the database and directory layout, without touching the network."""
    settings = _settings()
    init_db(settings.db_path)
    for path in (settings.state_path, settings.dashboard_json, settings.health_json):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(settings.sources_config).parent.mkdir(parents=True, exist_ok=True)
    typer.echo(f"initialised database at {settings.db_path}")


@app.command()
def stats() -> None:
    """Print database counts and the last few runs."""
    settings = _settings()
    init_db(settings.db_path)
    with Database(settings.db_path) as db:
        counts = db.counts()
        typer.echo("counts: " + " ".join(f"{k}={v}" for k, v in counts.items()))
        typer.echo("\nrecent runs:")
        for row in db.recent_runs(limit=10):
            typer.echo(
                f"  {row['started_at']}  outcome={row['outcome']:<14} "
                f"ingested={row['ingested']:<4} published={row['published']:<3} "
                f"errors={row['errors']}"
            )


@app.command()
def search(
    query: str = typer.Argument(..., help="Search query string (keyword, institution, or field)"),
    all_status: bool = typer.Option(False, "--all", help="Include closed/expired/pending listings"),
    limit: int = typer.Option(20, help="Maximum number of results to display"),
) -> None:
    """Search listings in the local database by title, institution, or summary."""
    settings = _settings()
    init_db(settings.db_path)
    with Database(settings.db_path) as db:
        results = db.search_listings(query, active_only=not all_status, limit=limit)
        if not results:
            typer.echo(f"No listings found matching '{query}'.")
            return
        typer.echo(f"Found {len(results)} listing(s) matching '{query}':\n")
        for r in results:
            status_tag = f"[{r['status']}] " if all_status else ""
            typer.echo(f"- {status_tag}{r['title']} @ {r['institution']}")
            typer.echo(f"  Apply: {r['apply_url']}")
            if r["deadline"]:
                typer.echo(f"  Deadline: {r['deadline']}")
            typer.echo("")


@app.command()
def dashboard() -> None:
    """Regenerate docs/data/*.json from the current database, without a run."""
    from . import state
    from .publish.feedback import FeedbackStore

    settings = _settings()
    init_db(settings.db_path)
    hidden = FeedbackStore.from_settings(settings).hidden
    router = Router(load_preferences(settings.preferences_config))
    with Database(settings.db_path) as db:
        state.restore_if_needed(db, settings.state_path, settings.seen_state_path)
        count = state.export_dashboard(db, settings.dashboard_json, hidden=hidden, router=router)
        state.export_feed(db, settings.feed_path, site_url=settings.site_url,
                          hidden=hidden, router=router)
    # health.json is left alone: it is the run history, rebuilt only by `run`.
    typer.echo(f"wrote {count} active listings to {settings.dashboard_json}")


@app.command("feedback-key")
def feedback_key() -> None:
    """Print a new key for FEEDBACK_ENCRYPTION_KEY (store it as a repository secret)."""
    from .publish.feedback import generate_key

    typer.echo(generate_key())


@app.command("broadcast-pending")
def broadcast_pending() -> None:
    """Broadcast unposted pending predoc positions directly to Telegram and update state."""
    from . import state
    from .pipeline import RunStats, _broadcast, _recover_pending, _verify_before_sending
    from .policy import Policy
    from .publish.feedback import FeedbackStore
    from .publish.telegram import TelegramClient

    settings = _settings()
    if not settings.telegram_configured:
        typer.secho(
            "Telegram credentials not configured; cannot broadcast.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(1)
    init_db(settings.db_path)
    prefs = load_preferences(settings.preferences_config)
    router = Router(prefs)
    feedback = FeedbackStore.from_settings(settings)
    with Database(settings.db_path) as db:
        state.restore_if_needed(db, settings.state_path, settings.seen_state_path)
        stats = RunStats(run_id="broadcast-manual")
        accepted = _recover_pending([], db, Policy(prefs), stats, feedback.hidden)
        accepted = _verify_before_sending(accepted, prefs, db, stats)
        typer.echo(f"Found {len(accepted)} pending position(s) eligible for broadcast.")

        if accepted:
            telegram = TelegramClient(bot_token=settings.telegram_bot_token)
            try:
                _broadcast(
                    accepted,
                    telegram,
                    settings,
                    db,
                    stats,
                    router=router,
                    feedback=feedback,
                    digest_page_size=prefs.telegram.digest_page_size,
                )
            finally:
                telegram.close()

        state.write_journal(db, settings.state_path)
        state.export_dashboard(
            db, settings.dashboard_json, hidden=feedback.hidden, router=router
        )
        state.export_feed(
            db,
            settings.feed_path,
            site_url=settings.site_url,
            hidden=feedback.hidden,
            router=router,
        )
        typer.echo(f"Broadcast completed: published={stats.published} errors={stats.errors}")


@app.command("telegram-reconcile")
def telegram_reconcile(
    listing_id: int = typer.Argument(..., help="ID of the uncertain listing"),
    message_id: int | None = typer.Option(
        None, "--message-id", help="Verified ID of the message in the destination chat"),
    confirmed_not_delivered: bool = typer.Option(
        False, "--confirmed-not-delivered",
        help="I checked the destination and confirmed no message was created"),
) -> None:
    """Reconcile an uncertain Telegram send after manually checking the chat.

    Never choose the 'not delivered' outcome merely because an API timed out.
    The verified outcome also applies to related uncertain listings connected
    through their application or source URLs.
    The recovered state is written to the tracked journal for the next run.
    """
    from . import state

    if (message_id is None) == (not confirmed_not_delivered):
        typer.secho(
            "Supply exactly one of --message-id or --confirmed-not-delivered",
            fg=typer.colors.RED, err=True,
        )
        raise typer.Exit(2)
    settings = _settings()
    init_db(settings.db_path)
    with Database(settings.db_path) as db:
        state.restore_if_needed(db, settings.state_path, settings.seen_state_path)
        try:
            db.resolve_telegram_delivery(
                listing_id, message_id=message_id,
                confirmed_not_delivered=confirmed_not_delivered,
            )
        except ValueError as exc:
            typer.secho(str(exc), fg=typer.colors.RED, err=True)
            raise typer.Exit(1) from exc
        state.write_journal(db, settings.state_path)
    typer.echo(
        f"Listing {listing_id} reconciled: "
        + (f"confirmed message {message_id}" if message_id is not None
           else "confirmed not delivered, pending retry")
    )


@app.command("telegram-phd-reconcile")
def telegram_phd_reconcile(
    listing_id: int = typer.Argument(..., help="ID of the uncertain PhD channel listing"),
    message_id: int | None = typer.Option(
        None, "--message-id", help="Confirmed message ID in the existing public channel"),
    confirmed_not_delivered: bool = typer.Option(
        False, "--confirmed-not-delivered",
        help="Operator verified the public channel did not accept this send"),
) -> None:
    """Manually resolve an ambiguous additive Economics PhD channel publication.

    This command never contacts Telegram, sends messages, or alters website/X
    publication. Inspect channel history independently before invoking it.
    """
    from . import state

    if (message_id is None) == (not confirmed_not_delivered):
        typer.secho(
            "Supply exactly one of --message-id or --confirmed-not-delivered",
            fg=typer.colors.RED, err=True,
        )
        raise typer.Exit(2)
    settings = _settings()
    init_db(settings.db_path)
    with Database(settings.db_path) as db:
        state.restore_if_needed(db, settings.state_path, settings.seen_state_path)
        try:
            db.resolve_phd_channel_delivery(
                listing_id, message_id=message_id,
                confirmed_not_delivered=confirmed_not_delivered,
            )
        except ValueError as exc:
            typer.secho(str(exc), fg=typer.colors.RED, err=True)
            raise typer.Exit(1) from exc
        state.write_journal(db, settings.state_path)
    typer.echo(
        f"PhD channel listing {listing_id} reconciled: "
        + (f"confirmed message {message_id}" if message_id is not None
           else "confirmed no delivery; eligible for a later guarded retry")
    )


@app.command("subscriber-plan")
def subscriber_plan(
    output: Annotated[
        Path, typer.Option("--output", help="Untracked per-run private delivery batch"),
    ] = _DEFAULT_PRIVATE_BATCH,
) -> None:
    """Reserve private alerts without sending (commit encrypted intents first)."""
    from .publish.private_delivery import plan_batch

    try:
        n = plan_batch(_settings(), path=output)
    except Exception as exc:
        typer.secho(f"private plan failed: {type(exc).__name__}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Reserved {n} private alerts for checkpointed delivery")


@app.command("subscriber-send")
def subscriber_send(
    input_path: Annotated[
        Path, typer.Option("--input", help="Batch created by subscriber-plan on this runner"),
    ] = _DEFAULT_PRIVATE_BATCH,
) -> None:
    """Send pre-committed private alerts only, retaining unknown outcomes."""
    from .publish.private_delivery import send_batch

    try:
        counts = send_batch(_settings(), path=input_path)
    except Exception as exc:
        typer.secho(f"private delivery failed: {type(exc).__name__}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(
        f"Private alerts: sent={counts['sent']} "
        f"uncertain={counts['uncertain']} failed={counts['failed']} "
        f"unsubscribed={counts['unsubscribed']} rejected={counts['rejected']} "
        f"deferred={counts['deferred']}"
    )
    if counts["uncertain"] or counts["failed"]:
        raise typer.Exit(1)



@app.command("subscriber-rotate-key")
def subscriber_rotate_key() -> None:
    """Re-encrypt active private state using keys from environment variables.

    Must be run on a trusted operator checkout while scheduled workers are
    paused. No key is accepted as a command argument or printed to logs.
    """
    import os

    from cryptography.fernet import Fernet

    from .publish.feedback import FeedbackStore, _write_atomic

    cfg = _settings()
    old_key = cfg.feedback_encryption_key.strip()
    new_key = os.environ.get("FEEDBACK_NEW_ENCRYPTION_KEY", "").strip()
    if not old_key or not new_key or old_key == new_key:
        typer.secho("Both distinct old/new Fernet environment keys are required.", err=True)
        raise typer.Exit(2)
    try:
        Fernet(new_key.encode("ascii"))
        store = FeedbackStore.from_settings(cfg)
        previous = store.store_path.read_bytes()
        if len(previous) > 16_000_000:
            raise ValueError("feedback file exceeds rotation budget")
        store.key = new_key
        store.mark_dirty()
        store.save()
        FeedbackStore(cfg.feedback_path, key=new_key)
    except (OSError, TypeError, ValueError) as exc:
        if "previous" in locals():
            _write_atomic(store.store_path, previous)
        typer.secho("Private state rotation failed; original state retained.", err=True)
        raise typer.Exit(1) from exc
    typer.echo(
        "Encrypted state re-keyed locally and verified. Checkpoint it, update "
        "the Actions secret, then resume the scheduled workers. Old Git "
        "snapshots remain decryptable with the old key."
    )


@app.command("subscriber-pending")
def subscriber_pending(
    show_ids: bool = typer.Option(
        False, "--show-ids",
        help="Show private chat IDs and full delivery keys on this trusted terminal"),
) -> None:
    """Inspect private delivery recovery backlog without sending any messages."""
    from collections import Counter

    from .publish.feedback import FeedbackStore

    cfg = _settings()
    if not cfg.feedback_encryption_key:
        typer.secho("FEEDBACK_ENCRYPTION_KEY is required.", fg=typer.colors.RED, err=True)
        raise typer.Exit(2)
    store = FeedbackStore.from_settings(cfg)
    pending = [
        (identifier, key, record)
        for identifier, member in sorted(store.subscribers.items())
        for key, record in member["deliveries"].items()
        if record["state"] in ("sending", "uncertain", "rejected")
    ]
    counts = Counter(record["state"] for _, _, record in pending)
    typer.echo(
        f"Unresolved private alerts: sending={counts['sending']} "
        f"uncertain={counts['uncertain']} rejected={counts['rejected']}"
    )
    if show_ids:
        typer.echo("Private identifiers below: do not paste this output into public logs.")
        for identifier, key, record in pending[:200]:
            typer.echo(f"chat={identifier} key={key} state={record['state']}")
        if len(pending) > 200:
            typer.echo(f"{len(pending) - 200} additional records omitted")


@app.command("subscriber-reconcile")
def subscriber_reconcile(
    chat_id: int = typer.Argument(..., help="Private subscriber Telegram chat ID"),
    delivery_key: str = typer.Argument(..., help="Full academic: or career: delivery key"),
    confirmed_sent: bool = typer.Option(
        False, "--confirmed-sent", help="I verified the message exists in the private chat"),
    confirmed_absent: bool = typer.Option(
        False, "--confirmed-not-delivered", help="I verified the message was not delivered"),
    message_id: int | None = typer.Option(
        None, "--message-id", help="Telegram message ID of verified private delivery"),
) -> None:
    """Manually resolve an ambiguous private delivery. Never guess after a timeout."""
    from .publish.feedback import FeedbackStore

    if confirmed_sent == confirmed_absent:
        typer.secho("Provide exactly one verified outcome.", fg=typer.colors.RED, err=True)
        raise typer.Exit(2)
    cfg = _settings()
    if not cfg.feedback_encryption_key:
        typer.secho("FEEDBACK_ENCRYPTION_KEY is required.", fg=typer.colors.RED, err=True)
        raise typer.Exit(2)
    store = FeedbackStore.from_settings(cfg)
    try:
        store.resolve_delivery(
            chat_id, delivery_key, confirmed_sent=confirmed_sent,
            confirmed_absent=confirmed_absent, message_id=message_id,
        )
    except ValueError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exc
    store.save()
    typer.echo("Verified private delivery outcome persisted in encrypted state.")


@app.command()
def vacuum() -> None:
    """Prune old dead-letter and seen-item rows, then VACUUM the database."""
    settings = _settings()
    init_db(settings.db_path)
    with Database(settings.db_path) as db:
        before = Path(settings.db_path).stat().st_size if Path(settings.db_path).exists() else 0
        db.prune()
        db.vacuum()
        after = Path(settings.db_path).stat().st_size if Path(settings.db_path).exists() else 0
    typer.echo(f"database: {before:,} -> {after:,} bytes")


@app.command()
def smoke() -> None:
    """Offline self-check: settings load, schema init, gate and dedupe sanity.

    Runs no network calls and needs no credentials. This is what CI runs on
    every push, and what a maintainer runs first when something looks wrong.
    """
    import json as _json

    from .core import gating
    from .core.dedupe import Deduplicator
    from .models import EXTRACTION_JSON_SCHEMA

    settings = Settings()
    typer.echo(f"settings ok (db_path={settings.db_path})")

    if "$ref" in _json.dumps(EXTRACTION_JSON_SCHEMA):
        raise RuntimeError("extraction schema must not use $ref")
    typer.echo("extraction schema ok (no $ref, JSON-serialisable)")

    real = gating.evaluate(
        "We are hiring a predoctoral research assistant in economics. "
        "Applications are invited. Closing date 1 March 2027."
    )
    phd = gating.evaluate(
        "Applications are invited for a PhD studentship in economics. "
        "The doctoral candidate will work on macro modelling. Deadline March."
    )
    if not real.passed or phd.passed:
        raise RuntimeError("gate sanity check failed")
    typer.echo("gate sanity ok (accepts predoc, rejects PhD studentship)")

    dedup = Deduplicator()
    dedup.add(1, text="a" * 200, institution="Test University", title="Predoc")
    if dedup.find(text="a" * 200, institution="Test University", title="Predoc") is None:
        raise RuntimeError("dedupe sanity check failed")
    typer.echo("dedupe sanity ok")

    with TemporaryDirectory() as directory:
        path = Path(directory) / "smoke.db"
        init_db(path)
        with Database(path) as db:
            db.set_meta("smoke", format_ts())
            if db.get_meta("smoke") is None:
                raise RuntimeError("database sanity check failed")
    typer.echo("database sanity ok")

    typer.secho("smoke check passed", fg=typer.colors.GREEN)


@app.command()
def eval(
    fixtures: str = typer.Option("tests/fixtures/golden.jsonl", help="Path to labelled examples."),
) -> None:
    """Score the deterministic gate against a labelled fixture set.

    Each fixture line is ``{"text": ..., "title": ..., "expect_pass": bool}``.
    A fixture may also declare ``"known_vacancy": true`` (plus optional
    ``"allow_phd"`` / ``"allow_postdoc"``) to be scored on the job-board path,
    which is how every board posting is evaluated in production. Without that
    key a fixture is scored on the strict feed/web path. An optional ``"url"``
    exercises the same URL-based rejection rules as production.

    Reports precision and recall for the gate alone -- the cheap, always-on
    layer. A mismatch or invalid fixture fails the command so CI catches
    regressions. The summary names the paths that were
    actually measured: the board path awards an unconditional role-term and
    hiring-intent score floor, so a fixture set that never exercises it cannot
    be quoted as a score for it.
    """
    import json as _json

    from .core import gating

    path = Path(fixtures)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        typer.secho(f"could not read fixtures at {path}: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exc

    tp = fp = tn = fn = 0
    paths: dict[str, dict[str, int]] = {}
    settings_used: dict[tuple[str, bool, bool], int] = {}
    for line_number, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            record = _json.loads(line)
            if not isinstance(record, dict):
                raise ValueError("expected a JSON object")
            if not isinstance(record.get("text"), str) or not record["text"].strip():
                raise ValueError("text must be a nonempty string")
            if not isinstance(record.get("title", ""), str):
                raise ValueError("title must be a string")
            if not isinstance(record.get("url", ""), str):
                raise ValueError("url must be a string")
            if "expect_pass" not in record:
                raise ValueError("expect_pass is required")
            for field in ("expect_pass", "known_vacancy", "allow_phd", "allow_postdoc"):
                if field in record and not isinstance(record[field], bool):
                    raise ValueError(f"{field} must be a JSON boolean")
        except ValueError as exc:
            typer.secho(
                f"invalid fixture at line {line_number}: {exc}", fg=typer.colors.RED, err=True,
            )
            raise typer.Exit(1) from exc
        known_vacancy = bool(record.get("known_vacancy", False))
        path_name = "board" if known_vacancy else "strict"
        counts = paths.setdefault(path_name, {"tp": 0, "fp": 0, "tn": 0, "fn": 0})
        # Production evaluates board items with allow_postdoc=True and
        # allow_phd=True (the shipped preferences set exclude_phd_positions =
        # false, so pipeline.py derives allow_phd=True from them), so the
        # board path defaults to that configuration. The strict path keeps the
        # reject-PhD/postdoc baseline the fixture set was written against; a
        # fixture can override either flag.
        allow_phd = bool(record.get("allow_phd", known_vacancy))
        allow_postdoc = bool(record.get("allow_postdoc", known_vacancy))
        key = (path_name, allow_phd, allow_postdoc)
        settings_used[key] = settings_used.get(key, 0) + 1
        result = gating.evaluate(
            record["text"],
            title=record.get("title", ""),
            url=record.get("url", ""),
            known_vacancy=known_vacancy,
            allow_phd=allow_phd,
            allow_postdoc=allow_postdoc,
        )
        expected = record["expect_pass"]
        if expected and result.passed:
            tp += 1
            counts["tp"] += 1
        elif expected and not result.passed:
            fn += 1
            counts["fn"] += 1
            typer.echo(f"FN reason={result.reason}: {record['text'][:80]!r}")
        elif not expected and result.passed:
            fp += 1
            counts["fp"] += 1
            typer.echo(f"FP score={result.score:.2f}: {record['text'][:80]!r}")
        else:
            tn += 1
            counts["tn"] += 1

    total = tp + fp + tn + fn
    if not total:
        typer.secho("no labelled fixtures were found", fg=typer.colors.RED, err=True)
        raise typer.Exit(1)
    precision = tp / (tp + fp) if (tp + fp) else float("nan")
    recall = tp / (tp + fn) if (tp + fn) else float("nan")
    typer.echo(
        f"\nn={total} tp={tp} fp={fp} tn={tn} fn={fn} "
        f"precision={precision:.3f} recall={recall:.3f}"
    )
    measured = ", ".join(f"{name}={sum(counts.values())}" for name, counts in sorted(paths.items()))
    typer.echo(f"paths measured: {measured}")
    for path_name, counts in sorted(paths.items()):
        positives = counts["tp"] + counts["fp"]
        expected_positives = counts["tp"] + counts["fn"]
        path_precision = counts["tp"] / positives if positives else float("nan")
        path_recall = counts["tp"] / expected_positives if expected_positives else float("nan")
        typer.echo(
            f"  {path_name}: n={sum(counts.values())} "
            f"tp={counts['tp']} fp={counts['fp']} tn={counts['tn']} fn={counts['fn']} "
            f"precision={path_precision:.3f} recall={path_recall:.3f}"
        )
    for (path_name, allow_phd, allow_postdoc), count in sorted(settings_used.items()):
        typer.echo(
            f"  {path_name}: allow_phd={allow_phd} allow_postdoc={allow_postdoc} "
            f"({count} fixture(s))"
        )
    if "board" not in paths:
        typer.secho(
            "no board-path fixtures: the job-board gate (known_vacancy) was NOT measured, "
            "so these numbers do not describe board postings.",
            fg=typer.colors.YELLOW,
        )
    if fp or fn:
        typer.secho(
            f"{fp + fn} fixture(s) did not match the expected gate result",
            fg=typer.colors.RED, err=True,
        )
        raise typer.Exit(1)


@app.command("telegram-sync")
def telegram_sync_cmd() -> None:
    """Answer /positions etc. and save your ✅ ❌ 📝 button taps (run every 30 min)."""
    from .publish.bot import telegram_sync
    from .publish.telegram import TelegramError

    settings = _settings()
    for secret_name, configured in (
        ("TELEGRAM_BOT_TOKEN", settings.telegram_bot_token),
        ("FEEDBACK_ENCRYPTION_KEY", settings.feedback_encryption_key),
    ):
        if not configured:
            typer.secho(
                f"{secret_name} is required for private Telegram sync.",
                fg=typer.colors.RED, err=True,
            )
            raise typer.Exit(1)
    try:
        summary = telegram_sync(settings)
    except TelegramError as exc:
        typer.secho(f"Telegram sync failed due to error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exc
    typer.echo(
        f"answered {summary['commands']} command(s), saved {summary['taps']} button tap(s), "
        f"ignored {summary['ignored']} message(s) from other people"
    )
    if summary.get("failed", 0):
        # The inbox cursor was deliberately not advanced past retryable errors.
        # A zero exit code here would let the workflow commit and publish as if
        # every Telegram update had been processed successfully.
        typer.secho(
            f"Telegram inbox incomplete: {summary['failed']} deferred operation(s).",
            fg=typer.colors.RED, err=True,
        )
        raise typer.Exit(1)


@app.command("telegram-chat-id")
def telegram_chat_id() -> None:
    """Print your chat id. First open your bot in Telegram and send it any message."""
    from .publish.telegram import TelegramClient, TelegramError

    settings = _settings()
    if not settings.telegram_bot_token:
        typer.secho("Set TELEGRAM_BOT_TOKEN first.", fg=typer.colors.RED)
        raise typer.Exit(1)
    try:
        with TelegramClient(bot_token=settings.telegram_bot_token) as client:
            updates = client.call("getUpdates", {"timeout": 0}) or []
    except TelegramError as exc:
        typer.secho(f"Telegram error: {exc}", fg=typer.colors.RED)
        raise typer.Exit(1) from exc
    chats: dict[str, str] = {}
    for update in updates:
        message = update.get("message") or update.get("channel_post") or {}
        chat = message.get("chat") or {}
        if chat.get("id") is not None:
            name = chat.get("title") or chat.get("username") or chat.get("first_name") or ""
            chats[str(chat["id"])] = f"{chat.get('type', '')} {name}".strip()
    if not chats:
        typer.echo("No messages yet. Open your bot in Telegram, press Start, send 'hi', "
                   "then run this again.")
        raise typer.Exit(1)
    for chat_id, label in chats.items():
        typer.echo(f"TELEGRAM_PUBLIC_CHANNEL_ID={chat_id}    ({label})")


@app.command("test-telegram")
def test_telegram() -> None:
    """Send one test message to TELEGRAM_PUBLIC_CHANNEL_ID."""
    from .publish.telegram import TelegramClient, TelegramError

    settings = _settings()
    if not settings.telegram_configured:
        typer.secho("Set TELEGRAM_BOT_TOKEN and TELEGRAM_PUBLIC_CHANNEL_ID first.",
                    fg=typer.colors.RED)
        raise typer.Exit(1)
    try:
        with TelegramClient(bot_token=settings.telegram_bot_token) as client:
            client.send_message(
                chat_id=settings.telegram_public_channel_id,
                html="\U0001f44b <b>Predoc bot</b> is connected. New predoc / RA openings "
                     "will arrive here. Send /positions to see the current list.",
            )
    except TelegramError as exc:
        typer.secho(f"failed: {exc}", fg=typer.colors.RED)
        raise typer.Exit(1) from exc
    typer.echo("sent")


@app.command("test-x")
def test_x() -> None:
    """Send one test tweet to your configured X/Twitter account."""
    from .publish.x import XClient, XError

    settings = _settings()
    if not settings.x_broadcast_configured:
        typer.secho(
            "X credentials not configured. Please set X_CONSUMER_KEY, X_CONSUMER_SECRET, "
            "X_ACCESS_TOKEN, and X_ACCESS_TOKEN_SECRET in your environment or .env.",
            fg=typer.colors.RED,
        )
        raise typer.Exit(1)

    client = XClient.from_settings(settings)
    test_text = (
        "🎓 Predoc Pipeline connected.\n\n"
        "Automated monitoring for predoctoral and research assistant positions in economics.\n\n"
        "#EconTwitter #Predoc"
    )
    try:
        tweet_id = client.post_tweet(test_text)
        typer.secho(f"Successfully posted test tweet! ID: {tweet_id}", fg=typer.colors.GREEN)
        typer.echo(f"View at: https://x.com/i/status/{tweet_id}")
    except XError as exc:
        typer.secho(f"X API error: {exc}", fg=typer.colors.RED)
        raise typer.Exit(1) from exc


@app.command("search-x")
def search_x(
    query: str = typer.Argument(
        'from:econ_RA OR "predoc" OR "pre-doc"',
        help="Search query or account filter.",
    ),
    limit: int = typer.Option(10, help="Maximum number of results to display."),
) -> None:
    """Live search X/Twitter for predoc postings using X API v2 or Xquik."""
    import os

    from .ingest.collectors import collect_x_api, collect_xquik

    settings = _settings()
    settings.twitter_search_queries = [query]
    settings.max_items_per_source = limit

    if settings.x_bearer_token or os.environ.get("X_BEARER_TOKEN"):
        typer.echo(f"Querying Official X API v2 with query: {query}")
        items, stats = collect_x_api(settings)
    elif settings.xquik_api_key or os.environ.get("XQUIK_API_KEY"):
        typer.echo(f"Querying Xquik Platform API with query: {query}")
        items, stats = collect_xquik(settings)
    else:
        typer.secho(
            "No X search credentials configured. Set X_BEARER_TOKEN (for official X API v2) "
            "or XQUIK_API_KEY (for Xquik) in your environment or .env file.",
            fg=typer.colors.RED,
        )
        raise typer.Exit(1)

    for stat in stats:
        if stat.errors:
            typer.secho(f"Errors: {', '.join(stat.messages)}", fg=typer.colors.RED)
    if not items:
        typer.echo("No matching tweets found.")
        return

    typer.secho(f"Found {len(items)} tweets:\n", fg=typer.colors.GREEN)
    for i, it in enumerate(items, 1):
        typer.echo(f"[{i}] {it.source}")
        typer.echo(f"    URL: {it.source_url}")
        typer.echo(f"    Text: {it.title}")
        if it.hints.get("urls"):
            typer.echo(f"    Extracted links: {', '.join(it.hints['urls'])}")
        typer.echo("-" * 60)


@sources_app.command("list")
def sources_list(config: str = typer.Option("config/sources.toml")) -> None:
    """Show every source and whether it is switched on."""
    from .boards.config import load_board_sources

    for board in load_board_sources(config):
        state_ = "on " if board.enabled else "off"
        typer.echo(f"{state_}  board   {board.name:<30} {board.type:<10} {board.group}")
    for source in load_sources(config):
        state_ = "on " if source.enabled else "off"
        typer.echo(f"{state_}  {source.kind:<7} {source.name:<30}")


@sources_app.command("verify")
def sources_verify(
    config: str = typer.Option("config/sources.toml"),
    timeout: float = typer.Option(20.0),
) -> None:
    """Probe board, feed and portal discovery through production collectors.

    Disabled entries are reported separately. This checks board discovery,
    not vacancy eligibility or every posting's detail/application destination.
    """
    settings = Settings()
    sources = load_sources(config)
    from .boards.collector import verify_boards
    from .boards.config import load_board_sources
    from .ingest.collectors import collect_feeds, collect_portals

    boards = load_board_sources(config)
    if not sources and not boards:
        typer.secho(f"no sources found in {config}", fg=typer.colors.YELLOW)
        raise typer.Exit(1)

    prefs = load_preferences(settings.preferences_config)
    prefs.http.timeout = timeout
    prefs.http.source_timeout = timeout
    board_stats = verify_boards(config, prefs)
    ok = 0
    failed = 0
    for board in boards:
        if not board.enabled:
            typer.echo(f"skip     {board.name} (disabled)")
            continue
        stat = board_stats[board.name]
        if stat.get("skipped"):
            typer.echo(f"SKIPPED  {board.name}")
            failed += 1
        elif not stat.get("ok") or stat.get("errors"):
            stage = stat.get('failure_stage') or 'discovery'
            label = 'PARTIAL' if stat.get('items') else 'FAIL'
            typer.echo(f"{label:<8} {board.name} (adapter {stage} failed; "
                       f"{stat.get('items', 0)} postings discovered)")
            failed += 1
        elif not stat.get("items"):
            expected = stat.get("may_be_empty", False)
            detail = 'seasonal empty allowed' if expected else 'unexpected empty discovery'
            typer.echo(f"{'EMPTY' if expected else 'CHECK':<8} {board.name} "
                       f"({detail})")
            ok += int(expected)
            failed += int(not expected)
        else:
            typer.echo(f"OK       {board.name} {stat['items']} discovered postings")
            ok += 1
    with PoliteClient(
        user_agent=settings.http_user_agent,
        timeout=timeout,
        respect_robots=settings.respect_robots_txt,
    ) as client:
        for source in sources:
            if not source.enabled:
                typer.echo(f"skip     {source.name} (disabled)")
                continue
            mark = "verified" if source.verified else "UNVERIFIED"
            collector = collect_feeds if source.kind == 'feed' else collect_portals
            _, outcomes = collector([source], client, max_items=settings.max_items_per_source)
            outcome = outcomes[0]
            if outcome.errors:
                failed += 1
                label = 'PARTIAL' if outcome.items else 'FAIL'
                typer.echo(f"{label:<8} {source.name} {outcome.errors} collector errors [{mark}]")
            elif outcome.items:
                ok += 1
                typer.secho(
                    f"OK       {source.name:<28} {outcome.items} discovered postings [{mark}]",
                    fg=typer.colors.GREEN,
                )
            else:
                failed += 1
                typer.secho(
                    f"CHECK    {source.name:<28} no postings discovered [{mark}]",
                    fg=typer.colors.RED,
                )
            time.sleep(0.2)
    enabled = sum(s.enabled for s in sources) + sum(b.enabled for b in boards)
    typer.echo(f"\n{ok}/{enabled} enabled sources passed; {failed} require attention")
    if not enabled or failed:
        raise typer.Exit(1)


@sources_app.command("discover")
def sources_discover(
    url: str = typer.Argument(..., help="A site or section page to inspect."),
) -> None:
    """Find feeds a page advertises, as a starting point for sources.toml."""
    settings = Settings()
    with PoliteClient(user_agent=settings.http_user_agent) as client:
        result = client.get(url, use_cache=False)
    if not result.ok:
        typer.secho(f"could not fetch {url}: {result.error or result.status}", fg=typer.colors.RED)
        raise typer.Exit(1)
    feeds = discover_in_html(result.text, url)
    if not feeds:
        typer.echo("no feeds found via <link rel=alternate> or anchor text")
        raise typer.Exit(1)
    for feed in feeds:
        label = f" ({feed.title})" if feed.title else ""
        typer.echo(f"[{feed.method:<12}] {feed.url}{label}")


def main() -> None:  # pragma: no cover - thin entry point
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
