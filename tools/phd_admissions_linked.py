"""Explicit same-origin companion pages for programme-scoped admission calendars.

The registry stores reviewed official paths, never dates. Both pages must have
been fetched and passed the normal robots and HTML integrity checks in the same
investigation. A shared calendar alone cannot verify an Economics doctorate.
"""
from __future__ import annotations

import re
from datetime import date
from urllib.parse import urlsplit

_EMPTY = ("no_explicit_deadline", None, None)
_AMBIGUOUS = ("ambiguous_deadline", None, None)

_HKU = ("fbeo.fbe.hku.hk", "/phd/admissions/admission-application-and-tuition-fee")
_HKU_SCOPE = ("fbeo.fbe.hku.hk", "/phd/programmes/fields-of-study")
_LINGNAN = ("ln.edu.hk", "/rpg/admission/list-of-programmes")
_LINGNAN_CAL = ("ln.edu.hk", "/rpg/admission/application-for-admission")
_BARCELONA = ("ub.edu", "/school-economics/phd-in-economics")
_BARCELONA_CAL = ("ub.edu", "/school-economics/apply-now-phd")
_COMPANIONS = {
    _HKU: "https://fbeo.fbe.hku.hk/phd/programmes/fields-of-study",
    _LINGNAN: "https://www.ln.edu.hk/rpg/admission/application-for-admission",
    _BARCELONA: "https://www.ub.edu/school-economics/apply-now-phd/",
}
_LINKED_ROUTES = {
    _HKU, _HKU_SCOPE, _LINGNAN, _LINGNAN_CAL, _BARCELONA, _BARCELONA_CAL,
}


def _route(url):
    try:
        parsed = urlsplit(url or "")
        if (parsed.scheme != "https" or parsed.username or parsed.password
                or parsed.port not in (None, 443) or parsed.query):
            return None
        return (parsed.hostname or "").lower().removeprefix("www."), parsed.path.rstrip("/")
    except ValueError:
        return None


def companion_url(url):
    """Only a reviewed exact route may reserve one of the existing page slots."""
    return _COMPANIONS.get(_route(url))


def requires_linked_scope(url):
    return _route(url) in _LINKED_ROUTES


def _choose(candidates, now, *, next_round=False):
    if not candidates:
        return _EMPTY
    unique = {day for day, _ in candidates}
    if len(unique) != len(candidates) and next_round:
        return _AMBIGUOUS
    if not next_round and len(unique) > 1:
        return _AMBIGUOUS
    future = [(day, excerpt) for day, excerpt in candidates
              if now.date() <= day <= date(now.year + 2, 12, 31)]
    if not future:
        return _EMPTY
    day, excerpt = min(future, key=lambda item: item[0])
    return "verified", day.isoformat(), excerpt[:180]


def _hku(calendar, scope, now, date_pattern, parse_date):
    if not ("Fields of Study" in scope.headings
            and re.search(r"research postgraduate students.*six distinct fields of study",
                          scope.text(), re.I)
            and any(len(row) >= 2 and row[0].strip() == "Economics"
                    for table in scope.tables for row in table)):
        return _EMPTY
    if not ("Admission, Application and Tuition Fee" in calendar.headings
            and re.search(r"University of Hong Kong.*full-time PhD programme.*"
                          r"six distinct fields of study", calendar.text(), re.I)):
        return _EMPTY
    candidates = []
    for block in calendar.blocks:
        label = re.search(r"\bMain Round application is available through\s+", block, re.I)
        if not label:
            continue
        match = date_pattern.match(block, label.end())
        day = parse_date(match) if match else None
        if day is None or not re.match(r"\s*(?:[.]|$)", block[match.end():]):
            return _EMPTY
        candidates.append((day, block[label.start():match.end()]))
    return _choose(candidates, now)


def _lingnan(scope, calendar, now, date_pattern, parse_date):
    if not ("List of Programmes" in scope.headings
            and "Lingnan University offers the following research postgraduate programmes"
            in scope.text()
            and any(re.fullmatch(r"MPhil\s*/\s*PhD in Economics", block, re.I)
                    for block in scope.blocks)):
        return _EMPTY
    if not ("Application for Admission" in calendar.headings
            and re.search(r"admission to MPhil/PhD programmes\s+through Direct Admissions",
                          calendar.text(), re.I)):
        return _EMPTY
    candidates = []
    for table in calendar.tables:
        if not table or not any(re.fullmatch(r"Application Period\s*1?", cell, re.I)
                                for cell in table[0]):
            continue
        for row in table[1:]:
            if not row or not re.fullmatch(r"Main Round\s*\*?", row[0], re.I):
                continue
            if len(row) != 2:
                return _EMPTY
            opening = date_pattern.match(row[1])
            if not opening:
                return _EMPTY
            connector = re.match(r"\s+to\s+", row[1][opening.end():], re.I)
            closing = (date_pattern.match(row[1], opening.end() + connector.end())
                       if connector else None)
            start = parse_date(opening)
            day = parse_date(closing) if closing else None
            if not start or not day or day < start:
                return _EMPTY
            if not re.fullmatch(r"\s*(?:\(Hong Kong Time 11:59 p[.]m[.]\))?\s*",
                                row[1][closing.end():], re.I):
                return _EMPTY
            candidates.append((day, f"Direct Admissions Main Round: {row[1]}"))
    return _choose(candidates, now)


def _barcelona(scope, calendar, now, date_pattern, parse_date):
    if not (re.search(r"\bPhD in Economics\b", scope.text(), re.I)
            and "How to apply?" in calendar.headings
            and re.search(r"doctoral programme in Economics at the University of Barcelona",
                          calendar.text(), re.I)
            and re.search(r"Formal applications for the 20\d{2}-20\d{2} academic year",
                          calendar.text(), re.I)
            and re.search(r"Applications for the 20\d{2}-20\d{2} academic year have two periods",
                          calendar.text(), re.I)):
        return _EMPTY
    candidates = []
    labels = []
    for block in calendar.blocks:
        label = re.match(r"(First|Second) period:\s*From\s+"
                         r"[A-Za-z]+\s+\d{1,2}\s+to\s+", block, re.I)
        if not label:
            continue
        match = date_pattern.match(block, label.end())
        day = parse_date(match) if match else None
        if not day or not re.match(r"\s*[.]\s+Resolutions on\b", block[match.end():], re.I):
            return _EMPTY
        labels.append(label.group(1).lower())
        candidates.append((day, f"Formal applications — {block[:match.end()]}"))
    if labels != ["first", "second"] or len(candidates) != 2:
        return _EMPTY
    if candidates[0][0] >= candidates[1][0]:
        return _AMBIGUOUS
    return _choose(candidates, now, next_round=True)


def collect_linked_deadline(root, pages, *, now, date_pattern, parse_date):
    """Return a result and its dated source URL, using only successful fetches."""
    key = _route(root)
    if key not in _COMPANIONS:
        return None
    pair = _route(_COMPANIONS[key])
    by_route = {}
    for url, parser in pages.items():
        route = _route(url)
        if route in {key, pair}:
            if route in by_route:
                return _AMBIGUOUS, None
            by_route[route] = (url, parser)
    if key not in by_route or pair not in by_route:
        return _EMPTY, None
    main_url, main = by_route[key]
    other_url, other = by_route[pair]
    if key == _HKU:
        return _hku(main, other, now, date_pattern, parse_date), main_url
    if key == _LINGNAN:
        return _lingnan(main, other, now, date_pattern, parse_date), other_url
    if key == _BARCELONA:
        return _barcelona(main, other, now, date_pattern, parse_date), other_url
    return None
