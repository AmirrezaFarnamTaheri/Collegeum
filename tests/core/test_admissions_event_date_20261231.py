"""A later event date must not inherit an expired deadline's label (offline)."""
from datetime import UTC, datetime

import pytest

from tools.update_phd_admissions import collect_official_deadline

NOW = datetime(2026, 12, 27, tzinfo=UTC)


def collect(line):
    return collect_official_deadline(
        f"<html><body><h1>PhD in Economics and Finance</h1><p>{line}</p></body></html>",
        now=NOW, source_url="https://economia.uniroma2.it/phd/ef/",
    )[:2]


@pytest.mark.parametrize("line", [
    "Deadline: December 21, 2026 Workshop: January 28, 2027 Prof. Giancarlo Spa",
    "Application deadline: 21 December 2026. Interviews: 28 January 2027",
    "Deadline: December 21 Workshop: January 28, 2027",
    "Application deadline: 21/12/2026 Application results: 28 January 2027",
])
def test_event_date_does_not_replace_the_labelled_deadline(line):
    assert collect(line) == ("no_explicit_deadline", None)


@pytest.mark.parametrize("line", [
    "Application deadline: from 1 September 2026 to 28 January 2027",
    "Application deadline: December 1, 2026 (extended to January 28, 2027)",
    "Application deadline: Round 1: 1 December 2026; Round 2: 28 January 2027",
    "Application deadlines: 1 December 2026; 28 January 2027",
    "Application deadline: January 28, 2027 Workshop: March 3, 2027",
])
def test_ranges_and_later_rounds_still_verify(line):
    assert collect(line) == ("verified", "2027-01-28")
