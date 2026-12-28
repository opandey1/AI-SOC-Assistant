# Design: Ticket Records, Event Log and Retention

**Status:** Revised after two reviews. The [decisions](#decisions) are made, but only the
four small fixes of Phase 0 are built. Each later phase needs the owner's go-ahead and its
own review.
**Date:** 25 December 2026, revised 26 and 27 December 2026
**Deciders:** repository owner; reviewed under `AGENT-PROTOCOL.md`
**Covers:** ticket traces (J4), structured application events (F2), and minimisation,
redaction, integrity and retention (F4), from
[project status](project_status.md#next-work)
**Scope:** a local demonstration on public NSL-KDD records with made-up source addresses.
Real alert data would first need sign-in (G5) and a time limit on tickets.

## Summary

The app stores the text of every ticket, but not how that text was made. When someone
asks for an AI-written ticket and the app falls back to its own template, the only trace
is a log line that names no ticket. The app keeps no trace of threat-intelligence
lookups at all.

This design has five parts:

1. **Four small fixes** (Phase 0, built). Reading the code for this design turned up four
   gaps, three of them about where alert data can go. None needs the new record.
2. **A small record for each new ticket** (Phase 1): who wrote the text, why an AI draft
   was not used, and which lookups were tried. It holds codes from fixed lists, no free
   text and no alert data, and is kept as long as the ticket. The ticket is always saved
   first, so a record that fails cannot cost a ticket.
3. **A separate audit view** (Phase 2), still to be designed. The screens where analysts
   decide do not show the record.
4. **An event log** (Phase 3): what the app did over time, as JSON lines kept for 30
   days. It is off unless switched on.
5. **Retention, access and backup rules** for everything the app stores. Tickets and
   reviews are never deleted automatically; the owner checks them on a schedule.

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

| Gap | What was checked | Fix (Phase 0) |
|---|---|---|
| **LangSmith tracing copies alert data.** If a tracing variable, such as `LANGSMITH_TRACING` or the older `LANGCHAIN_TRACING_V2`, is `true` in the app's environment, perhaps for another project, LangChain uploads every AI run. That includes Ollama runs, which the README says keep the prompt on the configured server. | With either of those two set, the stand-in server received the prompt and the source IP. With `LANGSMITH_TRACING`, no API key was needed for the upload to be sent. With no variable set, or with tracing blocked in code, it received nothing. | The AI runs inside `langsmith.tracing_context(enabled=False)`, which [overrides every such variable](https://docs.langchain.com/langsmith/trace-with-langchain). `langsmith` was already locked through LangChain; importing it means naming it in `requirements.in`. LangChain refuses to run untraced while one of its two oldest variables, `LANGCHAIN_TRACING` and `LANGCHAIN_HANDLER`, is set, so the commands drop both as they start, and the console at the top of its script. A program that imports the ticket code keeps its environment, and gets the template until it unsets them. |
| **Nothing limits the lookups for one ticket.** `create_agent` allows 9,999 steps. | A fake AI that always asked for another lookup had made 300 when the test stopped it. With the fix, it got four and the app used its template. With a redirect on every turn, the real clients of all three providers had sent twelve requests for six turns; now the first redirect ends the run. | At most four lookups per ticket, and six turns for the AI. The limit counts turns, so each turn must be one request. OpenAI's and Anthropic's clients would send a failed request up to twice more; that is off while lookups are on. All three would follow a redirect; that is always off. It is off for lookups too, where a redirect had passed the source IP and AbuseIPDB's key to the new address. |
| **The console answers on every network interface** when started with the README's `streamlit run streamlit_app.py`, and it has no sign-in. Docker is not affected: Compose publishes the port on this computer only. | Read in the installed Streamlit 1.68: with no address set, it listens on `0.0.0.0`. Whether another computer gets through also depends on the firewall, which was not tested. | `address = "127.0.0.1"` in `.streamlit/config.toml`. The address in Compose's own command still wins (checked with `streamlit config show`). |
| **A repeated event shows text that was not stored.** The store keeps the first ticket for an event, but the console shows and downloads the new one under the stored ticket's number. From the template, only the time differs; an AI draft can differ throughout. | The same dataset row replayed twice in the real console: ticket #1 both times, the second text on screen, the first in the database. | The console and the stream command show the stored text and say so. |

## Goals and Non-Goals

**Goals**

- For tickets stored from now on, say who wrote the text and, if an AI was chosen but the
  template was used, why.
- Say which lookups were tried, and whether they asked about the ticket's own source IP.
- Make fallbacks countable by provider, model and reason, and count the tickets for which
  the app asked no AI apart from them.
- Add no new copy of alert data, and set a clear rule for how long each kind is kept.

**Non-goals**

- Keeping prompts, refused AI drafts or full model traces.
- [Proving where data went](#what-a-record-does-not-prove).
- Sign-in, permissions between users, or proof against tampering (G5 comes first).
- Filling in records for tickets that already exist.
- Token counts or cost. They could be added later as plain numbers.
- Any change to the detector, the checks on AI drafts, retraining or rule v1.

## Invariants

- **I1 Training never reads it.** Training reads reviews and raw records by named
  columns (`review_snapshot` and `feedback_examples` in `src/feedback.py`). It never
  reads the new tables, and they do not change a cohort's digest. What analysts are
  shown can still change training, so [they are not shown it](#showing-it).
- **I2 The ticket comes first.** It is saved on its own, before its record is written. A
  record or event that fails never changes, hides or loses a ticket or a review, and
  nothing is reported as saved before it is.
- **I3 No alert data.** A record or event never holds anything listed under [Never
  Recorded](#never-recorded). It is not anonymous: its ticket number leads to the ticket.
- **I4 The record describes the stored text.** Only the run that stored the ticket
  writes one. When an event repeats, the new run's details are dropped with its text.
- **I5 Listed codes only.** Every value is a code listed in this document, a yes/no, a
  count, a time set by the app, or an ID the app itself gave out. Text from a setting, a
  provider, a library or a person is never copied, however harmless it looks: a model
  name can be set to an IP address. Whatever is not on a list becomes `unknown`, or the
  record is not written. This is [checked at every write](#checking-every-value).
- **I6 Unknown stays unknown.** A ticket without a record reads "not recorded", never
  "template".

## The Ticket Record

### Fields

`ticket_provenance` holds at most one row per ticket, like `review_provenance` for
reviews:

| Field | Values | Why it is kept |
|---|---|---|
| `ticket_id` | The number the database gave the ticket | Links the two |
| `outcome` | `template`, `not_asked`, `fallback` or `ai`; see the next table | Who wrote the text, and whether an AI was asked |
| `provider` | `template`, `ollama`, `openai`, `anthropic`, `unknown` | Which one was chosen |
| `model` | `mistral`, `gpt-4o`, `claude-sonnet-4-5`, `unknown` | Which model was asked |
| `reason` | A reason code | Why the template was used although an AI was chosen |
| `failure` | A failure code | Tells a timeout from a missing key |
| `configured_server` | `this_computer` or `other` | Where the settings pointed. Read from Ollama's address; always `other` for OpenAI and Anthropic |
| `lookups_allowed` | Yes or no | Tells "none tried" from "not allowed" |
| `writer_version` | A whole number | Raised when a field, a code or a check changes, so counts made under different rules are not mixed |

The outcome decides which fields are filled in, besides `ticket_id`, `outcome`, `provider`
and `writer_version`, which always are:

| Outcome | What happened | Also filled in |
|---|---|---|
| `template` | The template was chosen | Nothing |
| `not_asked` | An AI was chosen, but the app did not ask it for this ticket and used the template | `reason` |
| `fallback` | The app asked the AI, got no draft it could accept, and used the template | `model`, `reason`, `configured_server`, `lookups_allowed`, and `failure` if the reason is `provider_error` |
| `ai` | The app asked the AI and accepted its draft | `model`, `configured_server`, `lookups_allowed` |

- **Asked** means that the app started a run with the provider. That is no proof of a
  request: without an API key, the run ends before anything is sent (`no_key`).
- **`not_asked` is the app's own decision,** not a failure of the provider named beside it.
  There was no run, so there is no model, no failure and no lookup, and it never counts as
  a request to that provider.

`ticket_lookups` holds one row for each lookup tried, at most four per ticket. A lookup
over the limit is refused before it runs, so it gets no row.

| Field | Values |
|---|---|
| `ticket_id`, `position` | The ticket's number, and the lookup's place in the run, 1 to 4 |
| `lookup` | `ip_reputation` or `cve` |
| `result` | A lookup result |
| `own_address` | For an IP lookup with a valid address, whether it was the ticket's own source IP; otherwise empty |

The ticket's number is the primary key of `ticket_provenance`, which refers to `tickets`.
`ticket_lookups` refers to `ticket_provenance`. Deleting a ticket deletes both
(`ON DELETE CASCADE`).

### Codes

**Reason.** These are the codes `src/agent.py` logs today:

- **For `fallback`,** twelve say which check the AI's draft failed: `not_a_string`, `empty`,
  `oversized`, `missing_section`, `preamble_before_first_section`, `sections_out_of_order`,
  `duplicate_section`, `unsafe_spl`, `section_2_body_mismatch`, `section_3_body_mismatch`,
  `raw_shap_reference` and `raw_shap_value_leak`. One, `provider_error`, says that there
  was no draft.
- **For `not_asked`,** there is one: `no_source_address`. Every search in a ticket needs the
  source address, so for an alert without one the app does not ask.

**Failure,** for `provider_error`:

| Code | When |
|---|---|
| `no_key` | The provider's API key is not set |
| `key_refused` | The answer was 401 or 403 |
| `rate_limited` | The answer was 429 |
| `request_refused` | Any other 4xx answer, such as for a model the provider does not have |
| `server_error` | A 5xx answer |
| `redirected` | A 3xx answer; the app follows no redirect |
| `bad_answer` | The app could not read the answer |
| `timed_out` | No answer came in time |
| `no_connection` | The connection failed or broke off |
| `call_limit` | The AI still wanted to go on after its last allowed turn |
| `not_installed` | The provider's package is missing |
| `unknown` | Anything else |

Each code was tried on real errors from the providers' client libraries and LangChain,
with a stand-in server. A missing key needs its own check: Anthropic's client reports one
as a failed connection, without sending anything. An answer need not be the provider's: for
one that did not exist, a proxy's 403 looked like a refused key (tested).

**Lookup result:**

| Code | What happened | Was a response received? |
|---|---|---|
| `answered` | A usable answer | Yes |
| `error_status` | An HTTP status other than 200, such as 429 or a redirect | Yes |
| `bad_answer` | An answer the app could not read | Yes |
| `no_answer` | No connection, a broken one, or a timeout | No, or only part of one |
| `no_key` | The service's API key is not set | No, and nothing was sent |
| `bad_input` | Not a valid address or service name | No, and nothing was sent |
| `unknown` | Any other error | Not known |

A response does not show that the service received the query: a proxy or a firewall can
answer in its place. In a test over plain HTTP with a service that did not exist, the app
took a proxy's 502 for the service's error, and its empty JSON answer for "no recent CVEs".

**Model.** The three names are the app's defaults. A configured name counts only if it is
exactly one of them for that provider. Listing another model is a change to the code.

### Checking Every Value

The lists will be types in the code. Python does not enforce types when it runs, so that
is not enough. Only two functions write, one the tables and one the event log, and both
check every value each time. The warning about a missing record goes through the same
checks.

- **A code** must be on its list. What is written is the list's own text, never the
  caller's. A code that is not listed becomes `unknown` if its list has that value. A reason
  must be one of those listed for the ticket's outcome. The names of events and components
  are codes too.
- **A yes/no or a count** must really be one, and within its limits: a position from 1 to
  4, at most four lookups, a duration of at most one day.
- **An ID** is accepted only inside the type its store returns after a commit, and only
  the store creates that type. `StoredTicket` is one today; reviews, candidates and model
  changes need one too. A bare string or number is refused, because its form proves
  nothing: an API key of 32 hexadecimal digits looks like a candidate ID, and an IP
  address can be written as a whole number.
- **A time or a `run_id`** is made by the event log's own code, never passed in as text.
- **Anything else** means no record, or no event.
- **A refused value is never turned into text.** It appears in no row, event, warning or
  error message. The warning gives a code instead.

This was tried on a throwaway version of both writers. Twelve values that must not get
through were put in each of its fields and passed as each ID. None got through.

The database itself checks what will not change: `outcome`, the yes/no values, the
positions, and that each outcome fills in its own fields and no others (tested). It does
not repeat the longer lists, because every new code would then mean changing the table in
each existing database. SQLite can change a check only from version 3.53 on (tested); with
an older one, the table has to be rebuilt. That lookups belong to an AI run is left to the
function that writes both tables.

### What a Record Does Not Prove

- **Where data went.** `provider`, `model` and `configured_server` repeat the settings. A
  base-address variable or a proxy can send a request elsewhere. `LANGSMITH_GATEWAY` and a
  redirect cannot, because the app ignores the one and does not follow the other. In
  Compose, Ollama runs in its own container, so `configured_server` reads `other`.
- **That anything was sent, or arrived.** After `timed_out`, `no_connection` or a lookup's
  `no_answer`, the data may or may not have left. The lookup library raises the same
  error for "never connected" and "cut off after the query arrived" (tested). After a
  response, something answered, but perhaps not the provider or the service.
- **How many requests were made.** For `template` and `not_asked`, none. For the others, the
  record does not count them, but what the app allows is fixed. With lookups on, the AI has
  at most six turns, and each is one HTTP request, because its client neither sends a failed
  one again nor follows a redirect. With lookups off, it has one turn, for which OpenAI's
  and Anthropic's clients may send up to three requests. A proxy or gateway may repeat a
  request without the app seeing it.

### Never Recorded

- The prompt, and AI drafts. An accepted draft is the ticket itself. A refused one
  failed a safety check and can hold the evidence, invented claims or an unsafe query.
- The value a lookup asked about, and its answer, including whether it found anything.
- Any IP address, connection record, feature value or SHAP value.
- Analyst names and notes.
- API keys, server addresses, and settings as they were typed.
- The model name a provider reports. It is text from another server, and no pattern can
  tell a model name from an address or a key.
- The class names, messages and tracebacks of errors. A failed lookup's message contains
  the address it asked about (tested).

### Writing It

1. **One new function** in `src/agent.py` returns the text together with its record.
   `generate_incident_ticket` keeps its arguments and still returns only the text.
2. **Lookups note their own result.** `build_agent` gives the AI wrapped versions that
   add the name and result code to a list belonging to that run. The run's messages are
   not enough: when a provider fails half way, they are lost (tested). LangGraph can run
   several lookups at once, so the list needs a lock.
3. **`ConnectionAnalysis` gains one optional field,** so existing callers keep working.
   The console, the command line and the stream consumer all get tickets through it.
4. **`FeedbackStore.log_analysis` saves the ticket first,** in a transaction of its own,
   exactly as today.
5. **Then the record, if the ticket is new,** in a second transaction. It creates the two
   tables if they are missing, adds the record and its lookups, and commits all of it or
   nothing. It has to start with its own `BEGIN IMMEDIATE`: Python opens no transaction
   before `CREATE TABLE`, so without it the new tables would outlive a failure (tested).
   It waits at most one second for a locked database.
6. **Then the event, if the log is on,** whether or not there is a record.

| What goes wrong | What is left |
|---|---|
| The ticket cannot be saved | The error is raised as today. No ticket, no record and no "saved" event |
| The record cannot be built, written or committed, or its tables cannot be made | The ticket, with the same text, and no record. One warning gives the ticket's number and one of the `failure` codes used [outside the AI](#the-event-log). The event says that the record is missing |
| The app is stopped between the two | The ticket, and no record, warning or event |

A missing record is never added later: what happened in that run is gone, and a repeat of
the event is a different run.

This was tried on throwaway databases with a refused value, a full disk, a database locked
by another program, and a process killed between the two steps. The ticket was kept every
time. One transaction for both would not do that: a savepoint protects the ticket from a
refused value, but when the disk is full SQLite undoes the whole transaction, ticket
included (tested).

Existing databases need no migration, and older versions of the app ignore the new tables
(tested).

### Reading It

- **By the stored ticket's number,** from the database that holds the ticket. The details
  of a run that stored nothing are never shown or attached to a ticket.
- **"Not recorded"** if there is no row, or no table: an older ticket, or one whose
  record failed. A repeat of the event does not change that.
- **In a query of its own,** so a record that cannot be read never hides a ticket.
- **A code this version does not know** reads `unknown`.
- **Two programs given the same event at once** still leave one record, by the one that
  stored the ticket. In a trial, three processes raced for the same 60 events. Each of the
  60 tickets had one record, and it named the author of the stored text.

### Showing It

- **On the command line** (Phase 1): `python -m src.feedback origins` counts tickets by
  provider, model, outcome and reason, including those not recorded. A provider's runs are
  its `ai` and `fallback` tickets; `not_asked` has a count of its own. `--ticket 12` prints
  the record of one ticket.
- **Not where analysts decide.** Triage, the review queue and the downloaded ticket stay
  as they are. "Written by AI" could make a reviewer decide differently. Reviews are
  training data, so the label would change training although training never reads the
  record. That holds for a second reviewer as much as for the first.
- **In an audit view** (Phase 2), for checking how tickets were written, apart from
  reviewing them. It gets its own design and review before it is built or drawn in Figma.
- **This is not blinding.** There is no sign-in, so a reviewer can run the command or open
  the audit view first, and an AI's wording may give it away.

### Where to Store It

| Option | For | Against |
|---|---|---|
| A. More columns on `tickets` | Simplest to read | Changes an existing table; a list of lookups does not fit in columns |
| **B. Two tables in the feedback database (chosen)** | Same file and same backup as the ticket; deleted with it; follows `review_provenance` | More data beside the training reviews, so I1 needs its own test |
| C. A separate database | Can be deleted on its own | Not deleted with its ticket. Ticket numbers restart when a database is reset, so it needs a store identity |
| D. Log lines only | No new tables | Finding one ticket's record means searching logs, and only for 30 days |
| E. A tracing service | Full detail and a ready-made interface | Built to keep prompts and answers, the opposite of I3 |

## The Event Log

A separate, later step. It covers what leaves no ticket: failures, repeated events,
reviews that could not be saved, and retraining. It is off unless `SOC_EVENT_LOG=true`,
and it is not offered until tests show that its fields are checked, that old files go on
time, and that a log that cannot be written stops nothing. `state/` is already ignored by
Git and Docker.

Each line is one JSON object with `schema`, `at` (UTC), `event`, `run_id` (random,
shared by the events of one action) and `component` (`console`, `cli` or `stream`),
plus:

| Event | Fields |
|---|---|
| `scoring_finished` | `connections`, `alerts`, `duration_ms`. One per request or replay, not one per connection. A stream consumer writes one at each day change and when it stops |
| `ticket_stored` | `ticket_id` and `record`. Only if `record` is `saved`: `outcome`, `provider`, and the record's `model`, `reason` and `failure` if it has them. Only for `ai` and `fallback`: `lookups` (how many) and `duration_ms` of the AI run |
| `ticket_repeated` | `ticket_id` of the stored ticket, and nothing about the new run |
| `triage_failed` | `stage`, `failure` |
| `review_stored` | `ticket_id`, `review_id`, `disposition` |
| `review_failed` | `failure` |
| `retraining_finished` | `result`; `reason` if it failed; `candidate_id` if one was saved; `duration_ms` |
| `model_changed` | `action`, `target_id`: the model it made active, or `null` if a rollback left none |
| `model_change_refused` | `action`, `reason` |

| Code | Values |
|---|---|
| `record` | `saved`, or `missing` if the ticket was stored without one |
| `stage` | `input`, `runtime`, `inference`, `storage`, as the console logs today |
| `failure`, outside the AI | `bad_value`, `file`, `database`, `unknown` |
| `disposition` | `confirmed_attack`, `false_positive`, `needs_investigation` |
| `result` | `passed` or `rejected` by the evaluation check, `failed` |
| `action` | `promote`, `rollback` |
| `reason`, for retraining and model changes | `registry_not_initialized`, `reviews_changed`, `dataset_changed`, `active_model_changed`, `stale_selection`, `stale_candidate_reference`, `unknown` |

- **I3 and I5 apply.** Each event is a fixed type with fixed fields, not a free-form log
  call, and [every value is checked](#checking-every-value).
- **Only what has happened.** An event is written after the change it reports is
  committed.
- **A missing record is not guessed at.** `ticket_stored` then gives only the ticket's
  number and `missing`. It does not say who wrote the text, and never says `template`.
- **An ID comes from the store that gave it out,** never from what was typed. Ticket and
  review numbers are the ones the database returned. Candidate IDs, which are random, are
  read from the registry's own record. A failed action has no ID: what failed may be a
  mistyped one.
- **A model change reports what that action committed:** the new model in its own row of
  the registry's `actions` table. `promote` and `rollback` return something else, the state
  they read after the commit, which can already be another program's change (tested). A
  rollback leaves no active model if there was none before the first promotion.
- **A line that cannot be written stops nothing.** The error is caught, reported once per
  process in the normal log, and that event is lost.
- **It does not pass through Python's root logger.** At DEBUG level, the HTTP library
  logs a lookup's full address, including the IP it asked about (tested).
- **Retraining is logged by `src/model_registry.py` and the console.** `src/retrain.py`
  is part of E3's fixed recipe and must not change, so running it directly stays
  unlogged.

### Files

| Where to write it | For | Against |
|---|---|---|
| **One file per process per UTC day in `state/events/` (chosen)** | No two processes share a file; deletion is removing old files; log tools such as Splunk can read it as it is | Several files to read |
| One rotating file | A single file | On Windows, it cannot rotate while another process has it open: 17 of 20 test lines were lost |
| Standard error only | Nothing to manage; suits containers | A local run keeps nothing |

- **Names** carry a random suffix rather than a process number, because two containers
  sharing the `soc-state` volume can have the same process number.
- **Each line** opens the file, adds to it and closes it, so the app holds no file open.
  A process only ever writes today's file.
- **Old files go** when the app starts, even if the log has been switched off since, and
  when the UTC date changes under a running process. The stream consumer notices within
  about a second, even with no events. A console notices at its next event.
- **An event is kept for 30 to 31 days,** because a file is deleted 31 days after the day
  it covers. While the app is off, or a console sits unused, nothing is deleted; the next
  start or event does it.
- **Only its own files.** The app deletes only names it would write itself. If another
  program has one open, Windows refuses to delete it (tested), and the app tries again at
  the next day change or start.

These rules were tried with a made-up clock, including a consumer that got no events for a
month.

## Retention, Access and Backup

### How Long Data Is Kept

| Data | Kept for | Why |
|---|---|---|
| Ticket record and lookups | As long as the ticket; deleted with it | They explain the ticket, and say less than the ticket beside them |
| Event log | 30 to 31 days | Long enough to see a trend |
| Refused AI drafts | Never kept | See [Never Recorded](#never-recorded) |
| Tickets and reviews | Until the owner deletes them, as today | Reviewed tickets are the training data and the evidence behind promoted models. An unreviewed ticket is an alert nobody has looked at. Neither should disappear silently |
| Backups and downloaded tickets | Until the owner deletes them | The app does not know where they are |
| Container logs | Three files of 10 MB for each service (Phase 4) | They hold whole tickets and have no limit today |

Keeping raw records with no time limit suits this demonstration only. So that it stays a
choice, the owner goes through tickets, reviews, backups and downloads on a schedule and
deletes what is no longer needed. Proposed: every three months, first on 1 April 2027.

### Deleting a Ticket

There is no command for this today. If one is added, it must show what would go, ask
first, and do steps 2 and 3 itself. Until then:

1. **Stop the app,** and anything else that has the database open.
2. **Delete the ticket with `PRAGMA foreign_keys = ON`.** Its reviews, record and lookups
   go with it. SQLite leaves that setting off, and then they stay behind (tested).
3. **Run `VACUUM`, then `PRAGMA wal_checkpoint(TRUNCATE)`.** Until both are done, the
   deleted text is still in the database file or in the `-wal` file beside it (tested).
4. **Look for copies:** backups, which hold everything the database held that day,
   downloaded tickets and container logs.

Deleting a reviewed ticket also changes the training data. A candidate trained on it can
no longer be promoted, and its report in `models/registry/` still holds the ticket's
number and its reviewers' names.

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

- **Origin:** every outcome, reason and failure gives the right record, and an error that
  is not listed gives `unknown`. The returned text is the same as today's.
- **No AI asked:** an alert without a source address gives `not_asked` with its reason. No
  client is made, and the record, its event and the counts show no model, failure, lookup
  or run.
- **Lookups:** every result code; the limit of four; lookups made before a provider
  failure are kept; the ticket's own address against another one.
- **Privacy:** markers that look like valid values (`192.0.2.1`, `2001:db8::1`,
  `user@example.test`, a made-up key) go in wherever outside text can enter: the provider,
  model and server settings; the prompt, draft and lookup answers; the model name a
  provider reports; error names and messages; analyst names and notes; and IDs typed on
  the command line. The same markers, and an IP address written as a number, also go
  straight to both writers and the warning, in every field and as every ID. None may
  appear in a record, an event, a warning or an error message.
- **Failures:** each row of the table in [Writing It](#writing-it) leaves the ticket and
  its text as described, and reports nothing as saved that was not. A failure right after
  the tables are made leaves no table behind.
- **Repeats:** the same event run twice with different authors keeps the first text and
  record. A ticket from before the change, or one whose record failed, stays "not
  recorded". Two processes given the same event leave one ticket and one record.
- **Storage:** an existing database opens; deleting a ticket deletes its record and
  lookups.
- **Training:** `review_snapshot`, `feedback_examples` and the cohort digest are
  identical with and without records.
- **Review screens:** Triage, the review queue and the download are the same with and
  without records.
- **Phase 0:** no upload with any tracing variable set, and an importing program's
  environment left alone; the lookup and AI-request limits, also when a request fails or
  is redirected, counted where the requests arrive; the console's address in a local run
  and in Compose; the stored text shown and named for a repeated event.
- **Event log:** off by default; a ticket whose record failed; a rollback that leaves no
  active model; another program's change right after a promotion; two processes at once; a
  day change in a running process, also with no events; deletion touches only its own files
  and copes with one in use; a folder that cannot be written and a full disk stop nothing.

## Rollout

Each phase is its own branch and review.

0. **Four small fixes.** No new data. Built from 25 to 27 December on
   `claude/alert-data-gaps`.
1. **Recording,** with the command-line counts. Nothing changes on screen.
2. **The audit view.** Its own design and review come first, before anything is drawn in
   Figma.
3. **The event log,** off by default.
4. **The backup command,** and the size limit on container logs.

## Decisions

The owner decided D1 on 25 December 2026, and D2 to D7 on 26 December after the review.

- **D1 The Phase 0 fixes.** All four. They have costs: this app can no longer be traced
  with LangSmith without a code change; opening the console from another device needs an
  explicit `--server.address`; and with lookups on, one failed AI request is enough to get
  the template. Since 27 December, an AI server must also be configured by its final
  address, because a redirect counts as a failure.
- **D2 The fields.** Only the coded ones above. The app matches models and failures to its
  own lists and keeps no name a provider reports. The cost: a model that is not listed
  reads `unknown`, and a provider that points a name at a newer model goes unnoticed.
- **D3 Refused AI drafts.** Never kept. The reason codes count them, and made-up examples
  stand in for them in tests. The cost: a refusal can be counted but not read afterwards.
- **D4 Storage.** Option B. The ticket is saved first; the record is added only to a new
  ticket, is deleted with it, and is left out if anything fails.
- **D5 Retention.** Records as long as their ticket, events for 30 days, nothing deleted
  automatically from tickets or reviews, and a scheduled check by the owner. The interval
  of three months is a proposal.
- **D6 Showing it.** Not in Triage, the review queue or the download. A separate audit
  view is designed first, before any Figma change.
- **D7 The event log.** Later and off by default, after its tests for checked fields,
  retention and failures exist.
