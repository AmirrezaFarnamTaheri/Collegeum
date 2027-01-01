"""Per-user Telegram opt-in, typed interests and crash-safe private delivery."""

from __future__ import annotations

import re
import sqlite3
from datetime import UTC, date, datetime, timedelta
from html import escape
from typing import Any

from ..boards.utils.bern_evidence import sanitize_bern_historical_deadline
from ..core.output_quality import (
    application_url_issue,
    authentication_page_text,
    excluded_by_audit,
    suppressed_public_alias,
)
from ..core.timeparse import parse_datetime, utcnow
from ..routing import Router

TOPIC_LABELS = {
    "predoc": "🎓 Predoc / research assistant",
    "phd": "📚 PhD positions",
    "life_sciences_phd": "🧬 Life Sciences PhD · Europe",
    "postdoc": "🔬 Postdocs",
    "research": "🔎 Research staff (PhD-qualified)",
    "data_scientist": "🧠 Data science",
    "data_analyst": "📊 Data analyst / BI",
    "econ_consulting": "📈 Economics consulting",
    "research_analyst": "🔎 Research / economic analyst",
}
TOPICS = frozenset(TOPIC_LABELS)
CAREER_TOPICS = frozenset(
    ("data_scientist", "data_analyst", "econ_consulting", "research_analyst")
)
CAREER_SCOPES = {"iran": "🇮🇷 Iran-based jobs", "remote": "🌍 Worldwide-remote jobs"}
ACADEMIC_REGIONS = frozenset((
    "united_states",
    "canada",
    "latin_america",
    "europe",
    "middle_east",
    "asia",
    "oceania",
    "africa",
    "unknown",
))
ACADEMIC_TOPICS = frozenset(("predoc", "phd", "postdoc", "research"))
_ACADEMIC_COUNTRY_REGIONS = {
    "us": "united_states",
    "usa": "united_states",
    "unitedstates": "united_states",
    "unitedstatesofamerica": "united_states",
    "america": "united_states",
    "canada": "canada",
    "ca": "canada",
    "can": "canada",
    "mexico": "latin_america",
    "mx": "latin_america",
    "brazil": "latin_america",
    "br": "latin_america",
    "argentina": "latin_america",
    "chile": "latin_america",
    "colombia": "latin_america",
    "peru": "latin_america",
    "costarica": "latin_america",
    "ecuador": "latin_america",
    "uruguay": "latin_america",
    "paraguay": "latin_america",
    "venezuela": "latin_america",
    "bolivia": "latin_america",
    "panama": "latin_america",
    "guatemala": "latin_america",
    "cuba": "latin_america",
    "dominicanrepublic": "latin_america",
    "unitedkingdom": "europe",
    "uk": "europe",
    "gb": "europe",
    "greatbritain": "europe",
    "england": "europe",
    "scotland": "europe",
    "wales": "europe",
    "northernireland": "europe",
    "ireland": "europe",
    "germany": "europe",
    "de": "europe",
    "france": "europe",
    "fr": "europe",
    "netherlands": "europe",
    "nl": "europe",
    "belgium": "europe",
    "be": "europe",
    "switzerland": "europe",
    "ch": "europe",
    "austria": "europe",
    "at": "europe",
    "italy": "europe",
    "it": "europe",
    "spain": "europe",
    "es": "europe",
    "portugal": "europe",
    "pt": "europe",
    "denmark": "europe",
    "dk": "europe",
    "norway": "europe",
    "no": "europe",
    "sweden": "europe",
    "se": "europe",
    "finland": "europe",
    "fi": "europe",
    "iceland": "europe",
    "is": "europe",
    "poland": "europe",
    "pl": "europe",
    "czechrepublic": "europe",
    "czechia": "europe",
    "cz": "europe",
    "slovakia": "europe",
    "hungary": "europe",
    "hu": "europe",
    "romania": "europe",
    "bulgaria": "europe",
    "croatia": "europe",
    "slovenia": "europe",
    "estonia": "europe",
    "latvia": "europe",
    "lithuania": "europe",
    "luxembourg": "europe",
    "greece": "europe",
    "cyprus": "europe",
    "malta": "europe",
    "serbia": "europe",
    "bosniaandherzegovina": "europe",
    "ukraine": "europe",
    "moldova": "europe",
    "iran": "middle_east",
    "ir": "middle_east",
    "unitedarabemirates": "middle_east",
    "uae": "middle_east",
    "ae": "middle_east",
    "saudiarabia": "middle_east",
    "sa": "middle_east",
    "israel": "middle_east",
    "il": "middle_east",
    "turkey": "middle_east",
    "turkiye": "middle_east",
    "tr": "middle_east",
    "qatar": "middle_east",
    "qa": "middle_east",
    "bahrain": "middle_east",
    "kuwait": "middle_east",
    "oman": "middle_east",
    "jordan": "middle_east",
    "lebanon": "middle_east",
    "iraq": "middle_east",
    "yemen": "middle_east",
    "palestine": "middle_east",
    "india": "asia",
    "in": "asia",
    "china": "asia",
    "cn": "asia",
    "japan": "asia",
    "jp": "asia",
    "southkorea": "asia",
    "korea": "asia",
    "republicofkorea": "asia",
    "kr": "asia",
    "taiwan": "asia",
    "tw": "asia",
    "singapore": "asia",
    "sg": "asia",
    "malaysia": "asia",
    "my": "asia",
    "indonesia": "asia",
    "id": "asia",
    "thailand": "asia",
    "th": "asia",
    "vietnam": "asia",
    "vn": "asia",
    "pakistan": "asia",
    "pk": "asia",
    "bangladesh": "asia",
    "nepal": "asia",
    "srilanka": "asia",
    "philippines": "asia",
    "ph": "asia",
    "hongkong": "asia",
    "hk": "asia",
    "kazakhstan": "asia",
    "uzbekistan": "asia",
    "mongolia": "asia",
    "australia": "oceania",
    "au": "oceania",
    "newzealand": "oceania",
    "nz": "oceania",
    "fiji": "oceania",
    "papuanewguinea": "oceania",
    "southafrica": "africa",
    "za": "africa",
    "nigeria": "africa",
    "ng": "africa",
    "kenya": "africa",
    "ke": "africa",
    "ghana": "africa",
    "morocco": "africa",
    "tunisia": "africa",
    "algeria": "africa",
    "ethiopia": "africa",
    "uganda": "africa",
    "tanzania": "africa",
    "rwanda": "africa",
    "senegal": "africa",
    "egypt": "africa",
}

def upgrade_regions(regions: Any) -> Any:
    """Split a stored "north_america" choice into both countries, keeping its date."""
    if isinstance(regions, dict) and "north_america" in regions:
        at = regions.pop("north_america")
        regions.setdefault("united_states", at)
        regions.setdefault("canada", at)
    return regions


def academic_region(country: str | None) -> str:
    """Map a verified country name or code to a broad region; never infer from city."""
    import unicodedata
    value = "".join(
        ch.lower() for ch in unicodedata.normalize("NFKD", str(country or ""))
        if ch.isascii() and ch.isalnum()
    )
    return _ACADEMIC_COUNTRY_REGIONS.get(value, "unknown")

MAX_PER_USER = 4
MAX_TOTAL = 24


def private_user_id(message: dict[str, Any]) -> int | None:
    """Verify Telegram's sender is the same person as the private chat."""
    chat = message.get("chat") or {}
    sender = message.get("from") or {}
    try:
        if chat.get("type") != "private":
            return None
        chat_value, sender_value = chat.get("id"), sender.get("id")
        if (not isinstance(chat_value, (str, int))
                or not isinstance(sender_value, (str, int))
                or isinstance(chat_value, bool) or isinstance(sender_value, bool)):
            return None
        chat_id = int(chat_value)
        if chat_id > 0 and int(sender_value) == chat_id:
            return chat_id
    except ValueError:
        pass
    return None


def menu(
    member: dict[str, Any] | None, page: str = "home",
) -> tuple[str, dict[str, Any]]:
    """Compatibility entrypoint for the native Telegram UI renderer."""
    from .ui import menu as render_menu

    return render_menu(member, page)


def parse_toggle(raw: str | None) -> tuple[str, str] | None:
    if not raw or len(raw.encode("utf-8")) > 64:
        return None
    parts = raw.split(":")
    if len(parts) != 3 or parts[0] != "sub":
        return None
    kind = {"t": "topics", "g": "scopes"}.get(parts[1])
    if kind and parts[2] in (TOPICS if kind == "topics" else CAREER_SCOPES):
        return kind, parts[2]
    return None


def _instant(value: str) -> datetime | None:
    try:
        value_dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return value_dt.replace(tzinfo=UTC) if value_dt.tzinfo is None else value_dt.astimezone(UTC)
    except (TypeError, ValueError):
        return None


def eligible(member: dict[str, Any], category: str, scope: str,
             published_at: str, *, country: str = "") -> bool:
    """A new selection never backfills old jobs or another user's interests."""
    choice_at = _instant(member.get("topics", {}).get(category, ""))
    posted_at = _instant(published_at)
    if choice_at is None or posted_at is None:
        return False
    if scope:
        scope_at = _instant(member.get("scopes", {}).get(scope, ""))
        if scope_at is None:
            return False
        choice_at = max(choice_at, scope_at)
    if category in ACADEMIC_TOPICS:
        regions = upgrade_regions(dict(member.get("academic_regions") or {}))
        if regions:
            region = "all" if "all" in regions else academic_region(country)
            region_at = _instant(regions.get(region, ""))
            if region_at is None:
                return False
            choice_at = max(choice_at, region_at)
    return posted_at >= choice_at


def selected(member: dict[str, Any], category: str, scope: str,
             *, country: str = "") -> bool:
    """Preview respects chosen academic regions and career markets."""
    if category not in member.get("topics", {}):
        return False
    if scope and scope not in member.get("scopes", {}):
        return False
    regions = member.get("academic_regions") or {}
    return (not (category in ACADEMIC_TOPICS and regions)
            or "all" in regions or academic_region(country) in regions)


LOOKBACK_DAYS = (7, 14, 30, 60, 90)


def _career_deadline_not_passed(value: Any, now: datetime) -> bool:
    """Match Worker UTC rules: today remains eligible, elapsed dates do not.

    Invalid explicit deadlines fail closed; absence means unknown, not closed.
    Caller must first apply any approved historical deadline correction overlay.
    """
    if value in (None, ""):
        return True
    if not isinstance(value, str):
        return False
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value) >= now.date()
        except ValueError:
            return False
    if "T" not in value:
        return False
    parsed = parse_datetime(value)
    return parsed is not None and parsed >= now


def saved_deadlines(
    member: dict[str, Any], academic: list[Any], saved: list[str], hidden: set[str],
    current: datetime,
) -> list[dict[str, str]]:
    """One explicit opt-in per subscriber, deduplicated by deadline revision."""
    if not saved or member.get("paused") or not (
        member.get("reminders") or member.get("change_alerts")
    ):
        return []
    from collections import Counter

    prefixes = Counter(row["url_hash"][:16] for row in academic)
    jobs = []
    for row in academic:
        identity = row["url_hash"]
        prefix = identity[:16]
        if (prefix not in saved or prefixes[prefix] != 1 or identity in hidden
                or row["status"] != "published" or row["closed_at"] or row["expired_at"]
                or excluded_by_audit(identity) or suppressed_public_alias(identity)
                or application_url_issue(row["apply_url"]) is not None
                or authentication_page_text(row["summary"])):
            continue
        deadline = parse_datetime(row["deadline"])
        verified = parse_datetime(row["last_verified_at"])
        if not deadline or deadline <= current or row["missing_404_at"]:
            continue
        fields = dict(row)
        stamp = deadline.astimezone(UTC).isoformat()
        revision = fields.get("deadline_changed_at") or ""
        changed = parse_datetime(fields.get("confirmed_change_at"))
        previous = parse_datetime(fields.get("previous_deadline"))
        change = False
        if (member.get("change_alerts") and previous and changed
                and current - timedelta(days=1) <= changed <= current):
            from ..core.official_vacancy import load_official_evidence

            proof = load_official_evidence(fields.get("official_evidence"))
            reviewed = parse_datetime(proof["verified_at"]) if proof else None
            change = bool(proof and reviewed and proof["method"] == "reviewed_official_source"
                          and changed <= reviewed <= current
                          and proof["source_url"] == row["apply_url"]
                          and parse_datetime(proof["facts"].get("deadline")) == deadline)
        if change and previous:
            label = f"{previous.astimezone(UTC).isoformat()} → {stamp}"
            key = f"reminder:change:{identity}:{stamp}:{revision}"
        elif (member.get("reminders") and deadline <= current + timedelta(days=1)
              and verified and current - timedelta(days=14) <= verified <= current):
            label = stamp
            key = f"reminder:24h:{identity}:{stamp}:{revision}"
        else:
            continue
        jobs.append({
            "key": key,
            "category": Router.kind_for_row(row), "scope": "",
            "title": row["title"], "employer": row["institution"],
            "location": ", ".join(x for x in (row["city"], row["country"]) if x),
            "url": row["apply_url"], "reminder": label, "due_at": stamp,
        })
    return sorted(jobs, key=lambda job: job["due_at"])


def matching(member: dict[str, Any], academic: list[sqlite3.Row],
             careers: list[dict[str, str]], *, preview: bool = False,
             lookback_days: int = 14,
             ) -> list[dict[str, str]]:
    """Preview a selected history window without backfilling scheduled alerts."""
    if lookback_days not in LOOKBACK_DAYS:
        raise ValueError("Unsupported match-history window")
    # Notification eligibility remains on its existing 14-day policy.
    current = datetime.now(UTC)
    cutoff = current - timedelta(days=lookback_days if preview else 14)
    jobs: list[dict[str, str]] = []
    for row in academic:
        if row["status"] != "published" or row["closed_at"] or row["expired_at"]:
            continue
        # Do not privately send a record quarantined from public publication.
        if (excluded_by_audit(row["url_hash"])
                or suppressed_public_alias(row["url_hash"])
                or application_url_issue(row["apply_url"]) is not None
                or authentication_page_text(row["summary"])):
            continue
        deadline = parse_datetime(row["deadline"])
        if deadline and deadline < utcnow():
            continue
        when = str(row["published_at"] or "")
        parsed = _instant(when)
        kind = Router.kind_for_row(row)
        if (parsed is None or parsed < cutoff or
                not selected(member, kind, "", country=row["country"])):
            continue
        if not preview and not eligible(member, kind, "", when, country=row["country"]):
            continue
        jobs.append({
            "key": "academic:" + row["url_hash"], "category": kind,
            "title": row["title"], "employer": row["institution"],
            "location": ", ".join(x for x in (row["city"], row["country"]) if x),
            "scope": "", "first_seen_at": when, "source": "Collegeum",
            "url": row["apply_url"],
        })
    # Avoid showing already-stored, provably off-field doctoral records to
    # private subscribers. Do not mutate their journal or delivery receipts.
    from ..ingest.life_sciences import historical_life_title_disqualified

    for job in careers:
        if (
            job.get("category") == "life_sciences_phd"
            and historical_life_title_disqualified(
                str(job.get("title") or ""), str(job.get("url") or "")
            )
        ):
            continue
        if job.get("availability") == "closed":
            continue
        # Correct reviewed false API-index deadlines before deciding expiry.
        # This only changes the private view, never its durable receipt/journal.
        safe_job = sanitize_bern_historical_deadline(job)
        if not _career_deadline_not_passed(safe_job.get("deadline"), current):
            continue
        when = job["first_seen_at"]
        parsed = _instant(when)
        if (parsed and parsed >= cutoff and
                selected(member, job["category"], job["scope"]) and
                (preview or eligible(member, job["category"], job["scope"], when))):
            # Existing rows can retain old API index deadlines. Never mutate
            # the journal or receipts; sanitize the private result view only.
            jobs.append(safe_job)
    jobs.sort(key=lambda item: (
        _instant(item["first_seen_at"]) or datetime.min.replace(tzinfo=UTC),
        item.get("research_priority") == "focus",
        item["key"],
    ), reverse=True)
    return jobs


def render_alert(job: dict[str, str], lang: str = "en") -> str:
    """Format a safe, localized HTML notification with optional verified link."""
    from urllib.parse import urlsplit

    fa = lang == "fa"
    category = TOPIC_LABELS.get(job["category"], "Opportunity")
    if fa:
        category = {
            "predoc": "پیشادکتری / دستیار پژوهشی",
            "phd": "فرصت دکتری", "postdoc": "پسادکتری",
            "research": "پژوهشگر حرفه‌ای (دارای دکتری)",
            "life_sciences_phd": "دکتری علوم زیستی · اروپا",
            "data_scientist": "دانشمند داده",
            "data_analyst": "تحلیلگر داده",
            "econ_consulting": "مشاوره اقتصادی",
            "research_analyst": "تحلیلگر پژوهش",
        }.get(job["category"], "فرصت شغلی")
    location = job.get("location") or ("مکان نامشخص" if fa else "Location not specified")
    scope = (
        ("دورکاری جهانی" if job["scope"] == "remote" else "داخل ایران")
        if fa and job.get("scope") else
        ("دانشگاهی" if fa else CAREER_SCOPES.get(job.get("scope", ""), "Academic"))
    )
    parts = [
        f"<b>{escape(category)}</b>",
        f"<b>{escape(job['title'][:175])}</b>",
        f"🏢 {escape(job['employer'][:140])}",
        f"📍 {escape(location[:130])}",
        f"📌 {escape(scope)}",
        ("منبع: " if fa else "via ") + escape(job.get("source", "Collegeum")[:60]),
    ]
    if job.get("reminder"):
        label = "مهلت ذخیره شده" if fa else "Saved deadline"
        parts.insert(0, f"⏰ {label} · {escape(job['reminder'])}")
    url = job.get("url", "")
    try:
        parsed = urlsplit(url)
        valid = parsed.scheme == "https" and bool(parsed.hostname) and (
            len(url) <= 1024
        )
    except ValueError:
        valid = False
    # Discovery is not availability verification. The majority of career
    # sources do not expose a reliable per-vacancy active/closed API; mark
    # these alerts as unverified rather than implying a confirmed opening.
    # Academic publication rows use a separate checked-vacancy lifecycle.
    is_career = (
        str(job.get("key", "")).startswith("career:")
        or job["category"] in CAREER_TOPICS
        or job["category"] == "life_sciences_phd"
    )
    if is_career and job.get("availability") not in ("active", "closed"):
        parts.append("ℹ️ " + (
            "فعال بودن این فرصت تأیید نشده است؛ وضعیت را در وب‌سایت کارفرما بررسی کنید."
            if fa else
            "Availability has not been verified; confirm the vacancy on the employer site."
        ))
    if job["category"] == "life_sciences_phd":
        if job.get("research_priority") == "focus":
            parts.append("🎯 " + (
                "مطالعهٔ بسیار مرتبط با علایق پژوهشی" if fa
                else "Priority research-interest match"
            ))
        parts.append("ℹ️ " + (
            "تأمین مالی، حقوق و شهریه تأیید نشده‌اند."
            if fa else "Funding, salary and tuition are not verified."
        ))
    if valid:
        parts.append(
            f'<a href="{escape(url, quote=True)}">'
            + ("مشاهده فرصت" if fa else "View opportunity") + "</a>"
        )
    return "\n".join(parts)


 

