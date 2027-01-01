"""Repairs applied to stored listings on every run."""

from __future__ import annotations

import pytest

from predoc_pipeline.core.db import Database
from predoc_pipeline.core.db import init as init_db
from predoc_pipeline.core.hygiene import repair_listings


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "t.db")
    init_db(path)
    with Database(path) as database:
        yield database


def add(db, n, title, institution, *, country="", deadline=None,
        first="2026-10-15T00:00:00Z", last="2026-10-20T00:00:00Z"):
    lid = db.insert_listing({
        "url_hash": f"{n:064d}", "apply_url": f"https://example.org/{n}",
        "source_url": f"https://example.org/{n}", "source": "t", "title": title,
        "institution": institution, "country": country, "deadline": deadline,
    })
    db.conn.execute(
        "UPDATE listings SET status='published', first_seen_at=?, last_seen_at=? WHERE id=?",
        (first, last, lid),
    )
    return lid


def row(db, lid):
    return db.conn.execute("SELECT * FROM listings WHERE id=?", (lid,)).fetchone()


PAST = "2026-11-13T00:00:00Z"
TPI = "Research Assistant, TPI Global Climate Transition Centre"


@pytest.mark.parametrize(("stored", "institution", "title", "expected"), [
    ("USA", "Yale University", "RA", "United States"),
    ("U.S.", "Yale University", "RA", "United States"),
    ("UK", "LSE", "RA", "United Kingdom"),
    ("", "National Bureau of Economic Research", "RA", "United States"),
    ("", "Kuehne Logistics University", "Research Officer Ho Chi Mnh City", "Vietnam"),
    ("", "Employer not stated", "Research Fellow", ""),
    ("Canada", "Western University", "Officer, London", "Canada"),
])
def test_countries(db, stored, institution, title, expected):
    lid = add(db, 1, title, institution, country=stored)
    repair_listings(db)
    assert row(db, lid)["country"] == expected


def test_undated_copy_of_closed_advert_is_closed(db):
    add(db, 1, TPI, "London School of Economics and Political Science", deadline=PAST)
    copy = add(db, 2, TPI + " (TPI Centre)",
               "The London School of Economics and Political Science (LSE)")
    assert repair_listings(db)["duplicates_closed"] == 1
    assert row(db, copy)["closed_at"]
    assert "past its deadline" in row(db, copy)["closed_reason"]
    assert repair_listings(db)["duplicates_closed"] == 0


def test_department_suffix_and_short_listing_lag_still_match(db):
    add(db, 1, TPI, "LSE - Global School of Sustainability", deadline=PAST)
    copy = add(db, 2, TPI, "LSE", last="2026-11-22T00:00:00Z")
    repair_listings(db)
    assert row(db, copy)["closed_at"]


def test_generic_title_seen_together_is_the_same_advert(db):
    add(db, 1, "University Assistant Predoctoral", "Universität Klagenfurt", deadline=PAST)
    copy = add(db, 2, "University Assistant Predoctoral", "University of Klagenfurt")
    repair_listings(db)
    assert row(db, copy)["closed_at"]


@pytest.mark.parametrize("case", ["generic_later", "seen_after", "two_undated", "live_twin"])
def test_uncertain_copies_stay_open(db, case):
    title = "Research Assistant" if case == "generic_later" else TPI
    deadline = "2099-01-01T00:00:00Z" if case == "live_twin" else PAST
    add(db, 1, title, "LSE", deadline=deadline)
    kwargs = {}
    if case == "generic_later":
        kwargs = {"first": "2026-10-25T00:00:00Z"}
    if case == "seen_after":
        kwargs = {"last": "2026-12-20T00:00:00Z"}
    copy = add(db, 2, title, "LSE", **kwargs)
    if case == "two_undated":
        add(db, 3, title, "LSE")
    repair_listings(db)
    assert row(db, copy)["closed_at"] is None
