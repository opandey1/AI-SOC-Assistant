"""Compare this environment with its locks and pass a small table from pandas to PyArrow.

requirements.txt is the runtime lock: every runtime package at one version, with markers
for packages that only some platforms need. requirements-dev.txt and
requirements-browser.txt lock the test and browser tools the same way. The check takes
one or more locks, requirements.txt alone by default, and fails when:

- the interpreter is one the project does not support, or numpy was installed for
  another Python (src/python_support.py). numpy's own error for that names the wrong
  cause;
- two of the locks pin one package at different versions;
- a package record's metadata cannot be used, with or without --exact: it is not valid
  UTF-8, the file read first cannot be opened or is empty, or it names no package, no
  version or one that cannot be read. The problem names the record and what to do.
  importlib.metadata raises for the first, and reads past a METADATA it cannot open or
  that is empty, to PKG-INFO or to nothing, as for the record folder with no metadata
  that an interrupted uninstall can leave, which is passed over;
- a package locked for this platform is missing or installed at another version;
- with --exact, anything is installed that none of the locks lists, apart from pip,
  setuptools and wheel (a lock that pins pip still has that version checked). CI runs it
  on the runtime-only install and on the Docker image, which must not contain test or
  browser tools, and again after each tool install with that tool's lock added: pip
  installs whatever a tool needs, so a dependency the tool lock omits would otherwise be
  installed unpinned and unaudited;
- pandas data does not survive a conversion to PyArrow and back. `pip check` passed when
  PyArrow 26 was installed beside NumPy 1.26.4, although importing it failed.

Without --exact, packages outside the locks are listed but allowed.

Usage: python -m scripts.check_environment [--exact] [--requirement LOCK ...]
"""

from __future__ import annotations

import argparse
import os
import sys
import zipfile
from collections.abc import Collection, Iterable
from importlib import metadata
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from src.python_support import (
    Unreadable,
    environment_problem,
    metadata_fields,
    own_site_packages,
    record_metadata,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = {"pip", "setuptools", "wheel"}

# What to do about a record whose metadata cannot be used. No reinstall is suggested: pip
# fails on a METADATA file that is not UTF-8 (pip 26.3.1, `pip list` and
# `--force-reinstall` alike), and a reinstall over a file held open stops halfway and
# leaves pip's copy of the record behind.
RELEASE = "Close any program that holds it open, or make it readable, then check again."
REPLACE = "Replace this environment without losing it, as docs/dependencies.md describes."
ELSEWHERE = (
    "That folder is not this environment's own site-packages, so something adds it to "
    "Python's path: PYTHONPATH, a .pth file or the user site-packages. Remove that, or "
    "repair the record there, then check again."
)
UNPLACED = "Repair or remove that record, then check again."


class Unusable(Exception):
    """A package record whose metadata cannot be used; the message is the problem to report.

    ``package`` is the package its metadata or folder names, if either does: a locked
    package whose record is unusable is reported by that problem, not again as missing.
    """

    def __init__(self, problem: str, package: str | None = None) -> None:
        super().__init__(problem)
        self.package = package


def read_lock(text: str) -> dict[str, Version]:
    """The version of each package the lock requires on this platform.

    Raises ValueError for a line that does not pin exactly one version, because such a
    line would let an installation vary.
    """

    locked: dict[str, Version] = {}
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        try:
            requirement = Requirement(line)
        except InvalidRequirement as exc:
            raise ValueError(f"line {number}: not a package requirement: {line}") from exc
        pins = list(requirement.specifier)
        if len(pins) != 1 or pins[0].operator != "==" or pins[0].version.endswith(".*"):
            raise ValueError(f"line {number}: does not pin one version: {line}")
        if requirement.marker is not None and not requirement.marker.evaluate():
            continue
        name = canonicalize_name(requirement.name)
        if name in locked:
            raise ValueError(f"line {number}: {name} is locked twice for this platform")
        locked[name] = Version(pins[0].version)
    if not locked:
        raise ValueError("no package is locked for this platform")
    return locked


def combine(locks: list[tuple[str, dict[str, Version]]]) -> dict[str, Version]:
    """The union of several locks, each given with its file name.

    Raises ValueError when two locks pin one package at different versions: no install
    satisfies both. The tool locks are generated with requirements.txt as a constraint so
    that this cannot happen.
    """

    combined: dict[str, Version] = {}
    source: dict[str, str] = {}
    for file, lock in locks:
        for name, version in lock.items():
            if name in combined and combined[name] != version:
                raise ValueError(
                    f"{name} is locked at {combined[name]} in {source[name]} "
                    f"and at {version} in {file}"
                )
            combined.setdefault(name, version)
            source.setdefault(name, file)
    return combined


def installed_packages(
    distributions: Iterable[metadata.Distribution] | None = None,
) -> tuple[dict[str, set[Version]], list[Unusable]]:
    """Every installed version of each package, and each record whose metadata is unusable.

    More than one version of a package means a damaged install. ``distributions``
    defaults to every package record on Python's path.
    """

    found: dict[str, set[Version]] = {}
    unusable: list[Unusable] = []
    own = own_site_packages()
    for distribution in metadata.distributions() if distributions is None else distributions:
        try:
            record = read_record(distribution, own)
        except Unusable as problem:
            unusable.append(problem)
            continue
        if record is not None:
            name, version = record
            found.setdefault(name, set()).add(version)
    return found, unusable


def read_record(distribution: metadata.Distribution, own: set[Path]) -> tuple[str, Version] | None:
    """The package a record installs and its version; None for a record with no metadata.

    A record folder with no metadata file is what an interrupted uninstall can leave
    behind, and a record from another kind of finder may give no metadata at all: both are
    passed over. Raises Unusable when the metadata file read first cannot be opened or is
    empty, when the metadata is not valid UTF-8 or cannot be read, or when it names no
    package, no version or one that cannot be read. ``own`` is this environment's own
    site-packages: whether the record lies there decides what to do about it.
    """

    location = _location(distribution)
    file = None
    if location is not None:
        first = _first_metadata(location)
        if first is None:
            return None
        file, error, empty = first
        if error is not None:
            reason = f"{type(error).__name__}: {error.strerror or error}"
            problem = f"{_its(file, location)} cannot be opened ({reason})"
            raise _unusable(location, own, problem, blocked=True)
        if empty:
            raise _unusable(location, own, f"{_its(file, location)} is empty")
    what = "its metadata" if file is None else _its(file, location)
    try:
        found = record_metadata(distribution)
    except Unreadable as error:
        blocked = not isinstance(error.__cause__, UnicodeDecodeError)
        raise _unusable(location, own, f"{what} {error}", blocked) from error
    name, version = metadata_fields(found, "Name", "Version")
    if name is None:
        if file is None and not found:
            return None  # a finder's record that gives no metadata at all
        raise _unusable(location, own, f"{what} names no package")
    package = canonicalize_name(name)
    if version is None:
        raise _unusable(location, own, f"{what} names no version", package=package)
    try:
        return package, Version(version)
    except InvalidVersion:
        why = "which is not a valid version"
    except ValueError:  # a valid form, with a number too long for this Python to convert
        why = "which cannot be read as a version"
    problem = f"{what} names version {_shown(version)}, {why}"
    raise _unusable(location, own, problem, package=package)


def _location(distribution: metadata.Distribution) -> Path | zipfile.Path | None:
    """Where importlib.metadata found a record: a folder or file, or one in a ZIP archive.

    importlib.metadata keeps it private, and pip reads it the same way. A record from
    another kind of finder may have none.
    """

    location = getattr(distribution, "_path", None)
    return location if isinstance(location, (Path, zipfile.Path)) else None


def _first_metadata(
    location: Path | zipfile.Path,
) -> tuple[Path | zipfile.Path, OSError | None, bool] | None:
    """The metadata file read first, why it cannot be opened (None when it can) and whether
    it is empty; None when the record has no metadata file.

    importlib.metadata reads METADATA, then PKG-INFO, then the record itself when that is a
    file (an .egg-info file), and passes over a file it cannot open or that is empty: the
    next file's fields would then stand for the record (Codex's review, 21 December,
    12:50Z). Here only a missing file gives way to the next.
    """

    try:
        folder = location.is_dir()
    except OSError:
        folder = False
    files = [location.joinpath("METADATA"), location.joinpath("PKG-INFO")] if folder else [location]
    for file in files:
        try:
            with file.open("rb") as handle:
                return file, None, not handle.read(1)
        except FileNotFoundError:
            continue
        except OSError as error:
            return file, error, False
    return None


def _its(file: Path | zipfile.Path, location: Path | zipfile.Path) -> str:
    """How a problem names a record's metadata file: "it" when that is the record itself."""

    return "it" if file is location else f"its {file.name}"


def _shown(text: str, limit: int = 40) -> str:
    """text in quotes, cut to its first ``limit`` characters when it is longer."""

    if len(text) <= limit:
        return repr(text)
    return f"{text[:limit]!r}... ({len(text):,} characters)"


def _unusable(
    location: Path | zipfile.Path | None,
    own: set[Path],
    problem: str,
    blocked: bool = False,
    package: str | None = None,
) -> Unusable:
    """The problem to report for a record, with what to do about it.

    blocked: its file cannot be opened or read, rather than holding the wrong content.
    package: the package its metadata names; otherwise its folder's name gives it.
    """

    package = package or _named_by(location)
    folder = _folder(location)
    if blocked:
        action = RELEASE
    elif folder is None:
        action = UNPLACED
    elif folder in own:
        action = REPLACE
    else:
        action = ELSEWHERE
    label = "a package record" if package is None else package
    label = label if len(label) <= 80 else f"{label[:80]}..."
    where = "" if location is None else f"`{location}`: "
    return Unusable(f"{label}: {where}{problem}. {action}", package)


def _named_by(location: Path | zipfile.Path | None) -> str | None:
    """The package a record's folder names, as pip reads it: numpy-1.26.4.dist-info, numpy."""

    if location is None:
        return None
    stem, suffix = os.path.splitext(location.name)
    if suffix not in (".dist-info", ".egg-info"):
        return None
    name = stem.split("-", 1)[0]
    return canonicalize_name(name) if name else None


def _folder(location: Path | zipfile.Path | None) -> Path | None:
    """The folder a record on disk lies in, resolved; None when that cannot be told, as for
    a record in a ZIP archive."""

    if not isinstance(location, Path):
        return None
    try:
        return location.parent.resolve()
    except (OSError, RuntimeError):
        return None


def differences(
    locked: dict[str, Version],
    found: dict[str, set[Version]],
    unusable: Collection[str | None] = (),
) -> list[str]:
    """Locked packages that are missing or installed at another version.

    A package in ``unusable`` has a record whose metadata cannot be used: it is there, but
    what it installed cannot be told, so that record's problem reports it, not "missing".
    """

    problems = []
    for name, version in sorted(locked.items()):
        versions = found.get(name)
        if not versions:
            if name not in unusable:
                problems.append(f"{name}: not installed; locked at {version}")
        elif versions != {version}:
            have = " and ".join(str(v) for v in sorted(versions))
            problems.append(f"{name}: {have} installed; locked at {version}")
    return problems


def arrow_round_trip() -> None:
    """Raise unless pandas data survives a conversion to PyArrow and back."""

    import pandas as pd
    import pyarrow as pa

    frame = pd.DataFrame({"ticket": [1, 2], "risk": [0.25, None], "family": ["dos", None]})
    pd.testing.assert_frame_equal(pa.Table.from_pandas(frame).to_pandas(), frame)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--requirement",
        type=Path,
        action="append",
        help="a lock to compare with; repeat it to check several locks together "
        "(default: requirements.txt)",
    )
    parser.add_argument(
        "--exact", action="store_true", help="also fail on packages that no lock lists"
    )
    args = parser.parse_args(argv)
    paths = args.requirement or [PROJECT_ROOT / "requirements.txt"]

    locks = []
    for path in paths:
        try:
            locks.append((path.name, read_lock(path.read_text(encoding="utf-8"))))
        except (OSError, ValueError) as exc:
            print(f"Cannot use {path.name} as a lock: {exc}")
            return 2
    try:
        locked = combine(locks)
    except ValueError as exc:
        print(f"Cannot use these locks together: {exc}")
        return 2
    names = " or ".join(dict.fromkeys(file for file, _ in locks))

    # First, because the PyArrow check below fails too, with numpy's misleading message.
    interpreter = environment_problem()
    problems = [interpreter] if interpreter else []
    found, unusable = installed_packages()
    problems += [str(record) for record in unusable]
    problems += differences(locked, found, {record.package for record in unusable})
    unlisted = sorted(found.keys() - locked.keys() - BOOTSTRAP)
    if args.exact:
        problems += [f"{name}: installed but not in {names}" for name in unlisted]
    elif unlisted:
        print(f"Installed but not in {names} (allowed here): {', '.join(unlisted)}")
    try:
        arrow_round_trip()
    except Exception as exc:  # importing PyArrow can fail too, and either breaks the console
        problems.append(f"pandas to PyArrow conversion failed: {type(exc).__name__}: {exc}")
    for problem in problems:
        print(problem)
    print(f"{len(locked)} packages locked for this platform; {len(problems)} problems.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
