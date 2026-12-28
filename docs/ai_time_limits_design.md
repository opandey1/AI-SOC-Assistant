# Design: Time Limits for AI Tickets

**Status:** Proposed, revised after its fourth review. Nothing is built.
**Date:** 28 December 2026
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
2. **Nothing new starts after a limit:** no connection, no AI request, no retry and no
   lookup. Of the limits for the ticket, the answer and the lookup, the one that ends first
   counts. That holds even if the thread was blocked and goes on later.
3. **A late result does not count,** even if it is complete. After a late answer, the ticket
   is the template. A late lookup is a failed one: the app drops its data and tells the AI
   so, and the AI can still answer.
4. **A run has ended only when it says so:** its last step is over, and every connection
   that it opened is closed on this computer. While a run that was given up has not ended,
   the app starts no other.
5. **Requests take the same route as today,** through the same proxies, and the app trusts
   the same certificates, those of a proxy as well as those of the server behind it.

It cannot call back what has already left:

- Data given to the operating system before the limit may still arrive after it, and a
  provider may finish and bill an answer that nobody waits for. The other side also learns
  a little later that a connection is closed.
- The operating system finishes a search for a server's address. That sends the server's
  name to a name server, and nothing about the alert.
- The app checks the time right before each attempt to connect and each write. If the
  computer pauses the program exactly between the two, that one still leaves.

## What the App Does Today

All measurements in this document are from 27 and 28 December 2026, on Windows 11 with
Python 3.12 and the pinned packages. Apart from the Ollama timings, the tests used stand-in
servers on the same computer. No provider or lookup service was contacted.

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
prompt that F11 brings, and Llama 3.1 with the one before it:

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
- **Whether a draft is accepted** is a separate matter, which F11 deals with. The app
  refused every draft written with the older prompt, and accepted all five Mistral drafts in
  this table. Reading F11's longer prompt takes 5 to 12 seconds more.
- **F11's prompt became a little longer** after these measurements. With a version as long
  as the final one, three Mistral tickets took 87, 108 and 115 seconds, the last one with
  the model to load again.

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

These limits lie inside each other, and the one that ends first always counts. If the
ticket has 3 seconds left, a lookup gets 3 seconds too.

The time starts when the app hands the run to the background thread, so waiting for that
thread counts. The run itself starts with its first step in the thread. If the time is up
before that, the run [never starts](#if-something-blocks-the-thread).

Loading LangChain comes before all this and does not count, because it cannot be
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
   ordinary one cannot be stopped. **The run starts with its first step in the thread.** The
   [ticket record](#effect-on-ticket-records-j4) builds on that.
3. **Before anything leaves, the app asks whether there is time left:** before it searches
   for a server's address, before each attempt to connect, before the TLS handshake, and
   before it writes the headers and the body of a request. The body holds the evidence.
   This applies to first attempts, retries and lookups, directly or through a proxy. "Time
   left" means until the first limit that applies.
   - *The HTTP client* asks at all of these points but one, the attempt to connect. It also
     writes the limits into the request, where nothing that LangChain passes can remove
     them. Both use public features of the HTTP libraries: a request hook, and the `timeout`
     and `trace` extensions.
   - *The event loop* asks before each attempt to connect. Python calls its public method
     `sock_connect` for every address of a name, in 3.11 as in 3.12. The HTTP client cannot
     do this: it reports the search for the address and all attempts as one step, right at
     the start. The search can take seconds, and a name can have several addresses, so the
     time may be up by then.
4. **At a limit the event loop cancels what is inside it:** the lookup, the answer or the
   whole run.
5. **The clock has the last word.** When a lookup or an answer is complete, the app looks at
   the time once more, and so does the caller with the ticket. Python's own time-out is not
   enough, because all it does is ask the code to stop: with a limit of 0.05 seconds around
   0.18 seconds of ordinary code, it reported no time-out.
6. **At its end, the run closes all that it opened:** each HTTP client of its own, and each
   connection. It waits until every connection is closed on this computer. Only then has it
   ended, and the caller gets the answer or the template. The event loop itself notes each
   connection, and it does so before the attempt to connect, because two moments would
   otherwise be missed:
   - The check before the TLS handshake says no. The connection is open, but the HTTP
     library has not stored it yet, so closing the client does not close it.
   - An attempt is cancelled when the connection is already open, but Python has not handed
     it over yet. A version that noted connections only afterwards said that its run had
     ended while one was still open.
7. The caller waits in steps of a quarter second. During one long wait, Windows would
   notice Ctrl+C only at the end (tested). Ctrl+C cancels the run, and gives it up to a
   second to close its connections.

With lookups on, a small LangChain middleware also puts the limit for one answer around
each turn of the AI.

Closing the connection matters most with Ollama, which otherwise goes on writing. After a
cancelled ticket, a real Ollama server gave the next request its first word in 0.4 seconds.
With a request left running, that took 27.2 seconds.

### If Something Blocks the Thread

A cancelled run can end only when the event loop gets its turn, and ordinary code that runs
for long inside it would prevent that. The longest step measured took 0.03 seconds, or 0.2
while other programs used the whole processor. Windows might take longer when it checks the
certificate of an AI server, because it may first fetch a missing one from the network. So a
limit does not rely on the event loop getting its turn:

- The caller waits one more second for the run to end, and then returns the template. From
  then on that run may not start anything, whenever the thread goes on. What it still
  reports does not count either. It can end in that very moment, and the log would then say
  "cancelled" and not that the time was up.
- A run that still waits for the thread when its time is up never starts. Its first step
  looks at the clock, and at whether the caller has given up. That step and the giving up
  share a lock, so a run either starts or is given up before its start, never both. The
  ticket is the template, and the log gives the reason `expired_before_start`. The AI was
  not asked, so this is no error of its provider.
- The next ticket gives the old run up to a second to end, which counts towards its own
  limit. If the old run has not ended by then, that ticket is the template too, and the log
  gives the reason `earlier_run_stuck`. Once the old run has ended, AI tickets work again.
  If it never does, they work again after a restart of the app.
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

So each ticket gets an HTTP client of its own for the AI, and so does each lookup. **The run
closes them** and their connections at its end: after an answer, an error, a limit or
Ctrl+C. A closed client refuses further requests. A run that never starts closes its client
too, as soon as the thread goes on. If the app does not hand a ticket over, because an
earlier run is stuck, its client never had a connection, so nothing is left to close.
Within a ticket, the AI's requests can share a connection. The app touches neither
LangChain's shared clients nor any environment variable.

- **OpenAI:** through a public LangChain option.
- **Anthropic:** LangChain has no such option, so the app replaces its private attribute
  `_async_client`. On the way, LangChain creates its shared client, once for each address.
  Nothing uses that one, and it opens no connection.
- **Ollama:** LangChain makes a client for each model, and the app passes its hook through a
  public option.
- **Lookups:** with `httpx2`, which OpenAI's and Anthropic's clients are built on. It is
  already installed and becomes a direct requirement, at the same version. `requests` stays
  one too. It sends nothing any more, but it still
  [chooses the route](#how-lookups-reach-their-services).

**The requests stay the same.** Compared with today's, the address, the body, the key and
the headers that a user can set were equal for all three clients. Only the headers that
name the asynchronous client differ. A redirect is refused, as today.

**So does the route to the AI.** In 36 comparisons over HTTPS, each request took the same path
as today: direct, or through the proxy that `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY` and the
provider's own variable lead to. The app keeps a difference that LangChain makes:
`ANTHROPIC_PROXY` beats the other three, and `OPENAI_PROXY` gives way to `HTTPS_PROXY` and
`NO_PROXY`.

**Certificates are still checked.** A server whose certificate no trusted authority had
signed got no request. Whom the app trusts stays the same. That includes the fixed list
that LangChain uses behind `OPENAI_PROXY`.

**A proxy can use TLS itself.** Then a request passes two TLS connections, one to the proxy
and one through it to the server, and the app checks a certificate on each. The AI clients
choose whom they trust on either as they do today. In 120 comparisons, the proxy's
certificate came from another authority than the server's, and `SSL_CERT_FILE` named the
one, the other, both, none or a missing file. Each time, the same connection was accepted
or refused as today.

### How Lookups Reach Their Services

`requests` and `httpx2` do not read `NO_PROXY` in the same way. With `.api.abuseipdb.com` in
it, `requests` goes to AbuseIPDB directly, and `httpx2` would use the proxy. With
`*.abuseipdb.com` it is the other way round. They also trust different certificates: only
`requests` knows `REQUESTS_CA_BUNDLE` and `CURL_CA_BUNDLE`.

A proxy may be a rule of the company, and a lookup must not get around it. So for each
lookup, the app asks public functions of `requests` which proxy and which certificates it
would use, and gives them to `httpx2`, which is told to ignore the environment. Nobody has
to change a setting.

**The certificates have to be given twice:** for the connection to the service, and for the
one to a proxy that uses TLS itself. Without the second, `httpx2` chooses the proxy's
certificates on its own, from `SSL_CERT_FILE`, even though it ignores the environment
otherwise. This was tried with a proxy and a service from different authorities, and 125
combinations of `REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE` and `SSL_CERT_FILE`. With both, a
lookup did what it does today each time. With the first alone, it did not in 50: 14 times it
trusted a proxy that today's app refuses, and 36 times it refused one that today's app
trusts.

Both lookups were compared with today's in 82 situations: every proxy variable, 23 forms of
`NO_PROXY`, proxies with a login, over TLS, unusable or from the settings of Windows, the
certificate variables, and what a service can answer. The route, the trusted certificates,
the address and the key were the same each time. What differs:

- **A login in a `.netrc` file** no longer goes to the two services. Today `requests` sends
  it if the file names them. Neither service uses one.
- **A certificate file that does not exist** costs only the lookup. Today it costs the whole
  AI ticket.
- **An answer with broken UTF-8** is a failed lookup. Today the broken character is
  replaced.
- **The header that names the client** changes from `requests` to `httpx2`.

### Searching for a Server's Address

Nothing can stop the operating system while it searches for the address that belongs to a
name. Left to Python, two things go wrong. The program waits for the search when it ends:
with a name server that took 15 seconds, it needed 15 seconds. And a thread for each search
would add up: with 48 tickets for a server that was never found, the previous version of the
throwaway code had 79 of them.

So the app's event loop searches in its own way:

- **One search at a time for each name.** Whoever needs the same name waits for the same
  search. So there are never more threads than names that the app uses: the AI's server and
  the two lookup services, or their proxies. The 48 tickets needed one.
- **The end of the program does not wait for it.** The program ended as fast as without a
  hanging search.
- **Nothing else uses these threads.** The AI libraries give short computations to Python's
  own worker threads. Those stay as they are, and a hanging search cannot use them up.

While a search hangs, a ticket that needs the name runs into the 5 seconds for reaching a
server, up to three times with OpenAI and Anthropic, and becomes the template. A lookup
fails, and its ticket goes on. Servers with another name are not affected. As soon as the
system finds the address or gives up, the next ticket asks again.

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

> No answer from the AI came in time. The rest of this replay uses the template.

- **It counts** if a limit of this design ended the ticket, or if the client gave up on
  reaching the server. A ticket whose time was up before its run started counts too, because
  it made the replay wait just as long. After any other error, and after
  `earlier_run_stuck`, which takes a second at most, the next alert asks the AI again.
- **An alert without a source address** changes nothing. It does not count, and after a
  time-out it keeps its own reason, `no_source_address`.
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

Nothing new. The template ticket appears, and the log has the usual warning. If a limit ends
a run that has started, its reason is `provider_error`, and its `detail` is
`AnswerTimeLimit` or `TicketTimeLimit`. An address where nothing answers gives the client's
own error, as today. For a ticket that the app did not ask the AI for, the reason says why:
`earlier_run_stuck` or `expired_before_start`, as `no_source_address` does today.

## What Was Tried

The throwaway version does what this document describes, except for the setting, the
consumer and the replay. It is not in the repository. The limits were short: 1 second for
each step of reaching a server and for an answer, so 1 for a ticket with lookups off and 2
with lookups on. The stand-in server's own log showed what arrived. Each row was the same
with all three clients, unless it says otherwise:

| Situation | Result |
|---|---|
| The server never answers, stops after the headers, or sends a byte every half second | Template after 1 s, connection closed |
| The time runs out right before one step: the search for the address, the attempt to connect, the TLS handshake, the headers or the body. Direct, through a proxy, and through a proxy that uses TLS itself | Nothing leaves from that step on. When the run says that it has ended, its connections and its HTTP clients are closed. The other side then saw the end of every connection. 20 cases for each client, and 20 for a lookup |
| The address is found, but the time runs out before the attempt to connect, or before the one at a second address while the first does not answer: on the same three routes | No connection. Without the check in the event loop, 26 of 36 cases connected after the limit, though without sending anything |
| An attempt to connect is cancelled when it is already connected | The run ends only when that connection is closed |
| Lookups on: the lookup service does not answer, or sends a byte now and then | Template after 2 s, connection closed |
| Lookups on: the service's address is found half a second after the ticket gave up | The service gets no request |
| Lookups on: the AI wants ten at once | Four are sent, the most the app allows today. All are closed at the limit |
| Lookups on: one lookup runs into its own limit, or its data is complete but late | The data is dropped. The AI is told that the lookup failed, and still answers |
| Lookups on: a lookup's own time runs out between connecting and sending | The service gets no request. The AI is told, and still answers |
| Lookups on: the AI's first answer asks for a lookup and is late, but the ticket has time | Template. No lookup, no second request to the AI |
| Something blocks the thread from before the very first ticket until long after its limit, with lookups off or on | Template, 1 s after the limit, reason `expired_before_start`. The run never starts and sends nothing, then or later. The ticket after the block gets an answer |
| The same, but the thread goes on within that second | The run does not start either. Same reason |
| The thread goes on before the limit, and the server does not answer | Template at the limit, reason `provider_error` |
| The block ends at a random moment around the limit, 60 times | The reason always matches whether the run had started |
| The caller gives up right between the run's look at the clock and its start | The run starts, but sends nothing, and the reason is `provider_error` |
| A run ends in the very moment in which the caller gives up | The reason is the time limit, or `expired_before_start` if it had not started. An earlier version logged `CancelledError` |
| Another ticket while an earlier run is stuck in such a block | Template after 1 s, reason `earlier_run_stuck`, nothing sent |
| Two tickets whose connections take seconds to close | Until the second one has ended as well, new tickets are the template |
| The answer comes while the thread is blocked, and the time runs out | Template. The answer is not used |
| A retry falls due while the thread is blocked, and the time runs out | Not sent (OpenAI, Anthropic) |
| The next ticket after any of these, with a good server | Answer |
| Nothing answers at the address, or the TLS handshake is not answered | Template after 4.5 s and three attempts. With Ollama after 1 s and one |
| A proxy takes the connection and does not answer | Template at the limit for the answer, one attempt |
| Ctrl+C (simulated) | Back after 0.2 s, or 1.2 s if the thread is blocked |
| Two silent and two good servers at once | The good ones answer as if they were alone |
| Twelve tickets in a row | No connection left open |
| The module is reloaded, or the thread has ended | The next ticket gets an answer |

- **Each request, as it left,** carried its limits: 5 seconds to connect, and the time left
  for everything else. That held for first attempts, for both retries and for lookups.
- **Removing a rule** broke something every time. That was tried for 32 rules of this design,
  one at a time.
- **The repository's tests** for the agent, the command line and the stream, with F12 and
  F11 merged in: all passed but eight. The eight call a lookup as an ordinary function;
  written for the asynchronous ones, with the same checks, they pass. The tests for the
  LangSmith gateway, tracing, custom headers and the number of requests passed as they are.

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

The [ticket record](ticket_records_design.md) needs three more reasons and no new field. A
ticket has one reason at most. The app goes through this list from the top and records the
first row that applies. Everything else, such as a refused draft, stays as the record has it.

| What happened | Outcome | Reason | Failure |
|---|---|---|---|
| 1. The alert has no source address | `not_asked` | `no_source_address` | |
| 2. The ticket belongs to the rest of a replay, after a time-out | `not_asked` | `earlier_time_out` (new) | |
| 3. The agent cannot be built, for example without a key or a package | `fallback` | `provider_error` | `no_key`, `not_installed` |
| 4. An earlier run was given up and has not ended | `not_asked` | `earlier_run_stuck` (new) | |
| 5. The time is up before the run starts | `not_asked` | `expired_before_start` (new) | |
| 6. The run has started, and a limit ends it or the client gives up on reaching the server | `fallback` | `provider_error` | `timed_out` |

- **The run's start decides between rows 5 and 6.** In the record, the AI was asked if the app
  started a run with the provider, and the run starts with its first step in the background
  thread. Row 5 needs no earlier run and no earlier time-out: the very first ticket can end
  there.
- **Row 3 counts as asked,** although no run starts there either. The provider's setup
  failed, and that is no decision of the app. It also keeps the providers alike: without a
  key, OpenAI's client fails right there, and Anthropic's only after the run has started
  (tried).
- **`not_asked`** means what the record says: no model, no failure and no lookup, and the
  ticket does not count as a request to the provider.
- **A lookup** that runs into a limit is recorded as `no_answer`.

The list of a run's lookups no longer needs a lock, because they all run in one thread.

## Testing

All with the real client libraries and stand-in servers, short limits and synthetic data.
Each new test must fail on today's code, or with the rule it covers taken out.

- **Every row** of the table in [What Was Tried](#what-was-tried), for each provider where
  it makes sense. The network may deliver late what left in time, so three things are tested
  apart:
  1. *Nothing leaves after a limit.* The test stops the run right before a step, waits until
     the limit has passed, and lets the run go on. From that step on, the server must get
     nothing: no byte, and before an attempt to connect no connection either. The time at
     which something arrives proves nothing.
  2. *Everything is closed here.* When the run says that it has ended, each HTTP client of
     its own and each of its connections is closed on this computer.
  3. *The other side notices.* The server sees the end of each connection. This check comes
     after the run's end and may take a few seconds.
- **Connecting:** the limit passes when the address is found, but before the attempt; and
  before the attempt at a second address. The server must see no connection. Also an attempt
  that is cancelled when it is already connected. All of it directly and through both kinds
  of proxy, with every client and a lookup.
- **Lookups:** an address found late, a trickling and a silent service, several at once,
  and a lookup's own limit, before sending and after a complete answer.
- **The route to the lookup services:** both of them, with today's `requests` as the measure,
  for each kind of setting above. Both patterns that the libraries read differently are
  among them.
- **A blocked thread:** a waiting ticket, a retry, a late answer and Ctrl+C, each across
  the block and after it. Two runs that were given up: only the end of the last one lets
  new tickets start.
- **A ticket whose time is up before its run starts.** It is the very first one, so there is
  no earlier run and no earlier time-out. Either the caller gives up first, or the thread
  goes on within the second after the limit; both with lookups off and on. The reason has
  to be `expired_before_start` and not `provider_error`, and neither the AI server nor a
  lookup service may get anything, then or after the block. Once the records exist, the
  outcome has to be `not_asked`, with no model, failure or lookup. Three more cases, right
  beside this one:
  - The run starts just before the limit: `provider_error`, and `timed_out` in the record.
  - The caller gives up between the run's look at the clock and its start: the reason has to
    match what the run then did.
  - The run ends while the caller gives up: the reason stays the time limit.
- **Each request as it is sent:** its limits on the first attempt and on both retries, and
  the check before each step. If a library ever renames a step, or connects without the
  event loop's `sock_connect`, a test has to fail.
- **Connections:** none left open; tickets before and after other asynchronous LangChain
  code for the same address; tickets in parallel; a reloaded module; an ended thread.
- **Searches for an address:** many tickets for a name that is never found need one thread,
  another name still works, the program ends at once, and tickets work again once the
  system answers.
- **HTTPS:** a known and an unknown authority, and every proxy case above, for the AI. The
  test makes its own certificates.
- **Certificates on both connections:** a proxy that uses TLS itself and the server behind
  it, from two authorities. `SSL_CERT_FILE` against `REQUESTS_CA_BUNDLE` and
  `CURL_CA_BUNDLE`, where each names the one authority, the other, both or a missing file.
  Today's code is the measure, for the lookups and for each AI client.
- **The rules that exist today,** on the asynchronous path: redirects, the LangSmith
  gateway, tracing, the request and lookup counts, custom headers, and the fallback for
  every error. The reviews of these rules covered the ordinary path only.
- **The setting:** missing, valid, too small, too large, not a number, `nan` and `inf`; the
  warning does not repeat it.
- **The consumer:** its allowance is longer than the ticket's limit for each provider, with
  lookups on and off, and for the largest setting.
- **A replay:** one time-out switches the rest to the template and shows the sentence, in
  the console and on the command line, also if the run never started; another error does
  not; the next replay asks again. After a time-out, an alert without a source address
  gives `no_source_address`, and the alert after it `earlier_time_out`.

CI runs these on Linux. The throwaway version ran only on Windows, with both kinds of event
loop that Python has there.

## Rollout

One branch, after F12 and F11 are merged, because they change the same file: the code, its
tests, `requirements.in` with its locks, `docker-compose.yml` and the README. It installs no
new package and changes no stored data, so reverting the merge undoes it.

Before the merge, the finished code also has to write a few tickets with a real Ollama
server, because the throwaway version met only stand-in servers. Llama 3.1 is enough for
that, and needs no download on this computer. The owner should also run one real lookup of
each kind, because the header that names the client changes. AbuseIPDB needs a key.

## Decisions

For the owner. The recommendations follow the four reviews, and the last one keeps them all:

- **D1 The values.** Those in the table, for one person at a time. Before Mistral was
  measured, the plan was to raise Ollama's 300 seconds if a ticket needed more than half of
  them. The slowest took 146, just under half, so they stay. Whoever lets Ollama write
  several tickets at once should measure and use [the setting](#the-setting). A higher limit
  for everyone would only make each person wait longer when the server hangs.
- **D2 The method.** Option F2, about 325 more lines in `src/agent.py`. Not option C, whose
  requests go on after the limit.
- **D3 Retries.** Keep the clients' own: at most two more, only with lookups off, and only
  in the time that is left. LangChain's retry middleware ignores the wait a provider asks
  for: it sent three requests within 1.7 seconds to a server that asked for 60 seconds.
- **D4 The setting.** One for both limits, as described. Fixed values would be simpler, but
  a slow computer could then never finish a ticket.
- **D5 A replay with a dead server.** After a time-out, use the template for the rest of
  that replay and say so. The cost: one slow answer then decides for all the others. The
  alternative is to let each ticket wait for its own limit.
