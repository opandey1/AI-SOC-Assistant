"""The rules that keep a submitted review from being lost or stored twice (C12)."""

from __future__ import annotations

from threading import Event, Thread

import pytest

from src import review_submission
from src.review_submission import DOUBLE_PRESS_SECONDS, ReviewSubmission

FAILED = "Review not saved. Check the review database and try again."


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
