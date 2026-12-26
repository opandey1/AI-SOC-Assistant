"""Real feedback-training regressions on temporary synthetic NSL-KDD records."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest
from sklearn.metrics import accuracy_score, f1_score

from src import train
from src.feedback import FeedbackStore
from src.governance_errors import GovernanceError, GovernanceReason
from src.ingest import LABEL_MAP, MODEL_INPUT_COLUMNS, NSL_KDD_COLUMNS, load_nsl_kdd
from src.model_store import load_model_artifact, runtime_from_artifact
from src.preprocess import preprocess_dataset, transform_connections
from src.retrain import (
    _class_probability,
    _code_provenance,
    build_parser,
    file_digest,
    main,
    retrain_from_feedback,
    save_report,
)
from src.runtime import ConnectionAnalysis, analyze_raw_connection
from src.train import ConnectionScore

ROOT = Path(__file__).resolve().parents[1]
FAMILIES = ("normal", "dos", "probe", "r2l", "u2r")
ATTACK_LABELS = ("normal", "neptune", "satan", "guess_passwd", "buffer_overflow")


def _record(family: str, index: int = 0) -> dict:
    record = dict.fromkeys(MODEL_INPUT_COLUMNS, 0)
    record.update(protocol_type="tcp", service="http", flag="SF", src_bytes=1000, dst_bytes=2000)
    changes = {
        "normal": {},
        "dos": dict(service="private", flag="S0", duration=100, count=200, serror_rate=1),
        "probe": dict(service="ftp", flag="REJ", duration=10, count=50, diff_srv_rate=1),
        "r2l": dict(service="ftp_data", duration=20, num_failed_logins=5, logged_in=1),
        "u2r": dict(duration=30, root_shell=1, num_shells=5, hot=10),
    }
    if family != "normal":
        record.update(src_bytes=0, dst_bytes=0)
    record.update(changes[family])
    record["duration"] += index % 2
    return record


@dataclass(frozen=True)
class TrainingWorkspace:
    root: Path
    store: FeedbackStore

    @property
    def output(self) -> Path:
        return self.root / "models" / "soc_model.joblib"

    @property
    def train_path(self) -> Path:
        return self.root / "data" / "KDDTrain+.txt"

    @property
    def test_path(self) -> Path:
        return self.root / "data" / "KDDTest+.txt"

    def retrain(self, **overrides):
        options = dict(
            database_path=self.store.path,
            output_model=self.output,
            train_path=self.train_path,
            test_path=self.test_path,
            minimum_feedback_examples=1,
        )
        return retrain_from_feedback(**(options | overrides))

    def ticket(self, family="dos", index=0, *, record=None) -> int:
        label = LABEL_MAP[family]
        analysis = ConnectionAnalysis(
            source_ip="192.0.2.10",
            raw_record=_record(family, index) if record is None else record,
            processed_record={},
            score=ConnectionScore(label, 0.9, 0.9, -0.1, 0.8, True, True, True, 0.86, "both"),
            evidence={"predicted_class": family},
            ticket="Synthetic historical incident fixture, not captured traffic.",
            model_version="synthetic-historical-model",
        )
        return self.store.log_analysis(
            analysis, event_id=f"fixture-{family}-{index}", source="retrain-test"
        ).id

    def review(self, ticket_id, corrected_class="normal", disposition="false_positive"):
        return self.store.record_review(
            ticket_id,
            disposition=disposition,
            corrected_class=corrected_class,
            reviewed_by="synthetic-test-analyst",
        )

    def consensus(self, ticket_id, corrected_class="dos"):
        self.review(ticket_id, corrected_class)
        self.store.record_review(
            ticket_id,
            disposition="false_positive",
            corrected_class=corrected_class,
            reviewed_by="second-test-analyst",
        )


@pytest.fixture
def workspace(tmp_path, monkeypatch) -> TrainingWorkspace:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SOC_ENABLE_THREAT_INTEL", "false")
    monkeypatch.setenv("SOC_LLM_PROVIDER", "template")
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    for filename, counts in (
        ("KDDTrain+.txt", (12, 10, 8, 6, 4)),
        ("KDDTest+.txt", (2, 2, 2, 2, 2)),
    ):
        rows = []
        for family, label, count in zip(FAMILIES, ATTACK_LABELS, counts):
            for index in range(count):
                rows.append({**_record(family, index), "label": label, "difficulty": 20})
        pd.DataFrame(rows, columns=NSL_KDD_COLUMNS).to_csv(
            data_dir / filename, header=False, index=False
        )
    return TrainingWorkspace(tmp_path, FeedbackStore(tmp_path / "state" / "feedback.db"))


@pytest.mark.parametrize("balanced", [False, True], ids=["unbalanced", "oversampled"])
def test_real_retraining_weights_latest_reviews_and_round_trips(workspace, monkeypatch, balanced):
    first = workspace.ticket(index=0)
    workspace.review(first, "u2r")
    workspace.review(first, "normal")
    second = workspace.ticket(index=1)
    workspace.review(second)
    withdrawn = workspace.ticket("probe")
    workspace.review(withdrawn)
    workspace.review(withdrawn, None, "needs_investigation")
    confirmed = workspace.ticket("r2l")
    workspace.review(confirmed, "normal", "confirmed_attack")
    workspace.ticket("u2r")
    summary_before = workspace.store.summary()
    source_bytes = (workspace.train_path.read_bytes(), workspace.test_path.read_bytes())
    rf_calls, iso_calls, scores = [], [], []
    real_rf, real_iso, real_score = (
        train.train_random_forest,
        train.train_isolation_forest,
        train.score_models,
    )

    def observe_rf(data, **kwargs):
        model = real_rf(data, **kwargs)
        rf_calls.append((data, kwargs.get("sample_weight"), model))
        return model

    def observe_iso(data, **kwargs):
        model = real_iso(data, **kwargs)
        iso_calls.append(model)
        return model

    def observe_score(*args, **kwargs):
        models = real_score(*args, **kwargs)
        scores.append(models)
        return models

    monkeypatch.setattr(train, "train_random_forest", observe_rf)
    monkeypatch.setattr(train, "train_isolation_forest", observe_iso)
    monkeypatch.setattr(train, "score_models", observe_score)
    report = workspace.retrain(feedback_weight=25.0, isolation_threshold=0.6, use_smote=balanced)
    assert len(rf_calls) == 2 and len(iso_calls) == 1 and len(scores) == 2
    data, baseline_weights, baseline = rf_calls[0]
    updated_data, weights, updated = rf_calls[1]
    assert baseline_weights is None
    assert data.balancing_applied is balanced
    assert len(data.x_train_balanced) == (60 if balanced else 40)
    examples = workspace.store.feedback_examples()
    assert [example.ticket_id for example in examples] == [first, second]
    _, feedback_x = transform_connections(pd.DataFrame([e.raw_record for e in examples]), data)
    np.testing.assert_allclose(updated_data.x_train_balanced[:-2], data.x_train_balanced)
    np.testing.assert_allclose(updated_data.x_train_balanced[-2:], feedback_x)
    np.testing.assert_array_equal(updated_data.y_train_balanced[:-2], data.y_train_balanced)
    np.testing.assert_array_equal(updated_data.y_train_balanced[-2:], [0, 0])
    np.testing.assert_array_equal(weights[:-2], np.ones(len(data.x_train_balanced)))
    np.testing.assert_array_equal(weights[-2:], [25.0, 25.0])
    assert updated_data.encoder is data.encoder and updated_data.scaler is data.scaler
    independent = preprocess_dataset(
        load_nsl_kdd(workspace.train_path, workspace.test_path), use_smote=balanced
    )
    assert data.feature_names == independent.feature_names
    np.testing.assert_allclose(data.scaler.mean_, independent.scaler.mean_)
    np.testing.assert_allclose(data.scaler.var_, independent.scaler.var_)
    for actual, expected in zip(data.encoder.categories_, independent.encoder.categories_):
        np.testing.assert_array_equal(actual, expected)
    assert scores[0].isolation_forest is scores[1].isolation_forest is iso_calls[0]
    assert scores[0].isolation_calibration is scores[1].isolation_calibration
    assert report.feedback_examples == 2
    assert report.feedback_corrected_before == 0
    assert report.feedback_corrected_after == report.feedback_predictions_changed == 2
    before_probability = baseline.predict_proba(feedback_x)[:, list(baseline.classes_).index(0)]
    after_probability = updated.predict_proba(feedback_x)[:, list(updated.classes_).index(0)]
    assert report.mean_corrected_probability_before == pytest.approx(before_probability.mean())
    assert report.mean_corrected_probability_after == pytest.approx(after_probability.mean())
    assert report.mean_corrected_probability_after > report.mean_corrected_probability_before
    # Deliberately wrong reviews help their own rows while harming the test-set labels.
    assert report.updated_accuracy < report.baseline_accuracy
    assert report.updated_macro_f1 < report.baseline_macro_f1
    for prefix, models in (("baseline", scores[0]), ("updated", scores[1])):
        assert getattr(report, f"{prefix}_accuracy") == pytest.approx(
            accuracy_score(data.y_test, models.rf_predictions)
        )
        assert getattr(report, f"{prefix}_macro_f1") == pytest.approx(
            f1_score(data.y_test, models.rf_predictions, average="macro", zero_division=0)
        )
    assert report.evaluation_rows == 10
    assert report.output_model == str(workspace.output.resolve())
    loaded = load_model_artifact(workspace.output)
    assert loaded.model_version == report.model_version
    assert loaded.metadata == dict(
        trained_at=report.trained_at,
        feedback_examples=2,
        feedback_ticket_ids=[first, second],
        feedback_weight=25.0,
        random_forest_updated=True,
        isolation_forest_updated=False,
        provenance=report.provenance,
        feedback_governance={},
    )
    assert loaded.feature_names == data.feature_names
    assert loaded.isolation_threshold == 0.6
    assert loaded.isolation_calibration == scores[0].isolation_calibration
    np.testing.assert_allclose(loaded.scaler.mean_, data.scaler.mean_)
    np.testing.assert_array_equal(
        loaded.random_forest.predict(feedback_x), updated.predict(feedback_x)
    )
    np.testing.assert_allclose(
        loaded.isolation_forest.decision_function(data.x_test_scaled), scores[0].iso_scores
    )
    runtime = runtime_from_artifact(loaded)
    analysis = analyze_raw_connection(_record("r2l"), runtime=runtime, provider="template")
    assert analysis.model_version == report.model_version
    assert analysis.score.fused_anomaly and analysis.ticket
    assert analysis.evidence["top_shap_drivers"]
    assert workspace.store.summary() == summary_before
    assert source_bytes == (workspace.train_path.read_bytes(), workspace.test_path.read_bytes())
    assert not workspace.output.with_name(".soc_model.joblib.tmp").exists()
    report_path = save_report(report, workspace.root / "reports" / "retrain.json")
    assert json.loads(report_path.read_text()) == asdict(report)


def test_new_corrected_class_has_zero_baseline_probability(workspace):
    frame = pd.read_csv(workspace.train_path, names=NSL_KDD_COLUMNS)
    frame[frame.label != "buffer_overflow"].to_csv(workspace.train_path, header=False, index=False)
    workspace.review(workspace.ticket(), "u2r")
    report = workspace.retrain(use_smote=False)
    assert report.mean_corrected_probability_before == 0.0
    assert report.mean_corrected_probability_after > 0.0
    assert LABEL_MAP["u2r"] in load_model_artifact(workspace.output).random_forest.classes_


def test_class_probability_uses_class_positions_and_missing_classes():
    probabilities = np.array([[0.2, 0.8], [0.3, 0.7], [0.4, 0.6]])
    np.testing.assert_allclose(
        _class_probability(probabilities, np.array([4, 0]), np.array([0, 4, 2])), [0.8, 0.3, 0.0]
    )


def test_feedback_only_category_does_not_refit_preprocessing(workspace):
    record = _record("dos")
    record["service"] = "feedback-only-service"
    workspace.review(workspace.ticket(record=record))
    workspace.retrain(use_smote=False)
    artifact = load_model_artifact(workspace.output)
    expected = preprocess_dataset(load_nsl_kdd(workspace.train_path, workspace.test_path))
    assert artifact.feature_names == expected.feature_names
    assert "feedback-only-service" not in artifact.encoder.categories_[1]
    np.testing.assert_allclose(artifact.scaler.mean_, expected.scaler.mean_)


def test_missing_explicit_dataset_does_not_fall_back_to_user_data(workspace):
    workspace.review(workspace.ticket())
    with pytest.raises(FileNotFoundError, match="Missing NSL-KDD"):
        workspace.retrain(train_path=workspace.root / "missing-train.txt")
    assert not workspace.output.exists()


@pytest.mark.parametrize("weight", [0, -1, np.nan, np.inf, -np.inf])
def test_invalid_weight_rejected_before_dataset_or_database_access(tmp_path, weight):
    database, output = tmp_path / "state.db", tmp_path / "model.joblib"
    with pytest.raises(ValueError, match="finite value greater than 0"):
        retrain_from_feedback(
            database_path=database,
            output_model=output,
            train_path=tmp_path / "missing.txt",
            test_path=tmp_path / "missing-test.txt",
            feedback_weight=weight,
        )
    assert not database.exists() and not output.exists()


def test_no_eligible_feedback_preserves_existing_output(workspace):
    workspace.output.parent.mkdir()
    workspace.output.write_bytes(b"existing-output-sentinel")
    workspace.review(workspace.ticket(), None, "confirmed_attack")
    with pytest.raises(ValueError, match="No reviewed false positives"):
        workspace.retrain()
    assert workspace.output.read_bytes() == b"existing-output-sentinel"
    assert not workspace.output.with_name(".soc_model.joblib.tmp").exists()


@pytest.mark.parametrize("kind", ["missing", "nested", "nonfinite", "nonnumeric"])
def test_invalid_feedback_preserves_existing_output(workspace, kind):
    record = _record("dos")
    if kind == "missing":
        del record["duration"]
    else:
        record["duration"] = {"nested": [], "nonfinite": "inf", "nonnumeric": "not-a-number"}[kind]
    workspace.review(workspace.ticket(record=record))
    workspace.output.parent.mkdir()
    workspace.output.write_bytes(b"existing-output-sentinel")
    message = {
        "missing": "missing required fields",
        "nested": "scalar values",
        "nonfinite": "all be finite",
        "nonnumeric": "valid numbers",
    }[kind]
    with pytest.raises(ValueError, match=message):
        workspace.retrain()
    assert workspace.output.read_bytes() == b"existing-output-sentinel"


def test_failed_updated_fit_preserves_existing_output(workspace, monkeypatch):
    workspace.review(workspace.ticket())
    workspace.output.parent.mkdir()
    workspace.output.write_bytes(b"existing-output-sentinel")
    real_fit = train.train_random_forest
    calls = []

    def fail_second_fit(data, **kwargs):
        calls.append(kwargs)
        if len(calls) == 2:
            raise RuntimeError("injected updated-fit failure")
        return real_fit(data, **kwargs)

    monkeypatch.setattr(train, "train_random_forest", fail_second_fit)
    with pytest.raises(RuntimeError, match="injected updated-fit failure"):
        workspace.retrain()
    assert len(calls) == 2
    assert workspace.output.read_bytes() == b"existing-output-sentinel"
    assert not workspace.output.with_name(".soc_model.joblib.tmp").exists()


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "-inf", "not-a-number"])
def test_cli_rejects_invalid_weight(value):
    with pytest.raises(SystemExit) as error:
        build_parser().parse_args([f"--feedback-weight={value}"])
    assert error.value.code == 2


def test_cli_has_no_unbalanced_training_option():
    with pytest.raises(SystemExit) as error:
        build_parser().parse_args(["--no-smote"])
    assert error.value.code == 2


def test_governed_retraining_refuses_unbalanced_training_without_io(tmp_path):
    from src.feedback_policy import FeedbackPolicy

    with pytest.raises(ValueError, match="always uses random oversampling"):
        retrain_from_feedback(
            database_path=tmp_path / "missing.db",
            output_model=tmp_path / "model.joblib",
            feedback_policy=FeedbackPolicy(),
            use_smote=False,
        )
    assert list(tmp_path.iterdir()) == []


def test_main_saves_default_weight_and_matching_stdout_report(workspace, monkeypatch, capsys):
    for index in range(5):
        workspace.consensus(workspace.ticket(index=index))
    registry_path = workspace.root / "registry"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "retrain",
            "--database",
            str(workspace.store.path),
            "--registry",
            str(registry_path),
            "--legacy-model",
            str(workspace.root / "absent-legacy.joblib"),
            "--train",
            str(workspace.train_path),
            "--test",
            str(workspace.test_path),
        ],
    )
    main()
    result = json.loads(capsys.readouterr().out)
    stdout_report = result["report"]
    report_path = registry_path / result["candidate"]["id"] / "report.json"
    assert stdout_report == json.loads(report_path.read_text())
    assert stdout_report["feedback_weight"] == 25.0
    assert (
        load_model_artifact(Path(stdout_report["output_model"])).model_version
        == stdout_report["model_version"]
    )
    assert not workspace.output.exists()


def test_cli_runs_real_training_with_explicit_temporary_paths(workspace):
    for index in range(5):
        workspace.consensus(workspace.ticket(index=index))
    registry_path = workspace.root / "registry"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "src.retrain",
            "--database",
            str(workspace.store.path),
            "--registry",
            str(registry_path),
            "--legacy-model",
            str(workspace.root / "absent-legacy.joblib"),
            "--train",
            str(workspace.train_path),
            "--test",
            str(workspace.test_path),
            "--feedback-weight",
            "12.5",
            "--isolation-threshold",
            "0.6",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    stdout_report = payload["report"]
    report_path = registry_path / payload["candidate"]["id"] / "report.json"
    assert stdout_report == json.loads(report_path.read_text())
    assert stdout_report["feedback_examples"] == 5
    assert stdout_report["feedback_weight"] == 12.5
    assert stdout_report["evaluation_rows"] == 10
    assert not workspace.output.exists()
    assert load_model_artifact(Path(stdout_report["output_model"])).isolation_threshold == 0.6


def test_default_minimum_cohort_rejects_one_correction_before_fitting(workspace, monkeypatch):
    workspace.review(workspace.ticket())
    fit = Mock()
    monkeypatch.setattr(train, "train_random_forest", fit)
    with pytest.raises(ValueError, match="at least 5"):
        retrain_from_feedback(
            database_path=workspace.store.path,
            output_model=workspace.output,
            train_path=workspace.train_path,
            test_path=workspace.test_path,
        )
    fit.assert_not_called()
    assert not workspace.output.exists()


@pytest.mark.parametrize("minimum", [0, -1, 1.5, True])
def test_invalid_cohort_policy_rejected_without_io(tmp_path, minimum):
    with pytest.raises(ValueError, match="positive integer"):
        retrain_from_feedback(
            database_path=tmp_path / "missing.db",
            output_model=tmp_path / "model",
            minimum_feedback_examples=minimum,
        )
    assert list(tmp_path.iterdir()) == []


def test_weight_above_ui_limit_is_rejected_without_io(tmp_path):
    with pytest.raises(ValueError, match="must not exceed"):
        retrain_from_feedback(
            database_path=tmp_path / "missing.db",
            output_model=tmp_path / "model",
            feedback_weight=60.1,
        )
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--feedback-weight", "60.1"])
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("corrected_class,accepted", [("normal", False), ("dos", True)])
def test_real_candidate_fit_is_separate_and_has_provenance(workspace, corrected_class, accepted):
    from src.model_registry import ModelRegistry
    from src.retrain import file_digest

    if not accepted:
        rows = pd.read_csv(workspace.train_path, header=None, names=NSL_KDD_COLUMNS)
        rare = rows.index[rows["label"] == "buffer_overflow"]
        rows.drop(rare[1:]).to_csv(workspace.train_path, index=False, header=False)
    for index in range(5):
        # The rejected cohort relabels a U2R test record that no training row matches. The
        # family budget caps the corrections' weight, but trees still isolate them there.
        workspace.consensus(
            workspace.ticket(
                family="dos" if accepted else "u2r", index=index if accepted else 2 * index + 1
            ),
            corrected_class,
        )
    registry = ModelRegistry(workspace.root / "registry")
    candidate = registry.create_candidate(
        database_path=workspace.store.path,
        train_path=workspace.train_path,
        test_path=workspace.test_path,
    )
    assert candidate["accepted"] is accepted
    assert registry.active_path() is None and registry.state()["generation"] == 0
    assert not workspace.output.exists()
    report = registry.report(candidate["id"])
    path = Path(report["output_model"])
    assert path.exists() and ".stage-" not in str(path)
    artifact = load_model_artifact(path)
    assert artifact.metadata["provenance"] == report["provenance"]
    assert report["provenance"]["datasets"] == dict(
        train=file_digest(workspace.train_path), test=file_digest(workspace.test_path)
    )
    assert len(report["provenance"]["feedback_review_ids"]) == 5
    assert len(set(report["provenance"]["feedback_review_ids"])) == 5
    assert report["provenance"]["code"]["source_sha256"]["src/retrain.py"] == file_digest(
        ROOT / "src/retrain.py"
    )
    assert report["evaluation_support"] == dict.fromkeys(FAMILIES, 2)
    if accepted:
        registry.promote(candidate["id"], expected_generation=0, actor="test-operator")
        runtime = runtime_from_artifact(load_model_artifact(registry.active_path()))
        assert (
            analyze_raw_connection(
                _record("r2l"), runtime=runtime, provider="template"
            ).model_version
            == report["model_version"]
        )
        second = registry.create_candidate(
            database_path=workspace.store.path,
            train_path=workspace.train_path,
            test_path=workspace.test_path,
        )
        assert second["active_reference_metrics"] is not None
        assert second["parent_generation"] == 1
        assert second["model_version"] != candidate["model_version"]
    else:
        with pytest.raises(ValueError, match="non-regression"):
            registry.promote(candidate["id"], expected_generation=0, actor="test-operator")
    assert not list(registry.root.glob(".stage-*"))


def test_candidate_fit_failure_removes_stage_and_never_registers(workspace, monkeypatch):
    from src.model_registry import ModelRegistry

    for index in range(5):
        workspace.consensus(workspace.ticket(index=index))
    registry = ModelRegistry(workspace.root / "registry")
    monkeypatch.setattr(
        train, "train_random_forest", Mock(side_effect=RuntimeError("injected-fit"))
    )
    with pytest.raises(RuntimeError, match="injected-fit"):
        registry.create_candidate(
            database_path=workspace.store.path,
            train_path=workspace.train_path,
            test_path=workspace.test_path,
        )
    assert registry.candidates() == [] and registry.state()["generation"] == 0
    assert not list(registry.root.iterdir())


@pytest.mark.parametrize(
    "change, reason, message",
    [
        ("evaluation", GovernanceReason.DATASET_CHANGED, "Evaluation dataset changed"),
        ("selection", GovernanceReason.ACTIVE_MODEL_CHANGED, "Active model changed"),
    ],
)
def test_candidate_publication_rejects_changes_after_fitting(
    workspace, monkeypatch, change, reason, message
):
    from src.model_registry import ModelRegistry

    for index in range(5):
        workspace.consensus(workspace.ticket(index=index))
    registry = ModelRegistry(workspace.root / "registry")
    options = dict(
        database_path=workspace.store.path,
        train_path=workspace.train_path,
        test_path=workspace.test_path,
    )
    active = registry.create_candidate(**options)
    expected_state = registry.promote(active["id"], expected_generation=0, actor="operator")
    expected_history = registry.history()
    model_path = registry.active_path()
    original_model = model_path.read_bytes()

    def change_after_fit(**kwargs):
        nonlocal expected_state, expected_history
        report = retrain_from_feedback(**kwargs)
        if change == "evaluation":
            with workspace.test_path.open("a", encoding="utf-8") as output:
                output.write("\n")
        else:
            expected_state = registry.rollback(expected_generation=1, actor="other-operator")
            expected_history = registry.history()
        return report

    monkeypatch.setattr("src.model_registry.retrain_from_feedback", change_after_fit)
    with pytest.raises(GovernanceError, match=message) as error:
        registry.create_candidate(**options)
    assert error.value.reason is reason
    assert registry.state() == expected_state and registry.history() == expected_history
    assert registry.candidates() == [active]
    assert model_path.read_bytes() == original_model
    assert not list(registry.root.glob(".stage-*"))


def test_dataset_mutation_during_fit_prevents_artifact_save(workspace, monkeypatch):
    workspace.review(workspace.ticket())
    original = train.train_random_forest

    def mutate(data, **kwargs):
        result = original(data, **kwargs)
        with workspace.test_path.open("a", encoding="utf-8") as output:
            output.write("\n")
        return result

    monkeypatch.setattr(train, "train_random_forest", mutate)
    with pytest.raises(GovernanceError, match="Dataset files changed") as error:
        workspace.retrain()
    assert error.value.reason is GovernanceReason.DATASET_CHANGED
    assert not workspace.output.exists()


def test_governed_actual_fit_uses_capped_weights_and_exact_reviews(workspace, monkeypatch):
    from src.feedback_policy import FeedbackPolicy

    for index in range(5):
        workspace.consensus(workspace.ticket(index=index))
    original = train.train_random_forest
    captured = []

    def observe(data, **kwargs):
        if kwargs.get("sample_weight") is not None:
            captured.append((len(data.x_train_balanced) - 5, kwargs["sample_weight"].copy()))
        return original(data, **kwargs)

    monkeypatch.setattr(train, "train_random_forest", observe)
    report = workspace.retrain(feedback_policy=FeedbackPolicy())
    base_rows, weights = captured[0]
    governance = report.feedback_governance
    plan = governance["weights"]
    np.testing.assert_array_equal(weights[:base_rows], np.ones(base_rows))
    np.testing.assert_allclose(weights[base_rows:], plan["sample_weights"])
    # Oversampling gives each of the five families the majority's 12 rows.
    assert base_rows == 60 and plan["family_rows"] == dict.fromkeys(FAMILIES, 12)
    dos = plan["families"]["dos"]
    assert list(plan["families"]) == ["dos"] and dos["corrections"] == 5
    assert dos["total_weight"] == pytest.approx(0.05 / 0.95 * 12)
    assert dos["total_weight"] / (12 + dos["total_weight"]) == pytest.approx(0.05)
    assert plan["sample_weights"] == [dos["effective_weight"]] * 5
    assert all(
        value <= dos["reviewer_budget"] * (1 + 1e-12) for value in dos["reviewer_weights"].values()
    )
    assert governance["version"] == 2
    assert governance["policy"] == dict(
        minimum_reviewers=2, family_mass_fraction=0.05, reviewer_budget_fraction=0.5
    )
    assert len(report.provenance["consensus_review_ids"]) == 10
    assert (
        load_model_artifact(workspace.output).metadata["feedback_governance"]
        == report.feedback_governance
    )


def test_candidate_requires_consensus_before_loading_data_or_fitting(workspace, monkeypatch):
    from src.model_registry import ModelRegistry

    for index in range(5):
        workspace.review(workspace.ticket(index=index), "dos")
    fit = Mock()
    monkeypatch.setattr(train, "train_random_forest", fit)
    registry = ModelRegistry(workspace.root / "registry")
    with pytest.raises(ValueError, match="No consensus-approved"):
        registry.create_candidate(
            database_path=workspace.store.path, train_path="absent", test_path="absent"
        )
    fit.assert_not_called()
    assert registry.candidates() == [] and not list(registry.root.iterdir())


def test_review_change_during_actual_fit_prevents_saving(workspace, monkeypatch):
    from src.feedback_policy import FeedbackPolicy

    for index in range(5):
        workspace.consensus(workspace.ticket(index=index))
    original = train.train_random_forest

    def retract(data, **kwargs):
        result = original(data, **kwargs)
        workspace.review(1, disposition="needs_investigation")
        return result

    monkeypatch.setattr(train, "train_random_forest", retract)
    with pytest.raises(GovernanceError, match="Review decisions changed") as error:
        workspace.retrain(feedback_policy=FeedbackPolicy())
    assert error.value.reason is GovernanceReason.REVIEWS_CHANGED
    assert not workspace.output.exists()


def test_code_provenance_never_writes_the_git_index(tmp_path):
    """E10: a plain `git status` refreshes stale stat data by rewriting the index under
    .git/index.lock. If the 5 s timeout cuts it off, the lock stays and blocks the next
    commit, so provenance must read the status without writing anything."""

    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    module = repo / "src" / "module.py"
    module.write_text("VALUE = 1\n", encoding="utf-8")
    env = {
        **os.environ,
        **dict.fromkeys(("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"), "Synthetic Test"),
        **dict.fromkeys(("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"), "test@example.invalid"),
    }
    for args in (["init", "-q"], ["add", "src"], ["commit", "-q", "-m", "fixture"]):
        subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)
    index = repo / ".git" / "index"
    before = index.read_bytes()
    later = module.stat().st_mtime + 100
    os.utime(module, (later, later))  # same content; the index's stat data is now stale

    provenance = _code_provenance(repo)

    assert provenance["git_commit"] and provenance["git_dirty"] is False
    assert provenance["source_sha256"] == {"src/module.py": file_digest(module)}
    assert index.read_bytes() == before, "reading provenance rewrote the Git index"
    assert not (repo / ".git" / "index.lock").exists()
