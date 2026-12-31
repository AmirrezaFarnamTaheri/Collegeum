"""Rendered dashboard regressions for narrow layouts and scoped admissions."""

import importlib
import json
import os
import re
from datetime import UTC, datetime
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

import pytest

DASHBOARD = Path(__file__).resolve().parents[2] / "docs" / "index.html"
# Minimal public snapshots from 7c536576. Health and funding timestamps are
# synthetic to keep the fixtures aligned with the December 3 browser clock.
SNAPSHOTS = DASHBOARD.parents[1] / "tests" / "fixtures" / "dashboard"
ARTIFACTS = DASHBOARD.parents[1] / "build" / "browser"


def browser_unavailable(message):
    if os.environ.get("COLLEGEUM_BROWSER_REQUIRED") == "1":
        pytest.fail(message)
    pytest.skip(message)


@pytest.fixture(scope="module")
def browser_api():
    try:
        return importlib.import_module("playwright.sync_api")
    except ImportError as error:
        browser_unavailable(f"Playwright unavailable: {error}")


@pytest.fixture(scope="module")
def chromium(browser_api):
    with browser_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(
                headless=True, executable_path=os.environ.get("COLLEGEUM_CHROMIUM_PATH"),
            )
        except Exception as error:
            browser_unavailable(f"Chromium unavailable: {error}")
        try:
            yield browser
        finally:
            browser.close()


@pytest.fixture(scope="module")
def dashboard_url():
    class QuietHandler(SimpleHTTPRequestHandler):
        def translate_path(self, path):
            local = Path(super().translate_path(path))
            if local.parent == DASHBOARD.parent / "data":
                return str(SNAPSHOTS / local.name)
            return str(local)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(
        QuietHandler, directory=str(DASHBOARD.parent),
    ))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def dashboard_page(chromium, browser_api, dashboard_url, width, request):
    context = chromium.new_context(
        viewport={"width": width, "height": 900}, locale="en-GB",
        timezone_id="UTC", reduced_motion="reduce",
    )
    context.tracing.start(screenshots=True, snapshots=True)
    page = context.new_page()
    errors = []
    responses = {}
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda message: errors.append(message.text)
            if message.type in {"error", "warning"} else None)
    page.on("requestfailed", lambda item: errors.append(f"Failed request: {item.url}"))

    def response_received(response):
        if response.url.startswith(dashboard_url):
            responses[urlsplit(response.url).path] = response.status
            if response.status >= 400:
                errors.append(f"HTTP {response.status}: {response.url}")

    page.on("response", response_received)
    # Keep the declared fallback-font layout deterministic without relying on
    # third-party font service availability. All project data uses real HTTP.
    # https://playwright.dev/python/docs/network#handle-requests
    page.route("https://fonts.googleapis.com/**", lambda route: route.fulfill(
        status=200, content_type="text/css", body="",
    ))
    # Exercise the reviewed 2026-12-03 evidence without time-dependent expiry.
    # https://playwright.dev/python/docs/clock#test-with-predefined-time
    page.clock.set_fixed_time(datetime(2026, 12, 3, 18, tzinfo=UTC))
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    name = request.node.name
    try:
        page.goto(dashboard_url, wait_until="load")
        browser_api.expect(page.locator("#phd-admissions-summary")).to_have_text(
            re.compile(r"^\d+ programmes · \d+ verified deadlines$"),
        )
        browser_api.expect(page.locator("#cnt")).not_to_contain_text("Loading")
        browser_api.expect(page.locator("#official-calls-summary")).not_to_contain_text("Loading")
        browser_api.expect(page.locator("#health-label")).not_to_contain_text("Checking")
        yield page
        for path in ("phd_admissions.json", "admissions_community_reports.json",
                     "official_phd_calls.json", "listings.json", "health.json"):
            assert responses.get("/data/" + path) == 200, (path, responses)
        assert not errors, errors
    finally:
        page.screenshot(path=str(ARTIFACTS / f"{name}.png"))
        context.tracing.stop(path=str(ARTIFACTS / f"{name}.zip"))
        context.close()


def assert_no_horizontal_overflow(page, selector):
    sizes = page.evaluate("""selector => ({
      viewport: window.innerWidth,
      document: document.documentElement.scrollWidth,
      elements: [...document.querySelectorAll(selector)].map(element => {
        const box = element.getBoundingClientRect();
        return {name: element.id || element.className,
          width: box.width, left: box.left, right: box.right,
          scroll: element.scrollWidth, client: element.clientWidth};
      }).filter(box => box.width > 0)
    })""", selector)
    assert sizes["document"] <= sizes["viewport"] + 1, sizes
    for box in sizes["elements"]:
        assert box["left"] >= -1 and box["right"] <= sizes["viewport"] + 1, box
        assert box["scroll"] <= box["client"] + 1, box


def capture(page, label, width):
    page.screenshot(path=str(ARTIFACTS / f"{label}-{width}.png"))


def styles():
    return DASHBOARD.read_text(encoding="utf-8").split("<style>", 1)[1].split("</style>", 1)[0]


def rule(css, selector):
    return re.findall(r"(?m)^\s*" + re.escape(selector) + r"\s*\{([^{}]*)\}", css)


def test_long_compensation_cannot_force_a_narrow_title_column():
    css = styles()
    html = DASHBOARD.read_text(encoding="utf-8")
    layout = rule(css, ".row-main")
    assert "minmax(0, 1fr)" in layout[0]
    assert "fit-content(40%)" in layout[0]
    salary = rule(css, ".tag-salary")[0]
    assert "white-space: normal" in salary
    assert "max-width: 100%" in salary
    assert "overflow-wrap: anywhere" in salary
    assert "min-width: 0" in rule(css, ".row-info")[0]
    assert "flex-wrap: wrap" in rule(css, ".row-badges")[0]
    assert "grid-row: 2" in rule(css, ".row-info")[-1]
    assert "grid-row: 3" in rule(css, ".row-badges")[-1]
    renderer = html.split("function renderLedger(rows)", 1)[1].split("// Render Grid Cards", 1)[0]
    assert 'class="row-info"' in renderer
    assert 'class="row-badges"' in renderer
    assert "minmax(min(100%, 340px), 1fr)" in css


@pytest.mark.parametrize("width", [1200, 820, 390, 320])
@pytest.mark.parametrize("compensation", [
    "Remuneration in accordance with the guidelines of the MPG funding agreements "
    "(65 per cent of EG13, TVöD-Bund)",
    "VeryLongUnbrokenCompensationText" * 10,
])
def test_salary_badge_wraps_without_crushing_title(width, compensation, chromium):
    from html import escape

    html = f"""<!doctype html><html><head>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <style>{styles()}</style></head>
    <body style="margin:0;padding:18px"><div class="rows-container">
      <div class="row"><div class="row-main">
        <span class="dl">22 Nov 2026</span>
        <div class="row-info">
          <h4>Research Fellow positions (Doctoral Researchers)</h4>
          <p>Max-Planck-Institut für ausländisches öffentliches Recht
          und Völkerrecht · Heidelberg, Germany</p>
        </div>
        <div class="row-badges">
          <span class="tag">PhD</span>
          <span class="tag-salary">{escape(compensation)}</span>
        </div><i class="chev"></i>
      </div></div>
    </div></body></html>"""
    context = chromium.new_context(viewport={"width": width, "height": 800})
    try:
        page = context.new_page()
        page.set_content(html)
        sizes = page.evaluate("""() => {
            const r = selector => {
              const b = document.querySelector(selector).getBoundingClientRect();
              return {width:b.width,left:b.left,right:b.right,top:b.top};
            };
            return {
              row:r('.row-main'), title:r('.row-info h4'),
              salary:r('.tag-salary'), badges:r('.row-badges'),
              scrollWidth:document.documentElement.scrollWidth
            };
        }""")
        assert sizes["scrollWidth"] <= width + 1
        assert sizes["salary"]["right"] <= sizes["row"]["right"] - 8
        assert sizes["title"]["width"] >= sizes["row"]["width"] * (
            0.3 if width > 780 else 0.6
        )
        if width <= 780:
            assert sizes["badges"]["top"] > sizes["title"]["top"]
    finally:
        context.close()


@pytest.mark.parametrize("width", [1200, 390])
def test_admissions_filters_keep_exemptions_funding_and_closed_calls_scoped(
    dashboard_page, browser_api, width,
):
    page, expect = dashboard_page, browser_api.expect
    programmes = json.loads((SNAPSHOTS / "phd_admissions.json").read_text(encoding="utf-8"))
    summary = page.locator("#phd-admissions-summary")
    expect(summary).to_contain_text(f"{len(programmes['programmes'])} programmes")
    page.locator("#phd-admissions-refine > summary").click()
    expect(page.locator("#phd-admissions-refine select")).to_have_count(12)
    assert page.locator("#phd-admissions-refine select").evaluate_all(
        "elements => elements.every(element => element.labels.length > 0)",
    )
    page.get_by_role("searchbox", name="Search Economics PhD programmes").fill("HEC Paris")
    for control, value in (("intake", "2027"), ("round", "1"),
                           ("applicant-country", "IR"), ("gre", "not_required"),
                           ("gmat", "not_required"), ("english", "not_required"),
                           ("exemption", "applicable")):
        page.locator("#phd-admissions-" + control).select_option(value)
    expect(summary).to_have_text(re.compile(r"^1 programme ·"))
    results = page.locator("#phd-admissions-results")
    expect(results).to_contain_text("For selected application: GRE: Not required")
    expect(results).to_contain_text("2027 intake")
    expect(results).to_contain_text("Round 1")
    results.locator(".admissions-details > summary").click()
    expect(results.locator(".admissions-details[open]")).to_have_count(1)
    assert_no_horizontal_overflow(page,
        ".admissions-controls, .admissions-refine-grid, .admissions-refine select, "
        "#phd-admissions-results .admissions-entry, .admissions-details-body")
    results.scroll_into_view_if_needed()
    capture(page, "hec-exemption", width)
    page.locator("#phd-admissions-round").select_option("2")
    expect(summary).to_have_text("0 programmes · 0 verified deadlines")
    expect(results).to_contain_text("No programmes match these filters")

    page.get_by_role("button", name="Reset refinements").click()
    page.get_by_role("searchbox", name="Search Economics PhD programmes").fill("GradAB")
    page.locator("#phd-admissions-intake").select_option("2027")
    page.locator("#phd-admissions-funding").select_option("scholarship")
    expect(summary).to_have_text(re.compile(r"^1 programme ·"))
    page.locator("#phd-admissions-intake").select_option("2028")
    expect(summary).to_have_text("0 programmes · 0 verified deadlines")

    page.get_by_role("button", name="Reset refinements").click()
    page.get_by_role("searchbox", name="Search Economics PhD programmes").fill("HKU")
    page.get_by_label("Country for PhD admissions").select_option("DE")
    expect(summary).to_have_text("1 programme · 0 verified deadlines")
    expect(results).to_contain_text("Previous call closed")
    expect(results).to_contain_text("Germany")
    expect(results).to_contain_text("Hong Kong")
    results.locator(".admissions-details > summary").click()
    expect(results).to_contain_text("Requires: Form A")
    assert_no_horizontal_overflow(page,
        "#phd-admissions-results .admissions-entry, .admissions-details-body")
    results.scroll_into_view_if_needed()
    capture(page, "closed-joint-programme", width)
    page.get_by_label("Deadline verification").select_option("verified")
    expect(summary).to_have_text("0 programmes · 0 verified deadlines")
    expect(page.locator("#admissions-community-results")).to_contain_text(
        "No reviewed applicant experiences have been shared yet",
    )


@pytest.mark.parametrize("width", [1200, 390])
def test_employer_dossiers_keep_official_proof_and_discovery_links_distinct(
    dashboard_page, browser_api, dashboard_url, width,
):
    page, expect = dashboard_page, browser_api.expect
    records = json.loads((SNAPSHOTS / "listings.json").read_text(encoding="utf-8"))["listings"]
    for listing_id in (366, 219, 527, 395):
        record = next(item for item in records if item["id"] == listing_id)
        page.goto(dashboard_url + f"#listing-{listing_id}")
        modal = page.get_by_role("dialog")
        expect(modal).to_be_visible()
        expect(page.locator("#modal-title")).to_have_text(record["title"])
        expect(page.get_by_role("link", name="Read the employer advert ↗")).to_have_attribute(
            "href", record["official_evidence"]["source_url"],
        )
        expect(page.locator("#modal-src-link")).to_have_text("Discovery source")
        expect(page.locator("#modal-src-link")).to_have_attribute("href", record["source_url"])
        expect(page.locator("#modal-apply-link")).to_have_attribute("href", record["apply_url"])
        expect(page.locator("#modal-grid")).to_contain_text(record["degree_note"])
        expect(page.locator("#modal-summary")).to_have_text(record["summary"])
        expect(page.locator("#modal-badges")).not_to_contain_text("Availability unverified")
        assert_no_horizontal_overflow(page,
            "#detail-modal, .modal-header, .modal-body, .modal-grid, .modal-footer")
        capture(page, f"employer-{listing_id}", width)
        page.get_by_role("button", name="Close dialog").click()
        expect(modal).to_be_hidden()


@pytest.mark.parametrize("width", [320, 390, 780, 1200])
def test_navigation_destinations_fit_viewport(dashboard_page, browser_api, width):
    page, expect = dashboard_page, browser_api.expect
    nav = page.locator("header nav")
    expect(nav.get_by_role("link")).to_have_count(5)
    for link in nav.get_by_role("link").all():
        expect(link).to_be_visible()
    expect(page.get_by_role("button", name="Toggle theme")).to_be_visible()
    assert_no_horizontal_overflow(
        page, "header .wrap, header nav, header nav a, header .brand, #theme",
    )
