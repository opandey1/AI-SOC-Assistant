"""Reviews sent from the console: each saved at most once, and kept until its result is issued.

Streamlit answers every widget change with a new script run. By default
(``runner.fastReruns``) the new run does not wait for the current one, which stops at its
next Streamlit call. That can fall between taking a review and saving it, or between saving
it and saying so, and the analyst was then told nothing (C12).

The console therefore keeps a captured submission in session state until a run that issued
its result has finished; ``finish_run`` in streamlit_app.py then marks it shown. Nothing comes
back from the browser, so that does not prove the analyst saw the message. Whichever run
reaches it first saves it; any later run gets the same result. A different review sent in the
meantime waits its turn instead of replacing it.

A press can still be lost before it is captured: if the next change arrives before the
submit callback has put the submission in session state, Streamlit stops that run and the
press is gone without a message. Nothing here can see such a press.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from threading import Lock
from time import monotonic

NOT_SAVED = "Review not saved."
# An identical review this soon after the last one was stored is a double-click.
DOUBLE_PRESS_SECONDS = 2.0


@dataclass
class ReviewSubmission:
    """The form as it was when Record review was pressed, and what became of it.

    Two submissions are equal when the same draft was sent for the same ticket.
    """

    database: str
    ticket_id: int
    disposition: str | None = None
    corrected_class: str | None = None
    analyst: str | None = None
    notes: str | None = None

    def __post_init__(self) -> None:
        self.shown = False  # set when a run that issued the result ends; the browser never says
        self._lock = Lock()
        self._settled = False
        # None once the review is stored. Until then it is not, whatever else goes wrong.
        self._error: str | None = NOT_SAVED
        self._stored_at: float | None = None

    def settle(self, save: Callable[[], str | None]) -> str | None:
        """Run ``save`` unless an earlier run already has, and return its error message.

        ``None`` means that the review is stored. A later run waits here while an earlier
        one is still writing. ``save`` is never run twice, even if it raises, and must not
        call Streamlit, which could stop it half way.
        """

        with self._lock:
            if not self._settled:
                self._settled = True
                self._error = save()
                if self._error is None:
                    self._stored_at = monotonic()
            return self._error

    def repeats(self, earlier: ReviewSubmission | None) -> bool:
        """Whether this is a second press on the same draft, not another review.

        It is while no finished run has issued the first press's result yet, and just after
        the review was stored. Once a finished run has issued an error, pressing again is a
        retry.
        """

        if earlier is None or self != earlier:
            return False
        if not earlier.shown:
            return True
        return (
            earlier._stored_at is not None
            and monotonic() - earlier._stored_at < DOUBLE_PRESS_SECONDS
        )


def settle_all(
    reviews: Sequence[ReviewSubmission],
    save: Callable[[ReviewSubmission], str | None],
    still_current: Callable[[], object] = lambda: None,
) -> tuple[str | None, str | None]:
    """Settle the reviews in the order they were sent, and say what became of them.

    ``still_current`` runs before each review, outside its lock, and must end a run that a
    newer one has replaced. Such a run may have waited for the review before, and ``save``
    may no longer match the workspace: the newer run decides about the next one.

    Returns one message for the stored reviews and one for the others, or ``None`` for
    either. There is more than one review only if the analyst sent another before the first
    was answered. The messages then name the reviews by the order they were sent in.
    """

    results = []
    for review in reviews:
        still_current()
        results.append(review.settle(partial(save, review)))
    if len(results) == 1:
        return ("Review saved", None) if results[0] is None else (None, results[0])
    numbers: dict[str | None, list[int]] = {}
    for number, result in enumerate(results, 1):
        numbers.setdefault(result, []).append(number)

    def which(these: list[int]) -> str:
        """All of them: "2 reviews". Otherwise "Review 2 of 3" or "Reviews 1 and 3 of 3"."""
        if len(these) == len(results):
            return f"{len(results)} reviews"
        if len(these) == 1:
            return f"Review {these[0]} of {len(results)}"
        named = ", ".join(map(str, these[:-1]))
        return f"Reviews {named} and {these[-1]} of {len(results)}"

    stored = numbers.pop(None, None)
    unsaved = [
        f"{which(these)} not saved. {error.removeprefix(NOT_SAVED).strip()}".strip()
        for error, these in numbers.items()
    ]
    return f"{which(stored)} saved" if stored else None, "\n\n".join(unsaved) or None
