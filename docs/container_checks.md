# Docker and Container Image Checks

How to run the project in Docker, and how CI checks the image. The README's
[Quickstart](../README.md#quickstart) lists the common commands.

## Run with Docker

The default Compose service is the deterministic offline path. It does not start Ollama and runs with container networking disabled:

```bash
docker compose run --rm soc-assistant
```

Ollama is isolated behind an explicit profile, its API is published only on host loopback, and threat-intelligence lookups remain disabled:

```bash
docker compose --profile local-llm up -d ollama
docker compose --profile local-llm exec ollama ollama pull mistral
docker compose --profile local-llm run --rm soc-assistant-ollama
docker compose --profile local-llm down
```

Launch only the dashboard profile at `http://localhost:8501`:

```bash
docker compose --profile dashboard up --build dashboard
```

Dashboard tickets and retrained model artifacts persist in the named `soc-state` and
`soc-models` volumes. The streaming profile uses `redpanda-data` for broker state.

Pulling an image or model requires network access. After those artifacts are present locally, the pipeline prompt is sent only to the Ollama service configured in Compose. Do not enable `SOC_ENABLE_THREAT_INTEL` if the deployment must avoid external API calls.

## Container image checks

After building the image, CI checks that it runs and scans it for known vulnerabilities.
Both checks need Docker. To run them locally:

```bash
docker build --pull --no-cache --tag ai-soc-assistant:ci .
python -m scripts.smoke_test_container --image ai-soc-assistant:ci
python -m scripts.scan_image --image ai-soc-assistant:ci
```

**Smoke test** ([`scripts/smoke_test_container.py`](../scripts/smoke_test_container.py),
needs Compose 2.24.4 or later). It runs the image through `docker-compose.yml` on the
browser suite's synthetic dataset, as a separate Compose project in a temporary folder,
and then removes that project's containers, network and volumes. Your own `data/`,
tickets and models are never touched. It checks that:

- the default service scores an event with networking disabled and stores the ticket in
  its state volume;
- the console, run through Streamlit's AppTest in the same offline service, scores an
  event and stores a second ticket, and a third container lists both;
- the dashboard service runs as a non-root user that can write to its state and model
  volumes, and the dataset is mounted read-only. The test reads that from the kernel's
  mount table, because host folder permissions alone could also refuse a write;
- the dashboard server passes its health check and serves the console page and the
  bundled font.

AppTest runs the real console script without a browser. The Chromium suite covers the
browser, on the same locked packages but outside Docker.

**Image scan** ([`scripts/scan_image.py`](../scripts/scan_image.py)). Grype scans a saved copy
of the image. It runs from its own container image, pinned by digest, and gets no access
to the Docker daemon. The scan is **blocking** for any vulnerability with a fix the
image can take, unless it is accepted in [`image-scan-accepted.txt`](../image-scan-accepted.txt).
That file works like `pip-audit-accepted.txt`, with the same review-by date, and is
empty. Vulnerabilities without such a fix are counted but don't fail the build. A Debian
image always has some, most of which Debian has chosen not to fix in a stable release.

Any fixed version Grype lists counts, including a newer minor release of a library bundled
in a package. There is one exception: the image's own Python interpreter. Grype matches it
by CPE, using NVD data, and NVD often lists a fix only for Python 3.13 or later, which
an image pinned to Python 3.11 can't take. So for the official image's Python 3.11 files,
and nothing else, a fix counts only within 3.11.x. A test keeps that line in step with
the Dockerfile. CI keeps each run's full report for seven days.

The Dockerfile installs Debian's security updates while building, because the base image
can fall behind them. In December 2026, `python:3.11-slim` (built 24 November) still
shipped glibc and OpenSSL versions that had high-severity fixes. The Dockerfile also
removes `setuptools` and `wheel`, which the base image includes but nothing needs at
runtime. Its copy of `setuptools` bundled old releases of `wheel` and `jaraco.context`
with high-severity advisories. A cached local build keeps whatever updates it already
has, hence `--pull --no-cache` above. To upgrade Grype, change the tag and the digest in
`GRYPE_IMAGE` (`scripts/scan_image.py`) together.
