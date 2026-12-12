"""The interpreter check the console runs before it imports pandas (src/python_support.py).

numpy reports a .venv whose Python changed under its packages as "you should not try to
import numpy from its source directory". On 12 December the owner's console stopped with
exactly that after `python -m venv .venv` re-pointed a Python 3.12 environment at 3.13.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

from src import python_support

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _numpy(monkeypatch, *tags, version="1.26.4"):
    monkeypatch.setattr(python_support, "numpy_build", lambda: (version, set(tags)))


@pytest.mark.parametrize("minor", [11, 12])
def test_a_supported_python_with_a_matching_numpy_passes(monkeypatch, minor):
    _numpy(monkeypatch, f"cp3{minor}")
    assert python_support.environment_problem((3, minor, 0), "cpython") is None


@pytest.mark.parametrize("version", [(3, 13, 14), (3, 10, 12), (3, 14, 0)])
def test_an_unsupported_python_is_named_with_the_way_out(monkeypatch, version):
    _numpy(monkeypatch, "cp312")
    message = python_support.environment_problem(version, "cpython")
    assert message.startswith(
        f"This environment runs Python {version[0]}.{version[1]} (`{sys.executable}`)."
    )
    assert "supports Python 3.11 and 3.12" in message
    assert "`py -3.12 -m venv .venv`" in message
    assert "`python -m pip install -r requirements.txt`" in message


def test_numpy_installed_for_another_python_is_named(monkeypatch):
    # The same mix-up between two supported versions: numpy fails to load just the same.
    _numpy(monkeypatch, "cp311")
    message = python_support.environment_problem((3, 12, 14), "cpython")
    assert message.startswith(
        "This environment runs Python 3.12, but its numpy 1.26.4 was installed for "
        "Python 3.11, so it cannot load. Delete `.venv`"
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
