"""Generate the README's demo assets from recorded, checkable sources.

``docs/demo.gif``, ``docs/demo.svg`` and ``docs/ticket_preview.png`` all show one real run of
``python -m src.pipeline --no-llm --no-store``, recorded in ``docs/demo_run.json``: its exact
output, the evidence and timestamp the template renderer received, the dataset digests and the
commit. ``docs/sample_ticket.md`` is the renderer's ticket for the hold-out evidence bundle, a
second, separately labelled example. ``docs/console_walkthrough.gif`` is assembled from console
frames captured on a synthetic workspace (see ``docs/console_screenshots.md``).

    python scripts/generate_readme_assets.py              # rebuild the assets from the record
    python scripts/generate_readme_assets.py --refresh    # run the pipeline first (needs data/)
    python scripts/generate_readme_assets.py --walkthrough FRAMES_DIR

``--refresh`` runs from the repository root only. It refuses a dataset file that would shadow
data/ (src.ingest reads the working directory and root-level files first), a run that loaded
other files, and files that changed during the run. ``--walkthrough`` takes only the frames
docs/console_screenshots.md approves, as listed in the capture manifest beside them, and
checks them before writing anything.

``tests/test_readme_assets.py`` checks the record against today's renderer, the committed
cross-distribution evidence and the evaluations' dataset digests, and the committed assets
against the record.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import re
import subprocess
import sys
import textwrap
from contextlib import redirect_stdout
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DOCS_DIR = PROJECT_ROOT / "docs"
RECORD = DOCS_DIR / "demo_run.json"
HOLDOUT_BUNDLE = DOCS_DIR / "evaluation" / "holdout" / "shap_example_output.json"
SAMPLE_TICKET = DOCS_DIR / "sample_ticket.md"
SAMPLE_SOURCE_IP = "192.168.1.47"
SAMPLE_TIMESTAMP = "2026-08-10T00:00:00+00:00"
ARGUMENTS = ["--no-llm", "--no-store"]
COMMAND = "python -m src.pipeline " + " ".join(ARGUMENTS)
TICKET_HEADER = "=== SOC Incident Ticket ==="
COLUMNS = 104

BACKGROUND = "#0d1117"
TITLEBAR = "#161b22"
BODY = "#b8c0cc"
MUTED = "#8b949e"
TYPED = "#e6edf3"
PROMPT = "#7ee787"
HEADING = "#79c0ff"
SUCCESS = "#7ee787"
QUERY = "#56d4dd"

WALKTHROUGH = [
    ("01-alert.png", "Triage: a monitoring ping is flagged as DoS and stored as ticket #17"),
    ("02-review.png", "Review queue: an analyst marks #17 a false positive, corrected to NORMAL"),
    ("03-saved.png", "The review is saved"),
    ("04-model.png", "Model: six tickets that two analysts agree on are ready to train"),
    ("05-candidate.png", "A candidate is trained and compared; nothing is promoted"),
]
WALKTHROUGH_NOTE = "Synthetic demonstration data; the second analyst's reviews were staged"


@dataclass(frozen=True)
class Line:
    text: str
    color: str
    bold: bool = False
    step: int = 0  # lines appear step by step: the command, each log line, each paragraph


def asset_digest(path: Path) -> str:
    """SHA-256 of a committed asset; text assets are hashed with LF line endings."""
    data = path.read_bytes()
    if path.suffix in {".svg", ".md", ".json"}:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=PROJECT_ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()


# -- The recorded run -------------------------------------------------------------------------
DATASETS = {"train": "data/KDDTrain+.txt", "test": "data/KDDTest+.txt"}


def _import_project() -> None:
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))


def _shown(path: Path, root: Path) -> str:
    for base in (root, Path.cwd()):
        try:
            return path.relative_to(base.resolve()).as_posix()
        except ValueError:
            continue
    return path.name


def pipeline_inputs(root: Path = PROJECT_ROOT) -> dict[str, Path]:
    """The NSL-KDD files ``python -m src.pipeline`` reads when started here, which must be the
    two files the record names. src.ingest searches the working directory first and prefers
    a root-level file to data/, so a stray copy would silently replace the recorded one."""

    _import_project()
    from src.ingest import resolve_dataset_paths

    resolved = resolve_dataset_paths(search_roots=[root, Path.cwd()])  # as run_pipeline does
    inputs = {}
    for split, relative in DATASETS.items():
        expected = (root / relative).resolve()
        actual = Path(getattr(resolved, split)).resolve()
        if actual != expected:
            raise SystemExit(
                f"python -m src.pipeline would read {_shown(actual, root)} as its {split} file, "
                f"not {relative}. Move that file aside and run from the repository root."
            )
        inputs[split] = expected
    return inputs


def fingerprint(inputs: dict[str, Path]) -> dict[str, dict]:
    """SHA-256 and line count of each dataset file, keyed by the name the record uses."""
    prints = {}
    for split, path in inputs.items():
        data = path.read_bytes()
        prints[DATASETS[split]] = dict(
            sha256=hashlib.sha256(data).hexdigest(), rows=data.count(b"\n")
        )
    return prints


def refresh_record() -> dict:
    """Run the pipeline exactly as its command line does, and record what it printed and what
    the template renderer received. Needs the NSL-KDD files in data/. The record is refused if
    the pipeline would read, or read, other files, or if they change during the run."""

    if Path.cwd().resolve() != PROJECT_ROOT.resolve():
        raise SystemExit("Run --refresh from the repository root, as the recorded command is.")
    if _git("status", "--porcelain", "--", "src", "streamlit_app.py"):
        raise SystemExit("Commit the application changes before refreshing the record.")
    inputs = pipeline_inputs()
    before = fingerprint(inputs)
    _import_project()
    import src.agent as agent
    import src.ingest as ingest
    import src.pipeline as pipeline
    from src.runtime import jsonable_record

    seen: dict = {}
    render, load = agent.render_template_ticket, ingest.load_nsl_kdd

    def recording_renderer(shap_bundle, *, src_ip=None, timestamp=None):
        ticket = render(shap_bundle, src_ip=src_ip, timestamp=timestamp)
        seen.update(
            evidence=jsonable_record(shap_bundle),
            source_ip=src_ip,
            timestamp=timestamp,
            ticket=ticket,
        )
        return ticket

    def recording_loader(*args, **kwargs):
        seen["dataset"] = dataset = load(*args, **kwargs)
        return dataset

    argv, buffer = sys.argv, io.StringIO()
    agent.render_template_ticket, ingest.load_nsl_kdd = recording_renderer, recording_loader
    sys.argv = ["src.pipeline", *ARGUMENTS]
    try:
        with redirect_stdout(buffer):
            pipeline.main()
    finally:
        agent.render_template_ticket, ingest.load_nsl_kdd = render, load
        sys.argv = argv
    if fingerprint(inputs) != before:
        raise SystemExit("A dataset file changed during the run; nothing was recorded.")
    dataset = seen.get("dataset")
    used = dataset and {split: Path(getattr(dataset.paths, split)).resolve() for split in inputs}
    if used != inputs:
        raise SystemExit("The pipeline read other dataset files than it resolved beforehand.")
    if (len(dataset.train), len(dataset.test)) != tuple(
        before[DATASETS[split]]["rows"] for split in ("train", "test")
    ):
        raise SystemExit("The loaded row counts differ from the dataset files' line counts.")
    output = buffer.getvalue()
    selected = re.search(r"^Selected test row: (\d+)$", output, re.MULTILINE)
    if not selected or "ticket" not in seen:
        raise SystemExit("The pipeline produced no ticket to record.")
    return dict(
        description=(
            "One real run of the command-line pipeline, the source of docs/demo.gif, "
            "docs/demo.svg and docs/ticket_preview.png. Regenerate with "
            "scripts/generate_readme_assets.py --refresh."
        ),
        command=COMMAND,
        commit=_git("rev-parse", "--short", "HEAD"),
        datasets=before,
        selected_test_row=int(selected.group(1)),
        source_ip=seen["source_ip"],
        timestamp=seen["timestamp"],
        evidence=seen["evidence"],
        ticket=seen["ticket"],
        output=output,
    )


def load_record() -> dict:
    return json.loads(RECORD.read_text(encoding="utf-8"))


def write_record(record: dict) -> None:
    text = json.dumps(record, indent=2, ensure_ascii=False) + "\n"
    RECORD.write_bytes(text.encode("utf-8"))


# -- What a terminal shows ----------------------------------------------------------------------
def display_lines(record: dict, *, columns: int = COLUMNS) -> list[Line]:
    """The recorded output as a terminal shows it, soft-wrapped at `columns`, with colours."""

    lines = [Line(f"$ {record['command']}", TYPED, step=0)]
    step, in_ticket, in_query, previous = 0, False, False, ""
    for raw in record["output"].rstrip("\n").split("\n"):
        if raw == TICKET_HEADER:
            in_ticket = True
        # Each log line is a step; in the ticket, each paragraph. Blank lines start none.
        if raw and (not in_ticket or raw == TICKET_HEADER or previous == ""):
            step += 1
        previous = raw
        fence = raw.startswith("```")
        if fence:
            color, bold = MUTED, False
        elif in_query:
            color, bold = QUERY, False
        elif raw == TICKET_HEADER:
            color, bold = SUCCESS, True
        elif re.fullmatch(r"\*\*\d\. .*\*\*", raw):
            color, bold = HEADING, True
        else:
            color, bold = (BODY if in_ticket else MUTED), False
        if fence:
            in_query = not in_query
        indent = " " * (len(raw) - len(raw.lstrip(" -0123456789."))) if raw else ""
        for part in textwrap.wrap(
            raw, columns, subsequent_indent=indent, break_on_hyphens=False
        ) or [""]:
            lines.append(Line(part, color, bold, step))
    return lines


def ticket_lines(record: dict, *, columns: int = COLUMNS) -> list[Line]:
    lines = display_lines(record, columns=columns)
    start = next(i for i, line in enumerate(lines) if line.text == TICKET_HEADER)
    return lines[start:]


# -- docs/demo.svg ------------------------------------------------------------------------------
def demo_svg(record: dict) -> str:
    """A lightweight animated SVG of the recorded run: each step fades in, then it repeats."""

    lines = display_lines(record)
    steps = lines[-1].step + 1
    reveal, hold = 0.45, 6.0
    total = steps * reveal + hold
    width, line_height, top = 900, 19, 56
    height = top + len(lines) * line_height + 40
    keyframes = []
    for step in range(steps):
        start = 100 * step * reveal / total
        shown = 100 * (step * reveal + 0.2) / total
        keyframes.append(
            f"@keyframes s{step}{{0%,{start:.2f}%{{opacity:0}}{shown:.2f}%,100%{{opacity:1}}}}"
        )
    rules = "\n".join(
        keyframes
        + [f".s{step}{{animation:s{step} {total:.1f}s linear infinite}}" for step in range(steps)]
    )
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" '
        "font-family=\"SFMono-Regular,Consolas,Menlo,'DejaVu Sans Mono',monospace\" "
        'font-size="13.5" role="img" aria-labelledby="ttl">',
        f'<title id="ttl">Recorded run of {html.escape(record["command"])}: an alert on '
        f'KDDTest+ row {record["selected_test_row"]} and its incident ticket</title>',
        f"<style>\n{rules}\n</style>",
        f'<rect width="{width}" height="{height}" rx="10" fill="{BACKGROUND}"/>',
        f'<rect width="{width}" height="34" rx="10" fill="{TITLEBAR}"/>',
        f'<rect y="24" width="{width}" height="10" fill="{TITLEBAR}"/>',
    ]
    for x, color in ((20, "#ff5f56"), (40, "#ffbd2e"), (60, "#27c93f")):
        out.append(f'<circle cx="{x}" cy="17" r="6" fill="{color}"/>')
    out.append(
        f'<text x="{width / 2:g}" y="22" fill="{MUTED}" font-size="12.5" text-anchor="middle">'
        f"AI-SOC-Assistant | recorded run, KDDTest+ row {record['selected_test_row']}</text>"
    )
    for index, line in enumerate(lines):
        y = top + index * line_height
        weight = ' font-weight="bold"' if line.bold else ""
        text = html.escape(line.text)
        if index == 0:
            text = f'<tspan fill="{PROMPT}">$ </tspan>{html.escape(line.text[2:])}'
        out.append(
            f'<text x="20" y="{y}" fill="{line.color}"{weight} class="s{line.step}" '
            f'xml:space="preserve">{text}</text>'
        )
    out.append(
        f'<text x="20" y="{height - 16}" fill="{MUTED}" font-size="12">Recorded in '
        "docs/demo_run.json | deterministic template renderer | no network calls</text>"
    )
    out.append("</svg>")
    return "\n".join(out) + "\n"


# -- docs/demo.gif and docs/ticket_preview.png --------------------------------------------------------
def _font(size: int, *, bold: bool = False, mono: bool = True):
    from matplotlib import font_manager
    from PIL import ImageFont

    properties = font_manager.FontProperties(
        family="DejaVu Sans Mono" if mono else "DejaVu Sans", weight="bold" if bold else "normal"
    )
    return ImageFont.truetype(font_manager.findfont(properties), size)


def _terminal(
    lines: list[Line],
    *,
    width: int,
    height: int,
    size: int,
    line_height: int,
    title: str,
    footer: str | None,
    cursor: bool,
):
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(image)
    regular, bold, small = _font(size), _font(size, bold=True), _font(max(12, size - 3))
    draw.rectangle((0, 0, width, 40), fill=TITLEBAR)
    for x, color in ((22, "#ff5f56"), (43, "#ffbd2e"), (64, "#27c93f")):
        draw.ellipse((x - 7, 13, x + 7, 27), fill=color)
    draw.text((width // 2, 20), title, fill=MUTED, font=small, anchor="mm")
    y = 56
    for index, line in enumerate(lines):
        if line.text.startswith("$ ") and index == 0:
            draw.text((24, y), "$ ", fill=PROMPT, font=regular)
            draw.text((24 + regular.getlength("$ "), y), line.text[2:], fill=TYPED, font=regular)
        else:
            draw.text((24, y), line.text, fill=line.color, font=bold if line.bold else regular)
        y += line_height
    if cursor:
        draw.rectangle((24, y + 3, 24 + size // 2, y + size + 2), fill=PROMPT)
    if footer:
        draw.text((24, height - 28), footer, fill=MUTED, font=small)
    return image


def demo_gif(record: dict, output: Path) -> Path:
    lines = display_lines(record)
    width, height, size, line_height = 1000, 960, 14, 20
    capacity = (height - 56 - 44) // line_height
    title = f"AI-SOC-Assistant | recorded run, KDDTest+ row {record['selected_test_row']}"
    footer = "Recorded in docs/demo_run.json | deterministic template renderer | no network calls"
    frames, durations = [], []
    steps = lines[-1].step + 1
    for step in range(steps):
        visible = [line for line in lines if line.step <= step]
        last = step == steps - 1
        frames.append(
            _terminal(
                visible[-capacity:],
                width=width,
                height=height,
                size=size,
                line_height=line_height,
                title=title,
                footer=footer if last else None,
                cursor=not last,
            )
        )
        durations.append(4500 if last else (900 if step == 0 else 380))
    frames[0].save(
        output,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        optimize=True,
        disposal=2,
    )
    return output


def ticket_preview(record: dict, output: Path) -> Path:
    lines = ticket_lines(record, columns=96)
    size, line_height = 18, 26
    height = 56 + len(lines) * line_height + 56
    footer = (
        f"Full ticket from the recorded run: {record['command']}, KDDTest+ row "
        f"{record['selected_test_row']}"
    )
    image = _terminal(
        lines,
        width=1180,
        height=height,
        size=size,
        line_height=line_height,
        title="AI-SOC-Assistant | incident ticket",
        footer=footer,
        cursor=False,
    )
    image.save(output, format="PNG", optimize=True)
    return output


# -- docs/sample_ticket.md -------------------------------------------------------------------------
def sample_ticket_text() -> str:
    """The renderer's ticket for the hold-out evidence bundle, at a fixed time."""

    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from src.agent import render_template_ticket

    bundle = json.loads(HOLDOUT_BUNDLE.read_text(encoding="utf-8"))
    ticket = render_template_ticket(bundle, src_ip=SAMPLE_SOURCE_IP, timestamp=SAMPLE_TIMESTAMP)
    return (
        "# Sample SOC Incident Ticket\n\n"
        "> Generated by `scripts/generate_readme_assets.py` with the deterministic template\n"
        "> renderer from [`evaluation/holdout/shap_example_output.json`]"
        "(evaluation/holdout/shap_example_output.json),\n"
        f"> for source `{SAMPLE_SOURCE_IP}` at a fixed time. It contains only validated detector\n"
        "> evidence; no LLM-authored interpretation is included. The README's command-line demo\n"
        "> shows a different example, KDDTest+ row 0 ([`demo_run.json`](demo_run.json)).\n\n"
        f"{ticket.strip()}\n"
    )


# -- docs/console_walkthrough.gif ------------------------------------------------------------------
def approved_frames() -> dict[str, str]:
    """Each frame's SHA-256 prefix, as docs/console_screenshots.md records it."""
    note = (DOCS_DIR / "console_screenshots.md").read_text(encoding="utf-8")
    rows = re.findall(r"^\| (\d) \|[^|\n]*\| `([0-9a-f]{12})` \|$", note, re.MULTILINE)
    return {WALKTHROUGH[int(number) - 1][0]: prefix for number, prefix in rows}


def walkthrough_frames(frames_dir: Path, approved: dict[str, str] | None = None) -> list[Path]:
    """The frames to assemble, in order, or SystemExit before anything is written.

    The folder must hold exactly the frames WALKTHROUGH captions, its capture manifest
    (manifest.json beside the folder) must list each with the same SHA-256, and each must be
    the frame docs/console_screenshots.md records. A session that saved a sixth frame
    (06-comparison.png) needs WALKTHROUGH, its captions and that note updated first."""

    names = [name for name, _ in WALKTHROUGH]
    found = sorted(path.name for path in frames_dir.iterdir() if path.is_file())
    if found != sorted(names):
        raise SystemExit(
            f"Expected exactly the frames {names} in {frames_dir.name}, found {found}."
        )
    manifest = frames_dir.parent / "manifest.json"
    if not manifest.is_file():
        raise SystemExit(f"No capture manifest beside {frames_dir.name}.")
    listed = {
        item["file"]: item["sha256"]
        for item in json.loads(manifest.read_text(encoding="utf-8"))["images"]
        if item["file"].startswith(f"{frames_dir.name}/")
    }
    if sorted(listed) != sorted(f"{frames_dir.name}/{name}" for name in names):
        raise SystemExit("The capture manifest lists other frames than the folder holds.")
    approved = approved_frames() if approved is None else approved
    for name in names:
        digest = hashlib.sha256((frames_dir / name).read_bytes()).hexdigest()
        if listed[f"{frames_dir.name}/{name}"] != digest:
            raise SystemExit(f"{name} differs from its capture record.")
        if not approved.get(name) or not digest.startswith(approved[name]):
            raise SystemExit(f"{name} is not the frame docs/console_screenshots.md records.")
    return [frames_dir / name for name in names]


def console_walkthrough(paths: list[Path], output: Path) -> Path:
    """Assemble the checked walkthrough frames, each with a caption bar."""

    from PIL import Image, ImageDraw

    width, bar = 960, 64
    caption, note = _font(17, bold=True, mono=False), _font(13, mono=False)
    frames = []
    for number, (path, (_, text)) in enumerate(zip(paths, WALKTHROUGH), start=1):
        shot = Image.open(path).convert("RGB")
        shot = shot.resize((width, round(shot.height * width / shot.width)), Image.LANCZOS)
        frame = Image.new("RGB", (width, shot.height + bar), BACKGROUND)
        frame.paste(shot, (0, bar))
        draw = ImageDraw.Draw(frame)
        draw.text((20, 14), f"{number}/{len(WALKTHROUGH)}  {text}", fill="#e9e9ed", font=caption)
        draw.text((20, 40), WALKTHROUGH_NOTE, fill=MUTED, font=note)
        frames.append(frame.quantize(colors=128, method=Image.Quantize.MEDIANCUT))
    durations = [3200] * (len(frames) - 1) + [5000]
    frames[0].save(
        output,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        optimize=True,
    )
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Run the pipeline again and replace the record (needs data/).",
    )
    parser.add_argument(
        "--walkthrough",
        type=Path,
        help="Folder of console frames to assemble into the walkthrough GIF.",
    )
    args = parser.parse_args(argv)
    frames = walkthrough_frames(args.walkthrough) if args.walkthrough else None
    record = refresh_record() if args.refresh else load_record()
    record.pop("assets", None)
    written = [
        demo_gif(record, DOCS_DIR / "demo.gif"),
        DOCS_DIR / "demo.svg",
        ticket_preview(record, DOCS_DIR / "ticket_preview.png"),
        SAMPLE_TICKET,
    ]
    (DOCS_DIR / "demo.svg").write_bytes(demo_svg(record).encode("utf-8"))
    SAMPLE_TICKET.write_bytes(sample_ticket_text().encode("utf-8"))
    record["assets"] = {
        path.relative_to(PROJECT_ROOT).as_posix(): asset_digest(path) for path in written
    }
    write_record(record)
    if frames:
        written.append(console_walkthrough(frames, DOCS_DIR / "console_walkthrough.gif"))
    for path in [*written, RECORD]:
        print(f"Generated {path.relative_to(PROJECT_ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
