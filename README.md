# AI-Powered SOC Assistant

An explainable AI triage pipeline that classifies NSL-KDD network connections into specific attack families, fuses supervised and unsupervised anomaly signals, and generates analyst-ready SOC incident tickets with GenAI.

[![CI](https://github.com/opandey1/AI-SOC-Assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/opandey1/AI-SOC-Assistant/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11--3.12-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Dataset](https://img.shields.io/badge/dataset-NSL--KDD-purple)](https://www.unb.ca/cic/datasets/nsl.html)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/opandey1/AI-SOC-Assistant/blob/main/notebooks/AI_Powered_SOC_Assistant.ipynb)

![System Architecture](docs/soc_architecture.svg)

> **Multi-class detection is the moat.** Unlike traditional binary "anomaly / not anomaly" SOC classifiers, this pipeline uses a native 5-class Random Forest to categorize specific attack families — **Normal, DoS, Probe, R2L, and U2R** — and explains every individual prediction with SHAP. That family-level verdict is what turns a raw alert into an actionable, triaged ticket.

## See It Run

![Analyst console walkthrough: an alert is reviewed, corrected and used to train a candidate](docs/console_walkthrough.gif)

The Streamlit console on a synthetic demonstration workspace, from an alert to its review to a
trained candidate; nothing is promoted. [How these images were made](docs/console_screenshots.md).

![Command-line run: python -m src.pipeline --no-llm --no-store](docs/demo.gif)

One real command-line run on the NSL-KDD files: KDDTest+ row 0, the first alert, and its
[full incident ticket](docs/ticket_preview.png). The run's output, evidence and dataset digests
are recorded in [docs/demo_run.json](docs/demo_run.json).

## Why This Is Different

- **Native multi-class SOC detection:** Specific attack families (Normal, DoS, Probe, R2L, U2R) instead of a single binary anomaly flag.
- **Dual-model triage:** A Random Forest predicts the attack family while an Isolation Forest adds an unsupervised anomaly signal for suspicious traffic patterns.
- **Explainable evidence:** SHAP identifies the strongest feature drivers for each flagged connection and passes analyst-readable values into the ticket.
- **Live analyst workflow:** Delayed replay and Kafka-compatible ingestion feed the same classifier, SHAP explainer, SQLite review queue, and Streamlit console.
- **Human-in-the-loop learning:** Reviewed corrections train separate, provenance-linked candidates; an evaluation check, explicit promotion and rollback control local model selection.
- **Local-first GenAI:** Deterministic template mode makes no network calls. Ollama keeps the LLM prompt on the configured local server, and external threat-intelligence lookups are disabled unless explicitly enabled.
- **Operational output:** The final response is a structured incident ticket with containment steps and copy-pasteable Splunk SPL queries.

## Results & Metrics

Evaluated on a **stratified 80/20 hold-out split of `KDDTrain+`** (deterministic random oversampling applied to the training fold only). Regenerate everything below with `python -m src.evaluate`.

| Attack family | Precision | Recall | F1-score | Support |
| --- | --- | --- | --- | --- |
| `normal` | 0.999 | 0.999 | 0.999 | 13,469 |
| `dos` | 1.000 | 1.000 | 1.000 | 9,186 |
| `probe` | 0.997 | 0.997 | 0.997 | 2,331 |
| `r2l` | 0.975 | 0.975 | 0.975 | 199 |
| `u2r` | 0.818 | 0.900 | 0.857 | 10 |

**Overall accuracy: 99.88% · Macro F1: 0.9655 · Weighted F1: 0.9988**

![Confusion matrix](docs/evaluation/holdout/confusion_matrix.png)

> **Honest generalization note.** `KDDTest+` is deliberately constructed to contain novel attack variants not present in training, so cross-distribution accuracy drops to **74.40%** (macro F1 0.5149), with recall on the rare `r2l` and `u2r` families being the hardest. Reproduce this harder evaluation with `python -m src.evaluate --use-test-set`. The external UNSW-NB15 result below shows that the remaining domain shift is substantially harder.

### External Transfer Validation

The zero-tuning UNSW-NB15 benchmark trains a separate Random Forest on **seven shared or closest-compatible flow fields from NSL-KDD only**, then evaluates 63,461 supported UNSW-NB15 test flows. `Generic` attacks are excluded because this project's five-family taxonomy has no defensible equivalent.

| Protocol | Accuracy | Balanced accuracy | Macro F1 | Binary attack F1 |
| --- | ---: | ---: | ---: | ---: |
| NSL-KDD common-feature hold-out | 97.05% | 95.49% | 87.97% | 99.13% |
| UNSW-NB15 zero-tuning transfer | 58.89% | 20.64% | **16.02%** | **2.77%** |

![NSL-KDD hold-out and UNSW-NB15 transfer confusion matrices](docs/evaluation/unsw_transfer/confusion_matrix.png)

This is a **negative but useful result**: the model largely collapses to `normal` under the newer capture environment. It demonstrates why the NSL-KDD headline score is not a production claim and establishes a reproducible baseline for a future Zeek/SIEM feature adapter and modern-data retraining. See the [full transfer report](docs/evaluation/unsw_transfer/metrics.md) and [machine-readable metrics](docs/evaluation/unsw_transfer/metrics.json).

## Explainability in Action

For every flagged connection, SHAP ranks the features that drove the prediction and the pipeline forwards their **real, unscaled network values** (not z-scores) into the ticket. These contributions explain what supported or opposed the model's predicted class; they are not treated as independent causal proof of a specific attack technique.

![SHAP drivers for a flagged DoS connection](docs/evaluation/holdout/shap_drivers.png)

Those drivers become plain-English evidence in the generated ticket:

```text
3. Why flagged - Evidence
- Isolation Forest signal: risk 82.6% (configured threshold 70.0%);
  raw decision score -0.111155, where lower values are more anomalous.
- flag_S0: observed value 1.0; supports the predicted class.
- dst_host_srv_serror_rate: observed value 1.0; supports the predicted class.
- dst_host_serror_rate: observed value 1.0; supports the predicted class.
```

See the full [sample ticket](docs/sample_ticket.md) and the underlying [SHAP evidence bundle](docs/evaluation/holdout/shap_example_output.json).

## MITRE ATT&CK Mapping

Each detected attack family maps to a MITRE ATT&CK tactic, giving analysts a shared frame of reference for triage and escalation.

| Attack family | MITRE ATT&CK tactic | Tactic ID | Representative techniques |
| --- | --- | --- | --- |
| `dos` | Impact | [TA0040](https://attack.mitre.org/tactics/TA0040/) | Network Denial of Service (T1498), Endpoint DoS (T1499) |
| `probe` | Discovery | [TA0007](https://attack.mitre.org/tactics/TA0007/) | Network Service Scanning (T1046), System Network Discovery (T1016) |
| `r2l` | Initial Access | [TA0001](https://attack.mitre.org/tactics/TA0001/) | Valid Accounts (T1078), Exploit Public-Facing Application (T1190) |
| `u2r` | Privilege Escalation | [TA0004](https://attack.mitre.org/tactics/TA0004/) | Exploitation for Privilege Escalation (T1068), Abuse Elevation Control (T1548) |
| `normal` | — | — | Benign baseline traffic |

## Quickstart

Use CPython **3.11 or 3.12**. Other versions are not part of the supported or CI-tested matrix. Python 3.10 was dropped on 6 December 2026: it reached end of life on 1 October 2026, and the pinned Streamlit 1.68 and Pillow 13 need 3.11 or later. The locked numpy 1.26.4 has no build for 3.13 or later.

Name the version when you create the environment: a bare `python` may be a newer Python
(on Windows, often the Microsoft Store's). Use `3.11` in place of `3.12` for Python 3.11.

Linux and macOS:

```bash
git clone https://github.com/opandey1/AI-SOC-Assistant.git
cd AI-SOC-Assistant
python3.12 -m venv .venv
source .venv/bin/activate
python --version   # must report 3.11 or 3.12
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip check
```

Windows PowerShell, with the `py` launcher that the python.org installer provides:

```powershell
git clone https://github.com/opandey1/AI-SOC-Assistant.git
cd AI-SOC-Assistant
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python --version   # must report 3.11 or 3.12
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip check
```

To switch Python versions, delete `.venv` and start again. Running `venv` over an
existing environment changes its Python but keeps the packages built for the old one,
so numpy and most other compiled packages fail to load. The console then stops with a
message naming the mismatch, and `python -m pip check` reports those packages as not
supported on this platform.

`requirements.txt` is a lock: it fixes every runtime package at one version, for local
installs, CI and Docker alike. `python -m scripts.check_environment` tells you whether an
environment matches it. To change a version, see [Updating dependencies](#updating-dependencies).

Then place `KDDTrain+.txt` and `KDDTest+.txt` in `data/`; see [data/README.md](data/README.md) for the official source, reference checksums, and verification procedure.

Run the deterministic offline path:

```bash
python -m src.pipeline --no-llm
```

This path uses the template ticket renderer and performs no LLM or threat-intelligence network calls.

### Analyst console

Launch the Streamlit triage, SHAP, ticket-review, and model-operations console:

```bash
streamlit run streamlit_app.py
```

![AI-SOC-Assistant analyst console showing a flagged DoS connection, its SHAP drivers, and the generated incident ticket](docs/console_triage.png)

*Captured in a synthetic demonstration workspace (311 training rows, documentation-range IP
addresses): the scores are illustrative, not measured results. How this and the other console
images were made, and what was staged: [console_screenshots.md](docs/console_screenshots.md).*

The console reads the same NSL-KDD files and persists alert tickets to `state/soc_feedback.db`.
Feedback runs save separate bundles under `models/registry/`; only explicit promotion
changes its selected artifact. The sidebar still defaults to Baseline. Existing
`models/soc_model.joblib` is supported as a trusted local legacy artifact until the
first promotion, which preserves a separate rollback snapshot.

The interface is built on a small design system in [`src/ui.py`](src/ui.py): a single token set defines the surfaces, the five attack-family colours, and the type ramp, and every rendered value is HTML-escaped because source IPs, event ids, and SHAP feature names reach the DOM. SHAP drivers render as signed contribution bars normalised to the largest-magnitude driver and labelled `SUPPORTS`, `OPPOSES`, or `NEUTRAL`; raw SHAP floats stay in the scoring-details expander and never enter the ticket.

Triage supports bounded dataset-row selection, validated JSON input, and delayed
dataset replay with a retained feed. Cleared results generate no incident ticket;
SHAP evidence is labelled for the Random Forest class even when Isolation Forest
alone raises an alert. Submitted JSON is retained for correction, and partial
replay failures preserve completed alert tickets. See the
[implementation, browser evidence and commands](docs/triage_workflow_ui.md).

Within one Streamlit session, Triage (including replay) and Retrain each accept
one request at a time. Return to the workspace to see its progress or outcome.
Leaving during a model load can stop scoring before it starts. Leaving during
replay lets the current event finish and keeps the completed feed and tickets,
without starting another event. Changing the review database, detector or
registry generation clears the previous verdict. Training reports the saved
candidate ID and evaluation result separately from the selected report.
This guard does not coordinate separate tabs or survive a session restart.

The Review queue uses captioned native disposition cards and family-coloured
correction pills. Reviews require an explicit disposition and a nonblank analyst
name; only false-positive corrections feed retraining. Names remain free-text
attribution, not authentication. See the [implementation and verification record](docs/review_queue_ui.md)
for state-isolation checks, four-width browser evidence and executed commands.

The Model page's **Queue health** panel shows unreviewed tickets by predicted class
and alert reason with their median and oldest ages, the median and 90th-percentile
wait for a first review, and tickets whose latest disposition is `needs_investigation`.
It reads the store only while the panel is open, through its own read-only connection
(the console itself still opens the store to record reviews), and shows no label-based
rates. `python -m src.queue_health` prints the same figures without writing (`--json`
for machine-readable output). This is Phase 0 of the
[triage assessment design](docs/triage_assessment_design.md).

### Live event ingestion

Replay test connections one event at a time with a visible delay:

```bash
python -m src.streaming replay --limit 10 --delay 0.5
```

Run a Kafka-compatible broker, consumer, and delayed publisher with the pinned Redpanda Compose profile:

```bash
docker compose --profile streaming up --build
```

The Kafka topic uses a documented JSON envelope containing event metadata plus all 41 NSL-KDD model-input fields. The consumer trains once, scores continuously, and stores generated alert tickets in SQLite. To connect to another broker, use `python -m src.streaming consume --bootstrap-servers HOST:PORT` and `python -m src.streaming publish --bootstrap-servers HOST:PORT`.

### Analyst feedback and retraining

Review tickets from the console or CLI, then train a candidate (five corrections,
each with two agreeing reviewer labels, required):

```bash
python -m src.feedback list --state unreviewed
python -m src.feedback review 1 --disposition false_positive --corrected-class normal --analyst alice
python -m src.feedback review 1 --disposition false_positive --corrected-class normal --analyst bob
python -m src.retrain
python -m src.model_registry list
```

A false positive needs an explicit corrected class in the console, the CLI and the
store API; nothing fills one in. Each new review also gets a `review_provenance` row,
written in the same transaction, with its writer version and whether a class was
given. Reviews written before this rule have no such row. Training never reads
provenance.

Reviews are append-only. Within each run, RF baseline and candidate share an Isolation
Forest fitted from the original training data; feedback updates the RF only. Weights
must be finite, positive and at most 60.0. Governed training uses the latest decision
per reviewer label, requires unanimous correction agreement and holds conflicts out.
Governed training always oversamples, and the corrections for each class are scaled to
at most 5% of that class's training weight after class balancing, with at most half of
that budget credited to any reviewer label ([ADR-002](docs/g2_weight_caps.md)). On the
full NSL-KDD training set a class's corrections are first scaled at 142 corrections at
the default weight of 25 (60 at the maximum of 60). Free-text labels are not
authenticated identities; peer agreement is not label accuracy or poisoning
prevention, and the budget bounds the corrections' weight, not their effect.
Candidates must not regress RF accuracy, fixed-five-class
macro F1 or any class recall against the fresh baseline and, when present, the
registry-selected artifact on the supplied evaluation file. Missing evaluation
classes and altered bundles fail closed. Passing is not production certification
or independent benchmark validation. On the real NSL-KDD files, two candidates with
five correct corrections each lowered accuracy and some class recalls while raising
macro F1, so this check rejected both. Choosing an acceptance rule for such trade-offs,
after matched controls, is open work (see the
[real-data review evidence](docs/candidate_governance.md#real-data-review-evidence)).

Model Operations offers candidate reports, explicit operator/confirmation controls
and selection history. Equivalent CLI promotion/rollback commands, migration from
the old `--output`/`--report` flags, provenance details and limitations are in the
[candidate governance guide](docs/candidate_governance.md). The
[feedback governance guide](docs/feedback_governance.md) covers consensus, actual
sample-weight budgets, conflict diagnostics and review-freshness checks. Old-policy
candidates or changed reviews require a new run before promotion. Streaming/other CLI callers
still use an explicitly supplied `--model` path; the registry does not silently change them.

The historical single-correction example changed a normal row from `probe` to
`normal`, raising corrected-class probability from **2.83% to 50.22%**; see its dated
[feedback update report](docs/evaluation/feedback_retraining/metrics.md). It predates
the default five-correction policy and is not candidate acceptance evidence.

The [real-retraining regression tests](docs/retraining_testing.md) exercise training,
review eligibility, weighting, artifact reloads and failed-write safety using isolated
synthetic fixtures. These are functional checks, not model-quality benchmarks. A
class absent from the baseline has zero corrected-class probability rather than
causing a lookup failure. New lifecycle tests cover candidate rejection, integrity,
stale/concurrent actions and transactional selection/rollback. Independent quality
benchmarks, authenticated identity and ground-truth reviewer-bias analysis remain open.

### External dataset benchmark

Download the checksum-verified UNSW-NB15 test partition and regenerate the transfer report:

```bash
python scripts/download_unsw_nb15.py
python -m src.validate_unsw
```

The raw CSV is gitignored. Review the UNSW academic-use terms and citation guidance linked from [data/README.md](data/README.md).

### Optional LLM providers

To generate a ticket with a locally running Ollama server:

```bash
ollama pull mistral
SOC_LLM_PROVIDER=ollama python -m src.pipeline
```

PowerShell users can set the provider like this:

```powershell
$env:SOC_LLM_PROVIDER = "ollama"
python -m src.pipeline
```

OpenAI and Anthropic are also supported through `--provider openai` and `--provider anthropic`. Those providers send the prompt—including the connection evidence—to the selected external API. Configure the corresponding provider API key only after confirming that this is permitted for the telemetry being processed.

Threat-intelligence tools are disabled by default for every provider. To opt in, set `SOC_ENABLE_THREAT_INTEL=true`; this permits outbound AbuseIPDB and NVD requests and may disclose the source IP or service name to those services. AbuseIPDB additionally requires `ABUSEIPDB_API_KEY`. Leave the variable unset or false for local-only operation.

Regenerate the metrics, confusion matrix, and SHAP artifacts:

```bash
# Stratified hold-out protocol -> docs/evaluation/holdout/
python -m src.evaluate

# Cross-distribution protocol -> docs/evaluation/cross_distribution/
python -m src.evaluate --use-test-set
```

Regenerate the README's command-line demo (GIF, SVG and full-ticket preview) and the sample
ticket from their records. `--refresh` first re-runs `python -m src.pipeline --no-llm --no-store`
from the repository root (it needs the NSL-KDD files in `data/`), and
`tests/test_readme_assets.py` checks the assets against the records:

```bash
python scripts/generate_readme_assets.py            # from docs/demo_run.json
python scripts/generate_readme_assets.py --refresh  # re-run the pipeline and update the record
```

Committed evaluation evidence keeps the runtime and dependency versions it was produced with, which can predate the current pins and supported Python range. For example, the frozen triage development record binds Python 3.10.12 and its library versions. Replaying a record exactly needs its recorded runtime; that is separate from the application setup in the Quickstart. Record the Python version, dependency inventory, dataset checksums, arguments, and random seed when publishing a comparison. Use `--use-test-set` for the separate `KDDTest+` cross-distribution protocol.

### Run with Docker

The default Compose service is the deterministic offline path. It does not start Ollama and runs with container networking disabled:

```bash
docker compose run --rm soc-assistant
```

Ollama is isolated behind an explicit profile, its API is published only on host loopback, and threat-intelligence lookups remain disabled:

```bash
docker compose --profile local-llm up -d ollama
docker compose --profile local-llm exec ollama ollama pull mistral
docker compose --profile local-llm run --rm soc-assistant-ollama
docker compose --profile local-llm down
```

Launch only the dashboard profile at `http://localhost:8501`:

```bash
docker compose --profile dashboard up --build dashboard
```

Dashboard tickets and retrained model artifacts persist in the named `soc-state` and
`soc-models` volumes. The streaming profile uses `redpanda-data` for broker state.

Pulling an image or model requires network access. After those artifacts are present locally, the pipeline prompt is sent only to the Ollama service configured in Compose. Do not enable `SOC_ENABLE_THREAT_INTEL` if the deployment must avoid external API calls.

### Container image checks

After building the image, CI checks that it runs and scans it for known vulnerabilities.
Both checks need Docker. To run them locally:

```bash
docker build --pull --no-cache --tag ai-soc-assistant:ci .
python -m scripts.smoke_test_container --image ai-soc-assistant:ci
python -m scripts.scan_image --image ai-soc-assistant:ci
```

**Smoke test** ([`scripts/smoke_test_container.py`](scripts/smoke_test_container.py),
needs Compose 2.24.4 or later). It runs the image through `docker-compose.yml` on the
browser suite's synthetic dataset, as a separate Compose project in a temporary folder,
and then removes that project's containers, network and volumes. Your own `data/`,
tickets and models are never touched. It checks that:

- the default service scores an event with networking disabled and stores the ticket in
  its state volume;
- the console, run through Streamlit's AppTest in the same offline service, scores an
  event and stores a second ticket, and a third container lists both;
- the dashboard service runs as a non-root user that can write to its state and model
  volumes, and the dataset is mounted read-only. The test reads that from the kernel's
  mount table, because host folder permissions alone could also refuse a write;
- the dashboard server passes its health check and serves the console page and the
  bundled font.

AppTest runs the real console script without a browser. The Chromium suite covers the
browser, on the same locked packages but outside Docker.

**Image scan** ([`scripts/scan_image.py`](scripts/scan_image.py)). Grype scans a saved copy
of the image. It runs from its own container image, pinned by digest, and gets no access
to the Docker daemon. The scan is **blocking** for any vulnerability with a fix the
image can take, unless it is accepted in [`image-scan-accepted.txt`](image-scan-accepted.txt).
That file works like `pip-audit-accepted.txt`, with the same review-by date, and is
empty. Vulnerabilities without such a fix are counted but don't fail the build. A Debian
image always has some, most of which Debian has chosen not to fix in a stable release.

Any fixed version Grype lists counts, including a newer minor release of a library bundled
in a package. There is one exception: the image's own Python interpreter. Grype matches it
by CPE, using NVD data, and NVD often lists a fix only for Python 3.13 or later, which
an image pinned to Python 3.11 can't take. So for the official image's Python 3.11 files,
and nothing else, a fix counts only within 3.11.x. A test keeps that line in step with
the Dockerfile. CI keeps each run's full report for seven days.

The Dockerfile installs Debian's security updates while building, because the base image
can fall behind them. In December 2026, `python:3.11-slim` (built 24 November) still
shipped glibc and OpenSSL versions that had high-severity fixes. The Dockerfile also
removes `setuptools` and `wheel`, which the base image includes but nothing needs at
runtime. Its copy of `setuptools` bundled old releases of `wheel` and `jaraco.context`
with high-severity advisories. A cached local build keeps whatever updates it already
has, hence `--pull --no-cache` above. To upgrade Grype, change the tag and the digest in
`GRYPE_IMAGE` (`scripts/scan_image.py`) together.

### Tests

```bash
python -m pip install -c requirements.txt -r requirements-dev.txt
python -m black --check streamlit_app.py src tests browser_tests scripts
python -m flake8 streamlit_app.py src tests browser_tests scripts
python -m pytest --cov --cov-report=term-missing --cov-fail-under=70
```

The coverage floor is a floor, not a target: raise it as coverage improves rather than
lowering it to make a run pass.

### Browser regression tests

An optional, separate Playwright suite runs the real console against temporary
synthetic datasets and isolated SQLite databases, without copying operational
data, saved models or secrets files.
It covers Triage/JSON, replay, review saves and Model Operations at four widths.

```bash
python -m pip install -c requirements.txt -r requirements-browser.txt
python -m playwright install chromium
python -m pytest browser_tests --browser chromium --tracing retain-on-failure \
  --screenshot only-on-failure --output outputs/browser-qa \
  --junitxml outputs/browser-qa/junit.xml
```

The separate Chromium CI job is blocking and uploads screenshots, logs and failure
traces. It stops at the first case whose console server doesn't start or whose page
shows a Streamlit exception, since every later case would only wait out its timeouts.
Linux uses `python -m playwright install --with-deps chromium`. These are
functional/layout checks, not model-quality or pixel-diff benchmarks. See the
[browser-testing design, commands and limits](docs/browser_testing.md).

### Dependency advisories

CI runs a **blocking** dependency audit through a reviewed gate:

```bash
python -m scripts.audit_dependencies
```

It runs `pip-audit --strict` on a lock, `requirements.txt` by default, and fails on any
advisory that is not accepted in [`pip-audit-accepted.txt`](pip-audit-accepted.txt), where an
acceptance covers one package and one advisory ID or alias. It also fails when
pip-audit cannot audit a dependency, leaves out a locked package, or returns a report
that is incomplete or contradicts its exit status. A list with entries needs a
review-by date, and the build fails on every run after it, so acceptances cannot
quietly become permanent. CI runs it on the runtime lock and on the locks of the test
and browser tools (`--requirement requirements-dev.txt`, `requirements-browser.txt`).
The list is empty: on 12 December 2026 none of the three locks reports an advisory.

- **LangChain/LangGraph: cleared.** The 18 advisories reported for the 0.2/0.3 pins
  (across `langchain-core`, `langgraph`, `langgraph-checkpoint`, `langgraph-sdk`,
  `langsmith`, `langchain-openai` and `langchain-anthropic`) are gone after moving to
  the 1.x releases. The agent is built with `langchain.agents.create_agent`, which
  replaced LangGraph's deprecated `create_react_agent` and takes the system prompt as
  `system_prompt=`. `langchain` 1.4.10 is the newest release that accepts the pinned
  `langchain-core` 1.7.7 and `langgraph` 1.2. No real LLM was called while testing
  this (no API keys or Ollama here); the tests drive the real graph with a local chat
  model.
- **Test tools: black and pytest upgraded.** black 24.10.0 and pytest 8.3.4, which CI
  ran, had advisories (PYSEC-2026-2120, PYSEC-2026-2121, GHSA-cg8m-r9f2-5wm2;
  PYSEC-2026-1845). black 26.12.0 and pytest 9.2.0 fix them; black's 2026 style
  reformatted four files. The tools are now locked and audited like the runtime.
- **Pillow: cleared.** The 42 advisories in Pillow 12.3.0 are fixed only in Pillow
  13.0.0, which needs Python 3.11 or later, as does Streamlit 1.67, the first release
  that allows it (`pillow<14`). Python 3.10 reached end of life on 1 October 2026, so
  the owner dropped it on 6 December and Streamlit moved from 1.62.0 to 1.68.0.
  `requirements.in` pins `pillow==13.0.0` directly, because Streamlit and Matplotlib
  still accept 12.3.0. The acceptance recorded for Pillow 12.3.0 earlier that day was
  removed.
- **orjson: replaced.** On 11 December 2026 the audit reported four advisories for
  `orjson` 3.13.0, its latest release (CVE-2026-111182, CVE-2026-111186, CVE-2026-111189
  and CVE-2026-120506), and there is
  [no patched release](https://blog.trailofbits.com/2026/12/10/unpatched-critical-vulnerabilities-in-orjson/).
  Only `langgraph-sdk` and `langsmith` required it. The lock uses 0.4.16 and 0.16.11,
  their first releases that depend on `meteorjson` instead: a fork in which Trail of Bits
  says it fixed the flaws it found, with no advisory of its own. Trail of Bits will fix
  security flaws in the fork only until 31 May 2027, so check before then what those two
  packages use.

Upgrading an existing environment from the 0.x pins: pip can delete files that
`langgraph-prebuilt` installed while it removes the old `langgraph`, and then imports
from `langgraph.prebuilt` fail. Use a fresh virtual
environment, or run `pip install --force-reinstall --no-deps langgraph-prebuilt==1.1.3`
after upgrading.

### Updating dependencies

[`requirements.in`](requirements.in) lists the packages the code uses directly.
`requirements.txt` is generated from it with [uv](https://docs.astral.sh/uv/); don't edit
it by hand. The test tools (`requirements-dev.in`) and the browser-test tools
(`requirements-browser.in`) have locks of their own, generated with `requirements.txt` as
a constraint so that a tool never moves a runtime package. In an activated Python 3.11
or 3.12 environment:

```bash
python -m pip install uv==0.13.14

# after changing a pin in requirements.in
python -m uv pip compile requirements.in --universal --python-version 3.11 \
  --output-file requirements.txt

# to move a package that requirements.in doesn't list, here langsmith
python -m uv pip compile requirements.in --universal --python-version 3.11 \
  --output-file requirements.txt --upgrade-package langsmith

# after changing a tool pin, and after any change to requirements.txt
python -m uv pip compile requirements-dev.in --universal --python-version 3.11 \
  --constraint requirements.txt --output-file requirements-dev.txt
python -m uv pip compile requirements-browser.in --universal --python-version 3.11 \
  --constraint requirements.txt --output-file requirements-browser.txt
```

uv keeps the versions already in `requirements.txt` unless your change rules them out, so
the diff shows exactly what moves. (`--upgrade` moves everything at once.) Then:

1. Review the diff. The comment under each package says what requires it.
2. Install the lock into a **new** environment and run
   `python -m scripts.check_environment --exact`. pip doesn't remove packages that have
   left the lock, so an old environment can keep them, vulnerable ones included. Then
   install a tool lock and check both together, as CI does:
   `python -m scripts.check_environment --exact --requirement requirements.txt --requirement requirements-dev.txt`
   (or `requirements-browser.txt`). pip installs whatever a tool needs, so this is
   what catches a tool dependency that its lock leaves out.
3. Run the audit, the unit tests and the browser tests. Merge only when CI passes: it
   repeats these comparisons on Linux with Python 3.11 and 3.12 and inside the Docker
   image.

The check also converts a pandas table to PyArrow, because `pip check` alone missed a
PyArrow release that couldn't be imported beside NumPy 1.26. Linux is tested in CI and
Windows was tested locally on Python 3.12; macOS versions are resolved but not tested. The
lock fixes versions, not file hashes.

## Repository Structure

```text
src/
  ingest.py       NSL-KDD loading and attack-family mapping
  preprocess.py   one-hot encoding, scaling, and exact-row class balancing
  train.py        Random Forest, Isolation Forest, and fused scoring
  explain.py      SHAP explanation bundle generation
  agent.py        LangGraph SOC analyst agent and threat-intel tools
  evaluate.py     metrics, confusion matrix, and SHAP artifact generation
  feedback.py     SQLite ticket store and append-only analyst reviews
  feedback_policy.py    reviewer agreement, conflict holdout and correction-weight caps
  model_store.py  atomic, versioned fitted-model artifacts
  model_registry.py     candidate bundles, promotion, rollback and selection history
  governance_errors.py  reason codes for actionable retraining and registry failures
  pipeline.py     runnable command-line pipeline
  python_support.py     supported-Python check the console runs before loading numpy
  queue_health.py read-only review-queue counts and aging
  triage_assessor.py    advisory triage verdicts and their metrics (backtest only)
  retrain.py      analyst-feedback Random Forest update
  console_operation.py  session-local triage and retraining requests and outcomes
  review_submission.py  retains captured reviews across reruns; no duplicate saves per submission
  runtime.py      shared single-connection analysis runtime
  streaming.py    delayed replay plus Kafka consumer/publisher
  ui.py           analyst console design system: tokens, CSS, and render helpers
  validate_unsw.py  zero-tuning UNSW-NB15 transfer benchmark
scripts/
  generate_readme_assets.py   recorded CLI demo, ticket preview and console walkthrough
  generate_evolution_pdf.py   two-page engineering evolution brief generator
  download_unsw_nb15.py       checksum-verified external dataset downloader
  audit_dependencies.py       blocking pip-audit gate with reviewed acceptances
  check_environment.py        compares an installation with one or more locks; Python and pandas-to-PyArrow checks
  smoke_test_container.py     runs the Docker image through Compose and checks it works
  container_checks.py         in-container checks for the smoke test, mounted read-only
  scan_image.py               blocking Grype scan of the Docker image
streamlit_app.py  analyst triage, review queue, and model operations console
.streamlit/config.toml  dark console theme applied to Streamlit's own widgets
tests/            pytest unit tests for ingestion, preprocessing, SHAP, tickets, and console rendering
browser_tests/    Playwright console checks against isolated app copies
requirements.in   packages the code uses directly
requirements.txt  generated lock of every runtime package, for local, CI and Docker installs
requirements-dev.in, requirements-dev.txt          test and audit tools and their lock
requirements-browser.in, requirements-browser.txt  browser-test tools and their lock
                  (neither tool set is ever installed in the Docker image)
pip-audit-accepted.txt  reviewed, dated advisory acceptances (none at present)
image-scan-accepted.txt reviewed, dated image-vulnerability acceptances (none at present)
notebooks/
  AI_Powered_SOC_Assistant.ipynb
docs/             architecture, sample ticket, and protocol-scoped evaluation artifacts
.github/workflows/ci.yml   dependency checks, black, flake8, and pytest on Python 3.11-3.12;
                           Chromium browser suite; non-root Docker build, smoke test and scan
Dockerfile, docker-compose.yml
```

## Demo Artifacts

- [Long-term implementation record and reproducible commands](docs/LONG_TERM_IMPLEMENTATION.md)
- [Architecture diagram](docs/soc_architecture.svg) and [model governance diagram](docs/model_governance.svg)
- [Animated pipeline demo](docs/demo.gif) and [lightweight SVG version](docs/demo.svg)
- [Analyst console screenshot](docs/console_triage.png)
- [Generated ticket preview](docs/ticket_preview.png)
- [Hold-out confusion matrix](docs/evaluation/holdout/confusion_matrix.png) and [per-class metrics](docs/evaluation/holdout/metrics.md)
- [Hold-out SHAP driver plot](docs/evaluation/holdout/shap_drivers.png) and [SHAP evidence bundle](docs/evaluation/holdout/shap_example_output.json)
- [Cross-distribution metrics](docs/evaluation/cross_distribution/metrics.md)
- [UNSW-NB15 transfer metrics](docs/evaluation/unsw_transfer/metrics.md) and [confusion matrices](docs/evaluation/unsw_transfer/confusion_matrix.png)
- [Analyst-feedback retraining example](docs/evaluation/feedback_retraining/metrics.md)
- [Sample generated ticket](docs/sample_ticket.md)
- [Evolution brief](docs/SOC_Assistant_Evolution.pdf)
- [Colab notebook](notebooks/AI_Powered_SOC_Assistant.ipynb)

## Roadmap / Future Work

The [current status and verification record](docs/project_status.md) distinguishes
completed work from partial progress and remaining gaps, including the next UI and
model-governance tasks.

The [Unified SOC project roadmap](docs/unified_soc_roadmap.md) treats this repository as the explainable ML pre-triage layer for a larger **MCP + Agentic-SOC** system. The implemented Kafka event contract, SHAP evidence bundle, SQLite verdict history, and versioned model artifact are the integration boundary for:

1. SIEM/Zeek schema adapters feeding live normalized connection events.
2. MCP tools exposing scoring, ticket retrieval, and analyst verdict operations.
3. An Agentic-SOC triage layer grounded by model confidence and SHAP evidence.
4. Kali MCP validation and Sigma-rule generation with human approval gates.
5. Validated true/false-positive outcomes returning to this repository's retraining loop.

The separate Agentic-SOC and Unified SOC design work is not yet published as a GitHub repository, so this README links to the versioned integration plan instead of a speculative or broken public URL.

## Evolution & Wins

### 1. Feature Engineering: Robust Categorical Encoding

**Initial state:** The pipeline used `LabelEncoder` for categorical network features such as protocol, service, and flag.

**Challenge:** `LabelEncoder` creates false mathematical ordinals and can crash when live traffic introduces a category not seen during training.

**Fix:** The preprocessing pipeline uses `OneHotEncoder(handle_unknown="ignore")`. Class balancing uses deterministic random oversampling of exact training rows, avoiding fractional categorical, binary, and integer telemetry values.

**Win:** The feature representation is resilient to novel service values, and balancing preserves valid telemetry domains without synthesizing impossible records.

### 2. Agent Orchestration: Migrating to LangGraph

**Initial state:** The assistant logic relied on older LangChain agent patterns.

**Challenge:** Modern tool-calling workflows benefit from clearer state handling and more reliable agent execution.

**Fix:** The agent layer uses `langchain.agents.create_agent` on the pinned LangGraph 1.x release and passes the system prompt as `system_prompt=`. It replaced LangGraph's `create_react_agent`, which 1.x deprecated (and which took `prompt=`; earlier releases used `state_modifier`).

**Win:** The orchestration layer is more maintainable and better aligned with current LangChain/LangGraph patterns.

### 3. Environment Constraints: Offline and Local LLM Execution

**Initial state:** LLM usage was tied to cloud provider calls.

**Challenge:** SOC environments often restrict transmission of raw telemetry, internal IPs, and security logs to external APIs.

**Fix:** `initialize_llm` supports Ollama, OpenAI, Anthropic, and template modes. The deterministic `--no-llm` path performs no model or threat-intelligence network calls, while external lookups require an explicit `SOC_ENABLE_THREAT_INTEL=true` opt-in.

**Win:** Template mode can run with networking disabled, while Ollama provides a local-model option for privacy-sensitive demos and restricted environments.

### 4. Threat Intel Integration: Fault-Tolerant API Tools

**Initial state:** Threat-intelligence tools were placeholders.

**Challenge:** Real APIs can fail, rate-limit, or return verbose nested payloads that overwhelm the LLM context.

**Fix:** AbuseIPDB and NVD lookups are disabled by default. When explicitly enabled, they use timeouts, input validation, explicit error handling, and compact response formatting.

**Win:** API failures become ticket context instead of Python process failures.

### 5. Explainable AI: Cross-Version SHAP Compatibility

**Initial state:** SHAP extraction assumed one output shape.

**Challenge:** SHAP has changed multi-class output formats across versions.

**Fix:** The explanation layer handles both legacy list outputs and newer 3D array outputs, maps class labels through the model's class ordering, and resolves evidence by feature name.

**Win:** The code is more portable across dependency versions.

### 6. Forensic Accuracy: Real-World Metrics

**Initial state:** The explanation bundle risked exposing scaled z-score values to the LLM.

**Challenge:** SOC analysts need real packet, byte, count, and rate values, not normalized model inputs.

**Fix:** Model inference still uses scaled values, while SHAP evidence includes the unscaled processed feature values.

**Win:** Generated tickets read like analyst evidence rather than model internals.

### 7. GenAI Guardrails: Eliminating Hallucinations & Over-Generation

**Initial state:** Smaller local models could drift into code snippets or raw floating-point SHAP values.

**Challenge:** The assistant must produce a tight incident ticket, not a generic explanation or script.

**Fix:** The system prompt enforces ticket-only output, while response validation rejects malformed sections, invalid SPL blocks, and raw SHAP leakage. Invalid provider output falls back to the deterministic renderer.

**Win:** The GenAI layer translates model evidence into actionable SOC workflow output.

### 8. Anomaly Scoring: Stable Calibration and Verdicts

**Initial state:** Isolation Forest risk was normalized against each test batch, and single-record ticketing used a different raw-score rule.

**Challenge:** The same connection could receive a different anomaly verdict depending on unrelated rows in the batch.

**Fix:** Calibration bounds are learned from training-normal traffic and reused for both batch scoring and single-connection ticketing. One threshold now drives the fused verdict everywhere.

**Win:** Alert selection, explanations, and generated tickets agree on why a connection was flagged.
