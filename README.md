# AI-Powered SOC Assistant

An explainable, local-first SOC triage platform with governed ML feedback and model lifecycle
management. It classifies NSL-KDD-shaped network connections into five classes (normal and four
attack families), adds an unsupervised anomaly signal, explains each alert's Random Forest class
with SHAP, and writes an analyst-ready incident ticket for every alert. The console and
streaming write tickets with a deterministic template by default; the command line does so with
`--no-llm`, and otherwise asks a local Ollama model. Analysts review alerts in a Streamlit
console; agreeing corrections train separate candidate models, which become active only through
an explicit, checked promotion.

[![CI](https://github.com/opandey1/AI-SOC-Assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/opandey1/AI-SOC-Assistant/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11--3.12-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Dataset](https://img.shields.io/badge/dataset-NSL--KDD-purple)](https://www.unb.ca/cic/datasets/nsl.html)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/opandey1/AI-SOC-Assistant/blob/main/notebooks/AI_Powered_SOC_Assistant.ipynb)

Jump to the [Quickstart](#quickstart), the [results](#results-and-limitations) or the
[documentation](#documentation-and-roadmap).

## What Makes It Different

- **Five-class triage.** The Random Forest assigns one of five classes, normal or one of four
  attack families (DoS, Probe, R2L, U2R), each mapped to a MITRE ATT&CK tactic, instead of a
  single anomaly flag.
- **Two signals, one explicit rule.** A connection alerts if the Random Forest class is not
  normal or the Isolation Forest risk reaches the threshold, 0.7 by default, so the Isolation
  Forest alone can flag traffic the Random Forest calls normal. A weighted fused confidence is
  computed for each connection but does not decide the alert.
- **Explanations for the class.** SHAP explains the Random Forest class of each alert with real,
  unscaled feature values, and the console explains cleared connections too. It never explains
  the Isolation Forest.
- **Deterministic tickets; GenAI is optional.** A template renderer writes tickets with no
  network calls: the console's and streaming's default, and the command line's with `--no-llm`
  (otherwise it asks Ollama). An LLM ticket is checked against the template's sections and
  evidence; rejects fall back to the template.
- **One runtime, several inputs.** The console scores a dataset row, a validated JSON record or a
  delayed replay; the streaming command scores a replay or Kafka events (the console does not
  subscribe to Kafka). All share the inference code and can share one SQLite alert store.
- **Governed analyst feedback.** Append-only reviews with provenance, two-label consensus,
  per-class weight caps, versioned and integrity-checked candidate bundles, a zero-tolerance
  gate, and explicit promotion and rollback with a history.
- **Engineering discipline.** Locked dependencies, blocking audits, a scanned and smoke-tested
  container image, a unit-test coverage floor and a Chromium regression suite at four widths.

## See It Run

![Analyst console walkthrough: an alert is reviewed, corrected and used to train a candidate](docs/console_walkthrough.gif)

The Streamlit console on a synthetic demonstration workspace, from an alert to its review to a
trained candidate; nothing is promoted. [How these images were made](docs/console_screenshots.md).

![Command-line run: python -m src.pipeline --no-llm --no-store](docs/demo.gif)

One real command-line run on the NSL-KDD files: KDDTest+ row 0, the first alert, and its
[full incident ticket](docs/ticket_preview.png). The run's output, evidence and dataset digests
are recorded in [docs/demo_run.json](docs/demo_run.json).

## Architecture

![Architecture: entry points, inputs, the shared runtime, tickets and the review store](docs/soc_architecture.svg)

Three entry points share one inference runtime: the command-line pipeline, the analyst console
and the streaming command. Scoring uses a baseline fitted from the NSL-KDD files, the console's
registry-selected model, or a trusted model file supplied to streaming with `--model`; promotion
and rollback change only the registry's selection. The
[model governance diagram](docs/model_governance.svg) follows a review from the queue to the
active model.

## Detection and Explainability

Each connection is preprocessed (one-hot categories, a scaler fitted on the training split) and
scored by two detectors: a supervised Random Forest that predicts its class, and an Isolation
Forest fitted on normal training traffic (on all rows if there is none) that scores its anomaly
risk. The alert rule is an OR: the Random Forest class is not normal, or the Isolation Forest
risk is at least the threshold. The recorded alert reason says which (`random_forest`,
`isolation_forest` or `both`). The fused confidence, 0.6 × P(not normal) + 0.4 × IF risk, is
computed for each connection and shown in the console and in alert tickets, but it does not
decide the alert. A cleared connection produces no ticket and is not stored; the command line
then prints only that the connection was classified normal.

Each attack family maps to a MITRE ATT&CK tactic. The table is an illustrative reference for
analysts, not automatic technique attribution:

| Class | MITRE ATT&CK tactic | Tactic ID | Representative techniques |
| --- | --- | --- | --- |
| `dos` | Impact | [TA0040](https://attack.mitre.org/tactics/TA0040/) | Network Denial of Service (T1498), Endpoint DoS (T1499) |
| `probe` | Discovery | [TA0007](https://attack.mitre.org/tactics/TA0007/) | Network Service Scanning (T1046), System Network Discovery (T1016) |
| `r2l` | Initial Access | [TA0001](https://attack.mitre.org/tactics/TA0001/) | Valid Accounts (T1078), Exploit Public-Facing Application (T1190) |
| `u2r` | Privilege Escalation | [TA0004](https://attack.mitre.org/tactics/TA0004/) | Exploitation for Privilege Escalation (T1068), Abuse Elevation Control (T1548) |
| `normal` | — | — | Benign baseline traffic |

SHAP ranks the features that drove the Random Forest class, and their **real, unscaled values**
(not z-scores) go into the ticket. They show what supported or opposed the predicted class; they
are not causal proof of a specific attack technique.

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

See the full [sample ticket](docs/sample_ticket.md) and the underlying
[SHAP evidence bundle](docs/evaluation/holdout/shap_example_output.json). Every ticket has six
sections: summary, classification, evidence, containment steps, Splunk SPL queries and an
escalation recommendation. An alert without a source address always gets the template ticket. It
has no query, and its first step is to establish the source.

## Analyst Workflow and Governance

![AI-SOC-Assistant analyst console showing a flagged DoS connection, its SHAP drivers, and the generated incident ticket](docs/console_triage.png)

*Captured in a synthetic demonstration workspace (311 training rows, documentation-range IP
addresses): the scores are illustrative, not measured results. How this and the other console
images were made, and what was staged: [console_screenshots.md](docs/console_screenshots.md).*

The console has three workspaces:

- **Triage** scores a bounded dataset row, a validated JSON record or a delayed replay with a
  retained feed; submitted JSON is kept for correction, and a partial replay failure keeps the
  tickets already stored ([evidence](docs/triage_workflow_ui.md)).
- **Review queue** records each analyst's disposition, with an explicit corrected class for a
  false positive and a nonblank analyst name, which is attribution, not authentication
  ([evidence](docs/review_queue_ui.md)).
- **Model** trains candidates and shows their evaluation, comparison, selection and history,
  plus read-only **Queue health**: the unreviewed backlog by class and alert reason, its ages,
  the wait for a first review and tickets needing investigation, with no label-based rates (also
  `python -m src.queue_health`).

Within one session, Triage (including replay) and Retrain each accept one request at a time, and
returning to a workspace shows the work's progress or outcome. Leaving during a model load can
stop scoring before it starts, and the console says so; leaving during a replay lets the current
event finish and keeps the feed and tickets. Captured reviews are kept across reruns and saved
at most once; a press overtaken before its callback captures it can be lost without a message, a
Streamlit limit. None of this spans tabs or session restarts ([browser testing
record](docs/browser_testing.md)).

Queue health is Phase 0 of the [triage assessment design](docs/triage_assessment_design.md), and
it shipped. Phase 1's advisory verdicts were only backtested: the policy called no development
alert likely benign, so its escape-share bound had no evidence, and the owner closed it as
no-ship on 6 December 2026 ([development
record](docs/evaluation/triage_backtest/development_summary.md)).

![Model governance: from append-only reviews to the active model](docs/model_governance.svg)

Review tickets in the console or from the command line. A review records one analyst's own
decision about one ticket. The syntax, with placeholders for a ticket you have checked, its true
class (normal, dos, probe, r2l or u2r) and your own name:

```bash
python -m src.feedback list --state unreviewed
python -m src.feedback review TICKET_ID --disposition false_positive --corrected-class CLASS --analyst YOUR_NAME
```

A correction becomes eligible when at least two different reviewers have reviewed the ticket and
all their latest reviews agree. Once five distinct tickets have eligible corrections, train a
candidate and list the registry:

```bash
python -m src.retrain
python -m src.model_registry list
```

The [walkthrough screenshots](docs/console_screenshots.md) show the whole loop on a synthetic
workspace, with the second reviewer's labels staged.

- **Reviews** are append-only, and each new one gets a `review_provenance` row in the same
  transaction. Training uses each reviewer label's latest review, needs unanimous agreement and
  holds conflicts out. Labels are typed names, not verified identities.
- **Weight caps** ([ADR-002](docs/g2_weight_caps.md)): the corrections for a class carry at most
  5% of its training weight after class balancing, and one reviewer label at most half of that.
  The cap bounds the corrections' weight, not their effect.
- **Retraining** updates the Random Forest only; within a run, baseline and candidate share an
  Isolation Forest. Each run saves a versioned candidate bundle with SHA-256 digests; altered
  bundles and missing evaluation classes fail closed.
- **The gate (rule v1)** refuses any drop in RF accuracy, five-class macro F1 or any class recall
  on the supplied evaluation file, against the fresh baseline and, when there is one, the active
  model. Passing is not production certification.
- **Promotion** is explicit: an operator name and a confirmation in the console, or
  `python -m src.model_registry promote` with `--operator` and `--expected-generation`. It is
  refused if the selection, reviews, policy, weight plan or active model changed since training.
  Rollback restores the previous selection; every change is logged. The sidebar defaults to
  Baseline, and streaming keeps whatever `--model` path it was given.

On the real NSL-KDD files, two candidates with five correct corrections each lowered accuracy
and some class recalls while raising macro F1, so rule v1 rejected both
([evidence](docs/candidate_governance.md#real-data-review-evidence)). For such trade-offs the
owner chose E3 option C, a five-seed paired comparison plus a check against the deployed model,
on 27 November 2026; its protocol is approved and the offline checker merged, but the
implementation is partial and the pilot deferred, so rule v1 stays active
([ADR-001](docs/e3_acceptance_rule.md)). The [feedback](docs/feedback_governance.md) and
[candidate](docs/candidate_governance.md) governance guides have the details; the [retraining
tests](docs/retraining_testing.md) are functional checks, not quality benchmarks.

## Results and Limitations

Random Forest classification on three benchmark protocols. These are benchmark results, not
end-to-end detection or production performance.

| Protocol | Reproduce | Rows | Accuracy | Macro F1 |
| --- | --- | ---: | ---: | ---: |
| Stratified 80/20 hold-out of `KDDTrain+` (in-distribution) | `python -m src.evaluate` | 25,195 | 99.88% | 0.9655 |
| `KDDTest+` (cross-distribution: attack variants absent from training) | `python -m src.evaluate --use-test-set` | 22,544 | 74.40% | 0.5149 |
| UNSW-NB15 zero-tuning transfer (seven shared flow features) | `python -m src.validate_unsw` | 63,461 | 58.89% | 0.1602 |

On the hold-out (deterministic random oversampling of the training fold only):

| Class | Precision | Recall | F1-score | Support |
| --- | --- | --- | --- | --- |
| `normal` | 0.999 | 0.999 | 0.999 | 13,469 |
| `dos` | 1.000 | 1.000 | 1.000 | 9,186 |
| `probe` | 0.997 | 0.997 | 0.997 | 2,331 |
| `r2l` | 0.975 | 0.975 | 0.975 | 199 |
| `u2r` | 0.818 | 0.900 | 0.857 | 10 |

**Overall accuracy: 99.88% · Macro F1: 0.9655 · Weighted F1: 0.9988**

![Confusion matrix](docs/evaluation/holdout/confusion_matrix.png)

`KDDTest+` deliberately contains attack variants that training never saw, so accuracy drops to
**74.40%** (macro F1 0.5149), with the rare `r2l` and `u2r` classes the hardest
([cross-distribution metrics](docs/evaluation/cross_distribution/metrics.md)).

The UNSW-NB15 benchmark trains a separate Random Forest on **seven shared or closest-compatible
flow fields from NSL-KDD only**, then evaluates 63,461 supported UNSW-NB15 test flows. `Generic`
attacks are excluded because the five-class taxonomy has no defensible equivalent.

| Protocol | Accuracy | Balanced accuracy | Macro F1 | Binary attack F1 |
| --- | ---: | ---: | ---: | ---: |
| NSL-KDD common-feature hold-out | 97.05% | 95.49% | 87.97% | 99.13% |
| UNSW-NB15 zero-tuning transfer | 58.89% | 20.64% | **16.02%** | **2.77%** |

![NSL-KDD hold-out and UNSW-NB15 transfer confusion matrices](docs/evaluation/unsw_transfer/confusion_matrix.png)

This is a **negative but useful result**: the model largely collapses to `normal` under the
newer capture environment. It shows why the NSL-KDD scores are not a production claim, and gives
a reproducible baseline for a future Zeek/SIEM feature adapter
([full transfer report](docs/evaluation/unsw_transfer/metrics.md)).

Limitations to keep in mind:

- NSL-KDD derives from simulated 1998 traffic; as the UNSW-NB15 result shows, its scores do not
  carry over to a different capture.
- The published scores cover Random Forest classification only; the fused alert, the tickets
  and the triage workflow have no published end-to-end accuracy.
- Reviewer labels are typed names, and the registry and review database are local files: these
  are prototype safeguards, not authenticated controls.
- The console images and walkthrough use a staged synthetic workspace.

To reproduce the reports and the README's demo assets (the UNSW download is checksum-verified,
and its academic-use terms are linked from [data/README.md](data/README.md)):

```bash
python -m src.evaluate                       # hold-out -> docs/evaluation/holdout/
python -m src.evaluate --use-test-set        # KDDTest+ -> docs/evaluation/cross_distribution/
python scripts/download_unsw_nb15.py
python -m src.validate_unsw                  # -> docs/evaluation/unsw_transfer/
python scripts/generate_readme_assets.py            # demo assets from docs/demo_run.json
python scripts/generate_readme_assets.py --refresh  # re-run the pipeline and update the record
```

`--refresh` needs the NSL-KDD files in `data/` and runs from the repository root. Committed
evidence keeps the runtime it was produced with; when publishing a comparison, record the Python
version, dependencies, dataset checksums, arguments and random seed.

## Quickstart

Use CPython **3.11 or 3.12**, and name the version when you create the environment: a bare
`python` may be a newer one. Linux and macOS:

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

In Windows PowerShell, create and activate the environment with the python.org `py` launcher
instead: `py -3.12 -m venv .venv`, then `.\.venv\Scripts\Activate.ps1`.

`requirements.txt` is a lock of every runtime package. To switch Python versions, build a new
`.venv` instead of running `venv` over the old one, and keep the old one until the new one works
([docs/dependencies.md](docs/dependencies.md) gives the steps, explains why, and shows how to
change a pin). Then place `KDDTrain+.txt` and `KDDTest+.txt` in `data/`: [data/README.md](data/README.md)
has the official source, reference checksums and verification procedure.

```bash
python -m src.pipeline --no-llm                        # one alert, with a template ticket
streamlit run streamlit_app.py                         # the analyst console
python -m src.streaming replay --limit 10 --delay 0.5  # a delayed replay, one event at a time
python -m src.streaming consume --bootstrap-servers HOST:PORT   # score Kafka events
python -m src.streaming publish --bootstrap-servers HOST:PORT   # rows to Kafka, no scoring
```

The command line stores its alert ticket in `state/soc_feedback.db`, the console's default
database, unless you add `--no-store`.

With Docker, the default service is the offline path with container networking disabled:

```bash
docker compose run --rm soc-assistant                    # offline pipeline, no network
docker compose --profile dashboard up --build dashboard  # console at http://localhost:8501
docker compose --profile streaming up --build            # Redpanda broker, consumer, publisher
```

[docs/container_checks.md](docs/container_checks.md) covers the local-LLM profile, volumes and
the image checks.

## Privacy and Security

- **Template tickets** make no model or threat-intelligence network calls and never initialize
  an LLM. They are the console's and streaming's default; the command line uses them with
  `--no-llm`, and otherwise asks Ollama unless `--provider` or `SOC_LLM_PROVIDER` names another.
- **Ollama** keeps the prompt on the configured server: `ollama pull mistral`, then
  `python -m src.pipeline --provider ollama`. In Docker it is the `local-llm` profile, on host
  loopback only.
- **OpenAI and Anthropic** (`--provider openai` or `--provider anthropic`) send the prompt,
  including the connection evidence, to the external API; configure their keys only where that
  is permitted for the telemetry. To use another server, set its address in `OPENAI_API_BASE` or
  `OPENAI_BASE_URL`, or in `ANTHROPIC_API_URL` or `ANTHROPIC_BASE_URL`.
- **LangSmith** gets no prompt because of a setting made for another project: tracing is
  switched off in code for every provider, and the app ignores `LANGSMITH_GATEWAY`, with which
  LangChain would send OpenAI and Anthropic prompts through LangSmith. To use that gateway on
  purpose, set its address as the provider's, and a LangSmith key as the provider's key.
- **Threat intelligence** is off for every provider. `SOC_ENABLE_THREAT_INTEL=true` allows
  AbuseIPDB (`ABUSEIPDB_API_KEY`) and NVD lookups, at most four per ticket, which can disclose
  the source IP or service. The AI then gets at most six turns per ticket, and each turn is one
  HTTP request: a failed one is not sent again, and that ticket uses the template.
- **Redirects** from an AI server or a lookup service count as failures. The app never follows
  one, which would pass the data on to an address you did not configure, so configure an AI
  server by its final address.
- **The console** has no sign-in, so `.streamlit/config.toml` makes it answer only on this
  computer. Opening it from another device takes an explicit `--server.address`, and then anyone
  who can reach that address can read every ticket and add reviews.
- **Model files** are joblib artifacts: load only ones you trust. A legacy
  `models/soc_model.joblib` works until the first promotion, which keeps a rollback snapshot.
- **Console HTML**: the helpers in `src/ui.py` escape the dynamic text they insert (source IPs,
  event IDs, SHAP feature names), and tickets are shown as Markdown. The ticket renderer and the
  response validator (`src/agent.py`) keep raw SHAP values out of tickets.

## Tests and Engineering Quality

```bash
python -m pip install -c requirements.txt -r requirements-dev.txt
python -m black --check streamlit_app.py src tests browser_tests scripts
python -m flake8 streamlit_app.py src tests browser_tests scripts
python -m pytest --cov --cov-report=term-missing --cov-fail-under=70
```

The coverage floor is a floor, not a target: raise it as coverage improves rather than lowering
it to make a run pass. A separate Playwright suite runs the real console against synthetic
datasets and isolated databases at four widths, covering Triage, JSON, replay, review saves,
interrupted operations and Model Operations; its Chromium CI job is blocking
([design, commands and limits](docs/browser_testing.md)):

```bash
python -m pip install -c requirements.txt -r requirements-browser.txt
python -m playwright install chromium
python -m pytest browser_tests --browser chromium
```

- **Dependencies**: three locks (runtime, test and browser tools), checked by
  `python -m scripts.check_environment`, and a blocking `pip-audit` gate
  (`python -m scripts.audit_dependencies`) whose exceptions are reviewed and dated, run in CI
  on Python 3.11 and 3.12 ([advisory history and update procedure](docs/dependencies.md)).
- **Container image**: built non-root, smoke-tested through Compose on synthetic data, and
  blocked on any fixable vulnerability Grype finds
  ([docs/container_checks.md](docs/container_checks.md)).
- **Published evidence**: `tests/test_metrics_regression.py` fails if a committed report's
  accuracy or macro F1 moves more than 0.02 from its published value; it does not read this
  README. `tests/test_readme_assets.py` keeps the demo assets in step with their recorded run.

## Repository Structure

```text
src/
  ingest.py, preprocess.py, train.py, explain.py   data, encoding, both detectors, SHAP
  runtime.py, pipeline.py, streaming.py            shared runtime, command line, replay/Kafka
  agent.py        template ticket renderer, optional LangGraph agent and threat-intel tools
  feedback.py, feedback_policy.py   append-only reviews; consensus and weight caps
  retrain.py, model_store.py, model_registry.py    RF update, versioned artifacts, registry
  acceptance_v2.py      offline E3 rule v2 checker (not the active gate)
  queue_health.py, triage_assessor.py   read-only queue aging; backtest-only verdicts
  console_operation.py  session-local triage and retraining requests and outcomes
  review_submission.py  retains captured reviews across reruns; no duplicate saves per submission
  ui.py, evaluate.py, validate_unsw.py  console design system; benchmark reports
streamlit_app.py  analyst console: Triage, Review queue and Model
scripts/, tests/, browser_tests/   tooling, unit tests and the Playwright console suite
docs/             diagrams, demos, evaluation reports, design records and guides
requirements*.in, requirements*.txt, Dockerfile, docker-compose.yml, .github/workflows/ci.yml
```

## Documentation and Roadmap

- [Current status and verification record](docs/project_status.md): completed work, partial
  progress and remaining gaps; the August 2026 [long-term implementation
  record](docs/LONG_TERM_IMPLEMENTATION.md), with the commands run then.
- Diagrams: [architecture](docs/soc_architecture.svg) and [model
  governance](docs/model_governance.svg). Demos: [console
  screenshots](docs/console_screenshots.md); the command-line run's [SVG version](docs/demo.svg)
  and [full ticket](docs/ticket_preview.png); the [sample hold-out
  ticket](docs/sample_ticket.md).
- Evaluation: [hold-out](docs/evaluation/holdout/metrics.md),
  [cross-distribution](docs/evaluation/cross_distribution/metrics.md), [UNSW-NB15
  transfer](docs/evaluation/unsw_transfer/metrics.md) and the historical [single-correction
  retraining example](docs/evaluation/feedback_retraining/metrics.md), which predates the
  five-correction policy and is not acceptance evidence.
- Engineering: [dependencies](docs/dependencies.md), [Docker and image
  checks](docs/container_checks.md), [engineering history](docs/engineering_history.md), the
  [evolution brief](docs/SOC_Assistant_Evolution.pdf), a 9 October 2026 snapshot that this
  README supersedes where they differ, and the [Colab
  notebook](notebooks/AI_Powered_SOC_Assistant.ipynb), which needs a Python 3.11 or 3.12
  runtime (Colab's default is now 3.13).

The [Unified SOC roadmap](docs/unified_soc_roadmap.md) places this repository as the explainable
pre-triage layer of a larger MCP and agentic SOC system, with its Kafka event contract, SHAP
evidence bundle, SQLite verdict history and versioned model artifact as the integration boundary
for SIEM/Zeek adapters, MCP tools, agentic triage and validated outcomes returning to this
retraining loop. That design work is not yet published, so the roadmap links to the versioned
integration plan instead.
