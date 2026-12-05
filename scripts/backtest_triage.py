"""Phase 1 labelled backtest of the triage assessor (docs/triage_assessment_design.md).

develop  Development part, on development data only. D is KDDTrain+ without the E3
         hold-out rows: the manifest is validated (the real KDDTrain+ only with the
         approved manifest bytes; index digest, count, order and bounds) and the
         hold-out lines are skipped while parsing, so no hold-out row is parsed,
         fitted or scored. KDDTest+ is not opened. Every label must map to one of the
         five families. D is split 80/20 as in ADR-002; development rows equal to a
         fit row are dropped; the rest are split into a calibration and an evaluation
         half by input identity. A first run (or --replace) fits the reference
         detector on the fit rows and stores it, immutable, as <SHA-256>.joblib in
         the backtest-owned models/triage_reference/ directory; the record is derived
         from those saved bytes and published last, in one atomic replace, so a
         failure never strands an earlier record without its detector: new evidence.
         A later run replays: it verifies and reuses those bytes, never refits, must
         reproduce the record exactly, and rewrites a stale summary from it. Every
         input is read once and parsed from the bytes that were hashed.
shift    Shift part: scores KDDTest+ once under the owner's approval line. Refuses
         unless it runs at the tip of the local main with no tracked changes, an
         approval line on main's first-parent history names this development record
         and this KDDTest+ file, and the implementation (files, configuration and
         library versions) and the reference detector are the record's. The first
         approval commit is the binding reservation; later lines are exploratory. A
         shift record already committed on main is replayed, never rewritten.

Usage: python -m scripts.backtest_triage develop
       python -m scripts.backtest_triage shift --test data/KDDTest+.txt
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import re
import subprocess
import sys
from collections import Counter
from importlib.metadata import version
from pathlib import Path
from typing import Any
from uuid import uuid4

import joblib
import pandas as pd
from sklearn.model_selection import train_test_split

from src.acceptance_v2 import canonical_json, dataset_identity, digest
from src.ingest import (
    CATEGORICAL_FEATURES,
    MODEL_INPUT_COLUMNS,
    NSL_KDD_COLUMNS,
    TARGET_COLUMN,
    DatasetPaths,
    NslKddDataset,
    add_attack_family,
)
from src.model_store import (
    MODEL_ARTIFACT_FORMAT,
    ModelArtifact,
    create_model_artifact,
    save_model_artifact,
)
from src.preprocess import preprocess_dataset
from src.train import train_models
from src import triage_assessor as assessor

SCHEMA = 1
PROJECT_ROOT = Path(__file__).resolve().parents[1]
RECORD_DIR = Path("docs/evaluation/triage_backtest")
DEVELOPMENT_RECORD = "development_record.json"
DEVELOPMENT_SUMMARY = "development_summary.md"
APPROVALS = (RECORD_DIR / "approvals.md").as_posix()
HOLDOUT_MANIFEST = Path("docs/evaluation/e3_holdout/holdout_rows.json")
# The real KDDTrain+ may only be read through the hold-out manifest committed for E3
# (protocol §7): any other index list could let hold-out rows into D.
KDDTRAIN_SHA256 = "1b86d2f957b33082081bba410fe129b475efebcc13c9014c3f447c8271aadf95"
APPROVED_MANIFEST_SHA256 = "8c88b7531fb7f190a39b61ac8fba98a3a9d65a2bd3479adfcfed5f5a3df77214"
# Each fitted detector is stored once, immutable, as <SHA-256>.joblib in this
# backtest-owned directory; a record names its detector by that digest.
ARTIFACT_DIR_NAME = "triage_reference"
REFERENCE_DIR = Path("models") / ARTIFACT_DIR_NAME
REFERENCE_VERSION = "triage-reference-v1"
SPLIT_SEED = 20261128  # D's fit/development split, as in ADR-002
HALF_SEED = 20261204  # calibration/evaluation halves, by input identity
REFERENCE_SEED = 42
ISOLATION_THRESHOLD = 0.7
IMPLEMENTATION_FILES = (
    "scripts/backtest_triage.py",
    "src/triage_assessor.py",
    "src/acceptance_v2.py",
    "src/ingest.py",
    "src/preprocess.py",
    "src/train.py",
    "src/model_store.py",
)
LIBRARIES = ("imbalanced-learn", "joblib", "numpy", "pandas", "scikit-learn", "scipy")
APPROVAL_LINE = re.compile(
    r"^Triage shift approval: development_record_id=([0-9a-f]{64}) shift_sha256=([0-9a-f]{64})$"
)
CLAIM = (
    "Figures describe the reference detector's own alerts on these rows only, not the "
    "production detector's tickets. Every bound is nominal: it assumes independent "
    "observations."
)


class BacktestError(SystemExit):
    """A refusal or failed check; the message says which."""


def sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def configuration() -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "assessor_version": assessor.ASSESSOR_VERSION,
        "split_seed": SPLIT_SEED,
        "half_seed": HALF_SEED,
        "reference_seed": REFERENCE_SEED,
        "reference_version": REFERENCE_VERSION,
        "isolation_threshold": ISOLATION_THRESHOLD,
        "rf_band_edges": list(assessor.RF_EDGES),
        "if_band_edges": list(assessor.IF_EDGES),
        "likely_attack_at_least_percent": assessor.LIKELY_ATTACK_PERCENT,
        "likely_benign_at_most_percent": assessor.LIKELY_BENIGN_PERCENT,
        "min_cell_rows": assessor.MIN_CELL_ROWS,
        "min_denominator": assessor.MIN_DENOMINATOR,
        "confidence": assessor.CONFIDENCE,
        "ship_limits": dict(assessor.SHIP_LIMITS),
    }


def libraries() -> dict[str, str]:
    return {"python": platform.python_version(), **{name: version(name) for name in LIBRARIES}}


def implementation() -> dict[str, Any]:
    """The files that train, score or label here, with the configuration and library
    versions. Its identity binds an approved development record to this exact code."""

    files = {name: sha256_file(PROJECT_ROOT / name) for name in IMPLEMENTATION_FILES}
    body = {"files": files, "configuration": configuration(), "libraries": libraries()}
    return {"implementation_id": digest(body), **body}


def with_identity(record: dict[str, Any]) -> dict[str, Any]:
    body = {key: value for key, value in record.items() if key != "record_id"}
    return {**body, "record_id": digest(body)}


def verified(record: dict[str, Any], kind: str) -> dict[str, Any]:
    if record.get("schema") != SCHEMA or record.get("kind") != kind:
        raise BacktestError(f"Not a schema {SCHEMA} {kind} record.")
    if with_identity(record)["record_id"] != record.get("record_id"):
        raise BacktestError(f"The {kind} record's content does not match its record_id.")
    return record


def publish_text(path: Path, text: str) -> None:
    """Replace a file in one step: a failed write leaves the previous content intact."""

    path.parent.mkdir(parents=True, exist_ok=True)
    staged = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        staged.write_text(text, encoding="utf-8")
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def json_text(record: dict[str, Any]) -> str:
    return json.dumps(record, indent=2, sort_keys=True) + "\n"


# ------------------------------------------------------------------------------ data


def validated_manifest(train: bytes, manifest_bytes: bytes) -> dict[str, Any]:
    """The hold-out manifest, checked before any data row is parsed. Both arguments
    are the exact bytes that are hashed, validated and then parsed."""

    lines = train.count(b"\n") + (0 if train.endswith(b"\n") or not train else 1)
    train_sha256 = hashlib.sha256(train).hexdigest()
    manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
    if train_sha256 == KDDTRAIN_SHA256 and manifest_sha256 != APPROVED_MANIFEST_SHA256:
        raise BacktestError("The real KDDTrain+ is read only with the approved hold-out manifest.")
    manifest = json.loads(manifest_bytes.decode("utf-8"))
    if train_sha256 != manifest.get("source_sha256"):
        raise BacktestError("KDDTrain+ does not match the hold-out manifest's source digest.")
    indices = manifest.get("indices")
    if not isinstance(indices, list) or not all(
        type(index) is int and 0 <= index < lines for index in indices
    ):
        raise BacktestError("The hold-out indices must be line numbers inside the file.")
    if any(later <= earlier for earlier, later in zip(indices, indices[1:])):
        raise BacktestError("The hold-out indices must be unique and in increasing order.")
    if len(indices) != manifest.get("rows") or digest(indices) != manifest.get("indices_sha256"):
        raise BacktestError("The hold-out indices do not match the manifest's count and digest.")
    return manifest


def require_labelled(frame: pd.DataFrame, name: str) -> None:
    """The backtest's truth must be one of the five families; an unmapped label is not
    an attack by default, so the run stops instead of guessing."""

    unknown = frame[~frame[TARGET_COLUMN].isin(assessor.LABELLED_FAMILIES)]
    if len(unknown):
        labels = ", ".join(sorted(map(str, unknown["label"].unique()))[:5])
        raise BacktestError(f"{name} has {len(unknown)} rows outside the five families: {labels}.")


def load_development(train_path: Path, manifest_path: Path) -> tuple[pd.DataFrame, dict]:
    """D: KDDTrain+ with every hold-out line skipped while parsing. Each file is read
    once; the snapshot that was hashed and validated is the one parsed, and the digests
    returned (under ``"digests"``) are of those snapshots."""

    train, manifest_bytes = train_path.read_bytes(), manifest_path.read_bytes()
    manifest = validated_manifest(train, manifest_bytes)
    held_out = frozenset(manifest["indices"])  # 0-based lines; the file has no header
    frame = pd.read_csv(
        io.BytesIO(train), names=NSL_KDD_COLUMNS, skiprows=lambda line: line in held_out
    )
    frame = add_attack_family(frame)
    require_labelled(frame, "D")
    digests = {
        "train_sha256": hashlib.sha256(train).hexdigest(),
        "holdout_manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
    }
    return frame, {**manifest, "digests": digests}


def identities(frame: pd.DataFrame) -> list[str | None]:
    return [
        assessor.identity_of(values)
        for values in frame[MODEL_INPUT_COLUMNS].itertuples(index=False, name=None)
    ]


def family_counts(frame: pd.DataFrame) -> dict[str, int]:
    return {str(k): int(v) for k, v in sorted(frame[TARGET_COLUMN].value_counts().items())}


def development_parts(train_path: Path, manifest_path: Path) -> dict[str, Any]:
    """D's fit rows and the two development halves, with every count the record keeps."""

    development, manifest = load_development(train_path, manifest_path)
    fit, rest = train_test_split(
        development,
        test_size=0.2,
        random_state=SPLIT_SEED,
        stratify=development[TARGET_COLUMN],
    )
    fit, rest = fit.reset_index(drop=True), rest.reset_index(drop=True)
    fit_ids = identities(fit)
    fit_set = {identity for identity in fit_ids if identity is not None}
    rest_ids = identities(rest)
    equal_to_fit = [identity in fit_set for identity in rest_ids]
    unhashable = [identity is None for identity in rest_ids]
    keep = [not (equal or missing) for equal, missing in zip(equal_to_fit, unhashable)]
    kept, kept_ids = rest[keep].reset_index(drop=True), [i for i, k in zip(rest_ids, keep) if k]

    attack_by_group: dict[str, bool] = {}
    for identity, family in zip(kept_ids, kept[TARGET_COLUMN]):
        attack_by_group[identity] = attack_by_group.get(identity, False) or family != "normal"
    groups = sorted(attack_by_group)
    calibration_groups, evaluation_groups = train_test_split(
        groups,
        test_size=0.5,
        random_state=HALF_SEED,
        stratify=[attack_by_group[group] for group in groups],
    )
    calibration_set, evaluation_set = set(calibration_groups), set(evaluation_groups)
    if calibration_set & evaluation_set:
        raise BacktestError("An input identity is in both halves.")
    in_calibration = [identity in calibration_set for identity in kept_ids]
    calibration = kept[in_calibration].reset_index(drop=True)
    evaluation = kept[[not flag for flag in in_calibration]].reset_index(drop=True)
    calibration_ids = [i for i, flag in zip(kept_ids, in_calibration) if flag]
    evaluation_ids = [i for i, flag in zip(kept_ids, in_calibration) if not flag]

    def half(frame: pd.DataFrame, ids: list[str]) -> dict[str, Any]:
        families: dict[str, set[bool]] = {}
        for identity, family in zip(ids, frame[TARGET_COLUMN]):
            families.setdefault(identity, set()).add(family != "normal")
        return {
            "rows": len(frame),
            "groups": len(families),
            "mixed_label_groups": sum(1 for labels in families.values() if len(labels) == 2),
            "row_counts": family_counts(frame),
        }

    dropped = rest[equal_to_fit]
    summary = {
        "train_sha256": manifest["digests"]["train_sha256"],
        "holdout_manifest_sha256": manifest["digests"]["holdout_manifest_sha256"],
        "holdout_rows_skipped": len(manifest["indices"]),
        "development_rows": len(development),
        "split_seed": SPLIT_SEED,
        "fit_rows": len(fit),
        "fit_counts": family_counts(fit),
        "check_rows": len(rest),
        "dropped_equal_to_fit": {"rows": len(dropped), "row_counts": family_counts(dropped)},
        "dropped_unhashable": int(sum(unhashable)),
        "half_seed": HALF_SEED,
        "calibration": half(calibration, calibration_ids),
        "evaluation": half(evaluation, evaluation_ids),
    }
    return {
        "fit": fit,
        "fit_ids": fit_ids,
        "calibration": calibration,
        "calibration_ids": calibration_ids,
        "evaluation": evaluation,
        "evaluation_ids": evaluation_ids,
        "summary": summary,
    }


# ------------------------------------------------------------------ reference detector


def train_id_of(fit: pd.DataFrame) -> str:
    rows = zip(fit[MODEL_INPUT_COLUMNS].itertuples(index=False, name=None), fit[TARGET_COLUMN])
    return dataset_identity(list(rows))


def fit_reference(parts: dict[str, Any], train_path: Path) -> Any:
    """The canonical path on D's fit rows: random oversampling, both detectors, the 0.7
    IF threshold, seed 42. A fit is new evidence: its saved bytes, not a refit, are what
    every later replay and the shift part use."""

    fit = parts["fit"]
    development = pd.concat([parts["calibration"], parts["evaluation"]], ignore_index=True)
    dataset = NslKddDataset(
        train=fit, test=development, paths=DatasetPaths(train=train_path, test=None)
    )
    data = preprocess_dataset(dataset, use_smote=True, random_state=REFERENCE_SEED)
    models = train_models(data, isolation_threshold=ISOLATION_THRESHOLD)
    return create_model_artifact(
        data=data,
        models=models,
        model_version=REFERENCE_VERSION,
        metadata={"purpose": "triage reference detector", "train_id": train_id_of(fit)},
    )


def reference_identity(reference: Any, fit: pd.DataFrame, sha256: str) -> dict[str, Any]:
    """What the record keeps about the frozen detector, all read from its saved bytes."""

    train_id = train_id_of(fit)
    if reference.metadata.get("train_id") != train_id:
        raise BacktestError("The reference detector was not fitted on these fit rows.")
    return {
        "sha256": sha256,
        "model_version": reference.model_version,
        "train_id": train_id,
        "seed": REFERENCE_SEED,
        "isolation_threshold": float(reference.isolation_threshold),
        "isolation_calibration": {
            "minimum": float(reference.isolation_calibration.minimum),
            "maximum": float(reference.isolation_calibration.maximum),
        },
        "encoder_categories": {
            column: [str(value) for value in categories]
            for column, categories in zip(CATEGORICAL_FEATURES, reference.encoder.categories_)
        },
        "feature_names_sha256": digest(list(reference.feature_names)),
        "scaler_sha256": digest(
            {"mean": reference.scaler.mean_.tolist(), "scale": reference.scaler.scale_.tolist()}
        ),
    }


def artifact_file(directory: Path, sha256: str) -> Path:
    return directory / f"{sha256}.joblib"


def load_reference(directory: Path, expected_sha256: str) -> Any:
    """Load the recorded detector from the bytes that were checked: the file is read
    once, hashed, and unpickled from that same snapshot (a trusted local artifact)."""

    path = artifact_file(directory, expected_sha256)
    if not path.is_file():
        raise BacktestError(f"No reference detector at {path}; fit afresh with --replace.")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected_sha256:
        raise BacktestError("The reference detector does not match the record's SHA-256.")
    reference = joblib.load(io.BytesIO(data))
    if (
        not isinstance(reference, ModelArtifact)
        or reference.format_version != MODEL_ARTIFACT_FORMAT
    ):
        raise BacktestError("The reference detector is not a current model artifact.")
    return reference


def publish_reference(reference: Any, directory: Path) -> str:
    """Store a fresh fit as <SHA-256>.joblib, never replacing any existing file, so
    every earlier record keeps its own detector whatever happens next."""

    directory.mkdir(parents=True, exist_ok=True)
    staged = directory / f".{uuid4().hex}.candidate"
    try:
        save_model_artifact(reference, staged)
        data = staged.read_bytes()
        sha256 = hashlib.sha256(data).hexdigest()
        final = artifact_file(directory, sha256)
        if final.exists():
            if sha256_file(final) != sha256:
                raise BacktestError(f"{final} does not hold the bytes its name promises.")
        else:
            os.replace(staged, final)
    finally:
        staged.unlink(missing_ok=True)
    return sha256


def registry_roots() -> list[Path]:
    roots = [PROJECT_ROOT / "models" / "registry", Path.cwd() / "models" / "registry"]
    if os.environ.get("SOC_MODEL_REGISTRY"):
        roots.append(Path(os.environ["SOC_MODEL_REGISTRY"]))
    return [root.resolve() for root in roots]


def owned_artifact_dir(path: Path) -> Path:
    """Detectors live only in a backtest-owned directory named triage_reference (never
    the console's models folder or a registry, even through a link), as content-named
    files that cannot alias soc_model.joblib or a registry's model.joblib."""

    resolved = path.resolve()
    if path.name != ARTIFACT_DIR_NAME or resolved.name != ARTIFACT_DIR_NAME:
        raise BacktestError(
            f"Reference detectors live only in a directory named {ARTIFACT_DIR_NAME}."
        )
    for root in registry_roots():
        if resolved == root or root in resolved.parents:
            raise BacktestError("Reference detectors never live inside a model registry.")
    return resolved


# ---------------------------------------------------------------------- development


def score_arm(frame: pd.DataFrame, ids: list[str | None], reference: Any, policy: dict):
    signals = assessor.reference_signals(frame, reference)
    return assessor.assess(policy, ids, list(frame[TARGET_COLUMN]), signals)


def build_development_record(
    parts: dict[str, Any], reference: Any, reference_sha256: str
) -> dict[str, Any]:
    """Build the policy on the calibration half and measure it on the evaluation half,
    with the reference detector loaded from its saved, verified bytes."""

    identity = reference_identity(reference, parts["fit"], reference_sha256)
    calibration_signals = assessor.reference_signals(parts["calibration"], reference)
    calibration_pairs = [
        (signal.cell, family != "normal")
        for signal, family in zip(calibration_signals, parts["calibration"][TARGET_COLUMN])
        if isinstance(signal, assessor.Signals)
    ]
    policy = assessor.build_policy(calibration_pairs, reference=identity)
    unsupported = [signal for signal in calibration_signals if isinstance(signal, str)]
    outcomes = score_arm(parts["evaluation"], parts["evaluation_ids"], reference, policy)
    arm = assessor.arm_metrics(outcomes)
    record = {
        "schema": SCHEMA,
        "kind": "development",
        "claim": CLAIM,
        "owner_decisions": {
            "D1": "invariants I1-I8 as written, no per-ticket display in Phase 2 (5 December)",
            "D2": "thresholds 95%/5%, at least 50 calibration rows, ship rule below (5 December)",
            "D3": "history is context only in v1 (5 December)",
            "D7": "phase order 0, 1, 2, 3 (5 December)",
        },
        "split": parts["summary"],
        "calibration": {
            "rows": len(parts["calibration"]),
            "supported_rows": len(calibration_pairs),
            "unsupported": dict(sorted(Counter(unsupported).items())),
        },
        "policy": policy,
        "policy_sha256": assessor.policy_sha256(policy),
        "ship_rule": {
            "limits": dict(assessor.SHIP_LIMITS),
            "bound": "one-sided 95% Clopper-Pearson upper bound",
            "levels": ["rows", "identities"],
            "arms": ["development evaluation half", "binding shift arm"],
            "min_denominator": assessor.MIN_DENOMINATOR,
            "blocking": "a failed bound or no evidence on either arm blocks shipping",
        },
        "development_arm": arm,
        "development_ship_check": assessor.ship_check(arm),
        "implementation": implementation(),
    }
    return with_identity(record)


def summary_lines(record: dict[str, Any], arm_key: str, check_key: str, title: str) -> list:
    arm, check = record[arm_key], record[check_key]
    lines = [f"# {title}", "", f"Record ID: `{record['record_id']}`", "", CLAIM, ""]
    if record["kind"] == "development":
        split = record["split"]
        lines += [
            "## Data",
            "",
            f"- D: {split['development_rows']:,} KDDTrain+ rows; "
            f"{split['holdout_rows_skipped']:,} hold-out lines skipped while parsing.",
            f"- Fit rows {split['fit_rows']:,}; development rows {split['check_rows']:,}, of "
            f"which {split['dropped_equal_to_fit']['rows']:,} equal a fit row and were dropped.",
            f"- Calibration half: {split['calibration']['rows']:,} rows in "
            f"{split['calibration']['groups']:,} identities; evaluation half: "
            f"{split['evaluation']['rows']:,} rows in {split['evaluation']['groups']:,} "
            "identities. No identity is in both.",
            f"- Reference detector `{record['policy']['reference']['sha256']}`; policy "
            f"`{record['policy_sha256']}`.",
            "",
            "## Policy cells (calibration half)",
            "",
            "| Cell | Rows | Attacks | Verdict |",
            "|---|---:|---:|---|",
        ]
        for cell, entry in sorted(record["policy"]["cells"].items()):
            lines.append(
                f"| `{cell}` | {entry['rows']:,} | {entry['attacks']:,} | "
                f"{entry['verdict']} ({entry['basis']}) |"
            )
        lines.append("")
    lines += ["## Figures", "", "| Figure | Rows | Identities |", "|---|---|---|"]

    def text(figure: dict[str, Any]) -> str:
        if figure["status"] != "measured":
            return f"{figure['numerator']}/{figure['denominator']}, insufficient evidence"
        return (
            f"{figure['numerator']:,}/{figure['denominator']:,} = {100 * figure['rate']:.2f}% "
            f"(upper 95%: {100 * figure['upper_95']:.2f}%)"
        )

    for name in ("coverage", "escape_share", "attack_clearance", "false_alarm_share"):
        lines.append(
            f"| {name.replace('_', ' ')} | {text(arm['rows']['overall'][name])} | "
            f"{text(arm['identities']['overall'][name])} |"
        )
    lines.append(
        f"| detector misses | {text(arm['rows']['detector_misses']['missed'])} | "
        f"{text(arm['identities']['detector_misses']['missed'])} |"
    )
    lines += ["", "## Ship rule on this arm", ""]
    # Fixed orders, so the text is the same for a computed record and a loaded one.
    for name in [
        f"{level}.{figure}" for level in ("rows", "identities") for figure in assessor.SHIP_LIMITS
    ]:
        result = check["checks"][name]
        bound = "n/a" if result["upper_95"] is None else f"{100 * result['upper_95']:.2f}%"
        lines.append(
            f"- `{name}`: {result['status']} (upper 95% {bound}, limit "
            f"{100 * result['limit']:.0f}%, denominator {result['denominator']:,})"
        )
    unsupported = ", ".join(
        f"{reason} {count:,}" for reason, count in sorted(arm["unsupported"].items())
    )
    lines += [
        "",
        f"This arm {'passes' if check['passes'] else 'does not pass'} every bound.",
        f"Unsupported rows: {unsupported or 'none'}.",
        "",
    ]
    return lines


def development_summary(record: dict[str, Any]) -> str:
    return "\n".join(
        summary_lines(
            record,
            "development_arm",
            "development_ship_check",
            "Triage backtest: development part",
        )
    )


def refresh_summary(path: Path, record: dict[str, Any]) -> bool:
    """The summary is a view of the verified record; rewrite it when it is stale."""

    text = development_summary(record)
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return False
    publish_text(path, text)
    return True


def develop(args: argparse.Namespace) -> int:
    """Replay an existing record with its frozen detector, or fit afresh (new evidence).

    A fresh fit publishes in an order that keeps the previous evidence whole whatever
    fails: the new detector as a new immutable file, then the record (one atomic
    replace), then its summary. Until the record is replaced, the old record and its
    own detector still replay; after it, a stale summary is rewritten on the next run.
    """

    directory = owned_artifact_dir(args.artifact_dir)
    record_path = args.output_dir / DEVELOPMENT_RECORD
    summary_path = args.output_dir / DEVELOPMENT_SUMMARY
    parts = development_parts(args.train, args.manifest)
    if record_path.exists() and not args.replace:
        existing = verified(json.loads(record_path.read_text(encoding="utf-8")), "development")
        expected = existing["policy"]["reference"]["sha256"]
        record = build_development_record(parts, load_reference(directory, expected), expected)
        if canonical_json(record) != canonical_json(existing):
            raise BacktestError(
                f"Replay with the frozen reference detector differs from {record_path}; "
                "pass --replace to fit afresh and record new evidence."
            )
        rewritten = refresh_summary(summary_path, record)
        print(
            f"Development record replayed with its frozen detector: {record['record_id']}"
            + ("; summary rewritten from the record" if rewritten else "")
        )
        return 0

    sha256 = publish_reference(fit_reference(parts, args.train), directory)
    record = build_development_record(parts, load_reference(directory, sha256), sha256)
    publish_text(record_path, json_text(record))
    refresh_summary(summary_path, record)
    print(
        json.dumps(
            {
                "record_id": record["record_id"],
                "development_passes": record["development_ship_check"]["passes"],
            }
        )
    )
    return 0


# --------------------------------------------------------------------- reservation


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "--no-optional-locks", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise BacktestError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def require_main_tip(repo: Path) -> str:
    """The shift part runs only at the tip of the local main with no tracked changes."""

    if git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip() != "main":
        raise BacktestError("The shift part runs only on main (HEAD is detached or elsewhere).")
    head = git(repo, "rev-parse", "HEAD").strip()
    if head != git(repo, "rev-parse", "refs/heads/main").strip():
        raise BacktestError("HEAD is not the tip of the local main.")
    if git(repo, "status", "--porcelain", "--untracked-files=no").strip():
        raise BacktestError("The working tree has tracked changes; commit or restore them.")
    return head


def file_at(repo: Path, commit: str, path: str) -> str | None:
    if not git(repo, "ls-tree", "--name-only", commit, "--", path).strip():
        return None
    return git(repo, "show", f"{commit}:{path}")


def approval_set(repo: Path, commit: str) -> set[str]:
    text = file_at(repo, commit, APPROVALS)
    if text is None:
        return set()
    return {line.strip() for line in text.splitlines() if APPROVAL_LINE.match(line.strip())}


def reservations(repo: Path) -> list[dict[str, Any]]:
    """Approval lines in the order main's first-parent history introduced them.

    A line belongs to the first first-parent commit whose tree has it and whose first
    parent's tree does not. The first such commit holds the binding reservation, unless
    it introduced several lines: then none binds. Later lines are exploratory. Commit
    timestamps are never read.
    """

    commits = git(repo, "rev-list", "--first-parent", "--reverse", "refs/heads/main").split()
    introduced: list[dict[str, Any]] = []
    seen: set[str] = set()
    previous: set[str] = set()
    for commit in commits:
        current = approval_set(repo, commit)
        new = sorted(line for line in current - previous if line not in seen)
        for line in new:
            introduced.append({"line": line, "commit": commit})
        seen.update(new)
        previous = current
    if introduced:
        first = introduced[0]["commit"]
        first_lines = [entry for entry in introduced if entry["commit"] == first]
        for entry in introduced:
            if entry["commit"] != first:
                entry["status"] = "exploratory"
            else:
                entry["status"] = "binding" if len(first_lines) == 1 else "ambiguous"
    return introduced


def choose_line(entries: list[dict[str, Any]], record_id: str, shift_sha256: str) -> dict:
    """The approval for this record and file: the binding line if it names them, else the
    earliest later line that does. Refuses when no line on main names both."""

    matching = [
        entry
        for entry in entries
        if APPROVAL_LINE.match(entry["line"]).groups() == (record_id, shift_sha256)
    ]
    if not matching:
        raise BacktestError(
            "No approval line on main's first-parent history names this development record "
            "and this KDDTest+ file."
        )
    return next((entry for entry in matching if entry["status"] == "binding"), matching[0])


# --------------------------------------------------------------------------- shift


def shift_record_name(line: str) -> str:
    return f"shift_{hashlib.sha256(line.encode('utf-8')).hexdigest()[:16]}.json"


def build_shift_record(args, development: dict, entry: dict, test_bytes: bytes) -> dict:
    """Score the KDDTest+ snapshot whose digest the approval line names."""

    shift_sha256 = hashlib.sha256(test_bytes).hexdigest()
    parts = development_parts(args.train, args.manifest)
    if parts["summary"] != development["split"]:
        raise BacktestError("D's split differs from the development record's.")
    directory = owned_artifact_dir(args.artifact_dir)
    reference = load_reference(directory, development["policy"]["reference"]["sha256"])
    train_types = parts["fit"][MODEL_INPUT_COLUMNS].dtypes
    test = add_attack_family(pd.read_csv(io.BytesIO(test_bytes), names=NSL_KDD_COLUMNS))
    require_labelled(test, "KDDTest+")
    if not test[MODEL_INPUT_COLUMNS].dtypes.equals(train_types):
        raise BacktestError("KDDTest+ columns load with other types than KDDTrain+'s.")
    test_ids = identities(test)
    known = {
        "fit": set(parts["fit_ids"]),
        "calibration": set(parts["calibration_ids"]),
        "evaluation": set(parts["evaluation_ids"]),
    }
    matched = [
        next((part for part, ids in known.items() if identity in ids), None)
        for identity in test_ids
    ]
    keep = [part is None for part in matched]
    kept = test[keep].reset_index(drop=True)
    kept_ids = [identity for identity, flag in zip(test_ids, keep) if flag]
    outcomes = score_arm(kept, kept_ids, reference, development["policy"])
    arm = assessor.arm_metrics(outcomes)
    check = assessor.ship_check(arm)
    binding = entry["status"] == "binding"
    development_passes = development["development_ship_check"]["passes"]
    record = {
        "schema": SCHEMA,
        "kind": "shift",
        "claim": CLAIM,
        "development_record_id": development["record_id"],
        "approval_line": entry["line"],
        "reservation_commit": entry["commit"],
        "reservation_status": entry["status"],
        "shift_sha256": shift_sha256,
        "implementation_id": development["implementation"]["implementation_id"],
        "policy_sha256": development["policy_sha256"],
        "test_rows": len(test),
        "dropped_equal_to_d": {
            part: sum(1 for value in matched if value == part) for part in known
        },
        "shift_arm": arm,
        "shift_ship_check": check,
        "ship_decision": {
            "development_passes": development_passes,
            "shift_passes": check["passes"],
            "binding": binding,
            "ships": development_passes and check["passes"] and binding,
        },
    }
    return with_identity(record)


def shift(args: argparse.Namespace) -> int:
    repo = args.repo
    require_main_tip(repo)
    record_path = repo / RECORD_DIR / DEVELOPMENT_RECORD
    development = verified(json.loads(record_path.read_text(encoding="utf-8")), "development")
    test_bytes = args.test.read_bytes()  # one snapshot: hashed here, parsed when scored
    shift_sha256 = hashlib.sha256(test_bytes).hexdigest()
    entry = choose_line(reservations(repo), development["record_id"], shift_sha256)
    current = implementation()
    if current["implementation_id"] != development["implementation"]["implementation_id"]:
        raise BacktestError(
            "The implementation differs from the approved record's (files, configuration "
            "or library versions)."
        )
    name = (RECORD_DIR / shift_record_name(entry["line"])).as_posix()
    committed = file_at(repo, "refs/heads/main", name)
    record = build_shift_record(args, development, entry, test_bytes)
    if committed is not None:
        stored = verified(json.loads(committed), "shift")
        history = git(repo, "rev-list", "--first-parent", "refs/heads/main").split()
        if stored["reservation_commit"] not in history:
            raise BacktestError("The committed shift record's reservation is not on main.")
        if canonical_json(stored) != canonical_json(record):
            raise BacktestError("Replay differs from the committed shift record.")
        print(f"Replayed the committed shift record {stored['record_id']}; nothing written.")
        return 0
    publish_text(repo / name, json_text(record))
    summary = summary_lines(record, "shift_arm", "shift_ship_check", "Triage backtest: shift part")
    summary += [f"Reservation: {entry['status']} line in commit `{entry['commit']}`.", ""]
    publish_text((repo / name).with_suffix(".md"), "\n".join(summary))
    print(json.dumps({"record_id": record["record_id"], **record["ship_decision"]}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="part", required=True)
    for name in ("develop", "shift"):
        part = sub.add_parser(name)
        part.add_argument("--train", type=Path, default=Path("data/KDDTrain+.txt"))
        part.add_argument("--manifest", type=Path, default=PROJECT_ROOT / HOLDOUT_MANIFEST)
        part.add_argument("--artifact-dir", type=Path, default=PROJECT_ROOT / REFERENCE_DIR)
    develop_parser, shift_parser = sub.choices["develop"], sub.choices["shift"]
    develop_parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / RECORD_DIR)
    develop_parser.add_argument("--replace", action="store_true")
    shift_parser.add_argument("--test", type=Path, required=True)
    shift_parser.add_argument("--repo", type=Path, default=PROJECT_ROOT)
    args = parser.parse_args(argv)
    return develop(args) if args.part == "develop" else shift(args)


if __name__ == "__main__":
    sys.exit(main())
