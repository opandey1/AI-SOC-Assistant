"""The in-container checks (scripts/container_checks.py), run here against a copy of the
application with the browser suite's synthetic dataset, so no Docker is needed."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from browser_tests.support import prepare_workspace
from scripts import container_checks as checks


@pytest.fixture
def application(tmp_path, monkeypatch):
    """A copy of the app, run from its own folder as in the container (/app).

    The dataset search starts in the working directory, so running from the repository
    would pick up a developer's real NSL-KDD files instead of the synthetic ones.
    """

    workspace = prepare_workspace(tmp_path / "app")
    monkeypatch.chdir(workspace.root)
    monkeypatch.setenv("SOC_MODEL_REGISTRY", str(tmp_path / "registry"))
    return workspace


def test_a_writable_folder_is_reported_and_left_unchanged(tmp_path):
    assert checks.writable(tmp_path)
    assert not checks.writable(tmp_path / "missing")
    assert list(tmp_path.iterdir()) == []


def test_volumes_reports_the_user_and_each_folder(tmp_path):
    for name in ("state", "models"):
        (tmp_path / name).mkdir()
    result = checks.volumes(tmp_path)
    assert result == {
        "uid": os.geteuid() if hasattr(os, "geteuid") else None,
        "mounts": {"state": None, "models": None, "data": None},  # not mount points here
        "writable": {"state": True, "models": True, "data": False},
        "database_owner": None,
    }
    (tmp_path / "state" / "soc_feedback.db").write_bytes(b"")
    owner = (tmp_path / "state" / "soc_feedback.db").stat().st_uid
    assert checks.volumes(tmp_path)["database_owner"] == owner


# As a container sees it: the overlay root, a read-only bind of the dataset, two named
# volumes, a second mount stacked on /app/models, and a path with an escaped space.
MOUNTINFO = """\
1000 990 0:51 / / rw,relatime master:1 - overlay overlay rw,lowerdir=/var/lib/docker/l
1001 1000 8:1 /tmp/ai-soc-smoke-1/data /app/data ro,relatime - ext4 /dev/root rw
1002 1000 8:1 /var/lib/docker/volumes/p_soc-state/_data /app/state rw,relatime - ext4 /dev/root rw
1003 1000 8:1 /var/lib/docker/volumes/p_soc-models/_data /app/models rw,relatime - ext4 /dev/root rw
1004 1003 0:60 / /app/models ro,nosuid - tmpfs tmpfs ro
1005 1000 8:1 /home/runner/x/scripts /app/scripts ro,relatime - ext4 /dev/root rw
1006 1000 8:1 /tmp/y /app/my\\040data rw,relatime - ext4 /dev/root rw
"""


def test_mount_flags_come_from_each_mount_point(tmp_path):
    flags = checks.mount_flags(MOUNTINFO)
    assert flags["/app/data"] == "ro" and flags["/app/state"] == "rw"
    assert flags["/app/models"] == "stacked"  # no single answer; the smoke test refuses it
    assert flags["/app/my data"] == "rw"
    (tmp_path / "mountinfo").write_text(MOUNTINFO, encoding="utf-8")
    assert checks.mounts(Path("/app"), tmp_path / "mountinfo") == {
        "state": "rw",
        "models": "stacked",
        "data": "ro",
    }
    assert checks.mounts(Path("/srv"), tmp_path / "mountinfo") == dict.fromkeys(checks.FOLDERS)
    assert checks.mounts(Path("/app"), tmp_path / "absent") == dict.fromkeys(checks.FOLDERS)


@pytest.mark.parametrize("order", [(0, 1), (1, 0)], ids=["parent-first", "child-first"])
def test_stacked_mounts_are_refused_whatever_their_order(order):
    """Codex's probe: a read-write child with a lower mount ID listed before its read-only
    parent. Row order says nothing about which mount is in use."""

    rows = (
        "2001 1000 8:1 /x /app/data ro,relatime - ext4 /dev/root rw",
        "1999 2001 8:1 /y /app/data rw,relatime - ext4 /dev/root rw",
    )
    text = "\n".join(rows[index] for index in order) + "\n"
    assert checks.mount_flags(text)["/app/data"] == "stacked"


def test_the_console_scores_the_dos_row_and_stores_its_ticket(application, capsys):
    assert checks.main(["console", "--root", str(application.root)]) == 0
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (result["verdict"], result["predicted_class"]) == ("alert", "dos")
    assert isinstance(result["network_interfaces"], list)
    assert result["mounts"] == dict.fromkeys(checks.FOLDERS)  # no mount points outside Docker
    with closing(sqlite3.connect(application.database)) as connection:
        stored = connection.execute(
            "SELECT id, source, source_ip, predicted_class FROM tickets"
        ).fetchall()
    assert stored == [(result["ticket_id"], "dashboard-row", "192.0.2.47", "dos")]


def test_a_console_that_cannot_start_fails_the_check(application, capsys):
    (application.root / "data" / "KDDTest+.txt").unlink()
    assert checks.main(["console", "--root", str(application.root)]) == 1
    output = capsys.readouterr().out
    assert "failed during start-up" in output and "KDDTest+.txt" in output
    assert not application.database.exists()


def test_a_console_that_stores_nothing_fails_the_check(application, capsys):
    test_file = application.root / "data" / "KDDTest+.txt"
    rows = test_file.read_text(encoding="utf-8").splitlines()
    test_file.write_text(rows[2] + "\n", encoding="utf-8")  # the normal row only
    assert checks.main(["console", "--root", str(application.root)]) == 1
    assert "without a scored alert" in capsys.readouterr().out
