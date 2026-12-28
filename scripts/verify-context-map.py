#!/usr/bin/env python3
"""Verify the Context map pattern contract (semantic pattern 12).

Checks a context map SVG (data-diagram-type="context-map") against the
data-cm-* contract in references/semantic-patterns.md section 12:

- unique context and relationship IDs, and relationship ends that resolve;
- Context Mapper (CML) semantic rules 1 to 6 as errors and rule 7 (an ACL in a
  customer-supplier relationship) as a warning;
- every chip at the end of its own context, on its own connector, printing
  exactly the declared side and roles; one centered chip on a symmetric one;
- a legend that explains every chip token in use;
- at most one accented context, and only the core domain;
- the tier printed in every context, upstream above or left of downstream,
  orthogonal connectors, no arrowheads, no undeclared line touching a
  context, no Separate Ways line, and the complexity budget;
- nothing hidden, faded, unpainted, shrunk, covered, moved or clipped by
  attributes, inline styles or stylesheet rules (the stylesheet scan is
  shared with verify-procedure-chart), and only the static SVG elements the
  pattern draws;
- no data-cm-* attribute outside a context map.

Geometry is read from raw attributes. This verifies authored declarations, not
whether they describe a real system.

Usage: python3 scripts/verify-context-map.py [--all | FILE ...]
No arguments and --all check every shipped asset: context maps in full, all
other pages for stray data-cm-* attributes.
Exit: 0 clean (warnings allowed), 1 contract findings, 2 unreadable input.
"""

from __future__ import annotations

import argparse
import importlib.util
import math
import re
import sys
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

from html_comments import COMMENT_RE, TokenizerComments
from verify_static_svg_visibility import (
    MIN_FONT_SIZE,
    STATIC_ONLY,
    ancestry,
    declarations,
    local,
    normalize,
    overlaps,
    paint_visible,
    properties,
)

_SPEC = importlib.util.spec_from_file_location("verify_procedure_chart", Path(__file__).with_name("verify-procedure-chart.py"))
procedure = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = procedure
_SPEC.loader.exec_module(procedure)
check_stylesheets = procedure.check_stylesheets
path_commands = procedure.path_commands
path_vertices = procedure.path_vertices
text_of = procedure.text_of

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "skills/diagram-design/assets"
DIAGRAM_TYPE = "context-map"
SVG_RE = re.compile(r"<svg\b.*?</svg\s*>", re.DOTALL | re.IGNORECASE)
MAP_SVG_RE = re.compile(
    r"""^<svg\b(?:[^>"']|"[^"]*"|'[^']*')*?\sdata-diagram-type\s*=\s*(["'])context-map\1""",
    re.IGNORECASE,
)
ID_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.:-]*\Z")
CM_ATTRIBUTES = {"data-cm-id", "data-cm-rel", "data-cm-a", "data-cm-b", "data-cm-chip", "data-cm-end"}

TIERS = {"core": "CORE", "supporting": "SUPPORTING", "generic": "GENERIC", "mud": "BIG BALL OF MUD"}
DIRECTED = {"upstream-downstream", "customer-supplier"}
SYMMETRIC = {"partnership": "PARTNERSHIP", "shared-kernel": "SHARED KERNEL"}
DIRECTED_ATTRIBUTES = ("data-upstream", "data-downstream", "data-upstream-roles", "data-downstream-roles")
ROLES = {"OHS", "PL", "CF", "ACL"}
ENDS = {"upstream", "downstream", "both"}
CONTEXT_RX = 6.0
# Default light, dark and terminal accents; their tints share the RGB triple. A
# page's own --color-accent is added per page, so custom skins are covered too.
ACCENTS = {(191, 69, 32), (240, 138, 89), (255, 90, 54)}
# hsl() and rounded hex land within a unit or two of the accent triple.
ACCENT_TOLERANCE = 2
ANIMATION_TAGS = {"animate", "animatetransform", "animatemotion", "set"}
ARROW_PROPERTIES = {"marker-start", "marker-mid", "marker-end", "marker"}
# The static elements the pattern draws; <circle> only in the <defs> dot pattern.
ALLOWED_TAGS = {"svg", "defs", "pattern", "circle", "title", "desc", "g", "rect", "line", "path", "text", "tspan"}
# CSS geometry properties move SVG marks away from the attributes this script reads.
GEOMETRY_CSS = {"x", "y", "cx", "cy", "r", "rx", "ry", "d", "x1", "y1", "x2", "y2"}
CSS_PREFIX = re.compile(r"^-(?:webkit|moz|ms|o)-")
# Rounded corners on a path connector, as in the shipped example.
MAX_CORNER = 12.0
MAX_CONTEXTS = 8
MAX_RELATIONSHIPS = 10
MAX_ROLES = 3
# A chip is glued to its context when this close to the box edge.
MAX_CHIP_GAP = 12.0
TOLERANCE = 1.0
# Advance of a monospace glyph in em, used to check that a chip's label fits its pill.
MONO_ADVANCE = 0.6
EPS = 1e-6

Box = tuple[float, float, float, float]
Point = tuple[float, float]


def number(value: str | None) -> float:
    try:
        parsed = float(value) if value is not None else math.nan
    except ValueError:
        return math.nan
    return parsed if math.isfinite(parsed) else math.nan


def box_of(rect: ET.Element) -> Box | None:
    x, y, w, h = (number(rect.get(key)) for key in ("x", "y", "width", "height"))
    if any(math.isnan(value) for value in (x, y, w, h)) or w <= 0 or h <= 0:
        return None
    return (x, y, x + w, y + h)


def channel(part: str, scale: float) -> float:
    value = number(part[:-1]) * scale / 100 if part.endswith("%") else number(part)
    return value if math.isfinite(value) else math.nan


def color(value: str, variables: dict[str, str] | None = None, depth: int = 0) -> tuple[tuple[int, int, int], float] | None:
    """Parse a paint into (RGB triple, alpha); var() resolves against the page's custom properties."""
    value = normalize(value)
    match = re.fullmatch(r"var\(\s*(--[\w-]+)\s*(?:,\s*(.+))?\)", value)
    if match:
        resolved = (variables or {}).get(match[1], match[2])
        return color(resolved, variables, depth + 1) if resolved and depth < 8 else None
    match = re.fullmatch(r"#([0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})", value)
    if match:
        digits = match[1]
        if len(digits) in (3, 4):
            digits = "".join(char * 2 for char in digits)
        alpha = int(digits[6:8], 16) / 255 if len(digits) == 8 else 1.0
        return tuple(int(digits[index:index + 2], 16) for index in (0, 2, 4)), alpha
    match = re.fullmatch(r"(rgba?|hsla?)\(([^)]*)\)", value)
    if not match:
        return None
    parts = [part for part in re.split(r"[,\s/]+", match[2]) if part]
    if len(parts) < 3:
        return None
    alpha = channel(parts[3], 1) if len(parts) > 3 else 1.0
    if match[1].startswith("rgb"):
        values = [channel(part, 255) for part in parts[:3]]
    else:
        hue, sat, light = number(parts[0].removesuffix("deg")), channel(parts[1], 1), channel(parts[2], 1)
        if any(math.isnan(item) for item in (hue, sat, light)):
            return None
        k = lambda n: (n + hue / 30) % 12  # noqa: E731 - CSS Color 4 hsl-to-rgb
        a = sat * min(light, 1 - light)
        values = [255 * (light - a * max(-1, min(k(n) - 3, 9 - k(n), 1))) for n in (0, 8, 4)]
    if any(math.isnan(item) for item in (*values, alpha)):
        return None
    return tuple(int(round(max(0, min(255, item)))) for item in values), alpha


def is_accent(value: str, accents: set[tuple[int, int, int]], variables: dict[str, str]) -> bool:
    parsed = color(value, variables)
    return parsed is not None and any(
        max(abs(a - b) for a, b in zip(parsed[0], accent)) <= ACCENT_TOLERANCE for accent in accents)


def tokens(text: str) -> list[str]:
    return [" ".join(part.split()) for part in text.split("·")]


def gap(a: Box, b: Box) -> float:
    dx = max(b[0] - a[2], a[0] - b[2], 0.0)
    dy = max(b[1] - a[3], a[1] - b[3], 0.0)
    return math.hypot(dx, dy)


def on_edge(point: Point, box: Box) -> bool:
    x, y = point
    inside = box[0] - TOLERANCE <= x <= box[2] + TOLERANCE and box[1] - TOLERANCE <= y <= box[3] + TOLERANCE
    edge = min(abs(x - box[0]), abs(x - box[2])) <= TOLERANCE or min(abs(y - box[1]), abs(y - box[3])) <= TOLERANCE
    return inside and edge


def segment_hits(start: Point, end: Point, box: Box) -> bool:
    """Liang-Barsky: does the segment cross the box?"""
    (x0, y0), (x1, y1) = start, end
    dx, dy = x1 - x0, y1 - y0
    low, high = 0.0, 1.0
    for p, q in ((-dx, x0 - box[0]), (dx, box[2] - x0), (-dy, y0 - box[1]), (dy, box[3] - y0)):
        if abs(p) < EPS:
            if q < 0:
                return False
            continue
        t = q / p
        if p < 0:
            low = max(low, t)
        else:
            high = min(high, t)
        if low > high:
            return False
    return True


def midpoint(points: list[Point]) -> Point:
    lengths = [math.dist(a, b) for a, b in zip(points, points[1:])]
    remaining = sum(lengths) / 2
    for (a, b), length in zip(zip(points, points[1:]), lengths):
        if remaining <= length and length > 0:
            ratio = remaining / length
            return (a[0] + (b[0] - a[0]) * ratio, a[1] + (b[1] - a[1]) * ratio)
        remaining -= length
    return points[-1]


def path_bends(d: str) -> list[str]:
    """Segments of an absolute path that are neither axis-aligned nor a small rounded corner."""
    commands = path_commands(d)
    if commands is None:
        return []
    bends: list[str] = []
    x = y = 0.0
    for index, (command, args) in enumerate(commands):
        if command == "M":
            if index:
                bends.append(f"M {args[0]:g},{args[1]:g} starts a second stroke")
            x, y = args
        elif command == "Z":
            bends.append("Z closes the stroke")
        elif command == "H":
            x = args[0]
        elif command == "V":
            y = args[0]
        elif command == "L":
            if abs(args[0] - x) > EPS and abs(args[1] - y) > EPS:
                bends.append(f"L {args[0]:g},{args[1]:g}")
            x, y = args
        elif command == "Q":
            cx, cy, nx, ny = args
            corner = ((abs(cx - x) <= EPS and abs(cy - ny) <= EPS) or (abs(cy - y) <= EPS and abs(cx - nx) <= EPS))
            size = abs(nx - x)
            if not (corner and abs(size - abs(ny - y)) <= EPS and 0 < size <= MAX_CORNER):
                bends.append(f"Q {cx:g},{cy:g} {nx:g},{ny:g}")
            x, y = nx, ny
        elif command == "A":
            bends.append("A")
            x, y = args[5], args[6]
    return bends


def tiny_font(name: str, value: str) -> bool:
    """A stylesheet font size that could shrink a label below the 8px floor."""
    if "var(" in value:
        return True
    limits = {"px": MIN_FONT_SIZE, "pt": 6, "rem": 0.5, "em": 0.5, "%": 50}
    for amount, unit in re.findall(r"(-?\d*\.?\d+)([a-z%]*)", value):
        size = number(amount)
        if unit in limits and not size >= limits[unit]:
            return True
        if not unit and (name == "font-size" or size == 0) and not size >= MIN_FONT_SIZE:
            return True
    return False


def page_styles(source: str) -> tuple[dict[str, str], list[str]]:
    """The page's custom properties, and stylesheet rules that could repaint, shrink or move the map."""
    collector = procedure._StyleCollector()
    collector.feed(source)
    collector.close()
    variables: dict[str, str] = {}
    errors: list[str] = []
    for block in collector.blocks:
        for declarations_text in procedure._css_declaration_blocks(block):
            for raw_name, raw_value in procedure._css_declarations(declarations_text):
                name, value = normalize(raw_name), normalize(raw_value)
                if name.startswith("--"):
                    variables[name] = value
                    continue
                name = CSS_PREFIX.sub("", name)
                if name in GEOMETRY_CSS:
                    errors.append(f"stylesheet declares {name}, which can move context map marks")
                elif name in {"fill", "stroke", "stroke-dasharray"}:
                    errors.append(f"stylesheet declares {name}, which can repaint or hide context map marks; "
                                  "paint them with attributes")
                elif name in {"font-size", "font"} and tiny_font(name, value):
                    errors.append(f"stylesheet declares {name}: {raw_value.strip()!r}, which can shrink labels "
                                  f"below {MIN_FONT_SIZE}px")
    return variables, errors


class Context:
    def __init__(self, identity: str, group: ET.Element, box: Box, subdomain: str):
        self.identity, self.group, self.box, self.subdomain = identity, group, box, subdomain


class Relationship:
    def __init__(self, identity: str, group: ET.Element, kind: str):
        self.identity, self.group, self.kind = identity, group, kind
        self.ends: dict[str, str] = {}
        self.roles: dict[str, list[str]] = {"upstream": [], "downstream": []}
        self.points: list[Point] = []

    def expected(self, end: str) -> list[str] | None:
        if self.kind in SYMMETRIC:
            return [SYMMETRIC[self.kind]] if end == "both" else None
        if end == "both":
            return None
        side = "U" if end == "upstream" else "D"
        role = ("SUPPLIER" if end == "upstream" else "CUSTOMER") if self.kind == "customer-supplier" else None
        return [side, *([role] if role else []), *self.roles[end]]


class Scan(TokenizerComments, HTMLParser):
    """Find data-cm-* attributes the way the browser parses the page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.svgs: list[bool] = []
        self.maps = 0
        self.errors: list[str] = []

    def handle_starttag(self, tag, attrs, closed=False):
        names = {name for name, _ in attrs}
        inside = bool(self.svgs) and self.svgs[-1]
        if tag == "svg":
            is_map = any(name == "data-diagram-type" and (value or "") == DIAGRAM_TYPE for name, value in attrs)
            self.maps += is_map
            inside = inside or is_map
            if not closed:
                self.svgs.append(inside)
        for name in sorted(names):
            if not name.startswith("data-cm-"):
                continue
            if not inside:
                self.errors.append(f"line {self.getpos()[0]}: {name} on <{tag}> sits outside a context map; "
                                   "data-cm-* belongs to the context map contract")
            elif name not in CM_ATTRIBUTES:
                self.errors.append(f"line {self.getpos()[0]}: unknown context map attribute {name}")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs, closed=True)

    def handle_endtag(self, tag):
        if tag == "svg" and self.svgs:
            self.svgs.pop()


def check_map(svg: ET.Element, accents: set[tuple[int, int, int]] = ACCENTS,
              variables: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    variables = variables or {}
    parents = {child: parent for parent in svg.iter() for child in parent}
    paper = next((color(node.get("fill", ""), variables) for node in svg
                  if local(node.tag) == "rect" and node.get("width") == "100%" and node.get("height") == "100%"), None)

    def chain(node: ET.Element) -> list[ET.Element]:
        return list(ancestry(node, parents))

    def drawn(node: ET.Element) -> bool:
        return not any(local(item.tag) in {"defs", "title", "desc"} for item in chain(node))

    def inherited(node: ET.Element, key: str, default: str) -> str:
        for item in chain(node):
            values = [value for value in properties(item, key) if value != "inherit"]
            if values:
                return values[-1]
        return default

    def inked(node: ET.Element, key: str, min_alpha: float = 0.4) -> bool:
        """Painted in a colour that shows on the paper, and not hidden or faded."""
        ink = inherited(node, key, "black" if key == "fill" else "none")
        parsed = color(ink, variables)
        if ink in {"none", "transparent"} or parsed is None and ink != "black":
            return False
        if parsed is not None and (parsed[1] < min_alpha or paper is not None and parsed[0] == paper[0]):
            return False
        if key == "stroke" and not number(inherited(node, "stroke-width", "1").removesuffix("px")) > 0:
            return False
        return paint_visible(chain(node), key)

    # Static: only the pattern's elements; nothing animates, moves, clips, shrinks or draws an arrowhead.
    for node in svg.iter():
        tag = local(node.tag)
        styled = {CSS_PREFIX.sub("", name) for name, _ in declarations(node.get("style", ""))}
        keys = {key.lower() for key in node.attrib} | styled
        if tag.lower() in ANIMATION_TAGS:
            errors.append(f"<{tag}> animates a context map; the pattern is always static")
        elif tag == "svg" and node is not svg:
            errors.append("nested <svg> viewport moves the map away from its declared geometry")
        elif tag == "marker" or keys & ARROW_PROPERTIES:
            errors.append(f"arrowhead on <{tag}>: the U and D chips carry the direction, so links draw no arrowheads")
        elif tag not in ALLOWED_TAGS:
            errors.append(f"<{tag}> is not part of a context map; draw only rect, line, path, text and tspan")
        elif tag == "circle" and drawn(node):
            errors.append("<circle> is not part of a context map outside the <defs> dot pattern")
        for key in sorted(keys & STATIC_ONLY):
            errors.append(f"{key} on <{tag}> moves or clips context map geometry")
        for key in sorted(styled & GEOMETRY_CSS):
            errors.append(f"inline style {key} on <{tag}> moves context map geometry away from its attributes")
        for key in sorted(styled & {"font", "all"}):
            errors.append(f"inline style {key} on <{tag}> overrides the label size this check reads; use font-size")
        if "class" in node.attrib:
            errors.append(f"class on <{tag}>: paint context map marks with attributes, not stylesheet classes")
        for key in node.attrib:
            if key.lower().startswith("data-") and key != key.lower():
                errors.append(f"attribute {key} on <{tag}> must be lowercase")
        if tag == "tspan" and keys & {"x", "y", "dx", "dy"}:
            errors.append(f'<tspan> in "{text_of(node)}" is positioned on its own; position the <text>')
        if tag == "text" and keys & {"dx", "dy"}:
            errors.append(f'label "{text_of(node)}" is shifted by dx or dy; position it with x and y')
        for key in ("fill", "stroke"):
            for value in properties(node, key):
                if value not in {"none", "transparent", "inherit"} and not value.startswith("url(") \
                        and color(value, variables) is None:
                    errors.append(f"{key}={value!r} on <{tag}>: write context map colours as hex, rgb() or hsl() "
                                  "so this check can read them (currentColor hides the colour in another property)")
        if tag in {"text", "tspan"} and drawn(node):
            backdrop = next((item for item in chain(node)
                             if {"data-context-id", "data-cm-chip"} & set(item.attrib)), None)
            ground = {parsed[0] for rect in (backdrop if backdrop is not None else []) if local(rect.tag) == "rect"
                      for value in properties(rect, "fill") if (parsed := color(value, variables)) and parsed[1] >= 1}
            ink = color(inherited(node, "fill", "black"), variables)
            if not inked(node, "fill") or ink is not None and ink[0] in ground:
                errors.append(f'label "{text_of(node)}" is hidden, unpainted or too faint')
            sizes = [size for item in chain(node) for size in properties(item, "font-size")]
            if any(not number(size.removesuffix("px")) >= MIN_FONT_SIZE for size in sizes):
                errors.append(f'label "{text_of(node)}" is smaller than {MIN_FONT_SIZE}px')

    def covers_text(group: ET.Element) -> bool:
        seen_text = False
        for node in group.iter():
            seen_text = seen_text or local(node.tag) == "text"
            if seen_text and local(node.tag) == "rect":
                return True
        return False

    # A declared mark that never renders would hide a context, a relationship or a role from the reader.
    for node in svg.iter():
        declared = [key for key in ("data-context-id", "data-cm-rel", "data-cm-chip") if key in node.attrib]
        if declared and not drawn(node):
            what = {"data-context-id": "context", "data-cm-rel": "relationship", "data-cm-chip": "chip"}[declared[0]]
            errors.append(f'{what} "{node.get(declared[0])}" sits inside <defs>, <title> or <desc>, so it is never '
                          "drawn; place it in the drawing")

    ids: dict[str, str] = {}

    def register(identity: str, what: str) -> bool:
        if not identity or ID_RE.fullmatch(identity) is None:
            errors.append(f'{what} ID "{identity}" must be a single name starting with a letter')
            return False
        if identity in ids:
            errors.append(f'duplicate ID "{identity}" ({ids[identity]} and {what})')
            return False
        ids[identity] = what
        return True

    # Contexts.
    contexts: dict[str, Context] = {}
    for group in svg.iter():
        if "data-context-id" not in group.attrib:
            continue
        identity = group.get("data-context-id", "")
        label = f'context "{identity}"'
        if local(group.tag) != "g":
            errors.append(f"{label}: data-context-id must mark a <g>")
            continue
        if not register(identity, label):
            continue
        subdomain = group.get("data-subdomain", "")
        if subdomain not in TIERS:
            errors.append(f"{label}: data-subdomain must be core, supporting, generic or mud, not {subdomain!r}")
        rects = [node for node in group if local(node.tag) == "rect"]
        boxes = {box_of(rect) for rect in rects}
        if not rects or None in boxes or len(boxes) != 1:
            errors.append(f"{label}: needs one box, drawn by rects that share the same positive bounds")
            continue
        if any(number(rect.get("rx")) != CONTEXT_RX for rect in rects):
            errors.append(f"{label}: box must use rx=6")
        if not any(inked(rect, "stroke", min_alpha=0.1) for rect in rects):
            errors.append(f"{label}: box outline is missing, hidden or too faint")
        box = boxes.pop()
        texts = [node for node in group.iter() if local(node.tag) == "text"]
        if covers_text(group):
            errors.append(f"{label}: a box rect is drawn after a label and covers it; draw the rects first")
        labels = [text_of(node) for node in texts]
        tier = TIERS.get(subdomain)
        if tier is not None and labels.count(tier) != 1:
            errors.append(f'{label}: print its tier "{tier}" once; color never carries the tier alone')
        wrong = sorted({text for text in labels if text in TIERS.values() and text != tier})
        if wrong:
            errors.append(f"{label}: prints tier {', '.join(wrong)} but declares data-subdomain={subdomain!r}")
        if len([text for text in labels if text and text not in TIERS.values()]) < 2:
            errors.append(f"{label}: print the context name and its owning team")
        for node in texts:
            x, y = number(node.get("x")), number(node.get("y"))
            if not (box[0] <= x <= box[2] and box[1] <= y <= box[3]):
                errors.append(f'{label}: label "{text_of(node)}" sits outside its box')
        contexts[identity] = Context(identity, group, box, subdomain)

    if len(contexts) > MAX_CONTEXTS:
        errors.append(f"budget: {len(contexts)} contexts exceeds {MAX_CONTEXTS}; split the landscape into several maps")
    def accent_on(node: ET.Element) -> bool:
        return any(is_accent(value, accents, variables) for key in ("fill", "stroke") for value in properties(node, key))

    accented = sorted(identity for identity, context in contexts.items()
                      if any(accent_on(node) for node in context.group.iter()))
    if len(accented) > 1:
        errors.append(f"accent on {len(accented)} contexts ({', '.join(accented)}); only the core domain is accented")
    for identity in accented:
        if contexts[identity].subdomain != "core":
            errors.append(f'context "{identity}" carries the accent but is not the core domain')
    in_contexts = {node for context in contexts.values() for node in context.group.iter()}
    stray = sorted({local(node.tag) for node in svg.iter()
                    if node not in in_contexts and drawn(node) and accent_on(node)})
    if stray:
        errors.append(f"accent on {', '.join(f'<{tag}>' for tag in stray)} outside a context; "
                      "only the core domain is accented")

    # Relationships.
    relationships: dict[str, Relationship] = {}
    for group in svg.iter():
        if "data-cm-rel" not in group.attrib:
            continue
        identity = group.get("data-cm-id", "")
        kind = group.get("data-cm-rel", "")
        label = f'relationship "{identity}"'
        if local(group.tag) != "g":
            errors.append(f"{label}: data-cm-rel must mark a <g>")
            continue
        if not register(identity, label):
            continue
        if kind == "separate-ways":
            errors.append(f"{label}: Separate Ways is stated in the caption, never drawn as a line")
            continue
        if kind not in DIRECTED and kind not in SYMMETRIC:
            errors.append(f"{label}: data-cm-rel must be upstream-downstream, customer-supplier, "
                          f"partnership or shared-kernel, not {kind!r}")
            continue
        relationship = Relationship(identity, group, kind)
        if kind in DIRECTED:
            for end in ("upstream", "downstream"):
                relationship.ends[end] = group.get(f"data-{end}", "")
                raw = group.get(f"data-{end}-roles")
                if raw is None:
                    errors.append(f"{label}: declare data-{end}-roles, empty when the end plays no role")
                    raw = ""
                roles = raw.split()
                unknown = sorted(set(roles) - ROLES)
                if unknown:
                    errors.append(f"{label}: unknown {end} role(s) {', '.join(unknown)}; use OHS, PL, CF or ACL")
                if len(set(roles)) != len(roles):
                    errors.append(f"{label}: {end} roles repeat")
                if len(roles) > MAX_ROLES:
                    errors.append(f"budget: {label} has {len(roles)} {end} roles, more than {MAX_ROLES}")
                relationship.roles[end] = roles
            for attribute in ("data-cm-a", "data-cm-b"):
                if attribute in group.attrib:
                    errors.append(f"{label}: {attribute} belongs to symmetric relationships only")
            up, down = relationship.roles["upstream"], relationship.roles["downstream"]
            if {"OHS", "PL"} & set(down):
                errors.append(f"{label}: OHS and PL are upstream roles only (CML rule 1)")
            if {"CF", "ACL"} & set(up):
                errors.append(f"{label}: CF and ACL are downstream roles only (CML rule 2)")
            if {"CF", "ACL"} <= set(down):
                errors.append(f"{label}: a downstream end is never both CF and ACL (CML rule 3)")
            if kind == "customer-supplier":
                if "CF" in down:
                    errors.append(f"{label}: customer-supplier carries no CF (CML rule 5)")
                if "OHS" in up:
                    errors.append(f"{label}: customer-supplier carries no OHS (CML rule 6)")
                if "ACL" in down:
                    warnings.append(f"{label}: an ACL inside customer-supplier suggests the customer has no "
                                    "influence on the supplier (CML rule 7)")
        else:
            relationship.ends = {"a": group.get("data-cm-a", ""), "b": group.get("data-cm-b", "")}
            present = [attribute for attribute in DIRECTED_ATTRIBUTES if attribute in group.attrib]
            if present:
                errors.append(f"{label}: a {kind} is symmetric and takes no U/D or roles "
                              f"({', '.join(present)}) (CML rule 4)")
        names = list(relationship.ends.values())
        for end, name in relationship.ends.items():
            if name not in contexts:
                errors.append(f'{label}: {end} end "{name}" does not name a context')
        if len(names) == 2 and names[0] == names[1]:
            errors.append(f"{label}: joins a context to itself")

        shapes = [node for node in group.iter() if node is not group]
        connectors = [node for node in shapes if local(node.tag) in {"line", "path"}]
        others = sorted({local(node.tag) for node in shapes if node not in connectors})
        if others:
            errors.append(f"{label}: holds only its connector, not {', '.join(others)}")
        if len(connectors) != 1:
            errors.append(f"{label}: needs exactly one connector line or path")
        else:
            connector = connectors[0]
            if local(connector.tag) == "line":
                points = [(number(connector.get("x1")), number(connector.get("y1"))),
                          (number(connector.get("x2")), number(connector.get("y2")))]
                if any(math.isnan(value) for point in points for value in point):
                    points = []
                elif abs(points[0][0] - points[1][0]) > EPS and abs(points[0][1] - points[1][1]) > EPS:
                    errors.append(f"{label}: connector is diagonal; relationship lines are orthogonal")
            else:
                points = path_vertices(connector.get("d", "")) or []
                bends = path_bends(connector.get("d", ""))
                if bends:
                    errors.append(f"{label}: connector is not one open orthogonal stroke ({'; '.join(bends)}); "
                                  f"use one M, then H and V segments with corners of at most {MAX_CORNER:g}px")
            if len(points) < 2:
                errors.append(f"{label}: connector must use absolute coordinates")
            else:
                relationship.points = points
            if not inked(connector, "stroke"):
                errors.append(f"{label}: connector is missing, hidden or too faint")
            dashes = inherited(connector, "stroke-dasharray", "none").strip().lower()
            if dashes != "none":
                errors.append(f"{label}: connector is dashed (stroke-dasharray {dashes}); a dash pattern can paint "
                              "nothing along the line, so relationship lines are solid")
        relationships[identity] = relationship

        if names[0] in contexts and names[1] in contexts and relationship.points:
            first, last = relationship.points[0], relationship.points[-1]
            a, b = contexts[names[0]].box, contexts[names[1]].box
            if not ((on_edge(first, a) and on_edge(last, b)) or (on_edge(first, b) and on_edge(last, a))):
                errors.append(f"{label}: connector does not reach the edges of {names[0]} and {names[1]}")
        if kind in DIRECTED and names[0] in contexts and names[1] in contexts:
            up_box, down_box = contexts[names[0]].box, contexts[names[1]].box
            if not (up_box[3] <= down_box[1] + EPS or up_box[2] <= down_box[0] + EPS):
                errors.append(f"{label}: upstream {names[0]} must sit above or left of downstream {names[1]}")

    if len(relationships) > MAX_RELATIONSHIPS:
        errors.append(f"budget: {len(relationships)} relationships exceeds {MAX_RELATIONSHIPS}; split the map")
    if len(contexts) < 2 or not relationships:
        errors.append(f"a context map needs at least two contexts and one relationship, "
                      f"found {len(contexts)} and {len(relationships)}")

    # Chips.
    chips: dict[tuple[str, str], int] = {}
    used: set[str] = set()
    chip_boxes: list[tuple[str, Box]] = []
    for group in svg.iter():
        if "data-cm-chip" not in group.attrib:
            continue
        owner = group.get("data-cm-chip", "")
        end = group.get("data-cm-end", "")
        label = f'chip "{owner}" {end or "(no end)"}'
        if local(group.tag) != "g":
            errors.append(f"{label}: data-cm-chip must mark a <g>")
            continue
        relationship = relationships.get(owner)
        if relationship is None:
            errors.append(f'{label}: data-cm-chip "{owner}" does not name a relationship')
            continue
        if end not in ENDS:
            errors.append(f"{label}: data-cm-end must be upstream, downstream or both")
            continue
        chips[(owner, end)] = chips.get((owner, end), 0) + 1
        expected = relationship.expected(end)
        if expected is None:
            wanted = "both" if relationship.kind in SYMMETRIC else "upstream or downstream"
            errors.append(f"{label}: a {relationship.kind} chip takes data-cm-end={wanted}")
            continue
        printed = tokens(text_of(group))
        if printed != expected:
            errors.append(f'{label}: prints "{" · ".join(printed)}" but the relationship declares '
                          f'"{" · ".join(expected)}"')
        used.update(expected)
        rects = [node for node in group if local(node.tag) == "rect"]
        chip_box = box_of(rects[0]) if len(rects) == 1 else None
        if chip_box is None:
            errors.append(f"{label}: needs exactly one background rect with positive bounds")
            continue
        chip_boxes.append((label, chip_box))
        if covers_text(group):
            errors.append(f"{label}: its rect is drawn after its text and covers it; draw the rect first")
        texts = [node for node in group.iter() if local(node.tag) == "text"]
        if len(texts) != 1:
            errors.append(f"{label}: prints its side and roles in exactly one <text>, found {len(texts)}")
        for node in texts:
            x, y = number(node.get("x")), number(node.get("y"))
            centre = (chip_box[0] + chip_box[2]) / 2
            if not (abs(x - centre) <= TOLERANCE and chip_box[1] - TOLERANCE <= y <= chip_box[3] + TOLERANCE):
                errors.append(f"{label}: its text is drawn at ({x:g}, {y:g}), not centred in its pill; "
                              "a reader would read the role where the text lands")
            if inherited(node, "text-anchor", "start") != "middle":
                errors.append(f'{label}: its text needs text-anchor="middle", so its letters stay inside the pill')
            size = number(inherited(node, "font-size", "16").removesuffix("px"))
            spacing = inherited(node, "letter-spacing", "0")
            tracking = (number(spacing.removesuffix("em")) if spacing.endswith("em")
                        else number(spacing.removesuffix("px")) / size if size else 0.0)
            width = len(text_of(node)) * size * (MONO_ADVANCE + (tracking if math.isfinite(tracking) else 0.0))
            if math.isfinite(width) and width > chip_box[2] - chip_box[0] + TOLERANCE:
                errors.append(f"{label}: its text is about {width:.0f}px wide, wider than its "
                              f"{chip_box[2] - chip_box[0]:g}px pill; widen the pill")
        if relationship.points and not any(segment_hits(a, b, chip_box)
                                           for a, b in zip(relationship.points, relationship.points[1:])):
            errors.append(f"{label}: does not sit on its relationship's connector")
        if end == "both":
            if relationship.points:
                mx, my = midpoint(relationship.points)
                cx, cy = (chip_box[0] + chip_box[2]) / 2, (chip_box[1] + chip_box[3]) / 2
                if math.dist((mx, my), (cx, cy)) > TOLERANCE + 1:
                    errors.append(f"{label}: a symmetric chip must be centered on its connector")
            continue
        names = relationship.ends
        own = contexts.get(names[end])
        other = contexts.get(names["downstream" if end == "upstream" else "upstream"])
        if own is None or other is None:
            continue
        if overlaps(chip_box, own.box):
            errors.append(f"{label}: covers its context {own.identity}")
        elif gap(chip_box, own.box) > MAX_CHIP_GAP:
            errors.append(f"{label}: is not attached to its context {own.identity} "
                          f"(gap {gap(chip_box, own.box):g} > {MAX_CHIP_GAP:g})")
        if gap(chip_box, other.box) <= gap(chip_box, own.box):
            errors.append(f"{label}: sits at the wrong end, next to {other.identity} instead of {own.identity}; "
                          "a reader would credit the other team with this role")

    for identity, relationship in relationships.items():
        wanted = ("both",) if relationship.kind in SYMMETRIC else ("upstream", "downstream")
        for end in wanted:
            count = chips.get((identity, end), 0)
            if count != 1:
                errors.append(f'relationship "{identity}": needs exactly one {end} chip, found {count}')

    # Legend: every chip token appears in a chip-like label outside the contract groups.
    contract = {node for group in svg.iter()
                if {"data-context-id", "data-cm-rel", "data-cm-chip"} & set(group.attrib) for node in group.iter()}
    # The legend sits under the drawing; a loose chip token anywhere else would read as an undeclared role.
    vocabulary = ROLES | {"U", "D", "SUPPLIER", "CUSTOMER", *SYMMETRIC.values()}
    floor = max((box[3] for box in [context.box for context in contexts.values()] + [box for _, box in chip_boxes]),
                default=-math.inf)
    legend: set[str] = set()
    for node in svg.iter():
        if local(node.tag) != "text" or node in contract or not drawn(node):
            continue
        words = tokens(text_of(node))
        if not number(node.get("y")) > floor:
            if words and set(words) <= vocabulary:
                errors.append(f'"{text_of(node)}" looks like a chip but belongs to no relationship; '
                              "declare it as a chip or move it to the legend under the map")
            continue
        legend.update(words)
    missing = sorted(used - legend)
    if missing:
        errors.append(f"legend does not explain chip(s) in use: {', '.join(missing)}")

    # Nothing outside the contract covers a context or a chip, or draws an undeclared relationship.
    def filled(node: ET.Element) -> bool:
        ink = inherited(node, "fill", "black")
        parsed = color(ink, variables)
        return ink not in {"none", "transparent"} and (parsed is None or parsed[1] > 0) and paint_visible(chain(node), "fill")

    targets = [(f"context {context.identity}", context.box) for context in contexts.values()] + chip_boxes
    for index, (name, box) in enumerate(targets):
        for other, other_box in targets[index + 1:]:
            if overlaps(box, other_box):
                errors.append(f"{name} and {other} overlap; one paints over the other")

    view = [number(part) for part in re.split(r"[\s,]+", svg.get("viewBox", "").strip()) if part]
    if len(view) != 4 or not all(math.isfinite(value) for value in view) or view[2] <= 0 or view[3] <= 0:
        errors.append("the context map SVG needs a viewBox with a positive width and height")
    else:
        frame = (view[0], view[1], view[0] + view[2], view[1] + view[3])

        def inside(point: Point) -> bool:
            return (frame[0] - EPS <= point[0] <= frame[2] + EPS) and (frame[1] - EPS <= point[1] <= frame[3] + EPS)

        clipped = [name for name, box in targets if not (inside(box[:2]) and inside(box[2:]))]
        clipped += [f'relationship "{identity}"' for identity, relationship in relationships.items()
                    if not all(inside(point) for point in relationship.points)]
        clipped += [f'label "{text_of(node)}"' for node in svg.iter()
                    if local(node.tag) == "text" and drawn(node) and node.get("x") is not None
                    and not inside((number(node.get("x")), number(node.get("y"))))]
        if clipped:
            errors.append(f"outside the viewBox {' '.join(f'{value:g}' for value in view)}, so clipped away: "
                          + ", ".join(clipped))
    order = {node: index for index, node in enumerate(svg.iter())}
    first = min((order[node] for node in contract), default=len(order))
    for node in svg.iter():
        tag = local(node.tag)
        if node in contract or not drawn(node) or tag not in {"rect", "path", "line"}:
            continue
        # Only the backdrop, painted before every contract mark, may span the canvas.
        spans = tag == "rect" and "%" in node.get("width", "") + node.get("height", "")
        if spans and order[node] < first:
            continue
        if tag == "line":
            ends = [(number(node.get("x1")), number(node.get("y1"))), (number(node.get("x2")), number(node.get("y2")))]
        elif tag == "path":
            ends = path_vertices(node.get("d", "")) or []
        else:
            ends = []
        if tag in {"rect", "path"} and filled(node):
            vertices = ends if tag == "path" else []
            shape = ((-math.inf, -math.inf, math.inf, math.inf) if spans else box_of(node) if tag == "rect" else
                     (min(x for x, _ in vertices), min(y for _, y in vertices),
                      max(x for x, _ in vertices), max(y for _, y in vertices)) if vertices else None)
            for name, target in targets:
                if shape is not None and overlaps(shape, target):
                    errors.append(f"a filled <{tag}> outside the contract covers {name}")
        if len(ends) > 1 and inked(node, "stroke", min_alpha=0.01):
            touched = sorted({context.identity for context in contexts.values()
                              for a, b in zip(ends, ends[1:]) if segment_hits(a, b, context.box)})
            if touched:
                errors.append(f"an undeclared <{tag}> touches {', '.join(touched)}; declare it as a relationship, "
                              "and state Separate Ways in the caption instead of drawing it")
    return errors, warnings


def check_source(source: str) -> tuple[list[str], list[str], bool]:
    """Return (errors, warnings, is_context_map) for one HTML page."""
    scan = Scan()
    scan.feed(source)
    scan.close()
    errors = list(scan.errors)
    stripped = COMMENT_RE.sub("", source)
    maps = [svg for svg in SVG_RE.findall(stripped) if MAP_SVG_RE.match(svg)]
    if not scan.maps and not maps:
        return errors, [], False
    if scan.maps != len(maps):
        errors.append('context map SVG must be well-formed with a quoted data-diagram-type="context-map"')
        return errors, [], True
    if len(maps) != 1:
        errors.append("a page holds exactly one context map")
        return errors, [], True
    try:
        svg = ET.fromstring(maps[0])
    except ET.ParseError as error:
        errors.append(f"context map SVG is not well-formed XML: {error}")
        return errors, [], True
    errors.extend(check_stylesheets(source))
    variables, style_errors = page_styles(source)
    errors.extend(style_errors)
    accents = set(ACCENTS)
    page_accent = color(variables.get("--color-accent", ""), variables)
    if page_accent is not None:
        accents.add(page_accent[0])
    map_errors, warnings = check_map(svg, accents, variables)
    return errors + map_errors, warnings, True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="*", type=Path)
    parser.add_argument("--all", action="store_true",
                        help="check every shipped asset: context maps in full, all others for stray data-cm-*")
    args = parser.parse_args()
    if args.all and args.paths:
        parser.error("use --all or explicit paths, not both")
    paths = sorted(ASSETS.glob("*.html")) if args.all or not args.paths else args.paths
    maps = findings = 0
    for path in paths:
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            print(f"error: cannot read {path}: {error}", file=sys.stderr)
            return 2
        errors, warnings, is_map = check_source(source)
        maps += is_map
        for warning in warnings:
            print(f"{path}: warning: {warning}")
        for error in errors:
            print(f"{path}: {error}")
        findings += len(errors)
    if maps == 0 and (args.all or not args.paths):
        print("error: no context map found", file=sys.stderr)
        return 1
    if findings:
        print(f"{findings} context map finding(s) across {len(paths)} file(s).")
        return 1
    print(f"OK context map: {len(paths)} file(s), {maps} context map(s); "
          "CML roles, chips, legend, tiers and accent agree.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
