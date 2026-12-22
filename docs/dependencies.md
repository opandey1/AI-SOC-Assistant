# Dependencies: Python, Locks, Audits and Updates

How the project pins, checks and updates its dependencies. The README's
[Quickstart](../README.md#quickstart) has the install commands; this page has the detail
and the history behind them.

## Supported Python

Use CPython **3.11 or 3.12**. Other versions are not part of the supported or CI-tested matrix. Python 3.10 was dropped on 6 December 2026: it reached end of life on 1 October 2026, and the pinned Streamlit 1.68 and Pillow 13 need 3.11 or later. The locked numpy 1.26.4 has no build for 3.13 or later.

Name the version when you create the environment: a bare `python` may be a newer Python
(on Windows, often the Microsoft Store's). Use `3.11` in place of `3.12` for Python 3.11.

To switch Python versions, replace `.venv` rather than running `venv` over it. Running
`venv` over an existing environment changes its Python but keeps the packages built for
the old one, so numpy and most other compiled packages fail to load. The console then
stops with a message naming the mismatch, and `python -m pip check` reports those packages
as not supported on this platform.

To replace it without losing it, from the project folder:

1. Choose the CPython 3.12 or 3.11 to build with and note its full path (`py -0p` lists
   the ones the Python launcher knows, if it is installed).
2. Move the old environment aside under a name nothing uses yet, and stop if that fails:
   `Rename-Item .venv .venv-old` in PowerShell, which refuses a name that is taken, or
   `test ! -e .venv-old && mv .venv .venv-old` elsewhere, since a plain `mv` would move
   `.venv` into an existing folder of that name.
3. Create the new one with that Python (`<full path> -m venv .venv`), install the lock with
   the new environment's own Python
   (`.venv\Scripts\python.exe -m pip install -r requirements.txt` on Windows,
   `.venv/bin/python` elsewhere) and check it with `-m scripts.check_environment`.
4. Start the console with the new environment's Python. Delete the old environment only
   once the check reports no problems and the console runs; to go back instead, delete the
   new `.venv` and rename the old one back.

The console's message gives these steps itself, worked out from files alone
(`src/python_support.py`): the stopped console starts no other program, and each command
it names is for you to run. If the numpy record that loaded is not in the running
interpreter's own site-packages (PYTHONPATH, a `.pth` file or the user site-packages put
it there), the environment needs no change: remove that setting and start again. If
another Python started the console and the project's `.venv` records a supported Python
with a matching numpy, it says to check that environment and use it. If the running
`.venv` and its own files disagree, or the record's place cannot be told, it says to check
from a new shell without Python settings first. An environment is replaced only when its
own files, or the unsupported Python running it, show that it cannot work. The message
then names the Python running now by its full path, only if both that path and the file it
resolves to lie outside the environment, or asks for one; and it picks a backup name that
nothing uses yet (`.venv-old`, then `.venv-old-2` and so on). A test starts the console in
a fresh process where numpy, pandas and PyArrow cannot load and no program may start while
it runs, and checks that it stops with this message before it tries any of them.

`python -m scripts.check_environment` also names each package record whose metadata it
cannot use, with what to do, and fails with or without `--exact`: a `METADATA` file that is
not UTF-8, cannot be opened or is empty, or that names no package, no version or one that
cannot be read, wherever the record lies (a ZIP archive on Python's path included). Python
would read a `PKG-INFO` beside a `METADATA` it cannot open or that is empty, so the check
reports that `METADATA` rather than trust the other file. pip fails on a `METADATA` that is
not UTF-8 as well (`pip list` and `--force-reinstall` alike), so the check says to replace
the environment as above rather than reinstall. A file that another program holds open is
to be released first, and a record outside the environment's own site-packages is to be
taken off Python's path. When numpy's record has wheel tags, the console compares them
with the running Python; a match does not establish that numpy will load. Its message gives
the version Python's metadata reader supplies, which can come from that `PKG-INFO`, and
leaves it out when there is none or numpy's `METADATA` is not UTF-8.

`requirements.txt` is a lock: it fixes every runtime package at one version, for local
installs, CI and Docker alike. `python -m scripts.check_environment` tells you whether an
environment matches it. To change a version, see [Updating dependencies](#updating-dependencies) below.

## Dependency advisories

CI runs a **blocking** dependency audit through a reviewed gate:

```bash
python -m scripts.audit_dependencies
```

It runs `pip-audit --strict` on a lock, `requirements.txt` by default, and fails on any
advisory that is not accepted in [`pip-audit-accepted.txt`](../pip-audit-accepted.txt), where an
acceptance covers one package and one advisory ID or alias. It also fails when
pip-audit cannot audit a dependency, leaves out a locked package, or returns a report
that is incomplete or contradicts its exit status. A list with entries needs a
review-by date, and the build fails on every run after it, so acceptances cannot
quietly become permanent. CI runs it on the runtime lock and on the locks of the test
and browser tools (`--requirement requirements-dev.txt`, `requirements-browser.txt`).
On 22 December 2026 the runtime lock reports one advisory, accepted until 15 January 2027;
the other two locks report none.

- **Pillow 13.0.0: one advisory accepted.**
  [GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)
  (CVE-2026-137940, medium) was published on 22 December 2026: dividing the smallest
  32-bit integer by -1 with Pillow's ImageMath, or taking that remainder, crashes the
  process. Every release up to 13.0.0 is affected and none has the fix, which was
  [merged upstream](https://github.com/python-pillow/Pillow/pull/10641) on 27 November;
  the next scheduled release is on 2 January 2027. Nothing in this repository or in the
  packages the locks install uses ImageMath, and the console takes no images, so the
  owner accepted it until 15 January 2027. When a release has the fix, pin it in
  `requirements.in`, regenerate the locks and remove the entry. The image scan does not
  read this list: it fails once Grype's data names a fixed release, which will prompt
  that upgrade.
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
- **Pillow 12.3.0: cleared.** Its 42 advisories are fixed only in Pillow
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

## Updating dependencies

[`requirements.in`](../requirements.in) lists the packages the code uses directly.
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
