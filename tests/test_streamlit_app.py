"""Smoke tests that execute the Streamlit console.

These exist for three reasons.

Correctness: a stale call site once survived a refactor in ``streamlit_app.py`` and only
raised at runtime, on the branch that renders a scored connection. Unit tests over
``src`` cannot catch that, because they never execute the app script.

Measurement: coverage was previously invoked with ``--cov=streamlit_app`` while nothing
imported it, so coverage reported a ``src``-only figure. Running the app through
``AppTest`` puts it into the measured source set.

Portability: the first version of this file depended on the local NSL-KDD files, which
are gitignored. Every case failed in a clean checkout while passing locally - the exact
"works on my machine" failure these tests exist to prevent. The fixtures below build a
minimal dataset in a temp directory and run the app against it, so the suite behaves the
same in CI as it does locally.

``AppTest`` executes the real script in-process. It does not exercise the browser, so
these complement rather than replace the headless rendering checks.
"""

from __future__ import annotations


import json
import os
import sqlite3
import tomllib
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import pandas as pd
import streamlit as st

from streamlit.elements.lib.mutable_status_container import StatusContainer
from streamlit.runtime.scriptrunner_utils.exceptions import StopException
from streamlit.testing.v1 import AppTest

from src import queue_health, ui
from src.ingest import MODEL_INPUT_COLUMNS, NSL_KDD_COLUMNS, DatasetPaths, resolve_dataset_paths
from src.feedback import CORRECTABLE_CLASSES, FeedbackStore, StoredTicket, TicketRecord
from src.feedback_policy import build_cohort
from src.governance_errors import GovernanceError, GovernanceReason
from src.retrain import RetrainingReport
from src.review_submission import ReviewSubmission
from src.runtime import ConnectionAnalysis
from src.train import ConnectionScore

PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP = str(PROJECT_ROOT / "streamlit_app.py")  # absolute: the fixtures chdir away
DEFAULT_MODEL = PROJECT_ROOT / "models" / "soc_model.joblib"
TIMEOUT = 120

WORKSPACES = ["Triage", "Review queue", "Model"]
INPUT_MODES = ["Dataset row", "JSON record", "Live replay"]
QUEUE_NOW = datetime(2026, 12, 4, 18, 0, 0, tzinfo=timezone.utc)

_CATEGORICAL = {"protocol_type": "tcp", "service": "http", "flag": "SF"}


def _row(label: str, duration: int = 0) -> str:
    """One schema-valid NSL-KDD record. Values are placeholders, not real telemetry."""

    fields = []
    for column in NSL_KDD_COLUMNS:
        if column in _CATEGORICAL:
            fields.append(_CATEGORICAL[column])
        elif column == "label":
            fields.append(label)
        elif column == "difficulty":
            fields.append("20")
        elif column == "duration":
            fields.append(str(duration))
        else:
            fields.append("0")
    return ",".join(fields)


@pytest.fixture(autouse=True)
def isolated_model_registry(tmp_path, monkeypatch):
    monkeypatch.setenv("SOC_MODEL_REGISTRY", str(tmp_path / "registry"))


@pytest.fixture
def app_workspace(tmp_path, monkeypatch):
    """Run the app from a directory containing a minimal NSL-KDD dataset.

    ``resolve_dataset_paths`` searches the project root first and the working directory
    second. Locally the real files win; in a clean checkout this fixture supplies them.
    Either way the app renders, so the tests do not depend on ignored local data.
    """

    data = tmp_path / "data"
    data.mkdir()
    rows = "\n".join(_row(label) for label in ("normal", "neptune", "satan")) + "\n"
    (data / "KDDTrain+.txt").write_text(rows, encoding="utf-8")
    (data / "KDDTest+.txt").write_text(rows, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def retrained_artifact_present():
    """Make the sidebar offer a second model option.

    The option list is built from ``DEFAULT_MODEL.exists()``, and the artifact is
    gitignored, so without this the "Baseline is selected by default" assertion would be
    vacuous in CI - it would assert against a single-item list.
    """

    created = False
    if not DEFAULT_MODEL.exists():
        DEFAULT_MODEL.parent.mkdir(parents=True, exist_ok=True)
        DEFAULT_MODEL.write_bytes(b"")  # existence is all the option list checks
        created = True
    try:
        yield
    finally:
        if created:
            try:
                DEFAULT_MODEL.unlink()
            except OSError:  # pragma: no cover - cleanup must not fail a passing test
                pass


def _run() -> AppTest:
    app = AppTest.from_file(APP, default_timeout=TIMEOUT)
    app.run()
    return app


def _assert_clean(app: AppTest, context: str) -> None:
    exceptions = list(app.exception)
    assert not exceptions, f"{context} raised: {[str(e.value) for e in exceptions]}"


@pytest.fixture
def triage_runtime(app_workspace, isolated_review_store, monkeypatch):
    """Exercise app orchestration without training or accessing real analyst data."""

    paths = DatasetPaths(app_workspace / "data/KDDTrain+.txt", app_workspace / "data/KDDTest+.txt")
    rows = (
        "\n".join(
            _row(label, duration)
            for label, duration in (("normal", 0), ("neptune", 10), ("normal", 0))
        )
        + "\n"
    )
    paths.train.write_text(rows, encoding="utf-8")
    paths.test.write_text(rows, encoding="utf-8")
    frame = pd.read_csv(paths.test, names=NSL_KDD_COLUMNS)
    runtime = SimpleNamespace(
        dataset=SimpleNamespace(test=frame), model_version="test-triage-runtime"
    )
    build = Mock(return_value=runtime)

    def analyze(record, *, runtime, source_ip, provider):
        alert = bool(record["duration"])
        return ConnectionAnalysis(
            source_ip=source_ip,
            raw_record=dict(record),
            processed_record={},
            score=ConnectionScore(
                rf_prediction=1 if alert else 0,
                rf_confidence=0.91,
                rf_anomaly_confidence=0.91 if alert else 0.09,
                isolation_score=0.1,
                isolation_risk=0.2,
                rf_anomaly=alert,
                isolation_anomaly=False,
                fused_anomaly=alert,
                fused_confidence=0.91 if alert else 0.09,
                alert_reason="random_forest" if alert else "none",
            ),
            evidence={"predicted_class": "dos" if alert else "normal", "top_shap_drivers": []},
            ticket="**1. Incident Summary**\n\nTest-only alert" if alert else None,
            model_version=runtime.model_version,
        )

    scorer = Mock(side_effect=analyze)
    monkeypatch.setattr("src.ingest.resolve_dataset_paths", lambda **kwargs: paths)
    monkeypatch.setattr("src.runtime.build_runtime", build)
    monkeypatch.setattr("src.runtime.analyze_raw_connection", scorer)
    isolated_review_store.log_analysis.side_effect = lambda analysis, **event: StoredTicket(
        42, analysis.ticket, is_new=True
    )
    return SimpleNamespace(
        build=build, scorer=scorer, store=isolated_review_store, paths=paths, frame=frame
    )


def _submit_triage(app: AppTest) -> AppTest:
    app.button(key="triage_submit").click().run()
    _assert_clean(app, "triage submission")
    return app


def _html(app: AppTest) -> str:
    return " ".join(element.proto.body for element in app.get("html"))


def test_triage_empty_state_does_not_load_runtime(triage_runtime):
    app = _run()
    _assert_clean(app, "initial triage")
    assert "No connection scored yet" in _html(app)
    assert "material-symbols-rounded" in _html(app)
    triage_runtime.build.assert_not_called()
    triage_runtime.store.log_analysis.assert_not_called()


@pytest.mark.parametrize("mode", ["Dataset row", "JSON record"])
@pytest.mark.parametrize("alert", [False, True])
@pytest.mark.parametrize(
    "source_ip, normalized_ip", [("  2001:0DB8:0:0::47  ", "2001:db8::47"), ("", "unknown")]
)
def test_triage_single_connection_renders_clear_and_alert(
    triage_runtime, mode, alert, source_ip, normalized_ip
):
    app = _run()
    app.segmented_control(key="triage_input").set_value(mode).run()
    app.text_input(key="triage_source_ip").set_value(source_ip)
    if mode == "Dataset row":
        app.number_input(key="triage_row").set_value(1 if alert else 0)
    else:
        record = triage_runtime.frame.iloc[1 if alert else 0][MODEL_INPUT_COLUMNS].to_dict()
        app.text_area(key="triage_json").set_value(json.dumps(record))
    _submit_triage(app)
    assert app.session_state.last_analysis.verdict == ("alert" if alert else "normal")
    assert triage_runtime.scorer.call_args.kwargs["source_ip"] == normalized_ip
    assert app.session_state.last_event["source_ip"] == normalized_ip
    assert ("Why this was flagged" if alert else "Why this was cleared") in _html(app)
    assert "SHAP evidence for Random Forest class" in _html(app)
    assert not app.error
    if alert:
        triage_runtime.store.log_analysis.assert_called_once()
        assert ">STORED AS TICKET #42<" in _html(app)
        (download,) = app.get("download_button")
        assert download.proto.ignore_rerun
    else:
        triage_runtime.store.log_analysis.assert_not_called()
        assert "NO TICKET GENERATED" in _html(app)
        assert not app.get("download_button")
    assert "test-triage-runtime" in " ".join(c.value for c in app.caption)


@pytest.mark.parametrize("mode", ["Dataset row", "JSON record"])
@pytest.mark.parametrize("row_index", [0, 1])
def test_invalid_source_ip_rejected_before_scoring(triage_runtime, mode, row_index):
    app = _run()
    app.segmented_control(key="triage_input").set_value(mode).run()
    app.text_input(key="triage_source_ip").set_value("10.0.0.300")
    if mode == "Dataset row":
        app.number_input(key="triage_row").set_value(row_index)
    else:
        record = triage_runtime.frame.iloc[row_index][MODEL_INPUT_COLUMNS].to_dict()
        app.text_area(key="triage_json").set_value(json.dumps(record))

    _submit_triage(app)
    assert "Invalid connection input: A valid source IP address is required." in app.error[0].value
    assert "10.0.0.300" not in app.error[0].value
    assert app.session_state.last_analysis is None
    triage_runtime.build.assert_not_called()
    triage_runtime.scorer.assert_not_called()
    triage_runtime.store.log_analysis.assert_not_called()


@pytest.mark.parametrize(
    "raw_json,expected",
    [
        ("{", "Invalid connection input"),
        ("[]", "must be an object"),
        ("{}", "missing required connection fields"),
    ],
)
def test_invalid_json_does_not_load_runtime_and_keeps_draft(triage_runtime, raw_json, expected):
    app = _run()
    app.segmented_control(key="triage_input").set_value("JSON record").run()
    app.text_area(key="triage_json").set_value(raw_json)
    _submit_triage(app)
    assert expected in app.error[0].value
    assert app.status[0].state == "error"
    assert app.text_area(key="triage_json").value == raw_json
    app.run()
    assert expected in app.error[0].value
    assert app.session_state.last_analysis is None
    triage_runtime.build.assert_not_called()
    triage_runtime.scorer.assert_not_called()
    triage_runtime.store.log_analysis.assert_not_called()


def test_new_invalid_request_clears_previous_verdict(triage_runtime):
    app = _submit_triage(_run())
    assert app.session_state.last_analysis is not None
    app.segmented_control(key="triage_input").set_value("JSON record").run()
    app.text_area(key="triage_json").set_value("[]")
    _submit_triage(app)
    assert app.session_state.last_analysis is None
    assert "NO TICKET GENERATED" not in _html(app)
    assert "No connection scored yet" in _html(app)


@pytest.mark.parametrize("failure_stage", ["runtime", "inference", "storage"])
def test_triage_internal_failure_is_safe_and_retryable(triage_runtime, failure_stage, caplog):
    target = {
        "runtime": triage_runtime.build,
        "inference": triage_runtime.scorer,
        "storage": triage_runtime.store.log_analysis,
    }[failure_stage]
    original = target.side_effect
    target.side_effect = RuntimeError("secret-token=do-not-display")
    app = _run()
    app.number_input(key="triage_row").set_value(1)
    _submit_triage(app)
    assert app.status[0].state == "error"
    assert "could not complete" in app.error[0].value
    assert "do-not-display" not in app.error[0].value + caplog.text
    assert app.session_state.last_analysis is None
    assert f"stage={failure_stage}" in caplog.text
    target.side_effect = original
    _submit_triage(app)
    assert not app.error
    assert app.status[0].state == "complete"


@pytest.mark.parametrize(
    "mode, working, complete",
    [
        ("Dataset row", "Analyzing connection", "Analysis complete"),
        ("JSON record", "Analyzing connection", "Analysis complete"),
        ("Live replay", "Replaying events", "Replay complete: 3 of 3 requested"),
    ],
)
def test_triage_status_stays_open_and_names_each_step(
    triage_runtime, monkeypatch, mode, working, complete
):
    """C11: Streamlit omits `expanded` from a label-only update, and the browser then draws
    the box closed. The browser suite checks that it is really open during a replay."""

    update, updates = StatusContainer.update, []

    def recorded(self, **changes):
        updates.append((changes.get("label"), changes.get("expanded")))
        return update(self, **changes)

    monkeypatch.setattr(StatusContainer, "update", recorded)
    app = _run()
    app.segmented_control(key="triage_input").set_value(mode).run()
    if mode == "Live replay":
        app.number_input(key="triage_replay_delay").set_value(0.0)
    _submit_triage(app)
    assert updates == [("Loading detection runtime", True), (working, True)]
    # Completion is drawn once, from the saved result in the refresh run.
    (finished,) = app.status
    assert finished.label == complete and finished.state == "complete"
    assert not finished.proto.expanded


def test_triage_validation_error_is_not_an_app_exception(triage_runtime):
    triage_runtime.scorer.side_effect = ValueError("unsafe raw payload")
    app = _submit_triage(_run())
    assert "scalar and finite" in app.error[0].value
    assert "unsafe raw payload" not in app.error[0].value
    triage_runtime.store.log_analysis.assert_not_called()


def test_isolation_only_alert_keeps_shap_tied_to_rf_normal(triage_runtime):
    analysis = triage_runtime.scorer.side_effect(
        {"duration": 0},
        runtime=SimpleNamespace(model_version="test-triage-runtime"),
        source_ip="192.0.2.47",
        provider="template",
    )
    triage_runtime.scorer.side_effect = None
    triage_runtime.scorer.return_value = replace(
        analysis,
        score=replace(
            analysis.score,
            isolation_anomaly=True,
            fused_anomaly=True,
            alert_reason="isolation_forest",
        ),
        evidence={
            "predicted_class": "anomaly",
            "rf_predicted_class": "normal",
            "top_shap_drivers": [],
        },
        ticket="Test-only ISO alert",
    )
    app = _submit_triage(_run())
    assert "SHAP evidence for Random Forest class: normal" in _html(app)
    assert "Isolation Forest signal" in _html(app)
    assert "Normal verdict" not in _html(app)
    # C8: the verdict card's forest row names the forest's class, not the fused verdict.
    assert "Predicted class: normal" in _html(app)
    assert "Predicted class: anomaly" not in _html(app)
    triage_runtime.store.log_analysis.assert_called_once()


def test_json_draft_survives_input_mode_change(triage_runtime):
    app = _run()
    app.segmented_control(key="triage_input").set_value("JSON record").run()
    app.text_area(key="triage_json").set_value('{"duration": 123}')
    _submit_triage(app)
    app.segmented_control(key="triage_input").set_value("Dataset row").run()
    app.segmented_control(key="triage_input").set_value("JSON record").run()
    assert app.text_area(key="triage_json").value == '{"duration": 123}'


def test_live_replay_persists_feed_and_only_stores_alerts(triage_runtime):
    app = _run()
    app.segmented_control(key="triage_input").set_value("Live replay").run()
    assert not app.main.text_input, "Source IP is assigned by replay, not this form"
    app.number_input(key="triage_replay_count").set_value(3)
    app.number_input(key="triage_replay_delay").set_value(0.0)
    _submit_triage(app)
    assert len(app.dataframe[0].value) == 3
    assert list(app.dataframe[0].value["Verdict"]) == ["normal", "alert", "normal"]
    triage_runtime.store.log_analysis.assert_called_once()
    assert app.session_state.last_analysis.verdict == "normal"
    assert app.status[0].state == "complete"
    app.run()
    assert len(app.dataframe[0].value) == 3
    assert "3 processed / 3 requested" in _html(app)
    assert triage_runtime.scorer.call_count == 3


def test_live_replay_end_of_dataset_reports_actual_count(triage_runtime):
    app = _run()
    app.segmented_control(key="triage_input").set_value("Live replay").run()
    app.number_input(key="triage_replay_start").set_value(2)
    app.number_input(key="triage_replay_count").set_value(5)
    app.number_input(key="triage_replay_delay").set_value(0.0)
    _submit_triage(app)
    assert len(app.dataframe[0].value) == 1
    assert "1 of 5 requested" in app.status[0].label
    assert app.get("progress")[0].proto.value == 100


def test_partial_replay_retains_only_completed_events(triage_runtime):
    app = _run()
    app.segmented_control(key="triage_input").set_value("Live replay").run()
    app.number_input(key="triage_replay_start").set_value(1)
    app.number_input(key="triage_replay_count").set_value(2)
    app.number_input(key="triage_replay_delay").set_value(0.0)
    analyze = triage_runtime.scorer.side_effect
    triage_runtime.scorer.side_effect = lambda record, **kwargs: (
        analyze(record, **kwargs)
        if record["duration"]
        else (_ for _ in ()).throw(RuntimeError("failure"))
    )
    _submit_triage(app)
    assert app.status[0].state == "error"
    assert len(app.dataframe[0].value) == 1
    assert "stopped after 1 processed event" in app.warning[0].value
    assert app.session_state.last_analysis.verdict == "alert"
    triage_runtime.store.log_analysis.assert_called_once()
    app.run()
    assert len(app.dataframe[0].value) == 1
    assert app.error and app.warning


def test_a_repeated_event_shows_and_downloads_its_stored_ticket(
    triage_runtime, app_workspace, monkeypatch
):
    """Replayed rows keep their event IDs, and the store keeps an event's first ticket."""

    store = FeedbackStore(app_workspace / "reviews.db")
    monkeypatch.setattr("src.feedback.FeedbackStore", lambda _path: store)
    analyze, drafts = triage_runtime.scorer.side_effect, iter(["First draft", "Second draft"])
    triage_runtime.scorer.side_effect = lambda record, **kwargs: replace(
        analyze(record, **kwargs), ticket=next(drafts)
    )
    download = Mock(wraps=st.download_button)
    monkeypatch.setattr(st, "download_button", download)
    app = _run()
    app.segmented_control(key="triage_input").set_value("Live replay").run()
    app.number_input(key="triage_replay_start").set_value(1)
    app.number_input(key="triage_replay_count").set_value(1)
    app.number_input(key="triage_replay_delay").set_value(0.0)

    for label, repeated in (("STORED AS TICKET #1", False), ("ALREADY STORED AS TICKET #1", True)):
        _submit_triage(app)
        assert f">{label}<" in _html(app)
        note = [text.value for text in app.caption if "nothing new was stored" in text.value]
        assert bool(note) == repeated
        shown = [text.value for text in app.markdown if "draft" in text.value]
        stored = [ticket.ticket_text for ticket in store.list_tickets()]
        assert shown == stored == [download.call_args.kwargs["data"]] == ["First draft"]
        assert download.call_args.kwargs["file_name"] == "incident_ticket_1.md"
    assert triage_runtime.scorer.call_count == 2


def test_the_console_answers_only_on_this_computer_by_default():
    """It has no sign-in. In Docker, Compose's own address must win for its port to work."""

    config = tomllib.loads((PROJECT_ROOT / ".streamlit/config.toml").read_text("utf-8"))
    assert config["server"]["address"] == "127.0.0.1"
    compose = (PROJECT_ROOT / "docker-compose.yml").read_text("utf-8")
    assert '"--server.address=0.0.0.0"' in compose and '"127.0.0.1:8501:8501"' in compose


def test_database_change_clears_result_and_replay_feed(triage_runtime):
    app = _submit_triage(_run())
    app.sidebar.text_input[0].set_value("other-synthetic.db").run()
    _assert_clean(app, "database switch")
    assert app.session_state.last_analysis is None
    assert not app.session_state.replay_rows


def test_switching_detector_discards_even_a_cleared_verdict(triage_runtime, monkeypatch):
    from src.model_registry import ModelRegistry

    monkeypatch.setattr(ModelRegistry, "active_path", lambda self: Path("other.joblib"))
    app = _submit_triage(_run())
    assert "NO TICKET GENERATED" in _html(app)
    for model in ("Retrained", "Baseline"):
        app.sidebar.segmented_control[0].set_value(model).run()
        _assert_clean(app, model)
        assert app.session_state.last_analysis is None
        assert "No connection scored yet" in _html(app)
    triage_runtime.scorer.assert_called_once()


def test_unseen_rollback_discards_baseline_verdict_and_feed(triage_runtime, candidate_view):
    """The selection changed even though the sidebar still says Baseline."""
    candidate_view.state.update(active=candidate_view.candidate["id"], generation=1)
    app = _run()
    app.segmented_control(key="triage_input").set_value("Live replay").run()
    app.number_input(key="triage_replay_delay").set_value(0.0)
    _submit_triage(app)
    assert len(app.session_state.replay_rows) == 3
    app.segmented_control[0].set_value("Model").run()
    # A rollback finished after its script was replaced: no post-write Streamlit calls.
    candidate_view.rollback(expected_generation=1, actor="test")
    app.segmented_control[0].set_value("Triage").run()
    _assert_clean(app, "rollback")
    assert "No connection scored yet" in _html(app)
    assert not app.session_state.replay_rows
    assert app.session_state.last_event is None
    assert app.session_state.last_ticket_id is None


def test_empty_test_dataset_halts_before_runtime_load(triage_runtime):
    triage_runtime.paths.test.write_text("", encoding="utf-8")
    app = _run()
    _assert_clean(app, "empty dataset")
    assert "contains no connection rows" in app.error[0].value
    assert not app.button
    triage_runtime.build.assert_not_called()


def test_app_starts_without_raising(app_workspace, monkeypatch):
    monkeypatch.setenv("LANGCHAIN_TRACING", "true")
    monkeypatch.setenv("LANGCHAIN_HANDLER", "langchain")
    app = _run()
    _assert_clean(app, "initial render")
    assert app.header[0].value == "Connection triage"
    # Either one would make LangChain refuse to write every AI ticket.
    assert not {"LANGCHAIN_TRACING", "LANGCHAIN_HANDLER"} & set(os.environ)


@pytest.mark.parametrize("workspace", WORKSPACES)
def test_each_workspace_renders_without_raising(app_workspace, workspace):
    app = _run()
    _assert_clean(app, "initial render")
    if workspace != "Triage":
        app.segmented_control[0].set_value(workspace).run()
        _assert_clean(app, f"{workspace} workspace")
    assert app.header, f"{workspace} rendered no header"


@pytest.mark.parametrize("input_mode", INPUT_MODES)
def test_each_triage_input_mode_renders(app_workspace, input_mode):
    """Two of the three input modes were never exercised by any automated check."""

    app = _run()
    app.segmented_control[1].set_value(input_mode).run()
    _assert_clean(app, f"{input_mode} input mode")


@pytest.mark.parametrize(
    "method, failure",
    [
        ("state", ValueError),
        ("state", sqlite3.DatabaseError),
        ("active_path", OSError),
        ("active_path", KeyError),
    ],
)
def test_unverifiable_model_registry_stops_before_the_sidebar(
    app_workspace, isolated_review_store, monkeypatch, method, failure
):
    """A registry that cannot be read stops the console with a generic message."""

    from src.model_registry import ModelRegistry

    def unreadable(self):
        raise failure("registry-detail-do-not-display")

    monkeypatch.setattr(ModelRegistry, method, unreadable)
    app = _run()
    _assert_clean(app, "unverifiable registry")
    assert [error.value for error in app.error] == [
        "The active model registry could not be verified. Inspect local model storage."
    ]
    assert not app.sidebar.selectbox and not app.sidebar.text_input
    assert "registry-detail-do-not-display" not in _html(app)


def _search_only(folder: Path, monkeypatch) -> None:
    """The real dataset search, in this folder only: a local copy may sit in the project."""

    monkeypatch.chdir(folder)
    monkeypatch.setattr(
        "src.ingest.resolve_dataset_paths", lambda **kwargs: resolve_dataset_paths()
    )


@pytest.mark.parametrize(
    "present, missing",
    [((), "KDDTrain+.txt, KDDTest+.txt"), (("KDDTrain+.txt",), "KDDTest+.txt")],
)
def test_missing_dataset_is_reported_and_halts(tmp_path, monkeypatch, present, missing):
    """The only path that renders nothing else. Runs everywhere - no dataset needed."""

    for name in present:
        (tmp_path / name).write_text("", encoding="utf-8")
    _search_only(tmp_path, monkeypatch)
    app = _run()
    _assert_clean(app, "missing-dataset render")
    # Not the resolver's own advice, which names command-line flags (C13).
    assert [error.value for error in app.error] == [
        f"Missing NSL-KDD dataset file(s): {missing}. "
        "Place them in the repo root or in data/, then reload this page."
    ]
    assert not app.header, "app should stop before rendering a workspace header"


def test_an_unusable_python_stops_the_console_with_its_reason(app_workspace, monkeypatch):
    """Instead of numpy's "import numpy from its source directory" (owner, 12 December)."""

    reason = (
        "This environment runs Python 3.13 (`.venv/bin/python`). AI-SOC-Assistant supports "
        "Python 3.11 and 3.12, the versions its locked packages are tested with."
    )
    monkeypatch.setattr("src.python_support.environment_problem", lambda: reason)
    app = _run()
    _assert_clean(app, "unusable-interpreter render")
    assert [error.value for error in app.error] == [reason]
    assert not app.header and not app.segmented_control and not app.text_input


def _unusable_database(tmp_path: Path, kind: str) -> Path:
    if kind == "not-sqlite":
        path = tmp_path / "notes.db"
        path.write_text("analyst notes, not a database\n" * 20, encoding="utf-8")
    elif kind == "folder":
        path = tmp_path / "a-folder"
        path.mkdir()
    else:  # the folder for the file would have to be created where a file already is
        (tmp_path / "plain.txt").write_text("x", encoding="utf-8")
        path = tmp_path / "plain.txt" / "soc_feedback.db"
    return path


@pytest.mark.parametrize("kind", ["not-sqlite", "folder", "under-a-file"])
def test_an_unusable_review_database_keeps_the_sidebar_usable(
    app_workspace, isolated_review_store, monkeypatch, kind
):
    """C6: the console used to stop with an exception before any workspace rendered."""

    real_store, workspace = FeedbackStore, app_workspace.resolve()
    # The real store for this test's own paths; the mock for the default path, so the
    # user's own review database is never opened.
    monkeypatch.setattr(
        "src.feedback.FeedbackStore",
        lambda path: (
            real_store(path) if workspace in Path(path).resolve().parents else isolated_review_store
        ),
    )
    app = _run()
    _assert_clean(app, "initial render")

    app.sidebar.text_input[0].set_value(str(_unusable_database(app_workspace, kind))).run()
    _assert_clean(app, f"{kind} review database")
    assert app.error[0].value.startswith("The review database could not be opened.")
    assert not app.header, "the workspaces need the store, so they must not render"
    assert app.sidebar.text_input[0].value  # the path can still be corrected

    app.session_state["submitted_reviews"] = (ReviewSubmission(str(app_workspace / "x.db"), 1),)
    app.run()
    assert app.error[0].value.startswith("Review not saved. The review database")

    app.sidebar.text_input[0].set_value(str(app_workspace / "reviews.db")).run()
    _assert_clean(app, "corrected review database")
    assert not app.error
    assert app.header[0].value == "Connection triage"
    assert (app_workspace / "reviews.db").is_file()


def _check_loop_recovery(app_workspace, isolated_review_store, monkeypatch, loop: Path) -> None:
    real_store, workspace = FeedbackStore, app_workspace.resolve()
    monkeypatch.setattr(
        "src.feedback.FeedbackStore",
        lambda path: (
            real_store(path) if workspace in Path(path).resolve().parents else isolated_review_store
        ),
    )
    app = _run()
    app.sidebar.text_input[0].set_value(str(loop)).run()
    _assert_clean(app, "review database path in a symlink loop")
    assert app.error[0].value.startswith("The review database could not be opened.")
    assert not app.header
    app.sidebar.text_input[0].set_value(str(app_workspace / "reviews.db")).run()
    _assert_clean(app, "corrected review database")
    assert not app.error and app.header[0].value == "Connection triage"


def test_a_review_database_path_in_a_symlink_loop_is_reported(
    app_workspace, isolated_review_store, monkeypatch
):
    """Python 3.11 and 3.12 raise RuntimeError from Path.resolve() for a symlink loop
    (3.13 raises OSError), which the recovery did not catch."""

    original = Path.resolve

    def resolve(self, *args, **kwargs):
        if self.name == "loop.db":
            raise RuntimeError(f"Symlink loop from {str(self)!r}")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    _check_loop_recovery(
        app_workspace, isolated_review_store, monkeypatch, app_workspace / "loop.db"
    )


def test_a_real_symlink_loop_is_reported(app_workspace, isolated_review_store, monkeypatch):
    loop = app_workspace / "loop.db"
    try:
        os.symlink(loop, loop)  # a link to itself
    except (OSError, NotImplementedError):
        pytest.skip("this system does not let the test create a symbolic link")
    _check_loop_recovery(app_workspace, isolated_review_store, monkeypatch, loop)


def test_model_operations_does_not_claim_candidate_validation(app_workspace):
    """Guards the copy corrected after review.

    The page previously claimed the candidate was compared against every evaluation
    protocol before adoption. No such comparison exists, so the wording must not return.
    """

    app = _run()
    app.segmented_control[0].set_value("Model").run()
    _assert_clean(app, "Model operations")
    captions = " ".join(caption.value for caption in app.caption)
    assert "against every evaluation protocol" not in captions
    assert "before adopting it" not in captions


def test_baseline_is_default_when_a_retrained_artifact_exists(
    app_workspace, retrained_artifact_present
):
    """Promotion must be an explicit action, not a side effect of retraining.

    The sidebar previously defaulted to the newest option, so a retrained artifact was
    adopted on the next rerun while the UI claimed promotion was not automatic. The
    artifact fixture guarantees both options are present, so this cannot pass vacuously.
    """

    app = _run()
    _assert_clean(app, "initial render")
    control = app.sidebar.segmented_control[0]
    assert "Retrained" in control.options, "fixture did not produce a second model option"
    assert control.value == "Baseline"


@pytest.fixture
def isolated_review_store(monkeypatch):
    """Keep review and Model interaction tests away from the user's SQLite state."""

    store = Mock(spec=FeedbackStore)
    store.summary.return_value = dict(total=0, reviewed=0, unreviewed=0, false_positives=0)
    store.feedback_examples.return_value = []
    store.review_snapshot.return_value = []
    store.list_tickets.return_value = []
    monkeypatch.setattr("src.feedback.FeedbackStore", lambda _path: store)
    empty_queue = queue_health.compute_queue_health((), (), now=QUEUE_NOW)
    monkeypatch.setattr("src.queue_health.read_queue_health", Mock(return_value=empty_queue))
    return store


@pytest.fixture
def review_tickets(isolated_review_store):
    store = isolated_review_store
    store.summary.return_value = dict(total=2, reviewed=0, unreviewed=2, false_positives=0)
    store.list_tickets.return_value = [
        TicketRecord(
            id=ticket_id,
            event_id=f"event-{ticket_id}",
            observed_at="2026-10-09T10:00:00Z",
            created_at="2026-10-09T10:00:00Z",
            source="test-only",
            source_ip="192.0.2.7",
            predicted_class="probe",
            rf_confidence=0.9,
            fused_confidence=0.8,
            alert_reason="both",
            raw_record={},
            evidence={"predicted_class": "probe"},
            ticket_text="Test-only incident ticket",
            model_version="test-model",
            disposition=None,
            corrected_class=None,
            analyst_notes=None,
            reviewed_by=None,
            reviewed_at=None,
        )
        for ticket_id in (7, 8)
    ]
    return store


def _review_app() -> AppTest:
    app = _run()
    app.segmented_control[0].set_value("Review queue").run()
    _assert_clean(app, "Review queue")
    return app


def test_review_table_row_height_matches_layout(app_workspace, review_tickets):
    app = _review_app()
    assert app.dataframe[0].proto.row_height == 35


def _select_ticket(app: AppTest, row: int = 0) -> AppTest:
    # AppTest serialises Radio/Pills state, but its Dataframe is not a Widget.
    # Re-inject the browser's row selection for each selected-ticket interaction.
    app.session_state[app.dataframe[0].key] = {
        "selection": {"rows": [row], "columns": [], "cells": []}
    }
    app.run()
    _assert_clean(app, "selected ticket")
    return app


def test_review_empty_queue_keeps_detail_empty_state(app_workspace, isolated_review_store):
    app = _review_app()
    html = " ".join(element.proto.body for element in app.get("html"))
    assert "No tickets match this review state" in html
    assert "No ticket selected" in html
    captions = " ".join(c.value for c in app.caption)
    assert "Only generated alert tickets are stored" in captions
    assert "Every scored connection" not in captions
    assert not app.radio and not app.pills
    isolated_review_store.record_review.assert_not_called()


def test_review_no_selection_and_stale_row_do_not_render_form(app_workspace, review_tickets):
    app = _review_app()
    assert not app.radio
    _select_ticket(app, row=99)
    assert not app.radio
    assert "No ticket selected" in " ".join(e.proto.body for e in app.get("html"))
    review_tickets.record_review.assert_not_called()


def test_review_requires_explicit_disposition(app_workspace, review_tickets):
    app = _select_ticket(_review_app())
    assert app.radio[0].value is None
    assert app.pills[0].disabled and app.pills[0].value is None
    assert app.button[-1].disabled
    assert "Correction feeds weighted retraining" in app.radio[0].proto.captions[1]
    app.radio[0].set_value("false_positive")
    _select_ticket(app)
    _assert_clean(app, "false-positive draft")
    assert not app.pills[0].disabled
    assert app.pills[0].value is None, "the corrected class must not default to NORMAL"
    assert not app.button[-1].disabled
    review_tickets.record_review.assert_not_called()


def test_false_positive_requires_an_explicit_corrected_class(app_workspace, review_tickets):
    app = _select_ticket(_review_app())
    app.radio[0].set_value("false_positive")
    _select_ticket(app)
    app.main.text_input[0].set_value("alice")
    app.text_area[0].set_value("Keep this draft")
    app.button[-1].click()
    _select_ticket(app)
    _assert_clean(app, "false positive without a class")
    assert app.error[0].value == "Choose a corrected class for the false-positive review."
    assert app.text_area[0].value == "Keep this draft"
    review_tickets.record_review.assert_not_called()
    app.pills[0].set_value("probe")
    app.button[-1].click()
    _select_ticket(app)
    _assert_clean(app, "false positive with a class")
    review_tickets.record_review.assert_called_once_with(
        7,
        disposition="false_positive",
        corrected_class="probe",
        analyst_notes="Keep this draft",
        reviewed_by="alice",
    )


@pytest.mark.parametrize("family", CORRECTABLE_CLASSES)
def test_review_false_positive_submits_selected_family(app_workspace, review_tickets, family):
    app = _select_ticket(_review_app())
    app.radio[0].set_value("false_positive")
    _select_ticket(app)
    app.pills[0].set_value(family)
    app.main.text_input[0].set_value("alice")
    app.text_area[0].set_value("Approved maintenance")
    app.button[-1].click()
    _select_ticket(app)
    _assert_clean(app, "saved false-positive review")
    review_tickets.record_review.assert_called_once_with(
        7,
        disposition="false_positive",
        corrected_class=family,
        analyst_notes="Approved maintenance",
        reviewed_by="alice",
    )


@pytest.mark.parametrize("disposition", ["confirmed_attack", "needs_investigation"])
def test_non_feedback_review_does_not_store_a_correction(
    app_workspace, review_tickets, disposition
):
    app = _select_ticket(_review_app())
    app.radio[0].set_value("false_positive")
    _select_ticket(app)
    app.pills[0].set_value("dos")
    _select_ticket(app)
    app.radio[0].set_value(disposition)
    _select_ticket(app)
    assert app.pills[0].disabled
    app.main.text_input[0].set_value("alice")
    app.button[-1].click()
    _select_ticket(app)
    _assert_clean(app, "saved non-feedback review")
    assert review_tickets.record_review.call_args.kwargs["corrected_class"] is None
    assert review_tickets.record_review.call_args.kwargs["disposition"] == disposition


def test_review_blank_analyst_is_rejected_without_losing_notes(app_workspace, review_tickets):
    app = _select_ticket(_review_app())
    app.radio[0].set_value("false_positive")
    _select_ticket(app)
    app.pills[0].set_value("dos")
    app.main.text_input[0].set_value("  ")
    app.text_area[0].set_value("Keep this draft")
    app.button[-1].click()
    _select_ticket(app)
    _assert_clean(app, "invalid analyst")
    assert "Enter an analyst name" in app.error[0].value
    assert app.text_area[0].value == "Keep this draft"
    review_tickets.record_review.assert_not_called()


def test_submission_without_a_disposition_is_refused_without_a_write(app_workspace, review_tickets):
    """Record review stays disabled until a disposition is chosen. A stale submission
    that arrives without one must still be refused, not saved."""

    app = _select_ticket(_review_app())
    assert app.radio[0].value is None
    app.session_state["submitted_reviews"] = (
        ReviewSubmission(app.session_state["triage_database"], 7, analyst="alice"),
    )
    _select_ticket(app)
    _assert_clean(app, "submission without a disposition")
    assert "Choose a disposition before recording a review." in app.error[0].value
    review_tickets.record_review.assert_not_called()


def test_review_ticket_and_database_changes_isolate_drafts(app_workspace, review_tickets):
    app = _select_ticket(_review_app())
    first_key = app.radio[0].key
    app.radio[0].set_value("false_positive")
    _select_ticket(app)
    app.text_area[0].set_value("Ticket seven only")
    _select_ticket(app)
    _select_ticket(app, row=1)
    assert app.radio[0].key != first_key
    assert app.radio[0].value is None
    assert app.text_area[0].value == ""
    app.sidebar.text_input[0].set_value("other-review-database.db").run()
    _assert_clean(app, "database switch")
    assert not app.radio, "selection must reset when the database changes"
    _select_ticket(app, row=0)
    assert app.radio[0].key != first_key
    assert app.radio[0].value is None
    review_tickets.record_review.assert_not_called()


def test_review_filter_change_clears_selection(app_workspace, review_tickets):
    app = _select_ticket(_review_app())
    app.segmented_control(key="review_state").set_value("all").run()
    _assert_clean(app, "review filter change")
    assert not app.radio
    review_tickets.list_tickets.assert_called_with(review_state="all", limit=200)


def test_review_queue_row_changes_reset_table_identity(app_workspace, review_tickets):
    app = _select_ticket(_review_app())
    previous_table_key = app.dataframe[0].key
    review_tickets.list_tickets.return_value.reverse()
    app.run()
    _assert_clean(app, "reordered queue")
    assert app.dataframe[0].key != previous_table_key
    assert not app.radio


def test_review_submit_keeps_original_ticket_when_a_new_alert_arrives(
    app_workspace, review_tickets
):
    app = _select_ticket(_review_app())
    original_table = app.dataframe[0].key
    app.radio[0].set_value("false_positive")
    _select_ticket(app)
    app.pills[0].set_value("r2l")
    app.main.text_input[0].set_value("alice")
    app.text_area[0].set_value("Original ticket only")
    tickets = review_tickets.list_tickets.return_value
    tickets.insert(0, replace(tickets[0], id=9, event_id="new-alert"))

    app.button[-1].click().run()
    _assert_clean(app, "review submit with reordered queue")
    assert app.dataframe[0].key != original_table
    assert not app.radio
    assert app.get("toast")[0].value == "Review saved"
    review_tickets.record_review.assert_called_once_with(
        7,
        disposition="false_positive",
        corrected_class="r2l",
        analyst_notes="Original ticket only",
        reviewed_by="alice",
    )
    app.run()
    assert review_tickets.record_review.call_count == 1


@pytest.mark.parametrize("changed", ["database", "workspace", "missing_ticket", "write_error"])
def test_review_submit_explains_why_save_failed(app_workspace, review_tickets, caplog, changed):
    app = _select_ticket(_review_app())
    app.radio[0].set_value("confirmed_attack")
    _select_ticket(app)
    app.main.text_input[0].set_value("alice")
    if changed == "database":
        app.sidebar.text_input[0].set_value("other-review-database.db")
        message = "The review workspace or database changed"
    elif changed == "workspace":
        app.segmented_control[0].set_value("Triage")
        message = "The review workspace or database changed"
    elif changed == "missing_ticket":
        review_tickets.record_review.side_effect = KeyError("private-detail-do-not-display")
        message = "The selected ticket no longer exists"
    else:
        review_tickets.record_review.side_effect = sqlite3.OperationalError(
            "private-detail-do-not-display"
        )
        message = "Check the review database and try again"

    app.button[-1].click().run()
    _assert_clean(app, "review save rejected")
    assert f"Review not saved. {message}" in app.error[0].value
    assert "private-detail-do-not-display" not in app.error[0].value + caplog.text
    assert not app.get("toast")
    if changed in {"database", "workspace"}:
        review_tickets.record_review.assert_not_called()
    else:
        assert review_tickets.record_review.call_args.args == (7,)


def _stopped_once(function):
    """Its first call ends the run, as Streamlit does when a newer run has started."""

    stops = [StopException()]

    def stopped(*args, **kwargs):
        if stops:
            raise stops.pop()
        return function(*args, **kwargs)

    return stopped


def _drafted_review(analyst: str = "alice") -> AppTest:
    app = _select_ticket(_review_app())
    app.radio[0].set_value("confirmed_attack")
    _select_ticket(app)
    app.main.text_input[0].set_value(analyst)
    return app


@pytest.mark.parametrize("stopped", ["before the save", "after the save"])
def test_a_review_outlives_the_run_that_received_it(
    app_workspace, review_tickets, monkeypatch, stopped
):
    """C12: the review was taken out of session state first, so it died with that run."""

    from src.model_registry import ModelRegistry

    app = _drafted_review()
    if stopped == "before the save":
        monkeypatch.setattr(ModelRegistry, "state", _stopped_once(ModelRegistry.state))
    else:
        monkeypatch.setattr(st, "toast", _stopped_once(st.toast))
    app.button[-1].click().run()
    _assert_clean(app, "stopped run")
    assert not app.get("toast")
    assert review_tickets.record_review.call_count == (stopped == "after the save")

    app.run()
    _assert_clean(app, "next run")
    assert [toast.value for toast in app.get("toast")] == ["Review saved"]
    assert not app.error
    review_tickets.record_review.assert_called_once_with(
        7,
        disposition="confirmed_attack",
        corrected_class=None,
        analyst_notes="",
        reviewed_by="alice",
    )
    app.run()
    assert not app.get("toast"), "the result is shown once"
    review_tickets.record_review.assert_called_once()


@pytest.mark.parametrize("change", ["workspace", "database"])
def test_a_stored_review_is_confirmed_wherever_the_analyst_went(
    app_workspace, review_tickets, monkeypatch, change
):
    app = _drafted_review()
    monkeypatch.setattr(st, "toast", _stopped_once(st.toast))
    app.button[-1].click().run()
    if change == "workspace":
        app.segmented_control[0].set_value("Triage").run()
        assert app.header[0].value == "Connection triage"
    else:
        app.sidebar.text_input[0].set_value("other-review-database.db").run()
    _assert_clean(app, f"{change} changed after the save")
    assert [toast.value for toast in app.get("toast")] == ["Review saved"]
    assert not app.error, "it was saved, so nothing may say otherwise"
    review_tickets.record_review.assert_called_once()


def test_a_refused_review_is_explained_by_the_next_run(app_workspace, review_tickets):
    app = _drafted_review(analyst="  ")
    queue = review_tickets.summary.return_value
    review_tickets.summary.side_effect = [StopException(), queue, queue]
    app.button[-1].click().run()
    assert not app.error, "the run stopped before it could show the error"
    app.run()
    assert app.error[0].value == "Enter an analyst name before recording a review."
    app.run()
    assert not app.error, "the result is shown once"
    review_tickets.record_review.assert_not_called()


def test_a_result_counts_as_shown_only_once_its_run_has_finished(app_workspace, review_tickets):
    """A newer run can replace this one before the browser has drawn its message."""

    app = _drafted_review()
    queue = review_tickets.summary.return_value
    review_tickets.summary.side_effect = [StopException(), queue, queue]
    app.button[-1].click().run()
    for finished in (True, False):
        assert [toast.value for toast in app.get("toast")] == ["Review saved"]
        app.run()
        assert bool(app.get("toast")) is finished
    review_tickets.record_review.assert_called_once()


def test_a_double_click_stores_one_review(app_workspace, review_tickets, monkeypatch):
    """Under All the saved ticket stays listed, so the second click still finds its form."""

    now = [100.0]
    monkeypatch.setattr("src.review_submission.monotonic", lambda: now[0])
    app = _review_app()
    app.segmented_control(key="review_state").set_value("all").run()
    _select_ticket(app)
    app.radio[0].set_value("confirmed_attack")
    _select_ticket(app)
    app.main.text_input[0].set_value("alice")
    for _ in range(2):
        app.button[-1].click()
        _select_ticket(app)
        now[0] += 0.3
    review_tickets.record_review.assert_called_once()

    now[0] += 5
    app.button[-1].click()
    _select_ticket(app)
    assert review_tickets.record_review.call_count == 2, "a later press is another review"


ENTER_ANALYST = "Enter an analyst name before recording a review."


@pytest.mark.parametrize(
    "first, second, stored, saved, refused",
    [
        ("waiting", "complete", ["First", "Second"], "2 reviews saved", None),
        ("stored", "complete", ["Second"], "2 reviews saved", None),
        ("waiting", "incomplete", ["First"], "Review 1 of 2 saved", 2),
        ("stored", "incomplete", [], "Review 1 of 2 saved", 2),
        ("incomplete", "complete", ["Second"], "Review 2 of 2 saved", 1),
    ],
)
def test_another_review_does_not_replace_one_that_is_still_unanswered(
    app_workspace, review_tickets, first, second, stored, saved, refused
):
    """It used to take the first one's place, so the first was lost, or stored unreported."""

    app = _drafted_review(analyst="bob" if second == "complete" else " ")
    earlier = ReviewSubmission(
        app.session_state["triage_database"],
        7,
        "needs_investigation",
        None,
        " " if first == "incomplete" else "alice",
        "First",
    )
    if first == "stored":
        earlier.settle(lambda: None)  # the run that stored it was replaced before it could say so
    app.session_state["submitted_reviews"] = (earlier,)
    app.text_area[0].set_value("Second")
    app.button[-1].click()
    _select_ticket(app)
    _assert_clean(app, "second review")
    notes = [call.kwargs["analyst_notes"] for call in review_tickets.record_review.mock_calls]
    assert notes == stored, "each review once, in the order they were sent"
    assert [toast.value for toast in app.get("toast")] == [saved]
    errors = [error.value for error in app.error]
    assert errors == ([f"Review {refused} of 2 not saved. {ENTER_ANALYST}"] if refused else [])
    if second == "incomplete":
        assert app.text_area[0].value == "Second", "the refused draft is still in the form"
    app.run()
    assert not app.get("toast") and not app.error, "the results are shown once"
    assert review_tickets.record_review.call_count == len(stored)


def test_a_run_answers_only_for_the_reviews_it_has_shown(
    app_workspace, review_tickets, monkeypatch
):
    """The next press can arrive after a run has drawn its last element, but before it ends."""

    app = _drafted_review()
    late = ReviewSubmission(
        app.session_state["triage_database"], 7, "confirmed_attack", None, "bob"
    )
    draw = st.json

    def last_element(*args, **kwargs):
        draw(*args, **kwargs)
        st.session_state.submitted_reviews = (*st.session_state.submitted_reviews, late)

    monkeypatch.setattr(st, "json", last_element)
    app.button[-1].click()
    _select_ticket(app)
    assert [toast.value for toast in app.get("toast")] == ["Review saved"]
    monkeypatch.setattr(st, "json", draw)
    app.run()
    _assert_clean(app, "run after the late press")
    assert [toast.value for toast in app.get("toast")] == ["Review saved"]
    reviewers = [call.kwargs["reviewed_by"] for call in review_tickets.record_review.mock_calls]
    assert reviewers == ["alice", "bob"]


@pytest.mark.parametrize("earlier", ["waiting", "stored", "refused"])
@pytest.mark.parametrize("stop", ["dataset", "registry", "database"])
def test_a_stop_says_what_became_of_a_review_sent_meanwhile(
    app_workspace, tmp_path_factory, isolated_review_store, monkeypatch, stop, earlier
):
    from src.model_registry import ModelRegistry

    app = _run()
    review = ReviewSubmission("reviews.db", 7, disposition="confirmed_attack", analyst="alice")
    reason = "Enter an analyst name before recording a review."
    if earlier != "waiting":  # an earlier run had settled it, but could not say so
        review.settle(lambda: reason if earlier == "refused" else None)
    app.session_state["submitted_reviews"] = (review,)
    unusable = Mock(side_effect=sqlite3.DatabaseError("private-detail-do-not-display"))
    if stop == "dataset":
        _search_only(tmp_path_factory.mktemp("no-dataset"), monkeypatch)
    elif stop == "registry":
        monkeypatch.setattr(ModelRegistry, "state", unusable)
    else:
        monkeypatch.setattr("src.feedback.FeedbackStore", unusable)
    app.run()
    _assert_clean(app, f"{stop} stop")
    said = [error.value for error in app.error]
    toasts = [toast.value for toast in app.get("toast")]
    app.run()
    stopped = app.error[0].value  # the result is shown once; this is what is left
    assert len(app.error) == 1 and not app.get("toast")
    assert "not saved" not in stopped and "do-not-display" not in stopped
    before = {"waiting": "Review not saved. ", "stored": "", "refused": f"{reason}\n\n"}
    assert said == [before[earlier] + stopped]
    assert toasts == ["Review saved"] * (earlier == "stored")
    isolated_review_store.record_review.assert_not_called()


@pytest.mark.parametrize("stored", [False, True])
def test_an_interrupted_stop_still_says_what_became_of_the_review(
    app_workspace, isolated_review_store, monkeypatch, stored
):
    """The database fails once, and a newer run replaces the one that was about to say so."""

    app = _run()
    review = ReviewSubmission(
        app.session_state["triage_database"], 7, "confirmed_attack", None, "alice"
    )
    if stored:
        review.settle(lambda: None)
    app.session_state["submitted_reviews"] = (review,)
    store = isolated_review_store
    opened = Mock(
        side_effect=[sqlite3.DatabaseError("private-detail-do-not-display"), store, store]
    )
    monkeypatch.setattr("src.feedback.FeedbackStore", opened)
    monkeypatch.setattr(st, "error", _stopped_once(st.error))
    app.run()
    assert not app.error and not app.header

    app.run()
    _assert_clean(app, "the database opens again")
    assert app.header[0].value == "Connection triage"
    errors = [error.value for error in app.error]
    if stored:
        assert [toast.value for toast in app.get("toast")] == ["Review saved"] and not errors
    else:
        assert len(errors) == 1 and not app.get("toast")
        assert errors[0].startswith(
            "Review not saved. The review database could not be opened. Under **Review database**"
        )
    app.run()
    assert not app.error and not app.get("toast"), "the result is shown once"
    store.record_review.assert_not_called()


def test_a_deleted_ticket_closes_its_form_and_says_so(app_workspace, monkeypatch):
    """The real store, unlike the mock above, stops listing a ticket that was deleted."""

    store = FeedbackStore(app_workspace / "reviews.db")
    for number in (1, 2):
        store.log_analysis(
            SimpleNamespace(
                source_ip="192.0.2.7",
                predicted_class="dos",
                score=SimpleNamespace(
                    rf_confidence=0.9,
                    fused_confidence=0.8,
                    fused_anomaly=True,
                    alert_reason="both",
                ),
                raw_record={},
                evidence={"predicted_class": "dos"},
                ticket="Test-only incident ticket",
                model_version="test-model",
            ),
            event_id=f"event-{number}",
            source="test-only",
        )
    monkeypatch.setattr("src.feedback.FeedbackStore", lambda _path: store)
    app = _drafted_review()
    assert "Ticket #2" in _html(app)
    table = app.dataframe[0].key
    with closing(sqlite3.connect(store.path)) as connection:
        connection.execute("DELETE FROM tickets WHERE id = 2")
        connection.commit()
    app.session_state[table] = {"selection": {"rows": [0], "columns": [], "cells": []}}
    app.button[-1].click().run()
    _assert_clean(app, "review of a deleted ticket")
    assert app.error[0].value.startswith("Review not saved. The selected ticket no longer exists.")
    assert app.dataframe[0].key != table and not app.radio
    assert "No ticket selected" in _html(app)
    assert store.summary() == dict(total=1, reviewed=0, unreviewed=1, false_positives=0)


def test_model_controls_are_disabled_without_a_reviewed_cohort(
    app_workspace, isolated_review_store
):
    app = _run()
    app.segmented_control[0].set_value("Model").run()
    _assert_clean(app, "empty Model operations")
    assert app.slider(key="feedback_weight").value == 25.0
    assert app.slider(key="feedback_weight").disabled
    assert app.button(key="retrain_model").disabled
    html = " ".join(element.proto.body for element in app.get("html"))
    assert "No consensus-approved cohort yet" in html
    assert "not a re-evaluation of any retrained candidate" in html
    assert html.index("Cross-dataset transfer") < html.index("Cross-distribution")
    assert html.index("Cross-distribution") < html.index("Stratified hold-out")


def test_feedback_slider_value_is_passed_to_retraining(
    app_workspace, isolated_review_store, monkeypatch
):
    store = isolated_review_store
    store.review_snapshot.return_value = _consensus_rows(range(7, 12))
    store.get_ticket.side_effect = lambda i: SimpleNamespace(
        id=i, event_id=f"event-{i}", predicted_class="probe", corrected_class="normal"
    )
    store.list_tickets.return_value = [
        SimpleNamespace(id=7, event_id="event-7", predicted_class="probe", corrected_class="normal")
    ]
    report = RetrainingReport(
        model_version="test-retrain",
        trained_at="2026-10-07T00:00:00Z",
        feedback_examples=1,
        feedback_weight=12.5,
        feedback_predictions_changed=1,
        feedback_corrected_before=0,
        feedback_corrected_after=1,
        mean_corrected_probability_before=0.1,
        mean_corrected_probability_after=0.9,
        evaluation_rows=3,
        baseline_accuracy=0.7,
        updated_accuracy=0.6,
        baseline_macro_f1=0.5,
        updated_macro_f1=0.4,
        output_model="test-only.joblib",
    )
    from dataclasses import asdict
    from src.model_registry import ModelRegistry

    candidate = dict(
        id="a" * 32,
        created_at=report.trained_at,
        accepted=True,
        reasons=[],
        kind="feedback",
        parent_generation=0,
    )
    current = []

    def save(**kwargs):
        current.append(candidate)
        return candidate

    retrain = Mock(side_effect=save)
    monkeypatch.setattr(ModelRegistry, "create_candidate", retrain)
    monkeypatch.setattr(ModelRegistry, "candidates", lambda self: current)
    monkeypatch.setattr(ModelRegistry, "report", lambda self, _id: asdict(report))
    app = _run()
    app.segmented_control[0].set_value("Model").run()
    _assert_clean(app, "reviewed Model operations")
    assert not app.slider(key="feedback_weight").disabled
    html = " ".join(element.proto.body for element in app.get("html"))
    assert "#7" in html and "event-7" in html
    assert store.get_ticket.call_count == 5
    app.slider(key="feedback_weight").set_value(12.5).run()
    assert not retrain.called, "adjusting the slider must not start a retraining run"
    app.button(key="retrain_model").click().run()
    _assert_clean(app, "mocked retraining")
    retrain.assert_called_once()
    assert retrain.call_args.kwargs["feedback_weight"] == 12.5
    assert app.session_state.last_retrain_report["feedback_weight"] == 12.5
    assert app.button(key="promote_candidate").disabled
    assert any("active model unchanged" in status.label for status in app.status)


def test_retrained_model_warning_remains_visible(
    app_workspace, isolated_review_store, retrained_artifact_present
):
    app = _run()
    app.sidebar.segmented_control[0].set_value("Retrained").run()
    app.segmented_control[0].set_value("Model").run()
    _assert_clean(app, "active Retrained Model operations")
    assert any(
        "Candidate training leaves the selected artifact unchanged" in warning.value
        for warning in app.warning
    )


@pytest.mark.parametrize("count", [1, 4, 5])
def test_cohort_minimum_is_reflected_in_model_action(app_workspace, isolated_review_store, count):
    isolated_review_store.review_snapshot.return_value = _consensus_rows(range(count))
    app = _run()
    app.segmented_control[0].set_value("Model").run()
    _assert_clean(app, "cohort policy")
    assert app.button(key="retrain_model").disabled is (count < 5)


def _queue_panel(app: AppTest):
    # AppTest lists an expander that has an icon under ``status``.
    return next(block for block in (*app.expander, *app.status) if block.label == "Queue health")


def _open_queue_panel(app: AppTest):
    """Open the panel as the browser does: its keyed state becomes True for the next run."""

    app.session_state["queue_health"] = True
    app.run()
    _assert_clean(app, "open queue health")
    return _queue_panel(app)


def test_closed_queue_panel_never_reads_the_store(
    app_workspace, isolated_review_store, monkeypatch
):
    reader = Mock(return_value=queue_health.compute_queue_health((), (), now=QUEUE_NOW))
    monkeypatch.setattr("src.queue_health.read_queue_health", reader)
    app = _run()
    app.segmented_control[0].set_value("Model").run()
    app.run()
    _assert_clean(app, "closed queue health")
    closed = _queue_panel(app)
    assert not closed.get("html") and not closed.caption, "a closed panel renders nothing"
    reader.assert_not_called()

    panel = _open_queue_panel(app)
    reader.assert_called_once()
    assert "No unreviewed tickets." in [caption.value for caption in panel.caption]


def test_queue_health_panel_reads_the_selected_database(app_workspace, monkeypatch):
    database = app_workspace / "queue.db"
    FeedbackStore(database)

    def stamp(**delta) -> str:
        return (QUEUE_NOW - timedelta(**delta)).isoformat()

    with closing(sqlite3.connect(database)) as connection:
        for ticket_id, created_at, family, reason in (
            (1, stamp(hours=2), "dos", "both"),
            (2, stamp(days=3), "dos", "both"),
            (3, stamp(minutes=5), "probe", "random_forest"),
            (4, stamp(hours=6), "r2l", "isolation_forest"),
        ):
            connection.execute(
                """
                INSERT INTO tickets (
                    id, event_id, observed_at, created_at, source, source_ip,
                    predicted_class, rf_confidence, fused_confidence, alert_reason,
                    raw_record_json, evidence_json, ticket_text, model_version
                ) VALUES (?, ?, ?, ?, 'test-only', '192.0.2.7', ?, 0.9, 0.9, ?, '{}', '{}',
                          'Test-only ticket', 'test-model')
                """,
                (ticket_id, f"event-{ticket_id}", created_at, created_at, family, reason),
            )
        connection.execute(
            "INSERT INTO reviews (ticket_id, disposition, reviewed_by, created_at) "
            "VALUES (4, 'needs_investigation', 'test-analyst', ?)",
            (stamp(hours=5),),
        )
        connection.commit()
    read = queue_health.read_queue_health
    monkeypatch.setattr(
        "src.queue_health.read_queue_health", lambda path: read(path, now=QUEUE_NOW)
    )

    app = _run()
    app.sidebar.text_input[0].set_value(str(database)).run()
    app.segmented_control[0].set_value("Model").run()
    _assert_clean(app, "queue health")
    panel = _open_queue_panel(app)
    tiles = " ".join(element.proto.body for element in panel.get("html"))
    # Unreviewed ages 300, 7200 and 259200 seconds; one review an hour after its ticket.
    assert "oldest 3d 00h" in tiles
    assert ">2h 00m<" in tiles
    assert "median wait; 90th percentile 1h 00m" in tiles
    assert "latest disposition; oldest 6h 00m" in tiles
    assert panel.dataframe[0].value.to_dict("records") == [
        {
            "Predicted class": "dos",
            "Alert reason": "both",
            "Unreviewed": 2,
            "Median age": "2h 00m",
            "Oldest": "3d 00h",
        },
        {
            "Predicted class": "probe",
            "Alert reason": "random_forest",
            "Unreviewed": 1,
            "Median age": "5m 00s",
            "Oldest": "5m 00s",
        },
    ]
    assert any("at 2026-12-04T18:00:00+00:00" in caption.value for caption in panel.caption)


@pytest.mark.parametrize(
    "error, shown",
    [
        (None, "No unreviewed tickets."),
        (FileNotFoundError("absent"), "No review database yet"),
        (sqlite3.OperationalError("secret-detail"), "Queue health could not be read"),
    ],
)
def test_queue_health_panel_states_are_contained(
    app_workspace, isolated_review_store, monkeypatch, caplog, error, shown
):
    if error is not None:
        monkeypatch.setattr("src.queue_health.read_queue_health", Mock(side_effect=error))
    app = _run()
    app.segmented_control[0].set_value("Model").run()
    _assert_clean(app, "queue health state")
    panel = _open_queue_panel(app)
    messages = [element.value for element in (*panel.caption, *panel.warning)]
    assert any(shown in message for message in messages)
    assert not panel.dataframe
    assert "secret-detail" not in " ".join(messages) + caplog.text


def test_queue_health_panel_counts_tickets_it_cannot_time(
    app_workspace, isolated_review_store, monkeypatch
):
    health = queue_health.compute_queue_health(
        [
            (1, "not a time", "dos", "both"),
            (2, (QUEUE_NOW - timedelta(minutes=1)).isoformat(), "dos", "both"),
        ],
        [],
        now=QUEUE_NOW,
    )
    monkeypatch.setattr("src.queue_health.read_queue_health", Mock(return_value=health))
    app = _run()
    app.segmented_control[0].set_value("Model").run()
    _assert_clean(app, "untimed queue health")
    panel = _open_queue_panel(app)
    assert any("out of order: 1 unreviewed." in caption.value for caption in panel.caption)
    assert panel.dataframe[0].value.to_dict("records") == [
        {
            "Predicted class": "dos",
            "Alert reason": "both",
            "Unreviewed": 2,
            "Median age": "1m 00s",
            "Oldest": "1m 00s",
        }
    ]


@pytest.fixture
def candidate_view(app_workspace, isolated_review_store, monkeypatch):
    from src.model_registry import ModelRegistry

    state = dict(active=None, previous=None, generation=0)
    candidate = dict(
        id="a" * 32,
        kind="feedback",
        created_at="2026-10-09T00:00:00Z",
        accepted=True,
        reasons=[],
        parent_generation=0,
    )
    report = dict(
        model_version="synthetic-candidate",
        feedback_examples=5,
        feedback_corrected_before=5,
        feedback_corrected_after=5,
        baseline_macro_f1=1.0,
        updated_macro_f1=1.0,
        feedback_weight=25,
        feedback_governance=dict(
            version=2,
            policy=dict(
                minimum_reviewers=2, family_mass_fraction=0.05, reviewer_budget_fraction=0.5
            ),
            cohort=dict(snapshot_sha256=build_cohort([]).snapshot_sha256),
            weights=dict(
                family_rows=dict.fromkeys(("normal", "dos", "probe", "r2l", "u2r"), 12),
                families=dict(
                    dos=dict(effective_weight=0.1263, total_weight=0.6316, budget=0.6316)
                ),
            ),
        ),
    )

    def promote(_id, **kwargs):
        state.update(active=candidate["id"], generation=1)

    promotion = Mock(side_effect=promote)
    rollback = Mock(
        side_effect=lambda **kwargs: state.update(
            active=None, previous=candidate["id"], generation=2
        )
    )
    monkeypatch.setattr(ModelRegistry, "state", lambda self: state.copy())
    monkeypatch.setattr(ModelRegistry, "active_path", lambda self: None)
    monkeypatch.setattr(ModelRegistry, "candidates", lambda self: [candidate])
    monkeypatch.setattr(ModelRegistry, "report", lambda self, _id: report)
    monkeypatch.setattr(ModelRegistry, "history", lambda self: [])
    monkeypatch.setattr(ModelRegistry, "promote", promotion)
    monkeypatch.setattr(ModelRegistry, "rollback", rollback)
    return SimpleNamespace(
        state=state, candidate=candidate, promotion=promotion, rollback=rollback, report=report
    )


def _candidate_app():
    app = _run()
    app.segmented_control[0].set_value("Model").run()
    _assert_clean(app, "candidate controls")
    return app


def test_candidate_weight_caption_states_each_class_budget(candidate_view):
    app = _candidate_app()
    assert any(
        "Effective per-row weight by class: DOS 0.1263 (0.63 of a 0.63 budget)." in caption.value
        for caption in app.caption
    )
    assert not any(
        "predates the current feedback policy" in warning.value for warning in app.warning
    )


def test_candidate_tiles_follow_the_selection_not_the_latest_record(candidate_view, monkeypatch):
    """C9: an older record chosen in Candidate selection must not be headed LATEST."""

    from src.model_registry import ModelRegistry

    older = dict(candidate_view.candidate, id="b" * 32, created_at="2026-10-08T00:00:00Z")
    reports = {
        candidate_view.candidate["id"]: candidate_view.report,
        older["id"]: dict(candidate_view.report, model_version="older-version-0001"),
    }
    monkeypatch.setattr(ModelRegistry, "candidates", lambda self: [candidate_view.candidate, older])
    monkeypatch.setattr(ModelRegistry, "report", lambda self, candidate_id: reports[candidate_id])
    app = _candidate_app()
    assert "SELECTED CANDIDATE" in _html(app) and "LATEST CANDIDATE" not in _html(app)
    app.selectbox(key="candidate_selection").select(older["id"]).run()
    _assert_clean(app, "older candidate selected")
    assert "SELECTED CANDIDATE" in _html(app)
    assert "version-0001" in _html(app)  # the VERSION tile shows the last 12 characters
    assert "ic-candidate" not in _html(app)  # not the newer "synthetic-candidate"


def test_failed_training_can_retry_and_report_a_rejected_candidate_without_selecting_it(
    candidate_view, isolated_review_store, monkeypatch
):
    from src.model_registry import ModelRegistry

    isolated_review_store.review_snapshot.return_value = _consensus_rows(range(5))
    saved = dict(candidate_view.candidate, id="b" * 32, accepted=False, reasons=["macro_f1"])
    candidates = [candidate_view.candidate]
    monkeypatch.setattr(ModelRegistry, "candidates", lambda self: candidates)
    create = Mock(side_effect=[RuntimeError("private path"), saved])
    monkeypatch.setattr(ModelRegistry, "create_candidate", create)
    app = _candidate_app()
    app.button(key="retrain_model").click().run()
    assert "could not complete" in app.error[0].value
    assert "private path" not in app.error[0].value
    assert not app.button(key="retrain_model").disabled

    # Stop between registration and the receipt. The next run must use the actual
    # return value, not the selected candidate or the first record in the registry.
    monkeypatch.setattr(st, "rerun", _stopped_once(st.rerun))
    app.button(key="retrain_model").click().run()
    candidates.append(saved)
    app.run()
    _assert_clean(app, "saved, rejected candidate")
    assert not app.error
    assert f"Saved candidate: {saved['id']} | Rejected" in [c.value for c in app.caption]
    assert app.selectbox(key="candidate_selection").value == candidate_view.candidate["id"]
    assert create.call_count == 2
    candidate_view.promotion.assert_not_called()
    candidate_view.rollback.assert_not_called()


@pytest.mark.parametrize("saved", [True, False])
def test_training_receipt_survives_database_and_generation_change(
    saved, candidate_view, isolated_review_store, monkeypatch
):
    from src.model_registry import ModelRegistry

    isolated_review_store.review_snapshot.return_value = _consensus_rows(range(5))
    train = Mock(return_value=candidate_view.candidate)
    if not saved:
        train.side_effect = GovernanceError(GovernanceReason.ACTIVE_MODEL_CHANGED, "private detail")
    monkeypatch.setattr(ModelRegistry, "create_candidate", train)
    app = _candidate_app()
    original = app.sidebar.text_input[0].value
    monkeypatch.setattr(st, "rerun", _stopped_once(st.rerun))
    app.button(key="retrain_model").click().run()
    candidate_view.state.update(generation=1)
    app.sidebar.text_input[0].set_value("new.db").run()
    _assert_clean(app, "interrupted training after context change")
    assert f"Training review database: {Path(original).resolve()}" in [t.value for t in app.text]
    if saved:
        assert any(
            s.label == "Candidate saved; model selection changed separately" for s in app.status
        )
        assert any(candidate_view.candidate["id"] in c.value for c in app.caption)
    else:
        assert "The active model changed during training" in app.error[0].value
        assert "private detail" not in app.error[0].value
    app.sidebar.text_input[0].set_value(original).run()
    assert not any(t.value.startswith("Training review database:") for t in app.text)
    assert not any(c.value.startswith("Saved candidate:") for c in app.caption)
    assert not app.error
    train.assert_called_once()


def _plan(report):
    return report["feedback_governance"]["weights"]


def _dos(report):
    return _plan(report)["families"]["dos"]


@pytest.mark.parametrize(
    "tamper",
    [
        lambda report: report["feedback_governance"].update(weights=None),
        lambda report: report["feedback_governance"].update(weights=[]),
        lambda report: _plan(report).clear(),
        lambda report: _plan(report).update(families=None),
        lambda report: _plan(report).update(families={}),
        lambda report: _plan(report)["families"].update(dos=None),
        lambda report: _dos(report).update(effective_weight="0.1"),
        lambda report: _dos(report).update(effective_weight=float("nan")),
        lambda report: _dos(report).update(effective_weight=True),
        lambda report: _dos(report).update(budget=10**400),
        lambda report: report["feedback_governance"].update(
            weights=dict(effective_weight=1, total_weight=5, total_cap=10)
        ),
        # Inputs that promotion recomputes from: rows for exactly the five classes and the
        # requested weight.
        lambda report: _plan(report).pop("family_rows"),
        lambda report: _plan(report)["family_rows"].pop("u2r"),
        lambda report: _plan(report)["family_rows"].update(unknown=12),
        lambda report: _plan(report)["family_rows"].update(dos=-1),
        lambda report: _plan(report)["family_rows"].update(dos=True),
        lambda report: _plan(report)["family_rows"].update(dos=12.0),
        lambda report: _plan(report)["family_rows"].update(dos=10**400),
        lambda report: _plan(report)["family_rows"].update(dos=0),
        lambda report: _plan(report)["families"].update(unknown=dict(_dos(report))),
        lambda report: report.pop("feedback_weight"),
        lambda report: report.update(feedback_weight=0),
        lambda report: report.update(feedback_weight=61),
        lambda report: report.update(feedback_weight="25"),
        lambda report: report.update(feedback_weight=10**400),
    ],
)
def test_malformed_current_weight_plan_is_flagged_and_not_promotable(candidate_view, tamper):
    tamper(candidate_view.report)
    app = _candidate_app()
    assert any(
        "weight plan or cohort record is missing or invalid" in warning.value
        for warning in app.warning
    )
    assert not any("per-row weight" in caption.value for caption in app.caption)
    app.text_input(key="model_operator").set_value("alice").run()
    app.checkbox[0].check().run()
    assert app.button(key="promote_candidate").disabled
    candidate_view.promotion.assert_not_called()


@pytest.mark.parametrize("record", [None, [], "version 2"])
def test_malformed_governance_record_is_treated_as_old_policy(candidate_view, record):
    candidate_view.report["feedback_governance"] = record
    app = _candidate_app()
    assert any("predates the current feedback policy" in warning.value for warning in app.warning)
    app.text_input(key="model_operator").set_value("alice").run()
    app.checkbox[0].check().run()
    assert app.button(key="promote_candidate").disabled


def test_missing_cohort_record_is_flagged_and_not_promotable(candidate_view):
    candidate_view.report["feedback_governance"]["cohort"] = None
    app = _candidate_app()
    assert any("cohort record is missing or invalid" in warning.value for warning in app.warning)
    app.text_input(key="model_operator").set_value("alice").run()
    app.checkbox[0].check().run()
    assert app.button(key="promote_candidate").disabled


@pytest.mark.parametrize("failure", [ValueError, OSError, KeyError])
def test_candidate_integrity_failure_stops_before_selection_controls(
    candidate_view, monkeypatch, failure
):
    """A candidate bundle that fails its integrity check offers no promote or rollback."""

    from src.model_registry import ModelRegistry

    def tampered(self, _id):
        raise failure("bundle-detail-do-not-display")

    monkeypatch.setattr(ModelRegistry, "report", tampered)
    app = _candidate_app()
    errors = [error.value for error in app.error]
    assert "Candidate bundle integrity check failed. No model selection was changed." in errors
    assert not any("bundle-detail-do-not-display" in error for error in errors)
    assert not any(button.key in {"promote_candidate", "rollback_model"} for button in app.button)
    assert "SELECTED CANDIDATE" not in _html(app)
    candidate_view.promotion.assert_not_called()
    candidate_view.rollback.assert_not_called()


def test_version_one_candidate_report_still_renders_with_policy_warning(candidate_view):
    candidate_view.report["feedback_governance"].update(
        version=1,
        policy=dict(minimum_reviewers=2, total_weight_fraction=0.1, reviewer_weight_fraction=0.05),
        weights=dict(effective_weight=1, total_weight=5, total_cap=10),
    )
    app = _candidate_app()
    assert any("total 5.00 / 10.00 budget" in caption.value for caption in app.caption)
    assert any("predates the current feedback policy" in warning.value for warning in app.warning)
    app.text_input(key="model_operator").set_value("alice").run()
    app.checkbox[0].check().run()
    assert app.button(key="promote_candidate").disabled


def test_promotion_requires_operator_confirmation_and_resets_after_change(candidate_view):
    app = _candidate_app()
    assert app.button(key="promote_candidate").disabled
    app.checkbox[0].check().run()
    assert app.button(key="promote_candidate").disabled
    app.text_input(key="model_operator").set_value("alice").run()
    assert not app.button(key="promote_candidate").disabled
    app.button(key="promote_candidate").click().run()
    _assert_clean(app, "promoted candidate")
    candidate_view.promotion.assert_called_once_with("a" * 32, expected_generation=0, actor="alice")
    assert not app.checkbox[0].value
    assert app.button(key="promote_candidate").disabled
    app.checkbox[0].check().run()
    assert not app.button(key="rollback_model").disabled
    app.button(key="rollback_model").click().run()
    _assert_clean(app, "rolled-back candidate")
    candidate_view.rollback.assert_called_once_with(expected_generation=1, actor="alice")


@pytest.mark.parametrize("reason", ["rejected", "stale", "old_policy", "changed_review"])
def test_candidate_cannot_be_promoted_from_unready_ui(candidate_view, reason):
    if reason == "rejected":
        candidate_view.candidate.update(
            accepted=False, reasons=["regressed_accuracy", "active_regressed_recall_dos"]
        )
        candidate_view.report.update(baseline_macro_f1=0.51, updated_macro_f1=0.515)
    elif reason == "stale":
        candidate_view.state["generation"] = 1
    elif reason == "old_policy":
        candidate_view.report.pop("feedback_governance")
    else:
        candidate_view.report["feedback_governance"]["cohort"]["snapshot_sha256"] = "changed"
    app = _candidate_app()
    app.text_input(key="model_operator").set_value("alice").run()
    app.checkbox[0].check().run()
    assert app.button(key="promote_candidate").disabled
    candidate_view.promotion.assert_not_called()
    if reason == "rejected":
        assert app.warning[0].value == "Rejected: regressed_accuracy, active_regressed_recall_dos"
        tiles = next(
            element.proto.body for element in app.get("html") if "MACRO F1" in element.proto.body
        )
        macro_tile = tiles.split("MACRO F1</div>", 1)[1]
        assert f'style="color:{ui.TOKENS["status-warn"]}">51.50%</div>' in macro_tile
        assert "+0.50 pp vs baseline" in macro_tile


@pytest.mark.parametrize(
    "reason, message",
    [
        (None, "Model selection could not change"),
        (GovernanceReason.STALE_SELECTION, "The model selection changed"),
        (
            GovernanceReason.STALE_CANDIDATE_REFERENCE,
            "This candidate was evaluated against an earlier selection",
        ),
        (GovernanceReason.REGISTRY_NOT_INITIALIZED, "No candidate registry exists yet"),
    ],
)
def test_selection_failure_does_not_expose_exception_payload(
    candidate_view, caplog, reason, message
):
    payload = "Stale model selection: secret-token=do-not-display"
    candidate_view.promotion.side_effect = (
        GovernanceError(reason, payload) if reason else ValueError(payload)
    )
    app = _candidate_app()
    app.text_input(key="model_operator").set_value("alice").run()
    app.checkbox[0].check().run()
    app.button(key="promote_candidate").click().run()
    _assert_clean(app, "failed promotion")
    assert message in app.error[0].value
    if reason:
        assert reason.value in app.error[0].value
    assert (
        f"model_selection_failed reason={reason.value if reason else 'unexpected'}" in caplog.text
    )
    assert "do-not-display" not in app.error[0].value + caplog.text
    assert candidate_view.state["generation"] == 0


@pytest.mark.parametrize(
    "reason, message",
    [
        (None, "Candidate training could not complete"),
        (GovernanceReason.REVIEWS_CHANGED, "Review decisions changed"),
        (GovernanceReason.ACTIVE_MODEL_CHANGED, "The active model changed during training"),
        (GovernanceReason.DATASET_CHANGED, "The dataset changed during training or evaluation"),
    ],
)
def test_failed_candidate_fit_is_safe_and_does_not_clear_active_model(
    app_workspace, isolated_review_store, monkeypatch, caplog, reason, message
):
    from src.model_registry import ModelRegistry

    isolated_review_store.review_snapshot.return_value = _consensus_rows(range(5))
    payload = "Review decisions changed: private-payload=do-not-display"
    fit = Mock(side_effect=GovernanceError(reason, payload) if reason else ValueError(payload))
    monkeypatch.setattr(ModelRegistry, "create_candidate", fit)
    app = _candidate_app()
    app.button(key="retrain_model").click().run()
    _assert_clean(app, "failed candidate fit")
    assert (
        next(status for status in app.status if status.label == "Candidate training failed").state
        == "error"
    )
    assert "do-not-display" not in app.error[0].value + caplog.text
    assert message in app.error[0].value
    if reason:
        assert reason.value in app.error[0].value
    assert f"candidate_failed reason={reason.value if reason else 'unexpected'}" in caplog.text
    assert app.session_state.last_retrain_report is None


def _consensus_rows(tickets, reviewers=("alice", "bob")):
    return [
        dict(
            ticket_id=i,
            event_id=f"event-{i}",
            raw_record={},
            corrected_class="normal",
            reviewed_by=name,
            disposition="false_positive",
            review_id=i * 10 + n,
        )
        for i in tickets
        for n, name in enumerate(reviewers, 1)
    ]


def test_single_label_corrections_are_not_consensus(app_workspace, isolated_review_store):
    isolated_review_store.review_snapshot.return_value = _consensus_rows(range(5), ("alice",))
    app = _candidate_app()
    assert app.button(key="retrain_model").disabled
    assert any("5 awaiting agreement" in caption.value for caption in app.caption)


def test_conflicted_ticket_is_visible_but_not_in_training(app_workspace, isolated_review_store):
    reviews = _consensus_rows(range(5))
    reviews[0]["corrected_class"] = "dos"
    isolated_review_store.review_snapshot.return_value = reviews
    app = _candidate_app()
    assert app.button(key="retrain_model").disabled
    assert any("1 conflicting" in caption.value for caption in app.caption)


# Note on coverage. ``AppTest`` execs the script rather than importing it as a module, so
# ``streamlit_app`` never appears in ``sys.modules`` and cannot be asserted on from here.
#
# An earlier version of this comment claimed the ``--cov-fail-under`` floor guarded
# against the app dropping out of the measured set. That was asserted, not tested, and it
# was wrong: with ``--cov=streamlit_app`` an unimported app is omitted from the report
# entirely, so the floor was computed over a smaller denominator and the build passed at
# 72.06% while the application was completely unmeasured.
#
# The actual guard is ``[tool.coverage.run] source`` in pyproject.toml, which keeps
# never-executed files in the denominator at 0%. Verified by deleting this file from a
# run: the total drops from 72.31% to 64.86% and pytest exits 1.
