# Design: Time Limits for AI Tickets

**Status:** Proposed, for review. Nothing is built.
**Date:** 27 December 2026
**Deciders:** repository owner; reviewed under `AGENT-PROTOCOL.md`
**Covers:** limits on AI requests and on a whole ticket (F10), from
[project status](project_status.md#next-work)
**Scope:** tickets written by OpenAI, Anthropic or Ollama. Template tickets, detection,
stored data and the screens stay as they are.

## Summary

Today, an AI server that takes a request and never answers holds up the ticket until
someone stops the app. The console page, the command line or the stream consumer waits
with it.

This design proposes three limits:

| Limit | OpenAI, Anthropic | Ollama |
|---|---|---|
| Reaching the server, per attempt | 5 s | 5 s |
| One answer from the AI, including retries | 60 s | 300 s |
| A whole ticket: every answer and lookup | 120 s | 600 s |

Lookups are off by default. A ticket then needs only one answer, so the app waits for at
most 60 seconds, or 300 with Ollama. One setting changes the last two limits.

At a limit, the app closes the connection, sends nothing more and uses the template
ticket, as it does today when an AI request fails.

The client libraries' own time-outs are not enough, because they count silence and not the
total. So the AI run moves to a background thread, where it can be cancelled. A throwaway
version came back on time from every bad server tried, with all three clients.

## What the App Does Today

All measurements in this document are from 27 December 2026, on Windows 11 with Python 3.12
and the pinned packages. Apart from the Ollama timings, the tests used stand-in servers on
the same computer. No provider was contacted.

- **There is no limit.** LangChain passes "no limit" to all three clients, which also
  switches off the 600 seconds that OpenAI's and Anthropic's have by default. With a
  server that never answers, all three were still waiting when the test ended after 25
  seconds.
- **An address where nothing answers** takes 21 seconds per attempt on Windows. With
  lookups off, OpenAI's and Anthropic's clients make up to three attempts.
- **Some failed requests are sent again.** With lookups off, OpenAI's and Anthropic's
  clients send one up to twice more. If the provider asks for a wait, they wait first:
  OpenAI's client for up to 120 seconds, Anthropic's for as long as it is told. With
  lookups on, and with Ollama, nothing is sent again.
- **Lookups have limits** of 5 and 10 seconds. These count silence too.
- **A slow ticket can stop the stream consumer.** It must ask Kafka for the next event
  within 300 seconds, the client library's default. In a test with 7 seconds allowed and
  9 seconds needed per event, it stopped with an error after one of four events.

### Why a Client Time-out Is Not Enough

- **It counts silence.** With a limit of 1 second, each client waited 6 seconds for a
  server that sent one byte every half second, and then used the answer.
- **It leads to a retry.** After a time-out, OpenAI's and Anthropic's clients sent the
  request again, three times in all.
- **It covers one request.** A ticket with lookups may need six answers and four lookups.

### How Long a Real Ticket Takes

Lookups off, Ollama with Llama 3.1 8B on the processor of a recent laptop (8 cores,
graphics chip not used):

| Ticket | In all |
|---|---|
| First one, with the model still to load (two runs) | 89 s and 99 s |
| Another alert, with the model loaded | 93 s |
| The same alert again (twice), so Ollama had already read the prompt | 62 s and 65 s |

In the first run, 27.7 seconds passed before the first word. After it, no pause was longer
than 0.24 seconds.

The app refused all five drafts, so none of these waits gave an AI ticket. In the two that
were looked at, the model had left the numbers out of the section titles. That is a
separate problem, and does not change the times.

Not measured: Mistral, the app's default model, which is not on this computer, and OpenAI
and Anthropic, which need a key and would receive the data. Their limits are a judgement.

## Design

### The Limits

- **Reaching the server: 5 seconds.** OpenAI's and Anthropic's clients use the same value
  by default. Three attempts take about 16 seconds.
- **One answer: 60 or 300 seconds.** This is the total, with the client's retries and the
  waits between them. For Ollama it is three times the slowest ticket above. A slower
  computer may need more, and so may several people who share one Ollama server: the time
  a request waits there behind others counts too.
- **A whole ticket: twice that.** It matters only with lookups on, when the AI may take up
  to six turns. The time starts with the AI run. Loading LangChain comes before it and is
  not counted; that took 1 to 4 seconds, once per start of the app.

### How a Limit Works

1. `generate_incident_ticket` keeps its arguments and stays an ordinary function. The
   console, the command line and the stream consumer call it as they do today.
2. It hands the AI run to a background thread, which starts with the first AI ticket and
   then stays. In that thread an event loop (Python's `asyncio`) runs the asynchronous
   version of the same LangChain calls. If the thread has ended, the next ticket starts a
   new one.
3. The caller waits until the ticket's limit at most, in steps of a quarter second. During
   one long wait, Windows would notice Ctrl+C only at the end (tested).
4. At the limit, or on Ctrl+C, the app cancels the run. That closes the connection, and no
   further step begins. An answer that arrives later is dropped.
5. A small LangChain middleware puts the limit on each answer. It sits outside the client,
   so the client does not see a failure that it would retry. An agent that a caller passes
   in ready-made, as tests do, gets only the ticket's limit.

Closing the connection matters most with Ollama, which otherwise goes on writing. After a
cancelled ticket, a real Ollama server gave the next request its first word in 0.4 seconds.
With a request left running, that took 27.2 seconds.

### A Connection of Its Own

LangChain shares its HTTP clients between all models in a process, and an open connection
works only in the event loop that opened it. The first throwaway version had three faults
because of this:

- A ticket failed with "Event loop is closed" when other code in the process had used the
  same address before.
- Every Ollama ticket left a connection open.
- After the module was reloaded, which Streamlit does when its file changes, the next
  OpenAI or Anthropic ticket hung until its limit.

So each ticket gets its own HTTP client, and each request closes its connection when it is
done. All three faults were then gone. The cost is a new connection for every request. The
app touches neither LangChain's shared clients nor any environment variable.

- **OpenAI and Ollama** need only public LangChain options.
- **Anthropic** has no such option in LangChain, so the app replaces the private attribute
  `_async_client`. In return it no longer needs the clients' private `_prepare_options`,
  which refuses redirects today: its own clients do not follow any.
- **Proxies** work as today. The app has to read `OPENAI_PROXY` and `ANTHROPIC_PROXY`
  itself, as LangChain does now.

Compared request by request, directly and through `HTTP_PROXY`, `ALL_PROXY` and the two
variables above, the address and the body were the same as today. Only headers changed:
those that name the asynchronous client and its limit, and the one that closes the
connection. The stand-in servers used plain HTTP, so HTTPS is still to be tested.

### Retries

They stay as they are, but now have to fit into the time for one answer. If a provider asks
for a longer wait than that, the app uses the template when the time is up. Nothing is sent
again after a limit.

### The Setting

`SOC_AI_TIME_LIMIT` is the time for one answer in seconds, from 10 to 1,800. A ticket gets
twice that. It applies to whichever provider is in use. Without it, the values in the table
apply. They also apply if it is not a number in that range; the log then has a warning that
does not repeat the value. Docker Compose passes the setting on.

### The Stream Consumer

It gets the ticket's limit plus 60 seconds to come back to Kafka (`max.poll.interval.ms`),
and never less than the 300 seconds of today. With Ollama's default that makes 660. The
cost: Kafka takes longer to notice a consumer that hangs. One that has crashed is noticed
as fast as today.

### What Users See

Nothing new. The template ticket appears, and the log has the usual warning. Its `detail`
names the limit: `TurnTimeLimit` or `TicketTimeLimit`. An address where nothing answers
gives the client's own error, as today.

## What Was Tried

The throwaway version did what this document describes, with short limits: 1 second to
reach the server, 1.5 for an answer and 3 for a ticket. It is not in the repository. Each
row was the same with all three clients:

| Situation | Result |
|---|---|
| The server never answers, or stops after the headers | Template after 1.5 s |
| It sends one byte every half second | Template after 1.5 s |
| Lookups on: each answer is within its limit, but together they are not | Template after 3 s |
| Lookups on: a lookup hangs for 5 s | Template after 3 s |
| Finding the server's address takes 6 s | Template after 1 to 1.5 s, nothing sent |
| Two silent and two good servers at once | The good ones answer within 0.2 s |
| The same address again, now with a good server | Answer |
| Other code blocks the event loop for 3 s, with a limit of 1 s | Back after 1 s |
| Ctrl+C (simulated) after 1 s, with a limit of 10 s | Back after 1 s, connection closed |
| Twelve tickets in a row | No connection left open |

- **After a limit** the server saw the connection close, and no request or lookup followed.
- **Reaching the server:** at an address where nothing answers, with a limit of 2 seconds,
  OpenAI's and Anthropic's clients gave up after three attempts and 7.4 seconds, and
  Ollama's after 2.
- **Retries** worked as today. After one "too many requests" that asked for a wait of 1
  second, OpenAI's and Anthropic's clients had an answer after 1.1 seconds and two requests.
- **The program ended normally** 0.4 seconds after giving up, or once a running lookup was
  done.
- **The unit suite** had 1,191 passes and one failure: a test that expects an empty list of
  middleware, which the change would have to edit. The tests for redirects, the LangSmith
  gateway and tracing passed as they are.

## Options Considered

| Option | What the tests showed |
|---|---|
| A. Time-outs in the clients only | No limit on the total, as shown above |
| B. LangGraph's own limits | With ordinary code, the limit for a whole step came back after 6.1 seconds instead of 1. LangGraph refuses the one for a single node there, because such code "cannot be safely cancelled" |
| C. Ordinary code in a thread that is left behind | Back on time, but the request went on for as long as the server sent something. It also needs its own check before every step and every word |
| D. A new event loop for each ticket | Simpler than F. With its own HTTP clients it answered several tickets in a row and gave up on a silent server on time. But with a limit of 1 second it waited 5 for a hanging lookup, and 3 when other code blocked the loop. It fails where a loop already runs, as in a notebook |
| E. A separate process for each ticket | Not tried. It could also stop a running lookup. But it loads LangChain for every ticket, and evidence and keys have to go to another process |
| **F. One background event loop, and an HTTP client for each ticket** | **Proposed** |

## What This Does Not Do

- **Stop a lookup that is already running.** The ticket returns on time, but the lookup
  goes on in its thread until its own limit, and its result is dropped. If the program ends
  meanwhile, it waits for the lookup first.
- **Undo anything.** What was sent stays sent. A provider may finish and bill an answer
  that the app no longer waits for.
- **Limit a whole replay.** Each of its up to 20 tickets has its own limits. The console can
  stop a replay between two tickets, as today.
- **Limit the rest of the app:** scoring, saving, and loading LangChain.

## Effect on Ticket Records (J4)

The [ticket record](ticket_records_design.md) needs no new failure or result code: both
limits count as `timed_out`, and a lookup still running at that moment as `no_answer`. One
rule is new. When the app gives up, it copies the run's list of lookups, because a lookup
that ends later must not change the record.

## Testing

All with the real client libraries and stand-in servers, short limits and synthetic data.
Each new test must fail on today's code, or with the rule it covers taken out.

- **Every row** of the table in [What Was Tried](#what-was-tried), for each provider where
  it makes sense. The server's own log must show the closed connection, and no request
  after the limit.
- **Reaching the server:** the limit that each client was given. An address that never
  answers is not something CI can rely on.
- **Retries:** none after a limit, a provider's wait respected, none at all with lookups on.
- **Connections:** none left open after several tickets; tickets before and after other
  asynchronous LangChain code for the same address; a reloaded module; an ended thread.
- **The rules that exist today,** on the asynchronous path: redirects, the LangSmith
  gateway, tracing, the request and lookup counts, and the fallback for every error. The
  review of the redirect rule covered the ordinary path only.
- **Requests:** same address, body and proxy as before; certificates are still checked.
- **The setting:** missing, valid, too small, too large, not a number; the warning does not
  repeat it.
- **The consumer:** its allowance is longer than the ticket's limit for each provider and
  for the largest setting.

CI runs these on Linux. The throwaway version ran only on Windows, with both kinds of event
loop that Python has there.

## Rollout

One branch, after F9 is merged: the code, its tests, `docker-compose.yml` and the README.
It needs no new package and changes no stored data, so reverting the merge undoes it.
Before the merge, the owner could try one real Ollama ticket on their own computer.

## Decisions

For the owner, with what this design recommends:

- **D1 The values.** 5 seconds to connect; 60 or 300 for one answer; twice that for a
  ticket. Shorter ones give the template sooner, but cut off slow computers and slow
  models.
- **D2 The method.** Option F, about 100 lines in `src/agent.py`. If asynchronous code is
  not wanted, C is the fallback: it also returns on time, but a request can go on after
  that.
- **D3 Retries.** Keep the clients' own. The alternative tried, LangChain's retry
  middleware, ignores the wait a provider asks for: it sent three requests within 1.7
  seconds to a server that asked for 60 seconds.
- **D4 The setting.** One for both limits, as described. Fixed values would be simpler, but
  a slow computer could then never finish a ticket.
- **D5 A replay with a dead server.** Leave it as it is: each ticket waits for its own
  limit. The alternative is to use the template for the rest of a replay after the first
  time-out. That is faster, but one slow answer would then decide for all the others.
