"""Compare this environment with its locks and pass a small table from pandas to PyArrow.

requirements.txt is the runtime lock: every runtime package at one version, with markers
for packages that only some platforms need. requirements-dev.txt and
requirements-browser.txt lock the test and browser tools the same way. The check takes
one or more locks, requirements.txt alone by default, and fails when:

- the interpreter is one the project does not support, or numpy was installed for
  another Python (src/python_support.py). numpy's own error for that names the wrong
  cause;
- two of the locks pin one package at different versions;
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
import sys
from importlib import metadata
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

from src.python_support import environment_problem

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = {"pip", "setuptools", "wheel"}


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


def installed_packages() -> dict[str, set[Version]]:
    """Every installed version of each package; more than one means a damaged install."""

    found: dict[str, set[Version]] = {}
    for distribution in metadata.distributions():
        name = distribution.metadata["Name"]
        if name:  # an interrupted uninstall can leave a nameless directory behind
            found.setdefault(canonicalize_name(name), set()).add(Version(distribution.version))
    return found


def differences(locked: dict[str, Version], found: dict[str, set[Version]]) -> list[str]:
    """Locked packages that are missing or installed at another version."""

    problems = []
    for name, version in sorted(locked.items()):
        versions = found.get(name)
        if not versions:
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
    found = installed_packages()
    problems += differences(locked, found)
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
