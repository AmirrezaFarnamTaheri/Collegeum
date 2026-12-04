"""Explicit same-origin companion pages for programme-scoped admission calendars.

The registry stores reviewed official paths, never dates. Both pages must have
been fetched and passed the normal robots and HTML integrity checks in the same
investigation. A shared calendar alone cannot verify an Economics doctorate.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from urllib.parse import urljoin, urlsplit

_EMPTY = ("no_explicit_deadline", None, None)
_AMBIGUOUS = ("ambiguous_deadline", None, None)

_HKU = ("fbeo.fbe.hku.hk", "/phd/admissions/admission-application-and-tuition-fee")
_HKU_SCOPE = ("fbeo.fbe.hku.hk", "/phd/programmes/fields-of-study")
_LINGNAN = ("ln.edu.hk", "/rpg/admission/list-of-programmes")
_LINGNAN_CAL = ("ln.edu.hk", "/rpg/admission/application-for-admission")
_BARCELONA = ("ub.edu", "/school-economics/phd-in-economics")
_BARCELONA_CAL = ("ub.edu", "/school-economics/apply-now-phd")
_IP_PARIS = ("ip-paris.fr", "/en/education/phd-track/phd-track-economics")
_IP_PARIS_CAL = ("ip-paris.fr", "/en/education/graduate-programs/phd-track")
_TSE = ("tse-fr.eu", "/doctoral-program")
_TSE_CAL = ("tse-fr.eu", "/master-economic-theory-and-econometrics")
_COMPANIONS = {
    _HKU: "https://fbeo.fbe.hku.hk/phd/programmes/fields-of-study",
    _LINGNAN: "https://www.ln.edu.hk/rpg/admission/application-for-admission",
    _BARCELONA: "https://www.ub.edu/school-economics/apply-now-phd/",
    _IP_PARIS: "https://www.ip-paris.fr/en/education/graduate-programs/phd-track",
    _TSE: "https://www.tse-fr.eu/master-economic-theory-and-econometrics",
}
_LINKED_ROUTES = {
    _HKU, _HKU_SCOPE, _LINGNAN, _LINGNAN_CAL, _BARCELONA, _BARCELONA_CAL,
    _IP_PARIS, _IP_PARIS_CAL, _TSE, _TSE_CAL,
}


_BONN = ("econ.uni-bonn.de", "/bgse/en/doctoral-program/program-overview")
_BONN_HOME = ("econ.uni-bonn.de", "/bgse/en")
_BONN_ARTICLE = re.compile(
    r"/(?:de/nachrichten|en/news)/apply-now-bgse-application-portal-open-for-(20\d{2})-intake"
)
_HANKEN = ("hanken.fi", "/en/apply/application/phd-programme")
_HANKEN_SCOPE = ("hanken.fi", "/en/apply/programmes/phd-programme")
_HANKEN_CAL = ("hanken.fi", "/en/apply/application/phd-programme/application-step-step")
_LISBON = ("iseg.ulisboa.pt", "/secretaria/en/applications/doctoral-applications")
_LISBON_SCOPE = ("iseg.ulisboa.pt", "/en/study/phd/economics")
_KCL = ("kcl.ac.uk", "/business/research/phd-pages/phd-home")
_KCL_SCOPE = ("kcl.ac.uk", "/study/postgraduate-research/areas/economics-research-phd")
_KCL_CAL = (_KCL_SCOPE[0], _KCL_SCOPE[1] + "/how-to-apply")
_DURABLE_COMPANIONS = {
    _BONN: ("https://www.econ.uni-bonn.de/bgse/en",),
    _HANKEN: (
        "https://www.hanken.fi/en/apply/programmes/phd-programme",
        "https://www.hanken.fi/en/apply/application/phd-programme/application-step-step",
    ),
    _LISBON: ("https://www.iseg.ulisboa.pt/en/study/phd/economics/",),
    _KCL: (
        "https://www.kcl.ac.uk/study/postgraduate-research/areas/economics-research-phd",
        "https://www.kcl.ac.uk/study/postgraduate-research/areas/"
        "economics-research-phd/how-to-apply",
    ),
}
_DURABLE_ROUTES = {
    _BONN, _BONN_HOME, _HANKEN, _HANKEN_SCOPE, _HANKEN_CAL,
    _LISBON, _LISBON_SCOPE, _KCL, _KCL_SCOPE, _KCL_CAL,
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


def companion_urls(url):
    """Reviewed companion pages, with no change to the caller's request budget."""
    route = _route(url)
    # This reviewed Japanese calendar establishes its own school, doctoral
    # phase and general-selection scope; no generic shared date is inherited.
    if route == ("nagoya-cu.ac.jp", "/english/faculty/admissions/econ"):
        return ("https://www.nagoya-cu.ac.jp/admissions/graduate/schedule/",)
    if route in _DURABLE_COMPANIONS:
        return _DURABLE_COMPANIONS[route]
    single = companion_url(url)
    return (single,) if single else ()


def _bonn_intake(route):
    if route and route[0] == _BONN[0]:
        match = _BONN_ARTICLE.fullmatch(route[1])
        return int(match.group(1)) if match else None
    return None


def requires_linked_scope(url):
    route = _route(url)
    return route in _LINKED_ROUTES or route in _DURABLE_ROUTES or _bonn_intake(route) is not None


def discover_calendar_announcement(root, url, parser, *, now):
    """Use only the reviewed BGSE news index, exact same-host path and title."""
    if _route(root) != _BONN or _route(url) != _BONN_HOME:
        return None
    candidates = {}
    for href, label in parser.links:
        target = urljoin(url, href)
        route = _route(target)
        intake = _bonn_intake(route)
        if intake is None or not now.year <= intake <= now.year + 2:
            continue
        if not re.fullmatch(
            rf"Apply Now:\s*BGSE Application Portal Open for {intake} Intake", label, re.I,
        ):
            continue
        candidates.setdefault(intake, set()).add(target)
    if not candidates:
        return None
    latest = candidates[max(candidates)]
    return next(iter(latest)) if len(latest) == 1 else None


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


def _tse(scope, calendar, now, date_pattern, parse_date):
    # This is the explicitly named first year of the doctoral track, not
    # an unrelated Masters calendar. The winter campaign is general; the
    # Eiffel and French-degree-only campaigns cannot supply a scalar date.
    if not (any(re.fullmatch(r"Doctoral program(?:me)?", h, re.I) for h in scope.headings)
            and re.search(
                r"Applications must be made online on the TSE eCandidatures platform "
                r"to the M2 Economic Theory and Econometrics program(?:me)?", scope.text(), re.I,
            )
            and re.search(r'Doctoral track["”]?\s*\(\s*Master 2 ETE\s*\)', scope.text(), re.I)
            and any(re.fullmatch(r"Master in Economic Theory and Econometrics", h, re.I)
                    for h in calendar.headings)
            and any(re.fullmatch(r"Application campaigns will take place\s*:", block, re.I)
                    for block in calendar.blocks)):
        return _EMPTY
    candidates = []
    for tag, raw in calendar.tagged_blocks:
        if tag != "li" or not re.match(r"Winter campaign\b", raw, re.I):
            continue
        block = re.sub(r"(?<=\d)\s+(st|nd|rd|th)\b", r"\1", raw, flags=re.I)
        label = re.match(
            r"Winter campaign:\s*(?:January|February|December)\s+"
            r"\d{1,2}(?:st|nd|rd|th)?(?:\s+20\d{2})?\s+to\s+", block, re.I,
        )
        if not label:
            return _EMPTY
        match = date_pattern.match(block, label.end())
        day = parse_date(match) if match else None
        if not day or not re.fullmatch(r"\s*[.]?\s*", block[match.end():]):
            return _EMPTY
        candidates.append((day, f"TSE doctoral-track winter application deadline: {match.group()}"))
    return _choose(candidates, now) if len(candidates) == 1 else _AMBIGUOUS


def _ip_paris(scope, calendar, calendar_url, now, date_pattern, parse_date):
    if not (any(re.fullmatch(r"PhD track in Economics", h, re.I) for h in scope.headings)
            and any(re.fullmatch(r"PhD Track", h, re.I) for h in calendar.headings)
            and any(_route(urljoin(calendar_url, href)) == _IP_PARIS
                    for href, _ in calendar.links)):
        return _EMPTY
    candidates = []
    for block in calendar.blocks:
        label = re.match(
            r"For the (20\d{2})\s*[–-]\s*(20\d{2}) academic year,\s*"
            r"the application period for the PhD Track Program runs from\s+", block, re.I,
        )
        if not label:
            continue
        cycle = int(label[1])
        opening = date_pattern.match(block, label.end())
        separator = re.match(r"\s+to\s+", block[opening.end():], re.I) if opening else None
        closing = (date_pattern.match(block, opening.end() + separator.end())
                   if separator else None)
        start = parse_date(opening) if opening else None
        end = parse_date(closing) if closing else None
        if not (int(label[2]) == cycle + 1 and start and end and start <= end
                and start.year in {cycle - 1, cycle} and end.year in {cycle - 1, cycle}
                and re.fullmatch(r",\s*via the IP Paris online application platform\s*[.]?",
                                 block[closing.end():], re.I)):
            return _EMPTY
        candidates.append((end, f"IP Paris PhD Track application deadline: {closing.group()}"))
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
    # The official page renders both formal periods within one paragraph
    # separated by a line break. Preserve their order and distinct roles.
    blocks = [
        part for block in calendar.blocks
        for part in re.split(r"(?<=\.)\s+(?=(?:First|Second) period:)", block, flags=re.I)
    ]
    for block in blocks:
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



def _bonn(scope, home_url, home, pages, now, date_pattern, parse_date):
    if not (re.search(r"Structured Graduate Program in Economics\s*\(MSc/PhD\)",
                      scope.text(), re.I)
            and re.search(r"Doctoral Program in Economics", scope.text(), re.I)):
        return _EMPTY, None
    news_url = discover_calendar_announcement(
        "https://www.econ.uni-bonn.de" + _BONN[1], home_url, home, now=now,
    )
    route = _route(news_url)
    intake = _bonn_intake(route)
    if route not in pages or intake is None:
        return _EMPTY, None
    dated_url, article = pages[route]
    title = rf"Apply Now:\s*BGSE Application Portal Open for {intake} Intake"
    if not (any(re.fullmatch(
                rf"{title}(?:\s+{title})?", h, re.I,
            ) for h in article.headings)
            and re.search(r"PhD in Economics at the University of Bonn", article.text(), re.I)
            and re.search(
                rf"Applications for the {intake} intake of the Bonn Graduate School of Economics",
                article.text(), re.I,
            )):
        return _EMPTY, None
    candidates = []
    for block in article.blocks:
        label = re.match(r"Application deadline:\s*", block, re.I)
        if not label:
            continue
        match = date_pattern.fullmatch(block[label.end():].rstrip("."))
        day = parse_date(match) if match else None
        if day is None or day.year not in {intake - 1, intake} or day >= date(intake, 10, 1):
            return _EMPTY, None
        candidates.append((day, block))
    return _choose(candidates, now), dated_url


def _hanken(main, scope, calendar, now, date_pattern, parse_date):
    if not ("The PhD programme" in scope.headings
            and re.search(r"doctoral degree at Hanken in the following majors", scope.text(), re.I)
            and any(re.fullmatch(r"Economics\s*\(Helsinki\)", b, re.I) for b in scope.blocks)
            and "Apply to the PhD programme" in main.headings
            and re.search(r"PhD main admission round", main.text(), re.I)
            and "Application step-by-step" in calendar.headings
            and re.search(r"apply in the Hanken PhD Programme", calendar.text(), re.I)):
        return _EMPTY
    # The Finnish numeric range is checked against independently printed,
    # full-year English opening and closing dates. Never infer a missing year.
    ranges = re.findall(
        r"Application period:\s*(\d{1,2}\.\d{1,2}\.20\d{2})\s*[-–]\s*"
        r"(\d{1,2}\.\d{1,2}\.20\d{2})\s+at\s+\d{1,2}:\d{2}", main.text(), re.I,
    )
    if len(set(ranges)) != 1:
        return _EMPTY
    try:
        start, end = [datetime.strptime(raw, "%d.%m.%Y").date() for raw in ranges[0]]
    except ValueError:
        return _EMPTY
    dates = {}
    for block in calendar.blocks:
        label = re.match(r"Application (opens|closes)\s*[-–—]\s*", block, re.I)
        if not label:
            continue
        match = date_pattern.match(block, label.end())
        day = parse_date(match) if match else None
        if day is None or not re.fullmatch(
            r"\s*(?:at\s+\d{1,2}:\d{2}\s*(?:\([A-Z]+[+-]\d+\))?)?\s*[.]?",
            block[match.end():], re.I,
        ):
            return _EMPTY
        key = label.group(1).casefold()
        if key in dates:
            return _AMBIGUOUS
        dates[key] = (day, block)
    if (dates.keys() != {"opens", "closes"} or dates["opens"][0] != start
            or dates["closes"][0] != end or start > end):
        return _EMPTY
    return _choose([dates["closes"]], now)


def _lisbon(scope_url, scope, calendar, now, date_pattern, parse_date):
    if not ("Economics" in scope.headings
            and re.search(r"PhD in Economics", scope.text(), re.I)
            and any(_route(urljoin(scope_url, href)) in {
                _LISBON, (_LISBON[0], "/en/secretaria/candidaturas/candidaturas-a-doutoramento"),
            } and re.fullmatch(r"Application Information", label, re.I)
                for href, label in scope.links)
            and any(re.fullmatch(r"PhD applications", h, re.I) for h in calendar.headings)
            and re.search(r"Scheduling of Applications 20\d{2}/20\d{2}", calendar.text(), re.I)
            and re.search(r"last day of the application phase", calendar.text(), re.I)):
        return _EMPTY
    candidates = []
    labels = []
    for table in calendar.tables:
        if not table or table[0] != ["Phases", "Home", "End", "Ranking*", "Registration"]:
            continue
        for row in table[1:]:
            if not row or not re.fullmatch(r"(?:1st|2nd|3rd) phase", row[0], re.I):
                # The fourth phase is explicitly conditional; never promote it.
                continue
            if len(row) != 5:
                return _EMPTY
            opened = date_pattern.match(row[1])
            closed = date_pattern.match(row[2])
            start = parse_date(opened) if opened else None
            end = parse_date(closed) if closed else None
            if start is None or end is None or start > end or not re.fullmatch(
                r"\s+until\s+\d{1,2}:\d{2},\s*Lisbon time", row[2][closed.end():], re.I,
            ):
                return _EMPTY
            labels.append(row[0].lower())
            candidates.append((end, f"PhD applications — {row[0]} ends: {row[2]}"))
    if labels != ["1st phase", "2nd phase", "3rd phase"]:
        return _EMPTY
    if not candidates[0][0] < candidates[1][0] < candidates[2][0]:
        return _AMBIGUOUS
    return _choose(candidates, now, next_round=True)


def _kcl(scope, calendar, now, date_pattern, parse_date):
    if not (any(re.fullmatch(r"Economics Research Mphil/PhD", h, re.I)
                for h in scope.headings)
            and re.search(r"Economics Studies", scope.text(), re.I)
            and re.search(r"Economics Research MPhil/PhD", calendar.text(), re.I)):
        return _EMPTY
    intake = re.search(
        r"two application rounds for the single starting point of October (20\d{2})",
        calendar.text(), re.I,
    )
    if not intake:
        return _EMPTY
    candidates = []
    rounds = []
    active = None
    for tag, block in calendar.tagged_blocks:
        if tag in {"h2", "h3", "h4"}:
            match = re.fullmatch(r"Round ([12])", block, re.I)
            active = int(match.group(1)) if match else None
        label = re.match(
            rf"October {intake.group(1)} entry\s*[-–—]\s*"
            r"Application deadline for all applicants:\s*", block, re.I,
        )
        if not label:
            continue
        match = date_pattern.fullmatch(block[label.end():].rstrip("."))
        day = parse_date(match) if match else None
        if active is None or day is None or day >= date(int(intake.group(1)), 10, 1):
            return _EMPTY
        rounds.append(active)
        candidates.append((day, block))
    if rounds != [1, 2] or len(candidates) != 2:
        return _EMPTY
    if candidates[0][0] >= candidates[1][0]:
        return _AMBIGUOUS
    return _choose(candidates, now, next_round=True)


def _collect_durable(root, pages, *, now, date_pattern, parse_date):
    key = _route(root)
    if key not in _DURABLE_COMPANIONS:
        return None
    indexed = {}
    for url, parser in pages.items():
        route = _route(url)
        if route in indexed:
            return _AMBIGUOUS, None
        indexed[route] = (url, parser)

    def has(*routes):
        return all(route in indexed for route in routes)

    if key == _BONN and has(_BONN, _BONN_HOME):
        home_url, home = indexed[_BONN_HOME]
        return _bonn(indexed[_BONN][1], home_url, home, indexed, now, date_pattern, parse_date)
    if key == _HANKEN and has(_HANKEN, _HANKEN_SCOPE, _HANKEN_CAL):
        url, cal = indexed[_HANKEN_CAL]
        return _hanken(
            indexed[_HANKEN][1], indexed[_HANKEN_SCOPE][1], cal, now, date_pattern, parse_date,
        ), url
    if key == _LISBON and has(_LISBON, _LISBON_SCOPE):
        url, cal = indexed[_LISBON]
        scope_url, scope = indexed[_LISBON_SCOPE]
        return _lisbon(scope_url, scope, cal, now, date_pattern, parse_date), url
    if key == _KCL and has(_KCL_SCOPE, _KCL_CAL):
        url, cal = indexed[_KCL_CAL]
        return _kcl(indexed[_KCL_SCOPE][1], cal, now, date_pattern, parse_date), url
    return _EMPTY, None


def collect_linked_deadline(root, pages, *, now, date_pattern, parse_date):
    """Return a result and its dated source URL, using only successful fetches."""
    durable = _collect_durable(root, pages, now=now, date_pattern=date_pattern,
                               parse_date=parse_date)
    if durable is not None:
        return durable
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
    if key == _IP_PARIS:
        return _ip_paris(main, other, other_url, now, date_pattern, parse_date), other_url
    if key == _TSE:
        return _tse(main, other, now, date_pattern, parse_date), other_url
    return None
