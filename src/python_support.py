"""The Python versions this project supports, checked before any compiled package loads.

numpy reports any failure to load its compiled core as "you should not try to import
numpy from its source directory". The usual cause is a ``.venv`` whose Python no longer
matches the packages installed in it: running ``python -m venv .venv`` over an existing
environment switches its interpreter but keeps the packages built for the old one. The
console calls :func:`environment_problem` before it imports pandas and shows the real
reason instead; ``scripts/check_environment.py`` reports it too.

The reason ends with what to do (:func:`way_out`), worked out from files alone: the
running interpreter's own facts, the project's ``.venv/pyvenv.cfg`` and numpy record, and
whether the numpy record that loaded lies in this interpreter's own site-packages. No other
program is run to learn more, so a stopped console executes nothing; the commands it names
are for the operator to run. Not knowing is not damage: an environment is replaced only
when its own files, or the running interpreter that is that environment, show that it
cannot work, and then it is moved aside under an unused name and kept until its
replacement has been checked and the console runs.

Only the standard library is imported here, so the check works when numpy cannot load.
"""

from __future__ import annotations

import os
import shlex
import site
import sys
import sysconfig
from dataclasses import dataclass
from importlib import metadata
from itertools import count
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


class Unreadable(Exception):
    """Part of an environment's files cannot be read; what it says is not known."""


def numpy_build() -> tuple[str | None, set[str]] | None:
    """numpy's version and the Python tags of the wheel it was installed from.

    None when numpy is not installed, or when its WHEEL file records no tags (a conda or
    source install) or cannot be read: then there is nothing to compare. The version is the
    one importlib.metadata supplies: from a PKG-INFO beside a METADATA that cannot be opened
    or is empty, or None when it supplies none or the metadata is not UTF-8. The tags alone
    are compared with the running Python, and a match does not establish that numpy will
    load; only the message uses the version.
    """

    try:
        distribution = metadata.distribution("numpy")
        wheel = distribution.read_text("WHEEL") or ""
    except (metadata.PackageNotFoundError, OSError, UnicodeDecodeError):
        return None
    pythons = _tags(wheel)
    if not pythons:
        return None
    try:
        (version,) = record_fields(distribution, "Version")
    except Unreadable:
        version = None
    return version, pythons


def record_fields(distribution: metadata.Distribution, *names: str) -> tuple[str | None, ...]:
    """These fields of a package record's metadata, each None where the record gives none.

    Raises Unreadable as record_metadata() does.
    """

    return metadata_fields(record_metadata(distribution), *names)


def record_metadata(distribution: metadata.Distribution) -> metadata.PackageMetadata | None:
    """A package record's parsed metadata; None when its finder gives none at all.

    Raises Unreadable when the metadata is not valid UTF-8 or cannot be read.
    importlib.metadata reads a METADATA file it may not open, or an empty one, as if it were
    missing: it falls back to PKG-INFO, and otherwise gives an empty record.
    scripts/check_environment.py looks at the files to tell those cases apart.
    """

    try:
        return distribution.metadata
    except UnicodeDecodeError as error:
        raise Unreadable(f"is not valid UTF-8 (byte {error.start}: {error.reason})") from error
    except OSError as error:
        reason = f"{type(error).__name__}: {error.strerror or error}"
        raise Unreadable(f"cannot be read ({reason})") from error


def metadata_fields(found: metadata.PackageMetadata | None, *names: str) -> tuple[str | None, ...]:
    """These fields of parsed metadata, each None where it gives none or only blanks.

    Each field is looked for before it is read, because reading an absent one is deprecated
    in importlib.metadata.
    """

    values = [found[name] if found is not None and name in found else None for name in names]
    return tuple(value if isinstance(value, str) and value.strip() else None for value in values)


def _tags(wheel: str) -> set[str]:
    """The Python tags in a wheel's WHEEL file."""

    pythons: set[str] = set()
    for line in wheel.splitlines():
        if line.startswith("Tag:"):
            # "cp312-cp312-win_amd64"; a compressed tag set joins alternatives with dots.
            pythons.update(line.split(":", 1)[1].strip().split("-")[0].split("."))
    return pythons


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
    numpy = "numpy" if build[0] is None else f"numpy {build[0]}"
    return (
        f"This environment runs {running}, but its {numpy} was installed for "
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
    origin, folder = numpy_origin() if numpy_problem else ("own", None)
    return advise(
        project=read_venv(venv),
        running_here=_runs_in(venv),
        problem="numpy" if numpy_problem else "version",
        origin=origin,
        folder=folder,
        base=independent_base(venv),
        backup=backup_name(venv),
        pythonpath=os.environ.get("PYTHONPATH", ""),
        windows=windows,
    )


def advise(
    *,
    project: Venv,
    running_here: bool,
    problem: str = "numpy",
    origin: str = "own",
    folder: Path | None = None,
    base: Interpreter | None = None,
    backup: str = ".venv-old",
    pythonpath: str = "",
    windows: bool = WINDOWS,
) -> str:
    """The advice for one situation, as text; it reads nothing, so each case is testable.

    project: the project's environment, read from its files. running_here: whether it is
    the environment running now. problem: "version" (an unsupported Python) or "numpy" (a
    numpy record for another Python). origin, for "numpy": "own" when the record that loaded
    is in this interpreter's own site-packages, "foreign" when it is elsewhere (``folder``),
    "unknown" when that cannot be told. base: a Python, outside the environment, that can
    create a new one. backup: an unused name to move the old environment to.
    """

    own = r".venv\Scripts\python.exe" if windows else ".venv/bin/python"
    check = f"`{own} -m scripts.check_environment`"
    start = f"`{own} -m streamlit run streamlit_app.py`"
    install = f"`{own} -m pip install -r requirements.txt`"
    if problem == "numpy" and origin == "foreign":
        source = (
            "PYTHONPATH adds that folder"
            if folder is not None and _on_pythonpath(folder, pythonpath)
            else "something adds that folder to Python's path: PYTHONPATH, a .pth file or the "
            "user site-packages"
        )
        return (
            f"That numpy record is in `{folder}`, outside this environment's own site-packages, "
            f"and {source}. The environment itself needs no change: remove what adds that "
            "folder, or open a new shell without it, and start the console again."
        )
    if running_here:
        if problem == "numpy" and (origin == "unknown" or project.state != "damaged"):
            # The running interpreter disagrees with healthy files, or cannot place the
            # record: a setting around the environment is as likely as damage within it.
            why = (
                "where its numpy record lies cannot be told"
                if origin == "unknown"
                else "its own files show nothing wrong"
            )
            lead = "Only if that still reports this problem, replace it without losing it."
            return (
                f"This is the project's `.venv`, but {why}. First check it from a new shell "
                f"without PYTHONPATH or other Python settings: from the project folder, {check}. "
                + _replace(base, windows, backup, lead)
            )
        return f"This is the project's `.venv`. {_replace(base, windows, backup)}"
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
            f"folder, check it with {check}. {_replace(base, windows, backup, lead)}"
        )
    return f"The project's `.venv` {project.detail}. {_replace(base, windows, backup)}"


def _steps(base: Interpreter | None, windows: bool, move: str | None = None) -> list[str]:
    """Choose the Python first, then move the old environment (if any), create, check, start."""

    own = r".venv\Scripts\python.exe" if windows else ".venv/bin/python"
    steps = []
    if base is not None:
        command = _command(base.path, windows)
        create = f"Create a new one with this {base.name}: `{command} -m venv .venv`."
    else:
        find = (
            "`py -0p` lists the ones the Python launcher knows, if it is installed"
            if windows
            else "`command -v python3.12 python3.11` shows the ones on PATH"
        )
        before = " Do this before moving anything." if move is not None else ""
        steps.append(
            f"Find a CPython 3.12 or 3.11 and note its full path ({find}; if there is none, "
            f"install CPython 3.12).{before}"
        )
        placeholder = r"& 'C:\path\to\python.exe'" if windows else "/path/to/python3.12"
        create = f"Create a new one with it: `{placeholder} -m venv .venv`."
    if move is not None:
        steps.append(
            f"Move the old environment aside under a name not yet used: `{move}`. If that "
            "fails, stop here: nothing has changed."
        )
    return [
        *steps,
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
    base: Interpreter | None,
    windows: bool,
    backup: str,
    lead: str = "Replace it without losing it.",
) -> str:
    """Replace the environment, keeping the old one, under ``backup``, until the new works.

    Each move refuses to land on a name that is already taken: PowerShell's Rename-Item
    fails, and on POSIX mv would otherwise move into an existing folder.
    """

    if windows:
        move, back = f"Rename-Item .venv {backup}", f"Rename-Item {backup} .venv"
    else:
        move = f"test ! -e {backup} && mv .venv {backup}"
        back = f"test ! -e .venv && mv {backup} .venv"
    return (
        f"{lead} Stop the console if it is running, then, from the project folder:\n\n"
        f"{_numbered(_steps(base, windows, move))}\n\nDelete `{backup}` only once the check "
        f"reports no problems and the console runs. To go back instead, delete the new "
        f"`.venv`, then `{back}`."
    )


def backup_name(venv: Path) -> str:
    """The first name next to ``venv`` that nothing uses: .venv-old, .venv-old-2, ..."""

    for number in count(1):
        name = ".venv-old" if number == 1 else f".venv-old-{number}"
        if not os.path.lexists(venv.parent / name):
            return name
    raise AssertionError("unreachable")  # pragma: no cover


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
    try:
        build = venv_numpy(venv, version)
    except Unreadable as error:
        return Venv("unreadable", str(error), version)
    if build is None:
        return Venv("no numpy", version=version)
    if build[1] and not _matches(version, build[1]):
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


def venv_numpy(venv: Path, version: tuple[int, int]) -> tuple[str, set[str]] | None:
    """numpy's version and wheel tags in the environment's own site-packages.

    The record is read directly, Windows or POSIX layout. None when there is none; an empty
    tag set when it names no wheel tags (a conda or source build). Raises Unreadable when a
    folder or the record cannot be read, or when there is more than one record.
    """

    for folder in (
        venv / "Lib" / "site-packages",
        venv / "lib" / f"python{version[0]}.{version[1]}" / "site-packages",
    ):
        try:
            names = os.listdir(folder)
        except FileNotFoundError:
            continue
        except OSError as error:
            raise Unreadable("has a site-packages folder that cannot be read") from error
        records = [
            name
            for name in names
            if name.lower().startswith("numpy-") and name.lower().endswith(".dist-info")
        ]
        if not records:
            continue
        if len(records) > 1:
            raise Unreadable("has more than one numpy record")
        try:
            wheel = (folder / records[0] / "WHEEL").read_text(encoding="utf-8")
        except FileNotFoundError:
            wheel = ""
        except (OSError, UnicodeDecodeError) as error:
            raise Unreadable("has a numpy record that cannot be read") from error
        return records[0][len("numpy-") : -len(".dist-info")], _tags(wheel)
    return None


def numpy_origin(own: set[Path] | None = None) -> tuple[str, Path | None]:
    """Whether the numpy record that loaded is this interpreter's own.

    ("own", folder) when it is in one of this interpreter's site-packages folders,
    ("foreign", folder) when it is anywhere else (PYTHONPATH, a .pth file or the user
    site-packages put it there; the environment may be sound), ("unknown", None) when that
    cannot be told. Lying beneath ``sys.prefix`` is not enough: another version's
    site-packages folder can lie there too. ``own`` defaults to the real folders.
    """

    try:
        folder = Path(metadata.distribution("numpy").locate_file("")).resolve()
        own = own_site_packages() if own is None else own
    except (metadata.PackageNotFoundError, OSError, TypeError, ValueError):
        return "unknown", None
    return ("own" if folder in own else "foreign"), folder


def own_site_packages() -> set[Path]:
    """The site-packages folders that belong to the running interpreter's environment."""

    paths = [sysconfig.get_path("purelib"), sysconfig.get_path("platlib")]
    if hasattr(site, "getsitepackages"):
        paths.extend(site.getsitepackages())
    folders = set()
    for path in paths:
        try:
            folders.add(Path(path).resolve())
        except (OSError, TypeError, ValueError):
            continue
    return folders


def independent_base(
    venv: Path,
    executable: str | None = None,
    version_info: tuple[int, ...] | None = None,
    implementation: str | None = None,
) -> Interpreter | None:
    """The Python running now, if it is a local CPython 3.11 or 3.12 outside ``venv``.

    It is already running, so naming it trusts nothing new, and nothing else is looked for:
    no PATH search, no launcher. It is named by its own path, and not at all if that path
    or the file it resolves to lies in the environment it would replace, is relative, is on
    a network share or is not a file. The arguments default to the running interpreter (in
    a venv, the Python it was made from); the tests pass others.
    """

    running = tuple((version_info or sys.version_info)[:2])
    if running not in SUPPORTED or (implementation or sys.implementation.name) != "cpython":
        return None
    path = Path(executable or getattr(sys, "_base_executable", None) or sys.executable)
    if not path.is_absolute() or _network(path):
        return None
    try:
        resolved = path.resolve()
        if _network(resolved) or not resolved.is_file():
            return None
        venvs = {venv.absolute(), venv.resolve()}
    except OSError:
        return None
    if any(_within(candidate, folder) for candidate in (path, resolved) for folder in venvs):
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


def _within(path: PurePath, directory: PurePath) -> bool:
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
