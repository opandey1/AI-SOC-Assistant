"""The interpreter check the console runs before it imports pandas (src/python_support.py).

numpy reports a .venv whose Python changed under its packages as "you should not try to
import numpy from its source directory". On 12 December the owner's console stopped with
exactly that after `python -m venv .venv` re-pointed a Python 3.12 environment at 3.13.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest

from src import python_support

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RUNNING = tuple(sys.version_info[:2])
OTHER = (3, 11) if RUNNING == (3, 12) else (3, 12)
BASE = str(Path(getattr(sys, "_base_executable", None) or sys.executable))


def _numpy(monkeypatch, *tags, version="1.26.4"):
    monkeypatch.setattr(python_support, "numpy_build", lambda: (version, set(tags)))


@pytest.mark.parametrize("minor", [11, 12])
def test_a_supported_python_with_a_matching_numpy_passes(monkeypatch, minor):
    _numpy(monkeypatch, f"cp3{minor}")
    monkeypatch.setattr(python_support, "way_out", pytest.fail)  # not worked out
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


# The project's environment, from its own files (Codex's E15 review, 11:56Z): nothing in it
# is run, so a timeout cannot be taken for damage, and no untrusted program is started.


def _venv(root, *, version="3.12.14", key="version", home=None, numpy="cp312", posix=False):
    """A project .venv's files: pyvenv.cfg and, unless numpy is None, numpy's record.

    numpy is the wheel's Python tag; "" records no tag, as a conda or source build does.
    """

    venv = root / ".venv"
    venv.mkdir()
    if version is not None:
        (venv / "pyvenv.cfg").write_text(
            f"home = {root if home is None else home}\ninclude-system-site-packages = false\n"
            f"{key} = {version}\n",
            encoding="utf-8",
        )
    if numpy is not None:
        major, minor = (version or "3.12").split(".")[:2]
        lib = ("lib", f"python{major}.{minor}") if posix else ("Lib",)
        record = venv.joinpath(*lib, "site-packages", "numpy-1.26.4.dist-info")
        record.mkdir(parents=True)
        (record / "METADATA").write_text(
            "Metadata-Version: 2.1\nName: numpy\nVersion: 1.26.4\n", encoding="utf-8"
        )
        tags = f"Tag: {numpy}-{numpy}-win_amd64\n" if numpy else ""
        (record / "WHEEL").write_text(f"Wheel-Version: 1.0\n{tags}", encoding="utf-8")
    return venv


@pytest.mark.parametrize("posix", [False, True])
def test_a_sound_environment_reads_as_usable(tmp_path, posix):
    venv = _venv(tmp_path, posix=posix)
    assert python_support.read_venv(venv) == python_support.Venv("usable", version=(3, 12))


def test_virtualenv_s_version_key_and_an_untagged_numpy_are_read(tmp_path):
    venv = _venv(tmp_path, key="version_info", version="3.11.9.final.0", numpy="")
    assert python_support.read_venv(venv) == python_support.Venv("usable", version=(3, 11))


@pytest.mark.parametrize(
    "files, expected",
    [
        (
            {"version": None, "numpy": None},
            ("unreadable", "has no `pyvenv.cfg` that names its Python version", None),
        ),
        (
            {"key": "home_only"},
            ("unreadable", "has no `pyvenv.cfg` that names its Python version", None),
        ),
        (
            {"version": "3.13.1", "numpy": "cp312"},
            ("damaged", "records Python 3.13, which this project does not support", (3, 13)),
        ),
        (
            {"numpy": "cp311"},
            (
                "damaged",
                "records Python 3.12, but its numpy 1.26.4 was installed for Python 3.11",
                (3, 12),
            ),
        ),
        ({"numpy": None}, ("no numpy", "", (3, 12))),
    ],
)
def test_what_the_environment_s_files_show(tmp_path, files, expected):
    venv = _venv(tmp_path, **files)
    assert python_support.read_venv(venv) == python_support.Venv(*expected)


def test_an_environment_whose_base_python_is_gone_is_damaged(tmp_path):
    gone = tmp_path / "Python312"
    venv = _venv(tmp_path, home=gone)
    assert python_support.read_venv(venv) == python_support.Venv(
        "damaged", f"records a base Python in `{gone}`, which is no longer there", (3, 12)
    )


@pytest.mark.skipif(os.name != "nt", reason="UNC paths are Windows paths")
def test_a_base_python_on_a_network_share_is_not_judged(tmp_path):
    venv = _venv(tmp_path, home=r"\\server\share\Python312")
    assert python_support.read_venv(venv) == python_support.Venv("usable", version=(3, 12))


def test_no_environment_is_missing(tmp_path):
    assert python_support.read_venv(tmp_path / ".venv") == python_support.Venv("missing")


class _Found:
    """A numpy record found in ``folder``."""

    def __init__(self, folder):
        self.folder = folder

    def locate_file(self, path):
        return self.folder / path


def test_a_numpy_record_found_outside_this_environment(monkeypatch, tmp_path):
    assert python_support.numpy_outside_environment() is None  # this environment's own
    monkeypatch.setattr(python_support.metadata, "distribution", lambda name: _Found(tmp_path))
    assert python_support.numpy_outside_environment() == tmp_path.resolve()
    inside = Path(sys.prefix) / "site-packages"
    monkeypatch.setattr(python_support.metadata, "distribution", lambda name: _Found(inside))
    assert python_support.numpy_outside_environment() is None

    def missing(name):
        raise python_support.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(python_support.metadata, "distribution", missing)
    assert python_support.numpy_outside_environment() is None


class _Unreadable:
    """A local folder whose details cannot be read."""

    drive = ""

    def stat(self):
        raise PermissionError("denied")


def test_a_folder_that_cannot_be_read_is_not_taken_for_gone(tmp_path):
    assert not python_support._gone(_Unreadable())
    assert python_support._gone(tmp_path / "Python312")
    assert not python_support._gone(tmp_path)


def test_pythonpath_entries_that_cannot_be_resolved_are_skipped(tmp_path):
    entries = os.pathsep.join(["bad\0entry", str(tmp_path)])
    assert python_support._on_pythonpath(tmp_path.resolve(), entries)
    assert not python_support._on_pythonpath(tmp_path.resolve(), "bad\0entry")


def test_a_build_for_another_interpreter_is_named_by_its_tag():
    assert python_support._built_for({"pp310", "cp311"}) == "Python 3.11 and pp310"


def test_the_python_running_now_is_named_by_its_own_path(tmp_path):
    assert python_support.independent_base(tmp_path / ".venv") == python_support.Interpreter(
        BASE, RUNNING
    )


def test_network_paths_are_recognised_without_touching_them():
    assert python_support._network(PureWindowsPath(r"\\server\share\Python312\python.exe"))
    assert python_support._network(PureWindowsPath(r"\\?\UNC\server\share\python.exe"))
    assert not python_support._network(PureWindowsPath(r"C:\Python312\python.exe"))
    assert not python_support._network(PurePosixPath("/usr/bin/python3.12"))


def test_paths_become_commands_for_each_shell():
    assert python_support._command(r"C:\Users\O'Brien\py\python.exe", windows=True) == (
        r"& 'C:\Users\O''Brien\py\python.exe'"
    )
    assert python_support._command("/opt/my python/bin/python3.12", windows=False) == (
        "'/opt/my python/bin/python3.12'"
    )
    assert python_support._command("/usr/bin/python3.12", windows=False) == "/usr/bin/python3.12"


@pytest.mark.parametrize(
    "why", ["unsupported", "pypy", "relative", "network", "not a file", "inside the venv"]
)
def test_a_python_that_cannot_create_the_environment_is_not_named(tmp_path, why):
    venv = tmp_path / ".venv"
    inside = venv / "Scripts" / "python.exe"
    inside.parent.mkdir(parents=True)
    inside.write_bytes(b"")
    arguments = {
        "unsupported": {"version_info": (3, 13, 0)},
        "pypy": {"implementation": "pypy"},
        "relative": {"executable": "python3.12"},
        "network": {"executable": r"\\server\share\Python312\python.exe"},
        "not a file": {"executable": str(tmp_path / "python.exe")},
        "inside the venv": {"executable": str(inside)},  # the environment it would replace
    }[why]
    assert python_support.independent_base(venv, **arguments) is None


# What the console says (Codex's E15 review): keep a working environment, and replace a
# damaged one only by moving it aside, building and checking the new one, then deleting it.

OWN = {True: r".venv\Scripts\python.exe", False: ".venv/bin/python"}
CHOSEN = python_support.Interpreter(r"C:\Program Files\Python312\python.exe", (3, 12))


def _advice(*, state="usable", detail="", version=(3, 12), windows=True, **situation):
    situation = {"running_here": False, "outside": None, "base": None, **situation}
    project = python_support.Venv(state, detail, version)
    return python_support.advise(project=project, windows=windows, **situation)


def _commands(message, windows):
    """pip and the console run the environment's own Python; nothing is an alias."""

    own = OWN[windows]
    assert f"`{own} -m streamlit run streamlit_app.py`" in message
    assert "`python -m pip" not in message and "`pip " not in message
    assert "py -3" not in message and OWN[not windows] not in message


def _moves_nothing(message):
    for step in ("Rename-Item", "mv .venv", ".venv-old", "-m venv"):
        assert step not in message


def _replaces(message, windows):
    """Moved aside, then created, installed, checked and started; deleted only after that."""

    order = [
        "Rename-Item .venv .venv-old" if windows else "mv .venv .venv-old",
        "-m venv .venv`",
        f"`{OWN[windows]} -m pip install -r requirements.txt`",
        f"`{OWN[windows]} -m scripts.check_environment`",
        f"`{OWN[windows]} -m streamlit run streamlit_app.py`",
        "Delete `.venv-old` once the console runs.",
        "If the new environment does not work, delete it and rename `.venv-old` back to `.venv`.",
    ]
    place = message.index(order[0])  # the replacement starts by moving the old one aside
    for text in order[1:]:
        place = message.index(text, place + 1)  # each step follows the one before
    assert message.count("Delete") == 1 and "delete `.venv`" not in message.lower()
    _commands(message, windows)


@pytest.mark.parametrize("on_pythonpath", [True, False])
def test_a_numpy_record_from_outside_leaves_the_environment_alone(tmp_path, on_pythonpath):
    # Codex's case: a sound .venv with a stray record put first on Python's path.
    folder = (tmp_path / "site").resolve()
    pythonpath = os.pathsep.join(["unrelated", str(folder)]) if on_pythonpath else "unrelated"
    source = (
        "PYTHONPATH adds that folder"
        if on_pythonpath
        else "something adds that folder to Python's path: PYTHONPATH, a .pth file or the user "
        "site-packages"
    )
    message = _advice(running_here=True, outside=folder, base=CHOSEN, pythonpath=pythonpath)
    assert message == (
        f"That numpy record is in `{folder}`, outside this environment, and {source}. The "
        "environment itself needs no change: remove what adds that folder, or open a new "
        "shell without it, and start the console again."
    )


@pytest.mark.parametrize("windows", [True, False])
def test_a_working_project_venv_is_checked_and_used(windows):
    # The console was started by another Python (here, say, the Store's 3.13).
    own = OWN[windows]
    message = _advice(windows=windows, base=CHOSEN)
    assert message == (
        "The project's `.venv` records Python 3.12 and a numpy built for it, so nothing needs "
        f"deleting. From the project folder, check it with `{own} -m scripts.check_environment`"
        ", and if that reports no problems, start the console with "
        f"`{own} -m streamlit run streamlit_app.py`."
    )
    _moves_nothing(message)


def test_a_project_venv_without_numpy_gets_the_lock():
    message = _advice(state="no numpy")
    assert message.startswith("The project's `.venv` records Python 3.12 but has no numpy yet.")
    assert rf"`{OWN[True]} -m pip install -r requirements.txt`" in message
    _moves_nothing(message)
    _commands(message, windows=True)


@pytest.mark.parametrize("windows", [True, False])
def test_an_unreadable_project_venv_is_checked_before_anything_moves(windows):
    detail = "has no `pyvenv.cfg` that names its Python version"
    message = _advice(state="unreadable", detail=detail, version=None, windows=windows)
    assert message.startswith(
        f"The project's `.venv` {detail}, so it is kept as it is. From the project folder, "
        f"check it with `{OWN[windows]} -m scripts.check_environment`. Only if that cannot run "
        "or reports a problem, replace it without losing it."
    )
    _replaces(message, windows)


@pytest.mark.parametrize("windows", [True, False])
@pytest.mark.parametrize("running_here", [True, False])
def test_a_damaged_project_venv_is_replaced_without_losing_it(windows, running_here):
    detail = "records Python 3.12, but its numpy 1.26.4 was installed for Python 3.11"
    message = _advice(state="damaged", detail=detail, windows=windows, running_here=running_here)
    lead = "This is the project's `.venv`." if running_here else f"The project's `.venv` {detail}."
    assert message.startswith(f"{lead} Replace it without losing it. Stop the console if it is")
    _replaces(message, windows)


def test_the_replacement_names_the_exact_python_found():
    message = _advice(state="damaged", running_here=True, base=CHOSEN)
    assert message == (
        "This is the project's `.venv`. Replace it without losing it. Stop the console if it "
        "is running, then, from the project folder:\n\n"
        "1. Move the old environment aside: `Rename-Item .venv .venv-old`.\n"
        "2. Create a new one with this Python 3.12: "
        r"`& 'C:\Program Files\Python312\python.exe' -m venv .venv`." + "\n"
        r"3. Install the lock with its own Python, `.venv\Scripts\python.exe -m pip install -r "
        r"requirements.txt`, and check it with `.venv\Scripts\python.exe -m "
        "scripts.check_environment`.\n"
        r"4. Start the console with `.venv\Scripts\python.exe -m streamlit run streamlit_app.py`."
        "\n\nDelete `.venv-old` once the console runs. If the new environment does not work, "
        "delete it and rename `.venv-old` back to `.venv`."
    )


@pytest.mark.parametrize("windows", [True, False])
def test_without_a_python_to_name_the_operator_finds_one(windows):
    # Codex's environment: no py launcher, and a bare `python` that is the Store's 3.13. No
    # launcher or alias is assumed: the operator gives a full path.
    message = _advice(state="damaged", running_here=True, windows=windows)
    if windows:
        assert (
            "with a CPython 3.12 or 3.11, named by its full path (`py -0p` lists the ones the "
            "Python launcher knows, if it is installed; if there is none, install CPython 3.12 "
            r"first): `& 'C:\path\to\python.exe' -m venv .venv`." in message
        )
    else:
        assert (
            "named by its full path (`command -v python3.12 python3.11` shows the ones on PATH; "
            "if there is none, install CPython 3.12 first): `/path/to/python3.12 -m venv .venv`."
            in message
        )
    _replaces(message, windows)


def test_without_a_project_venv_one_is_created(tmp_path):
    base = python_support.Interpreter("/opt/python 3.12/bin/python3.12", (3, 12))
    message = _advice(state="missing", version=None, windows=False, base=base)
    assert message == (
        "There is no project `.venv` yet. From the project folder:\n\n"
        "1. Create a new one with this Python 3.12: "
        "`'/opt/python 3.12/bin/python3.12' -m venv .venv`.\n"
        "2. Install the lock with its own Python, `.venv/bin/python -m pip install -r "
        "requirements.txt`, and check it with `.venv/bin/python -m scripts.check_environment`.\n"
        "3. Start the console with `.venv/bin/python -m streamlit run streamlit_app.py`."
    )


def test_the_way_out_reads_the_files_here(tmp_path):
    # Another environment (this one) is running, and the project's .venv is sound.
    assert python_support.way_out(_venv(tmp_path), windows=False).startswith(
        "The project's `.venv` records Python 3.12 and a numpy built for it"
    )
    # No .venv at all: this Python, by its own path, creates one.
    message = python_support.way_out(tmp_path / "none", windows=True)
    assert f"`{python_support._command(BASE, True)} -m venv .venv`" in message


@pytest.fixture
def no_program(monkeypatch):
    """Fail the test if anything starts a program."""

    def started(*args, **kwargs):
        pytest.fail(f"a program was started: {args!r}")

    monkeypatch.setattr(subprocess.Popen, "__init__", started)
    for module, name in [
        (os, "system"),
        (os, "popen"),
        (os, "startfile"),
        (os, "execv"),
        (os, "spawnv"),
        (os, "posix_spawn"),
    ]:
        if hasattr(module, name):
            monkeypatch.setattr(module, name, started)


@pytest.mark.parametrize(
    "files", [None, {"version": None}, {"numpy": "cp311"}, {"numpy": None}, {}]
)
def test_working_out_the_way_out_starts_no_program(no_program, monkeypatch, tmp_path, files):
    venv = tmp_path / ".venv" if files is None else _venv(tmp_path, **files)
    _numpy(monkeypatch, f"cp{OTHER[0]}{OTHER[1]}")  # the running environment is mismatched
    for windows in (True, False):
        assert python_support.way_out(venv, windows)
    assert python_support.environment_problem().startswith("This environment runs Python")


def test_the_module_imports_only_the_standard_library_and_starts_nothing():
    tree = ast.parse((PROJECT_ROOT / "src" / "python_support.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module.split(".")[0])
    assert imported <= set(sys.stdlib_module_names) | {"__future__"}
    assert not imported & {"subprocess", "multiprocessing", "asyncio", "pty", "webbrowser"}
    called = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert not called & {"system", "popen", "startfile", "execv", "spawnv", "posix_spawn"}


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


# The stop itself (E15, Codex's second E14 note). The test above reads where the imports
# are written; it cannot see an import inside a try, or one between the check and st.stop().
# Here the console runs in a fresh interpreter, where numpy, pandas and PyArrow have not
# been loaded, and they cannot load until it has stopped, as in an environment whose numpy
# was installed for another Python. Every attempt is recorded, even one the app catches, and
# so is any program started before the stop.
FRESH_CONSOLE = """
import importlib.abc
import json
import os
import subprocess
import sys

script, site = sys.argv[1:3]
REFUSED = {"numpy", "pandas", "pyarrow"}
preloaded = sorted(name for name in sys.modules if name.split(".")[0] in REFUSED)
stopped = []
refused = []
started = []


class Refuse(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if not stopped and name.split(".")[0] in REFUSED:
            refused.append(name)
            raise ImportError(f"{name} cannot load in this environment")
        return None


def refuse_programs(owner, name):
    real = getattr(owner, name)

    def start(*args, **kwargs):
        if not stopped:
            started.append(f"{name}{args[-1:]!r}")
            raise OSError("no program may start before the console stops")
        return real(*args, **kwargs)

    setattr(owner, name, start)


sys.meta_path.insert(0, Refuse())
sys.path.insert(0, site)  # its numpy record names another Python
for owner, name in [(subprocess.Popen, "__init__"), (os, "system"), (os, "popen")]:
    refuse_programs(owner, name)

import streamlit
from streamlit.testing.v1 import AppTest

stop = streamlit.stop


def stop_and_record():
    stopped.append(True)
    stop()


streamlit.stop = stop_and_record
app = AppTest.from_file(script, default_timeout=60).run()
print(
    json.dumps(
        {
            "preloaded": preloaded,
            "refused": refused,
            "started": started,
            "stopped": bool(stopped),
            "errors": [element.value for element in app.error],
            "exceptions": [element.value for element in app.exception],
            "drawn": len(app.header) + len(app.segmented_control) + len(app.text_input),
        }
    )
)
"""


def _fresh_console(script: Path, tmp_path: Path) -> dict:
    record = tmp_path / "site" / "numpy-1.26.4.dist-info"
    record.mkdir(parents=True)
    (record / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: numpy\nVersion: 1.26.4\n", encoding="utf-8"
    )
    tag = f"cp{OTHER[0]}{OTHER[1]}"
    (record / "WHEEL").write_text(
        f"Wheel-Version: 1.0\nRoot-Is-Purelib: false\nTag: {tag}-{tag}-win_amd64\n",
        encoding="utf-8",
    )
    completed = subprocess.run(
        [sys.executable, "-I", "-c", FRESH_CONSOLE, str(script), str(tmp_path / "site")],
        capture_output=True,
        text=True,
        timeout=180,
        cwd=PROJECT_ROOT,
        env={name: value for name, value in os.environ.items() if name != "PYTHONPATH"},
    )
    assert completed.returncode == 0, completed.stderr[-3000:]
    return json.loads(completed.stdout.strip().splitlines()[-1])


def test_a_mismatched_console_stops_before_numpy_or_pandas_load(tmp_path):
    result = _fresh_console(PROJECT_ROOT / "streamlit_app.py", tmp_path)
    assert result["preloaded"] == []  # else an import would never reach the refusal
    assert result["refused"] == [] and result["started"] == []
    assert result["stopped"] and result["exceptions"] == [] and result["drawn"] == 0
    # The stray record is outside the running environment, so nothing is to be replaced.
    folder = (tmp_path / "site").resolve()
    assert result["errors"] == [
        f"This environment runs Python {RUNNING[0]}.{RUNNING[1]}, but its numpy 1.26.4 was "
        f"installed for Python {OTHER[0]}.{OTHER[1]}, so it cannot load. That numpy record is "
        f"in `{folder}`, outside this environment, and something adds that folder to Python's "
        "path: PYTHONPATH, a .pth file or the user site-packages. The environment itself needs "
        "no change: remove what adds that folder, or open a new shell without it, and start "
        "the console again."
    ]


def test_the_fresh_console_sees_an_import_that_the_app_catches(tmp_path):
    # The check above must not pass because an attempt went unseen.
    script = tmp_path / "early.py"
    script.write_text(
        "import streamlit as st\n\ntry:\n    import pandas\nexcept ImportError:\n    pass\n"
        "st.error('stopped')\nst.stop()\n",
        encoding="utf-8",
    )
    result = _fresh_console(script, tmp_path)
    assert result["refused"] == ["pandas"]
    assert result["stopped"] and result["errors"] == ["stopped"]
