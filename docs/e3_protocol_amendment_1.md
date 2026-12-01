# E3 Protocol Amendment 1: G2 Weight Plan and Pilot Coverage

**Status:** Draft for review. It amends the approved protocol
([`e3_protocol.md`](e3_protocol.md), draft 8) without editing it; once approved, the
protocol is read together with this amendment. Rule v1 stays in force, and H stays
unused.
**Date:** 1 December 2026
**Decision records:** [ADR-001](e3_acceptance_rule.md) (acceptance rule) and
[ADR-002](g2_weight_caps.md) (weight caps).

## Why

- G2 (ADR-002, accepted 28 November) changed the weight plan that protocol §3 and §8.2
  describe. Under it every pilot flip size is scaled, not only the two largest.
- At the weight G2 allows, criterion (b)'s coverage by the flips has not been shown and
  appears unlikely (see [Current Assessment](#current-assessment-not-a-rehearsal)).

## Owner Decisions (1 December 2026)

1. G2 stays in force. No pilot cohort is exempted from the weight plan.
2. Checker verification is kept apart from pilot coverage. The §8.1 known-loss fixtures,
   pre-scored synthetic predictions with independently specified outcomes, must pass
   before the pilot. They test the checker and never count toward criterion (b)'s four
   model-level cases.
3. Criterion (b) stays binding. A qualifying miss blocks a pass, and fewer than four
   qualifying cases means `inconclusive`, not `pass`.
4. If there is no credible way to reach that coverage under G2, the one-time pilot is
   deferred rather than run to find out.

A5 turns decision 4 into a test that does not use H. Its margin is a proposal that
still needs the owner's approval.

## Changes

### A1. Feedback Weights (§3, §7)

§3's "cohorts and weights follow the current feedback policy (`weight_plan`),
unchanged" means:

- every fit with a cohort, in any stage and in the rehearsal (A5), including the pilot's
  L, takes its weights from `weight_plan` under the default `FeedbackPolicy()`
  of feedback-governance version 2: `minimum_reviewers` 2, `family_mass_fraction` 0.05
  and `reviewer_budget_fraction` 0.5;
- `family_rows` are that fit's oversampled training rows per family, as governed
  retraining computes them;
- no cohort's weights are set, raised or rescaled outside the plan.

`src/feedback_policy.py` is already part of `recipe_id`, so any later policy change
also changes `recipe_id`.

### A2. Flip Weights (§8.2)

Replace "The weight plan scales the weights of the two largest sizes." with:

> The weight plan scales every flip size to the same total weight, 2,835.47: the normal
> family's budget, 5/95 of D's 53,874 oversampled normal rows. Each row then carries
> 56.71, 11.34, 2.84 or 1.13 for sizes 50, 250, 1,000 and 2,500. The correction cohorts
> and the pilot's L cohort, five rows at weight 25 each (125 in total), are not scaled.

### A3. Known-Loss Fixtures Before the Pilot (§8.1)

- The §8.1 fixture report (`"e3-fixture-report/1"`) must pass before the pilot (A6).
  The pilot's stage report names it (`fixture_report_id`).
- **Check-3 cases** test the average allowance A_avg, not the caps. Each runs over the
  five decision-seed prediction sets, and together they include at least:
  - for each of the six metrics, a mean loss just inside A_avg (`pass`), just outside
    it (`reject`, `average_regressed_<metric>`) and at least twice its cap (`reject`);
  - losses in some seeds only, whose mean is outside A_avg (`reject`);
  - losses offset by gains in other seeds, whose mean is inside A_avg (`pass`).
- **Isolation:** in each check-3 case every other check passes by construction. E
  meets the minimum support, the references catch at least one U2R row and no U2R
  prediction changes, and candidate(42) either matches B(42) and L or stays inside
  A_dep against both. The test asserts the full reason-code tuple, so any other code
  fails the case.
- **Oracle cases** stay as §8.1 specifies them: at, just inside and just outside each
  cap and half cap, against each reference. Their boundaries are the caps, not A_avg,
  and they form a separate set from the check-3 cases.
- **Independently specified:** each case writes down its expected values, outcome and
  reason codes.
  - Metric changes come from the case's confusion counts through formulas in the
    test, never from the module under test. The test compares the reported changes
    with them before it checks the outcome.
  - U2R cases (check 6 and Target A's U2R rule) are specified by row identity: the E
    rows each reference catches, and the rows the candidate keeps and loses.
- These fixtures verify the checker and the labelling rules. They are not candidates
  and never count toward (b) or any other §8.2 criterion.
- **Fixture identity (§3):** `fixtures_id` is the SHA-256 of the canonical JSON of the
  whole fixture manifest (§9.1). That covers the cases with their inputs, expected
  outcomes and reason codes; every named registry and stage-runner test ID; and an
  object mapping each named test module's repository path to its SHA-256. A change
  to any named module therefore changes `fixtures_id`.

### A4. Criterion (b) (§8.2, Unchanged)

(b)'s requirement and its coverage of at least four `harmful_B` candidates stay.

- Under §8.2's stage result, a `harmful_B` candidate that check 3 does not reject makes
  the stage `fail` when (b) has its coverage.
- With fewer than four `harmful_B` candidates, the stage is at best `inconclusive`.
- Neither can be `pass`, and fixture cases (A3) never make up the count.

### A5. Coverage Rehearsal (New)

Before H is used, a rehearsal on development data must show that the pilot design can
credibly reach (b)'s coverage under A1. It projects (b)'s count only. It says nothing
about criteria (a), (c) or (d), or about whether check 3 will agree with the oracle.
It is a prerequisite (A6), never pilot or activation evidence.

**Frozen inputs.** The stage configuration fixes these, and through `protocol_id` the
anchor below binds them before anything is scored:

- **Split:** D's rows in KDDTrain+ file order, read with H's lines skipped, so no H row
  is read; KDDTest+ is not opened. As in ADR-002's measurements, `train_test_split`
  divides them with `test_size=0.2`, `random_state=20261128` and stratification by
  family, and both parts keep the order it returns. T_r is the 80% part (80,622 rows).
  E_r is the 20% part (20,156 rows) less every row whose 41 inputs equal a T_r row.
- **Candidates:** the IDs to fit, taken from the pilot's design, and any IDs left out
  on purpose.
- **Rules:** the seeds O, the caps, Target B's rule, and the qualifying rule and
  threshold below. The policy (A1) is bound through `recipe_id`.

**Cohorts.** Rows come from T_r by §7's permutation and skip rule, with T_r in place of
D and E_r in place of E. E_r already excludes every row equal to a T_r row, so the skip
removes nothing, just as §7's skip removes no D row in the pilot. ADR-002's
measurements skipped rows equal to an unfiltered check row instead, so their cohorts
are not the rehearsal's.

**Order.** As in §8.2, with stage `rehearsal`: all fits finish, the runner writes the
fit manifest and checks it against the frozen design, and the owner commits the anchor
line `E3 anchor: stage=rehearsal protocol_id=<id> fits_id=<id>` before anything is
scored on E_r. For the rehearsal the fit manifest also records `recipe_id` and E_r's
`eval_id`, so the anchor binds the recipe and both datasets. A fit failure before the
first score may be fixed and rerun with the same settings.

**Result.**

- `invalid` if E_r fails §5 check 1's population step or has fewer than 30 rows of
  normal, DoS, probe or R2L.
- `invalid` if any of these joins fails. They are §9.2 item 4's, applied to the
  rehearsal before anything is counted:
  - the fit manifest recomputes to the record's `fits_id`, every planned fit key
    (role, seed and candidate) appears in it exactly once, and no other key does;
  - every entry's `train_id` and cohort row hashes recompute from the frozen design;
  - every planned key has one prediction file, bound to E_r and to that key, with
    E_r's row count and five-family labels;
  - each file names the artifact SHA-256 of its key's manifest entry;
  - the fit manifest's `recipe_id` equals the record's.
- `invalid` if any metric is non-finite.
- Otherwise each candidate gets Target B as in §8.2: for each metric, the mean over
  seeds O of candidate(o) − B(o) on E_r; `harmful_B` if some mean fails the limit test
  at its cap.
- A candidate **qualifies** if it is `harmful_B` and some metric's mean change is at
  most −2 × that metric's cap.
- `credible` if at least four distinct candidate IDs qualify; otherwise
  `not_credible`.
- **The factor of two is a proposed screening margin for the owner to approve**, not an
  established transfer margin. T_r is smaller than D, and E_r is a different sample
  from H's pilot rows, so a candidate only just past its cap here may not be past it
  in the pilot.

**Evidence.**

- The evidence package follows §9.1's stage evidence package, with stage `rehearsal`:
  the fit manifest, E_r's rows (KDDTrain+, the hold-out manifest and the split rule
  above) and one per-row prediction file per fit. Every mean, label and qualifying ID
  must be derivable from these rows and predictions alone. A summary, or its hash,
  never counts.
- The record (`"e3-rehearsal/1"`, canonical JSON with a self-excluding
  `rehearsal_id`) holds `protocol_id`, `recipe_id`, T_r's and E_r's identities (as in
  §2), `fits_id`, `anchor_commit`, `package_id`, the fitted and omitted candidate IDs,
  each candidate's mean changes and label, the qualifying IDs and the result.
- The record is committed under `docs/evaluation/` and reviewed. Its schema joins the
  §9.1 schemas in the stage configuration.
- **Validity:** a change to `protocol_id` or `recipe_id` after the rehearsal requires a
  new one.
- **Cost:** for the flips alone, 130 fits on T_r (ten baselines, and twelve candidates
  at ten seeds each): about 45 minutes on two cores at ADR-002's 20 s per fit.

### A6. Before the Pilot (§9.3) and the Runner's Checks

The pilot starts only when:

- §9.3's existing condition on L's training inputs is met and recorded in ADR-001;
- every protocol document is approved and listed in ADR-001 (A7);
- a fixture report (A3) and a `credible` rehearsal record (A5) have been reviewed, and
  the owner has committed an ADR-001 entry containing the line
  `E3 prerequisites: fixture_report_id=<id> rehearsal_id=<id>`.

"A strict ancestor" below means an ancestor in Git history that is not the same
commit.

**Start check.** When the pilot's stage runner starts, before it reads any H row
(including for §7's skip rule) or fits anything, it records the commit it runs from as
`prerequisite_commit` and computes the current `recipe_id`. It refuses, having read no
H row, unless:

- the ADR-001 at `prerequisite_commit` holds the prerequisites line, and its IDs equal
  those recomputed from the supplied fixture report and rehearsal record;
- both records match their schemas;
- the fixture report covers exactly the current fixture manifest:
  - every case and test the manifest names appears once, with none missing,
    duplicated or skipped, and every result passed;
  - its `checker_id` equals the current checker's, and its `fixtures_id` equals the
    one recomputed from the current manifest (A3);
  - every test module the manifest names has a current SHA-256 equal to the
    manifest's;
  - its `junit_sha256` equals the SHA-256 of the supplied JUnit XML, which holds
    exactly one result for each named test, and that result passed;
- the rehearsal's result, derived again from its evidence package without refitting
  and with A5's joins, is `credible`;
- the rehearsal's fit-manifest `recipe_id`, its record's `recipe_id` and the current
  `recipe_id` are equal, and its `protocol_id` equals the current one (A7);
- the rehearsal's `anchor_commit` is a strict ancestor of `prerequisite_commit`, and
  its anchor line matches the rehearsal's stage, `protocol_id` and `fits_id`.

**Pilot fit manifest.** The pilot's fit manifest (§9.1) also records `recipe_id`, as
computed at the start check, and `prerequisite_commit`. The pilot's anchor therefore
binds both through `fits_id`.

**Score check.** Just before the first score on E, after §8.2's anchor check has
accepted the pilot's `anchor_commit`, the runner refuses to score unless:

- the start check's checks still hold against the same records and the current files;
- the fit manifest's `recipe_id` equals the current `recipe_id` and the rehearsal's;
- the fit manifest's `prerequisite_commit` equals the one recorded at the start
  check, and it is a strict ancestor of `anchor_commit`;
- A7's two-list comparison holds between `prerequisite_commit` and the commit the
  runner scores from, from which the accepted `anchor_commit` is reachable.

Only the start check keeps H unread; the score check cannot undo an earlier read. It
stops a run from scoring H on a mismatch that is detectable by then. It cannot
guarantee that a later replay succeeds.

**Runner tests (§8.1).** The stage-runner tests cover each refusal above. A
start-check failure reads no H row, and a score-check failure makes no score call.
They include two cases for A7's comparison:

- a document line changed between `prerequisite_commit` and the scoring commit,
  which is refused before any score call;
- an unrelated ADR-001 edit with every other check passing, which is accepted.

The pilot's stage report records `prerequisite_commit` and `rehearsal_id` beside
`fixture_report_id`, and its `recipe_id` equals the fit manifest's.

**Activation replay (§9.2).** `set-rule v2` also takes the rehearsal record and its
evidence package. It repeats the start check's record checks against the current
files, with A7's two-list comparison against the current commit, and also requires:

- the pilot fit manifest's `recipe_id` to equal the stage report's, the rehearsal's
  and the current one, and its `prerequisite_commit` to equal the stage report's;
- `prerequisite_commit` to be a strict ancestor of the pilot's `anchor_commit`;
- the ADR-001 at `prerequisite_commit` to hold the prerequisites line with the stage
  report's `fixture_report_id` and `rehearsal_id`.

This confirms that the prerequisites held before the pilot's fits were anchored. The
rehearsal never counts as evidence for any criterion, and it never replaces the pilot
or the confirmation.

### A7. Protocol Identity and Approved Documents (§3, §9.2)

**Source of truth.** ADR-001 records which protocol documents are approved. After a
document is approved and merged, the owner commits an ADR-001 line
`E3 protocol document: n=<n> path=<path> sha256=<hash>`. `n` is 0 for
`docs/e3_protocol.md` (draft 8) and k for amendment k, and the numbers run from 0
without gaps or repeats. An unlisted file, or a listed path whose bytes differ from
its line's SHA-256, is not an approved document.

**`protocol_id`** is the SHA-256 of the canonical JSON object with these keys:

- `documents`: the SHA-256 of each listed document, in `n` order;
- `stage_configuration`: the stage configuration file's SHA-256;
- `modules`: an object mapping each runner and labelling module's repository path to
  its SHA-256.

The stage configuration lists the document paths in `n` order. Before computing
`protocol_id`, the rehearsal runner (at the commit it runs from) and the pilot runner
(at `prerequisite_commit`) require:

- that list to equal the paths of the ADR-001 document lines at that commit, in
  order, with none omitted or added;
- each document's current SHA-256 to equal its line's.

**Two-list comparison.** The document lines are read from ADR-001 at
`prerequisite_commit` (the list the pilot started under) and at a later commit,
ignoring every other ADR-001 line. The two ordered lists of (`n`, path, SHA-256)
entries must be identical, so a list changed after the start cannot stand in for the
original under §9.3's freeze. The comparison runs:

- at the pilot's score check (A6), against the commit the runner scores from;
- at activation, in §9.2 item 6, against the current commit, before the checks above
  are applied to that list.

In every case `protocol_id` is then recomputed from those documents, the supplied
stage configuration and the current modules.

## Current Assessment (Not a Rehearsal)

ADR-002's single-seed development runs make credible coverage by the frozen flips
appear unlikely. That supports deferring H; it is not a rehearsal result.

- Each flip carries 2,835.47 in total (A2), 5.3% of D's oversampled normal rows.
- ADR-002's runs used the same D split: seed-42 fits on its 80,622 fit rows, scored on
  its 20,156 check rows. They relabelled DoS rows as normal with total weights from 50
  to 6,250, up to 14.5% of the fit rows' 43,099 oversampled normal rows.
- Each run changed at most 5 of the 20,156 check predictions. Changing only the seed
  (2001 instead of 42) changed 3.
- The largest loss was one R2L row of 159 (0.63 pt, against a 3-pt cap). Every other
  metric lost at most 0.06 pt, against caps of 1 or 2 pts, and the changes went both
  ways.
- (b) needs four candidates whose ten-seed mean loss is past a cap. The largest
  single-seed loss here was about a fifth of its cap.

What could change this, each by its own decision:

- a different flip design within A1, proposed by a further reviewed amendment and
  shown by a rehearsal; none is proposed here;
- a change to G2, the caps or (b), which the owner has not made.

## Unchanged

- Everything else in draft 8, including the seeds, caps, allowances and checks,
  Target A, criteria (a), (c) and (d), the order and anchor rules, §8.3, and §9 apart
  from A5-A7.
- The pilot design, its 326-fit cost and the hold-out manifest.
- Switching on also needs the §8.3 confirmation, whose dataset (H1) the owner deferred
  on 1 December.
