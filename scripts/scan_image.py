"""Scan the application image with Grype and fail on any vulnerability the image can fix.

The image is saved to an archive and scanned by Grype's own container image, pinned by
digest: the scanner is not fetched by a movable tag, and it reads the archive read-only
without access to the Docker daemon. The run fails when:

- a vulnerability has a fix the image can take and is not accepted in
  image-scan-accepted.txt. Any fixed version that Grype lists counts: for a Debian package
  in the image's Debian release, for a Python package in a later release, and for other
  software Grype matches by CPE. The one exception is the image's own Python interpreter.
  The image is pinned to one release line, and NVD, Grype's only source for CPython, often
  lists a fix for later lines only. So for that interpreter (a CPE match on the official
  image's interpreter files, in the line the Dockerfile pins) a fix counts only within
  that line: 3.13.10 does not count for Python 3.11.18, 3.11.19 would;
- the review-by date of a non-empty accepted list has passed;
- Grype fails, or its report is unreadable, malformed, or does not name the image's
  operating system (so its packages may not have been checked).

Vulnerabilities without such a fix are counted and listed but do not fail: a Debian image
always carries some, and only a new release of the package can clear them. An acceptance
covers one package and one vulnerability ID or alias, as in pip-audit-accepted.txt.

Usage: python -m scripts.scan_image [--image ai-soc-assistant:ci] [--report grype.json]
       python -m scripts.scan_image --use-report grype.json
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from scripts.audit_dependencies import parse_accepted

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ACCEPTED = PROJECT_ROOT / "image-scan-accepted.txt"
# Grype 0.122.1, released 18 November 2026. Update the tag and the digest together; the
# digest is the multi-platform index from `docker buildx imagetools inspect anchore/grype:<tag>`.
GRYPE_IMAGE = (
    "anchore/grype:v0.122.1"
    "@sha256:661583704a253c0448ed63998b5ea2cd9d5a76ee71eedc4aed439b8ce3e93a1c"
)
# Grype leaves the state empty when its data says nothing about a fix (seen for binaries
# matched by CPE); that is treated as unknown.
FIX_STATES = {"fixed", "not-fixed", "wont-fix", "unknown", ""}
SEVERITIES = ("Critical", "High", "Medium", "Low", "Negligible", "Unknown")
# The image's Python release line (Dockerfile: FROM python:3.11-slim) and the files the
# official python image installs that interpreter as. Only a match on these files gets the
# release-line rule; tests/test_scan_image.py checks the line against the Dockerfile.
IMAGE_PYTHON_LINE = "3.11"
IMAGE_INTERPRETER = frozenset(
    {
        f"/usr/local/bin/python{IMAGE_PYTHON_LINE}",
        f"/usr/local/lib/libpython{IMAGE_PYTHON_LINE}.so.1.0",
    }
)


@dataclass(frozen=True)
class Finding:
    """One vulnerability Grype matched to one package in the image."""

    package: str
    version: str
    kind: str
    vulnerability: str
    aliases: frozenset[str]
    severity: str
    state: str
    fixes: tuple[str, ...]
    fixable: bool

    def describe(self) -> str:
        fix = f"fixed in {', '.join(self.fixes)}" if self.fixes else self.state
        return (
            f"{self.package} {self.version} ({self.kind}) {self.vulnerability} "
            f"[{self.severity}], {fix}"
        )


def release_line(version: str) -> tuple[str, ...]:
    """The first two version components: ('3', '11') for 3.11.18."""

    return tuple(re.split(r"[.+~-]", version)[:2])


def is_image_interpreter(name: str, kind: str, version: str, paths: list[Any]) -> bool:
    """Whether an artifact is the image's own CPython: a binary named python, found only in
    the official image's interpreter files, in the release line the Dockerfile pins."""

    return (
        (name, kind) == ("python", "binary")
        and ".".join(release_line(version)) == IMAGE_PYTHON_LINE
        and bool(paths)
        and set(paths) <= IMAGE_INTERPRETER
    )


def can_take_fix(state: str, fixes: list[str], version: str, line_rule: bool) -> bool:
    """Whether the image can take a fix. With line_rule, used only for the image's own
    interpreter matched by CPE, a fix must be in the installed release line."""

    if state != "fixed":
        return False
    if not line_rule or not fixes:
        return True  # any listed fix counts; "fixed" without a version still counts
    return any(release_line(fix) == release_line(version) for fix in fixes)


def _text(mapping: Any, key: str) -> str:
    value = mapping.get(key) if isinstance(mapping, dict) else None
    if not isinstance(value, str) or not value:
        raise ValueError(f"no {key!r}")
    return value


def _finding(match: Any) -> Finding:
    vulnerability = match.get("vulnerability") if isinstance(match, dict) else None
    artifact = match.get("artifact") if isinstance(match, dict) else None
    fix = vulnerability.get("fix") if isinstance(vulnerability, dict) else None
    details = match.get("matchDetails") if isinstance(match, dict) else None
    related = match.get("relatedVulnerabilities", []) if isinstance(match, dict) else None
    state = fix.get("state") if isinstance(fix, dict) else None
    if not isinstance(state, str):
        raise ValueError("no fix state")
    if state not in FIX_STATES:
        raise ValueError(f"unknown fix state {state!r}")
    fixes = fix.get("versions")
    if not isinstance(fixes, list) or not all(isinstance(v, str) for v in fixes):
        raise ValueError("no list of fixed versions")
    if not isinstance(details, list) or not details:
        raise ValueError("no match details")
    if not isinstance(related, list):
        raise ValueError("no list of related vulnerabilities")
    name, version, kind = (_text(artifact, key) for key in ("name", "version", "type"))
    locations = artifact.get("locations", [])
    if not isinstance(locations, list):
        raise ValueError("no list of locations")
    paths = [entry.get("path") if isinstance(entry, dict) else None for entry in locations]
    if not all(isinstance(path, str) and path for path in paths):
        raise ValueError("a location without a path")
    cpe_only = all(_text(detail, "type") == "cpe-match" for detail in details)
    line_rule = cpe_only and is_image_interpreter(name, kind, version, paths)
    return Finding(
        package=name,
        version=version,
        kind=kind,
        vulnerability=_text(vulnerability, "id"),
        aliases=frozenset(_text(entry, "id") for entry in related),
        severity=_text(vulnerability, "severity"),
        state=state or "unknown",
        fixes=tuple(fixes),
        fixable=can_take_fix(state, fixes, version, line_rule),
    )


def findings(report: Any) -> list[Finding]:
    """The report's matches, after checking that it is a complete Grype scan.

    Raises RuntimeError for a report that cannot be trusted.
    """

    if not isinstance(report, dict) or not isinstance(report.get("matches"), list):
        raise RuntimeError("Grype's report has no list of matches.")
    descriptor = report.get("descriptor")
    if not isinstance(descriptor, dict) or descriptor.get("name") != "grype":
        raise RuntimeError("The report was not written by Grype.")
    distro = report.get("distro")
    if not isinstance(distro, dict) or not distro.get("name"):
        raise RuntimeError(
            "Grype did not identify the image's operating system, "
            "so its system packages may not have been checked."
        )
    found = []
    for match in report["matches"]:
        try:
            found.append(_finding(match))
        except (AttributeError, ValueError) as exc:
            raise RuntimeError(f"Grype's report has a malformed match ({exc}).") from None
    return found


def accepted_for(finding: Finding, accepted: set[tuple[str, str]]) -> bool:
    names = {finding.vulnerability, *finding.aliases}
    return any((finding.package.lower(), name) in accepted for name in names)


def stale(found: list[Finding], accepted: set[tuple[str, str]]) -> list[str]:
    """Accepted entries that no finding matches any more."""

    reported = {
        (finding.package.lower(), name)
        for finding in found
        for name in (finding.vulnerability, *finding.aliases)
    }
    return sorted(f"{package} {name}" for package, name in accepted - reported)


def scan(image: str, report_path: Path | None = None) -> Any:
    """Grype's JSON report for the image, also written to report_path if given."""

    with tempfile.TemporaryDirectory(prefix="ai-soc-scan-") as directory:
        archive = Path(directory) / "image.tar"
        save = ["docker", "image", "save", "--output", str(archive), image]
        command = [
            "docker",
            "run",
            "--rm",
            "--volume",
            f"{directory}:/scan:ro",
            "--env",
            "GRYPE_CHECK_FOR_APP_UPDATE=false",
            GRYPE_IMAGE,
            "docker-archive:/scan/image.tar",
            "--output",
            "json",
        ]
        try:
            saved = subprocess.run(save, capture_output=True, text=True, check=False)
            if saved.returncode != 0:
                raise RuntimeError(f"docker image save failed: {saved.stderr.strip()}")
            result = subprocess.run(
                command, capture_output=True, text=True, encoding="utf-8", check=False
            )
        except FileNotFoundError as exc:
            raise RuntimeError("Docker is not installed or not on PATH.") from exc
    if result.returncode != 0:
        raise RuntimeError(f"Grype failed ({result.returncode}): {result.stderr.strip()[-2000:]}")
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(result.stdout, encoding="utf-8")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("Grype did not return a JSON report.") from exc


def summary(report: dict[str, Any], found: list[Finding]) -> list[str]:
    """What was scanned and counts of what was found. Matches without a fix are counted by
    severity and fix state; only Critical ones are listed, the rest are in the report."""

    descriptor, distro = report["descriptor"], report["distro"]
    database = descriptor.get("db") if isinstance(descriptor.get("db"), dict) else {}
    built = (database.get("status") or database).get("built", "unknown")
    unfixable = [finding for finding in found if not finding.fixable]
    severities = Counter(finding.severity for finding in unfixable)
    states = Counter(
        "fixed only in another release line" if finding.state == "fixed" else finding.state
        for finding in unfixable
    )
    lines = [
        f"Grype {descriptor.get('version', '?')} with data built {built}; "
        f"image OS {distro['name']} {distro.get('version', '')}".rstrip(),
        f"{len(found)} matches of a vulnerability to a package: "
        f"{len(found) - len(unfixable)} with a fix the image can take, "
        f"{len(unfixable)} without.",
    ]
    if unfixable:
        by_severity = ", ".join(f"{s} {severities[s]}" for s in SEVERITIES if severities[s])
        by_state = ", ".join(f"{state} {number}" for state, number in sorted(states.items()))
        lines.append(f"Without a fix: {by_severity}; by fix state: {by_state}.")
    lines += [
        f"  no fix yet: {finding.describe()}"
        for finding in unfixable
        if finding.severity == "Critical"
    ]
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--image", default="ai-soc-assistant:ci")
    parser.add_argument("--report", type=Path, help="also write Grype's JSON report here")
    parser.add_argument("--use-report", type=Path, help="check this Grype report; do not scan")
    parser.add_argument("--accepted", type=Path, default=ACCEPTED)
    parser.add_argument("--today", type=date.fromisoformat, default=None)
    args = parser.parse_args(argv)

    review_by, accepted = parse_accepted(args.accepted.read_text(encoding="utf-8"))
    today = args.today or datetime.now(timezone.utc).date()
    if accepted and today > review_by:
        print(f"The accepted vulnerabilities were due for review on {review_by}; review them.")
        return 1
    try:
        if args.use_report is None:
            report = scan(args.image, args.report)
        else:
            report = json.loads(args.use_report.read_text(encoding="utf-8"))
        found = findings(report)
    except (RuntimeError, OSError, json.JSONDecodeError) as exc:
        print(exc)
        return 2
    for line in summary(report, found):
        print(line)
    for entry in stale(found, accepted):
        print(f"No longer reported, remove from the accepted list: {entry}")
    problems = [f for f in found if f.fixable and not accepted_for(f, accepted)]
    for finding in found:
        if finding.fixable and accepted_for(finding, accepted):
            print(f"Accepted until {review_by}: {finding.describe()}")
    for finding in problems:
        print(f"Fix available, not accepted: {finding.describe()}")
    print(f"{len(problems)} vulnerabilities with an available fix are not accepted.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
