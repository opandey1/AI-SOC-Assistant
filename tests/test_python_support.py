"""The interpreter check the console runs before it imports pandas (src/python_support.py).

numpy reports a .venv whose Python changed under its packages as "you should not try to
import numpy from its source directory". On 12 December the owner's console stopped with
exactly that after `python -m venv .venv` re-pointed a Python 3.12 environment at 3.13.
"""

from __future__ import annotations

import ast
import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from src import python_support

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RUNNING = tuple(sys.version_info[:2])


def _numpy(monkeypatch, *tags, version="1.26.4"):
    monkeypatch.setattr(python_support, "numpy_build", lambda: (version, set(tags)))


@pytest.mark.parametrize("minor", [11, 12])
def test_a_supported_python_with_a_matching_numpy_passes(monkeypatch, minor):
    _numpy(monkeypatch, f"cp3{minor}")
    monkeypatch.setattr(python_support, "way_out", pytest.fail)  # not looked for
    assert python_support.environment_problem((3, minor, 0), "cpython") is None


@pytest.mark.parametrize("version", [(3, 13, 14), (3, 10, 12), (3, 14, 0)])
def test_an_unsupported_python_is_named_with_the_way_out(monkeypatch, version):
    _numpy(monkeypatch, "cp312")
    monkeypatch.setattr(python_support, "way_out", lambda: "What to do.")
    message = python_support.environment_problem(version, "cpython")
    assert message == (
        f"This environment runs Python {version[0]}.{version[1]} (`{sys.executable}`). "
        "AI-SOC-Assistant supports Python 3.11 and 3.12, the versions its locked packages "
        "are tested with. What to do."
    )


def test_numpy_installed_for_another_python_is_named(monkeypatch):
    # The same mix-up between two supported versions: numpy fails to load just the same.
    _numpy(monkeypatch, "cp311")
    monkeypatch.setattr(python_support, "way_out", lambda: "What to do.")
    assert python_support.environment_problem((3, 12, 14), "cpython") == (
        "This environment runs Python 3.12, but its numpy 1.26.4 was installed for "
        "Python 3.11, so it cannot load. What to do."
    )


def test_nothing_to_compare_is_not_a_problem(monkeypatch):
    monkeypatch.setattr(python_support, "numpy_build", lambda: None)
    assert python_support.environment_problem((3, 12, 0), "cpython") is None
    # The tags are CPython's, so another interpreter is not judged by them.
    _numpy(monkeypatch, "cp311")
    assert python_support.environment_problem((3, 12, 0), "pypy") is None
    # A pure-Python build loads anywhere.
    _numpy(monkeypatch, "py3")
    assert python_support.environment_problem((3, 12, 0), "cpython") is None


class _Distribution:
    version = "1.26.4"

    def __init__(self, wheel):
        self._wheel = wheel

    def read_text(self, name):
        assert name == "WHEEL"
        return self._wheel


@pytest.mark.parametrize(
    "wheel, expected",
    [
        ("Wheel-Version: 1.0\nRoot-Is-Purelib: false\nTag: cp312-cp312-win_amd64\n", {"cp312"}),
        (
            "Tag: cp311-cp311-manylinux_2_17_x86_64\nTag: cp311-cp311-manylinux2014_x86_64\n",
            {"cp311"},
        ),
        ("Tag: py2.py3-none-any\n", {"py2", "py3"}),
        ("Wheel-Version: 1.0\nGenerator: conda\n", None),  # no tags recorded
        (None, None),  # no WHEEL file at all
    ],
)
def test_numpy_build_reads_the_tags_of_the_installed_wheel(monkeypatch, wheel, expected):
    monkeypatch.setattr(python_support.metadata, "distribution", lambda name: _Distribution(wheel))
    assert python_support.numpy_build() == (None if expected is None else ("1.26.4", expected))


def test_numpy_build_without_numpy_installed(monkeypatch):
    def missing(name):
        raise python_support.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(python_support.metadata, "distribution", missing)
    assert python_support.numpy_build() is None


def test_this_environment_passes():
    # The real interpreter and the real numpy, on each Python in the CI matrix.
    build = python_support.numpy_build()
    if build is not None:  # None for a conda or source install
        assert f"cp{sys.version_info[0]}{sys.version_info[1]}" in build[1]
    assert python_support.environment_problem() is None


# The way out (E15, Codex's first E14 note): look before advising, keep a .venv that still
# works, and run pip and the console with the environment's own Python.

OWN = {True: r".venv\Scripts\python.exe", False: ".venv/bin/python"}
PY312 = {"version": [3, 12], "implementation": "cpython", "numpy": "1.26.4", "problem": None}


def _commands(message, windows):
    """The new environment's own Python runs pip and the console; nothing needs activating."""

    own = OWN[windows]
    assert f"`{own} -m streamlit run streamlit_app.py`" in message
    assert "`python -m pip" not in message and "`pip " not in message
    assert OWN[not windows] not in message


def _no_search(*args, **kwargs):
    pytest.fail("no other Python should be looked for")


@pytest.mark.parametrize("windows", [True, False])
def test_a_working_project_venv_is_used_not_deleted(monkeypatch, tmp_path, windows):
    # The console was started by another Python (here, say, the Store's 3.13), while the
    # project's .venv still works: nothing needs deleting or installing.
    venv = tmp_path / ".venv"
    venv.mkdir()
    probed = []
    monkeypatch.setattr(python_support, "probe", lambda path: probed.append(path) or PY312)
    monkeypatch.setattr(python_support, "find_python", _no_search)
    message = python_support.way_out(venv, windows)
    assert probed == [venv / ("Scripts/python.exe" if windows else "bin/python")]
    assert message == (
        "The project's `.venv` has Python 3.12 and a numpy built for it, so use that "
        f"environment: from the project folder, `{OWN[windows]} -m streamlit run "
        "streamlit_app.py` starts the console."
    )
    _commands(message, windows)


@pytest.mark.parametrize("windows", [True, False])
def test_a_project_venv_without_numpy_gets_the_lock(monkeypatch, tmp_path, windows):
    venv = tmp_path / ".venv"
    venv.mkdir()
    monkeypatch.setattr(python_support, "probe", lambda path: {**PY312, "numpy": None})
    monkeypatch.setattr(python_support, "find_python", _no_search)
    message = python_support.way_out(venv, windows)
    assert message.startswith("The project's `.venv` has Python 3.12 but no numpy yet. ")
    assert f"`{OWN[windows]} -m pip install -r requirements.txt`" in message
    assert "delete" not in message
    _commands(message, windows)


BROKEN = [
    None,  # its interpreter does not start (for example, its base Python was removed)
    {"version": [3, 13], "implementation": "cpython", "numpy": "1.26.4", "problem": "3.13"},
    {**PY312, "problem": "numpy for 3.11"},
    {**PY312, "implementation": "pypy"},
]


@pytest.mark.parametrize("report", BROKEN)
def test_a_broken_project_venv_is_created_again_with_the_python_found(
    monkeypatch, tmp_path, report
):
    venv = tmp_path / ".venv"
    venv.mkdir()
    monkeypatch.setattr(python_support, "probe", lambda path: report)
    found = python_support.Interpreter("py -3.12", (3, 12))
    monkeypatch.setattr(python_support, "find_python", lambda windows: found)
    message = python_support.way_out(venv, windows=True)
    assert message == (
        "From the project folder, delete `.venv` and create it again with Python 3.12: "
        "`py -3.12 -m venv .venv`. Then install the lock with the new environment's own "
        r"Python, `.venv\Scripts\python.exe -m pip install -r requirements.txt`, and start "
        r"the console with `.venv\Scripts\python.exe -m streamlit run streamlit_app.py`. "
        "Running `python -m venv .venv` over an existing environment changes its Python but "
        "keeps the packages installed for the old one."
    )
    _commands(message, windows=True)


def test_the_running_project_venv_is_not_probed_again(monkeypatch):
    # The owner's case: the broken environment is the one running the console.
    monkeypatch.setattr(python_support, "probe", _no_search)
    found = python_support.Interpreter("python3.11", (3, 11))
    monkeypatch.setattr(python_support, "find_python", lambda windows: found)
    message = python_support.way_out(Path(sys.prefix), windows=False)
    assert message.startswith(
        "From the project folder, delete `.venv` and create it again with Python 3.11: "
        "`python3.11 -m venv .venv`. Then install the lock"
    )
    _commands(message, windows=False)


def test_without_a_project_venv_one_is_created(monkeypatch, tmp_path):
    monkeypatch.setattr(python_support, "probe", _no_search)
    found = python_support.Interpreter("python3.12", (3, 12))
    monkeypatch.setattr(python_support, "find_python", lambda windows: found)
    message = python_support.way_out(tmp_path / ".venv", windows=False)
    assert message == (
        "From the project folder, create `.venv` with Python 3.12: `python3.12 -m venv .venv`. "
        "Then install the lock with the new environment's own Python, "
        "`.venv/bin/python -m pip install -r requirements.txt`, and start the console with "
        "`.venv/bin/python -m streamlit run streamlit_app.py`."
    )


@pytest.mark.parametrize("windows", [True, False])
@pytest.mark.parametrize("exists", [True, False])
def test_without_a_usable_python_one_is_installed_before_anything_is_deleted(
    monkeypatch, tmp_path, windows, exists
):
    # Codex's environment: no py launcher, and a bare `python` that is the Store's 3.13.
    venv = Path(sys.prefix) if exists else tmp_path / ".venv"
    monkeypatch.setattr(python_support, "find_python", lambda windows: None)
    message = python_support.way_out(venv, windows)
    where = "through the `py` launcher or on PATH" if windows else "on PATH"
    assert message.startswith(
        f"No CPython 3.12 or 3.11 was found {where}, so install CPython 3.12 first. After "
        "that, from the project folder, "
    )
    create = "py -3.12" if windows else "python3.12"
    assert f"with it: `{create} -m venv .venv`. Then install the lock" in message
    assert ("delete `.venv` and create it again" in message) is exists
    _commands(message, windows)


# Looking for a Python that can create the environment.


def _interpreters(monkeypatch, *, on_path=None, listed=None, base=None, reports=None):
    """A computer with these commands on PATH, these listed by py and these probe reports."""

    on_path = on_path or {}
    monkeypatch.setattr(python_support.shutil, "which", lambda name: on_path.get(name))
    monkeypatch.setattr(python_support, "listed_by_py", lambda launcher: listed or [])
    monkeypatch.setattr(python_support, "running_base", lambda windows: base)
    monkeypatch.setattr(python_support, "probe", lambda path: (reports or {}).get(path))


def _report(minor, implementation="cpython"):
    return {"version": [3, minor], "implementation": implementation, "numpy": None}


def test_the_py_launcher_list_is_probed_by_path(monkeypatch):
    # The probes run each listed path, never `py -3.12`: that would launch, and a launch
    # can install a missing Python. For the same version the launcher comes before PATH.
    _interpreters(
        monkeypatch,
        on_path={"py": r"C:\Windows\py.exe", "python3.12": "python3.12.exe"},
        listed=[r"C:\Python311\python.exe", r"C:\Python312\python.exe"],
        reports={
            r"C:\Python311\python.exe": _report(11),
            r"C:\Python312\python.exe": _report(12),
            "python3.12.exe": _report(12),
        },
    )
    assert python_support.find_python(windows=True) == python_support.Interpreter(
        "py -3.12", (3, 12)
    )


def test_the_newest_version_wins_and_then_the_first_place_it_was_found(monkeypatch):
    base = python_support.Interpreter("& 'C:\\base\\python.exe'", (3, 12))
    _interpreters(
        monkeypatch,
        on_path={"py": "py.exe", "python3.12": "python3.12.exe", "python3.11": "python3.11.exe"},
        listed=["listed-3.11.exe"],
        base=base,
        reports={
            "listed-3.11.exe": _report(11),
            "python3.12.exe": _report(12),
            "python3.11.exe": _report(11),
        },
    )
    assert python_support.find_python(windows=True).command == "python3.12"


def test_unsupported_other_and_silent_interpreters_are_passed_over(monkeypatch):
    _interpreters(
        monkeypatch,
        on_path={"py": "py.exe", "python3.12": "python3.12.exe", "python3.11": "python3.11.exe"},
        listed=["a.exe", "b.exe", "c.exe"],
        reports={
            "a.exe": _report(13),
            "b.exe": _report(12, "pypy"),
            # c.exe and python3.12.exe report nothing: they do not start
            "python3.11.exe": _report(11),
        },
    )
    assert python_support.find_python(windows=True) == python_support.Interpreter(
        "python3.11", (3, 11)
    )


def test_only_windows_asks_the_py_launcher(monkeypatch):
    _interpreters(monkeypatch, on_path={"py": "/usr/bin/py"})
    monkeypatch.setattr(python_support, "listed_by_py", _no_search)
    assert python_support.find_python(windows=False) is None


def test_the_base_of_a_supported_running_python_can_create_the_environment(monkeypatch):
    base = getattr(sys, "_base_executable", None) or sys.executable
    assert python_support.running_base(windows=True) == python_support.Interpreter(
        "& '" + base.replace("'", "''") + "'", RUNNING
    )
    assert python_support.running_base(windows=False).command == shlex.quote(base)
    assert python_support.running_base(True, (3, 13, 0)) is None
    assert python_support.running_base(True, implementation="pypy") is None
    # With nothing on PATH, it is the one found.
    monkeypatch.setattr(python_support.shutil, "which", lambda name: None)
    assert python_support.find_python(windows=False) == python_support.running_base(False)


@pytest.mark.parametrize(
    "output, paths",
    [
        (  # the launcher since Python 3.11, and the install manager's legacy list
            " -V:3.12 *        C:\\Users\\me\\AppData\\Local\\Programs\\Python\\Python312\\python.exe\n"
            " -V:3.11          C:\\Program Files\\Python311\\python.exe\n",
            [
                r"C:\Users\me\AppData\Local\Programs\Python\Python312\python.exe",
                r"C:\Program Files\Python311\python.exe",
            ],
        ),
        (  # the older launcher, with a header that names py.exe mid-line
            "Installed Pythons found by C:\\Windows\\py.exe Launcher for Windows\n"
            " -3.10-64 *     C:\\Python310\\python.exe\n",
            [r"C:\Python310\python.exe"],
        ),
        (
            " -V:3.12 *  \\\\server\\share\\Python312\\python.exe\r\n",
            [r"\\server\share\Python312\python.exe"],
        ),
        (" *               Active venv\nNo installed Pythons found!\n", []),
    ],
)
def test_the_py_launcher_list_is_read(monkeypatch, output, paths):
    def run(command, **kwargs):
        assert command == ["py.exe", "-0p"]  # a list: it launches and installs nothing
        return subprocess.CompletedProcess(command, 0, stdout=output, stderr="")

    monkeypatch.setattr(python_support.subprocess, "run", run)
    assert python_support.listed_by_py("py.exe") == paths


def test_a_launcher_that_does_not_run_lists_nothing(monkeypatch):
    def run(command, **kwargs):
        raise FileNotFoundError(command[0])

    monkeypatch.setattr(python_support.subprocess, "run", run)
    assert python_support.listed_by_py("py.exe") == []


def test_a_probe_runs_this_file_in_the_other_interpreter():
    report = python_support.probe(sys.executable)
    assert report == {
        "version": list(RUNNING),
        "implementation": sys.implementation.name,
        "numpy": python_support._numpy_version(),
        "problem": None,
    }


@pytest.mark.parametrize(
    "returncode, stdout",
    [(1, json.dumps(PY312)), (0, ""), (0, "not json\n"), (0, "[3, 12]\n")],
)
def test_a_probe_that_gets_no_report_gives_none(monkeypatch, returncode, stdout):
    def run(command, **kwargs):
        assert command[1:] == ["-I", str(PROJECT_ROOT / "src" / "python_support.py")]
        return subprocess.CompletedProcess(command, returncode, stdout=stdout, stderr="")

    monkeypatch.setattr(python_support.subprocess, "run", run)
    assert python_support.probe("python") is None


def test_a_probe_of_an_interpreter_that_is_not_there_gives_none(tmp_path):
    assert python_support.probe(tmp_path / "python.exe") is None


def test_paths_become_commands_for_each_shell():
    assert python_support._command(r"C:\Users\O'Brien\py\python.exe", windows=True) == (
        r"& 'C:\Users\O''Brien\py\python.exe'"
    )
    assert python_support._command("/opt/my python/bin/python3.12", windows=False) == (
        "'/opt/my python/bin/python3.12'"
    )
    assert python_support._command("/usr/bin/python3.12", windows=False) == "/usr/bin/python3.12"


def test_the_running_environment_is_recognised(tmp_path):
    assert python_support._runs_in(Path(sys.prefix))
    assert not python_support._runs_in(tmp_path)
    assert not python_support._runs_in(tmp_path / "missing")


def test_the_module_imports_only_the_standard_library():
    tree = ast.parse((PROJECT_ROOT / "src" / "python_support.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module.split(".")[0])
    assert imported <= set(sys.stdlib_module_names) | {"__future__"}


def test_the_console_checks_its_python_before_importing_anything_else():
    # pandas loads numpy, and the src modules load pandas or numpy, so all of them must
    # come after the check. It needs only streamlit, for st.error and st.stop.
    tree = ast.parse((PROJECT_ROOT / "streamlit_app.py").read_text(encoding="utf-8"))
    check = next(
        node.lineno
        for node in tree.body
        if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Call)
        and getattr(node.value.func, "id", None) == "environment_problem"
    )
    imports: dict[str, int] = {}  # the first line that imports each module
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.setdefault(alias.name, node.lineno)
        elif isinstance(node, ast.ImportFrom):
            imports.setdefault(node.module, node.lineno)
    first = {"streamlit", "src.python_support"}
    assert all(imports[name] < check for name in first)
    later = {
        name: line
        for name, line in imports.items()
        if name not in first | {"__future__"} and name.split(".")[0] not in sys.stdlib_module_names
    }
    assert "pandas" in later and "src" in later
    assert all(line > check for line in later.values()), later
