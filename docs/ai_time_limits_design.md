# Design: Time Limits for AI Tickets

**Status:** Proposed, revised after its first review. Nothing is built.
**Date:** 27 December 2026
**Deciders:** repository owner; reviewed under `AGENT-PROTOCOL.md`
**Covers:** limits on AI requests and on a whole ticket (F10), from
[project status](project_status.md#next-work)
**Scope:** tickets written by OpenAI, Anthropic or Ollama. Template tickets, detection and
stored data stay as they are.

## Summary

Today, an AI server that takes a request and never answers holds up the ticket until
someone stops the app. The console page, the command line or the stream consumer waits
with it.

This design proposes these limits. The owner still has to [confirm them](#decisions):

| Limit | OpenAI, Anthropic | Ollama |
|---|---|---|
| Opening a connection, and again its TLS handshake | 5 s | 5 s |
| One answer from the AI, including retries | 60 s | 300 s |
| A whole ticket with lookups off, the default | 60 s | 300 s |
| A whole ticket with lookups on | 120 s | 600 s |

A single lookup keeps its 5 seconds (AbuseIPDB) or 10 (NVD), but they become a total. One
setting changes the limits for an answer and a ticket.

At a limit, the app closes the connection, starts nothing new and uses the template
ticket, as it does today when an AI request fails.

The client libraries' own time-outs are not enough, because they count silence and not the
total. So the whole AI run, lookups included, moves to a background thread where it can be
cancelled. A throwaway version kept the promises below in every situation tried, with all
three clients.

### What It Promises

1. **The caller is back in time:** at the ticket's limit, or at most a second later if
   something holds up the background thread.
2. **Nothing new starts after the limit:** no AI request, no retry and no lookup. That
   holds even if the thread was blocked and goes on later.
3. **A late answer does not count,** even if it is complete.
4. **A run has ended only when it says so:** its last step is over and its connections are
   closed. While a run that was given up has not ended, the app starts no other.

It cannot call back what has already left:

- Data given to the operating system before the limit may still arrive, and a provider may
  finish and bill an answer that nobody waits for.
- The operating system finishes a search for a server's address. That sends the server's
  name to a name server, and nothing about the alert.
- The app checks the time right before each write. If the computer pauses the program
  exactly between the two, that one write still leaves.

## What the App Does Today

All measurements in this document are from 27 December 2026, on Windows 11 with Python 3.12
and the pinned packages. Apart from the Ollama timings, the tests used stand-in servers on
the same computer. No provider or lookup service was contacted.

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
- **Lookups have limits** of 5 and 10 seconds, but these count silence too. A service that
  sends a byte now and then can hold a lookup without limit.
- **A slow ticket can stop the stream consumer.** It must ask Kafka for the next event
  within 300 seconds, the client library's default. In a test with 7 seconds allowed and
  9 seconds needed per event, it stopped with an error after one of four events.

### Why a Client Time-out Is Not Enough

- **It counts silence.** With a limit of 1 second, each client waited 6 seconds for a
  server that sent one byte every half second, and then used the answer.
- **It leads to a retry.** After a time-out, OpenAI's and Anthropic's clients sent the
  request again, three times in all.
- **It covers one request.** A ticket with lookups may need six answers and four lookups.
- **It can get lost.** LangChain passes "no limit" along with every request to OpenAI's and
  Anthropic's clients. A limit set only on the HTTP client below them had no effect: all
  three attempts left without one.

### How Long a Real Ticket Takes

Ollama on the processor of a recent laptop (8 cores, graphics chip not used), lookups off,
one ticket at a time. Mistral is the app's default model. It was measured with the longer
prompt that F11 brings, and Llama 3.1 with today's:

| Ticket | Mistral 7B | Llama 3.1 8B |
|---|---|---|
| First one, with the model still to load | 146 s | 89 s and 99 s |
| Another alert, with the model loaded | 100, 115 and 120 s | 93 s |
| Another alert, after Ollama had unloaded the model, as it does after 5 idle minutes | 122 s | not measured |
| The same alert again, so Ollama had already read the prompt | not measured | 62 s and 65 s |

- **The first word** took up to 47 seconds. After it, in the one run where that was
  recorded, no pause was longer than 0.24 seconds.
- **Other programs** used 1.5 to 2.8 of the 8 cores while Mistral ran, and Ollama about 4.
  No tests were running.
- **Several at once take longer.** By default, Ollama answers one ticket after the other,
  so the waits add up. When it was set to answer four at once, eight Mistral tickets took
  238 to 375 seconds each.
- **Whether a draft is accepted** is a separate problem, tracked as F11. The app refused
  every draft written with today's prompt, and accepted all five Mistral drafts in this
  table. Reading F11's longer prompt takes 5 to 11 seconds more.

Not measured: a slower computer, a ticket with lookups on, and OpenAI and Anthropic, which
need a key and would receive the data. The limits for those two are a judgement.

## Design

### The Limits

- **Reaching a server: 5 seconds for each step.** Finding its address and opening the
  connection share one limit. The TLS handshake, which sets up the encryption, has its own.
  OpenAI's and Anthropic's clients use the same value by default. A proxy that takes the
  connection but does not answer is stopped only by the limit for the AI's answer.
- **One answer: 60 or 300 seconds.** This is the total, with the client's retries and the
  waits between them. For Ollama it is about twice the slowest ticket in the table above,
  so a computer half as fast just about manages. A slower one needs a higher
  [setting](#the-setting). So may several people who share one Ollama server, because the
  time a request waits there behind others counts too.
- **A whole ticket.** With lookups off there is only one answer, so its limit is the
  ticket's. With lookups on, the AI may take up to six turns, and the ticket gets twice as
  long as one answer.
- **One lookup: 5 or 10 seconds in total.** Then it is a failed lookup. The AI is told so,
  as today, and the ticket goes on.

The time starts when the app hands the run to the background thread, so waiting for that
thread counts. Loading LangChain comes before it and does not count, because it cannot be
interrupted: 1 to 4 seconds, once per start of the app, and more than 20 while another
program used the whole processor. Each limit is a fixed point on Python's steady clock
(`time.monotonic`), which a change of the system time does not move.

### Which Time-out Allows a Retry

| What took too long | Is the request sent again? |
|---|---|
| Opening the connection, or the TLS handshake | Up to twice, as today. Nothing of it has been sent yet |
| A proxy's answer, sending the request, or the AI's answer | No. These have no limit of their own; the limit for the answer ends the run |

Only OpenAI's and Anthropic's clients send again, only with lookups off, and only while
there is time left. That also holds for the other failures they retry today: a connection
that breaks, and answers such as 429 (too many requests). If the provider asks for a longer
wait than that, the app uses the template when the time is up.

### How a Ticket Runs

1. `generate_incident_ticket` keeps its arguments and stays an ordinary function. The
   console, the command line and the stream consumer call it as they do today.
2. It builds the agent, with [HTTP clients](#http-clients-of-its-own) for this ticket only,
   and hands the run to a background thread. That thread starts with the first AI ticket
   and then stays. In it an event loop (Python's `asyncio`) runs the asynchronous version
   of the same LangChain calls. The two lookups become asynchronous too, because an
   ordinary one cannot be stopped.
3. **Before anything leaves, the HTTP client asks whether there is time left:** before it
   opens a connection, before the TLS handshake, and before it writes the headers and the
   body of a request. The body holds the evidence. This applies to first attempts, retries
   and lookups. The same place writes the limits into the request, where nothing that
   LangChain passes can remove them. Both use public features of the HTTP libraries: a
   request hook, and the `timeout` and `trace` extensions.
4. **At the limit the event loop cancels the run,** which closes the connection. The run
   then closes its HTTP clients. Only after that does it count as ended, and the caller
   gets the template.
5. **An answer counts only if the caller has it in time.** This is checked once more when
   it arrives, because a cancelled run can still finish: with a limit of 0.05 seconds
   around 0.18 seconds of ordinary code, Python reported no time-out.
6. The caller waits in steps of a quarter second. During one long wait, Windows would
   notice Ctrl+C only at the end (tested). Ctrl+C cancels the run, and gives it up to a
   second to close its connection.

With lookups on, a small LangChain middleware also puts the limit for one answer around
each turn of the AI.

Closing the connection matters most with Ollama, which otherwise goes on writing. After a
cancelled ticket, a real Ollama server gave the next request its first word in 0.4 seconds.
With a request left running, that took 27.2 seconds.

### If Something Blocks the Thread

A cancelled run can end only when the event loop gets its turn, and ordinary code that runs
for long inside it would prevent that. Nothing in the app is known to: the longest step
measured took 0.05 seconds. But a limit should not depend on it.

- The caller waits one more second for the run to end, and then returns the template. From
  then on that run may not start anything, whenever the thread goes on.
- A ticket that was still waiting for the thread never starts.
- The next ticket gives the old run up to a second to end, which counts towards its own
  limit. If the old run has not ended by then, that ticket is the template too, and the log
  says `EarlierRunStuck`. Once the old run has ended, AI tickets work again. If it never
  does, they work again after a restart of the app.
- If the thread itself has ended, the next ticket starts a new one.

### HTTP Clients of Its Own

LangChain shares its HTTP clients between all models in a process, and an open connection
works only in the event loop that opened it. An early throwaway version used them and had
three faults:

- A ticket failed with "Event loop is closed" when other code in the process had used the
  same address before.
- Every Ollama ticket left a connection open.
- After the module was reloaded, which Streamlit does when its file changes, the next
  OpenAI or Anthropic ticket hung until its limit.

So each ticket gets one HTTP client for the AI, and one for the lookups if they are on.
**The run that uses them closes them** at its end: after an answer, an error, a limit or
Ctrl+C. Within a ticket, its requests can share a connection. The app touches neither
LangChain's shared clients nor any environment variable.

- **OpenAI:** through a public LangChain option.
- **Anthropic:** LangChain has no such option, so the app replaces its private attribute
  `_async_client`.
- **Ollama:** LangChain makes a client for each model. The app passes its hook through a
  public option, and closes the client through the private attribute `_async_client`.
- **Lookups:** with `httpx2`, which OpenAI's and Anthropic's clients are built on. It is
  already installed and becomes a direct requirement, at the same version. Only a script
  still needs `requests`.

**The requests stay the same.** Compared with today's, the address, the body, the key and
the headers that a user can set were equal for all three clients. Only the headers that
name the asynchronous client differ. A redirect is refused, as today.

**So do proxies.** In 36 comparisons over HTTPS, each request took the same path as today:
direct, or through the proxy that `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY` and the provider's
own variable lead to. The app keeps a difference that LangChain makes: `ANTHROPIC_PROXY`
beats the other three, and `OPENAI_PROXY` gives way to `HTTPS_PROXY` and `NO_PROXY`.

**Certificates are still checked.** A server whose certificate no trusted authority had
signed got no request. Two things change for a company with its own authority:

- Lookups read it from `SSL_CERT_FILE`, as the AI clients do today, and no longer from
  `REQUESTS_CA_BUNDLE`. Without it they trust the operating system's list, like OpenAI's
  and Anthropic's clients.
- Behind `OPENAI_PROXY` it now works. Today LangChain accepts only a fixed list there.

### Name Lookups

Python looks up a server's name in a thread that nothing can stop, and waits for it when
the program ends. With a name server that took 15 seconds, the program needed 15 seconds
to end. So these threads get a small class of their own, which marks them as ones not to
wait for. The program then ended after 1 second, as it does without a hanging lookup. In a
program that goes on, each of them ends when the system gives up its search.

### Agents That a Caller Passes In

`generate_incident_ticket` also accepts a ready-made agent. Only tests use that. Such an
agent runs as today, through `invoke` and in the caller's own thread, without limits:
ordinary code cannot be stopped, so the app does not promise it. The app's own lookups no
longer work there, because they are asynchronous.

The rule against redirects stays on the ordinary clients as well, with a test of its own.

### The Setting

`SOC_AI_TIME_LIMIT` is the time for one answer in seconds, from 10 to 1,800. It applies to
whichever provider is in use, and the ticket's limit follows from it. Without it, the
values in the table apply. They also apply if it is not a number in that range, as with
text, `nan` or `inf`. The log then has a warning that does not repeat the value. Docker
Compose passes the setting on.

### The Stream Consumer

It gets the ticket's limit plus 60 seconds to come back to Kafka (`max.poll.interval.ms`,
in whole milliseconds, rounded up), and never less than the 300 seconds of today. The 60
seconds are for loading LangChain, scoring and saving. With Ollama's default that makes 360
seconds, or 660 with lookups on. The cost: Kafka takes longer to notice a consumer that
hangs. One that has crashed is noticed as fast as today.

### A Replay After a Time-out

With a silent Ollama server, a replay of 20 alerts would wait up to 100 minutes. So after
the first time-out, the rest of that replay uses the template, and says so:

> The AI did not answer in time. The rest of this replay uses the template.

- **It counts** if a limit of this design ended the ticket, or if the client gave up on
  reaching the server. After any other error the next alert asks the AI again, as today.
- **It holds for one replay,** in the console or on the command line. The next one asks the
  AI again.
- **The console** shows the sentence while the replay runs and with its results. The
  command line prints it once, and the log gets one line.
- **The stream consumer** goes on asking the AI. A stream has no end, so one slow answer
  would switch the AI off for good.

For this, the function that the [ticket record design](ticket_records_design.md) plans
already comes with this change. It returns the text and, for now, only whether the time was
up.

### What Else Users See

Nothing new. The template ticket appears, and the log has the usual warning. Its `detail`
names the reason: `AnswerTimeLimit`, `TicketTimeLimit` or `EarlierRunStuck`. An address
where nothing answers gives the client's own error, as today.

## What Was Tried

The throwaway version does what this document describes, except for the setting, the
consumer and the replay. It is not in the repository. The limits were short: 1 second for
each step of reaching a server and for an answer, so 1 for a ticket with lookups off and 2
with lookups on. The stand-in server's own log showed what arrived. Each row was the same
with all three clients, unless it says otherwise:

| Situation | Result |
|---|---|
| The server never answers, stops after the headers, or sends a byte every half second | Template after 1 s, connection closed |
| Lookups on: the lookup service does not answer, or sends a byte now and then | Template after 2 s, connection closed |
| Lookups on: the service's address is found half a second after the ticket gave up | The service gets no request |
| Lookups on: the AI wants ten at once | Four are sent, the most the app allows today. All are closed at the limit |
| Lookups on: one lookup runs into its own limit | The AI is told, and still answers |
| Something blocks the thread for 4 s before the ticket starts | Template after 2 s. The ticket sends nothing, then or later |
| Another ticket during that block | Template after 1 s, nothing sent |
| The answer comes while the thread is blocked, and the time runs out | Template. The answer is not used |
| A retry falls due while the thread is blocked, and the time runs out | Not sent (OpenAI, Anthropic) |
| The time runs out after connecting, or between the headers and the body of a request | The rest is not sent |
| The next ticket after any of these, with a good server | Answer |
| Nothing answers at the address, or the TLS handshake is not answered | Template after 4.5 s and three attempts. With Ollama after 1 s and one |
| A proxy takes the connection and does not answer | Template at the limit for the answer, one attempt |
| Ctrl+C (simulated) | Back after 0.2 s, or 1.2 s if the thread is blocked |
| Two silent and two good servers at once | The good ones answer as if they were alone |
| Twelve tickets in a row | No connection left open |
| The module is reloaded, or the thread has ended | The next ticket gets an answer |

- **Each request, as it left,** carried its limits: 5 seconds to connect, and the time left
  for everything else. That held for first attempts, for both retries and for lookups.
- **Removing a rule** broke something every time. That was tried for 15 rules of this
  design, one at a time, with OpenAI's client.
- **The unit tests** that reach the AI code: 129 passed and eight failed. The eight call a
  lookup as an ordinary function; written for the asynchronous ones, with the same checks,
  they pass. The tests for redirects, the LangSmith gateway, tracing, custom headers and
  the number of requests passed as they are.

## Options Considered

| Option | What the tests showed |
|---|---|
| A. Time-outs in the clients only | No limit on the total, as shown above |
| B. LangGraph's own limits | With ordinary code, the limit for a whole step came back after 6.1 seconds instead of 1. LangGraph refuses the one for a single node there, because such code "cannot be safely cancelled" |
| C. Ordinary code in a thread that is left behind | Back on time, but the request went on for as long as the server sent something |
| D. A new event loop for each ticket | With a limit of 1 second it waited 5 for a hanging lookup, and 3 when other code blocked the loop. It fails where a loop already runs, as in a notebook |
| E. A separate process for each ticket | Not tried. It loads LangChain for every ticket, and evidence and keys have to go to another process |
| F1. One background event loop, with ordinary lookups | The first version of this design. A lookup's request left half a second after its ticket had given up, and a silent service delayed the end of the program by 12 seconds |
| **F2. One background event loop, with asynchronous lookups and a check before sending** | **Proposed** |

## What This Does Not Do

- **Undo anything.** What was sent stays sent.
- **Speed up the stream consumer** when a server is silent. Each alert waits for its own
  limit there.
- **Limit the size of an answer,** or the rest of the app: scoring, saving, and loading
  LangChain.

## Effect on Ticket Records (J4)

The [ticket record](ticket_records_design.md) needs no new code. The limits and a time-out
while connecting count as `timed_out`, and a lookup that ran into a limit as `no_answer`.
`EarlierRunStuck` is `unknown`: nothing was asked. The tickets that a replay writes without
asking the AI are ordinary template tickets. The list of a run's lookups no longer needs a
lock, because they all run in one thread.

## Testing

All with the real client libraries and stand-in servers, short limits and synthetic data.
Each new test must fail on today's code, or with the rule it covers taken out.

- **Every row** of the table in [What Was Tried](#what-was-tried), for each provider where
  it makes sense. The server's own log must show the closed connection, and no request
  after the limit.
- **Lookups:** an address found late, a trickling and a silent service, several at once,
  and a lookup's own limit.
- **A blocked thread:** a waiting ticket, a retry, a late answer and Ctrl+C, each across
  the block and after it.
- **Each request as it is sent:** its limits on the first attempt and on both retries, and
  the check before the connection, the TLS handshake, the headers and the body. If a
  library ever renames one of these steps, a test has to fail.
- **Connections:** none left open; tickets before and after other asynchronous LangChain
  code for the same address; tickets in parallel; a reloaded module; an ended thread; the
  end of the program with a name lookup still running.
- **HTTPS:** a known and an unknown authority, and every proxy case above, for the AI and
  for the lookups. The test makes its own certificate.
- **The rules that exist today,** on the asynchronous path: redirects, the LangSmith
  gateway, tracing, the request and lookup counts, custom headers, and the fallback for
  every error. The reviews of these rules covered the ordinary path only.
- **The setting:** missing, valid, too small, too large, not a number, `nan` and `inf`; the
  warning does not repeat it.
- **The consumer:** its allowance is longer than the ticket's limit for each provider, with
  lookups on and off, and for the largest setting.
- **A replay:** one time-out switches the rest to the template and shows the sentence, in
  the console and on the command line; another error does not; the next replay asks again.

CI runs these on Linux. The throwaway version ran only on Windows, with both kinds of event
loop that Python has there.

## Rollout

One branch, after F9 is merged: the code, its tests, `requirements.in` with its locks,
`docker-compose.yml` and the README. It installs no new package and changes no stored data,
so reverting the merge undoes it.

Before the merge, the finished code also has to write a few tickets with a real Ollama
server, because the throwaway version met only stand-in servers. Llama 3.1 is enough for
that, and needs no download on this computer.

## Decisions

For the owner. The recommendations follow the first review:

- **D1 The values.** Those in the table. Before Mistral was measured, the plan was to raise
  Ollama's 300 seconds if a ticket needed more than half of them. The slowest took 146,
  just under half, so they stay. The alternative is 450 seconds, three times the slowest.
  That leaves more room for slower computers and for several tickets at once. But if the
  server hangs, a person waits 7.5 minutes for the template instead of 5.
- **D2 The method.** Option F2, about 240 more lines in `src/agent.py`. Not option C, whose
  requests go on after the limit.
- **D3 Retries.** Keep the clients' own: at most two more, only with lookups off, and only
  in the time that is left. LangChain's retry middleware ignores the wait a provider asks
  for: it sent three requests within 1.7 seconds to a server that asked for 60 seconds.
- **D4 The setting.** One for both limits, as described. Fixed values would be simpler, but
  a slow computer could then never finish a ticket.
- **D5 A replay with a dead server.** After a time-out, use the template for the rest of
  that replay and say so. The cost: one slow answer then decides for all the others. The
  alternative is to let each ticket wait for its own limit.
