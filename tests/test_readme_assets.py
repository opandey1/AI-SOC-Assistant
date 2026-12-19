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
import sys
from pathlib import Path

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


def test_record_names_its_code_and_data():
    assert re.fullmatch(r"[0-9a-f]{7,40}", RECORD["commit"])
    assert set(RECORD["datasets"]) == {"data/KDDTrain+.txt", "data/KDDTest+.txt"}
    for info in RECORD["datasets"].values():
        assert re.fullmatch(r"[0-9a-f]{64}", info["sha256"])
        assert info["rows"] > 0


def test_console_images_match_their_provenance_note():
    note = (DOCS / "console_screenshots.md").read_text(encoding="utf-8")
    listed = re.findall(r"`(console_[a-z_]+\.(?:png|gif))` \|[^|]*\| `([0-9a-f]{12})`", note)
    assert len(listed) == 7
    for name, prefix in listed:
        assert hashlib.sha256((DOCS / name).read_bytes()).hexdigest().startswith(prefix), name
