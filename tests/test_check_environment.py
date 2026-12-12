"""The lock comparison (scripts/check_environment.py) and the committed lock itself.

The installed packages are replaced by a fixed set, so these tests do not depend on the
environment they run in; CI runs the real comparison as its own step."""

from __future__ import annotations

import sys

import pytest
from packaging.version import Version

from scripts import check_environment as check

OTHER_PLATFORM = "linux" if sys.platform == "win32" else "win32"
LOCK = f"""\
# generated
numpy==1.26.4
    # via pandas
typing-extensions==4.16.0  # trailing comment
only-elsewhere==1.0 ; sys_platform == '{OTHER_PLATFORM}'
only-here==2.0 ; sys_platform == '{sys.platform}'
"""
MATCHING = {"numpy": "1.26.4", "typing-extensions": "4.16.0", "only-here": "2.0", "pip": "26.3"}


def _run(monkeypatch, tmp_path, packages, *flags, lock=LOCK, arrow=lambda: None):
    path = tmp_path / "requirements.txt"
    path.write_text(lock, encoding="utf-8")
    found = {
        name: {Version(v) for v in ([versions] if isinstance(versions, str) else versions)}
        for name, versions in packages.items()
    }
    monkeypatch.setattr(check, "installed_packages", lambda: found)
    monkeypatch.setattr(check, "arrow_round_trip", arrow)
    return check.main(["--requirement", str(path), *flags])


def test_the_lock_keeps_only_this_platforms_packages():
    assert check.read_lock(LOCK) == {
        "numpy": Version("1.26.4"),
        "typing-extensions": Version("4.16.0"),
        "only-here": Version("2.0"),
    }


@pytest.mark.parametrize(
    "line, message",
    [
        ("numpy", "line 1: does not pin one version"),
        ("numpy>=1.26", "line 1: does not pin one version"),
        ("numpy==1.26.*", "line 1: does not pin one version"),
        ("numpy==1.26.4,!=1.26.5", "line 1: does not pin one version"),
        ("numpy @ https://example.test/numpy.whl", "line 1: does not pin one version"),
        ("-c constraints.txt", "line 1: not a package requirement"),
        ("numpy==1.26.4\nNumPy==1.26.4", "line 2: numpy is locked twice"),
        ("# nothing here", "no package is locked"),
    ],
)
def test_a_lock_that_would_let_an_install_vary_is_refused(
    monkeypatch, tmp_path, capsys, line, message
):
    assert _run(monkeypatch, tmp_path, MATCHING, lock=line) == 2
    assert message in capsys.readouterr().out


def test_a_matching_environment_passes_in_both_modes(monkeypatch, tmp_path, capsys):
    assert _run(monkeypatch, tmp_path, MATCHING) == 0
    assert _run(monkeypatch, tmp_path, MATCHING, "--exact") == 0
    assert "3 packages locked for this platform; 0 problems." in capsys.readouterr().out


@pytest.mark.parametrize(
    "change, message",
    [
        ({"numpy": "2.3.0"}, "numpy: 2.3.0 installed; locked at 1.26.4"),
        ({"numpy": None}, "numpy: not installed; locked at 1.26.4"),
        # pip can leave two metadata directories behind after an interrupted upgrade.
        ({"numpy": ["1.26.4", "2.3.0"]}, "numpy: 1.26.4 and 2.3.0 installed; locked at 1.26.4"),
    ],
)
def test_a_missing_or_different_package_fails(monkeypatch, tmp_path, capsys, change, message):
    packages = {name: v for name, v in {**MATCHING, **change}.items() if v is not None}
    assert _run(monkeypatch, tmp_path, packages) == 1
    out = capsys.readouterr().out
    assert message in out
    assert "1 problems." in out


def test_unlisted_packages_fail_only_an_exact_check(monkeypatch, tmp_path, capsys):
    packages = {**MATCHING, "playwright": "1.63.0", "only-elsewhere": "1.0"}
    assert _run(monkeypatch, tmp_path, packages) == 0
    assert "not in the lock (allowed here): only-elsewhere, playwright" in capsys.readouterr().out
    assert _run(monkeypatch, tmp_path, packages, "--exact") == 1
    out = capsys.readouterr().out
    assert "playwright: installed but not in the lock" in out
    assert "pip: " not in out


def test_a_failed_arrow_conversion_fails_a_matching_environment(monkeypatch, tmp_path, capsys):
    def refuse():
        raise ImportError("pyarrow requires NumPy 2.0 or newer, found 1.26.4")

    assert _run(monkeypatch, tmp_path, MATCHING, "--exact", arrow=refuse) == 1
    assert (
        "pandas to PyArrow conversion failed: ImportError: pyarrow requires NumPy 2.0"
        in capsys.readouterr().out
    )


def test_the_arrow_check_converts_real_data():
    check.arrow_round_trip()


def test_the_committed_lock_carries_every_direct_pin_and_no_test_tool():
    # A pin edited in requirements.in without regenerating requirements.txt fails here.
    locked = check.read_lock((check.PROJECT_ROOT / "requirements.txt").read_text(encoding="utf-8"))
    direct = check.read_lock((check.PROJECT_ROOT / "requirements.in").read_text(encoding="utf-8"))
    assert {name: locked.get(name) for name in direct} == direct
    assert len(locked) > len(direct)
    tools = {"pytest", "pytest-cov", "pytest-playwright", "playwright", "black", "flake8"}
    assert not (tools | {"pip-audit"}) & locked.keys()


@pytest.mark.parametrize("tools", ["dev", "browser"])
def test_each_tool_lock_carries_its_pins_and_agrees_with_the_runtime_lock(tools):
    # A pin edited in requirements-<tools>.in without regenerating the lock fails here, as
    # does a tool lock generated without requirements.txt as its constraint.
    def lock(name):
        return check.read_lock((check.PROJECT_ROOT / name).read_text(encoding="utf-8"))

    locked, direct = lock(f"requirements-{tools}.txt"), lock(f"requirements-{tools}.in")
    runtime = lock("requirements.txt")
    assert {name: locked.get(name) for name in direct} == direct
    shared = locked.keys() & runtime.keys()
    assert {name: locked[name] for name in shared} == {name: runtime[name] for name in shared}
