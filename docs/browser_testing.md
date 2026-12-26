# Portable Browser Regression Tests

Verified **9 October 2026**, implemented for **PENDING_ITEMS E6** after merged
Triage baseline `98889ef`. Implementation commit: `aa3f636`
(`test(browser): add portable isolated console checks and CI`).
The browser suite tests the real Streamlit app without requiring downloaded
datasets, a running user server, cloud credentials or a saved model artifact.

## Tasks and Design

| Task | Files / implementation | Why |
|---|---|---|
| Isolated application startup | `browser_tests/support.py` copies the unchanged app, Python modules, config and fonts into a temporary workspace. It generates 80 synthetic training rows across five classes and a DoS/DoS/NORMAL three-row test file. | The original app's defaults stay intact. Local datasets, analyst state, artifacts and secrets are never copied or used. |
| Safe server lifecycle | Every case starts its own loopback server on an available port with a unique static ownership marker. Startup requires that marker, not just a generic health response. Teardown terminates only the process tree/session created by that fixture. | Port collisions cannot silently attach the suite to a user's app; failures clean up the owned server. Windows launchers remain hidden. |
| Real browser workflows | `browser_tests/test_console.py`: four workflows at 1440, 1024, 390 and 320 px, using official Playwright fixtures and native interactions. Actual preprocessing, RF/ISO inference, SHAP, template rendering and SQLite operations execute. | No scorer/store mocks or fake reviews in the browser UI. Temporary placeholder data makes functional checks repeatable without claiming model quality. |
| Diagnostics and evidence | `browser_tests/conftest.py` captures page errors and rejects external browser HTTP requests. Each case records screenshots, geometry, source/dataset hashes and server logs; Playwright retains failure traces/screenshots. | Failures have inspectable artifacts. Only synthetic inputs/reviewer names reach these files, not operational incident data. |
| Harness safety tests | `tests/test_browser_harness.py` verifies source identity, copy allowlist, fixture schema/cohort, environment filtering and fail-closed ownership/startup. | Safety properties are checked by the ordinary unit suite without requiring Playwright or an installed browser. |
| Blocking browser CI | `.github/workflows/ci.yml` adds a separate Python 3.12/Chromium job, installs browser system dependencies and uploads evidence even on failure. Direct test dependencies are pinned in `requirements-browser.txt`. | Browser failures are blocking; the Python 3.11-3.12 unit/coverage matrix and container build remain separate. Optional tools do not enter the application image. |

## Coverage of the Browser Suite

**20 December 2026:** 52 collected Chromium cases, including the
[24 busy-console cases](#a-busy-console---17-december-2026); the two C16 cases are the
newest. D5 had brought the suite to 50 cases, 22 of them busy-console, the same day; on
18 December there were 49, and 21. The counts below record the suite at each earlier
milestone.

**16 parameterized console cases**: four workflows at four widths, each with a fresh
app, database and browser context. The startup follow-up below adds three separate
readiness-only cases on controlled HTML, bringing the browser suite to **19 cases**.
The candidate-governance follow-up below adds four real lifecycle workflows,
bringing that suite to **23 cases** (20 console and three readiness-only).

1. **Triage / JSON:** initial icon, dataset clear with no ticket, malformed/non-object/
   missing-field JSON, finite-value validation, normal and DoS JSON, RF-labelled SHAP,
   real Markdown download and submitted-JSON retention across modes.
2. **Replay:** three-event feed, exactly two alert tickets and a last NORMAL result,
   retained table across modes, then an end-of-file run processing one of five requested
   events without adding a NORMAL ticket. Since 25 December 2026 it also replays one alert
   again: the page and the download show the ticket already stored, and none is added.
3. **Review / cohort:** empty queue, two real synthetic alert tickets, explicit
   disposition, missing-class and blank-analyst rejections, keyboard correction
   selection, false-positive save, cleared selection, another ticket's empty draft,
   confirmed-attack save without a correction, filtered-empty state and an eligible
   Model Operations cohort.
4. **Model Operations:** disabled retrain without feedback, three published protocol
   cards, proportional accuracy tracks, loaded local fonts and responsive geometry.

The suite checks document/main overflow, header containment, score/evidence/pill/card
fit and an expanded desktop sidebar. The original four workflows never click
**Retrain Random Forest**; the new candidate workflow explicitly does, against
temporary synthetic data only.
Database assertions use read-only connections; reviews are created by explicit UI
actions only. The browser tests are outside `testpaths = ["tests"]`, so the ordinary
unit command does not silently collect or skip them. Coverage excludes both test
directories, not additional production modules.

## Reproduce

From a checkout with the normal `requirements.txt` installed, use the project's
supported Python range, **3.11-3.12**:

```powershell
python -m pip install -c requirements.txt -r requirements-browser.txt
python -m playwright install chromium
python -m pytest browser_tests --browser chromium --tracing retain-on-failure --screenshot only-on-failure --output outputs/browser-qa --junitxml outputs/browser-qa/junit.xml
```

On Linux, install the browser's OS dependencies too, as CI does:

```bash
python -m playwright install --with-deps chromium
```

The suite starts/stops its own temporary servers. Do **not** start the normal app
or point this harness at an operational database. Tests always use the URL of their
owned temporary server, not a user-supplied endpoint. Existing user servers need
not be stopped.

Run unit tests and code checks separately:

```powershell
python -m pytest --cov --cov-report=term-missing --cov-fail-under=70
python -m black --check streamlit_app.py src tests browser_tests scripts
python -m flake8 streamlit_app.py src tests browser_tests scripts
python -m pip check
```

Outputs are ignored under `outputs/browser-qa/`: per-case screenshots, geometry,
fixture hashes, browser diagnostics and logs; JUnit results; and Playwright failure
artifacts. The plugin replaces its output directory on each run, so use a different
`--output` path to preserve an earlier run. CI uploads the directory as the
`browser-regression` artifact with seven-day retention. Inspect a failure trace with:

```powershell
python -m playwright show-trace outputs/browser-qa/<failed-case>/trace.zip
```

## Verification Record

- Original workspace: **198 unit/AppTest tests passed, 77.88% coverage**.
- Clean Git-exported `aa3f636`, without ignored datasets/models/state:
  **198 unit/AppTest tests passed, 77.70% coverage**, enforcing the same 70% floor.
  Absent local state changes a few covered branches; the production denominator
  remains **2,229 statements**. Browser subprocess execution is not added to this
  unit coverage percentage.
- That clean export also passed **all 16 Chromium browser cases** in 136.37 seconds.
  All 16 per-case reports contain no JavaScript page errors or external browser
  HTTP requests. Actual SQLite assertions check ticket counts/dispositions and
  ensure cleared connections do not create tickets. Sample narrow screenshots
  for evidence, replay, review controls and protocol cards were visually inspected.
- Black: 39 files clean; flake8 and `pip check` passed. CI YAML was parsed and
  its blocking test/always-upload configuration checked locally, not executed
  through GitHub Actions. Unit runs retain 924 dependency warnings.
- Local interpreter: Python **3.13.14**, pytest **8.3.4**; Playwright **1.63.0** /
  pytest-playwright **0.10.0**, downloaded Chromium build **1243**. This local
  interpreter is outside supported CI 3.10-3.12; it does not certify that version.

Main commands executed from the original repository:

```powershell
& '.\.venv\Scripts\python.exe' -m pip install -r requirements-browser.txt
& '.\.venv\Scripts\python.exe' -m playwright install chromium
& '.\.venv\Scripts\python.exe' -m pytest tests/test_browser_harness.py
& '.\.venv\Scripts\python.exe' -m pytest --cov --cov-report=term-missing --cov-report=json:outputs/browser-unit-coverage.json --cov-fail-under=70
& '.\.venv\Scripts\python.exe' -m black --check streamlit_app.py src tests browser_tests scripts
& '.\.venv\Scripts\python.exe' -m flake8 streamlit_app.py src tests browser_tests scripts
& '.\.venv\Scripts\python.exe' -m pip check
git diff --check
git add -- .github/workflows/ci.yml pyproject.toml requirements-browser.txt browser_tests tests/test_browser_harness.py
git commit -m "test(browser): add portable isolated console checks and CI"
git archive --format=zip --output=outputs/browser-clean-aa3f636.zip aa3f636
Expand-Archive -LiteralPath outputs/browser-clean-aa3f636.zip -DestinationPath outputs/browser-clean-aa3f636
```

Then, with the tool's working directory set to `outputs/browser-clean-aa3f636`,
the following invocations ran. They use the original checkout's interpreter and
output paths, written as `<repo>` (its absolute path), because this exported
checkout has no virtual environment:

```powershell
& '<repo>\.venv\Scripts\python.exe' -m pytest browser_tests --browser chromium --tracing retain-on-failure --screenshot only-on-failure --output '<repo>\outputs\browser-qa-clean' --junitxml '<repo>\outputs\browser-qa-clean\junit.xml'
& '<repo>\.venv\Scripts\python.exe' -m pytest --cov --cov-report=term-missing --cov-report=json:../browser-clean-unit-coverage.json --cov-fail-under=70
```

Focused first runs found test-side selector differences (native combobox values,
icon/caption accessibility names, lowercase cohort text) and a transient toast
wait. They were corrected without changing production controls or forcing clicks;
the final run above exercises durable state instead. Code/docs were edited with
`apply_patch`; Black handled formatting. Artifacts from the clean run remain in
ignored `outputs/browser-qa-clean/`.

See [project_status.md](project_status.md) and the append-only workspace `HANDOFF.md`.
At this implementation checkpoint, the commits were unpushed and no passing remote
job was claimed. Subsequent verification of merged `82c652a` confirmed the Chromium
job and artifact through the public GitHub API; see [the dated retraining record](retraining_testing.md).
New changes still need their own remote run after publication.

## Limits

- The synthetic rows deliberately separate classes. Their predictions are a
  **functional fixture, not a detection benchmark**, a real retraining regression
  gate (E3), or evidence of generalisation to modern traffic.
- This does not cover Kafka/Redpanda, real feedback retraining, model promotion,
  cloud/Ollama providers, every failure/device state or Docker runtime (E5).
- Browser HTTP requests are restricted to the owned loopback origin. The server
  runs template mode with threat-intelligence disabled and provider keys removed;
  this is not an OS-level network sandbox or a complete environment-secret scrub.
- Screenshots are diagnostic artifacts, **not pixel-diff baselines**. Geometry and
  workflow assertions block regressions; exact cross-OS rendering and accessibility
  certification are not claimed. The canvas-grid row click is tied to the pinned
  Streamlit's 35 px row pitch (unchanged through 1.68; see the 6 December
  follow-up); recheck it deliberately when upgrading Streamlit.
- Native forms still do not autosave unsubmitted drafts. No production behaviour,
  Figma nodes or published evaluation figures changed. Dependency advisories remain
  untriaged; this pass does not claim remediation or a fresh vulnerability audit.
- The first merged Chromium CI run on Linux was subsequently verified successful;
  that result does not certify later unpushed changes.

Reference guidance: [official Playwright pytest fixtures and artifact options](https://playwright.dev/python/docs/test-runners)
and [official CI/browser-dependency setup](https://playwright.dev/python/docs/ci).

## CI Startup Follow-Up - 9 October 2026

The supplied `job-logs.txt` records [PR run 37907779760](https://github.com/opandey1/AI-SOC-Assistant/actions/runs/37907779760)
on Ubuntu 24.04 / Python 3.12.15, testing merge SHA `775d1b0` (head `869c530`).
Chromium finished **14 passed, two setup errors**, in Triage/JSON at 1440 px and
replay at 1024 px. Both stopped at `browser_tests/conftest.py:72` before the
workflow body/inference: the Review database textbox returned an empty string.
`Path('').resolve()` then produced the runner checkout directory, not the expected
temporary database. That comparison was a one-time snapshot, not a retrying assertion.
The log is diagnostic data, not a set of commands to execute.

Public API job conclusions independently confirm Python 3.10/3.11/3.12 and Docker
passed in that run; only the browser job failed. The earlier successful baseline
run remains historical evidence, not clearance for this later failed PR run.

Commit **`767294f`** (`fix(browser): wait for review database widget hydration`)
changes only the harness:

- `support.wait_for_review_database` uses Playwright's bounded `to_have_value`
  assertion to wait up to the existing 30-second setup budget for the **exact**
  isolated path. `console` calls it after initial content appears, before any
  interaction. It neither edits the widget nor assumes empty means a default path.
- Three Chromium regressions in `browser_tests/test_startup.py` use local controlled
  HTML: visible input whose value initializes after 300 ms, permanently empty value,
  and incorrect value. The last two must fail within a short test timeout without
  changing the input or creating a database. The delayed case first demonstrates
  why the old snapshot sees the wrong path. These are not real-app/device cases.
- Playwright stays a lazy import in this helper, preserving browser-independent
  default unit tests. Server ownership, isolated copies, templates, browser routing,
  teardown, existing workflow assertions and blocking CI/artifact settings are unchanged.

Verification: the three focused readiness cases passed; **226 unit/AppTest tests
passed at 81.25% coverage**, with unchanged 2,229 production statements and 70% floor.
The clean export of `767294f` passed **all 19 Chromium cases in 284.34 seconds**:
16 real-console workflows plus three readiness checks, zero failures/errors/skips.
All 16 console diagnostic reports contain no page errors or external browser HTTP.
Black (41 files), flake8, `pip check` and diff checks passed. Local verification uses
Python 3.13.14, outside supported CI; corrected Linux CI still needs verification
after the human publishes the new commits. No production app/model/review changes.

Commands executed from the original repository (`<downloads>` is the absolute path of the folder the CI job log was downloaded to):

```powershell
rg -n 'ERROR at setup|14 passed|AssertionError|Artifact download' '<downloads>\job-logs.txt'
& '.\.venv\Scripts\python.exe' -m pytest browser_tests/test_startup.py --browser chromium --tracing retain-on-failure --screenshot only-on-failure --output outputs/browser-startup-readiness --junitxml outputs/browser-startup-readiness/junit.xml
& '.\.venv\Scripts\python.exe' -m pytest --cov --cov-report=term-missing --cov-report=json:outputs/browser-hydration-unit-coverage.json --cov-fail-under=70
& '.\.venv\Scripts\python.exe' -m black --check streamlit_app.py src tests browser_tests scripts
& '.\.venv\Scripts\python.exe' -m flake8 streamlit_app.py src tests browser_tests scripts
& '.\.venv\Scripts\python.exe' -m pip check
git diff --check
git add -- browser_tests/conftest.py browser_tests/support.py browser_tests/test_startup.py
git commit -m "fix(browser): wait for review database widget hydration"
git archive --format=zip --output=outputs/browser-hydration-clean.zip HEAD
if (Test-Path -LiteralPath 'outputs\browser-hydration-clean') { throw 'Clean-export destination already exists.' }; Expand-Archive -LiteralPath 'outputs\browser-hydration-clean.zip' -DestinationPath 'outputs\browser-hydration-clean'
```

From the clean export `outputs/browser-hydration-clean`, the browser command uses
the original interpreter and a separate ignored output directory:

```powershell
& '<repo>\.venv\Scripts\python.exe' -m pytest browser_tests --browser chromium --tracing retain-on-failure --screenshot only-on-failure --output '<repo>\outputs\browser-hydration-qa' --junitxml '<repo>\outputs\browser-hydration-qa\junit.xml'
```

The API check used read-only structured responses:

```powershell
$jobs = Invoke-RestMethod -Uri 'https://api.github.com/repos/opandey1/AI-SOC-Assistant/actions/runs/37907779760/jobs?per_page=100' -Headers @{Accept='application/vnd.github+json'; 'User-Agent'='AI-SOC-Assistant-local-verification'}
$jobs.jobs | Select-Object name, status, conclusion, html_url
```

No GitHub push, merge, CI bypass, blanket retry or fixed sleep was added. Recheck
the existing PR's new CI run after publication before merging.

## Candidate Lifecycle Follow-Up - 9 October 2026

Implementation `3d0b4a5`, after merged `8c7b459`. The owner confirms the corrected
preceding PR passed CI and merged; this new branch still requires its own CI.

- `browser_tests/test_candidates.py` adds a fifth workflow at all four widths.
  It generates five real UI alert tickets/reviews, trains a candidate, verifies
  unchanged active selection, requires operator plus unchecked confirmation, then
  promotes and rolls back. Read-only SQLite assertions verify pointer generations,
  previous selection and exact two action records; model/report writes stay isolated.
- A registered marker enables a six-row synthetic evaluation file with all five
  families before server startup. The four original workflows keep their original
  three-row fixture. The manifest records actual row counts and hashes for both.
  Repeated separable patterns are functional fixtures, not independent quality data.
- The original review/cohort browser case now expects retraining disabled with one
  eligible correction; this is intentional enforcement of the five-correction policy,
  not weakened browser coverage. Startup hydration/ownership checks remain unchanged.
- Native confirmation uses keyboard Space and the visible checkbox label with
  checked-state assertions. Direct clicks on its hidden input timed out in the initial
  run; no forced clicks, DOM edits, fixed sleeps or blanket retry were introduced.
- Clean exported commit: **23 passed in 430.66 seconds**, zero failures/errors/skips.
  Twenty console diagnostic reports have no page errors/external HTTP. Candidate
  screenshots inspected at all four widths; geometry/confirmation/action checks pass.
- **278 unit/AppTest cases**, 82.85% local / 82.57% clean coverage over 2,542 runtime
  statements and unchanged 70% floor. Black checks 44 files; flake8/pip/diff checks pass.
  Local Windows Python 3.13 remains outside CI's supported Python 3.10-3.12 range.

See [candidate governance](candidate_governance.md) for the exact executed commands,
CLI migration, trusted-local boundary and independent quality/identity limitations.

## Feedback Governance Follow-Up - 9 October 2026

Runtime implementation `9fb0858`, browser follow-up `ca44e3f`, after merged
`c88f18a`. The owner confirms the preceding candidate PR passed CI; this new branch
still requires fresh remote verification.

- The four candidate workflows now generate five first reviews and verify that
  one label cannot enable retraining. A second label agrees on all five, changes
  one class to produce conflict holdout, then resolves it. Real candidate fitting,
  explicit promotion and rollback follow, with 12 exact review records and two
  selection-history records verified in isolated SQLite.
- Saved reviewer labels alone are not action-unique. Review detail now exposes the
  exact latest review ID, and tests await the selected ticket and its saved ID.
  Native `row_height=35` aligns the production queue with its existing layout
  arithmetic and the row-selection harness; a unit assertion covers the setting.
- Audit-panel download names include a native Material icon prefix. Tests match
  the command label appropriately, await panel containment before screenshots,
  and exclude stale button ancestors during reruns. Earlier failures exposed these
  readiness issues; no forced clicks, blanket retries, fixed sleeps, loosened
  timeouts or weakened geometry/confirmation assertions were introduced.
- Clean exported `ca44e3f`: **23 passed in 366.74 seconds**, zero failures/errors/
  skips. Twenty console reports have zero page errors or blocked external browser
  HTTP. Final candidate screenshots inspected at 1440/1024/390/320 pixels.
- **326 unit/AppTest cases** pass locally (83.72%) and clean (83.57%), across 2,697
  runtime statements with the unchanged 70% floor. Black checks 46 files; flake8,
  pip check and diff checks pass. Python 3.13.14 remains outside supported CI.
- All final test servers stop on teardown. An interrupted diagnostic run left an
  isolated server; its ownership nonce, temporary directory, port and process
  tree were verified before targeted cleanup. User previews were not stopped.

The suite uses synthetic functional fixtures and is not independent quality,
identity, poisoning-prevention, accessibility or pixel-diff certification.
Peer agreement is not correctness; caps constrain explicit RF sample weights,
not combined `class_weight="balanced"` mass or causal influence. G2/G4 remain
partial and G5 remains open. Figma nodes, operational reviews/models and published
metrics were not changed. See [feedback governance](feedback_governance.md) for
task descriptions, formulas, migration limits and exact executed commands.

## Ticket Switch Follow-Up - 28 November 2026

PR #13's Chromium run
[46123726704](https://github.com/opandey1/AI-SOC-Assistant/actions/runs/46123726704)
failed one of 23 cases, `test_real_candidate_promotion_and_rollback[chromium-320]`.
All 10 reviews were saved, but **Retrain Random Forest** stayed disabled. PR #13
changes no application or browser code.

- **Cause, in the test.** After a queue row is clicked, nothing on the page is
  marked stale for about 145-170 ms, while the previous ticket's form stays mounted,
  so `settled()` passes at once. The new ticket's card can then appear up to about
  60 ms before the form below it is replaced.
- **Effect.** In that gap the DOS click can land on the previous ticket's pills.
  They already show DOS, so the checked-state assertion passes. The new form then
  saves its default, NORMAL. That ticket becomes a conflict, leaving four eligible
  corrections.
- **Fix.** `select_ticket(..., ticket=N)` waits for ticket N's card, then settles.
  Once the new card is shown, the old form is marked stale until it is replaced, so
  settling waits for the new form. The candidate workflow passes the ticket when it
  switches tickets. It also checks the stored review rows after each round, so a
  wrong label fails in the round that saved it. Application code is unchanged; no
  retries, fixed sleeps or longer timeouts were added.

Verification, local Python 3.10.12 with Chromium 158 (CI uses Python 3.12 and Chrome
for Testing 153):

- Clean export of `main` (`f0730a6`) with this change: 23 passed, no failures,
  errors or skips; 20 console reports with no page errors or blocked requests. The
  candidate workflow passed at all four widths twice more under two-core CPU load.
- Unmodified app, switches recorded per animation frame: in 18 switches nothing was
  stale for 144-168 ms after the click, and the old pills were marked stale whenever
  the new card showed. In 7 of 36 switches the new card appeared 13-63 ms before the
  old pills were replaced.
- Two local app copies, not committed, delay the new form by 0.4 s. The old steps
  failed on both (on the first at all four widths), saving a review for the previous
  ticket or none. The new steps passed at all four widths on both.
- On the second copy, the old steps with one scripted wait (for the new form, before
  the Analyst fill) reproduced the CI end state in two of six runs: ticket #4 saved
  NORMAL, 4 eligible and 1 conflicting, retraining disabled. With the fix, three of
  three runs clicked ticket #4's pills.

The CI trace was not inspected; the CI ordering was reproduced locally, not read from
the failed run.

## Streamlit 1.68 Follow-Up - 6 December 2026

Python 3.10 was dropped and Streamlit moved from 1.62.0 to 1.68.0 (for Pillow 13).
Two test helpers changed because Streamlit's DOM changed; application code did not:

- **Disposition radio name.** Streamlit 1.64 and later expose option captions as
  descriptions, so a radio's accessible name is its label alone. `disposition()` now
  matches the exact label; the old pattern required the caption after it.
- **Desktop sidebar check.** `layout()` used "top bar starts at 300 px or more".
  Streamlit 1.66 and later size the sidebar in rem: 262.5 px at this theme's 14 px
  base font (300 px on 1.62; limits 175-525 px, previously 200-600). The Model page's
  block container has 26 px side padding, so its top bar starts at 288.5 px with the
  sidebar open, and the old threshold failed. The check now measures the sidebar
  itself: it must start at x = 0 and be at least 150 px wide, and the top bar must
  start at or right of its edge.
  - Streamlit 1.66 moved the sidebar's state from `aria-expanded` to
    `data-collapsed`, but the check does not use either. With
    `initial_sidebar_state="collapsed"`, `data-collapsed` still read `"false"` while
    the sidebar sat off-canvas at x = -262.5 px, 1 px wide.
  - That collapsed app copy (not committed) fails the new check at 1440 px.

Checked with no change needed:

- The main content is now `<main data-testid="stMain">` (it was a `<section>`); the
  tests select it without a tag.
- A selector probe found no `src/ui.py` CSS selector (170) that matched on 1.62 and
  not on 1.68. It ran on Triage, Review queue and Model at 1440 px, the same flows on
  both versions.
- The running-status widget is still inside `header` and hidden.
- The 35 px grid row pitch still selects the intended ticket.

Verification, local Python 3.10.12 with Chromium 158. This sandbox has no Python 3.11
or later, so Streamlit 1.68 ran through a **test-only shim**:

- Pure-Python packages from the Python 3.11 resolution, Streamlit 1.68.0 among them,
  were installed with `--ignore-requires-python`.
- Compiled packages used their newest releases with 3.10 wheels, for example Pillow
  12.3.0, PyArrow 25.0.1 and SciPy 1.15.3.
  - That substitution hid a real failure. The first CI run resolved PyArrow 26.0.1,
    which refuses NumPy 1.x at import. It failed 35 unit tests on 3.11 and 3.12, and
    the Chromium job timed out at 20 minutes.
  - PyArrow is now pinned at 25.0.1, so the shim and CI run the same version. Of the
    packages this change upgrades, only Pillow (13.0.0 in CI) still differs here.
- A startup module backfilled the 3.11 standard-library names those packages use:
  `enum.StrEnum` and `global_enum`, `typing.Self` and related names, `datetime.UTC`,
  `tomllib`, `ast.TryStar` and the exception-group builtins.

Results:

- The browser suite: 27 passed (23 plus the 4 queue-health cases).
- 24 console reports, with no page errors or blocked requests.
- Before the fix, 8 cases failed on these two checks. With the same browser on
  Streamlit 1.62, the three affected tests passed at 1440 px with the old checks.

This is not evidence for CPython 3.11 or 3.12 or for Chrome for Testing; CI's runs
are.

## Candidate Workflow Follow-Up - 6 December 2026

Codex's full Chromium 153 run failed the candidate workflow once at 390 px, and the
single-case rerun passed. After a Model visit, the test returned to the review queue,
chose All and clicked the first row without waiting for that ticket.

- **Mechanism.** Leaving the Model workspace while its run is still going interrupts
  that run. Streamlit then never clears the review queue's widget state, so the queue
  comes back with its old filter and its old selection (Ticket #1).
  - The row click asks for Ticket #5. Until that rerun starts, Ticket #1's form is
    still shown and nothing is stale, so the generic waits pass at once.
  - The review steps then act on Ticket #1's form.
- **Fix (test only).**
  - A new `all_tickets()` helper waits for the Model run to finish before switching
    back. It uses Streamlit's own `data-test-script-state` hook through `idle()` in
    `test_console.py`, then requires "No ticket selected" after choosing All.
  - Every selection in the scenario now names its ticket (`select_ticket(..., ticket=N)`),
    so the helper waits for that ticket's card and form.
  - The checked-state and stored-review assertions are unchanged.

Verification, local Python 3.10.12 shim and Chromium 158 (see the Streamlit 1.68
follow-up):

- Two app copies, not committed, slow the app down:
  - The first keeps the first Model run after each arrival busy for 1 s.
  - The second delays each selected ticket's form by 0.4 s.
- On the first copy, the old steps failed at all four widths, and in three of them
  review 11 was saved on ticket 1 instead of ticket 5. The new steps passed at all
  four widths, with reviews 11 and 12 on ticket 5.
- On the second copy, the new candidate workflow and the review-validation case
  passed at all four widths.
- On the unmodified app, the full suite passed (27 cases, 24 clean console reports),
  and the candidate workflow passed again at all four widths.

## Candidate Promotion Follow-Up - 9 December 2026

CI's Chromium job on `76bc36a` (Python 3.12, Chrome for Testing) passed 26 cases and
failed the candidate workflow at 320 px. After the promotion, the label click
`get_by_text("Confirm active-model change")` hit a strict-mode violation: the text
matched two `<p>` elements.

- **Mechanism.** The confirmation checkbox's key includes the registry generation,
  so the run after a promotion or rollback renders a new checkbox.
  - Since 1.67, Streamlit keeps the old keyed checkbox mounted, checked, until that
    run ends: its container has `data-stale="true"` and `data-retained="true"`.
  - Two labels with the same text exist for the rest of the run. The test clicked
    the label without waiting for the run to finish.
- **Fix (test only).** After the promotion and after the rollback, once the unchecked
  checkbox shows that the new run has started, the test calls `idle()` and waits for
  that run to end.

Verification, local Python 3.10.12 shim and Chromium 158:

- An app copy (not committed) kept every Model run busy for 1 s after rendering.
  - `76bc36a`'s steps failed at all four widths, at the same click and with the same
    strict-mode error as CI.
  - The new steps passed at all four widths. At the click there was one label, not
    stale, and the app was idle.
- A second copy kept every review-queue run busy for 1 s. The candidate workflow
  (1440 and 320 px) and the review-validation case (1440 px) passed with no other
  duplicate-element failure.
- On the unmodified app, the full suite passed (27 cases, 24 clean console reports),
  and three further runs of the candidate workflow at 320 and 390 px passed.

## Stopping on a Broken App - 12 December 2026

PR #26's first CI run failed in every Chromium case because the console itself could
not run (PyArrow 26 refused NumPy 1.x at import). Each case waited out its own timeouts,
and the job hit its 20-minute limit. The unit jobs had already failed on the same error.

- **Change.** The browser session now stops after the first case whose console server
  does not start, or whose page shows a Streamlit exception, whether during start-up or
  at the end of the case. Every later case would fail the same way, only slower. Any
  other failure, including a flaky one, still lets the rest of the suite run.
  - The run fails with pytest's usual status and a closing line that says why.
  - `browser.json` records each case's number of Streamlit exceptions.
- **Not chosen:** making the Chromium job wait for the unit jobs (`needs:`). That would
  add about five minutes to every green run.

Verification, Windows, Python 3.12.14 and Playwright's Chromium:

- An app copy that raises just after its CSS loads: the session stopped after the
  first case (1 error, 40 s), with "the console raised a Streamlit exception; later
  cases would only time out". Without the change, each of the 20 console cases would
  have waited out its timeouts.
- An app copy with an invalid `.streamlit/config.toml`, whose server never became
  ready: the session stopped after the first case's 45 s start-up limit, with "the
  console's server did not start; see server.log".
- On the unmodified app, the full suite passed (27 cases in 6 min 17 s, 24 clean
  console reports).

## Rendered Contrast - 13 December 2026

PENDING_ITEMS C7 found colours below WCAG AA in the app: tertiary text, the primary
button label, input borders and text on tinted pills and tags. The suite now measures
the colours Chromium renders, so a later theme or CSS change cannot silently undo the
fix. This checks colours only; it is not an accessibility certification.

- **Method** (`browser_tests/contrast.py`). Read each element's computed colours,
  composite every translucent background up to the first opaque ancestor in sRGB, and
  compare the WCAG 2.2 ratio unrounded: 4.5:1 for text, 3:1 for large text and for
  input or control boundaries. A boundary is compared with the colours on both sides.
  Streamlit 1.68 draws a widget's boundary on an inner element, such as
  `stTextInputRootElement`, so the first bordered element in the widget is measured.
- **New case** `test_contrast.py`, at 1440 px only, because the colours do not depend
  on width:
  - every text run in the app's own markup: empty Triage, after a DoS alert, the
    review detail and Model operations;
  - native text: an input error, the primary button at rest, hovered, pressed and with
    keyboard focus, selected segmented options at rest and hovered, and the
    corrected-class pills at rest, hovered, selected, and selected while hovered;
  - boundaries: sidebar and Triage inputs, the JSON editor, the review inputs, an
    unselected segment, the download button and a radio circle.
  - `contrast.json` in the case's output folder lists every measurement.
- **Candidate workflow**, all four widths: the enabled Retrain label, and the Operator
  input and unchecked checkbox boundaries.
- **Found by measuring**, not listed in C7, and fixed:
  - a selected segmented option drew the accent on its own tint, 3.96-4.21:1;
  - a selected corrected-class pill turned to accent text on hover, 3.96:1, because
    Streamlit's hover rule outranked the app's family colours.

| Element, measured in Chromium | Before | After |
|---|---|---|
| Tertiary text on the panel | 4.01:1 | 4.88:1 |
| DOS and REQUIRES ANALYST VALIDATION pills | 4.22:1 | 4.89:1 |
| STORED AS TICKET pill | 4.19:1 | 5.94:1 |
| SUPPORTS tags (DoS) | 4.32:1 | 5.01:1 |
| Primary button label: rest, hover and focus, pressed | 3.94, 7.82, 3.94:1 | 4.94, 7.01, 4.94:1 |
| Selected segment in the sidebar: rest, hovered | 4.21, n/m | 5.98, 5.24:1 |
| Selected segment in Triage while hovered | 3.96:1 | 5.63:1 |
| Sidebar input and selectbox boundaries | 1.18:1 | 3.18:1 |
| Triage input, number and JSON editor boundaries | 1.54:1 | 3.44:1 |
| Unselected segment and download button boundaries | 1.62, 1.56:1 | 3.62, 3.49:1 |

n/m: not measured before the change.

Verification, Windows, Python 3.12.14, Playwright 1.63.0 with its Chromium:

- The full suite passed on the changed app: **28 cases** (27 plus the contrast case),
  0 failures, in 12 min 26 s while the unit suite ran alongside.
- After their last edit, the contrast case and the four candidate workflows passed
  again on their own (5 cases, 4 min 19 s). The contrast case measured 156 text runs
  in the app's markup; the lowest was 4.51:1, tertiary text on an elevated protocol
  card.
- The unit suite passed with 88.38% coverage (935 cases collected).
- Before the change, the same measurements failed as the table shows. The new unit
  tests in `tests/test_ui.py` fail on the old palette: tertiary text, each of the five
  colours without a readable foreground, and the old border.

## A Busy Console - 17 December 2026

Holding the app in its running states, for the Figma reference captures, showed two faults
that no earlier test could see, because each test waited for the app to finish.

- **C11, the status box.** Triage opened its status box with `expanded=True` and then
  changed only its label. Streamlit 1.68 leaves `expanded` out of such an update, and the
  browser drew the box closed, so a replay's progress bar was never visible while it ran.
- **C12, a submitted review.** Streamlit answers a change during a run by stopping that run
  at its next Streamlit call and starting another. The console took a submitted review out
  of session state at the top of the run, so a stopped run lost it, or stored it without
  saying so. `src/review_submission.py` now keeps the submission until a run that showed
  its result has finished. The first run to reach it saves it, and a later one waits for
  that save and reports the same result. A different review sent in the meantime is kept
  as well, and saved after it.

**Current module:** `test_busy_console.py` has **24 cases at 1440 px**: the original
eight below, ten for C14, three review follow-ups, one for D5 and two for C16. These are ordering checks,
not layout checks. Another connection holds a database while the test makes both changes. The
console logs when a run starts and when it begins to save a review, and the lock is released
only once it has received both. The log comes from `step_log.py`, which Python loads from the
temporary workspace as `sitecustomize.py`; the app's own files stay unmodified.

The original eight cases contain no fixed waits, but they are not independent of speed: both changes must
arrive within the 10 seconds that the app waits for a lock, and the replay's first event must
be drawn within its 5-second interval.

1. The status box is open, with its contents, during an analysis and during a replay.
2. A review sent just before another change is saved once and confirmed, refused with a
   message if the analyst has left the queue, or confirmed on the next workspace if it was
   already being written.
3. A second press on the same draft, as in a double-click on **Record review**, stores
   nothing more. Under the All filter the ticket stays listed after the save, and the second
   press stored a second row.
4. A different review sent before the first is answered does not replace it. Both are saved,
   in the order they were sent, and both are reported: "2 reviews saved".
5. and 6. The same, but one of the two has no analyst. The other is saved, and the messages
   name each review by its place in the order sent: "Review 1 of 2 saved", "Review 2 of 2 not
   saved. Enter an analyst name before recording a review."
7. and 8. The first review is being written when the analyst sends a second and then goes to
   Triage, or to another database. The first is saved once; the second is refused, as any
   review is when the analyst leaves before its save begins, and nothing reaches the other
   database.

**Measured in Chromium**, pressing Record review and then choosing Triage after a set gap:

| Gap | Before: told the result | After: told the result |
|---|---|---|
| 0 ms | 8 of 8 | 10 of 10 |
| 2 ms | 2 of 8 | 10 of 10 |
| 5 ms | 1 of 8 | 10 of 10 |
| 10 ms | 0 of 8 | 10 of 10 |
| 20 ms | 0 of 8 | 10 of 10 |
| 30, 50 and 60 ms | not measured | 30 of 30 |
| 40 ms | 8 of 8 | 10 of 10 |
| 80 ms | 8 of 8 | 10 of 10 |

"Told" means that "Review saved" appeared for a stored review, or "Review not saved" for one
that was not. Choosing another filter instead of another workspace: 30 of 30 after. The
exact gap at which a save is lost varies from run to run. On 16 December the same test on
the old app also left out the confirmation at 40-80 ms (10 of 12).

A first version of the fix counted a result as shown once it had been sent, and missed 1 of
88: a newer run had replaced that one before the browser drew the message. The result now
counts as shown only when the run that issued it has finished. The browser does not
acknowledge it, so this does not prove that the message was displayed.

**Found in review.** That version still kept only the latest submission. Codex sent a second,
different review while the first was unanswered. The same steps in Chromium, before and after:

| Second review | Sent | Before: stored | Before: told | After: stored | After: told |
|---|---|---|---|---|---|
| Complete | Before the first save began | Second only | "Review saved" | First, second | "2 reviews saved" |
| Complete | During the first save | Second, then first | "Review saved" | First, second | "2 reviews saved" |
| No analyst | Before the first save began | Neither | What was missing | First | "Review 1 of 2 saved", and what was missing |
| No analyst | During the first save | First | What was missing | First | "Review 1 of 2 saved", and what was missing |

SQLite gives two waiting writers no order. In the second row the later review went first, so
the older draft became the ticket's latest review. Codex also found that if the console
stopped and its message was interrupted, the next run no longer said that the review had not
been saved. It does now; that and the order of saves are checked in
`tests/test_streamlit_app.py` and `tests/test_review_submission.py`.

**Found in the second review.** A run that had waited for the first review then saved the
second with its own, outdated view of the page. With the analyst gone to Triage, both reviews
were stored and "2 reviews saved" appeared there; after a switch to a fresh database, both went
to the old one. A run now checks that it is still the current one before each save, outside
the save itself, so the newest run decides about the second review. Codex also found that the
counts did not say which review was refused; the messages now name it by the order sent.

**Limit.** A press can be lost without a message if the next change reaches the server
before the press's callback has captured the review: before the callback starts, or inside it,
before the submission reaches session state. The app cannot see such a press. Once captured, a
submission is kept until a run finishes issuing its result, and its save is attempted at most
once. `finish_run` then marks it shown without any acknowledgement from the browser, so a
visible confirmation is not guaranteed for every press. No press was lost this way in these
runs; the traced diagnostic below found both forms.

Verification of the C11/C12 version, Windows, Python 3.12.14, Playwright 1.63.0 with its
Chromium:

- The full suite passed: **36 cases** (28 plus the eight new ones), 0 failures, in 6 min 59 s.
- The five cases from 17 December fail on the app before C11 and C12. On the version of the
  second review, the four whose outcome or wording changed fail; with only the check for a
  replaced run removed, cases 7 and 8 fail.
- The seven that send reviews passed 9 times in a row, with three copies running at once to
  slow the machine down.
- The "After" figures above were measured again on the final version: 130 of 130 told, none
  stored twice.
- The unit suite passed with 88.81% coverage (1,004 cases collected).

### C14: leaving during analysis or training (18 December 2026)

Each workflow has one session-local operation. The owner publishes the result before
the next Streamlit call and releases waiters even if the script is stopped. On return,
the app waits in interruptible steps. A further press is admitted after the outcome
has been shown, not after a fixed delay. This does not coordinate different sessions.

The next ten cases use real SQLite writes and synthetic connections. Where there is
no write to hold, the test-only step logger pauses a specified call to runtime loading
or scoring. It times out after 30 seconds; the database lock timeout is still 10 seconds.

| Cases | Action | Required outcome |
|---|---|---|
| 9-10 | Leave during ticket storage; return before or after release | One score, one ticket and the matching verdict. A waiting analyst can leave again. |
| 11 | Double-click Analyze during storage, then deliberately repeat | One score for the pair, then a new event ID and ticket. |
| 12 | Change the review DB during a ticket write | Only the original DB receives a ticket. Switching back does not resurrect the verdict. |
| 13-14 | Leave during a cold load or a cleared connection's inference | Explicit interruption and a working retry, or the completed cleared verdict; neither creates a ticket. |
| 15 | Leave while the second of three replay events is being scored | Two tickets, two feed rows, the second verdict and a partial-stop message. No third inference. |
| 16-18 | Return before or after registration, or double-click Retrain | One registered candidate. The receipt names its ID and evaluation result; no promotion or history change. |

The three review follow-ups cover two Analyze presses received **before** the
button can be disabled, switching databases while candidate registration is held,
and switching to **All** during a review write. The last case checks the toast and
the stored ticket ID, not just the number of reviews. The held-write checks do not
prove delivery for every sub-second click interval. AppTests also cover a failed
training receipt after a context change, a rejected candidate distinct from the
selected report, and clearing a verdict after an unseen rollback.

**Open timing question (C12).** On `176608c` the reviewer observed two stored
reviews without a visible confirmation within 1.5 seconds when switching to
**All**. The 130/130 figure above belongs to the earlier C12 build. On the C14
follow-up, repeating that timing plan with a browser message observer gave 61
distinct stored reviews, all confirmed, and 68 explicit refusals. One switch to
Triage at 2 ms produced neither a stored review nor a message, even after 3.5 s.
This is not a stored-but-unconfirmed review. In a separate diagnostic with
pre-seeded synthetic tickets (no Analyze runs), all 90 switches
at 30/40/50 ms produced one stored review and a visible confirmation. Chromium
received two toast messages in 28 of those trials. That counts transport messages,
not necessarily two visible toasts. Neither that run nor the deterministic tests
establish why a confirmation was missed. Compare the specific ticket's row, the
toast message and the rendered notification separately when reproducing it.

**Traced diagnostic (18 December, on `f5f5fc3`).** A test-only hook logged, with times, the
submit callback, the save and its ticket ID, each "Review saved" sent, the review being
marked shown, and each run's start and end; the page side logged WebSocket messages carrying
"Review saved" and each toast added to the page. 120 rapid presses, each followed by a switch
to **All** after 30, 40 or 50 ms, with the full browser suite running alongside:

| Outcome | Presses | What the trace showed |
|---|---|---|
| Stored and confirmed | 114 | A toast sent, received and added to the page for each |
| Neither stored nor reported, before the callback | 2 | No callback entry |
| Neither stored nor reported, inside the callback | 4 | The run stopped 2-23 ms after the callback had copied the draft, before the submission reached session state |

These counts describe this diagnostic, not a reliability rate. The hook wrote a log line inside
the callback and the full browser suite ran alongside; the diagnostic did not measure whether
either changed the outcome. With Codex's separate 151, 265 stored reviews in a row were
confirmed. The six non-saves are the documented limit above, not the two earlier missing
confirmations, which remain unexplained and open (C15).

### D5: training stopped before it starts (20 December 2026)

A Retrain press claims its training request before any work starts. If Streamlit stops
that run in between, because the analyst has moved on, the press's `finally` block
records "Training did not run. The request was interrupted. Try again.", and Model shows
it under "Candidate training failed". No case reached that message until now; it was
found while capturing the Figma reference state 19-INTERRUPTED.

Case 22 holds that moment. The step logger logs "claimed" once a press has taken a
training request, and holds there while the test keeps its hold file; it logs "settled"
once that request has an outcome. Cases 16-18 hold registration inside
`create_candidate`, where training has already run, so they cannot reach this message.
`tests/test_browser_harness.py` checks that only a training claim that was taken is
logged, and that "settled" waits for its outcome: once the logger is waiting for it, the
log still holds "claimed" alone, and "settled" follows when the outcome is set. That
ordering check was added after Codex's review of D5.

| Case | Action | Required outcome |
|---|---|---|
| 22 | Hold a claimed training request; go to Triage, which a new run draws meanwhile; release, wait until the request has settled, return to Model | "Candidate training failed" with the interruption message, and no waiting status. Retrain is enabled. No training call, and no candidate, selection, generation or history change. One deliberate retry trains exactly one candidate, shows its receipt and promotes nothing. |

### C16: the page left behind while another waits (20 December 2026)

Streamlit keeps a run's elements until the next run draws over them, and removes what that
run has not redrawn only when it finishes. A container drawn where the previous run had one
also keeps that one's children until then. Every workspace drew its container in the same
place, so a page that stopped to wait for earlier work showed the page just left, faded and
still readable: Model, waiting for training, showed Triage's verdict, evidence and incident
ticket above its status, and Triage, waiting for an earlier request, showed Model's
candidate controls and report below its status. The console now gives each workspace its
own slot in a fixed order and empties the others as a run reaches them, and it always
reserves the slot of the review error above them, so that the slots do not move.

The cases look for stale elements while the page waits, once its status box is visible:
everything above the box has been drawn by then. They leave out empty slots (`st.empty`),
which Streamlit marks stale throughout a run, whichever run drew them; they show nothing.

| Case | Action | Required outcome |
|---|---|---|
| 23 | Hold training before `create_candidate`; go to Triage, which shows ticket 5's verdict; return to Model | While Model waits: "Training a separate candidate", Retrain disabled, nothing stale, and no verdict or incident ticket. After the release: the candidate is saved, Retrain is enabled, and training ran once. |
| 24 | With a saved candidate, its controls and its report on Model: hold an analysis before its ticket is stored; go to Model, then return to Triage | While Triage waits: "Finishing the previous triage request", Analyze disabled, nothing stale, and no candidate controls or report. After the release: ticket 6 is stored and shown, and Analyze is enabled. |

Before the fix, case 23 found 8 stale elements and case 24 found 12; with it, none. The
positions and sizes of the elements on Triage, Review queue and Model (empty, with a
candidate, and with its history open) were compared at 1440 px before and after the fix,
and none moved.

## Measured Too Early - 25 December 2026

Two cases each failed once in local runs of all 52 cases, in three groups at once, and passed
when run again. Both faults were in the tests, which measured the page before it was ready.
Application code is unchanged; no retries, fixed sleeps or longer timeouts were added.

### Disposition cards

`test_review_validation_save_and_model_cohort[chromium-390]` failed with "Cannot read
properties of null (reading 'getBoundingClientRect')".

- **Cause.** Streamlit downloads a control's code the first time a page shows that control,
  and draws a grey placeholder until the code arrives. The review form is then already visible
  and nothing is stale, so `select_ticket` returned before the disposition cards existed, and
  `disposition_cards` measured them at once.
- **Fix.** `disposition_cards` now measures the radio group itself, so Playwright waits for it.
- **Check.** With that one file (`Radio.*.js`) arriving 1.5 s late, the test on `main`
  (`998f865`) failed at 390 and 1440 px, the widths tried, with the same message; with the fix
  it passed at all four widths. On the same page the old and the new helper measured the same
  at every width, and with the styles from before C10 both still failed at 1024 and 1440 px,
  where that fault shows.

### Class button contrast

`test_rendered_text_and_control_boundaries_meet_wcag_aa[chromium-1440]` failed on the text of
the DOS button, at 3.39:1. That is its disabled grey; enabled, it measures 6.03:1.

- **Cause.** The class buttons are enabled by the rerun that choosing a disposition starts.
  Nothing is stale until that rerun begins, so `settled()` passed at once. On a quiet computer
  the first element was marked stale 47 ms after the click, and DOS was enabled at 363 ms.
- **Fix.** The test waits for DOS to be enabled, and only then for the page to settle.
- **Check.** With everything the page sends to the app 0.4 s late, `main` failed with the same
  value and the fix passed. With the fix, all 180 measurements were the same on a normal page,
  with that delay, and with the page's processor slowed four times. With DOS's red darkened in
  a copy, the test still failed on that button.

### Two more, found in review - 26 December 2026

Codex's review found two more early steps in the same two tests. Neither had failed a run.

- **The Test row input's border.** Its container is there before the number input's code has
  arrived, and the contrast test measured the border at once. With that one file 1.5 s late, it
  failed with "No bordered element in st-key-triage_row". The test now waits for the input.
- **Row 2 of the "All" queue.** The review test waited for "No ticket selected", which was on
  screen before "All" was chosen, so the wait proved nothing. With everything the page sends
  0.4 s late, the previous table, which has one row, was still there at all four widths when the
  test clicked on row 2. Only Playwright's retries saved it. The test now waits for the "All"
  table first, as `open_queue` in `test_busy_console.py` does.

Each of the 19 script files behind the page elements these tests use was then held back for
1.5 s in turn, at 1440 px. Without the fix, only the number input's file made a test fail; with
it, the same file passes at all four widths. In every passing run, the contrast test took the
same 180 measurements as on a normal page.
