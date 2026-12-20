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
from src.feedback import FeedbackStore
from src.model_registry import ModelRegistry

pytestmark = [pytest.mark.step_log, pytest.mark.parametrize("width", [1440])]

ANALYST = "browser-regression-analyst"
SAVE = '.st-key-review_detail [data-testid="stFormSubmitButton"] button'
REVIEW_STATE = ".st-key-review_state"
ANALYZE = ".st-key-triage_submit button"
RETRAIN = ".st-key-retrain_model button"
INTERRUPTED = "Training did not run. The request was interrupted. Try again."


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
    wait_until(console, lambda: steps_taken(console.workspace, step) > before, step)


def wait_until(console, condition, step):
    deadline = time.monotonic() + 30
    while not condition():
        assert time.monotonic() < deadline, f"the console did not reach {step!r} again"
        console.page.wait_for_timeout(20)


def empty_registry(console):
    """Only to hold: once it exists, every run reads it before it draws the page."""

    registry = console.workspace.root / "models/registry/registry.sqlite"
    with ModelRegistry(registry.parent)._connect(initialize=True):
        return registry


def status_box(page, label):
    return page.get_by_test_id("stExpander").filter(has=page.get_by_text(label, exact=True))


@contextmanager
def held_call(console, step, number=1):
    hold = console.workspace.root / f"hold-{step}-{number}"
    hold.touch()
    try:
        yield
    finally:
        hold.unlink()


def workspace(page, name):
    select(page, name)
    heading = {"Model": "Model operations", "Triage": "Connection triage"}
    expect(page.get_by_role("heading", name=heading[name], exact=True)).to_be_visible()


@pytest.mark.parametrize("early_return", [True, False])
def test_analysis_survives_leaving_during_ticket_write(console, early_return):
    page = console.page
    with locked(console.workspace.database, "IMMEDIATE"):
        with reaches(console, "ticket"):
            page.locator(ANALYZE).click()
        expect(page.locator(ANALYZE)).to_be_disabled()
        workspace(page, "Model")
        idle(page)
        if early_return:
            workspace(page, "Triage")
            expect(status_box(page, "Finishing the previous triage request")).to_be_visible()
            expect(page.locator(ANALYZE)).to_be_disabled()
            # A return must not trap the user in the wait.
            workspace(page, "Model")
            idle(page)
            workspace(page, "Triage")
            expect(page.locator(ANALYZE)).to_be_disabled()
    if not early_return:
        wait_until(console, lambda: rows(console, "SELECT id FROM tickets"), "stored ticket")
        workspace(page, "Triage")
    expect(page.get_by_text("STORED AS TICKET #1", exact=True)).to_be_visible()
    expect(page.locator(".soc-verdict")).to_contain_text("REQUIRES ANALYST VALIDATION")
    expect(page.locator(ANALYZE)).to_be_enabled()
    idle(page)
    assert steps_taken(console.workspace, "scoring") == 1
    assert rows(console, "SELECT id FROM tickets") == [(1,)]


@pytest.mark.parametrize("when", ["before-disable", "during-write"])
def test_double_click_analyze_then_an_intentional_repeat(console, when):
    page = console.page
    if when == "before-disable":
        # Block both startup reads. Unlike dblclick on the running page, both
        # presses reach the server before either run can disable the button.
        with locked(empty_registry(console), "EXCLUSIVE"):
            for _ in range(2):
                with reaches(console, "run"):
                    page.locator(ANALYZE).click()
    else:
        with locked(console.workspace.database, "IMMEDIATE"):
            with reaches(console, "ticket"):
                page.locator(ANALYZE).dblclick(delay=150)
            expect(page.locator(ANALYZE)).to_be_disabled()
    expect(page.get_by_text("STORED AS TICKET #1", exact=True)).to_be_visible()
    idle(page)
    assert steps_taken(console.workspace, "scoring") == 1
    analyze(page, alert=True)
    assert rows(console, "SELECT COUNT(DISTINCT event_id) FROM tickets") == [(2,)]


def test_database_switch_during_analysis_never_moves_or_restores_the_ticket(console):
    page = console.page
    original = console.workspace.database
    other = original.with_name("second.db")
    path = page.get_by_role("textbox", name="Review database", exact=True)
    with locked(original, "IMMEDIATE"):
        with reaches(console, "ticket"):
            page.locator(ANALYZE).click()
        path.fill(str(other))
        path.press("Enter")
        expect(status_box(page, "Finishing the previous triage request")).to_be_visible()
        expect(page.locator(ANALYZE)).to_be_disabled()
    expect(page.locator(ANALYZE)).to_be_enabled()
    idle(page)
    assert rows(console, "SELECT id FROM tickets") == [(1,)]
    with sqlite3.connect(other.as_uri() + "?mode=ro", uri=True) as connection:
        assert connection.execute("SELECT COUNT(*) FROM tickets").fetchone() == (0,)
    expect(page.locator(".soc-verdict")).to_have_count(0)
    with reaches(console, "run"):
        path.fill(str(original))
        path.press("Enter")
    idle(page)
    expect(page.locator(".soc-verdict")).to_have_count(0)


@pytest.mark.parametrize("step", ["loading", "scoring"])
def test_leave_during_cold_load_or_cleared_connection(console, step):
    page = console.page
    page.get_by_role("spinbutton", name="Test row", exact=True).fill("2")
    with held_call(console, step):
        with reaches(console, step):
            page.locator(ANALYZE).click()
        workspace(page, "Model")
        idle(page)
    workspace(page, "Triage")
    expect(page.locator(ANALYZE)).to_be_enabled()
    idle(page)
    if step == "loading":
        expect(page.get_by_text("Scoring did not run", exact=False)).to_be_visible()
        assert steps_taken(console.workspace, "scoring") == 0
        page.get_by_role("spinbutton", name="Test row", exact=True).fill("2")
        analyze(page, alert=False)
    expect(page.locator(".soc-verdict")).to_contain_text("NO TICKET GENERATED")
    assert steps_taken(console.workspace, "scoring") == 1
    assert rows(console, "SELECT id FROM tickets") == []


def test_leaving_mid_replay_counts_the_current_ticket_and_stops(console):
    page = console.page
    select(page, "Live replay")
    page.get_by_role("spinbutton", name="Events", exact=True).fill("3")
    page.get_by_role("spinbutton", name="Interval (seconds)", exact=True).fill("0")
    with held_call(console, "scoring", 2):
        page.locator(ANALYZE).click()
        wait_until(console, lambda: steps_taken(console.workspace, "scoring") == 2, "second event")
        workspace(page, "Model")
        idle(page)
    workspace(page, "Triage")
    expect(page.get_by_text("Replay stopped after 2", exact=False)).to_be_visible()
    expect(page.get_by_text("2 processed / 3 requested", exact=False)).to_be_visible()
    expect(page.get_by_text("STORED AS TICKET #2", exact=True)).to_be_visible()
    assert steps_taken(console.workspace, "scoring") == 2
    assert rows(console, "SELECT id FROM tickets ORDER BY id") == [(1,), (2,)]


def eligible_cohort(console):
    """Five alert tickets, each corrected by two agreeing reviewers, so Retrain can run."""

    store = FeedbackStore(console.workspace.database)
    for ticket in range(1, 6):
        analyze(console.page, alert=True)
        for reviewer in ("first", "second"):
            store.record_review(
                ticket, disposition="false_positive", corrected_class="dos", reviewed_by=reviewer
            )


@pytest.mark.candidate_evaluation
@pytest.mark.parametrize("action", ["return-before", "return-after", "double-click", "change-db"])
def test_one_candidate_during_registration(console, action):
    page = console.page
    eligible_cohort(console)
    database = empty_registry(console)
    registry = ModelRegistry(database.parent)
    workspace(page, "Model")
    expect(page.locator(RETRAIN)).to_be_enabled()
    idle(page)
    with locked(database, "IMMEDIATE"):
        if action == "double-click":
            page.locator(RETRAIN).dblclick(delay=150)
        else:
            page.locator(RETRAIN).click()
        # The immutable bundle is on disk, but registration cannot have committed.
        wait_until(console, lambda: any(database.parent.glob("[0-9a-f]*/manifest.json")), "bundle")
        assert not registry.candidates()
        expect(page.locator(RETRAIN)).to_be_disabled()
        if action == "change-db":
            path = page.get_by_role("textbox", name="Review database", exact=True)
            path.fill(str(console.workspace.database.with_name("other.db")))
            path.press("Enter")
            expect(
                page.get_by_text("No consensus-approved cohort yet", exact=False)
            ).to_be_visible()
        elif action != "double-click":
            workspace(page, "Triage")
            idle(page)
        if action == "return-before":
            workspace(page, "Model")
            expect(status_box(page, "Training a separate candidate")).to_be_visible()
            expect(page.locator(RETRAIN)).to_be_disabled()
    if action == "return-after":
        wait_until(console, registry.candidates, "registration")
        workspace(page, "Model")
    expect(page.get_by_text("Candidate saved; active model unchanged", exact=True)).to_be_visible()
    if action == "change-db":
        expect(page.locator(RETRAIN)).to_be_disabled()
        expect(
            page.get_by_text(f"Training review database: {console.workspace.database}", exact=True)
        ).to_be_visible()
    else:
        expect(page.locator(RETRAIN)).to_be_enabled()
    idle(page)
    assert steps_taken(console.workspace, "training") == 1
    (candidate,) = registry.candidates()
    assert candidate["accepted"]
    receipt = f"Saved candidate: {candidate['id']} | Passed"
    expect(page.get_by_text(receipt, exact=True)).to_be_visible()
    if action == "change-db":
        path.fill(str(console.workspace.database))
        path.press("Enter")
        expect(page.locator(RETRAIN)).to_be_enabled()
        idle(page)
        expect(page.get_by_text(receipt, exact=True)).to_have_count(0)
    assert registry.state() == {"active": None, "previous": None, "generation": 0}
    assert not registry.history()


@pytest.mark.candidate_evaluation
def test_training_stopped_before_it_starts_is_reported_and_can_be_retried(console):
    """D5: the press has claimed the request, and the analyst leaves before training starts.

    Holding inside create_candidate would test another path: training would have begun.
    """

    page = console.page
    registry = ModelRegistry(console.workspace.root / "models/registry")
    eligible_cohort(console)
    workspace(page, "Model")
    expect(page.locator(RETRAIN)).to_be_enabled()
    idle(page)
    with held_call(console, "claimed"):
        with reaches(console, "claimed"):
            page.locator(RETRAIN).click()
        expect(page.locator(RETRAIN)).to_be_disabled()
        workspace(page, "Triage")  # a new run draws it while the request is held
        idle(page)
    # Released, the held run stops at its next Streamlit call, before any training.
    wait_until(console, lambda: steps_taken(console.workspace, "settled") == 1, "settled")
    workspace(page, "Model")
    expect(status_box(page, "Candidate training failed")).to_be_visible()
    expect(page.get_by_text(INTERRUPTED, exact=True)).to_be_visible()
    expect(status_box(page, "Training a separate candidate")).to_have_count(0)
    expect(page.locator(RETRAIN)).to_be_enabled()
    idle(page)
    assert steps_taken(console.workspace, "claimed") == 1
    assert steps_taken(console.workspace, "training") == 0
    assert not registry.candidates()
    assert registry.state() == {"active": None, "previous": None, "generation": 0}
    assert not registry.history()

    # One deliberate retry trains one candidate and promotes nothing.
    page.locator(RETRAIN).click()
    expect(page.get_by_text("Candidate saved; active model unchanged", exact=True)).to_be_visible()
    expect(page.get_by_text(INTERRUPTED, exact=True)).to_have_count(0)
    expect(page.locator(RETRAIN)).to_be_enabled()
    idle(page)
    assert steps_taken(console.workspace, "training") == 1
    (candidate,) = registry.candidates()
    outcome = "Passed" if candidate["accepted"] else "Rejected"
    receipt = f"Saved candidate: {candidate['id']} | {outcome}"
    expect(page.get_by_text(receipt, exact=True)).to_be_visible()
    assert registry.state() == {"active": None, "previous": None, "generation": 0}
    assert not registry.history()


def only_this_run(page):
    """Nothing on the page is left over from an earlier run, the page just left included.

    Streamlit removes what a run has not drawn only when that run finishes, and a page that
    waits has not finished: until then it marks those elements stale and fades them. Call
    this once the wait's status box is visible. Everything above the box is drawn by then,
    and a long timeout could pass only after the wait had ended. Empty slots (st.empty)
    are left out: Streamlit marks every one stale while a run is going, and none shows.
    """
    leftover = page.locator('[data-stale="true"]:not(:has(> [data-testid="stEmpty"]))')
    expect(leftover).to_have_count(0, timeout=5_000)


@pytest.mark.candidate_evaluation
def test_model_waiting_for_training_shows_nothing_left_from_triage(console):
    """C16: Model kept Triage's verdict, evidence and ticket on screen while it waited."""

    page = console.page
    eligible_cohort(console)
    workspace(page, "Model")
    expect(page.locator(RETRAIN)).to_be_enabled()
    idle(page)
    with held_call(console, "training"):
        with reaches(console, "training"):
            page.locator(RETRAIN).click()
        workspace(page, "Triage")
        expect(page.get_by_text("STORED AS TICKET #5", exact=True)).to_be_visible()
        idle(page)
        workspace(page, "Model")
        expect(status_box(page, "Training a separate candidate")).to_be_visible()
        expect(page.locator(RETRAIN)).to_be_disabled()
        only_this_run(page)
        expect(page.locator(".soc-verdict")).to_have_count(0)
        expect(page.get_by_text("Incident ticket", exact=True)).to_have_count(0)
        console.screenshot("model-waiting-after-triage")
    expect(page.get_by_text("Candidate saved; active model unchanged", exact=True)).to_be_visible()
    expect(page.locator(RETRAIN)).to_be_enabled()
    idle(page)
    assert steps_taken(console.workspace, "training") == 1


@pytest.mark.candidate_evaluation
def test_triage_waiting_for_its_ticket_shows_nothing_left_from_model(console):
    """C16, the other way: Model's candidate controls and report stayed below the wait."""

    page = console.page
    eligible_cohort(console)
    workspace(page, "Model")
    page.locator(RETRAIN).click()
    expect(page.get_by_text("SELECTED CANDIDATE", exact=True)).to_be_visible()
    idle(page)
    workspace(page, "Triage")
    idle(page)
    ticket = steps_taken(console.workspace, "ticket") + 1
    with held_call(console, "ticket", ticket):
        with reaches(console, "ticket"):
            page.locator(ANALYZE).click()
        workspace(page, "Model")
        expect(page.locator(".st-key-promote_candidate")).to_be_visible()
        idle(page)
        workspace(page, "Triage")
        expect(status_box(page, "Finishing the previous triage request")).to_be_visible()
        expect(page.locator(ANALYZE)).to_be_disabled()
        only_this_run(page)
        expect(page.locator(".st-key-promote_candidate")).to_have_count(0)
        expect(page.get_by_text("SELECTED CANDIDATE", exact=True)).to_have_count(0)
        console.screenshot("triage-waiting-after-model")
    expect(page.get_by_text(f"STORED AS TICKET #{ticket}", exact=True)).to_be_visible()
    expect(page.locator(ANALYZE)).to_be_enabled()
    idle(page)
    assert rows(console, "SELECT COUNT(*) FROM tickets") == [(ticket,)]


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
    expect(page.locator(".soc-verdict")).to_have_count(0)
    expect(page.get_by_text("STORED AS TICKET #1", exact=True)).to_have_count(0)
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


def test_filter_change_during_save_confirms_the_stored_review(console):
    page = console.page
    analyze(page, alert=True)
    open_queue(page, "Unreviewed")
    draft_review(page, ticket=1)
    expect(page.get_by_test_id("stToast")).to_have_count(0)
    with locked(console.workspace.database, "IMMEDIATE"):
        with reaches(console, "saving"):
            page.locator(SAVE).click()
        with reaches(console, "run"):
            select(page, "All", scope=page.locator(REVIEW_STATE))
    expect(toast(page)).to_be_visible()
    expect(page.locator('[class*="st-key-review_queue_table_"][class*="_all_"]')).to_be_visible()
    idle(page)
    assert reviewed_tickets(console) == [1]
    assert steps_taken(console.workspace, "saving") == 1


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
