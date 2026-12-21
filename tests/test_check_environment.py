"""The lock comparison (scripts/check_environment.py) and the committed locks themselves.

The installed packages are replaced by a fixed set, so these tests do not depend on the
environment they run in; CI runs the real comparison as its own step."""

from __future__ import annotations

import sys
import zipfile
from contextlib import nullcontext
from importlib import metadata

import pytest
from packaging.version import Version

from scripts import check_environment as check
from tests.file_access import unopenable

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
    monkeypatch.setattr(check, "installed_packages", lambda: (found, []))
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


# E16: package records are read from real folders here. A METADATA that is not UTF-8, or
# names no version or an invalid one, stopped the check with a traceback; one that cannot
# be opened reads in importlib.metadata like a folder with no metadata, which an
# interrupted uninstall leaves, so it passed unnoticed.
def _metadata(name: str | None = "requests", version: str | None = "2.32.5") -> bytes:
    """A METADATA file with this Name and Version; None leaves the field out."""

    lines = ["Metadata-Version: 2.1"]
    lines += [] if name is None else [f"Name: {name}"]
    lines += [] if version is None else [f"Version: {version}"]
    return ("\n".join(lines) + "\n").encode()


NOT_UTF8 = _metadata() + b"Summary: caf\xe9\n"
NOT_UTF8_AT = NOT_UTF8.index(b"\xe9")
NUMPY = {"numpy-1.26.4.dist-info": _metadata("numpy", "1.26.4")}
INSTALLED_PACKAGES = check.installed_packages  # before any test replaces it


def _site(tmp_path, records):
    """A site-packages folder holding `records`: folder name to its METADATA, None for no
    file, or file names to contents."""

    site = tmp_path / "site"
    for folder, files in records.items():
        (site / folder).mkdir(parents=True)
        files = files if isinstance(files, dict) else {} if files is None else {"METADATA": files}
        for name, text in files.items():
            (site / folder / name).write_bytes(text)
    return site


def _installed(monkeypatch, site, own=True):
    """installed_packages() over `site` alone, as this environment's own site-packages or not."""

    monkeypatch.setattr(check, "own_site_packages", lambda: {site.resolve()} if own else set())
    found, unusable = check.installed_packages(metadata.distributions(path=[str(site)]))
    return found, [str(record) for record in unusable]


def test_each_readable_record_is_found_and_a_folder_without_metadata_is_skipped(
    monkeypatch, tmp_path
):
    site = _site(
        tmp_path,
        {
            **NUMPY,
            "typing_extensions-4.16.0.dist-info": _metadata("Typing_Extensions", "4.16.0"),
            "requests-2.32.5.dist-info": None,  # what an interrupted uninstall can leave
        },
    )
    assert _installed(monkeypatch, site) == (
        {"numpy": {Version("1.26.4")}, "typing-extensions": {Version("4.16.0")}},
        [],
    )


@pytest.mark.parametrize(
    "text, problem",
    [
        (
            NOT_UTF8,
            f"its METADATA is not valid UTF-8 (byte {NOT_UTF8_AT}: invalid continuation byte)",
        ),
        (_metadata(version=None), "its METADATA names no version"),
        (
            _metadata(version="one"),
            "its METADATA names version 'one', which is not a valid version",
        ),
        (_metadata(name=None), "its METADATA names no package"),
        (b"", "its METADATA is empty"),
    ],
    ids=["not valid UTF-8", "no version", "an invalid version", "no name", "empty"],
)
def test_a_record_whose_metadata_cannot_be_used_is_named_with_the_way_out(
    monkeypatch, tmp_path, text, problem
):
    site = _site(tmp_path, {**NUMPY, "requests-2.32.5.dist-info": text})
    record = site / "requests-2.32.5.dist-info"
    assert _installed(monkeypatch, site) == (
        {"numpy": {Version("1.26.4")}},
        [f"requests: `{record}`: {problem}. {check.REPLACE}"],
    )


def test_a_record_whose_metadata_cannot_be_opened_is_not_taken_for_a_leftover(
    monkeypatch, tmp_path
):
    site = _site(tmp_path, {**NUMPY, "requests-2.32.5.dist-info": _metadata()})
    record = site / "requests-2.32.5.dist-info"
    with unopenable(record / "METADATA"):
        found, [problem] = _installed(monkeypatch, site)
    assert found == {"numpy": {Version("1.26.4")}}
    # Not a reinstall: pip could not move a METADATA held open, and left its copy behind.
    assert problem.startswith(
        f"requests: `{record}`: its METADATA cannot be opened (PermissionError: "
    )
    assert problem.endswith(f"). {check.RELEASE}")


def test_a_damaged_record_outside_this_environment_is_traced_to_the_path(monkeypatch, tmp_path):
    site = _site(tmp_path, {"requests-2.32.5.dist-info": NOT_UTF8})
    record = site / "requests-2.32.5.dist-info"
    assert _installed(monkeypatch, site, own=False)[1] == [
        f"requests: `{record}`: its METADATA is not valid UTF-8 (byte {NOT_UTF8_AT}: invalid "
        f"continuation byte). {check.ELSEWHERE}"
    ]


def test_an_egg_info_file_is_named_as_the_record_itself(monkeypatch, tmp_path):
    # An old install can leave its metadata as one .egg-info file, read whole.
    site = tmp_path / "site"
    site.mkdir()
    record = site / "legacy-1.0-py3.12.egg-info"
    record.write_bytes(NOT_UTF8)
    assert _installed(monkeypatch, site)[1] == [
        f"legacy: `{record}`: it is not valid UTF-8 (byte {NOT_UTF8_AT}: invalid "
        f"continuation byte). {check.REPLACE}"
    ]
    record.write_bytes(_metadata("legacy", "1.0"))
    assert _installed(monkeypatch, site) == ({"legacy": {Version("1.0")}}, [])
    with unopenable(record):
        [problem] = _installed(monkeypatch, site)[1]
    assert problem.startswith(f"legacy: `{record}`: it cannot be opened (PermissionError: ")


class _Elsewhere(metadata.Distribution):
    """A record from a finder that keeps it outside any folder, as importlib.metadata allows."""

    def __init__(self, text):
        self._text = text

    def read_text(self, filename):
        return self._text.decode() if filename == "METADATA" else None

    def locate_file(self, path):
        return path


def test_a_record_with_no_folder_is_reported_without_one(monkeypatch):
    monkeypatch.setattr(check, "own_site_packages", set)
    records = [_Elsewhere(NOT_UTF8), _Elsewhere(b""), _Elsewhere(_metadata("listed", "1.0"))]
    found, unusable = check.installed_packages(records)
    # With no metadata and no folder, it cannot be told from a leftover: it is passed over.
    assert found == {"listed": {Version("1.0")}}
    assert [str(record) for record in unusable] == [
        f"a package record: its metadata is not valid UTF-8 (byte {NOT_UTF8_AT}: invalid "
        f"continuation byte). {check.UNPLACED}"
    ]


def test_a_record_naming_no_package_is_reported_wherever_it_lies(monkeypatch, tmp_path):
    # Codex's review (21 December, 12:50Z): a record that gives a Version but no Name, in a
    # ZIP archive on Python's path or from another finder, passed the exact check.
    archive = tmp_path / "records.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("example-2.0.dist-info/METADATA", _metadata(name=None, version="2.0"))
        handle.writestr("listed-1.0.dist-info/METADATA", _metadata("listed", "1.0"))
    monkeypatch.setattr(check, "own_site_packages", set)
    found, unusable = check.installed_packages(metadata.distributions(path=[str(archive)]))
    assert found == {"listed": {Version("1.0")}}
    record = zipfile.Path(str(archive), "example-2.0.dist-info/")
    assert [str(problem) for problem in unusable] == [
        f"example: `{record}`: its METADATA names no package. {check.UNPLACED}"
    ]
    records = [_Elsewhere(_metadata(name=None, version="2.0")), _Elsewhere(b"")]
    found, unusable = check.installed_packages(records)
    assert (found, [str(problem) for problem in unusable]) == (
        {},
        [f"a package record: its metadata names no package. {check.UNPLACED}"],
    )


def test_a_version_too_long_to_read_is_one_short_problem(monkeypatch, tmp_path):
    # Codex's review (12:50Z): past this interpreter's limit on digits, packaging raises a
    # ValueError that is not InvalidVersion, and the check stopped with a traceback.
    limit = sys.get_int_max_str_digits()
    if not limit:
        pytest.skip("this Python converts numbers of any length")
    digits = "1" * (limit + 300)
    site = _site(tmp_path, {**NUMPY, "requests-2.32.5.dist-info": _metadata(version=digits)})
    found, [problem] = _installed(monkeypatch, site)
    assert found == {"numpy": {Version("1.26.4")}}
    assert problem == (
        f"requests: `{site / 'requests-2.32.5.dist-info'}`: its METADATA names version "
        f"'{digits[:40]}'... ({len(digits):,} characters), which cannot be read as a version. "
        f"{check.REPLACE}"
    )


def _check_site(monkeypatch, tmp_path, records, *flags, held=None):
    """The whole check, with numpy and requests locked, over real records in one folder.

    held: a file in that folder that cannot be opened while the check runs.
    """

    site = _site(tmp_path, records)
    monkeypatch.setattr(check, "own_site_packages", lambda: {site.resolve()})
    monkeypatch.setattr(
        check,
        "installed_packages",
        lambda: INSTALLED_PACKAGES(metadata.distributions(path=[str(site)])),
    )
    monkeypatch.setattr(check, "arrow_round_trip", lambda: None)
    monkeypatch.setattr(check, "environment_problem", lambda: None)
    lock = tmp_path / "requirements.txt"
    lock.write_text("numpy==1.26.4\nrequests==2.32.5\n", encoding="utf-8")
    with unopenable(site / held) if held else nullcontext():
        return check.main(["--requirement", str(lock), *flags])


@pytest.mark.parametrize("flags", [[], ["--exact"]], ids=["normal", "exact"])
@pytest.mark.parametrize("metadata_file", ["held open", "empty", "readable", "missing"])
def test_pkg_info_stands_in_only_where_a_record_has_no_metadata_file(
    monkeypatch, tmp_path, capsys, flags, metadata_file
):
    # Codex's review (12:50Z): importlib.metadata reads PKG-INFO in place of a METADATA it
    # cannot open or that is empty, so the lock matched a version the record does not hold.
    files = {"METADATA": _metadata(version="0.1"), "PKG-INFO": _metadata(version="2.32.5")}
    if metadata_file == "empty":
        files["METADATA"] = b""
    elif metadata_file == "missing":
        del files["METADATA"]
    records = {**NUMPY, "requests-2.32.5.dist-info": files}
    held = "requests-2.32.5.dist-info/METADATA" if metadata_file == "held open" else None
    result = _check_site(monkeypatch, tmp_path, records, *flags, held=held)
    out = capsys.readouterr().out
    record = tmp_path / "site" / "requests-2.32.5.dist-info"
    expected = {
        "held open": f"requests: `{record}`: its METADATA cannot be opened (PermissionError: ",
        "empty": f"requests: `{record}`: its METADATA is empty. {check.REPLACE}",
        "readable": "requests: 0.1 installed; locked at 2.32.5",  # METADATA's own version
        "missing": None,  # PKG-INFO is all the record has, as importlib.metadata reads it
    }[metadata_file]
    if expected is None:
        assert result == 0 and "2 packages locked for this platform; 0 problems." in out
    else:
        assert result == 1 and expected in out
        assert "2 packages locked for this platform; 1 problems." in out
    if metadata_file == "held open":
        assert f"). {check.RELEASE}" in out


@pytest.mark.parametrize("flags", [[], ["--exact"]], ids=["normal", "exact"])
@pytest.mark.parametrize("damaged", ["numpy", "requests", "playwright"])
def test_an_unusable_record_fails_either_check_once_and_without_a_traceback(
    monkeypatch, tmp_path, capsys, flags, damaged
):
    records = {**NUMPY, "requests-2.32.5.dist-info": _metadata()}
    assert _check_site(monkeypatch, tmp_path, records, *flags) == 0
    assert "2 packages locked for this platform; 0 problems." in capsys.readouterr().out
    # The same record with its METADATA garbled; playwright is in no lock.
    folder = f"{damaged}-1.0.dist-info"
    records = {name: text for name, text in records.items() if not name.startswith(damaged)}
    assert _check_site(monkeypatch, tmp_path / "again", {**records, folder: NOT_UTF8}, *flags) == 1
    out = capsys.readouterr().out
    record = tmp_path / "again" / "site" / folder
    assert f"{damaged}: `{record}`: its METADATA is not valid UTF-8" in out
    assert f"{damaged}: not installed" not in out  # it is there; what it installed is unknown
    assert "installed but not in" not in out
    assert "2 packages locked for this platform; 1 problems." in out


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
