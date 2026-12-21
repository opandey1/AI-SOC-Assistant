"""A file that cannot be opened, for tests of records whose metadata cannot be read."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest


@contextmanager
def unopenable(path: Path) -> Iterator[None]:
    """While the block runs, opening ``path`` fails with PermissionError.

    On Windows the file is held open with no sharing, as another program can hold it. On
    POSIX it loses every permission; root opens it anyway, so the test is skipped there.
    """

    if os.name == "nt":
        import _winapi

        generic_read, no_sharing, open_existing = 0x80000000, 0, 3
        handle = _winapi.CreateFile(str(path), generic_read, no_sharing, 0, open_existing, 0, 0)
        try:
            yield
        finally:
            _winapi.CloseHandle(handle)
        return
    if os.geteuid() == 0:
        pytest.skip("root opens a file whatever its permissions")
    path.chmod(0)
    try:
        yield
    finally:
        path.chmod(0o600)
