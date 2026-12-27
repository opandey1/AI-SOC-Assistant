"""Tests for transport-neutral replay and Kafka publishing contracts."""

import json
import re
import sys
from dataclasses import replace
from types import SimpleNamespace

import pandas as pd
import pytest

import src.streaming
from src.feedback import FeedbackStore, StoredTicket
from src.ingest import CATEGORICAL_FEATURES, MODEL_INPUT_COLUMNS
from src.runtime import ConnectionAnalysis
from src.streaming import (
    ConnectionEvent,
    StreamSummary,
    build_parser,
    event_from_payload,
    event_payload,
    process_event_stream,
    publish_events,
    replay_events,
)
from src.train import ConnectionScore


def _record(seed: int = 0):
    record = {column: seed for column in MODEL_INPUT_COLUMNS}
    record.update({"protocol_type": "tcp", "service": "http", "flag": "SF"})
    return record


def _analysis(*, alert: bool):
    score = ConnectionScore(
        rf_prediction=1 if alert else 0,
        rf_confidence=0.9,
        rf_anomaly_confidence=0.9 if alert else 0.1,
        isolation_score=-0.1,
        isolation_risk=0.8 if alert else 0.1,
        rf_anomaly=alert,
        isolation_anomaly=False,
        fused_anomaly=alert,
        fused_confidence=0.7 if alert else 0.1,
        alert_reason="random_forest" if alert else "none",
    )
    return ConnectionAnalysis(
        source_ip="192.0.2.1",
        raw_record=_record(),
        processed_record={"feature": 1.0},
        score=score,
        evidence={"predicted_class": "dos" if alert else "normal"},
        ticket="ticket" if alert else None,
        model_version="test",
    )


def test_event_payload_round_trip_and_required_feature_validation():
    event = ConnectionEvent(
        event_id="event-7",
        observed_at="2026-08-11T10:00:00+00:00",
        source_ip="192.0.2.7",
        source="unit-test",
        record=_record(7),
    )

    restored = event_from_payload(event_payload(event))

    assert restored == event
    with pytest.raises(ValueError, match="missing required"):
        event_from_payload({"duration": 1})


def test_replay_yields_rows_sequentially_and_delays_between_events():
    rows = pd.DataFrame([_record(1), _record(2)])
    sleeps = []

    events = list(replay_events(rows, delay=0.25, sleep=sleeps.append))

    assert [event.event_id for event in events] == ["nsl-kdd-000000", "nsl-kdd-000001"]
    assert sleeps == [0.25]
    assert all(set(event.record) == set(MODEL_INPUT_COLUMNS) for event in events)
    assert all(event.record[column] == "tcp" for event in events for column in ["protocol_type"])
    assert set(CATEGORICAL_FEATURES) <= set(events[0].record)


def test_publish_uses_keyed_json_and_waits_for_delivery():
    class FakeProducer:
        def __init__(self, config):
            self.config = config
            self.messages = []

        def produce(self, topic, *, key, value, on_delivery):
            self.messages.append((topic, key, json.loads(value)))
            on_delivery(None, object())

        def poll(self, _timeout):
            return 0

        def flush(self, _timeout):
            return 0

    producers = []

    def factory(config):
        producer = FakeProducer(config)
        producers.append(producer)
        return producer

    event = ConnectionEvent("event-1", "now", "192.0.2.1", "test", _record())

    assert (
        publish_events(
            [event],
            bootstrap_servers="broker:9092",
            topic="connections",
            producer_factory=factory,
        )
        == 1
    )
    assert producers[0].messages[0][1] == b"event-1"
    assert producers[0].messages[0][2]["connection"]["service"] == "http"


def test_process_stream_persists_alerts_only(monkeypatch):
    analyses = iter([_analysis(alert=False), _analysis(alert=True)])
    monkeypatch.setattr(
        src.streaming, "analyze_raw_connection", lambda *args, **kwargs: next(analyses)
    )

    class Store:
        def __init__(self):
            self.events = []

        def log_analysis(self, analysis, **metadata):
            self.events.append((analysis, metadata))
            return StoredTicket(len(self.events), analysis.ticket, is_new=True)

    store = Store()
    events = [
        ConnectionEvent("normal", "now", "192.0.2.1", "test", _record()),
        ConnectionEvent("alert", "now", "192.0.2.2", "test", _record()),
    ]

    summary = process_event_stream(
        events,
        runtime=SimpleNamespace(),
        store=store,
    )

    assert summary.processed == 2
    assert summary.alerts == 1
    assert summary.normals == 1
    assert summary.stored_tickets == 1
    assert store.events[0][1]["event_id"] == "alert"


def test_a_repeated_event_shows_its_stored_ticket_and_says_so(monkeypatch, tmp_path, capsys):
    """Kafka can deliver an event twice, and a second replay uses the same event IDs."""

    drafts = iter(["first draft", "second draft", "third draft"])
    monkeypatch.setattr(
        src.streaming,
        "analyze_raw_connection",
        lambda *args, **kwargs: replace(_analysis(alert=True), ticket=next(drafts)),
    )
    store = FeedbackStore(tmp_path / "feedback.db")
    event = ConnectionEvent("event-7", "now", "192.0.2.7", "test", _record())

    summary = process_event_stream(
        [event, event, replace(event, event_id="event-8")],
        runtime=SimpleNamespace(),
        store=store,
        on_analysis=src.streaming._print_analysis,
    )

    assert summary == StreamSummary(processed=3, alerts=3, normals=0, stored_tickets=2)
    assert [ticket.ticket_text for ticket in store.list_tickets()] == ["third draft", "first draft"]
    verdict = "192.0.2.7 -> DOS (fused confidence 70.0%, reason random_forest)"
    assert capsys.readouterr().out.splitlines() == [
        f"[now] event-7 {verdict}",
        "first draft",
        "",
        f"[now] event-7 {verdict}",
        "Already stored as ticket #1, so nothing new was stored. The ticket below is the stored "
        "one; the line above is from this run.",
        "first draft",
        "",
        f"[now] event-8 {verdict}",
        "third draft",
        "",
    ]


@pytest.mark.parametrize("observed_at", ["2026-04-01T01:23:45Z", "not a time", "", None])
def test_an_event_without_a_source_address_gets_a_ticket_without_searches(
    monkeypatch, tmp_path, caplog, observed_at
):
    """From the Kafka message to the stored ticket. Only the detectors are replaced.

    The event may be months old when it is read, or have no usable time. The ticket must not send
    the analyst to the time at which it was written instead.
    """

    payload = event_payload(ConnectionEvent("event-9", observed_at, "192.0.2.9", "test", _record()))
    del payload["source_ip"]
    if observed_at is None:
        del payload["observed_at"]
    runtime = SimpleNamespace(
        preprocessor=SimpleNamespace(
            feature_names=["feature"], scaler=SimpleNamespace(transform=pd.DataFrame.to_numpy)
        ),
        models=SimpleNamespace(random_forest=None, isolation_threshold=0.7),
        explainer=None,
        model_version="test",
    )
    monkeypatch.setattr(
        "src.preprocess.transform_connection", lambda *args: (pd.Series({"feature": 1.0}), None)
    )
    monkeypatch.setattr("src.runtime.score_connection", lambda *args: _analysis(alert=True).score)
    explain = SimpleNamespace(explain_connection=lambda **kwargs: {})
    monkeypatch.setitem(sys.modules, "src.explain", explain)  # the real one loads SHAP
    monkeypatch.setattr("src.agent.build_agent", lambda provider: pytest.fail("the AI was asked"))
    store = FeedbackStore(tmp_path / "feedback.db")

    process_event_stream(
        [event_from_payload(payload)], runtime=runtime, provider="ollama", store=store
    )

    (ticket,) = store.list_tickets()
    steps = ticket.ticket_text.split("**4. ")[1].split("**5. ")[0]
    assert ticket.observed_at == observed_at or not observed_at
    assert "1. Establish the source address first" in steps
    assert "around the time it was observed" in steps
    assert not re.search(r"\d[-:]\d|not a time", steps)
    assert not any(word in ticket.ticket_text for word in ("unknown", "src_ip", "index="))
    assert "reason=no_source_address" in caplog.text


@pytest.mark.parametrize("value", ["-0.1", "1.1", "nan", "inf"])
def test_stream_cli_rejects_invalid_isolation_threshold(value):
    with pytest.raises(SystemExit):
        build_parser().parse_args(["replay", "--isolation-threshold", value])
