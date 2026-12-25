"""Tests for the SQLite ticket and analyst-review repository."""

import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from src.feedback import REVIEW_WRITER_VERSION, FeedbackStore, StoredTicket, main
from src.feedback_policy import build_cohort
from src.runtime import ConnectionAnalysis
from src.train import ConnectionScore


def _analysis(*, alert: bool = True) -> ConnectionAnalysis:
    score = ConnectionScore(
        rf_prediction=1 if alert else 0,
        rf_confidence=0.91,
        rf_anomaly_confidence=0.91 if alert else 0.03,
        isolation_score=-0.2,
        isolation_risk=0.8 if alert else 0.1,
        rf_anomaly=alert,
        isolation_anomaly=alert,
        fused_anomaly=alert,
        fused_confidence=0.86 if alert else 0.06,
        alert_reason="both" if alert else "none",
    )
    return ConnectionAnalysis(
        source_ip="192.0.2.7",
        raw_record={"duration": 4, "protocol_type": "tcp"},
        processed_record={"duration": 4.0},
        score=score,
        evidence={"predicted_class": "dos" if alert else "normal"},
        ticket="incident ticket" if alert else None,
        model_version="test-model",
    )


def test_ticket_logging_is_idempotent_and_review_history_is_append_only(tmp_path: Path):
    store = FeedbackStore(tmp_path / "feedback.db")

    first = store.log_analysis(
        _analysis(),
        event_id="event-1",
        source="unit-test",
        observed_at="2026-08-11T10:00:00+00:00",
    )
    repeat = store.log_analysis(
        replace(_analysis(), ticket="a later draft"),
        event_id="event-1",
        source="unit-test",
    )
    first_id = first.id

    assert first == StoredTicket(first_id, "incident ticket", is_new=True)
    assert repeat == StoredTicket(first_id, "incident ticket", is_new=False)
    assert store.get_ticket(first_id).ticket_text == "incident ticket"
    assert store.summary() == {
        "total": 1,
        "reviewed": 0,
        "unreviewed": 1,
        "false_positives": 0,
    }

    first_review = store.record_review(
        first_id,
        disposition="false_positive",
        corrected_class="normal",
        analyst_notes="Known scanner maintenance window",
        reviewed_by="alice",
    )
    reviewed = store.get_ticket(first_id)

    assert first_review > 0
    assert reviewed.disposition == "false_positive"
    assert reviewed.corrected_class == "normal"
    assert reviewed.reviewed_by == "alice"
    assert reviewed.review_id == first_review
    assert store.feedback_examples()[0].event_id == "event-1"

    second_review = store.record_review(
        first_id,
        disposition="needs_investigation",
        reviewed_by="bob",
    )

    assert second_review > first_review
    assert store.get_ticket(first_id).disposition == "needs_investigation"
    assert store.get_ticket(first_id).review_id == second_review
    assert store.feedback_examples() == []


def test_store_rejects_normal_verdicts_and_invalid_reviews(tmp_path: Path):
    store = FeedbackStore(tmp_path / "feedback.db")

    with pytest.raises(ValueError, match="generated alert tickets"):
        store.log_analysis(_analysis(alert=False), event_id="normal-1", source="unit-test")
    with pytest.raises(KeyError, match="does not exist"):
        store.record_review(999, disposition="false_positive", corrected_class="normal")
    with pytest.raises(ValueError, match="Unsupported disposition"):
        store.record_review(999, disposition="ignored")


def _rows(path: Path, query: str) -> list[tuple]:
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute(query).fetchall()


def _store_with_ticket(path: Path) -> tuple[FeedbackStore, int]:
    store = FeedbackStore(path)
    return store, store.log_analysis(_analysis(), event_id="event-1", source="unit-test").id


def test_false_positive_needs_an_explicit_class_and_nothing_is_written(tmp_path: Path):
    path = tmp_path / "feedback.db"
    store, ticket_id = _store_with_ticket(path)

    with pytest.raises(ValueError, match="explicit corrected class"):
        store.record_review(ticket_id, disposition="false_positive", reviewed_by="alice")

    assert _rows(path, "SELECT COUNT(*) FROM reviews") == [(0,)]
    assert _rows(path, "SELECT COUNT(*) FROM review_provenance") == [(0,)]
    assert store.get_ticket(ticket_id).disposition is None


def test_every_review_gets_a_provenance_row(tmp_path: Path):
    path = tmp_path / "feedback.db"
    store, ticket_id = _store_with_ticket(path)

    written = [
        store.record_review(ticket_id, disposition="false_positive", corrected_class="u2r"),
        store.record_review(ticket_id, disposition="confirmed_attack"),
        store.record_review(ticket_id, disposition="needs_investigation"),
        store.record_review(ticket_id, disposition="false_positive", corrected_class="normal"),
    ]

    assert _rows(
        path,
        "SELECT review_id, class_explicit, writer_version FROM review_provenance "
        "ORDER BY review_id",
    ) == [
        (written[0], 1, REVIEW_WRITER_VERSION),
        (written[1], 0, REVIEW_WRITER_VERSION),
        (written[2], 0, REVIEW_WRITER_VERSION),
        (written[3], 1, REVIEW_WRITER_VERSION),
    ]
    assert _rows(path, "SELECT corrected_class FROM reviews ORDER BY id") == [
        ("u2r",),
        (None,),
        (None,),
        ("normal",),
    ]


def test_review_and_provenance_commit_together(tmp_path: Path):
    path = tmp_path / "feedback.db"
    store, ticket_id = _store_with_ticket(path)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            "CREATE TRIGGER reject_provenance BEFORE INSERT ON review_provenance "
            "BEGIN SELECT RAISE(ABORT, 'provenance write failed'); END"
        )
        connection.commit()

    with pytest.raises(sqlite3.IntegrityError, match="provenance write failed"):
        store.record_review(ticket_id, disposition="confirmed_attack", reviewed_by="alice")

    assert _rows(path, "SELECT COUNT(*) FROM reviews") == [(0,)]


def test_older_reviews_stay_without_provenance(tmp_path: Path):
    path = tmp_path / "feedback.db"
    _store, ticket_id = _store_with_ticket(path)
    with closing(sqlite3.connect(path)) as connection:
        # The schema and a review as an earlier version wrote them: no provenance table.
        connection.execute("DROP TABLE review_provenance")
        connection.execute(
            "INSERT INTO reviews (ticket_id, disposition, corrected_class, reviewed_by, "
            "created_at) VALUES (?, 'false_positive', 'normal', 'legacy', "
            "'2026-11-01T00:00:00+00:00')",
            (ticket_id,),
        )
        connection.commit()

    store = FeedbackStore(path)
    new_review = store.record_review(ticket_id, disposition="confirmed_attack")

    assert _rows(path, "SELECT review_id FROM review_provenance") == [(new_review,)]
    assert [row["reviewed_by"] for row in store.review_snapshot()] == ["legacy", "analyst"]


def test_training_reads_do_not_depend_on_provenance(tmp_path: Path):
    path = tmp_path / "feedback.db"
    store, ticket_id = _store_with_ticket(path)
    for reviewer in ("alice", "bob"):
        store.record_review(
            ticket_id, disposition="false_positive", corrected_class="probe", reviewed_by=reviewer
        )
    snapshot = store.review_snapshot()
    digest = build_cohort(snapshot).snapshot_sha256
    examples = store.feedback_examples()

    with closing(sqlite3.connect(path)) as connection:
        connection.execute("DELETE FROM review_provenance")
        connection.commit()

    assert {key for row in snapshot for key in row} == {
        "ticket_id",
        "event_id",
        "raw_record",
        "review_id",
        "reviewed_by",
        "disposition",
        "corrected_class",
    }
    assert store.review_snapshot() == snapshot
    assert build_cohort(store.review_snapshot()).snapshot_sha256 == digest
    assert store.feedback_examples() == examples


def test_cli_rejects_a_false_positive_without_a_class_before_opening_the_store(
    tmp_path: Path, capsys
):
    absent = tmp_path / "absent" / "feedback.db"
    with pytest.raises(SystemExit) as exit_info:
        main(["--database", str(absent), "review", "1", "--disposition", "false_positive"])
    assert exit_info.value.code == 2
    assert "needs --corrected-class" in capsys.readouterr().err
    assert not absent.parent.exists()

    path = tmp_path / "feedback.db"
    _store, ticket_id = _store_with_ticket(path)
    command = ["--database", str(path), "review", str(ticket_id)]
    with pytest.raises(SystemExit):
        main([*command, "--disposition", "false_positive", "--analyst", "alice"])
    assert _rows(path, "SELECT COUNT(*) FROM reviews") == [(0,)]

    main([*command, "--disposition", "false_positive", "--corrected-class", "r2l"])
    assert "Stored review 1" in capsys.readouterr().out
    assert _rows(path, "SELECT corrected_class FROM reviews") == [("r2l",)]
    assert _rows(path, "SELECT review_id, class_explicit FROM review_provenance") == [(1, 1)]
