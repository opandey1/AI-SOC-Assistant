"""Rendered colour contrast for PENDING_ITEMS C7, measured in Chromium.

Text must reach 4.5:1 (3:1 when large) and input or control boundaries 3:1 against
the colours next to them, compared unrounded. The workflow drives real states:
default, hover, keyboard focus, selected, pressed and an input error.
"""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import expect

from browser_tests.contrast import (
    BOUNDARY_MINIMUM,
    below_minimum,
    boundary_of,
    text_of,
    text_runs,
)
from browser_tests.test_console import analyze, disposition, select, select_ticket, settled

pytestmark = pytest.mark.parametrize("width", [1440])

# App-authored markup from src/ui.py; native widgets are measured one by one below.
CUSTOM = ", ".join(
    f".soc-{name}"
    for name in (
        "topbar",
        "section-label",
        "kv",
        "empty",
        "verdict",
        "card",
        "panel-header",
        "tile",
        "callout",
        "pill",
        "tag",
        "proto",
        "cohort",
    )
)
SELECTED_SEGMENT = '.stButtonGroup button[data-variant="segmented_control"][data-selected]'


class Report:
    def __init__(self, console):
        self.page = console.page
        self.path = console.artifacts / "contrast.json"
        self.items: dict[str, object] = {}
        self.failures: list[str] = []

    def custom_text(self, state: str) -> None:
        runs = text_runs(self.page, CUSTOM)
        self.items[f"{state}: custom text"] = runs
        self.failures += [f"{state}: {item}" for item in runs if below_minimum(item)]

    def text(self, name: str, locator) -> None:
        item = text_of(locator)
        self.items[name] = item
        if below_minimum(item):
            self.failures.append(f"{name}: {item}")

    def boundary(self, name: str, locator) -> None:
        item = boundary_of(locator)
        self.items[name] = item
        if item["ratio"] < BOUNDARY_MINIMUM:
            self.failures.append(f"{name}: {item}")

    def save(self) -> None:
        self.path.write_text(json.dumps(self.items, indent=2), encoding="utf-8")


def pressed(page, locator, report, name):
    """Measure a button while the pointer holds it down, then release it elsewhere."""

    locator.hover()
    page.mouse.down()
    try:
        report.text(name, locator.locator("p"))
    finally:
        page.mouse.move(1, 1)
        page.mouse.up()


def test_rendered_text_and_control_boundaries_meet_wcag_aa(console):
    page = console.page
    report = Report(console)
    sidebar = page.get_by_test_id("stSidebar")

    report.custom_text("empty triage")
    report.boundary("sidebar text input", sidebar.get_by_test_id("stTextInput"))
    report.boundary("sidebar selectbox", sidebar.get_by_test_id("stSelectbox"))
    report.boundary("source IP input", page.locator(".st-key-triage_source_ip"))
    # Streamlit loads a number input's code on first use. Until then its container is empty.
    expect(page.get_by_role("spinbutton", name="Test row", exact=True)).to_be_visible()
    report.boundary("test row input", page.locator(".st-key-triage_row"))
    for group in ("sidebar", "main"):
        scope = sidebar if group == "sidebar" else page.get_by_test_id("stMain")
        segment = scope.locator(SELECTED_SEGMENT).first
        report.text(f"{group} selected segment", segment.locator("p"))
        segment.hover()
        report.text(f"{group} selected segment, hovered", segment.locator("p"))
    report.boundary(
        "unselected segment",
        page.locator('.st-key-triage_input button[data-variant="segmented_control"]').last,
    )

    select(page, "JSON record")
    editor = page.get_by_role("textbox", name="Connection JSON", exact=True)
    expect(editor).to_be_visible()
    settled(page)
    report.boundary("JSON editor", page.locator(".st-key-triage_json"))
    submit = page.locator(".st-key-triage_submit button")
    editor.fill("{")
    submit.click()
    expect(page.get_by_text("Invalid connection input", exact=False)).to_be_visible()
    settled(page)
    report.text("input error", page.get_by_test_id("stAlert").locator("p").first)

    editor.fill(json.dumps(console.workspace.records["dos"], indent=2))
    analyze(page, alert=True)
    report.custom_text("DoS alert")
    page.mouse.move(1, 1)  # the click left the pointer over the button
    report.text("primary button", submit.locator("p"))
    submit.hover()
    report.text("primary button, hovered", submit.locator("p"))
    pressed(page, submit, report, "primary button, pressed")
    editor.focus()
    page.keyboard.press("Tab")
    expect(submit).to_be_focused()
    assert submit.evaluate("element => element.matches(':focus-visible')")
    report.text("primary button, keyboard focus", submit.locator("p"))
    report.boundary("download button", page.get_by_test_id("stDownloadButton"))

    analyze(page, alert=True)
    select(page, "Review queue")
    expect(page.get_by_text("No ticket selected", exact=True)).to_be_visible()
    report.text("review filter", page.locator(f".st-key-review_state {SELECTED_SEGMENT} p"))
    select_ticket(page)
    disposition(page, "False positive")
    pills = page.locator(".st-key-review_corrected_class")
    dos = pills.get_by_role("radio", name="DOS", exact=True)
    # The rerun that enables the class buttons takes a moment to start, and nothing is stale
    # until then, so settled() alone could pass while DOS is still drawn as disabled.
    expect(dos).to_be_enabled()
    settled(page)
    report.custom_text("review detail")
    report.text("corrected class", dos.locator("p"))
    dos.hover()
    report.text("corrected class, hovered", dos.locator("p"))
    dos.click()
    expect(dos).to_have_attribute("aria-checked", "true")
    settled(page)
    report.text("corrected class, selected and hovered", dos.locator("p"))
    page.mouse.move(1, 1)
    report.text("corrected class, selected", dos.locator("p"))
    report.boundary(
        "analyst input", page.locator(".st-key-review_detail").get_by_test_id("stTextInput")
    )
    report.boundary(
        "notes input", page.locator(".st-key-review_detail").get_by_test_id("stTextArea")
    )
    # The option card's own border is decorative; Streamlit's radio circle identifies it.
    option = page.locator('.st-key-review_disposition label[data-testid="stRadioOption"]')
    report.boundary("radio circle", option.last.locator("div").first)

    select(page, "Model")
    expect(page.get_by_text("Evaluation protocols", exact=True)).to_be_visible()
    settled(page)
    report.custom_text("model operations")

    report.save()
    assert not report.failures, "Contrast below WCAG AA:\n" + "\n".join(report.failures)
