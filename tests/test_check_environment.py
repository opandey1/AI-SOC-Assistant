"""The lock comparison (scripts/check_environment.py) and the committed locks themselves.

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


def _run(
    monkeypatch, tmp_path, packages, *flags, lock=LOCK, tools=None, arrow=lambda: None, problem=None
):
    """Check `packages` against requirements.txt (`lock`) plus any `tools` locks by name."""

    arguments = []
    for name, text in {"requirements.txt": lock, **(tools or {})}.items():
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        arguments += ["--requirement", str(path)]
    found = {
        name: {Version(v) for v in ([versions] if isinstance(versions, str) else versions)}
        for name, versions in packages.items()
    }
    monkeypatch.setattr(check, "installed_packages", lambda: found)
    monkeypatch.setattr(check, "arrow_round_trip", arrow)
    monkeypatch.setattr(check, "environment_problem", lambda: problem)
    return check.main([*arguments, *flags])


def _lock_text(name):
    return (check.PROJECT_ROOT / name).read_text(encoding="utf-8")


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
    assert (
        "not in requirements.txt (allowed here): only-elsewhere, playwright"
        in capsys.readouterr().out
    )
    assert _run(monkeypatch, tmp_path, packages, "--exact") == 1
    out = capsys.readouterr().out
    assert "playwright: installed but not in requirements.txt" in out
    assert "pip: " not in out


TOOL_LOCK = "playwright==1.63.0\npyee==13.0.1\n"
WITH_TOOLS = {**MATCHING, "playwright": "1.63.0", "pyee": "13.0.1"}


def test_an_exact_check_over_several_locks_allows_what_any_of_them_lists(
    monkeypatch, tmp_path, capsys
):
    tools = {"requirements-browser.txt": TOOL_LOCK}
    assert _run(monkeypatch, tmp_path, WITH_TOOLS, "--exact", tools=tools) == 0
    assert "5 packages locked for this platform; 0 problems." in capsys.readouterr().out


def test_a_tool_dependency_missing_from_the_tool_lock_fails_an_exact_check(
    monkeypatch, tmp_path, capsys
):
    # pip installs pyee for Playwright whether or not the lock lists it.
    tools = {"requirements-browser.txt": "playwright==1.63.0\n"}
    assert _run(monkeypatch, tmp_path, WITH_TOOLS, "--exact", tools=tools) == 1
    assert (
        "pyee: installed but not in requirements.txt or requirements-browser.txt"
        in capsys.readouterr().out
    )


def test_locks_that_pin_one_package_at_two_versions_are_refused(monkeypatch, tmp_path, capsys):
    tools = {"requirements-dev.txt": "numpy==2.3.0\n"}
    assert _run(monkeypatch, tmp_path, MATCHING, "--exact", tools=tools) == 2
    assert (
        "Cannot use these locks together: numpy is locked at 1.26.4 in requirements.txt "
        "and at 2.3.0 in requirements-dev.txt" in capsys.readouterr().out
    )


def test_a_lock_that_pins_pip_has_the_installed_pip_checked(monkeypatch, tmp_path, capsys):
    # pip is otherwise left out, as a bootstrap package; requirements-dev.txt pins it.
    tools = {"requirements-dev.txt": "pip==26.3.1\n"}
    assert _run(monkeypatch, tmp_path, MATCHING, "--exact", tools=tools) == 1
    assert "pip: 26.3 installed; locked at 26.3.1" in capsys.readouterr().out
    upgraded = {**MATCHING, "pip": "26.3.1"}
    assert _run(monkeypatch, tmp_path, upgraded, "--exact", tools=tools) == 0


def test_an_unusable_interpreter_is_reported_before_the_failures_it_causes(
    monkeypatch, tmp_path, capsys
):
    def numpy_fails():
        raise ImportError("Error importing numpy: you should not try to import numpy from")

    reason = "This environment runs Python 3.13. AI-SOC-Assistant supports Python 3.11 and 3.12"
    assert _run(monkeypatch, tmp_path, MATCHING, arrow=numpy_fails, problem=reason) == 1
    out = capsys.readouterr().out
    assert out.index(reason) < out.index("pandas to PyArrow conversion failed")
    assert "2 problems." in out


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


def test_the_dev_lock_pins_pip():
    # So CI's exact check over requirements.txt and requirements-dev.txt fails on any other
    # pip (kept on Codex's request in the PR #30 review).
    assert "pip" in check.read_lock(_lock_text("requirements-dev.txt"))


@pytest.mark.parametrize("tools, dependency", [("dev", "pytokens"), ("browser", "pyee")])
def test_an_exact_check_over_both_locks_catches_a_dependency_the_tool_lock_omits(
    monkeypatch, tmp_path, capsys, tools, dependency
):
    # Codex's PR #30 review removed pytokens (Black's) or pyee (Playwright's) from its tool
    # lock: the pin and audit-coverage checks still passed, and pip would have installed the
    # package anyway, unpinned. Here the committed locks are installed exactly, then checked
    # against a tool lock with that line removed.
    runtime, name = _lock_text("requirements.txt"), f"requirements-{tools}.txt"
    tool_lock = _lock_text(name)
    installed = {**check.read_lock(runtime), **check.read_lock(tool_lock)}
    packages = {package: str(version) for package, version in installed.items()}
    assert dependency in packages
    complete = {name: tool_lock}
    assert _run(monkeypatch, tmp_path, packages, "--exact", lock=runtime, tools=complete) == 0
    omitted = {
        name: "\n".join(
            line for line in tool_lock.splitlines() if not line.startswith(f"{dependency}==")
        )
    }
    assert _run(monkeypatch, tmp_path, packages, "--exact", lock=runtime, tools=omitted) == 1
    assert (
        f"{dependency}: installed but not in requirements.txt or {name}" in capsys.readouterr().out
    )
