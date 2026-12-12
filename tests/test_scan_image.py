"""The image scan gate (scripts/scan_image.py). Grype's reports are written by hand here and
Docker is replaced, so nothing is scanned and no network is used."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest

from scripts import scan_image as scan
from scripts.audit_dependencies import parse_accepted


def _match(
    name="libssl3t64",
    version="3.5.9-1~deb13u1",
    kind="deb",
    vid="CVE-2026-107493",
    *,
    state="fixed",
    fixes=("3.5.10-1~deb13u1",),
    severity="High",
    details=("exact-indirect-match",),
    aliases=(),
    paths=("/var/lib/dpkg/status",),
):
    return {
        "vulnerability": {
            "id": vid,
            "severity": severity,
            "fix": {"versions": list(fixes), "state": state},
        },
        "relatedVulnerabilities": [{"id": alias} for alias in aliases],
        "matchDetails": [{"type": detail} for detail in details],
        "artifact": {
            "name": name,
            "version": version,
            "type": kind,
            "locations": [{"path": path} for path in paths],
        },
    }


def _report(*matches, distro="debian"):
    return {
        "matches": list(matches),
        "distro": {"name": distro, "version": "13"},
        "descriptor": {
            "name": "grype",
            "version": "0.122.1",
            "db": {"status": {"built": "2026-12-11T06:24:32Z"}},
        },
    }


# The interpreter as Grype reported it in python:3.11-slim on 11 December 2026.
INTERPRETER_PATHS = ("/usr/local/bin/python3.11", "/usr/local/lib/libpython3.11.so.1.0")
PYTHON_CPE = dict(
    name="python", version="3.11.18", kind="binary", details=("cpe-match",), paths=INTERPRETER_PATHS
)
BINARY_CPE = dict(kind="binary", details=("cpe-match",))


def _interpreter_at(locations):
    """The interpreter's match with its artifact's locations replaced as given."""

    match = _match(**PYTHON_CPE, vid="CVE-2026-3644", fixes=("3.13.13",))
    match["artifact"]["locations"] = locations
    return match


UNFIXED = _match("libc6", "2.41-12+deb13u6", vid="CVE-2026-146838", state="not-fixed", fixes=())


@pytest.mark.parametrize(
    "match, fixable",
    [
        (_match(), True),  # a fixed Debian package
        (_match(state="not-fixed", fixes=()), False),
        (_match(state="wont-fix", fixes=()), False),
        (_match(state="unknown", fixes=()), False),
        (_match(state="", fixes=()), False),  # Grype's empty state: nothing known about a fix
        (_match("pip", "24.0", "python", "GHSA-wf93-45jw-7689", fixes=("26.1.2",)), True),
        (_match(state="fixed", fixes=()), True),  # fixed, but no version listed
        # NVD names a fix only in another release line: not one Python 3.11 can take.
        (_match(**PYTHON_CPE, vid="CVE-2026-3644", fixes=("3.13.13", "3.14.4")), False),
        (_match(**PYTHON_CPE, vid="CVE-2026-6100", fixes=("3.11.19",)), True),
        (_match(**PYTHON_CPE, vid="CVE-2026-6100", fixes=("3.13.14", "3.11.19")), True),
        # A match from the package's own data keeps its fix even beside a CPE match.
        (
            _match(
                **{**PYTHON_CPE, "details": ("cpe-match", "exact-direct-match")}, fixes=("3.13.1",)
            ),
            True,
        ),
        # Any other software matched by CPE blocks on a fix in any line: a bundled library
        # can move to a newer minor release.
        (
            _match("zlib", "1.2.3", **BINARY_CPE, paths=("/app/x.libs/libz.so",), fixes=("1.3.0",)),
            True,
        ),
        (
            _match(
                "openssl", "3.4.1", **BINARY_CPE, paths=("/usr/bin/openssl",), fixes=("3.5.10",)
            ),
            True,
        ),
        (
            _match(
                "openssl", "3.5.9", **BINARY_CPE, paths=("/usr/bin/openssl",), fixes=("3.5.10",)
            ),
            True,
        ),
    ],
)
def test_a_fix_counts_only_if_the_image_can_take_it(match, fixable):
    (finding,) = scan.findings(_report(match))
    assert finding.fixable is fixable


@pytest.mark.parametrize(
    "changes",
    [
        dict(version="3.12.8"),  # a version outside the pinned line, even at those paths
        dict(paths=("/opt/venv/bin/python3.11",)),  # another copy of the interpreter
        dict(paths=(INTERPRETER_PATHS[0], "/app/vendor/python3.11")),
        dict(paths=()),
        dict(kind="python"),  # a package named python, not the interpreter
        dict(name="pypy"),
    ],
    ids=["other-line", "other-path", "extra-path", "no-path", "package", "other-name"],
)
def test_only_the_image_interpreter_gets_the_release_line_rule(changes):
    match = _match(**{**PYTHON_CPE, **changes}, vid="CVE-2026-3644", fixes=("3.13.13",))
    (finding,) = scan.findings(_report(match))
    assert finding.fixable


def test_the_interpreter_line_is_the_dockerfiles():
    dockerfile = (scan.PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
    lines = re.findall(r"^FROM python:(\d+\.\d+)-slim\s*$", dockerfile, re.M)
    assert lines == [scan.IMAGE_PYTHON_LINE], (
        f"The Dockerfile's base image is Python {lines}: set IMAGE_PYTHON_LINE in "
        "scripts/scan_image.py to match, so the release-line rule follows the interpreter."
    )


def test_findings_keep_the_package_vulnerability_and_aliases():
    match = _match("pillow", "12.3.0", "python", "GHSA-xxxx", fixes=("13.0.0",), aliases=("CVE-1",))
    (finding,) = scan.findings(_report(match))
    assert (finding.package, finding.version, finding.kind) == ("pillow", "12.3.0", "python")
    assert (finding.vulnerability, finding.aliases) == ("GHSA-xxxx", frozenset({"CVE-1"}))
    assert finding.describe() == "pillow 12.3.0 (python) GHSA-xxxx [High], fixed in 13.0.0"


def test_an_acceptance_covers_its_own_package_by_id_or_alias():
    (finding,) = scan.findings(_report(_match(aliases=("DSA-6680-1",))))
    assert scan.accepted_for(finding, {("libssl3t64", "CVE-2026-107493")})
    assert scan.accepted_for(finding, {("libssl3t64", "DSA-6680-1")})
    assert not scan.accepted_for(finding, {("openssl", "CVE-2026-107493")})
    assert scan.stale([finding], {("libssl3t64", "DSA-6680-1"), ("libc6", "CVE-1")}) == [
        "libc6 CVE-1"
    ]


@pytest.mark.parametrize(
    "report, message",
    [
        ([], "no list of matches"),
        ({"matches": None}, "no list of matches"),
        ({**_report(), "descriptor": {"name": "trivy"}}, "not written by Grype"),
        (_report(distro=""), "did not identify the image's operating system"),
        ({k: v for k, v in _report().items() if k != "distro"}, "operating system"),
        (_report(_match(state="maybe")), "unknown fix state 'maybe'"),
        (_report({**_match(), "artifact": {"name": "x", "type": "deb"}}), "no 'version'"),
        (
            _report({**_match(), "artifact": {**_match()["artifact"], "locations": "/x"}}),
            "no list of locations",
        ),
        # An unhashable path once escaped as a TypeError instead of the gate's exit 2.
        *(
            (_report(_interpreter_at(bad)), "a location without a path")
            for bad in ([{"path": ["/usr/local/bin/python3.11"]}], ["/x"], [{"layerID": "s"}])
        ),
        (_report({**_match(), "matchDetails": []}), "no match details"),
        (_report({**_match(), "relatedVulnerabilities": None}), "related vulnerabilities"),
        (
            _report({**_match(), "vulnerability": {"id": "CVE-1", "severity": "High"}}),
            "no fix state",
        ),
        (
            _report(
                {
                    **_match(),
                    "vulnerability": {
                        "id": "CVE-1",
                        "severity": "High",
                        "fix": {"state": "fixed", "versions": "1.0"},
                    },
                }
            ),
            "no list of fixed versions",
        ),
    ],
)
def test_an_untrustworthy_report_is_refused(report, message):
    with pytest.raises(RuntimeError, match=re.escape(message)):
        scan.findings(report)


def _check(tmp_path, report, accepted_text="", today="2026-12-12"):
    (tmp_path / "grype.json").write_text(json.dumps(report), encoding="utf-8")
    (tmp_path / "accepted.txt").write_text(accepted_text, encoding="utf-8")
    return scan.main(
        [
            "--use-report",
            str(tmp_path / "grype.json"),
            "--accepted",
            str(tmp_path / "accepted.txt"),
            "--today",
            today,
        ]
    )


def test_vulnerabilities_without_a_fix_are_listed_but_pass(tmp_path, capsys):
    serious = _match(
        "libc6", "2.41", vid="CVE-2026-1", state="not-fixed", fixes=(), severity="Critical"
    )
    cpe = _match(**PYTHON_CPE, vid="CVE-2026-3644", fixes=("3.13.13",), severity="High")
    unknown = _match("gzip", "1.13", "binary", "CVE-2026-41992", state="", fixes=())
    assert _check(tmp_path, _report(UNFIXED, serious, cpe, unknown)) == 0
    output = capsys.readouterr().out
    assert (
        "4 matches of a vulnerability to a package: 0 with a fix the image can take, 4 without."
        in output
    )
    assert (
        "Without a fix: Critical 1, High 3; by fix state: fixed only in another release line 1, "
        "not-fixed 2, unknown 1." in output
    )
    assert "no fix yet: libc6 2.41 (deb) CVE-2026-1 [Critical], not-fixed" in output
    assert "CVE-2026-3644" not in output  # High and above are counted; only Critical is listed
    assert "image OS debian 13" in output and "data built 2026-12-11T06:24:32Z" in output
    assert "0 vulnerabilities with an available fix are not accepted." in output


def test_a_fixable_vulnerability_fails_unless_accepted(tmp_path, capsys):
    report = _report(UNFIXED, _match(severity="Low"))
    assert _check(tmp_path, report) == 1
    assert (
        "Fix available, not accepted: libssl3t64 3.5.9-1~deb13u1 (deb)" in capsys.readouterr().out
    )

    accepted = "review-by: 2027-01-31\nlibssl3t64 CVE-2026-107493  # reviewed\n"
    assert _check(tmp_path, report, accepted) == 0
    assert "Accepted until 2027-01-31: libssl3t64" in capsys.readouterr().out


def test_acceptances_expire_and_stale_ones_are_named(tmp_path, capsys):
    accepted = "review-by: 2027-01-31\nlibssl3t64 CVE-2026-107493\n"
    assert _check(tmp_path, _report(_match()), accepted, today="2027-02-01") == 1
    assert "due for review on 2027-01-31" in capsys.readouterr().out

    assert _check(tmp_path, _report(UNFIXED), accepted) == 0
    assert "remove from the accepted list: libssl3t64 CVE-2026-107493" in capsys.readouterr().out


def test_an_unreadable_report_fails_with_status_2(tmp_path, capsys):
    (tmp_path / "grype.json").write_text("not json", encoding="utf-8")
    (tmp_path / "accepted.txt").write_text("", encoding="utf-8")
    status = scan.main(
        ["--use-report", str(tmp_path / "grype.json"), "--accepted", str(tmp_path / "accepted.txt")]
    )
    assert status == 2
    assert _check(tmp_path, _report(distro="")) == 2
    assert "operating system" in capsys.readouterr().out


class FakeDocker:
    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def __call__(self, command, **kwargs):
        self.calls.append(command)
        return self.results.pop(0)


def test_the_scan_saves_the_image_and_runs_the_pinned_scanner_read_only(monkeypatch, tmp_path):
    report = _report(UNFIXED)
    docker = FakeDocker(
        SimpleNamespace(returncode=0, stderr=""),
        SimpleNamespace(returncode=0, stdout=json.dumps(report), stderr=""),
    )
    monkeypatch.setattr(scan.subprocess, "run", docker)
    assert scan.scan("ai-soc-assistant:ci", tmp_path / "out" / "grype.json") == report
    save, run = docker.calls
    assert save[:4] == ["docker", "image", "save", "--output"]
    assert save[4].endswith("image.tar") and save[5] == "ai-soc-assistant:ci"
    folder = save[4][: -len("image.tar") - 1]
    assert run == [
        "docker",
        "run",
        "--rm",
        "--volume",
        f"{folder}:/scan:ro",
        "--env",
        "GRYPE_CHECK_FOR_APP_UPDATE=false",
        scan.GRYPE_IMAGE,
        "docker-archive:/scan/image.tar",
        "--output",
        "json",
    ]
    assert not any("docker.sock" in part for part in run)
    assert json.loads((tmp_path / "out" / "grype.json").read_text(encoding="utf-8")) == report


@pytest.mark.parametrize(
    "results, message",
    [
        ([SimpleNamespace(returncode=1, stderr="no such image")], "docker image save failed"),
        (
            [
                SimpleNamespace(returncode=0, stderr=""),
                SimpleNamespace(returncode=1, stdout="", stderr="db too old"),
            ],
            "Grype failed (1): db too old",
        ),
        (
            [
                SimpleNamespace(returncode=0, stderr=""),
                SimpleNamespace(returncode=0, stdout="progress...", stderr=""),
            ],
            "did not return a JSON report",
        ),
    ],
)
def test_a_failed_scan_is_an_error(monkeypatch, results, message):
    monkeypatch.setattr(scan.subprocess, "run", FakeDocker(*results))
    with pytest.raises(RuntimeError, match=re.escape(message)):
        scan.scan("ai-soc-assistant:ci")


def test_a_missing_docker_is_an_error(monkeypatch):
    def missing(command, **kwargs):
        raise FileNotFoundError("docker")

    monkeypatch.setattr(scan.subprocess, "run", missing)
    with pytest.raises(RuntimeError, match="Docker is not installed"):
        scan.scan("ai-soc-assistant:ci")


def test_the_scanner_is_pinned_by_digest():
    assert re.fullmatch(r"anchore/grype:v[\d.]+@sha256:[0-9a-f]{64}", scan.GRYPE_IMAGE)


def test_the_committed_list_accepts_nothing():
    assert parse_accepted(scan.ACCEPTED.read_text(encoding="utf-8")) == (None, set())
