"""What the console shows while it is busy, and when the analyst does not wait for it.

Streamlit answers a change during a run by stopping that run and starting another. These
cases hold the app with a database lock, as another program would, until the second change
has arrived, so they do not depend on how fast the machine is.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

import pytest
from playwright.sync_api import expect

from browser_tests.test_console import (
    analyze,
    disposition,
    idle,
    rows,
    select,
    select_ticket,
    settled,
)
from src.model_registry import ModelRegistry

pytestmark = pytest.mark.parametrize("width", [1440])

SAVE = '.st-key-review_detail [data-testid="stFormSubmitButton"] button'
REVIEW_STATE = ".st-key-review_state"


@contextmanager
def locked(database: Path, mode: str):
    """Another program holds this database. The app waits for it for up to 10 seconds."""

    connection = sqlite3.connect(database, isolation_level=None, timeout=10)
    try:
        connection.execute(f"BEGIN {mode}")
        yield
    finally:
        connection.rollback()
        connection.close()


def status_box(page, label):
    return page.get_by_test_id("stExpander").filter(has=page.get_by_text(label, exact=True))


def open_queue(page, state):
    """The review queue with no ticket selected.

    Wait for the current run first. Leaving it early can bring the queue back with its old
    ticket selected, and the next click on that row would then clear the selection.
    """

    idle(page)
    select(page, "Review queue")
    select(page, state, scope=page.locator(REVIEW_STATE))
    expect(page.get_by_text("No ticket selected", exact=True)).to_be_visible()
    idle(page)
    settled(page)


def draft_review(page, *, ticket, index=0):
    select_ticket(page, index=index, ticket=ticket)
    disposition(page, "Confirmed attack")
    page.get_by_role("textbox", name="Analyst", exact=True).fill("browser-regression-analyst")
    # The disposition starts a run. Wait for it, or the lock below would hold that one.
    expect(page.locator(SAVE)).to_be_enabled()
    idle(page)


def reviewed_tickets(console):
    return [ticket for (ticket,) in rows(console, "SELECT ticket_id FROM reviews ORDER BY id")]


def saved_message(page):
    return page.get_by_test_id("stToast").filter(has_text="Review saved")


def test_status_box_is_open_while_triage_runs(console):
    """C11: it was drawn closed, so a replay's progress bar was never visible."""

    page = console.page
    with locked(console.workspace.database, "IMMEDIATE"):  # the ticket cannot be stored yet
        page.locator(".st-key-triage_submit button").click()
        working = status_box(page, "Analyzing connection")
        expect(working.get_by_text("Active model: baseline-nsl-kdd", exact=True)).to_be_visible()
        console.screenshot("analysis-running")
    expect(page.get_by_text("Analysis complete", exact=True)).to_be_visible()

    select(page, "Live replay")
    page.get_by_role("spinbutton", name="Events", exact=True).fill("2")
    page.get_by_role("spinbutton", name="Interval (seconds)", exact=True).fill("5")
    page.locator(".st-key-triage_submit button").click()
    working = status_box(page, "Replaying events")
    expect(working.get_by_text("1/2 available events", exact=True).first).to_be_visible()
    expect(working.get_by_text("nsl-kdd-000000: dos / alert", exact=True)).to_be_visible()
    console.screenshot("replay-running")
    expect(page.get_by_text("Replay complete: 2 of 2 requested", exact=True)).to_be_visible()


def test_a_review_is_stored_once_and_reported_when_the_analyst_moves_on(console):
    """C12: a review sent just before another change could vanish without a message."""

    page, workspace = console.page, console.workspace
    registry = workspace.root / "models/registry/registry.sqlite"
    with ModelRegistry(registry.parent)._connect(initialize=True):
        pass  # an empty registry, only to hold: every run reads it before it draws the page
    analyze(page, alert=True)
    analyze(page, alert=True)

    # Sent, but the run that received it has not got as far as saving it.
    open_queue(page, "Unreviewed")
    draft_review(page, ticket=2)
    with locked(registry, "EXCLUSIVE"):
        page.locator(SAVE).click()
        expect(page.get_by_test_id("stApp")).to_have_attribute("data-test-script-state", "running")
        select(page, "All", scope=page.locator(REVIEW_STATE))
    expect(saved_message(page)).to_be_visible()
    assert reviewed_tickets(console) == [2]

    # The same, but the analyst has left the queue: it is refused, and says so there.
    open_queue(page, "Unreviewed")
    expect(page.get_by_test_id("stToast")).to_have_count(0)
    draft_review(page, ticket=1)
    with locked(registry, "EXCLUSIVE"):
        page.locator(SAVE).click()
        expect(page.get_by_test_id("stApp")).to_have_attribute("data-test-script-state", "running")
        select(page, "Triage")
    expect(page.get_by_role("heading", name="Connection triage", exact=True)).to_be_visible()
    expect(
        page.get_by_text("Review not saved. The review workspace or database changed.")
    ).to_be_visible()
    assert reviewed_tickets(console) == [2]

    # Already being written when the analyst leaves: it is stored, and confirmed there.
    open_queue(page, "Unreviewed")
    draft_review(page, ticket=1)
    with locked(workspace.database, "IMMEDIATE"):
        page.locator(SAVE).click()
        page.wait_for_timeout(2_000)
        select(page, "Triage")
    expect(page.get_by_role("heading", name="Connection triage", exact=True)).to_be_visible()
    expect(saved_message(page)).to_be_visible()
    expect(page.get_by_text("Review not saved", exact=False)).to_have_count(0)
    assert reviewed_tickets(console) == [2, 1]


def test_a_double_click_stores_one_review(console):
    """Under All the ticket stays listed after the save, so its form is still there."""

    page = console.page
    analyze(page, alert=True)
    open_queue(page, "All")
    draft_review(page, ticket=1)
    page.locator(SAVE).dblclick(delay=60)
    expect(saved_message(page)).to_be_visible()
    expect(
        page.locator(".st-key-review_detail").get_by_text("review-1", exact=True)
    ).to_be_visible()
    page.wait_for_timeout(500)
    idle(page)
    settled(page)
    assert reviewed_tickets(console) == [1]
