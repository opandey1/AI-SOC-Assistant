"""Read-only queue counts and aging for the analyst review store.

This is Phase 0 of ``docs/triage_assessment_design.md``: counts and ages only, with no
label-based rates. It reads ticket ids, creation times, predicted classes and alert
reasons, and review ids, ticket ids, dispositions and creation times. It never reads
reviewer names, analyst notes, corrected classes, source addresses, raw records,
evidence or ticket text.

The database is opened in SQLite's read-only mode, so a missing database is reported
rather than created and nothing can be written to it. For a database in WAL mode,
SQLite itself may create the ``-wal`` and ``-shm`` side files, as it does for any
reader.

Ages and waits are whole seconds, matching the store's one-second timestamps. Medians
and 90th percentiles use the nearest rank, so every figure is an observed value and the
median of an even count is the lower middle value. "First" and "latest" review follow
the store's append order (review id), as the review queue does.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

NEEDS_INVESTIGATION = "needs_investigation"
_SECOND = timedelta(seconds=1)


@dataclass(frozen=True)
class Durations:
    """Whole-second durations for one group of tickets.

    ``count`` is every ticket in the group. The figures cover the ``measured`` tickets
    whose timestamps are usable; they are ``None`` when no ticket is measured.
    """

    count: int
    measured: int
    median: int | None
    p90: int | None
    maximum: int | None

    @property
    def unmeasured(self) -> int:
        return self.count - self.measured


@dataclass(frozen=True)
class QueueGroup:
    """Unreviewed tickets that share a predicted class and alert reason."""

    predicted_class: str
    alert_reason: str
    age: Durations


@dataclass(frozen=True)
class QueueHealth:
    """Phase 0 counts and ages at one measurement time (UTC, whole seconds)."""

    measured_at: str
    tickets: int
    unreviewed: Durations
    unreviewed_groups: tuple[QueueGroup, ...]
    first_review: Durations
    needs_investigation: Durations

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_timestamp(value: object) -> datetime | None:
    """Return a UTC time truncated to the second, or ``None`` when unusable.

    Text that does not parse, or that carries no UTC offset, is unusable: guessing a
    zone would make an age look exact when it is not.
    """

    if not isinstance(value, str):
        return None
    text = value.strip()
    if text[-1:] in {"Z", "z"}:  # Python 3.10 does not parse a trailing Z
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
        if parsed.utcoffset() is None:
            return None
        return parsed.astimezone(timezone.utc).replace(microsecond=0)
    except (ValueError, OverflowError):
        return None


def _elapsed(start: datetime | None, end: datetime | None) -> int | None:
    if start is None or end is None or end < start:
        return None
    return (end - start) // _SECOND


def _nearest_rank(ordered: Sequence[int], percent: int) -> int:
    """The value at rank ceil(percent * n / 100), in exact integer arithmetic."""

    if not ordered or not 0 < percent <= 100:
        raise ValueError("nearest rank needs values and a percent in (0, 100].")
    rank = -(-percent * len(ordered) // 100)
    return ordered[rank - 1]


def summarize(durations: Iterable[int | None]) -> Durations:
    """Count every entry; take percentiles and the maximum over the measured ones."""

    values = list(durations)
    measured = sorted(value for value in values if value is not None)
    if not measured:
        return Durations(len(values), 0, None, None, None)
    return Durations(
        count=len(values),
        measured=len(measured),
        median=_nearest_rank(measured, 50),
        p90=_nearest_rank(measured, 90),
        maximum=measured[-1],
    )


def compute_queue_health(
    tickets: Iterable[Sequence[Any]],
    reviews: Iterable[Sequence[Any]],
    *,
    now: datetime,
) -> QueueHealth:
    """Compute Phase 0 figures from plain rows.

    ``tickets`` rows are ``(id, created_at, predicted_class, alert_reason)`` and
    ``reviews`` rows are ``(id, ticket_id, disposition, created_at)``. Ages run from a
    ticket's creation to ``now``, so a ticket stamped after ``now`` has no age. A wait is
    timed only when ticket creation <= first review <= ``now``; any other reviewed
    ticket is counted without a wait.
    """

    if now.utcoffset() is None:
        raise ValueError("now must be timezone-aware.")
    measured_at = now.astimezone(timezone.utc).replace(microsecond=0)

    first: dict[Any, tuple[int, Any]] = {}
    latest: dict[Any, tuple[int, Any]] = {}
    for review_id, ticket_id, disposition, created_at in reviews:
        if ticket_id not in first or review_id < first[ticket_id][0]:
            first[ticket_id] = (review_id, created_at)
        if ticket_id not in latest or review_id > latest[ticket_id][0]:
            latest[ticket_id] = (review_id, disposition)

    total = 0
    unreviewed: list[int | None] = []
    groups: dict[tuple[str, str], list[int | None]] = {}
    first_review: list[int | None] = []
    investigating: list[int | None] = []
    for ticket_id, created_at, predicted_class, alert_reason in tickets:
        total += 1
        created = parse_timestamp(created_at)
        age = _elapsed(created, measured_at)
        if ticket_id not in first:
            unreviewed.append(age)
            groups.setdefault((str(predicted_class), str(alert_reason)), []).append(age)
            continue
        reviewed = parse_timestamp(first[ticket_id][1])
        if reviewed is not None and reviewed > measured_at:
            reviewed = None  # stamped after the measurement: no usable wait
        first_review.append(_elapsed(created, reviewed))
        if latest[ticket_id][1] == NEEDS_INVESTIGATION:
            investigating.append(age)

    ordered_groups = sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))
    return QueueHealth(
        measured_at=measured_at.isoformat(),
        tickets=total,
        unreviewed=summarize(unreviewed),
        unreviewed_groups=tuple(
            QueueGroup(predicted_class, alert_reason, summarize(ages))
            for (predicted_class, alert_reason), ages in ordered_groups
        ),
        first_review=summarize(first_review),
        needs_investigation=summarize(investigating),
    )


def _connect_read_only(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(f"No review database at {path}.")
    # mode=ro never creates a missing file and rejects every write.
    return sqlite3.connect(
        f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=10.0, isolation_level=None
    )


def read_queue_health(database_path: str | Path, *, now: datetime | None = None) -> QueueHealth:
    """Read one consistent snapshot of the store and compute Phase 0 figures."""

    connection = _connect_read_only(Path(database_path))
    try:
        connection.execute("BEGIN")  # one read snapshot for both tables
        tickets = connection.execute(
            "SELECT id, created_at, predicted_class, alert_reason FROM tickets"
        ).fetchall()
        reviews = connection.execute(
            "SELECT id, ticket_id, disposition, created_at FROM reviews"
        ).fetchall()
        connection.execute("COMMIT")
    finally:
        connection.close()
    # Measured after the snapshot, so a ticket stored during the read is not "future".
    measured_at = now if now is not None else datetime.now(timezone.utc)
    return compute_queue_health(tickets, reviews, now=measured_at)


def format_duration(seconds: int | None) -> str:
    """Two units at most, truncated: 3d 04h, 5h 07m, 2m 05s or 9s."""

    if seconds is None:
        return "n/a"
    if seconds < 0:
        raise ValueError("durations are never negative.")
    days, rest = divmod(seconds, 86_400)
    hours, rest = divmod(rest, 3_600)
    minutes, secs = divmod(rest, 60)
    if days:
        return f"{days}d {hours:02d}h"
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def _unmeasured(figures: Durations) -> str:
    return f" ({figures.unmeasured} without a usable time)" if figures.unmeasured else ""


def render_text(health: QueueHealth) -> str:
    unreviewed = health.unreviewed
    first = health.first_review
    investigating = health.needs_investigation
    lines = [
        f"Queue health at {health.measured_at} (read-only; counts and ages, no label rates)",
        f"Tickets: {health.tickets}",
        f"Unreviewed: {unreviewed.count}, median age {format_duration(unreviewed.median)}, "
        f"oldest {format_duration(unreviewed.maximum)}{_unmeasured(unreviewed)}",
    ]
    for group in health.unreviewed_groups:
        lines.append(
            f"  {group.predicted_class} / {group.alert_reason}: {group.age.count}, "
            f"median age {format_duration(group.age.median)}, "
            f"oldest {format_duration(group.age.maximum)}{_unmeasured(group.age)}"
        )
    lines += [
        f"First review: {first.count} reviewed, median wait {format_duration(first.median)}, "
        f"90th percentile {format_duration(first.p90)}{_unmeasured(first)}",
        f"Needs investigation (latest disposition): {investigating.count}, "
        f"median age {format_duration(investigating.median)}, "
        f"oldest {format_duration(investigating.maximum)}{_unmeasured(investigating)}",
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Report review-queue counts and aging without writing to the database."
    )
    parser.add_argument("--database", type=Path, default=Path("state") / "soc_feedback.db")
    parser.add_argument("--json", action="store_true", help="Print the figures as JSON.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        health = read_queue_health(args.database)
    except FileNotFoundError:
        print(f"No review database at {args.database}; nothing was created.", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error) as exc:
        print(
            f"Could not read {args.database} as a review database ({type(exc).__name__}).",
            file=sys.stderr,
        )
        return 1
    print(json.dumps(health.to_dict(), indent=2) if args.json else render_text(health))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
