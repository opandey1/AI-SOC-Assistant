"""Known-loss fixtures for the rule v2 checker (E3 protocol amendment 1, A3).

Every case states what it expects without asking the module under test:

- metric values and changes come from ``reference_metrics``, exact fractions computed
  here from each case's confusion counts, and are compared with what the checker
  reports before the outcome is checked;
- outcomes and reason codes are written into each case, and are also re-derived with
  the protocol's limit test (``limit_test_codes``) as a consistency check;
- U2R cases name, by row, which E rows each reference catches and which the deployed
  fit keeps or loses.

Check-3 cases are isolated: E meets the minimum support, the references catch U2R
rows and no U2R prediction changes, and the deployed fit equals B(42) and L or stays
inside A_dep, so only the average check can fail. Each case asserts the full reason
tuple. No model is fitted, no file is read, and no case counts toward any pilot
criterion.
"""

from collections import Counter
from fractions import Fraction
import math

import pytest

from src import acceptance_v2 as v2

# Protocol constants, written from the approved text (draft 8 §2-§5) rather than
# imported, so the fixtures also check the module's copies.
FAMILIES = ("normal", "dos", "probe", "r2l", "u2r")
METRICS = ("accuracy", "macro_f1", "recall_normal", "recall_dos", "recall_probe", "recall_r2l")
CAPS = {
    "accuracy": Fraction(1, 100),
    "macro_f1": Fraction(2, 100),
    "recall_normal": Fraction(2, 100),
    "recall_dos": Fraction(2, 100),
    "recall_probe": Fraction(2, 100),
    "recall_r2l": Fraction(3, 100),
}
DECISION_SEEDS = (42, 2001, 2002, 2003, 2004)
DEPLOYED = ("candidate", 42)
LIVE = ("live", None)
TOLERANCE = 1e-12  # §2 limit test
MARGIN = 1e-9  # how far "just inside" and "just outside" sit from a boundary
WIDE_SD = 1.0  # makes A_avg = min(2 * SD / sqrt(5), cap) and A_dep equal the cap

COUNTS = {"normal": 500, "dos": 300, "probe": 120, "r2l": 70, "u2r": 40}
CAUGHT = frozenset(range(16))  # U2R rows (by ordinal) every fit catches by default
LOSS_SEEDS = (2001, 2002, 2003, 2004)  # the deployed seed 42 keeps B(42)'s predictions
# The family whose rows are mislabelled, and the label they get, to lower each metric.
TARGET = {
    "accuracy": ("normal", "dos"),
    "macro_f1": ("normal", "dos"),
    "recall_normal": ("normal", "dos"),
    "recall_dos": ("dos", "normal"),
    "recall_probe": ("probe", "normal"),
    "recall_r2l": ("r2l", "normal"),
}
TRAIN_ID = "known-loss-training-rows"
RECIPE_ID = "known-loss-recipe"
CREATED = "2026-12-02T00:00:00Z"


def reference_metrics(truth, predicted):
    """§2's six metrics, exactly, from confusion counts.

    For each family, F1 is 2 TP / (2 TP + FP + FN) and recall is TP / (TP + FN); either
    is 0 when its denominator is 0 (``zero_division=0``). Macro F1 averages F1 over the
    five fixed families, whether or not a family occurs.
    """
    tp, fp, fn = Counter(), Counter(), Counter()
    for true, guess in zip(truth, predicted, strict=True):
        if true == guess:
            tp[true] += 1
        else:
            fp[guess] += 1
            fn[true] += 1
    f1 = []
    for family in FAMILIES:
        denominator = 2 * tp[family] + fp[family] + fn[family]
        f1.append(Fraction(2 * tp[family], denominator) if denominator else Fraction(0))
    metrics = {
        "accuracy": Fraction(sum(tp.values()), len(truth)),
        "macro_f1": sum(f1, Fraction(0)) / len(FAMILIES),
    }
    for family in FAMILIES[:4]:
        support = tp[family] + fn[family]
        metrics[f"recall_{family}"] = Fraction(tp[family], support) if support else Fraction(0)
    return metrics


def limit_test_codes(prefix, changes, allowances):
    """§2's limit test: a change fails allowance A when it is below -A - 1e-12."""
    return tuple(
        f"{prefix}_{metric}"
        for metric in METRICS
        if float(changes[metric]) < -allowances[metric] - TOLERANCE
    )


def nsl_inputs(position):
    """41 NSL-KDD-shaped inputs: duration, three categorical fields, counts and rates."""
    service = ("http", "smtp", "ftp")[position % 3]
    rate = round((position % 100) / 100, 2)
    return [position, "tcp", service, "SF"] + [position % 5] * 18 + [rate] * 19


def name(key):
    role, seed = key
    return role if seed is None else f"{role}:{seed}"


class Fixture:
    """E, and every fit's predictions, built from explicit row changes."""

    def __init__(self, *, live=True):
        self.rows, self.index = [], {}
        for family, count in COUNTS.items():
            start = len(self.rows)
            self.index[family] = list(range(start, start + count))
            self.rows += [(nsl_inputs(position), family) for position in self.index[family]]
        self.truth = [label for _, label in self.rows]
        self.live = live
        keys = [(role, seed) for role in ("candidate", "baseline") for seed in DECISION_SEEDS]
        self.labels = {key: list(self.truth) for key in keys + ([LIVE] if live else [])}
        for key in self.labels:
            self.set_caught(key, CAUGHT)
        self.sd = {metric: WIDE_SD for metric in METRICS}
        self.allowance_average = {metric: float(CAPS[metric]) for metric in METRICS}
        self.allowance_deployed = {metric: float(CAPS[metric]) for metric in METRICS}

    def set_caught(self, key, caught):
        """The fit predicts U2R exactly for these U2R ordinals and R2L for the rest."""
        for ordinal, row in enumerate(self.index["u2r"]):
            self.labels[key][row] = "u2r" if ordinal in caught else "r2l"

    def mislabel(self, key, family, count, label):
        for row in self.index[family][:count]:
            self.labels[key][row] = label

    def set_average_allowance(self, metric, allowance):
        """Choose SD so that A_avg = 2 SD / sqrt(5) is exactly this allowance."""
        assert 0 < allowance < CAPS[metric]
        self.sd[metric] = allowance * math.sqrt(5) / 2
        self.allowance_average[metric] = allowance
        self.allowance_deployed[metric] = min(2 * self.sd[metric], float(CAPS[metric]))

    def expected(self):
        """Reference metrics of every fit, the per-seed changes and their mean."""
        metrics = {
            key: reference_metrics(self.truth, labels) for key, labels in self.labels.items()
        }
        per_seed = {
            seed: {
                metric: metrics[("candidate", seed)][metric] - metrics[("baseline", seed)][metric]
                for metric in METRICS
            }
            for seed in DECISION_SEEDS
        }
        mean = {
            metric: sum((per_seed[seed][metric] for seed in DECISION_SEEDS), Fraction(0))
            / len(DECISION_SEEDS)
            for metric in METRICS
        }
        return metrics, per_seed, mean

    def decide(self):
        eval_id = v2.dataset_identity(self.rows)
        calibration = v2.calibration_record(
            train_id=TRAIN_ID, eval_id=eval_id, recipe_id=RECIPE_ID, sd=self.sd, created_at=CREATED
        )
        for metric in METRICS:  # the inputs are the allowances this case intends
            assert calibration["allowance_average"][metric] == pytest.approx(
                self.allowance_average[metric], abs=1e-15
            )
            assert calibration["allowance_deployed"][metric] == pytest.approx(
                self.allowance_deployed[metric], abs=1e-15
            )
        predictions = {
            key: v2.PredictionSet.bind(labels, eval_id) for key, labels in self.labels.items()
        }
        return v2.decide(
            self.rows,
            calibration,
            predictions,
            train_id=TRAIN_ID,
            recipe_id=RECIPE_ID,
            live_exists=self.live,
        )


def assert_reported(decision, fixture):
    """Every value the checker reports equals the reference value; returns the mean."""
    metrics, per_seed, mean = fixture.expected()
    reported = decision.details["metrics"]
    assert set(reported) == {name(key) for key in metrics}
    for key, values in metrics.items():
        for metric in METRICS:
            assert reported[name(key)][metric] == pytest.approx(float(values[metric]), abs=1e-12)
    for seed in DECISION_SEEDS:
        for metric in METRICS:
            change = reported[f"candidate:{seed}"][metric] - reported[f"baseline:{seed}"][metric]
            assert change == pytest.approx(float(per_seed[seed][metric]), abs=1e-12)
    for metric in METRICS:
        assert decision.details["average_change"][metric] == pytest.approx(
            float(mean[metric]), abs=1e-12
        )
        deployed = metrics[DEPLOYED][metric] - metrics[("baseline", 42)][metric]
        assert decision.details["deployed_change"][metric] == pytest.approx(
            float(deployed), abs=1e-12
        )
        if fixture.live:
            live = metrics[DEPLOYED][metric] - metrics[LIVE][metric]
            assert decision.details["live_change"][metric] == pytest.approx(float(live), abs=1e-12)
    if not fixture.live:
        assert decision.details["live_change"] is None
    return mean


def assert_isolated(decision, fixture):
    """Checks 1, 2, 4, 5 and 6 pass by construction, so only check 3 can decide."""
    metrics, _, _ = fixture.expected()
    assert decision.details["skipped"] == []
    assert decision.details["u2r_lost_rows"] == {}
    deployed = {m: metrics[DEPLOYED][m] - metrics[("baseline", 42)][m] for m in METRICS}
    assert limit_test_codes("deployed_regressed", deployed, fixture.allowance_deployed) == ()
    if fixture.live:
        live = {m: metrics[DEPLOYED][m] - metrics[LIVE][m] for m in METRICS}
        assert limit_test_codes("live_regressed", live, fixture.allowance_deployed) == ()


def test_protocol_constants_match_the_module():
    assert v2.FAMILIES == FAMILIES
    assert v2.METRICS == METRICS
    assert {metric: Fraction(str(cap)) for metric, cap in v2.CAPS.items()} == CAPS
    assert v2.DECISION_SEEDS == DECISION_SEEDS
    assert v2.DEPLOYMENT_SEED == DEPLOYED[1]
    assert v2.LIVE == LIVE
    assert v2.TOLERANCE == TOLERANCE
    assert v2.MINIMUM_SUPPORT == 30
    assert all(COUNTS[family] >= 30 for family in FAMILIES[:4])


@pytest.mark.parametrize(
    "truth, predicted",
    [
        (["normal", "dos", "probe", "r2l", "u2r"], ["normal", "dos", "probe", "r2l", "u2r"]),
        # R2L never predicted: its recall and precision are 0
        (["normal", "r2l", "r2l", "u2r", "dos"], ["normal", "normal", "dos", "u2r", "dos"]),
        # U2R predicted but absent from the truth: U2R F1 is 0 and still averaged
        (["normal", "normal", "dos", "probe"], ["u2r", "normal", "dos", "probe"]),
        # no row correct at all
        (["normal", "dos", "probe"], ["dos", "probe", "normal"]),
    ],
)
def test_reference_metrics_match_the_checker_metric_function(truth, predicted):
    expected = reference_metrics(truth, predicted)
    actual = v2.evaluation_metrics(truth, predicted)
    assert set(actual) == set(METRICS)
    for metric in METRICS:
        assert actual[metric] == pytest.approx(float(expected[metric]), abs=1e-12)


@pytest.mark.parametrize("side", ["inside", "outside"])
@pytest.mark.parametrize("metric", METRICS)
def test_average_allowance_boundary(metric, side):
    """One row lost in each of four seeds; A_avg sits just above or below the mean loss."""
    fixture = Fixture()
    family, label = TARGET[metric]
    for seed in LOSS_SEEDS:
        fixture.mislabel(("candidate", seed), family, 1, label)
    _, _, mean = fixture.expected()
    loss = -mean[metric]
    assert 0 < loss < CAPS[metric]  # the boundary tested is A_avg, not the cap
    allowance = float(loss) + (MARGIN if side == "inside" else -MARGIN)
    fixture.set_average_allowance(metric, allowance)

    decision = fixture.decide()
    assert_reported(decision, fixture)
    assert_isolated(decision, fixture)
    expected = () if side == "inside" else (f"average_regressed_{metric}",)
    assert limit_test_codes("average_regressed", mean, fixture.allowance_average) == expected
    assert (decision.outcome, decision.reasons) == (
        "pass" if side == "inside" else "reject",
        expected,
    )


# Mean losses of at least twice the cap. With E's family sizes, a loss this large cannot
# stay inside the other metrics' caps, so each case writes down every code its rows give.
TWICE_THE_CAP = [
    (
        "accuracy",
        "normal",
        "dos",
        26,
        ("average_regressed_accuracy", "average_regressed_recall_normal"),
    ),
    (
        "macro_f1",
        "r2l",
        "normal",
        30,
        (
            "average_regressed_accuracy",
            "average_regressed_macro_f1",
            "average_regressed_recall_r2l",
        ),
    ),
    (
        "recall_normal",
        "normal",
        "dos",
        26,
        ("average_regressed_accuracy", "average_regressed_recall_normal"),
    ),
    (
        "recall_dos",
        "dos",
        "normal",
        16,
        ("average_regressed_accuracy", "average_regressed_recall_dos"),
    ),
    ("recall_probe", "probe", "normal", 7, ("average_regressed_recall_probe",)),
    ("recall_r2l", "r2l", "normal", 6, ("average_regressed_recall_r2l",)),
]


@pytest.mark.parametrize("metric, family, label, rows, expected", TWICE_THE_CAP)
def test_average_loss_of_at_least_twice_the_cap(metric, family, label, rows, expected):
    fixture = Fixture()  # every allowance is its cap
    for seed in LOSS_SEEDS:
        fixture.mislabel(("candidate", seed), family, rows, label)
    _, _, mean = fixture.expected()
    assert -mean[metric] >= 2 * CAPS[metric]

    decision = fixture.decide()
    assert_reported(decision, fixture)
    assert_isolated(decision, fixture)
    assert f"average_regressed_{metric}" in expected
    assert limit_test_codes("average_regressed", mean, fixture.allowance_average) == expected
    assert (decision.outcome, decision.reasons) == ("reject", expected)


@pytest.mark.parametrize(
    "losses, outcome",
    [
        ({2001: 3, 2003: 3}, "reject"),  # mean 0.0024, past A_avg = 0.002
        ({2001: 2}, "pass"),  # mean 0.0008, although that seed alone loses 0.004
    ],
)
def test_losses_in_some_seeds_are_averaged_over_all_five(losses, outcome):
    fixture = Fixture()
    for seed, rows in losses.items():
        fixture.mislabel(("candidate", seed), "normal", rows, "dos")
    allowance = Fraction(2, 1000)
    fixture.set_average_allowance("recall_normal", float(allowance))
    _, per_seed, mean = fixture.expected()
    assert all(-per_seed[seed]["recall_normal"] > allowance for seed in losses)
    assert mean["recall_normal"] == -Fraction(sum(losses.values()), 500 * 5)

    decision = fixture.decide()
    assert_reported(decision, fixture)
    assert_isolated(decision, fixture)
    expected = ("average_regressed_recall_normal",) if outcome == "reject" else ()
    assert limit_test_codes("average_regressed", mean, fixture.allowance_average) == expected
    assert (decision.outcome, decision.reasons) == (outcome, expected)


def test_losses_offset_by_gains_in_other_seeds_pass():
    """Seed 2001 loses three normal rows; in seed 2002 the baseline misses the same rows."""
    fixture = Fixture()
    fixture.mislabel(("candidate", 2001), "normal", 3, "dos")
    fixture.mislabel(("baseline", 2002), "normal", 3, "dos")
    # Just below the mean the loss alone would give, so ignoring the gain would reject.
    fixture.set_average_allowance("recall_normal", float(Fraction(3, 500) / 5) - MARGIN)
    _, per_seed, mean = fixture.expected()
    assert per_seed[2001]["recall_normal"] == -Fraction(3, 500)
    assert per_seed[2002]["recall_normal"] == Fraction(3, 500)
    assert all(value == 0 for value in mean.values())

    decision = fixture.decide()
    assert_reported(decision, fixture)
    assert_isolated(decision, fixture)
    assert (decision.outcome, decision.reasons) == ("pass", ())


def test_a_loss_in_every_seed_fails_the_average_while_inside_the_deployed_allowance():
    """Candidate(42) also loses the row, but against B(42) and L it stays inside A_dep."""
    fixture = Fixture()
    for seed in DECISION_SEEDS:
        fixture.mislabel(("candidate", seed), "dos", 1, "normal")
    _, per_seed, mean = fixture.expected()
    loss = -mean["recall_dos"]
    assert loss == Fraction(1, 300) == -per_seed[42]["recall_dos"]
    fixture.set_average_allowance("recall_dos", float(loss) - MARGIN)
    assert float(loss) < fixture.allowance_deployed["recall_dos"]  # min(2 SD, cap)

    decision = fixture.decide()
    assert_reported(decision, fixture)
    assert_isolated(decision, fixture)
    expected = ("average_regressed_recall_dos",)
    assert limit_test_codes("average_regressed", mean, fixture.allowance_average) == expected
    assert (decision.outcome, decision.reasons) == ("reject", expected)


ALL = frozenset(range(16))
U2R_CASES = [
    # case, U2R ordinals caught by B(42), by L (None: no live model) and by
    # candidate(42); the ordinals lost against each reference; outcome; reasons
    (
        "baseline_only",
        ALL,
        frozenset(range(1, 16)),
        frozenset(range(1, 17)),
        {"baseline": [0]},
        "reject",
        ("u2r_detection_lost_baseline",),
    ),
    (
        "live_only",
        frozenset(range(1, 17)),
        frozenset(range(17)),
        frozenset(range(1, 17)),
        {"live": [0]},
        "reject",
        ("u2r_detection_lost_live",),
    ),
    (
        "both",
        ALL,
        ALL,
        frozenset(range(1, 17)),
        {"baseline": [0], "live": [0]},
        "reject",
        ("u2r_detection_lost_baseline", "u2r_detection_lost_live"),
    ),
    (
        "two_rows",
        ALL,
        ALL,
        frozenset(range(2, 18)),
        {"baseline": [0, 1], "live": [0, 1]},
        "reject",
        ("u2r_detection_lost_baseline", "u2r_detection_lost_live"),
    ),
    ("superset_kept", ALL, ALL, frozenset(range(17)), {}, "pass", ()),
    (
        "only_live_catches",
        frozenset(),
        frozenset({3}),
        frozenset(),
        {"live": [3]},
        "reject",
        ("u2r_detection_lost_live",),
    ),
    (
        "no_live_model",
        ALL,
        None,
        frozenset(range(1, 17)),
        {"baseline": [0]},
        "reject",
        ("no_live_reference", "u2r_detection_lost_baseline"),
    ),
    (
        "nothing_caught",
        frozenset(),
        frozenset(),
        frozenset(),
        {},
        "inconclusive",
        ("u2r_no_reference_detections",),
    ),
]


@pytest.mark.parametrize(
    "baseline, live, candidate, lost, outcome, reasons",
    [case[1:] for case in U2R_CASES],
    ids=[case[0] for case in U2R_CASES],
)
def test_u2r_rows_by_identity(baseline, live, candidate, lost, outcome, reasons):
    fixture = Fixture(live=live is not None)
    fixture.set_caught(("baseline", 42), baseline)
    fixture.set_caught(DEPLOYED, candidate)
    references = {"baseline": baseline}
    if live is not None:
        fixture.set_caught(LIVE, live)
        references["live"] = live
    # The written-down losses are exactly the rows a reference catches and the
    # candidate does not.
    derived = {
        reference: sorted(caught - candidate)
        for reference, caught in references.items()
        if caught - candidate
    }
    assert derived == lost

    decision = fixture.decide()
    mean = assert_reported(decision, fixture)
    metrics, _, _ = fixture.expected()
    # The metric checks pass, so only U2R rows decide.
    assert limit_test_codes("average_regressed", mean, fixture.allowance_average) == ()
    deployed = {m: metrics[DEPLOYED][m] - metrics[("baseline", 42)][m] for m in METRICS}
    assert limit_test_codes("deployed_regressed", deployed, fixture.allowance_deployed) == ()
    if fixture.live:
        live_change = {m: metrics[DEPLOYED][m] - metrics[LIVE][m] for m in METRICS}
        assert limit_test_codes("live_regressed", live_change, fixture.allowance_deployed) == ()
    rows = fixture.index["u2r"]
    assert decision.details["u2r_lost_rows"] == {
        reference: [rows[ordinal] for ordinal in ordinals] for reference, ordinals in lost.items()
    }
    assert (decision.outcome, decision.reasons) == (outcome, reasons)
