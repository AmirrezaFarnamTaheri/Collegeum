"""Conservative public admissions enrichment inside the existing page budget.

No additional requests, private inputs, guessed years, or autonomous publishing.
The caller supplies the same parsed official page and explicit date parser used
by the admissions monitor. Each extracted fact retains its local source text.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

_EITHER_TEST = re.compile(
    r"\bGRE\b(?:[^.;]{0,80}?\bor\b[^.;]{0,80}?|\s*/\s*)\bGMAT\b|"
    r"\bGMAT\b(?:[^.;]{0,80}?\bor\b[^.;]{0,80}?|\s*/\s*)\bGRE\b", re.I,
)
_WAIVER_REFUSED = re.compile(
    r"\b(?:cannot|can\s+not|can[’']t|will\s+not|won[’']t|(?:is|are)\s+not|never)\s+(?:be\s+)?"
    r"(?:waived|exempted)\b|\bno\s+(?:(?:GRE|GMAT)\s+)?waivers?\b", re.I,
)
# A waiver that is possible or limited is not a blanket "not required".
_WAIVER_LIMITED = re.compile(
    r"\b(?:may|might|can|could)\b[^.;]{0,30}?\bwaiv|\bwaivers?\b(?!\s+(?:is|are)\s+not\s+required)|"
    r"\bwaived\s+(?:only\s+)?(?:if|when|in\s+(?:some|certain|exceptional)|"
    r"for\s+(?!all\b|the\s+20\d\d|20\d\d|fall|spring|autumn))", re.I,
)
# Naming a master's degree is not requiring one: demand affirmative wording.
_MASTER = r"master[’']?s?\s+degree\b"
_MASTER_REQUIRED = re.compile(
    _MASTER + r"[^.;]{0,60}?(?:\b(?:is|are)\s+(?:a\s+)?|:\s*)"
    r"(?:required|mandatory|necessary|requirement|prerequisite)\b|"
    r"\b(?:(?:must|should|required\s+to|need\s+to)\s+(?:already\s+)?"
    r"(?:have|hold|possess|complete)\b|requires?\b|need\b|requirements?\s*(?:include\b|is\b|:))"
    r"[^.;]{0,60}?\b" + _MASTER, re.I,
)
_MASTER_NOT_REQUIRED = re.compile(
    r"\b(?:no|not|without)\b|n[’']t\b|\b(?:except|exempt)\w*\b|"
    r"\bbachelor[’']?s?(?:\s+degree)?\s+or\s+(?:a\s+)?master", re.I,
)


def empty_profile() -> dict[str, Any]:
    return {"version": 1, "programme_type": "phd", "claims": [], "deadlines": [],
            "partners": [], "application_routes": []}


def _scope(text: str) -> dict[str, Any]:
    scope: dict[str, Any] = {}
    intake = re.search(
        r"(?:\b(?:intake|cohort|academic\s+year|entry)\b[^.!?]{0,20}?\b(20\d{2})\b|"
        r"\b(20\d{2})(?:/20\d{2})?\s+(?:intake|cohort|entry)\b)", text, re.I,
    )
    if intake:
        scope["intake"] = intake.group(1) or intake.group(2)
    round_match = re.search(r"\bround\s*([1-9])\b", text, re.I)
    if round_match:
        scope["round"] = round_match.group(1)
    if re.search(r"\bIranian\s+(?:nationals?|citizens?|applicants?)\b", text, re.I):
        scope["applicant_country_codes"] = ["IR"]
    else:
        group = re.search(
            r"\bfor\s+([^.,;:!?]{1,100}?\b(?:applicants?|citizens?|nationals?|residents?))\b|"
            r"^\s*([^.,;:!?]{1,100}\b(?:applicants?|citizens?|nationals?|residents?))\s*[:,]",
            text, re.I,
        )
        if group:
            scope["applicant_group"] = (group.group(1) or group.group(2)).strip()
    return scope


def remove_contradictions(profile: dict[str, Any]) -> None:
    """Drop unsupported legacy claims without changing the observation clock."""
    def supported(claim):
        field = claim["field"]
        excerpt = claim["evidence"]["excerpt"]
        if field in {"tests.gre", "tests.gmat"} and re.search(
            r"\b(?:GRE|GMAT)\b.*?\bor\b.*?\b(?:GMAT|GRE)\b", excerpt, re.I,
        ):
            return False
        if field == "eligibility.degree" and claim["value"] == "master" and re.search(
            r"\b(?:not required|no master|not mandatory)\b", excerpt, re.I,
        ):
            return False
        if field == "fees.waiver" or (
            field.startswith("tests.") and claim["value"] == "not_required"
        ):
            return not re.search(r"\b(?:cannot|can not|can't|will not) be waived\b",
                                 excerpt, re.I)
        return True

    if "claims" in profile:
        profile["claims"] = [c for c in profile["claims"] if supported(c)]


def extract_profile(parser, *, evidence_url: str, now: datetime,
                    date_pattern, parse_date, programme_pattern) -> dict[str, Any]:
    profile = empty_profile()
    # A navigation mention of a doctorate does not license university-wide facts.
    headings = parser.headings
    title = next((heading for heading in headings if programme_pattern.search(heading)), "")
    if not title:
        return profile
    stamp = now.isoformat(timespec="seconds").replace("+00:00", "Z")
    base_scope = _scope(title)
    blocks: list[tuple[str, dict[str, Any]]] = []
    in_programme = False
    other_programme = re.compile(
        r"\b(?:MBA|undergraduate|bachelor[’']?s?\s+program(?:me)?|"
        r"(?:MSc|MA)\s+(?:in\s+)?(?:management|business|finance)|"
        r"PhD\s+in\s+(?!economics\b)[A-Za-z]+)\b", re.I,
    )
    for tag, raw in parser.tagged_blocks[:400]:
        if tag in {"h1", "h2", "h3", "h4"}:
            if programme_pattern.search(raw):
                in_programme = True
            elif other_programme.search(raw):
                in_programme = False
        if not in_programme or other_programme.search(raw):
            continue
        paragraph_scope = {**base_scope, **_scope(raw)}
        # A requirement belongs to its named test's sentence/clause, not to
        # every test mentioned elsewhere in the paragraph.
        clauses = re.split(
            r"(?<=[.!?;])\s+|\s+(?:and|but|whereas|while)\s+"
            r"(?=(?:GRE|GMAT|IELTS|TOEFL|English\s+(?:test|language))\b)", raw, flags=re.I,
        )
        blocks.extend((clause, paragraph_scope) for clause in clauses)

    def evidence(block: str) -> dict[str, str]:
        return {"url": evidence_url, "excerpt": block[:500], "checked_at": stamp,
                "kind": "official_public"}

    def add(field: str, value: str, block: str, scope: dict[str, Any]) -> None:
        item = {"field": field, "value": value[:250], "label": block[:300],
                "scope": dict(scope), "evidence": evidence(block)}
        if item not in profile["claims"] and len(profile["claims"]) < 48:
            profile["claims"].append(item)

    for raw, paragraph_scope in blocks:
        block = " ".join(raw.split())
        if not block or len(block) > 500:
            continue
        scope = {**paragraph_scope, **_scope(block)}
        applicant_scope = bool(scope.keys() & {"applicant_country_codes", "applicant_group"})
        conditional = applicant_scope or bool(re.search(
            r"\b(?:applicants?\s+(?:who|whose|with)|if\s+you|unless|exempt|waiv)\b",
            block, re.I,
        ))
        for test in ("gre", "gmat", "english"):
            token = (r"\b(?:English\s+(?:language|proficiency|test)|TOEFL|IELTS)\b"
                     if test == "english" else rf"\b{test}\b")
            if not re.search(token, block, re.I):
                continue
            if re.search(r"\b(?:cannot|can not|can't|will not)\s+be\s+waived\b", block, re.I):
                if not conditional:
                    add(f"tests.{test}", "required", block, scope)
                continue
            exempt = re.search(r"\b(?:exempt|waiv\w*|not\s+(?:required|mandatory))\b",
                               block, re.I)
            refused = _WAIVER_REFUSED.search(block)
            if conditional and exempt and not refused:
                exception_scope = dict(scope)
                if not applicant_scope:
                    condition = re.search(
                        r"\b(?:applicants?\s+(?:who|whose|with)\s+|if\s+you\s+)(.+?)"
                        r"(?:\s+(?:are\s+exempt|do\s+not|need\s+not|can\s+be|may\s+be)|[.;]|$)",
                        block, re.I,
                    )
                    if not condition or len(condition.group(1)) > 120:
                        continue
                    exception_scope["applicant_group"] = condition.group(1).strip()
                add(f"tests.{test}.exemption", "not_required", block, exception_scope)
                continue
            if conditional and not applicant_scope:
                # Conditional requirements need reviewed applicant scope.
                continue
            if refused:
                value = "required"
            elif re.search(r"\b(?:recommend\w*|encourag\w*)\b", block, re.I):
                value = "recommended"
            elif re.search(r"\boptional\b", block, re.I):
                value = "optional"
            elif _WAIVER_LIMITED.search(block):
                continue
            elif exempt or re.search(r"\b(?:do|does)\s+not\s+require\b", block, re.I):
                value = "not_required"
            elif re.search(r"\b(?:required|mandatory|must\s+(?:submit|provide))\b", block, re.I):
                value = "required"
            else:
                continue
            if test != "english" and (_EITHER_TEST.search(block) or re.search(
                r"\b(?:GRE|GMAT)\b.*?\bor\b.*?\b(?:GMAT|GRE)\b", block, re.I,
            )):
                # A choice is never two unconditional requirements.
                if value == "required":
                    add("eligibility.prerequisites", "GRE or GMAT required (either one)",
                        block, scope)
                continue
            add(f"tests.{test}", value, block, scope)
            if test == "english":
                names = [name for name in ("TOEFL", "IELTS", "Cambridge", "Duolingo")
                         if re.search(r"\b" + name + r"\b", block, re.I)]
                if names:
                    add("tests.english.accepted_tests", ", ".join(names), block, scope)
                scores = re.findall(r"\b(?:IELTS|TOEFL)(?:\s+(?:iBT|score|of|minimum|at least))*"
                                    r"\s*[:=]?\s*(\d{1,3}(?:\.\d)?)\b", block, re.I)
                if scores:
                    add("tests.english.minimum_score", block, block, scope)
        if re.search(r"\b(?:English|TOEFL|IELTS)\b", block, re.I):
            stage = re.search(r"\b(?:at|before|prior\s+to|after|upon)\s+"
                              r"(?:an?\s+)?(enrol\w*|offer|admission)\b", block, re.I)
            if stage and re.search(r"\b(?:submit|provide|supply|condition)\w*\b", block, re.I):
                value = "enrollment" if stage.group(1).lower().startswith("enrol") else "offer"
                add("tests.submission_stage", value, block, scope)
        references = re.search(r"\b(one|two|three|[123])\s+(?:academic\s+)?"
                               r"(?:letters?\s+of\s+recommendation|reference\s+letters?|"
                               r"recommendations?|referees)\b", block, re.I)
        if references:
            number = {"one": "1", "two": "2", "three": "3"}.get(
                references.group(1).lower(), references.group(1),
            )
            add("references.count", number, block, scope)
        if _MASTER_REQUIRED.search(block) and not _MASTER_NOT_REQUIRED.search(block):
            add("eligibility.degree", "master", block, scope)
        credits = re.search(r"\b(\d{2,3})\s+ECTS\b", block, re.I)
        if credits and re.search(r"\b(?:required|at\s+least|minimum|must)\b", block, re.I):
            add("eligibility.credits", credits.group(1) + " ECTS", block, scope)
        if re.search(r"\b(?:no\s+tuition\s+fees?|tuition[ -]free)\b", block, re.I):
            add("tuition", "No tuition fees", block, scope)
        if re.search(r"\bapplication\s+fees?\b", block, re.I):
            add("fees.waiver" if re.search(r"waiv|exempt", block, re.I) else "fees.application",
                block, block, scope)
        funding_negative = re.search(r"\b(?:no|not|never|without|unavailable)\b", block, re.I)
        if not funding_negative and re.search(r"\b(?:scholarship|stipend)\b", block, re.I):
            add("funding.type", "scholarship", block, scope)
        if not funding_negative and re.search(
            r"\b(?:employment\s+contract|employed\s+as|salary)\b", block, re.I,
        ):
            add("funding.type", "employment_contract", block, scope)
        if not funding_negative and re.search(r"\b(?:stipend|scholarship|salary)\b", block, re.I):
            amount = re.search(r"(?:€|EUR|HK\$|HKD|USD|£|GBP)\s*[\d,.]+|"
                               r"[\d,.]+\s*(?:EUR|euros|HKD|USD|GBP)\b", block, re.I)
            if amount:
                add("funding.amount", amount.group(0), block, scope)
                if re.search(r"€|EUR|euros", amount.group(0), re.I):
                    add("funding.currency", "EUR", block, scope)
                elif re.search(r"HK\$|HKD", amount.group(0), re.I):
                    add("funding.currency", "HKD", block, scope)
                gross_net = re.search(r"\b(gross|net|tax.free)\b", block, re.I)
                if gross_net:
                    add("funding.gross_net", gross_net.group(1).lower(), block, scope)
        for match in date_pattern.finditer(block):
            parsed = parse_date(match)
            if parsed is None or parsed.year < now.year - 5 or parsed.year > now.year + 2:
                continue
            # Keep each date's role local; do not relabel an adjacent interview.
            before = block[:match.start()]
            local = re.split(r"[.;]|\band\b", before, flags=re.I)[-1]
            if re.search(r"\b(?:reference|recommendation)\b", local, re.I):
                kind = "reference"
            elif re.search(r"\b(?:funding|scholarship)\b", local, re.I):
                kind = "funding"
            elif re.search(r"\b(?:document|transcript)\b", local, re.I):
                kind = "documents"
            elif re.search(r"\bpriority\s+(?:application\s+)?deadline\b", local, re.I):
                kind = "priority"
            elif re.search(r"\b(?:application\s+deadline|applications?\s+(?:close|due)|"
                           r"apply\s+by|final\s+deadline)\b", local, re.I):
                kind = "application"
            else:
                continue
            if not re.search(r"\b(?:deadline|by|due|close)\b", local, re.I):
                continue
            item = {"kind": kind, "date": parsed.isoformat(), "label": block[:180],
                    "scope": dict(scope), "status": ("historical" if parsed < now.date()
                                                     else "current"),
                    "evidence": evidence(block)}
            if item not in profile["deadlines"] and len(profile["deadlines"]) < 16:
                profile["deadlines"].append(item)
    remove_contradictions(profile)
    return profile


def merge_profiles(profiles: list[dict[str, Any]]) -> dict[str, Any]:
    result = empty_profile()
    for field, cap in (("claims", 48), ("deadlines", 16), ("partners", 8),
                       ("application_routes", 8)):
        seen = set()
        for profile in profiles:
            for item in profile.get(field, []):
                signature = json.dumps(item, sort_keys=True)
                if signature not in seen and len(result[field]) < cap:
                    result[field].append(item)
                    seen.add(signature)
    return result


def refresh_profile(
    previous: dict[str, Any] | None, current: dict[str, Any] | None,
    *, checked_urls: list[str] | None = None,
):
    """Keep independently checked partner facts without restamping their age.

    A successful recheck replaces that URL's automatically extracted policies,
    including removed exemptions. Explicitly reviewed structural evidence that
    the generic extractor cannot replace retains its original review timestamp.
    A failed or partial check must never make old evidence fresh.
    """
    previous = previous or empty_profile()
    current = current or empty_profile()
    fields = ("claims", "deadlines", "partners", "application_routes")
    replaced = set(checked_urls or []) | {
        item["evidence"]["url"] for field in fields for item in current.get(field, [])
    }
    def item_identity(field, item):
        if field == "claims":
            return item["field"], json.dumps(item["scope"], sort_keys=True)
        if field == "partners":
            return item["name"], item["role"], item["country_code"]
        if field == "application_routes":
            return (item["id"],)
        return item["kind"], item["date"], json.dumps(item["scope"], sort_keys=True)

    def retain(field, item):
        if field == "deadlines" and item.get("status") == "historical":
            return True
        if field == "application_routes" and any(
            fresh["id"] == item["id"] for fresh in current.get(field, [])
        ):
            return False
        if item["evidence"]["url"] not in replaced:
            return True
        # A generic page fetch is not a new expert review of structure,
        # partner identity or multi-form routes. Keep independently reviewed
        # evidence at its original age unless replaced by a comparable fact.
        # Test policies and current dates must still be re-established after
        # a source recheck; a withdrawn exemption must never be revived.
        if (item["evidence"].get("review_method") != "manual"
                or field == "deadlines"
                or (field == "claims" and item["field"].startswith("tests."))):
            return False
        return not any(
            fresh["evidence"]["url"] == item["evidence"]["url"]
            and item_identity(field, fresh) == item_identity(field, item)
            for fresh in current.get(field, [])
        )

    retained = dict(previous)
    for field in fields:
        retained[field] = [item for item in previous.get(field, []) if retain(field, item)]
    result = merge_profiles([current, retained])
    # A withdrawn form must not leave a dangling or misleading dependent route.
    routes = result["application_routes"]
    while routes:
        known = {item["id"] for item in routes}
        remaining = [item for item in routes if set(item["dependencies"]) <= known]
        if len(remaining) == len(routes):
            break
        routes = remaining
    result["application_routes"] = routes
    result["programme_type"] = previous.get("programme_type", "phd")
    return result


def labelled_application_deadline(profile: dict[str, Any], *, now: datetime):
    """Resolve labelled roles/rounds, while holding contradictory same-scope dates."""
    dates = [item for item in profile.get("deadlines", [])
             if item["kind"] in {"application", "priority"} and item["status"] == "current"
             and not set(item["scope"]) - {"intake", "round"}
             and now.date().isoformat() <= item["date"]]
    groups: dict[tuple[str, str], set[str]] = {}
    for item in dates:
        key = item["kind"], json.dumps(item["scope"], sort_keys=True)
        groups.setdefault(key, set()).add(item["date"])
    if not dates or any(len(values) > 1 for values in groups.values()):
        return None
    # A single generic application statement must still pass the original
    # institution-specific monitor. This is only disambiguation of multiple
    # explicitly different roles or intake/round scopes, not a bypass.
    if len(groups) < 2:
        return None
    selected = min(dates, key=lambda item: item["date"])
    return selected["date"], selected["evidence"]["url"], selected["evidence"]["excerpt"]
