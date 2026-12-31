"""Build the public application calendar from audited evidence."""
from __future__ import annotations

import hashlib
import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import urlsplit

from tools.audit_phd_admissions import PUBLIC, SEEDS, audit_catalogues, read_catalogue
from tools.update_phd_admissions import cutoff_time


def _text(value: str) -> str:
    return (" ".join(value.split()).replace("\\", "\\\\")
            .replace(",", "\\,").replace(";", "\\;"))


def _fold(line: str) -> str:
    parts = [""]
    for char in line:
        if len((parts[-1] + char).encode()) > 75:
            parts.append(" ")
        parts[-1] += char
    return "\r\n".join(parts)


def _start(day: date, excerpt: str, now: datetime) -> str | None:
    """Keep local calendar days. Convert clock times only with an explicit zone."""
    if not re.search(r"\d{1,2}:\d{2}|\d\s*[ap]\.?m\b", excerpt, re.I):
        return f"DTSTART;VALUE=DATE:{day:%Y%m%d}"
    start = cutoff_time(day, excerpt)
    return f"DTSTART:{start:%Y%m%dT%H%M%SZ}" if start and start > now else None


def _application_cutoff(row: dict, item: dict, day: date) -> bool:
    excerpt = item["evidence_excerpt"]
    if re.search(r"international applicant|domestic applicant", excerpt, re.I):
        return False
    dates = row.get("admissions_profile", {}).get("deadlines", [])
    if dates:
        return any(d["kind"] == "application" and d["status"] == "current"
                   and d["date"] == day.isoformat() and not d["scope"].keys() - {"intake"}
                   for d in dates)
    return bool(re.search(r"\bapplications?\b", excerpt, re.I)) and not re.search(
        r"\b(priority|reference|documents?|enrol[l]?ment|funding|round)\b", excerpt, re.I
    )


def render(public: dict, report: dict, now: datetime) -> bytes:
    rows = {r["programme_id"]: r for r in public["programmes"]}
    routes: dict[str, list] = {}
    for item in report["programmes"]:
        if not item["current_deadline_confirmed"]:
            continue
        row = rows[item["programme_id"]]
        routes.setdefault(row["application_route_id"], []).append((row, item))
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Collegeum//Admissions//EN",
             "X-WR-CALNAME:Collegeum verified PhD application dates"]
    for route, group in sorted(routes.items()):
        if not route or len({i["deadline_iso"] for _, i in group}) != 1:
            continue
        row, item = min(group, key=lambda pair: pair[0]["programme_id"])
        day = date.fromisoformat(item["deadline_iso"])
        url = item["evidence_url"]
        excerpt = item["evidence_excerpt"]
        if (urlsplit(url).scheme != "https"
                or any(c.isspace() for c in url)):
            continue
        # Do not silently convert timed or applicant-specific cutoffs to all-day events.
        starts = {_start(day, member["evidence_excerpt"], now) for _, member in group}
        if len(starts) != 1 or None in starts:
            continue
        start = starts.pop()
        if not start or (start.startswith("DTSTART;VALUE=DATE:") and day < now.date()):
            continue
        if not all(_application_cutoff(programme, proof, day) for programme, proof in group):
            continue
        stamp = datetime.fromisoformat(item["checked_at"]).astimezone(UTC)
        uid = hashlib.sha256(route.encode()).hexdigest()
        names = " / ".join(sorted({i["institution"] for _, i in group}))
        lines.extend(["BEGIN:VEVENT", f"UID:{uid}@collegeum",
                      f"DTSTAMP:{stamp:%Y%m%dT%H%M%SZ}", f"LAST-MODIFIED:{stamp:%Y%m%dT%H%M%SZ}",
                      start, "TRANSP:TRANSPARENT",
                      "SUMMARY:" + _text(f"{names} – PhD application deadline"),
                      "DESCRIPTION:" + _text(excerpt), "URL:" + url, "END:VEVENT"])
    lines.append("END:VCALENDAR")
    return ("\r\n".join(map(_fold, lines)) + "\r\n").encode()


if __name__ == "__main__":
    now = datetime.now(UTC)
    public = read_catalogue(PUBLIC)
    audit = audit_catalogues(read_catalogue(SEEDS), public, now=now)
    Path(sys.argv[1]).write_bytes(render(public, audit, now))
