"""The Python versions this project supports, checked before any compiled package loads.

numpy reports any failure to load its compiled core as "you should not try to import
numpy from its source directory". The usual cause is a ``.venv`` whose Python no longer
matches the packages installed in it: running ``python -m venv .venv`` over an existing
environment switches its interpreter but keeps the packages built for the old one. The
console calls :func:`environment_problem` before it imports pandas and shows the real
reason instead; ``scripts/check_environment.py`` reports it too.

The reason comes with a way out this computer can follow (:func:`way_out`). Only when there
is a problem does it look at other interpreters: the project's ``.venv`` if another
environment is running, then each CPython 3.12 or 3.11 that the ``py`` launcher lists or
that ``python3.12`` and ``python3.11`` name on PATH. Each one runs this file in isolated
mode and reports its version, its numpy and its own problem (the end of this file). The
``py`` launcher is only asked for its list, which installs nothing.

Only the standard library is imported here, so the check works when numpy cannot load.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

SUPPORTED = ((3, 11), (3, 12))
PROJECT_ROOT = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"
PROBE_SECONDS = 10

# The path that ends a line of `py -0p`, the launcher's list of the Pythons it knows:
# " -V:3.12 *        C:\Users\me\AppData\Local\Programs\Python\Python312\python.exe"
LISTED_PATH = re.compile(r"([A-Za-z]:\\.*\.exe|\\\\.*\.exe)\s*$", re.IGNORECASE)

REUSED = (
    "Running `python -m venv .venv` over an existing environment changes its Python but "
    "keeps the packages installed for the old one."
)


@dataclass(frozen=True)
class Interpreter:
    """A CPython 3.12 or 3.11 that can create the project's environment."""

    command: str  # as the reader types it: "py -3.12", "python3.12" or a quoted path
    version: tuple[int, int]

    @property
    def name(self) -> str:
        return f"Python {self.version[0]}.{self.version[1]}"


def numpy_build() -> tuple[str, set[str]] | None:
    """numpy's version and the Python tags of the wheel it was installed from.

    None when numpy is not installed, or when its metadata records no wheel tags (a conda
    or source install): then there is nothing to compare.
    """

    try:
        distribution = metadata.distribution("numpy")
    except metadata.PackageNotFoundError:
        return None
    pythons: set[str] = set()
    for line in (distribution.read_text("WHEEL") or "").splitlines():
        if line.startswith("Tag:"):
            # "cp312-cp312-win_amd64"; a compressed tag set joins alternatives with dots.
            pythons.update(line.split(":", 1)[1].strip().split("-")[0].split("."))
    return (distribution.version, pythons) if pythons else None


def _describe(tag: str) -> str:
    """cp312 as Python 3.12; any other tag as it is."""

    digits = tag[2:]
    if tag.startswith("cp") and digits.isdigit() and len(digits) >= 2:
        return f"Python {digits[0]}.{digits[1:]}"
    return tag


def interpreter_problem(
    version_info: tuple[int, ...] | None = None, implementation: str | None = None
) -> str | None:
    """Why this interpreter cannot run the project, or None when it can.

    Both arguments default to the running interpreter; the tests pass others.
    """

    major, minor = (version_info or sys.version_info)[:2]
    running = f"Python {major}.{minor}"
    if (major, minor) not in SUPPORTED:
        return (
            f"This environment runs {running} (`{sys.executable}`). AI-SOC-Assistant "
            "supports Python 3.11 and 3.12, the versions its locked packages are tested "
            "with."
        )
    if (implementation or sys.implementation.name) != "cpython":
        return None  # the tags below are CPython's; the README asks for CPython anyway
    build = numpy_build()
    if build is None:
        return None
    version, pythons = build
    if f"cp{major}{minor}" in pythons or any(tag.startswith("py") for tag in pythons):
        return None
    built_for = " and ".join(sorted(_describe(tag) for tag in pythons))
    return (
        f"This environment runs {running}, but its numpy {version} was installed for "
        f"{built_for}, so it cannot load."
    )


def environment_problem(
    version_info: tuple[int, ...] | None = None, implementation: str | None = None
) -> str | None:
    """Why this interpreter cannot run the project and what to do, or None when it can."""

    problem = interpreter_problem(version_info, implementation)
    return f"{problem} {way_out()}" if problem else None


def way_out(venv: Path | None = None, windows: bool = WINDOWS) -> str:
    """What to do on this computer, as one paragraph.

    It never asks for ``.venv`` to be deleted while that environment still works, nor before
    a Python that can create it again has been found or installed. pip and the console run
    with the environment's own Python, so nothing depends on activating it.
    """

    venv = PROJECT_ROOT / ".venv" if venv is None else venv
    own = r".venv\Scripts\python.exe" if windows else ".venv/bin/python"
    install = f"`{own} -m pip install -r requirements.txt`"
    start = f"`{own} -m streamlit run streamlit_app.py`"
    exists = venv.exists()
    if exists and not _runs_in(venv):
        report = probe(venv / ("Scripts/python.exe" if windows else "bin/python"))
        version = _supported_cpython(report)
        if version and report.get("problem") is None:
            name = f"Python {version[0]}.{version[1]}"
            if report.get("numpy") is None:
                return (
                    f"The project's `.venv` has {name} but no numpy yet. From the project "
                    f"folder, install the lock with that environment's own Python, {install}, "
                    f"and start the console with {start}."
                )
            return (
                f"The project's `.venv` has {name} and a numpy built for it, so use that "
                f"environment: from the project folder, {start} starts the console."
            )
    make = "delete `.venv` and create it again" if exists else "create `.venv`"
    then = (
        f"Then install the lock with the new environment's own Python, {install}, and start "
        f"the console with {start}."
    )
    found = find_python(windows)
    if found is None:
        where = "through the `py` launcher or on PATH" if windows else "on PATH"
        create = "py -3.12" if windows else "python3.12"
        advice = (
            f"No CPython 3.12 or 3.11 was found {where}, so install CPython 3.12 first. "
            f"After that, from the project folder, {make} with it: "
            f"`{create} -m venv .venv`. {then}"
        )
    else:
        advice = (
            f"From the project folder, {make} with {found.name}: "
            f"`{found.command} -m venv .venv`. {then}"
        )
    return f"{advice} {REUSED}" if exists else advice


def find_python(windows: bool = WINDOWS) -> Interpreter | None:
    """The newest CPython 3.12 or 3.11 here that can create the environment, or None.

    For one version, the ``py`` launcher (Windows) comes first, then ``python3.12`` or
    ``python3.11`` on PATH, then the Python the running environment is based on.
    """

    found: list[Interpreter] = []
    launcher = shutil.which("py") if windows else None
    listed = listed_by_py(launcher) if launcher else []
    for path in listed:
        version = _supported_cpython(probe(path))
        if version:
            found.append(Interpreter(f"py -{version[0]}.{version[1]}", version))
    for name in ("python3.12", "python3.11"):
        path = shutil.which(name)
        version = _supported_cpython(probe(path)) if path else None
        if version:
            found.append(Interpreter(name, version))
    base = running_base(windows)
    if base:
        found.append(base)
    return max(found, key=lambda interpreter: interpreter.version, default=None)


def running_base(
    windows: bool = WINDOWS,
    version_info: tuple[int, ...] | None = None,
    implementation: str | None = None,
) -> Interpreter | None:
    """The Python the running environment is based on, if it is CPython 3.11 or 3.12.

    It can create the environment again when only numpy was installed for another Python.
    The version arguments default to the running interpreter; the tests pass others.
    """

    running = tuple((version_info or sys.version_info)[:2])
    if running not in SUPPORTED or (implementation or sys.implementation.name) != "cpython":
        return None
    base = getattr(sys, "_base_executable", None) or sys.executable
    return Interpreter(_command(base, windows), running)


def listed_by_py(launcher: str) -> list[str]:
    """The interpreters the ``py`` launcher lists (``py -0p``).

    A list launches nothing, so it cannot install a missing Python, which a launch through
    the Python install manager can do when no runtime is installed yet. Each interpreter
    is then run by its own path.
    """

    try:
        completed = subprocess.run(
            [launcher, "-0p"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=PROBE_SECONDS,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    lines = completed.stdout.splitlines()
    return [match.group(1) for match in map(LISTED_PATH.search, lines) if match]


def probe(executable: str | os.PathLike[str]) -> dict | None:
    """What an interpreter reports when it runs this file, or None when it cannot run it.

    Isolated mode keeps PYTHON* variables, the user's site-packages and the working
    directory out, so the report is the interpreter's own.
    """

    try:
        completed = subprocess.run(
            [os.fspath(executable), "-I", str(Path(__file__).resolve())],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=PROBE_SECONDS,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    lines = completed.stdout.strip().splitlines()
    if completed.returncode or not lines:
        return None
    try:
        report = json.loads(lines[-1])
    except ValueError:
        return None
    return report if isinstance(report, dict) else None


def _supported_cpython(report: dict | None) -> tuple[int, int] | None:
    """The version a probed interpreter reported, if it is CPython 3.11 or 3.12."""

    if not report or report.get("implementation") != "cpython":
        return None
    try:
        version = tuple(int(part) for part in report.get("version", [])[:2])
    except (TypeError, ValueError):
        return None
    return version if version in SUPPORTED else None


def _runs_in(venv: Path) -> bool:
    """Whether the running interpreter is the one in ``venv``."""

    try:
        return Path(sys.prefix).samefile(venv)
    except OSError:
        return False


def _command(path: str, windows: bool) -> str:
    """An interpreter's path as a command in PowerShell (Windows) or a POSIX shell."""

    if windows:
        return "& '" + path.replace("'", "''") + "'"
    return shlex.quote(path)


def _numpy_version() -> str | None:
    try:
        return metadata.version("numpy")
    except metadata.PackageNotFoundError:
        return None


if __name__ == "__main__":
    # What probe() reads from another interpreter.
    print(
        json.dumps(
            {
                "version": list(sys.version_info[:2]),
                "implementation": sys.implementation.name,
                "numpy": _numpy_version(),
                "problem": interpreter_problem(),
            }
        )
    )
