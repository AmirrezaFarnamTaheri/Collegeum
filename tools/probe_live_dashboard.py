"""Read-only Chromium acceptance of the actual public Collegeum deployment."""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

URL = "https://amirrezafarnamtaheri.github.io/Collegeum/"
DATA = (
    "phd_admissions.json", "admissions_community_reports.json",
    "official_phd_calls.json", "listings.json", "health.json",
)
ARTIFACTS = Path("build/live-dashboard")


def main():
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    reports = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            for width in (390, 1280):
                page = browser.new_page(
                    viewport={"width": width, "height": 900}, locale="en-GB",
                    timezone_id="UTC", reduced_motion="reduce",
                )
                errors = []
                responses = {}
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("console", lambda message: errors.append(message.text)
                        if message.type == "error" else None)

                def response_received(response):
                    if response.url.startswith(URL):
                        responses[urlsplit(response.url).path] = response.status

                page.on("response", response_received)
                page.route("https://fonts.googleapis.com/**", lambda route: route.fulfill(
                    status=200, content_type="text/css", body="",
                ))
                try:
                    response = page.goto(URL, wait_until="load", timeout=60000)
                    assert response and response.status == 200 and page.url == URL
                    expect(page.locator("#phd-admissions-summary")).to_have_text(
                        re.compile(r"^\d+ programmes · \d+ verified deadlines$"), timeout=30000,
                    )
                    expect(page.locator("#cnt")).not_to_contain_text("Loading", timeout=30000)
                    expect(page.locator("#official-calls-summary")).not_to_contain_text(
                        "Loading", timeout=30000,
                    )
                    expect(page.locator("#health-label")).not_to_contain_text(
                        "Checking", timeout=30000,
                    )
                    for name in DATA:
                        assert responses.get("/Collegeum/data/" + name) == 200, (name, responses)
                    assert page.evaluate(
                        "document.documentElement.scrollWidth <= window.innerWidth + 1"
                    ), f"Horizontal overflow at {width}px"
                    assert not errors, errors
                    reports.append({
                        "viewport": width, "status": "passed",
                        "admissions": page.locator("#phd-admissions-summary").inner_text(),
                        "responses": responses,
                    })
                finally:
                    page.screenshot(path=str(ARTIFACTS / f"dashboard-{width}.png"))
                    page.close()
        finally:
            browser.close()
    print(json.dumps(reports, indent=2))
    (ARTIFACTS / "report.json").write_text(json.dumps(reports, indent=2) + "\n")


if __name__ == "__main__":
    main()
