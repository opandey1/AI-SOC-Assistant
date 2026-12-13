"""Measure WCAG 2.2 contrast of rendered text and control boundaries in Chromium.

Colours are read from computed styles, and every translucent background between an
element and the first opaque ancestor is composited in sRGB, as the browser paints
it. Ratios are compared unrounded. This checks the colours the app renders; it is
not an accessibility certification.
"""

from __future__ import annotations

TEXT_MINIMUM = 4.5
LARGE_TEXT_MINIMUM = 3.0
BOUNDARY_MINIMUM = 3.0

_HELPERS = r"""
const parse = (value) => {
  if (!value || value === 'transparent') return {r: 0, g: 0, b: 0, a: 0};
  let match = value.match(/^rgba?\(([^)]+)\)$/);
  if (match) {
    const parts = match[1].split(/[\s,\/]+/).filter(Boolean).map(Number);
    return {r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1};
  }
  match = value.match(/^color\(srgb\s+([^)]+)\)$/);
  if (match) {
    const parts = match[1].split(/[\s\/]+/).filter(Boolean).map(Number);
    return {r: parts[0] * 255, g: parts[1] * 255, b: parts[2] * 255,
            a: parts.length > 3 ? parts[3] : 1};
  }
  throw new Error('Unrecognised colour: ' + value);
};
const over = (top, under) => ({
  r: top.r * top.a + under.r * (1 - top.a),
  g: top.g * top.a + under.g * (1 - top.a),
  b: top.b * top.a + under.b * (1 - top.a),
  a: 1,
});
const background = (element) => {
  const layers = [];
  for (let node = element; node; node = node.parentElement) {
    const colour = parse(getComputedStyle(node).backgroundColor);
    if (colour.a > 0) {
      layers.push(colour);
      if (colour.a >= 1) break;
    }
  }
  let base = {r: 255, g: 255, b: 255, a: 1};
  for (let index = layers.length - 1; index >= 0; index -= 1) base = over(layers[index], base);
  return base;
};
const luminance = ({r, g, b}) => {
  const channel = (value) => {
    const v = value / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
};
const ratio = (first, second) => {
  const [high, low] = [luminance(first), luminance(second)].sort((x, y) => y - x);
  return (high + 0.05) / (low + 0.05);
};
const hex = ({r, g, b}) => '#' + [r, g, b]
  .map((value) => Math.round(value).toString(16).padStart(2, '0')).join('').toUpperCase();
const describe = (element) => {
  const key = [...element.closest('[class*="st-key-"]')?.classList || []]
    .find((name) => name.startsWith('st-key-')) || '';
  const own = [...element.classList].slice(0, 2).join('.');
  return `${key} ${element.tagName.toLowerCase()}${own ? '.' + own : ''}`.trim();
};
const text = (element) => {
  const style = getComputedStyle(element);
  const behind = background(element);
  let colour = parse(style.color);
  if (colour.a < 1) colour = over(colour, behind);
  const size = parseFloat(style.fontSize);
  const weight = parseInt(style.fontWeight, 10);
  return {
    element: describe(element),
    text: element.textContent.trim().replace(/\s+/g, ' ').slice(0, 60),
    colour: hex(colour), background: hex(behind),
    ratio: ratio(colour, behind), size, weight,
    large: size >= 24 || (size >= 18.66 && weight >= 700),
  };
};
const boundary = (element) => {
  const style = getComputedStyle(element);
  const edge = parse(style.borderTopColor);
  const outside = element.parentElement ? background(element.parentElement) : background(element);
  const inside = background(element);
  const painted = edge.a < 1 ? over(edge, outside) : edge;
  return {
    element: describe(element), width: parseFloat(style.borderTopWidth),
    border: hex(painted), outside: hex(outside), inside: hex(inside),
    ratio: Math.min(ratio(painted, outside), ratio(painted, inside)),
  };
};
"""

TEXT_IN = "(selector) => {" + _HELPERS + r"""
  const seen = new Set();
  const results = [];
  for (const root of document.querySelectorAll(selector)) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const element = node.parentElement;
      if (!node.textContent.trim() || seen.has(element)) continue;
      if (element.closest('[aria-hidden="true"], button:disabled, [disabled]')) continue;
      if (!element.getClientRects().length) continue;
      seen.add(element);
      results.push(text(element));
    }
  }
  return results;
}"""

TEXT_OF = "(element) => {" + _HELPERS + "return text(element); }"

# Streamlit 1.68 draws a widget's boundary on an inner element (for example
# stTextInputRootElement), so measure the first element in the widget that has one.
BOUNDARY_OF = "(root) => {" + _HELPERS + r"""
  const target = [root, ...root.querySelectorAll('*')].find((element) => {
    const style = getComputedStyle(element);
    return parseFloat(style.borderTopWidth) > 0 && style.borderTopStyle !== 'none';
  });
  if (!target) throw new Error('No bordered element in ' + describe(root));
  return boundary(target);
}"""


def text_runs(page, selector: str) -> list[dict]:
    """Every rendered text run under `selector`, with its contrast ratio."""

    measured = page.evaluate(TEXT_IN, selector)
    assert measured, f"No text rendered under {selector}"
    return measured


def below_minimum(item: dict) -> bool:
    """Whether a text run misses its WCAG 1.4.3 minimum."""

    return item["ratio"] < (LARGE_TEXT_MINIMUM if item["large"] else TEXT_MINIMUM)


def text_of(locator) -> dict:
    return locator.evaluate(TEXT_OF)


def boundary_of(locator) -> dict:
    return locator.evaluate(BOUNDARY_OF)
