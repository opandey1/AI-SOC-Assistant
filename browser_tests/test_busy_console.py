"""What the console shows while it is busy, and when the analyst does not wait for it.

Streamlit answers a change during a run by stopping that run and starting another. These
cases hold the app with a database lock, as another program would, and read the steps that
it logs (step_log.py), so they know when it has received both changes. They do not sleep,
but both changes must arrive within the 10 seconds that the app waits for a lock.
"""

from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
from playwright.sync_api import expect

from browser_tests.support import steps_taken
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

pytestmark = [pytest.mark.step_log, pytest.mark.parametrize("width", [1440])]

ANALYST = "browser-regression-analyst"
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


@contextmanager
def reaches(console, step):
    """Do something, then wait until it has brought the console to this step once more."""

    before = steps_taken(console.workspace, step)
    yield
    deadline = time.monotonic() + 30
    while steps_taken(console.workspace, step) == before:
        assert time.monotonic() < deadline, f"the console did not reach {step!r} again"
        console.page.wait_for_timeout(20)


def empty_registry(console):
    """Only to hold: once it exists, every run reads it before it draws the page."""

    registry = console.workspace.root / "models/registry/registry.sqlite"
    with ModelRegistry(registry.parent)._connect(initialize=True):
        return registry


def status_box(page, label):
    return page.get_by_test_id("stExpander").filter(has=page.get_by_text(label, exact=True))


def open_queue(page, state):
    """The review queue with this filter, and no ticket selected.

    Wait for the current run first. Leaving it early can bring the queue back with its old
    ticket selected, and the next click on that row would then clear the selection.
    """

    idle(page)
    select(page, "Review queue")
    select(page, state, scope=page.locator(REVIEW_STATE))
    # A click on the filter before's table would be lost. The key of each has its filter.
    expect(
        page.locator(f'[class*="st-key-review_queue_table_"][class*="_{state.lower()}_"]')
    ).to_be_visible()
    expect(page.get_by_text("No ticket selected", exact=True)).to_be_visible()
    idle(page)
    settled(page)


def draft_review(page, *, ticket, index=0):
    select_ticket(page, index=index, ticket=ticket)
    disposition(page, "Confirmed attack")
    page.get_by_role("textbox", name="Analyst", exact=True).fill(ANALYST)
    # The disposition starts a run. Wait for it, or the lock below would hold that one.
    expect(page.locator(SAVE)).to_be_enabled()
    idle(page)


def reviewed_tickets(console):
    return [ticket for (ticket,) in rows(console, "SELECT ticket_id FROM reviews ORDER BY id")]


def toast(page, text="Review saved"):
    return page.get_by_test_id("stToast").filter(has=page.get_by_text(text, exact=True))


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
    registry = empty_registry(console)
    analyze(page, alert=True)
    analyze(page, alert=True)

    # Sent, but the run that received it has not got as far as saving it.
    open_queue(page, "Unreviewed")
    draft_review(page, ticket=2)
    with locked(registry, "EXCLUSIVE"):
        with reaches(console, "run"):
            page.locator(SAVE).click()
        with reaches(console, "run"):
            select(page, "All", scope=page.locator(REVIEW_STATE))
    expect(toast(page)).to_be_visible()
    assert reviewed_tickets(console) == [2]

    # The same, but the analyst has left the queue: it is refused, and says so there.
    open_queue(page, "Unreviewed")
    expect(page.get_by_test_id("stToast")).to_have_count(0)
    draft_review(page, ticket=1)
    with locked(registry, "EXCLUSIVE"):
        with reaches(console, "run"):
            page.locator(SAVE).click()
        with reaches(console, "run"):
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
        with reaches(console, "saving"):
            page.locator(SAVE).click()
        with reaches(console, "run"):
            select(page, "Triage")
    expect(page.get_by_role("heading", name="Connection triage", exact=True)).to_be_visible()
    expect(toast(page)).to_be_visible()
    expect(page.get_by_text("Review not saved", exact=False)).to_have_count(0)
    assert reviewed_tickets(console) == [2, 1]


def test_a_second_press_on_the_same_draft_stores_nothing_more(console):
    """A double-click. Under All the ticket stays listed, so its form is still there."""

    page = console.page
    analyze(page, alert=True)
    open_queue(page, "All")
    draft_review(page, ticket=1)
    with locked(console.workspace.database, "IMMEDIATE"):
        with reaches(console, "saving"):
            page.locator(SAVE).click()
        with reaches(console, "run"):
            page.locator(SAVE).click()
    expect(toast(page)).to_be_visible()
    expect(
        page.locator(".st-key-review_detail").get_by_text("review-1", exact=True)
    ).to_be_visible()
    idle(page)
    settled(page)
    assert reviewed_tickets(console) == [1]


@pytest.mark.parametrize("blank", ["neither", "second", "first"])
def test_a_different_review_sent_meanwhile_is_answered_too(console, blank):
    """It used to take the place of the first, which was then lost, or stored unreported."""

    page, stored = console.page, []
    refused = {"neither": None, "first": 1, "second": 2}[blank]  # by the order sent
    registry = empty_registry(console)
    analyze(page, alert=True)
    open_queue(page, "All")
    draft_review(page, ticket=1)
    analyst = page.get_by_role("textbox", name="Analyst", exact=True)
    notes = page.get_by_role("textbox", name="Notes", exact=True)
    rounds = [(registry, "EXCLUSIVE", "run")]  # the first review has not got to its save yet
    if blank != "first":  # one without an analyst is refused before it gets that far
        rounds.append((console.workspace.database, "IMMEDIATE", "saving"))  # it is being written
    for database, mode, step in rounds:
        expect(page.get_by_test_id("stToast")).to_have_count(0)
        drafts = [f"first, {step}", f"second, {step}"]
        with locked(database, mode):
            for number, draft in enumerate(drafts, 1):
                analyst.fill("" if number == refused else ANALYST)
                notes.fill(draft)
                with reaches(console, step if number == 1 else "run"):
                    page.locator(SAVE).click()
        answer = f"Review {3 - refused} of 2 saved" if refused else "2 reviews saved"
        expect(toast(page, answer)).to_be_visible()
        console.screenshot(f"two-reviews-{blank}-{step}")
        idle(page)
        settled(page)
        # Only now is anything that the round before left on the page gone.
        message = (
            f"Review {refused} of 2 not saved. Enter an analyst name before recording a review."
        )
        expect(page.get_by_text(message, exact=True)).to_have_count(1 if refused else 0)
        expect(notes).to_have_value(drafts[1])  # what was typed last is still there
        stored += [draft for number, draft in enumerate(drafts, 1) if number != refused]
        saved = rows(console, "SELECT analyst_notes FROM reviews ORDER BY id")
        assert [note for (note,) in saved] == stored, "each once, in the order they were sent"


@pytest.mark.parametrize("leave", ["workspace", "database"])
def test_a_review_waiting_behind_another_is_refused_if_the_analyst_leaves(console, leave):
    """The run that waited for the first review used to save the second as well."""

    page, workspace = console.page, console.workspace
    other = workspace.root / "state" / "other.db"
    analyze(page, alert=True)
    open_queue(page, "All")
    draft_review(page, ticket=1)
    notes = page.get_by_role("textbox", name="Notes", exact=True)
    notes.fill("first")
    with locked(workspace.database, "IMMEDIATE"):
        with reaches(console, "saving"):
            page.locator(SAVE).click()
        notes.fill("second")
        with reaches(console, "run"):
            page.locator(SAVE).click()
        with reaches(console, "run"):
            if leave == "workspace":
                select(page, "Triage")
            else:
                path = page.get_by_role("textbox", name="Review database", exact=True)
                path.fill(str(other))
                path.press("Enter")
    expect(toast(page, "Review 1 of 2 saved")).to_be_visible()
    idle(page)
    settled(page)
    expect(
        page.get_by_text(
            "Review 2 of 2 not saved. The review workspace or database changed. "
            "Reselect the ticket and try again.",
            exact=True,
        )
    ).to_be_visible()
    saved = rows(console, "SELECT analyst_notes FROM reviews ORDER BY id")
    assert [note for (note,) in saved] == ["first"]
    if leave == "database":
        with sqlite3.connect(other.as_uri() + "?mode=ro", uri=True) as connection:
            assert connection.execute("SELECT COUNT(*) FROM reviews").fetchone() == (0,)
