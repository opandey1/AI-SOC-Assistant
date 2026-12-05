"""Assessor v1 rules (src/triage_assessor.py) on hand-built inputs; no model is fitted."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from src import triage_assessor as assessor
from src.ingest import MODEL_INPUT_COLUMNS
from src.triage_assessor import Outcome, Signals


@pytest.mark.parametrize(
    "score, band",
    [
        (0.0, "lt_0.5"),
        (0.4999, "lt_0.5"),
        (0.5, "0.5_to_0.9"),
        (0.8999, "0.5_to_0.9"),
        (0.9, "ge_0.9"),
    ],
)
def test_rf_band_edges(score, band):
    assert Signals("random_forest", score, 0.0).rf_band == band


@pytest.mark.parametrize(
    "risk, band",
    [
        (0.0, "lt_0.7"),
        (0.6999, "lt_0.7"),
        (0.7, "0.7_to_0.9"),
        (0.8999, "0.7_to_0.9"),
        (1.0, "ge_0.9"),
    ],
)
def test_if_band_edges(risk, band):
    assert Signals("isolation_forest", 0.0, risk).if_band == band


def test_cell_names_reason_and_both_bands():
    assert Signals("both", 0.97, 0.84).cell == "both/rf_ge_0.9/if_0.7_to_0.9"
    assert not Signals("none", 0.1, 0.2).alert
    with pytest.raises(ValueError):
        Signals("both", float("nan"), 0.5).cell


@pytest.mark.parametrize(
    "rows, attacks, expected",
    [
        (49, 49, ("inconclusive", "small_cell")),
        (50, 48, ("likely_attack", "cell_rate")),  # 96%
        (100, 95, ("likely_attack", "cell_rate")),  # exactly 95%
        (100, 94, ("inconclusive", "between_thresholds")),
        (100, 6, ("inconclusive", "between_thresholds")),
        (100, 5, ("likely_benign", "cell_rate")),  # exactly 5%
        (60, 0, ("likely_benign", "cell_rate")),
    ],
)
def test_cell_verdict_thresholds(rows, attacks, expected):
    assert assessor.cell_verdict("both/rf_ge_0.9/if_ge_0.9", rows, attacks) == expected


def test_cells_without_an_alert_are_never_conclusive():
    verdict = assessor.cell_verdict("none/rf_lt_0.5/if_lt_0.7", 5_000, 0)
    assert verdict == ("inconclusive", "reference_no_alert")


def _policy():
    rows = [("both/rf_ge_0.9/if_0.7_to_0.9", True)] * 60
    rows += [("isolation_forest/rf_lt_0.5/if_0.7_to_0.9", False)] * 58
    rows += [("isolation_forest/rf_lt_0.5/if_0.7_to_0.9", True)] * 2
    rows += [("random_forest/rf_0.5_to_0.9/if_lt_0.7", True)] * 10
    rows += [("none/rf_lt_0.5/if_lt_0.7", False)] * 70
    return assessor.build_policy(rows, reference={"sha256": "r" * 64})


def test_policy_holds_each_calibration_cell_and_its_verdict():
    policy = _policy()
    assert policy["cells"] == {
        "both/rf_ge_0.9/if_0.7_to_0.9": {
            "rows": 60,
            "attacks": 60,
            "verdict": "likely_attack",
            "basis": "cell_rate",
        },
        "isolation_forest/rf_lt_0.5/if_0.7_to_0.9": {
            "rows": 60,
            "attacks": 2,
            "verdict": "likely_benign",
            "basis": "cell_rate",
        },
        "none/rf_lt_0.5/if_lt_0.7": {
            "rows": 70,
            "attacks": 0,
            "verdict": "inconclusive",
            "basis": "reference_no_alert",
        },
        "random_forest/rf_0.5_to_0.9/if_lt_0.7": {
            "rows": 10,
            "attacks": 10,
            "verdict": "inconclusive",
            "basis": "small_cell",
        },
    }
    assert (policy["likely_attack_at_least_percent"], policy["min_cell_rows"]) == (95, 50)
    assert assessor.policy_sha256(policy) == assessor.policy_sha256(_policy())
    changed = assessor.build_policy(
        [("both/rf_ge_0.9/if_0.7_to_0.9", True)], reference={"sha256": "r" * 64}
    )
    assert assessor.policy_sha256(changed) != assessor.policy_sha256(policy)


def test_verdict_rules():
    policy = _policy()
    assert assessor.verdict(policy, "unknown_service") == ("unsupported", "unknown_service")
    assert assessor.verdict(policy, Signals("none", 0.95, 0.95)) == (
        "inconclusive",
        "reference_no_alert",
    )
    assert assessor.verdict(policy, Signals("both", 0.97, 0.84)) == ("likely_attack", "cell_rate")
    assert assessor.verdict(policy, Signals("isolation_forest", 0.1, 0.75)) == (
        "likely_benign",
        "cell_rate",
    )
    assert assessor.verdict(policy, Signals("random_forest", 0.6, 0.1)) == (
        "inconclusive",
        "small_cell",
    )
    # A cell with no calibration rows at all is a small cell too.
    assert assessor.verdict(policy, Signals("both", 0.6, 0.95)) == ("inconclusive", "small_cell")


def test_rationale_text_is_deterministic():
    policy = _policy()
    assert assessor.rationale(policy, Signals("both", 0.97, 0.84)) == (
        "Likely attack. The reference detector: RF and IF both alert; RF attack score 0.97 "
        "(band at least 0.9); IF risk 0.84 (band 0.7-0.9). Calibration: 100.0% attacks, n = 60."
    )
    assert assessor.rationale(policy, Signals("random_forest", 0.6, 0.1)) == (
        "Inconclusive. Fewer than 50 calibration rows in this cell. The reference detector: "
        "only the RF alerts; RF attack score 0.60 (band 0.5-0.9); IF risk 0.10 (band below "
        "0.7). Calibration: 100.0% attacks, n = 10."
    )
    assert assessor.rationale(policy, "non_finite").startswith("Unsupported: non_finite.")


def test_upper_bound_is_one_sided_clopper_pearson():
    for trials in (30, 150, 300):
        assert assessor.upper_bound(0, trials) == pytest.approx(1 - 0.05 ** (1 / trials))
    assert assessor.upper_bound(0, 149) <= 0.02 < assessor.upper_bound(0, 148)
    assert assessor.upper_bound(0, 299) <= 0.01 < assessor.upper_bound(0, 298)
    assert assessor.upper_bound(3, 100) == pytest.approx(0.0757, abs=1e-4)
    assert assessor.upper_bound(5, 5) == 1.0
    for successes, trials in ((1, 0), (-1, 5), (6, 5)):
        with pytest.raises(ValueError):
            assessor.upper_bound(successes, trials)


def test_small_denominators_read_insufficient_evidence():
    assert assessor.measured(0, 29) == {
        "numerator": 0,
        "denominator": 29,
        "rate": None,
        "upper_95": None,
        "status": "insufficient_evidence",
    }
    figure = assessor.measured(3, 30)
    assert (figure["rate"], figure["status"]) == (0.1, "measured")
    assert figure["upper_95"] == assessor.upper_bound(3, 30)


def _outcome(identity, family, signals, policy=None):
    verdict, basis = assessor.verdict(policy or _policy(), signals)
    return Outcome(identity, family, signals, verdict, basis)


def test_identity_counting():
    benign_cell = Signals("isolation_forest", 0.1, 0.75)
    rows = [
        _outcome("a", "normal", benign_cell),
        _outcome("a", "dos", benign_cell),  # any attack row makes the identity an attack
        _outcome("b", "dos", benign_cell),
        _outcome("b", "probe", benign_cell),  # several attack families
        _outcome("c", "normal", benign_cell),
        _outcome(None, "normal", benign_cell),  # supported but without an input hash
        _outcome("d", "normal", "unknown_flag"),  # unsupported rows never enter
    ]
    merged, unhashable = assessor.identity_outcomes(rows)
    assert [(o.identity, o.family, o.is_attack) for o in merged] == [
        ("a", "dos", True),
        ("b", "mixed", True),
        ("c", "normal", False),
    ]
    assert unhashable == 1
    assert assessor.mixed_identities(rows) == 1
    clash = [_outcome("e", "dos", benign_cell), _outcome("e", "dos", Signals("both", 0.97, 0.8))]
    with pytest.raises(ValueError, match="different verdicts"):
        assessor.identity_outcomes(clash)


def test_arm_metrics_count_rows_and_identities_separately():
    benign_cell, attack_cell = Signals("isolation_forest", 0.1, 0.75), Signals("both", 0.97, 0.8)
    rows = [_outcome(f"b{i}", "normal", benign_cell) for i in range(40)]
    rows += [_outcome("x", "dos", benign_cell)] * 3  # one escaping identity, three rows
    rows += [_outcome(f"a{i}", "dos", attack_cell) for i in range(35)]
    rows += [_outcome("m", "r2l", Signals("none", 0.2, 0.1))]  # a detector miss
    rows += [_outcome("u", "normal", "unknown_service")]
    arm = assessor.arm_metrics(rows)

    assert (arm["input_rows"], arm["unsupported"]) == (80, {"unknown_service": 1})
    assert arm["rows"]["overall"]["escape_share"]["numerator"] == 3
    assert arm["rows"]["overall"]["escape_share"]["denominator"] == 43
    assert arm["identities"]["overall"]["escape_share"]["numerator"] == 1
    assert arm["identities"]["overall"]["escape_share"]["denominator"] == 41
    assert arm["rows"]["overall"]["attack_clearance"]["denominator"] == 38
    assert arm["identities"]["overall"]["attack_clearance"]["denominator"] == 36
    assert arm["rows"]["detector_misses"]["by_family"] == {"r2l": 1}
    assert arm["rows"]["alerts_by_reason"] == {
        "both": 35,
        "random_forest": 0,
        "isolation_forest": 43,
    }
    assert arm["cells"]["isolation_forest/rf_lt_0.5/if_0.7_to_0.9"] == {"rows": 43, "attacks": 3}
    assert arm["rows"]["by_family"]["dos"]["called_likely_benign"]["numerator"] == 3


def test_repeated_benign_input_passes_rows_but_not_identities():
    """150 repeats of one benign input: the row bound is 1.98%, the identity has no
    evidence, so the arm cannot ship."""

    signals = Signals("isolation_forest", 0.1, 0.75)
    rows = [_outcome("same", "normal", signals)] * 150
    rows += [_outcome(f"a{i}", "dos", Signals("both", 0.97, 0.8)) for i in range(300)]
    check = assessor.ship_check(assessor.arm_metrics(rows))

    assert check["checks"]["rows.escape_share"]["status"] == "pass"
    assert check["checks"]["rows.escape_share"]["upper_95"] == pytest.approx(0.01977, abs=1e-5)
    assert check["checks"]["identities.escape_share"]["status"] == "no_evidence"
    assert check["checks"]["rows.attack_clearance"]["status"] == "pass"
    assert not check["passes"]


def test_ship_check_statuses():
    def arm(escapes, benign_calls, cleared, attacks):
        figures = {
            "escape_share": assessor.measured(escapes, benign_calls),
            "attack_clearance": assessor.measured(cleared, attacks),
        }
        return {level: {"overall": figures} for level in ("rows", "identities")}

    passing = assessor.ship_check(arm(0, 200, 0, 400))
    assert passing["passes"]
    assert {c["status"] for c in passing["checks"].values()} == {"pass"}
    failing = assessor.ship_check(arm(10, 200, 0, 400))
    assert failing["checks"]["rows.escape_share"]["status"] == "fail"
    thin = assessor.ship_check(arm(0, 100, 0, 400))  # even zero escapes cannot reach 2%
    assert thin["checks"]["rows.escape_share"]["status"] == "no_evidence"
    assert not failing["passes"] and not thin["passes"]


def _encoder(**categories):
    return SimpleNamespace(
        categories_=[
            np.array(categories.get(column, [])) for column in ("protocol_type", "service", "flag")
        ]
    )


def test_unsupported_reasons_mirror_the_input_contract():
    valid = {column: 0 for column in MODEL_INPUT_COLUMNS}
    valid.update(protocol_type="tcp", service="http", flag="SF")
    rows = [
        dict(valid),
        {**valid, "duration": [1, 2]},
        {**valid, "src_bytes": None},
        {**valid, "src_bytes": "many"},
        {**valid, "src_bytes": float("inf")},
        {**valid, "service": "gopher"},
        {**valid, "flag": "S0"},
    ]
    encoder = _encoder(protocol_type=["tcp"], service=["http"], flag=["SF"])
    assert assessor.unsupported_reasons(pd.DataFrame(rows), encoder) == [
        None,
        "non_scalar",
        "missing_value",
        "non_numeric",
        "non_finite",
        "unknown_service",
        "unknown_flag",
    ]
    missing = pd.DataFrame([valid]).drop(columns=["flag"])
    assert assessor.unsupported_reasons(missing, encoder) == ["missing_fields"]
