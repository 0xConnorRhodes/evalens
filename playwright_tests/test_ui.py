"""Browser tests (docs/spec/quality.md): review happy path, keyboard flow,
research progress. Run with: uv run pytest playwright_tests/"""

import re

from playwright.sync_api import Page, expect


def test_review_happy_path_and_page_jump(page: Page, live_server: str) -> None:
    # A page change must produce a FRESH document request for the datasheet:
    # Chrome's PDF viewer ignores fragment-only src changes after load, so
    # asserting the src attribute alone is not enough (that is how the
    # original defect passed this suite).
    datasheet_requests: list[str] = []
    page.on(
        "request",
        lambda request: (
            datasheet_requests.append(request.url) if "/datasheets/" in request.url else None
        ),
    )

    def request_count() -> int:
        return len(datasheet_requests)

    def wait_for_fresh_request(previous: int) -> None:
        for _ in range(50):
            if request_count() > previous:
                return
            page.wait_for_timeout(100)
        raise AssertionError("no fresh datasheet document request on page change")

    page.goto(f"{live_server}/review")
    page.get_by_role("link", name="P1").click()
    expect(page.locator("#queue-position")).to_contain_text("1 of 2")
    frame = page.locator("#pdf-frame")
    expect(frame).to_have_attribute("src", re.compile(r"/datasheets/\d+#page=2"))
    seen = request_count()
    if seen < 1:  # the initial document load must have happened
        raise AssertionError("datasheet was never requested")
    # Row click to a field evidenced on page 1: a fresh load at #page=1.
    page.locator("tr.review-field[data-field='form_factor']").click()
    expect(frame).to_have_attribute("src", re.compile(r"#page=1$"))
    wait_for_fresh_request(seen)
    seen = request_count()
    # The evidence "page 2" link: another fresh load, back at #page=2.
    page.locator("tr.review-field[data-field='environment'] .page-link-inline").click()
    expect(frame).to_have_attribute("src", re.compile(r"#page=2$"))
    wait_for_fresh_request(seen)
    page.locator("#approve-btn").click()
    expect(page.locator("#queue-position")).to_contain_text("1 of 1")
    expect(page.locator("h1")).to_contain_text("P2")
    expect(frame).to_have_attribute("src", re.compile(r"/datasheets/"))


def test_keyboard_flow(page: Page, live_server: str) -> None:
    page.goto(f"{live_server}/review/2")
    page.keyboard.press("?")
    expect(page.locator("#key-help")).to_be_visible()
    page.keyboard.press("j")
    page.keyboard.press("e")
    expect(page.locator("tr.review-field .edit-form:not(.d-none)").first).to_be_visible()
    page.keyboard.press("Escape")
    page.locator("body").click(position={"x": 5, "y": 5})
    page.keyboard.press("a")
    expect(page.locator("#review-pane")).to_contain_text("Review queue is empty")
    # The departed camera's PDF must not stay on screen.
    expect(page.locator("#pdf-pane")).to_be_hidden()


def test_research_progress(page: Page, live_server: str) -> None:
    page.goto(f"{live_server}/research")
    expect(page.locator("#research-status")).to_contain_text("running", timeout=5000)
    expect(page.locator("#research-status")).to_contain_text("reading datasheet")


def test_home_and_cameras_render(page: Page, live_server: str) -> None:
    page.goto(live_server)
    expect(page.locator("#drop-zone")).to_be_visible()
    page.goto(f"{live_server}/cameras")
    expect(page.locator("table")).to_contain_text("P2")
