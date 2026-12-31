"""Conservative source checks for model outputs, before deterministic board hints."""
from __future__ import annotations

import re
from datetime import date

from ..models import ExtractionResult


def _supports_day(quote: str, value: str) -> bool:
    try:
        day = date.fromisoformat(value[:10])
    except ValueError:
        return False
    if not re.search(r"\b(deadline|closing|apply by|applications? (?:due|close))\b", quote, re.I):
        return False
    if re.search(r"\b(priority|rolling|review|references?|interview|extended from)\b", quote, re.I):
        return False
    month = day.strftime("%B")
    name = rf"{month[:3]}(?:{month[3:]})?\.?"
    number = rf"0?{day.day}(?:st|nd|rd|th)?"
    return bool(re.search(
        rf"\b(?:{day.isoformat()}|(?:{number} {name}|{name} {number}),? {day.year})\b",
        quote, re.I,
    ))


def grounded(result: ExtractionResult, text: str, source_url: str) -> ExtractionResult:
    """Remove unsupported fields. Never infer facts from the model's summary."""
    body = " ".join(text.split())

    def quote(raw: str | None) -> str | None:
        value = " ".join((raw or "").split())
        return value if 3 <= len(value) <= 500 and value in body else None

    data = result.model_copy()
    links = {s.rstrip(".,);") for s in re.findall(r"""https://[^\s<>"']+""", text)}
    if data.application_url != source_url and data.application_url not in links:
        data.application_url = None
    data.salary_raw = quote(data.salary_raw)
    data.salary_min = data.salary_max = None
    data.salary_currency = data.salary_period = None
    data.deadline_note = quote(data.deadline_note)
    if data.deadline and not _supports_day(data.deadline_note or "", data.deadline):
        data.deadline = None
    data.degree_note = quote(data.degree_note)
    degree = {"bachelors": "bachelor", "masters": "master", "phd": "phd"}.get(
        data.min_degree or ""
    )
    wording = (data.degree_note or "").casefold()
    if (not degree or degree not in wording
            or re.search(r"\b(not|or|preferred|optional|equivalent)\b", wording)
            or not re.search(r"\b(required|must|minimum|requirement)\b", wording)):
        data.min_degree = None
    data.visa_note = quote(data.visa_note)
    note = (data.visa_note or "").casefold()
    denial = (
        r"\b(?:no visa sponsorship|visa sponsorship (?:is )?not (?:available|offered|provided)"
        r"|(?:cannot|will not|unable to) sponsor visas?|citizenship (?:is )?(?:required|mandatory)"
        r"|must be (?:a )?(?:us |u\.s\. )?citizens?)\b"
    )
    denied = re.search(denial, note)
    positive = re.sub(denial, "", note)
    offered = re.search(
        r"\b(?:visa sponsorship (?:is )?(?:available|offered|provided)"
        r"|(?:will|can) sponsor visas?)\b",
        positive,
    )
    qualified = re.search(
        r"\b(?:not|no|cannot|except|only|if|may|unless|subject to|preferred|generally)\b",
        positive.replace("with no restrictions", ""),
    )
    if not qualified and bool(denied) != bool(offered):
        expected = "not_offered" if denied else "explicit"
        if data.visa_sponsorship_status == expected:
            return data
    data.visa_sponsorship_status = "unknown"
    return data
