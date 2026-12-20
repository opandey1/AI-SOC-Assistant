"""Copied into a test workspace as ``sitecustomize.py``, which Python imports as it starts.

It logs steps that a test cannot see from outside. Where there is no database write
to hold, a test can pause a particular call. The application's files stay unmodified.
"""

import threading
import time
from functools import wraps
from pathlib import Path

from src import ingest, runtime
from src.console_operation import Operation, Training
from src.feedback import FeedbackStore
from src.model_registry import ModelRegistry

LOG = Path(__file__).with_name("steps.log")


def log(step):
    with LOG.open("a", encoding="utf-8") as steps:
        steps.write(f"{step}\n")


def pause(step, number):
    """Log the step, then wait while the test keeps hold-<step>-<number>."""

    hold = LOG.with_name(f"hold-{step}-{number}")
    log(step)
    deadline = time.monotonic() + 30
    while hold.exists():
        if time.monotonic() > deadline:
            raise TimeoutError(f"Test did not release {step}")
        time.sleep(0.02)


def log_before(owner, name, step):
    original = getattr(owner, name)
    calls = 0

    @wraps(original)
    def logged(*args, **kwargs):
        nonlocal calls
        calls += 1
        pause(step, calls)
        return original(*args, **kwargs)

    setattr(owner, name, logged)


def log_training_claims():
    """Log "claimed" when a press has taken a training request, before any work starts.

    It can be held like any step. "settled" follows once that request has an outcome,
    which the console records even if Streamlit stops the run that claimed it.
    """

    original = Operation.claim
    calls = 0

    @wraps(original)
    def claim(self, request):
        nonlocal calls
        claimed = original(self, request)
        if claimed and isinstance(request, Training):
            calls += 1
            pause("claimed", calls)
            threading.Thread(target=log_when_settled, args=(request,), daemon=True).start()
        return claimed

    Operation.claim = claim


def log_when_settled(request):
    if request.done.wait(timeout=60):
        log("settled")


# Each run looks for the dataset once, after the callbacks of the change that started it.
log_before(ingest, "resolve_dataset_paths", "run")
log_before(FeedbackStore, "record_review", "saving")
log_before(runtime, "build_runtime", "loading")
log_before(runtime, "analyze_raw_connection", "scoring")
log_before(FeedbackStore, "log_analysis", "ticket")
log_before(ModelRegistry, "create_candidate", "training")
log_training_claims()
