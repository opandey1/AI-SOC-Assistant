"""The Python versions this project supports, checked before any compiled package loads.

numpy reports any failure to load its compiled core as "you should not try to import
numpy from its source directory". The usual cause is a ``.venv`` whose Python no longer
matches the packages installed in it: running ``python -m venv .venv`` over an existing
environment switches its interpreter but keeps the packages built for the old one. The
console calls :func:`environment_problem` before it imports pandas and shows the real
reason instead; ``scripts/check_environment.py`` reports it too.

The reason ends with what to do (:func:`way_out`), worked out from files alone: the
running interpreter's own facts, the project's ``.venv/pyvenv.cfg`` and numpy record, and
where the numpy record that was found lies. No other program is run to learn more, so a
stopped console executes nothing; the commands it names are for the operator to run. An
environment is replaced only when its own files show that it cannot work, and it is moved
aside, not deleted, until the new one has been checked.

Only the standard library is imported here, so the check works when numpy cannot load.
"""

from __future__ import annotations

import os
import shlex
import sys
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path, PurePath

SUPPORTED = ((3, 11), (3, 12))
PROJECT_VENV = Path(__file__).resolve().parents[1] / ".venv"
WINDOWS = os.name == "nt"


@dataclass(frozen=True)
class Venv:
    """The project's environment as its own files describe it. Nothing in it is run."""

    state: str  # "missing", "unreadable", "damaged", "no numpy" or "usable"
    detail: str = ""  # for "unreadable" and "damaged": what its files show
    version: tuple[int, int] | None = None


@dataclass(frozen=True)
class Interpreter:
    """A CPython 3.11 or 3.12 that can create the project's environment."""

    path: str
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
    return _build(distribution)


def _build(distribution: metadata.Distribution) -> tuple[str, set[str]] | None:
    pythons: set[str] = set()
    for line in (distribution.read_text("WHEEL") or "").splitlines():
        if line.startswith("Tag:"):
            # "cp312-cp312-win_amd64"; a compressed tag set joins alternatives with dots.
            pythons.update(line.split(":", 1)[1].strip().split("-")[0].split("."))
    return (distribution.version, pythons) if pythons else None


def _matches(version: tuple[int, int], pythons: set[str]) -> bool:
    """Whether a build with these tags loads on this Python version."""

    return f"cp{version[0]}{version[1]}" in pythons or any(tag.startswith("py") for tag in pythons)


def _describe(tag: str) -> str:
    """cp312 as Python 3.12; any other tag as it is."""

    digits = tag[2:]
    if tag.startswith("cp") and digits.isdigit() and len(digits) >= 2:
        return f"Python {digits[0]}.{digits[1:]}"
    return tag


def _built_for(pythons: set[str]) -> str:
    return " and ".join(sorted(_describe(tag) for tag in pythons))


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
    if build is None or _matches((major, minor), build[1]):
        return None
    return (
        f"This environment runs {running}, but its numpy {build[0]} was installed for "
        f"{_built_for(build[1])}, so it cannot load."
    )


def environment_problem(
    version_info: tuple[int, ...] | None = None, implementation: str | None = None
) -> str | None:
    """Why this interpreter cannot run the project and what to do, or None when it can."""

    problem = interpreter_problem(version_info, implementation)
    return f"{problem} {way_out()}" if problem else None


def way_out(venv: Path | None = None, windows: bool = WINDOWS) -> str:
    """What to do about the problem, from what the files here show. Nothing is run."""

    venv = PROJECT_VENV if venv is None else venv
    numpy_problem = tuple(sys.version_info[:2]) in SUPPORTED  # else the version is the problem
    return advise(
        project=read_venv(venv),
        running_here=_runs_in(venv),
        outside=numpy_outside_environment() if numpy_problem else None,
        base=independent_base(venv),
        pythonpath=os.environ.get("PYTHONPATH", ""),
        windows=windows,
    )


def advise(
    *,
    project: Venv,
    running_here: bool,
    outside: Path | None,
    base: Interpreter | None,
    pythonpath: str = "",
    windows: bool = WINDOWS,
) -> str:
    """The advice for one situation, as text; it reads nothing, so each case is testable.

    project: the project's environment, read from its files; running_here: whether it is
    the one running; outside: the folder of the numpy record that was found, when that is
    outside the running environment; base: an independent Python that can create a new
    environment; pythonpath: the PYTHONPATH setting.
    """

    own = r".venv\Scripts\python.exe" if windows else ".venv/bin/python"
    check = f"`{own} -m scripts.check_environment`"
    start = f"`{own} -m streamlit run streamlit_app.py`"
    install = f"`{own} -m pip install -r requirements.txt`"
    if outside is not None:
        source = (
            "PYTHONPATH adds that folder"
            if _on_pythonpath(outside, pythonpath)
            else "something adds that folder to Python's path: PYTHONPATH, a .pth file or the "
            "user site-packages"
        )
        return (
            f"That numpy record is in `{outside}`, outside this environment, and {source}. "
            "The environment itself needs no change: remove what adds that folder, or open a "
            "new shell without it, and start the console again."
        )
    if running_here:
        return f"This is the project's `.venv`. {_replace(base, windows)}"
    if project.state == "missing":
        return f"There is no project `.venv` yet. {_create(base, windows)}"
    name = "" if project.version is None else f"Python {project.version[0]}.{project.version[1]}"
    if project.state == "usable":
        return (
            f"The project's `.venv` records {name} and a numpy built for it, so nothing needs "
            f"deleting. From the project folder, check it with {check}, and if that reports "
            f"no problems, start the console with {start}."
        )
    if project.state == "no numpy":
        return (
            f"The project's `.venv` records {name} but has no numpy yet. From the project "
            f"folder, install the lock with its own Python, {install}, check it with {check} "
            f"and start the console with {start}."
        )
    if project.state == "unreadable":
        lead = "Only if that cannot run or reports a problem, replace it without losing it."
        return (
            f"The project's `.venv` {project.detail}, so it is kept as it is. From the project "
            f"folder, check it with {check}. {_replace(base, windows, lead)}"
        )
    return f"The project's `.venv` {project.detail}. {_replace(base, windows)}"


def _steps(base: Interpreter | None, windows: bool) -> list[str]:
    """Create the environment, install the lock, check it and start the console."""

    own = r".venv\Scripts\python.exe" if windows else ".venv/bin/python"
    if base is not None:
        command = _command(base.path, windows)
        create = f"Create a new one with this {base.name}: `{command} -m venv .venv`."
    else:
        find = (
            "`py -0p` lists the ones the Python launcher knows, if it is installed"
            if windows
            else "`command -v python3.12 python3.11` shows the ones on PATH"
        )
        placeholder = r"& 'C:\path\to\python.exe'" if windows else "/path/to/python3.12"
        create = (
            f"Create a new one with a CPython 3.12 or 3.11, named by its full path ({find}; "
            f"if there is none, install CPython 3.12 first): `{placeholder} -m venv .venv`."
        )
    return [
        create,
        f"Install the lock with its own Python, `{own} -m pip install -r requirements.txt`, "
        f"and check it with `{own} -m scripts.check_environment`.",
        f"Start the console with `{own} -m streamlit run streamlit_app.py`.",
    ]


def _numbered(steps: list[str]) -> str:
    return "\n".join(f"{number}. {step}" for number, step in enumerate(steps, 1))


def _create(base: Interpreter | None, windows: bool) -> str:
    return f"From the project folder:\n\n{_numbered(_steps(base, windows))}"


def _replace(
    base: Interpreter | None, windows: bool, lead: str = "Replace it without losing it."
) -> str:
    """Replace the environment, keeping the old one until the new one works."""

    aside = "Rename-Item .venv .venv-old" if windows else "mv .venv .venv-old"
    steps = [f"Move the old environment aside: `{aside}`.", *_steps(base, windows)]
    return (
        f"{lead} Stop the console if it is running, then, from the project folder:\n\n"
        f"{_numbered(steps)}\n\nDelete `.venv-old` once the console runs. "
        "If the new environment does not work, delete it and rename `.venv-old` back to `.venv`."
    )


def read_venv(venv: Path) -> Venv:
    """What the environment's own files say: its ``pyvenv.cfg`` and its numpy record."""

    if not venv.exists():
        return Venv("missing")
    config = _config(venv / "pyvenv.cfg")
    version = _version(config.get("version") or config.get("version_info") or "")
    if version is None:
        return Venv("unreadable", "has no `pyvenv.cfg` that names its Python version")
    name = f"Python {version[0]}.{version[1]}"
    if version not in SUPPORTED:
        return Venv("damaged", f"records {name}, which this project does not support", version)
    home = config.get("home")
    if home and _gone(Path(home)):
        return Venv(
            "damaged", f"records a base Python in `{home}`, which is no longer there", version
        )
    record = _numpy_in(venv, version)
    if record is None:
        return Venv("no numpy", version=version)
    build = _build(record)
    if build is not None and not _matches(version, build[1]):
        return Venv(
            "damaged",
            f"records {name}, but its numpy {build[0]} was installed for {_built_for(build[1])}",
            version,
        )
    return Venv("usable", version=version)


def _config(path: Path) -> dict[str, str]:
    """The ``key = value`` lines of a ``pyvenv.cfg``; empty when it cannot be read."""

    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return {}
    config = {}
    for line in text.splitlines():
        key, separator, value = line.partition("=")
        if separator:
            config[key.strip().lower()] = value.strip()
    return config


def _version(text: str) -> tuple[int, int] | None:
    """(3, 12) from "3.12.14" or "3.12.14.final.0"."""

    parts = text.split(".")
    if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
        return int(parts[0]), int(parts[1])
    return None


def _numpy_in(venv: Path, version: tuple[int, int]) -> metadata.Distribution | None:
    """numpy's record in the environment's own site-packages (Windows or POSIX layout)."""

    for site in (
        venv / "Lib" / "site-packages",
        venv / "lib" / f"python{version[0]}.{version[1]}" / "site-packages",
    ):
        if site.is_dir():
            found = next(iter(metadata.distributions(name="numpy", path=[str(site)])), None)
            if found is not None:
                return found
    return None


def numpy_outside_environment() -> Path | None:
    """The folder of the numpy record that was found, when it lies outside this environment.

    PYTHONPATH, a ``.pth`` file or the user site-packages can put one there; then the
    environment itself may be sound, and only the setting around it is wrong.
    """

    try:
        folder = Path(metadata.distribution("numpy").locate_file("")).resolve()
        prefix = Path(sys.prefix).resolve()
    except (metadata.PackageNotFoundError, OSError, TypeError, ValueError):
        return None
    return None if _within(folder, prefix) else folder


def independent_base(
    venv: Path,
    executable: str | None = None,
    version_info: tuple[int, ...] | None = None,
    implementation: str | None = None,
) -> Interpreter | None:
    """The Python running now, if it is a local CPython 3.11 or 3.12 outside ``venv``.

    It is already running, so naming it trusts nothing new, and nothing else is looked for:
    no PATH search, no launcher. A path inside the environment it would replace, a relative
    or network path, or one that is not a file is not named. The arguments default to the
    running interpreter (in a venv, the Python it was made from); the tests pass others.
    """

    running = tuple((version_info or sys.version_info)[:2])
    if running not in SUPPORTED or (implementation or sys.implementation.name) != "cpython":
        return None
    path = Path(executable or getattr(sys, "_base_executable", None) or sys.executable)
    try:
        if not path.is_absolute() or _network(path) or not path.is_file():
            return None
        if _within(path.resolve(), venv.resolve()):
            return None
    except OSError:
        return None
    return Interpreter(str(path), running)


def _runs_in(venv: Path) -> bool:
    """Whether the running interpreter is the one in ``venv``."""

    try:
        return Path(sys.prefix).samefile(venv)
    except OSError:
        return False


def _gone(folder: Path) -> bool:
    """Whether a local folder is certainly not there.

    A network folder, or one that cannot be read, is not judged: not knowing is not damage.
    """

    if _network(folder):
        return False
    try:
        folder.stat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def _network(path: PurePath) -> bool:
    """A UNC path (two backslashes, then a server), checked before the file is touched."""

    return path.drive.startswith("\\\\")


def _within(path: Path, directory: Path) -> bool:
    return path == directory or directory in path.parents


def _on_pythonpath(folder: Path, pythonpath: str) -> bool:
    for entry in filter(None, pythonpath.split(os.pathsep)):
        try:
            if Path(entry).resolve() == folder:
                return True
        except (OSError, ValueError):
            continue
    return False


def _command(path: str, windows: bool) -> str:
    """An interpreter's path as a command in PowerShell (Windows) or a POSIX shell."""

    if windows:
        return "& '" + path.replace("'", "''") + "'"
    return shlex.quote(path)
