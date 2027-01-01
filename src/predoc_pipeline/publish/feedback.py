"""Your own marks on positions (✅ interested, ❌ not for me, 📝 applied).

Marks are keyed by stable URL hashes, not transient SQLite row IDs. The
pipeline and Telegram-sync jobs can each persist private state under one
shared GitHub Actions concurrency group, avoiding overlapping writers.

Privacy: user marks, subscriptions and private delivery receipts are encrypted
with Fernet when FEEDBACK_ENCRYPTION_KEY is present. Production jobs require
encrypted state. Configuring PRIVATE_STATE_REPO stores new ciphertext outside
the public source repository. Backward-compatible public-repository mode
retains old encrypted revisions; key rotation cannot erase them.
Plaintext is for local use only and is gitignored.

Integrity: absent state is an empty store, but malformed or wrong-shaped state
is never treated as empty. The damaged file is copied aside for inspection and
:class:`StateCorruptError` stops the operation, so a bad write can neither
erase marks nor reset the Telegram update cursor.
"""

from __future__ import annotations

import builtins
import json
import os
import re
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from cryptography.fernet import Fernet

__all__ = [
    "VALID", "INVALID", "APPLIED", "STATUS_BY_CODE", "CODE_BY_STATUS", "ID_PREFIX",
    "FeedbackStore", "StateCorruptError", "load_state", "load_chat_state", "save_state",
    "generate_key", "encrypted_path",
]

VALID, INVALID, APPLIED = "valid", "invalid", "applied"
STATUS_BY_CODE = {"v": VALID, "x": INVALID, "a": APPLIED}
CODE_BY_STATUS = {v: k for k, v in STATUS_BY_CODE.items()}
ID_PREFIX = 16  # characters of url_hash carried in a button (Telegram allows 64 bytes)
DELIVERY_ZONES = ("UTC", "Asia/Tehran", "Europe/London", "America/New_York")
DAILY_LIMITS = (3, 6, 10)
MAX_SUBSCRIBERS = 1000
MAX_CALLBACK_IDS = 65536  # above the maximum ordinary updates processed in 24h


class StateCorruptError(RuntimeError):
    """Saved personal state exists but cannot be trusted. The original is preserved."""

    def __init__(self, path: Path, reason: str, preserved: Path | None = None):
        where = f" (copy kept at {preserved})" if preserved else ""
        super().__init__(f"{path}: {reason}{where}. Repair or restore the file; "
                         "it has not been modified or replaced.")
        self.path, self.reason, self.preserved = path, reason, preserved


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _preserve(path: Path) -> Path | None:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target = path.with_name(f"{path.name}.corrupt-{stamp}")
    try:
        shutil.copy2(path, target)
    except OSError:
        return None
    return target


def _corrupt(path: Path, reason: str) -> StateCorruptError:
    return StateCorruptError(path, reason, _preserve(path))


def generate_key() -> str:
    from cryptography.fernet import Fernet
    return Fernet.generate_key().decode("ascii")


def encrypted_path(path: str | Path) -> Path:
    return Path(path).with_suffix(".enc")


def _fernet(key: str) -> Fernet:
    from cryptography.fernet import Fernet
    try:
        return Fernet(key.strip().encode("ascii"))
    except (ValueError, TypeError) as exc:
        raise ValueError("FEEDBACK_ENCRYPTION_KEY is not a valid Fernet key; "
                         "create one with `predoc-pipeline feedback-key`") from exc


def _read_json(path: Path, *, key: str | None = None) -> dict[str, Any] | None:
    """None when the file is absent; raises StateCorruptError when unusable."""
    if not path.exists():
        return None
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise StateCorruptError(path, f"unreadable: {exc}") from exc
    if key:
        from cryptography.fernet import InvalidToken
        try:
            raw = _fernet(key).decrypt(raw)
        except InvalidToken as exc:
            raise _corrupt(path, "cannot be decrypted with the configured key "
                                 "(wrong key or damaged file)") from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise _corrupt(path, f"malformed JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise _corrupt(path, "top-level value is not an object")
    return data


def _write_atomic(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    tmp.replace(path)


def _dump(data: dict[str, Any]) -> bytes:
    return (json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")


def _validate_feedback(path: Path, data: dict[str, Any]) -> dict[str, Any]:
    marks = data.get("marks", {})
    if not isinstance(marks, dict):
        raise _corrupt(path, "'marks' is not an object")
    for url_hash, mark in marks.items():
        if not isinstance(mark, dict) or mark.get("status") not in STATUS_BY_CODE.values():
            raise _corrupt(path, f"invalid mark for {url_hash!r}")
    callbacks = data.get("callbacks", [])
    if not isinstance(callbacks, list) or not all(isinstance(c, str) for c in callbacks):
        raise _corrupt(path, "'callbacks' is not a list of strings")
    subscribers = data.get("subscribers", {})
    if not isinstance(subscribers, dict):
        raise _corrupt(path, "'subscribers' must be an object")
    for chat_id, member in subscribers.items():
        if (not isinstance(chat_id, str) or not chat_id.isascii() or
                not chat_id.isdecimal() or int(chat_id) <= 0 or
                not isinstance(member, dict)):
            raise _corrupt(path, "invalid subscriber identity")
        for field in ("topics", "scopes", "deliveries", "academic_regions"):
            value = member.get(field, {})
            if not isinstance(value, dict):
                raise _corrupt(path, f"subscriber {chat_id}: {field} is not an object")
            member.setdefault(field, {})
        for field in ("topics", "scopes", "academic_regions"):
            if not all(isinstance(k, str) and isinstance(v, str)
                       for k, v in member[field].items()):
                raise _corrupt(path, f"subscriber {chat_id}: invalid {field}")
        from .subscriptions import ACADEMIC_REGIONS, upgrade_regions
        upgrade_regions(member["academic_regions"])
        if any(region not in ACADEMIC_REGIONS and region != "all"
               for region in member["academic_regions"]):
            raise _corrupt(path, f"subscriber {chat_id}: invalid academic regions")
        if not isinstance(member.get("paused", False), bool):
            raise _corrupt(path, f"subscriber {chat_id}: paused must be a boolean")
        if "delivery_block" in member:
            block = member["delivery_block"]
            if (not isinstance(block, str) or len(block) != 32
                    or any(char not in "0123456789abcdef" for char in block)):
                raise _corrupt(path, "invalid delivery block")
        if member.get("language", "en") not in ("en", "fa"):
            raise _corrupt(path, f"subscriber {chat_id}: invalid language")
        member.setdefault("paused", False)
        member.setdefault("language", "en")
        if member.get("delivery_mode", "instant") not in ("instant", "digest"):
            raise _corrupt(path, f"subscriber {chat_id}: invalid delivery mode")
        if type(member.get("daily_limit", 6)) is not int or (
            member.get("daily_limit", 6) not in DAILY_LIMITS
        ):
            raise _corrupt(path, f"subscriber {chat_id}: invalid daily limit")
        if type(member.get("quiet_hours", False)) is not bool:
            raise _corrupt(path, f"subscriber {chat_id}: invalid quiet hours")
        if member.get("timezone", "UTC") not in DELIVERY_ZONES:
            raise _corrupt(path, f"subscriber {chat_id}: invalid time zone")
        last_digest = member.get("digest_day", "")
        if not isinstance(last_digest, str) or (
            last_digest and len(last_digest) != 10
        ):
            raise _corrupt(path, f"subscriber {chat_id}: invalid digest day")
        keys = member.get("digest_keys", [])
        if (not isinstance(keys, list) or len(keys) > 4
                or not all(isinstance(k, str) and 1 <= len(k) <= 256 for k in keys)
                or len(keys) != len(set(keys))):
            raise _corrupt(path, f"subscriber {chat_id}: invalid digest key group")
        member.setdefault("digest_keys", [])
        member.setdefault("delivery_mode", "instant")
        member.setdefault("daily_limit", 6)
        if type(member.get("reminders", False)) is not bool:
            raise _corrupt(path, "invalid deadline reminder preference")
        if type(member.get("change_alerts", False)) is not bool:
            raise _corrupt(path, "invalid deadline change preference")
        member.setdefault("change_alerts", False)
        member.setdefault("reminders", False)
        member.setdefault("quiet_hours", False)
        member.setdefault("timezone", "UTC")
        member.setdefault("digest_day", "")
        for delivery in member["deliveries"].values():
            if not isinstance(delivery, dict) or delivery.get("state") not in (
                "sending", "sent", "uncertain", "rejected",
            ) or not isinstance(delivery.get("at"), str):
                raise _corrupt(path, f"subscriber {chat_id}: invalid delivery journal")
    ops = data.get("ops", {"paused": False, "audit": []})
    if not isinstance(ops, dict) or not isinstance(ops.get("paused", False), bool):
        raise _corrupt(path, "'ops' must include a boolean paused flag")
    audit = ops.get("audit", [])
    if not isinstance(audit, list) or not all(
        isinstance(event, dict) and isinstance(event.get("action"), str)
        for event in audit
    ):
        raise _corrupt(path, "invalid operation audit history")
    ops.setdefault("paused", False)
    ops.setdefault("audit", [])
    cursor = data.get("delivery_cursor", "")
    if not isinstance(cursor, str):
        raise _corrupt(path, "invalid private delivery cursor")
    data["ops"], data["delivery_cursor"] = ops, cursor
    favorites = data.get("favorites", {})
    if not isinstance(favorites, dict) or len(favorites) > 10000:
        raise _corrupt(path, "invalid private favorites")
    for user, saved in favorites.items():
        if not isinstance(user, str) or not user.isdecimal() or int(user) <= 0:
            raise _corrupt(path, "invalid favorite owner")
        if not isinstance(saved, dict) or len(saved) > 200 or any(
            re.fullmatch(r"[a-f0-9]{16}", prefix) is None or not isinstance(at, str)
            for prefix, at in saved.items()
        ):
            raise _corrupt(path, "invalid favorite records")
    data["favorites"] = favorites
    data["marks"], data["callbacks"], data["subscribers"] = marks, callbacks, subscribers
    return data


class FeedbackStore:
    def __init__(self, path: str | Path, *, key: str | None = None):
        self.path = Path(path)
        self.key = (key or "").strip() or None
        if self.key:
            _fernet(self.key)  # fail early with an actionable message
        self._legacy_plain: Path | None = None
        if self.key:
            self.store_path = encrypted_path(self.path)
            data = _read_json(self.store_path, key=self.key)
            if data is None:  # one-time migration from a plaintext file
                data = _read_json(self.path)
                if data is not None:
                    self._legacy_plain = self.path
        else:
            if encrypted_path(self.path).exists():
                raise StateCorruptError(
                    encrypted_path(self.path),
                    "encrypted feedback requires FEEDBACK_ENCRYPTION_KEY; "
                    "restore the original key before continuing",
                )
            self.store_path = self.path
            data = _read_json(self.path)
        self.data = _validate_feedback(self.store_path if data is not None else self.path,
                                       data or {})
        self._dirty = self._legacy_plain is not None

    @classmethod
    def from_settings(cls, settings: Any) -> FeedbackStore:
        return cls(settings.feedback_path, key=getattr(settings, "feedback_encryption_key", ""))

    @staticmethod
    def _favorite_identity(user: int, prefix: str | None = None) -> tuple[str, str | None]:
        if type(user) is not int or not 0 < user <= 2**53 - 1:
            raise ValueError("invalid favorite user identity")
        if prefix is not None and re.fullmatch(r"[a-f0-9]{16}", prefix) is None:
            raise ValueError("invalid favorite listing hash prefix")
        return str(user), prefix

    def favorites(self, user: int) -> list[str]:
        user_id, _ = self._favorite_identity(user)
        saved = self.data["favorites"].get(user_id, {})
        return sorted(saved, key=lambda k: saved[k], reverse=True)

    def add_favorite(self, user: int, prefix: str) -> bool:
        user_id, _ = self._favorite_identity(user, prefix)
        favorites = self.data["favorites"]
        if user_id not in favorites and len(favorites) >= 10_000:
            raise ValueError("favorites owner limit reached (10000)")
        saved = favorites.setdefault(user_id, {})
        if prefix in saved:
            return False
        if len(saved) >= 200:
            raise ValueError("favorites limit reached (200)")
        saved[prefix] = _now()
        self._dirty = True
        return True

    def remove_favorite(self, user: int, prefix: str) -> bool:
        user_id, _ = self._favorite_identity(user, prefix)
        saved = self.data["favorites"].get(user_id, {})
        if prefix not in saved:
            return False
        del saved[prefix]
        self._dirty = True
        return True

    def delete_favorites(self, user: int) -> None:
        user_id, _ = self._favorite_identity(user)
        if user_id in self.data["favorites"]:
            del self.data["favorites"][user_id]
            self._dirty = True

    @property
    def marks(self) -> dict[str, dict[str, Any]]:
        return cast(dict[str, dict[str, Any]], self.data["marks"])

    @property
    def subscribers(self) -> dict[str, dict[str, Any]]:
        return cast(dict[str, dict[str, Any]], self.data["subscribers"])

    def subscriber(self, chat_id: int | str) -> dict[str, Any] | None:
        return self.subscribers.get(str(chat_id))

    def _member(self, chat_id: int) -> dict[str, Any]:
        if type(chat_id) is not int or chat_id <= 0:
            raise ValueError("invalid private chat ID")
        if (str(chat_id) not in self.subscribers
                and len(self.subscribers) >= MAX_SUBSCRIBERS):
            raise ValueError("subscriber capacity reached")
        return self.subscribers.setdefault(str(chat_id), {
            "topics": {}, "scopes": {}, "academic_regions": {}, "deliveries": {},
            "paused": False, "language": "en",
            "delivery_mode": "instant", "daily_limit": 6,
            "change_alerts": False,
            "quiet_hours": False, "reminders": False, "timezone": "UTC", "digest_day": "",
            "digest_keys": [],
        })

    def toggle_subscription(self, chat_id: int, kind: str, option: str) -> bool:
        """Explicit private-chat opt-in. Return whether option is enabled."""
        from .subscriptions import CAREER_SCOPES, TOPICS

        if kind not in ("topics", "scopes"):
            raise ValueError("invalid subscription operation")
        if option not in (TOPICS if kind == "topics" else CAREER_SCOPES):
            raise ValueError("unknown subscription option")
        selections: dict[str, str] = self._member(chat_id)[kind]
        if option in selections:
            del selections[option]
            enabled = False
        else:
            selections[option] = _now()
            enabled = True
        self._dirty = True
        return enabled

    def toggle_academic_region(self, chat_id: int, region: str) -> bool:
        """Update a region opt-in without altering career markets or delivery receipts."""
        from .subscriptions import ACADEMIC_REGIONS

        if region not in ACADEMIC_REGIONS and region != "all":
            raise ValueError("unsupported academic region")
        selected: dict[str, str] = self._member(chat_id)["academic_regions"]
        if region == "all":
            if not any(key != "all" for key in selected):
                return False
            selected.clear()
            selected["all"] = _now()
        elif region in selected:
            del selected[region]
            if not selected:
                selected["all"] = _now()
        else:
            selected.pop("all", None)
            selected[region] = _now()
        self._dirty = True
        return True

    def set_topics_group(self, chat_id: int, group: str, enabled: bool) -> bool:
        """Apply an explicitly tapped group action, preserving prior opt-in dates."""
        from .ui import ACADEMIC, CAREERS

        if type(enabled) is not bool or group not in ("academic", "careers"):
            raise ValueError("invalid bulk subscription action")
        topics = self._member(chat_id)["topics"]
        selected = ACADEMIC if group == "academic" else CAREERS
        changed = False
        for key in selected:
            if enabled and key not in topics:
                topics[key] = _now()
                changed = True
            elif not enabled and key in topics:
                del topics[key]
                changed = True
        if changed:
            self._dirty = True
        return changed

    def set_paused(self, chat_id: int, paused: bool) -> bool:
        if type(paused) is not bool:
            raise ValueError("invalid pause state")
        member = self.subscriber(chat_id)
        if member is None or member["paused"] == paused:
            return False
        member["paused"] = paused
        self._dirty = True
        return True

    def set_language(self, chat_id: int, language: str) -> bool:
        if language not in ("en", "fa"):
            raise ValueError("unsupported language")
        member = self._member(chat_id)
        if member["language"] == language:
            return False
        member["language"] = language
        self._dirty = True
        return True

    def set_delivery_preference(self, chat_id: int, field: str, value: Any) -> bool:
        """Typed user-controlled delivery preferences; no implicit opt-in."""
        allowed = {
            "delivery_mode": ("instant", "digest"),
            "daily_limit": DAILY_LIMITS,
            "quiet_hours": (True, False),
            "reminders": (True, False),
            "change_alerts": (True, False),
            "timezone": DELIVERY_ZONES,
        }
        if field not in allowed or type(value) not in (str, int, bool):
            raise ValueError("invalid delivery preference")
        if field == "daily_limit" and type(value) is not int:
            raise ValueError("daily limit must be an integer")
        if field in ("quiet_hours", "reminders", "change_alerts") and type(value) is not bool:
            raise ValueError("quiet hours must be a boolean")
        if value not in allowed[field]:
            raise ValueError("unsupported delivery preference")
        member = self.subscriber(chat_id)
        if member is None:
            raise ValueError("Choose a topic before setting delivery preferences")
        if member[field] == value:
            return False
        member[field] = value
        # A changed digest mode does not reset already reserved/ambiguous sends.
        self._dirty = True
        return True

    def prune_deliveries(self, *, days: int = 45) -> int:
        """Discard old confirmed receipts, never unresolved/uncertain sends.

        Incoming academic matches are bounded to fourteen days; career
        records are bounded to twenty-one. Keeping 45 days of successful
        receipts prevents duplicate sends without unbounded growth.
        """
        threshold = datetime.now(UTC) - timedelta(days=days)
        removed = 0
        for member in self.subscribers.values():
            receipts = member["deliveries"]
            for key, record in list(receipts.items()):
                if record["state"] != "sent":
                    continue
                try:
                    when = datetime.fromisoformat(record["at"].replace("Z", "+00:00"))
                    if when.tzinfo is None:
                        when = when.replace(tzinfo=UTC)
                except (ValueError, TypeError):
                    continue  # never delete an invalid/unknown receipt automatically
                if when < threshold:
                    del receipts[key]
                    removed += 1
        if removed:
            self._dirty = True
        return removed

    def remove_subscriber(self, chat_id: int) -> bool:
        if self.subscribers.pop(str(chat_id), None) is None:
            return False
        self._dirty = True
        return True

    def reserve_delivery(self, chat_id: int, key: str) -> bool:
        """Write a send intent before network I/O to suppress crash replays."""
        member = self.subscriber(chat_id)
        if member is None or key in member["deliveries"]:
            return False
        member["deliveries"][key] = {"state": "sending", "at": _now()}
        self._dirty = True
        return True

    def finish_delivery(
        self, chat_id: int, key: str, *,
        message_id: int | None = None, uncertain: bool = False,
    ) -> None:
        member = self.subscriber(chat_id)
        if member is None or key not in member["deliveries"]:
            raise ValueError("delivery intent not found")
        member["deliveries"][key] = {
            "state": "uncertain" if uncertain else "sent",
            "at": _now(),
            **({"message_id": message_id} if message_id is not None else {}),
        }
        self._dirty = True

    def reject_delivery(self, chat_id: int, key: str, *, status: int) -> None:
        """Remember permanent API validation failures until reviewed.

        Replaying a known 400 every half hour cannot repair malformed HTML.
        """
        member = self.subscriber(chat_id)
        if member is None or key not in member["deliveries"]:
            raise ValueError("delivery intent not found")
        member["deliveries"][key] = {
            "state": "rejected", "at": _now(), "status": status,
        }
        self._dirty = True

    def cancel_delivery(self, chat_id: int, key: str) -> None:
        """Cancel a proved-absent send; unlock a digest only after all keys clear.

        The digest marker is persisted before send for crash safety. Simply
        removing the final confirmed-absent receipt without clearing the marker
        would suppress all alerts until the next day. Never clear the marker
        while any key in the group might have been delivered.
        """
        member = self.subscriber(chat_id)
        if member is not None and key in member["deliveries"]:
            del member["deliveries"][key]
            self._dirty = True
            digest_keys = member.get("digest_keys", [])
            if digest_keys and not any(
                item in member["deliveries"] for item in digest_keys
            ):
                member["digest_day"] = ""
                member["digest_keys"] = []

    def resolve_delivery(
        self, chat_id: int, key: str, *,
        confirmed_sent: bool = False, confirmed_absent: bool = False,
        message_id: int | None = None,
    ) -> None:
        if confirmed_sent == confirmed_absent:
            raise ValueError("Exactly one verified delivery outcome is required")
        if confirmed_sent and (type(message_id) is not int or message_id <= 0):
            raise ValueError("A verified positive Telegram message ID is required")
        if confirmed_absent and message_id is not None:
            raise ValueError("Do not supply a message ID for confirmed non-delivery")
        member = self.subscriber(chat_id)
        if member is None or key not in member["deliveries"]:
            raise ValueError("Unknown subscriber delivery")
        existing = member["deliveries"][key]
        if existing["state"] == "sent":
            if confirmed_sent and existing.get("message_id") == message_id:
                return
            raise ValueError("Cannot overwrite a confirmed delivery")
        if confirmed_sent and existing["state"] == "rejected":
            raise ValueError("Telegram explicitly rejected that delivery")
        if confirmed_sent:
            self.finish_delivery(chat_id, key, message_id=message_id)
        else:
            self.cancel_delivery(chat_id, key)

    def wants_life_sciences(self) -> bool:
        """Collect independent life-science PhD sources only for opted-in users."""
        return any(
            "life_sciences_phd" in member["topics"]
            for member in self.subscribers.values()
        )

    def wants_career(self, scope: str) -> bool:
        from .subscriptions import CAREER_TOPICS
        return any(
            scope in member["scopes"]
            and any(topic in member["topics"] for topic in CAREER_TOPICS)
            for member in self.subscribers.values()
        )

    def status(self, url_hash: str) -> str | None:
        return (self.marks.get(url_hash) or {}).get("status")

    def marked_at(self, url_hash: str) -> str | None:
        return (self.marks.get(url_hash) or {}).get("at")

    def set(self, url_hash: str, status: str | None, **info: Any) -> None:
        self._dirty = True
        if status is None:
            self.marks.pop(url_hash, None)
            return
        self.marks[url_hash] = {"status": status, "at": _now(),
                                **{k: v for k, v in info.items() if v}}

    def with_status(self, status: str) -> builtins.set[str]:
        return {h for h, v in self.marks.items() if v.get("status") == status}

    @property
    def hidden(self) -> builtins.set[str]:
        return self.with_status(INVALID)

    def callback_seen(self, callback_id: str | None) -> bool:
        return bool(callback_id) and callback_id in self.data["callbacks"]

    def remember_callback(self, callback_id: str | None) -> None:
        """Recorded in the same atomic write as the mark it produced, so a replayed
        tap (a retried getUpdates batch) cannot toggle the mark a second time."""
        if not callback_id or callback_id in self.data["callbacks"]:
            return
        # A cursor reset can replay even an old callback. Pruning by a fixed
        # count would allow that replay to toggle an existing mark again.
        # Retain processed IDs until an explicit audited state compaction.
        self.data["callbacks"].append(str(callback_id))
        # Telegram only retains unconsumed updates for up to 24 hours. Keep
        # ample replay headroom while bounding retained callback identifiers.
        if len(self.data["callbacks"]) > MAX_CALLBACK_IDS:
            del self.data["callbacks"][:-MAX_CALLBACK_IDS]
        self._dirty = True

    def mark_dirty(self) -> None:
        """Mark mutations made to the admin operation record for persistence."""
        self._dirty = True

    def save(self) -> None:
        if not self._dirty:
            return
        payload = _dump(self.data)
        if self.key:
            payload = _fernet(self.key).encrypt(payload)
        _write_atomic(self.store_path, payload)
        if self._legacy_plain is not None:
            self._legacy_plain.unlink(missing_ok=True)  # never leave marks in plaintext
            self._legacy_plain = None
        self._dirty = False


def load_state(path: str | Path) -> dict[str, Any]:
    """Strict: {} only when the file is absent."""
    return _read_json(Path(path)) or {}


def load_chat_state(path: str | Path) -> dict[str, Any]:
    """Bot cursor state with a validated offset."""
    p = Path(path)
    state = load_state(p)
    offset = state.get("offset")
    if offset is not None and (isinstance(offset, bool) or not isinstance(offset, int)
                               or offset < 0):
        raise _corrupt(p, f"invalid update offset {offset!r}")
    return state


def save_state(path: str | Path, state: dict[str, Any]) -> None:
    _write_atomic(Path(path), _dump(state))
