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
the style-guide width budget, and — when motion markup is present — the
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
CSS_URL_RE = re.compile(r"url\(\s*([^)]+?)\s*\)", re.IGNORECASE)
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
VIEWBOX_TOLERANCE = 2.0
# A non-finite length (1e400 parses to inf) has no sensible repair distance; the
# message says this instead of printing an unbounded number.
VIEWBOX_MESSAGE_CAP = 4096.0
# Geist's real advance widths in 1/1000 em for U+0020..U+007E, read from the
# Google Fonts woff2's `hmtx` table and instanced at wght=600 (the heaviest style
# style-guide.md uses, so 400 and 500 are never under-measured). Three digits per
# character, space first. A flat per-character budget cannot replace this: the
# face runs from 0.195em (`'`) to 0.991em (`W`), so one constant either accuses
# labels that draw inside their box or passes labels that overflow it.
GEIST_ASCII_ADVANCES = (
    "2362433765526568186771953063064245662254182255086834276426376436566155386446183063065485"
    "4854858194470969572470861560072671929061767258690274876366475768966858469970999166061357"
    "7375485375450560268580621580621591429620601269308628297892601603621621409553427597584839"
    "628570567401284401523"
)
# Letters outside ASCII whose advance the NFD base letter does not already give
# exactly: Latin-1/Ext-A accents that keep a different width, the Vietnamese
# ă đ ơ ư group (its own glyphs, so NFD cannot reach them), Cyrillic, and the
# punctuation the guides use. Same unit and source as above.
GEIST_LETTER_ADVANCES = {
    0x00A0: 236, 0x00A1: 243, 0x00A2: 580, 0x00A3: 635,
    0x00A4: 630, 0x00A5: 613, 0x00A6: 284, 0x00A7: 587,
    0x00A8: 404, 0x00A9: 824, 0x00AA: 422, 0x00AB: 607,
    0x00AC: 508, 0x00AE: 644, 0x00AF: 367, 0x00B0: 420,
    0x00B1: 546, 0x00B2: 364, 0x00B3: 357, 0x00B4: 268,
    0x00B5: 597, 0x00B6: 640, 0x00B7: 225, 0x00B8: 325,
    0x00B9: 268, 0x00BA: 437, 0x00BB: 616, 0x00BC: 770,
    0x00BD: 830, 0x00BE: 827, 0x00BF: 581, 0x00C5: 713,
    0x00C6: 1019, 0x00D0: 708, 0x00D7: 528, 0x00D8: 763,
    0x00DE: 634, 0x00DF: 633, 0x00E6: 945, 0x00F0: 603,
    0x00F7: 556, 0x00F8: 603, 0x00FE: 614, 0x0102: 709,
    0x0103: 580, 0x0110: 708, 0x0111: 621, 0x0131: 269,
    0x0152: 1109, 0x0153: 984, 0x01A0: 763, 0x01A1: 603,
    0x01AF: 699, 0x01B0: 605, 0x02BC: 230, 0x02C6: 394,
    0x02DA: 277, 0x02DC: 412, 0x0400: 615, 0x0401: 615,
    0x0402: 830, 0x0403: 551, 0x0404: 736, 0x0405: 668,
    0x0406: 290, 0x0407: 290, 0x0408: 617, 0x0409: 1128,
    0x040A: 1103, 0x040B: 833, 0x040C: 669, 0x040D: 745,
    0x040E: 665, 0x040F: 719, 0x0410: 709, 0x0411: 672,
    0x0412: 695, 0x0413: 551, 0x0414: 808, 0x0415: 615,
    0x0416: 974, 0x0417: 643, 0x0418: 748, 0x0419: 748,
    0x041A: 669, 0x041B: 737, 0x041C: 902, 0x041D: 719,
    0x041E: 763, 0x041F: 719, 0x0420: 664, 0x0421: 724,
    0x0422: 603, 0x0423: 665, 0x0424: 884, 0x0425: 660,
    0x0426: 773, 0x0427: 706, 0x0428: 980, 0x0429: 1033,
    0x042A: 800, 0x042B: 900, 0x042C: 674, 0x042D: 736,
    0x042E: 988, 0x042F: 681, 0x0430: 580, 0x0431: 597,
    0x0432: 609,
    0x0433: 468, 0x0434: 648, 0x0435: 591, 0x0436: 947,
    0x0437: 545, 0x0438: 596, 0x0439: 596, 0x043A: 624,
    0x043B: 634, 0x043C: 724, 0x043D: 602, 0x043E: 603,
    0x043F: 602, 0x0440: 621, 0x0441: 580, 0x0442: 570,
    0x0443: 570, 0x0444: 800, 0x0445: 628, 0x0446: 634,
    0x0447: 620, 0x0448: 854, 0x0449: 886, 0x044A: 630,
    0x044B: 772, 0x044C: 562, 0x044D: 590, 0x044E: 835,
    0x044F: 607, 0x0450: 591, 0x0451: 591, 0x0452: 601,
    0x0453: 468, 0x0454: 590, 0x0455: 553, 0x0456: 269,
    0x0457: 269, 0x0458: 308, 0x0459: 928, 0x045A: 896,
    0x045B: 601, 0x045C: 624, 0x045D: 596, 0x045E: 570,
    0x045F: 602, 0x0490: 551, 0x0491: 468, 0x04B0: 613,
    0x04B1: 590, 0x2013: 594, 0x2014: 910, 0x2018: 232,
    0x2019: 232, 0x201A: 225, 0x201C: 431, 0x201D: 431,
    0x201E: 423, 0x2022: 345, 0x2026: 654, 0x2032: 240,
    0x2033: 401, 0x2039: 364, 0x203A: 364, 0x2044: 166,
    0x20AC: 752, 0x2116: 1164, 0x2122: 904, 0x2191: 708,
    0x2193: 708, 0x2212: 536,
}
# Geist Mono is monospaced: every glyph advances exactly 0.6em at every weight.
MONO_ADVANCE = 0.60
WIDE_ADVANCE = 1.0
# ponytail: a script the tables do not carry (Greek, Arabic, Hebrew, Thai, Indic)
# is billed at the p95 of the Latin faces the skill ships, so an unknown glyph errs
# wide instead of hiding an overflow. Ceiling: a label in one of those scripts is
# measured roughly, not exactly. Upgrade by adding its block to
# GEIST_LETTER_ADVANCES from the same woff2 `hmtx` read.
UNKNOWN_ADVANCE = 0.66
TEXT_FIT_PROPERTIES = ("font-size", "font-family", "text-anchor", "letter-spacing")
# Weight and style move real glyph widths, but the budget already averages over them.
TEXT_FIT_IGNORED = {"font-weight", "font-style"}
PAINT_PROPERTIES = frozenset({"fill", "stroke", "stroke-width", "fill-opacity", "stroke-opacity", "opacity"})
# Bidi, vertical and preserved-space text lays out in ways the left-to-right budget can't place.
TEXT_LAYOUT_PROPERTIES = ("direction", "unicode-bidi", "writing-mode", "white-space", "xml:space")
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
CSS_RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}")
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
        self._in_style = False
        self._element_stack: list[str] = []
        self._motion_root_depth: int | None = None
        self._controls_depth: int | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        normalized_attrs = [(key.casefold(), value or "") for key, value in attrs]
        data: dict[str, str] = {}
        for key, value in normalized_attrs:
            data.setdefault(key, value)
        if data.get("id"):
            self.ids[data["id"]] += 1
        if tag in {"base", "embed", "object", "iframe"}:
            self.unsafe.append(f"<{tag}> is not allowed in a diagram file")
        for key, value in normalized_attrs:
            if key.startswith("on"):
                self.unsafe.append(f"executable attribute {key} on <{tag}>")
            if key == "srcdoc":
                self.unsafe.append(f"srcdoc attribute on <{tag}>")
            if key in REFERENCE_ATTRS:
                self.references.append((tag, data.get("rel", ""), value))
            if key in CSS_REFERENCE_ATTRS:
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
        if tag == "style":
            self._in_style = True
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
        if tag == "script" and self._current_script is not None:
            self._current_script["closed"] = True
            self._current_script = None
        if tag == "style":
            self._in_style = False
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
        if self._in_style:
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
        # <text> ink is measured by TextFitParser, which resolves inherited style
        # and per-line <tspan> positions. A second, simpler collector here drifted
        # from it: it read only inline styles and joined sibling tspans into one run.
        if tag == "text":
            return
        x, y = svg_length(data, "x"), svg_length(data, "y")
        label = " ".join(
            [f"<{tag}"]
            + [f'{name}="{data[name]}"' for name in GEOMETRY_ATTRS.get(tag, ()) if name in data]
        ) + ">"
        for px, py in painted_points(tag, data):
            self.svgs[-1].points.append((px + offset[0], py + offset[1], label))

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
    if not stripped or stripped.startswith("#"):
        return None
    if lowered.startswith("javascript:") or lowered.startswith("data:text/html"):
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
    for match in CSS_URL_RE.finditer(source):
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
    # A duplicate id breaks every reference to it, and <use> is how a diagram
    # reuses a shape: the second definition silently wins and the first marker
    # or symbol draws with the wrong geometry. Naming IDs are checked below with
    # their own message; this catches the rest once, per document.
    duplicated = sorted(name for name, count in parser.ids.items() if count > 1)
    for name in duplicated:
        errors.append(
            f"duplicate id {name!r} appears {parser.ids[name]} times;"
            " make each id unique, since a reference resolves only to the last one"
        )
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
    # Text ink comes from TextFitParser, which resolves inherited style, stylesheet
    # overrides and per-line <tspan> positions. Measuring it here from inline
    # attributes alone read the wrong anchor and merged stacked lines.
    lines_per_svg = text_lines(source)
    for number, svg in enumerate(checkable, 1):
        box = [float(value) for value in SVG_NUMBER_RE.findall(svg.attrs.get("viewbox", ""))]
        if len(box) != 4 or box[2] <= 0 or box[3] <= 0:
            continue
        left, top, width, height = box
        numbers = (left, top, width, height)
        worst: dict[str, tuple[float, str]] = {}
        # A text line's ink edges, not just its anchor: a word that starts inside the
        # viewBox and runs past its right edge is clipped just the same. The anchor
        # is checked even when the width cannot be read, so a label whose size comes
        # from a stylesheet still fails when it sits outside the canvas.
        text_points: list[tuple[float, float, str]] = []
        for line in lines_per_svg[number - 1] if number <= len(lines_per_svg) else []:
            label = f"text {' '.join(''.join(str(r) for r, *_rest in line['runs']).split()[:6])[:40]!r}"
            metrics = line_metrics(line)
            painted = any(str(run).strip() and ink for run, _style, _dx, ink in line["runs"])
            if line.get("anchor_only"):
                if painted:
                    text_points.append((line["x"], line["y"], label))
                    text_points.append((line["x"] + leading_dx(line), line["y"], label))
                continue
            if metrics is None:
                if painted:
                    text_points.append((line["x"], line["y"], label))
                    text_points.append((line["x"] + leading_dx(line), line["y"], label))
                continue
            _text, _line_width, start, x, y, _anchor, _runs = metrics
            spans = run_ink_spans(line, start)
            if not spans:
                continue
            text_points.append((x, y, label))
            for span_start, span_end in spans:
                text_points.append((span_start, y, label))
                text_points.append((span_end, y, label))
        for x, y, label in svg.points + text_points:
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
    if not math.isfinite(value):
        # An infinitely wide or tall element has no fix to suggest; name a cap
        # rather than crash the whole run on one malformed attribute.
        return VIEWBOX_MESSAGE_CAP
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


def zero_alpha(value: str) -> bool | None:
    """True for an opacity or colour that paints nothing; None when it can't be read."""
    value = value.strip().casefold()
    if value in {"none", "transparent"}:
        return True
    number = re.fullmatch(rf"({SVG_NUMBER})(%?)", value)
    if number:
        return float(number.group(1)) <= 0
    if re.fullmatch(r"#[0-9a-f]{4}|#[0-9a-f]{8}", value):
        return int(value[4] if len(value) == 5 else value[7:], 16) == 0
    function = re.fullmatch(r"(?:rgba?|hsla?)\((.*)\)", value)
    if function:
        parts = [part for part in re.split(r"[\s,/]+", function.group(1).strip()) if part]
        return zero_alpha(parts[3]) if len(parts) == 4 else False
    return False if value.startswith("#") or value.isalpha() else None


def text_advance(text: str, mono: bool) -> float:
    """Text advance in em from Geist's own metrics, not a per-character average.

    Geist Mono is monospaced, so every glyph costs 0.6em. Geist sans is not: its
    advance is read per character, and an accented Latin letter costs whatever its
    NFD base carries (Vietnamese `ê` keeps `e`'s 0.591em, `ắ` keeps `ă`'s 0.580em),
    while Cyrillic `Ш` costs 0.980em. Letters that are glyphs of their own (`đ ơ ư`,
    the Cyrillic and Latin-Extended blocks) come from the table directly; only a
    letter that is in neither falls to UNKNOWN_ADVANCE.
    """

    advance = 0.0
    for char in text:
        # Skip combining marks before checking East Asian width: U+3099 and U+309A
        # (Japanese combining voicing marks) are both `Mn` and `W`, so checking
        # width first billed `カ\u3099` at 2em instead of 1em.
        if unicodedata.category(char) in {"Mn", "Me"}:
            continue
        # Decide width before decomposing. NFD splits a Hangul syllable into its
        # jamo, and only the leading consonant is East Asian Wide, so a decomposed
        # `한` billed one wide plus two narrow pieces — 2.32em instead of 1em.
        if unicodedata.east_asian_width(char) in {"W", "F"}:
            advance += WIDE_ADVANCE
            continue
        if mono:
            advance += MONO_ADVANCE
            continue
        # Look up precomposed entries before NFD decomposition so table widths for
        # letters like `Å`, `Ă`/`ă`, `Ơ`/`ơ`, `Ư`/`ư`, `Ё`, `Й` are not bypassed.
        code = ord(char)
        if 0x20 <= code <= 0x7E:
            advance += int(GEIST_ASCII_ADVANCES[(code - 0x20) * 3 : (code - 0x20) * 3 + 3]) / 1000
            continue
        if code in GEIST_LETTER_ADVANCES:
            advance += GEIST_LETTER_ADVANCES[code] / 1000
            continue
        for glyph in unicodedata.normalize("NFD", char):
            if unicodedata.category(glyph) in {"Mn", "Me"}:
                continue
            if unicodedata.east_asian_width(glyph) in {"W", "F"}:
                advance += WIDE_ADVANCE
            else:
                advance += sans_advance(glyph)
    return advance


def sans_advance(char: str) -> float:
    """Advance of one Geist sans glyph in em; 0 for a mark that draws nothing."""
    code = ord(char)
    if 0x20 <= code <= 0x7E:
        return int(GEIST_ASCII_ADVANCES[(code - 0x20) * 3 : (code - 0x20) * 3 + 3]) / 1000
    if code in GEIST_LETTER_ADVANCES:
        return GEIST_LETTER_ADVANCES[code] / 1000
    return UNKNOWN_ADVANCE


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
            if paint is not None:
                fill = paint.get("fill", "black")
                stroke = paint.get("stroke", "none")
                stroked = stroke not in {"none", "transparent"} and paint.get("stroke-width") != "0"
                faded = [
                    zero_alpha(value) for value in (
                        paint["opacity"], fill, paint.get("fill-opacity", "1"),
                        stroke, paint.get("stroke-opacity", "1"),
                    )
                ]
                if None in faded:
                    fill, stroked = None, False
                else:
                    if faded[0] or faded[1] or faded[2]:
                        fill = "none"
                    stroked = stroked and not (faded[0] or faded[3] or faded[4])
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
                    (x0 + offset[0], y0 + offset[1], x1 + offset[0], y1 + offset[1], fill, stroked)
                )
        elif tag == "text" and self._text is None:
            x, y = svg_length(data, "x"), svg_length(data, "y")
            dx = svg_length(data, "dx", 0.0) if "dx" in data else 0.0
            dy = svg_length(data, "dy", 0.0) if "dy" in data else 0.0
            placed = x is not None and y is not None and dx is not None and dy is not None
            self._text = {
                "anchor_known": placed,
                "ink_known": placed and not any(
                    name in data for name in ("rotate", "textlength")
                ),
                "pending_dx": 0.0,
                "lines": [],
            }
            if placed:
                self._start_line(
                    x + dx + offset[0],
                    y + dy + offset[1],
                    style,
                    fit_exempt=not placed or "dx" in data or "dy" in data
                    or any(name in data for name in ("rotate", "textlength")),
                )
        elif tag == "tspan" and self._text is not None:
            if "rotate" in data or "textlength" in data:
                self._text["ink_known"] = False
            lines = self._text["lines"]
            assert isinstance(lines, list)
            shifted_x = svg_length(data, "dx", 0.0) if "dx" in data else 0.0
            if shifted_x is None:
                self._text["anchor_known"] = False
                self._text["ink_known"] = False
                return
            x = svg_length(data, "x")
            if "x" in data:
                if x is None:
                    self._text["anchor_known"] = False
                    self._text["ink_known"] = False
                    return
                dy = svg_length(data, "dy", 0.0)
                y = svg_length(data, "y")
                previous_y = lines[-1]["y"] if lines else 0.0
                line_y = (y + offset[1]) if y is not None else previous_y + (dy or 0.0)
                self._start_line(
                    x + shifted_x + offset[0], line_y, style, fit_exempt=dy is None
                )
            else:
                if "y" in data or "dy" in data:
                    if svg_length(data, "dy", 0.0) is None:
                        self._text["anchor_known"] = False
                        self._text["ink_known"] = False
                self._text["pending_dx"] = self._text.get("pending_dx", 0.0) + shifted_x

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
            hidden = parent_paint.get("opacity") == "0" or zero_alpha(own.get("opacity", "1"))
            paint = {**parent_paint, **own, "opacity": "0" if hidden else "1"}
            if data.get("display", "").strip().casefold() == "none" or parent_paint.get("display"):
                paint["display"] = "none"
            if hidden is None:
                paint = None
        return style, paint

    def _start_line(
        self, x: float, y: float, style: dict[str, str] | None, fit_exempt: bool
    ) -> None:
        assert self._text is not None
        lines = self._text["lines"]
        assert isinstance(lines, list)
        rects = self.svgs[-1]["rects"]
        assert isinstance(rects, list)
        anchor = (style or {}).get("text-anchor", "start").strip().casefold()
        lines.append(
            {
                "x": x,
                "y": y,
                "anchor": anchor,
                "runs": [],
                "rects": len(rects),
                "fit_exempt": fit_exempt,
            }
        )

    def handle_data(self, data: str) -> None:
        if self._text is None or not self._frames:
            return
        lines = self._text["lines"]
        assert isinstance(lines, list)
        if not lines:
            return
        paint = self._frames[-1][3]
        if paint is not None and paint.get("display"):
            return
        style = self._frames[-1][2]
        invisible = paint is not None and zero_alpha(paint.get("opacity", "1")) is True
        shifted = self._text.get("pending_dx") or 0.0
        self._text["pending_dx"] = 0.0
        lines[-1]["runs"].append((data, style, shifted, not invisible))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        for index in range(len(self._frames) - 1, -1, -1):
            if self._frames[index][0] == tag:
                del self._frames[index:]
                break
        if tag == "text" and self._text is not None:
            if self.svgs:
                svg_lines = self.svgs[-1]["lines"]
                assert isinstance(svg_lines, list)
                text_lines_ = self._text["lines"]
                assert isinstance(text_lines_, list)
                if self._text["anchor_known"]:
                    ink_known = self._text["ink_known"]
                    for line in text_lines_:
                        line["anchor_only"] = not ink_known
                        line["fit_exempt"] = line["fit_exempt"] or not ink_known
                svg_lines.extend(text_lines_)
            self._text = None


def rect_area(rect: tuple) -> float:
    return (rect[2] - rect[0]) * (rect[3] - rect[1])


def line_metrics(
    line: dict,
) -> tuple[str, float, float, float, float, str, list[tuple[str, dict[str, str]]]] | None:
    """A text line's measured width and ink edges, or None when it cannot be read.

    One definition for both checks, so the fit check and the viewBox check cannot
    disagree about how wide a line is or where it is anchored. A line is measured
    as its own run of runs: joining sibling `<tspan>` elements that each carry
    their own `x`/`dy` would stack two lines side by side and invent an overflow.
    """
    if any(style is None for _run, style, _dx, _ink in line["runs"]):
        return None
    runs = [(re.sub(r"\s+", " ", run), style) for run, style, _dx, _ink in line["runs"]]
    text = "".join(run for run, _style in runs)
    if not text.strip():
        return None
    runs[0] = (runs[0][0].lstrip(), runs[0][1])
    runs[-1] = (runs[-1][0].rstrip(), runs[-1][1])
    widths = [text_run_width(run, style) for run, style in runs]
    if any(width is None for width in widths):
        return None
    width = sum(widths)
    x, y = line["x"], line["y"]
    anchor = line["anchor"]
    start = x - width / 2 if anchor == "middle" else x - width if anchor == "end" else x
    return text, width, start, x, y, anchor, runs


def leading_dx(line: dict) -> float:
    offset = 0.0
    for run, _style, dx, ink in line["runs"]:
        offset += dx
        if ink and run.strip():
            break
    return offset


def run_ink_spans(line: dict, start: float) -> list[tuple[float, float]]:
    spans: list[tuple[float, float]] = []
    cursor = start
    runs = [(re.sub(r"\s+", " ", run), style) for run, style, _dx, _ink in line["runs"]]
    if not runs:
        return spans
    runs[0] = (runs[0][0].lstrip(), runs[0][1])
    runs[-1] = (runs[-1][0].rstrip(), runs[-1][1])
    for index, (run, style, dx, ink) in enumerate(line["runs"]):
        trimmed, run_style = runs[index]
        if style is None:
            continue
        run_width = text_run_width(trimmed, run_style) or 0.0
        cursor += dx
        if ink and trimmed.strip():
            spans.append((cursor, cursor + run_width))
        cursor += run_width
    return spans


def text_lines(source: str) -> list[list[dict]]:
    """Lines per checkable SVG, in document order, for the viewBox check."""
    parser = TextFitParser(source)
    parser.feed(source)
    parser.close()
    return [
        svg["lines"] for svg in parser.svgs
        if isinstance(svg["attrs"], dict)
        and svg["attrs"].get("aria-hidden", "").casefold() != "true"
    ]


def check_text_fit(source: str, errors: list[str]) -> None:
    """Flag text whose budgeted width runs past the rect it sits in.

    A line's box is the smallest rect painted before it that contains the line's
    anchor point; a rect whose opacity, fill and stroke draw nothing is no box.
    Text with no such rect (a free label, a caption), text on a paper-coloured
    mask, bidi, vertical or space-preserving text, and text whose size, spacing,
    layout or position CSS can change are not checked.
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
        for line in lines:
            if line.get("anchor_only") or line.get("fit_exempt"):
                continue
            metrics = line_metrics(line)
            if metrics is None:
                continue
            text, width, start, x, y, anchor, runs = metrics
            size = max(font_size_px(style) or 0.0 for _run, style in runs)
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
                if rect[5] or (rect[4] is not None and rect[4] not in papers)
            ]
            if not visible:
                continue
            box = min(visible, key=rect_area)
            if min(rect_area(rect) for rect in behind) < rect_area(box) or box[4] is None:
                continue
            left, right = box[0], box[2]
            spans = run_ink_spans(line, start)
            if not spans:
                continue
            ink_start = min(span[0] for span in spans)
            ink_end = max(span[1] for span in spans)
            overshoot = max(left - ink_start, ink_end - right)
            if overshoot > TEXT_FIT_TOLERANCE_EM * size:
                past_left, past_right = left - ink_start, ink_end - right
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
                    "(widths from Geist's own metrics)"
                )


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


def main() -> int:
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
