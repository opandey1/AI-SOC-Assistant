# Design: Shadow-Mode Triage Assessment

**Status:** Revision 6 (after Codex's five reviews of 4 December), now partly built and
closed. Phase 0 (queue counts and aging) shipped in PR #22, and decision D8's per-review
provenance in PR #23. Phase 1 was backtested only (PR #24) and closed by the owner as
no-ship on 6 December 2026: no ticket is assessed in the console or the database, and
the `src.triage` command and Phases 2-3 below were not built ([Rollout](#rollout)).
Nothing here changes the model, retraining or rule v1.
**Date:** 4 December 2026
**Deciders:** repository owner; reviewed under `AGENT-PROTOCOL.md`
**Source:** Elastic Security Labs,
["Journey to AlertZero"](https://www.elastic.co/security-labs/blog/agentic-soc-alert-triage-alertzero)
(31 July 2026)

## Summary

The article's starting point for an agentic SOC is a first pass that labels each
alert as a true positive, a false positive or inconclusive, with a confidence and a
written rationale, while analysts keep every decision. Its advice is to "start with
alert classification, not auto-close" and to "monitor true-positive escapes more
closely than queue reduction". This design adapts that first pass in four phases:

1. **Phase 0, queue counts and aging,** from the review store. No labels and no
   assessor. It can start now.
2. **Phase 1, a labelled backtest** with a frozen reference detector. Its policy and
   ship rule are fixed on development data before KDDTest+ is scored once, as a shift
   check. Its results describe the reference detector's own alerts only.
3. **Phase 2, a shadow assessor on live tickets.** It re-scores each production alert
   ticket with that reference detector and records an advisory verdict. It runs only
   behind an evaluator boundary: nothing it produces is available to anyone who can
   still submit a training-eligible review (decision D9). It measures production
   tickets separately from the backtest. Until such a boundary exists, evaluation stays
   offline, in the Phase 1 backtest.
4. **Phase 3, per-ticket display,** only under a separately reviewed boundary that
   keeps displayed advice out of training-eligible reviews.

The assessor never closes, hides, reorders or relabels a ticket. Nothing it writes can
reach retraining directly, and its outputs are kept from reviewers, so they cannot
reach retraining through a review either. There are no shared reports.

## What the Project Has Today

- **Alert tickets** (`tickets` in `state/soc_feedback.db`): one per connection where
  the Random Forest (RF) predicts an attack family or the Isolation Forest (IF) risk
  reaches its threshold (0.7, `src/train.py`). Each ticket stores the raw record, the
  predicted class (`anomaly` for IF-only alerts), the alert reason (`both`,
  `random_forest` or `isolation_forest`), the source IP (`unknown` when none was
  given), the model version and an evidence record with the RF attack score
  (`rf_anomaly_confidence`, 1 − P(normal), not a calibrated probability), the IF risk
  and the SHAP drivers.
- **Analyst reviews** (`reviews`): append-only rows with a disposition.
  `confirmed_attack` means "validated malicious activity"; `false_positive` means
  "incorrect alert or family label" and carries a corrected class;
  `needs_investigation` means the evidence is inconclusive. Governed retraining reads
  only these rows and takes each reviewer's latest decision (`review_snapshot`,
  `build_cohort`).
- Timestamps have one-second resolution (`_utc_now` in `src/feedback.py`).
- Cleared connections are not stored, so only alerts can be reviewed.
- Ticket text comes from a deterministic template or an LLM (Ollama by default,
  Anthropic or OpenAI when chosen). External lookups run only when enabled.

## Goals and Non-Goals

Goals:

- an advisory verdict per alert ticket, with its basis, reproducible from stored data;
- a comparison of those verdicts with eligible analyst decisions, escapes first;
- measurements of the queue itself: backlog, time to a first decision, aging;
- the escape risk measured on labelled data before any verdict is recorded on real
  tickets.

Non-goals:

- auto-close, suppression, reordering or bulk status changes;
- per-ticket display of verdicts in Phase 2, and reports shared with reviewers;
- any effect on training data, the acceptance gate (E3) or the weight plan (G2);
- an LLM in the decision path;
- incident grouping, missed-detection reports and run traces (see
  [Later Work](#later-work)).

## Invariants

- **I1 No training effect, direct or indirect.** Assessments live in a separate
  database file that training never reads. A later training-eligible review could
  follow the advice, so no assessment-derived output (the assessment file, any report
  or count) is available to anyone who can still submit a training-eligible review.
  - Access assumption: the console and its files have no authentication, so anyone
    who can use it can read files beside it and submit reviews. Limiting what reports
    show cannot create a separate audience under that assumption (a suppressed count
    can be recovered from totals and sibling counts).
  - So Phase 2 runs only behind an evaluator boundary (see
    [Evaluator Boundary](#evaluator-boundary-phase-2)).
- **I2 No queue effect.** No ticket is closed, hidden, reordered or relabelled. The
  queue and its filters behave exactly as today.
- **I3 Point in time, reproducibly ordered.**
  - History uses only tickets with a lower `id` than the assessed ticket, and reviews
    whose timestamp is strictly earlier than its `created_at`.
  - Same-second rows are excluded rather than guessed, and the ticket's own reviews
    are never inputs.
  - The `unknown` source-IP sentinel is never treated as one host.
- **I4 Reproducible.** The same ticket, history, reference detector and policy always
  give the same assessment. The policy and the reference detector are identified by
  SHA-256.
- **I5 Failure isolation and no contention.** The assessor opens the feedback
  database read-only and writes only its own file, in short transactions. In WAL mode
  a reader takes no lock that a ticket or review write waits for. Failures that are
  not about the ticket itself persist nothing and are retried by the next batch (see
  [Failures and Retries](#failures-and-retries)).
- **I6 Data minimisation.** Assessments hold no ticket text, raw record, analyst name
  or note: only references, derived signals and counts.
- **I7 Local and deterministic.** No network calls and no LLM.
- **I8 Compatibility first.** If the policy or its reference detector does not
  verify, nothing is assessed. If a ticket's raw record is not valid for the reference
  detector, its verdict is `unsupported`; it is counted and never treated as benign.
  The backtest applies the same input checks to its rows.

## Design

### Overview

```text
reference detector (frozen; D's fit rows, H skipped) ──┐
feedback DB, read-only (raw records, history) ─────────┴──► assessor
assessor ──► assessment file ──► evaluator's metrics (inside the evaluator boundary)

backtest, development part (D split) ──► reference detector, policy, ship rule
backtest, shift part (KDDTest+, once) ──► shift record

feedback DB ──► Phase 0 queue counts and aging
```

### Reference Detector

A table of rates measured on one detector does not transfer to another. Feedback
retraining changes RF scores without editing a recipe file, and runtime baselines
share a default `model_version`. So the assessor does not use the scores of whichever
model raised the alert. It re-scores each ticket's stored raw record with one frozen
reference detector: the artifact on which the policy's cell table was measured.

- **Built** by the backtest from D's fit rows (below) through the canonical path:
  `preprocess_dataset` with random oversampling, `train_models` with the 0.7 IF
  threshold, and the fused rule in `score_connection`. Seed 42.
- **Saved** as a standard `ModelArtifact` (`src/model_store.py`) at
  `models/triage_reference.joblib`, which Git ignores.
- **Identified** in the backtest record and the policy by its SHA-256, the fit rows'
  `train_id`, its preprocessing (encoder categories, scaler, feature order), its IF
  calibration bounds and threshold, the library versions and the seed.
- **Loaded** only after its SHA-256 matches the policy, as a trusted local artifact,
  as for registry bundles. A mismatch stops the run (see
  [Failures and Retries](#failures-and-retries)).
- The production model's own scores and SHAP drivers are context only.

**Input checks,** applied identically to every Phase 2 ticket and every backtest row.
A ticket or row is `unsupported` when:

- its raw record is missing fields or has non-scalar or non-finite values
  (`transform_connections` raises);
- a categorical value is unknown to the reference encoder. The encoder ignores unknown
  categories, so the value would otherwise be silently zero-encoded.

**Population.** Freezing the detector fixes the scores, not the alerts being measured.
The backtest sees the reference detector's own alerts and misses. Production tickets
are selected by the production detector, which trains on all of KDDTrain+ and may have
feedback rows. It can alert where the reference detector does not, and the reverse,
so the two populations need not share attack rates, escape rates or coverage.

- Phase 1 results are claimed for the reference detector's alerts only. They are a
  precondition for Phase 2, not an estimate of it.
- Phase 2 measures production tickets on their own, and reports the tickets on which
  the reference detector does not alert, with their labels.
- A paired backtest of the production and reference detectors is not possible on
  permitted data: the production detector trains on H.

### Assessor v1

**Signals,** from the reference detector's scoring of the raw record:

- the reference alert reason: `both`, `random_forest`, `isolation_forest` or `none`;
- the RF attack score band: below 0.5, 0.5 to 0.9, or at least 0.9;
- the IF risk band: below 0.7, 0.7 to 0.9, or at least 0.9.

These place each ticket in one cell of a 4 × 3 × 3 grid; some cells are empty by
construction.

**Verdict:**

- `unsupported` when an input check fails (above);
- `inconclusive` when the reference detector does not alert, so it disagrees with the
  production alert; when the cell has fewer than 50 calibration rows; or when its
  rate lies between the thresholds;
- `likely_attack` when the cell's calibration attack rate is at least 0.95;
- `likely_benign` when it is at most 0.05.

The verdict says whether the ticket is an attack of any family, not whether its family
is right.

**Confidence** is shown as the attack rate of the ticket's cell, not as a probability
for this ticket, in the form "calibration: _r_% attacks, n = _k_; evaluation: _r_%,
n = _k_". The rates come from the development record that the policy names.

**Rationale** is generated from the signals. An illustration of the format, with
made-up values: "Likely attack. The reference detector's RF and IF both alert; RF
attack score 0.97 (band ≥ 0.9); IF risk 0.84 (band 0.7-0.9)."

**History context** does not affect the verdict in v1 (decision D3). It follows I3
and is stored with the assessment:

- earlier tickets from the same source IP: in the previous hour and in total;
- those tickets' eligible labels (below), as counts;
- earlier labelled tickets with the same predicted class and alert reason, as counts.

NSL-KDD replay assigns source IPs from row indices (`192.0.2.x` in
`src/streaming.py`), so per-IP history on replayed data is synthetic.

### Label Eligibility

Analyst decisions serve as references for agreement, not as ground truth. They cover
only reviewed tickets, and analysts choose which tickets to review, so every figure is
shown with its review coverage.

- **Explicit class only.** A stored `false_positive` with class `normal` may be an
  explicit choice or the old implicit default; the schema stores both identically.
  - Only reviews written after the explicit-class rule covers every write path are
    eligible.
  - Mechanism (D8, per-review provenance, decided by the owner on 5 December): the
    store and CLI change decided on 2 December also writes a `review_provenance` row
    in the same transaction as each review, with the review ID, whether the class was
    chosen explicitly (a class was given; the store never fills one in), and the
    writer version.
  - Reviews without that row are legacy: reported separately, never in the primary
    figures. The rejected alternative, a recorded per-database review-ID watermark,
    would count reviews from an older writer that is still running as eligible.
- **Comparison label.** For each ticket, the first eligible conclusive review is frozen
  as its label:

  | First eligible conclusive review | Label |
  |---|---|
  | `confirmed_attack` | attack |
  | `false_positive`, explicit `normal` | benign |
  | `false_positive`, explicit attack family | attack |

  `needs_investigation` is not conclusive, so a later conclusive review can still be
  the first. Later reviews (revisions and second reviewers) are reported as revision
  and disagreement counts; they never replace the label.
- **Families.** A `false_positive` with an attack class gives an analyst family.
  `confirmed_attack` confirms malice, not the family, so it is reported under the
  predicted family, marked as unverified, or under "unknown family" when the
  prediction is `anomaly`.
- **Exposure.** In Phase 2 nothing assessment-derived leaves the evaluator boundary,
  so labels are unexposed as long as the boundary holds. Phase 3 needs its own exposure
  record (below).
- Unreviewed, undecided and legacy tickets never count as benign.

### Data Model

The assessor's own SQLite file is written only by the assessor and lives inside the
evaluator boundary, at a path given explicitly. As a hygiene check the assessor refuses
a path in the repository or beside the feedback database. That check is not an access
boundary; the boundary is the OS-level separation described below. The feedback
database is opened read-only (`mode=ro`); in WAL mode readers do not block writers.

**Store identity.** Ticket and event IDs can repeat across feedback databases: replay
derives event IDs from row indices (`nsl-kdd-000123` in `src/streaming.py`), so a reset
database followed by a replay reuses both. The feedback store therefore gets a
`store_metadata` table holding a random `store_id`, written once when the table is
created. An existing database gets its ID the first time the new code opens it.
Every assessment and every metric join is keyed by `store_id`.

```sql
CREATE TABLE IF NOT EXISTS assessments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id TEXT NOT NULL,
    ticket_id INTEGER NOT NULL,
    event_id TEXT NOT NULL,
    ticket_created_at TEXT NOT NULL,
    assessor_version TEXT NOT NULL,
    policy_sha256 TEXT NOT NULL,
    reference_sha256 TEXT NOT NULL,
    verdict TEXT NOT NULL CHECK (
        verdict IN ('likely_attack', 'likely_benign', 'inconclusive', 'unsupported')
    ),
    reason TEXT NOT NULL,
    cell TEXT,
    basis_json TEXT NOT NULL,
    history_json TEXT NOT NULL,
    rationale TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (store_id, ticket_id, event_id, policy_sha256)
);
```

- Tickets are referenced by store, ticket and event ID, without a cross-file foreign
  key.
- `basis_json` holds the reference signals, the cell, its rates and sample sizes, and
  the development record's identity.
- The batch commits every 100 tickets. The unique key makes reruns idempotent.
- `store_metadata` and `review_provenance` live in the feedback database; neither is
  read by training.
- There is no exposure table until Phase 3.

### When Assessments Are Made

- Inside the evaluator boundary, a batch command assesses every ticket without an
  assessment for the current policy:
  `python -m src.triage assess --database PATH --output PATH`.
- It prints only how many tickets it assessed and how many failed, never a breakdown
  by verdict, as a precaution if its output is ever seen outside the boundary.
- The console has no assess button, because a console user can review.

### Failures and Retries

- **Global failures** (the policy or the reference detector missing or failing
  verification): the batch stops before writing anything, so no ticket is marked and
  the next run with a verified detector assesses every ticket.
- **Input failures** (the checks above): persisted as `unsupported` with their reason.
  They are permanent for that policy, because the same record always fails the same
  way.
- **Transient failures** (for example, the assessor's own file busy): nothing is
  persisted for that ticket, and the next batch retries it.

### Console

- **Phase 0:** a queue panel on the Model page with counts and aging.
- **Phase 2:** nothing assessment-derived in the console. All outputs stay inside the
  evaluator boundary (below).
- **Phase 3:** per-ticket display, under its own design (below).

### Metrics

**Phase 0, counts and aging only.** No label-based rates until eligibility exists:

- unreviewed tickets by predicted class and alert reason, with their median and
  maximum age;
- time from ticket creation to its first review, median and 90th percentile, at
  one-second resolution;
- tickets whose latest disposition is `needs_investigation`, and their age.

**Phase 2, on eligible conclusive labels,** computed and read only inside the
evaluator boundary:

- **coverage:** the share of assessed tickets with a conclusive verdict, plus
  `unsupported` and `inconclusive` counts by reason;
- **reference disagreement:** production tickets on which the reference detector does
  not alert, with their labels;
- **escape share:** labelled attacks among labelled `likely_benign` verdicts;
- **attack clearance:** labelled attacks called `likely_benign`, as a share of all
  labelled attacks;
- **false-alarm share:** labelled benign tickets among labelled `likely_attack`
  verdicts;
- **uncertainty:** exact (Clopper-Pearson) one-sided 95% upper bounds. A rate needs at
  least 30 in its denominator; otherwise it reads "insufficient evidence".
- **Rows and identities.** Every figure is computed twice: over rows, and over
  distinct 41-input identities (see [Identity Counting](#identity-counting)).
- **Nominal bounds.** The bounds assume independent observations. Counting each
  identity once removes exact repeats, but not near-duplicates, bursts of one attack or
  the selection of tickets that analysts chose to review. Every bound is therefore
  labelled nominal.

Detector misses are not assessor escapes. A connection that the production detector
clears never becomes a ticket, so the assessor never sees it. The backtest reports
misses separately.

### Identity Counting

One rule, used for the backtest split and for every identity-level figure:

- An identity is the SHA-256 of a row's 41 inputs (protocol §2's input hash).
- An identity's label is attack if any of its rows is an attack, and benign
  otherwise. This is deliberately cautious about escapes. Identities whose rows carry
  both labels are counted and reported.
- An identity's verdict is unambiguous: its rows have the same inputs, so the same
  scores, cell and verdict.
- In Phase 2, an identity's label comes from its tickets' eligible labels, by the same
  rule. An identity none of whose tickets has an eligible conclusive label has an
  unknown label, not benign, and is kept out of every labelled denominator.
- A row that fails the input checks (malformed, non-finite, unknown category) may have
  no canonical input hash. Such rows are reported separately, by reason, and never
  enter identity-level figures.

### Evaluator Boundary (Phase 2)

With no authentication, anyone who can use the console can read files beside it, so a
report cannot be restricted by what it shows: a suppressed count can be recovered from
totals and sibling counts. Phase 2 therefore runs on live tickets only behind an
evaluator boundary (decision D9):

- The assessor, its file and every metric live under OS-level access control that no
  reviewer can cross: another OS account whose files reviewers' accounts cannot read,
  or another machine with read-only access to the feedback database. A different path
  on the same account is not a boundary.
- The evaluator, the person who runs the assessor and reads its results, does not
  review. In a deployment with one person who reviews, that means a second person, or
  no live Phase 2.
- Labels are then unexposed while the boundary holds.

Without such a boundary, live Phase 2 stays off and evaluation stays offline, in the
Phase 1 backtest. Reports shared with reviewers are out of scope. Any later proposal
for them must test complementary suppression across totals, counts, rates and slices,
and must state the residual inference risk rather than promise anonymity.

### Backtest

`scripts/backtest_triage.py` writes `docs/evaluation/triage_backtest/` records and a
Markdown summary.

**Hold-out boundary:**

- KDDTrain+'s SHA-256 must equal the hold-out manifest's `source_sha256`. The real
  KDDTrain+ is read only with the approved manifest's exact bytes, and every
  manifest's index digest, count, order and bounds are checked before parsing.
- H's line indices are skipped while parsing, so no H row is parsed, fitted or
  scored.
- Every row's label must map to one of the five families; any other label stops the
  run rather than counting as an attack.
- Only the shift part reads KDDTest+. Draft 8 records 134 H rows whose 41 inputs equal
  a KDDTest+ row, and already excludes them from the pilot's E. So scoring KDDTest+
  never scores the pilot's evaluation rows.
- KDDTest+ is a reused shift check, not E3 confirmation.

**Splits:**

- D's fit rows (80,622) and development rows (20,156), as in ADR-002 (stratified,
  seed 20261128). Development rows whose 41 inputs equal a fit row are dropped and
  counted, as amendment A5 does.
- The remaining development rows are split into a calibration half and an evaluation
  half **by input identity**: all rows sharing the same 41 inputs go to the same half.
  - Groups are assigned with a fixed seed (20261204), stratified by the group's label
    under [Identity Counting](#identity-counting); groups with mixed labels are counted.
  - The record lists group and row counts per half, and the run asserts that no
    identity is in both.
  - Cell rates come only from the calibration half; performance is estimated only on
    the evaluation half.
- KDDTest+ rows whose 41 inputs equal any D row are dropped and counted by the part
  they match: fit, calibration or evaluation.

**Two parts, in order:**

1. **Development part.**
   - Trains and saves the reference detector.
   - Builds the cell table on the calibration half and evaluates the proposed policy on
     the evaluation half.
   - Writes the development record, with the frozen policy and the pre-registered ship
     rule (D2). The record's identity is the SHA-256 of its canonical JSON.
   - The record includes an `implementation_id`: the SHA-256 of a map from each file
     that trains, scores or labels in the backtest (the backtest script, the assessor
     module and the recipe files it imports) to its SHA-256, together with the
     configuration (splits, seeds, bands, thresholds) and library versions. Approving
     the record therefore approves the exact implementation.
2. **Review and reservation.** After the development record is reviewed, the owner
   commits the line
   `Triage shift approval: development_record_id=<id> shift_sha256=<sha256>` to
   `docs/evaluation/triage_backtest/approvals.md` on `main`, naming the KDDTest+ file's
   SHA-256. This commit is the reservation: it comes before any scoring, and `main`'s
   history orders it (below).
3. **Shift part.** Refuses unless:
   - it runs at the tip of the local `main` with a clean working tree;
   - the approval line is the binding reservation, or a later one (below);
   - `<id>` equals the identity recomputed from the supplied development record;
   - `shift_sha256` equals the KDDTest+ file's SHA-256;
   - the `implementation_id` recomputed from the current files, configuration and
     library versions equals the record's.

   It then scores KDDTest+ with the reference detector and writes the shift record,
   which names its reservation commit, with the same metrics against the same rule.

**First use of KDDTest+.**

- **Authoritative order.** `main` is the only ref that counts, and its first-parent
  history is the only order. Walking it from the root, each approval line belongs to
  the first first-parent commit whose tree contains it and whose first parent's tree
  does not.
  - The first such commit holds the binding reservation. If it adds more than one
    approval line, the reservation is ambiguous: no line is binding, every line is
    exploratory, and binding evidence then needs a separately approved validation plan.
  - Lines added by later first-parent commits are exploratory.
  - A line not yet on `main` (on a branch, or in a divergent history) is not a
    reservation, and the shift part does not run outside `main`.
  - Commit timestamps are never used.
- An exploratory result cannot satisfy the ship rule for a changed policy; that needs
  a separately approved validation plan on data not yet used for this design.
- The binding line is in one of two states:
  - **Reserved:** the line is committed but no shift record for it is. A run, whether
    the first or after an interruption, scores and writes the shift record. With the
    detector, data and implementation verified, scoring is deterministic, so
    interrupted, repeated or concurrent runs produce the same record.
  - **Completed:** the owner has committed the shift record on `main`. A later run
    under that line replays it: it recomputes the result and compares it with the
    committed record. A match reports the committed result and a mismatch is an error.
    Neither creates new binding evidence.
  - Replay also checks that the reservation commit named in the record is still on
    `main`'s first-parent history.
- The ordering relies on a trusted local workflow, as E3's anchors do: the owner
  keeps `main` linear and never rewrites it.

**Outputs, per arm:**

- detector misses (attacks the reference detector does not alert on), separate from
  assessor escapes;
- alerts by reason, and each cell's size and attack rate;
- the Phase 2 metrics for the proposed policy, with nominal bounds over rows and over
  distinct identities, by family and alert reason;
- `unsupported` (failed input checks) and `inconclusive` counts, and the dropped
  duplicates.

The claims are for the reference detector's own alerts only (see
[Reference Detector](#reference-detector)).

**Record:** input SHA-256s, the hold-out manifest's SHA-256, `train_id`, the reference
detector's and the policy's SHA-256, the `implementation_id`, settings, seeds, library
versions and a schema version, validated on every rerun like the other measurement
scripts. A refit need not reproduce the detector's bytes (RF trees can serialise
different padding bytes), so a rerun replays: it verifies and reuses the saved
detector and must reproduce the record exactly. Fitting afresh is an explicit choice
that records new evidence. Each detector is stored once, never replaced, as
`models/triage_reference/<SHA-256>.joblib`, never in the console's model or a
registry. The record is published after its detector, in one atomic replace, so a
failure never leaves an earlier record without its detector. The summary is a view
of the record and is rewritten when stale. Each input is read once and parsed from
the bytes that were hashed.

### Ship Rule (Pre-Registered, D2)

The owner set these values on 5 December, before the development part ran, so before
either arm was scored. The policy ships to Phase 2 only if **both** the development
evaluation half **and** a binding shift arm meet each bound **over rows and over
distinct identities**:

- an upper bound on the escape share of at most 2%. With no escapes, that needs about
  150 `likely_benign` verdicts, and as many distinct identities;
- an upper bound on attack clearance of at most 1%. With none cleared, that needs
  about 300 labelled attacks, and as many distinct identities.

Requiring the identity-level pass sets a minimum of distinct support. Without it, 150
repeats of one benign input with no escapes would give a row bound of 1.98%, while that
single identity gives 95%.

The consequences are fixed in advance:

- A failed bound, or too few rows or identities for a bound ("no evidence"), on
  either arm blocks shipping.
- Per-family slices and coverage are diagnostic: they are reported but do not decide.
- A changed policy after the shift result is a new design cycle with a new development
  record. Its shift result is exploratory (see "First use of KDDTest+" above) and
  cannot pass this rule.
- Even when they pass, the bounds are nominal (see [Metrics](#metrics)).

### Phase 3 Boundary

Per-ticket display needs its own reviewed design. Any such design must provide:

- a durable exposure record, written before a verdict is rendered and ordered against
  reviews without ambiguity (for example, by the highest review ID at render time).
  If the record cannot be written, the verdict is not shown;
- reviews made after exposure are labelled exposed and reported separately, and an
  exposure that cannot be established counts as unknown, never as unexposed;
- a decision on the training eligibility of exposed reviews: exclude those tickets
  from cohorts, or have the owner accept the influence explicitly.

### Expected Value on This Data

From the published cross-distribution metrics
([`metrics.json`](evaluation/cross_distribution/metrics.json): RF trained on
KDDTrain+, scored on KDDTest+), derived per class. These are RF-only figures, not
fused or assessor results:

- 267 of the 9,711 normal rows are predicted as an attack family: 3.4% of the 7,833
  RF alerts are benign.
- 5,267 of the 12,833 attacks are predicted normal: 41.0% are missed. R2L recall is
  4.7% (136 of 2,885) and U2R recall 9.0% (6 of 67).
- IF-only alerts are not in these figures; the backtest counts them.

So on this data there is little benign noise to clear and many missed attacks. The
assessor's value here is explicit, auditable evidence and a measurement framework,
not a shorter queue. We also expect IF-only cells to look benign on development rows,
where the RF misses little. But the Isolation Forest exists to catch what the RF
misses, so under shift those cells are where escapes are most likely. The backtest
tests that expectation before any verdict is recorded.

## Testing

- **Assessor:** band edges and cell assignment; verdict rules, including
  `inconclusive` when the reference detector does not alert; the policy hash;
  deterministic rationale text.
- **Compatibility and failures:**
  - a malformed raw record and an unknown categorical value each give a persisted
    `unsupported`, in Phase 2 and in the backtest alike;
  - a missing or mismatched reference detector stops the batch with nothing
    persisted, and a later run with the verified detector assesses every ticket;
  - a transient write failure persists nothing for that ticket, and the next batch
    assesses it.
- **Store identity:** a reset feedback database followed by a replay that reuses
  ticket and event IDs gets a new `store_id`, and old assessments neither match nor
  block its tickets.
- **Scoring parity:** the assessor's reference scores equal `score_connection`'s for
  the same bundle and record.
- **Point in time:** later reviews, same-second reviews and the ticket's own reviews
  never change an assessment; the `unknown` IP is not grouped as one host.
- **Isolation:** assessments live in another file; `review_snapshot`,
  `feedback_examples` and the cohort snapshot digest are unchanged; promotion and its
  freshness check behave as before.
- **Contention:** ticket logging and review writes are not delayed while a batch runs.
- **Labels:**
  - legacy reviews without provenance are excluded;
  - the first eligible conclusive review is frozen as the label, including after an
    earlier `needs_investigation`;
  - a revision and a disagreeing second reviewer are counted, not substituted;
  - a false positive with an attack class counts as an attack;
  - a confirmed attack is reported under its predicted family, marked unverified.
- **Metrics:** the rates with their bounds over rows and identities; small
  denominators read "insufficient evidence"; unreviewed and undecided tickets never
  count as benign.
- **Identity counting:**
  - an identity with any attack row counts as an attack, and mixed identities are
    counted;
  - 150 repeats of one benign input fail the identity-level bound;
  - an identity with no eligible conclusive label is unknown and stays out of
    labelled denominators;
  - a row without a canonical input hash is reported apart and never counted as an
    identity;
  - the same rule drives the split and the identity-level figures.
- **Outputs:**
  - the hygiene check refuses an output path in the repository or beside the feedback
    database;
  - the console has no assessment-derived element;
  - the batch output holds no breakdown by verdict.
- **Backtest:**
  - synthetic data;
  - hold-out indices skipped at parse time, and the source hash checked;
  - duplicate drops counted, and no input identity in both halves;
  - the shift part refuses without an approval line naming the exact record identity,
    and with a line naming a different one;
  - the shift part refuses when `shift_sha256` or the `implementation_id` differs,
    including a changed scoring file or library version;
  - the shift part refuses off `main`'s tip, on a dirty tree and on a detached HEAD;
  - reservation order, in fixture repositories:
    - an approval line only on an unmerged branch is no reservation;
    - lines brought in by two different first-parent commits make the earlier binding
      and the later exploratory, whatever their commit timestamps;
    - two lines added by one first-parent commit leave no binding line;
  - an interrupted reserved run, rerun, writes the same shift record;
  - a completed line replays: a matching result is reported; an altered committed
    record, a changed result or a reservation commit no longer on `main`'s
    first-parent history is an error.

## Rollout

Each phase is its own reviewed change.

1. **Phase 0**: queue counts and aging only. Merged in PR #22.
2. **Phase 1** after D2: the development part, its review and the owner's approval
   line, then the shift part and the owner's commit of its shift record. Implemented
   in `scripts/backtest_triage.py` and `src/triage_assessor.py` (PR #24); the
   development record is in `docs/evaluation/triage_backtest/`.
   - **Closed by the owner on 6 December: no-ship.** On the development evaluation
     half the policy called no alert likely benign, so the escape-share bound had no
     evidence and the pre-registered rule blocks shipping. No approval line was
     committed and KDDTest+ was not scored for this policy. Phase 2 and Phase 3 do
     not proceed for it; Phase 0's queue panel remains the triage feature. A
     different assessor would be a new design with its own pre-registration.
3. **Phase 2** only when all of these hold: the ship rule passed on a binding shift
   result; the explicit-class change has landed with its provenance mechanism (D8);
   and an evaluator boundary exists (D9). It then adds the assessor, its
   database, the store identity and the batch command.
4. **Phase 3** only under its own design, and only if Phase 2 meets the owner's bar
   (D6).

## Decisions Needed

D1, D2, D3, D7 and D8 were decided by the owner on 5 December, as proposed.

- **D1** The invariants as written, including no per-ticket display in Phase 2.
  Decided as written.
- **D2** The verdict thresholds and minimum cell size (0.95 and 0.05, at least 50
  calibration rows), and the pre-registered ship rule with its consequences (both arms
  must pass over rows and identities, and a failure or "no evidence" blocks). Decided
  as proposed.
- **D3** Whether history affects the verdict in v1. Decided: no; it is context only.
- **D4** Storage: a separate database file (proposed) or new tables in the feedback
  database.
- **D5** Where results live: Phase 0 queue panels on the Model page (proposed); Phase
  2 outputs only inside the evaluator boundary, with no shared reports.
- **D6** The criteria for Phase 3. Proposed: the D2 bounds met on eligible analyst
  labels, any observed escape in U2R or R2L blocking, and rare families reported as
  "insufficient evidence" rather than relied on.
- **D7** The phase order above. Decided as written.
- **D8** The label-eligibility mechanism. Decided by the owner on 5 December:
  per-review provenance, written by the explicit-class change.
- **D9** The evaluator boundary for Phase 2: who the evaluator is (someone who does not
  review), and the OS-level separation (a separate account or machine that no reviewer
  can read). Without one, Phase 2 does not run on live tickets.

## Later Work

Each item needs its own design and decision:

- **Missed-detection reports** (the article's detection-gap idea). Today analyst
  feedback can only make the model quieter: cleared connections are not stored, and
  only false-positive corrections feed retraining. Letting an analyst flag a cleared
  connection as a missed attack would close that gap. It would pass through the same
  two-reviewer consensus and the G2 budget, and it affects retraining, so it also
  interacts with E3.
- **Incident grouping:** group tickets by source IP and time window into one unit of
  work, with the family-to-MITRE-tactic sequence as its story, and keep incident status
  separate from per-alert reviews. NSL-KDD rows have no real hosts or timestamps, so
  this stays demo-grade until a live feature adapter (H2) exists.
- **Ticket-run traces:** record the provider and model, the lookups called, whether the
  LLM output passed validation or fell back, and why. This extends the F1 telemetry
  toward F2.
- **Auto-close:** only after Phase 2 evidence. It would be off by default, enabled per
  family, never for U2R or R2L, reversible, and never a training label.

## Risks

| Risk | Mitigation |
|---|---|
| Advice influences reviews that later train the model | No per-ticket display in Phase 2; Phase 3 boundary |
| Aggregates reveal individual verdicts | No shared reports; every output stays inside the evaluator boundary (D9) |
| Repeated rows pass for broad evidence | Bounds must pass over distinct identities as well as rows |
| KDDTest+ is reused to rescue a changed policy | Only the first approval on `main`'s first-parent history can bind; later runs are exploratory |
| Approvals on different branches each look first | Only `main` counts; off-main lines are no reservation; a double first commit binds nothing |
| A rerun scores with different code | `implementation_id` in the approved record, checked before scoring |
| An interrupted or repeated shift run claims new evidence | Reserved and completed states; deterministic rerun and replay |
| Old implicit NORMAL reviews pass as benign labels | Explicit-class provenance; legacy reported apart |
| A good escape share hides low coverage | Coverage and attack clearance reported beside it |
| Small or rare-class samples look decisive | Upper bounds, minimum denominators, "insufficient evidence" |
| Dependent rows and selective review make bounds optimistic | Bounds over rows and identities, labelled nominal |
| A cell table is applied to a different detector | Frozen reference detector, verified by SHA-256 |
| Backtest results are read as production results | Claims limited to the reference population; Phase 2 measured separately |
| Calibration does not hold under shift | Identity-grouped halves, pre-registered rule, binding shift check |
| A reset store's tickets collide with old assessments | `store_id` in every key and join |
| A missing artifact marks tickets permanently | Global failures persist nothing |
| Assessor writes delay the queue | Separate file, read-only feedback connection |

## Alternatives Considered

- **Using the production model's own scores with a per-model table:** rejected.
  - The production baseline trains on all of KDDTrain+, including H, so building it
    for the backtest would read H.
  - Every labelled row outside its training set is in KDDTest+, which would then be
    both the calibration data and the shift check.
  - Feedback retraining also changes its scores.
- **An LLM assessor,** as in the article: richer rationale, but non-deterministic,
  harder to replay and audit, and it needs a model in the decision path. Deferred; a
  local model could later summarise the deterministic factors.
- **A learned meta-classifier** over the signals: better calibration, but another
  trained model to govern and validate. The cell table is transparent enough for v1.
- **Showing verdicts after a ticket's first review:** rejected for Phase 2, because
  later reviews of the same ticket can still enter training.
- **An evaluation quarantine instead of an evaluator boundary:** rejected.
  - Excluding assessed tickets in `build_cohort` would not cover the library path:
    without a feedback policy, `retrain_from_feedback` trains on
    `FeedbackStore.feedback_examples()` (`src/retrain.py`).
  - Any such exclusion changes training eligibility and cohort freshness, which breaks
    the no-training-change invariant. It would be a separate eligibility and recipe
    change, not part of this design.
- **Writing verdicts as reviews from a "system" reviewer:** rejected, because they
  would enter cohorts and break I1.
