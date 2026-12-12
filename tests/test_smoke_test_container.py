"""The container smoke test's driver (scripts/smoke_test_container.py). Docker is replaced by
a scripted fake and the console server by canned responses, so no container is started."""

from __future__ import annotations

import json
import re
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import count
from types import SimpleNamespace

import pytest

from browser_tests.support import prepare_workspace
from scripts import smoke_test_container as smoke
from src.ingest import NSL_KDD_COLUMNS

FONT = smoke.FONT.read_bytes()
PIPELINE_OUTPUT = (
    "Loaded 80 training rows and 3 test rows.\n=== SOC Incident Ticket ===\n\n"
    "**1. Incident Summary**\n\nConnection telemetry from 192.168.1.47 ...\n"
)
CONSOLE = {
    "verdict": "alert",
    "predicted_class": "dos",
    "ticket_id": 2,
    "network_interfaces": ["lo"],
    "mounts": {"state": "rw", "models": None, "data": "ro"},  # soc-assistant has no models volume
}
VOLUMES = {
    "uid": 999,
    "mounts": {"state": "rw", "models": "rw", "data": "ro"},
    "writable": {"state": True, "models": True, "data": False},
    "database_owner": 999,
}
TICKETS = (
    "#2 2026-12-12T10:00:05+00:00 192.0.2.47 dos 99.0% [unreviewed]\n"
    "#1 2026-12-12T10:00:00+00:00 192.168.1.47 dos 98.5% [unreviewed]\n"
)


def _done(stdout: str = "", returncode: int = 0, stderr: str = "") -> SimpleNamespace:
    return SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)


class FakeDocker:
    """Answers each Docker command by its arguments after the Compose project options."""

    def __init__(self, **answers):
        self.calls: list[list[str]] = []
        self.answers = {
            "version": _done("5.1.3\n"),
            "inspect": _done("[]"),
            "pipeline": _done(PIPELINE_OUTPUT),
            "console": _done("Streamlit noise\n" + json.dumps(CONSOLE) + "\n"),
            "list": _done(TICKETS),
            "volumes": _done(json.dumps(VOLUMES) + "\n"),
            "up": _done(),
            "port": _done("127.0.0.1:49153\n"),
            "ps": _done("dashboard\n"),
            "id": _done("999\n"),
            "logs": _done("dashboard-1  | log line\n"),
            "down": _done(),
            **answers,
        }

    def __call__(self, command, timeout):
        command = list(command)
        self.calls.append(command)
        answer = self.answers[self._key(command)]
        if isinstance(answer, Exception):
            raise answer
        return answer

    @staticmethod
    def _key(command):
        if command[:3] == ["docker", "compose", "version"]:
            return "version"
        if command[:3] == ["docker", "image", "inspect"]:
            return "inspect"
        args = command[12:]
        if args[:2] == ["run", "--rm"]:
            if "scripts.container_checks" in args:
                return args[-1]
            return "list" if "src.feedback" in args else "pipeline"
        return "id" if args[0] == "exec" else args[0]

    def compose_calls(self, verb: str) -> list[list[str]]:
        return [call[12:] for call in self.calls if call[12:13] == [verb]]


class FakeServer:
    """The dashboard's HTTP answers, healthy after `unhealthy` polls."""

    def __init__(self, unhealthy: int = 0, **pages):
        self.polls = 0
        self.unhealthy = unhealthy
        self.pages = {
            "/": (200, "text/html; charset=utf-8", b"<!doctype html>"),
            f"/app/static/fonts/{smoke.FONT.name}": (200, "font/woff2", FONT),
            **pages,
        }

    def __call__(self, url):
        path = url.split("49153", 1)[1]
        if path == "/_stcore/health":
            self.polls += 1
            if self.polls <= self.unhealthy:
                raise ConnectionRefusedError("starting")
            return (200, "text/plain", b"ok")
        return self.pages[path]


def _smoke(tmp_path, docker=None, server=None):
    ticks = count()
    test = smoke.SmokeTest(
        "ai-soc-assistant:ci",
        tmp_path,
        runner=docker or FakeDocker(),
        fetcher=server or FakeServer(),
        clock=lambda: float(next(ticks)),
        sleep=lambda seconds: None,
    )
    return test


def test_the_dataset_is_the_browser_suites(tmp_path):
    assert list(smoke.COLUMNS) == NSL_KDD_COLUMNS
    workspace = prepare_workspace(tmp_path / "app")
    for name, text in smoke.dataset_files().items():
        assert (workspace.root / "data" / name).read_text(encoding="utf-8") == text


def test_the_override_runs_the_given_image_on_a_free_loopback_port():
    text = smoke.override_file('registry.example/ai-soc:"ci"')
    assert text.count('image: "registry.example/ai-soc:\\"ci\\""') == 2
    assert 'ports: !override\n      - "127.0.0.1::8501"' in text


def test_every_check_passes_and_the_project_is_removed(tmp_path, capsys):
    docker = FakeDocker()
    passed = _smoke(tmp_path, docker).run()
    assert len(passed) == 5
    assert (tmp_path / "data" / "KDDTest+.txt").read_text(encoding="utf-8").count("\n") == 3
    assert (tmp_path / smoke.OVERRIDE_NAME).is_file()
    project = docker.calls[2]
    assert project[:12] == [
        "docker",
        "compose",
        "--project-name",
        project[3],
        "--project-directory",
        str(tmp_path),
        "--file",
        str(smoke.COMPOSE_FILE),
        "--file",
        str(tmp_path / smoke.OVERRIDE_NAME),
        "--profile",
        "dashboard",
    ]
    assert project[3].startswith("ai-soc-smoke-")
    assert all(call[:12] == project[:12] for call in docker.calls[2:])
    mount = f"{smoke.SCRIPTS}:/app/scripts:ro"
    checks = [call for call in docker.compose_calls("run") if "scripts.container_checks" in call]
    assert [call[call.index("-v") + 1] for call in checks] == [mount, mount]
    assert [call[5] for call in checks] == ["soc-assistant", "dashboard"]
    assert docker.calls[-1][12:] == ["down", "--volumes", "--remove-orphans", "--timeout", "10"]
    assert "Logs of" not in capsys.readouterr().out


def _answer(field, value, base):
    return {**base, field: value}


@pytest.mark.parametrize(
    "answers, message",
    [
        ({"pipeline": _done("boom", 1)}, "src.pipeline failed (exit 1)"),
        (
            {"pipeline": _done("Loaded 80 training rows and 3 test rows.\nNORMAL")},
            "=== SOC Incident Ticket ===",
        ),
        ({"console": _done("Traceback ...", 1)}, "The console check failed"),
        ({"console": _done("no json here")}, "printed no result"),
        (
            {"console": _done(json.dumps(_answer("network_interfaces", ["eth0", "lo"], CONSOLE)))},
            "had network access",
        ),
        (
            {"console": _done(json.dumps(_answer("predicted_class", "normal", CONSOLE)))},
            "did not flag the DoS row",
        ),
        (
            {
                "console": _done(
                    json.dumps(
                        _answer("mounts", {"state": "rw", "models": None, "data": "rw"}, CONSOLE)
                    )
                )
            },
            "needs a read-only dataset and a read-write state volume",
        ),
        (
            {"console": _done(json.dumps({k: v for k, v in CONSOLE.items() if k != "mounts"}))},
            "needs a read-only dataset and a read-write state volume",
        ),
        ({"list": _done(TICKETS.splitlines()[0] + "\n")}, "should hold the pipeline's"),
        ({"volumes": _done(json.dumps(_answer("uid", 0, VOLUMES)))}, "non-root user"),
        # Host permissions refuse the write, but the dataset is mounted read-write: the
        # refused write must not pass for a read-only mount.
        (
            {
                "volumes": _done(
                    json.dumps(
                        _answer("mounts", {"state": "rw", "models": "rw", "data": "rw"}, VOLUMES)
                    )
                )
            },
            "a read-only dataset mount",
        ),
        (
            {"volumes": _done(json.dumps({k: v for k, v in VOLUMES.items() if k != "mounts"}))},
            "a read-only dataset mount",
        ),
        (
            {
                "volumes": _done(
                    json.dumps(
                        _answer("writable", {"state": True, "models": True, "data": True}, VOLUMES)
                    )
                )
            },
            "read-only dataset",
        ),
        (
            {"volumes": _done(json.dumps(_answer("database_owner", 0, VOLUMES)))},
            "not owned by the service user",
        ),
        ({"up": _done("", 1, "port is already allocated")}, "Starting the dashboard failed"),
        ({"port": _done("0.0.0.0:49153\n")}, "loopback only"),
        ({"id": _done("0\n")}, "runs as uid '0'"),
    ],
)
def test_each_failure_is_reported_and_the_project_still_removed(tmp_path, capsys, answers, message):
    docker = FakeDocker(**answers)
    with pytest.raises(smoke.SmokeTestError, match=re.escape(message)):
        _smoke(tmp_path, docker).run()
    assert docker.calls[-1][12:13] == ["down"]
    assert "dashboard-1  | log line" in capsys.readouterr().out


def test_the_server_must_become_healthy_in_time(tmp_path):
    docker = FakeDocker()
    with pytest.raises(smoke.SmokeTestError, match="not healthy within 90 s"):
        _smoke(tmp_path, docker, FakeServer(unhealthy=1000)).run()
    assert docker.calls[-1][12:13] == ["down"]


def test_a_hung_log_read_keeps_the_original_failure(tmp_path, capsys):
    docker = FakeDocker(
        pipeline=_done("boom", 1), logs=smoke.SmokeTestError("Timed out after 60 s: logs")
    )
    with pytest.raises(smoke.SmokeTestError, match=re.escape("src.pipeline failed (exit 1)")):
        _smoke(tmp_path, docker).run()
    assert "(could not read them: Timed out after 60 s: logs)" in capsys.readouterr().out
    assert docker.calls[-1][12:13] == ["down"]


@pytest.mark.parametrize(
    "down, reason",
    [
        (_done("", 1, "volume is in use"), "volume is in use"),
        (smoke.SmokeTestError("hung"), "hung"),
    ],
)
def test_a_failed_removal_is_reported_without_hiding_the_result(tmp_path, capsys, down, reason):
    with pytest.raises(smoke.SmokeTestError, match=re.escape("src.pipeline failed (exit 1)")):
        _smoke(tmp_path, FakeDocker(pipeline=_done("boom", 1), down=down)).run()
    assert reason in capsys.readouterr().out

    test = _smoke(tmp_path / "passing", FakeDocker(down=down))
    (tmp_path / "passing").mkdir()
    assert len(test.run()) == 5  # cleanup trouble is reported, not a failed image
    output = capsys.readouterr().out
    assert f"Could not remove Compose project {test.project}: " in output
    assert f"docker compose --project-name {test.project} down --volumes" in output


def test_a_server_that_stops_is_not_waited_for(tmp_path):
    docker = FakeDocker(ps=_done(""))
    server = FakeServer(unhealthy=1000)
    with pytest.raises(smoke.SmokeTestError, match="stopped before it became healthy"):
        _smoke(tmp_path, docker, server).run()
    assert server.polls == 1


def test_a_slow_server_is_waited_for(tmp_path):
    server = FakeServer(unhealthy=3)
    assert len(_smoke(tmp_path, server=server).run()) == 5
    assert server.polls == 4


@pytest.mark.parametrize(
    "page, answer, message",
    [
        ("/", (500, "text/html", b""), "console page returned 500"),
        ("/", (200, "application/json", b"{}"), "console page returned 200"),
        (f"/app/static/fonts/{smoke.FONT.name}", (404, "text/plain", b""), "status 404"),
        (f"/app/static/fonts/{smoke.FONT.name}", (200, "font/woff2", FONT[:-1]), "intact"),
    ],
)
def test_the_page_and_font_must_be_served(tmp_path, page, answer, message):
    with pytest.raises(smoke.SmokeTestError, match=re.escape(message)):
        _smoke(tmp_path, server=FakeServer(**{page: answer})).run()


@pytest.mark.parametrize(
    "answers, message",
    [
        ({"version": _done("2.24.3\n")}, "Compose 2.24.4 or later"),
        ({"inspect": _done("", 1)}, "docker build --tag ai-soc-assistant:ci"),
    ],
)
def test_missing_prerequisites_stop_before_anything_starts(tmp_path, answers, message):
    docker = FakeDocker(**answers)
    with pytest.raises(smoke.SmokeTestError, match=re.escape(message)):
        _smoke(tmp_path, docker).run()
    assert all(call[1:2] != ["compose"] or call[2] == "version" for call in docker.calls)
    assert not (tmp_path / "data").exists()


def test_docker_commands_ignore_compose_settings_from_the_environment(monkeypatch):
    seen = {}

    def fake_run(command, **kwargs):
        seen.update(kwargs)
        return _done()

    monkeypatch.setenv("COMPOSE_PROFILES", "streaming")
    monkeypatch.setenv("compose_file", "elsewhere.yml")
    monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    monkeypatch.setattr(smoke.subprocess, "run", fake_run)
    smoke.run(["docker", "compose", "version"], 5)
    assert not any(key.upper().startswith("COMPOSE_") for key in seen["env"])
    assert seen["env"]["DOCKER_HOST"] == "unix:///var/run/docker.sock"
    assert seen["timeout"] == 5


@pytest.mark.parametrize(
    "error, message",
    [
        (FileNotFoundError("docker"), "Docker is not installed"),
        (subprocess.TimeoutExpired(["docker"], 5), "Timed out after 5 s"),
    ],
)
def test_a_missing_or_hung_docker_is_a_test_failure(monkeypatch, error, message):
    def fake_run(command, **kwargs):
        raise error

    monkeypatch.setattr(smoke.subprocess, "run", fake_run)
    with pytest.raises(smoke.SmokeTestError, match=re.escape(message)):
        smoke.run(["docker", "compose", "version"], 5)


def test_fetch_returns_errors_as_statuses():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            status = 200 if self.path == "/_stcore/health" else 404
            self.send_response(status)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"ok" if status == 200 else b"missing")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        assert smoke.fetch(f"{base}/_stcore/health") == (200, "text/plain", b"ok")
        assert smoke.fetch(f"{base}/nothing") == (404, "text/plain", b"missing")
    finally:
        server.shutdown()
        server.server_close()


def test_main_reports_the_outcome(monkeypatch, capsys):
    monkeypatch.setattr(smoke.SmokeTest, "run", lambda self: ["a", "b"])
    assert smoke.main(["--image", "x:y"]) == 0
    assert "passed: 2 checks" in capsys.readouterr().out

    def fail(self):
        raise smoke.SmokeTestError("the pipeline broke")

    monkeypatch.setattr(smoke.SmokeTest, "run", fail)
    assert smoke.main([]) == 1
    assert "Container smoke test failed: the pipeline broke" in capsys.readouterr().out
