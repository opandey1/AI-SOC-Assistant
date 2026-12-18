"""Copied into a test workspace as ``sitecustomize.py``, which Python imports as it starts.

It logs steps that a test cannot see from outside. Where there is no database write
to hold, a test can pause a particular call. The application's files stay unmodified.
"""

import time
from functools import wraps
from pathlib import Path

from src import ingest, runtime
from src.feedback import FeedbackStore
from src.model_registry import ModelRegistry

LOG = Path(__file__).with_name("steps.log")


def log_before(owner, name, step):
    original = getattr(owner, name)
    calls = 0

    @wraps(original)
    def logged(*args, **kwargs):
        nonlocal calls
        calls += 1
        hold = LOG.with_name(f"hold-{step}-{calls}")
        with LOG.open("a", encoding="utf-8") as log:
            log.write(f"{step}\n")
        deadline = time.monotonic() + 30
        while hold.exists():
            if time.monotonic() > deadline:
                raise TimeoutError(f"Test did not release {step}")
            time.sleep(0.02)
        return original(*args, **kwargs)

    setattr(owner, name, logged)


# Each run looks for the dataset once, after the callbacks of the change that started it.
log_before(ingest, "resolve_dataset_paths", "run")
log_before(FeedbackStore, "record_review", "saving")
log_before(runtime, "build_runtime", "loading")
log_before(runtime, "analyze_raw_connection", "scoring")
log_before(FeedbackStore, "log_analysis", "ticket")
log_before(ModelRegistry, "create_candidate", "training")
