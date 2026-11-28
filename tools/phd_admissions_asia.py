"""Interpret reviewed Asian Economics doctoral admissions timetables.

No stored date overrides or network access. Exact source routes, programme
identity and complete application-submission roles are required together.
"""
from __future__ import annotations

import re
from datetime import date
from urllib.parse import urlsplit

_YEARLESS_OPEN = re.compile(
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\.?\s+(?:0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?"
    r"(?:\s*\((?:\d{1,2}(?::\d{2})?\s*(?:am|pm)/)?"
    r"(?:Mon(?:day)?|Tue(?:sday)?|Wed(?:nesday)?|Thu(?:rs(?:day)?)?|"
    r"Fri(?:day)?|Sat(?:urday)?|Sun(?:day)?)\))?",
    re.I,
)



_EMPTY = ("no_explicit_deadline", None, None)


def _cuhk_deadline(parser, *, now, date_pattern, parse_date):
    """Read the regular applicant cutoff, not the separate HKPFS or reference date."""
    if not any(re.fullmatch(
        r"Doctor of Philosophy \(PhD\) in Economics", heading, re.I,
    ) for heading in parser.headings):
        return _EMPTY
    text = parser.text()
    sections = re.findall(
        r"\bApplication Deadline:\s*(.{1,400}?)\s+Guaranteed Assistantship\b",
        text, re.I,
    )
    if len(sections) != 1:
        return _EMPTY
    roles = re.fullmatch(
        r"HKPFS applications:\s*(.*?)\s+Non-HKPFS applications:\s*(.+)",
        sections[0], re.I,
    )
    if not roles or not roles[1].strip():
        return _EMPTY
    regular = roles[2].strip()
    clock = re.match(r"\d{1,2}:\d{2}\s*(?:am|pm)\s+", regular, re.I)
    date_text = regular[clock.end():] if clock else regular
    match = date_pattern.fullmatch(date_text)
    day = parse_date(match) if match else None
    if day is None or not now.date() <= day <= date(now.year + 2, 12, 31):
        return _EMPTY
    return "verified", day.isoformat(), f"Application Deadline: Non-HKPFS applications: {regular}"


def _hkbu_deadline(parser, *, now, date_pattern, parse_date):
    """Distinguish the main regular round from a quota-dependent clearing round."""
    if not any(re.fullmatch(
        r"Doctor of Philosophy \(Department of Accountancy, Economics and Finance\)",
        heading, re.I,
    ) for heading in parser.headings):
        return _EMPTY
    text = parser.text()
    years = set(re.findall(r"\bYear of Entry\s+(20\d{2})\s+September\b", text, re.I))
    if len(years) != 1 or re.search(r"\bSchool of Business\s+CLOSED\b", text, re.I):
        return _EMPTY
    year = int(next(iter(years)))
    if not re.search(
        rf"\bImportant Application Dates for Academic Year\s+{year}/{(year + 1) % 100:02d}\b",
        text, re.I,
    ):
        return _EMPTY
    labels = ["regular research postgraduate programmes", "hong kong phd fellowship scheme"]
    candidates = []
    incomplete = False
    for table in parser.tables:
        if not table or [cell.casefold() for cell in table[0][-2:]] != labels:
            continue
        for row in table[1:]:
            if not row or row[0].casefold() != "application deadline":
                continue
            if len(row) != 3:
                incomplete = True
                continue
            match = date_pattern.fullmatch(row[1].strip())
            day = parse_date(match) if match else None
            if day is None or day.year not in {year - 1, year} or day >= date(year, 9, 1):
                incomplete = True
                continue
            candidates.append(day)
    if len(set(candidates)) > 1 or (candidates and incomplete):
        return "ambiguous_deadline", None, None
    if candidates and now.date() <= candidates[0] <= date(now.year + 2, 12, 31):
        day = candidates[0]
        evidence = (
            f"Academic Year {year}/{(year + 1) % 100:02d} — Regular Research Postgraduate "
            f"Programmes: Application Deadline {day.isoformat()}"
        )
        return "verified", day.isoformat(), evidence
    return _EMPTY


def collect_deadline(parser, *, now, source_url, date_pattern, parse_date):
    """Return None for an unhandled route; handled sources fail closed."""
    source = urlsplit(source_url or "")
    host = (source.hostname or "").lower().removeprefix("www.")
    route = (host, source.path.rstrip("/"))
    hong_kong = {
        ("admission.econ.cuhk.edu.hk", "/pg/phd-economics"): _cuhk_deadline,
        (
            "gs.hkbu.edu.hk",
            "/programmes/doctor-of-philosophy-department-of-accountancy-economics-and-finance",
        ): _hkbu_deadline,
    }.get(route)
    if hong_kong is not None:
        if source.scheme != "https" or source.username or source.password:
            return _EMPTY
        return hong_kong(parser, now=now, date_pattern=date_pattern, parse_date=parse_date)
    if route != ("econ.kyoto-u.ac.jp", "/kueac/application/doctoral"):
        return None
    empty = ("no_explicit_deadline", None, None)
    if source.scheme != "https" or source.username or source.password:
        return empty
    text = parser.text()
    if not (
        "Application Procedures for Doctoral Programme" in parser.headings
        and "International Graduate Programme for East Asia Sustainable "
        "Economic Development Studies" in text
        and re.search(r"Graduate School of Economics", text, re.I)
        and any(re.fullmatch(
            r"Overall Schedule for Application and Selection\s*"
            r"\(Date and Time\s*:\s*JST\)", value,
        ) for tag, value in parser.tagged_blocks if tag in {"h2", "h3", "h4"})
    ):
        return empty

    # Official page reviewed 2026-11-24:
    # https://www.econ.kyoto-u.ac.jp/kueac/application/doctoral/
    # The dated range and its role share a table row. "Application Documents"
    # here denotes the complete formal application, paired with the exam fee;
    # separate AAO screening, reference or decision deadlines do not qualify.
    role = (
        "Submission of Application Documents and Examination Fee Payment "
        "(via Online Application System)"
    )
    candidates = []
    incomplete = False
    for table in parser.tables:
        for row in table:
            if len(row) != 2 or row[1] != role:
                continue
            endpoints = re.split(r"[～〜–—]|\bto\b", row[0], flags=re.I)
            if len(endpoints) != 2:
                incomplete = True
                continue
            closing = endpoints[1].strip()
            match = date_pattern.match(closing)
            day = parse_date(match) if match else None
            opening = endpoints[0].strip()
            opening_match = date_pattern.fullmatch(opening)
            opening_day = parse_date(opening_match) if opening_match else None
            if day is None or not re.fullmatch(
                r"\s*[“\"']?Strict Deadline[”\"']?\s*", closing[match.end():], re.I,
            ) or (
                opening_match is not None and (opening_day is None or opening_day > day)
            ) or (
                opening_match is None and not _YEARLESS_OPEN.fullmatch(opening)
            ):
                incomplete = True
                continue
            if now.date() <= day <= date(now.year + 2, 12, 31):
                # Preserve the university's actual date/role text, including
                # its time and weekday; do not synthesize an inferred year.
                candidates.append((day.isoformat(), f"{row[0]} — {row[1]}"[:180]))
    if len({day for day, _ in candidates}) > 1 or (candidates and incomplete):
        return "ambiguous_deadline", None, None
    if candidates:
        return "verified", candidates[0][0], candidates[0][1]
    return empty
