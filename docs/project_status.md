# Project Status and Verification

Snapshot: **22 December 2026**, `main` at `315bf09` (PR #47). This is a dated evidence
record, not a claim that every roadmap item is complete. It replaces the 19 December
snapshot; earlier task-level evidence stays in the task records linked at the end.

## Verification Snapshot

| Check | Evidence | Scope / limitation |
|---|---|---|
| Unit/AppTest tests | 1,141 passed and 2 skipped (one needs a symbolic link, which Windows did not allow; one needs POSIX file permissions): 89.43% on 22 December (Windows, Python 3.12.14); 70% floor enforced. CI's Python 3.11 and 3.12 jobs each passed 1,140 and skipped 3, at 89.41%, on `main` at `315bf09` ([run 50813509099](https://github.com/opandey1/AI-SOC-Assistant/actions/runs/50813509099)) | 3,975 runtime statements. Statement coverage is not semantic completeness. |
| Lint and dependency consistency | Black (83 files), flake8, `pip check` and `python -m scripts.check_environment` (95 locked packages, no problems) pass | Same local run; CI repeats them on Linux. |
| GitHub Actions | Every job passed on `main` at `315bf09` (PR #47, 21 December) in [run 50813509099](https://github.com/opandey1/AI-SOC-Assistant/actions/runs/50813509099): Python 3.11 and 3.12 (lock comparison, dependency audit, Black, flake8 and tests), Browser regression (Chromium), and Build non-root container (lock comparison, Compose smoke test and Grype scan) | Earlier milestone runs are linked in the rows below, and November's PR #6 and #7 runs are [45666223921](https://github.com/opandey1/AI-SOC-Assistant/actions/runs/45666223921) and [45676311393](https://github.com/opandey1/AI-SOC-Assistant/actions/runs/45676311393). Two Chromium failures then were diagnosed from CI logs and fixed in PRs #5 and #6. |
| Browser suite | 52 collected Chromium cases: 20 console workflows and 4 candidate lifecycle workflows at 1440/1024/390/320 px, 3 readiness checks, 1 contrast case and 24 busy-console cases; blocking CI job, which passed on `main` at `315bf09` | [Dated verification and C14 scope](browser_testing.md#a-busy-console---17-december-2026). Synthetic fixtures, not a quality benchmark. |
| Real-data candidate check | Two governed candidates trained on KDDTrain+ and evaluated on KDDTest+ on 25 November; both rejected | Each added five correct corrections whose own predictions stayed the same. Each lowered accuracy and some class recalls while raising macro F1, so the zero-tolerance check rejected both. See [real-data review evidence](candidate_governance.md#real-data-review-evidence). Open under E3. |
| Dependency pins | Python 3.11 and 3.12 (3.10 dropped on 6 December; end of life since 1 October). `requirements.txt` locks every runtime package for local installs, CI and Docker, generated from the direct pins in `requirements.in`; `scripts/check_environment.py` compares an installation with it | E9, merged in PR #27 on 11 December; every job passed on `main` afterwards ([run 48819044703](https://github.com/opandey1/AI-SOC-Assistant/actions/runs/48819044703)), including the first Linux installs of the lock and the comparison inside the Docker image. Linux versions are those of the green 9 December run, except `orjson` and the two packages that required it (see the [dependency record](#workstream-record)). Windows was checked locally on Python 3.12; macOS is resolved, not tested. Versions are locked, not file hashes. The test and browser tools have locks of their own (E13, merged in PR #30 on 12 December; every job passed on `main`, [run 48990425621](https://github.com/opandey1/AI-SOC-Assistant/actions/runs/48990425621)). Since PR #31 (E14, merged 12 December; every job passed on `main`, [run 49003846451](https://github.com/opandey1/AI-SOC-Assistant/actions/runs/49003846451)), CI checks each tool install against the runtime lock and that tool's lock together, and the console names an unsupported or mismatched Python. PR #46 (E15) added how to recover without losing the old environment, and PR #47 (E16) made the lock comparison name a package record whose metadata it cannot use. |
| Dependency advisories | `pip-audit` 2.7.3 `--strict` on 22 December: one in the runtime lock, [GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) in Pillow 13.0.0, and none in the two tool locks. The owner accepted it until 15 January 2027 | It was published on 22 December with no fixed release, and stopped CI's audit that day (run 50988965760); the audit had passed on 21 December (run 50813509099). Nothing here uses the affected function ([reasons and exit](dependencies.md#dependency-advisories)). Until the lock, the audit resolved `requirements.txt` itself and never reported `packaging`; it now fails if any locked package is left out. On 26 November there were 60 in 8 packages, and the CI audit step was non-blocking. The LangChain/LangGraph 1.x pins cleared 18; Streamlit 1.68 with Pillow 13.0.0, pinned directly, cleared the 42 in Pillow 12.3.0. CI's audit step blocks on any advisory not in `pip-audit-accepted.txt`, an incomplete scan or an expired review date (see the [dependency record](#workstream-record)). |
| Container image | CI builds the image, compares its packages with the lock, runs it through `docker-compose.yml` (`scripts/smoke_test_container.py`) and scans it with Grype (`scripts/scan_image.py`, blocking on any vulnerability with a fix the image can take) | Passed again on `main` at `315bf09` on 21 December. E4/E5, merged in PR #28 on 12 December. Both passed in CI on the PR and on `main` ([run 48968813299](https://github.com/opandey1/AI-SOC-Assistant/actions/runs/48968813299): smoke test 13 s, scan 87 s); there is no Docker here. Checked locally beforehand: the smoke test's commands on an `/app`-shaped copy, its merged Compose configuration rendered by Compose 5.1.3, and Grype 0.122.1 on the published base image and on the locked packages. The base image fails the gate with 84 fixable matches, and the Dockerfile's Debian updates and the removal of `setuptools` and `wheel` address all of them. |
| Figma file | Design-system pass on 12–13 December with the full Figma connector, saved as version 2432150671269320635. It used an estimated 13 to 15 calls; the Starter plan allows [up to 20 read calls a month](https://developers.figma.com/docs/figma-mcp-server/rate-limits-access/), and the Figma account page shows the exact count | Items 27, 28, 30, 31 and 6 done; item 29 partial (see Closed Tracking Items and Partial Progress). Checked by renders of the saved file; Codex read the Screens page on 12 December, not Foundations or Components. Items 2–5 and 7–26 were not rechecked. 135 of 151 ledger entries have app captures, kept outside the repository. Some have earlier Figma designs; the new app-parity pass has not begun. |
| Evolution brief | Dated 9 October 2026 checkpoint (155 tests) | Kept as a snapshot, not regenerated: the README links it as one, and this record holds the current numbers. |
| Public README and assets | README restructured (PR #42); architecture and model-governance diagrams (PR #41); command-line demo assets generated from a recorded run (PR #40); console screenshots and walkthrough (PR #39). All merged on 19 December. That day `scripts/generate_readme_assets.py` reproduced the demo assets byte for byte, and the walkthrough GIF from its frames (kept outside the repository); the diagrams' generator, kept outside the repository, reproduced both SVGs and passed its Chromium layout checks; and every relative link in the tracked Markdown files resolved. | The console images use a staged synthetic workspace ([how they were made](console_screenshots.md)). External links were checked the same day; the Figma links need access to the owner's file. |

## November Review Cycles

Claude reviewed the October code on 25 November in three cycles. Codex fixed each set
of findings, Claude approved the fixes, and the owner merged them.

| Area reviewed | Fixed | Merged |
|---|---|---|
| Candidate registry and feedback policy | A promote, rollback or report call on a registry folder without a database created an empty file that stopped the whole console; agreeing non-correction votes were counted as conflicts; six registry safeguards had no tests | PR #4 |
| Retraining, Model Operations and the Streamlit pin | Governance failures show a reason code and recovery step without exposing exception text; rejected candidates show their reasons beside the metrics; the Streamlit web stack is version-constrained | PR #6 |
| Triage, Review queue, UI helpers and browser harness | Source IPs are validated before scoring; a review is saved to the drafted ticket even if new alerts arrive before "Record review" | PR #7 |

PR #5 (Streamlit 1.62.0 for font serving) and the PR #6 download fix were CI-driven
repairs outside the review cycles. Two review findings were deferred; E3 stays open,
and G2 was decided and implemented on 28 November:

- **E3 — acceptance rule.** On the real data, both candidates tried added five correct
  corrections whose own predictions stayed the same. Each lowered accuracy and some
  class recalls while raising macro F1, and the zero-tolerance check rejected both.
  These are two observed trade-offs under the current rule. Matched controls measured
  afterwards ([ADR-001](e3_acceptance_rule.md)) show that the current rule also rejects
  every seed-only refit, and that the same cohort can pass or fail depending on the
  seed. On 27 November the owner chose Option C with a deployed-model check. Its
  [protocol](e3_protocol.md) (draft 8) was approved and merged in PR #11, and its text
  will not change. The checker, runner, fixture and recipe identities it freezes are
  fixed only from the pilot, so the implementation and G2 can still change them. The
  offline checker for the new rule merged in PR #15; it changes no training, promotion
  or registry code. G2 (below) changed the weight plan the protocol describes.
  [Amendment 1](e3_protocol_amendment_1.md), merged in PR #19, keeps G2 in force and
  defers the one-time pilot until a design under G2 can credibly give criterion (b) its
  coverage. The current label flips have not demonstrated that coverage, and it appears
  unlikely. Switching the rule on still needs the remaining fixtures, a pilot on a
  KDDTrain+ hold-out and a confirmatory run on new data (H1, deferred by the owner on
  1 December).
- **G2 — weight caps.** Decided and implemented on 28 November
  ([ADR-002](g2_weight_caps.md)). Governed retraining always oversamples, and each
  class's corrections carry at most 5% of that class's class-weighted training mass,
  with at most half of that budget credited to one reviewer label. On the full training
  set a class's corrections are first scaled at 142 corrections at weight 25 (60 at
  weight 60). Before this, the 10% total / 5% per-label caps first scaled at 1,347
  (562) and ignored class weights. Candidates trained before the change must be
  retrained.

## Closed Tracking Items

The stable IDs below refer to the workspace's `PENDING_ITEMS.md` and
`FIGMA_DESIGN_BACKLOG.md`, which live one level above this Git repository and are not
included in its commits.

- **B1 - Git attributes:** catch-all precedes specific rules; PDFs and images are binary.
- **B2 - Interpreter verification:** actual local versions are recorded above. The project's
  `.venv` runs Python 3.12.14, inside the CI matrix. Its base interpreter came bundled with
  another application; installing an independent one is an optional follow-up.
- **C1 - Ticket formatting:** template headings, sample ticket and tests are coordinated.
- **C2/C3 - Architecture diagram:** on 19 December (PR #41) a generated diagram replaced
  the one these items covered. Its text stays live and accessible, and in Chromium, with
  the default fonts, Arial and Verdana, every text sits inside its card without overlaps.
- **C4 - Review controls:** native captioned disposition cards and coloured family pills,
  explicit choice/name validation, ticket-scoped drafts and safe queue resets. Since PR #7
  a submitted review is attributed to the drafted ticket. Since 29 November a false
  positive needs an explicitly chosen corrected class; there is no NORMAL default.
  Since PR #23 (5 December) the store API and the CLI reject one without a class too,
  and every new review gets a provenance row. Live Figma parity is unverified.
- **C5 - Persistence caption:** states that only generated alert tickets are stored.
- **C8 - Isolation-only verdict:** when only Isolation Forest raises the alert, the
  verdict card's Random Forest row names the forest's own class (usually normal) while
  the chip keeps the fused "anomaly" verdict. It had printed "Predicted class: anomaly"
  beside the forest's confidence in another class.
- **C9 - Candidate heading:** the Model operations tiles are headed "SELECTED
  CANDIDATE". They show the record chosen in Candidate selection, which can be older
  than the latest; the heading said "LATEST CANDIDATE".
- **C10 - Disposition cards:** each review disposition card again contains its description,
  and the three cards share the group's width. Streamlit 1.64+ renders an option's
  description beside its label in a per-option wrapper, so the card, with its hover,
  selected and focus states, is now drawn on the wrapper rather than the label. Found in
  the Figma reference pack; the browser suite checks the geometry at four widths. The
  description itself does not select the option; the title and the radio do.
- **C11 - Triage status box:** the box stays open while an analysis or a replay runs, so
  the active model, the replay's progress bar and its per-event lines can be seen.
  Streamlit leaves `expanded` out of a label-only update, and the browser then drew the box
  closed. Once the runtime has loaded, the label now says "Analyzing connection" or
  "Replaying events" instead of "Loading detection runtime".
- **C12 - Submitted reviews:** once the submit callback has captured a review, the console
  keeps it across interrupted runs and saves it at most once, in the order sent. A press
  overtaken before or during its callback can be lost without a message, a Streamlit limit,
  so a visible confirmation is not guaranteed for every press. Streamlit stops a run when
  another change arrives, and a review that the stopped run had taken was lost, or stored
  without a confirmation. A submission now outlives its run (`src/review_submission.py`),
  and a later run waits for a save that is still being written. A different review sent in
  the meantime no longer replaces it; both are answered, and the second is refused, like any
  other, if the analyst has left the queue before its save began. A double-click stored two
  reviews under the All filter; it now stores one. A review sent as the console stops, for
  its dataset, registry or database, is reported as not saved, even if that message is
  interrupted. A timing question remains open (C15): the C14 review found two stored reviews
  without a visible confirmation when switching to All immediately after saving. See
  [browser_testing.md](browser_testing.md#a-busy-console---17-december-2026).
- **C13 - Missing dataset:** the console's message no longer mentions `--train` and
  `--test`, which only the command-line tools have. `src/ingest.py` is unchanged, because
  its hash is part of the E3 recipe.
- **C14 - Interrupted analysis and training:** Triage (including replay) and Retrain
  each admit one operation at a time per Streamlit session. Returning shows progress
  or the outcome. An interrupted cold load reports that scoring did not run; a replay
  finishes the current event and retains the partial feed. A different database,
  detector or registry generation invalidates a verdict. A training receipt instead
  reports the original success or failure once, naming the source database if it
  differs. Training does not promote the candidate. No cross-tab or restart guarantee.
  See [busy-console tests](browser_testing.md#a-busy-console---17-december-2026).
- **C16 - Waiting pages:** while Triage or Model waits for earlier work, the page just
  left no longer stays on screen, faded but readable. Each workspace now draws in its own
  slot, so a run clears the others first (PR #45, 20 December; busy-console cases 23-24).
- **D1 - JSON browser verification:** real normal/alert submissions, invalid input,
  rendered SHAP evidence and ticket download checked against an isolated database.
- **D2 - Narrow viewports, sampled core paths:** all three workspaces have four-width
  evidence. This closes the named gap, not whole-app or device certification.
- **D5 - Training stopped before it starts:** a Chromium case holds a claimed request
  before training begins. It checks the interruption message, that nothing was trained or
  changed, and that one retry saves one candidate (PR #44, 20 December).
- **E1 - Coverage measurement:** unexecuted runtime files stay in the denominator; floor 70%.
- **E2 - Dependency audit capability:** CI runs `pip-audit --strict` through
  `scripts/audit_dependencies.py`, which blocks on unaccepted advisories, incomplete
  scans and an expired review date (non-blocking before the 6 December change).
  Closing the scanner setup does **not** close advisory remediation (see the advisory
  row above).
- **E6 - Portable browser suite and CI:** isolated fixtures, workflow/layout assertions and
  a blocking Chromium job; the two November Chromium failures were fixed in PRs #5 and #6.
- **E9 - Dependency locking:** every runtime package's version is locked in
  `requirements.txt` (PR #27, 11 December), and the test and browser tools' versions in
  locks of their own (E13, PR #30, 12 December). File hashes are not locked.
- **E15 - Environment recovery:** when the console stops for an unsupported Python, or a
  numpy whose wheel tags name another version, it tells the operator what to do. It works
  the advice out from files alone, starts no program and moves nothing. For a numpy record
  from outside the environment, the advice leaves the environment alone; for a damaged
  project `.venv`, it is to move that aside under an unused name and keep it until the
  replacement has been checked. A test starts the console in a
  fresh process and checks that it stops before numpy, pandas or PyArrow can load
  (PR #46, 20 December). See [dependencies.md](dependencies.md#supported-python).
- **E16 - Unreadable package metadata:** a numpy `METADATA` file that cannot be read no
  longer stops the console with an exception. When numpy's record has wheel tags, the
  console still compares them with the running Python; a match does not establish that
  numpy will load. The lock
  comparison reports a record whose metadata it cannot use, with what to do, instead of
  crashing or passing over it (PR #47, 21 December).
- **F1 - LLM fallback telemetry:** rejection reason codes and provider failures are logged
  without ticket payloads. This is not a complete application-event log stream (F2).
- **G1 - Default eligible cohort minimum:** five consensus-approved corrections. A
  prototype policy, not statistical assurance.
- **G2 - Agreement and weight caps:** two-label unanimous agreement, conflict holdout and
  a per-class budget apply to governed candidates (caps in PR #16, 28 November). Limits
  that remain: the budget bounds the corrections' weight, not their effect, so a small
  cohort where the training set has no rows can still decide predictions there; and
  reviewer labels are free text, not authenticated (G5).
- **G3 - Local candidate lifecycle:** separate bundles, RF non-regression checks, explicit
  promotion and rollback, integrity and freshness checks, transactional selection and
  history. Both candidates tried on the real data were rejected by the acceptance
  check (E3).
- **Figma item 1 - Evaluation panel:** completed in Figma and implemented in the app via
  `abb36b9` and `4ecfcf1`; [screen reference](https://www.figma.com/design/qh0Rkefos51ldMTGsL6FN0?node-id=12-4).
- **Figma items 27, 28, 30, 31 and 6 - Design system:** done in the file on 13 December.
  - Item 27: the [Foundations page](https://www.figma.com/design/qh0Rkefos51ldMTGsL6FN0?node-id=35-2)
    shows colour, type, spacing and radius specimens bound to the live tokens (38
    variables, 31 text styles).
  - Item 28: the 26 hand-built tiles, evidence rows and family chips on the screens are
    now instances.
  - Item 30: every text layer on all three pages uses a text style.
  - Item 31: hover, focus, disabled, error and selected variants, with a 2px focus ring
    like the app's outline.
  - Item 6: the Review queue's [no-ticket-selected detail column](https://www.figma.com/design/qh0Rkefos51ldMTGsL6FN0?node-id=36-211),
    as the app draws it.

## Partial Progress, Not Closure

- **E3:** functional real-fit tests and a local RF non-regression check exist; two
  real-data candidates were rejected under the zero-tolerance rule while macro F1 rose.
  Matched controls are measured (ADR-001); a revised acceptance rule, independent
  quality evaluation and rare-class floors remain open.
- **G4:** cohort status, conflict holdout and per-label peer-agreement diagnostics exist;
  agreeing non-correction votes no longer count as conflicts (PR #4). Peer agreement is
  not label correctness; ground-truth reliability analysis and adjudication remain open.
- **E7/E8:** local bundles link dataset, source and correction hashes, review IDs, Git
  state, parameters, versions, metrics and digests; the registry no longer creates empty
  storage on read. Complete dependency closure, archived dirty sources, signed lineage and
  remote/shadow operations remain open.
- **D3:** CI builds, starts and scans the image (E5, E4; PR #28). Docker is not
  available locally.
- **Figma items 2-5 and 29:** app counterparts are implemented and browser-checked;
  items 2-5 remain historically open as drawings. Item 29 now has ten reusable
  components with variants (Button, Input, SegmentedItem and SegmentedControl,
  FilterChip, Callout, StatusBadge, ProgressTrack, KeyValueRow, EmptyState), but the
  screens still draw their own buttons, inputs, filters, callouts and badges. The
  Foundations page also records three contrast findings (PENDING_ITEMS C7). The app and
  the Figma file keep these colours separately. **The app now meets them** (PR #33,
  merged 13 December as `b33f701`; measured in Chromium by
  `browser_tests/test_contrast.py`). The
  Figma variables keep the old colours until the Figma pass mirrors the app:
  - text/tertiary `#6B7688` → `#798496`: 4.01:1 → 4.88:1 on the panel surface and
    3.72:1 → 4.51:1 on elevated tiles (4.5:1 needed);
  - primary button label `#FFFFFF` → `#0A0D13` on `#7C6CF6`: 3.94:1 → 4.94:1. Hover
    and keyboard focus use accent/hover `#9B8DF9` (7.01:1), because Streamlit's darker
    hover fill would leave a dark label at about 2.5:1. Figma's label is still 3.32:1;
  - input and control boundaries (`theme.borderColor`) `#2E3746`, and `#232A36` in the
    sidebar, → `#606B80`: 1.54:1 and 1.18:1 → at least 3.18:1 (3:1 needed);
  - text on tinted pills, tags, callout titles and selected options uses a lighter
    foreground of the same hue, for example the DOS pill 4.22:1 → 4.89:1, the
    stored-ticket pill 4.19:1 → 5.94:1, the ANOMALY pill 3.40:1 → 5.09:1 and the
    NEUTRAL tag 3.48:1 → 5.09:1. Fills, borders, bars and dots keep the base colour.

## Next Work

In the current order. Of the engineering items, only F10 is agreed with the owner so far;
the others are proposals.

1. **Figma:** the owner first confirms the account and backup checks. The app-parity pass
   then mirrors the app's colours (C7), uses the new components on the screens (item 29)
   and redraws items 2-5 and 7-26 where the app differs. `FIGMA_DESIGN_BACKLOG.md` lists
   the node IDs.
2. **Next:** limits on how long an AI answer and a whole ticket may take (F10). The
   [proposed design](ai_time_limits_design.md) is reviewed before any code.
3. **Proposed after that:** a record of how each ticket was generated (J4) and an event log (F2).
   Their [design](ticket_records_design.md), including what is kept and for how long (F4),
   was decided on 26 December; building it is not yet agreed. Then a SHAP faithfulness and
   stability study (D4) and drift monitoring (F3).
4. **Proposed later:** complete replay and lineage (E7/E8), adjudication and authenticated
   reviewers (G4/G5), and a design for reporting missed detections (J2). Incident grouping
   (J3) waits for meaningful source identities and timing; the live feature adapter (H2)
   and Agentic-SOC integration (H3) are separate roadmap work.

With a date: upgrade Pillow when a release fixes GHSA-rr9w-vmjp-9cg9, and empty the
acceptance list, by 15 January 2027. The next scheduled release is on 2 January.

C15 stays open at low priority: two saved reviews showed no confirmation in a timing test
on 18 December, unexplained. The owner has deferred the E3 pilot, its confirmatory data
(H1) and the triage policy's later phases (J1); acceptance stays at rule v1.

The repository is public and pinned on the owner's GitHub profile (I1, checked
20 December). Profile and resume descriptions (I2) are the owner's to publish.

## Workstream Record

Decisions and merged work by area, most of it finished or deferred. The order is not a
priority.

- **Acceptance rule (E3):** the owner chose Option C in [ADR-001](e3_acceptance_rule.md),
  and the [protocol](e3_protocol.md) is approved.
  - The offline checker and its fixtures merged in PR #15.
  - [Amendment 1](e3_protocol_amendment_1.md) (PR #19): G2 stays in force, the
    known-loss fixtures must pass before the pilot, and a development-data rehearsal
    must show credible coverage of criterion (b) before H is used. Coverage by the
    current flips is not demonstrated and appears unlikely, so the pilot is deferred
    until a design within G2 passes the rehearsal. The owner approved the rehearsal's
    twice-the-cap margin on 2 December.
  - The independently specified known-loss fixtures for check 3 and the U2R
    row-identity cases merged in PR #20.
  - Meanwhile: the labelling-rule fixtures, the fixture manifest and report, the stage
    runner with its prerequisite and anchor checks, the replay fixtures and the
    live-model route below; switching on also waits for a confirmatory dataset (H1).
  - The pilot can run only once, so any change to the hashed recipe or checker files
    has to land before it.
  - So does a completed route for the live model's training inputs: recovered lineage
    or a reviewed replacement. Today's legacy artifact records none.
- **Confirmatory data (H1):** the [feasibility check](h1_feasibility.md) (PR #18)
  found no dataset that meets protocol §8.3 as written. The owner deferred H1 on
  1 December; rule v1 stays in force meanwhile.
- **Triage assessment (J1):** the [design](triage_assessment_design.md) merged in
  PR #21, Phase 0 (read-only queue counts and aging on the Model page and
  `python -m src.queue_health`) in PR #22, and the explicit-class change with
  per-review provenance (D8) in PR #23. The owner decided D1, D2, D3 and D7 as
  proposed on 5 December. Phase 1's backtest and its
  [development record](evaluation/triage_backtest/development_summary.md) merged in
  PR #24. On the development evaluation half the policy calls 4,644 of 4,697
  reference alerts likely attacks, with no false alarm, and none likely benign, so
  the escape-share bound has no evidence and the pre-registered rule blocks
  shipping. **Closed by the owner on 6 December as no-ship:** KDDTest+ was not
  scored for this policy, Phase 2 does not proceed, and Phase 0's queue panel is the
  triage feature.
- **Dependencies (E2, E9, E4, E5):** PR #25 moved the LangChain/LangGraph stack to
  the 1.x releases, clearing its 18 advisories, and made the CI audit blocking through
  `scripts/audit_dependencies.py` (`pip-audit --strict`, which also rejects incomplete
  or inconsistent reports). PR #26, merged on 9 December, dropped Python 3.10, which
  reached end of life on 1 October, and moved Streamlit from 1.62.0 to 1.68.0, which
  allows Pillow 13.0.0, the fix for the 42 Pillow 12.3.0 advisories. The acceptance
  list then stayed empty until 22 December, when it gained one dated entry
  ([Pillow 13.0.0](dependencies.md#dependency-advisories)). Browser-test checks follow Streamlit DOM changes
  ([follow-up](browser_testing.md#streamlit-168-follow-up---6-december-2026)). Every job
  passed [on `main` after the merge](https://github.com/opandey1/AI-SOC-Assistant/actions/runs/48313345513).
  - The PR's first CI run had failed: Streamlit 1.68 allows PyArrow 26, which refuses
    NumPy 1.x at import without declaring it. 35 unit tests failed on 3.11 and 3.12,
    and the Chromium job timed out at 20 minutes. PyArrow is pinned at 25.0.1.

  Merged (E9, PR #27, 11 December; every job passed on `main` afterwards):
  `requirements.txt` is now a lock of every runtime package. CI compares each
  installation, the Docker image included, with it and converts a pandas table to
  PyArrow before the browser run.
  - It holds the versions of that green run, worked out from PyPI upload times by a
    method that reproduces four earlier CI install logs exactly.
  - There is one exception. Four advisories have since appeared for `orjson` 3.13.0,
    which has no patched release, so `langgraph-sdk` moves from 0.4.14 to 0.4.16 and
    `langsmith` from 0.16.10 to 0.16.11, the first releases that use the `meteorjson`
    fork instead. The fork gets security fixes until 31 May 2027.

  Merged (E4/E5, PR #28, 12 December; both checks passed in CI on the PR and on
  `main`): CI runs the image through `docker-compose.yml` on
  synthetic data. The checks cover offline scoring by the pipeline and the console,
  tickets kept in the state volume, non-root volume access and the console server's
  health. CI then scans the image with Grype, pinned by digest, and fails on any
  vulnerability with a fix the image can take.
  - The base image was missing Debian's glibc, OpenSSL, zstd and shadow fixes, and its
    `setuptools` bundled `wheel` and `jaraco.context` releases with high-severity
    advisories. The Dockerfile now installs Debian's security updates and removes
    `setuptools` and `wheel`.
  - Only the image's own Python interpreter counts just the fixes in its release line,
    3.11. Grype matches it through NVD, which lists most CPython fixes for 3.13 or later
    only. Any fix listed for anything else blocks.
  - The smoke test reads the read-only dataset mount from the kernel's mount table: in
    CI, host permissions alone would refuse the write it used to rely on. Codex's first
    review (12 December) found both gaps.

  Merged (PR #29, 12 December), small follow-ups: the console keeps its sidebar when the
  review database cannot be opened (C6); retraining reads Git status without taking
  the index lock (E10); the Chromium job stops at the first case whose app is broken
  (E11); and Codex's two minor findings from the E4/E5 review (stacked mounts are
  refused; a malformed path in the scan report is an unusable report, not a crash).

  Merged (PR #30, 12 December): the agent is built with `langchain.agents.create_agent`,
  which replaced LangGraph's deprecated `create_react_agent` (E12). `langchain` 1.4.10
  is the one package the lock gains, the newest release that accepts the pinned
  `langchain-core` 1.7.7. black 26.12.0 and pytest 9.2.0 replace releases with
  advisories (E13). The test and browser tools now have their own locks, generated with
  the runtime lock as a constraint, and CI audits all three. Also two minor
  findings from Codex's review of PR #29: a symlink loop in the database path, and the
  case report after a start-up failure.

  Merged (PR #31, 12 December): the console checks its Python before importing pandas. On an
  unsupported version, or with a numpy installed for another Python, it stops with a
  message saying so, instead of numpy's "import numpy from its source directory". The
  owner hit that message after `python -m venv .venv` re-pointed a 3.12 environment at
  3.13. The README's setup now names the Python version, including a Windows `py -3.12`
  block. Following Codex's note on PR #30, CI checks each tool install against the
  runtime lock and that tool's lock together, so a tool dependency that its lock omits
  fails instead of being installed unpinned. PRs #46 and #47 followed it up (E15 and E16
  above).
- **Figma:** the owner chose to fix C7 in the app first (13 December). It merged in PR #33
  and the C8 and C9 label fixes in PR #34, so the app captures show the corrected app.

## How This Snapshot Was Verified

Run on 22 December 2026 in a Windows checkout of `315bf09`, with Python 3.12.14 and the
locked runtime and test tools installed. The test files ran in parallel, one process
each, with their coverage combined; the first command runs the same tests in one go:

```bash
python -m pytest --cov --cov-report=term-missing --cov-fail-under=70
python -m black --check streamlit_app.py src tests browser_tests scripts
python -m flake8 streamlit_app.py src tests browser_tests scripts
python -m pip check
python -m scripts.check_environment
python scripts/generate_readme_assets.py   # then git status: no file changed
python -m scripts.audit_dependencies       # and --requirement with each tool lock
```

The audit was run after the Pillow advisory was accepted. The Linux jobs, the Chromium
suite and the container checks are CI's, from run 50813509099. The 26 November
snapshot's commands, run on a clean `git archive` with Python 3.10.12, are in this
file's Git history; earlier snapshots' are in the task records.

## Task Records

- [Model Operations UI](model_operations_ui.md)
- [Review queue UI](review_queue_ui.md)
- [Triage workflow UI](triage_workflow_ui.md)
- [Browser testing](browser_testing.md)
- [Retraining tests](retraining_testing.md)
- [Candidate governance](candidate_governance.md)
- [Feedback governance](feedback_governance.md)
