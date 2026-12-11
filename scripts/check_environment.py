"""Compare this environment with the lock and pass a small table from pandas to PyArrow.

requirements.txt is the lock: every runtime package at one version, with markers for
packages that only some platforms need. The check fails when:

- a package locked for this platform is missing or installed at another version;
- with --exact, anything is installed that the lock does not list, apart from pip,
  setuptools and wheel. CI uses this on a runtime-only install and on the Docker image,
  which must not contain test or browser tools;
- pandas data does not survive a conversion to PyArrow and back. `pip check` passed when
  PyArrow 26 was installed beside NumPy 1.26.4, although importing it failed.

Without --exact, packages outside the lock are listed but allowed.

Usage: python -m scripts.check_environment [--exact] [--requirement requirements.txt]
"""

from __future__ import annotations

import argparse
import sys
from importlib import metadata
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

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
    parser.add_argument("--requirement", type=Path, default=PROJECT_ROOT / "requirements.txt")
    parser.add_argument(
        "--exact", action="store_true", help="also fail on packages the lock does not list"
    )
    args = parser.parse_args(argv)

    try:
        locked = read_lock(args.requirement.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"Cannot use {args.requirement.name} as a lock: {exc}")
        return 2
    found = installed_packages()
    problems = differences(locked, found)
    unlisted = sorted(found.keys() - locked.keys() - BOOTSTRAP)
    if args.exact:
        problems += [f"{name}: installed but not in the lock" for name in unlisted]
    elif unlisted:
        print(f"Installed but not in the lock (allowed here): {', '.join(unlisted)}")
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
