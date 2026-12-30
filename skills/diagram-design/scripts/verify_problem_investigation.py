#!/usr/bin/env python3
"""Verify the declared topology of a problem-investigation decomposition."""

from __future__ import annotations

import argparse
import math
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = SKILL_ROOT / "assets/example-problem-investigation.html"
QUESTION_ID = re.compile(r"SP[1-9][0-9]*")
TRANSLATE = re.compile(
    r"^\s*translate\(\s*([-+]?[\d.]+)(?:[\s,]+([-+]?[\d.]+))?\s*\)\s*$"
)
PATH_TOKEN = re.compile(
    r"[A-Za-z]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
)
MARKER_REFERENCE = re.compile(
    r"""^\s*url\(\s*(['"]?)#([^)'"\s]+)\1\s*\)\s*$""",
    re.IGNORECASE,
)
CONNECTOR_NODE_TOLERANCE = 4.0


@dataclass(frozen=True)
class Box:
    """One question's visible node bounds in canvas coordinates."""

    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height


@dataclass
class ProblemNode:
    """One declared investigation question."""

    identifier: str
    kind: str
    known: str
    unknown: str
    focal: bool
    line: int
    text: str = ""
    box: Box | None = None
    box_error: str = ""


@dataclass
class Dependency:
    """One declared findings dependency."""

    source: str
    target: str
    line: int
    start: tuple[float, float] | None = None
    end: tuple[float, float] | None = None
    marker_start: str = ""
    marker_end: str = ""
    geometry_error: str = ""


@dataclass
class MarkerDefinition:
    """One marker referenced by a dependency arrowhead."""

    identifier: str
    visible: bool = True
    painted: bool = False


@dataclass
class ParsedPage:
    """Problem-investigation attributes found in one HTML page."""

    statement_seen: bool = False
    statement_text: str = ""
    annotations_seen: bool = False
    annotations_text: str = ""
    nodes: list[ProblemNode] = field(default_factory=list)
    dependencies: list[Dependency] = field(default_factory=list)
    markers: dict[str, MarkerDefinition] = field(default_factory=dict)
    statement_count: int = 0
    information_text: dict[str, str] = field(default_factory=lambda: {"known": "", "unknown": ""})
    visibility_errors: list[str] = field(default_factory=list)


# A static contract: unsupported visibility-changing CSS is refused, not guessed.
# The common skin/render/geometry gates remain responsible for appearance and paint bounds.
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
UNPAINTED_TAGS = {"head", "title", "desc", "defs", "metadata", "script", "style", "template", "symbol", "clippath", "mask", "marker"}
GEOMETRY_PROPERTIES = {
    "bottom",
    "cx",
    "cy",
    "d",
    "height",
    "inset",
    "left",
    "points",
    "r",
    "right",
    "rotate",
    "rx",
    "ry",
    "scale",
    "top",
    "transform",
    "transform-origin",
    "translate",
    "width",
    "x",
    "x1",
    "x2",
    "y",
    "y1",
    "y2",
}
CSS_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})[ \t\r\n\f]?|(.))", re.DOTALL)


def _css_text(source: str) -> str:
    def decode(match: re.Match[str]) -> str:
        if match[1] is None:
            return match[2]
        point = int(match[1], 16)
        return chr(point) if 0 < point <= 0x10FFFF and not 0xD800 <= point <= 0xDFFF else "\ufffd"
    return CSS_ESCAPE.sub(decode, re.sub(r"/\*.*?(?:\*/|$)", "", source, flags=re.DOTALL))


def _hides(properties: dict[str, str]) -> bool:
    for name, raw in properties.items():
        value = re.sub(r"\s*!\s*important\s*$", "", raw).strip().casefold()
        if name == "display" and value == "none":
            return True
        if name == "visibility" and value != "visible":
            return True
        if name in {"opacity", "fill-opacity", "stroke-opacity", "font-size"}:
            if value.startswith(("var(", "calc(")):
                return True
            try:
                numeric = float(re.sub(r"(?:%|px|em|rem)$", "", value))
                if not math.isfinite(numeric) or numeric <= 0:
                    return True
            except ValueError:
                pass
        if name == "color" and value in {"transparent", "none", "#0000", "#00000000"}:
            return True
        if name == "transform" and TRANSLATE.match(value):
            continue
        if name in {"mask", "clip-path", "filter", "transform", "translate", "scale", "rotate", "content-visibility"} and value not in {"none", "visible"}:
            return True
        if name == "all" or (name in {"display", "visibility"} and "var(" in value):
            return True
    return False


def _transparent(value: str) -> bool:
    value = re.sub(r"\s*!\s*important\s*$", "", value).strip().casefold()
    if value in {"none", "transparent"}:
        return True
    if re.fullmatch(r"#[0-9a-f]{3}0|#[0-9a-f]{6}00", value):
        return True
    match = re.fullmatch(r"(?:rgba?|hsla?)\((.*)\)", value)
    if match:
        channels = match[1].replace("/", ",").split(",")
        if len(channels) == 4 or "/" in match[1]:
            try:
                return float(channels[-1].strip().rstrip("%")) <= 0
            except ValueError:
                return True
    return False


def _invisible_stroke(properties: dict[str, str]) -> bool:
    if _transparent(properties.get("stroke", "black")):
        return True
    if "stroke-width" not in properties:
        return False
    value = re.sub(r"\s*!\s*important\s*$", "", properties["stroke-width"]).strip().casefold()
    try:
        width = float(value.removesuffix("px"))
        return not math.isfinite(width) or width <= 0
    except ValueError:
        return True  # Static width cannot be established.


def _drawable(tag: str, data: dict[str, str]) -> bool:
    if tag not in {"path", "line"} or not data.get("stroke") or _transparent(data["stroke"]):
        return False
    try:
        width = float(data.get("stroke-width", "1"))
        if not math.isfinite(width) or width <= 0:
            return False
        if tag == "line":
            points = [float(data.get(key, "0")) for key in ("x1", "y1", "x2", "y2")]
            return all(math.isfinite(n) for n in points) and points[:2] != points[2:]
    except ValueError:
        return False
    # Geometry and endpoint placement remain the common geometry gate's job.
    # Refuse missing or move-only paths: those cannot paint a connector.
    return bool(re.search(r"[LlHhVvCcSsQqTtAa]", data.get("d", "")))


def _paints_box(properties: dict[str, str]) -> bool:
    """Return whether a rectangle has a visible fill or outline."""
    fill_visible = not _transparent(properties.get("fill", "black"))
    stroke_visible = "stroke" in properties and not _invisible_stroke(properties)
    return fill_visible or stroke_visible


def _geometry_override(properties: dict[str, str]) -> bool:
    """Return whether CSS declarations can replace checked SVG geometry."""
    return bool(GEOMETRY_PROPERTIES & set(properties))


def _paints_marker_shape(tag: str, data: dict[str, str], properties: dict[str, str]) -> bool:
    """Return whether a marker child has visible paint and usable geometry."""
    fill_visible = tag != "line" and not _transparent(properties.get("fill", "black"))
    stroke_visible = "stroke" in properties and not _invisible_stroke(properties)
    if not fill_visible and not stroke_visible:
        return False
    if tag in {"path", "polygon", "polyline"}:
        return bool(data.get("d") if tag == "path" else data.get("points"))
    if tag in {"circle", "ellipse"}:
        try:
            return all(
                float(data[key]) > 0
                for key in (("r",) if tag == "circle" else ("rx", "ry"))
            )
        except (KeyError, ValueError):
            return False
    if tag == "rect":
        try:
            return float(data["width"]) > 0 and float(data["height"]) > 0
        except (KeyError, ValueError):
            return False
    if tag == "line":
        return bool(data.get("x1") and data.get("y1") and data.get("x2") and data.get("y2"))
    return False


def _declarations(source: str) -> dict[str, str]:
    return {name.strip().casefold(): value.strip() for part in _css_text(source).split(";") for name, sep, value in (part.partition(":"),) if sep}


def _translation(attrs: dict[str, str], style: dict[str, str]) -> tuple[float, float] | None:
    if "transform" in style:
        return None
    value = attrs.get("transform")
    if value is None:
        return 0.0, 0.0
    match = TRANSLATE.match(value)
    if not match:
        return None
    try:
        return float(match[1]), float(match[2] or "0")
    except ValueError:
        return None


def _path_endpoints(data: str) -> tuple[tuple[float, float], tuple[float, float]] | None:
    """Return the first point and final point of an SVG path."""
    tokens = PATH_TOKEN.findall(data)
    if re.sub(r"[\s,]+", "", "".join(tokens)) != re.sub(r"[\s,]+", "", data):
        return None

    arity = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}
    index = 0
    command = ""
    current = (0.0, 0.0)
    start: tuple[float, float] | None = None
    subpath = (0.0, 0.0)

    while index < len(tokens):
        token = tokens[index]
        if token.isalpha():
            command = token
            index += 1
            upper = command.upper()
            if start is not None and upper == "M":
                return None
            if start is None and upper != "M":
                return None
            if upper == "Z":
                if start is not None:
                    return None
                current = subpath
            continue
        if not command or command.upper() not in arity:
            return None
        count = arity[command.upper()]
        if count == 0 or index + count > len(tokens):
            return None
        try:
            values = [float(value) for value in tokens[index:index + count]]
        except ValueError:
            return None
        if any(not math.isfinite(value) for value in values):
            return None
        index += count
        upper = command.upper()
        relative = command.islower()
        if upper in {"M", "L", "T"}:
            x, y = values[-2], values[-1]
            current = (current[0] + x, current[1] + y) if relative else (x, y)
        elif upper == "H":
            current = (current[0] + values[0], current[1]) if relative else (values[0], current[1])
        elif upper == "V":
            current = (current[0], current[1] + values[0]) if relative else (current[0], values[0])
        elif upper in {"C", "S", "Q"}:
            x, y = values[-2], values[-1]
            current = (current[0] + x, current[1] + y) if relative else (x, y)
        elif upper == "A":
            x, y = values[-2], values[-1]
            current = (current[0] + x, current[1] + y) if relative else (x, y)
        if start is None:
            start = current
            subpath = current
        if upper == "M":
            command = "l" if relative else "L"
    return (start, current) if start is not None else None


def _line_endpoints(attrs: dict[str, str]) -> tuple[tuple[float, float], tuple[float, float]] | None:
    try:
        values = [float(attrs[key]) for key in ("x1", "y1", "x2", "y2")]
    except (KeyError, ValueError):
        return None
    if any(not math.isfinite(value) for value in values):
        return None
    return (values[0], values[1]), (values[2], values[3])


def _attached(point: tuple[float, float], box: Box) -> bool:
    px, py = point
    outside_x = max(box.x - px, 0.0, px - box.right)
    outside_y = max(box.y - py, 0.0, py - box.bottom)
    inside = min(px - box.x, box.right - px, py - box.y, box.bottom - py)
    return max(outside_x, outside_y) <= CONNECTOR_NODE_TOLERANCE and inside <= CONNECTOR_NODE_TOLERANCE


def _marker_reference(value: str) -> str | None:
    match = MARKER_REFERENCE.fullmatch(value)
    return match[2] if match else None


def _matches(tag: str, attrs: dict[str, str], selector: str) -> bool:
    # Conservatively match the last compound. Ignoring ancestor restrictions may
    # reject an uncertain rule; it cannot certify content hidden by that rule.
    compound = re.split(r"[\s>+~]+", selector.strip())[-1]
    compound = re.sub(r":[a-zA-Z-]+(?:\([^)]*\))?", "", compound)
    kind = re.match(r"^[a-zA-Z][\w-]*", compound)
    if kind and kind[0].casefold() != tag:
        return False
    if not set(re.findall(r"\.([\w-]+)", compound)) <= set(attrs.get("class", "").split()):
        return False
    if not set(re.findall(r"#([\w-]+)", compound)) <= {attrs.get("id", "")}:
        return False
    return set(re.findall(r"\[([\w-]+)", compound)) <= set(attrs)


class _Parser(HTMLParser):
    def __init__(self, source: str = "") -> None:
        super().__init__(convert_charrefs=True)
        self.page = ParsedPage()
        self.stack: list[dict] = []
        sheet = "\n".join(re.findall(r"<style\b[^>]*>(.*?)</style\s*>", source, re.I | re.S))
        self.hidden_text_selectors = [selector.strip() for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", _css_text(sheet)) if _transparent(_declarations(body).get("fill", "black")) for selector in selectors.split(",")]
        self.hidden_edge_selectors = [selector.strip() for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", _css_text(sheet)) if _invisible_stroke(_declarations(body)) for selector in selectors.split(",")]
        self.hidden_selectors = [selector.strip() for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", _css_text(sheet)) if _hides(_declarations(body)) for selector in selectors.split(",")]
        self.marker_selectors = [
            selector.strip()
            for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", _css_text(sheet))
            if {"marker", "marker-start", "marker-end"} & set(_declarations(body))
            for selector in selectors.split(",")
        ]
        self.geometry_selectors = [
            selector.strip()
            for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", _css_text(sheet))
            if _geometry_override(_declarations(body))
            for selector in selectors.split(",")
        ]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = {name.casefold(): value or "" for name, value in reversed(attrs)}
        if len(data) != len(attrs):
            self.page.visibility_errors.append(f"duplicate attributes on line {self.getpos()[0]}")
        parent = self.stack[-1] if self.stack else {}
        style = _declarations(data.get("style", ""))
        paint = {**parent.get("paint", {}), **data, **style}
        parent_offset = parent.get("offset", (0.0, 0.0))
        step = _translation(data, style)
        offset = None if parent_offset is None or step is None else (parent_offset[0] + step[0], parent_offset[1] + step[1])
        visible = parent.get("visible", True) and tag not in UNPAINTED_TAGS and "hidden" not in data and not _hides(paint) and not any(_matches(tag, data, selector) for selector in self.hidden_selectors)
        locally_visible = "hidden" not in data and not _hides(paint) and not any(_matches(tag, data, selector) for selector in self.hidden_selectors)
        in_svg = tag == "svg" or parent.get("svg", False)
        frame = {"tag": tag, "attrs": data, "visible": visible, "svg": in_svg, "text": tag in {"text", "tspan", "textpath"} or parent.get("text", False), "paint": paint, "unpainted_text": parent.get("unpainted_text", False) or any(_matches(tag, data, selector) for selector in self.hidden_text_selectors), "offset": offset}
        if tag == "marker":
            identifier = data.get("id", "")
            marker = MarkerDefinition(identifier=identifier, visible=locally_visible)
            if identifier in self.page.markers:
                marker.visible = False
            else:
                self.page.markers[identifier] = marker
            frame["marker"] = marker
        marker_owner = next((row["marker"] for row in reversed(self.stack) if "marker" in row), None)
        if (
            marker_owner is not None
            and marker_owner.visible
            and locally_visible
            and _paints_marker_shape(tag, data, paint)
        ):
            marker_owner.painted = True
        if "data-problem-statement" in data:
            self.page.statement_seen = True
            self.page.statement_count += 1
        if "data-problem-annotations" in data:
            self.page.annotations_seen = True
        if "data-problem-question" in data:
            node = ProblemNode(identifier=data.get("data-problem-question", ""), kind=data.get("data-problem-kind", ""), known=data.get("data-problem-known", ""), unknown=data.get("data-problem-unknown", ""), focal=data.get("data-problem-focal", "").casefold() == "true", line=self.getpos()[0])
            self.page.nodes.append(node)
            frame["node"] = node
        if tag == "rect":
            owner = next((row["node"] for row in reversed(self.stack) if "node" in row), None)
            if owner is not None and owner.box is None and not owner.box_error:
                if _geometry_override(style) or any(
                    _matches(tag, data, selector) for selector in self.geometry_selectors
                ):
                    owner.box_error = "node box geometry styles must use element attributes"
                elif not visible or not _paints_box(paint):
                    owner.box_error = "node box is not visible"
                else:
                    try:
                        x, y, width, height = (float(data[key]) for key in ("x", "y", "width", "height"))
                    except (KeyError, ValueError):
                        owner.box_error = "node box needs numeric x, y, width and height"
                    else:
                        if offset is None:
                            owner.box_error = "node box has an unsupported transform"
                        elif not all(math.isfinite(value) for value in (x, y, width, height)) or width <= 0 or height <= 0:
                            owner.box_error = "node box needs finite positive geometry"
                        else:
                            owner.box = Box(x + offset[0], y + offset[1], width, height)
        if "data-problem-from" in data or "data-problem-to" in data:
            if any(_matches(tag, data, selector) for selector in self.marker_selectors):
                self.page.visibility_errors.append(
                    f"dependency marker styles must use element attributes on line {self.getpos()[0]}"
                )
            if not _drawable(tag, paint) or any(_matches(tag, data, selector) for selector in self.hidden_edge_selectors):
                self.page.visibility_errors.append(f"dependency needs a drawable connector on line {self.getpos()[0]}")
            endpoints = _line_endpoints(data) if tag == "line" else _path_endpoints(data.get("d", "")) if tag == "path" else None
            geometry_error = ""
            if _geometry_override(style) or any(
                _matches(tag, data, selector) for selector in self.geometry_selectors
            ):
                geometry_error = "connector geometry styles must use element attributes"
            elif endpoints is None:
                geometry_error = "connector geometry cannot be parsed"
            elif offset is None:
                geometry_error = "connector has an unsupported transform"
            start, end = endpoints if endpoints is not None else (None, None)
            if start is not None and offset is not None:
                start = (start[0] + offset[0], start[1] + offset[1])
                end = (end[0] + offset[0], end[1] + offset[1])
            self.page.dependencies.append(Dependency(source=data.get("data-problem-from", ""), target=data.get("data-problem-to", ""), line=self.getpos()[0], start=start, end=end, marker_start=paint.get("marker-start", ""), marker_end=paint.get("marker-end", ""), geometry_error=geometry_error))
        if not visible and any(key in data for key in ("data-problem-question", "data-problem-from", "data-problem-to")):
            self.page.visibility_errors.append(f"hidden declaration on line {self.getpos()[0]}")
        if tag not in VOID_TAGS:
            self.stack.append(frame)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index]["tag"] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data: str) -> None:
        if not self.stack or not data.strip():
            return
        top = self.stack[-1]
        if not top["visible"] or (top["svg"] and (not top["text"] or top["unpainted_text"] or _transparent(top["paint"].get("fill", "black")))):
            return
        attrs = [frame["attrs"] for frame in self.stack]
        if any("data-problem-statement" in row for row in attrs):
            self.page.statement_text += " " + data.strip()
        if any("data-problem-annotations" in row for row in attrs):
            self.page.annotations_text += " " + data.strip()
            for row in attrs:
                kind = row.get("data-problem-information")
                if kind in {"known", "unknown"}:
                    self.page.information_text[kind] += " " + data.strip()
        for frame in self.stack:
            if "node" in frame:
                frame["node"].text += " " + data.strip()


def _has_cycle(nodes: set[str], dependencies: list[Dependency]) -> bool:
    graph: dict[str, set[str]] = defaultdict(set)
    for dependency in dependencies:
        graph[dependency.source].add(dependency.target)

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node: str) -> bool:
        if node in visiting:
            return True
        if node in visited:
            return False
        visiting.add(node)
        for target in graph.get(node, set()):
            if visit(target):
                return True
        visiting.remove(node)
        visited.add(node)
        return False

    return any(visit(node) for node in nodes)


def verify(source: str, *, source_name: str = "example") -> list[str]:
    """Return every violated problem-investigation topology rule."""
    errors: list[str] = []
    if not source.strip():
        return [f"{source_name}: empty HTML source"]

    parser = _Parser(source)
    parser.feed(source)
    parser.close()
    page = parser.page
    errors.extend(f"{source_name}: {error}" for error in page.visibility_errors)
    if page.statement_count != 1:
        errors.append(f"{source_name}: expected exactly one normalized problem statement; found {page.statement_count}")

    if not page.statement_seen or not page.statement_text.strip():
        errors.append(
            f"{source_name}: missing normalized problem statement "
            "(data-problem-statement with visible text)"
        )
    if not page.annotations_seen or not all(page.information_text.values()):
        errors.append(
            f"{source_name}: missing visible known/unknown annotations "
            "(data-problem-annotations with visible text)"
        )

    identifiers = [node.identifier for node in page.nodes]
    duplicates = sorted(
        identifier
        for identifier, count in Counter(identifiers).items()
        if identifier and count > 1
    )
    for identifier in duplicates:
        errors.append(f"{source_name}: duplicate question ID {identifier}")

    for node in page.nodes:
        if not node.text.strip():
            errors.append(f"{source_name}: hidden declaration or empty question {node.identifier}")
        if not QUESTION_ID.fullmatch(node.identifier):
            errors.append(
                f"{source_name}: invalid question ID {node.identifier!r} on line {node.line}"
            )
        if node.kind not in {"question", "integration"}:
            errors.append(
                f"{source_name}: unsupported question kind {node.kind or 'missing'} "
                f"for {node.identifier or 'unknown'} on line {node.line}"
            )
        if not node.known.strip():
            errors.append(
                f"{source_name}: {node.identifier or 'unknown'} is missing known information"
            )
        if not node.unknown.strip():
            errors.append(
                f"{source_name}: {node.identifier or 'unknown'} is missing unknown information"
            )
        if node.box_error:
            errors.append(
                f"{source_name}: {node.identifier or 'unknown'} {node.box_error}"
            )
        elif node.box is None:
            errors.append(
                f"{source_name}: {node.identifier or 'unknown'} has no visible node box"
            )

    questions = [node for node in page.nodes if node.kind == "question"]
    integrations = [node for node in page.nodes if node.kind == "integration"]
    if not 3 <= len(questions) <= 6:
        errors.append(
            f"{source_name}: expected 3-6 investigation questions; found {len(questions)}"
        )
    if len(integrations) != 1:
        errors.append(
            f"{source_name}: expected exactly one integration question; found "
            f"{len(integrations)}"
        )

    focal = [node for node in page.nodes if node.focal]
    if len(focal) != 1 or len(integrations) != 1 or focal[0] is not integrations[0]:
        errors.append(
            f"{source_name}: expected exactly one focal integration question; "
            f"found {len(focal)} focal nodes"
        )

    if not 1 <= len(page.dependencies) <= 9:
        errors.append(
            f"{source_name}: expected 1-9 unique dependencies; found "
            f"{len(page.dependencies)}"
        )
    dependency_keys = [
        (dependency.source, dependency.target) for dependency in page.dependencies
    ]
    duplicate_dependencies = sorted(
        pair for pair, count in Counter(dependency_keys).items() if count > 1
    )
    for source_id, target_id in duplicate_dependencies:
        errors.append(
            f"{source_name}: duplicate dependency {source_id} -> {target_id}"
        )

    nodes_by_id = {node.identifier: node for node in page.nodes if node.identifier}
    node_ids = set(nodes_by_id)
    valid_dependencies: list[Dependency] = []
    for dependency in page.dependencies:
        if not dependency.source or dependency.source not in node_ids:
            errors.append(
                f"{source_name}: unknown dependency endpoint "
                f"{dependency.source or 'missing'} on line {dependency.line}"
            )
        if not dependency.target or dependency.target not in node_ids:
            errors.append(
                f"{source_name}: unknown dependency endpoint "
                f"{dependency.target or 'missing'} on line {dependency.line}"
            )
        if dependency.source in node_ids and dependency.target in node_ids:
            valid_dependencies.append(dependency)
        marker_values = [
            value
            for value in (dependency.marker_start, dependency.marker_end)
            if value.strip().casefold() not in {"", "none"}
        ]
        if len(marker_values) != 1:
            errors.append(
                f"{source_name}: dependency {dependency.source} -> {dependency.target} "
                f"needs exactly one arrowhead on line {dependency.line}"
            )
            continue
        marker_identifier = _marker_reference(marker_values[0])
        if marker_identifier is None:
            errors.append(
                f"{source_name}: dependency {dependency.source} -> {dependency.target} "
                f"has invalid arrowhead reference {marker_values[0]!r} on line {dependency.line}"
            )
            continue
        marker = page.markers.get(marker_identifier)
        if marker is None:
            errors.append(
                f"{source_name}: dependency {dependency.source} -> {dependency.target} "
                f"missing marker #{marker_identifier} on line {dependency.line}"
            )
            continue
        if not marker.visible:
            errors.append(
                f"{source_name}: dependency {dependency.source} -> {dependency.target} "
                f"marker #{marker_identifier} is not visible on line {dependency.line}"
            )
            continue
        if not marker.painted:
            errors.append(
                f"{source_name}: dependency {dependency.source} -> {dependency.target} "
                f"marker #{marker_identifier} does not paint a shape on line {dependency.line}"
            )
            continue
        if dependency.geometry_error:
            errors.append(
                f"{source_name}: dependency {dependency.source} -> {dependency.target} "
                f"{dependency.geometry_error} on line {dependency.line}"
            )
            continue
        if dependency.source not in nodes_by_id or dependency.target not in nodes_by_id:
            continue
        source_box = nodes_by_id[dependency.source].box
        target_box = nodes_by_id[dependency.target].box
        if source_box is None or target_box is None:
            continue
        if dependency.marker_end.strip().casefold() not in {"", "none"}:
            tail, head = dependency.start, dependency.end
        else:
            tail, head = dependency.end, dependency.start
        if tail is None or head is None:
            errors.append(
                f"{source_name}: dependency {dependency.source} -> {dependency.target} "
                f"has no measurable endpoints on line {dependency.line}"
            )
            continue
        if not _attached(tail, source_box):
            errors.append(
                f"{source_name}: dependency {dependency.source} -> {dependency.target} "
                f"tail does not join {dependency.source} on line {dependency.line}"
            )
        if not _attached(head, target_box):
            errors.append(
                f"{source_name}: dependency {dependency.source} -> {dependency.target} "
                f"arrowhead does not join {dependency.target} on line {dependency.line}"
            )

    incoming = Counter(dependency.target for dependency in valid_dependencies)
    if not any(count >= 2 for count in incoming.values()):
        errors.append(
            f"{source_name}: no question consumes findings from two incoming dependencies"
        )

    if _has_cycle(node_ids, valid_dependencies):
        errors.append(f"{source_name}: dependency cycle found")
    else:
        parents: dict[str, set[str]] = defaultdict(set)
        for dependency in valid_dependencies:
            parents[dependency.target].add(dependency.source)
        depths: dict[str, int] = {}
        def depth(identifier: str) -> int:
            if identifier not in depths:
                depths[identifier] = 1 + max((depth(parent) for parent in parents[identifier]), default=0)
            return depths[identifier]
        if max((depth(identifier) for identifier in node_ids), default=0) > 4:
            errors.append(f"{source_name}: exceeds four dependency ranks")
        if len(integrations) == 1:
            reached = {integrations[0].identifier}
            pending = list(reached)
            while pending:
                for parent in parents[pending.pop()]:
                    if parent not in reached:
                        reached.add(parent)
                        pending.append(parent)
            for question in questions:
                if question.identifier not in reached:
                    errors.append(f"{source_name}: {question.identifier} findings do not reach integration")

    for integration in integrations:
        outgoing = [
            dependency
            for dependency in valid_dependencies
            if dependency.source == integration.identifier
        ]
        if outgoing:
            errors.append(
                f"{source_name}: integration question {integration.identifier} "
                "has outgoing dependencies"
            )

    return errors


def _paths(args: argparse.Namespace) -> list[Path]:
    paths = [Path(value) for value in args.files]
    if args.all:
        paths.append(EXAMPLE)
    return paths


def _configure_stdout_errors() -> None:
    """Escape stdout paths a legacy Windows codepage cannot encode (#634)."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(errors="backslashreplace")


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    _configure_stdout_errors()
    parser = argparse.ArgumentParser(
        description="Verify problem-investigation decomposition topology."
    )
    parser.add_argument("files", nargs="*", help="HTML files to verify")
    parser.add_argument("--all", action="store_true", help="verify the shipped example")
    args = parser.parse_args(argv)
    paths = _paths(args)
    if not paths:
        parser.error("provide at least one HTML file or --all")

    failed = False
    for path in paths:
        source = path.read_text(encoding="utf-8")
        errors = verify(source, source_name=str(path))
        if errors:
            failed = True
            for error in errors:
                print(f"ERROR: {error}", file=sys.stderr)
        else:
            print(f"OK {path}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
