"""Stale unverifiable LinkedIn rows, and predoc.org cards without a link."""
from predoc_pipeline.boards.config import SourceConfig
from predoc_pipeline.boards.scrapers.predoc_org import PredocOrgScraper
from predoc_pipeline.core.db import Database, init

OLD = "2000-01-01T00:00:00Z"


def _add(db, key, apply_url, deadline=None):
    ident = db.insert_listing({
        "url_hash": key, "apply_url": apply_url, "source_url": apply_url,
        "source": "test", "title": key, "institution": "University",
        "first_seen_at": OLD, "last_seen_at": OLD, "deadline": deadline,
    })
    db.conn.execute("UPDATE listings SET status='published' WHERE id=?", (ident,))
    return ident


def test_only_old_undated_linkedin_rows_leave_the_open_view(tmp_path):
    path = tmp_path / "x.db"
    init(path)
    with Database(path) as db:
        _add(db, "gone", "https://www.linkedin.com/jobs/view/1")
        _add(db, "dated", "https://www.linkedin.com/jobs/view/2", "2999-01-01T00:00:00Z")
        _add(db, "employer", "https://example.edu/job/3")
        seen = _add(db, "reseen", "https://www.linkedin.com/jobs/view/4")
        db.conn.execute(
            "INSERT INTO seen_items (url_hash, source, decision, listing_id,"
            " first_seen_at, last_seen_at) VALUES ('other','test','new',?,?,"
            " strftime('%Y-%m-%dT%H:%M:%SZ','now'))", (seen, OLD))
        assert {r["title"] for r in db.active_listings()} == {"dated", "employer", "reseen"}


def test_predoc_org_keeps_email_only_cards():
    html = """
    <div><h2><a href="http://#">Predoctoral Fellow</a></h2>
    <div><p><strong>Sponsoring Institution:</strong> Lake Lucerne Institute, Switzerland<br>
    <strong>Deadline:</strong> Rolling<br>
    <a href="https://example.org/description">Job Description</a></p></div></div>
    <div><h2><a href="#">Predoctoral Assistant</a></h2>
    <p><strong>Sponsoring Institution:</strong> Other University</p>
    <p><strong>Deadline:</strong> Rolling</p></div>
    <h2><a href="#">Resources for applicants</a></h2>
    <p>Reading list.</p>
    """
    scraper = PredocOrgScraper(
        SourceConfig(name="t", type="predoc_org", url="https://predoc.org/opportunities",
                     field_implied=True), None)
    posts = scraper.parse_postings([("https://predoc.org/opportunities", html)])
    assert [p.title for p in posts] == ["Predoctoral Fellow", "Predoctoral Assistant"]
    assert posts[0].url == "https://example.org/description"
    assert posts[1].url.startswith("https://predoc.org/opportunities?opening=other-university")
