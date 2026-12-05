"""Assessor v1 for the shadow-mode triage assessment.

Implements the assessor of ``docs/triage_assessment_design.md`` as pure, deterministic
functions shared by the Phase 1 backtest and, later, the Phase 2 assessor: input
checks, the reference detector's signals and their cell, the calibration policy, the
verdict rule, the rationale text, and the metrics with one-sided 95% Clopper-Pearson
bounds over rows and over distinct input identities. No network, no LLM, no clock.

The verdict says whether an alert is an attack of any family, not whether its family is
right. It is advice for evaluation only: nothing here closes, hides, reorders or labels
a ticket, and nothing here is read by training.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import beta

from src.acceptance_v2 import digest, input_hash
from src.ingest import CATEGORICAL_FEATURES, LABEL_MAP, MODEL_INPUT_COLUMNS
from src.preprocess import transform_connections
from src.train import score_models

ASSESSOR_VERSION = "triage-assessor-v1"
ALERT_REASONS = ("both", "random_forest", "isolation_forest")
# Truth must be one of these; any other label (an unmapped attack name maps to
# "unknown") stops the measurement rather than counting as an attack by default.
LABELLED_FAMILIES = ("normal", "dos", "probe", "r2l", "u2r")
RF_EDGES = (0.5, 0.9)  # RF attack score bands: below 0.5, 0.5 to 0.9, at least 0.9
IF_EDGES = (0.7, 0.9)  # IF risk bands: below 0.7, 0.7 to 0.9, at least 0.9
# D2, set by the owner on 5 December 2026, before anything was scored.
LIKELY_ATTACK_PERCENT = 95
LIKELY_BENIGN_PERCENT = 5
MIN_CELL_ROWS = 50
MIN_DENOMINATOR = 30
CONFIDENCE = 0.95
SHIP_LIMITS = {"escape_share": 0.02, "attack_clearance": 0.01}
NUMERIC_COLUMNS = [column for column in MODEL_INPUT_COLUMNS if column not in CATEGORICAL_FEATURES]


def _band(value: float, edges: tuple[float, float]) -> str:
    if not np.isfinite(value):
        raise ValueError("Reference signals must be finite.")
    low, high = edges
    if value >= high:
        return f"ge_{high}"
    if value >= low:
        return f"{low}_to_{high}"
    return f"lt_{low}"


def alert_reason(rf_alert: bool, if_alert: bool) -> str:
    """The fused rule's reason, as ``score_connection`` names it."""

    if rf_alert and if_alert:
        return "both"
    if rf_alert:
        return "random_forest"
    if if_alert:
        return "isolation_forest"
    return "none"


@dataclass(frozen=True)
class Signals:
    """The reference detector's view of one supported row or ticket."""

    reason: str
    rf_score: float
    if_risk: float

    @property
    def alert(self) -> bool:
        return self.reason != "none"

    @property
    def rf_band(self) -> str:
        return _band(self.rf_score, RF_EDGES)

    @property
    def if_band(self) -> str:
        return _band(self.if_risk, IF_EDGES)

    @property
    def cell(self) -> str:
        return f"{self.reason}/rf_{self.rf_band}/if_{self.if_band}"


def identity_of(values: Sequence[Any]) -> str | None:
    """Protocol §2's input hash of the 41 inputs, or None when they cannot be hashed."""

    try:
        return input_hash(list(values))
    except (TypeError, ValueError):
        return None


def unsupported_reasons(frame: pd.DataFrame, encoder: Any) -> list[str | None]:
    """Per row: None when the reference detector can score it, else the first reason it
    cannot. Mirrors ``transform_connections`` (missing, non-scalar, non-numeric or
    non-finite values) and adds categories the reference encoder has never seen, which
    it would otherwise encode silently as all zeros."""

    if any(column not in frame.columns for column in MODEL_INPUT_COLUMNS):
        return ["missing_fields"] * len(frame)
    values = frame.loc[:, MODEL_INPUT_COLUMNS].reset_index(drop=True)
    reasons: list[str | None] = [None] * len(values)

    def mark(mask: Any, reason: str) -> None:
        for position in np.flatnonzero(np.asarray(mask, dtype=bool)):
            if reasons[position] is None:
                reasons[position] = reason

    containers = (Mapping, list, tuple, set, np.ndarray)
    mark(values.map(lambda value: isinstance(value, containers)).any(axis=1), "non_scalar")
    mark(values.isna().any(axis=1), "missing_value")
    numeric = values[NUMERIC_COLUMNS].apply(pd.to_numeric, errors="coerce")
    mark(numeric.isna().any(axis=1), "non_numeric")
    with np.errstate(invalid="ignore"):
        mark(~np.isfinite(numeric.to_numpy(dtype=float)).all(axis=1), "non_finite")
    for position, column in enumerate(CATEGORICAL_FEATURES):
        known = {str(category) for category in encoder.categories_[position]}
        mark(~values[column].astype(str).isin(known), f"unknown_{column}")
    return reasons


def reference_signals(frame: pd.DataFrame, reference: Any) -> list[Signals | str]:
    """Score every supported row with the reference artifact, in one batch.

    The batch uses ``score_models`` with the artifact's own calibration and threshold,
    so each row's signals equal ``score_connection``'s for the same artifact and row.
    Unsupported rows get their reason instead of signals.
    """

    reasons = unsupported_reasons(frame, reference.encoder)
    results: list[Any] = list(reasons)
    supported = [position for position, reason in enumerate(reasons) if reason is None]
    if not supported:
        return results
    _, scaled = transform_connections(frame.iloc[supported], reference)
    scored = score_models(
        reference.random_forest,
        reference.isolation_forest,
        SimpleNamespace(x_test_scaled=scaled),
        isolation_threshold=reference.isolation_threshold,
        isolation_calibration=reference.isolation_calibration,
    )
    rf_alert = np.asarray(scored.rf_predictions) != LABEL_MAP["normal"]
    if_alert = np.asarray(scored.iso_anomaly).astype(bool)
    for index, position in enumerate(supported):
        results[position] = Signals(
            reason=alert_reason(bool(rf_alert[index]), bool(if_alert[index])),
            rf_score=float(scored.rf_anomaly_confidence[index]),
            if_risk=float(scored.iso_normalized[index]),
        )
    return results


def cell_verdict(cell: str, rows: int, attacks: int) -> tuple[str, str]:
    """D2: at least 95% attacks is likely_attack, at most 5% likely_benign, both on at
    least 50 calibration rows; compared in integers, so no rounding decides a verdict."""

    if cell.startswith("none/"):
        return "inconclusive", "reference_no_alert"
    if rows < MIN_CELL_ROWS:
        return "inconclusive", "small_cell"
    if 100 * attacks >= LIKELY_ATTACK_PERCENT * rows:
        return "likely_attack", "cell_rate"
    if 100 * attacks <= LIKELY_BENIGN_PERCENT * rows:
        return "likely_benign", "cell_rate"
    return "inconclusive", "between_thresholds"


def build_policy(
    calibration: Iterable[tuple[str, bool]], *, reference: Mapping[str, Any]
) -> dict[str, Any]:
    """The frozen policy: each calibration cell's rows, attacks and verdict."""

    counts: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for cell, is_attack in calibration:
        counts[cell][0] += 1
        counts[cell][1] += int(bool(is_attack))
    cells = {}
    for cell in sorted(counts):
        rows, attacks = counts[cell]
        verdict, basis = cell_verdict(cell, rows, attacks)
        cells[cell] = {"rows": rows, "attacks": attacks, "verdict": verdict, "basis": basis}
    return {
        "assessor_version": ASSESSOR_VERSION,
        "rf_band_edges": list(RF_EDGES),
        "if_band_edges": list(IF_EDGES),
        "likely_attack_at_least_percent": LIKELY_ATTACK_PERCENT,
        "likely_benign_at_most_percent": LIKELY_BENIGN_PERCENT,
        "min_cell_rows": MIN_CELL_ROWS,
        "reference": dict(reference),
        "cells": cells,
    }


def policy_sha256(policy: Mapping[str, Any]) -> str:
    return digest(dict(policy))


def verdict(policy: Mapping[str, Any], signals: Signals | str) -> tuple[str, str]:
    """The verdict and its basis for one row or ticket."""

    if isinstance(signals, str):
        return "unsupported", signals
    if not signals.alert:
        return "inconclusive", "reference_no_alert"
    entry = policy["cells"].get(signals.cell)
    if entry is None:  # no calibration rows at all
        return "inconclusive", "small_cell"
    return entry["verdict"], entry["basis"]


_REASON_TEXT = {
    "both": "RF and IF both alert",
    "random_forest": "only the RF alerts",
    "isolation_forest": "only the IF alerts",
    "none": "neither detector alerts",
}
_BAND_TEXT = {
    "lt_0.5": "below 0.5",
    "0.5_to_0.9": "0.5-0.9",
    "lt_0.7": "below 0.7",
    "0.7_to_0.9": "0.7-0.9",
    "ge_0.9": "at least 0.9",
}


def rationale(policy: Mapping[str, Any], signals: Signals | str) -> str:
    """Deterministic text from the signals and the cell; never a per-ticket probability."""

    outcome, basis = verdict(policy, signals)
    if isinstance(signals, str):
        return f"Unsupported: {basis}. The reference detector cannot score this record."
    entry = policy["cells"].get(signals.cell, {"rows": 0, "attacks": 0})
    rows, attacks = entry["rows"], entry["attacks"]
    calibration = (
        f"Calibration: {100 * attacks / rows:.1f}% attacks, n = {rows:,}"
        if rows
        else "Calibration: n = 0"
    )
    lead = {
        "likely_attack": "Likely attack.",
        "likely_benign": "Likely benign.",
        "inconclusive": "Inconclusive.",
    }[outcome]
    detail = {
        "reference_no_alert": " The reference detector does not alert.",
        "small_cell": f" Fewer than {MIN_CELL_ROWS} calibration rows in this cell.",
        "between_thresholds": " The cell's attack rate lies between the thresholds.",
        "cell_rate": "",
    }[basis]
    return (
        f"{lead}{detail} The reference detector: {_REASON_TEXT[signals.reason]}; "
        f"RF attack score {signals.rf_score:.2f} (band {_BAND_TEXT[signals.rf_band]}); "
        f"IF risk {signals.if_risk:.2f} (band {_BAND_TEXT[signals.if_band]}). {calibration}."
    )


# ----------------------------------------------------------------------------- metrics


def upper_bound(successes: int, trials: int) -> float:
    """One-sided 95% Clopper-Pearson upper bound on a proportion."""

    if trials <= 0 or not 0 <= successes <= trials:
        raise ValueError("A bound needs 0 <= successes <= trials and trials > 0.")
    if successes == trials:
        return 1.0
    return float(beta.ppf(CONFIDENCE, successes + 1, trials - successes))


def measured(numerator: int, denominator: int) -> dict[str, Any]:
    """A rate with its bound, or "insufficient evidence" below 30 in the denominator."""

    if denominator < MIN_DENOMINATOR:
        return {
            "numerator": numerator,
            "denominator": denominator,
            "rate": None,
            "upper_95": None,
            "status": "insufficient_evidence",
        }
    return {
        "numerator": numerator,
        "denominator": denominator,
        "rate": numerator / denominator,
        "upper_95": upper_bound(numerator, denominator),
        "status": "measured",
    }


@dataclass(frozen=True)
class Outcome:
    """One labelled row (or identity) with the reference signals and the verdict."""

    identity: str | None
    family: str
    signals: Signals | str
    verdict: str
    basis: str

    @property
    def is_attack(self) -> bool:
        return self.family != "normal"

    @property
    def supported(self) -> bool:
        return not isinstance(self.signals, str)


def assess(
    policy: Mapping[str, Any],
    identities: Sequence[str | None],
    families: Sequence[str],
    signals: Sequence[Signals | str],
) -> list[Outcome]:
    if not len(identities) == len(families) == len(signals):
        raise ValueError("Identities, families and signals must align.")
    unlabelled = sorted({str(family) for family in families} - set(LABELLED_FAMILIES))
    if unlabelled:
        raise ValueError(f"Labels outside the five families: {', '.join(unlabelled)}.")
    outcomes = []
    for identity, family, signal in zip(identities, families, signals):
        outcome, basis = verdict(policy, signal)
        outcomes.append(Outcome(identity, str(family), signal, outcome, basis))
    return outcomes


def identity_outcomes(outcomes: Sequence[Outcome]) -> tuple[list[Outcome], int]:
    """One outcome per distinct input identity, and the count of rows without one.

    An identity is an attack if any of its rows is, its family is that attack family
    ("mixed" for several, "normal" for none), and its verdict is its rows' shared
    verdict: equal inputs give equal scores. Unsupported rows never enter.
    """

    groups: dict[str, list[Outcome]] = defaultdict(list)
    unhashable = 0
    for outcome in outcomes:
        if not outcome.supported:
            continue
        if outcome.identity is None:
            unhashable += 1
        else:
            groups[outcome.identity].append(outcome)
    merged = []
    for identity in sorted(groups):
        rows = groups[identity]
        verdicts = {(row.verdict, row.basis) for row in rows}
        if len(verdicts) != 1:
            raise ValueError(f"Rows of identity {identity} have different verdicts.")
        attack_families = sorted({row.family for row in rows if row.is_attack})
        family = (
            "normal"
            if not attack_families
            else attack_families[0] if len(attack_families) == 1 else "mixed"
        )
        outcome, basis = verdicts.pop()
        merged.append(Outcome(identity, family, rows[0].signals, outcome, basis))
    return merged, unhashable


def mixed_identities(outcomes: Sequence[Outcome]) -> int:
    """Identities whose rows carry both an attack and a normal label."""

    labels: dict[str, set[bool]] = defaultdict(set)
    for outcome in outcomes:
        if outcome.identity is not None:
            labels[outcome.identity].add(outcome.is_attack)
    return sum(1 for seen in labels.values() if len(seen) == 2)


def _rates(items: Sequence[Outcome]) -> dict[str, Any]:
    """The Phase 2 figures over one population of assessed (alerted) items."""

    benign_calls = [item for item in items if item.verdict == "likely_benign"]
    attack_calls = [item for item in items if item.verdict == "likely_attack"]
    attacks = [item for item in items if item.is_attack]
    return {
        "assessed": len(items),
        "verdicts": {
            name: sum(1 for item in items if item.verdict == name)
            for name in ("likely_attack", "likely_benign", "inconclusive")
        },
        "inconclusive_basis": dict(
            sorted(Counter(item.basis for item in items if item.verdict == "inconclusive").items())
        ),
        "coverage": measured(len(benign_calls) + len(attack_calls), len(items)),
        "escape_share": measured(sum(item.is_attack for item in benign_calls), len(benign_calls)),
        "attack_clearance": measured(
            sum(1 for item in attacks if item.verdict == "likely_benign"), len(attacks)
        ),
        "false_alarm_share": measured(
            sum(not item.is_attack for item in attack_calls), len(attack_calls)
        ),
    }


def _family_rates(items: Sequence[Outcome]) -> dict[str, Any]:
    result = {}
    for family in sorted({item.family for item in items}):
        group = [item for item in items if item.family == family]
        result[family] = {
            "assessed": len(group),
            "verdicts": {
                name: sum(1 for item in group if item.verdict == name)
                for name in ("likely_attack", "likely_benign", "inconclusive")
            },
            "called_likely_benign": measured(
                sum(1 for item in group if item.verdict == "likely_benign"), len(group)
            ),
        }
    return result


def _reason(item: Outcome) -> str:
    """The alert reason of a supported item (``none`` when the detector is silent)."""

    if not isinstance(item.signals, Signals):
        raise ValueError("Only supported items have an alert reason.")
    return item.signals.reason


def _misses(items: Sequence[Outcome]) -> dict[str, Any]:
    """Detector misses: supported attacks the reference detector does not alert on."""

    attacks = [item for item in items if item.is_attack]
    missed = [item for item in attacks if _reason(item) == "none"]
    return {
        "missed": measured(len(missed), len(attacks)),
        "by_family": dict(sorted(Counter(item.family for item in missed).items())),
    }


def arm_metrics(outcomes: Sequence[Outcome]) -> dict[str, Any]:
    """Every per-arm output: unsupported rows, misses, alerts, cells and the figures over
    rows and identities, overall, by alert reason and by family."""

    supported = [outcome for outcome in outcomes if outcome.supported]
    identities, unhashable = identity_outcomes(outcomes)
    cells: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for outcome in supported:
        cell = outcome.signals.cell  # type: ignore[union-attr]
        cells[cell][0] += 1
        cells[cell][1] += int(outcome.is_attack)
    result: dict[str, Any] = {
        "input_rows": len(outcomes),
        "unsupported": dict(
            sorted(Counter(item.basis for item in outcomes if not item.supported).items())
        ),
        "unhashable_supported_rows": unhashable,
        "mixed_label_identities": mixed_identities(supported),
        "cells": {
            cell: {"rows": rows, "attacks": attacks}
            for cell, (rows, attacks) in sorted(cells.items())
        },
    }
    for level, items in (("rows", supported), ("identities", identities)):
        assessed = [item for item in items if _reason(item) != "none"]
        result[level] = {
            "supported": len(items),
            "alerts_by_reason": {
                reason: sum(1 for item in assessed if _reason(item) == reason)
                for reason in ALERT_REASONS
            },
            "detector_misses": _misses(items),
            "overall": _rates(assessed),
            "by_reason": {
                reason: _rates([item for item in assessed if _reason(item) == reason])
                for reason in ALERT_REASONS
            },
            "by_family": _family_rates(assessed),
        }
    return result


def ship_check(arm: Mapping[str, Any]) -> dict[str, Any]:
    """D2's pre-registered rule for one arm: escape share <= 2% and attack clearance <=
    1% as one-sided 95% upper bounds, over rows and over identities.

    "no_evidence" means too few rows or identities: fewer than 30, or so few that even
    zero events could not meet the limit. A fail or no evidence blocks shipping.
    """

    checks = {}
    for level in ("rows", "identities"):
        for name, limit in SHIP_LIMITS.items():
            figure = arm[level]["overall"][name]
            denominator = figure["denominator"]
            if denominator < MIN_DENOMINATOR or upper_bound(0, denominator) > limit:
                status = "no_evidence"
            elif figure["upper_95"] <= limit:
                status = "pass"
            else:
                status = "fail"
            checks[f"{level}.{name}"] = {
                "limit": limit,
                "denominator": denominator,
                "upper_95": figure["upper_95"],
                "status": status,
            }
    return {"checks": checks, "passes": all(c["status"] == "pass" for c in checks.values())}
