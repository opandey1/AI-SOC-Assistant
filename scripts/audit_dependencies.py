"""Run pip-audit and fail on any advisory that has not been reviewed and accepted.

Accepted advisories live in pip-audit-accepted.txt as '<package> <advisory ID>' lines
under a 'review-by: YYYY-MM-DD' date, which a list with entries must have. An advisory
is accepted only for the package it is listed under, by its ID or any of its aliases.
The run fails when:

- pip-audit reports an advisory that is not accepted;
- the review-by date has passed, so every acceptance must be looked at again;
- pip-audit itself fails or cannot audit a dependency, or its report is unreadable,
  incomplete or contradicts its exit status;
- the report leaves out a package that the requirement file locks for this platform.

An accepted entry whose package is in the lock but is no longer reported is listed so that
it can be removed.

Usage: python -m scripts.audit_dependencies [--requirement requirements.txt]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from packaging.utils import canonicalize_name
from packaging.version import Version

from scripts.check_environment import read_lock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ACCEPTED = PROJECT_ROOT / "pip-audit-accepted.txt"


def parse_accepted(text: str) -> tuple[date | None, set[tuple[str, str]]]:
    """The review-by date and the accepted (package, advisory ID) pairs.

    An empty list needs no date; any acceptance needs one, so none is open-ended.
    """

    review_by: date | None = None
    accepted: set[tuple[str, str]] = set()
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("review-by:"):
            review_by = date.fromisoformat(line.removeprefix("review-by:").strip())
            continue
        fields = line.split()
        if len(fields) != 2:
            raise ValueError(f"line {number}: expected '<package> <advisory ID>'")
        accepted.add((fields[0].lower(), fields[1]))
    if accepted and review_by is None:
        raise ValueError("the accepted list has no 'review-by: YYYY-MM-DD' line")
    return review_by, accepted


def check_report(report: Any, returncode: int) -> None:
    """Raise RuntimeError unless the report is a complete scan that matches the status.

    pip-audit exits 1 when it reports advisories and 0 when it reports none. Without
    --strict it lists a dependency it could not audit with a 'skip_reason' and no
    advisories, and still exits 0. So a report with no dependencies, a skipped or
    malformed entry, or an advisory count that contradicts the exit status is not
    evidence that the dependencies are clean.
    """

    dependencies = report.get("dependencies") if isinstance(report, dict) else None
    if not isinstance(dependencies, list) or not dependencies:
        raise RuntimeError("pip-audit's report lists no audited dependencies.")
    advisories = 0
    for entry in dependencies:
        name = entry.get("name") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not name:
            raise RuntimeError(f"pip-audit's report has an unnamed dependency: {entry!r}")
        if "skip_reason" in entry:
            raise RuntimeError(f"pip-audit did not audit {name}: {entry['skip_reason']}")
        vulns = entry.get("vulns")
        if not isinstance(entry.get("version"), str) or not isinstance(vulns, list):
            raise RuntimeError(f"pip-audit's report has no version or advisory list for {name}.")
        for vulnerability in vulns:
            aliases = vulnerability.get("aliases", []) if isinstance(vulnerability, dict) else None
            if not (
                isinstance(vulnerability, dict)
                and isinstance(vulnerability.get("id"), str)
                and isinstance(aliases, list)
                and all(isinstance(alias, str) for alias in aliases)
            ):
                raise RuntimeError(f"pip-audit's report has an unreadable advisory for {name}.")
        advisories += len(vulns)
    if (returncode == 1) != (advisories > 0):
        raise RuntimeError(
            f"pip-audit's exit status ({returncode}) contradicts its report "
            f"(advisories: {advisories})."
        )


def check_coverage(report: dict[str, Any], requirement: Path) -> None:
    """Raise RuntimeError unless every package locked for this platform was audited.

    The report must have passed check_report.
    """

    try:
        locked = read_lock(requirement.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise RuntimeError(f"Cannot use {requirement.name} as a lock: {exc}") from exc
    audited = {
        (canonicalize_name(dependency["name"]), Version(dependency["version"]))
        for dependency in report["dependencies"]
    }
    missing = sorted(f"{name} {version}" for name, version in locked.items() - audited)
    if missing:
        raise RuntimeError(f"pip-audit's report leaves out locked packages: {', '.join(missing)}")


def unaccepted(report: dict[str, Any], accepted: set[tuple[str, str]]) -> list[str]:
    """Reported advisories that no accepted entry covers, as 'package version ID'.

    The report must have passed check_report.
    """

    found = []
    for dependency in report["dependencies"]:
        package = dependency["name"].lower()
        for vulnerability in dependency["vulns"]:
            names = {vulnerability["id"], *vulnerability.get("aliases", [])}
            if not any((package, name) in accepted for name in names):
                found.append(f"{package} {dependency['version']} {vulnerability['id']}")
    return sorted(found)


def stale(report: dict[str, Any], accepted: set[tuple[str, str]]) -> list[str]:
    """Accepted entries whose package was audited without that advisory (report as for
    unaccepted). Each lock is audited alone against the one list, so an entry for a package
    that this lock does not have is not stale."""

    audited = {dependency["name"].lower() for dependency in report["dependencies"]}
    reported = {
        (dependency["name"].lower(), name)
        for dependency in report["dependencies"]
        for vulnerability in dependency["vulns"]
        for name in (vulnerability["id"], *vulnerability.get("aliases", []))
    }
    return sorted(
        f"{package} {name}" for package, name in accepted - reported if package in audited
    )


def run_pip_audit(requirement: Path) -> dict[str, Any]:
    """pip-audit's JSON report for the lock, checked by check_report and check_coverage."""

    command = [
        sys.executable,
        "-m",
        "pip_audit",
        "--requirement",
        str(requirement),
        "--strict",  # stop with an error, not a skip, if a dependency cannot be audited
        # Audit the lock's own lines. Otherwise pip-audit resolves them in a scratch
        # environment and reports what pip would add there, which never includes
        # `packaging`: installing `wheel` has already brought it in.
        "--no-deps",
        "--disable-pip",
        "--progress-spinner",
        "off",
        "--format",
        "json",
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    detail = result.stderr.strip()
    if result.returncode not in (0, 1):  # 1 means advisories were found
        raise RuntimeError(f"pip-audit failed ({result.returncode}): {detail}")
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        # --strict exits 1 with no report when it cannot audit a dependency.
        raise RuntimeError(
            f"pip-audit (exit {result.returncode}) did not return a JSON report: {detail}"
        ) from exc
    check_report(report, result.returncode)
    check_coverage(report, requirement)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--requirement", type=Path, default=PROJECT_ROOT / "requirements.txt")
    parser.add_argument("--accepted", type=Path, default=ACCEPTED)
    parser.add_argument("--today", type=date.fromisoformat, default=None)
    args = parser.parse_args(argv)

    review_by, accepted = parse_accepted(args.accepted.read_text(encoding="utf-8"))
    today = args.today or datetime.now(timezone.utc).date()
    if accepted and today > review_by:
        print(f"The accepted advisories were due for review on {review_by}; review them again.")
        return 1
    try:
        report = run_pip_audit(args.requirement)
    except RuntimeError as exc:
        print(exc)
        return 2
    problems = unaccepted(report, accepted)
    for entry in stale(report, accepted):
        print(f"No longer reported, remove from the accepted list: {entry}")
    for entry in problems:
        print(f"Unaccepted advisory: {entry}")
    audited = len(report["dependencies"])
    reported = sum(len(dependency["vulns"]) for dependency in report["dependencies"])
    until = f" until {review_by}" if accepted else ""
    print(
        f"{audited} dependencies audited; {reported} advisories reported; "
        f"{reported - len(problems)} accepted{until}; {len(problems)} unaccepted."
    )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
