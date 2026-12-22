"""The reviewed pip-audit gate (scripts/audit_dependencies.py); pip-audit itself is
replaced by canned reports, so no network or package index is used."""

from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace

import pytest

from scripts import audit_dependencies as audit

ACCEPTED_TEXT = """\
# reviewed acceptances
review-by: 2027-03-06
Pillow GHSA-aaaa-aaaa-aaaa  # listed by its GHSA ID
pillow PYSEC-2026-1
"""


def _report(*entries: tuple[str, str, list[str]]) -> dict:
    dependencies: dict[str, list] = {}
    for package, vid, aliases in entries:
        dependencies.setdefault(package, []).append({"id": vid, "aliases": aliases})
    return {
        "dependencies": [
            {"name": package, "version": "1.0", "vulns": vulns}
            for package, vulns in dependencies.items()
        ]
        + [{"name": "clean-package", "version": "2.0", "vulns": []}]
    }


def test_the_accepted_list_parses_with_its_review_date():
    review_by, accepted = audit.parse_accepted(ACCEPTED_TEXT)
    assert review_by == date(2027, 3, 6)
    assert accepted == {("pillow", "GHSA-aaaa-aaaa-aaaa"), ("pillow", "PYSEC-2026-1")}


@pytest.mark.parametrize(
    "text, message",
    [
        ("pillow PYSEC-2026-1\n", "no 'review-by"),
        ("review-by: 2027-03-06\npillow\n", "line 2"),
        ("review-by: 2027-03-06\npillow PYSEC-1 extra\n", "line 2"),
    ],
)
def test_a_malformed_accepted_list_is_rejected(text, message):
    with pytest.raises(ValueError, match=message):
        audit.parse_accepted(text)


def test_an_empty_list_needs_no_review_date_and_accepts_nothing(monkeypatch, tmp_path, capsys):
    assert audit.parse_accepted("# nothing accepted\n") == (None, set())

    late = "2030-01-01"  # no review date applies to an empty list
    status, _ = _run_with(monkeypatch, tmp_path, _report(), 0, accepted_text="", today=late)
    assert status == 0
    assert "0 advisories reported; 0 accepted; 0 unaccepted." in capsys.readouterr().out

    reported = _report(("pillow", "PYSEC-2026-1", []))
    status, _ = _run_with(monkeypatch, tmp_path, reported, accepted_text="", today=late)
    assert status == 1
    assert "Unaccepted advisory: pillow 1.0 PYSEC-2026-1" in capsys.readouterr().out


def test_an_advisory_is_accepted_only_for_its_own_package():
    _, accepted = audit.parse_accepted(ACCEPTED_TEXT)
    report = _report(
        ("pillow", "PYSEC-2026-1", []),
        ("pillow", "PYSEC-2026-9", ["GHSA-aaaa-aaaa-aaaa"]),  # accepted through an alias
        ("numpy", "PYSEC-2026-1", []),  # the same ID under another package is not
        ("pillow", "PYSEC-2026-2", []),  # a new advisory
    )
    assert audit.unaccepted(report, accepted) == [
        "numpy 1.0 PYSEC-2026-1",
        "pillow 1.0 PYSEC-2026-2",
    ]
    assert audit.stale(_report(("pillow", "PYSEC-2026-1", [])), accepted) == [
        "pillow GHSA-aaaa-aaaa-aaaa"
    ]


def _lock_for(report) -> str:
    """A lock naming exactly the packages that a canned report audited."""

    entries = report.get("dependencies", []) if isinstance(report, dict) else []
    complete = [entry for entry in entries if {"name", "version"} <= entry.keys()]
    return "".join(f"{entry['name']}=={entry['version']}\n" for entry in complete)


def _run_with(
    monkeypatch, tmp_path, report, returncode=1, stdout=None, accepted_text=ACCEPTED_TEXT, **args
):
    accepted = tmp_path / "accepted.txt"
    accepted.write_text(accepted_text, encoding="utf-8")
    lock = tmp_path / "requirements.txt"
    lock.write_text(args.get("lock", _lock_for(report)), encoding="utf-8")
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        text = json.dumps(report) if stdout is None else stdout
        return SimpleNamespace(returncode=returncode, stdout=text, stderr="pip-audit said no")

    monkeypatch.setattr(audit.subprocess, "run", fake_run)
    argv = ["--requirement", str(lock), "--accepted", str(accepted)]
    return audit.main([*argv, "--today", args.get("today", "2026-12-06")]), calls


def test_the_gate_passes_only_when_every_advisory_is_accepted(monkeypatch, tmp_path, capsys):
    accepted_only = _report(("pillow", "PYSEC-2026-1", []))
    status, calls = _run_with(monkeypatch, tmp_path, accepted_only)
    assert status == 0
    assert calls[0][1:4] == ["-m", "pip_audit", "--requirement"]
    assert {"--strict", "--no-deps", "--disable-pip"} <= set(calls[0])
    out = capsys.readouterr().out
    assert "No longer reported, remove from the accepted list: pillow GHSA" in out
    assert "2 dependencies audited; 1 advisories reported; 1 accepted" in out

    with_new = _report(("pillow", "PYSEC-2026-1", []), ("langsmith", "PYSEC-2026-5", []))
    status, _ = _run_with(monkeypatch, tmp_path, with_new)
    assert status == 1
    assert "Unaccepted advisory: langsmith 1.0 PYSEC-2026-5" in capsys.readouterr().out

    status, _ = _run_with(monkeypatch, tmp_path, _report(), returncode=0)
    assert status == 0


def test_a_failed_or_unreadable_audit_fails_the_gate(monkeypatch, tmp_path, capsys):
    assert _run_with(monkeypatch, tmp_path, {}, returncode=2)[0] == 2
    assert _run_with(monkeypatch, tmp_path, {}, stdout="not json")[0] == 2
    capsys.readouterr()
    # With --strict, pip-audit exits 1 with no report when it cannot audit a dependency.
    assert _run_with(monkeypatch, tmp_path, {}, stdout="")[0] == 2
    assert "did not return a JSON report: pip-audit said no" in capsys.readouterr().out


# The entry pip-audit 2.7.3 writes, without --strict, for a dependency it cannot audit.
SKIPPED = {
    "name": "zz-local-only",
    "skip_reason": "Dependency not found on PyPI and could not be audited: zz-local-only (1.0)",
}


def _with_skipped(report: dict) -> dict:
    report["dependencies"].append(SKIPPED)
    return report


@pytest.mark.parametrize(
    "report, returncode, message",
    [
        # Clean apart from the skipped entry: pip-audit itself exits 0 for this.
        (_with_skipped(_report()), 0, "did not audit zz-local-only: Dependency not found"),
        (_with_skipped(_report(("pillow", "PYSEC-2026-1", []))), 1, "did not audit zz-local"),
        ({}, 1, "lists no audited dependencies"),
        ({"dependencies": []}, 0, "lists no audited dependencies"),
        ([], 0, "lists no audited dependencies"),
        ({"dependencies": [{"version": "1.0", "vulns": []}]}, 0, "unnamed dependency"),
        (
            {"dependencies": [{"name": "numpy", "version": "1.0"}]},
            0,
            "no version or advisory list for numpy",
        ),
        (
            {"dependencies": [{"name": "numpy", "version": "1.0", "vulns": [{"aliases": []}]}]},
            1,
            "unreadable advisory for numpy",
        ),
        (
            {
                "dependencies": [
                    {"name": "numpy", "version": "1.0", "vulns": [{"id": "X", "aliases": "GHSA"}]}
                ]
            },
            1,
            "unreadable advisory for numpy",
        ),
        (_report(), 1, "exit status (1) contradicts its report (advisories: 0)"),
        (
            _report(("pillow", "PYSEC-2026-1", [])),
            0,
            "exit status (0) contradicts its report (advisories: 1)",
        ),
    ],
)
def test_an_incomplete_or_inconsistent_report_fails_the_gate(
    monkeypatch, tmp_path, capsys, report, returncode, message
):
    status, _ = _run_with(monkeypatch, tmp_path, report, returncode=returncode)
    assert status == 2
    assert message in capsys.readouterr().out


@pytest.mark.parametrize(
    "lock, message",
    [
        # What pip-audit 2.7.3 did to `packaging` when it resolved the requirements itself.
        ("clean-package==2.0\npackaging==26.4\n", "leaves out locked packages: packaging 26.4"),
        ("clean-package==2.1\n", "leaves out locked packages: clean-package 2.1"),
        ("clean-package>=2.0\n", "Cannot use requirements.txt as a lock: line 1: does not pin"),
    ],
)
def test_the_audit_must_cover_the_whole_lock(monkeypatch, tmp_path, capsys, lock, message):
    status, _ = _run_with(monkeypatch, tmp_path, _report(), returncode=0, lock=lock)
    assert status == 2
    assert message in capsys.readouterr().out


def test_packages_for_other_platforms_need_no_audit(monkeypatch, tmp_path):
    lock = "Clean_Package==2.0\nelsewhere==1.0 ; sys_platform == 'no-such-platform'\n"
    assert _run_with(monkeypatch, tmp_path, _report(), returncode=0, lock=lock)[0] == 0


def test_an_entry_is_stale_only_where_its_package_is_locked(monkeypatch, tmp_path, capsys):
    # CI audits three locks against one list, and only the runtime lock has Pillow.
    status, _ = _run_with(monkeypatch, tmp_path, _report(), returncode=0)
    assert status == 0
    assert "No longer reported" not in capsys.readouterr().out

    fixed = _report()
    fixed["dependencies"].append({"name": "Pillow", "version": "13.1.0", "vulns": []})
    status, _ = _run_with(monkeypatch, tmp_path, fixed, returncode=0)
    assert status == 0
    out = capsys.readouterr().out
    assert "remove from the accepted list: pillow GHSA-aaaa-aaaa-aaaa" in out
    assert "remove from the accepted list: pillow PYSEC-2026-1" in out


def test_acceptances_expire_at_their_review_date(monkeypatch, tmp_path, capsys):
    status, calls = _run_with(monkeypatch, tmp_path, _report(), today="2027-03-07")
    assert (status, calls) == (1, [])
    assert "due for review on 2027-03-06" in capsys.readouterr().out
    accepted_only = _report(("pillow", "PYSEC-2026-1", []))
    assert _run_with(monkeypatch, tmp_path, accepted_only, today="2027-03-06")[0] == 0


def test_the_committed_list_accepts_only_the_reviewed_advisory():
    # A new acceptance is a reviewed decision; update this test with it.
    assert audit.parse_accepted(audit.ACCEPTED.read_text(encoding="utf-8")) == (
        date(2027, 1, 15),
        {("pillow", "GHSA-rr9w-vmjp-9cg9")},
    )
