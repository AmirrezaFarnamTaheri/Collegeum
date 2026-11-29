"""Strict adapters for explicitly dated, reviewed official admissions layouts.

All dates are read from live institutional HTML; no calendar overrides.
"""
from __future__ import annotations

import re
from datetime import date
from urllib.parse import urlsplit

_EMPTY = ("no_explicit_deadline", None, None)
_AMBIGUOUS = ("ambiguous_deadline", None, None)


def _choose(candidates, now, incomplete=False):
    current = [(day, excerpt) for day, excerpt in candidates
               if now.date() <= day <= date(now.year + 2, 12, 31)]
    if len({day for day, _ in current}) > 1 or (current and incomplete):
        return _AMBIGUOUS
    if not current:
        return _EMPTY
    day, excerpt = current[0]
    return "verified", day.isoformat(), excerpt[:180]


def collect_deadline(parser, *, now, source_url, date_pattern, parse_date):
    source = urlsplit(source_url or "")
    host = (source.hostname or "").lower().removeprefix("www.")
    path = source.path.rstrip("/")
    route = (host, path)
    known = {
        ("gsas.harvard.edu", "/program/economics"),
        ("econ.au.dk",
         "/about-us/news-and-events/single-event-item/artikel/phd-information-meeting"),
        ("cemfi.es", "/programs/phd/admissions.asp"),
    }
    if route not in known:
        return None
    if (source.scheme != "https" or source.username or source.password
            or source.port not in (None, 443)):
        return _EMPTY

    if host == "gsas.harvard.edu":
        if not any(re.fullmatch(r"Economics", h, re.I) for h in parser.headings):
            return _EMPTY
        sections = re.findall(
            r"\bAPPLICATION DEADLINE\s+Degrees Offered\s+"
            r"Doctor of Philosophy\s*\(PhD\)\s+Deadline\s+(.+?)(?:\s+CONTACT\b|$)",
            parser.text(), re.I,
        )
        candidates = []
        incomplete = False
        for field in sections:
            match = date_pattern.match(field)
            day = parse_date(match) if match else None
            if day is None or not re.fullmatch(
                r"\s*\|\s*\d{1,2}:\d{2}\s*(?:am|pm)\s*", field[match.end():], re.I,
            ):
                incomplete = True
                continue
            candidates.append((day, f"Economics PhD application deadline: {match.group()}"))
        return _choose(candidates, now, incomplete)

    # The department's public information page explicitly identifies the
    # Economics doctoral programme and its application deadline. The central
    # assessment calendar alone does not establish Economics applicability.
    if host == "econ.au.dk":
        if not re.search(
            r"\bPhD programme in Economics and Business Economics at Aarhus BSS\b",
            parser.text(), re.I,
        ):
            return _EMPTY
        candidates = []
        incomplete = False
        for block in parser.blocks:
            role = re.match(r"Next application deadline for PhD:\s*", block, re.I)
            if not role:
                continue
            match = date_pattern.match(block, role.end())
            day = parse_date(match) if match else None
            if day is None or not re.fullmatch(r"\s*\.?\s*", block[match.end():]):
                incomplete = True
                continue
            candidates.append((day, block))
        return _choose(candidates, now, incomplete)

    # CEMFI's integrated doctoral coursework route has a separate funding
    # cutoff and a separate direct-to-research application. Never confuse them.
    if not (any(re.fullmatch(r"Doctoral Program", h, re.I) for h in parser.headings)
            and re.search(r"doctoral studies at CEMFI,\s*starting with the coursework stage",
                          parser.text(), re.I)):
        return _EMPTY
    candidates = []
    incomplete = False
    for block in parser.blocks:
        label = re.match(r"Calendar[.]\s*Applications are open from\s+", block, re.I)
        if not label:
            continue
        opening = date_pattern.match(block, label.end())
        if not opening:
            incomplete = True
            continue
        connector = re.match(r"\s+until\s+", block[opening.end():], re.I)
        closing = (date_pattern.match(block, opening.end() + connector.end())
                   if connector else None)
        start = parse_date(opening)
        day = parse_date(closing) if closing else None
        if not start or not day or start > day:
            incomplete = True
            continue
        if not re.match(r"[.]\s+Early applications are strongly encouraged[.]",
                        block[closing.end():], re.I):
            incomplete = True
            continue
        candidates.append((
            day, f"CEMFI doctoral coursework application deadline: {closing.group()}",
        ))
    return _choose(candidates, now, incomplete)
