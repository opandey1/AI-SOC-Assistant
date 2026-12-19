"""The README's demo assets stay true to their sources (scripts/generate_readme_assets.py).

docs/demo_run.json records one real run of ``python -m src.pipeline --no-llm --no-store``.
These tests need no dataset: they check the record against today's template renderer and the
committed cross-distribution evidence, and the committed assets against the record. If one
fails, regenerate: ``python scripts/generate_readme_assets.py`` (``--refresh`` to re-run the
pipeline when the model or data changed).
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from src.agent import REQUIRED_SECTIONS, render_template_ticket

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
RECORD = json.loads((DOCS / "demo_run.json").read_text(encoding="utf-8"))


def generator():
    spec = importlib.util.spec_from_file_location(
        "generate_readme_assets", ROOT / "scripts" / "generate_readme_assets.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


def test_recorded_ticket_is_what_the_renderer_writes_today():
    ticket = render_template_ticket(
        RECORD["evidence"], src_ip=RECORD["source_ip"], timestamp=RECORD["timestamp"]
    )
    assert ticket == RECORD["ticket"]


def test_recorded_output_is_the_command_line_output():
    assert RECORD["command"] == "python -m src.pipeline --no-llm --no-store"
    train, test = (info["rows"] for info in RECORD["datasets"].values())
    output = RECORD["output"]
    assert output.startswith(f"Loaded {train:,} training rows and {test:,} test rows.\n")
    assert f"\nSelected test row: {RECORD['selected_test_row']}\n" in output
    assert output.endswith(f"\n=== SOC Incident Ticket ===\n\n{RECORD['ticket']}\n")


def test_demo_example_is_the_committed_cross_distribution_evidence():
    # The command line's default row is the first alert in KDDTest+, which is also the
    # example src.evaluate --use-test-set explains; both runs train the same way.
    bundle = json.loads(
        (DOCS / "evaluation" / "cross_distribution" / "shap_example_output.json").read_text(
            encoding="utf-8"
        )
    )
    assert RECORD["selected_test_row"] == 0
    assert {key: RECORD["evidence"][key] for key in bundle} == bundle


def test_both_example_tickets_have_every_section():
    sample = (DOCS / "sample_ticket.md").read_text(encoding="utf-8")
    for section in REQUIRED_SECTIONS:
        assert f"**{section}**" in RECORD["ticket"]
        assert f"**{section}**" in sample


def test_sample_ticket_is_the_renderers_ticket_for_the_holdout_bundle():
    expected = generator().sample_ticket_text()
    assert (DOCS / "sample_ticket.md").read_text(encoding="utf-8") == expected


def test_svg_demo_is_generated_from_the_record():
    assert (DOCS / "demo.svg").read_text(encoding="utf-8") == generator().demo_svg(RECORD)


def test_committed_assets_match_the_record():
    digest = generator().asset_digest
    assert set(RECORD["assets"]) == {
        "docs/demo.gif",
        "docs/demo.svg",
        "docs/ticket_preview.png",
        "docs/sample_ticket.md",
    }
    for name, recorded in RECORD["assets"].items():
        assert digest(ROOT / name) == recorded, f"{name} changed without regenerating"


def test_record_used_the_datasets_the_evaluations_used():
    # Committed evaluation records fingerprint the same NSL-KDD files; this one needs no data.
    dataset = json.loads(
        (DOCS / "evaluation" / "acceptance_variability" / "results.json").read_text(
            encoding="utf-8"
        )
    )["dataset"]
    assert RECORD["datasets"] == {
        "data/KDDTrain+.txt": dict(sha256=dataset["sha256"]["train"], rows=dataset["train_rows"]),
        "data/KDDTest+.txt": dict(sha256=dataset["sha256"]["test"], rows=dataset["test_rows"]),
    }


@pytest.mark.skipif(
    not all((ROOT / name).is_file() for name in ("data/KDDTrain+.txt", "data/KDDTest+.txt")),
    reason="the NSL-KDD files are not in data/",
)
def test_record_matches_the_local_dataset_files():
    inputs = {"train": ROOT / "data" / "KDDTrain+.txt", "test": ROOT / "data" / "KDDTest+.txt"}
    assert generator().fingerprint(inputs) == RECORD["datasets"]


def test_record_commit_is_in_this_history():
    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)

    shallow = git("rev-parse", "--is-shallow-repository")
    if shallow.returncode or shallow.stdout.strip() != "false":
        pytest.skip("no full git history here (CI checks out one commit)")
    assert git("cat-file", "-e", f"{RECORD['commit']}^{{commit}}").returncode == 0
    assert git("merge-base", "--is-ancestor", RECORD["commit"], "HEAD").returncode == 0


def make_project(root: Path) -> Path:
    (root / "data").mkdir(parents=True)
    for name in ("KDDTrain+.txt", "KDDTest+.txt"):
        (root / "data" / name).write_text("row\n", encoding="utf-8")
    return root


def test_refresh_reads_the_recorded_dataset_files(tmp_path, monkeypatch):
    project = make_project(tmp_path / "project")
    monkeypatch.chdir(project)
    assert generator().pipeline_inputs(project) == {
        "train": (project / "data" / "KDDTrain+.txt").resolve(),
        "test": (project / "data" / "KDDTest+.txt").resolve(),
    }


@pytest.mark.parametrize("place", ["project", "working directory"])
def test_refresh_refuses_a_dataset_file_that_would_shadow_data(tmp_path, monkeypatch, place):
    # src.ingest reads a root-level KDDTest+.txt, or one in the working directory, before
    # data/KDDTest+.txt; the record would then name files the run never read.
    project = make_project(tmp_path / "project")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    shadow = project if place == "project" else elsewhere
    (shadow / "KDDTest+.txt").write_text("row\r\n", encoding="utf-8")
    monkeypatch.chdir(elsewhere)
    with pytest.raises(SystemExit, match="KDDTest\\+.txt as its test file"):
        generator().pipeline_inputs(project)


def make_frames(root: Path, contents: dict[str, bytes]) -> Path:
    frames = root / "walkthrough"
    frames.mkdir(parents=True)
    for name, data in contents.items():
        (frames / name).write_bytes(data)
    images = [
        dict(file=f"walkthrough/{name}", sha256=hashlib.sha256(data).hexdigest())
        for name, data in contents.items()
    ]
    (root / "manifest.json").write_text(json.dumps(dict(images=images)), encoding="utf-8")
    return frames


def recorded_frames() -> dict[str, bytes]:
    return {name: f"frame {name}".encode() for name, _ in generator().WALKTHROUGH}


def approved(contents: dict[str, bytes]) -> dict[str, str]:
    return {name: hashlib.sha256(data).hexdigest()[:12] for name, data in contents.items()}


def test_walkthrough_takes_the_recorded_frames_in_order(tmp_path):
    contents = recorded_frames()
    frames = make_frames(tmp_path, contents)
    found = generator().walkthrough_frames(frames, approved(contents))
    assert [path.name for path in found] == [name for name, _ in generator().WALKTHROUGH]


def test_walkthrough_refuses_an_extra_or_missing_frame(tmp_path):
    contents = recorded_frames()
    extra = make_frames(tmp_path / "extra", {**contents, "06-comparison.png": b"comparison"})
    with pytest.raises(SystemExit, match="Expected exactly the frames"):
        generator().walkthrough_frames(extra, approved(contents))
    missing = make_frames(tmp_path / "missing", dict(list(contents.items())[:4]))
    with pytest.raises(SystemExit, match="Expected exactly the frames"):
        generator().walkthrough_frames(missing, approved(contents))


def test_walkthrough_refuses_a_substituted_frame(tmp_path):
    contents = recorded_frames()
    # A file replaced after the capture: it no longer matches its capture record.
    frames = make_frames(tmp_path / "replaced", contents)
    (frames / "05-candidate.png").write_bytes(b"another frame")
    with pytest.raises(SystemExit, match="05-candidate.png differs from its capture record"):
        generator().walkthrough_frames(frames, approved(contents))
    # Another session's frame, consistent with its own manifest, but not the approved one.
    other = make_frames(tmp_path / "other", {**contents, "05-candidate.png": b"another frame"})
    with pytest.raises(SystemExit, match="05-candidate.png is not the frame"):
        generator().walkthrough_frames(other, approved(contents))


def test_walkthrough_gif_has_one_captioned_frame_per_capture(tmp_path):
    from PIL import Image

    paths = []
    for index, (name, _) in enumerate(generator().WALKTHROUGH):
        path = tmp_path / name
        Image.new("RGB", (1440, 1100), (20 * index, 40, 60)).save(path)
        paths.append(path)
    gif = Image.open(generator().console_walkthrough(paths, tmp_path / "walkthrough.gif"))
    assert gif.n_frames == len(paths)
    assert gif.size == (960, 733 + 64)  # scaled to 960 px, with the caption bar


def test_provenance_note_approves_every_walkthrough_frame():
    assert sorted(generator().approved_frames()) == sorted(
        name for name, _ in generator().WALKTHROUGH
    )


def test_console_images_match_their_provenance_note():
    note = (DOCS / "console_screenshots.md").read_text(encoding="utf-8")
    listed = re.findall(r"`(console_[a-z_]+\.(?:png|gif))` \|[^|]*\| `([0-9a-f]{12})`", note)
    assert len(listed) == 7
    for name, prefix in listed:
        assert hashlib.sha256((DOCS / name).read_bytes()).hexdigest().startswith(prefix), name
