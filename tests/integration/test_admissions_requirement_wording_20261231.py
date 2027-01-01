"""Alternatives, waivers, negations and lost reviewed facts in admissions wording."""
from __future__ import annotations

from datetime import UTC, datetime

import pytest

from tools.phd_admissions_profiles import extract_profile
from tools.update_phd_admissions import (
    DATE_PATTERN,
    PROGRAMME,
    PageText,
    _parse_date,
)

NOW = datetime(2026, 12, 31, tzinfo=UTC)


def claims(*paragraphs: str) -> dict[str, str]:
    parser = PageText()
    parser.feed("<h1>PhD in Economics</h1>" + "".join(f"<p>{p}</p>" for p in paragraphs))
    profile = extract_profile(
        parser, evidence_url="https://example.edu/phd", now=NOW,
        date_pattern=DATE_PATTERN, parse_date=_parse_date, programme_pattern=PROGRAMME,
    )
    return {claim["field"]: claim["value"] for claim in profile["claims"]}


@pytest.mark.parametrize("text", [
    "In admission group 2, all applicants are required to have taken either the Graduate "
    "Management Admission Test (GMAT) or the Graduate Records Examination (GRE) .",
    "GRE or GMAT scores are required.",
    "Applicants must submit GRE/GMAT scores.",
])
def test_alternative_tests_are_not_each_mandatory(text):
    found = claims(text)
    assert "tests.gre" not in found and "tests.gmat" not in found
    assert found["eligibility.prerequisites"] == "GRE or GMAT required (either one)"


def test_tests_named_separately_stay_independent():
    found = claims("The GRE is required.", "The GMAT is not required.")
    assert (found["tests.gre"], found["tests.gmat"]) == ("required", "not_required")


@pytest.mark.parametrize(("text", "expected"), [
    ("The GRE cannot be waived.", "required"),
    ("The GRE requirement will not be waived.", "required"),
    ("The GRE requirement may be waived.", None),
    ("The GRE can be waived by the committee.", None),
    ("The GRE is waived for candidates holding a national fellowship.", None),
    ("GRE waiver requests are considered individually.", None),
    ("The GRE is not required.", "not_required"),
    ("The GRE requirement has been waived.", "not_required"),
])
def test_waiver_wording(text, expected):
    assert claims(text).get("tests.gre") == expected


@pytest.mark.parametrize("text", [
    "Master’s Degree Not required",
    "A master's degree is not necessary; applicants need only a bachelor's degree.",
    "You do not need a master's degree to meet the entry requirement.",
    "* This requirement does not apply to those students who have completed a master’s "
    "degree prior to enrollment.",
    "*Applicants who have graduated with a Master's degree from Aalto University are only "
    "required to submit their transcript of records, not their degree certificate.",
])
def test_negated_or_exception_wording_is_not_a_masters_requirement(text):
    assert "eligibility.degree" not in claims(text)


@pytest.mark.parametrize("text", [
    "A master's degree is required.",
    "Applicants must hold a Master’s degree in economics.",
    "Applicants should have a Master’s degree in economics or business studies.",
    "Admission requirements: a master's degree in economics.",
    "A master's degree in a related field is a requirement for admission.",
])
def test_affirmative_masters_requirement_is_kept(text):
    assert claims(text)["eligibility.degree"] == "master"
