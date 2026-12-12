"""Start the application image the way docker-compose.yml does and check that it works.

CI builds the image; this runs it, through the Compose file's own service definitions and
on a small synthetic dataset, and checks that:

1. the default service scores an event with networking disabled and stores its ticket in
   the named state volume;
2. the analyst console, run in that same offline service, scores an event and stores a
   second ticket (Streamlit's AppTest runs the real script inside the container);
3. a third container on the volume lists both tickets through the review CLI;
4. the dashboard service runs as a non-root user that can write to its state and model
   volumes, and the kernel's mount table shows the dataset mounted read-only (a refused
   write alone would not show that: host permissions can refuse it too);
5. the dashboard server answers its health check and serves the console page and the
   bundled font, on a free loopback port.

Everything runs as a separate Compose project whose temporary project directory holds the
synthetic dataset, and the project's containers, network and volumes are removed
afterwards, so the test never reads or changes your own data/, tickets or models. The
in-container checks come from scripts/container_checks.py, mounted read-only; nothing is
added to the image.

Usage: python -m scripts.smoke_test_container [--image ai-soc-assistant:ci]
Needs Docker with Compose 2.24.4 or later, and an image built from this checkout.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import urlopen
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILE = PROJECT_ROOT / "docker-compose.yml"
SCRIPTS = PROJECT_ROOT / "scripts"
FONT = PROJECT_ROOT / "static" / "fonts" / "InterVariable.woff2"
OVERRIDE_NAME = "smoke-test.override.yml"
MINIMUM_COMPOSE = (2, 24, 4)  # first release that reads the `!override` tag

# The browser suite's synthetic dataset (browser_tests/support.py), written here without
# pandas because this script runs where only Python and Docker are installed.
# tests/test_smoke_test_container.py checks that both produce the same files.
COLUMNS = (
    "duration protocol_type service flag src_bytes dst_bytes land wrong_fragment urgent "
    "hot num_failed_logins logged_in num_compromised root_shell su_attempted num_root "
    "num_file_creations num_shells num_access_files num_outbound_cmds is_host_login "
    "is_guest_login count srv_count serror_rate srv_serror_rate rerror_rate srv_rerror_rate "
    "same_srv_rate diff_srv_rate srv_diff_host_rate dst_host_count dst_host_srv_count "
    "dst_host_same_srv_rate dst_host_diff_srv_rate dst_host_same_src_port_rate "
    "dst_host_srv_diff_host_rate dst_host_serror_rate dst_host_srv_serror_rate "
    "dst_host_rerror_rate dst_host_srv_rerror_rate label difficulty"
).split()
LABELS = {
    "normal": "normal",
    "dos": "neptune",
    "probe": "satan",
    "r2l": "guess_passwd",
    "u2r": "buffer_overflow",
}
CHANGES = {
    "dos": dict(service="private", flag="S0", duration=100, count=200, serror_rate=1),
    "probe": dict(service="ftp", flag="REJ", duration=10, count=50, diff_srv_rate=1),
    "r2l": dict(service="ftp_data", duration=20, num_failed_logins=5, logged_in=1),
    "u2r": dict(duration=30, root_shell=1, num_shells=5, hot=10),
}
# The source IPs src.pipeline and the console use when none is given.
PIPELINE_IP, CONSOLE_IP = "192.168.1.47", "192.0.2.47"
TICKET_LINE = re.compile(r"^#(\d+) \S+ (\S+) (\S+) [\d.]+% \[(\w+)\]$")

Runner = Callable[[Sequence[str], float], subprocess.CompletedProcess]
Fetcher = Callable[[str], tuple[int, str, bytes]]


class SmokeTestError(Exception):
    """A check failed; the message says which and shows the evidence."""


def dataset_files() -> dict[str, str]:
    """KDDTrain+.txt (16 rows of each family) and KDDTest+.txt (DoS, DoS, normal)."""

    normal: dict[str, Any] = dict.fromkeys(COLUMNS[:-2], 0)
    normal.update(protocol_type="tcp", service="http", flag="SF", src_bytes=1000, dst_bytes=2000)
    records = {"normal": normal}
    for family, changes in CHANGES.items():
        records[family] = {**normal, "src_bytes": 0, "dst_bytes": 0, **changes}

    def row(family: str) -> str:
        values = {**records[family], "label": LABELS[family], "difficulty": 20}
        return ",".join(str(values[column]) for column in COLUMNS)

    train = [row(family) for family in LABELS for _ in range(16)]
    test = [row(family) for family in ("dos", "dos", "normal")]
    return {"KDDTrain+.txt": "\n".join(train) + "\n", "KDDTest+.txt": "\n".join(test) + "\n"}


def override_file(image: str) -> str:
    """Compose override: run the image under test instead of building one, and publish the
    console on a free loopback port rather than 8501, which may already be in use."""

    name = json.dumps(image)  # a JSON string is a valid YAML scalar
    return (
        "# Written by scripts/smoke_test_container.py.\n"
        "services:\n"
        f"  soc-assistant:\n    image: {name}\n"
        f"  dashboard:\n    image: {name}\n"
        '    ports: !override\n      - "127.0.0.1::8501"\n'
    )


def write_project(directory: Path, image: str) -> None:
    (directory / "data").mkdir()
    for name, text in dataset_files().items():
        (directory / "data" / name).write_text(text, encoding="utf-8", newline="\n")
    (directory / OVERRIDE_NAME).write_text(override_file(image), encoding="utf-8")


def run(command: Sequence[str], timeout: float) -> subprocess.CompletedProcess:
    """Run a Docker command. COMPOSE_* variables are dropped so that a developer's own
    project, file or profile settings cannot change what is tested."""

    environment = {k: v for k, v in os.environ.items() if not k.upper().startswith("COMPOSE_")}
    try:
        return subprocess.run(
            list(command),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise SmokeTestError("Docker is not installed or not on PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise SmokeTestError(f"Timed out after {timeout:.0f} s: {' '.join(command)}") from exc


def fetch(url: str) -> tuple[int, str, bytes]:
    """Status, content type and body of a GET request."""

    try:
        with urlopen(url, timeout=10) as response:
            return response.status, response.headers.get("Content-Type", ""), response.read()
    except HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read()


def _tail(text: str, lines: int = 40) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])


def _last_json(output: str, what: str) -> dict[str, Any]:
    lines = [line for line in output.strip().splitlines() if line.strip()]
    try:
        result = json.loads(lines[-1])
    except (IndexError, json.JSONDecodeError):
        raise SmokeTestError(f"{what} printed no result:\n{_tail(output)}") from None
    if not isinstance(result, dict):
        raise SmokeTestError(f"{what} printed an unexpected result: {result!r}")
    return result


class SmokeTest:
    """One run against one image, in its own Compose project."""

    def __init__(
        self,
        image: str,
        directory: Path,
        *,
        runner: Runner = run,
        fetcher: Fetcher = fetch,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.image = image
        self.directory = directory
        self.project = f"ai-soc-smoke-{uuid4().hex[:12]}"
        self.runner, self.fetcher, self.clock, self.sleep = runner, fetcher, clock, sleep

    def compose(self, *args: str) -> list[str]:
        return [
            "docker",
            "compose",
            "--project-name",
            self.project,
            "--project-directory",
            str(self.directory),
            "--file",
            str(COMPOSE_FILE),
            "--file",
            str(self.directory / OVERRIDE_NAME),
            "--profile",
            "dashboard",
            *args,
        ]

    def docker(self, command: Sequence[str], what: str, timeout: float = 300) -> str:
        result = self.runner(command, timeout)
        if result.returncode != 0:
            raise SmokeTestError(
                f"{what} failed (exit {result.returncode}):\n"
                f"{_tail(result.stdout + chr(10) + result.stderr)}"
            )
        return result.stdout

    def check_prerequisites(self) -> None:
        version = self.docker(["docker", "compose", "version", "--short"], "Docker Compose")
        found = tuple(int(part) for part in re.findall(r"\d+", version)[:3])
        if found < MINIMUM_COMPOSE:
            wanted = ".".join(map(str, MINIMUM_COMPOSE))
            raise SmokeTestError(f"Docker Compose {wanted} or later is needed; found {version}.")
        result = self.runner(["docker", "image", "inspect", self.image], 60)
        if result.returncode != 0:
            raise SmokeTestError(
                f"Image {self.image} not found. Build it first: "
                f"docker build --tag {self.image} ."
            )

    def score_with_pipeline(self) -> str:
        output = self.docker(self.compose("run", "--rm", "-T", "soc-assistant"), "src.pipeline")
        for expected in (
            "Loaded 80 training rows and 3 test rows.",
            "=== SOC Incident Ticket ===",
            "**1. Incident Summary**",
        ):
            if expected not in output:
                raise SmokeTestError(f"src.pipeline did not print {expected!r}:\n{_tail(output)}")
        return "the default service scored an event offline and printed its ticket"

    def _check(self, service: str, check: str) -> dict[str, Any]:
        mount = f"{SCRIPTS}:/app/scripts:ro"
        command = ["python", "-m", "scripts.container_checks", check]
        what = f"The {check} check"
        return _last_json(
            self.docker(self.compose("run", "--rm", "-T", "-v", mount, service, *command), what),
            what,
        )

    def score_with_console(self) -> str:
        result = self._check("soc-assistant", "console")
        if result.get("network_interfaces") != ["lo"]:
            raise SmokeTestError(f"The offline service had network access: {result}")
        mounts = result.get("mounts") or {}
        if (mounts.get("data"), mounts.get("state")) != ("ro", "rw"):
            raise SmokeTestError(
                f"The offline service needs a read-only dataset and a read-write state volume: "
                f"{result}"
            )
        if (result.get("verdict"), result.get("predicted_class")) != ("alert", "dos"):
            raise SmokeTestError(f"The console did not flag the DoS row as DoS: {result}")
        return "the console scored the DoS row as DoS with networking disabled"

    def list_tickets(self) -> str:
        output = self.docker(
            self.compose(
                "run", "--rm", "-T", "soc-assistant", "python", "-m", "src.feedback", "list"
            ),
            "The review CLI",
        )
        found = sorted(
            match.group(2, 3, 4)
            for match in map(TICKET_LINE.match, output.strip().splitlines())
            if match
        )
        expected = sorted([(PIPELINE_IP, "dos", "unreviewed"), (CONSOLE_IP, "dos", "unreviewed")])
        if found != expected:
            raise SmokeTestError(
                f"The state volume should hold the pipeline's and the console's DoS tickets; "
                f"the review CLI listed:\n{_tail(output)}"
            )
        return "a third container listed both tickets from the state volume"

    def check_volumes(self) -> str:
        result = self._check("dashboard", "volumes")
        uid = result.get("uid")
        if not isinstance(uid, int) or uid == 0:
            raise SmokeTestError(f"The dashboard service does not run as a non-root user: {result}")
        # The mount table, not a refused write: host permissions alone can refuse the write.
        if result.get("mounts") != {"state": "rw", "models": "rw", "data": "ro"}:
            raise SmokeTestError(
                "Expected read-write state and model volumes and a read-only dataset mount: "
                f"{result}"
            )
        if result.get("writable") != {"state": True, "models": True, "data": False}:
            raise SmokeTestError(
                f"Expected writable state and models volumes and a read-only dataset: {result}"
            )
        if result.get("database_owner") != uid:
            raise SmokeTestError(f"The ticket database is not owned by the service user: {result}")
        return f"the dashboard service runs as uid {uid}, writes both volumes; data/ is read-only"

    def check_server(self, timeout: float = 90) -> str:
        self.docker(self.compose("up", "--detach", "dashboard"), "Starting the dashboard")
        address = self.docker(
            self.compose("port", "dashboard", "8501"), "Finding the dashboard's port"
        ).strip()
        if not re.fullmatch(r"127\.0\.0\.1:\d+", address):
            raise SmokeTestError(f"The dashboard is not published on loopback only: {address!r}")
        base = f"http://{address}"
        deadline = self.clock() + timeout
        while True:
            try:
                status, _, body = self.fetcher(f"{base}/_stcore/health")
                if status == 200 and body.strip() == b"ok":
                    break
            except OSError:
                pass
            running = self.docker(
                self.compose("ps", "--services", "--status", "running"), "Listing services"
            )
            if "dashboard" not in running.split():
                raise SmokeTestError("The dashboard container stopped before it became healthy.")
            if self.clock() >= deadline:
                raise SmokeTestError(f"The dashboard was not healthy within {timeout:.0f} s.")
            self.sleep(1)
        status, content_type, _ = self.fetcher(f"{base}/")
        if status != 200 or not content_type.startswith("text/html"):
            raise SmokeTestError(f"The console page returned {status} ({content_type}).")
        status, _, font = self.fetcher(f"{base}/app/static/fonts/{FONT.name}")
        if status != 200 or font != FONT.read_bytes():
            raise SmokeTestError(f"The bundled font was not served intact (status {status}).")
        uid = self.docker(self.compose("exec", "-T", "dashboard", "id", "-u"), "Reading the uid")
        if uid.strip() in ("", "0"):
            raise SmokeTestError(f"The dashboard server runs as uid {uid.strip()!r}.")
        return "the dashboard server is healthy and serves the console page and its font"

    def logs(self) -> str:
        """The project's recent logs. A failure here is reported, so that it never takes
        the place of the check failure that the logs are meant to explain."""

        try:
            result = self.runner(self.compose("logs", "--no-color", "--tail", "100"), 60)
        except SmokeTestError as exc:
            return f"(could not read them: {exc})"
        return _tail(result.stdout + "\n" + result.stderr, 200)

    def remove(self) -> None:
        """Remove the project's containers, network and volumes, or say how to."""

        command = self.compose("down", "--volumes", "--remove-orphans", "--timeout", "10")
        try:
            result = self.runner(command, 120)
            problem = _tail(result.stderr) if result.returncode != 0 else ""
        except SmokeTestError as exc:
            problem = str(exc)
        if problem:
            print(
                f"Could not remove Compose project {self.project}: {problem}\n"
                f"Remove it with: docker compose --project-name {self.project} down --volumes"
            )

    def run(self) -> list[str]:
        """Every check in order; raises SmokeTestError at the first failure."""

        self.check_prerequisites()
        write_project(self.directory, self.image)
        try:
            passed = []
            for check in (
                self.score_with_pipeline,
                self.score_with_console,
                self.list_tickets,
                self.check_volumes,
                self.check_server,
            ):
                passed.append(check())
                print(f"ok: {passed[-1]}", flush=True)
            return passed
        except SmokeTestError:
            print(f"Logs of Compose project {self.project}:\n{self.logs()}")
            raise
        finally:
            self.remove()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--image", default="ai-soc-assistant:ci")
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="ai-soc-smoke-") as directory:
        try:
            passed = SmokeTest(args.image, Path(directory)).run()
        except SmokeTestError as exc:
            print(f"Container smoke test failed: {exc}")
            return 1
    print(f"Container smoke test passed: {len(passed)} checks.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
