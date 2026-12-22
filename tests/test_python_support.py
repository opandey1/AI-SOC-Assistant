"""The interpreter check the console runs before it imports pandas (src/python_support.py).

numpy reports a .venv whose Python changed under its packages as "you should not try to
import numpy from its source directory". On 12 December the owner's console stopped with
exactly that after `python -m venv .venv` re-pointed a Python 3.12 environment at 3.13.
"""

from __future__ import annotations

import ast
import errno
import json
import os
import shutil
import subprocess
import sys
import warnings
from contextlib import nullcontext
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest

from src import python_support
from tests.file_access import unopenable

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
    metadata = {"Version": "1.26.4"}  # read as importlib.metadata's PackageMetadata is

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


# The project's environment, from its own files (Codex's reviews at 11:56Z and 13:19Z):
# nothing in it is run, so no timeout can be taken for damage and no untrusted program
# starts. What cannot be read is not known, and not knowing is not damage.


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


def _site(venv):
    return venv / "Lib" / "site-packages"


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


@pytest.mark.parametrize(
    "damage, detail",
    [
        ("invalid UTF-8", "has a numpy record that cannot be read"),
        ("a folder where the file is", "has a numpy record that cannot be read"),
        ("two records", "has more than one numpy record"),
        ("a file where the folder is", "has a site-packages folder that cannot be read"),
    ],
)
def test_a_numpy_record_that_cannot_be_read_is_unknown_not_damage(tmp_path, damage, detail):
    venv = _venv(tmp_path)
    wheel = _site(venv) / "numpy-1.26.4.dist-info" / "WHEEL"
    if damage == "invalid UTF-8":
        wheel.write_bytes(b"Wheel-Version: 1.0\nTag: cp3\xff\xfe-none-any\n")
    elif damage == "a folder where the file is":  # read like a permission failure
        wheel.unlink()
        wheel.mkdir()
    elif damage == "two records":
        (_site(venv) / "numpy-1.26.3.dist-info").mkdir()
    else:
        shutil.rmtree(_site(venv))
        _site(venv).write_text("", encoding="utf-8")
    project = python_support.read_venv(venv)
    assert project == python_support.Venv("unreadable", detail, (3, 12))
    message = python_support.advise(project=project, running_here=False)
    assert message.startswith(f"The project's `.venv` {detail}, so it is kept as it is.")


@pytest.mark.skipif(
    os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0,
    reason="permissions that refuse reading need POSIX and a user other than root",
)
def test_a_numpy_record_without_read_permission_is_unknown(tmp_path):
    venv = _venv(tmp_path)
    wheel = _site(venv) / "numpy-1.26.4.dist-info" / "WHEEL"
    wheel.chmod(0)
    try:
        assert python_support.read_venv(venv).state == "unreadable"
    finally:
        wheel.chmod(0o600)


def test_an_unreadable_wheel_file_here_is_nothing_to_compare(monkeypatch):
    class Garbled(_Distribution):
        def read_text(self, name):
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    monkeypatch.setattr(python_support.metadata, "distribution", lambda name: Garbled(None))
    assert python_support.numpy_build() is None


# E16 (Codex's note on E15, 20 December, 14:19Z): numpy's version comes from its METADATA,
# read after the WHEEL tags. A METADATA that is not UTF-8 made numpy_build() raise, so the
# check stopped with an exception; one that cannot be opened, or names no version, gave
# "numpy None". Only the tags are compared with the running Python, so they still decide
# whether the console stops; the message only leaves out a version it cannot read.
NUMPY_METADATA = b"Metadata-Version: 2.1\nName: numpy\nVersion: 1.26.4\n"
DAMAGED = {
    "not valid UTF-8": NUMPY_METADATA + b"Summary: caf\xe9\n",
    "no version": b"Metadata-Version: 2.1\nName: numpy\n",
    "empty": b"",
    "missing": None,
    "unopenable": NUMPY_METADATA,  # opening it fails while the check runs
}


def _numpy_record(folder: Path, tag: str, text: bytes | None) -> Path:
    """numpy's record as pip leaves it: WHEEL tagged for one Python, and METADATA if given."""

    record = folder / "numpy-1.26.4.dist-info"
    record.mkdir(parents=True)
    (record / "WHEEL").write_text(
        f"Wheel-Version: 1.0\nRoot-Is-Purelib: false\nTag: {tag}-{tag}-win_amd64\n",
        encoding="utf-8",
    )
    if text is not None:
        (record / "METADATA").write_bytes(text)
    return record


@pytest.mark.parametrize("built_for", [RUNNING, OTHER], ids=["matching tags", "mismatched tags"])
@pytest.mark.parametrize("damage", [None, *DAMAGED], ids=["readable", *DAMAGED])
def test_numpy_metadata_that_cannot_be_read_leaves_the_tags_to_decide(
    monkeypatch, tmp_path, built_for, damage
):
    tag = f"cp{built_for[0]}{built_for[1]}"
    record = _numpy_record(tmp_path, tag, NUMPY_METADATA if damage is None else DAMAGED[damage])
    distribution = python_support.metadata.Distribution.at(record)
    monkeypatch.setattr(python_support.metadata, "distribution", lambda name: distribution)
    monkeypatch.setattr(python_support, "way_out", lambda: "What to do.")
    with unopenable(record / "METADATA") if damage == "unopenable" else nullcontext():
        build = python_support.numpy_build()
        problem = python_support.environment_problem((*RUNNING, 0), "cpython")
    version = "1.26.4" if damage is None else None
    assert build == (version, {tag})
    if built_for == RUNNING:
        assert problem is None  # no mismatch to report, whatever its METADATA says
    else:
        numpy = "numpy" if version is None else f"numpy {version}"
        assert problem == (
            f"This environment runs Python {RUNNING[0]}.{RUNNING[1]}, but its {numpy} was "
            f"installed for Python {OTHER[0]}.{OTHER[1]}, so it cannot load. What to do."
        )


def test_record_fields_reads_only_what_a_record_gives(tmp_path):
    record = tmp_path / "anything-1.0.dist-info"
    record.mkdir()
    (record / "METADATA").write_bytes(b"Metadata-Version: 2.1\nName: anything\nVersion: \n")
    distribution = python_support.metadata.Distribution.at(record)
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # importlib.metadata deprecates reading an absent field
        fields = python_support.record_fields(distribution, "Name", "Version", "Summary")
    assert fields == ("anything", None, None)


class _Record(python_support.metadata.Distribution):
    """A record from a finder that builds its metadata itself, as importlib.metadata allows."""

    def __init__(self, found):
        self._found = found

    def read_text(self, filename):
        return None

    def locate_file(self, path):
        return Path(path)

    @property
    def metadata(self):
        if isinstance(self._found, Exception):
            raise self._found
        return self._found


@pytest.mark.parametrize(
    "found, reason",
    [
        (
            UnicodeDecodeError("utf-8", b"Name: caf\xe9", 9, 10, "invalid continuation byte"),
            "is not valid UTF-8 (byte 9: invalid continuation byte)",
        ),
        (OSError(errno.EIO, "Input/output error"), "cannot be read (OSError: Input/output error)"),
    ],
)
def test_metadata_that_cannot_be_read_is_unreadable(found, reason):
    with pytest.raises(python_support.Unreadable) as raised:
        python_support.record_fields(_Record(found), "Name")
    assert str(raised.value) == reason


def test_a_record_with_no_metadata_at_all_gives_no_fields():
    assert python_support.record_fields(_Record(None), "Name", "Version") == (None, None)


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


def test_the_numpy_record_that_loaded_here_is_this_interpreter_s_own():
    origin, folder = python_support.numpy_origin()
    assert origin == "own" and folder in python_support.own_site_packages()


def test_a_record_beneath_the_prefix_in_another_version_s_folder_is_foreign(monkeypatch, tmp_path):
    # Codex's 13:19Z case: a 3.12 environment whose own lib/python3.12/site-packages is
    # sound, with lib/python3.11/site-packages (a cp311 record) first on Python's path.
    own = (tmp_path / "lib" / "python3.12" / "site-packages").resolve()
    other = tmp_path / "lib" / "python3.11" / "site-packages"
    monkeypatch.setattr(python_support.metadata, "distribution", lambda name: _Found(other))
    assert python_support.numpy_origin(own={own}) == ("foreign", other.resolve())
    monkeypatch.setattr(python_support.metadata, "distribution", lambda name: _Found(own))
    assert python_support.numpy_origin(own={own}) == ("own", own)


def test_a_numpy_record_that_cannot_be_placed_is_unknown(monkeypatch):
    def missing(name):
        raise python_support.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(python_support.metadata, "distribution", missing)
    assert python_support.numpy_origin() == ("unknown", None)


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


def _link_folder(link, target):
    """A folder link: a junction on Windows (no privilege needed), a symlink elsewhere."""

    try:
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            os.symlink(target, link, target_is_directory=True)
    except (OSError, ImportError, AttributeError) as error:
        pytest.skip(f"folder links cannot be made here: {error}")


@pytest.mark.parametrize("direction", ["in the venv, resolving out", "out of it, resolving in"])
def test_a_python_linked_into_or_out_of_the_venv_is_not_named(tmp_path, direction):
    # Codex's 13:19Z case: the path named must be outside the environment, and so must the
    # file it resolves to.
    venv = tmp_path / ".venv"
    venv.mkdir()
    outside = tmp_path / "Python312"
    outside.mkdir()
    (outside / "python.exe").write_bytes(b"")
    named = python_support.independent_base(venv, executable=str(outside / "python.exe"))
    assert named == python_support.Interpreter(str(outside / "python.exe"), RUNNING)
    if direction == "in the venv, resolving out":
        _link_folder(venv / "Scripts", outside)
        executable = venv / "Scripts" / "python.exe"
    else:
        (venv / "Scripts").mkdir()
        (venv / "Scripts" / "python.exe").write_bytes(b"")
        _link_folder(tmp_path / "linked", venv / "Scripts")
        executable = tmp_path / "linked" / "python.exe"
    assert executable.is_file()
    assert python_support.independent_base(venv, executable=str(executable)) is None


def test_a_python_resolving_to_a_network_share_is_not_named(monkeypatch, tmp_path):
    executable = tmp_path / "python.exe"
    executable.write_bytes(b"")
    real = Path.resolve

    def resolve(self, strict=False):
        if self == executable:
            return PureWindowsPath(r"\\server\share\python.exe")
        return real(self, strict)

    monkeypatch.setattr(python_support.Path, "resolve", resolve)
    assert python_support.independent_base(tmp_path / ".venv", executable=str(executable)) is None


def test_the_old_environment_gets_a_name_nothing_uses(tmp_path):
    venv = tmp_path / ".venv"
    assert python_support.backup_name(venv) == ".venv-old"
    (tmp_path / ".venv-old").mkdir()  # an earlier attempt's backup
    assert python_support.backup_name(venv) == ".venv-old-2"
    (tmp_path / ".venv-old-2").write_text("", encoding="utf-8")  # a file takes the name too
    assert python_support.backup_name(venv) == ".venv-old-3"


# What the console says (Codex's reviews): keep a working environment; check from a clean
# shell when the running interpreter and the files disagree; replace a damaged environment
# only by moving it to an unused name, building and checking the new one, then deleting it.

OWN = {True: r".venv\Scripts\python.exe", False: ".venv/bin/python"}
CHOSEN = python_support.Interpreter(r"C:\Program Files\Python312\python.exe", (3, 12))


def _advice(*, state="usable", detail="", version=(3, 12), windows=True, **situation):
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


def _replaces(message, windows, backup=".venv-old", find=False):
    """Choose the Python, move the old environment to an unused name (stopping if that
    fails), create, install, check and start; delete the old one only after all that."""

    move = f"Rename-Item .venv {backup}" if windows else f"test ! -e {backup} && mv .venv {backup}"
    back = f"Rename-Item {backup} .venv" if windows else f"test ! -e .venv && mv {backup} .venv"
    order = [
        *(["Find a CPython 3.12 or 3.11", "Do this before moving anything."] if find else []),
        f"`{move}`. If that fails, stop here: nothing has changed.",
        "-m venv .venv`",
        f"`{OWN[windows]} -m pip install -r requirements.txt`",
        f"`{OWN[windows]} -m scripts.check_environment`",
        f"`{OWN[windows]} -m streamlit run streamlit_app.py`",
        f"Delete `{backup}` only once the check reports no problems and the console runs.",
        f"To go back instead, delete the new `.venv`, then `{back}`.",
    ]
    place = message.index(order[0])
    for text in order[1:]:
        place = message.index(text, place + 1)  # each step follows the one before
    assert message.count("Delete") == 1
    if backup != ".venv-old":
        assert ".venv-old`" not in message and ".venv-old " not in message
    _commands(message, windows)


@pytest.mark.parametrize("on_pythonpath", [True, False])
def test_a_numpy_record_from_outside_leaves_the_environment_alone(tmp_path, on_pythonpath):
    # Codex's 11:56Z case: a sound .venv with a stray record first on Python's path.
    folder = (tmp_path / "site").resolve()
    pythonpath = os.pathsep.join(["unrelated", str(folder)]) if on_pythonpath else "unrelated"
    source = (
        "PYTHONPATH adds that folder"
        if on_pythonpath
        else "something adds that folder to Python's path: PYTHONPATH, a .pth file or the user "
        "site-packages"
    )
    message = _advice(
        running_here=True, origin="foreign", folder=folder, base=CHOSEN, pythonpath=pythonpath
    )
    assert message == (
        f"That numpy record is in `{folder}`, outside this environment's own site-packages, "
        f"and {source}. The environment itself needs no change: remove what adds that folder, "
        "or open a new shell without it, and start the console again."
    )


@pytest.mark.parametrize("windows", [True, False])
def test_a_working_project_venv_is_checked_and_used(windows):
    # The console was started by another Python (here, say, the Store's 3.13).
    own = OWN[windows]
    message = _advice(windows=windows, running_here=False, base=CHOSEN)
    assert message == (
        "The project's `.venv` records Python 3.12 and a numpy built for it, so nothing needs "
        f"deleting. From the project folder, check it with `{own} -m scripts.check_environment`"
        ", and if that reports no problems, start the console with "
        f"`{own} -m streamlit run streamlit_app.py`."
    )
    _moves_nothing(message)


def test_a_project_venv_without_numpy_gets_the_lock():
    message = _advice(state="no numpy", running_here=False)
    assert message.startswith("The project's `.venv` records Python 3.12 but has no numpy yet.")
    assert rf"`{OWN[True]} -m pip install -r requirements.txt`" in message
    _moves_nothing(message)
    _commands(message, windows=True)


@pytest.mark.parametrize("windows", [True, False])
def test_an_unreadable_project_venv_is_checked_before_anything_moves(windows):
    detail = "has no `pyvenv.cfg` that names its Python version"
    message = _advice(
        state="unreadable", detail=detail, version=None, windows=windows, running_here=False
    )
    assert message.startswith(
        f"The project's `.venv` {detail}, so it is kept as it is. From the project folder, "
        f"check it with `{OWN[windows]} -m scripts.check_environment`. Only if that cannot run "
        "or reports a problem, replace it without losing it."
    )
    _replaces(message, windows, find=True)


@pytest.mark.parametrize("windows", [True, False])
@pytest.mark.parametrize("running_here", [True, False])
def test_a_damaged_project_venv_is_replaced_without_losing_it(windows, running_here):
    detail = "records Python 3.12, but its numpy 1.26.4 was installed for Python 3.11"
    message = _advice(state="damaged", detail=detail, windows=windows, running_here=running_here)
    lead = "This is the project's `.venv`." if running_here else f"The project's `.venv` {detail}."
    assert message.startswith(f"{lead} Replace it without losing it. Stop the console if it is")
    _replaces(message, windows, find=True)


@pytest.mark.parametrize("origin", ["own", "unknown"])
@pytest.mark.parametrize("state", ["usable", "no numpy", "unreadable"])
def test_a_running_venv_whose_files_disagree_is_checked_from_a_clean_shell_first(origin, state):
    # Codex's 13:19Z case: the running interpreter found a bad numpy, but the environment's
    # own files are sound (or the record's place is unknown). A setting around it is as
    # likely as damage within it.
    message = _advice(state=state, running_here=True, origin=origin, windows=False)
    why = (
        "where its numpy record lies cannot be told"
        if origin == "unknown"
        else "its own files show nothing wrong"
    )
    assert message.startswith(
        f"This is the project's `.venv`, but {why}. First check it from a new shell without "
        "PYTHONPATH or other Python settings: from the project folder, "
        "`.venv/bin/python -m scripts.check_environment`. Only if that still reports this "
        "problem, replace it without losing it."
    )
    _replaces(message, windows=False, find=True)


def test_an_unknown_origin_in_damaged_files_is_still_checked_first():
    message = _advice(state="damaged", detail="x", running_here=True, origin="unknown")
    assert message.startswith("This is the project's `.venv`, but where its numpy record lies")


def test_an_unsupported_running_venv_is_replaced_whatever_its_files_say():
    # A POSIX venv whose python link now leads to 3.13 still records 3.12 and a sound
    # numpy; the running interpreter is the evidence.
    message = _advice(state="usable", running_here=True, problem="version", windows=False)
    assert message.startswith("This is the project's `.venv`. Replace it without losing it.")
    _replaces(message, windows=False, find=True)


def test_the_replacement_names_the_exact_python_and_an_unused_backup():
    message = _advice(state="damaged", running_here=True, base=CHOSEN, backup=".venv-old-2")
    assert message == (
        "This is the project's `.venv`. Replace it without losing it. Stop the console if it "
        "is running, then, from the project folder:\n\n"
        "1. Move the old environment aside under a name not yet used: "
        "`Rename-Item .venv .venv-old-2`. If that fails, stop here: nothing has changed.\n"
        "2. Create a new one with this Python 3.12: "
        r"`& 'C:\Program Files\Python312\python.exe' -m venv .venv`." + "\n"
        r"3. Install the lock with its own Python, `.venv\Scripts\python.exe -m pip install -r "
        r"requirements.txt`, and check it with `.venv\Scripts\python.exe -m "
        "scripts.check_environment`.\n"
        r"4. Start the console with `.venv\Scripts\python.exe -m streamlit run streamlit_app.py`."
        "\n\nDelete `.venv-old-2` only once the check reports no problems and the console runs. "
        "To go back instead, delete the new `.venv`, then `Rename-Item .venv-old-2 .venv`."
    )
    _replaces(message, windows=True, backup=".venv-old-2")


def test_posix_moves_refuse_a_name_that_is_taken():
    # mv into an existing folder would move .venv inside it; test ! -e stops first.
    message = _advice(state="damaged", running_here=True, backup=".venv-old-3", windows=False)
    assert "`test ! -e .venv-old-3 && mv .venv .venv-old-3`" in message
    assert "`test ! -e .venv && mv .venv-old-3 .venv`" in message
    _replaces(message, windows=False, backup=".venv-old-3", find=True)


@pytest.mark.parametrize("windows", [True, False])
def test_without_a_python_to_name_the_operator_finds_one_first(windows):
    # Codex's environment: no py launcher, and a bare `python` that is the Store's 3.13. No
    # launcher or alias is assumed: the operator gives a full path, chosen before any move.
    message = _advice(state="damaged", running_here=True, windows=windows)
    if windows:
        assert (
            "1. Find a CPython 3.12 or 3.11 and note its full path (`py -0p` lists the ones the "
            "Python launcher knows, if it is installed; if there is none, install CPython 3.12). "
            "Do this before moving anything." in message
        )
        assert r"Create a new one with it: `& 'C:\path\to\python.exe' -m venv .venv`." in message
    else:
        assert (
            "(`command -v python3.12 python3.11` shows the ones on PATH; if there is none, "
            "install CPython 3.12). Do this before moving anything." in message
        )
        assert "Create a new one with it: `/path/to/python3.12 -m venv .venv`." in message
    _replaces(message, windows, find=True)


def test_without_a_project_venv_one_is_created():
    base = python_support.Interpreter("/opt/python 3.12/bin/python3.12", (3, 12))
    message = _advice(state="missing", version=None, windows=False, running_here=False, base=base)
    assert message == (
        "There is no project `.venv` yet. From the project folder:\n\n"
        "1. Create a new one with this Python 3.12: "
        "`'/opt/python 3.12/bin/python3.12' -m venv .venv`.\n"
        "2. Install the lock with its own Python, `.venv/bin/python -m pip install -r "
        "requirements.txt`, and check it with `.venv/bin/python -m scripts.check_environment`.\n"
        "3. Start the console with `.venv/bin/python -m streamlit run streamlit_app.py`."
    )
    assert "moving" not in _advice(state="missing", version=None, running_here=False)


def test_the_way_out_reads_the_files_here(tmp_path):
    # Another environment (this one) is running, and the project's .venv is sound.
    assert python_support.way_out(_venv(tmp_path), windows=False).startswith(
        "The project's `.venv` records Python 3.12 and a numpy built for it"
    )
    # No .venv at all: this Python, by its own path, creates one.
    message = python_support.way_out(tmp_path / "none", windows=True)
    assert f"`{python_support._command(BASE, True)} -m venv .venv`" in message


def test_the_way_out_moves_a_damaged_venv_to_a_name_not_yet_used(tmp_path):
    venv = _venv(tmp_path, version="3.13.1")
    (tmp_path / ".venv-old").mkdir()  # left by an earlier attempt
    message = python_support.way_out(venv, windows=False)
    assert message.startswith(
        "The project's `.venv` records Python 3.13, which this project does not support."
    )
    _replaces(message, windows=False, backup=".venv-old-2")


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
# was installed for another Python. Every attempt is recorded, even one the app catches. So
# is any program started while the app runs: the refusal is armed after Streamlit and
# AppTest are imported (Codex, 13:19Z), since platform.system() may run `ver` on Windows
# while they load, and no command is allowed.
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

import streamlit
from streamlit.testing.v1 import AppTest

stop = streamlit.stop


def stop_and_record():
    stopped.append(True)
    stop()


streamlit.stop = stop_and_record
for owner, name in [(subprocess.Popen, "__init__"), (os, "system"), (os, "popen")]:
    refuse_programs(owner, name)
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


def _fresh_console(script: Path, tmp_path: Path, text: bytes = NUMPY_METADATA) -> dict:
    record = tmp_path / "site" / "numpy-1.26.4.dist-info"
    record.mkdir(parents=True)
    (record / "METADATA").write_bytes(text)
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
    # The stray record is outside this interpreter's own site-packages, so nothing is to
    # be replaced.
    folder = (tmp_path / "site").resolve()
    assert result["errors"] == [
        f"This environment runs Python {RUNNING[0]}.{RUNNING[1]}, but its numpy 1.26.4 was "
        f"installed for Python {OTHER[0]}.{OTHER[1]}, so it cannot load. That numpy record is "
        f"in `{folder}`, outside this environment's own site-packages, and something adds that "
        "folder to Python's path: PYTHONPATH, a .pth file or the user site-packages. The "
        "environment itself needs no change: remove what adds that folder, or open a new "
        "shell without it, and start the console again."
    ]


def test_a_console_whose_numpy_metadata_cannot_be_read_still_stops_before_numpy_loads(tmp_path):
    # E16: the same stop without the version, where an exception stopped the console before.
    result = _fresh_console(PROJECT_ROOT / "streamlit_app.py", tmp_path, DAMAGED["not valid UTF-8"])
    assert result["preloaded"] == [] and result["refused"] == [] and result["started"] == []
    assert result["stopped"] and result["exceptions"] == [] and result["drawn"] == 0
    [error] = result["errors"]
    assert error.startswith(
        f"This environment runs Python {RUNNING[0]}.{RUNNING[1]}, but its numpy was installed "
        f"for Python {OTHER[0]}.{OTHER[1]}, so it cannot load. That numpy record is in `"
    )


def test_the_fresh_console_sees_what_the_app_catches(tmp_path):
    # The check above must not pass because an attempt went unseen: an import the app
    # catches, and a program it starts, are both recorded.
    script = tmp_path / "early.py"
    script.write_text(
        "import os\n\nimport streamlit as st\n\ntry:\n    import pandas\nexcept ImportError:\n"
        "    pass\ntry:\n    os.system('ver')\nexcept OSError:\n    pass\n"
        "st.error('stopped')\nst.stop()\n",
        encoding="utf-8",
    )
    result = _fresh_console(script, tmp_path)
    assert result["refused"] == ["pandas"]
    assert result["started"] == ["system('ver',)"]
    assert result["stopped"] and result["errors"] == ["stopped"]
