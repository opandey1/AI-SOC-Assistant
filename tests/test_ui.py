"""Tests for the analyst console design system."""

from __future__ import annotations

import ast
import tomllib
from pathlib import Path

import pytest

from src import ui

PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP = PROJECT_ROOT / "streamlit_app.py"
SURFACES = ("bg-canvas", "bg-inset", "bg-surface", "bg-elevated")
# Plain text, callouts (10%), SHAP tags (14%), corrected-class pills (15%), pills (16%).
TINTS = (0.0, 0.10, 0.14, 0.15, 0.16)
TEXT_COLOURS = sorted(
    {
        *(
            value
            for name, value in ui.TOKENS.items()
            if name.startswith(("text-", "accent", "status-"))
        ),
        *ui.FAMILY_COLORS.values(),
        *ui.DISPOSITION_COLORS.values(),
    }
)


def _rgb(hex_color: str) -> tuple[float, float, float]:
    value = hex_color.lstrip("#")
    return tuple(float(int(value[i : i + 2], 16)) for i in (0, 2, 4))


def _over(colour, alpha: float, background) -> tuple[float, float, float]:
    """Composite a translucent colour in sRGB, as the browser paints rgba()."""

    return tuple(alpha * top + (1 - alpha) * under for top, under in zip(colour, background))


def _contrast(first, second) -> float:
    """WCAG 2.2 contrast ratio, unrounded."""

    def luminance(rgb):
        linear = [
            v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
            for v in (channel / 255 for channel in rgb)
        ]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _ui_attributes_used_by_app() -> set[str]:
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    return {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "ui"
    }


def test_every_ui_symbol_used_by_the_app_exists():
    """Guards against renaming a helper and leaving a stale call site behind.

    ``ui.card_close()`` survived a refactor once and only raised at runtime, on the
    branch that renders a completed analysis. Neither black, flake8 nor a smoke run
    of the empty screens caught it.
    """

    missing = sorted(name for name in _ui_attributes_used_by_app() if not hasattr(ui, name))
    assert not missing, f"streamlit_app.py references undefined ui symbols: {missing}"


@pytest.mark.parametrize(
    "payload",
    ["<script>alert(1)</script>", '"><img src=x onerror=alert(1)>', "a & b < c"],
)
def test_rendered_helpers_escape_untrusted_text(payload):
    """Feature names, IPs and event ids reach the DOM and are attacker-influenced."""

    rendered = "".join(
        [
            ui.pill(payload, ui.TOKENS["accent"]),
            ui.tile(payload, payload, payload),
            ui.callout(payload, payload, ui.TOKENS["status-ok"]),
            ui.kv_block([(payload, payload, None)]),
            ui.cohort_table([(1, payload, payload, payload)]),
            ui.section_label(payload),
            ui.empty_state(ui.ICON_SCAN, payload, payload),
            ui.card(payload, payload, ""),
            ui.panel_header(payload, payload),
            ui.protocol_card(payload, payload, 0.5, 0.5, ui.TOKENS["accent"], payload),
            ui.evidence_rows(
                [{"feature": payload, "true_value": payload, "shap_value": 1.0, "direction": "s"}]
            ),
        ]
    )
    # The payload must never survive as live markup. Escaped text such as
    # "onerror=" is inert, so assert on tag delimiters rather than substrings.
    assert "<script>" not in rendered
    assert "<img" not in rendered
    assert "&lt;" in rendered or "&amp;" in rendered or "&quot;" in rendered


@pytest.mark.parametrize(
    "ratio,expected",
    [(-1.0, "0"), (0.0, "0"), (0.5, "50"), (1.0, "100"), (4.2, "100"), (float("nan"), "0")],
)
def test_track_clamps_ratio_into_range(ratio, expected):
    assert f"width:{expected}" in ui.track(ratio, ui.TOKENS["accent"]).replace(".0%", "%")


def test_verdict_card_reports_alert_and_clear_states():
    common = dict(
        fused_confidence=0.887,
        rf_confidence=1.0,
        isolation_risk=0.717,
        isolation_score=-0.0877,
        isolation_threshold=0.7,
        alert_reason="both",
    )
    alert = ui.verdict_card(predicted_class="dos", rf_class="dos", is_alert=True, **common)
    clear = ui.verdict_card(predicted_class="normal", rf_class="normal", is_alert=False, **common)
    assert "REQUIRES ANALYST VALIDATION" in alert
    assert "NO TICKET GENERATED" in clear
    assert ui.FAMILY_COLORS["dos"] in alert
    assert ui.FAMILY_COLORS["normal"] in clear


def test_isolation_only_verdict_keeps_the_forest_class_in_its_row():
    """C8: the fused verdict is "anomaly", but the forest row reports the forest's class."""

    rendered = ui.verdict_card(
        predicted_class="anomaly",
        rf_class="normal",
        is_alert=True,
        fused_confidence=0.72,
        rf_confidence=0.98,
        isolation_risk=0.81,
        isolation_score=-0.12,
        isolation_threshold=0.7,
        alert_reason="isolation_forest",
    )
    assert ui.family_chip("anomaly") in rendered  # the chip keeps the fused verdict
    assert "Predicted class: normal" in rendered
    assert "Predicted class: anomaly" not in rendered
    normal = ui.text_color(ui.family_color("normal"))
    assert f'class="soc-score-value" style="color:{normal}">98.0%' in rendered


def test_evidence_rows_marks_direction_and_handles_empty():
    drivers = [
        {"feature": "flag_S0", "true_value": 1.0, "shap_value": 0.2, "direction": "supports x"},
        {"feature": "src_bytes", "true_value": 0.0, "shap_value": -0.1, "direction": "opposes x"},
        {"feature": "land", "true_value": 0.0, "shap_value": 0.0, "direction": "is neutral for x"},
    ]
    rendered = ui.evidence_rows(drivers)
    assert "SUPPORTS" in rendered and "OPPOSES" in rendered and "NEUTRAL" in rendered
    assert "No SHAP drivers" in ui.evidence_rows([])


def test_family_color_falls_back_for_unknown_class():
    assert ui.family_color("dos") == ui.FAMILY_COLORS["dos"]
    assert ui.family_color("NOT_A_CLASS") == ui.FAMILY_COLORS["unknown"]


def test_cohort_table_keeps_predicted_and_corrected_classes_distinct():
    rendered = ui.cohort_table([(7, "event-7", "probe", "normal")])
    assert '<th scope="col">PREDICTED</th>' in rendered
    assert '<th scope="col">CORRECTED</th>' in rendered
    assert "#7" in rendered and "event-7" in rendered
    assert f'color:{ui.text_color(ui.FAMILY_COLORS["probe"])}">probe' in rendered
    assert f'color:{ui.text_color(ui.FAMILY_COLORS["normal"])}">normal' in rendered


def test_body_only_callout_does_not_leave_an_empty_heading():
    rendered = ui.callout("", "Retraining can reduce accuracy.", ui.TOKENS["status-warn"])
    assert 'class="title"' not in rendered
    assert "Retraining can reduce accuracy." in rendered


def test_css_defines_every_token_and_protects_the_icon_font():
    import re

    for name in ui.TOKENS:
        assert f"--soc-{name}:" in ui.CSS

    # A broad [class*="st-"] selector also matches Streamlit's Material Symbols
    # spans and renders every icon as its literal ligature name. Strip /* */
    # comments first so the warning note about it does not trip the check.
    stylesheet = re.sub(r"/\*.*?\*/", "", ui.CSS, flags=re.DOTALL)
    assert '[class*="st-"]' not in stylesheet
    assert "Material Symbols Rounded" in stylesheet


def test_review_pill_styles_match_the_native_family_order():
    from src.feedback import CORRECTABLE_CLASSES

    assert tuple(name for name in ui.FAMILY_COLORS if name != "unknown") == CORRECTABLE_CLASSES
    for index, family in enumerate(CORRECTABLE_CLASSES, start=1):
        colour = ui.family_color(family)
        assert (
            f"button:nth-child({index}) {{ --soc-family-color: {colour}; "
            f"--soc-family-text: {ui.text_color(colour)}; }}" in ui.CSS
        )


def test_disposition_card_is_drawn_on_the_option_wrapper():
    """C10: Streamlit 1.64+ renders each option's description beside its label, inside a
    per-option wrapper, so the card and its states belong to the wrapper. The browser
    suite checks the geometry."""

    card = (
        '.st-key-review_disposition [role="radiogroup"] '
        '> div:has(> label[data-testid="stRadioOption"])'
    )
    assert card + " {" in ui.CSS
    assert card + ":hover {" in ui.CSS
    assert 'label[data-testid="stRadioOption"] input:checked) {' in ui.CSS
    assert 'label[data-testid="stRadioOption"] input:focus-visible) {' in ui.CSS


def test_review_empty_state_uses_the_existing_icon_font_not_sanitised_svg():
    rendered = ui.empty_state(ui.ICON_QUEUE, "No ticket selected", "No draft")
    assert 'class="material-symbols-rounded"' in rendered
    assert 'aria-hidden="true"' in rendered
    assert "view_list" in rendered
    assert "<svg" not in rendered


def test_triage_empty_state_icon_survives_html_sanitisation():
    rendered = ui.empty_state(ui.ICON_SCAN, "No connection scored yet", "No current verdict")
    assert 'class="material-symbols-rounded"' in rendered
    assert "search_check" in rendered
    assert "<svg" not in rendered


def test_shap_support_colour_tracks_rf_class_not_fused_alert_severity():
    drivers = [
        {
            "feature": "src_bytes",
            "true_value": 10,
            "shap_value": 0.1,
            "direction": "supports normal",
        }
    ]
    rendered = ui.evidence_rows(drivers, predicted_class="normal")
    assert ui.family_color("normal") in rendered
    assert "SUPPORTS" in rendered
    assert ui.TOKENS["status-alert"] not in rendered


@pytest.mark.parametrize("token", ["text-primary", "text-secondary", "text-tertiary"])
def test_text_tokens_meet_wcag_aa_on_every_surface(token):
    """Body text needs 4.5:1 (PENDING_ITEMS C7: tertiary was 3.72:1 on elevated tiles)."""

    for surface in SURFACES:
        ratio = _contrast(_rgb(ui.TOKENS[token]), _rgb(ui.TOKENS[surface]))
        assert ratio >= 4.5, (token, surface, ratio)


@pytest.mark.parametrize("colour", TEXT_COLOURS)
def test_text_in_a_palette_colour_meets_wcag_aa_on_its_own_tints(colour):
    """Pills, tags and callout titles draw text in a colour over the same colour's tint."""

    readable = _rgb(ui.text_color(colour))
    for surface in SURFACES:
        for alpha in TINTS:
            background = _over(_rgb(colour), alpha, _rgb(ui.TOKENS[surface]))
            ratio = _contrast(readable, background)
            assert ratio >= 4.5, (colour, ui.text_color(colour), surface, alpha, ratio)


def test_readable_text_keeps_the_hue_and_ignores_case():
    assert ui.text_color(ui.TOKENS["status-alert"].lower()) == ui.text_color(
        ui.TOKENS["status-alert"]
    )
    assert ui.text_color(ui.TOKENS["accent"]) == ui.TOKENS["accent-hover"]
    # Colours that already pass are returned unchanged.
    assert ui.text_color(ui.TOKENS["status-ok"]) == ui.TOKENS["status-ok"]
    # Pills keep the base colour for the tint and the dot; only the text changes.
    rendered = ui.pill("DOS", ui.FAMILY_COLORS["dos"])
    assert f"background:{ui.FAMILY_COLORS['dos']}" in rendered
    assert f"color:{ui.text_color(ui.FAMILY_COLORS['dos'])}" in rendered


def test_native_control_boundaries_and_primary_labels_meet_wcag_aa():
    config = tomllib.loads((PROJECT_ROOT / ".streamlit" / "config.toml").read_text("utf-8"))
    theme, sidebar = config["theme"], config["theme"]["sidebar"]
    border = ui.TOKENS["border-control"]
    # Streamlit draws input and control boundaries with borderColor (WCAG 1.4.11: 3:1).
    assert theme["borderColor"] == sidebar["borderColor"] == border
    neighbours = {
        theme["backgroundColor"],
        theme["secondaryBackgroundColor"],
        sidebar["backgroundColor"],
        sidebar["secondaryBackgroundColor"],
        *(ui.TOKENS[surface] for surface in SURFACES),
    }
    for neighbour in neighbours:
        ratio = _contrast(_rgb(border), _rgb(neighbour))
        assert ratio >= 3.0, (border, neighbour, ratio)

    # Primary buttons: a canvas-coloured label on the accent, and on accent-hover while
    # hovered or focused (src/ui.py CSS). The browser suite measures each state.
    assert theme["primaryColor"] == sidebar["primaryColor"] == ui.TOKENS["accent"]
    for fill in ("accent", "accent-hover"):
        ratio = _contrast(_rgb(ui.TOKENS["bg-canvas"]), _rgb(ui.TOKENS[fill]))
        assert ratio >= 4.5, (fill, ratio)
    assert 'button[kind="primaryFormSubmit"]:not(:disabled)' in ui.CSS
