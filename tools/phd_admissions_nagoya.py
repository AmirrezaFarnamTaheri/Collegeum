"""Read the explicitly scoped Nagoya economics doctoral schedule.

The university's general selection row shares the preceding winter row's
application and exam cells. Expand actual HTML spans, never infer values from
adjacent text. The Japanese Reiwa year is converted deterministically to the
Gregorian calendar and the original published period remains in the excerpt.
"""
from __future__ import annotations

import re
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urlsplit

_EMPTY = ("no_explicit_deadline", None, None)
_SCHOOL = "経済学研究科"
_PHASE = "博士後期課程"
_COLUMNS = 7
_MAX_ROWS = 32


class _Schedule(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.school = ""
        self.heading: list[str] | None = None
        self.outside: list[str] = []
        self.depth = 0
        self.ignored = 0
        self.selected = False
        self.invalid = False
        self.tables: list[list[list[tuple[str, int, int]]]] = []
        self.rows: list[list[tuple[str, int, int]]] = []
        self.row: list[tuple[str, int, int]] | None = None
        self.cell: list[str] | None = None
        self.spans = (1, 1)

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "svg", "noscript", "template"}:
            self.ignored += 1
        if self.ignored:
            return
        if not self.depth and tag in {"h1", "h2", "h3"}:
            self.school = ""
            self.outside.clear()
            self.heading = [] if tag == "h3" else None
        if tag == "table":
            if not self.depth:
                self.selected = (
                    self.school == _SCHOOL
                    and re.sub(r"\s+", "", "".join(self.outside)) == _PHASE
                )
                self.rows = []
                self.row = None
                self.cell = None
            elif self.selected:
                self.invalid = True
            self.depth += 1
        if self.depth != 1 or not self.selected:
            return
        if tag == "tr":
            if self.row is not None or len(self.rows) >= _MAX_ROWS:
                self.invalid = True
            self.row = []
        elif tag in {"td", "th"}:
            if self.row is None or self.cell is not None:
                self.invalid = True
            self.cell = []
            values = dict(attrs)
            try:
                self.spans = (int(values.get("rowspan", "1")),
                              int(values.get("colspan", "1")))
                if not (1 <= self.spans[0] <= _MAX_ROWS
                        and 1 <= self.spans[1] <= _COLUMNS):
                    self.invalid = True
            except (TypeError, ValueError):
                self.invalid = True
                self.spans = (1, 1)
        elif tag == "br" and self.cell is not None:
            self.cell.append(" ")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "svg", "noscript", "template"}:
            self.ignored = max(0, self.ignored - 1)
            return
        if self.ignored:
            return
        if tag == "h3" and self.heading is not None:
            self.school = "".join(self.heading).strip()
            self.heading = None
            self.outside.clear()
        if self.depth == 1 and self.selected:
            if tag in {"td", "th"} and self.cell is not None and self.row is not None:
                self.row.append((" ".join("".join(self.cell).split()), *self.spans))
                self.cell = None
            elif tag == "tr":
                if self.row is None or self.cell is not None:
                    self.invalid = True
                elif self.row:
                    self.rows.append(self.row)
                self.row = None
        if tag == "table" and self.depth:
            self.depth -= 1
            if not self.depth:
                if self.selected:
                    if self.cell is not None or self.row is not None:
                        self.invalid = True
                    self.tables.append(self.rows)
                self.selected = False
                self.outside.clear()

    def handle_data(self, data):
        if self.ignored:
            return
        if self.heading is not None:
            self.heading.append(data)
        elif not self.depth and self.school == _SCHOOL:
            self.outside.append(data)
        elif self.depth == 1 and self.selected and self.cell is not None:
            self.cell.append(data)


def _expand(rows):
    if not rows or len(rows) > _MAX_ROWS:
        return None
    grid = {}
    for i, row in enumerate(rows):
        col = 0
        for value, height, width in row:
            while (i, col) in grid:
                col += 1
            if i + height > len(rows) or col + width > _COLUMNS:
                return None
            for y in range(i, i + height):
                for x in range(col, col + width):
                    if (y, x) in grid:
                        return None
                    grid[y, x] = value
            col += width
    if len(grid) != len(rows) * _COLUMNS:
        return None
    return [[grid[i, j] for j in range(_COLUMNS)] for i in range(len(rows))]


def _reiwa(text, suffix=""):
    match = re.fullmatch(r"令和([1-9]\d?)年(\d{1,2})月(\d{1,2})日" + suffix, text)
    if not match:
        return None
    try:
        return date(2018 + int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return None


def _period(text):
    match = re.fullmatch(
        r"(令和[1-9]\d?年\d{1,2}月\d{1,2}日)から"
        r"(?:(令和[1-9]\d?年))?(\d{1,2})月(\d{1,2})日", text,
    )
    if not match:
        return None
    start = _reiwa(match[1])
    if start is None:
        return None
    era = match[2] or f"令和{start.year - 2018}年"
    end = _reiwa(f"{era}{match[3]}月{match[4]}日")
    if end is None or start > end:
        return None
    return start, end


def collect_deadline(html, *, now, source_url):
    source = urlsplit(source_url or "")
    host = (source.hostname or "").removeprefix("www.").lower()
    if host != "nagoya-cu.ac.jp" or source.path.rstrip("/") not in {
        "/admissions/graduate/schedule", "/admissions/graduate/schedule/index.html",
    }:
        return None
    if (source.scheme != "https" or source.username or source.password
            or source.port not in (None, 443) or source.query):
        return _EMPTY
    parser = _Schedule()
    parser.feed(html)
    if parser.invalid or parser.depth or len(parser.tables) != 1:
        return _EMPTY
    rows = _expand(parser.tables[0])
    if not rows or rows[0][:4] != ["募集人員"] * 4 or (
        re.fullmatch(r"出願期間[（(]注1[）)]", rows[0][4]) is None
        or rows[0][5:] != ["試験日", "合格発表"]
    ):
        return _EMPTY
    candidates = []
    for row in rows[1:]:
        if row[1] != "一般選抜":
            continue
        intake = _reiwa(row[0], "入学")
        period = _period(row[4])
        exam = _reiwa(row[5])
        decision = _reiwa(row[6])
        if not (intake and period and exam and decision
                and period[1] <= exam <= decision <= intake):
            return _EMPTY
        if now.date() <= period[1] <= date(now.year + 2, 12, 31):
            candidates.append((period[1], row[4]))
    if len(candidates) != 1:
        return _EMPTY
    deadline, printed = candidates[0]
    excerpt = (f"Economics PhD general selection application deadline: {deadline.isoformat()}"
               f" (Reiwa calendar conversion; published period {printed}).")
    return "verified", deadline.isoformat(), excerpt
