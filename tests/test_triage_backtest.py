"""Phase 1 backtest mechanics (scripts/backtest_triage.py) on synthetic files.

The data are synthetic NSL-KDD-shaped rows, not telemetry; no real data file, hold-out
manifest or KDDTest+ is read. Reservation tests build throwaway Git repositories.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import random
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import joblib
import pandas as pd
import pytest

from scripts import backtest_triage as backtest
from src import triage_assessor as assessor
from src.acceptance_v2 import digest
from src.ingest import NSL_KDD_COLUMNS
from src.model_store import load_model_artifact
from src.preprocess import transform_connection
from src.train import score_connection

PATTERNS = {
    "normal": dict(service="http", flag="SF", src_bytes=(200, 900), count=(1, 9), serror=0.0),
    "neptune": dict(service="private", flag="S0", src_bytes=(0, 0), count=(100, 250), serror=1.0),
    "satan": dict(service="other", flag="REJ", src_bytes=(0, 9), count=(20, 90), serror=0.0),
    "guess_passwd": dict(
        service="telnet", flag="RSTO", src_bytes=(90, 140), count=(1, 3), serror=0.0
    ),
    "rootkit": dict(service="telnet", flag="SF", src_bytes=(900, 2500), count=(1, 3), serror=0.0),
}
MIX = {"normal": 560, "neptune": 380, "satan": 160, "guess_passwd": 60, "rootkit": 40}


def _line(label: str, rng: random.Random, **overrides) -> str:
    pattern = PATTERNS[label]
    values = {column: 0 for column in NSL_KDD_COLUMNS}
    values.update(protocol_type="tcp", service=pattern["service"], flag=pattern["flag"])
    values.update(
        src_bytes=rng.randint(*pattern["src_bytes"]),
        dst_bytes=rng.randint(0, 20_000),
        count=rng.randint(*pattern["count"]),
        serror_rate=pattern["serror"],
        same_srv_rate=1.0,
        label=label,
        difficulty=20,
    )
    values.update(overrides)
    return ",".join(str(values[column]) for column in NSL_KDD_COLUMNS)


@pytest.fixture(scope="module")
def data(tmp_path_factory) -> SimpleNamespace:
    return _make_data(tmp_path_factory.mktemp("triage-data"), seed=20261205)


def _write_manifest(path: Path, train: Path, held_out: list, **changes) -> Path:
    manifest = {
        "source_sha256": backtest.sha256_file(train),
        "indices": held_out,
        "rows": len(held_out),
        "indices_sha256": digest(held_out),
        **changes,
    }
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def _make_data(root: Path, seed: int, odd_label: str | None = None) -> SimpleNamespace:
    root.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    lines = [_line(label, rng) for label, count in MIX.items() for _ in range(count)]
    lines += lines[:240:2]  # exact duplicates, some of which straddle fit and development
    rng.shuffle(lines)
    if odd_label:  # a label that no family mapping knows
        lines[0] = lines[0].rsplit(",", 2)[0] + f",{odd_label},20"
    held_out = sorted(rng.sample(range(1, len(lines)), len(lines) // 10))
    train = root / "train.txt"
    train.write_text("\n".join(lines) + "\n", encoding="utf-8")
    manifest = _write_manifest(root / "manifest.json", train, held_out)
    in_d = [line for index, line in enumerate(lines) if index not in set(held_out)]
    test_lines = [_line(label, rng) for label, count in MIX.items() for _ in range(count // 4)]
    test_lines += in_d[:25]  # rows equal to D rows are dropped from the shift arm
    test_lines.append(_line("normal", rng, service="gopher"))  # unknown to the encoder
    test = root / "test.txt"
    test.write_text("\n".join(test_lines) + "\n", encoding="utf-8")
    return SimpleNamespace(train=train, manifest=manifest, test=test, lines=lines, held=held_out)


def _develop(data, out: Path, *extra: str) -> int:
    return backtest.main(
        [
            "develop",
            "--train",
            str(data.train),
            "--manifest",
            str(data.manifest),
            "--artifact-dir",
            str(out / "models" / "triage_reference"),
            "--output-dir",
            str(out / "records"),
            *extra,
        ]
    )


def _detector(out: Path, record: dict) -> Path:
    directory = out / "models" / "triage_reference"
    return backtest.artifact_file(directory, record["policy"]["reference"]["sha256"])


def _record(out: Path) -> dict:
    return json.loads((out / "records" / backtest.DEVELOPMENT_RECORD).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def developed(data, tmp_path_factory) -> SimpleNamespace:
    out = tmp_path_factory.mktemp("triage-develop")
    assert _develop(data, out) == 0
    record = _record(out)
    return SimpleNamespace(
        out=out,
        records=out / "records",
        record=record,
        artifact=_detector(out, record),
        artifact_dir=out / "models" / "triage_reference",
    )


# ------------------------------------------------------------------- development part


def test_hold_out_lines_are_skipped_while_parsing_and_the_source_is_checked(tmp_path):
    valid = ",".join(["0", "tcp", "http", "SF"] + ["0"] * 37 + ["normal", "20"])
    malformed = ",".join(["sentinel"] * 60)
    held_out = [1, 4, 6]
    lines = [malformed if index in held_out else valid for index in range(10)]
    train = tmp_path / "train.txt"
    train.write_text("\n".join(lines) + "\n", encoding="utf-8")
    manifest = _write_manifest(tmp_path / "manifest.json", train, held_out)
    development, _ = backtest.load_development(train, manifest)
    assert len(development) == 7
    assert not development.isin(["sentinel"]).any().any()
    _write_manifest(manifest, train, [], source_sha256="0" * 64)
    with pytest.raises(backtest.BacktestError, match="does not match"):
        backtest.load_development(train, manifest)


@pytest.mark.parametrize(
    "indices, changes, message",
    [
        ([1, 4, 6], {"indices_sha256": "0" * 64}, "count and digest"),
        ([1, 4, 6], {"rows": 2}, "count and digest"),
        ([1, 4, 10], {}, "inside the file"),  # the file has lines 0-9
        ([-1, 4], {}, "inside the file"),
        ([4, 1], {}, "increasing order"),
        ([1, 1, 4], {}, "increasing order"),
        ([1, True], {}, "inside the file"),
    ],
)
def test_a_manifest_that_does_not_validate_is_refused_before_parsing(
    tmp_path, monkeypatch, indices, changes, message
):
    train = tmp_path / "train.txt"
    train.write_text("".join(f"line {index}\n" for index in range(10)), encoding="utf-8")
    manifest = _write_manifest(tmp_path / "manifest.json", train, indices, **changes)
    monkeypatch.setattr(pd, "read_csv", lambda *a, **k: pytest.fail("parsed before validation"))
    with pytest.raises(backtest.BacktestError, match=message):
        backtest.load_development(train, manifest)


def test_the_real_training_file_needs_the_approved_manifest(data, monkeypatch):
    """Matching its own source digest does not make a manifest the approved one."""

    monkeypatch.setattr(backtest, "KDDTRAIN_SHA256", backtest.sha256_file(data.train))
    with pytest.raises(backtest.BacktestError, match="approved hold-out manifest"):
        backtest.load_development(data.train, data.manifest)
    monkeypatch.setattr(backtest, "APPROVED_MANIFEST_SHA256", backtest.sha256_file(data.manifest))
    development, _ = backtest.load_development(data.train, data.manifest)
    assert len(development) == len(data.lines) - len(data.held)


def test_labels_outside_the_five_families_stop_the_run(tmp_path):
    unlabelled = _make_data(tmp_path / "data", seed=3, odd_label="mysteryattack")
    out = tmp_path / "out"
    with pytest.raises(backtest.BacktestError, match="outside the five families: mysteryattack"):
        _develop(unlabelled, out)
    assert not out.exists(), "nothing is fitted or written"
    with pytest.raises(ValueError, match="outside the five families"):
        assessor.assess({"cells": {}}, ["x"], ["unknown"], ["unknown_service"])


def test_split_drops_rows_equal_to_fit_and_keeps_identities_in_one_half(data):
    parts = backtest.development_parts(data.train, data.manifest)
    summary = parts["summary"]
    calibration, evaluation = set(parts["calibration_ids"]), set(parts["evaluation_ids"])

    assert summary["development_rows"] == len(data.lines) - len(data.held)
    assert summary["dropped_equal_to_fit"]["rows"] > 0
    assert not calibration & evaluation
    assert not set(parts["fit_ids"]) & (calibration | evaluation)
    assert (
        summary["calibration"]["rows"]
        + summary["evaluation"]["rows"]
        + summary["dropped_equal_to_fit"]["rows"]
        + summary["dropped_unhashable"]
        == summary["check_rows"]
    )
    assert summary["calibration"]["groups"] == len(calibration)
    # The same identity rule drives the split and the identity-level figures.
    assert parts["evaluation_ids"] == backtest.identities(parts["evaluation"])


def test_development_record_identity_and_contents(developed):
    record = developed.record
    assert backtest.verified(record, "development") is record
    assert record["policy_sha256"] == assessor.policy_sha256(record["policy"])
    assert record["policy"]["reference"]["sha256"] == backtest.sha256_file(developed.artifact)
    assert record["implementation"] == backtest.implementation()
    assert record["implementation"]["implementation_id"] == digest(
        {
            key: value
            for key, value in record["implementation"].items()
            if key != "implementation_id"
        }
    )
    assert set(record["development_ship_check"]["checks"]) == {
        "rows.escape_share",
        "rows.attack_clearance",
        "identities.escape_share",
        "identities.attack_clearance",
    }
    summary = (developed.records / backtest.DEVELOPMENT_SUMMARY).read_text(encoding="utf-8")
    assert record["record_id"] in summary and "Policy cells" in summary
    # The record was read back from JSON (sorted keys): the text must not depend on order.
    assert backtest.development_summary(record) == summary


def test_a_rerun_replays_with_the_frozen_detector_and_never_refits(
    data, developed, tmp_path, capsys, monkeypatch
):
    """Refitting need not give the same bytes (Codex saw RF padding bytes differ on
    Windows), so a rerun verifies and reuses the saved detector instead."""

    out = tmp_path / "copy"
    shutil.copytree(developed.out, out)
    record_path = out / "records" / backtest.DEVELOPMENT_RECORD
    summary_path = out / "records" / backtest.DEVELOPMENT_SUMMARY
    artifact = _detector(out, developed.record)
    original, artifact_bytes = record_path.read_text(encoding="utf-8"), artifact.read_bytes()
    summary = summary_path.read_text(encoding="utf-8")
    monkeypatch.setattr(backtest, "fit_reference", lambda *a: pytest.fail("replay refitted"))

    assert _develop(data, out) == 0
    assert "replayed with its frozen detector" in capsys.readouterr().out
    assert (record_path.read_text(encoding="utf-8"), artifact.read_bytes()) == (
        original,
        artifact_bytes,
    )

    tampered = json.loads(original)
    tampered["split"]["fit_rows"] += 1
    record_path.write_text(json.dumps(backtest.with_identity(tampered)), encoding="utf-8")
    with pytest.raises(backtest.BacktestError, match="Replay with the frozen reference"):
        _develop(data, out)
    record_path.write_text(original, encoding="utf-8")
    with pytest.raises(backtest.BacktestError, match="not fitted on these fit rows"):
        _develop(_make_data(tmp_path / "other-data", seed=7), out)  # other data, same detector
    artifact.write_bytes(artifact_bytes + b"\0")
    with pytest.raises(backtest.BacktestError, match="does not match the record's SHA-256"):
        _develop(data, out)
    artifact.write_bytes(artifact_bytes)
    # The summary is a view of the verified record: a stale one is rewritten.
    summary_path.write_text("edited\n", encoding="utf-8")
    assert _develop(data, out) == 0
    assert "summary rewritten" in capsys.readouterr().out
    assert summary_path.read_text(encoding="utf-8") == summary
    assert record_path.read_text(encoding="utf-8") == original


@pytest.mark.parametrize("serialised", ["as_this_platform_does", "differently"])
def test_replace_fits_afresh_and_records_new_evidence(
    data, developed, tmp_path, monkeypatch, serialised
):
    """A refit on identical inputs may serialise to the same bytes or not (Codex saw
    different bytes on Windows). Either way the earlier detector stays, unchanged, and
    the new record replays its own detector. "differently" forces the second case on
    every platform by saving with another compression level: a valid artifact whose
    bytes differ."""

    out = tmp_path / "copy"
    shutil.copytree(developed.out, out)
    previous = _detector(out, developed.record)
    previous_bytes = previous.read_bytes()
    fits = []
    real_fit = backtest.fit_reference
    monkeypatch.setattr(backtest, "fit_reference", lambda *a: fits.append(1) or real_fit(*a))
    if serialised == "differently":
        monkeypatch.setattr(
            backtest, "save_model_artifact", lambda ref, path: joblib.dump(ref, path, compress=1)
        )

    assert _develop(data, out, "--replace") == 0
    record = backtest.verified(_record(out), "development")
    artifact = _detector(out, record)
    assert fits == [1]
    assert record["policy"]["reference"]["sha256"] == backtest.sha256_file(artifact)
    stored = {path.name for path in artifact.parent.iterdir()}
    assert stored == {previous.name, artifact.name}  # one file if the bytes match, else two
    if serialised == "differently":
        assert len(stored) == 2
    assert previous.read_bytes() == previous_bytes
    # Whatever bytes the fit produced, the next run replays them without refitting.
    assert _develop(data, out) == 0
    assert fits == [1]


@pytest.mark.parametrize("failing", [backtest.DEVELOPMENT_RECORD, backtest.DEVELOPMENT_SUMMARY])
def test_a_failed_publication_never_strands_the_earlier_record(
    data, developed, tmp_path, monkeypatch, failing
):
    """A fresh fit on other data fails while publishing. The earlier record must still
    replay with its own detector, and nothing it relies on may have changed."""

    out = tmp_path / "copy"
    shutil.copytree(developed.out, out)
    before = {path: path.read_bytes() for path in out.rglob("*") if path.is_file()}
    publish = backtest.publish_text

    def failing_publish(path: Path, text: str) -> None:
        if path.name == failing:
            raise PermissionError(f"injected failure writing {path.name}")
        publish(path, text)

    other = _make_data(tmp_path / "other-data", seed=7)
    monkeypatch.setattr(backtest, "publish_text", failing_publish)
    with pytest.raises(PermissionError):
        _develop(other, out, "--replace")
    monkeypatch.setattr(backtest, "publish_text", publish)

    changed = {path.name for path, content in before.items() if path.read_bytes() != content}
    # The record is published last before the summary: if it failed, nothing changed;
    # if only the summary failed, the new record is the one evidence that changed.
    published = set() if failing == backtest.DEVELOPMENT_RECORD else {backtest.DEVELOPMENT_RECORD}
    assert changed == published
    detectors = sorted(path.name for path in (out / "models" / "triage_reference").iterdir())
    assert developed.artifact.name in detectors and len(detectors) == 2
    if failing == backtest.DEVELOPMENT_RECORD:
        assert _develop(data, out) == 0  # the earlier record replays with its own detector
    else:
        assert _develop(other, out) == 0  # the new record replays; its summary is rewritten
        assert backtest.development_summary(_record(out)) == (
            out / "records" / backtest.DEVELOPMENT_SUMMARY
        ).read_text(encoding="utf-8")


def test_a_fresh_fit_never_touches_existing_detector_files(data, developed, tmp_path):
    """No record in a new output directory, but detectors already stored: they stay."""

    out = tmp_path / "fresh"
    directory = out / "models" / "triage_reference"
    directory.mkdir(parents=True)
    existing = {
        directory / f"{'0' * 64}.joblib": b"an earlier detector",
        directory / developed.artifact.name: developed.artifact.read_bytes(),
    }
    for path, content in existing.items():
        path.write_bytes(content)
    assert _develop(data, out) == 0
    assert all(path.read_bytes() == content for path, content in existing.items())
    assert backtest.verified(_record(out), "development")


def test_a_stored_detector_is_never_replaced(tmp_path, monkeypatch):
    """Detectors are stored under their own digest: an existing file is kept when it
    holds those bytes, and refused, untouched, when it does not."""

    content = b"synthetic detector bytes"
    name = f"{hashlib.sha256(content).hexdigest()}.joblib"
    monkeypatch.setattr(
        backtest, "save_model_artifact", lambda _ref, path: path.write_bytes(content)
    )
    directory = tmp_path / "triage_reference"
    directory.mkdir()
    (directory / name).write_bytes(b"something else")
    with pytest.raises(backtest.BacktestError, match="does not hold the bytes"):
        backtest.publish_reference(object(), directory)
    assert (directory / name).read_bytes() == b"something else"
    (directory / name).write_bytes(content)
    assert backtest.publish_reference(object(), directory) == name.removesuffix(".joblib")
    assert sorted(path.name for path in directory.iterdir()) == [name]


def test_inputs_are_parsed_from_the_bytes_that_were_checked(data, developed, monkeypatch):
    """Each input is read once; parsing never reopens a path that was hashed."""

    reads: list[str] = []
    read_bytes = Path.read_bytes
    monkeypatch.setattr(
        Path, "read_bytes", lambda self: reads.append(self.name) or read_bytes(self)
    )
    read_csv = pd.read_csv

    def snapshot_only(source, *args, **kwargs):
        assert isinstance(source, io.BytesIO), f"parsed {source!r} instead of a snapshot"
        return read_csv(source, *args, **kwargs)

    monkeypatch.setattr(pd, "read_csv", snapshot_only)
    joblib_load = backtest.joblib.load

    def load_snapshot(source, *args, **kwargs):
        assert isinstance(source, io.BytesIO), f"unpickled {source!r} instead of a snapshot"
        return joblib_load(source, *args, **kwargs)

    monkeypatch.setattr(backtest.joblib, "load", load_snapshot)
    backtest.development_parts(data.train, data.manifest)
    backtest.load_reference(
        developed.artifact_dir, developed.record["policy"]["reference"]["sha256"]
    )
    assert sorted(reads) == sorted(["train.txt", "manifest.json", developed.artifact.name])


def test_the_reference_detector_is_written_only_to_backtest_owned_storage(
    data, tmp_path, monkeypatch
):
    sentinel = b"active console model"
    models = tmp_path / "models"
    legacy = models / "soc_model.joblib"
    models.mkdir()
    legacy.write_bytes(sentinel)
    registry = tmp_path / "registry"
    monkeypatch.setenv("SOC_MODEL_REGISTRY", str(registry))
    refused = [models, registry / "candidate" / "triage_reference"]
    link = tmp_path / "linked" / "triage_reference"
    link.parent.mkdir()
    try:
        link.symlink_to(models, target_is_directory=True)
        refused.append(link)
    except OSError:  # pragma: no cover - symlinks can need privileges on Windows
        pass
    for target in refused:
        with pytest.raises(backtest.BacktestError, match="live only in|model registry"):
            backtest.main(
                [
                    "develop",
                    "--train",
                    str(data.train),
                    "--manifest",
                    str(data.manifest),
                    "--artifact-dir",
                    str(target),
                    "--output-dir",
                    str(tmp_path / "records"),
                ]
            )
    assert legacy.read_bytes() == sentinel and sorted(models.iterdir()) == [legacy]
    assert not registry.exists() and not (tmp_path / "records").exists()


def test_reference_scores_equal_score_connection(data, developed):
    reference = load_model_artifact(developed.artifact)
    frame = backtest.development_parts(data.train, data.manifest)["evaluation"].head(25)
    for signals, (_, row) in zip(assessor.reference_signals(frame, reference), frame.iterrows()):
        _, scaled = transform_connection(row, reference)
        single = score_connection(reference, scaled)
        assert signals.reason == single.alert_reason
        assert signals.rf_score == pytest.approx(single.rf_anomaly_confidence, abs=1e-12)
        assert signals.if_risk == pytest.approx(single.isolation_risk, abs=1e-12)


def test_rows_the_reference_cannot_score_are_unsupported(developed):
    reference = load_model_artifact(developed.artifact)
    rng = random.Random(1)
    rows = [
        _line("normal", rng),
        _line("normal", rng, service="gopher"),
        _line("normal", rng, src_bytes="inf"),
    ]
    frame = pd.read_csv(io.StringIO("\n".join(rows)), names=NSL_KDD_COLUMNS)
    frame["attack_family"] = "normal"
    signals = assessor.reference_signals(frame, reference)
    assert isinstance(signals[0], assessor.Signals)
    assert signals[1:] == ["unknown_service", "non_finite"]
    outcomes = assessor.assess(
        developed.record["policy"], ["a", "b", None], ["normal"] * 3, signals
    )
    assert [o.verdict for o in outcomes][1:] == ["unsupported", "unsupported"]
    assert assessor.arm_metrics(outcomes)["unsupported"] == {"non_finite": 1, "unknown_service": 1}


# ----------------------------------------------------------------------- reservations


def _git(repo: Path, *args: str, date: str | None = None) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Synthetic Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Synthetic Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }
    if date:
        env.update(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
    result = subprocess.run(
        ["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True
    )
    return result.stdout


def _repo(path: Path) -> Path:
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "commit.gpgsign", "false")
    _commit(path, {"README.md": "fixture\n"}, "root")
    return path


def _commit(repo: Path, files: dict[str, str], message: str, date: str | None = None) -> str:
    for name, text in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message, date=date)
    return _git(repo, "rev-parse", "HEAD").strip()


def _approval(record_id: str, shift_sha256: str) -> str:
    return f"Triage shift approval: development_record_id={record_id} shift_sha256={shift_sha256}"


def _approve(repo: Path, *lines: str, date: str | None = None) -> str:
    path = repo / backtest.APPROVALS
    existing = path.read_text(encoding="utf-8") if path.exists() else "# Approvals\n"
    return _commit(
        repo,
        {backtest.APPROVALS: existing + "".join(f"{line}\n" for line in lines)},
        "approve",
        date,
    )


A, B, C = (_approval(char * 64, "f" * 64) for char in "abc")


def test_binding_reservation_follows_first_parent_order_not_timestamps(tmp_path):
    repo = _repo(tmp_path / "repo")
    first = _approve(repo, A, date="2031-01-01T00:00:00+00:00")
    second = _approve(repo, B, date="2020-01-01T00:00:00+00:00")
    assert backtest.reservations(repo) == [
        {"line": A, "commit": first, "status": "binding"},
        {"line": B, "commit": second, "status": "exploratory"},
    ]


def test_two_lines_in_the_first_approval_commit_bind_nothing(tmp_path):
    repo = _repo(tmp_path / "repo")
    _approve(repo, A, B)
    _approve(repo, C)
    assert [entry["status"] for entry in backtest.reservations(repo)] == [
        "ambiguous",
        "ambiguous",
        "exploratory",
    ]


def test_a_line_only_on_a_branch_is_no_reservation_until_merged(tmp_path):
    repo = _repo(tmp_path / "repo")
    _git(repo, "switch", "-q", "-c", "approval")
    _approve(repo, A)
    _git(repo, "switch", "-q", "main")
    assert backtest.reservations(repo) == []
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge approval", "approval")
    merge = _git(repo, "rev-parse", "HEAD").strip()
    assert backtest.reservations(repo) == [{"line": A, "commit": merge, "status": "binding"}]


# ------------------------------------------------------------------------ shift part


def _shift_repo(tmp_path: Path, developed) -> Path:
    repo = _repo(tmp_path / "repo")
    record = (developed.records / backtest.DEVELOPMENT_RECORD).read_text(encoding="utf-8")
    _commit(
        repo, {f"{backtest.RECORD_DIR.as_posix()}/{backtest.DEVELOPMENT_RECORD}": record}, "record"
    )
    return repo


def _shift(repo: Path, data, artifact: Path) -> int:
    """Run the shift part with the detector directory that holds ``artifact``."""

    return backtest.main(
        [
            "shift",
            "--test",
            str(data.test),
            "--train",
            str(data.train),
            "--manifest",
            str(data.manifest),
            "--artifact-dir",
            str(artifact.parent),
            "--repo",
            str(repo),
        ]
    )


def _this_line(data, developed) -> str:
    return _approval(developed.record["record_id"], backtest.sha256_file(data.test))


def _written(repo: Path) -> list[Path]:
    return sorted((repo / backtest.RECORD_DIR).glob("shift_*"))


def test_shift_refuses_without_an_approval_naming_this_record_and_file(data, developed, tmp_path):
    repo = _shift_repo(tmp_path, developed)
    with pytest.raises(backtest.BacktestError, match="No approval line"):
        _shift(repo, data, developed.artifact)
    _approve(repo, _approval("d" * 64, backtest.sha256_file(data.test)))
    _approve(repo, _approval(developed.record["record_id"], "e" * 64))
    with pytest.raises(backtest.BacktestError, match="No approval line"):
        _shift(repo, data, developed.artifact)
    assert _written(repo) == []


def test_shift_refuses_off_main_with_tracked_changes_or_detached(data, developed, tmp_path):
    repo = _shift_repo(tmp_path, developed)
    _approve(repo, _this_line(data, developed))
    _git(repo, "switch", "-q", "-c", "elsewhere")
    with pytest.raises(backtest.BacktestError, match="only on main"):
        _shift(repo, data, developed.artifact)
    _git(repo, "switch", "-q", "main")
    (repo / "README.md").write_text("changed\n", encoding="utf-8")
    with pytest.raises(backtest.BacktestError, match="tracked changes"):
        _shift(repo, data, developed.artifact)
    _git(repo, "checkout", "-q", "--", "README.md")
    _git(repo, "checkout", "-q", "--detach")
    with pytest.raises(backtest.BacktestError, match="only on main"):
        _shift(repo, data, developed.artifact)
    assert _written(repo) == []


def test_shift_refuses_a_changed_implementation_or_reference(
    data, developed, tmp_path, monkeypatch
):
    repo = _shift_repo(tmp_path, developed)
    _approve(repo, _this_line(data, developed))
    real_libraries = backtest.libraries
    with monkeypatch.context() as patch:
        patch.setattr(backtest, "libraries", lambda: {**real_libraries(), "scikit-learn": "0"})
        with pytest.raises(backtest.BacktestError, match="implementation differs"):
            _shift(repo, data, developed.artifact)
    code = tmp_path / "code"
    for name in backtest.IMPLEMENTATION_FILES:
        (code / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(backtest.PROJECT_ROOT / name, code / name)
    with (code / "src" / "train.py").open("a", encoding="utf-8") as scoring_file:
        scoring_file.write("# changed\n")
    with monkeypatch.context() as patch:
        patch.setattr(backtest, "PROJECT_ROOT", code)
        with pytest.raises(backtest.BacktestError, match="implementation differs"):
            _shift(repo, data, developed.artifact)
    other = tmp_path / "other" / "triage_reference" / developed.artifact.name
    other.parent.mkdir(parents=True)
    other.write_bytes(developed.artifact.read_bytes() + b"\0")
    with pytest.raises(backtest.BacktestError, match="does not match the record"):
        _shift(repo, data, other)
    assert _written(repo) == []


def test_shift_refuses_a_test_file_that_loads_with_other_column_types(data, developed, tmp_path):
    """Equal inputs must hash equally: 1 and 1.0 would not, so the column types of both
    files must match before any KDDTest+ row is dropped or scored."""

    repo = _shift_repo(tmp_path, developed)
    odd = tmp_path / "test.txt"
    lines = data.test.read_text(encoding="utf-8").splitlines()
    odd.write_text("\n".join([lines[0].replace("0,", "0.5,", 1), *lines[1:]]) + "\n", "utf-8")
    _approve(repo, _approval(developed.record["record_id"], backtest.sha256_file(odd)))
    shifted = SimpleNamespace(test=odd, train=data.train, manifest=data.manifest)
    with pytest.raises(backtest.BacktestError, match="other types"):
        _shift(repo, shifted, developed.artifact)
    assert _written(repo) == []


def test_shift_scores_the_kddtest_snapshot_it_hashed(data, developed, tmp_path, monkeypatch):
    repo = _shift_repo(tmp_path, developed)
    _approve(repo, _this_line(data, developed))
    read_csv, sources = pd.read_csv, []

    def snapshot_only(source, *args, **kwargs):
        sources.append(source)
        assert isinstance(source, io.BytesIO), f"parsed {source!r} instead of a snapshot"
        return read_csv(source, *args, **kwargs)

    monkeypatch.setattr(pd, "read_csv", snapshot_only)
    assert _shift(repo, data, developed.artifact) == 0
    assert len(sources) == 2  # D's training file and KDDTest+


def test_shift_refuses_test_labels_outside_the_five_families(data, developed, tmp_path):
    repo = _shift_repo(tmp_path, developed)
    odd = tmp_path / "test.txt"
    lines = data.test.read_text(encoding="utf-8").splitlines()
    lines[0] = lines[0].rsplit(",", 2)[0] + ",mysteryattack,20"
    odd.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _approve(repo, _approval(developed.record["record_id"], backtest.sha256_file(odd)))
    shifted = SimpleNamespace(test=odd, train=data.train, manifest=data.manifest)
    with pytest.raises(backtest.BacktestError, match="KDDTest\\+ has 1 rows outside"):
        _shift(repo, shifted, developed.artifact)
    assert _written(repo) == []


def test_shift_writes_its_record_once_and_replays_the_committed_one(
    data, developed, tmp_path, capsys
):
    repo = _shift_repo(tmp_path, developed)
    line = _this_line(data, developed)
    approval_commit = _approve(repo, line)
    assert _shift(repo, data, developed.artifact) == 0
    name = (backtest.RECORD_DIR / backtest.shift_record_name(line)).as_posix()
    written = (repo / name).read_text(encoding="utf-8")
    record = backtest.verified(json.loads(written), "shift")
    assert (record["approval_line"], record["reservation_commit"]) == (line, approval_commit)
    assert record["reservation_status"] == "binding"
    assert record["development_record_id"] == developed.record["record_id"]
    assert sum(record["dropped_equal_to_d"].values()) == 25
    assert record["shift_arm"]["input_rows"] == record["test_rows"] - 25, "D's rows are not scored"
    assert record["shift_arm"]["unsupported"] == {"unknown_service": 1}
    assert record["ship_decision"]["binding"] is True
    assert record["ship_decision"]["ships"] == (
        record["ship_decision"]["development_passes"] and record["shift_ship_check"]["passes"]
    )
    assert (repo / name).with_suffix(".md").exists()

    assert _shift(repo, data, developed.artifact) == 0  # an interrupted run, repeated
    assert (repo / name).read_text(encoding="utf-8") == written

    _commit(repo, {name: written}, "shift record")
    capsys.readouterr()
    assert _shift(repo, data, developed.artifact) == 0
    assert "Replayed" in capsys.readouterr().out

    def commit_variant(change) -> None:
        variant = json.loads(written)
        change(variant)
        _commit(repo, {name: json.dumps(variant)}, "edit shift record")

    commit_variant(lambda r: r["shift_arm"].update(rows=0))  # altered, identity stale
    with pytest.raises(backtest.BacktestError, match="does not match its record_id"):
        _shift(repo, data, developed.artifact)
    commit_variant(lambda r: r.update(backtest.with_identity({**r, "test_rows": 1})))
    with pytest.raises(backtest.BacktestError, match="Replay differs"):
        _shift(repo, data, developed.artifact)
    commit_variant(
        lambda r: r.update(backtest.with_identity({**r, "reservation_commit": "0" * 40}))
    )
    with pytest.raises(backtest.BacktestError, match="reservation is not on main"):
        _shift(repo, data, developed.artifact)


@pytest.mark.parametrize("binding", [True, False])
def test_only_a_binding_reservation_can_ship(data, developed, tmp_path, monkeypatch, binding):
    """With both arms passing, the binding line ships and a later, exploratory one cannot."""

    passed = {
        "checks": {
            f"{level}.{name}": {
                "limit": limit,
                "denominator": 500,
                "upper_95": 0.001,
                "status": "pass",
            }
            for level in ("rows", "identities")
            for name, limit in assessor.SHIP_LIMITS.items()
        },
        "passes": True,
    }
    passing = backtest.with_identity({**developed.record, "development_ship_check": passed})
    repo = _repo(tmp_path / "repo")
    record_name = f"{backtest.RECORD_DIR.as_posix()}/{backtest.DEVELOPMENT_RECORD}"
    _commit(repo, {record_name: json.dumps(passing)}, "record")
    test_sha256 = backtest.sha256_file(data.test)
    if not binding:
        _approve(repo, _approval("d" * 64, test_sha256))
    line = _approval(passing["record_id"], test_sha256)
    _approve(repo, line)
    monkeypatch.setattr(assessor, "ship_check", lambda arm: passed)

    assert _shift(repo, data, developed.artifact) == 0
    name = repo / backtest.RECORD_DIR / backtest.shift_record_name(line)
    record = json.loads(name.read_text(encoding="utf-8"))
    assert record["reservation_status"] == ("binding" if binding else "exploratory")
    assert record["ship_decision"] == {
        "development_passes": True,
        "shift_passes": True,
        "binding": binding,
        "ships": binding,
    }


def test_shift_record_name_is_derived_from_the_line():
    line = _approval("a" * 64, "b" * 64)
    expected = hashlib.sha256(line.encode("utf-8")).hexdigest()[:16]
    assert backtest.shift_record_name(line) == f"shift_{expected}.json"
