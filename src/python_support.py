"""The Python versions this project supports, checked before any compiled package loads.

numpy reports any failure to load its compiled core as "you should not try to import
numpy from its source directory". The usual cause is a ``.venv`` whose Python no longer
matches the packages installed in it: running ``python -m venv .venv`` over an existing
environment switches its interpreter but keeps the packages built for the old one. The
console calls :func:`environment_problem` before it imports pandas and shows the real
reason instead; ``scripts/check_environment.py`` reports it too.

Only the standard library is imported here, so the check works when numpy cannot load.
"""

from __future__ import annotations

import sys
from importlib import metadata

SUPPORTED = ((3, 11), (3, 12))

RECREATE = (
    "Delete `.venv` and create it again with Python 3.12 or 3.11 (on Windows: "
    "`py -3.12 -m venv .venv`), then install the lock into it with "
    "`python -m pip install -r requirements.txt`. Running `python -m venv .venv` over an "
    "existing environment changes its Python but keeps the packages installed for the "
    "old one."
)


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


def environment_problem(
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
            f"with. {RECREATE}"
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
        f"{built_for}, so it cannot load. {RECREATE}"
    )
