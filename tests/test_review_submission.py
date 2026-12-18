"""The rules that keep a submitted review from being lost or stored twice (C12)."""

from __future__ import annotations

from threading import Event, Thread
from unittest.mock import Mock

import pytest

from src import review_submission
from src.review_submission import (
    DOUBLE_PRESS_SECONDS,
    NOT_SAVED,
    ReviewSubmission,
    settle_all,
)

DATABASE = "Check the review database and try again."
FAILED = f"{NOT_SAVED} {DATABASE}"
INCOMPLETE = "Enter an analyst name before recording a review."


def _draft(**changes) -> ReviewSubmission:
    values = dict(
        database="reviews.db",
        ticket_id=7,
        disposition="false_positive",
        corrected_class="normal",
        analyst="alice",
        notes="Nightly backup",
    )
    return ReviewSubmission(**{**values, **changes})


@pytest.fixture
def clock(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(review_submission, "monotonic", lambda: now[0])
    return now


@pytest.mark.parametrize("error", [None, FAILED])
def test_only_the_first_run_saves_and_every_run_gets_its_result(error):
    review, saves = _draft(), []
    assert review.settle(lambda: saves.append("first") or error) == error
    assert review.settle(lambda: saves.append("second") or "another result") == error
    assert saves == ["first"]


def test_a_later_run_waits_for_a_save_that_is_still_being_written():
    """The first run's thread keeps writing after Streamlit has started the next run."""

    review, writing, release, results = _draft(), Event(), Event(), []

    def slow_save():
        writing.set()
        release.wait(10)

    first = Thread(target=lambda: results.append(("first", review.settle(slow_save))))
    second = Thread(target=lambda: results.append(("second", review.settle(lambda: FAILED))))
    first.start()
    assert writing.wait(10)
    second.start()
    second.join(0.2)
    assert second.is_alive() and not results, "the second run must wait for the first"
    release.set()
    first.join(10)
    second.join(10)
    assert dict(results) == {"first": None, "second": None}


def test_an_unexpected_error_is_not_retried_and_never_counts_as_saved():
    review = _draft()
    with pytest.raises(TypeError):
        review.settle(lambda: (_ for _ in ()).throw(TypeError("a programming error")))
    assert review.settle(lambda: pytest.fail("must not save again")) == "Review not saved."


def test_a_second_press_before_the_result_is_shown_is_the_same_press(clock):
    review = _draft()
    assert _draft().repeats(review), "the first press has not been handled yet"
    review.settle(lambda: FAILED)
    clock[0] += 60
    assert _draft().repeats(review), "its error has not been shown yet"


def test_a_double_click_after_a_save_is_the_same_press_but_a_later_one_is_not(clock):
    review = _draft()
    review.settle(lambda: None)
    review.shown = True
    clock[0] += DOUBLE_PRESS_SECONDS - 0.1
    assert _draft().repeats(review)
    clock[0] += 0.2
    assert not _draft().repeats(review)


def test_the_double_click_window_starts_when_a_slow_save_finishes(clock):
    review = _draft()

    def slow_save():
        clock[0] += 9.0

    review.settle(slow_save)
    review.shown = True
    clock[0] += 0.5
    assert _draft().repeats(review)


def test_pressing_again_after_an_error_was_shown_is_a_retry(clock):
    review = _draft()
    review.settle(lambda: FAILED)
    review.shown = True
    assert not _draft().repeats(review)


@pytest.mark.parametrize(
    "changes",
    [
        dict(database="other.db"),
        dict(ticket_id=8),
        dict(disposition="confirmed_attack"),
        dict(corrected_class="dos"),
        dict(analyst="bob"),
        dict(notes=None),
    ],
)
def test_a_different_review_never_repeats_an_earlier_one(changes):
    assert not _draft(**changes).repeats(_draft())
    assert not _draft().repeats(None)


@pytest.mark.parametrize(
    "results, saved, unsaved",
    [
        ([], None, None),
        ([None], "Review saved", None),
        ([FAILED], None, FAILED),
        ([INCOMPLETE], None, INCOMPLETE),
        ([None, None], "2 reviews saved", None),
        ([None, INCOMPLETE], "Review 1 of 2 saved", f"Review 2 of 2 not saved. {INCOMPLETE}"),
        ([INCOMPLETE, None], "Review 2 of 2 saved", f"Review 1 of 2 not saved. {INCOMPLETE}"),
        ([FAILED, FAILED], None, f"2 reviews not saved. {DATABASE}"),
        ([NOT_SAVED, None], "Review 2 of 2 saved", "Review 1 of 2 not saved."),
        (
            [FAILED, None, INCOMPLETE],
            "Review 2 of 3 saved",
            f"Review 1 of 3 not saved. {DATABASE}\n\nReview 3 of 3 not saved. {INCOMPLETE}",
        ),
        (
            [None, None, FAILED, None],
            "Reviews 1, 2 and 4 of 4 saved",
            f"Review 3 of 4 not saved. {DATABASE}",
        ),
    ],
)
def test_the_answer_names_each_review_by_the_order_it_was_sent_in(results, saved, unsaved):
    reviews = {_draft(notes=f"draft {n}").notes: result for n, result in enumerate(results)}
    drafts = [_draft(notes=notes) for notes in reviews]
    assert settle_all(drafts, lambda review: reviews[review.notes]) == (saved, unsaved)


def test_a_review_sent_during_a_save_is_stored_after_it():
    """With a connection each, SQLite let either go first, and the older draft could win."""

    first, second = _draft(notes="first"), _draft(notes="second")
    writing, release, stored = Event(), Event(), []

    def save(review):
        if review is first:
            writing.set()
            release.wait(10)
        stored.append(review.notes)

    first_run = Thread(target=settle_all, args=([first], save))
    next_run = Thread(target=settle_all, args=([first, second], save))
    first_run.start()
    assert writing.wait(10)
    next_run.start()
    next_run.join(0.2)
    assert not stored, "the next run must wait for the first one's save"
    release.set()
    first_run.join(10)
    next_run.join(10)
    assert stored == ["first", "second"]


def test_an_unexpected_error_leaves_the_later_reviews_for_the_next_run():
    reviews = [_draft(notes="first"), _draft(notes="second")]
    with pytest.raises(TypeError):
        settle_all(reviews, Mock(side_effect=TypeError("a programming error")))
    assert settle_all(reviews, lambda review: None) == (
        "Review 2 of 2 saved",
        "Review 1 of 2 not saved.",
    )


class Replaced(BaseException):
    """What Streamlit raises in a run that a newer one has replaced."""


def test_a_run_that_was_replaced_starts_no_further_save():
    """It waited for the first save. The run that replaced it decides about the second."""

    first, second = _draft(notes="first"), _draft(notes="second")
    writing, release, replaced, stored, outcome = Event(), Event(), Event(), [], []

    def save(review):
        if review is first:
            writing.set()
            release.wait(10)
        stored.append(review.notes)

    def still_current():
        if replaced.is_set():
            raise Replaced

    def older_run():
        try:
            settle_all([first, second], save, still_current)
        except Replaced:
            outcome.append("stopped")

    writer = Thread(target=settle_all, args=([first], save))
    writer.start()
    assert writing.wait(10)
    older = Thread(target=older_run)
    older.start()
    older.join(0.2)
    assert older.is_alive(), "it waits for the first save"
    replaced.set()  # the analyst left the queue meanwhile
    release.set()
    writer.join(10)
    older.join(10)
    assert outcome == ["stopped"] and stored == ["first"]
    left = f"{NOT_SAVED} The review workspace or database changed."
    assert settle_all([first, second], lambda review: left) == (
        "Review 1 of 2 saved",
        "Review 2 of 2 not saved. The review workspace or database changed.",
    )
    assert stored == ["first"]
