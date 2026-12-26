"""One synchronous operation per console workflow, shared only by runs of one session."""

from __future__ import annotations

from dataclasses import dataclass, field
from threading import Event, Lock
from typing import TYPE_CHECKING, Generic, TypeVar

if TYPE_CHECKING:
    from src.feedback import StoredTicket
    from src.runtime import ConnectionAnalysis
    from src.streaming import ConnectionEvent


@dataclass(frozen=True)
class OperationContext:
    database: str
    model_path: str | None
    generation: int


@dataclass
class Request:
    """The object itself identifies the press. Only its owner writes the outcome."""

    context: OperationContext
    error: str | None = field(default=None, init=False)
    done: Event = field(default_factory=Event, init=False)
    shown: bool = field(default=False, init=False)
    discarded: bool = field(default=False, init=False)


@dataclass
class Triage(Request):
    mode: str
    requested: int
    analysis: ConnectionAnalysis | None = None
    ticket: StoredTicket | None = None
    event: dict | None = None
    rows: list[dict] = field(default_factory=list)
    complete: bool = False

    @property
    def label(self) -> str:
        if self.requested:
            return f"Replay complete: {len(self.rows)} of {self.requested} requested"
        return "Analysis complete"

    def record(
        self,
        event: ConnectionEvent,
        analysis: ConnectionAnalysis,
        ticket: StoredTicket | None,
        available: int,
    ) -> None:
        """Publish before the next Streamlit call, even if that call ends the run."""
        self.analysis, self.ticket = analysis, ticket
        self.event = {
            "id": event.event_id,
            "source": event.source,
            "source_ip": analysis.source_ip,
            "model": analysis.model_version,
        }
        if self.requested:
            self.rows.append(
                {
                    "Event": event.event_id,
                    "Source IP": event.source_ip,
                    "Class": analysis.predicted_class,
                    "Confidence": analysis.score.fused_confidence,
                    "Verdict": analysis.verdict,
                }
            )
        self.complete = not self.requested or len(self.rows) == available


@dataclass
class Training(Request):
    candidate_id: str | None = None
    accepted: bool = False


R = TypeVar("R", bound=Request)


class Operation(Generic[R]):
    """Guard admission, never the work. Readers wait for done before using the outcome."""

    def __init__(self):
        self._lock = Lock()
        self._request: R | None = None

    def current(self, context: OperationContext | None = None) -> R | None:
        """Pass a context for a current verdict; omit it for a receipt of a past action."""
        with self._lock:
            request = self._request
            if request and context is not None and request.context != context:
                # Even switching back must not resurrect this result. A writer still
                # finishing in the old context continues to occupy the slot.
                request.discarded = True
            if request and request.discarded and request.done.is_set():
                self._request = None
            return self._request

    def claim(self, request: R) -> bool:
        with self._lock:
            if self._request is request or (self._request and not self._request.shown):
                return False
            self._request = request
            return True

    def acknowledge(self, request: R) -> None:
        with self._lock:
            if self._request is request and request.done.is_set():
                request.shown = True
