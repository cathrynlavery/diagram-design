#!/usr/bin/env python3
"""Self-check a generated diagram HTML file, with no third-party deps.

Ships inside the skill so an installed agent can verify its own output:

    python3 <skill-dir>/scripts/self_check.py my-diagram.html

Checks the accessible-SVG contract, the single-file safety rules (no remote
assets beyond the approved Google Fonts stylesheet, no executable attributes,
at most one canonical motion or exploration controller), document
completeness (a truncated or mojibake file is rejected rather than passed),
painted content
staying inside each SVG's viewBox, text inside a visible box staying within
the style-guide width budget, free-standing and paper-masked labels staying clear of nodes and line-band siblings, and — when motion markup is present — the
structural motion contract. This is a distilled
subset of the repository gates (`lint-skin.py`, `verify-motion.py`), which
remain the authority for contributions to the repository itself.
"""

from __future__ import annotations

import argparse
import importlib.util
import math
import re
import sys
import unicodedata
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

SKILL_DIR = Path(__file__).resolve().parent.parent
MOTION_TEMPLATE = SKILL_DIR / "assets" / "template-motion.html"
CONTROLLER_TEMPLATES = {
    "data-diagram-controls": MOTION_TEMPLATE,
    "data-diagram-explore": SKILL_DIR / "assets" / "template-explore.html",
}
MODES = {"none", "reveal", "step", "loop"}
ACTIONS = {"play", "pause", "replay", "prev", "next"}
ASCII_DECIMAL_RE = re.compile(r"^[0-9]+$")
CSS_ESCAPE_RE = re.compile(
    r"\\(?:([0-9a-fA-F]{1,6})[ \t\r\n\f]?|(.))", re.DOTALL
)
CSS_IMPORT_RE = re.compile(r"@import\b", re.IGNORECASE)
CSS_URL_RE = re.compile(r"url\(([^)]+)\)", re.IGNORECASE)
CSS_IMAGE_SET_RE = re.compile(r"(?:-webkit-)?image-set\s*\(", re.IGNORECASE)
CSS_REMOTE_RE = re.compile(r"(?:https?:)?//", re.IGNORECASE)
CSS_REFERENCE_ATTRS = {
    "style",
    "fill",
    "stroke",
    "filter",
    "clip-path",
    "mask",
    "marker",
    "marker-start",
    "marker-mid",
    "marker-end",
    "cursor",
}
REFERENCE_ATTRS = {
    "src",
    "href",
    "xlink:href",
    "poster",
    "srcset",
    "action",
    "formaction",
}
DISALLOWED_ELEMENTS = frozenset({"base", "embed", "object", "iframe", "handler"})


def local_name(name: str) -> str:
    """Return the local part of an XML-prefixed tag or attribute name."""
    return name.rsplit(":", 1)[-1]
VIEWBOX_TOLERANCE = 2.0
# Width budget from references/style-guide.md: em per character by face; wide and
# full-width characters cost 1em.
SANS_ADVANCE = 0.60
MONO_ADVANCE = 0.62
WIDE_ADVANCE = 1.0
TEXT_FIT_PROPERTIES = ("font-size", "font-family", "text-anchor", "letter-spacing")
# Weight and style move real glyph widths, but the budget already averages over them.
TEXT_FIT_IGNORED = {"font-weight", "font-style"}
PAINT_PROPERTIES = frozenset({
    "fill",
    "stroke",
    "stroke-width",
    "stroke-dasharray",
    "fill-opacity",
    "stroke-opacity",
    "opacity",
})
# Minimum dimensions and alpha heuristics distinguishing neighbouring nodes and ghost numerals.
FREE_NODE_MIN_WIDTH = 40.0
FREE_NODE_MIN_HEIGHT = 20.0
FAINT_ALPHA = 0.15
LINE_BAND_RATIO = 0.4
STROKE_WIDTH_RE = re.compile(
    r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))(?:[a-z%]+)?\s*$",
    re.IGNORECASE,
)
# Bidi, vertical, baseline-shifted, and preserved-space text lays out in ways the left-to-right budget can't place.
TEXT_LAYOUT_PROPERTIES = (
    "direction",
    "unicode-bidi",
    "writing-mode",
    "white-space",
    "xml:space",
    "dominant-baseline",
    "alignment-baseline",
    "baseline-shift",
)
# Half a narrow glyph. The budget is an average that runs wide of Geist (about 0.52em
# sans, 0.60em mono drawn), so a smaller overshoot is budget error on a label that
# draws inside its box; a whole character past the edge is the real defect.
TEXT_FIT_TOLERANCE_EM = 0.3
SVG_NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
SVG_NUMBER_RE = re.compile(SVG_NUMBER)
SVG_PLAIN_NUMBER_RE = re.compile(rf"^\s*{SVG_NUMBER}\s*$")
TRANSLATE_RE = re.compile(rf"^\s*translate\(\s*({SVG_NUMBER})(?:[\s,]+({SVG_NUMBER}))?\s*\)\s*$")
REPLACEMENT_CHAR = "\ufffd"
# Container elements whose end tag HTML requires, so an unmatched count is real damage: a
# file that stops mid-element, a dropped </text>, a stray </span>. Void elements and the
# optional-end-tag elements (html, head, body, p, li, ...) stay out, so valid HTML cannot
# trip the count; the closing </html> of the generated shell is checked separately.
PAIRED_CONTAINER_TAGS = (
    "title",
    "desc",
    "div",
    "section",
    "main",
    "article",
    "header",
    "footer",
    "figure",
    "figcaption",
    "svg",
    "g",
    "defs",
    "pattern",
    "marker",
    "style",
    "script",
    "span",
    "text",
    "tspan",
)
# Their children are not painted where they are declared, or use another coordinate system.
UNPAINTED_TAGS = {
    "defs",
    "symbol",
    "marker",
    "pattern",
    "clippath",
    "mask",
    "foreignobject",
    "svg",
}
# CSS that can move, hide or clip an element, so its painted position is not its attributes.
UNSTATIC_CSS_PROPERTIES = {
    "transform",
    "translate",
    "rotate",
    "scale",
    "display",
    "visibility",
    "x",
    "y",
    "cx",
    "cy",
    "r",
    "rx",
    "ry",
    "width",
    "height",
}
UNSTATIC_CSS_PREFIXES = ("animation", "offset", "clip", "mask")
CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
CSS_KEYFRAMES_RE = re.compile(
    r"@(?:-[a-z]+-)?keyframes[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", re.IGNORECASE
)
# The body is optional so text that is not a rule is consumed once, not rescanned.
CSS_RULE_RE = re.compile(r"([^{}]+)(?:\{([^{}]*)\})?")
CSS_STRING_RE = re.compile(r"\"[^\"]*\"|'[^']*'")
CSS_PARENS_RE = re.compile(r"\([^()]*\)")
CSS_COMBINATOR_RE = re.compile(r"\s*[>+~]\s*|\s+")
CSS_TAG_RE = re.compile(r"^[a-zA-Z][\w-]*")
CSS_CLASS_RE = re.compile(r"\.([\w-]+)")
CSS_ID_RE = re.compile(r"#([\w-]+)")
CSS_ATTRIBUTE_RE = re.compile(r"\[\s*([\w:-]+)")
GEOMETRY_ATTRS = {
    "rect": ("x", "y", "width", "height"),
    "line": ("x1", "y1", "x2", "y2"),
    "circle": ("cx", "cy", "r"),
    "ellipse": ("cx", "cy", "rx", "ry"),
    "polygon": ("points",),
    "polyline": ("points",),
    "text": ("x", "y"),
}


class DiagramParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.roots: list[dict[str, str]] = []
        self.explore_roots = 0
        self.explore_svgs = 0
        self.explore_details: list[dict[str, str]] = []
        self.explore_statuses: list[dict[str, str]] = []
        self._detail_captures: list[tuple[int, dict[str, str]]] = []
        self._unreadable_depths: list[int] = []
        self.explore_nodes: list[str] = []
        self.explore_filters: list[str] = []
        self.explore_edges: list[dict[str, str]] = []
        self._explore_root_depth: int | None = None
        self.items: list[dict[str, str]] = []
        self.actions: set[str] = set()
        self.controls = 0
        self.statuses: list[dict[str, str]] = []
        self.statuses_in_controls = 0
        self.scripts: list[dict[str, object]] = []
        self.styles: list[str] = []
        self.css_attributes: list[str] = []
        self.svgs: list[dict[str, object]] = []
        self.ids: Counter[str] = Counter()
        self.unsafe: list[str] = []
        self.references: list[tuple[str, str, str]] = []
        self.problem_contract = False
        self._svg_depth = 0
        self._current_svg: dict[str, object] | None = None
        self._capture: str | None = None
        self._current_script: dict[str, object] | None = None
        self._style_depth = 0
        self._element_stack: list[str] = []
        self._motion_root_depth: int | None = None
        self._controls_depth: int | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        tag_local = local_name(tag)
        normalized_attrs = [(key.casefold(), value or "") for key, value in attrs]
        data: dict[str, str] = {}
        for key, value in normalized_attrs:
            data.setdefault(key, value)
        if data.get("id"):
            self.ids[data["id"]] += 1
        if tag_local in DISALLOWED_ELEMENTS or (":" in tag and tag_local == "script"):
            self.unsafe.append(f"<{tag}> is not allowed in a diagram file")
        for key, value in normalized_attrs:
            attr_local = local_name(key)
            if key.startswith("on") or attr_local.startswith("on"):
                self.unsafe.append(f"executable attribute {key} on <{tag}>")
            if key == "srcdoc" or attr_local == "srcdoc":
                self.unsafe.append(f"srcdoc attribute on <{tag}>")
            if attr_local == "attributename" and local_name(value.strip().casefold()) in REFERENCE_ATTRS:
                self.unsafe.append(f"<{tag}> animates the {value.strip()} reference")
            if key in REFERENCE_ATTRS or attr_local in REFERENCE_ATTRS:
                self.references.append((tag, data.get("rel", ""), value))
            if key in CSS_REFERENCE_ATTRS or attr_local in CSS_REFERENCE_ATTRS:
                self.css_attributes.append(value)
            if key.startswith("data-problem-"):
                self.problem_contract = True
        if tag in {"dt", "dd"}:
            self._close_open_term()
        if "data-explore-root" in data:
            self.explore_roots += 1
            self._explore_root_depth = len(self._element_stack)
        if self._explore_root_depth is not None:
            if "hidden" in data or data.get("aria-hidden") == "true" or tag in {"script", "style", "dt"}:
                self._unreadable_depths.append(len(self._element_stack))
            if "data-detail" in data:
                detail = {"node": data["data-detail"], "text": ""}
                self.explore_details.append(detail)
                self._detail_captures.append((len(self._element_stack), detail))
            if "data-status" in data:
                self.explore_statuses.append(data)
            if tag == "input" and data.get("type", "").lower() == "checkbox" and "data-filter" in data:
                self.explore_filters.append(data["data-filter"])
            if tag == "svg" and self._svg_depth == 0:
                self.explore_svgs += 1
            if tag == "g" and self._svg_depth:
                if "data-node" in data:
                    self.explore_nodes.append(data["data-node"])
                if any(key in data for key in ("data-from", "data-to", "data-kind")):
                    self.explore_edges.append(data)
        if "data-motion-root" in data:
            self.roots.append(data)
            if self._motion_root_depth is None:
                self._motion_root_depth = len(self._element_stack)
        if self._motion_root_depth is not None:
            if "data-motion-item" in data:
                self.items.append(data)
            if "data-motion-action" in data:
                self.actions.add(data["data-motion-action"])
            if "data-motion-controls" in data:
                self.controls += 1
                if self._controls_depth is None:
                    self._controls_depth = len(self._element_stack)
            if "data-motion-status" in data:
                self.statuses.append(data)
                if self._controls_depth is not None:
                    self.statuses_in_controls += 1
        if tag == "script":
            self._current_script = {
                "attrs": data,
                "attr_names": [name for name, _value in normalized_attrs],
                "body": [],
                "closed": False,
            }
            self.scripts.append(self._current_script)
        if tag_local == "style":
            self._style_depth += 1
        self._element_stack.append(tag)
        if tag == "svg" and self._svg_depth == 0:
            self._svg_depth = 1
            self._current_svg = {"attrs": data, "first": None, "title": {}, "desc": {}}
            self.svgs.append(self._current_svg)
            return
        if self._svg_depth:
            self._svg_depth += 1
            assert self._current_svg is not None
            if self._svg_depth == 2 and self._current_svg["first"] is None:
                self._current_svg["first"] = tag
            if self._svg_depth == 2 and tag in {"title", "desc"}:
                self._current_svg[tag] = {"attrs": data, "text": ""}
                self._capture = tag

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        tag_local = local_name(tag)
        if tag == "script" and self._current_script is not None:
            self._current_script["closed"] = True
            self._current_script = None
        if tag_local == "style" and self._style_depth:
            self._style_depth -= 1
        if self._svg_depth:
            if tag in {"title", "desc"}:
                self._capture = None
            self._svg_depth -= 1
            if self._svg_depth == 0:
                self._current_svg = None
        for index in range(len(self._element_stack) - 1, -1, -1):
            if self._element_stack[index] == tag:
                self._truncate_stack(index)
                break

    def _close_open_term(self) -> None:
        for index in range(len(self._element_stack) - 1, -1, -1):
            if self._element_stack[index] == "dl":
                return
            if self._element_stack[index] == "dt":
                self._truncate_stack(index)
                return

    def _truncate_stack(self, index: int) -> None:
        del self._element_stack[index:]
        self._detail_captures = [
            (depth, detail) for depth, detail in self._detail_captures
            if depth < len(self._element_stack)
        ]
        self._unreadable_depths = [
            depth for depth in self._unreadable_depths if depth < len(self._element_stack)
        ]
        if self._explore_root_depth is not None and len(self._element_stack) <= self._explore_root_depth:
            self._explore_root_depth = None
        if (
            self._motion_root_depth is not None
            and len(self._element_stack) <= self._motion_root_depth
        ):
            self._motion_root_depth = None
        if (
            self._controls_depth is not None
            and len(self._element_stack) <= self._controls_depth
        ):
            self._controls_depth = None

    def handle_data(self, data: str) -> None:
        if not self._unreadable_depths:
            for _depth, detail in self._detail_captures:
                detail["text"] += data
        if self._current_script is not None:
            body = self._current_script["body"]
            assert isinstance(body, list)
            body.append(data)
        if self._style_depth:
            self.styles.append(data)
        if self._capture and self._current_svg:
            node = self._current_svg[self._capture]
            assert isinstance(node, dict)
            node["text"] = str(node.get("text", "")) + data


class SvgExtent:
    def __init__(self, attrs: dict[str, str]) -> None:
        self.attrs = attrs
        self.points: list[tuple[float, float, str]] = []


def svg_length(attrs: dict[str, str], name: str, default: float | None = None) -> float | None:
    value = attrs.get(name)
    if value is None:
        return default
    return float(value) if SVG_PLAIN_NUMBER_RE.match(value) else None


def painted_points(tag: str, attrs: dict[str, str]) -> list[tuple[float, float]]:
    if tag == "rect":
        x, y = svg_length(attrs, "x", 0.0), svg_length(attrs, "y", 0.0)
        width, height = svg_length(attrs, "width"), svg_length(attrs, "height")
        if x is None or y is None or width is None or height is None:
            return []
        if width <= 0 or height <= 0:
            return []
        return [(x, y), (x + width, y + height)]
    if tag == "line":
        ends = [
            (svg_length(attrs, "x1", 0.0), svg_length(attrs, "y1", 0.0)),
            (svg_length(attrs, "x2", 0.0), svg_length(attrs, "y2", 0.0)),
        ]
        return [(x, y) for x, y in ends if x is not None and y is not None]
    if tag in {"circle", "ellipse"}:
        cx, cy = svg_length(attrs, "cx", 0.0), svg_length(attrs, "cy", 0.0)
        rx = svg_length(attrs, "r" if tag == "circle" else "rx")
        ry = svg_length(attrs, "r" if tag == "circle" else "ry")
        if cx is None or cy is None or rx is None or ry is None:
            return []
        if rx <= 0 or ry <= 0:
            return []
        return [(cx - rx, cy - ry), (cx + rx, cy + ry)]
    if tag in {"polygon", "polyline"}:
        numbers = [float(value) for value in SVG_NUMBER_RE.findall(attrs.get("points", ""))]
        return list(zip(numbers[0::2], numbers[1::2]))
    if tag == "text":
        x, y = svg_length(attrs, "x"), svg_length(attrs, "y")
        return [] if x is None or y is None else [(x, y)]
    return []


def declares_unstatic_css(declarations: str) -> bool:
    for declaration in declarations.split(";"):
        name = declaration.split(":", 1)[0].strip().casefold()
        if name in UNSTATIC_CSS_PROPERTIES or name.startswith(UNSTATIC_CSS_PREFIXES):
            return True
    return False


def selector_subjects(selector: str) -> list[tuple[str, set[str], set[str], set[str]]]:
    """Tag, classes, IDs and attribute names a selector's last compound requires."""
    subjects = []
    for alternative in CSS_PARENS_RE.sub("", CSS_STRING_RE.sub("", selector)).split(","):
        parts = [part for part in CSS_COMBINATOR_RE.split(alternative.strip()) if part]
        if not parts:
            continue
        compound = parts[-1].split("::", 1)[0]
        tag = CSS_TAG_RE.match(compound)
        subjects.append((
            tag.group(0).casefold() if tag else "",
            set(CSS_CLASS_RE.findall(compound)),
            set(CSS_ID_RE.findall(compound)),
            {name.casefold() for name in CSS_ATTRIBUTE_RE.findall(compound)},
        ))
    return subjects


def unstatic_css_subjects(source: str) -> list[tuple[str, set[str], set[str], set[str]]]:
    """Selector subjects of stylesheet rules that move, hide or clip what they match.

    Matching keeps only the last compound and drops pseudo-classes, so it can match more
    elements than the browser does. That only skips checks; it never adds a finding.
    """
    styles = re.findall(r"<style\b[^>]*>(.*?)</style\s*>", source, re.IGNORECASE | re.DOTALL)
    sheet = CSS_KEYFRAMES_RE.sub("", CSS_COMMENT_RE.sub("", "\n".join(styles)))
    subjects = []
    for selector, declarations in CSS_RULE_RE.findall(sheet):
        if declares_unstatic_css(declarations):
            subjects.extend(selector_subjects(selector))
    return subjects


def matches_subject(
    tag: str, attrs: dict[str, str], subject: tuple[str, set[str], set[str], set[str]]
) -> bool:
    subject_tag, classes, ids, attribute_names = subject
    if subject_tag not in {"", "*", tag}:
        return False
    if not classes <= set(attrs.get("class", "").split()):
        return False
    if not ids <= {attrs.get("id", "")}:
        return False
    return attribute_names <= set(attrs)


def child_offset(
    tag: str,
    attrs: dict[str, str],
    parent: tuple[float, float] | None,
    css_subjects: list[tuple[str, set[str], set[str], set[str]]],
) -> tuple[float, float] | None:
    """Offset of an element in viewBox units, or None when its paint is not static."""
    if parent is None or tag in UNPAINTED_TAGS:
        return None
    if declares_unstatic_css(attrs.get("style", "")):
        return None
    if attrs.get("display", "").strip().casefold() == "none":
        return None
    if attrs.get("visibility", "").strip().casefold() in {"hidden", "collapse"}:
        return None
    if attrs.get("clip-path", "none").strip().casefold() != "none":
        return None
    if attrs.get("mask", "none").strip().casefold() != "none":
        return None
    if any(matches_subject(tag, attrs, subject) for subject in css_subjects):
        return None
    transform = attrs.get("transform")
    if transform is None:
        return parent
    match = TRANSLATE_RE.match(transform)
    if match is None:
        return None
    return parent[0] + float(match.group(1)), parent[1] + float(match.group(2) or 0)


class ViewBoxParser(HTMLParser):
    def __init__(self, css_subjects: list[tuple[str, set[str], set[str], set[str]]]) -> None:
        super().__init__(convert_charrefs=True)
        self.svgs: list[SvgExtent] = []
        self._css_subjects = css_subjects
        self._frames: list[tuple[str, tuple[float, float] | None]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        data = {key.casefold(): value or "" for key, value in attrs}
        if not self._frames:
            if tag == "svg":
                self.svgs.append(SvgExtent(data))
                self._frames.append((tag, (0.0, 0.0)))
            return
        offset = child_offset(tag, data, self._frames[-1][1], self._css_subjects)
        self._frames.append((tag, offset))
        if offset is None:
            return
        label = " ".join(
            [f"<{tag}"]
            + [f'{name}="{data[name]}"' for name in GEOMETRY_ATTRS.get(tag, ()) if name in data]
        ) + ">"
        for x, y in painted_points(tag, data):
            self.svgs[-1].points.append((x + offset[0], y + offset[1], label))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        for index in range(len(self._frames) - 1, -1, -1):
            if self._frames[index][0] == tag:
                del self._frames[index:]
                return


def normalized_controller(body: str) -> str:
    return body.replace("\r\n", "\n").replace("\r", "\n").strip()


def parsed_document(source: str) -> DiagramParser:
    parser = DiagramParser()
    parser.feed(source)
    parser.close()
    return parser


def is_approved_google_fonts_stylesheet(value: str) -> bool:
    try:
        parsed = urlparse(value)
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and parsed.hostname is not None
        and parsed.hostname.casefold() == "fonts.googleapis.com"
        and parsed.port is None
        and parsed.path == "/css2"
        and not parsed.fragment
    )


def reference_error(tag: str, rel: str, value: str) -> str | None:
    stripped = value.strip()
    lowered = stripped.casefold()
    compact = "".join(ch for ch in stripped if ord(ch) > 32).casefold()
    if not stripped or stripped.startswith("#"):
        return None
    if compact.startswith("javascript:") or compact.startswith("data:text/html"):
        return f"executable URL on <{tag}>: {stripped[:80]}"
    remote = lowered.startswith(("http://", "https://", "//")) or (
        ":" in stripped.split("/", 1)[0] and not lowered.startswith("data:")
    )
    if not remote:
        if lowered.startswith("data:") and not lowered.startswith("data:image/"):
            return f"non-image data URL on <{tag}>: {stripped[:80]}"
        return None
    if tag == "link" and "stylesheet" in rel.casefold().split():
        if is_approved_google_fonts_stylesheet(stripped):
            return None
        return f"remote stylesheet is not the approved Google Fonts /css2 URL: {stripped[:80]}"
    return f"remote reference on <{tag}>: {stripped[:80]}"


def normalize_css_escapes(source: str) -> str:
    source = source.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n")

    def replace(match: re.Match[str]) -> str:
        if match.group(1) is None:
            escaped = match.group(2)
            return "" if escaped == "\n" else escaped
        codepoint = int(match.group(1), 16)
        if codepoint == 0 or codepoint > 0x10FFFF:
            return "\N{REPLACEMENT CHARACTER}"
        return chr(codepoint)

    return CSS_ESCAPE_RE.sub(replace, source)


def check_css_references(parser: DiagramParser, errors: list[str]) -> None:
    # Match the repository linter's fail-closed treatment of CSS loader syntax.
    source = normalize_css_escapes("\n".join(parser.styles + parser.css_attributes))
    found_loader = False
    if CSS_IMPORT_RE.search(source):
        errors.append("CSS @import is not allowed")
        found_loader = True
    # No url() ends after the last ")", so repeated unclosed ones are not rescanned.
    for match in CSS_URL_RE.finditer(source[: source.rfind(")") + 1]):
        value = match.group(1).strip().strip("'\"").strip()
        if not value.startswith("#"):
            errors.append("non-fragment CSS url() is not allowed")
            found_loader = True
    if CSS_IMAGE_SET_RE.search(source):
        errors.append("CSS image-set() is not allowed")
        found_loader = True
    if CSS_REMOTE_RE.search(source) and not found_loader:
        errors.append("remote reference in CSS is not allowed")


def canonical_controller(template: Path) -> str:
    if not template.is_file():
        raise RuntimeError(
            f"cannot find the canonical controller at {template}; "
            "run self_check.py from its shipped location inside the skill"
        )
    parser = parsed_document(template.read_text(encoding="utf-8"))
    if len(parser.scripts) != 1 or not parser.scripts[0]["closed"]:
        raise RuntimeError(f"{template.name} must contain one closed controller")
    body = parser.scripts[0]["body"]
    assert isinstance(body, list)
    return normalized_controller("".join(body))


class BalanceParser(HTMLParser):
    """Counts start and end tags as parsed, so attribute values and CDATA stay opaque.

    Reading the raw source with a regular expression instead would count tag-like text
    inside a quoted attribute or a stylesheet as markup, and report an imbalance the
    document does not have. A self-closing tag arrives as both a start and an end tag,
    so it balances itself.

    Titles and text areas are RCDATA: `<title>Using <span> labels</title>` is literal
    text, not a span element. `HTMLParser` only separates RCDATA from markup from
    Python 3.13 on, so on the versions the skill supports the inner tag arrives here as
    a real one; this class ignores markup until the matching end tag instead.
    """

    RCDATA_ELEMENTS = ("title", "textarea")

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.opens: Counter[str] = Counter()
        self.closes: Counter[str] = Counter()
        self.rcdata = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.rcdata:
            return
        self.opens[tag] += 1
        if tag in self.RCDATA_ELEMENTS:
            self.rcdata = tag

    def handle_endtag(self, tag: str) -> None:
        if self.rcdata:
            if tag == self.rcdata:
                self.rcdata = ""
                self.closes[tag] += 1
            return
        self.closes[tag] += 1


def ends_with_shell_close(source: str) -> bool:
    """True when the last markup in the document is `</html>`.

    HTML allows comments and whitespace after the `</html>` end tag, so stripping only
    whitespace would reject valid files; a document that really stopped early has no
    closing tag left once trailing comments are removed.
    """
    tail = source.rstrip()
    while True:
        start = tail.rfind("<!--")
        if start < 0:
            break
        end = tail.find("-->", start + 4)
        if end < 0 or tail[end + 3 :].strip():
            break
        tail = tail[:start].rstrip()
    return re.search(r"</html\s*>\Z", tail, re.IGNORECASE) is not None


def check_document_completeness(source: str, errors: list[str]) -> None:
    """Reject a document that is not whole: truncation, mojibake, unbalanced markup.

    The other checks read a document's contents; none of them notices that the document
    stopped early. A generated file that was cut off mid-write still satisfies the
    accessible-SVG contract for the part that survived, so this check reads the shape of
    the whole file instead.
    """
    if not ends_with_shell_close(source):
        errors.append("document does not end with </html>; the file looks truncated")

    replacements = source.count(REPLACEMENT_CHAR)
    if replacements:
        line = source[: source.index(REPLACEMENT_CHAR)].count("\n") + 1
        errors.append(
            f"contains {replacements} U+FFFD replacement character(s), first on line {line}:"
            " the file has mojibake or a truncated multi-byte character"
        )

    parser = BalanceParser()
    parser.feed(source)
    parser.close()
    if parser.rcdata:
        # Everything after an unterminated RCDATA element is text, so the tag counts
        # below describe the damage rather than the cause; report the cause alone.
        errors.append(
            f"<{parser.rcdata}> is never closed; the rest of the document reads as its text"
        )
        return
    for tag in PAIRED_CONTAINER_TAGS:
        opens, closes = parser.opens[tag], parser.closes[tag]
        if opens != closes:
            errors.append(
                f"<{tag}> opens {opens} time(s) and closes {closes} time(s);"
                " the document is not balanced"
            )


def check_svgs(parser: DiagramParser, errors: list[str]) -> None:
    checkable = [
        svg
        for svg in parser.svgs
        if isinstance(svg["attrs"], dict)
        and str(svg["attrs"].get("aria-hidden", "")).casefold() != "true"
    ]
    if not checkable:
        errors.append("diagram file needs at least one accessible (non-aria-hidden) SVG")
    for number, svg in enumerate(checkable, 1):
        attrs = svg["attrs"]
        assert isinstance(attrs, dict)
        if attrs.get("role") != "img":
            errors.append(f"svg {number} needs role=img")
        labelled = attrs.get("aria-labelledby", "").split()
        title = svg["title"]
        desc = svg["desc"]
        assert isinstance(title, dict) and isinstance(desc, dict)
        title_attrs = title.get("attrs", {})
        desc_attrs = desc.get("attrs", {})
        assert isinstance(title_attrs, dict) and isinstance(desc_attrs, dict)
        if svg["first"] != "title":
            errors.append(f"svg {number} title must be its first child")
        if not str(title.get("text", "")).strip() or not str(desc.get("text", "")).strip():
            errors.append(f"svg {number} needs non-empty title and desc")
        title_id = title_attrs.get("id", "")
        desc_id = desc_attrs.get("id", "")
        if title_id in {"", "title"} or desc_id in {"", "desc"}:
            errors.append(f"svg {number} title/desc IDs must be diagram-prefixed, never bare")
        for naming_id in dict.fromkeys((title_id, desc_id)):
            if parser.ids[naming_id] > 1:
                errors.append(f"duplicate accessible SVG naming ID {naming_id!r}")
        if labelled != [title_id, desc_id]:
            errors.append(f"svg {number} aria-labelledby must name title then desc")


def check_viewbox(source: str, errors: list[str]) -> None:
    parser = ViewBoxParser(unstatic_css_subjects(source))
    parser.feed(source)
    parser.close()
    checkable = [
        svg for svg in parser.svgs if svg.attrs.get("aria-hidden", "").casefold() != "true"
    ]
    for number, svg in enumerate(checkable, 1):
        box = [float(value) for value in SVG_NUMBER_RE.findall(svg.attrs.get("viewbox", ""))]
        if len(box) != 4 or box[2] <= 0 or box[3] <= 0:
            continue
        left, top, width, height = box
        numbers = (left, top, width, height)
        worst: dict[str, tuple[float, str]] = {}
        for x, y, label in svg.points:
            for side, overshoot in (
                ("left", left - x),
                ("top", top - y),
                ("right", x - (left + width)),
                ("bottom", y - (top + height)),
            ):
                if overshoot > VIEWBOX_TOLERANCE and overshoot > worst.get(side, (0.0, ""))[0]:
                    worst[side] = (overshoot, label)
        # One viewBox that holds every clipped side, so fixing one message cannot undo another.
        bigger = list(numbers)
        for side, (overshoot, _label) in worst.items():
            grow = grid_up(overshoot)
            bigger[2 if side in {"left", "right"} else 3] += grow
            if side in {"left", "top"}:
                bigger[0 if side == "left" else 1] -= grow
        for side, (overshoot, label) in worst.items():
            grow = grid_up(overshoot)
            away = {"left": "right", "right": "left", "top": "down", "bottom": "up"}[side]
            errors.append(
                f"svg {number}: {label} paints {overshoot:g}px past the viewBox {side} edge "
                f'and is clipped; grow the viewBox to "{" ".join(f"{v:g}" for v in bigger)}" '
                f"or move it {grow:g}px {away}"
            )


def grid_up(value: float) -> float:
    """Round a length up to the 4px layout grid (references/layout-budget.md)."""
    return float(math.ceil(value / 4) * 4)


def declaring_css_subjects(
    source: str, declares: Callable[[str], bool]
) -> list[tuple[str, set[str], set[str], set[str]]]:
    """Selector subjects of stylesheet rules that declare a property `declares` accepts."""
    styles = re.findall(r"<style\b[^>]*>(.*?)</style\s*>", source, re.IGNORECASE | re.DOTALL)
    sheet = CSS_KEYFRAMES_RE.sub("", CSS_COMMENT_RE.sub("", "\n".join(styles)))
    subjects = []
    for selector, declarations in CSS_RULE_RE.findall(sheet):
        names = {part.split(":", 1)[0].strip().casefold() for part in declarations.split(";")}
        if any(declares(name) for name in names):
            subjects.extend(selector_subjects(selector))
    return subjects


def inline_paint(attrs: dict[str, str]) -> dict[str, str]:
    values = {name: attrs[name].strip().casefold() for name in PAINT_PROPERTIES if name in attrs}
    for declaration in attrs.get("style", "").split(";"):
        name, _, value = declaration.partition(":")
        name = name.strip().casefold()
        if name in PAINT_PROPERTIES:
            values[name] = value.strip().casefold()
    return values


def inline_text_style(attrs: dict[str, str]) -> dict[str, str]:
    values = {name: attrs[name] for name in TEXT_FIT_PROPERTIES if name in attrs}
    values.update({name: "" for name in TEXT_LAYOUT_PROPERTIES if name in attrs})
    for declaration in attrs.get("style", "").split(";"):
        name, _, value = declaration.partition(":")
        name = name.strip().casefold()
        if restyles_text_width(name):
            values[name] = value.strip() if name in TEXT_FIT_PROPERTIES else ""
    return values


def restyles_text_width(name: str) -> bool:
    if name in TEXT_FIT_IGNORED:
        return False
    return (
        name.startswith(("font", "letter-spacing", "word-spacing"))
        or name == "text-anchor"
        or name in TEXT_LAYOUT_PROPERTIES
    )


def paint_alpha(value: str) -> float | None:
    """Alpha in [0, 1] for an opacity or colour, or None when it can't be read."""
    value = value.strip().casefold()
    if value in {"none", "transparent"}:
        return 0.0
    number = re.fullmatch(rf"({SVG_NUMBER})(%?)", value)
    if number:
        parsed = float(number.group(1))
        return max(0.0, min(1.0, parsed / 100.0 if number.group(2) else parsed))
    if re.fullmatch(r"#[0-9a-f]{4}|#[0-9a-f]{8}", value):
        hex_alpha = value[4] * 2 if len(value) == 5 else value[7:]
        return int(hex_alpha, 16) / 255.0
    function = re.fullmatch(r"(?:rgba?|hsla?)\((.*)\)", value)
    if function:
        parts = [part for part in re.split(r"[\s,/]+", function.group(1).strip()) if part]
        return paint_alpha(parts[3]) if len(parts) == 4 else 1.0
    return 1.0 if value.startswith("#") or value.isalpha() else None


def zero_alpha(value: str) -> bool | None:
    """True for an opacity or colour that paints nothing; None when it can't be read."""
    alpha = paint_alpha(value)
    return None if alpha is None else alpha <= 0


def text_advance(text: str, mono: bool) -> float:
    """Text advance in em under the style-guide width budget."""
    narrow = MONO_ADVANCE if mono else SANS_ADVANCE
    advance = 0.0
    for char in text:
        if unicodedata.category(char) in {"Mn", "Me"}:
            continue
        advance += WIDE_ADVANCE if unicodedata.east_asian_width(char) in {"W", "F"} else narrow
    return advance


def font_size_px(style: dict[str, str]) -> float | None:
    match = re.fullmatch(rf"\s*({SVG_NUMBER})\s*(?:px)?\s*", style.get("font-size", ""))
    return float(match.group(1)) if match else None


def text_run_width(text: str, style: dict[str, str]) -> float | None:
    """Estimated width in px of one run, or None when its style cannot be read statically."""
    size = font_size_px(style)
    if size is None:
        return None
    spacing = style.get("letter-spacing", "normal").strip().casefold()
    spacing_match = re.fullmatch(rf"({SVG_NUMBER})\s*(em|px)?", spacing)
    if spacing == "normal":
        tracking = 0.0
    elif spacing_match is None:
        return None
    else:
        tracking = float(spacing_match.group(1)) * (size if spacing_match.group(2) == "em" else 1)
    glyphs = sum(1 for char in text if unicodedata.category(char) not in {"Mn", "Me"})
    mono = "mono" in style.get("font-family", "").casefold()
    return text_advance(text, mono) * size + tracking * glyphs


class TextFitParser(HTMLParser):
    """Collects static rects and text lines per top-level SVG, in paint order."""

    def __init__(self, source: str) -> None:
        super().__init__(convert_charrefs=True)
        self.svgs: list[dict[str, object]] = []
        self._css_subjects = unstatic_css_subjects(source)
        self._text_subjects = declaring_css_subjects(source, restyles_text_width)
        self._paint_subjects = declaring_css_subjects(source, PAINT_PROPERTIES.__contains__)
        # (tag, offset, inherited text style, inherited paint); a style or paint is None
        # once a stylesheet rule can change it, since its value is then unknown here.
        self._frames: list[
            tuple[str, tuple[float, float] | None, dict[str, str] | None, dict[str, str] | None]
        ] = []
        self._text: dict[str, object] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        data = {key.casefold(): value or "" for key, value in attrs}
        if not self._frames:
            if tag == "svg":
                self.svgs.append({"attrs": data, "rects": [], "lines": [], "papers": set()})
                style, paint = self._inherit(tag, data, {}, {})
                self._frames.append((tag, (0.0, 0.0), style, paint))
            return
        _parent_tag, parent_offset, parent_style, parent_paint = self._frames[-1]
        offset = child_offset(tag, data, parent_offset, self._css_subjects)
        style, paint = self._inherit(tag, data, parent_style, parent_paint)
        self._frames.append((tag, offset, style, paint))
        svg = self.svgs[-1]
        if offset is None:
            if tag in {"text", "tspan"} and self._text is not None:
                self._text["static"] = False
            return
        if tag == "rect" and self._text is None:
            fill: str | None = None
            stroked = False
            dashed = False
            fill_alpha: float | None = None
            stroke_alpha: float | None = None
            if paint is not None:
                fill = paint.get("fill", "black")
                stroke = paint.get("stroke", "none")
                stroked = has_visible_stroke(paint)
                dashed = paint.get("stroke-dasharray", "none") not in {"", "none"}
                op_alpha = paint_alpha(paint["opacity"])
                raw_fill_alpha = paint_alpha(fill)
                fop_alpha = paint_alpha(paint.get("fill-opacity", "1"))
                raw_stroke_alpha = paint_alpha(stroke)
                sop_alpha = paint_alpha(paint.get("stroke-opacity", "1"))
                if None in (op_alpha, raw_fill_alpha, fop_alpha, raw_stroke_alpha, sop_alpha):
                    fill, stroked = None, False
                else:
                    assert op_alpha is not None and raw_fill_alpha is not None and fop_alpha is not None
                    assert raw_stroke_alpha is not None and sop_alpha is not None
                    fill_alpha = op_alpha * raw_fill_alpha * fop_alpha
                    stroke_alpha = op_alpha * raw_stroke_alpha * sop_alpha
                    if fill_alpha <= 0.0:
                        fill = "none"
                    stroked = stroked and stroke_alpha > 0.0
                if data.get("width", "").strip() == "100%":
                    papers = svg["papers"]
                    assert isinstance(papers, set)
                    papers.add(fill)
            points = painted_points(tag, data)
            if points and (fill not in {"none", "transparent"} or stroked):
                (x0, y0), (x1, y1) = points
                rects = svg["rects"]
                assert isinstance(rects, list)
                rects.append(
                    (
                        x0 + offset[0],
                        y0 + offset[1],
                        x1 + offset[0],
                        y1 + offset[1],
                        fill,
                        stroked,
                        dashed,
                        fill_alpha,
                        stroke_alpha,
                    )
                )
        elif tag == "text" and self._text is None:
            x, y = svg_length(data, "x"), svg_length(data, "y")
            shifted = any(name in data for name in ("dx", "dy", "rotate", "textlength"))
            self._text = {"static": x is not None and y is not None and not shifted, "lines": []}
            if x is not None and y is not None:
                self._start_line(x + offset[0], y + offset[1], style, paint)
        elif tag == "tspan" and self._text is not None:
            if any(name in data for name in ("dx", "rotate", "textlength")):
                self._text["static"] = False
            x = svg_length(data, "x")
            lines = self._text["lines"]
            assert isinstance(lines, list)
            if "x" in data:
                if x is None:
                    self._text["static"] = False
                    return
                dy = svg_length(data, "dy", 0.0)
                y = svg_length(data, "y")
                previous_y = lines[-1]["y"] if lines else 0.0
                line_y = (y + offset[1]) if y is not None else previous_y + (dy or 0.0)
                self._start_line(x + offset[0], line_y, style, paint)
            elif "y" in data or "dy" in data:
                self._text["static"] = False

    def _inherit(
        self,
        tag: str,
        data: dict[str, str],
        parent_style: dict[str, str] | None,
        parent_paint: dict[str, str] | None,
    ) -> tuple[dict[str, str] | None, dict[str, str] | None]:
        style: dict[str, str] | None = None
        if parent_style is not None and not any(
            matches_subject(tag, data, subject) for subject in self._text_subjects
        ):
            own = inline_text_style(data)
            style = None if "" in own.values() else {**parent_style, **own}
        paint: dict[str, str] | None = None
        if parent_paint is not None and not any(
            matches_subject(tag, data, subject) for subject in self._paint_subjects
        ):
            own = inline_paint(data)
            parent_opacity = paint_alpha(parent_paint.get("opacity", "1"))
            own_opacity = paint_alpha(own.get("opacity", "1"))
            if parent_opacity is None or own_opacity is None:
                paint = None
            else:
                effective_opacity = parent_opacity * own_opacity
                paint = {**parent_paint, **own, "opacity": f"{effective_opacity:.12g}"}
        return style, paint

    def _start_line(
        self,
        x: float,
        y: float,
        style: dict[str, str] | None,
        paint: dict[str, str] | None = None,
    ) -> None:
        assert self._text is not None
        lines = self._text["lines"]
        assert isinstance(lines, list)
        rects = self.svgs[-1]["rects"]
        assert isinstance(rects, list)
        anchor = (style or {}).get("text-anchor", "start").strip().casefold()
        lines.append({"x": x, "y": y, "anchor": anchor, "runs": [], "rects": len(rects)})

    def handle_data(self, data: str) -> None:
        if self._text is None or not self._frames:
            return
        lines = self._text["lines"]
        assert isinstance(lines, list)
        if not lines:
            return
        style, paint = self._frames[-1][2], self._frames[-1][3]
        if style is None:
            self._text["static"] = False
            return
        lines[-1]["runs"].append((data, style, is_faint_paint(paint)))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        for index in range(len(self._frames) - 1, -1, -1):
            if self._frames[index][0] == tag:
                del self._frames[index:]
                break
        if tag == "text" and self._text is not None:
            if self._text["static"] and self.svgs:
                svg_lines = self.svgs[-1]["lines"]
                assert isinstance(svg_lines, list)
                svg_lines.extend(self._text["lines"])
            self._text = None


def has_visible_stroke(paint: dict[str, str]) -> bool:
    """True when stroke paint and stroke-width can draw a non-zero stroke."""
    stroke = paint.get("stroke", "none").strip().casefold()
    if stroke in {"", "none", "transparent"}:
        return False
    raw_width = paint.get("stroke-width")
    if raw_width is None:
        return True
    match = STROKE_WIDTH_RE.match(raw_width)
    return True if match is None else float(match.group(1)) > 0.0


def is_faint_paint(paint: dict[str, str] | None) -> bool:
    """True when text paint is unknown, transparent, or too faint to read as foreground."""
    if paint is None:
        return True
    op_alpha = paint_alpha(paint.get("opacity", "1"))
    fill_alpha = paint_alpha(paint.get("fill", "black"))
    fop_alpha = paint_alpha(paint.get("fill-opacity", "1"))
    stroke = paint.get("stroke", "none")
    raw_stroke_alpha = paint_alpha(stroke)
    sop_alpha = paint_alpha(paint.get("stroke-opacity", "1"))
    if op_alpha is None or fop_alpha is None or sop_alpha is None:
        return True
    effective_fill = op_alpha * fop_alpha * (1.0 if fill_alpha is None else fill_alpha)
    stroked = has_visible_stroke(paint)
    effective_stroke = (
        op_alpha * sop_alpha * (1.0 if raw_stroke_alpha is None else raw_stroke_alpha)
        if stroked
        else 0.0
    )
    return max(effective_fill, effective_stroke) < FAINT_ALPHA


def visible_label_spans(
    runs: list[tuple[str, dict[str, str], bool]],
    widths: list[float],
    x: float,
    y: float,
    start: float,
    rect_count: int,
) -> list[tuple[str, float, float, float, float, float, int]]:
    """Return collision spans for visible contiguous text run groups."""
    spans: list[tuple[str, float, float, float, float, float, int]] = []
    group: list[tuple[str, dict[str, str], float, float]] = []

    def flush() -> None:
        if not group:
            return
        raw_text = "".join(r for r, _s, _rs, _re in group)
        if not raw_text.strip():
            group.clear()
            return
        g_start = group[0][2]
        g_end = group[-1][3]
        first_run, first_style, _, _ = group[0]
        last_run, last_style, _, _ = group[-1]
        lead = len(first_run) - len(first_run.lstrip())
        trail = len(last_run) - len(last_run.rstrip())
        if lead:
            g_start += text_run_width(first_run[:lead], first_style) or 0.0
        if trail:
            g_end -= text_run_width(last_run[len(last_run) - trail :], last_style) or 0.0
        g_size = max(font_size_px(s) or 0.0 for _r, s, _rs, _re in group)
        if g_size > 0 and g_end > g_start:
            spans.append((raw_text.strip(), x, y, g_start, g_end, g_size, rect_count))
        group.clear()

    cursor = start
    for (run, run_style, faint), run_width in zip(runs, widths):
        run_end = cursor + run_width
        if faint:
            if run.strip():
                flush()
        elif run:
            group.append((run, run_style, cursor, run_end))
        cursor = run_end
    flush()
    return spans


def rect_area(rect: tuple) -> float:
    return (rect[2] - rect[0]) * (rect[3] - rect[1])


def encloses_node_rect(rect: tuple, rects: list[tuple], papers: set[str | None]) -> bool:
    """True when a rect strictly encloses a padded visible node-sized rect."""
    rx0, ry0, rx1, ry1 = rect[:4]
    return any(
        other is not rect
        and other[0] > rx0
        and other[1] > ry0
        and other[2] < rx1
        and other[3] < ry1
        and (other[2] - other[0]) >= FREE_NODE_MIN_WIDTH
        and (other[3] - other[1]) >= FREE_NODE_MIN_HEIGHT
        and (other[5] or (other[4] is not None and other[4] not in papers))
        for other in rects
    )


def is_faint_dashed_frame(rect: tuple, papers: set[str | None]) -> bool:
    """True when a rect is a stroked, dashed frame with paper, missing, or faint fill."""
    rfill, rstroked, rdashed, fill_alpha = rect[4], rect[5], rect[6], rect[7]
    if not (rstroked and rdashed):
        return False
    return rfill in papers or fill_alpha is None or fill_alpha < FAINT_ALPHA


def is_zone_frame(rect: tuple, rects: list[tuple], papers: set[str | None]) -> bool:
    """True when a faint dashed frame acts as a grouping zone rather than a node card."""
    width, height = rect[2] - rect[0], rect[3] - rect[1]
    return is_faint_dashed_frame(rect, papers) and (
        encloses_node_rect(rect, rects, papers) or (width >= 180.0 and height >= 150.0)
    )


def is_node_rect(rect: tuple, rects: list[tuple], papers: set[str | None]) -> bool:
    """True when a rect draws a solid or dashed node card rather than paper, mask, or zone."""
    rx0, ry0, rx1, ry1, rfill, rstroked, _rdashed, fill_alpha, stroke_alpha = rect
    width, height = rx1 - rx0, ry1 - ry0
    if width < FREE_NODE_MIN_WIDTH or height < FREE_NODE_MIN_HEIGHT:
        return False
    if is_zone_frame(rect, rects, papers) or encloses_node_rect(rect, rects, papers):
        return False
    if rfill not in papers and fill_alpha is not None and fill_alpha >= FAINT_ALPHA:
        return True
    return bool(
        rstroked
        and stroke_alpha is not None
        and stroke_alpha >= FAINT_ALPHA
        and (width >= 60.0 or height >= 40.0)
    )


def text_vertical_bounds(y: float, size: float) -> tuple[float, float]:
    """Estimate a text line's vertical glyph bounds from its baseline and size."""
    return y - 0.85 * size, y + 0.2 * size


def check_free_text_collisions(
    number: int,
    free_labels: list[tuple[str, float, float, float, float, float, int]],
    rects: list[tuple],
    papers: set[str | None],
    errors: list[str],
) -> None:
    """Flag unboxed labels extending into neighbouring nodes or sibling free labels."""
    nodes = [(idx, rect) for idx, rect in enumerate(rects) if is_node_rect(rect, rects, papers)]
    for label, x, y, start, end, size, rect_count in free_labels:
        top, bottom = text_vertical_bounds(y, size)
        tolerance = TEXT_FIT_TOLERANCE_EM * size
        for rect_idx, (rx0, ry0, rx1, ry1, _fill, _stroked, _dashed, _fa, _sa) in nodes:
            # Exempt enclosing rects only when painted before the label so later
            # nodes cannot silently cover an earlier free-standing label.
            if rect_idx < rect_count and rx0 <= x <= rx1 and ry0 <= y <= ry1:
                continue
            overlap = min(end, rx1) - max(start, rx0)
            overlap_y = min(bottom, ry1) - max(top, ry0)
            if overlap > tolerance and overlap_y > tolerance:
                errors.append(
                    f"svg {number}: free-standing text {label!r} at ({x:g}, {y:g}) "
                    f"is about {end - start:.0f}px wide and overlaps node rect "
                    f"({rx0:g}, {ry0:g}, {rx1 - rx0:g}x{ry1 - ry0:g}) by {overlap:.0f}px; "
                    "move, wrap, or shorten the label (budget: 0.60em sans, 0.62em mono per char)"
                )
    for index, (label_a, ax, ay, a_start, a_end, a_size, _arc) in enumerate(free_labels):
        a_top, a_bottom = text_vertical_bounds(ay, a_size)
        for label_b, bx, by, b_start, b_end, b_size, _brc in free_labels[index + 1 :]:
            max_size = max(a_size, b_size)
            overlap = min(a_end, b_end) - max(a_start, b_start)
            b_top, b_bottom = text_vertical_bounds(by, b_size)
            overlap_y = min(a_bottom, b_bottom) - max(a_top, b_top)
            if (
                abs(ay - by) <= LINE_BAND_RATIO * max_size
                and overlap > TEXT_FIT_TOLERANCE_EM * max_size
                and overlap_y > 0
            ):
                errors.append(
                    f"svg {number}: free-standing text {label_a!r} at ({ax:g}, {ay:g}) "
                    f"overlaps {label_b!r} at ({bx:g}, {by:g}) on the same line band by {overlap:.0f}px; "
                    "separate, wrap, or shorten one of the labels "
                    "(budget: 0.60em sans, 0.62em mono per char)"
                )


def check_text_fit(source: str, errors: list[str]) -> None:
    """Flag boxed text overflowing its rect and free-standing text hitting nodes/labels.

    A line's box is the smallest rect painted before it that contains the line's
    anchor point; a rect whose opacity, fill and stroke draw nothing is no box.
    Text with no visible rect behind its anchor is checked against neighbouring
    node rects and sibling free-standing labels on the same line band. Text whose
    size, spacing, layout or position CSS can change is not checked.
    """
    parser = TextFitParser(source)
    parser.feed(source)
    parser.close()
    checkable = [
        svg for svg in parser.svgs
        if isinstance(svg["attrs"], dict) and svg["attrs"].get("aria-hidden", "").casefold() != "true"
    ]
    for number, svg in enumerate(checkable, 1):
        rects, lines, papers = svg["rects"], svg["lines"], svg["papers"]
        assert isinstance(rects, list) and isinstance(lines, list) and isinstance(papers, set)
        zone_ids = {id(rect) for rect in rects if is_zone_frame(rect, rects, papers)}
        free_labels: list[tuple[str, float, float, float, float, float, int]] = []
        for line in lines:
            raw_runs = [(re.sub(r"\s+", " ", run), style, faint) for run, style, faint in line["runs"]]
            text = "".join(run for run, _style, _faint in raw_runs)
            if not text.strip():
                continue
            raw_runs[0] = (raw_runs[0][0].lstrip(), raw_runs[0][1], raw_runs[0][2])
            raw_runs[-1] = (raw_runs[-1][0].rstrip(), raw_runs[-1][1], raw_runs[-1][2])
            widths = [text_run_width(run, style) for run, style, _faint in raw_runs]
            if any(width is None for width in widths):
                continue
            width = sum(widths)
            size = max(font_size_px(style) or 0.0 for _run, style, _faint in raw_runs)
            runs = [(run, style) for run, style, _faint in raw_runs]
            x, y = line["x"], line["y"]
            anchor = line["anchor"]
            start = x - width / 2 if anchor == "middle" else x - width if anchor == "end" else x
            behind = [
                rect for rect in rects[: line["rects"]]
                if rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]
            ]
            # A paper-coloured mask has no visible edge to overflow; text past it shows
            # only where something crosses behind, which is a collision, not a fit problem.
            # Nodes paint such a mask under their tinted body, so it only decides when it
            # is strictly smaller than every visible rect around the anchor.
            visible = [
                rect for rect in behind
                if id(rect) not in zone_ids
                and (rect[5] or (rect[4] is not None and rect[4] not in papers))
            ]
            if not visible:
                free_labels.extend(visible_label_spans(raw_runs, widths, x, y, start, line["rects"]))
                continue
            box = min(visible, key=rect_area)
            if min(rect_area(rect) for rect in behind) < rect_area(box):
                free_labels.extend(visible_label_spans(raw_runs, widths, x, y, start, line["rects"]))
                continue
            if box[4] is None:
                continue
            left, right = box[0], box[2]
            overshoot = max(left - start, start + width - right)
            if overshoot > TEXT_FIT_TOLERANCE_EM * size:
                past_left, past_right = left - start, start + width - right
                side = ("both sides" if min(past_left, past_right) > 0
                        else "the left" if past_left > past_right else "the right")
                # Measure from where the label is anchored, with 8px clear of each edge it grows toward.
                pad = 8.0
                if anchor == "middle":
                    room = 2 * (min(x - left, right - x) - pad)
                    needed = grid_up(width + 2 * pad)
                    centered = abs((left + right) / 2 - x) <= 1
                    keep = "" if centered else f" centered on x={x:g}"
                elif anchor == "end":
                    room = x - left - pad
                    needed = grid_up(right - x + width + pad)
                    keep = ", keeping its right edge"
                else:
                    room = right - x - pad
                    needed = grid_up(x - left + width + pad)
                    keep = ", keeping its left edge"
                label = text.strip()
                # Count characters by their own budgeted widths, so a CJK run is not averaged with Latin.
                fits, used = 0, 0.0
                for run, run_style in runs:
                    for char in run:
                        used += text_run_width(char, run_style) or 0.0
                        if used > room:
                            break
                        fits += 1
                    else:
                        continue
                    break
                shorten = f", or cut the label to {fits} characters" if fits > 0 else ""
                errors.append(
                    f"svg {number}: text {label!r} at ({x:g}, {y:g}) is about {width:.0f}px wide "
                    f"and overflows its {right - left:g}px box by {overshoot:.0f}px on {side}; "
                    f"widen the box to {needed:g}px{keep}{shorten} "
                    "(budget: 0.60em sans, 0.62em mono per char)"
                )
        check_free_text_collisions(number, free_labels, rects, papers, errors)


def check_scripts(parser: DiagramParser, errors: list[str]) -> None:
    if not parser.scripts:
        return
    if len(parser.scripts) > 1:
        errors.append(f"at most one script is allowed; found {len(parser.scripts)}")
    for number, script in enumerate(parser.scripts, 1):
        attrs = script["attrs"]
        attr_names = script["attr_names"]
        body = script["body"]
        assert isinstance(attrs, dict) and isinstance(attr_names, list) and isinstance(body, list)
        if not script["closed"]:
            errors.append(f"script {number} must have a closing script tag")
        if len(attr_names) != 1 or attr_names[0] not in CONTROLLER_TEMPLATES or attrs[attr_names[0]] != "":
            errors.append(
                f"script {number} must carry only the canonical data-diagram-controls attribute "
                "or data-diagram-explore attribute"
            )
            continue
        template = CONTROLLER_TEMPLATES[attr_names[0]]
        try:
            if normalized_controller("".join(body)) != canonical_controller(template):
                errors.append(f"script {number} must exactly match the controller in {template.name}")
        except RuntimeError as exc:
            errors.append(str(exc))


def check_exploration(parser: DiagramParser, errors: list[str]) -> None:
    if parser.explore_roots != 1:
        errors.append(f"expected exactly one data-explore-root; found {parser.explore_roots}")
    if parser.explore_svgs != 1:
        errors.append(f"expected one diagram SVG inside data-explore-root; found {parser.explore_svgs}")
    if not any("data-diagram-explore" in script["attrs"] for script in parser.scripts):
        errors.append("data-explore-root needs the canonical data-diagram-explore controller")
    if parser.roots:
        errors.append("exploration and motion cannot share the same document")
    ids = Counter(parser.explore_nodes)
    if not ids:
        errors.append("exploration needs at least one SVG group with data-node")
    for node, count in ids.items():
        if not node.strip() or node != node.strip():
            errors.append(f"invalid data-node ID: {node!r}")
        if count > 1:
            errors.append(f"duplicate data-node ID: {node!r}")
    details = Counter(detail["node"] for detail in parser.explore_details)
    for node in sorted(ids.keys() | details.keys()):
        if node not in ids:
            errors.append(f"data-detail references unknown node: {node!r}")
        if details[node] != 1:
            errors.append(f"expected one data-detail description per node: {node!r}")
    for detail in parser.explore_details:
        if not detail["text"].strip():
            errors.append(f"data-detail needs a readable description: {detail['node']!r}")
    if len(parser.explore_statuses) != 1:
        errors.append("exploration needs exactly one data-status element inside data-explore-root")
    for status in parser.explore_statuses:
        if status.get("role") != "status":
            errors.append('data-status needs role="status"')
        for attribute in ("data-overview", "data-none"):
            if not status.get(attribute, "").strip():
                errors.append(f"data-status needs nonempty {attribute}")
        if "data-explore-ui" not in status:
            errors.append("data-status needs data-explore-ui")
    if not parser.explore_edges:
        errors.append("exploration needs at least one SVG edge group with data-from, data-to and data-kind")
    kinds = {edge["data-kind"] for edge in parser.explore_edges if edge.get("data-kind")}
    filters = Counter(parser.explore_filters)
    for kind in sorted(kinds | filters.keys()):
        if kind not in kinds or filters[kind] != 1:
            errors.append(f"expected one filter per connection type: {kind!r}")
    for number, edge in enumerate(parser.explore_edges, 1):
        for key in ("data-from", "data-to"):
            endpoint = edge.get(key, "")
            if not endpoint or endpoint not in ids:
                errors.append(f"exploration edge {number} has unknown {key} node {endpoint!r}")
        if not edge.get("data-kind", "").strip():
            errors.append(f"exploration edge {number} needs data-kind")


def check_motion(parser: DiagramParser, source: str, errors: list[str]) -> None:
    has_motion_markup = bool(parser.roots or parser.items or parser.scripts)
    if not has_motion_markup:
        return
    if len(parser.roots) != 1:
        errors.append(f"expected exactly one data-motion-root; found {len(parser.roots)}")
        return
    root = parser.roots[0]
    mode = root.get("data-motion-mode", "")
    if mode not in MODES:
        errors.append(f"data-motion-mode must be one of {sorted(MODES)}; got {mode!r}")
    raw_count = root.get("data-step-count", "")
    if not ASCII_DECIMAL_RE.fullmatch(raw_count):
        count = -1
        errors.append("data-step-count must be an ASCII decimal integer")
    else:
        count = int(raw_count)
    minimum_count = 0 if mode == "none" else 1
    if count < minimum_count or count > 8:
        errors.append(f"semantic step count must be {minimum_count}..8; got {count}")

    if len(parser.items) > 12:
        errors.append(f"motion item budget is 12; found {len(parser.items)}")
    semantic_steps: list[int] = []
    for index, item in enumerate(parser.items, 1):
        raw_step = item.get("data-step", "")
        if not ASCII_DECIMAL_RE.fullmatch(raw_step):
            errors.append(f"motion item {index} has a non-ASCII-decimal data-step")
            continue
        step = int(raw_step)
        decorative = "data-motion-decorative" in item
        if not decorative:
            semantic_steps.append(step)
            if not item.get("aria-label", "").strip():
                errors.append(f"semantic motion item {index} needs a non-color aria-label")
        elif item.get("aria-hidden") != "true" or item.get("focusable") != "false":
            errors.append(f"decorative motion item {index} needs aria-hidden=true and focusable=false")
        inline = item.get("style", "").replace(" ", "").lower()
        if any(token in inline for token in ("display:none", "visibility:hidden", "opacity:0")):
            errors.append(f"motion item {index} is hidden in source; the fallback must be visible")

    expected = set(range(1, count + 1)) if count > 0 else set()
    if set(semantic_steps) != expected:
        errors.append(f"semantic steps must be contiguous 1..{count}; found {sorted(set(semantic_steps))}")
    crowded = {step: n for step, n in Counter(semantic_steps).items() if n > 2}
    if crowded:
        errors.append(f"no more than two semantic items may share a step; found {crowded}")

    if mode in {"none", "loop"} and parser.scripts:
        errors.append(f"{mode} mode must be script-free")
    if mode in {"none", "loop"} and (parser.controls or parser.actions or parser.statuses):
        errors.append(f"{mode} mode must not expose playback controls or live status")
    controlled = mode == "step" or (mode == "reveal" and bool(parser.scripts))
    if controlled:
        if parser.controls != 1:
            errors.append(f"controlled mode needs one in-root control group; found {parser.controls}")
        missing = ACTIONS - parser.actions
        if missing:
            errors.append(f"controlled mode is missing actions: {', '.join(sorted(missing))}")
        if not parser.statuses:
            errors.append("controlled mode needs data-motion-status")
        else:
            status = parser.statuses[0]
            if (
                status.get("role") != "status"
                or status.get("aria-live") != "polite"
                or status.get("aria-atomic") != "true"
            ):
                errors.append("motion status needs role=status, aria-live=polite, aria-atomic=true")
            if parser.statuses_in_controls:
                errors.append("motion status must sit outside data-motion-controls")
        if not parser.scripts:
            errors.append("controlled mode needs the scoped control script")

    style_source = "".join(parser.styles)
    if parser.scripts:
        if re.search(r"prefers-reduced-motion\s*:\s*reduce", style_source, re.IGNORECASE) is None:
            errors.append("missing reduced-motion CSS fallback (prefers-reduced-motion)")
        if re.search(r"@media\s+print\b", style_source, re.IGNORECASE) is None:
            errors.append("missing print CSS fallback (@media print)")
        if "<noscript" not in source.casefold():
            errors.append("motion file needs a <noscript> explanation of the complete static frame")


def verify(path: Path, offline: bool = False) -> list[str]:
    source = path.read_text(encoding="utf-8")
    parser = parsed_document(source)
    errors: list[str] = []
    errors.extend(parser.unsafe)
    check_document_completeness(source, errors)
    check_css_references(parser, errors)
    for tag, rel, value in parser.references:
        finding = reference_error(tag, rel, value)
        if finding:
            errors.append(finding)
        elif offline and is_approved_google_fonts_stylesheet(value.strip()):
            errors.append(
                "offline: file loads Google Fonts; remove the font <link> to use system fonts"
            )
    check_svgs(parser, errors)
    check_viewbox(source, errors)
    check_text_fit(source, errors)
    check_scripts(parser, errors)
    if parser.explore_roots or any("data-diagram-explore" in script["attrs"] for script in parser.scripts):
        check_exploration(parser, errors)
    else:
        check_motion(parser, source, errors)
    if parser.problem_contract:
        verifier_path = Path(__file__).with_name("verify_problem_investigation.py")
        spec = importlib.util.spec_from_file_location(
            "diagram_design_verify_problem_investigation", verifier_path
        )
        if spec is None or spec.loader is None:
            errors.append("problem-investigation verifier could not be loaded")
        else:
            verifier = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = verifier
            spec.loader.exec_module(verifier)
            errors.extend(verifier.verify(source, source_name=str(path)))
    return errors


def _configure_stdout_errors() -> None:
    """Escape path and label text a legacy Windows codepage cannot encode (#634).

    Same as ``verify_geometry.py``: keeps the console's own encoding and only
    swaps the ``strict`` handler for ``backslashreplace``.
    """
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(errors="backslashreplace")


def main() -> int:
    _configure_stdout_errors()
    argument_parser = argparse.ArgumentParser(description=__doc__)
    argument_parser.add_argument("files", nargs="+", type=Path)
    argument_parser.add_argument(
        "--offline",
        action="store_true",
        help="also fail on the Google Fonts link, for system-font output that makes no network requests",
    )
    args = argument_parser.parse_args()
    failed = False
    for path in args.files:
        try:
            errors = verify(path, offline=args.offline)
        except (OSError, UnicodeError) as exc:
            errors = [str(exc)]
        if errors:
            failed = True
            print(f"FAIL {path}")
            for error in errors:
                print(f"  - {error}")
        else:
            print(f"OK {path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
