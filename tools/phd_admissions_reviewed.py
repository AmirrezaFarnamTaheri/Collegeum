"""Strict adapters for explicitly dated, reviewed official admissions layouts.

All dates are read from live institutional HTML; no calendar overrides.
"""
from __future__ import annotations

import re
from datetime import date
from urllib.parse import parse_qs, urlsplit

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
        ("bss.au.dk", "/en/research/phd/application/assessment-procedure"),
        ("apply.dal.ca", "/portal/program-explorer"),
        ("cemfi.es", "/programs/phd/admissions.asp"),
    }
    if route not in known:
        return None
    if (source.scheme != "https" or source.username or source.password
            or source.port not in (None, 443)):
        return _EMPTY

    def strip_weekday(raw):
        # Dalhousie's table prints a weekday before the full calendar date.
        return re.sub(
            r"^(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s*",
            "", raw.strip(), flags=re.I,
        )
    def full_day(raw):
        match = date_pattern.fullmatch(strip_weekday(raw))
        return parse_date(match) if match else None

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

    if host == "bss.au.dk":
        if not any(re.fullmatch(r"Assessment procedure", h, re.I) for h in parser.headings):
            return _EMPTY
        header = ["Deadline", "Assessment", "Decision informed to applicants",
                  "Earliest start date*"]
        table_days = set()
        for table in parser.tables:
            if not table or table[0] != header:
                continue
            for row in table[1:]:
                if len(row) != len(header):
                    return _EMPTY
                day = full_day(row[0])
                if day is None:
                    return _EMPTY
                table_days.add(day)
        candidates = []
        for block in parser.blocks:
            label = re.match(r"The general call is open for applications from\s+", block, re.I)
            if not label:
                continue
            opening = date_pattern.match(block, label.end())
            if not opening:
                return _EMPTY
            connector = re.match(r"\s+to\s+", block[opening.end():], re.I)
            if not connector:
                return _EMPTY
            closing = date_pattern.match(block, opening.end() + connector.end())
            start = parse_date(opening)
            day = parse_date(closing) if closing else None
            if not start or not day or day < start or day not in table_days:
                return _AMBIGUOUS
            if not re.fullmatch(r"\s+at\s+\d{1,2}[.:]\d{2}\s+CET[.]?",
                                block[closing.end():], re.I):
                return _EMPTY
            candidates.append((day, f"General PhD call application deadline: {closing.group()}"))
        return _choose(candidates, now)

    if host == "apply.dal.ca":
        if parse_qs(source.query) != {"cmd": ["details_page"], "program": ["PHD-ECON"]}:
            return _EMPTY
        if not any(re.fullmatch(r"Economics\s*\(PhD\)", h, re.I) for h in parser.headings):
            return _EMPTY
        header = ["Term", "Application Opens", "International Applicant Deadline",
                  "Canadian Applicant Deadline"]
        candidates = []
        incomplete = False
        for table in parser.tables:
            if not table or table[0] != header:
                continue
            for row in table[1:]:
                if len(row) != len(header):
                    incomplete = True
                    continue
                term = re.fullmatch(r"(20\d{2}) September", row[0])
                if not term:
                    incomplete = True
                    continue
                intake = date(int(term[1]), 9, 1)
                if intake < now.date():
                    continue
                international, canadian = full_day(row[2]), full_day(row[3])
                if international is None or canadian is None:
                    incomplete = True
                    continue
                if international != canadian:
                    return _AMBIGUOUS
                if international > intake:
                    incomplete = True
                    continue
                candidates.append((international, "Economics PhD application deadline: "
                                   + strip_weekday(row[2])))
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
        candidates.append((day, f"CEMFI doctoral coursework application deadline: {closing.group()}"))
    return _choose(candidates, now, incomplete)
