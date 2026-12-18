"""Copied into a test workspace as ``sitecustomize.py``, which Python imports as it starts.

It logs two steps of the console that a test cannot see from outside, so that the test can
act at that moment instead of sleeping. The application's own files stay unmodified.
"""

from functools import wraps
from pathlib import Path

from src import ingest
from src.feedback import FeedbackStore

LOG = Path(__file__).with_name("steps.log")


def log_before(owner, name, step):
    original = getattr(owner, name)

    @wraps(original)
    def logged(*args, **kwargs):
        with LOG.open("a", encoding="utf-8") as log:
            log.write(f"{step}\n")
        return original(*args, **kwargs)

    setattr(owner, name, logged)


# Each run looks for the dataset once, after the callbacks of the change that started it.
log_before(ingest, "resolve_dataset_paths", "run")
log_before(FeedbackStore, "record_review", "saving")
