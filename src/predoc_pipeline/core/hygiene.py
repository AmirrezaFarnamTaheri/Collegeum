"""Repairs for stored listings, applied on every run.

The committed journal is generated, so a hand edit would be overwritten. Each
repair is idempotent and deliberately narrow: when in doubt, the row stays as it
is.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from .identity import normalize_institution
from .timeparse import parse_datetime, utcnow

_COUNTRY_ALIASES = {
    "usa": "United States", "us": "United States",
    "united states of america": "United States", "uk": "United Kingdom",
}
# Only employers and places that identify a country beyond reasonable doubt.
_COUNTRY_EVIDENCE = (
    (re.compile(r"national bureau of economic research", re.I), "United States"),
    (re.compile(r"ho chi m[i]?nh|vietnam", re.I), "Vietnam"),
)
# Words that many different adverts at one employer share.
_GENERIC_TITLE_WORDS = frozenset({
    "a", "all", "and", "assistant", "associate", "at", "doctoral", "fellow", "for", "full",
    "genders", "in", "of", "officer", "position", "pre", "predoc", "predoctoral",
    "professional", "research", "researcher", "specialist", "staff", "technical", "the", "time",
    "university", "welcome",
})
DUPLICATE_REASON = "undated copy of an advert past its deadline"


def _country(row: Any) -> str:
    stored = (row["country"] or "").strip()
    if stored:
        return _COUNTRY_ALIASES.get(stored.lower().replace(".", ""), stored)
    evidence = f"{row['title']} {row['institution']}"
    return next((name for pattern, name in _COUNTRY_EVIDENCE if pattern.search(evidence)), "")


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", re.sub(r"\([^)]*\)", " ", (text or "").casefold()))


def _advert_key(row: Any) -> tuple[str, str]:
    # Drop "(LSE)" and a trailing " - School of ..." so one employer matches itself.
    employer = re.sub(r"\([^)]*\)", " ", row["institution"] or "").split(" - ")[0]
    employer = employer.replace("Universität", "University")
    words = set(_words(normalize_institution(employer))) - {"the", "of"}
    return " ".join(_words(row["title"])), " ".join(sorted(words))


def _distinctive(title: str) -> bool:
    return len(set(_words(title)) - _GENERIC_TITLE_WORDS) >= 2


def _same_advert(undated: Any, dated: Any) -> bool:
    """A distinctive title, or two records first found within a day of each other."""
    if _distinctive(undated["title"]):
        return True
    first, other = (parse_datetime(r["first_seen_at"]) for r in (undated, dated))
    return bool(first and other and abs((first - other).total_seconds()) <= 86400)


def _closed_copies(rows: list[Any]) -> list[int]:
    groups: dict[tuple[str, str], list[Any]] = defaultdict(list)
    for row in rows:
        if row["status"] == "published":
            groups[_advert_key(row)].append(row)
    found = []
    for (title, employer), group in groups.items():
        if not title or not employer:
            continue
        dated = [r for r in group if r["deadline"]]
        undated = [r for r in group if not r["deadline"]]
        # More than one undated record, or differing dates, means several vacancies.
        if len(undated) != 1 or len({r["deadline"][:10] for r in dated}) != 1:
            continue
        copy, original = undated[0], dated[0]
        deadline = parse_datetime(original["deadline"])
        seen = parse_datetime(copy["last_seen_at"])
        if (copy["closed_at"] or not deadline or deadline.date() >= utcnow().date()
                or not seen):
            continue
        # Job boards keep showing a closed advert for a while. Allow that only for
        # a distinctive title; a generic one seen later may be a new vacancy.
        lag = (seen.date() - deadline.date()).days
        if lag <= (14 if _distinctive(copy["title"]) else 0) and _same_advert(copy, original):
            found.append(int(copy["id"]))
    return found


def repair_listings(db: Any) -> dict[str, int]:
    """Normalise countries and close undated copies of expired adverts."""
    rows = db.conn.execute("SELECT * FROM listings").fetchall()
    countries = [
        (new, row["id"]) for row in rows if (new := _country(row)) != (row["country"] or "")
    ]
    with db.transaction():
        db.conn.executemany("UPDATE listings SET country=? WHERE id=?", countries)
    copies = _closed_copies(rows)
    for listing_id in copies:
        db.mark_closed(listing_id, DUPLICATE_REASON)
    return {"countries": len(countries), "duplicates_closed": len(copies)}
