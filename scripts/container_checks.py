"""Checks that run inside the application container, for scripts/smoke_test_container.py.

The smoke test mounts this directory read-only at /app/scripts and runs, from /app:

  python -m scripts.container_checks console   score dataset row 0 in the analyst console
  python -m scripts.container_checks volumes   report the user, the folders' mounts and
                                               which folders it can write

Each prints one JSON object as its last line of output. `console` exits 1 if the console
raises, shows an error or stores no alert ticket; `volumes` only reports, and the smoke
test decides what is acceptable.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

MOUNTINFO = Path("/proc/self/mountinfo")
FOLDERS = ("state", "models", "data")


class CheckFailed(Exception):
    """The console did not score and store the connection."""


def network_interfaces() -> list[str]:
    """Network interfaces this process can see; only 'lo' when networking is disabled."""

    directory = Path("/sys/class/net")
    return sorted(entry.name for entry in directory.iterdir()) if directory.is_dir() else []


def writable(directory: Path) -> bool:
    """Whether this user can create a file in the directory."""

    try:
        with tempfile.NamedTemporaryFile(dir=directory):
            return True
    except OSError:
        return False


def mount_flags(mountinfo: str) -> dict[str, str]:
    """The read/write flag ('ro' or 'rw') of each mount point in /proc/self/mountinfo text.

    Field 5 is the mount point, with spaces and similar characters written as octal
    escapes, and field 6 the mount's own options, which start with the flag. A point with
    more than one mount is reported as 'stacked': which mount is in use follows from the
    mount tree, not from the order of the rows, and the smoke test needs one answer.
    """

    flags: dict[str, str] = {}
    for line in mountinfo.splitlines():
        fields = line.split()
        if len(fields) > 5:
            point = re.sub(r"\\([0-7]{3})", lambda escape: chr(int(escape[1], 8)), fields[4])
            flags[point] = "stacked" if point in flags else fields[5].split(",")[0]
    return flags


def mounts(root: Path, mountinfo: Path = MOUNTINFO) -> dict[str, str | None]:
    """How state, models and data are mounted: 'ro', 'rw', 'stacked', or None if the folder
    is not a mount point."""

    flags = mount_flags(mountinfo.read_text(encoding="utf-8")) if mountinfo.exists() else {}
    return {name: flags.get((root / name).as_posix()) for name in FOLDERS}


def volumes(root: Path) -> dict[str, Any]:
    """Who this process runs as, how the application's folders are mounted, and which of
    them it can write. A failed write alone does not show a read-only mount: the host
    folder's permissions can refuse the write too."""

    database = root / "state" / "soc_feedback.db"
    return {
        "uid": os.geteuid() if hasattr(os, "geteuid") else None,
        "mounts": mounts(root),
        "writable": {name: writable(root / name) for name in FOLDERS},
        "database_owner": database.stat().st_uid if database.exists() else None,
    }


def _raise_on_errors(app: Any, stage: str) -> None:
    problems = [str(element.value) for element in app.exception]
    problems += [str(element.value) for element in app.error]
    if problems:
        raise CheckFailed(f"The console failed during {stage}: {problems}")


def console(root: Path, *, timeout: float = 180) -> dict[str, Any]:
    """Score the default dataset row through the console script, as the Triage page does.

    Streamlit's AppTest runs the real streamlit_app.py: the dataset comes from root/data and
    the ticket goes to root/state/soc_feedback.db. AppTest does not use the web server; the
    smoke test checks that separately.
    """

    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file(str(root / "streamlit_app.py"), default_timeout=timeout)
    app.run()
    _raise_on_errors(app, "start-up")
    app.button(key="triage_submit").click().run()
    _raise_on_errors(app, "scoring")
    analysis = app.session_state["last_analysis"]
    ticket_id = app.session_state["last_ticket_id"]
    if analysis is None or ticket_id is None:
        raise CheckFailed("The console finished without a scored alert and a stored ticket.")
    return {
        "verdict": analysis.verdict,
        "predicted_class": analysis.predicted_class,
        "ticket_id": ticket_id,
        "network_interfaces": network_interfaces(),
        "mounts": mounts(root),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("check", choices=["console", "volumes"])
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="the application folder")
    args = parser.parse_args(argv)
    try:
        result = console(args.root) if args.check == "console" else volumes(args.root)
    except CheckFailed as exc:
        print(exc)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
