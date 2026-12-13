"""Real local candidate training, promotion and rollback; synthetic, not quality evidence."""

import sqlite3

import pytest
from playwright.sync_api import expect

from browser_tests.contrast import BOUNDARY_MINIMUM, below_minimum, boundary_of, text_of
from browser_tests.test_console import (
    analyze,
    disposition,
    idle,
    layout,
    open_governance,
    rows,
    select,
    select_ticket,
)

pytestmark = [
    pytest.mark.candidate_evaluation,
    pytest.mark.parametrize("width", [1440, 1024, 390, 320]),
]


def selection(console):
    database = console.workspace.root / "models/registry/registry.sqlite"
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as connection:
        return connection.execute("SELECT active, previous, generation FROM selection").fetchone()


def stored_reviews(console):
    return rows(
        console,
        "SELECT ticket_id, reviewed_by, disposition, corrected_class FROM reviews ORDER BY id",
    )


def all_tickets(page):
    """Return from the Model workspace to the full review queue with no ticket selected.

    Wait for the Model run to finish first. Leaving while it still runs can bring the
    queue back with its old filter and selected ticket, so the next row click would
    leave the old ticket's form in place for the review steps to use.
    """
    idle(page)
    select(page, "Review queue")
    select(page, "All", scope=page.locator(".st-key-review_state"))
    expect(page.get_by_text("No ticket selected", exact=True)).to_be_visible()


def test_real_candidate_promotion_and_rollback(console):
    page = console.page
    first_reviews = [
        (ticket, "synthetic-browser-analyst", "false_positive", "dos") for ticket in range(5, 0, -1)
    ]
    for _ in range(5):
        analyze(page, alert=True)
    select(page, "Review queue")
    for ticket in range(5, 0, -1):  # the newest unreviewed ticket is always the first row
        select_ticket(page, ticket=ticket)
        disposition(page, "False positive")
        select(page, "DOS", scope=page.locator(".st-key-review_corrected_class"))
        page.get_by_role("textbox", name="Analyst", exact=True).fill("synthetic-browser-analyst")
        page.locator('.st-key-review_detail [data-testid="stFormSubmitButton"] button').click()
        expect(page.get_by_text("No ticket selected", exact=True)).to_be_visible()
    assert stored_reviews(console) == first_reviews
    select(page, "Model")
    expect(page.locator(".st-key-retrain_model button")).to_be_disabled()
    open_governance(page)
    expect(page.get_by_text("5 awaiting agreement", exact=False)).to_be_visible()
    layout(console, "awaiting-second-review")
    all_tickets(page)
    for index in range(5):
        select_ticket(page, index=index, ticket=5 - index)
        disposition(page, "False positive")
        select(page, "DOS", scope=page.locator(".st-key-review_corrected_class"))
        page.get_by_role("textbox", name="Analyst", exact=True).fill("second-browser-analyst")
        page.locator('.st-key-review_detail [data-testid="stFormSubmitButton"] button').click()
        expect(
            page.locator(".st-key-review_detail").get_by_text(f"review-{6+index}", exact=True)
        ).to_be_visible()
    assert stored_reviews(console) == first_reviews + [
        (ticket, "second-browser-analyst", "false_positive", "dos") for ticket in range(5, 0, -1)
    ]
    select(page, "Model")
    expect(page.locator(".st-key-retrain_model button")).to_be_enabled()
    all_tickets(page)
    select_ticket(page, ticket=5)
    disposition(page, "False positive")
    select(page, "NORMAL", scope=page.locator(".st-key-review_corrected_class"))
    page.get_by_role("textbox", name="Analyst", exact=True).fill("second-browser-analyst")
    page.locator('.st-key-review_detail [data-testid="stFormSubmitButton"] button').click()
    expect(
        page.locator(".st-key-review_detail").get_by_text("review-11", exact=True)
    ).to_be_visible()
    select(page, "Model")
    expect(page.locator(".st-key-retrain_model button")).to_be_disabled()
    open_governance(page)
    expect(page.get_by_text("1 conflicting", exact=False)).to_be_visible()
    layout(console, "conflict-held-out")
    all_tickets(page)
    select_ticket(page, ticket=5)
    disposition(page, "False positive")
    select(page, "DOS", scope=page.locator(".st-key-review_corrected_class"))
    page.get_by_role("textbox", name="Analyst", exact=True).fill("second-browser-analyst")
    page.locator('.st-key-review_detail [data-testid="stFormSubmitButton"] button').click()
    expect(
        page.locator(".st-key-review_detail").get_by_text("review-12", exact=True)
    ).to_be_visible()
    select(page, "Model")
    expect(page.locator(".st-key-retrain_model button")).to_be_enabled()
    page.mouse.move(1, 1)
    label = text_of(page.locator(".st-key-retrain_model button p"))
    assert not below_minimum(label), f"Primary button label: {label}"
    page.locator(".st-key-retrain_model button").click()
    expect(page.get_by_text("Candidate saved; active model unchanged", exact=True)).to_be_visible(
        timeout=60_000
    )
    expect(
        page.get_by_text(
            "Evaluation non-regression check passed; not yet production certification.", exact=True
        )
    ).to_be_visible()
    assert selection(console) == (None, None, 0)
    assert not (console.workspace.root / "models/soc_model.joblib").exists()
    promote = page.locator('.st-key-promote_candidate button:not([data-stale="true"] *)')
    rollback = page.locator('.st-key-rollback_model button:not([data-stale="true"] *)')
    expect(promote).to_be_disabled()
    for name, control in (
        ("Operator input", page.locator(".st-key-model_operator")),
        ("Unchecked checkbox", page.get_by_test_id("stCheckbox").first),
    ):
        boundary = boundary_of(control)
        assert boundary["ratio"] >= BOUNDARY_MINIMUM, f"{name} boundary: {boundary}"
    confirmation = page.get_by_role("checkbox", name="Confirm active-model change", exact=True)
    confirmation.focus()
    page.keyboard.press("Space")
    expect(confirmation).to_be_checked()
    expect(promote).to_be_disabled()
    page.get_by_role("textbox", name="Operator", exact=True).fill("browser-model-operator")
    page.get_by_role("textbox", name="Operator", exact=True).press("Tab")
    expect(promote).to_be_enabled()
    layout(console, "candidate-ready")
    promote.click()
    expect(
        page.get_by_role("checkbox", name="Confirm active-model change", exact=True)
    ).not_to_be_checked()
    # The checkbox key includes the registry generation, so the post-promotion run adds a
    # new checkbox. Streamlit 1.67+ keeps the old one mounted (stale, checked, same label)
    # until that run ends; the unchecked box shows the run has started, so wait for it.
    idle(page)
    active, previous, generation = selection(console)
    assert active and previous is None and generation == 1
    expect(promote).to_be_disabled()
    page.get_by_text("Confirm active-model change", exact=True).click()
    expect(confirmation).to_be_checked()
    expect(rollback).to_be_enabled()
    layout(console, "candidate-promoted")
    rollback.click()
    expect(
        page.get_by_role("checkbox", name="Confirm active-model change", exact=True)
    ).not_to_be_checked()
    idle(page)  # as after promotion: the generation, and so the checkbox key, changed
    assert selection(console) == (None, active, 2)
    layout(console, "candidate-rollback")
    with sqlite3.connect(
        (console.workspace.root / "models/registry/registry.sqlite").as_uri() + "?mode=ro", uri=True
    ) as connection:
        assert connection.execute("SELECT action, actor FROM actions ORDER BY id").fetchall() == [
            ("promote", "browser-model-operator"),
            ("rollback", "browser-model-operator"),
        ]
    assert rows(console, "SELECT COUNT(*) FROM reviews") == [(12,)]
