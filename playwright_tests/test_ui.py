"""Browser tests (docs/spec/quality.md): review happy path, keyboard flow,
research progress. Run with: uv run pytest playwright_tests/"""

import re

from playwright.sync_api import Page, expect


def test_review_happy_path_and_page_jump(page: Page, live_server: str) -> None:
    page.goto(f"{live_server}/review")
    page.get_by_role("link", name="P1").click()
    expect(page.locator("#queue-position")).to_contain_text("1 of 2")
    frame = page.locator("#pdf-frame")
    expect(frame).to_have_attribute("src", re.compile(r"/datasheets/\d+#page=2"))
    page.locator("tr.review-field[data-field='environment']").click()
    expect(frame).to_have_attribute("src", re.compile(r"#page=2$"))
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


def test_research_progress(page: Page, live_server: str) -> None:
    page.goto(f"{live_server}/research")
    expect(page.locator("#research-status")).to_contain_text("running", timeout=5000)
    expect(page.locator("#research-status")).to_contain_text("reading datasheet")


def test_home_and_cameras_render(page: Page, live_server: str) -> None:
    page.goto(live_server)
    expect(page.locator("#drop-zone")).to_be_visible()
    page.goto(f"{live_server}/cameras")
    expect(page.locator("table")).to_contain_text("P2")
