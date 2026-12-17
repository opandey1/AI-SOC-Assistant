"""A review sent from the console: stored at most once, and its result always reported.

Streamlit answers every widget change with a new script run. By default
(``runner.fastReruns``) the new run does not wait for the current one, which stops at its
next Streamlit call. That can fall between taking a review and saving it, or between saving
it and saying so, and the analyst was then told nothing (C12).

The console therefore keeps the submission in session state until a run that showed its
result has finished. Whichever run reaches it first saves it; any later run gets the same
result.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock
from time import monotonic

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
        self.shown = False  # the console sets this when a run that showed the result ends
        self._lock = Lock()
        self._settled = False
        # None once the review is stored. Until then it is not, whatever else goes wrong.
        self._error: str | None = "Review not saved."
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

        It is while the first press has no visible result yet, and just after the review
        was stored. Once an error has been shown, pressing again is a retry.
        """

        if earlier is None or self != earlier:
            return False
        if not earlier.shown:
            return True
        return (
            earlier._stored_at is not None
            and monotonic() - earlier._stored_at < DOUBLE_PRESS_SECONDS
        )
