"""SQLite storage. Stdlib only.

Design notes that matter operationally:

* The connection runs in real autocommit mode (`isolation_level=None`) and
  every multi-statement write goes through `transaction()`, which issues an
  explicit `BEGIN IMMEDIATE`. Python's default `isolation_level=""` starts
  transactions implicitly before DML only, which makes it genuinely hard to
  reason about what is atomic.

* Timestamps are `YYYY-MM-DDTHH:MM:SSZ`, always UTC. Comparisons against
  "N days ago" use `strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)` so the operands
  share a format. Comparing an offset-bearing ISO string against SQLite's
  `datetime('now')` (space separator, no offset) only appears to work.

* `checkpoint()` runs `PRAGMA wal_checkpoint(TRUNCATE)` before the workflow
  commits the database file. Without it the newest transactions may still live
  in `-wal`, and a job that commits only `predocs.db` silently ships a
  database missing its most recent writes.

* `seen_items` is the pre-extraction gate. A source URL we have already
  judged never reaches the model again, which is what keeps daily LLM usage
  proportional to *new* postings rather than to feed size.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from .health import source_status
from .timeparse import format_ts
from .urls import is_linkedin_provider_url, provider_vacancy_identity, publication_identity

_log = logging.getLogger(__name__)

__all__ = [
    "SCHEMA_VERSION",
    "connect",
    "init",
    "transaction",
    "now",
    "since",
    "Database",
]

SCHEMA_VERSION = 13

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS listings (
  id                        INTEGER PRIMARY KEY AUTOINCREMENT,
  url_hash                  TEXT    NOT NULL UNIQUE,
  apply_url                 TEXT    NOT NULL,
  source_url                TEXT    NOT NULL,
  source                    TEXT    NOT NULL DEFAULT '',
  title                     TEXT    NOT NULL,
  institution               TEXT    NOT NULL,
  principal_investigator    TEXT,
  country                   TEXT    NOT NULL DEFAULT '',
  city                      TEXT,
  is_remote                 INTEGER NOT NULL DEFAULT 0,
  duration_years            REAL,
  deadline                  TEXT,
  previous_deadline         TEXT,
  deadline_changed_at       TEXT,
  confirmed_change_at       TEXT,
  x_last_attempt_at         TEXT,
  x_retry_after             INTEGER,
  x_retry_state             TEXT,
  disciplines               TEXT    NOT NULL DEFAULT '[]',
  visa_sponsorship_status   TEXT    NOT NULL DEFAULT 'unknown',
  summary                   TEXT    NOT NULL DEFAULT '',
  language                  TEXT    NOT NULL DEFAULT 'en',
  model_confidence          REAL    NOT NULL DEFAULT 0,
  rule_score                REAL    NOT NULL DEFAULT 0,
  confidence                REAL    NOT NULL DEFAULT 0,
  signature                 BLOB,
  alternate_sources         TEXT    NOT NULL DEFAULT '[]',
  telegram_message_id       INTEGER,
  telegram_delivery_state    TEXT NOT NULL DEFAULT 'not_attempted',
  telegram_delivery_state_revision INTEGER NOT NULL DEFAULT 0,
  telegram_delivery_revision INTEGER NOT NULL DEFAULT 0
    CHECK(typeof(telegram_delivery_revision) = 'integer' AND telegram_delivery_revision >= 0),
  x_post_id                 TEXT,
  status                    TEXT    NOT NULL DEFAULT 'pending',
  first_seen_at             TEXT    NOT NULL,
  last_seen_at              TEXT    NOT NULL,
  published_at              TEXT,
  expired_at                TEXT,
  deadline_note             TEXT,
  visa_note                 TEXT,
  closed_reason             TEXT,
  closed_at                 TEXT,
  last_checked_at           TEXT,
  last_verified_at          TEXT,
  deferred_reason           TEXT,
  deferred_at               TEXT,
  missing_404_at            TEXT,
  missing_404_observations  INTEGER NOT NULL DEFAULT 0,
  department                TEXT,
  fields                    TEXT,
  salary_min                REAL,
  salary_max                REAL,
  salary_currency           TEXT,
  salary_period             TEXT,
  salary_raw                TEXT,
  tools_required            TEXT    NOT NULL DEFAULT '[]',
  tools_preferred           TEXT    NOT NULL DEFAULT '[]',
  min_degree                TEXT,
  degree_note               TEXT,
  start_term                TEXT,
  start_date                TEXT
);
CREATE INDEX IF NOT EXISTS ix_listings_status     ON listings(status);
CREATE INDEX IF NOT EXISTS ix_listings_deadline   ON listings(deadline);
CREATE INDEX IF NOT EXISTS ix_listings_seen       ON listings(first_seen_at);
CREATE INDEX IF NOT EXISTS ix_listings_inst       ON listings(institution);
CREATE INDEX IF NOT EXISTS ix_listings_apply_url  ON listings(apply_url);
CREATE INDEX IF NOT EXISTS ix_listings_source_url ON listings(source_url);
CREATE INDEX IF NOT EXISTS ix_listings_active     ON listings(first_seen_at DESC)
  WHERE status='published' AND expired_at IS NULL AND closed_at IS NULL;
CREATE INDEX IF NOT EXISTS ix_listings_identity   ON listings(
  LOWER(TRIM(institution)), LOWER(TRIM(title))
) WHERE status='published' AND closed_at IS NULL;
CREATE INDEX IF NOT EXISTS ix_listings_pending    ON listings(id)
  WHERE status IN ('pending', 'unpublished') AND closed_at IS NULL AND expired_at IS NULL;

-- Every source URL we have ever formed an opinion about, and what that
-- opinion was. Consulted before any network or model spend.
CREATE TABLE IF NOT EXISTS seen_items (
  url_hash      TEXT PRIMARY KEY,
  source        TEXT NOT NULL DEFAULT '',
  decision      TEXT NOT NULL,          -- gated | rejected | duplicate | published | error
  reason        TEXT NOT NULL DEFAULT '',
  content_hash  TEXT NOT NULL DEFAULT '',
  listing_id    INTEGER,
  first_seen_at TEXT NOT NULL,
  last_seen_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_seen_decision ON seen_items(decision);

-- Conditional-GET bookkeeping so unchanged feeds cost one 304 per day.
CREATE TABLE IF NOT EXISTS http_cache (
  url_hash      TEXT PRIMARY KEY,
  url           TEXT NOT NULL,
  etag          TEXT,
  last_modified TEXT,
  body_hash     TEXT,
  body          BLOB,
  fetched_at    TEXT NOT NULL,
  status        INTEGER NOT NULL DEFAULT 0
);

-- Local accounting against the model provider's daily quota.
CREATE TABLE IF NOT EXISTS llm_usage (
  day      TEXT PRIMARY KEY,           -- provider quota day, YYYY-MM-DD
  requests INTEGER NOT NULL DEFAULT 0,
  tokens   INTEGER NOT NULL DEFAULT 0,
  errors   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS dlq (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id     TEXT NOT NULL DEFAULT '',
  stage      TEXT NOT NULL DEFAULT '',
  source     TEXT NOT NULL DEFAULT '',
  source_url TEXT NOT NULL DEFAULT '',
  payload    TEXT NOT NULL DEFAULT '',
  error      TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_dlq_created ON dlq(created_at);

CREATE TABLE IF NOT EXISTS run_log (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id       TEXT NOT NULL,
  started_at   TEXT NOT NULL,
  finished_at  TEXT,
  ingested     INTEGER NOT NULL DEFAULT 0,
  gated        INTEGER NOT NULL DEFAULT 0,
  extracted    INTEGER NOT NULL DEFAULT 0,
  duplicates   INTEGER NOT NULL DEFAULT 0,
  published    INTEGER NOT NULL DEFAULT 0,
  errors       INTEGER NOT NULL DEFAULT 0,
  llm_calls    INTEGER NOT NULL DEFAULT 0,
  outcome      TEXT NOT NULL DEFAULT 'ok',
  source_stats TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS ix_run_started ON run_log(started_at);
"""


def now() -> str:
    return format_ts()


def since(days: int) -> str:
    """SQLite expression operand for 'N days ago' in our timestamp format."""
    return f"-{int(days)} days"


def connect(db_path: str | Path) -> sqlite3.Connection:
    """Open a connection in true autocommit mode with sane pragmas."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.create_function("publication_identity", 1, publication_identity, deterministic=True)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA mmap_size=268435456")
    conn.execute("PRAGMA cache_size=-64000")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Explicit BEGIN IMMEDIATE / COMMIT, rolling back on any exception."""
    if conn.in_transaction:
        conn.execute("SAVEPOINT predoc_nested_write")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK TO SAVEPOINT predoc_nested_write")
            conn.execute("RELEASE SAVEPOINT predoc_nested_write")
            raise
        conn.execute("RELEASE SAVEPOINT predoc_nested_write")
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


#: Columns added after the first release. ``CREATE TABLE IF NOT EXISTS`` does not
#: touch an existing table, so a database from an older version gets them here.
_ADDED_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("listings", "deadline_note", "TEXT"),
    ("listings", "previous_deadline", "TEXT"),
    ("listings", "deadline_changed_at", "TEXT"),
    ("listings", "confirmed_change_at", "TEXT"),
    ("listings", "x_last_attempt_at", "TEXT"),
    ("listings", "x_retry_after", "INTEGER"),
    ("listings", "x_retry_state", "TEXT"),
    ("listings", "visa_note", "TEXT"),
    ("listings", "closed_reason", "TEXT"),
    ("listings", "closed_at", "TEXT"),
    ("listings", "last_checked_at", "TEXT"),
    ("listings", "last_verified_at", "TEXT"),
    ("listings", "deferred_reason", "TEXT"),
    ("listings", "deferred_at", "TEXT"),
    ("listings", "department", "TEXT"),
    ("listings", "fields", "TEXT"),
    ("listings", "x_post_id", "TEXT"),
    ("listings", "telegram_delivery_state", "TEXT NOT NULL DEFAULT 'not_attempted'"),
    ("listings", "telegram_delivery_state_revision", "INTEGER NOT NULL DEFAULT 0"),
    ("listings", "telegram_delivery_revision", "INTEGER NOT NULL DEFAULT 0 "
     "CHECK(typeof(telegram_delivery_revision) = 'integer' AND telegram_delivery_revision >= 0)"),
    ("listings", "salary_min", "REAL"),
    ("listings", "salary_max", "REAL"),
    ("listings", "salary_currency", "TEXT"),
    ("listings", "salary_period", "TEXT"),
    ("listings", "salary_raw", "TEXT"),
    ("listings", "tools_required", "TEXT DEFAULT '[]'"),
    ("listings", "tools_preferred", "TEXT DEFAULT '[]'"),
    ("listings", "min_degree", "TEXT"),
    ("listings", "degree_note", "TEXT"),
    ("listings", "start_term", "TEXT"),
    ("listings", "start_date", "TEXT"),
    ("listings", "official_evidence", "TEXT"),
    ("listings", "missing_404_at", "TEXT"),
    ("listings", "missing_404_observations", "INTEGER NOT NULL DEFAULT 0"),
    ("http_cache", "body", "BLOB"),
)


def _migrate(conn: sqlite3.Connection) -> None:
    for table, column, kind in _ADDED_COLUMNS:
        have = {
            row[1] if isinstance(row, (tuple, list)) else row["name"]
            for row in conn.execute(f"PRAGMA table_info({table})")
        }
        # Legacy tests and partially created caches may not have every table.
        # Do not attempt ALTER TABLE against a table that does not exist.
        if not have:
            continue
        if column not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")


def init(db_path: str | Path) -> None:
    """Create or migrate the schema. Idempotent."""
    with closing(connect(db_path)) as conn:
        _initialize(conn)


def _initialize(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA)
    _migrate(conn)
    with transaction(conn):
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(SCHEMA_VERSION),),
        )


class Database:
    """Thin, explicit data-access layer.

    Deliberately not an ORM. Every query is visible, every write is scoped to a
    transaction, and the object owns its connection so callers can use it as a
    context manager and be sure the handle closes.
    """

    def __init__(self, db_path: str | Path) -> None:
        self.path = str(db_path)
        self.conn = connect(db_path)
        if self.path == ":memory:":
            _initialize(self.conn)
        self._lock = threading.RLock()

    def __enter__(self) -> Database:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        try:
            self.optimize()
            self.checkpoint()
        finally:
            self.conn.close()

    def optimize(self) -> None:
        """Run PRAGMA optimize to refresh query planner statistics."""
        try:
            self.conn.execute("PRAGMA optimize")
        except sqlite3.Error as exc:  # pragma: no cover - best effort
            _log.debug("pragma optimize failed: %s", exc)

    def checkpoint(self) -> None:
        """Fold the WAL back into the main database file.

        Must run before anything copies, commits or uploads the .db file.
        """
        try:
            self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error as exc:  # pragma: no cover - best effort
            _log.debug("wal_checkpoint failed: %s", exc)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Serialize writes on this Database connection with self._lock and transaction()."""
        with self._lock, transaction(self.conn):
            yield self.conn

    # -- meta -------------------------------------------------------------
    def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self.transaction():
            self.conn.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    # -- seen items -------------------------------------------------------
    def seen(self, url_hash: str) -> sqlite3.Row | None:
        return cast(sqlite3.Row | None, self.conn.execute(
            "SELECT * FROM seen_items WHERE url_hash=?", (url_hash,)
        ).fetchone())

    def mark_seen(
        self,
        url_hash: str,
        *,
        source: str,
        decision: str,
        reason: str = "",
        content_hash: str = "",
        listing_id: int | None = None,
    ) -> None:
        ts = now()
        with self.transaction():
            self.conn.execute(
                """
                INSERT INTO seen_items
                  (url_hash, source, decision, reason, content_hash, listing_id,
                   first_seen_at, last_seen_at)
                VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(url_hash) DO UPDATE SET
                  decision=excluded.decision,
                  reason=excluded.reason,
                  content_hash=excluded.content_hash,
                  listing_id=COALESCE(excluded.listing_id, seen_items.listing_id),
                  last_seen_at=excluded.last_seen_at
                """,
                (url_hash, source, decision, reason, content_hash, listing_id, ts, ts),
            )

    def seen_count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM seen_items").fetchone()[0])

    # -- listings ---------------------------------------------------------
    def listing_by_url_hash(self, url_hash: str) -> sqlite3.Row | None:
        return cast(sqlite3.Row | None, self.conn.execute(
            "SELECT * FROM listings WHERE url_hash=?", (url_hash,),
        ).fetchone())

    def listing_by_url(self, url: str) -> sqlite3.Row | None:
        """Find a listing by exact URL hash, apply_url, source_url, or alternate_sources."""
        if not url:
            return None
        from .urls import canonicalize_url, url_hash

        h = url_hash(url)
        canon = canonicalize_url(url)
        row = self.conn.execute(
            "SELECT * FROM listings WHERE url_hash=? OR apply_url=? OR source_url=? OR "
            "apply_url=? OR source_url=?",
            (h, url, url, canon, canon),
        ).fetchone()
        if row is not None:
            return cast(sqlite3.Row | None, row)
        key = publication_identity(url)
        if not key:
            return None
        if provider_vacancy_identity(url):
            row = self.conn.execute(
                "SELECT * FROM listings WHERE publication_identity(apply_url)=? "
                "OR publication_identity(source_url)=? ORDER BY id DESC LIMIT 1", (key, key),
            ).fetchone()
            if row is not None:
                return cast(sqlite3.Row, row)
        return cast(sqlite3.Row | None, self.conn.execute(
            "SELECT * FROM listings WHERE EXISTS "
            "(SELECT 1 FROM json_each(NULLIF(listings.alternate_sources, '')) "
            "WHERE type='text' AND publication_identity(value)=?)", (key,),
        ).fetchone())

    def listing_by_identity(self, institution: str, title: str) -> sqlite3.Row | None:
        """Find an existing published listing by normalized institution and title."""
        inst = (institution or "").strip().lower()
        tit = (title or "").strip().lower()
        if not inst or not tit:
            return None
        return cast(sqlite3.Row | None, self.conn.execute(
            "SELECT * FROM listings WHERE LOWER(TRIM(institution))=? AND LOWER(TRIM(title))=? "
            "AND status='published' AND closed_at IS NULL",
            (inst, tit),
        ).fetchone())

    def listing(self, listing_id: int) -> sqlite3.Row | None:
        return cast(sqlite3.Row | None, self.conn.execute(
            "SELECT * FROM listings WHERE id=?", (listing_id,),
        ).fetchone())

    def insert_listing(self, values: dict[str, Any]) -> int:
        """Insert a listing in `pending` status. Returns the new row id.

        The row is written *before* the broadcast attempt so a crash between
        the two leaves a recoverable pending row rather than an untracked
        message in the channel.
        """
        columns = (
            "url_hash",
            "apply_url",
            "source_url",
            "source",
            "title",
            "institution",
            "principal_investigator",
            "country",
            "city",
            "is_remote",
            "duration_years",
            "deadline",
            "disciplines",
            "visa_sponsorship_status",
            "summary",
            "language",
            "model_confidence",
            "rule_score",
            "confidence",
            "signature",
            "first_seen_at",
            "last_seen_at",
            "status",
            "deadline_note",
            "visa_note",
            "department",
            "fields",
            "salary_min",
            "salary_max",
            "salary_currency",
            "salary_period",
            "salary_raw",
            "tools_required",
            "tools_preferred",
            "min_degree",
            "degree_note",
            "start_term",
            "start_date",
            "official_evidence",
        )
        payload = {c: values.get(c) for c in columns}
        from .official_vacancy import load_official_evidence, sql_facts

        official = load_official_evidence(payload["official_evidence"])
        if official:
            payload.update(sql_facts(official))
            payload["official_evidence"] = json.dumps(official, ensure_ascii=False)
        # Explicit NULLs override SQLite column defaults. Supply required
        # defaults to make minimal direct callers and recovery inserts valid.
        required_defaults = {
            "country": "", "is_remote": 0, "disciplines": "[]",
            "visa_sponsorship_status": "unknown", "summary": "", "language": "en",
            "model_confidence": 0.0, "rule_score": 0.0, "confidence": 0.0,
        }
        for column, default in required_defaults.items():
            if payload[column] is None:
                payload[column] = default
        payload["first_seen_at"] = payload["first_seen_at"] or now()
        payload["last_seen_at"] = payload["last_seen_at"] or payload["first_seen_at"]
        payload["status"] = payload["status"] or "pending"
        payload["tools_required"] = payload["tools_required"] or "[]"
        payload["tools_preferred"] = payload["tools_preferred"] or "[]"
        placeholders = ",".join("?" for _ in columns)
        with self.transaction():
            cur = self.conn.execute(
                f"INSERT INTO listings ({','.join(columns)}) VALUES ({placeholders})",
                tuple(payload[c] for c in columns),
            )
            return int(cast(int, cur.lastrowid))

    def refresh_listing_facts(self, listing_id: int, values: dict[str, Any]) -> None:
        """Refresh extracted facts without rewriting identity or delivery history.

        The caller must establish that the new evidence describes the same
        vacancy. Reopening and cohort changes require separate lifecycle actions.

        ``values`` may contain an explicit ``None`` for a fact that was
        previously observed wrongly (a year parsed as a salary, a deadline
        that has since been withdrawn). Such a key clears the stored value
        instead of being ignored, so a corrected extraction actually
        replaces the old one. Keys that are absent are left untouched.
        """
        allowed = {
            "title", "institution", "principal_investigator", "country", "city",
            "is_remote", "duration_years", "deadline", "disciplines",
            "visa_sponsorship_status", "summary", "language", "model_confidence",
            "rule_score", "confidence", "signature", "deadline_note", "visa_note",
            "department", "fields", "salary_min", "salary_max", "salary_currency",
            "salary_period", "salary_raw", "tools_required", "tools_preferred",
            "min_degree", "degree_note", "start_term", "start_date",
        }
        invalid = set(values) - allowed
        if invalid:
            raise ValueError(f"non-fact listing fields: {', '.join(sorted(invalid))}")
        from .official_vacancy import load_official_evidence

        stored = self.listing(listing_id)
        if stored is None:
            raise ValueError(f"listing {listing_id} does not exist")
        official = load_official_evidence(stored["official_evidence"])
        if official:
            values = {key: value for key, value in values.items() if key not in official["facts"]}
        values = dict(values)
        self._remember_deadline(stored, values)
        columns = sorted(values)
        assignments = [f"{column}=?" for column in columns] + ["last_seen_at=?"]
        with self.transaction():
            result = self.conn.execute(
                f"UPDATE listings SET {','.join(assignments)} WHERE id=?",
                (*[values[column] for column in columns], now(), listing_id),
            )
            if result.rowcount != 1:
                raise ValueError(f"listing {listing_id} does not exist")

    @staticmethod
    def _remember_deadline(stored: sqlite3.Row, updates: dict[str, Any]) -> None:
        if ("deadline" in updates and stored["deadline"]
                and stored["deadline"] != updates["deadline"]):
            updates.update(previous_deadline=stored["deadline"], deadline_changed_at=now(),
                           confirmed_change_at=None)

    def apply_official_evidence(self, listing_id: int, evidence: dict[str, Any]) -> None:
        """Apply matched employer facts without changing bookmarks or deliveries."""
        from .official_vacancy import load_official_evidence, preferred_official_evidence, sql_facts

        with self.transaction():
            stored = self.listing(listing_id)
            if stored is None:
                raise ValueError(f"listing {listing_id} does not exist")
            selected = preferred_official_evidence(stored["official_evidence"], evidence)
            if selected is None:
                raise ValueError("official evidence is required")
            if selected == load_official_evidence(stored["official_evidence"]):
                return  # replaying weaker/identical proof is not a new observation
            updates = sql_facts(selected)
            self._remember_deadline(stored, updates)
            if "previous_deadline" in updates:
                from .official_vacancy import reviewed_deadline_change

                if reviewed_deadline_change(stored["official_evidence"], selected):
                    updates["confirmed_change_at"] = selected["verified_at"]
            elif stored["confirmed_change_at"]:
                prior = load_official_evidence(stored["official_evidence"])
                if (not prior or selected["identity"] != prior["identity"]
                        or selected["source_url"] != prior["source_url"]
                        or selected["facts"].get("start_date") != prior["facts"].get("start_date")
                        or selected["facts"].get("deadline") != stored["deadline"]):
                    updates["confirmed_change_at"] = None
            updates["official_evidence"] = json.dumps(selected, ensure_ascii=False)
            urls = json.loads(stored["alternate_sources"] or "[]")
            urls.extend([stored["apply_url"], stored["source_url"], selected["source_url"]])
            updates["alternate_sources"] = json.dumps(list(dict.fromkeys(u for u in urls if u)))
            updates["last_seen_at"] = max(stored["last_seen_at"] or "", now())
            assignments = ", ".join(f"{field}=?" for field in updates)
            self.conn.execute(f"UPDATE listings SET {assignments} WHERE id=?",
                              (*updates.values(), listing_id))

    def clear_listing_facts(self, listing_id: int, columns: Sequence[str]) -> None:
        """Reset named fact columns to NULL for a listing.

        Used when a later, better extraction proves a previously stored value
        was a parse artefact (a year read as a salary, a stale deadline). The
        journal is the durable record, so a wrong value must be correctable;
        dropping the key from a refresh would leave it wrong forever.
        """
        allowed = {
            "deadline", "deadline_note", "salary_min", "salary_max", "salary_currency",
            "salary_period", "salary_raw", "duration_years", "start_term", "start_date",
            "tools_required", "tools_preferred",
        }
        invalid = set(columns) - allowed
        if invalid:
            raise ValueError(f"not clearable fact columns: {', '.join(sorted(invalid))}")
        if not columns:
            return
        from .official_vacancy import load_official_evidence

        stored = self.listing(listing_id)
        official = load_official_evidence(stored["official_evidence"]) if stored else None
        if official:
            columns = [column for column in columns if column not in official["facts"]]
        if not columns:
            return
        assignments = ", ".join(f"{column}=NULL" for column in sorted(columns))
        if "deadline" in columns and stored is not None and stored["deadline"]:
            assignments += ", previous_deadline=deadline, deadline_changed_at=?"
            assignments += ", confirmed_change_at=NULL"
        with self.transaction():
            result = self.conn.execute(
                f"UPDATE listings SET {assignments}, last_seen_at=? WHERE id=?",
                (now(), now(), listing_id) if "deadline_changed_at" in assignments
                else (now(), listing_id),
            )
            if result.rowcount != 1:
                raise ValueError(f"listing {listing_id} does not exist")

    def mark_published(
        self,
        listing_id: int,
        message_id: int | None,
        x_post_id: str | None = None,
    ) -> None:
        with self.transaction():
            if x_post_id:
                self.conn.execute(
                    "UPDATE listings SET status='published', telegram_message_id=?, "
                    "x_post_id=?, published_at=? WHERE id=?",
                    (message_id, str(x_post_id), now(), listing_id),
                )
            else:
                self.conn.execute(
                    "UPDATE listings SET status='published', telegram_message_id=?, "
                    "published_at=? WHERE id=?",
                    (message_id, now(), listing_id),
                )

    def telegram_state(self, listing_id: int) -> str:
        """Public-channel delivery evidence independent of the listing status."""
        row = self.listing(listing_id)
        if row is None:
            raise ValueError(f"Unknown listing {listing_id}")
        if row["telegram_message_id"] is not None:
            return "confirmed"
        return row["telegram_delivery_state"] or "not_attempted"

    def record_telegram_delivery(
        self, listing_id: int, state: str, *, message_id: int | None = None,
    ) -> None:
        """Record a channel delivery without changing web/X status or publication time."""
        allowed = {"pending", "confirmed", "uncertain", "permanent_failure"}
        if state not in allowed:
            raise ValueError("invalid Telegram channel delivery state")
        if (state == "confirmed") != (message_id is not None):
            raise ValueError("Confirmed Telegram sends require a message ID")
        if message_id is not None and (type(message_id) is not int or not 0 < message_id < 2**63):
            raise ValueError("Telegram message ID must be a positive 64-bit integer")
        with self.transaction():
            row = self.listing(listing_id)
            if row is None:
                raise ValueError(f"Unknown listing {listing_id}")
            old_state = self.telegram_state(listing_id)
            if old_state == "confirmed":
                if state == "confirmed" and row["telegram_message_id"] == message_id:
                    return
                raise ValueError("cannot replace a confirmed Telegram delivery")
            if old_state == "uncertain" and state == "pending":
                raise ValueError("uncertain Telegram delivery requires operator reconciliation")
            if old_state == state and message_id is None:
                return
            self.conn.execute(
                "UPDATE listings SET telegram_delivery_state=?, "
                "telegram_message_id=COALESCE(telegram_message_id, ?), "
                "telegram_delivery_state_revision=telegram_delivery_state_revision+1 "
                "WHERE id=?", (state, message_id, listing_id),
            )

    def resolve_phd_channel_delivery(
        self, listing_id: int, *, message_id: int | None = None,
        confirmed_not_delivered: bool = False,
    ) -> None:
        """Operator-verified recovery of an independent public PhD channel send.

        Does not touch website/X publication state, timestamps or receipts.
        Propagates the verdict across URL aliases and records a new revision so
        stale journal imports cannot revive the previous uncertain outcome.
        """
        if (message_id is None) == (not confirmed_not_delivered):
            raise ValueError("Provide exactly one verified delivery outcome")
        if message_id is not None and (type(message_id) is not int or
                                       not 0 < message_id < 2**63):
            raise ValueError("Invalid confirmed Telegram message ID")
        with self.transaction():
            row = self.listing(listing_id)
            if row is None:
                raise ValueError(f"Unknown listing {listing_id}")
            if self.telegram_state(listing_id) != "uncertain":
                if message_id is not None and row["telegram_message_id"] == message_id:
                    return
                raise ValueError("PhD channel delivery is not uncertain")
            connected = next(group for group in self.publication_alias_groups()
                             if any(candidate["id"] == listing_id for candidate in group))
            revision = max(int(candidate["telegram_delivery_state_revision"])
                           for candidate in connected) + 1
            new_state = "confirmed" if message_id is not None else "not_attempted"
            for candidate in connected:
                if candidate["telegram_message_id"] is not None:
                    continue
                self.conn.execute(
                    "UPDATE listings SET telegram_delivery_state=?, "
                    "telegram_message_id=COALESCE(telegram_message_id, ?), "
                    "telegram_delivery_state_revision=? WHERE id=?",
                    (new_state, message_id, revision, candidate["id"]),
                )

    def record_x_attempt(
        self, listing_id: int, state: str, retry_after: int | None = None,
    ) -> None:
        """Rotate deferred verifications and persist provider holds across runs."""
        with self.transaction():
            self.conn.execute(
                "UPDATE listings SET x_last_attempt_at=?, x_retry_state=?, "
                "x_retry_after=? WHERE id=? AND x_post_id IS NULL",
                (datetime.now(UTC).isoformat(), state, retry_after, listing_id),
            )

    def mark_x_published(self, listing_id: int, x_post_id: str | None) -> None:
        with self.transaction():
            self.conn.execute(
                "UPDATE listings SET x_post_id=?, x_retry_state=NULL, "
                "x_retry_after=NULL WHERE id=?",
                (str(x_post_id) if x_post_id else None, listing_id),
            )

    def resolve_telegram_delivery(
        self, listing_id: int, *, message_id: int | None = None,
        confirmed_not_delivered: bool = False,
    ) -> None:
        """Resolve a manually verified ambiguous Telegram submission.

        Never infer remote delivery from a timeout. The operator must inspect
        the destination chat before supplying either explicit outcome. Resolve
        connected held aliases together so a verified retry is not re-held by
        another row representing the same submission.
        """
        if (message_id is None) == (not confirmed_not_delivered):
            raise ValueError("Provide a verified message ID or confirm no delivery")
        if message_id is not None and (
            type(message_id) is not int or not 0 < message_id < 2**63
        ):
            raise ValueError("Telegram message ID must be a positive 64-bit integer")
        with self.transaction():
            row = self.listing(listing_id)
            if row is None:
                raise ValueError(f"Unknown listing {listing_id}")
            if row["status"] != "delivery-uncertain":
                if (message_id is not None and row["status"] == "published"
                        and row["telegram_message_id"] == message_id):
                    return  # verified resolution may be safely repeated
                raise ValueError(f"Listing {listing_id} is not delivery-uncertain")
            connected = next(
                group for group in self.publication_alias_groups()
                if any(candidate["id"] == listing_id for candidate in group)
            )
            revision = max(candidate["telegram_delivery_revision"] for candidate in connected) + 1
            for related in connected:
                if related["telegram_message_id"]:
                    continue
                if message_id is not None:
                    if related["status"] != "delivery-uncertain":
                        continue
                    self.conn.execute(
                        "UPDATE listings SET status='published', telegram_message_id=?, "
                        "published_at=COALESCE(published_at, ?), "
                        "telegram_delivery_revision=? WHERE id=?",
                        (message_id, now(), revision, related["id"]),
                    )
                elif related["status"] in {"pending", "unpublished", "delivery-uncertain"}:
                    # An older cache may already hold an alias that this
                    # journal still lists as pending. Record the operator's
                    # verification for every retryable alias, without changing
                    # the status of unrelated published/rejected records.
                    self.conn.execute(
                        "UPDATE listings SET status=CASE WHEN status='delivery-uncertain' "
                        "THEN 'pending' ELSE status END, telegram_delivery_revision=? WHERE id=?",
                        (revision, related["id"]),
                    )

    def mark_status(self, listing_id: int, status: str, *, inherited_hold: bool = False) -> None:
        with self.transaction():
            # Repeating or propagating a hold copies evidence. Only a new
            # uncertain submission advances the delivery revision.
            self.conn.execute(
                "UPDATE listings SET telegram_delivery_revision=telegram_delivery_revision + "
                "CASE WHEN ?='delivery-uncertain' AND status!='delivery-uncertain' "
                "AND ?=0 THEN 1 ELSE 0 END, status=? WHERE id=?",
                (status, inherited_hold, status, listing_id),
            )

    def touch_listing(self, listing_id: int) -> None:
        with self.transaction():
            self.conn.execute("UPDATE listings SET last_seen_at=? WHERE id=?", (now(), listing_id))

    def add_alternate_source(self, listing_id: int, source_url: str) -> None:
        with self.transaction():
            row = self.conn.execute(
                "SELECT alternate_sources, apply_url FROM listings WHERE id=?", (listing_id,)
            ).fetchone()
            if row is None:
                return
            sources = json.loads(row["alternate_sources"] or "[]")
            if source_url and source_url != row["apply_url"] and source_url not in sources:
                sources.append(source_url)
                self.conn.execute(
                    "UPDATE listings SET alternate_sources=?, last_seen_at=? WHERE id=?",
                    (json.dumps(sources), now(), listing_id),
                )

    def pending_listings(self) -> list[sqlite3.Row]:
        """Rows inserted but never confirmed as broadcast. Crash recovery.

        Publication status is authoritative: web-only publications intentionally
        have no Telegram message ID. Unpublished rows remain retryable when
        credentials become available.
        """
        return self.conn.execute(
            "SELECT * FROM listings WHERE status IN ('pending', 'unpublished') "
            "AND closed_at IS NULL AND expired_at IS NULL "
            "AND (deadline IS NULL OR deadline = '' OR "
            "     deadline >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now')) ORDER BY id"
        ).fetchall()

    def recent_listings(self, days: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM listings WHERE first_seen_at >= "
            "strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?) ORDER BY first_seen_at DESC, id DESC",
            (since(days),),
        ).fetchall()

    def search_listings(
        self, query: str, *, active_only: bool = True, limit: int = 50
    ) -> list[sqlite3.Row]:
        """Search listings by keyword across title, institution, department, and summary."""
        q = (query or "").strip().lower()
        if not q:
            return []
        pattern = f"%{q}%"
        if active_only:
            return self.conn.execute(
                "SELECT * FROM listings WHERE status='published' AND expired_at IS NULL "
                "AND closed_at IS NULL "
                "AND (deadline IS NULL OR deadline = '' OR "
                "     deadline >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now')) "
                "AND (LOWER(title) LIKE ? OR LOWER(institution) LIKE ? "
                "OR LOWER(department) LIKE ? OR LOWER(summary) LIKE ?) "
                "ORDER BY first_seen_at DESC LIMIT ?",
                (pattern, pattern, pattern, pattern, limit),
            ).fetchall()
        return self.conn.execute(
            "SELECT * FROM listings WHERE LOWER(title) LIKE ? OR LOWER(institution) LIKE ? "
            "OR LOWER(department) LIKE ? OR LOWER(summary) LIKE ? "
            "ORDER BY first_seen_at DESC LIMIT ?",
            (pattern, pattern, pattern, pattern, limit),
        ).fetchall()

    def active_listings(self) -> list[sqlite3.Row]:
        """Published, deadline not passed, not found filled/closed.

        LinkedIn pages are never rechecked, so an undated LinkedIn advert that
        no source has reported for 60 days is left out of the open view. The row
        is not changed: it returns as soon as a source reports it again.
        """
        stale = "strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-60 days')"
        return self.conn.execute(
            "SELECT * FROM listings WHERE status='published' AND expired_at IS NULL "
            "AND closed_at IS NULL "
            "AND (deadline IS NULL OR deadline = '' OR "
            "     deadline >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now')) "
            "AND NOT (COALESCE(deadline, '') = '' "
            "AND COALESCE(apply_url, '') LIKE '%linkedin.com/%' "
            f"AND last_seen_at < {stale} "
            "AND NOT EXISTS (SELECT 1 FROM seen_items s "
            "WHERE (s.listing_id = listings.id OR s.url_hash = listings.url_hash) "
            f"AND s.last_seen_at >= {stale})) "
            "ORDER BY first_seen_at DESC"
        ).fetchall()

    def published_listings(self) -> list[sqlite3.Row]:
        """Everything ever sent, open or not (for /applied and re-filtering)."""
        return self.conn.execute(
            "SELECT * FROM listings WHERE status='published' ORDER BY id"
        ).fetchall()

    def publication_alias_groups(self) -> list[list[sqlite3.Row]]:
        """Stored URL components, including aliases omitted from today's sends.

        Publication and manual reconciliation share this identity. Pending,
        closed, or filtered rows can still connect a known receipt or uncertain
        submission to an eligible alias; discovering them never changes state.
        """
        rows = self.conn.execute("SELECT * FROM listings ORDER BY id").fetchall()
        by_url: dict[str, list[sqlite3.Row]] = {}
        for row in rows:
            for value in (row["apply_url"], row["source_url"]):
                if key := publication_identity(value or ""):
                    by_url.setdefault(key, []).append(row)
        remaining = {row["id"] for row in rows}
        groups: list[list[sqlite3.Row]] = []
        for row in rows:
            if row["id"] not in remaining:
                continue
            remaining.remove(row["id"])
            members = [row]
            pending = [row]
            while pending:
                current = pending.pop()
                for value in (current["apply_url"], current["source_url"]):
                    for candidate in by_url.pop(publication_identity(value or ""), []):
                        if candidate["id"] in remaining:
                            remaining.remove(candidate["id"])
                            members.append(candidate)
                            pending.append(candidate)
            groups.append(members)
        return groups

    def listings_by_hash_prefix(self, prefix: str) -> list[sqlite3.Row]:
        """Telegram buttons carry a 16-character prefix of ``url_hash``."""
        return self.conn.execute(
            "SELECT * FROM listings WHERE substr(url_hash, 1, ?) = ?", (len(prefix), prefix)
        ).fetchall()

    def knows_url(self, url_hash_value: str) -> bool:
        """Has this posting URL been judged before (as a source or as an apply link)?"""
        if self.seen(url_hash_value) is not None:
            return True
        return self.listing_by_url_hash(url_hash_value) is not None

    def mark_closed(self, listing_id: int, reason: str) -> None:
        with self.transaction():
            self.conn.execute(
                "UPDATE listings SET closed_at=?, closed_reason=?, last_checked_at=? "
                "WHERE id=? AND closed_at IS NULL",
                (now(), reason[:200], now(), listing_id),
            )

    def observe_http_404(self, listing_id: int) -> bool:
        """Two 404 observations at least 24h apart constitute closure evidence.

        A lone 404 might be a broken proxy/CDN response. Preserve the suspect
        state in the listing journal so the next run can recheck it.
        """
        with self.transaction():
            row = self.listing(listing_id)
            if row is None:
                raise ValueError(f"Unknown listing {listing_id}")
            timestamp = now()
            previous = row["missing_404_at"]
            count = int(row["missing_404_observations"] or 0)
            if previous is not None:
                elapsed = (datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                           - datetime.fromisoformat(previous.replace("Z", "+00:00")))
                if elapsed < timedelta(hours=24):
                    return False
            count += 1
            self.conn.execute(
                "UPDATE listings SET missing_404_at=?, missing_404_observations=? WHERE id=?",
                (timestamp, count, listing_id),
            )
            return count >= 2

    def clear_http_404(self, listing_id: int) -> None:
        """Reset stale 404 evidence after a confirmed successful page read."""
        with self.transaction():
            self.conn.execute(
                "UPDATE listings SET missing_404_at=NULL, missing_404_observations=0 "
                "WHERE id=?",
                (listing_id,),
            )

    def defer_pending(self, listing_id: int, reason: str) -> None:
        """A blocked provider is not evidence that the advert closed."""
        with self.transaction():
            self.conn.execute(
                "UPDATE listings SET deferred_reason=?, deferred_at=? "
                "WHERE id=? AND status='pending' AND closed_at IS NULL",
                (reason, now(), listing_id),
            )

    def mark_checked(self, listing_id: int) -> None:
        with self.transaction():
            self.conn.execute(
                "UPDATE listings SET last_checked_at=? WHERE id=?", (now(), listing_id)
            )

    def mark_verified_open(self, listing_id: int) -> None:
        """Record a fetched, non-closed detail separately from attempted checks.

        This is evidence of page reachability, NOT a promise applications remain
        open. Recheck scheduling continues to use last_checked_at even on failure.
        """
        with self.transaction():
            timestamp = now()
            self.conn.execute(
                "UPDATE listings SET last_checked_at=?, last_verified_at=?, "
                "missing_404_at=NULL, missing_404_observations=0 WHERE id=?",
                (timestamp, timestamp, listing_id),
            )

    def due_for_recheck(self, every_days: float, limit: int) -> list[sqlite3.Row]:
        """Select real HTTP rechecks, without letting blocked URLs starve others.

        LinkedIn access is governed by its dedicated provider adapter. Skipped
        URLs must not be stamped as checked, but must also not consume each
        run's bounded recheck capacity. Stream in oldest-first order to find
        the next eligible non-provider URL without changing stored evidence.
        """
        if limit <= 0:
            return []
        offset = f"-{int(every_days * 24 * 60)} minutes"
        cursor = self.conn.execute(
            "SELECT * FROM listings WHERE status='published' AND closed_at IS NULL "
            "AND expired_at IS NULL AND COALESCE(last_checked_at, first_seen_at) < "
            "strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?) "
            "ORDER BY COALESCE(last_checked_at, first_seen_at)",
            (offset,),
        )
        eligible: list[sqlite3.Row] = []
        for row in cursor:
            if is_linkedin_provider_url(row["apply_url"]):
                continue
            eligible.append(row)
            if len(eligible) >= limit:
                break
        return eligible

    def expire_past_deadline(self, grace_days: int = 1) -> int:
        """Mark listings whose deadline has passed. Returns rows affected."""
        with self.transaction():
            cur = self.conn.execute(
                "UPDATE listings SET expired_at=? WHERE expired_at IS NULL "
                "AND deadline IS NOT NULL AND deadline != '' "
                "AND deadline < strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)",
                (now(), since(grace_days)),
            )
            return cur.rowcount or 0

    # -- LLM quota --------------------------------------------------------
    def llm_usage(self, day: str) -> tuple[int, int]:
        with self._lock:
            row = self.conn.execute(
                "SELECT requests, tokens FROM llm_usage WHERE day=?", (day,)
            ).fetchone()
            return (int(row["requests"]), int(row["tokens"])) if row else (0, 0)

    def record_llm_call(self, day: str, *, tokens: int = 0, error: bool = False) -> int:
        with self.transaction():
            self.conn.execute(
                "INSERT INTO llm_usage(day, requests, tokens, errors) VALUES(?,?,?,?) "
                "ON CONFLICT(day) DO UPDATE SET "
                "  requests = llm_usage.requests + 1,"
                "  tokens   = llm_usage.tokens + excluded.tokens,"
                "  errors   = llm_usage.errors + excluded.errors",
                (day, 1, tokens, 1 if error else 0),
            )
            row = self.conn.execute("SELECT requests FROM llm_usage WHERE day=?", (day,)).fetchone()
            return int(row["requests"])

    def reserve_llm_call(self, day: str, budget: int) -> bool:
        """One atomic check-and-increment, including across SQLite connections."""
        with self.transaction():
            if self.llm_usage(day)[0] >= budget:
                return False
            self.record_llm_call(day)
            return True

    def record_llm_result(self, day: str, *, tokens: int = 0, error: bool = False) -> None:
        with self.transaction():
            cur = self.conn.execute(
                "UPDATE llm_usage SET tokens=tokens+?, errors=errors+? WHERE day=?",
                (max(0, tokens), int(error), day),
            )
            if cur.rowcount != 1:
                raise ValueError(f"no model request reserved for quota day {day}")

    def export_llm_usage(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(row) for row in self.conn.execute(
                "SELECT day, requests, tokens, errors FROM llm_usage ORDER BY day DESC LIMIT 32"
            )]

    def import_llm_usage(self, records: Sequence[dict[str, Any]]) -> None:
        """Merge replayed cumulative counters monotonically, never add twice."""
        from datetime import date

        with self.transaction():
            for record in records:
                if not isinstance(record, dict):
                    raise ValueError("quota usage records must be objects")
                day = record.get("day")
                if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
                    raise ValueError("quota usage day must be YYYY-MM-DD")
                counts = [record.get(key) for key in ("requests", "tokens", "errors")]
                if any(type(value) is not int or value < 0 for value in counts):
                    raise ValueError("quota usage counters must be nonnegative integers")
                self.conn.execute(
                    "INSERT INTO llm_usage(day, requests, tokens, errors) VALUES(?,?,?,?) "
                    "ON CONFLICT(day) DO UPDATE SET "
                    "requests=MAX(llm_usage.requests, excluded.requests), "
                    "tokens=MAX(llm_usage.tokens, excluded.tokens), "
                    "errors=MAX(llm_usage.errors, excluded.errors)",
                    (day, *counts),
                )

    # -- HTTP cache -------------------------------------------------------
    def http_cache_get(self, url_hash: str) -> sqlite3.Row | None:
        return cast(sqlite3.Row | None, self.conn.execute(
            "SELECT * FROM http_cache WHERE url_hash=?", (url_hash,)
        ).fetchone())

    def http_cache_put(
        self,
        url_hash: str,
        url: str,
        *,
        etag: str | None,
        last_modified: str | None,
        body_hash: str | None,
        status: int,
        body: bytes | None = None,
    ) -> None:
        if status == 304:
            # No new representation. Keep the validator/body pair intact.
            return
        if body is None:
            etag = last_modified = None
        with self.transaction():
            self.conn.execute(
                "INSERT INTO http_cache(url_hash, url, etag, last_modified, body_hash, "
                "body, fetched_at, status) VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(url_hash) DO UPDATE SET "
                "  etag=excluded.etag, last_modified=excluded.last_modified,"
                "  body_hash=excluded.body_hash, body=excluded.body,"
                "  fetched_at=excluded.fetched_at, status=excluded.status",
                (url_hash, url, etag, last_modified, body_hash, body, now(), status),
            )

    # -- DLQ and run log --------------------------------------------------
    def log_dlq(
        self,
        *,
        run_id: str,
        stage: str,
        source: str,
        source_url: str,
        payload: str,
        error: str,
    ) -> None:
        with self.transaction():
            self.conn.execute(
                "INSERT INTO dlq(run_id, stage, source, source_url, payload, error, "
                "created_at) VALUES(?,?,?,?,?,?,?)",
                (run_id, stage, source, source_url, payload[:4000], error[:2000], now()),
            )

    def dlq_for_run(self, run_id: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM dlq WHERE run_id=? ORDER BY id", (run_id,)
        ).fetchall()

    def start_run(self, run_id: str) -> int:
        with self.transaction():
            cur = self.conn.execute(
                "INSERT INTO run_log(run_id, started_at) VALUES(?, ?)", (run_id, now())
            )
            return int(cast(int, cur.lastrowid))

    def finish_run(self, row_id: int, stats: dict[str, Any], source_stats: dict[str, Any]) -> None:
        with self.transaction():
            self.conn.execute(
                "UPDATE run_log SET finished_at=?, ingested=?, gated=?, extracted=?, "
                "duplicates=?, published=?, errors=?, llm_calls=?, outcome=?, "
                "source_stats=? WHERE id=?",
                (
                    now(),
                    stats.get("ingested", 0),
                    stats.get("gated", 0),
                    stats.get("extracted", 0),
                    stats.get("duplicates", 0),
                    stats.get("published", 0),
                    stats.get("errors", 0),
                    stats.get("llm_calls", 0),
                    stats.get("outcome", "ok"),
                    json.dumps(source_stats, sort_keys=True),
                    row_id,
                ),
            )

    def recent_runs(self, limit: int = 30) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM run_log ORDER BY started_at DESC, id DESC LIMIT ?", (limit,)
        ).fetchall()

    def consecutive_empty_runs(self) -> int:
        """How many of the most recent completed runs published nothing."""
        count = 0
        for row in self.recent_runs(limit=30):  # health.json keeps 30 runs
            if row["finished_at"] is None:
                continue
            if (row["published"] or 0) > 0:
                break
            count += 1
        return count

    # -- maintenance ------------------------------------------------------
    def prune(self, *, dlq_days: int = 90, seen_days: int = 400, runs_keep: int = 180) -> None:
        with self.transaction():
            self.conn.execute(
                "DELETE FROM dlq WHERE created_at < strftime('%Y-%m-%dT%H:%M:%SZ','now',?)",
                (since(dlq_days),),
            )
            # Only forget seen items that never became listings; keeping the
            # rest is what stops a re-crawl from re-broadcasting old adverts.
            self.conn.execute(
                "DELETE FROM seen_items WHERE listing_id IS NULL AND "
                "last_seen_at < strftime('%Y-%m-%dT%H:%M:%SZ','now',?)",
                (since(seen_days),),
            )
            self.conn.execute(
                "DELETE FROM run_log WHERE id NOT IN "
                "(SELECT id FROM run_log ORDER BY id DESC LIMIT ?)",
                (runs_keep,),
            )

    def vacuum(self) -> None:
        self.conn.execute("VACUUM")

    def counts(self) -> dict[str, int]:
        q = self.conn.execute
        return {
            "listings": int(q("SELECT COUNT(*) FROM listings").fetchone()[0]),
            "published": int(
                q("SELECT COUNT(*) FROM listings WHERE status='published'").fetchone()[0]
            ),
            # "pending" here means *retryable*: a row that was inserted but
            # never delivered AND is not closed, expired, or past its deadline.
            # This must match pending_listings(), including rows held while
            # publication credentials were unavailable ("unpublished").
            "pending": int(q(
                "SELECT COUNT(*) FROM listings WHERE status IN ('pending', 'unpublished') "
                "AND closed_at IS NULL AND expired_at IS NULL "
                "AND (deadline IS NULL OR deadline = '' OR "
                "     deadline >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))"
            ).fetchone()[0]),
            "pending_closed": int(q(
                "SELECT COUNT(*) FROM listings WHERE status IN ('pending', 'unpublished') "
                "AND (closed_at IS NOT NULL OR expired_at IS NOT NULL OR "
                "     (deadline IS NOT NULL AND deadline != '' AND "
                "      deadline < strftime('%Y-%m-%dT%H:%M:%SZ', 'now')))"
            ).fetchone()[0]),
            "expired": int(
                q("SELECT COUNT(*) FROM listings WHERE expired_at IS NOT NULL").fetchone()[0]
            ),
            "closed": int(
                q("SELECT COUNT(*) FROM listings WHERE closed_at IS NOT NULL").fetchone()[0]
            ),
            "seen_items": int(q("SELECT COUNT(*) FROM seen_items").fetchone()[0]),
            "dlq": int(q("SELECT COUNT(*) FROM dlq").fetchone()[0]),
            "runs": int(q("SELECT COUNT(*) FROM run_log").fetchone()[0]),
        }

    def export_rows(self) -> list[dict[str, Any]]:
        """Every listing as a plain dict, for the JSONL state file."""
        rows = self.conn.execute("SELECT * FROM listings ORDER BY id").fetchall()
        out = []
        for row in rows:
            # sqlite3.Row: `in row` would test values, so .keys() is required here.
            record = {k: row[k] for k in row.keys() if k != "signature"}  # noqa: SIM118
            record["disciplines"] = json.loads(record.get("disciplines") or "[]")
            record["alternate_sources"] = json.loads(record.get("alternate_sources") or "[]")
            if record.get("official_evidence"):
                record["official_evidence"] = json.loads(record["official_evidence"])
            else:
                record.pop("official_evidence", None)
            record["is_remote"] = bool(record.get("is_remote"))
            out.append(record)
        return out

    def _reconcile_imported_listing(
        self, existing: sqlite3.Row, incoming: dict[str, Any],
    ) -> None:
        """Merge monotonic delivery evidence without discarding local progress.

        The committed journal and an old SQLite cache can each contain a newer
        publication acknowledgement. Neither a pending row nor a stale
        snapshot can erase an already accepted remote send. Conflicting
        nonempty receipts are ambiguous and must be reconciled explicitly.
        """
        updates: dict[str, Any] = {}
        for field in ("telegram_message_id", "x_post_id"):
            local = existing[field]
            saved = incoming.get(field)
            if local is not None and saved is not None and str(local) != str(saved):
                raise ValueError(
                    f"conflicting {field} acknowledgements for listing {existing['id']}"
                )
            updates[field] = local if local is not None else saved

        # A confirmed acknowledgement always wins; an uncertain result is
        # preserved across stale journal/cache merges until explicitly resolved.
        local_delivery = ("confirmed" if existing["telegram_message_id"] is not None
                          else existing["telegram_delivery_state"] or "not_attempted")
        remote_delivery = ("confirmed" if incoming.get("telegram_message_id") is not None
                           else incoming.get("telegram_delivery_state", "not_attempted"))
        local_delivery_rev = existing["telegram_delivery_state_revision"]
        remote_delivery_rev = incoming.get("telegram_delivery_state_revision", 0)
        if updates["telegram_message_id"] is not None:
            updates["telegram_delivery_state"] = "confirmed"
        elif local_delivery_rev != remote_delivery_rev:
            # Operator resolutions advance the delivery revision. A stale
            # uncertain cache cannot resurrect the older unresolved hold.
            updates["telegram_delivery_state"] = (
                local_delivery if local_delivery_rev > remote_delivery_rev else remote_delivery
            )
        elif "uncertain" in (local_delivery, remote_delivery):
            # Equal-revision conflicts conservatively preserve uncertainty.
            updates["telegram_delivery_state"] = "uncertain"
        else:
            updates["telegram_delivery_state"] = local_delivery
        updates["telegram_delivery_state_revision"] = max(local_delivery_rev, remote_delivery_rev)

        def latest(field: str) -> Any:
            local, saved = existing[field], incoming.get(field)
            return max(local, saved) if local is not None and saved is not None else (
                local if local is not None else saved
            )

        def earliest(field: str) -> Any:
            local, saved = existing[field], incoming.get(field)
            return min(local, saved) if local is not None and saved is not None else (
                local if local is not None else saved
            )

        local_status = str(existing["status"])
        saved_status = str(incoming.get("status") or local_status)
        local_revision = existing["telegram_delivery_revision"]
        saved_revision = incoming.get("telegram_delivery_revision", 0)
        updates["telegram_delivery_revision"] = max(local_revision, saved_revision)
        statuses = {local_status, saved_status}
        if "rejected" in statuses:
            # A human-curated rejection (for instance a fundraising rather
            # than research position) must not be resurrected by an older
            # publication journal merely because a message was once sent.
            updates["status"] = "rejected"
        elif "published" in statuses:
            updates["status"] = "published"
        elif local_revision != saved_revision:
            # Only explicit delivery transitions advance this revision. A
            # verified retry can supersede an old hold, and a subsequent
            # uncertain send can supersede that retry, in either replay order.
            updates["status"] = local_status if local_revision > saved_revision else saved_status
        elif "delivery-uncertain" in statuses:
            # Legacy journals and equal-revision conflicts carry no proof that
            # a hold was resolved. Keep them safely withheld from publication.
            updates["status"] = "delivery-uncertain"
        elif "undeliverable" in statuses:
            updates["status"] = "undeliverable"
        else:
            # Pending and unpublished are both retryable. Preserve any more
            # recent local transition instead of forcing a stale journal state.
            updates["status"] = local_status

        for field in ("published_at", "expired_at", "closed_at", "last_checked_at",
                      "last_verified_at", "last_seen_at"):
            updates[field] = latest(field)
        updates["first_seen_at"] = earliest("first_seen_at")
        if (incoming.get("last_seen_at") or "") > (existing["last_seen_at"] or ""):
            # Only a strictly newer journal observation can replace factual
            # cache fields. Equal-timestamp conflicts preserve the local
            # value: a manual SQLite correction may not advance last_seen_at.
            # Lifecycle receipts and closure evidence are merged separately.
            protected = {
                "id", "url_hash", "signature", "status", "telegram_message_id",
                "telegram_delivery_revision", "telegram_delivery_state",
                "telegram_delivery_state_revision",
                "x_post_id", "published_at", "expired_at", "closed_at",
                "x_last_attempt_at", "x_retry_state", "x_retry_after",
                "closed_reason", "first_seen_at", "last_seen_at",
                "last_checked_at", "last_verified_at", "deferred_at", "deferred_reason",
                "missing_404_at", "missing_404_observations",
            }
            for field, value in incoming.items():
                if field not in protected:
                    updates[field] = value
        if (incoming.get("deferred_at") or "") > (existing["deferred_at"] or ""):
            updates["deferred_at"] = incoming["deferred_at"]
            updates["deferred_reason"] = incoming.get("deferred_reason")
        if (incoming.get("x_last_attempt_at") or "") > (existing["x_last_attempt_at"] or ""):
            for field in ("x_last_attempt_at", "x_retry_state", "x_retry_after"):
                updates[field] = incoming.get(field)
        if updates.get("x_post_id"):
            updates.update(x_retry_state=None, x_retry_after=None)
        if updates["closed_at"] == incoming.get("closed_at"):
            updates["closed_reason"] = incoming.get("closed_reason") or existing["closed_reason"]
        else:
            updates["closed_reason"] = existing["closed_reason"] or incoming.get("closed_reason")

        # A later verified read invalidates earlier missing-page evidence.
        if (incoming.get("missing_404_at") or "") > (existing["missing_404_at"] or ""):
            updates["missing_404_at"] = incoming["missing_404_at"]
            updates["missing_404_observations"] = incoming.get("missing_404_observations") or 0
        else:
            updates["missing_404_at"] = existing["missing_404_at"]
            updates["missing_404_observations"] = existing["missing_404_observations"]
        if (updates["missing_404_at"] and updates["last_verified_at"]
                and updates["last_verified_at"] > updates["missing_404_at"]):
            updates.update(missing_404_at=None, missing_404_observations=0)

        # An explicit employer address resolves an ambiguous city even on cache replay.
        if (existing["last_seen_at"] == incoming.get("last_seen_at")
                and incoming.get("country") == "United States"
                and incoming.get("city") == existing["city"] and existing["city"]
                and incoming.get("summary") == existing["summary"]
                and re.search(r"Location:\s*" + re.escape(existing["city"])
                              + r",\s*[A-Z]{2},\s*US,\s*\d{5}\b", existing["summary"] or "")):
            updates["country"] = incoming["country"]

        from .official_vacancy import (
            load_official_evidence,
            preferred_official_evidence,
            sql_facts,
        )

        official = preferred_official_evidence(
            existing["official_evidence"], incoming.get("official_evidence"),
        )
        if official:
            # Observation freshness and evidence authority are independent.
            # A newer aggregator crawl must not erase a reviewed correction,
            # and an old cache must accept a stronger committed observation.
            updates.update(sql_facts(official))
            if "deadline" in official["facts"]:
                local = load_official_evidence(existing["official_evidence"])
                winner = existing if official == local else incoming
                for field in ("previous_deadline", "deadline_changed_at", "confirmed_change_at"):
                    updates[field] = dict(winner).get(field)
            updates["official_evidence"] = json.dumps(official, ensure_ascii=False)
            updates["source"] = existing["source"]
            updates["source_url"] = existing["source_url"]
            urls = json.loads(existing["alternate_sources"] or "[]")
            urls.extend(json.loads(incoming.get("alternate_sources") or "[]"))
            urls.extend([existing["apply_url"], existing["source_url"],
                         incoming.get("apply_url"), incoming.get("source_url"),
                         official["source_url"]])
            updates["alternate_sources"] = json.dumps(list(dict.fromkeys(u for u in urls if u)))

        assignments = ", ".join(f"{field}=?" for field in updates)
        self.conn.execute(
            f"UPDATE listings SET {assignments} WHERE id=?",
            (*updates.values(), existing["id"]),
        )

    def import_rows(self, records: Sequence[dict[str, Any]]) -> int:
        """Restore IDs atomically; return actual inserts and surface invalid records."""
        inserted = 0
        allowed = {row["name"] for row in self.conn.execute("PRAGMA table_info(listings)")}
        with self.transaction():
            for record in records:
                data = dict(record)
                unknown = set(data) - allowed
                if unknown:
                    raise ValueError(f"unknown listing columns: {sorted(unknown)}")
                if "id" in data and (
                    type(data["id"]) is not int or data["id"] <= 0
                ):
                    raise ValueError("listing id must be a positive integer")
                if not isinstance(data.get("url_hash"), str) or not data["url_hash"]:
                    raise ValueError("listing url_hash must be a nonempty string")
                revision = data.get("telegram_delivery_revision", 0)
                if type(revision) is not int or not 0 <= revision < 2**63:
                    raise ValueError(
                        "Telegram delivery revision must be a nonnegative 64-bit integer"
                    )
                delivery_state = data.get("telegram_delivery_state", "not_attempted")
                if delivery_state not in {
                    "not_attempted", "pending", "confirmed", "uncertain", "permanent_failure"
                }:
                    raise ValueError("invalid telegram_delivery_state")
                state_revision = data.get("telegram_delivery_state_revision", 0)
                if type(state_revision) is not int or not 0 <= state_revision < 2**63:
                    raise ValueError("invalid telegram_delivery_state_revision")
                data["disciplines"] = json.dumps(data.get("disciplines") or [])
                data["alternate_sources"] = json.dumps(data.get("alternate_sources") or [])
                data["is_remote"] = int(bool(data.get("is_remote")))
                from .official_vacancy import load_official_evidence, sql_facts

                official = load_official_evidence(data.get("official_evidence"))
                if official:
                    data.update(sql_facts(official))
                    data["official_evidence"] = json.dumps(official, ensure_ascii=False)
                existing = self.listing_by_url_hash(data["url_hash"])
                if existing is not None:
                    if "id" in data and existing["id"] != data["id"]:
                        raise ValueError("listing URL has conflicting durable IDs")
                    self._reconcile_imported_listing(existing, data)
                    continue
                columns = list(data)
                placeholders = ",".join("?" for _ in columns)
                cur = self.conn.execute(
                    f"INSERT INTO listings ({','.join(columns)}) "
                    f"VALUES ({placeholders}) ON CONFLICT(url_hash) DO NOTHING",
                    tuple(data[c] for c in columns),
                )
                inserted += cur.rowcount
        return inserted

    # -- committed state for tables other than listings -----------------------
    _SEEN_EXPORT = ("url_hash", "source", "decision", "reason", "content_hash",
                    "first_seen_at", "last_seen_at")

    def export_seen(self) -> list[dict[str, Any]]:
        """Export judgments with listing URL keys for durable recovery links."""
        rows = self.conn.execute(
            "SELECT seen_items.*, listings.url_hash AS listing_url_hash "
            "FROM seen_items LEFT JOIN listings ON listings.id=seen_items.listing_id "
            "ORDER BY seen_items.first_seen_at, seen_items.url_hash"
        ).fetchall()
        return [{k: row[k] for k in (*self._SEEN_EXPORT, "listing_url_hash")} for row in rows]

    def import_seen(self, records: Sequence[dict[str, Any]]) -> int:
        inserted = 0
        with self.transaction():
            for record in records:
                for field in ("url_hash", "decision"):
                    if not isinstance(record.get(field), str) or not record[field]:
                        raise ValueError(f"seen record requires nonempty {field}")
                listing_id = None
                if record.get("listing_url_hash"):
                    listing = self.listing_by_url_hash(record["listing_url_hash"])
                    if listing is None:
                        raise ValueError("seen record references a missing listing")
                    listing_id = listing["id"]
                first = record.get("first_seen_at") or now()
                last = record.get("last_seen_at") or first
                prior = self.seen(record["url_hash"])
                chosen = record
                if prior is not None:
                    old = dict(prior)
                    if last < old["last_seen_at"] or (
                        last == old["last_seen_at"] and old["listing_id"] is not None
                    ):
                        chosen = old
                    if (record["decision"] == old["decision"] == "extract_error"
                            and record.get("content_hash") == old["content_hash"]):
                        # For one unchanged document a stale, lower retry count
                        # must never reopen the extraction budget.
                        def attempts(item: dict[str, Any]) -> int:
                            parts = (item.get("reason") or "").split("|")
                            if (
                                len(parts) == 3
                                and parts[0] == "extract-retry-v1"
                                and parts[1].isdecimal()
                            ):
                                return int(parts[1])
                            return 0

                        if attempts(record) != attempts(old):
                            chosen = max((old, record), key=attempts)
                    if chosen is old:
                        listing_id = old["listing_id"] or listing_id
                    elif not listing_id and chosen["decision"] == old["decision"]:
                        listing_id = old["listing_id"]
                    first = min(first, old["first_seen_at"])
                    last = max(last, old["last_seen_at"])
                self.conn.execute(
                    "INSERT INTO seen_items(url_hash, source, decision, reason, "
                    "content_hash, first_seen_at, last_seen_at, listing_id) "
                    "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(url_hash) DO UPDATE SET "
                    "source=excluded.source, decision=excluded.decision, reason=excluded.reason, "
                    "content_hash=excluded.content_hash, first_seen_at=excluded.first_seen_at, "
                    "last_seen_at=excluded.last_seen_at, listing_id=excluded.listing_id",
                    (record["url_hash"], chosen.get("source") or "", chosen["decision"],
                     (chosen.get("reason") or "")[:200], chosen.get("content_hash") or "",
                     first, last, listing_id),
                )
                inserted += int(prior is None)
        return inserted

    def import_runs(self, runs: Sequence[dict[str, Any]]) -> int:
        """Rebuild ``run_log`` from docs/data/health.json, oldest first.

        Without this every CI run starts with an empty run log, so "N quiet runs
        in a row" and "source failing N runs in a row" could never be detected.
        """
        inserted = 0
        with self.transaction():
            for run in sorted(runs, key=lambda r: r.get("started_at") or ""):
                if not run.get("run_id") or not run.get("started_at"):
                    continue
                self.conn.execute(
                    "INSERT INTO run_log(run_id, started_at, finished_at, ingested, gated, "
                    "extracted, duplicates, published, errors, llm_calls, outcome, source_stats) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        run["run_id"],
                        run["started_at"],
                        run.get("finished_at"),
                        run.get("ingested", 0),
                        run.get("gated", 0),
                        run.get("extracted", 0),
                        run.get("duplicates", 0),
                        run.get("published", 0),
                        run.get("errors", 0),
                        run.get("llm_calls", 0),
                        run.get("outcome", "ok"),
                        json.dumps(run.get("source_stats") or {}, sort_keys=True),
                    ),
                )
                inserted += 1
        return inserted

    def source_failure_streaks(self, limit: int = 30) -> dict[str, int]:
        """For each source: how many of the latest finished runs in a row it failed.

        A run "failed" for a source when the source errored, or fetched fine but
        returned nothing although it is not marked ``may_be_empty``.
        """
        streaks: dict[str, int] = {}
        closed: set[str] = set()
        for row in self.recent_runs(limit=limit):
            if row["finished_at"] is None:
                continue
            try:
                stats = json.loads(row["source_stats"] or "{}")
            except ValueError:
                continue
            for name, data in stats.items():
                if name in closed or not isinstance(data, dict):
                    continue
                if _source_failed(data):
                    streaks[name] = streaks.get(name, 0) + 1
                else:
                    closed.add(name)
                    streaks.setdefault(name, 0)
        return streaks


def _source_failed(data: dict[str, Any]) -> bool:
    """Use the same evidence-aware outcome as public source health."""
    return source_status(data) in {"failed", "partial"}
