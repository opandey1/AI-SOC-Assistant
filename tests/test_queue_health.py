"""Phase 0 queue counts and aging: read-only access, data minimisation and the figures."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path

import pytest

from src import queue_health
from src.feedback import FeedbackStore
from src.queue_health import (
    Durations,
    compute_queue_health,
    format_duration,
    main,
    parse_timestamp,
    read_queue_health,
    summarize,
)

NOW = datetime(2026, 12, 4, 18, 0, 0, tzinfo=timezone.utc)
SENTINELS = (
    "sentinel-reviewer",
    "sentinel-note",
    "198.51.100.77",
    "sentinel-ticket-text",
    "sentinel-event",
    "sentinel-raw",
    "sentinel-evidence",
    "u2r",
)


def ago(**delta: float) -> str:
    return (NOW - timedelta(**delta)).isoformat()


def later(start: str, seconds: int) -> str:
    return (datetime.fromisoformat(start) + timedelta(seconds=seconds)).isoformat()


def make_store(path: Path, tickets, reviews) -> Path:
    """A real store schema (WAL mode) holding rows with fixed timestamps."""

    FeedbackStore(path)
    with closing(sqlite3.connect(path)) as connection:
        for ticket_id, created_at, predicted_class, alert_reason in tickets:
            connection.execute(
                """
                INSERT INTO tickets (
                    id, event_id, observed_at, created_at, source, source_ip,
                    predicted_class, rf_confidence, fused_confidence, alert_reason,
                    raw_record_json, evidence_json, ticket_text, model_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ticket_id,
                    f"sentinel-event-{ticket_id}",
                    created_at,
                    created_at,
                    "test-only",
                    "198.51.100.77",
                    predicted_class,
                    0.9,
                    0.9,
                    alert_reason,
                    json.dumps({"note": "sentinel-raw"}),
                    json.dumps({"note": "sentinel-evidence"}),
                    "sentinel-ticket-text",
                    "test-model",
                ),
            )
        for review_id, ticket_id, disposition, created_at in reviews:
            connection.execute(
                """
                INSERT INTO reviews (
                    id, ticket_id, disposition, corrected_class, analyst_notes,
                    reviewed_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    review_id,
                    ticket_id,
                    disposition,
                    "u2r" if disposition == "false_positive" else None,
                    "sentinel-note",
                    "sentinel-reviewer",
                    created_at,
                ),
            )
        connection.commit()
    return path


# ---------------------------------------------------------------- figures


def test_unreviewed_tickets_are_grouped_by_class_and_reason():
    tickets = [
        (1, ago(hours=1), "dos", "both"),
        (2, ago(hours=3), "dos", "both"),
        (3, ago(minutes=10), "dos", "both"),
        (4, ago(days=2), "probe", "random_forest"),
        (5, ago(seconds=30), "dos", "isolation_forest"),
        (6, ago(days=5), "r2l", "both"),
    ]
    reviews = [(1, 6, "confirmed_attack", ago(days=4))]

    health = compute_queue_health(tickets, reviews, now=NOW)

    assert health.tickets == 6
    # Ages 30, 600, 3600, 10800, 172800: ranks ceil(2.5) = 3 and ceil(4.5) = 5.
    assert health.unreviewed == Durations(5, 5, 3_600, 172_800, 172_800)
    assert [
        (group.predicted_class, group.alert_reason, group.age) for group in health.unreviewed_groups
    ] == [
        ("dos", "both", Durations(3, 3, 3_600, 10_800, 10_800)),
        ("dos", "isolation_forest", Durations(1, 1, 30, 30, 30)),
        ("probe", "random_forest", Durations(1, 1, 172_800, 172_800, 172_800)),
    ]


def test_first_review_wait_uses_the_first_review_in_append_order():
    created = ago(hours=10)
    tickets = [(ticket_id, created, "dos", "both") for ticket_id in (1, 2, 3, 4)]
    reviews = [
        (5, 1, "confirmed_attack", later(created, 60)),
        (9, 1, "false_positive", later(created, 3_600)),  # a later review is not the first
        (6, 2, "confirmed_attack", later(created, 300)),
        (7, 2, "confirmed_attack", later(created, 120)),  # earlier stamp, later append
        (8, 3, "needs_investigation", created),  # same second: a wait of zero
        (10, 4, "confirmed_attack", later(created, -1)),  # stamped before its ticket
    ]

    health = compute_queue_health(tickets, reversed(reviews), now=NOW)

    # Waits 0, 60, 300 are measured; ranks ceil(1.5) = 2 and ceil(2.7) = 3.
    assert health.first_review == Durations(4, 3, 60, 300, 300)
    assert health.unreviewed == Durations(0, 0, None, None, None)
    assert health.unreviewed_groups == ()


def test_a_wait_must_end_by_the_measurement_time():
    now = NOW.isoformat()
    tickets = [
        (1, ago(hours=1), "dos", "both"),
        (2, later(now, 3_600), "dos", "both"),
        (3, ago(minutes=1), "probe", "both"),
    ]
    reviews = [
        (1, 1, "confirmed_attack", later(now, 6 * 3_600)),  # 17:00 ticket, midnight review
        (2, 2, "confirmed_attack", later(now, 2 * 3_600)),  # future ticket, later review
        (3, 3, "needs_investigation", now),  # ends exactly at the measurement
        (4, 1, "false_positive", ago(minutes=30)),  # in time, but not the first review
    ]

    health = compute_queue_health(tickets, reversed(reviews), now=NOW)

    assert health.first_review == Durations(3, 1, 60, 60, 60)
    assert health.needs_investigation == Durations(1, 1, 60, 60, 60)
    assert health.unreviewed.count == 0


def test_needs_investigation_follows_the_latest_disposition():
    tickets = [
        (1, ago(days=3), "dos", "both"),
        (2, ago(days=1), "dos", "both"),
        (3, ago(hours=2), "probe", "both"),
        (4, ago(hours=1), "probe", "both"),
    ]
    reviews = [
        (1, 1, "needs_investigation", ago(days=2)),
        (2, 1, "confirmed_attack", ago(days=1)),  # resolved: no longer counted
        (3, 2, "confirmed_attack", ago(hours=20)),
        (4, 2, "needs_investigation", ago(hours=10)),  # reopened: counted
        (5, 3, "needs_investigation", ago(hours=1)),
        (6, 4, "false_positive", ago(minutes=30)),
    ]

    health = compute_queue_health(tickets, reversed(reviews), now=NOW)

    # Ages since ticket creation: 7200 and 86400.
    assert health.needs_investigation == Durations(2, 2, 7_200, 86_400, 86_400)
    assert health.first_review.count == 4


@pytest.mark.parametrize(
    "values, median, p90",
    [
        ([7], 7, 7),
        ([1, 2], 1, 2),  # the lower middle value, never 1.5
        (list(range(1, 11)), 5, 9),  # observed values, not the interpolated 5.5 and 9.1
        (list(range(1, 12)), 6, 10),
        (list(range(1, 101)), 50, 90),
        ([5, 5, 1], 5, 5),
    ],
)
def test_nearest_rank_percentiles_are_observed_values(values, median, p90):
    figures = summarize(reversed(values))
    assert (figures.median, figures.p90, figures.maximum) == (median, p90, max(values))
    assert figures.count == figures.measured == len(values)


def test_unmeasured_entries_are_counted_but_not_timed():
    assert summarize([None, 3, None, 1, 2]) == Durations(5, 3, 2, 3, 3)
    assert summarize([None]).unmeasured == 1
    assert summarize([]) == Durations(0, 0, None, None, None)


@pytest.mark.parametrize(
    "created_at",
    [
        "not a time",
        "",
        None,
        1_733_335_200,
        "2026-12-04T17:00:00",  # no UTC offset: the zone would be a guess
        "2026-12-05T00:00:00+00:00",  # after the measurement time
        "9999-12-31T23:59:59-23:59",  # beyond the representable UTC range
    ],
)
def test_unusable_ticket_times_are_counted_without_an_age(created_at):
    health = compute_queue_health([(1, created_at, "dos", "both")], [], now=NOW)
    assert health.unreviewed == Durations(1, 0, None, None, None)
    assert health.unreviewed_groups[0].age.unmeasured == 1


@pytest.mark.parametrize(
    "created_at",
    [
        "2026-12-04T17:00:00+00:00",
        "2026-12-04T17:00:00Z",
        "2026-12-04 17:00:00+00:00",
        "2026-12-04T22:30:00+05:30",
        "2026-12-04T17:00:00.999999+00:00",  # truncated to the second
    ],
)
def test_usable_ticket_times_are_read_in_utc_to_the_second(created_at):
    health = compute_queue_health([(1, created_at, "dos", "both")], [], now=NOW)
    assert health.unreviewed.maximum == 3_600


def test_measurement_time_is_utc_whole_seconds():
    now = datetime(2026, 12, 4, 19, 0, 0, 999_999, tzinfo=timezone(timedelta(hours=1)))
    health = compute_queue_health([(1, "2026-12-04T17:59:59+00:00", "dos", "both")], [], now=now)
    assert health.measured_at == "2026-12-04T18:00:00+00:00"
    assert health.unreviewed.maximum == 1
    assert parse_timestamp("2026-12-04T17:59:59.500Z") == datetime(
        2026, 12, 4, 17, 59, 59, tzinfo=timezone.utc
    )


def test_naive_measurement_time_is_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        compute_queue_health([], [], now=datetime(2026, 12, 4, 18))


@pytest.mark.parametrize(
    "seconds, text",
    [
        (None, "n/a"),
        (0, "0s"),
        (59, "59s"),
        (60, "1m 00s"),
        (125, "2m 05s"),
        (3_599, "59m 59s"),
        (3_600, "1h 00m"),
        (86_399, "23h 59m"),
        (86_400, "1d 00h"),
        (3 * 86_400 + 4 * 3_600 + 59, "3d 04h"),
    ],
)
def test_format_duration(seconds, text):
    assert format_duration(seconds) == text


def test_format_duration_rejects_negative_values():
    with pytest.raises(ValueError):
        format_duration(-1)


# ---------------------------------------------------------------- the store


def test_missing_database_is_reported_and_never_created(tmp_path, capsys):
    path = tmp_path / "absent" / "soc_feedback.db"
    with pytest.raises(FileNotFoundError):
        read_queue_health(path, now=NOW)
    assert main(["--database", str(path)]) == 1
    assert "nothing was created" in capsys.readouterr().err
    assert not path.parent.exists()


def test_reading_a_store_leaves_it_unchanged(tmp_path):
    created = ago(hours=2)
    path = make_store(
        tmp_path / "soc_feedback.db",
        [(1, created, "dos", "both"), (2, ago(hours=1), "probe", "random_forest")],
        [(1, 1, "needs_investigation", later(created, 90))],
    )
    wal = path.with_name(path.name + "-wal")

    def state() -> tuple[str, int]:
        # SQLite may create the side files for any reader; it must not add WAL frames.
        return sha256(path.read_bytes()).hexdigest(), wal.stat().st_size if wal.exists() else 0

    before = state()
    health = read_queue_health(path, now=NOW)

    assert health.tickets == 2
    assert health.unreviewed == Durations(1, 1, 3_600, 3_600, 3_600)
    assert health.first_review == Durations(1, 1, 90, 90, 90)
    assert health.needs_investigation == Durations(1, 1, 7_200, 7_200, 7_200)
    assert state() == before


def test_read_connection_rejects_writes(tmp_path):
    path = make_store(tmp_path / "soc_feedback.db", [], [])
    with closing(queue_health._connect_read_only(path)) as connection:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            connection.execute("CREATE TABLE assessments (id INTEGER)")
    with closing(sqlite3.connect(path)) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
    assert "assessments" not in tables


def test_only_counting_columns_are_read(tmp_path, monkeypatch, capsys):
    created = ago(hours=2)
    path = make_store(
        tmp_path / "soc_feedback.db",
        [(1, created, "dos", "both"), (2, created, "probe", "both")],
        [(1, 1, "false_positive", later(created, 60))],
    )
    statements: list[str] = []
    connect = sqlite3.connect

    def traced(*args, **kwargs):
        connection = connect(*args, **kwargs)
        connection.set_trace_callback(statements.append)
        return connection

    monkeypatch.setattr(queue_health.sqlite3, "connect", traced)
    health = read_queue_health(path, now=NOW)
    assert main(["--database", str(path), "--json"]) == 0
    assert main(["--database", str(path)]) == 0
    output = capsys.readouterr().out

    assert statements[:4] == [
        "BEGIN",
        "SELECT id, created_at, predicted_class, alert_reason FROM tickets",
        "SELECT id, ticket_id, disposition, created_at FROM reviews",
        "COMMIT",
    ]
    assert set(statements) == set(statements[:4])
    reported = json.dumps(health.to_dict()) + output
    for sentinel in SENTINELS:
        assert sentinel not in reported


def test_cli_reports_text_and_json(tmp_path, capsys):
    created = ago(days=1)
    path = make_store(
        tmp_path / "soc_feedback.db",
        [(1, created, "dos", "both"), (2, created, "dos", "both")],
        [(1, 1, "confirmed_attack", later(created, 125))],
    )

    assert main(["--database", str(path), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["tickets"] == 2
    assert report["unreviewed"]["count"] == 1
    assert report["unreviewed_groups"][0]["predicted_class"] == "dos"
    assert report["first_review"] == dict(count=1, measured=1, median=125, p90=125, maximum=125)
    assert report["needs_investigation"]["count"] == 0

    assert main(["--database", str(path)]) == 0
    text = capsys.readouterr().out
    assert "Tickets: 2" in text
    assert "Unreviewed: 1" in text
    assert "  dos / both: 1" in text
    assert "median wait 2m 05s, 90th percentile 2m 05s" in text
    assert "Needs investigation (latest disposition): 0" in text


def test_a_file_that_is_not_a_review_store_is_an_error(tmp_path, capsys):
    empty = tmp_path / "empty.db"
    with closing(sqlite3.connect(empty)) as connection:
        connection.execute("CREATE TABLE other (id INTEGER)")
        connection.commit()
    text = tmp_path / "notes.db"
    text.write_text("not a database", encoding="utf-8")

    with pytest.raises(sqlite3.OperationalError):
        read_queue_health(empty, now=NOW)
    for path in (empty, text):
        assert main(["--database", str(path)]) == 1
        assert "Could not read" in capsys.readouterr().err
    assert text.read_text(encoding="utf-8") == "not a database"
