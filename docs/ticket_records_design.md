# Design: Ticket Records, Event Log and Retention

**Status:** Proposed. Only the four small fixes of Phase 0 are built. Each later phase
needs the owner's go-ahead and its own review.
**Date:** 25 December 2026
**Deciders:** repository owner; reviewed under `AGENT-PROTOCOL.md`
**Covers:** ticket traces (J4), structured application events (F2), and minimisation,
redaction, integrity and retention (F4), from
[project status](project_status.md#next-work)

## Summary

The app stores the text of every ticket, but not how that text was made. When someone
asks for an AI-written ticket and the app falls back to its own template, the only trace
is a log line that names no ticket. The app keeps no trace of threat-intelligence
lookups at all.

This design proposes:

1. **Four small fixes first** (Phase 0). Reading the code for this design turned up four
   gaps, three of them about where alert data can go. None needs the new record.
2. **A small record with each new ticket** (Phases 1 and 2): who wrote the text, why an
   AI draft was refused, and which lookups ran. It is stored with the ticket, kept as
   long as the ticket, and holds no alert data.
3. **An event log** (Phase 3): what the app did over time, as JSON lines kept for 30
   days.
4. **Retention, access and backup rules** for everything the app stores. Tickets and
   reviews are never deleted automatically.

Six of the owner's seven decisions are still open ([Decisions Needed](#decisions-needed)).

## What the App Does Today

Read from the code on `main` at `998f865`:

- **A ticket does not say who wrote it.** `generate_incident_ticket` (`src/agent.py`)
  returns only text: the template, an accepted AI draft, or the template after a
  failure. The stored ticket has no field for this. Its `model_version`, shown as
  "Model" in the review queue, is the detector's. The console's top bar names the
  provider selected now, not the one that wrote the ticket on screen.
- **It matters which it was.** The checks on an AI draft pin sections 2 and 3 to the
  template's text, and allow only read-only Splunk searches tied to the source IP. The
  summary, containment steps and escalation advice of an accepted draft are the AI's own
  words.
- **A fallback leaves one warning in the log:** the provider, a reason code, and the
  error type or predicted class. Without a ticket number, it cannot be matched to a
  ticket.
- **Lookups leave nothing.** With `SOC_ENABLE_THREAT_INTEL=true`, the AI decides which
  lookups to make and with which values. An IP address goes to AbuseIPDB, a service name
  to NVD. The outcome exists only as text handed back to the AI.
- **Nothing is ever deleted.** Each ticket keeps its source IP, raw record, evidence and
  text for as long as the database exists.
- **The stream consumer prints every ticket in full.** In a container, that output is
  the container log. [Docker's default log
  driver](https://docs.docker.com/engine/logging/drivers/json-file/) keeps it without a
  size limit, and `docker-compose.yml` sets none.

### Gaps Found

Checked on 25 December with synthetic data, a fake AI model and a stand-in server on the
same computer. No real provider, lookup service or LangSmith server was contacted.

| Gap | What was checked | Proposed fix (Phase 0) |
|---|---|---|
| **LangSmith tracing copies alert data.** If a tracing variable, such as `LANGSMITH_TRACING` or the older `LANGCHAIN_TRACING_V2`, is `true` in the app's environment, perhaps for another project, LangChain uploads every AI run. That includes Ollama runs, which the README says keep the prompt on the configured server. | With either of those two set, the stand-in server received the prompt and the source IP. With `LANGSMITH_TRACING`, no API key was needed for the upload to be sent. With no variable set, or with tracing blocked in code, it received nothing. | Run the AI inside `langsmith.tracing_context(enabled=False)`, which [overrides every such variable](https://docs.langchain.com/langsmith/trace-with-langchain). `langsmith` is already locked through LangChain; importing it means naming it in `requirements.in`. LangChain refuses to run untraced while one of its two oldest variables, `LANGCHAIN_TRACING` and `LANGCHAIN_HANDLER`, is set, so the app drops both from its own process. |
| **Nothing limits the lookups for one ticket.** `create_agent` allows 9,999 steps. | A fake AI that always asked for another lookup had made 300 when the test stopped it. With the fix, it got four and the app used its template. | At most four lookups and six requests to the AI per ticket. |
| **The console answers on every network interface** when started with the README's `streamlit run streamlit_app.py`, and it has no sign-in. Docker is not affected: Compose publishes the port on this computer only. | Read in the installed Streamlit 1.68: with no address set, it listens on `0.0.0.0`. Whether another computer gets through also depends on the firewall, which was not tested. | `address = "127.0.0.1"` in `.streamlit/config.toml`. The address in Compose's own command still wins (checked with `streamlit config show`). |
| **A repeated event shows text that was not stored.** The store keeps the first ticket for an event, but the console shows and downloads the new one under the stored ticket's number. From the template, only the time differs; an AI draft can differ throughout. | The same dataset row replayed twice in the real console: ticket #1 both times, the second text on screen, the first in the database. | Show and download the stored text. |

## Goals and Non-Goals

**Goals**

- For any ticket stored from now on, say who wrote the text and, if an AI was asked but
  the template was used, why.
- Say which lookups ran for it, and whether they asked about the ticket's own source IP.
- Make fallbacks countable by provider, model and reason.
- Add no new copy of alert data, and set a clear rule for how long each kind is kept.

**Non-goals**

- Keeping prompts, AI drafts or full model traces.
- Sign-in, permissions between users, or proof against tampering (G5 comes first).
- Filling in records for tickets that already exist.
- Token counts or cost. They could be added later as plain numbers.
- Any change to the detector, the checks on AI drafts, retraining or rule v1.

## Invariants

- **I1 Training never reads it.** Training reads reviews and raw records by named
  columns (`review_snapshot` and `feedback_examples` in `src/feedback.py`). It never
  reads the new tables, and they do not change a cohort's digest.
- **I2 The ticket comes first.** A record or event that cannot be written never blocks,
  changes or loses a ticket or a review.
- **I3 No alert data.** A record or event never holds anything listed under [Never
  Recorded](#never-recorded).
- **I4 The record describes the stored text.** It is written only when the ticket itself
  is new, so a repeated event cannot attach a second run to the first run's text.
- **I5 Closed fields only.** Every field is a number, a yes/no, a time, a listed code or
  a name that passes a strict pattern. With no free text, nothing has to be redacted
  later.
- **I6 Unknown stays unknown.** A ticket without a record reads "not recorded", never
  "template".

## The Ticket Record

### Fields

`ticket_provenance` holds one row per ticket, like `review_provenance` for reviews:

| Field | Values | Why it is kept |
|---|---|---|
| `ticket_id` | The ticket's number | Links the two |
| `outcome` | `template` (asked for), `ai` (draft accepted), `fallback` (AI asked, template used) | Who wrote the text |
| `provider` | `template`, `ollama`, `openai`, `anthropic` | Which service was asked |
| `model` | The configured model name, such as `gpt-4o` | Which model was asked |
| `model_reported` | The model name in the provider's answer | Configured names can be aliases that later point to a newer model |
| `reason` | One of the 13 reason codes `src/agent.py` logs today; `fallback` only | Why the template was used |
| `error_type` | The exception's class name; `provider_error` only | Tells a timeout from a missing key |
| `server` | `loopback` or `other` | Whether the evidence was sent to an address beyond this computer. Read from Ollama's configured address; always `other` for OpenAI and Anthropic |
| `lookups_enabled` | Yes or no | Tells "none made" from "not allowed" |
| `duration_ms` | Length of the AI run | Shows a slow provider |
| `writer_version` | A whole number | Raised when a field, a reason code or a check changes, so counts made under different rules are not mixed |

For a template ticket, only `ticket_id`, `outcome`, `provider` and `writer_version` are
filled in.

`ticket_lookups` holds one row per lookup:

| Field | Values |
|---|---|
| `ticket_id`, `position` | The ticket's number and the lookup's place in the run |
| `lookup` | `ip_reputation` or `cve` |
| `result` | `found`, `none_found`, `not_configured`, `invalid_input`, `unavailable`, `invalid_response` |
| `own_address` | For an IP lookup with a valid address, whether it was the ticket's own source IP; otherwise empty |

- A request left the app for `found`, `none_found`, `unavailable` and
  `invalid_response`. For `unavailable`, it may not have arrived.
- A ticket has at most four lookup rows. A lookup over the limit is refused before it
  runs, so it sends nothing and gets no row.
- `server` and `provider` describe how the app was configured. They are not proof of
  where the data went: a base-address variable can point any provider at another server.
  In Compose, Ollama runs in its own container, so it reads `other`.
- `model`, `model_reported` and `error_type` come from settings, a provider and a
  library. Each must be at most 100 letters, digits or `. _ : / @ -`; anything else, or
  an unknown provider, is stored as `unrecognised`. `model_reported` is the only field
  another server fills in, so it is shown as plain text and nothing depends on it.

### Never Recorded

- The prompt, and AI drafts. An accepted draft is the ticket itself. A refused one
  failed a safety check and can hold the evidence, invented claims or an unsafe query.
- The value a lookup asked about, and its answer.
- Any IP address, connection record, feature value or SHAP value.
- Analyst names and notes.
- API keys and server addresses. The only settings kept are the model name, whether
  lookups were allowed, and whether the AI server was at this computer's own address.
- Exception messages and tracebacks. A failed lookup's message contains the address it
  asked about (tested).

### Writing It

1. **One new function** in `src/agent.py` returns the text together with its record.
   `generate_incident_ticket` keeps its arguments and still returns only the text.
2. **Lookups note their own result.** `build_agent` gives the AI wrapped versions that
   add the name and result code to a list belonging to that run. The run's messages are
   not enough: when a provider fails half way, they are lost (tested). LangGraph can run
   several lookups at once, so the list needs a lock.
3. **`ConnectionAnalysis` gains one optional field,** so existing callers keep working.
   The console, the command line and the stream consumer all get tickets through it.
4. **`FeedbackStore.log_analysis` writes everything in one transaction:** the ticket,
   then the record and its lookups inside a savepoint, and only if the ticket is new. If
   the record fails, it is dropped whole, the ticket stays, and one warning is logged.
   This order was tried on a throwaway database.
5. **Existing databases need no migration.** The tables are created if missing, as
   `review_provenance` was. Older versions of the app ignore them.

### Showing It

- **Command line (Phase 1):** `python -m src.feedback origins` counts tickets by
  provider, model, outcome and reason.
- **Console (Phase 2):** one line under the ticket, in Triage and in the review queue:
  - "Written by the template"
  - "Written by AI: anthropic, claude-sonnet-4-5. Lookups: IP reputation (found)"
  - "Template used. The AI draft failed a check: unsafe query"
  - "Not recorded"
- **Download (Phase 2):** the file ends with the same line, because the file is what
  gets shared. The stored text does not change.

A reviewer who sees "Written by AI" may check the wording more carefully. That is the
purpose. The line is not a verdict on the alert, which the
[triage design](triage_assessment_design.md) keeps away from reviewers: the
classification and evidence sections are the same whoever wrote the ticket.

### Where to Store It

| Option | For | Against |
|---|---|---|
| A. More columns on `tickets` | Simplest to read | Changes an existing table; a list of lookups does not fit in columns |
| **B. Two tables in the feedback database (recommended)** | Same transaction and same backup as the ticket; deleted with it; follows `review_provenance` | More data beside the training reviews, so I1 needs its own test |
| C. A separate database | Can be deleted on its own | A crash can leave a ticket without its record. Ticket numbers restart when a database is reset, so it needs a store identity |
| D. Log lines only | No new tables | The console cannot show them, and counting means parsing logs |
| E. A tracing service | Full detail and a ready-made interface | Built to keep prompts and answers, the opposite of I3 |

## The Event Log

A separate, later step. It covers what leaves no ticket: failures, repeated events,
reviews that could not be saved, and retraining. It would be on by default, with a
setting to turn it off. `state/` is already ignored by Git and Docker.

Each line is one JSON object with `schema`, `at` (UTC), `event`, `run_id` (random,
shared by the events of one action) and `component` (`console`, `cli` or `stream`),
plus:

| Event | Fields |
|---|---|
| `scoring_finished` | Connections processed, alerts, `duration_ms`. One per request, replay or consumer run, not one per connection |
| `ticket_written` | `ticket_id`; whether it was stored, a repeat or not stored; `outcome`, `provider`, `model`, `reason`, `error_type`, number of lookups, `duration_ms` |
| `triage_failed` | The stage and `error_type`, as the console logs today |
| `review_saved`, `review_failed` | `ticket_id`, and the review's number and disposition, or `error_type` |
| `retraining_finished` | Result, reason code, candidate ID, `duration_ms` |
| `model_changed` | Promoted or rolled back, or the reason it was refused; candidate ID |

- **I3 and I5 apply.** Each event is a fixed type with fixed fields, not a free-form log
  call.
- **It does not pass through Python's root logger.** At DEBUG level, the HTTP library
  logs a lookup's full address, including the IP it asked about (tested).
- **Retraining is logged by `src/model_registry.py` and the console.** `src/retrain.py`
  is part of E3's fixed recipe and must not change, so running it directly stays
  unlogged.

| Where to write it | For | Against |
|---|---|---|
| **One file per process per day in `state/events/` (recommended)** | No two processes share a file; deletion is removing old files; log tools such as Splunk can read it as it is | Several files to read |
| One rotating file | A single file | On Windows, it cannot rotate while another process has it open: 17 of 20 test lines were lost |
| Standard error only | Nothing to manage; suits containers | A local run keeps nothing |

File names carry a random suffix rather than a process number, because two containers
sharing the `soc-state` volume can have the same process number.

## Retention, Access and Backup

### How Long Data Is Kept

| Data | Kept for | Why |
|---|---|---|
| Ticket record and lookups | As long as the ticket; deleted with it | They explain the ticket, and say less than the ticket beside them |
| Event log | 30 days. Older files are deleted when the app starts, and only files whose names the app itself would write | Long enough to see a trend |
| Refused AI drafts | Never kept | See [Never Recorded](#never-recorded) |
| Tickets and reviews | Until the owner deletes them, as today | Reviewed tickets are the training data and the evidence behind promoted models. An unreviewed ticket is an alert nobody has looked at. Neither should disappear silently |
| Container logs | Three files of 10 MB for each service (Phase 3) | They hold whole tickets and have no limit today |

If deleting tickets is ever added, it should be a command with a preview, never
automatic. It must also clear the freed space: in the installed SQLite, deleted content
stays in the file until it is overwritten (`secure_delete` is off).

### Who Can Read It

There is no sign-in. Anyone who can open the console or the `state` folder can read
every ticket, record and review, and can add reviews. So:

- a record or event must never be more sensitive than the ticket beside it (I3);
- the console should answer only to this computer unless someone chooses otherwise
  (Phase 0);
- several real users need sign-in first (G5).

### Integrity

"Append-only" is a rule in the app's code, not a property of the file. Someone who can
write the database file can change history without leaving a trace. A gap in ticket
numbers proves nothing, because a repeated event also uses up a number (tested).
Chaining records with hashes would help only if the latest hash were kept where that
person could not write. This design does not propose it, and makes no claim of
tamper-proofing.

### Backup

[Copying a database file during a write](https://www.sqlite.org/howtocorrupt.html) can
give a damaged copy. Phase 4 proposes `python -m src.feedback backup <file>`, which uses
SQLite's own backup function and then checks the copy. Until then, stop the app and copy
the whole `state` folder.

## Testing

- **Origin:** each outcome and each of the 13 reasons gives the right record; the
  returned text is the same as today's.
- **Lookups:** every result code; the limit of four; lookups made before a provider
  failure are kept; the ticket's own address against another one.
- **Privacy:** known marker values placed in the source IP, features, prompt, draft,
  lookup answers, exception messages, notes and server address never appear in a record
  or event.
- **Storage:** a repeated event keeps the first record; a record that fails leaves the
  ticket and one warning; an existing database opens and its tickets read "not
  recorded"; deleting a ticket deletes its record.
- **Training:** `review_snapshot`, `feedback_examples` and the cohort digest are
  identical with and without records.
- **Phase 0:** no upload with any tracing variable set; the lookup and AI-request limits;
  the console's address in a local run and in Compose; the stored text shown for a
  repeated event.
- **Event log:** two processes at once; a change of date; a folder that cannot be
  written; deletion touches only its own files.

## Rollout

Each phase is its own branch and review.

0. **Four small fixes.** No new data. Built on 25 December on `claude/alert-data-gaps`.
1. **Recording,** with the command-line counts. Nothing changes on screen.
2. **Showing it** in the console and the download. This changes Triage and the review
   queue, so it should land before the Figma redraw starts or wait until it ends. The
   README and reference screenshots that show a ticket have to be retaken.
3. **The event log,** and the size limit on container logs.
4. **The backup command.**

## Decisions Needed

- **D1 The Phase 0 fixes.** Decided on 25 December: all four. Two have a cost: this app
  can no longer be traced with LangSmith without a code change, and opening the console
  from another device needs an explicit `--server.address`.
- **D2 The fields.** Recommended: as listed, including the model name the provider
  reports.
- **D3 Refused AI drafts.** Recommended: never kept. The cost is that a refusal can be
  counted but not read afterwards.
- **D4 Storage.** Recommended: option B, two tables in the feedback database.
- **D5 Retention.** Recommended: records as long as their ticket, the event log for 30
  days, and no automatic deletion of tickets or reviews.
- **D6 Showing it in the console, and when.** Recommended: yes, before the Figma redraw
  starts.
- **D7 The event log.** Recommended: yes, but after Phases 1 and 2. They answer the main
  question without it.
