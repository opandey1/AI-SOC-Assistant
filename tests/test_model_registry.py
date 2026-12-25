"""Candidate selection safety with isolated bundles and real SQLite transactions."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import json
import sqlite3
import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src import model_registry
from src.governance_errors import GovernanceError, GovernanceReason
from src.model_registry import ModelRegistry, acceptance_reasons
from src.model_store import ModelArtifact, save_model_artifact
from src.retrain import RetrainingReport, file_digest
from src.train import IsolationScoreCalibration
from src.feedback import FeedbackStore
from src.feedback_policy import (
    FEEDBACK_GOVERNANCE_VERSION,
    FeedbackPolicy,
    build_cohort,
    weight_plan,
)


@pytest.fixture
def report():
    recall = dict.fromkeys(("normal", "dos", "probe", "r2l", "u2r"), 1.0)
    return asdict(
        RetrainingReport(
            model_version="test-candidate",
            trained_at="2026-10-09T00:00:00Z",
            feedback_examples=5,
            feedback_weight=25.0,
            feedback_predictions_changed=0,
            feedback_corrected_before=5,
            feedback_corrected_after=5,
            mean_corrected_probability_before=1.0,
            mean_corrected_probability_after=1.0,
            evaluation_rows=10,
            baseline_accuracy=1.0,
            updated_accuracy=1.0,
            baseline_macro_f1=1.0,
            updated_macro_f1=1.0,
            output_model="test-only",
            baseline_per_class_recall=recall,
            updated_per_class_recall=recall,
            evaluation_support=dict.fromkeys(recall, 2),
        )
    )


@pytest.fixture
def registry(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return ModelRegistry(tmp_path / "registry")


def register(registry, report, *, parent=0, reference=None, reference_metrics=None):
    """Fixture bundles are not training/evaluation evidence; separate real-fit tests are."""
    store = FeedbackStore(registry.root.parent / "reviews.db")
    analysis = SimpleNamespace(
        ticket="Synthetic registry fixture",
        score=SimpleNamespace(
            fused_anomaly=True, rf_confidence=0.9, fused_confidence=0.9, alert_reason="both"
        ),
        source_ip="192.0.2.1",
        predicted_class="dos",
        raw_record={"duration": 1},
        evidence={},
        model_version="fixture",
    )
    for i in range(5):
        ticket = store.log_analysis(analysis, event_id=f"test-{i}", source="test").id
        if not store.get_ticket(ticket).reviewed_by:
            for name in ("alice", "bob"):
                store.record_review(
                    ticket, disposition="false_positive", corrected_class="dos", reviewed_by=name
                )
    cohort = build_cohort(store.review_snapshot())
    report["feedback_governance"] = dict(
        version=FEEDBACK_GOVERNANCE_VERSION,
        identity="unauthenticated_local_labels",
        policy=asdict(FeedbackPolicy()),
        cohort=cohort.audit(),
        weights=weight_plan(
            cohort,
            family_rows=dict.fromkeys(("normal", "dos", "probe", "r2l", "u2r"), 100),
            requested_weight=report["feedback_weight"],
        ),
    )
    candidate_id = uuid4().hex
    directory = registry.root / candidate_id
    directory.mkdir(parents=True)
    artifact = ModelArtifact(
        {},
        {},
        {},
        {},
        ["duration"],
        IsolationScoreCalibration(-0.2, 0.3),
        0.7,
        report["model_version"],
    )
    save_model_artifact(artifact, directory / "model.joblib")
    (directory / "report.json").write_text(json.dumps(report), encoding="utf-8")
    reasons = acceptance_reasons(report)
    manifest = dict(
        id=candidate_id,
        kind="feedback",
        feedback_database=str(store.path.resolve()),
        created_at=report["trained_at"],
        model_version=report["model_version"],
        parent_generation=parent,
        reference_sha256=reference,
        active_reference_metrics=reference_metrics,
        accepted=not reasons,
        reasons=reasons,
        sha256={name: file_digest(directory / name) for name in ("model.joblib", "report.json")},
    )
    with registry._connect(initialize=True) as connection:
        registry._register(manifest, connection)
    return candidate_id


@pytest.mark.parametrize("root_exists", [False, True])
def test_empty_registry_operations_do_not_create_storage(registry, root_exists):
    if root_exists:
        registry.root.mkdir()
    assert registry.state() == dict(active=None, previous=None, generation=0)
    assert registry.active_path() is None
    assert registry.candidates() == registry.history() == []
    with pytest.raises(GovernanceError, match="Model registry has not been initialized") as error:
        registry.report("a" * 32)
    assert error.value.reason is GovernanceReason.REGISTRY_NOT_INITIALIZED
    with pytest.raises(GovernanceError, match="Model registry has not been initialized") as error:
        registry.rollback(expected_generation=0, actor="alice")
    assert error.value.reason is GovernanceReason.REGISTRY_NOT_INITIALIZED
    assert not registry.database.exists()
    assert registry.root.exists() is root_exists
    assert registry.state() == dict(active=None, previous=None, generation=0)


def test_initialized_registry_can_be_reopened_at_uri_special_path(tmp_path, report):
    registry = ModelRegistry(tmp_path / "model registry #1%")
    candidate = register(registry, report)
    assert registry.report(candidate) == report
    assert registry.promote(candidate, expected_generation=0, actor="alice")["active"] == candidate


@pytest.mark.parametrize("metric", ["accuracy", "macro_f1"])
def test_aggregate_regression_rejected(report, metric):
    report[f"updated_{metric}"] = 0.99
    assert f"regressed_{metric}" in acceptance_reasons(report)


@pytest.mark.parametrize("family", ["normal", "dos", "probe", "r2l", "u2r"])
def test_each_class_recall_regression_rejected(report, family):
    report["updated_per_class_recall"][family] = 0.5
    assert f"regressed_recall_{family}" in acceptance_reasons(report)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -0.1, 1.1, True, None])
def test_nonfinite_or_invalid_metrics_fail_closed(report, value):
    report["updated_accuracy"] = value
    assert "invalid_accuracy" in acceptance_reasons(report)
    report["updated_per_class_recall"]["u2r"] = value
    assert "invalid_recall_u2r" in acceptance_reasons(report)


def test_missing_class_and_unknown_population_rejected(report):
    report["evaluation_support"]["u2r"] = 0
    reasons = acceptance_reasons(report)
    assert "missing_evaluation_class_u2r" in reasons
    assert "invalid_evaluation_population" in reasons


def test_reference_comparison_is_not_just_published_baseline(report):
    report["baseline_accuracy"] = report["baseline_macro_f1"] = 0.8
    report["updated_accuracy"] = report["updated_macro_f1"] = 0.9
    assert not acceptance_reasons(report)
    reference = dict(accuracy=1.0, macro_f1=1.0, recall=report["baseline_per_class_recall"])
    assert {"regressed_accuracy", "regressed_macro_f1"} <= set(
        acceptance_reasons(report, reference)
    )


def test_promotion_and_rollback_are_explicit_and_audited(registry, report):
    candidate = register(registry, report)
    assert registry.active_path() is None
    assert registry.report(candidate) == report
    assert registry.promote(candidate, expected_generation=0, actor="alice") == dict(
        active=candidate, previous=None, generation=1
    )
    path = registry.active_path()
    original = path.read_bytes()
    assert registry.rollback(expected_generation=1, actor="bob") == dict(
        active=None, previous=candidate, generation=2
    )
    assert registry.active_path() is None
    assert path.read_bytes() == original
    registry.rollback(expected_generation=2, actor="alice")
    assert registry.active_path() == path
    assert [(item["action"], item["actor"]) for item in registry.history()] == [
        ("promote", "alice"),
        ("rollback", "bob"),
        ("rollback", "alice"),
    ]


def test_rollback_before_first_promotion_preserves_registry(registry, report):
    candidate = register(registry, report)
    before = registry.state()
    history = registry.history()
    with pytest.raises(ValueError, match="No previous model selection"):
        registry.rollback(expected_generation=0, actor="alice")
    assert registry.state() == before and registry.history() == history
    assert registry.report(candidate) == report


def test_legacy_first_promotion_has_an_immutable_rollback_snapshot(registry, report, tmp_path):
    legacy = tmp_path / "legacy.joblib"
    legacy.write_bytes(b"trusted-local-legacy-test-fixture")
    registry.legacy_model = legacy
    candidate = register(registry, report, reference=file_digest(legacy))
    registry.promote(candidate, expected_generation=0, actor="alice")
    previous = registry.state()["previous"]
    legacy.write_bytes(b"changed-after-promotion")
    registry.rollback(expected_generation=1, actor="alice")
    assert registry.active_path() == registry.root / previous / "model.joblib"
    assert registry.active_path().read_bytes() == b"trusted-local-legacy-test-fixture"


def test_legacy_snapshot_cannot_be_promoted(registry, report, tmp_path):
    legacy = tmp_path / "legacy.joblib"
    legacy.write_bytes(b"trusted-local-legacy-test-fixture")
    registry.legacy_model = legacy
    candidate = register(registry, report, reference=file_digest(legacy))
    before = registry.promote(candidate, expected_generation=0, actor="alice")
    history = registry.history()
    with pytest.raises(ValueError, match="Legacy snapshots are rollback targets"):
        registry.promote(before["previous"], expected_generation=1, actor="alice")
    assert registry.state() == before and registry.history() == history


def test_legacy_model_changed_during_snapshot_cannot_be_promoted(
    registry, report, tmp_path, monkeypatch
):
    legacy = tmp_path / "legacy.joblib"
    legacy.write_bytes(b"original-reference")
    registry.legacy_model = legacy
    candidate = register(registry, report, reference=file_digest(legacy))
    before = registry.state()
    history = registry.history()
    copyfile = model_registry.shutil.copyfile

    def change_during_copy(source, destination):
        source.write_bytes(b"changed-during-snapshot")
        return copyfile(source, destination)

    monkeypatch.setattr(model_registry.shutil, "copyfile", change_during_copy)
    with pytest.raises(ValueError, match="Legacy model changed during snapshot"):
        registry.promote(candidate, expected_generation=0, actor="alice")
    assert registry.state() == before and registry.history() == history
    assert [item["id"] for item in registry.candidates()] == [candidate]


@pytest.mark.parametrize("file", ["model.joblib", "report.json"])
def test_tampering_cannot_promote_and_preserves_selection(registry, report, file):
    candidate = register(registry, report)
    (registry.root / candidate / file).write_bytes(b"tampered")
    with pytest.raises(ValueError, match="integrity"):
        registry.promote(candidate, expected_generation=0, actor="alice")
    assert registry.state()["generation"] == 0 and registry.history() == []


def test_corrupt_active_bundle_fails_closed(registry, report):
    candidate = register(registry, report)
    registry.promote(candidate, expected_generation=0, actor="alice")
    (registry.root / candidate / "model.joblib").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="integrity"):
        registry.active_path()


def test_rejected_candidate_cannot_promote(registry, report):
    report["updated_macro_f1"] = 0.5
    candidate = register(registry, report)
    with pytest.raises(ValueError, match="non-regression"):
        registry.promote(candidate, expected_generation=0, actor="alice")
    assert registry.state()["generation"] == 0


def test_promotion_rechecks_active_reference_metrics(registry, report):
    active = register(registry, report)
    before = registry.promote(active, expected_generation=0, actor="alice")
    history = registry.history()
    reference_metrics = dict(
        accuracy=report["updated_accuracy"],
        macro_f1=report["updated_macro_f1"],
        recall=report["updated_per_class_recall"],
    )
    # The fixture's acceptance flag reflects the baseline check alone.
    report.update(baseline_accuracy=0.8, updated_accuracy=0.9)
    candidate = register(
        registry,
        report,
        parent=before["generation"],
        reference=file_digest(registry.active_path()),
        reference_metrics=reference_metrics,
    )
    assert registry.candidate(candidate)["accepted"]
    with pytest.raises(ValueError, match="non-regression"):
        registry.promote(candidate, expected_generation=before["generation"], actor="alice")
    assert registry.state() == before and registry.history() == history


def test_stale_operator_and_candidate_cannot_change_selection(registry, report):
    first, second = register(registry, report), register(registry, report)
    registry.promote(first, expected_generation=0, actor="alice")
    with pytest.raises(GovernanceError, match="Stale model selection") as error:
        registry.rollback(expected_generation=0, actor="bob")
    assert error.value.reason is GovernanceReason.STALE_SELECTION
    with pytest.raises(GovernanceError, match="reference is stale") as error:
        registry.promote(second, expected_generation=1, actor="bob")
    assert error.value.reason is GovernanceReason.STALE_CANDIDATE_REFERENCE
    assert registry.state()["active"] == first and len(registry.history()) == 1


def test_pointer_and_action_are_one_transaction(registry, report):
    candidate = register(registry, report)
    with registry._connect() as connection:
        connection.execute(
            "CREATE TRIGGER fail_action BEFORE INSERT ON actions BEGIN SELECT RAISE(ABORT, 'injected'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="injected"):
        registry.promote(candidate, expected_generation=0, actor="alice")
    assert registry.state() == dict(active=None, previous=None, generation=0)
    assert registry.history() == []


def test_concurrent_promotions_have_exactly_one_winner(registry, report):
    candidates = [register(registry, report) for _ in range(2)]

    def attempt(candidate):
        try:
            registry.promote(candidate, expected_generation=0, actor="test-operator")
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, candidates)) == [False, True]
    assert registry.state()["generation"] == 1 and len(registry.history()) == 1


@pytest.mark.parametrize("candidate_id", ["../escape", "a" * 31, "x" * 32])
def test_candidate_ids_cannot_be_paths(registry, candidate_id):
    with pytest.raises(ValueError, match="Invalid candidate"):
        registry.candidate(candidate_id)


def test_blank_operator_is_not_an_audit_identity(registry, report):
    candidate = register(registry, report)
    with pytest.raises(ValueError, match="operator name"):
        registry.promote(candidate, expected_generation=0, actor=" ")
    assert registry.history() == []


@pytest.mark.parametrize("generation", [-1, True, 0.5])
def test_invalid_generation_is_rejected(registry, report, generation):
    candidate = register(registry, report)
    with pytest.raises(ValueError, match="nonnegative integer"):
        registry.promote(candidate, expected_generation=generation, actor="alice")
    assert registry.state()["generation"] == 0


def test_changed_legacy_reference_cannot_promote(registry, report, tmp_path):
    legacy = tmp_path / "legacy.joblib"
    legacy.write_bytes(b"old-reference")
    registry.legacy_model = legacy
    candidate = register(registry, report, reference=file_digest(legacy))
    legacy.write_bytes(b"changed-reference")
    with pytest.raises(ValueError, match="reference integrity changed"):
        registry.promote(candidate, expected_generation=0, actor="alice")
    assert registry.state()["generation"] == 0


def test_registry_cli_lists_promotes_and_rolls_back(registry, report, monkeypatch, capsys):
    from src.model_registry import main

    candidate = register(registry, report)
    prefix = ["model_registry", "--registry", str(registry.root)]
    monkeypatch.setattr(sys, "argv", prefix + ["list"])
    main()
    assert json.loads(capsys.readouterr().out)["candidates"][0]["id"] == candidate
    monkeypatch.setattr(
        sys,
        "argv",
        prefix + ["promote", candidate, "--expected-generation", "0", "--operator", "alice"],
    )
    main()
    assert json.loads(capsys.readouterr().out)["active"] == candidate
    monkeypatch.setattr(
        sys, "argv", prefix + ["rollback", "--expected-generation", "1", "--operator", "alice"]
    )
    main()
    assert json.loads(capsys.readouterr().out)["active"] is None


def test_changed_review_snapshot_blocks_promotion_without_changing_selection(registry, report):
    candidate = register(registry, report)
    store = FeedbackStore(registry.root.parent / "reviews.db")
    store.record_review(1, disposition="needs_investigation", reviewed_by="alice")
    with pytest.raises(GovernanceError, match="Review decisions changed") as error:
        registry.promote(candidate, expected_generation=0, actor="alice")
    assert error.value.reason is GovernanceReason.REVIEWS_CHANGED
    assert registry.state()["generation"] == 0 and registry.history() == []
    # The failed promotion must release the feedback lock.
    store.record_review(1, disposition="false_positive", corrected_class="dos", reviewed_by="alice")


def rewrite_fixture_report(registry, candidate, report):
    """Simulate an old/invalid authoritative bundle; this is trusted fixture mutation."""
    path = registry.root / candidate / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    with registry._connect() as connection:
        manifest = json.loads(
            connection.execute(
                "SELECT manifest FROM candidates WHERE id = ?", (candidate,)
            ).fetchone()[0]
        )
        manifest["sha256"]["report.json"] = file_digest(path)
        connection.execute(
            "UPDATE candidates SET manifest = ? WHERE id = ?", (json.dumps(manifest), candidate)
        )


def test_old_candidate_without_current_policy_is_not_grandfathered(registry, report):
    candidate = register(registry, report)
    report.pop("feedback_governance")
    rewrite_fixture_report(registry, candidate, report)
    with pytest.raises(ValueError, match="predates"):
        registry.promote(candidate, expected_generation=0, actor="alice")
    assert registry.state()["generation"] == 0


def _weights(report):
    return report["feedback_governance"]["weights"]


@pytest.mark.parametrize(
    "tamper",
    [
        lambda report: _weights(report).update(sample_weights=[60] * 5),
        lambda report: _weights(report)["family_rows"].update(dos=100_000),
        lambda report: _weights(report).pop("family_rows"),
        lambda report: _weights(report)["family_rows"].update(dos="100"),
        lambda report: _weights(report).clear(),
        lambda report: report["feedback_governance"].pop("weights"),
        lambda report: report["feedback_governance"].update(weights=None),
        lambda report: report["feedback_governance"].update(weights=[]),
        lambda report: report["feedback_governance"].pop("cohort"),
        lambda report: report["feedback_governance"].update(cohort=None),
        lambda report: report.pop("feedback_weight"),
        # JSON integers are unbounded; beyond the float range they are invalid input.
        lambda report: report.update(feedback_weight=10**400),
        lambda report: _weights(report)["family_rows"].update(dos=10**400),
    ],
    ids=[
        "sample_weights",
        "family_rows",
        "no_family_rows",
        "bad_family_rows",
        "empty_plan",
        "missing_plan",
        "null_plan",
        "list_plan",
        "missing_cohort",
        "null_cohort",
        "missing_requested_weight",
        "huge_requested_weight",
        "huge_family_rows",
    ],
)
def test_invalid_recorded_budget_cannot_promote(registry, report, tamper):
    candidate = register(registry, report)
    tamper(report)
    rewrite_fixture_report(registry, candidate, report)
    state, history = registry.state(), registry.history()
    with pytest.raises(ValueError, match="budget or cohort"):
        registry.promote(candidate, expected_generation=0, actor="alice")
    assert registry.state() == state and registry.history() == history


@pytest.mark.parametrize("metric", ["updated_accuracy", "baseline_macro_f1"])
def test_metric_beyond_float_range_is_invalid_not_an_overflow(registry, report, metric):
    candidate = register(registry, report)
    report[metric] = 10**400
    assert f"invalid_{metric.split('_', 1)[1]}" in acceptance_reasons(report)
    rewrite_fixture_report(registry, candidate, report)
    state, history = registry.state(), registry.history()
    with pytest.raises(ValueError, match="non-regression"):
        registry.promote(candidate, expected_generation=0, actor="alice")
    assert registry.state() == state and registry.history() == history


@pytest.mark.parametrize(
    "tamper",
    [
        lambda report: report["feedback_governance"].update(version=1),
        lambda report: report.update(feedback_governance=None),
        lambda report: report.update(feedback_governance=[]),
    ],
    ids=["version_one", "null_record", "list_record"],
)
def test_old_or_malformed_governance_record_is_not_grandfathered(registry, report, tamper):
    candidate = register(registry, report)
    tamper(report)
    rewrite_fixture_report(registry, candidate, report)
    state, history = registry.state(), registry.history()
    with pytest.raises(ValueError, match="predates"):
        registry.promote(candidate, expected_generation=0, actor="alice")
    assert registry.state() == state and registry.history() == history


def test_feedback_lock_is_held_until_registry_transaction_commits(registry, report, monkeypatch):
    from contextlib import contextmanager
    from src.feedback_policy import locked_cohort as real_locked

    candidate = register(registry, report)
    observed = []

    @contextmanager
    def observe_lock(path, policy):
        with real_locked(path, policy) as cohort:
            yield cohort
            # Registry pointer and history must already be committed before lock release.
            with sqlite3.connect(registry.database) as connection:
                observed.append(
                    connection.execute("SELECT generation FROM selection").fetchone()[0]
                )
            other = sqlite3.connect(path, timeout=0)
            try:
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    other.execute(
                        "INSERT INTO reviews (ticket_id, disposition, reviewed_by, created_at) VALUES (1, 'needs_investigation', 'carol', 'test')"
                    )
            finally:
                other.close()

    monkeypatch.setattr("src.model_registry.locked_cohort", observe_lock)
    registry.promote(candidate, expected_generation=0, actor="alice")
    assert observed == [1]
    FeedbackStore(registry.root.parent / "reviews.db").record_review(
        1, disposition="needs_investigation", reviewed_by="carol"
    )
