#!/usr/bin/env python3
"""Extract a normalized intermediate representation (IR) from Mermaid text.

Trust boundary: this program parses bounded text. It never evaluates, renders,
fetches, or executes Mermaid, JavaScript, URLs, directives, or label content.
Every label and directive value is untrusted data. Click targets and styling are
counted and discarded; retained labels are emitted only as inert text.

Supported grammars are flowchart/graph, sequenceDiagram, stateDiagram-v2 (or
its older stateDiagram header), erDiagram, quadrantChart, sankey-beta
(the ``sankey`` header is the same grammar), classDiagram (or its
classDiagram-v2 header), and gitGraph. Inputs may be .mmd, .mermaid, or
Markdown files containing fenced ``mermaid`` blocks.

Usage:
    python3 mermaid_extract.py <file> [--diagram N|all] [--json]
                               [--max-rows N] [--out PATH]

Exit codes: 0 success, 2 unreadable, unsupported, malformed, or over limits.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import re
import sys
from dataclasses import asdict, dataclass, field
from decimal import Context, Decimal, Inexact, InvalidOperation, localcontext
from pathlib import Path
from typing import Any, NoReturn


MAX_SOURCE_BYTES = 4 * 1024 * 1024
MAX_NODES = 2000
MAX_EDGES = 5000
# Hard stop for quadrantChart points, matching the flowchart node bound so a
# pasted blob cannot grow without limit. The Quadrant type's own guidance is
# the lower recommended count below; extras are kept and noted, not truncated.
MAX_POINTS = 2000
RECOMMENDED_QUADRANT_POINTS = 12
# Sankey type budget (references/type-sankey.md). Extract keeps a larger chart
# and the digest marks it OVER; the type splits rather than the extractor.
RECOMMENDED_SANKEY_NODES = 8
RECOMMENDED_SANKEY_FLOWS = 12
SANKEY_COLUMNS = 3
# Git graph budgets from type-git-graph.md. Lane and commit counts outside the
# type's range are kept and noted; the hard stops match the flowchart node
# bound so a pasted blob cannot grow without limit.
RECOMMENDED_GIT_LANES = 5
RECOMMENDED_GIT_LANES_MIN = 2
RECOMMENDED_GIT_COMMITS_MAX = 16
RECOMMENDED_GIT_COMMITS_MIN = 4
MAX_GIT_LANES = 2000
MAX_GIT_COMMITS = 2000
# Objects the gitGraph config walk enters while looking for mainBranchName.
# Real %%{init}%% and frontmatter values are a few objects deep. The walk
# recurses once per object; the cap keeps a pasted brace tower on the
# recursion budget and exits 2 with a named limit.
MAX_GIT_CONFIG_DEPTH = 32
# One logical flowchart statement, whether it spans lines or shares a line
# with others. Real statements are a few hundred characters at most; the cap
# keeps per-statement parsing work bounded.
MAX_STATEMENT_CHARS = 4096
# Sequence `autonumber` start and step. Mermaid numbers steps with JS numbers,
# which stay exact up to 15 digits. Checking the length first also keeps the
# error the same on Pythons with and without an int-from-string digit limit.
MAX_AUTONUMBER_DIGITS = 15
SUPPORTED_KINDS = (
    "flowchart, sequenceDiagram, stateDiagram-v2, erDiagram, quadrantChart, "
    "sankey-beta, classDiagram, gitGraph"
)
UNSUPPORTED_KINDS = {
    "pie",
    "mindmap",
    "timeline",
    "c4context",
    "gantt",
    "journey",
}
MARKDOWN_SUFFIXES = {".md", ".markdown", ".mdown", ".mkd"}
MERMAID_SUFFIXES = {".mmd", ".mermaid"}
# ER entity names start with a letter (any script) or underscore. The regex
# shapes the token; _er_name enforces the first character, because \w also
# matches non-decimal numerals such as "²" and "½" that \d does not exclude.
ER_IDENTIFIER = r"[^\W\d][\w.-]*"


def _er_name(name: str) -> bool:
    return name[:1] == "_" or name[:1].isalpha()


# A quoted ER name may hold spaces and any character except these, as in
# Mermaid's ER lexer. Mermaid drops the quotes to get the entity name.
ER_QUOTED_NAME = r'"[^"%\r\n\v\b\\]+"'
ER_NAME = rf"(?:{ER_QUOTED_NAME}|{ER_IDENTIFIER})"

# Mermaid's ER cardinality tokens, each with the symbol it draws at the
# (left, right) end of a relationship. Mermaid reads the words as
# case-insensitive aliases for the symbols.
_ER_ZERO_OR_ONE = ("|o", "o|")
_ER_ONLY_ONE = ("||", "||")
_ER_ZERO_OR_MORE = ("}o", "o{")
_ER_ONE_OR_MORE = ("}|", "|{")
ER_CARDINALITIES = {
    "|o": _ER_ZERO_OR_ONE,
    "o|": _ER_ZERO_OR_ONE,
    "zero or one": _ER_ZERO_OR_ONE,
    "one or zero": _ER_ZERO_OR_ONE,
    "||": _ER_ONLY_ONE,
    "1": _ER_ONLY_ONE,
    "one": _ER_ONLY_ONE,
    "only one": _ER_ONLY_ONE,
    "}o": _ER_ZERO_OR_MORE,
    "o{": _ER_ZERO_OR_MORE,
    "0+": _ER_ZERO_OR_MORE,
    "many": _ER_ZERO_OR_MORE,
    "many(0)": _ER_ZERO_OR_MORE,
    "zero or more": _ER_ZERO_OR_MORE,
    "zero or many": _ER_ZERO_OR_MORE,
    "}|": _ER_ONE_OR_MORE,
    "|{": _ER_ONE_OR_MORE,
    "1+": _ER_ONE_OR_MORE,
    "many(1)": _ER_ONE_OR_MORE,
    "one or more": _ER_ONE_OR_MORE,
    "one or many": _ER_ONE_OR_MORE,
    "u": ("u", "u"),
}
# Identifying relationships draw solid (`--`), non-identifying ones dashed (`..`).
ER_IDENTIFICATIONS = {
    "--": "--",
    "to": "--",
    "..": "..",
    ".-": "..",
    "-.": "..",
    "optionally to": "..",
}
# Mermaid reads `1` as a cardinality only right before a link or before a
# spaced word, and `u` (its MD_PARENT end) only right before `.`, `-` or `|`.
_ER_TOKEN_CONTEXT = {
    "1": r"1(?=\s+[A-Za-z_\"'0-9]|--|\.\.|\.-|-\.)",
    "u": r"u(?=[.|-])",
}


def _er_tokens(tokens: dict[str, object]) -> str:
    """Return a regex alternation over tokens, longest first like Mermaid's lexer.

    As in Mermaid (jison), a token that ends in a word character must end at a
    word boundary, so `to` does not match the start of `tomany`. Mermaid ignores
    only ASCII case, so `(?a:...)` keeps `İ` and `ı` from matching `i`.
    """
    ordered = sorted(tokens, key=len, reverse=True)
    return "|".join(
        _ER_TOKEN_CONTEXT.get(token, "(?a:" + re.escape(token) + (r"\b" if token[-1].isalnum() else "") + ")")
        for token in ordered
    )


ER_CARDINALITY = _er_tokens(ER_CARDINALITIES)
ER_IDENTIFICATION = _er_tokens(ER_IDENTIFICATIONS)


def _er_entity(token: str) -> str | None:
    """Return the entity name of an ER name token, or None if it is not one."""
    if token.startswith('"'):
        return token[1:-1]
    return token if _er_name(token) else None


def _configure_stdout_utf8() -> None:
    """Emit digests as UTF-8 even when Windows selects a legacy codepage."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8", errors="strict")


class ExtractError(Exception):
    """An input the extractor refuses. `main()` reports it and exits 2."""


def _fail(message: str) -> NoReturn:
    raise ExtractError(message)


@dataclass
class Node:
    id: str
    label: str = ""
    shape: str = "rect"
    parent: str | None = None
    depth: int = 0
    container: bool = False
    children: list[str] = field(default_factory=list)
    fields: list[str] = field(default_factory=list)
    # Class diagrams only. JSON omits the key on every other grammar.
    stereotype: str = ""
    in_degree: int = 0
    out_degree: int = 0


@dataclass
class Edge:
    id: str
    source: str
    target: str
    label: str = ""
    style: str = "solid"
    arrowhead: str = "arrow"
    bidirectional: bool = False
    undirected: bool = False
    # Class-diagram relationship IR. Empty on the other grammars; JSON omits
    # these keys then. ``kind`` uses PlantUML's vocabulary (inheritance,
    # composition, aggregation, association). ``navigable`` is the plain-head
    # end of a diamond that also has an arrow, in post-swap coordinates.
    kind: str = ""
    source_cardinality: str = ""
    target_cardinality: str = ""
    navigable: str = ""
    order: int = 0


@dataclass
class Diagram:
    index: int
    kind: str
    source_line: int
    direction: str = "TD"
    nodes: list[Node] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    fragments: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # Sequence `autonumber` directives: step numbers are content, prose cites them.
    autonumber: list[dict[str, Any]] = field(default_factory=list)
    # quadrantChart IR. Empty on the other grammars; JSON omits these keys then.
    title: str = ""
    x_axis: dict[str, str] = field(default_factory=lambda: {"low": "", "high": ""})
    y_axis: dict[str, str] = field(default_factory=lambda: {"low": "", "high": ""})
    quadrants: dict[str, str] = field(
        default_factory=lambda: {"1": "", "2": "", "3": "", "4": ""}
    )
    points: list[dict[str, Any]] = field(default_factory=list)
    # Sankey IR. Empty on the other grammars; JSON omits flows then.
    flows: list[dict[str, Any]] = field(default_factory=list)
    sankey_metrics: dict[str, dict[str, Any]] = field(default_factory=dict)
    sankey_stages: int = 0
    sankey_repeats: int = 0
    sankey_source_total: str = "0"
    sankey_sink_total: str = "0"
    # gitGraph IR. Empty on the other grammars; JSON omits these keys then.
    lanes: list[dict[str, Any]] = field(default_factory=list)
    commits: list[dict[str, Any]] = field(default_factory=list)
    discarded: dict[str, int] = field(
        default_factory=lambda: {"style_directives": 0, "click_handlers": 0, "config_directives": 0}
    )
    _nodes_by_id: dict[str, Node] = field(default_factory=dict, init=False, repr=False)
    _state_descriptions: dict[str, list[str]] = field(default_factory=dict, init=False, repr=False)
    # Bare class name → package-qualified ids. Class diagrams only.
    _class_bare_names: dict[str, list[str]] = field(default_factory=dict, init=False, repr=False)
    # Ids of every ``class`` declared inside a namespace, collected before any
    # edge resolves, so declaration order cannot change where an edge lands.
    _class_declared: dict[str, None] = field(default_factory=dict, init=False, repr=False)

    @property
    def node_map(self) -> dict[str, Node]:
        return self._nodes_by_id

    def add_node(
        self,
        node_id: str,
        label: str = "",
        shape: str = "",
        parent: str | None = None,
        container: bool = False,
    ) -> Node:
        existing = self._nodes_by_id.get(node_id)
        if existing is not None:
            if label and (label != node_id or existing.label == existing.id):
                existing.label = label
                if label != node_id:
                    self._state_descriptions.pop(node_id, None)
            if shape:
                existing.shape = shape
            if parent is not None and existing.parent is None:
                existing.parent = parent
                existing.depth = self._depth_for(parent)
                self._attach(parent, node_id)
            existing.container = existing.container or container
            return existing
        if len(self.nodes) >= MAX_NODES:
            _fail(f"node limit exceeded (max {MAX_NODES})")
        node = Node(
            id=node_id,
            label=label or node_id,
            shape=shape or "rect",
            parent=parent,
            depth=self._depth_for(parent),
            container=container,
        )
        self.nodes.append(node)
        self._nodes_by_id[node_id] = node
        if parent is not None:
            self._attach(parent, node_id)
        return node

    def _depth_for(self, parent: str | None) -> int:
        if parent is None:
            return 0
        parent_node = self._nodes_by_id.get(parent)
        return (parent_node.depth + 1) if parent_node is not None else 1

    def _attach(self, parent: str, child: str) -> None:
        parent_node = self._nodes_by_id.get(parent)
        if parent_node is not None and child not in parent_node.children:
            parent_node.children.append(child)
            parent_node.container = True

    def add_edge(
        self,
        source: str,
        target: str,
        label: str = "",
        style: str = "solid",
        arrowhead: str = "arrow",
        bidirectional: bool = False,
        undirected: bool = False,
        kind: str = "",
        source_cardinality: str = "",
        target_cardinality: str = "",
        navigable: str = "",
    ) -> Edge:
        if len(self.edges) >= MAX_EDGES:
            _fail(f"edge limit exceeded (max {MAX_EDGES})")
        edge = Edge(
            id=f"e{len(self.edges) + 1}",
            source=source,
            target=target,
            label=label,
            style=style,
            arrowhead=arrowhead,
            bidirectional=bidirectional,
            undirected=undirected,
            kind=kind,
            source_cardinality=source_cardinality,
            target_cardinality=target_cardinality,
            navigable=navigable,
            order=len(self.edges) + 1,
        )
        self.edges.append(edge)
        return edge


@dataclass
class SourceBlock:
    index: int
    text: str
    source_line: int


def _mermaid_entity_references(text: str) -> str:
    """Rewrite Mermaid ``#nnn;`` and ``#name;`` codes as HTML character references."""

    def entity_reference(match: re.Match[str]) -> str:
        entity = match.group(1)
        if entity.isdecimal():
            try:
                codepoint = int(entity, 10)
            except ValueError:
                return match.group(0)
            if not 0 < codepoint <= 0x10FFFF or 0xD800 <= codepoint <= 0xDFFF:
                return match.group(0)
            return f"&#{entity};"
        if entity + ";" in html.entities.html5:
            return f"&{entity};"
        return match.group(0)

    return re.sub(r"(?<!&)#([0-9]+|[A-Za-z][A-Za-z0-9]*);", entity_reference, text)


# Angle brackets are common label text: `x < 5 && y > 3`, `List<Order>`, and
# `GET /users/<id>`. The name alone does not show whether `<code>` is markup or
# a placeholder, so a tag needs an attribute or its closing tag in the label.
# A quoted attribute value can hold brackets. Everything else stops at the next
# one, and a comment without an end takes the rest of the label, which keeps
# unterminated "<" and "<!--" runs linear.
_LABEL_TAG = re.compile(
    r"<!--.*?(?P<comment_end>-->|\Z)"
    r"|<(?P<close>/?)(?P<name>[A-Za-z][\w:-]*)(?P<words>(?:\s+[\w:-]+)*)"
    r"(?:(?P<value>\s+[\w:-]+\s*=)(?:(?:'[^']*'|\"[^\"]*\"|[^<>'\"])*|[^<>]*)|\s*/?)>",
    re.DOTALL,
)
# Mermaid's own formatting tags, and tags that HTML lets authors leave open,
# need neither. They match in lowercase only, so `Box<B>` stays text.
_BARE_LABEL_TAGS = frozenset(
    "b br del em hr i ins li p s strike strong sub sup u wbr".split()
)
# Attributes that HTML allows without a value. Any other lone word is text, as
# in `a<b and c>d` or `<user id>`.
_BOOLEAN_ATTRIBUTES = frozenset(
    "autoplay checked compact controls disabled hidden inert loop muted nowrap open reversed".split()
)


def _strip_label_tags(text: str) -> str:
    """Drop HTML tags and comments; keep any other angle-bracket text."""
    closed = {tag["name"].lower() for tag in _LABEL_TAG.finditer(text) if tag["close"]}

    def replace(tag: re.Match[str]) -> str:
        name = tag["name"]
        if name is None:
            return "" if tag["comment_end"] else tag[0]
        if not _BOOLEAN_ATTRIBUTES.issuperset(tag["words"].lower().split()):
            return tag[0]
        is_tag = tag["value"] or name in _BARE_LABEL_TAGS or name.lower() in closed
        return "" if is_tag else tag[0]

    return _LABEL_TAG.sub(replace, text)


def clean_label(value: str) -> str:
    """Flatten Mermaid label markup without interpreting it."""
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'`":
        text = text[1:-1]
    if text.startswith("`") and text.endswith("`"):
        text = text[1:-1]
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = _strip_label_tags(text)
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
    text = re.sub(r"__(.*?)__", r"\1", text)
    text = re.sub(r"(?<!\w)[*_](.*?)[*_](?!\w)", r"\1", text)
    text = text.replace("\\\"", '"').replace("\\'", "'")
    text = _mermaid_entity_references(text)
    text = html.unescape(text)
    return "\n".join(part.strip() for part in text.splitlines()).strip()


def _read_bounded(path: Path) -> str:
    try:
        with path.open("rb") as source:
            data = source.read(MAX_SOURCE_BYTES + 1)
    except OSError as error:
        _fail(f"{path}: {error}")
    if len(data) > MAX_SOURCE_BYTES:
        _fail(
            f"source exceeds the {MAX_SOURCE_BYTES // (1024 * 1024)} MiB limit"
        )
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        _fail(f"{path.name}: source is not valid UTF-8 text")


def load_blocks(path: Path) -> list[SourceBlock]:
    suffix = path.suffix.casefold()
    if suffix not in MERMAID_SUFFIXES | MARKDOWN_SUFFIXES:
        _fail(f"{path.name}: not a Mermaid file")
    source = _read_bounded(path)
    if suffix in MERMAID_SUFFIXES:
        return [SourceBlock(0, source, 1)]

    blocks: list[SourceBlock] = []
    lines = source.splitlines()
    start: int | None = None
    fence = ""
    content: list[str] = []
    capture = False
    for line_number, line in enumerate(lines, 1):
        if start is None:
            match = re.match(r"^\s*(`{3,}|~{3,})(.*)$", line)
            if (match and not (match.group(1)[0] == "`" and "`" in match.group(2))
                    and (match.group(2).strip().casefold() == "mermaid"
                         or re.match(r"^ {0,3}[`~]", line))):
                start = line_number + 1
                fence = match.group(1)
                capture = match.group(2).strip().casefold() == "mermaid"
                content = []
            continue
        if (re.match(rf"^\s*{re.escape(fence[0])}{{{len(fence)},}}\s*$", line)
                and (capture or re.match(r"^ {0,3}[`~]", line))):
            if capture:
                blocks.append(SourceBlock(len(blocks), "\n".join(content), start))
            start = None
            fence = ""
            content = []
        elif capture:
            content.append(line)
    if start is not None and capture:
        _fail(f"{path.name}: unterminated mermaid fence starting at line {start - 1}")
    if not blocks:
        _fail(f"{path.name}: no fenced mermaid block found")
    return blocks


FRONTMATTER_MAX_LINES = 40


def _frontmatter_end(lines: list[str]) -> int:
    """Return the last line index of a leading `---` frontmatter block, or -1."""
    first = next(
        (index for index, line in enumerate(lines) if line.strip()),
        None,
    )
    if first is None or lines[first].strip() != "---":
        return -1
    limit = min(len(lines), first + FRONTMATTER_MAX_LINES + 1)
    for index in range(first + 1, limit):
        if lines[index].strip() == "---":
            return index
    return -1


def _prepared_lines(block: SourceBlock) -> tuple[list[tuple[int, str]], int]:
    """Blank out comments and config, returning the lines and the number of config directives."""
    prepared: list[tuple[int, str]] = []
    in_directive = False
    lines = block.text.splitlines()
    frontmatter_end = _frontmatter_end(lines)
    config_directives = 1 if frontmatter_end >= 0 else 0
    for offset, raw in enumerate(lines):
        line_number = block.source_line + offset
        stripped = raw.strip()
        if offset <= frontmatter_end:
            # Mermaid's `--- title: ... ---` frontmatter is source config; the
            # redraw discards it the same way it discards `%%{init}%%`.
            prepared.append((line_number, ""))
            continue
        if in_directive:
            if "}%%" in stripped:
                in_directive = False
            prepared.append((line_number, ""))
            continue
        if stripped.startswith("%%{"):
            config_directives += 1
            if "}%%" not in stripped:
                in_directive = True
            prepared.append((line_number, ""))
            continue
        if stripped.startswith("%%"):
            prepared.append((line_number, ""))
            continue
        prepared.append((line_number, raw.rstrip()))
    return prepared, config_directives


FLOWCHART_HEADER = re.compile(
    r"^\s*(flowchart-elk|flowchart|graph)"
    r"(?:[ \t]+(TD|TB|LR|RL|BT)\b|[ \t]+([<>^v])(?![\w-])|$)",
    re.I,
)
ARROW_DIRECTIONS = {"<": "RL", ">": "LR", "^": "BT", "v": "TB"}
# `gitGraph`, `gitGraph:`, and `gitGraph LR:` / `TB:` / `BT:`. A statement may
# follow the header on the same line. Anything else after the keyword is not
# this grammar (`gitGraph TD:` is not a direction Mermaid accepts).
_GIT_HEADER = re.compile(
    r"""
    ^\s*gitGraph(?![\w-])
    (?:
        \s+(?P<dir>LR|TB|BT)\s*:
        | \s*:
    )?
    \s*
    (?P<tail>.*)$
    """,
    re.IGNORECASE | re.VERBOSE,
)
_GIT_STATEMENT_START = re.compile(
    r"(?i)(?:cherry-pick|checkout|commit|branch|merge|switch|accTitle|accDescr|title)\b"
)


def _split_git_header(text: str) -> tuple[str, str, int] | None:
    """Return ``(direction, tail, header_end)`` or None when the line is not a gitGraph header."""
    match = _GIT_HEADER.match(text)
    if match is None:
        return None
    direction = (match.group("dir") or "LR").upper()
    tail = match.group("tail").strip()
    if tail.startswith("%%") and not tail.startswith("%%{"):
        tail = ""
    if tail and _GIT_STATEMENT_START.match(tail) is None:
        return None
    return direction, tail, match.start("tail")


def _kind_and_direction(
    lines: list[tuple[int, str]],
) -> tuple[str, str, int]:
    for position, (line_number, raw) in enumerate(lines):
        text = raw.strip()
        if not text:
            continue
        match = FLOWCHART_HEADER.match(text)
        if match:
            word, arrow = match.group(2), match.group(3)
            direction = word.upper() if word else ARROW_DIRECTIONS[arrow.lower()] if arrow else "TB"
            return "flowchart", direction, position
        if re.match(r"^sequenceDiagram\b", text, re.I):
            return "sequenceDiagram", "LR", position
        if re.match(r"^stateDiagram(?:-v2)?(?![\w-])", text, re.I):
            return "stateDiagram-v2", "TD", position
        if re.match(r"^erDiagram\b", text, re.I):
            return "erDiagram", "TD", position
        if re.match(r"^quadrantChart\b", text, re.I):
            return "quadrant", "TD", position
        if re.match(r"^classDiagram(?:-v2)?(?![\w-])", text, re.I):
            return "classDiagram", "TB", position
        # Mermaid 11+ accepts `sankey` as well as the original `sankey-beta`.
        if re.match(r"^sankey(?:-beta)?(?![\w-])", text, re.I):
            return "sankey", "LR", position
        if re.match(r"^gitGraph(?![\w-])", text, re.I):
            parsed = _split_git_header(text)
            if parsed is None:
                _fail(f"malformed gitGraph header at line {line_number}")
            return "gitGraph", parsed[0], position
        token = text.split(maxsplit=1)[0]
        if token.casefold() in UNSUPPORTED_KINDS:
            _fail(
                f"unsupported diagram kind: `{token}` (supported: {SUPPORTED_KINDS})"
            )
        _fail(f"not a Mermaid file at line {line_number}")
    _fail("not a Mermaid file")


# Mermaid's flowchart lexer opens a string only at a double quote (a Markdown
# string is "`...`"), so an apostrophe is label text: `A[Bob's box]`,
# `A -->|it's| B`. Expanded `@{ ... }` attributes are YAML, where single
# quotes do delimit values (`label: '['`), so the scanners switch to the
# attribute quote set inside one. They count open `@{` entries alongside the
# bracket stack, so that test stays constant-time at any nesting depth.
FLOWCHART_QUOTES = "\"`"
ATTRIBUTE_QUOTES = "\"'`"
ATTRIBUTE_OPEN = "@{"


def _top_level_mask(text: str, quotes: str = FLOWCHART_QUOTES) -> str:
    """Keep top-level syntax positions and blank quoted/bracketed content."""
    output = list(text)
    stack: list[str] = []
    attributes = 0
    quote: str | None = None
    escaped = False
    pairs = {"]": "[", ")": "(", "}": "{"}
    for index, character in enumerate(text):
        if quote is not None:
            output[index] = " "
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == quote:
                quote = None
            continue
        if character in (ATTRIBUTE_QUOTES if attributes else quotes):
            quote = character
            output[index] = " "
            continue
        if character in "[({":
            if character == "{" and text[index - 1 : index] == "@":
                stack.append(ATTRIBUTE_OPEN)
                attributes += 1
            else:
                stack.append(character)
            output[index] = " "
            continue
        if character in "])}":
            if stack and stack[-1][-1] == pairs[character]:
                if stack.pop() == ATTRIBUTE_OPEN:
                    attributes -= 1
            output[index] = " "
            continue
        if stack:
            output[index] = " "
    return "".join(output)


def _split_top_level(
    text: str, delimiter: str, quotes: str = FLOWCHART_QUOTES
) -> list[str]:
    mask = _top_level_mask(text, quotes)
    parts: list[str] = []
    start = 0
    for index, character in enumerate(mask):
        if character == delimiter:
            parts.append(text[start:index])
            start = index + 1
    parts.append(text[start:])
    return parts


def _statement_complete(text: str) -> bool:
    """Return whether quotes and node delimiters close within a statement."""
    stack: list[str] = []
    attributes = 0
    quote: str | None = None
    escaped = False
    pairs = {"]": "[", ")": "(", "}": "{"}
    for index, character in enumerate(text):
        if quote is not None:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == quote:
                quote = None
            continue
        if character in (ATTRIBUTE_QUOTES if attributes else FLOWCHART_QUOTES):
            quote = character
        elif character in "[({":
            if character == "{" and text[index - 1 : index] == "@":
                stack.append(ATTRIBUTE_OPEN)
                attributes += 1
            else:
                stack.append(character)
        elif character in "])}":
            if stack and stack[-1][-1] == pairs[character]:
                if stack.pop() == ATTRIBUTE_OPEN:
                    attributes -= 1
    return quote is None and not stack


def _statement_too_long(line_number: int) -> NoReturn:
    _fail(
        f"statement at line {line_number} exceeds the "
        f"{MAX_STATEMENT_CHARS}-character limit"
    )


def _logical_statements(
    lines: list[tuple[int, str]],
) -> list[tuple[int, str]]:
    """Join multiline Mermaid strings before parsing semicolon statements."""
    logical: list[tuple[int, str]] = []
    pending: list[str] = []
    start_line = 0
    for line_number, raw in lines:
        if not pending and not raw.strip():
            continue
        if not pending:
            start_line = line_number
        pending.append(raw)
        combined = "\n".join(pending)
        statements = _split_top_level(combined, ";")
        complete = _statement_complete(combined)
        # Everything before the last top-level semicolon is finished even while
        # a quote or bracket after it stays open, so only that open statement is
        # carried to the next line. Each statement is bounded on its own, and
        # the open one is bounded before the next line joins and rescans it.
        for statement in statements if complete else statements[:-1]:
            if len(statement) > MAX_STATEMENT_CHARS:
                _statement_too_long(start_line)
            logical.append((start_line, statement))
        if complete:
            pending = []
            continue
        if len(statements[-1]) > MAX_STATEMENT_CHARS:
            _statement_too_long(start_line)
        pending = [statements[-1]]
    if pending:
        _fail(f"unterminated statement at line {start_line}")
    return logical


SHAPE_FOR_DELIMITERS = (
    ("(((", ")))", "circle"),
    ("((", "))", "circle"),
    ("([", "])", "stadium"),
    ("{{", "}}", "hexagon"),
    ("[(", ")]", "cylinder"),
    ("[[", "]]", "subroutine"),
    ("[/", "/]", "parallelogram"),
    ("[\\", "\\]", "parallelogram"),
    ("[/", "\\]", "trapezoid"),
    ("[\\", "/]", "trapezoid"),
    ("[", "]", "rect"),
    ("(", ")", "round"),
    ("{", "}", "rhombus"),
    (">", "]", "asymmetric"),
)

EXPANDED_SHAPE_FAMILIES = {
    "rect": "rect",
    "rectangle": "rect",
    "proc": "rect",
    "process": "rect",
    "rounded": "round",
    "event": "round",
    "stadium": "stadium",
    "pill": "stadium",
    "terminal": "stadium",
    "circle": "circle",
    "circ": "circle",
    "sm-circ": "circle",
    "small-circle": "circle",
    "start": "circle",
    "dbl-circ": "circle",
    "double-circle": "circle",
    "fr-circ": "circle",
    "framed-circle": "circle",
    "stop": "circle",
    "cyl": "cylinder",
    "cylinder": "cylinder",
    "database": "cylinder",
    "db": "cylinder",
    "h-cyl": "cylinder",
    "horizontal-cylinder": "cylinder",
    "lin-cyl": "cylinder",
    "lined-cylinder": "cylinder",
    "diam": "rhombus",
    "decision": "rhombus",
    "diamond": "rhombus",
    "question": "rhombus",
    "hex": "hexagon",
    "hexagon": "hexagon",
    "prepare": "hexagon",
    "fr-rect": "subroutine",
    "framed-rectangle": "subroutine",
    "subproc": "subroutine",
    "subprocess": "subroutine",
    "subroutine": "subroutine",
    "lean-r": "parallelogram",
    "lean-l": "parallelogram",
    "in-out": "parallelogram",
    "lean-right": "parallelogram",
    "lean-left": "parallelogram",
    "out-in": "parallelogram",
    "trap-t": "trapezoid",
    "trap-b": "trapezoid",
    "trapezoid": "trapezoid",
    "inv-trapezoid": "trapezoid",
    "manual": "trapezoid",
    "priority": "trapezoid",
}


def classify_shape(expression: str) -> str:
    """Return the normalized Mermaid shape family for a node suffix."""
    for opening, closing, shape in SHAPE_FOR_DELIMITERS:
        if expression.startswith(opening) and expression.endswith(closing):
            return shape
    return "rect"


def _strip_class_suffix(text: str) -> str:
    """Drop Mermaid's `:::class` attachment; source styling is discarded."""
    mask = _top_level_mask(text)
    index = mask.find(":::")
    if index == -1:
        return text
    end = index + 3
    while end < len(text) and (text[end].isalnum() or text[end] in "_-"):
        end += 1
    return (text[:index] + text[end:]).strip()


def _parse_expanded_attributes(text: str) -> tuple[str, str] | None:
    """Normalize Mermaid v11.3+ ``@{ ... }`` node attributes.

    Only semantic label/shape data crosses the trust boundary. Image URLs,
    registered icon names, dimensions, and renderer configuration are dropped.
    """
    if not text.startswith("@{") or not text.endswith("}"):
        return None
    values: dict[str, str] = {}
    for raw_attribute in _split_top_level(text[2:-1], ",", ATTRIBUTE_QUOTES):
        key, separator, raw_value = raw_attribute.partition(":")
        if not separator:
            continue
        key = key.strip().casefold()
        if not re.fullmatch(r"[a-z][a-z0-9_-]*", key):
            continue
        values[key] = clean_label(raw_value)
    shape_name = values.get("shape", "").casefold()
    if not shape_name:
        if "img" in values:
            shape_name = "image"
        elif "icon" in values:
            shape_name = "icon"
        elif "shape" not in values:
            return values.get("label", ""), ""
        else:
            shape_name = "rect"
    if not re.fullmatch(r"[a-z][a-z0-9-]*", shape_name):
        shape_name = "rect"
    shape = EXPANDED_SHAPE_FAMILIES.get(shape_name, shape_name)
    return values.get("label", ""), shape


def _parse_node_expression(expression: str) -> tuple[str, str, str] | None:
    text = _strip_class_suffix(expression.strip().rstrip(";").strip())
    if not text:
        return None
    match = re.match(r"^([\w.:-]+)", text, re.UNICODE)
    if match is None:
        return None
    node_id = match.group(1)
    rest = text[match.end() :].strip()
    if not rest:
        return node_id, node_id, ""
    expanded = _parse_expanded_attributes(rest)
    if expanded is not None:
        label, shape = expanded
        return node_id, label or node_id, shape
    for opening, closing, _shape in SHAPE_FOR_DELIMITERS:
        if rest.startswith(opening) and rest.endswith(closing):
            label = rest[len(opening) : len(rest) - len(closing)]
            return node_id, clean_label(label), classify_shape(rest)
    return None


@dataclass
class _Operator:
    start: int
    end: int
    label: str
    style: str
    arrowhead: str
    bidirectional: bool = False
    undirected: bool = False


def _operator_style(token: str) -> tuple[str, str, bool, bool]:
    if token.startswith("~"):
        # `A ~~~ B` is an invisible link: it only places B near A.
        return "invisible", "none", False, True
    style = "dashed" if "." in token else "thick" if "=" in token else "solid"
    arrowhead = "cross" if token.endswith("x") else "circle" if token.endswith("o") else "arrow"
    undirected = ">" not in token and not token.endswith(("x", "o"))
    bidirectional = (
        token.startswith("<") and token.endswith(">")
    ) or (token.startswith(("x", "o")) and token.endswith(("x", "o")))
    return style, arrowhead, bidirectional, undirected


# Only the end of the prefix matters: any longer operator also ends in one of
# these, so a short window avoids rescanning a long dash run for every link.
_TRAILING_OPERATOR = re.compile(
    r"(?:\.-+[>xo]|\.-+|-{2,}>|--[xo]|=+>|={2,}|-{3,}|~{3,})\Z"
)


def _ends_with_operator(prefix: str) -> bool:
    """Return whether ``prefix`` ends in a link operator and optional |label|."""
    tail = prefix.rstrip()
    if tail.endswith("|"):
        opening = tail.rfind("|", 0, -1)
        if opening == -1 or "\n" in tail[opening:]:
            return False
        tail = tail[:opening]
    return _TRAILING_OPERATOR.search(tail[-16:]) is not None


def _edge_operators(text: str) -> list[_Operator]:
    mask = _top_level_mask(text)
    operators: list[_Operator] = []
    occupied: list[tuple[int, int]] = []

    # Labeled links carry the label between the opening and closing operator:
    # `A-- text -->B`, `A-. retry .-> B`, `A== critical ==> B`, and the
    # undirected forms of each. The compact form drops the spaces —
    # `B--yes-->C` — and may retain a left arrow/circle/cross marker, as in
    # `A<--yes-->B` or `A o--yes--o B`. The spaced form consumes exactly one
    # whitespace character next to each operator; any further padding falls
    # inside the label span, which `clean_label` strips, so the operator
    # boundaries are never ambiguous.
    #
    # A compact dash or equals label may contain whitespace, including the
    # blanks the mask writes over brackets, so `A==a b==>B` and `A--f(x)-->B`
    # stay one labeled link. `-`, `=`, `.`, or `>` immediately after the
    # opening still continues an unlabeled operator (`A----->B`). Mermaid's
    # lexer always reads `x` or `o` immediately after `--` or `==` as that
    # link's arrowhead, so a compact label cannot start with either letter:
    # `A--x marks-->B`, `A--x marks -->B`, and `A--orders-->B` are two links
    # through a `marks` or `rders` node, like `A --o B --> C`. Mermaid
    # rejects `A--x(a)-->B` outright. A spaced label (`A-- x marks -->B`)
    # is unaffected. The dotted form's closing operator always opens with a
    # literal `.`, so its compact label may contain internal whitespace and
    # start with `x` or `o` (as in `A-.x y.->B`). An opening never starts
    # inside a longer operator, so `A --- B-->C` stays two links.
    text_edge = re.compile(
        r"(?P<opening>"
        r"<(?:--|==)"
        r"|(?<![\w.:-])[xo](?:--|==)"
        r"|(?<![-=])(?:--|==)"
        r")"
        r"(?![-=.>xo])"
        r"(?:\s(?P<spaced>.+?)\s|(?P<compact>[^|<>]+?))"
        r"(?P<closing>-{2,}>|--[xo]|=+>|={2,}|-{3,})"
    )
    dotted_edge = re.compile(
        r"(?P<opening>"
        r"<-\."
        r"|(?<![\w.:-])[xo]-\."
        r"|-\."
        r")"
        r"(?:\s(?P<spaced>.+?)\s|(?![-=.\s])(?P<compact>[^\n|<>]+?))"
        r"(?P<closing>\.-+[>xo]|\.-+)"
    )
    for edge_pattern in (text_edge, dotted_edge):
        for match in edge_pattern.finditer(mask):
            opening = match.group("opening")
            operator_start = match.start()
            if opening.startswith(("x", "o")):
                prefix = mask[:operator_start]
                if not prefix.strip() or _ends_with_operator(prefix):
                    # Here x/o is the endpoint before a regular opening
                    # operator, not a left marker: `x--yes-->B` or
                    # `A-->x--go-->B`.
                    operator_start += 1
                    opening = opening[1:]
            token = opening + match.group("closing")
            style, arrowhead, bidirectional, undirected = _operator_style(token)
            # Read the label from the whole span between the operators rather
            # than from the matched group. The mask blanks quoted spans, so a
            # quoted label — `A-- "text" -->B` — leaves the spaced group
            # nothing but blanks to settle on, and slicing that group returns
            # a stray quote instead of the text. `clean_label` strips the
            # padding and quotes.
            operators.append(
                _Operator(
                    operator_start,
                    match.end(),
                    clean_label(text[match.end("opening") : match.start("closing")]),
                    style,
                    arrowhead,
                    bidirectional,
                    undirected,
                )
            )
            occupied.append((operator_start, match.end()))

    # A dotted link grows by dots: `-.->`, `-..->`, `-...->` and `-.-`, `-..-`.
    # A single dash before x/o belongs to a node id such as `node-x`.
    pattern = re.compile(
        r"[xo][-=.]{2,}[xo]|<[-=.]+>|-+\.+-+>|=+>|-+>|-{2,}[xo]|={2,}[xo]|-+\.+-+|={3,}|-{3,}|~{3,}"
    )
    for match in pattern.finditer(mask):
        # Overlap, not just a contained start. An unlabeled token can begin
        # before a labeled operator and end inside it — `Ao-.x y.->B` offers
        # `o-.x` to `[xo][-=.]{2,}[xo]`, one character ahead of the `-.x y.->`
        # span already claimed above. Keeping both cuts the line into
        # segments that no longer reconstruct it.
        if any(match.start() < end and start < match.end() for start, end in occupied):
            continue
        token = match.group()
        end = match.end()
        label = ""
        # Mermaid allows whitespace between the link and its pipe label:
        # `A --> |yes| B` reads the same as `A -->|yes| B`.
        opening_pipe = end
        while opening_pipe < len(text) and text[opening_pipe] in " \t":
            opening_pipe += 1
        if opening_pipe < len(text) and text[opening_pipe] == "|":
            close = text.find("|", opening_pipe + 1)
            if close != -1:
                label = clean_label(text[opening_pipe + 1 : close])
                end = close + 1
        style, arrowhead, bidirectional, undirected = _operator_style(token)
        operators.append(
            _Operator(
                match.start(), end, label, style, arrowhead, bidirectional, undirected
            )
        )
        occupied.append((match.start(), end))
    return sorted(operators, key=lambda operator: operator.start)


def _endpoint_group(
    diagram: Diagram, text: str, parent: str | None
) -> list[str] | None:
    identifiers: list[str] = []
    for raw in _split_top_level(text.strip(), "&"):
        parsed = _parse_node_expression(raw)
        if parsed is None:
            return None
        node_id, label, shape = parsed
        # A link token outside any shape means a link that did not parse.
        if shape != "asymmetric" and re.search(r"--|==|-\.|\s[-=][xo]", _top_level_mask(raw)):
            return None
        diagram.add_node(node_id, label, shape, parent)
        identifiers.append(node_id)
    return identifiers or None


STYLE_DIRECTIVES = ("style ", "classDef ", "class ", "linkStyle ")


_EDGE_ID = re.compile(r"(?<![\w.:@-])([A-Za-z_][\w-]*)@")


def _strip_edge_ids(text: str) -> tuple[str, list[str]]:
    """Drop Mermaid v11.6+ edge IDs (`A e1@--> B`) and return the IDs found."""
    mask = _top_level_mask(text)
    operator_starts = {operator.start for operator in _edge_operators(text)}
    ids: list[str] = []
    pieces: list[str] = []
    cursor = 0
    for match in _EDGE_ID.finditer(mask):
        if match.end() not in operator_starts:
            continue
        pieces.append(text[cursor : match.start()])
        cursor = match.end()
        ids.append(match.group(1))
    if not ids:
        return text, ids
    pieces.append(text[cursor:])
    return "".join(pieces), ids


def _discard_nonsemantic(diagram: Diagram, text: str) -> bool:
    lowered = text.casefold()
    if any(lowered.startswith(prefix.casefold()) for prefix in STYLE_DIRECTIVES):
        diagram.discarded["style_directives"] += 1
        return True
    if lowered.startswith("click "):
        diagram.discarded["click_handlers"] += 1
        return True
    return False


def _parse_flowchart(
    diagram: Diagram, lines: list[tuple[int, str]], header_position: int
) -> None:
    containers: list[str] = []
    invisible_links = 0
    edge_ids: set[str] = set()
    for line_number, raw in _logical_statements(lines[header_position + 1 :]):
        text = raw.strip()
        if not text:
            continue
        lowered = text.casefold()
        if _discard_nonsemantic(diagram, text):
            continue
        id_match = re.match(r"^([A-Za-z_][\w-]*)@\{", text)
        if id_match and id_match.group(1) in edge_ids:
            # `e1@{ animate: true }` styles an edge, not a node.
            continue
        if lowered.startswith("direction "):
            if not containers:
                direction = text.split(maxsplit=1)[1].upper()
                if direction in {"TD", "TB", "LR", "RL", "BT"}:
                    diagram.direction = direction
            continue
        if lowered.startswith("subgraph "):
            spec = text.split(maxsplit=1)[1].strip()
            parsed = _parse_node_expression(spec)
            if parsed is None:
                generated = f"subgraph-{len([node for node in diagram.nodes if node.container]) + 1}"
                node_id, label = generated, clean_label(spec)
            else:
                node_id, label, _shape = parsed
            parent = containers[-1] if containers else None
            diagram.add_node(node_id, label, "container", parent, container=True)
            containers.append(node_id)
            continue
        if lowered == "end":
            if containers:
                containers.pop()
            continue

        text, found_ids = _strip_edge_ids(text)
        edge_ids.update(found_ids)
        operators = _edge_operators(text)
        parent = containers[-1] if containers else None
        if operators:
            segments: list[str] = []
            cursor = 0
            for operator in operators:
                segments.append(text[cursor : operator.start])
                cursor = operator.end
            segments.append(text[cursor:])
            if len(segments) != len(operators) + 1:
                _fail(f"malformed edge at line {line_number}")
            groups = [_endpoint_group(diagram, segment, parent) for segment in segments]
            if any(group is None for group in groups):
                _fail(f"malformed edge at line {line_number}")
            valid_groups = [group for group in groups if group is not None]
            for index, operator in enumerate(operators):
                if operator.style == "invisible":
                    # The endpoints were declared above; the link itself is a
                    # layout hint with no meaning of its own.
                    invisible_links += 1
                    continue
                for source in valid_groups[index]:
                    for target in valid_groups[index + 1]:
                        diagram.add_edge(
                            source,
                            target,
                            operator.label,
                            operator.style,
                            operator.arrowhead,
                            operator.bidirectional,
                            operator.undirected,
                        )
            continue
        parsed = _parse_node_expression(text)
        # The mask blanks shaped labels, so a link token left in it sits
        # outside any shape. The asymmetric `>` opener is not masked.
        masked = _top_level_mask(text)
        malformed_link = re.search(
            r"(?:--|==|-\.).*?(?:>|x|o|-)|\s[-=][xo]",
            masked,
        )
        bare_link_start = re.search(r"--|==|-\.", masked)
        if parsed is not None and not (
            parsed[2] != "asymmetric" and (malformed_link or bare_link_start)
        ):
            node_id, label, shape = parsed
            diagram.add_node(node_id, label, shape, parent)
            continue
        if (
            malformed_link
            or bare_link_start
            # Not a node but link-like (`A- >B`): fail instead of dropping it.
            # The dot matches any character on purpose.
            or (parsed is None and re.search(r"(?:==|-.).*?(?:>|x|o|-)", masked))
        ):
            _fail(f"malformed edge at line {line_number}")
    if invisible_links:
        diagram.notes.append(f"{invisible_links} invisible layout links ignored")


def _parse_sequence(
    diagram: Diagram, lines: list[tuple[int, str]], header_position: int
) -> None:
    # None marks a visual-only rect block: its end must not close a semantic fragment.
    fragment_stack: list[dict[str, Any] | None] = []
    semantic_depth = 0
    participant_re = re.compile(
        r"^(?:create\s+)?(participant|actor)\s+"
        r"(?:\"([^\"]+)\"|'([^']+)'|([\w.:-]+))"
        r"(?:\s+as\s+(.+))?$",
        re.I,
    )
    # Endpoints may be bare ids or multi-word names introduced by a quoted
    # `participant "Alice Smith"` declaration; the lazy id keeps `A-->>B`
    # from swallowing dashes into the source.
    message_re = re.compile(
        r"^([\w.:-]+?(?: [\w.:-]+)*?)(?:\(\))?\s*"
        r"(<<--?>>|--?>>|--?>|--?\)|--?x)"
        r"\s*[+-]?\s*(?:\(\))?([\w.:-]+?(?: [\w.:-]+)*?)\s*:\s*(.*)$"
    )
    for line_number, raw in lines[header_position + 1 :]:
        text = raw.strip()
        if not text:
            continue
        lowered = text.casefold()
        if _discard_nonsemantic(diagram, text):
            continue
        participant = participant_re.match(text)
        if participant:
            kind = participant.group(1).casefold()
            quoted = participant.group(2) or participant.group(3)
            bare = participant.group(4)
            alias = participant.group(5)
            if quoted is not None:
                # `participant "Alice Smith" as A` — messages use the alias,
                # the quoted string is the display name.
                node_id = alias or quoted
                label = quoted
            else:
                # `participant A as Alice` — the bare token is the id.
                node_id = bare
                label = alias or bare
            diagram.add_node(
                node_id,
                clean_label(label),
                "actor" if kind == "actor" else "lifeline",
            )
            continue
        if (re.match(r"^rect\s+", text, re.I) and message_re.match(text) is None
                and re.match(r"^rect\s+(?:<<--?>>|--?>>|--?>|--?\)|--?x)", text, re.I) is None):
            fragment_stack.append(None)
            continue
        fragment = re.match(r"^(alt|opt|loop|par|critical|break)\b\s*(.*)$", text, re.I)
        if fragment:
            entry = {
                "kind": fragment.group(1).casefold(),
                "label": clean_label(fragment.group(2)),
                "line": line_number,
                "depth": semantic_depth,
                "regions": [],
            }
            diagram.fragments.append(entry)
            fragment_stack.append(entry)
            semantic_depth += 1
            continue
        region = re.match(r"^(else|and|option)\b\s*(.*)$", text, re.I)
        if region and fragment_stack and fragment_stack[-1] is not None:
            fragment_stack[-1]["regions"].append(clean_label(region.group(2)))
            continue
        if lowered == "end":
            if fragment_stack and fragment_stack.pop() is not None:
                semantic_depth -= 1
            continue
        if lowered.startswith(("activate ", "deactivate ", "+", "-")):
            continue
        numbering = re.match(r"^autonumber(?:\s+(off)|\s+(\d+)(?:\s+(\d+))?)?$", text, re.I)
        if numbering:
            off, start, step = numbering.groups()
            entry = {"line": line_number, "off": bool(off)}
            if not off:
                if any(len(value or "") > MAX_AUTONUMBER_DIGITS for value in (start, step)):
                    _fail(
                        f"autonumber value exceeds {MAX_AUTONUMBER_DIGITS} digits "
                        f"at line {line_number}"
                    )
                entry.update(start=int(start or 1), step=int(step or 1))
            diagram.autonumber.append(entry)
            continue
        if lowered.startswith("note "):
            _, separator, note = text.partition(":")
            diagram.notes.append(clean_label(note if separator else text[5:]))
            continue
        message = message_re.match(text)
        if message:
            source, token, target, label = message.groups()
            # Auto-add endpoints only when undeclared, so an earlier
            # `actor`/`participant` declaration keeps its shape and label.
            for endpoint in (source, target):
                if endpoint not in diagram.node_map:
                    diagram.add_node(endpoint, endpoint, "lifeline")
            if token.endswith("x"):
                arrowhead = "cross"
            elif token.endswith(")"):
                arrowhead = "async"
            elif token.endswith(">>"):
                arrowhead = "arrow"
            else:  # `->` / `-->` are open arrows with no arrowhead
                arrowhead = "none"
            diagram.add_edge(
                source,
                target,
                clean_label(label),
                "dashed"
                if token.startswith("--") or token.startswith("<<--")
                else "solid",
                arrowhead,
                bidirectional=token.startswith("<<"),
                undirected=arrowhead == "none",
            )
            continue
        if re.search(r"<<--?>>|--?>>|--?>|--?\)|--?x", text):
            _fail(f"malformed edge at line {line_number}")


def _strip_state_comment(text: str) -> str:
    """Drop an inline `%%` comment that follows a state ID.

    Mermaid's state lexer ends an ID at `%%` and skips the rest of the line,
    while a `: description` and a quoted name keep `%%` as text.
    """
    quoted = False
    for index, char in enumerate(text):
        if char == '"':
            quoted = not quoted
        elif quoted:
            continue
        elif char == ":" and text[index - 1 : index] != ":" and text[index + 1 : index + 2] != ":":
            return text
        elif text.startswith("%%", index) and not text.startswith("%%{", index):
            return text[:index].rstrip()
    return text


def _state_endpoint(
    diagram: Diagram,
    token: str,
    role: str,
    parent: str | None,
) -> str | None:
    value = _strip_class_suffix(token.strip())
    if value == "[*]":
        prefix = "start" if role == "source" else "end"
        count = sum(node.id.startswith("__" + prefix) for node in diagram.nodes)
        node_id = f"__{prefix}_{count + 1}"
        diagram.add_node(node_id, f"[{prefix}]", prefix, parent)
        return node_id
    parsed = _parse_node_expression(value)
    if parsed is None:
        return None
    node_id, label, shape = parsed
    if not shape:
        existing = diagram.node_map.get(node_id)
        shape = existing.shape if existing is not None else "state"
    elif shape == "rect":
        shape = "state"
    diagram.add_node(node_id, label, shape, parent)
    return node_id


def _parse_state(
    diagram: Diagram, lines: list[tuple[int, str]], header_position: int
) -> None:
    containers: list[str] = []
    note_start: int | None = None
    descriptions: dict[str, list[str]] = {}
    pending_descriptions = diagram._state_descriptions
    for line_number, raw in lines[header_position + 1 :]:
        text = raw.strip()
        if not text:
            continue
        if note_start is not None:
            if re.fullmatch(r"end\s+note", text, re.I):
                note_start = None
            continue
        note = re.fullmatch(
            r"note\s+(?:left|right)\s+of\s+[^\s:]+(?:\s*:\s*(.*))?", text, re.I
        )
        if note:
            # A colon marks a single-line note; otherwise ignore its opaque body
            # through `end note` before interpreting states, edges or braces.
            if note.group(1) is None:
                note_start = line_number
            else:
                diagram.notes.append(clean_label(note.group(1)))
            continue
        text = _strip_state_comment(text)
        if not text:
            continue
        if _discard_nonsemantic(diagram, text):
            continue
        if text == "}":
            if containers:
                containers.pop()
            continue
        parent = containers[-1] if containers else None
        direction_match = re.match(r"^direction\s+(TD|TB|LR|RL|BT)$", text, re.I)
        if direction_match and not containers:
            diagram.direction = direction_match.group(1).upper()
            continue
        composite = re.match(r"^state\s+([\w.:-]+)\s*\{$", text, re.I)
        if composite:
            node_id = composite.group(1)
            diagram.add_node(node_id, node_id, "container", parent, container=True)
            containers.append(node_id)
            continue
        alias = re.match(r'^state\s+"(.*?)"\s+as\s+([\w.:-]+)\s*(\{)?$', text, re.I)
        if alias:
            label, node_id, opening = alias.groups()
            diagram.add_node(node_id, clean_label(label), "container" if opening else "state", parent, container=bool(opening))
            # A renaming alias discards earlier descriptions; later ones build on it.
            if node_id not in pending_descriptions:
                descriptions.pop(node_id, None)
            if opening:
                containers.append(node_id)
            continue
        stereotype = re.match(
            r"^state\s+([\w.:-]+)\s+<<(fork|join|choice)>>$", text, re.I
        )
        if stereotype:
            diagram.add_node(
                stereotype.group(1), stereotype.group(1), stereotype.group(2).casefold(), parent
            )
            continue
        if "-->" in text:
            source_text, target_text = text.split("-->", 1)
            label = ""
            label_separator = re.search(r"(?<!:):(?!:)", target_text)
            if label_separator:
                label = target_text[label_separator.end() :]
                target_text = target_text[: label_separator.start()]
            source = _state_endpoint(diagram, source_text, "source", parent)
            target = _state_endpoint(diagram, target_text, "target", parent)
            if source is None or target is None:
                _fail(f"malformed edge at line {line_number}")
            diagram.add_edge(source, target, clean_label(label))
            continue
        description = re.match(r"^([\w.-]+)\s*:\s*(.+)$", text)
        if description:
            node_id, label = description.group(1), clean_label(description.group(2))
            if node_id not in descriptions:
                existing = diagram.node_map.get(node_id)
                descriptions[node_id] = [existing.label] if existing and existing.label != node_id else []
            descriptions[node_id].append(label)
            diagram.add_node(node_id, label, "state", parent)
            pending_descriptions[node_id] = descriptions[node_id]
            continue
        plain = re.match(r"^state\s+([\w.:-]+)$", text, re.I)
        if plain:
            diagram.add_node(plain.group(1), plain.group(1), "state", parent)
            continue
        if text != "--" and re.fullmatch(r"[\w.:-]+", text):
            if text not in diagram.node_map:
                diagram.add_node(text, text, "state", parent)

    if note_start is not None:
        _fail(f"unterminated state note at line {note_start}")

    # Materialize each accumulated label once; later explicit aliases still win.
    for node_id, parts in pending_descriptions.items():
        label = "\n".join(parts)
        if label:
            diagram.node_map[node_id].label = label
    pending_descriptions.clear()


def _parse_er(
    diagram: Diagram, lines: list[tuple[int, str]], header_position: int
) -> None:
    current: Node | None = None
    aliased_names: set[str] = set()
    relationship = re.compile(
        rf"^({ER_NAME})\s+"
        rf"(?i:({ER_CARDINALITY})\s*({ER_IDENTIFICATION})\s*({ER_CARDINALITY}))\s+"
        rf"({ER_NAME})\s*(?::\s*(.*))?$"
    )
    # `p[Person]` shows the alias in place of the entity name. Relationships
    # use the name, so an alias is valid only on a declaration.
    declaration = re.compile(rf"^({ER_NAME})(?:\s*\[({ER_NAME})\])?\s*(\{{)?$")
    for line_number, raw in lines[header_position + 1 :]:
        text = raw.strip()
        if not text:
            continue
        if _discard_nonsemantic(diagram, text):
            continue
        if text == "}":
            current = None
            continue
        direction_match = re.match(r"^direction\s+(TD|TB|LR|RL|BT)$", text, re.I)
        if direction_match and current is None:
            diagram.direction = direction_match.group(1).upper()
            continue
        declared = _er_declaration(declaration.match(text))
        if declared is not None and declared[3]:
            current = _er_table(diagram, aliased_names, *declared[:3])
            continue
        if current is not None:
            current.fields.append(clean_label(text))
            continue
        edge = relationship.match(text)
        if edge and _er_entity(edge.group(1)) and _er_entity(edge.group(5)):
            source_token, left, link, right, target_token, relationship_label = edge.groups()
            source = _er_table(diagram, aliased_names, _er_entity(source_token), _er_label(source_token)).id
            target = _er_table(diagram, aliased_names, _er_entity(target_token), _er_label(target_token)).id
            separator = ER_IDENTIFICATIONS[link.casefold()]
            left = ER_CARDINALITIES[left.casefold()][0]
            right = ER_CARDINALITIES[right.casefold()][1]
            label_parts = [f"{left} {separator} {right}"]
            if relationship_label:
                label_parts.append(clean_label(relationship_label))
            diagram.add_edge(
                source,
                target,
                " · ".join(label_parts),
                "dashed" if separator == ".." else "solid",
                "cardinality",
                undirected=True,
            )
            continue
        # A quoted name may contain `--` or `..` as plain text.
        unquoted = re.sub(ER_QUOTED_NAME, '""', text)
        if "--" in unquoted or ".." in unquoted:
            _fail(f"malformed edge at line {line_number}")
        if declared is not None:
            _er_table(diagram, aliased_names, *declared[:3])


def _er_label(token: str) -> str:
    """Return the display text of an ER name token."""
    return clean_label(token) if token.startswith('"') else token


def _er_declaration(
    match: re.Match[str] | None,
) -> tuple[str, str, bool, bool] | None:
    """Return (name, label, aliased, opens_block) for an ER entity declaration."""
    if match is None:
        return None
    name_token, alias_token, block = match.groups()
    name = _er_entity(name_token)
    if name is None:
        return None
    if alias_token is None:
        return name, _er_label(name_token), False, block is not None
    if _er_entity(alias_token) is None:
        return None
    return name, _er_label(alias_token), True, block is not None


def _er_table(
    diagram: Diagram,
    aliased_names: set[str],
    name: str,
    label: str,
    aliased: bool = False,
) -> Node:
    """Add an ER table. As in Mermaid, only an entity's first alias sets its label."""
    existing = diagram.node_map.get(name)
    if aliased and name not in aliased_names:
        aliased_names.add(name)
        if existing is not None:
            existing.label = label
            return existing
    elif existing is not None:
        return existing
    return diagram.add_node(name, label, "table")


def _quadrant_label(value: str) -> str:
    """Keep quadrant text as inert data: quotes off, entities decoded, tags intact."""
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'`":
        text = text[1:-1]
    text = _mermaid_entity_references(text)
    text = html.unescape(text)
    return " ".join(text.split())


def _unit_coordinate(raw: str, line_number: int) -> float:
    text = raw.strip()
    try:
        # float() also reads `0.1_5` and non-ASCII digits, which Mermaid rejects.
        value = float(text if text.isascii() and "_" not in text else "")
    except ValueError:
        _fail(f"non-numeric point coordinate at line {line_number}")
    if value != value or value < 0.0 or value > 1.0:
        _fail(f"point coordinate outside [0, 1] at line {line_number}")
    return value


_QUADRANT_ACC = re.compile(r"^(?:accTitle|accDescr)\b", re.I)
_QUADRANT_ACC_BLOCK = re.compile(r"^accDescr\b\s*\{[^}]*$", re.I)
_QUADRANT_POINT_SEPARATOR = re.compile(r":\s*\[")
_QUADRANT_CLASS_SUFFIX = re.compile(r":::[^\s:]+$")
_QUADRANT_AXIS_ARROW = re.compile(r"(?<!-)--+>")


def _mask_double_quotes(text: str) -> str:
    """Blank double-quoted spans so a name can contain ``: [`` as text."""
    output = list(text)
    quoted = False
    escaped = False
    for index, character in enumerate(text):
        if not quoted:
            if character == '"':
                quoted = True
                output[index] = " "
            continue
        output[index] = " "
        if escaped:
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == '"':
            quoted = False
    return "".join(output)


def _quadrant_point(text: str) -> tuple[str, str, str, str] | None:
    """Split ``label:::class: [x, y] style`` on the coordinate colon outside quotes.

    Returns ``(label, class_suffix, body, style)``. The coordinate marker is the
    first ``:`` followed by optional whitespace and ``[`` outside double quotes,
    so a quoted name such as ``"Phase: [beta]"`` stays intact. Returns None when
    the statement is not a point.
    """
    separator = _QUADRANT_POINT_SEPARATOR.search(_mask_double_quotes(text))
    if separator is None:
        return None
    head = text[: separator.start()].rstrip()
    class_suffix = _QUADRANT_CLASS_SUFFIX.search(_mask_double_quotes(head))
    if class_suffix:
        label = head[: class_suffix.start()]
        suffix = head[class_suffix.start() : class_suffix.end()]
    else:
        label = head
        suffix = ""
    after = text[separator.end() :]
    close = after.rfind("]")
    if close == -1:
        return label, suffix, after, ""
    return label, suffix, after[:close], after[close + 1 :]


def _quadrant_parse_point(
    line_number: int, parsed: tuple[str, str, str, str]
) -> tuple[str, float, float, bool]:
    label_text, suffix, body, style = parsed
    coords = [part.strip() for part in body.split(",")]
    if len(coords) != 2:
        _fail(f"non-numeric point coordinate at line {line_number}")
    x_value = _unit_coordinate(coords[0], line_number)
    y_value = _unit_coordinate(coords[1], line_number)
    label = _quadrant_label(label_text)
    if not label:
        _fail(f"non-numeric point coordinate at line {line_number}")
    return label, x_value, y_value, bool(suffix or style.strip())


def _quadrant_commit_point(
    diagram: Diagram, line_number: int, point: tuple[str, float, float, bool]
) -> None:
    label, x_value, y_value, styled = point
    if any(existing["label"] == label for existing in diagram.points):
        _fail(f"duplicate point label at line {line_number}")
    if len(diagram.points) >= MAX_POINTS:
        _fail(f"point limit exceeded (max {MAX_POINTS})")
    if styled:
        diagram.discarded["style_directives"] += 1
    diagram.points.append({"label": label, "x": x_value, "y": y_value})


def _parse_quadrant_statement(
    diagram: Diagram, line_number: int, raw: str
) -> None:
    text = raw.strip()
    if not text:
        return
    if len(text) > MAX_STATEMENT_CHARS:
        _statement_too_long(line_number)
    # Structural axis and quadrant keywords always take precedence over point
    # syntax (matching Mermaid's lexer), so axis or quadrant labels containing
    # `[x, y]` are never misread as points; quoted point names such as
    # `"x-axis": [0.2, 0.4]` do not match the unquoted keyword prefixes.
    axis = re.match(r"^(x-axis|y-axis)\b\s*(.*)$", text, re.I)
    if axis:
        target = diagram.x_axis if axis.group(1).casefold() == "x-axis" else diagram.y_axis
        # Split at the first arrow outside double quotes, as points do, so a
        # quoted label such as "Draft --> Ready" stays whole.
        body = axis.group(2)
        arrow = _QUADRANT_AXIS_ARROW.search(_mask_double_quotes(body))
        parts = [body[: arrow.start()], body[arrow.end() :]] if arrow else [body]
        target["low"] = _quadrant_label(parts[0]) if parts[0].strip() else ""
        target["high"] = _quadrant_label(parts[1]) if len(parts) == 2 else ""
        return
    quadrant = re.match(r"^quadrant-([1-4])\b\s*(.*)$", text, re.I)
    if quadrant:
        diagram.quadrants[quadrant.group(1)] = _quadrant_label(quadrant.group(2))
        return
    # Point names may themselves start with style, click, or title/accessibility
    # words (`Class A: [0.2, 0.3]`, `click here: [0.1, 0.2]`, `Title of X: [0.1, 0.2]`),
    # so a statement is offered to the point syntax parser before `title` and
    # `accTitle`/`accDescr`. Only syntactic/coordinate failures fall through, so
    # keyword statements such as `accTitle: Phase: [beta]` keep their meaning,
    # while semantic point errors (duplicate labels, point limits) propagate.
    parsed = _quadrant_point(text)
    if parsed is not None:
        try:
            point = _quadrant_parse_point(line_number, parsed)
        except ExtractError:
            point = None
        if point is not None:
            _quadrant_commit_point(diagram, line_number, point)
            return
    if _QUADRANT_ACC.match(text):
        return
    title = re.match(r"^title(?:\s+(.*))?$", text, re.I)
    if title:
        diagram.title = _quadrant_label(title.group(1) or "")
        return
    if parsed is not None:
        _quadrant_commit_point(
            diagram, line_number, _quadrant_parse_point(line_number, parsed)
        )
        return
    if _discard_nonsemantic(diagram, text):
        return
    _fail(f"malformed quadrant statement at line {line_number}")


def _parse_quadrant(
    diagram: Diagram, lines: list[tuple[int, str]], header_position: int
) -> None:
    # `accDescr {` ... `}` may span lines. Body lines are prose; the first `}`
    # closes the block and any text after it is a normal statement.
    in_acc_descr = False
    for line_number, raw in lines[header_position + 1 :]:
        if in_acc_descr:
            if "}" not in raw:
                continue
            in_acc_descr = False
            raw = raw[raw.find("}") + 1 :]
        if _QUADRANT_ACC_BLOCK.match(raw.strip()):
            in_acc_descr = True
            continue
        for statement in _split_top_level(raw, ";", quotes='"'):
            _parse_quadrant_statement(diagram, line_number, statement)
    if not diagram.points:
        _fail("no points in quadrant chart")
    count = len(diagram.points)
    if count > RECOMMENDED_QUADRANT_POINTS:
        diagram.notes.append(
            f"{count} points; the Quadrant type recommends <= 12, consider splitting"
        )
    styling = diagram.discarded["style_directives"]
    if styling:
        diagram.notes.append(f"{styling} discarded styling")


def _git_text(value: str) -> str:
    """Keep gitGraph text as inert data: entities decoded, tags intact."""
    text = _mermaid_entity_references(value)
    text = html.unescape(text)
    return text.strip()


def _unescape_git_string(value: str) -> str:
    def replace(match: re.Match[str]) -> str:
        return {"n": "\n", "t": "\t", "r": "\r", '"': '"', "'": "'", "\\": "\\"}.get(
            match.group(1), match.group(1)
        )

    return re.sub(r"\\(.)", replace, value)


def _mask_git_quotes(text: str) -> str:
    """Blank quoted spans so option keys are read only outside quotes.

    Double-quoted spans go through ``_mask_double_quotes``. A single-quoted
    span, which may itself contain double quotes, follows the same escape rule.
    """
    if "'" not in text:
        return _mask_double_quotes(text)
    output = list(text)
    quote: str | None = None
    escaped = False
    for index, character in enumerate(text):
        if quote is None:
            if character in "\"'":
                quote = character
                output[index] = " "
            continue
        output[index] = " "
        if escaped:
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == quote:
            quote = None
    return "".join(output)


def _read_git_string(text: str, index: int, line_number: int) -> tuple[str, int]:
    quote = text[index]
    if quote not in "\"'":
        _fail(f"malformed gitGraph statement at line {line_number}")
    index += 1
    chars: list[str] = []
    escaped = False
    while index < len(text):
        character = text[index]
        if escaped:
            chars.append(
                {"n": "\n", "t": "\t", "r": "\r", '"': '"', "'": "'", "\\": "\\"}.get(
                    character, character
                )
            )
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == quote:
            return "".join(chars), index + 1
        else:
            chars.append(character)
        index += 1
    _fail(f"unterminated string at line {line_number}")


_GIT_OPTION_KEY = re.compile(r"(?i)\b(id|msg|tag|type|parent|order)\s*:\s*")
_GIT_NAME = re.compile(r"\w(?:[-./\w]*[-\w])?")
_COMMIT_OPTION_KEYS = frozenset({"id", "msg", "tag", "type"})
_MERGE_OPTION_KEYS = frozenset({"id", "tag", "type"})
_BRANCH_OPTION_KEYS = frozenset({"order"})
_CHERRY_OPTION_KEYS = frozenset({"id", "tag", "parent"})
_GIT_KEYWORDS = (
    "cherry-pick",
    "checkout",
    "accdescr",
    "acctitle",
    "commit",
    "branch",
    "switch",
    "merge",
    "title",
)
_GIT_TYPES = {"NORMAL", "REVERSE", "HIGHLIGHT"}
_GIT_ACC_BLOCK = re.compile(r"(?i)^\s*accDescr\b\s*\{[^}]*$")
_GIT_SKIP_LINE = re.compile(r"(?i)^\s*(?:accTitle|accDescr|title)\b")
_GIT_CONFIG_FIELDS = frozenset({"mainbranchname", "mainbranchorder"})


def _git_keyword_at(text: str, index: int) -> str | None:
    folded = text.casefold()
    for keyword in _GIT_KEYWORDS:
        if not folded.startswith(keyword, index):
            continue
        end = index + len(keyword)
        if end < len(text) and (text[end].isalnum() or text[end] == "_"):
            continue
        return keyword
    return None


def _git_options(
    text: str, line_number: int, allowed: frozenset[str]
) -> tuple[dict[str, Any], str]:
    """Parse ``key: "value"`` options from ``text``.

    ``_mask_double_quotes`` (via ``_mask_git_quotes``) hides quoted spans, so a
    message such as ``msg: "id: x"`` cannot open another option. Repeated
    ``tag`` values accumulate; every other key keeps its last value. Parsing
    stops at the first token that is not an allowed option and returns that
    tail for the next statement on the line.
    """
    mask = _mask_git_quotes(text)
    options: dict[str, Any] = {}
    index = 0
    length = len(text)
    while index < length:
        if text[index] in " \t":
            index += 1
            continue
        if text[index] in "\"'" and mask[index] == " ":
            if "msg" not in allowed:
                break
            raw, index = _read_git_string(text, index, line_number)
            options["msg"] = _git_text(raw)
            continue
        match = _GIT_OPTION_KEY.match(text, index)
        if match is None or mask[index] == " ":
            break
        key = match.group(1).casefold()
        if key not in allowed:
            break
        index = match.end()
        if key == "type":
            type_match = re.match(r"(?i)(NORMAL|REVERSE|HIGHLIGHT)\b", text[index:])
            if type_match is None:
                _fail(f"malformed gitGraph statement at line {line_number}")
            options["type"] = type_match.group(1).upper()
            index += type_match.end()
            continue
        if key == "order":
            order_match = re.match(r"-?\d+", text[index:])
            if order_match is None:
                _fail(f"malformed gitGraph statement at line {line_number}")
            options["order"] = int(order_match.group(0))
            index += order_match.end()
            continue
        if index >= length or text[index] not in "\"'":
            _fail(f"malformed gitGraph statement at line {line_number}")
        raw, index = _read_git_string(text, index, line_number)
        value = _git_text(raw)
        if key == "tag":
            options.setdefault("tags", []).append(value)
        else:
            options[key] = value
    return options, text[index:]


def _read_git_name(text: str, line_number: int) -> tuple[str, str]:
    body = text.lstrip()
    if not body:
        _fail(f"malformed gitGraph statement at line {line_number}")
    if body[0] in "\"'":
        raw, end = _read_git_string(body, 0, line_number)
        name = _git_text(raw)
    else:
        match = _GIT_NAME.match(body)
        if match is None:
            _fail(f"malformed gitGraph statement at line {line_number}")
        name = _git_text(match.group(0))
        end = match.end()
    if not name:
        _fail(f"malformed gitGraph statement at line {line_number}")
    return name, body[end:]


@dataclass
class _GitStatement:
    kind: str
    line: int
    name: str = ""
    options: dict[str, Any] = field(default_factory=dict)


def _parse_git_statements(text: str, line_number: int) -> tuple[list[_GitStatement], bool]:
    """Parse one physical line of git statements.

    The bool is true when an ``accDescr {`` block opens here and its ``}`` is
    not on this line. A same-line ``}`` is prose; statements after it still count.
    ``title``, ``accTitle``, and ``accDescr:`` consume the rest of the line.
    """
    statements: list[_GitStatement] = []
    rest = text.strip()
    while rest:
        # Mermaid's lexer drops `%%` to the end of the line outside strings.
        # Quoted names and option values are consumed before we get here, so
        # a `%%` that reaches this point is a trailing comment.
        if rest.startswith("%%") and not rest.startswith("%%{"):
            break
        keyword = _git_keyword_at(rest, 0)
        if keyword is None:
            _fail(f"malformed gitGraph statement at line {line_number}")
        rest = rest[len(keyword) :]
        if keyword in {"title", "acctitle"}:
            break
        if keyword == "accdescr":
            body = rest.lstrip()
            if not body.startswith("{"):
                break
            close = body.find("}")
            if close == -1:
                return statements, True
            rest = body[close + 1 :].strip()
            continue
        if keyword == "commit":
            options, rest = _git_options(rest, line_number, _COMMIT_OPTION_KEYS)
            statements.append(_GitStatement("commit", line_number, options=options))
        elif keyword == "branch":
            name, rest = _read_git_name(rest, line_number)
            options, rest = _git_options(rest, line_number, _BRANCH_OPTION_KEYS)
            statements.append(_GitStatement("branch", line_number, name=name, options=options))
        elif keyword == "merge":
            name, rest = _read_git_name(rest, line_number)
            options, rest = _git_options(rest, line_number, _MERGE_OPTION_KEYS)
            statements.append(_GitStatement("merge", line_number, name=name, options=options))
        elif keyword in {"checkout", "switch"}:
            name, rest = _read_git_name(rest, line_number)
            statements.append(_GitStatement("checkout", line_number, name=name))
        else:
            options, rest = _git_options(rest, line_number, _CHERRY_OPTION_KEYS)
            statements.append(_GitStatement("cherry-pick", line_number, options=options))
        rest = rest.strip()
    return statements, False


def _git_preamble(text: str) -> str:
    """Return the source that precedes the gitGraph header.

    A ``gitGraph:`` key inside leading frontmatter or inside a ``%%{ ... }%%``
    directive that spans lines is config, not the header, so lines in those
    blocks never end the scan. Directives open and close as in
    ``_prepared_lines``.
    """
    lines = text.splitlines()
    end = _frontmatter_end(lines)
    kept: list[str] = []
    in_directive = False
    for index, line in enumerate(lines):
        if index > end and not in_directive and re.match(
            r"^\s*gitGraph(?![\w-])", line, re.I
        ):
            break
        kept.append(line)
        if index <= end:
            continue
        # Open and close directives exactly as _prepared_lines does: only a
        # line that starts with `%%{` opens one, and the first `}%%` closes it.
        # A `%%{` inside an ordinary `%%` comment is comment text.
        stripped = line.strip()
        if in_directive:
            if "}%%" in stripped:
                in_directive = False
        elif stripped.startswith("%%{") and "}%%" not in stripped:
            in_directive = True
    return "\n".join(kept)


def _skip_git_ws(text: str, index: int, end: int) -> int:
    while index < end and text[index] in " \t\r\n":
        index += 1
    return index


def _skip_git_quoted(text: str, index: int, end: int) -> int:
    """Return the index just after a quoted span that starts at ``index``."""
    quote = text[index]
    index += 1
    escaped = False
    while index < end:
        character = text[index]
        if escaped:
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == quote:
            return index + 1
        index += 1
    return end


def _skip_git_balanced(text: str, index: int, end: int, open_ch: str, close_ch: str) -> int:
    """Skip one bracketed value. Quoted text cannot close it."""
    index += 1
    depth = 1
    while index < end and depth:
        character = text[index]
        if character in "\"'":
            index = _skip_git_quoted(text, index, end)
            continue
        if character == open_ch:
            depth += 1
        elif character == close_ch:
            depth -= 1
        index += 1
    return index


def _skip_git_bare(text: str, index: int, end: int) -> int:
    while index < end and text[index] not in " \t\r\n,{}[]#":
        index += 1
    return index


def _skip_git_value(text: str, index: int, end: int) -> int:
    """Skip one JSON/flow value without reading keys inside it.

    A comma or closer stays put so the caller can finish the object.
    """
    index = _skip_git_ws(text, index, end)
    if index >= end or text[index] in ",}]":
        return index
    character = text[index]
    if character in "\"'":
        return _skip_git_quoted(text, index, end)
    if character == "{":
        return _skip_git_balanced(text, index, end, "{", "}")
    if character == "[":
        return _skip_git_balanced(text, index, end, "[", "]")
    return _skip_git_bare(text, index, end)


def _read_git_scalar(text: str, index: int, end: int) -> tuple[str, int]:
    if index < end and text[index] in "\"'":
        close = _skip_git_quoted(text, index, end)
        if close > index + 1 and text[close - 1] == text[index]:
            return text[index + 1 : close - 1], close
        return text[index + 1 : close], close
    match = re.match(r"[^\s,}#\]]+", text[index:end])
    if match is None:
        return "", index
    return match.group(0), index + match.end()


def _record_git_setting(
    text: str, index: int, end: int, folded: str, events: list[tuple[int, str, str]]
) -> int:
    """Record one direct ``mainBranchName`` or ``mainBranchOrder`` scalar."""
    index = _skip_git_ws(text, index, end)
    if index >= end:
        return index
    if folded == "mainbranchname":
        start = index
        raw, index = _read_git_scalar(text, index, end)
        cleaned = _git_text(_unescape_git_string(raw))
        if cleaned:
            events.append((start, "name", cleaned))
        return index
    match = re.match(r"-?\d+", text[index:end])
    if match is None:
        return _skip_git_value(text, index, end)
    events.append((index, "order", match.group(0)))
    return index + match.end()


def _dispatch_git_key(
    text: str,
    index: int,
    end: int,
    key: str,
    capture: bool,
    events: list[tuple[int, str, str]],
    depth: int,
) -> int:
    """Handle one key. ``capture`` reads only the gitGraph object's own fields.

    ``depth`` is how many objects are already open. A nested object past
    ``MAX_GIT_CONFIG_DEPTH`` is refused before another call is made.
    """
    index = _skip_git_ws(text, index, end)
    folded = key.casefold()
    if capture and folded in _GIT_CONFIG_FIELDS:
        return _record_git_setting(text, index, end, folded, events)
    if not capture and index < end and text[index] == "{":
        if depth + 1 >= MAX_GIT_CONFIG_DEPTH:
            _fail(f"gitGraph config nesting exceeds {MAX_GIT_CONFIG_DEPTH}")
        return _read_git_flow_object(
            text, index, end, folded == "gitgraph", events, depth + 1
        )
    return _skip_git_value(text, index, end)


def _read_git_flow_object(
    text: str,
    index: int,
    end: int,
    capture: bool,
    events: list[tuple[int, str, str]],
    depth: int = 0,
) -> int:
    """Walk a ``{...}`` value starting at ``index``.

    With ``capture``, only direct ``mainBranchName`` / ``mainBranchOrder``
    scalars are kept; nested values and strings stay opaque. Otherwise every
    nested object is walked so a ``gitGraph`` key can be found, still without
    reading inside strings. ``depth`` counts objects already open.
    """
    index += 1
    while index < end:
        before = index
        index = _skip_git_ws(text, index, end)
        if index >= end:
            return index
        character = text[index]
        if character == "}":
            return index + 1
        if character == ",":
            index += 1
        elif character in "\"'":
            close = _skip_git_quoted(text, index, end)
            if close > index + 1 and text[close - 1] == character:
                peeked = _skip_git_ws(text, close, end)
                if peeked < end and text[peeked] == ":":
                    key = _unescape_git_string(text[index + 1 : close - 1])
                    index = _dispatch_git_key(text, peeked + 1, end, key, capture, events, depth)
                else:
                    index = close
            else:
                index = close if close > index else index + 1
        elif character.isalpha() or character == "_":
            cursor = index + 1
            while cursor < end and (text[cursor].isalnum() or text[cursor] in "_-"):
                cursor += 1
            peeked = _skip_git_ws(text, cursor, end)
            if peeked < end and text[peeked] == ":":
                index = _dispatch_git_key(
                    text, peeked + 1, end, text[index:cursor], capture, events, depth
                )
            else:
                index = cursor
        else:
            index += 1
        if index <= before:
            index = min(end, before + 1)
    return index


def _scan_git_flow(text: str, index: int, end: int, events: list[tuple[int, str, str]]) -> None:
    while index < end:
        before = index
        index = _skip_git_ws(text, index, end)
        if index >= end:
            return
        character = text[index]
        if character in "\"'":
            index = _skip_git_quoted(text, index, end)
        elif character == "{":
            index = _read_git_flow_object(text, index, end, False, events)
        elif character == "[":
            index = _skip_git_balanced(text, index, end, "[", "]")
        else:
            index += 1
        if index <= before:
            index = min(end, before + 1)


def _git_flow_config_events(block: str) -> list[tuple[int, str, str]]:
    events: list[tuple[int, str, str]] = []
    _scan_git_flow(block, 0, len(block), events)
    return events


def _git_yaml_noise(line: str) -> bool:
    stripped = line.strip()
    return not stripped or stripped == "---" or stripped.startswith("#")


def _git_yaml_indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _git_yaml_key_value(line: str) -> tuple[str, str] | None:
    body = line.strip()
    if not body or body.startswith(("#", "---", "{", "[")):
        return None
    if body[0] in "\"'":
        close = _skip_git_quoted(body, 0, len(body))
        if close <= 1 or body[close - 1] != body[0]:
            return None
        rest = body[close:].lstrip()
        if not rest.startswith(":"):
            return None
        return _unescape_git_string(body[1 : close - 1]), rest[1:]
    match = re.match(r"([A-Za-z_][\w-]*)[ \t]*:(.*)$", body)
    if match is None:
        return None
    return match.group(1), match.group(2)


def _git_yaml_blank_value(value: str) -> bool:
    stripped = value.strip()
    return not stripped or stripped.startswith("#")


def _git_yaml_block_scalar(value: str) -> bool:
    stripped = value.strip()
    if not stripped or stripped.startswith("#"):
        return False
    return stripped.split(None, 1)[0][:1] in ">|"


def _git_yaml_skip_indent(lines: list[str], index: int, parent: int) -> int:
    while index < len(lines):
        if not lines[index].strip():
            index += 1
            continue
        if _git_yaml_indent(lines[index]) <= parent:
            return index
        index += 1
    return index


def _git_yaml_resume(offsets: list[int], position: int) -> int:
    line = 0
    last = len(offsets) - 1
    while line < last and offsets[line + 1] < position:
        line += 1
    return line + 1


def _git_yaml_properties(
    block: str,
    lines: list[str],
    offsets: list[int],
    index: int,
    key_indent: int,
    events: list[tuple[int, str, str]],
) -> int:
    """Read direct scalars of one indented ``gitGraph:`` mapping."""
    child: int | None = None
    while index < len(lines):
        line = lines[index]
        if _git_yaml_noise(line):
            index += 1
            continue
        indent = _git_yaml_indent(line)
        if indent <= key_indent:
            return index
        if child is None:
            child = indent
        if indent != child:
            if indent > child:
                index += 1
                continue
            return index
        parsed = _git_yaml_key_value(line)
        if parsed is None:
            index += 1
            continue
        key, value = parsed
        folded = key.casefold()
        if folded in _GIT_CONFIG_FIELDS and not _git_yaml_blank_value(value):
            line_end = offsets[index] + len(line.rstrip("\r\n"))
            value_at = _skip_git_ws(block, offsets[index] + line.find(":") + 1, line_end)
            _record_git_setting(block, value_at, line_end, folded, events)
        elif _git_yaml_block_scalar(value):
            index = _git_yaml_skip_indent(lines, index + 1, indent)
            continue
        index += 1
    return index


def _git_yaml_mapping(
    block: str,
    lines: list[str],
    offsets: list[int],
    index: int,
    parent: int,
    events: list[tuple[int, str, str]],
) -> int:
    while index < len(lines):
        line = lines[index]
        if _git_yaml_noise(line):
            index += 1
            continue
        indent = _git_yaml_indent(line)
        if indent <= parent:
            return index
        parsed = _git_yaml_key_value(line)
        if parsed is None:
            index += 1
            continue
        key, value = parsed
        folded = key.casefold()
        if _git_yaml_block_scalar(value):
            index = _git_yaml_skip_indent(lines, index + 1, indent)
            continue
        if value.lstrip().startswith("{"):
            brace = line.find("{")
            end_at = _read_git_flow_object(
                block, offsets[index] + brace, len(block), folded == "gitgraph", events
            )
            index = _git_yaml_resume(offsets, end_at)
            continue
        if _git_yaml_blank_value(value):
            if folded == "gitgraph":
                index = _git_yaml_properties(block, lines, offsets, index + 1, indent, events)
            else:
                index = _git_yaml_mapping(block, lines, offsets, index + 1, indent, events)
            continue
        index += 1
    return index


def _git_yaml_config_events(block: str) -> list[tuple[int, str, str]]:
    lines = block.splitlines(keepends=True)
    offsets: list[int] = []
    cursor = 0
    for line in lines:
        offsets.append(cursor)
        cursor += len(line)
    events: list[tuple[int, str, str]] = []
    _git_yaml_mapping(block, lines, offsets, 0, -1, events)
    return events


def _git_main_config(text: str, origin: int) -> tuple[str, int]:
    """Read ``mainBranchName`` and ``mainBranchOrder`` as data, never as code.

    Only a direct property of a ``gitGraph`` object in a preamble ``%%{init}%%``
    directive or frontmatter block counts. The last such value in source order
    wins. A later string, ``themeCSS`` blob, or unrelated field that merely
    contains the same words does not rename the lane. Anything else in the
    config is ignored here and counted with the other directives. ``origin``
    is the file line of ``text``'s first line.
    """
    name = "main"
    order = 0
    preamble = _git_preamble(text)
    lines = preamble.splitlines()
    # (line index within the preamble, block text). Init and frontmatter are
    # outside MAX_STATEMENT_CHARS, so a long digit string never reaches int().
    blocks: list[tuple[int, str]] = []
    end = _frontmatter_end(lines)
    if end >= 0:
        blocks.append((0, "\n".join(lines[: end + 1])))
    # One forward pass: each `%%{` pairs with the next `}%%`, and an unclosed
    # opener ends the scan, so a run of openers cannot rescan the preamble.
    # The line count runs forward over only the newly consumed text, so many
    # short directives stay linear.
    cursor = 0
    line_index = 0
    while (opener := preamble.find("%%{", cursor)) >= 0:
        closer = preamble.find("}%%", opener + 3)
        if closer < 0:
            break
        line_index += preamble.count("\n", cursor, opener)
        block = preamble[opener : closer + 3]
        blocks.append((line_index, block))
        line_index += block.count("\n")
        cursor = closer + 3
    for start, block in blocks:
        if "gitgraph" not in block.casefold():
            continue
        events = (
            _git_flow_config_events(block)
            if block.lstrip().startswith("%%{")
            else _git_yaml_config_events(block)
        )
        for offset, kind, value in events:
            if kind == "name":
                name = value
                continue
            digits = value[1:] if value.startswith("-") else value
            if len(digits) > MAX_AUTONUMBER_DIGITS:
                line_number = origin + start + block.count("\n", 0, offset)
                _fail(
                    f"mainBranchOrder exceeds {MAX_AUTONUMBER_DIGITS} digits "
                    f"at line {line_number}"
                )
            order = int(value)
    return name, order


def _git_tag(options: dict[str, Any]) -> str | None:
    tags = [tag for tag in options.get("tags", []) if tag]
    if not tags:
        return None
    return ", ".join(tags)


def _git_count_label(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


class _GitModel:
    """Deterministic replay of Mermaid's gitGraph branch state."""

    def __init__(self, main: str, main_order: int, reserved: set[str]) -> None:
        self.lanes: dict[str, dict[str, Any]] = {}
        self.created: list[str] = []
        self.current = main
        self.head: str | None = None
        self.commits: dict[str, dict[str, Any]] = {}
        self.sequence: list[dict[str, Any]] = []
        self.column = 0
        self._auto = 0
        self.reserved = reserved
        self._add_lane(main, main_order, head=None)

    def _add_lane(self, name: str, order: int, head: str | None) -> None:
        if len(self.lanes) >= MAX_GIT_LANES:
            _fail(f"lane limit exceeded (max {MAX_GIT_LANES})")
        self.lanes[name] = {
            "id": name,
            "order": order,
            "created": len(self.created),
            "head": head,
        }
        self.created.append(name)

    def _auto_id(self) -> str:
        # Reserved ids are collected before replay, so a later `id: "c1"` cannot
        # collide with an id this counter would otherwise have issued.
        while True:
            self._auto += 1
            candidate = f"c{self._auto}"
            if candidate not in self.reserved and candidate not in self.commits:
                return candidate

    def _commit_record(
        self,
        line_number: int,
        options: dict[str, Any],
        parents: list[str],
        merge: list[str] | None,
        cherry_of: str | None,
        cherry_parent: str | None,
    ) -> dict[str, Any]:
        if len(self.sequence) >= MAX_GIT_COMMITS:
            _fail(f"commit limit exceeded (max {MAX_GIT_COMMITS})")
        explicit = options.get("id") or ""
        commit_id = explicit or self._auto_id()
        if commit_id in self.commits:
            _fail(f"duplicate commit id '{commit_id}' at line {line_number}")
        commit_type = options.get("type") or "NORMAL"
        if commit_type not in _GIT_TYPES:
            _fail(f"malformed gitGraph statement at line {line_number}")
        record = {
            "id": commit_id,
            "lane": self.current,
            "column": self.column,
            "parents": list(parents),
            "merge": list(merge) if merge is not None else None,
            "tag": _git_tag(options),
            "type": commit_type,
            "msg": options.get("msg") or "",
            "cherry_of": cherry_of,
            "cherry_parent": cherry_parent,
            "focal": commit_type == "HIGHLIGHT",
        }
        self.commits[commit_id] = record
        self.sequence.append(record)
        self.column += 1
        self.head = commit_id
        self.lanes[self.current]["head"] = commit_id
        return record

    def commit(self, statement: _GitStatement) -> None:
        parents = [self.head] if self.head is not None else []
        self._commit_record(statement.line, statement.options, parents, None, None, None)

    def branch(self, statement: _GitStatement) -> None:
        name = statement.name
        if name in self.lanes:
            _fail(f"duplicate branch '{name}' at line {statement.line}")
        # Mermaid's parser stores a missing `order` as 0, then sorts stably.
        order = statement.options.get("order", 0)
        self._add_lane(name, order, self.head)
        self.current = name

    def checkout(self, statement: _GitStatement) -> None:
        name = statement.name
        if name not in self.lanes:
            _fail(f"checkout of unknown branch '{name}' at line {statement.line}")
        self.current = name
        self.head = self.lanes[name]["head"]

    def merge(self, statement: _GitStatement) -> None:
        other = statement.name
        current_head = self.head
        other_lane = self.lanes.get(other)
        other_head = other_lane["head"] if other_lane is not None else None
        # Compare branch identities, not the lane the current tip was created on:
        # `checkout feature` before feature has its own commit leaves a main
        # commit as the tip, and merging a newer main there is a real merge.
        if self.current == other:
            _fail(f"cannot merge branch '{other}' into itself at line {statement.line}")
        if current_head is None:
            _fail(f"branch '{self.current}' has no commits at line {statement.line}")
        if other_lane is None:
            _fail(f"merge of unknown branch '{other}' at line {statement.line}")
        if other_head is None:
            _fail(f"branch '{other}' has no commits at line {statement.line}")
        if current_head == other_head:
            _fail(f"cannot merge branch '{other}' with the same head at line {statement.line}")
        parents = [current_head, other_head]
        self._commit_record(statement.line, statement.options, parents, parents, None, None)

    def cherry_pick(self, statement: _GitStatement) -> None:
        source_id = statement.options.get("id") or ""
        if not source_id:
            _fail(f"cherry-pick requires id at line {statement.line}")
        source = self.commits.get(source_id)
        if source is None:
            _fail(f"cherry-pick of unknown commit '{source_id}' at line {statement.line}")
        parent = statement.options.get("parent") or ""
        if parent and parent not in source["parents"]:
            _fail(
                f"cherry-pick parent '{parent}' is not an immediate parent "
                f"at line {statement.line}"
            )
        if source["merge"] is not None and not parent:
            _fail(
                f"cherry-pick of a merge commit requires parent at line {statement.line}"
            )
        if source["lane"] == self.current:
            _fail(f"cherry-pick of a commit on the current branch at line {statement.line}")
        if self.head is None:
            _fail(f"branch '{self.current}' has no commits at line {statement.line}")
        # `id` and `parent` name the source commit, not the commit being created.
        created = {
            key: value
            for key, value in statement.options.items()
            if key not in {"id", "parent"}
        }
        self._commit_record(
            statement.line,
            created,
            [self.head],
            None,
            source_id,
            parent or None,
        )

    def finish(self, diagram: Diagram) -> None:
        ordered = sorted(self.lanes.values(), key=lambda lane: (lane["order"], lane["created"]))
        diagram.lanes = [{"id": lane["id"], "order": lane["order"]} for lane in ordered]
        diagram.commits = [dict(commit) for commit in self.sequence]
        lane_count = len(diagram.lanes)
        commit_count = len(diagram.commits)
        if lane_count > RECOMMENDED_GIT_LANES:
            diagram.notes.append(
                f"{_git_count_label(lane_count, 'lane')}; the Git graph type allows at most "
                f"{RECOMMENDED_GIT_LANES}, consider splitting"
            )
        if lane_count < RECOMMENDED_GIT_LANES_MIN:
            diagram.notes.append(
                f"{_git_count_label(lane_count, 'lane')}; the Git graph type needs at least "
                f"{RECOMMENDED_GIT_LANES_MIN}, one lane is a timeline"
            )
        if commit_count > RECOMMENDED_GIT_COMMITS_MAX:
            diagram.notes.append(
                f"{_git_count_label(commit_count, 'commit')}; the Git graph type allows at most "
                f"{RECOMMENDED_GIT_COMMITS_MAX}, consider splitting"
            )
        if commit_count < RECOMMENDED_GIT_COMMITS_MIN:
            diagram.notes.append(
                f"{_git_count_label(commit_count, 'commit')}; the Git graph type needs at least "
                f"{RECOMMENDED_GIT_COMMITS_MIN}"
            )
        lane_of = {commit["id"]: commit["lane"] for commit in diagram.commits}
        for commit in diagram.commits:
            merge = commit["merge"]
            if merge and len({lane_of[parent] for parent in merge}) < 2:
                diagram.notes.append(
                    f"merge {commit['id']} has both parents on lane {lane_of[merge[0]]}; "
                    "the Git graph type needs merge parents on different lanes"
                )
        highlights = sum(1 for commit in diagram.commits if commit["focal"])
        if highlights:
            diagram.notes.append(
                f"{_git_count_label(highlights, 'HIGHLIGHT commit')}; at most two may be focal"
            )


def _parse_gitgraph(
    diagram: Diagram,
    lines: list[tuple[int, str]],
    header_position: int,
    source: str,
) -> None:
    main_name, main_order = _git_main_config(source, diagram.source_line)
    # `accDescr {` ... `}` may span lines. Body lines are prose; the first `}`
    # closes the block and any text after it is a normal statement.
    in_acc_descr = False
    statements: list[_GitStatement] = []
    for line_number, raw in lines[header_position + 1 :]:
        if in_acc_descr:
            if "}" not in raw:
                continue
            in_acc_descr = False
            raw = raw[raw.find("}") + 1 :]
        text = raw.strip()
        if not text:
            continue
        if len(text) > MAX_STATEMENT_CHARS:
            _statement_too_long(line_number)
        if _GIT_ACC_BLOCK.match(text):
            in_acc_descr = True
            continue
        if re.match(r"(?i)^\s*accDescr\b\s*\{", text):
            close = text.find("}")
            text = text[close + 1 :].strip() if close != -1 else ""
            if not text:
                continue
        elif _GIT_SKIP_LINE.match(text):
            continue
        parsed, opened_block = _parse_git_statements(text, line_number)
        statements.extend(parsed)
        if opened_block:
            in_acc_descr = True
    reserved = {
        statement.options["id"]
        for statement in statements
        if statement.kind in {"commit", "merge"} and statement.options.get("id")
    }
    model = _GitModel(main_name, main_order, reserved)
    for statement in statements:
        if statement.kind == "commit":
            model.commit(statement)
        elif statement.kind == "branch":
            model.branch(statement)
        elif statement.kind == "merge":
            model.merge(statement)
        elif statement.kind == "checkout":
            model.checkout(statement)
        else:
            model.cherry_pick(statement)
    model.finish(diagram)


# Class-diagram arrows. Heads are read off the characters touching a `--` or
# `..` run so `Foo--Bar` stays a link (the `o` is the end of the name) while
# `Foo o-- Bar` and `Duck*--Wing` keep the aggregation or composition head.
_CLASS_LEFT_HEADS = ("<|", "()", "*", "o", "<")
_CLASS_RIGHT_HEADS = ("|>", "()", "*", "o", ">")
# Arrow characters that may not touch a recognized arrow. `-->>B`,
# `--->D`, and `E<<--F` widen into one head so the relationship check
# rejects the whole arrow instead of reading `>B` or `E<` as a class.
_CLASS_ARROW_CHARS = frozenset("<>|*-.")
_CLASS_DIRECTION = re.compile(r"^direction\s+(TB|BT|RL|LR|TD)\s*$", re.I)
_CLASS_ACC_DIRECTIVE = re.compile(r"^(?:accTitle|accDescr)\b", re.I)
_CLASS_NAMESPACE = re.compile(
    r"^namespace\s+(?P<name>`[^`]+`|[^\s\[{]+)(?P<rest>.*)$",
    re.I | re.S,
)
_CLASS_STYLE_KEYWORDS = {"style", "classdef", "cssclass"}
_CLASS_CLICK_KEYWORDS = {"click", "callback", "link"}
# Stereotype text that changes the classifier shape. Anything else stays a
# class and keeps the stereotype string.
_CLASS_STEREOTYPE_SHAPES = {
    "interface": "interface",
    "abstract": "abstract",
    "enumeration": "enum",
    "enum": "enum",
}
_CLASS_SHAPE_RANK = {"interface": 3, "abstract": 2, "enum": 2, "class": 1, "rect": 0}


def _class_plain(value: str) -> str:
    """Inert class text: quotes off, entities decoded, tags left as text.

    ``*`` and ``$`` stay. They are the abstract and static flags, not markup.
    """
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'`":
        text = text[1:-1].strip()
    text = _mermaid_entity_references(text)
    text = html.unescape(text)
    return " ".join(part.strip() for part in text.splitlines()).strip()


def _class_generics(text: str) -> str:
    """Rewrite Mermaid ``~T~`` generics as ``<T>``, including nested forms.

    Mirrors Mermaid's ``parseGenericTypes``: commas split type arguments, and
    a comma that sits between two single-tilde pieces is one argument list.
    A leading ``~`` with an odd count is package visibility, not a generic.
    """
    parts = re.split(r"(,)", text)
    output: list[str] = []
    index = 0
    while index < len(parts):
        this = parts[index]
        if (
            this == ","
            and output
            and index + 1 < len(parts)
            and parts[index - 1].count("~") == 1
            and parts[index + 1].count("~") == 1
        ):
            this = parts[index - 1] + "," + parts[index + 1]
            index += 1
            output.pop()
        output.append(_class_generic_set(this))
        index += 1
    return "".join(output)


# Mermaid's ClassMember splits an operation into visibility, name, parameters,
# and return type, and rewrites generics in each part on its own. Running the
# whole member through one pass would pair `List~int~`'s first tilde with
# `List~string~`'s last one.
_CLASS_METHOD = re.compile(r"^([#+~-])?(.+)\((.*)\)(.*)$", re.S)


def _class_member_generics(text: str) -> str:
    method = _CLASS_METHOD.match(text)
    if not method:
        return _class_generics(text)
    visibility, name, parameters, tail = method.groups()
    return (
        f"{visibility or ''}{_class_generics(name)}"
        f"({_class_generics(parameters)}){_class_generics(tail)}"
    )


def _class_generic_set(text: str) -> str:
    tilde_count = text.count("~")
    if tilde_count <= 1:
        return text
    has_starting = False
    if tilde_count % 2 != 0 and text.startswith("~"):
        text = text[1:]
        has_starting = True
    chars = list(text)
    first = "".join(chars).find("~")
    last = "".join(chars).rfind("~")
    while first != -1 and last != -1 and first != last:
        chars[first] = "<"
        chars[last] = ">"
        joined = "".join(chars)
        first = joined.find("~")
        last = joined.rfind("~")
    if has_starting:
        chars.insert(0, "~")
    return "".join(chars)


def _mask_class_quotes(text: str) -> str:
    """Blank double-quoted and backtick spans so arrows inside them stay text."""
    output = list(text)
    index = 0
    while index < len(text):
        if text[index] not in "\"`":
            index += 1
            continue
        quote = text[index]
        output[index] = " "
        index += 1
        while index < len(text) and text[index] != quote:
            output[index] = " "
            index += 1
        if index < len(text):
            output[index] = " "
            index += 1
    return "".join(output)


def _class_arrow_at(text: str, mask: str, index: int) -> tuple[int, int, str, str, str] | None:
    if mask.startswith("--", index):
        line = text[index : index + 2]
    elif mask.startswith("..", index):
        line = text[index : index + 2]
    else:
        return None
    if line not in {"--", ".."}:
        return None
    left = ""
    left_start = index
    for head in _CLASS_LEFT_HEADS:
        start = index - len(head)
        if start < 0 or mask[start:index] != head:
            continue
        if head == "o":
            previous = mask[start - 1] if start else " "
            if not previous.isspace() and previous not in "\"'`":
                continue
        left = head
        left_start = start
        break
    right = ""
    right_end = index + 2
    for head in _CLASS_RIGHT_HEADS:
        end = index + 2 + len(head)
        if mask[index + 2 : end] != head:
            continue
        if head == "o":
            nxt = mask[end] if end < len(mask) else " "
            if not nxt.isspace() and nxt not in ":\"'`":
                continue
        right = head
        right_end = end
        break
    while left_start > 0 and mask[left_start - 1] in _CLASS_ARROW_CHARS:
        left_start -= 1
    while right_end < len(mask) and mask[right_end] in _CLASS_ARROW_CHARS:
        right_end += 1
    left = mask[left_start:index]
    right = mask[index + 2 : right_end]
    return left_start, right_end, left, line, right


def _find_class_arrow(text: str) -> tuple[int, int, str, str, str] | None:
    mask = _mask_class_quotes(text)
    for index, character in enumerate(mask):
        if character not in "-.":
            continue
        found = _class_arrow_at(text, mask, index)
        if found is not None:
            return found
    return None


def _class_token_boundary(text: str, index: int) -> bool:
    """True when ``index`` is past a class token or on a tail marker.

    ``:``, ``[``, ``{``, and quotes stay outside the name so a declaration
    tail can still see a label, a body, or a counted ``:::`` css class, and a
    member line may omit the space before its colon (``Animal: +isMammal()``).
    ``~`` is not a boundary: it opens a generic.
    """
    return (
        index >= len(text)
        or text[index].isspace()
        or text[index] in "\"[{:"
    )


def _class_generic_end(text: str, index: int) -> int | None:
    """Index after the ``~`` that closes a generic starting at ``index``.

    Type arguments may contain spaces (``Map~K, V~``) and nested generics
    (``Map~List~K, V~~``, ``Array~Array~string~~``). A nested generic that
    does not close leaves its type name as the argument, so the enclosing
    generic can close on that ``~``. The walk keeps its own stack, so deep
    nesting under the statement cap cannot exhaust Python's recursion limit.
    """
    length = len(text)
    if index >= length or text[index] != "~":
        return None

    def skip_ws(cursor: int) -> int:
        while cursor < length and text[cursor].isspace():
            cursor += 1
        return cursor

    def type_name_end(cursor: int) -> int | None:
        cursor = skip_ws(cursor)
        if cursor >= length or text[cursor] in "~,\"[{" or text.startswith(":::", cursor):
            return None
        while (
            cursor < length
            and not text[cursor].isspace()
            and text[cursor] not in "~,\"[{"
            and not text.startswith(":::", cursor)
        ):
            cursor += 1
        return cursor

    # One entry per open generic: the end of the type name that opened it,
    # used when it fails to close. The outermost generic has no fallback.
    fallbacks: list[int | None] = [None]
    cursor = index + 1
    while True:
        parsed = type_name_end(cursor)
        if parsed is not None:
            after = skip_ws(parsed)
            if after < length and text[after] == "~":
                fallbacks.append(parsed)
                cursor = after + 1
                continue
        # ``parsed`` is the end of one type argument in the innermost open
        # generic, or None when that generic cannot close.
        while True:
            if parsed is None:
                fallback = fallbacks.pop()
                if not fallbacks:
                    return None
                parsed = fallback
                continue
            after = skip_ws(parsed)
            if after < length and text[after] == ",":
                cursor = after + 1
                break
            if after < length and text[after] == "~":
                fallbacks.pop()
                if not fallbacks:
                    return after + 1
                parsed = after + 1
                continue
            parsed = None


def _class_token_span(text: str) -> int | None:
    """Length of one class token at the start of ``text``.

    Spaces end a name, except inside a ``~...~`` generic (``Map~K, V~``).
    A space-free token keeps the old run, so ``Array~Array~string~~`` and a
    name glued on after a closer still parse.
    """
    if not text:
        return None
    if text.startswith("`"):
        end = text.find("`", 1)
        return None if end < 0 else end + 1
    bare_end = 0
    while (
        bare_end < len(text)
        and not text[bare_end].isspace()
        and text[bare_end] not in "\"[{~:"
    ):
        bare_end += 1
    if bare_end and bare_end < len(text) and text[bare_end] == "~":
        generic_end = _class_generic_end(text, bare_end)
        if generic_end is not None and _class_token_boundary(text, generic_end):
            return generic_end
    end = bare_end
    while end < len(text) and not _class_token_boundary(text, end):
        end += 1
    return end or None


def _split_class_endpoint(text: str, *, cardinality_first: bool) -> tuple[str, str] | None:
    """Return ``(name, cardinality)`` for one side of a class arrow."""
    raw = text.strip()
    if not raw:
        return None
    card = ""
    if cardinality_first and raw.startswith('"'):
        end = raw.find('"', 1)
        if end < 0:
            return None
        card = raw[1:end]
        raw = raw[end + 1 :].strip()
        if not raw:
            return None
    span = _class_token_span(raw)
    if not span:
        return None
    name = raw[:span]
    rest = raw[span:].strip()
    if cardinality_first:
        if rest:
            return None
        return name, card
    if not rest:
        return name, ""
    if len(rest) >= 2 and rest.startswith('"') and rest.endswith('"') and rest.count('"') == 2:
        return name, rest[1:-1]
    return None


def _match_class_decl(text: str) -> tuple[str, str] | None:
    prefix = re.match(r"^class\s+", text, re.I)
    if not prefix:
        return None
    rest = text[prefix.end() :]
    span = _class_token_span(rest)
    if not span:
        return None
    return rest[:span], rest[span:]


def _match_class_member(text: str) -> tuple[str, str] | None:
    span = _class_token_span(text)
    if not span:
        return None
    body = re.match(r"\s*:\s*(.*)$", text[span:], re.S)
    if not body:
        return None
    return text[:span], body.group(1)


def _match_class_annotation(text: str) -> tuple[str, str] | None:
    prefix = re.match(r"^<<\s*([^<>]+?)\s*>>\s+", text)
    if not prefix:
        return None
    rest = text[prefix.end() :]
    span = _class_token_span(rest)
    if not span or rest[span:].strip():
        return None
    return prefix.group(1), rest[:span]


def _match_class_note(text: str) -> str | None:
    """Return the note body, or None when ``text`` is not a quoted note."""
    matched = re.match(r"^note\b", text, re.I)
    if not matched:
        return None
    rest = text[matched.end() :]
    for_target = re.match(r"\s+for\s+", rest, re.I)
    if for_target:
        rest = rest[for_target.end() :]
        span = _class_token_span(rest)
        if not span:
            return None
        rest = rest[span:]
    body = re.match(r'\s+"(.*)"\s*$', rest, re.S)
    if not body:
        return None
    return body.group(1)


def _class_relationship_ends(
    text: str,
) -> tuple[str, str, str, str, str, str, str, str, str] | None:
    """Return the pieces of a class relationship, or None.

    ``Foo : bar(String... args)`` keeps the ``..`` inside the member: a colon
    before the arrow means this is not a relationship. Both ends must be
    class tokens, so ``namespace Foo --> Bar`` stays a namespace line.
    """
    arrow = _find_class_arrow(text)
    if arrow is None:
        return None
    member_colon = _mask_class_quotes(text).find(":")
    if member_colon != -1 and member_colon < arrow[0]:
        return None
    start, end, left_head, line, right_head = arrow
    left_text = text[:start].strip()
    right_text = text[end:].strip()
    masked_right = _mask_class_quotes(right_text)
    colon = masked_right.find(":")
    edge_label = ""
    if colon != -1:
        edge_label = right_text[colon + 1 :]
        right_text = right_text[:colon].strip()
    left_end = _split_class_endpoint(left_text, cardinality_first=False)
    right_end = _split_class_endpoint(right_text, cardinality_first=True)
    if left_end is None or right_end is None:
        return None
    source_name, source_card = left_end
    target_name, target_card = right_end
    return (
        left_head,
        line,
        right_head,
        text[start:end],
        source_name,
        target_name,
        source_card,
        target_card,
        edge_label,
    )


def _class_ref_parts(token: str) -> tuple[str, str]:
    """Return ``(bare name, generic display)`` from a class token.

    ``Invoice~T~`` is name ``Invoice`` and display ``T``. Nested
    ``Array~Array~string~~`` displays ``Array<string>`` so the label can
    read ``Array<Array<string>>``.
    """
    text = token.strip()
    if len(text) >= 2 and text.startswith("`") and text.endswith("`"):
        return _class_plain(text[1:-1]), ""
    name, separator, rest = text.partition("~")
    if not separator:
        return name, ""
    if rest.endswith("~"):
        rest = rest[:-1]
    generic = _class_generics(rest) if rest else ""
    return name, generic


def _class_display(bare: str, generic: str, explicit: str) -> str:
    if explicit and generic:
        return f"{explicit}<{generic}>"
    if explicit:
        return explicit
    if generic:
        return f"{bare}<{generic}>"
    return bare


def _merge_class_shape(current: str, new: str) -> str:
    if _CLASS_SHAPE_RANK.get(new, 1) >= _CLASS_SHAPE_RANK.get(current, 1):
        return new
    return current


def _apply_class_stereotype(node: Node, name: str) -> None:
    text = _class_plain(name)
    if not text:
        return
    current = [part.strip() for part in node.stereotype.split(",") if part.strip()]
    if text not in current:
        current.append(text)
        node.stereotype = ", ".join(current)
    mapped = _CLASS_STEREOTYPE_SHAPES.get(text.casefold())
    if mapped:
        node.shape = _merge_class_shape(node.shape, mapped)


def _register_class_bare(diagram: Diagram, bare: str, node_id: str) -> None:
    if not bare:
        return
    ids = diagram._class_bare_names.setdefault(bare, [])
    if node_id not in ids:
        ids.append(node_id)


def _class_namespace_ids(stack: list[tuple[str, Node, int]]) -> list[str]:
    return [node.id for kind, node, _line in stack if kind == "namespace"]


def _class_parent(diagram: Diagram, node_id: str) -> str | None:
    if "." not in node_id:
        return None
    parent = node_id.rsplit(".", 1)[0]
    container = diagram.node_map.get(parent)
    if container is not None and container.container:
        return parent
    return None


def _ensure_class(
    diagram: Diagram,
    node_id: str,
    bare: str,
    label: str,
    parent: str | None,
    *,
    explicit_label: bool = False,
) -> Node:
    existing = diagram.node_map.get(node_id)
    if existing is None:
        node = diagram.add_node(node_id, label or bare or node_id, "class", parent)
    else:
        node = diagram.add_node(node_id, "", "", parent)
        if label and (
            explicit_label or node.label in {bare, node_id, ""}
        ):
            node.label = label
    if node.shape in {"", "rect"}:
        node.shape = "class"
    _register_class_bare(diagram, bare, node_id)
    return node


def _resolve_class(
    diagram: Diagram,
    token: str,
    scope: list[str],
    line_number: int,
) -> tuple[str, str, str]:
    """Return ``(node id, bare name, label)`` for a relationship endpoint.

    A dotted token is already qualified (``billing.Entry``). A bare token
    prefers the enclosing namespaces, innermost first, then a top-level id.
    A namespace's own ``class`` counts even when it is declared below the
    edge, so moving the declaration never moves the edge.
    Inside a namespace it never reaches into a sibling namespace: an unknown
    name belongs to the innermost enclosing namespace, so a later ``class``
    there is the same class. At top level, a top-level class wins, else the
    one namespaced class with that bare name, and two namespaces and no
    qualifier is an error. Declarations anywhere in the diagram count, so a
    top-level edge above the namespaces resolves the same as one below them.
    """
    raw, generic = _class_ref_parts(token)
    if not raw:
        _fail(f"malformed edge at line {line_number}")
    if "." in raw:
        short = raw.rsplit(".", 1)[-1]
        return raw, short, _class_display(short, generic, "")
    bare = raw
    label = _class_display(bare, generic, "")
    for package in reversed(scope):
        qualified = f"{package}.{bare}"
        if qualified in diagram.node_map or qualified in diagram._class_declared:
            return qualified, bare, label
    if bare in diagram.node_map or bare in diagram._class_declared:
        return bare, bare, label
    if scope:
        return f"{scope[-1]}.{bare}", bare, label
    matches = [
        node_id
        for node_id in diagram._class_bare_names.get(bare, [])
        if node_id in diagram.node_map
    ]
    for node_id in diagram._class_declared:
        if "." in node_id and node_id.rsplit(".", 1)[1] == bare and node_id not in matches:
            matches.append(node_id)
    if len(matches) > 1:
        _fail(
            f"ambiguous class name `{bare}` (declared in several namespaces: "
            f"{', '.join(matches)}); qualify it"
        )
    if len(matches) == 1:
        return matches[0], bare, label
    return bare, bare, label


def _class_relationship(
    left: str, line: str, right: str, raw: str, line_number: int
) -> tuple[str, str, bool, bool, bool, str]:
    """Return ``(kind, style, reverse, bidirectional, undirected, navigable)``.

    Kind is PlantUML's vocabulary. The child is the source of an inheritance,
    and the diamond end is the source of composition and aggregation.
    ``navigable`` is pre-swap: ``source`` or ``target`` when a diamond shares
    the arrow with a plain head.
    """
    if left == "()" or right == "()":
        _fail(f"unsupported relationship arrow `{raw}` at line {line_number}")

    def head(token: str) -> str:
        if not token:
            return ""
        if token in {"<|", "|>"}:
            return "inheritance"
        if token == "*":
            return "composition"
        if token == "o":
            return "aggregation"
        if token in {"<", ">"}:
            return "plain"
        _fail(f"unsupported relationship arrow `{raw}` at line {line_number}")

    style = "dashed" if line == ".." else "solid"
    left_head, right_head = head(left), head(right)
    structural = {"inheritance", "composition", "aggregation"}
    if left_head in structural and right_head in structural and left_head != right_head:
        _fail(f"unsupported relationship arrow `{raw}` at line {line_number}")
    if left_head and right_head and left_head == right_head and left_head != "plain":
        return left_head, style, False, True, False, ""
    if left_head in {"composition", "aggregation"} and right_head == "plain":
        return left_head, style, False, False, False, "target"
    if right_head in {"composition", "aggregation"} and left_head == "plain":
        return right_head, style, True, False, False, "source"
    if left_head in {"composition", "aggregation"} and not right_head:
        return left_head, style, False, False, False, ""
    if right_head in {"composition", "aggregation"} and not left_head:
        return right_head, style, True, False, False, ""
    if left_head == "inheritance" and not right_head:
        return "inheritance", style, True, False, False, ""
    if right_head == "inheritance" and not left_head:
        return "inheritance", style, False, False, False, ""
    if left_head == "plain" and right_head == "plain":
        return "association", style, False, True, False, ""
    if left_head == "plain" and not right_head:
        return "association", style, True, False, False, ""
    if right_head == "plain" and not left_head:
        return "association", style, False, False, False, ""
    if not left_head and not right_head:
        return "association", style, False, False, True, ""
    _fail(f"unsupported relationship arrow `{raw}` at line {line_number}")


def _add_class_member(node: Node, text: str) -> None:
    raw = text.strip()
    if not raw:
        return
    annotation = re.fullmatch(r"<<\s*([^<>]+?)\s*>>", raw)
    if annotation:
        _apply_class_stereotype(node, annotation.group(1))
        return
    label = _class_member_generics(_class_plain(raw))
    if label:
        node.fields.append(label)


def _parse_class_tail(
    rest: str, line_number: int
) -> tuple[str, list[str], bool, str | None, str]:
    """Return ``(explicit label, stereotypes, counted css, inline body, leading member)``.

    ``inline body`` is ``None`` when the declaration does not open a brace,
    ``"{"`` when a multiline body follows, and the inner text of ``{ ... }``.
    ``leading member`` is the text after ``{`` on that same opening line
    (``class Animal { +int age``). It is empty when the brace stands alone
    or the body is a one-line ``{ ... }``.
    """
    text = rest.strip()
    explicit = ""
    stereotypes: list[str] = []
    counted_css = False
    labeled = re.match(r'^\["([^"]*)"\]\s*(.*)$', text, re.S)
    if labeled:
        explicit = _class_plain(labeled.group(1))
        text = labeled.group(2).strip()
    while text:
        css = re.match(r"^:::(\S+)\s*(.*)$", text, re.S)
        if css:
            counted_css = True
            text = css.group(2).strip()
            continue
        stereo = re.match(r"^<<\s*([^<>]+?)\s*>>\s*(.*)$", text, re.S)
        if stereo:
            stereotypes.append(stereo.group(1))
            text = stereo.group(2).strip()
            continue
        break
    inline: str | None = None
    leading = ""
    if text == "{":
        inline = "{"
        text = ""
    elif text.startswith("{") and text.endswith("}") and text.count("{") == text.count("}"):
        inline = text[1:-1]
        text = ""
    elif text.startswith("{") and "}" not in text:
        # ``class Animal { +int age`` opens the body; later lines are members
        # until a `}`, which may end a member line (`+quack()}`).
        inline = "{"
        leading = text[1:].strip()
        text = ""
    if text:
        _fail(f"malformed statement at line {line_number}")
    return explicit, stereotypes, counted_css, inline, leading


def _open_class_body(inline: str | None, node: Node, line_number: int, stack: list[tuple[str, Node, int]]) -> None:
    if inline is None:
        return
    if inline == "{":
        stack.append(("class", node, line_number))
        return
    for part in inline.splitlines() or [inline]:
        _add_class_member(node, part)


def _emit_class_relationship(
    diagram: Diagram,
    scope: list[str],
    line_number: int,
    ends: tuple[str, str, str, str, str, str, str, str, str],
) -> None:
    left_head, line, right_head, raw_arrow, source_token, target_token, source_card, target_card, edge_label = ends
    kind, style, reverse, bidirectional, undirected, navigable = _class_relationship(
        left_head, line, right_head, raw_arrow, line_number
    )
    source_card = _class_plain(source_card)
    target_card = _class_plain(target_card)
    source_id, source_bare, source_label = _resolve_class(
        diagram, source_token, scope, line_number
    )
    target_id, target_bare, target_label = _resolve_class(
        diagram, target_token, scope, line_number
    )
    if reverse:
        source_id, target_id = target_id, source_id
        source_bare, target_bare = target_bare, source_bare
        source_label, target_label = target_label, source_label
        source_card, target_card = target_card, source_card
        navigable = {"source": "target", "target": "source"}.get(navigable, navigable)
    source_parent = _class_parent(diagram, source_id)
    target_parent = _class_parent(diagram, target_id)
    _ensure_class(diagram, source_id, source_bare, source_label, source_parent)
    _ensure_class(diagram, target_id, target_bare, target_label, target_parent)
    diagram.add_edge(
        source_id,
        target_id,
        _class_plain(edge_label),
        style,
        kind,
        bidirectional=bidirectional,
        undirected=undirected,
        kind=kind,
        source_cardinality=source_card,
        target_cardinality=target_card,
        navigable=navigable,
    )


def _emit_class_member(
    diagram: Diagram,
    scope: list[str],
    line_number: int,
    name: str,
    body: str,
) -> None:
    node_id, bare_name, label = _resolve_class(diagram, name, scope, line_number)
    parent = _class_parent(diagram, node_id)
    node = _ensure_class(diagram, node_id, bare_name, label, parent)
    _add_class_member(node, body)


def _parse_class_statement(
    diagram: Diagram,
    stack: list[tuple[str, Node, int]],
    line_number: int,
    text: str,
) -> None:
    scope = _class_namespace_ids(stack)
    # A class may share a name with a directive (`Link --> Page`,
    # `Callback : +run()`, `Note --> Other`). Parse the relationship or
    # member first. A line that only starts with the keyword is still
    # that directive.
    relationship = _class_relationship_ends(text)
    if relationship is not None:
        _emit_class_relationship(diagram, scope, line_number, relationship)
        return
    if not _CLASS_ACC_DIRECTIVE.match(text):
        member = _match_class_member(text)
        # ``Status:::muted`` is a css shorthand. The first colon is not a
        # member separator, so the line stays a counted style directive.
        if member is not None and not text[len(member[0]) :].lstrip().startswith(":::"):
            _emit_class_member(diagram, scope, line_number, member[0], member[1])
            return
    keyword = text.split(maxsplit=1)[0].casefold()
    if keyword in _CLASS_STYLE_KEYWORDS:
        diagram.discarded["style_directives"] += 1
        return
    if keyword in _CLASS_CLICK_KEYWORDS:
        diagram.discarded["click_handlers"] += 1
        return
    if _CLASS_ACC_DIRECTIVE.match(text):
        return
    note_text = _match_class_note(text)
    if note_text is not None:
        body = _class_plain(note_text)
        if body:
            diagram.notes.append(body)
        return
    if keyword == "note":
        _fail(f"malformed statement at line {line_number}")
    direction = _CLASS_DIRECTION.match(text)
    if direction:
        diagram.direction = direction.group(1).upper()
        return
    if keyword == "direction":
        _fail(f"malformed statement at line {line_number}")
    namespace = _CLASS_NAMESPACE.match(text)
    if namespace:
        name, _generic = _class_ref_parts(namespace.group("name"))
        if not name:
            _fail(f"malformed statement at line {line_number}")
        explicit, stereotypes, counted_css, inline, leading = _parse_class_tail(
            namespace.group("rest"), line_number
        )
        if counted_css:
            diagram.discarded["style_directives"] += 1
        # ``{`` opens a block. ``{}`` is an empty block. A namespace has no
        # one-line member list; anything else is malformed.
        if inline not in ("{", "") or leading:
            _fail(f"malformed statement at line {line_number}")
        parent = scope[-1] if scope else None
        node_id = f"{parent}.{name}" if parent and "." not in name else name
        label = explicit or name
        node = diagram.add_node(node_id, label, "container", parent, container=True)
        for stereotype in stereotypes:
            node.stereotype = stereotype if not node.stereotype else f"{node.stereotype}, {stereotype}"
        if inline == "{":
            stack.append(("namespace", node, line_number))
        return
    annotation = _match_class_annotation(text)
    if annotation:
        stereo_name, target = annotation
        bare, generic = _class_ref_parts(target)
        node_id, bare_name, label = _resolve_class(
            diagram, target, scope, line_number
        )
        # A standalone annotation declares the class in the current namespace
        # when it was not declared yet. ``_resolve_class`` already qualifies.
        parent = _class_parent(diagram, node_id)
        if parent is None and scope and node_id.startswith(scope[-1] + "."):
            parent = scope[-1]
        node = _ensure_class(
            diagram,
            node_id,
            bare_name,
            label or _class_display(bare, generic, ""),
            parent,
            explicit_label=bool(generic),
        )
        _apply_class_stereotype(node, stereo_name)
        return
    declaration = _match_class_decl(text)
    if declaration:
        name_token, rest = declaration
        bare, generic = _class_ref_parts(name_token)
        if not bare:
            _fail(f"malformed statement at line {line_number}")
        explicit, stereotypes, counted_css, inline, leading = _parse_class_tail(
            rest, line_number
        )
        if counted_css:
            diagram.discarded["style_directives"] += 1
        parent = scope[-1] if scope else None
        if parent and "." not in bare:
            node_id = f"{parent}.{bare}"
        else:
            node_id = bare
        label = _class_display(bare, generic, explicit)
        node = _ensure_class(
            diagram,
            node_id,
            bare,
            label,
            parent,
            explicit_label=bool(explicit),
        )
        for stereotype in stereotypes:
            _apply_class_stereotype(node, stereotype)
        _open_class_body(inline, node, line_number, stack)
        if leading:
            _add_class_member(node, leading)
        return
    if ":::" in text:
        diagram.discarded["style_directives"] += 1
        return
    if _find_class_arrow(text) is not None:
        _fail(f"malformed edge at line {line_number}")
    _fail(f"malformed statement at line {line_number}")


def _declared_namespace_classes(
    lines: list[tuple[int, str]], header_position: int
) -> dict[str, None]:
    """Return the id of every declared ``class``, in declaration order.

    Ids inside a namespace are qualified (``billing.Entry``); top-level ids
    are kept as written.

    A light first pass over the same statements ``_parse_class`` reads, in the
    same order: class bodies, ``accDescr`` blocks, relationships and members
    are skipped, and only namespace openers and class declarations count. A
    statement the full pass refuses stops the collection; that pass then
    reports it at its own line.
    """
    declared: dict[str, None] = {}
    stack: list[tuple[str, str]] = []
    in_acc_descr = False
    try:
        for line_number, raw in lines[header_position + 1 :]:
            if in_acc_descr:
                if "}" not in raw:
                    continue
                in_acc_descr = False
                raw = raw[raw.find("}") + 1 :]
            text = raw.strip()
            if not text or len(text) > MAX_STATEMENT_CHARS:
                continue
            if re.match(r"^accDescr\b\s*\{[^}]*$", text, re.I):
                in_acc_descr = True
                continue
            if stack and stack[-1][0] == "class":
                if "}" in text:
                    stack.pop()
                continue
            if text == "}":
                if stack:
                    stack.pop()
                continue
            if _class_relationship_ends(text) is not None:
                continue
            if not _CLASS_ACC_DIRECTIVE.match(text):
                member = _match_class_member(text)
                if member is not None and not text[len(member[0]) :].lstrip().startswith(":::"):
                    continue
            parent = stack[-1][1] if stack else None
            namespace = _CLASS_NAMESPACE.match(text)
            if namespace:
                name, _generic = _class_ref_parts(namespace.group("name"))
                _explicit, _stereo, _css, inline, _leading = _parse_class_tail(
                    namespace.group("rest"), line_number
                )
                if inline == "{" and name:
                    stack.append(("namespace", f"{parent}.{name}" if parent and "." not in name else name))
                continue
            declaration = _match_class_decl(text)
            if declaration:
                bare, _generic = _class_ref_parts(declaration[0])
                _explicit, _stereo, _css, inline, _leading = _parse_class_tail(
                    declaration[1], line_number
                )
                if parent and bare and "." not in bare:
                    declared.setdefault(f"{parent}.{bare}")
                elif not parent and bare:
                    declared.setdefault(bare)
                if inline == "{":
                    stack.append(("class", ""))
    except ExtractError:
        pass
    return declared


def _strip_class_comment(text: str) -> str:
    """Drop an inline `%%` comment from a top-level class statement.

    Mermaid's class lexer skips `%%` to the end of the line in its initial
    state, but a `: label` runs to the end of the line and keeps `%%` as text,
    as do quoted, backtick and `~generic~` spans.
    """
    closer = ""
    for index, char in enumerate(text):
        if closer:
            if char == closer:
                closer = ""
        elif char in "\"`~":
            closer = char
        elif char == ":" and text[index - 1 : index] != ":" and text[index + 1 : index + 2] != ":":
            return text
        elif text.startswith("%%", index) and not text.startswith("%%{", index):
            return text[:index].rstrip()
    return text


def _parse_class(
    diagram: Diagram, lines: list[tuple[int, str]], header_position: int
) -> None:
    """Parse ``classDiagram`` / ``classDiagram-v2`` into the class IR.

    Namespaces qualify ids the way PlantUML packages do (``billing.Entry``).
    Click, link, and callback targets are counted and never stored.
    """
    diagram._class_declared = _declared_namespace_classes(lines, header_position)
    stack: list[tuple[str, Node, int]] = []
    in_acc_descr = False
    for line_number, raw in lines[header_position + 1 :]:
        if in_acc_descr:
            if "}" not in raw:
                continue
            in_acc_descr = False
            raw = raw[raw.find("}") + 1 :]
        text = raw.strip()
        if not text:
            continue
        if len(text) > MAX_STATEMENT_CHARS:
            _statement_too_long(line_number)
        if re.match(r"^accDescr\b\s*\{[^}]*$", text, re.I):
            in_acc_descr = True
            continue
        if stack and stack[-1][0] == "class":
            # Mermaid lexes a body line up to the first `}` as a member and
            # that `}` closes the body, so `+quack()}` is a member and a close.
            close = text.find("}")
            if close < 0:
                _add_class_member(stack[-1][1], text)
                continue
            member = text[:close].strip()
            if member:
                _add_class_member(stack[-1][1], member)
            stack.pop()
            if text[close + 1 :].strip():
                _fail(f"malformed statement at line {line_number}")
            continue
        if not stack and not re.match(r"class(?!Def)", text):
            # Mermaid lexes `class` lines and namespace bodies without its
            # comment rule, so only other top-level statements drop `%%`.
            text = _strip_class_comment(text)
            if not text:
                continue
        if text == "}":
            if stack and stack[-1][0] == "namespace":
                stack.pop()
                continue
            _fail(f"malformed statement at line {line_number}")
        _parse_class_statement(diagram, stack, line_number, text)
    if stack:
        kind, _node, line_number = stack[-1]
        if kind == "class":
            _fail(f"unterminated class body at line {line_number}")
        _fail(f"unterminated namespace at line {line_number}")
    # A qualified class used before its namespace opened has no parent yet.
    # Attach it now, so where the reference sits never changes the grouping.
    for node in list(diagram.nodes):
        if node.parent is None and not node.container:
            parent = _class_parent(diagram, node.id)
            if parent is not None:
                diagram.add_node(node.id, "", "", parent)


# A sankey value keeps its source token. Float() would also accept `inf`,
# `nan`, and `1_000`, which are not numeric tokens in the diagram text.
_SANKEY_NUMBER = re.compile(
    r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
)


def _sankey_label(value: str, quoted: bool) -> str:
    """Normalize a CSV field to inert node text. Tags stay literal.

    A quoted leading or trailing space is part of the node. Stripping it
    collapses distinct nodes, and an acyclic chain of those nodes exits 2
    as a cycle. Surrounding whitespace on an unquoted field is not part of
    the token.
    """
    if not quoted:
        value = value.strip()
    text = html.unescape(_mermaid_entity_references(value))
    if not quoted:
        text = text.strip()
    return text


# Fixed-point text for a smaller quantity would print one zero per exponent
# digit, so a six-character token could become a several-hundred-digit label.
_SANKEY_FIXED_POINT_MIN_EXPONENT = -28


# Every accepted quantity is a finite float above the normal minimum, so its
# digits sit between 10**-308 and 10**309 plus the token's own digits. This
# precision holds an exact sum of MAX_EDGES such tokens; Inexact still traps.
_SANKEY_CONTEXT = Context(
    prec=MAX_STATEMENT_CHARS + 2 * 330 + 10,
    Emax=999_999,
    Emin=-999_999,
    traps=[InvalidOperation, Inexact],
)


def _sankey_add(left: Decimal, right: Decimal, line_number: int) -> Decimal:
    """Add two quantities exactly, or exit 2 rather than drop digits."""
    try:
        with localcontext(_SANKEY_CONTEXT):
            return left + right
    except (Inexact, InvalidOperation):
        _fail(f"sankey value cannot be summed exactly at line {line_number}")


def _sankey_decimal_text(value: Decimal) -> str:
    """Print a summed quantity without binary noise or a trailing `.0`."""
    if value == value.to_integral():
        return str(value.to_integral())
    if value.adjusted() < _SANKEY_FIXED_POINT_MIN_EXPONENT:
        return str(value.normalize())
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _sankey_quantity(token: str, line_number: int) -> tuple[float, Decimal]:
    """Return the float IR value and the exact decimal, or exit 2."""
    if _SANKEY_NUMBER.fullmatch(token) is None:
        _fail(f"non-numeric sankey value at line {line_number}")
    try:
        quantity = Decimal(token)
    except InvalidOperation:
        _fail(f"non-numeric sankey value at line {line_number}")
    try:
        number = float(quantity)
    except (OverflowError, ValueError):
        _fail(f"non-finite sankey value at line {line_number}")
    if not quantity.is_finite() or not math.isfinite(number):
        _fail(f"non-finite sankey value at line {line_number}")
    # A positive token below the normal float range (1e-400, 1e-310) would
    # reach the IR as 0.0 or a denormal and pass as a real flow.
    if quantity <= 0 or number < sys.float_info.min:
        _fail(f"zero or negative sankey value at line {line_number}")
    return number, quantity


def _sankey_json_float(value: Decimal, line_number: int) -> float:
    """Cast a summed quantity for the JSON IR, or exit 2 if it overflows.

    Each row is already a finite float. Two of those near ``1e308`` still
    sum past the float range and would be emitted as Infinity.
    """
    try:
        number = float(value)
    except (OverflowError, ValueError):
        _fail(f"non-finite sankey value at line {line_number}")
    if not value.is_finite() or not math.isfinite(number):
        _fail(f"non-finite sankey value at line {line_number}")
    return number


def _sankey_csv_fields(text: str, line_number: int) -> list[tuple[str, bool]]:
    """Split one RFC 4180 row. Quoted fields may contain commas; `""` is a quote.

    ``text`` is one whole record: a quoted field may span physical lines,
    and the caller joins them first.
    Whitespace around an unquoted field is not part of the token; whitespace
    inside quotes is. The bool is true when the field was quoted.
    """
    fields: list[tuple[str, bool]] = []
    current: list[str] = []
    state = "start"
    quoted_field = False
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if state == "quoted":
            if char == '"':
                if index + 1 < length and text[index + 1] == '"':
                    current.append('"')
                    index += 2
                    continue
                state = "after"
                index += 1
                continue
            current.append(char)
            index += 1
            continue
        if state == "after":
            if char == ",":
                fields.append(("".join(current), quoted_field))
                current = []
                quoted_field = False
                state = "start"
                index += 1
                continue
            if char.isspace():
                index += 1
                continue
            _fail(f"malformed sankey row at line {line_number}")
        if char == '"':
            if state == "unquoted":
                _fail(f"malformed sankey row at line {line_number}")
            state = "quoted"
            quoted_field = True
            index += 1
            continue
        if char == ",":
            fields.append(("".join(current), quoted_field))
            current = []
            quoted_field = False
            state = "start"
            index += 1
            continue
        if state == "start" and char.isspace():
            index += 1
            continue
        current.append(char)
        state = "unquoted"
        index += 1
    if state == "quoted":
        _fail(f"malformed sankey row at line {line_number}")
    fields.append(("".join(current), quoted_field))
    return fields


def _sankey_stages(nodes: list[Node], edges: list[Edge]) -> dict[str, int]:
    """Longest-path layer from sources. The caller has already rejected cycles."""
    outgoing: dict[str, list[str]] = {node.id: [] for node in nodes}
    indegree = {node.id: 0 for node in nodes}
    for edge in edges:
        outgoing[edge.source].append(edge.target)
        indegree[edge.target] = indegree.get(edge.target, 0) + 1
    rank = {node.id: 0 for node in nodes}
    queue = [node.id for node in nodes if indegree.get(node.id, 0) == 0]
    head = 0
    while head < len(queue):
        node_id = queue[head]
        head += 1
        for target in outgoing.get(node_id, []):
            if rank[node_id] + 1 > rank.get(target, 0):
                rank[target] = rank[node_id] + 1
            indegree[target] -= 1
            if indegree[target] == 0:
                queue.append(target)
    if len(queue) != len(nodes):
        _fail("sankey cycle")
    return rank


def _parse_sankey(
    diagram: Diagram, lines: list[tuple[int, str]], header_position: int
) -> None:
    """Read `source,target,value` rows into nodes, flows, and stage ranks."""
    records: list[tuple[int, str, str, str, Decimal]] = []
    # A quoted field may hold a line break (RFC 4180), so a record runs until
    # its quotes balance. Mermaid trims each physical line, so the parts are
    # trimmed too. The record keeps its first line number and the size cap.
    pending: list[str] = []
    start = 0
    for line_number, raw in lines[header_position + 1 :]:
        part = raw.strip()
        if pending:
            pending.append(part)
            text = "\n".join(pending)
            if len(text) > MAX_STATEMENT_CHARS:
                _statement_too_long(start)
            if text.count('"') % 2:
                continue
            pending = []
            line_number = start
        else:
            text = part
            if not text:
                continue
            if len(text) > MAX_STATEMENT_CHARS:
                _statement_too_long(line_number)
            if text.count('"') % 2:
                pending = [text]
                start = line_number
                continue
        fields = _sankey_csv_fields(text, line_number)
        if len(fields) != 3:
            _fail(f"wrong field count at line {line_number}")
        source = _sankey_label(fields[0][0], fields[0][1])
        target = _sankey_label(fields[1][0], fields[1][1])
        token = fields[2][0].strip()
        if not source or not target:
            _fail(f"empty sankey node at line {line_number}")
        if source == target:
            _fail(f"sankey self-loop at line {line_number}")
        _, quantity = _sankey_quantity(token, line_number)
        if len(records) >= MAX_EDGES:
            _fail(f"sankey row limit exceeded (max {MAX_EDGES})")
        records.append((line_number, source, target, token, quantity))
    if pending:
        _fail(f"malformed sankey row at line {start}")

    first_seen: dict[str, int] = {}
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    flow_order: list[tuple[str, str]] = []
    repeats = 0
    for line_number, source, target, token, quantity in records:
        if source not in first_seen:
            first_seen[source] = len(first_seen)
        if target not in first_seen:
            first_seen[target] = len(first_seen)
        key = (source, target)
        found = merged.get(key)
        if found is None:
            merged[key] = {
                "text": token,
                "value": quantity,
                "rows": 1,
                "line": line_number,
            }
            flow_order.append(key)
            continue
        found["rows"] += 1
        found["line"] = line_number
        found["value"] = _sankey_add(found["value"], quantity, line_number)
        try:
            merged_float = float(found["value"])
        except (OverflowError, ValueError):
            _fail(f"non-finite sankey value at line {line_number}")
        if not found["value"].is_finite() or not math.isfinite(merged_float):
            _fail(f"non-finite sankey value at line {line_number}")
        found["text"] = _sankey_decimal_text(found["value"])
        repeats += 1

    for name in first_seen:
        diagram.add_node(name, name)
    for source, target in flow_order:
        item = merged[(source, target)]
        diagram.flows.append(
            {
                "source": source,
                "target": target,
                "value": float(item["value"]),
                "value_text": item["text"],
            }
        )
        diagram.add_edge(source, target, label=item["text"])
    if diagram.edges and _has_cycle(diagram.nodes, diagram.edges):
        _fail("sankey cycle")
    ranks = _sankey_stages(diagram.nodes, diagram.edges) if diagram.nodes else {}
    inflow = {name: Decimal(0) for name in first_seen}
    outflow = {name: Decimal(0) for name in first_seen}
    line_of: dict[str, int] = {}
    for source, target in flow_order:
        item = merged[(source, target)]
        value = item["value"]
        # The row that pushes a node total past the float range, not a later
        # row that only mentions the same node.
        line_number = item["line"]
        outflow[source] = _sankey_add(outflow[source], value, line_number)
        inflow[target] = _sankey_add(inflow[target], value, line_number)
        line_of[source] = line_number
        line_of[target] = line_number
        _sankey_json_float(outflow[source], line_number)
        _sankey_json_float(inflow[target], line_number)

    def throughput(name: str) -> Decimal:
        incoming = inflow[name]
        outgoing_value = outflow[name]
        if incoming == 0:
            return outgoing_value
        if outgoing_value == 0:
            return incoming
        return max(incoming, outgoing_value)

    stage_count = (max(ranks.values()) + 1) if ranks else 0
    diagram.sankey_stages = stage_count
    diagram.sankey_repeats = repeats
    source_total = Decimal(0)
    sink_total = Decimal(0)
    for name in first_seen:
        if inflow[name] == 0:
            source_total = _sankey_add(source_total, outflow[name], line_of[name])
        if outflow[name] == 0:
            sink_total = _sankey_add(sink_total, inflow[name], line_of[name])
    diagram.sankey_source_total = _sankey_decimal_text(source_total)
    diagram.sankey_sink_total = _sankey_decimal_text(sink_total)
    if stage_count != SANKEY_COLUMNS:
        diagram.notes.append(
            f"stages: {stage_count}; the Sankey type is 3 columns, "
            "split into two linked diagrams"
        )
    for name in sorted(first_seen, key=first_seen.get):
        if inflow[name] > 0 and outflow[name] > 0 and inflow[name] != outflow[name]:
            diagram.notes.append(
                f"pass-through {name} inflow {_sankey_decimal_text(inflow[name])} "
                f"outflow {_sankey_decimal_text(outflow[name])}; "
                "print both, do not rebalance"
            )
    if repeats:
        noun = "row" if repeats == 1 else "rows"
        diagram.notes.append(f"{repeats} repeated source,target {noun} summed")
    for name in first_seen:
        line_number = line_of[name]
        diagram.sankey_metrics[name] = {
            "inflow": _sankey_json_float(inflow[name], line_number),
            "outflow": _sankey_json_float(outflow[name], line_number),
            "throughput": _sankey_json_float(throughput(name), line_number),
            "stage": ranks.get(name, 0),
            "inflow_text": _sankey_decimal_text(inflow[name]),
            "outflow_text": _sankey_decimal_text(outflow[name]),
            "throughput_text": _sankey_decimal_text(throughput(name)),
        }
    diagram.nodes.sort(key=lambda node: (ranks.get(node.id, 0), first_seen[node.id]))


def _sankey_header_tail(text: str) -> tuple[str, int]:
    """Return the CSV row on a sankey header, and how many directives it held.

    `_prepared_lines` blanks a `%%` comment only when the line starts with it.
    A comment or `%%{...}%%` directive sharing the header line has to be
    removed before that tail is reinserted, or the comment is parsed as a
    CSV row. Quoted `%%` stays label text.
    """
    kept: list[str] = []
    directives = 0
    quoted = False
    index = 0
    length = len(text)
    while index < length:
        if text[index] == '"':
            if quoted and index + 1 < length and text[index + 1] == '"':
                kept.append('""')
                index += 2
                continue
            quoted = not quoted
            kept.append('"')
            index += 1
            continue
        if not quoted and text.startswith("%%{", index):
            end = text.find("}%%", index + 3)
            if end == -1:
                break
            directives += 1
            index = end + 3
            continue
        if not quoted and text.startswith("%%", index):
            break
        kept.append(text[index])
        index += 1
    return "".join(kept).strip(), directives


def parse_block(block: SourceBlock) -> Diagram:
    lines, config_directives = _prepared_lines(block)
    kind, direction, header_position = _kind_and_direction(lines)
    if kind == "flowchart":
        # `graph TD; A-->B;` is valid: statements may follow the header's
        # semicolon on the same line, so keep them as the first statement.
        line_number, header = lines[header_position]
        rest = FLOWCHART_HEADER.match(header)
        tail = header[rest.end() :].lstrip() if rest else ""
        if tail.startswith(";"):
            lines[header_position] = (line_number, header[: rest.end()])
            lines.insert(header_position + 1, (line_number, tail[1:]))
    if kind == "quadrant":
        line_number, header = lines[header_position]
        rest = re.match(r"^\s*quadrantChart\b", header, re.I)
        tail = header[rest.end() :].lstrip() if rest else ""
        if tail.startswith(";"):
            tail = tail[1:]
        if tail:
            lines[header_position] = (line_number, header[: rest.end()] if rest else header)
            lines.insert(header_position + 1, (line_number, tail))
    if kind == "classDiagram":
        line_number, header = lines[header_position]
        rest = re.match(r"^\s*classDiagram(?:-v2)?\b", header, re.I)
        tail = header[rest.end() :].strip() if rest else ""
        if tail:
            lines[header_position] = (line_number, header[: rest.end()] if rest else header)
            lines.insert(header_position + 1, (line_number, tail))
    if kind == "sankey":
        line_number, header = lines[header_position]
        rest = re.match(r"^\s*sankey(?:-beta)?(?![\w-])", header, re.I)
        tail, directives = _sankey_header_tail(header[rest.end() :] if rest else "")
        config_directives += directives
        if tail:
            lines[header_position] = (line_number, header[: rest.end()] if rest else header)
            lines.insert(header_position + 1, (line_number, tail))
    if kind == "gitGraph":
        line_number, header = lines[header_position]
        parsed = _split_git_header(header)
        if parsed is None:
            _fail(f"malformed gitGraph header at line {line_number}")
        _direction, tail, header_end = parsed
        if tail:
            lines[header_position] = (line_number, header[:header_end].rstrip())
            lines.insert(header_position + 1, (line_number, tail))
    diagram = Diagram(block.index, kind, block.source_line, direction=direction)
    diagram.discarded["config_directives"] = config_directives
    if kind == "flowchart":
        _parse_flowchart(diagram, lines, header_position)
    elif kind == "sequenceDiagram":
        _parse_sequence(diagram, lines, header_position)
    elif kind == "stateDiagram-v2":
        _parse_state(diagram, lines, header_position)
    elif kind == "quadrant":
        _parse_quadrant(diagram, lines, header_position)
    elif kind == "classDiagram":
        _parse_class(diagram, lines, header_position)
    elif kind == "sankey":
        _parse_sankey(diagram, lines, header_position)
    elif kind == "gitGraph":
        _parse_gitgraph(diagram, lines, header_position, block.text)
    else:
        _parse_er(diagram, lines, header_position)
    _finalize_degrees(diagram)
    return diagram


def _finalize_degrees(diagram: Diagram) -> None:
    nodes = diagram.node_map
    for edge in diagram.edges:
        if edge.source in nodes:
            nodes[edge.source].out_degree += 1
        if edge.target in nodes:
            nodes[edge.target].in_degree += 1
        if edge.bidirectional:
            if edge.source in nodes:
                nodes[edge.source].in_degree += 1
            if edge.target in nodes:
                nodes[edge.target].out_degree += 1


def _has_cycle(nodes: list[Node], edges: list[Edge]) -> bool:
    adjacency: dict[str, list[str]] = {node.id: [] for node in nodes}
    for edge in edges:
        if edge.source in adjacency and edge.target in adjacency:
            adjacency[edge.source].append(edge.target)
            if edge.bidirectional:
                adjacency[edge.target].append(edge.source)
    WHITE, GREY, BLACK = 0, 1, 2
    colors = {node.id: WHITE for node in nodes}

    def visit(start: str) -> bool:
        stack: list[tuple[str, Any]] = [(start, iter(adjacency[start]))]
        colors[start] = GREY
        while stack:
            node_id, targets = stack[-1]
            for target in targets:
                if colors.get(target, BLACK) == GREY:
                    return True
                if colors.get(target, BLACK) == WHITE:
                    colors[target] = GREY
                    stack.append((target, iter(adjacency.get(target, []))))
                    break
            else:
                colors[node_id] = BLACK
                stack.pop()
        return False

    return any(colors[node.id] == WHITE and visit(node.id) for node in nodes)


def shape_family(shape: str) -> str:
    return "container" if shape == "container" else shape


def analyze(diagram: Diagram) -> dict[str, Any]:
    if diagram.kind == "gitGraph":
        count = len(diagram.commits)
        lane_count = len(diagram.lanes)
        over = lane_count > RECOMMENDED_GIT_LANES or count > RECOMMENDED_GIT_COMMITS_MAX
        return {
            "nodes_total": count,
            "nodes_drawable": count,
            "containers": lane_count,
            "leaves": count,
            "edges_total": sum(len(commit["parents"]) for commit in diagram.commits),
            "edges_labeled": 0,
            "edges_dangling": 0,
            "max_depth": 0,
            "shapes": {"commit": count} if count else {},
            "has_cycle": False,
            "hubs": [],
            "entry_points": [],
            "terminals": [],
            "orphans": [],
            "type_candidates": ["git graph"],
            "collapsible_groups": [],
            "over_node_budget": over,
            "over_edge_budget": False,
        }
    if diagram.kind == "quadrant":
        count = len(diagram.points)
        return {
            "nodes_total": count,
            "nodes_drawable": count,
            "containers": 0,
            "leaves": count,
            "edges_total": 0,
            "edges_labeled": 0,
            "edges_dangling": 0,
            "max_depth": 0,
            "shapes": {"point": count} if count else {},
            "has_cycle": False,
            "hubs": [],
            "entry_points": [],
            "terminals": [],
            "orphans": [],
            "type_candidates": ["quadrant"],
            "collapsible_groups": [],
            "over_node_budget": count > RECOMMENDED_QUADRANT_POINTS,
            "over_edge_budget": False,
        }
    if diagram.kind == "sankey":
        count = len(diagram.nodes)
        flows = len(diagram.flows)
        return {
            "nodes_total": count,
            "nodes_drawable": count,
            "containers": 0,
            "leaves": count,
            "edges_total": flows,
            "edges_labeled": flows,
            "edges_dangling": 0,
            "max_depth": 0,
            "shapes": {"sankey": count} if count else {},
            "has_cycle": False,
            "hubs": [],
            "entry_points": [],
            "terminals": [],
            "orphans": [],
            "type_candidates": ["sankey"],
            "collapsible_groups": [],
            "over_node_budget": count > RECOMMENDED_SANKEY_NODES,
            "over_edge_budget": flows > RECOMMENDED_SANKEY_FLOWS,
        }
    containers = [node for node in diagram.nodes if node.container or node.children]
    leaves = [node for node in diagram.nodes if not (node.container or node.children)]
    shapes: dict[str, int] = {}
    for node in diagram.nodes:
        family = shape_family(node.shape)
        shapes[family] = shapes.get(family, 0) + 1

    def name(node: Node) -> str:
        return node.label.replace("\n", " · ") or node.id

    hubs = [
        {"id": node.id, "label": name(node), "degree": node.in_degree + node.out_degree}
        for node in sorted(
            leaves,
            key=lambda item: (item.in_degree + item.out_degree, item.id),
            reverse=True,
        )[:5]
        if node.in_degree + node.out_degree > 0
    ]
    entry_points = [name(node) for node in leaves if node.out_degree and not node.in_degree]
    terminals = [name(node) for node in leaves if node.in_degree and not node.out_degree]
    orphans = [name(node) for node in leaves if not node.in_degree and not node.out_degree]
    candidates = {
        "flowchart": ["flowchart" if shapes.get("rhombus") else "architecture", "architecture"],
        "sequenceDiagram": ["sequence"],
        "stateDiagram-v2": ["state machine"],
        "erDiagram": ["ER / data model"],
        "classDiagram": ["UML class"],
    }[diagram.kind]
    candidates = list(dict.fromkeys(candidates))
    collapsible = [
        {
            "id": node.id,
            "label": name(node),
            "children": len(node.children),
            "child_labels": [
                name(diagram.node_map[child])
                for child in node.children
                if child in diagram.node_map
            ][:8],
        }
        for node in containers
        if node.children
    ]
    collapsible.sort(key=lambda item: item["children"], reverse=True)
    drawable = len(leaves)
    return {
        "nodes_total": len(diagram.nodes),
        "nodes_drawable": drawable,
        "containers": len(containers),
        "leaves": len(leaves),
        "edges_total": len(diagram.edges),
        "edges_labeled": sum(bool(edge.label) for edge in diagram.edges),
        "edges_dangling": 0,
        "max_depth": max((node.depth for node in diagram.nodes), default=0),
        "shapes": dict(sorted(shapes.items(), key=lambda item: (-item[1], item[0]))),
        "has_cycle": _has_cycle(diagram.nodes, diagram.edges),
        "hubs": hubs,
        "entry_points": entry_points[:6],
        "terminals": terminals[:6],
        "orphans": orphans[:6],
        "type_candidates": candidates,
        "collapsible_groups": collapsible[:8],
        "over_node_budget": drawable > 9,
        "over_edge_budget": len(diagram.edges) > 12,
    }


def _escape_markdown(text: str) -> str:
    encoded = html.escape(text, quote=False)
    return re.sub(r"([\\`*{}\[\]()#+\-.!_|>])", r"\\\1", encoded)


# Every terminator str.splitlines() honours, CRLF first so it stays one break.
# Labels and gitGraph ids are entity-decoded before they reach the digest, so
# ``&#13;`` or ``&#8232;`` in the source arrive here as the raw character.
_TABLE_LINE_BREAK = re.compile("\r\n|[\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029]")


def _escape_table(text: str) -> str:
    return _escape_markdown(_TABLE_LINE_BREAK.sub(" ⏎ ", text))


def _block_summary(
    block: SourceBlock, selected_by_index: dict[int, Diagram]
) -> str:
    """Describe selected blocks without parsing unselected source."""
    diagram = selected_by_index.get(block.index)
    if diagram is None:
        return f"[{block.index}] not selected"
    try:
        diagram = parse_block(block)
    except ExtractError as error:
        return f"[{block.index}] unparsed: {_escape_markdown(str(error))}"
    if diagram.kind == "quadrant":
        return f"[{diagram.index}] {diagram.kind} ({len(diagram.points)}p)"
    if diagram.kind == "gitGraph":
        return (
            f"[{diagram.index}] {diagram.kind} "
            f"({len(diagram.lanes)}l/{len(diagram.commits)}c)"
        )
    return f"[{diagram.index}] {diagram.kind} ({len(diagram.nodes)}n/{len(diagram.edges)}e)"


# The keyword that opens each extra region of a fragment: `else` in alt, `and` in par, `option` in critical.
REGION_KEYWORDS = {"alt": "else", "par": "and", "critical": "option"}


def _fragment_digest(item: dict[str, Any]) -> str:
    keyword = REGION_KEYWORDS.get(item["kind"], "else")
    parts = [item["label"] or "unlabeled"] + [f"{keyword}: {region or 'unlabeled'}" for region in item["regions"]]
    return " | ".join(_escape_table(part) for part in parts)


def _axis_digest(axis: dict[str, str]) -> str:
    low = _escape_markdown(axis.get("low") or "") or "—"
    high = _escape_markdown(axis.get("high") or "") or "—"
    return f"{low} → {high}"


def _sankey_digest_header(diagram: Diagram, info: dict[str, Any]) -> list[str]:
    """Stages, conserved totals, and the flags the drawing step must not 'fix'."""
    flags = [
        note
        for note in diagram.notes
        if note.startswith("stages:") or note.startswith("pass-through ")
    ]
    flag_text = (
        "; ".join(_escape_markdown(flag) for flag in flags) if flags else "none"
    )
    return [
        "- source layout: none (Mermaid is layout-free); kind: sankey",
        f"- stages: {diagram.sankey_stages}",
        f"- nodes: {info['nodes_total']}",
        f"- flows: {info['edges_total']}",
        f"- repeated rows summed: {diagram.sankey_repeats}",
        f"- source total: {diagram.sankey_source_total}",
        f"- sink total: {diagram.sankey_sink_total}",
        f"- flags: {flag_text}",
        f"- type candidates: {', '.join(info['type_candidates'])}",
        f"- budget: nodes {'OVER' if info['over_node_budget'] else 'ok'} "
        f"(max {RECOMMENDED_SANKEY_NODES}), "
        f"flows {'OVER' if info['over_edge_budget'] else 'ok'} "
        f"(max {RECOMMENDED_SANKEY_FLOWS})",
    ]


def _git_join(values: list[str] | None) -> str:
    if not values:
        return "—"
    # Same cell escaping as id, tag, and msg: a decoded newline must not
    # become a new digest row.
    return ", ".join(_escape_table(value) for value in values)


def _gitgraph_digest_header(diagram: Diagram, info: dict[str, Any]) -> list[str]:
    lane_ids = ", ".join(_escape_table(lane["id"]) for lane in diagram.lanes) or "—"
    focal = [
        _escape_table(commit["id"]) for commit in diagram.commits if commit.get("focal")
    ]
    lane_count = len(diagram.lanes)
    commit_count = len(diagram.commits)
    lane_budget = "OVER" if lane_count > RECOMMENDED_GIT_LANES else "ok"
    commit_budget = "OVER" if commit_count > RECOMMENDED_GIT_COMMITS_MAX else "ok"
    floor = "under" if commit_count < RECOMMENDED_GIT_COMMITS_MIN else "ok"
    return [
        "- source layout: none (Mermaid is layout-free); "
        f"kind: gitGraph; direction: {diagram.direction}",
        f"- lanes ({lane_count}): {lane_ids}",
        f"- commits: {commit_count}",
        f"- focal candidates: {', '.join(focal) or '—'}",
        f"- type candidates: {', '.join(info['type_candidates'])}",
        f"- budget: lanes {lane_budget} (max {RECOMMENDED_GIT_LANES}), "
        f"commits {commit_budget} (max {RECOMMENDED_GIT_COMMITS_MAX}), "
        f"commits {floor} (min {RECOMMENDED_GIT_COMMITS_MIN})",
    ]


def _quadrant_digest_header(diagram: Diagram, info: dict[str, Any]) -> list[str]:
    cells = "; ".join(
        f"{index}={_escape_markdown(diagram.quadrants.get(index) or '') or '—'}"
        for index in ("1", "2", "3", "4")
    )
    return [
        "- source layout: none (Mermaid is layout-free); kind: quadrantChart",
        f"- title: {_escape_markdown(diagram.title) or '—'}",
        f"- x-axis: {_axis_digest(diagram.x_axis)}",
        f"- y-axis: {_axis_digest(diagram.y_axis)}",
        f"- quadrants: {cells}",
        f"- points: {len(diagram.points)}",
        f"- type candidates: {', '.join(info['type_candidates'])}",
        f"- budget: points {'OVER' if info['over_node_budget'] else 'ok'} "
        f"(recommended max {RECOMMENDED_QUADRANT_POINTS})",
    ]


def _class_node_ref(node: Node) -> str:
    """Name a class by id, plus its label when that differs.

    Two classes named Entry in different namespaces share a label, so the
    class digest names every node by the id its edges use.
    """
    label = node.label.replace("\n", " · ")
    if not label or label == node.id:
        return node.id
    return f"{node.id} ({label})"


def digest(
    path: Path,
    blocks: list[SourceBlock],
    selected: list[Diagram],
    max_rows: int,
) -> str:
    output = [f"# Mermaid IR — {path.name}", ""]
    selected_by_index = {diagram.index: diagram for diagram in selected}
    output.append(
        f"{len(blocks)} diagram(s): "
        + ", ".join(_block_summary(block, selected_by_index) for block in blocks)
    )
    for diagram in selected:
        info = analyze(diagram)
        output.extend(["", f"## Diagram {diagram.index} — {diagram.kind}", ""])
        if diagram.kind == "quadrant":
            output.extend(_quadrant_digest_header(diagram, info))
        elif diagram.kind == "sankey":
            output.extend(_sankey_digest_header(diagram, info))
        elif diagram.kind == "gitGraph":
            output.extend(_gitgraph_digest_header(diagram, info))
        else:
            output.extend(
                [
                    f"- source layout: none (Mermaid is layout-free); direction: {diagram.direction}",
                    f"- nodes: {info['nodes_total']} total / {info['nodes_drawable']} drawable / "
                    f"{info['containers']} containers, depth {info['max_depth']}",
                    f"- edges: {info['edges_total']} ({info['edges_labeled']} labeled, "
                    f"{info['edges_dangling']} dangling), cycle: {info['has_cycle']}",
                    f"- shapes: {info['shapes']}",
                    f"- type candidates: {', '.join(info['type_candidates'])}",
                    f"- budget: nodes {'OVER' if info['over_node_budget'] else 'ok'} (max 9), "
                    f"edges {'OVER' if info['over_edge_budget'] else 'ok'} (max 12)",
                ]
            )
        if any(diagram.discarded.values()):
            output.append(
                f"- discarded: {diagram.discarded['style_directives']} style directives, "
                f"{diagram.discarded['click_handlers']} click handlers, "
                f"{diagram.discarded['config_directives']} config directives"
            )
        if diagram.fragments:
            fragments = ", ".join(
                f"{item['kind']}({_fragment_digest(item)})" for item in diagram.fragments
            )
            output.append(f"- fragments: {fragments}")
        if diagram.autonumber:
            numbering = "; ".join(
                "off" if item["off"] else f"from {item['start']}, step {item['step']}"
                for item in diagram.autonumber
            )
            output.append(f"- autonumber: {numbering}")
        if diagram.notes:
            output.append(
                f"- notes: {'; '.join(_escape_table(note) for note in diagram.notes[:6])}"
            )
        class_diagram = diagram.kind == "classDiagram"
        by_id = diagram.node_map
        if class_diagram:
            leaves = [
                node for node in diagram.nodes if not (node.container or node.children)
            ]
            entry_labels = [
                _class_node_ref(node)
                for node in leaves
                if node.out_degree and not node.in_degree
            ][:6]
            terminal_labels = [
                _class_node_ref(node)
                for node in leaves
                if node.in_degree and not node.out_degree
            ][:6]
            orphan_labels = [
                _class_node_ref(node)
                for node in leaves
                if not node.in_degree and not node.out_degree
            ][:6]
        else:
            entry_labels = info["entry_points"]
            terminal_labels = info["terminals"]
            orphan_labels = info["orphans"]
        if info["hubs"]:
            hub_bits = []
            for hub in info["hubs"]:
                node = by_id.get(hub["id"])
                label = (
                    _class_node_ref(node)
                    if class_diagram and node is not None
                    else hub["label"]
                )
                hub_bits.append(f"{_escape_markdown(label)}({hub['degree']})")
            output.append("- hubs (focal candidates): " + ", ".join(hub_bits))
        if entry_labels:
            output.append(
                "- entry points: "
                + ", ".join(_escape_markdown(label) for label in entry_labels)
            )
        if terminal_labels:
            output.append(
                "- terminals: "
                + ", ".join(_escape_markdown(label) for label in terminal_labels)
            )
        if orphan_labels:
            output.append(
                "- unconnected: "
                + ", ".join(_escape_markdown(label) for label in orphan_labels)
            )
        if info["collapsible_groups"]:
            output.append("- collapsible groups (simplify here first):")
            for group in info["collapsible_groups"]:
                if class_diagram:
                    node = by_id.get(group["id"])
                    label = _class_node_ref(node) if node is not None else group["label"]
                    children = [
                        _class_node_ref(by_id[child])
                        for child in (node.children if node is not None else [])
                        if child in by_id
                    ][:8]
                else:
                    label = group["label"]
                    children = group["child_labels"]
                output.append(
                    f"  - {_escape_markdown(label)} — {group['children']} children: "
                    + ", ".join(_escape_markdown(child) for child in children)
                )

        if diagram.kind == "quadrant":
            output.extend(
                [
                    "",
                    "### Points",
                    "",
                    "| label | x | y |",
                    "|---|---|---|",
                ]
            )
            for point in diagram.points[:max_rows]:
                output.append(
                    f"| {_escape_table(point['label'])} | {point['x']} | {point['y']} |"
                )
            if len(diagram.points) > max_rows:
                output.append(
                    f"| … | +{len(diagram.points) - max_rows} more (use --json) | |"
                )
            continue

        if diagram.kind == "gitGraph":
            output.extend(
                [
                    "",
                    "### Commits",
                    "",
                    "| id | lane | column | parents | merge | tag | type | msg | cherry_of | cherry_parent |",
                    "|---|---|---|---|---|---|---|---|---|---|",
                ]
            )
            for commit in diagram.commits[:max_rows]:
                output.append(
                    f"| {_escape_table(commit['id'])} | {_escape_table(commit['lane'])} | "
                    f"{commit['column']} | {_git_join(commit['parents'])} | "
                    f"{_git_join(commit['merge'])} | {_escape_table(commit['tag'] or '') or '—'} | "
                    f"{commit['type']} | {_escape_table(commit['msg']) or '—'} | "
                    f"{_escape_table(commit['cherry_of'] or '') or '—'} | "
                    f"{_escape_table(commit['cherry_parent'] or '') or '—'} |"
                )
            if len(diagram.commits) > max_rows:
                output.append(
                    f"| … | +{len(diagram.commits) - max_rows} more (use --json) | | | | | | | | |"
                )
            continue

        if diagram.kind == "sankey":
            output.extend(
                [
                    "",
                    "### Nodes",
                    "",
                    "| label | stage | inflow | outflow | throughput |",
                    "|---|---|---|---|---|",
                ]
            )
            for node in diagram.nodes[:max_rows]:
                item = diagram.sankey_metrics[node.id]
                output.append(
                    f"| {_escape_table(node.label)} | {item['stage']} | "
                    f"{item['inflow_text']} | {item['outflow_text']} | "
                    f"{item['throughput_text']} |"
                )
            if len(diagram.nodes) > max_rows:
                output.append(
                    f"| … | +{len(diagram.nodes) - max_rows} more (use --json) | | | |"
                )
            output.extend(
                [
                    "",
                    "### Flows",
                    "",
                    "| source | target | value_text | value |",
                    "|---|---|---|---|",
                ]
            )
            for flow in diagram.flows[:max_rows]:
                output.append(
                    f"| {_escape_table(flow['source'])} | {_escape_table(flow['target'])} | "
                    f"{_escape_table(flow['value_text'])} | {flow['value']} |"
                )
            if len(diagram.flows) > max_rows:
                output.append(
                    f"| … | +{len(diagram.flows) - max_rows} more (use --json) | | |"
                )
            continue

        if class_diagram:
            output.extend(
                [
                    "",
                    "### Nodes",
                    "",
                    "| id | label | shape | stereotype | depth | parent | deg | fields |",
                    "|---|---|---|---|---|---|---|---|",
                ]
            )
        else:
            output.extend(
                [
                    "",
                    "### Nodes",
                    "",
                    "| id | label | shape | depth | parent | deg | fields |",
                    "|---|---|---|---|---|---|---|",
                ]
            )
        for node in diagram.nodes[:max_rows]:
            if class_diagram:
                output.append(
                    f"| {_escape_table(node.id)} | {_escape_table(node.label)} | {node.shape} | "
                    f"{_escape_table(node.stereotype) or '-'} | "
                    f"{node.depth} | {_escape_table(node.parent or '') or '-'} | {node.in_degree}/{node.out_degree} | "
                    f"{_escape_table('; '.join(node.fields)) or '-'} |"
                )
            else:
                output.append(
                    f"| {_escape_table(node.id)} | {_escape_table(node.label)} | {node.shape} | "
                    f"{node.depth} | {_escape_table(node.parent or '') or '-'} | {node.in_degree}/{node.out_degree} | "
                    f"{_escape_table('; '.join(node.fields)) or '-'} |"
                )
        if len(diagram.nodes) > max_rows:
            extra = "| | | | | | |" if class_diagram else "| | | | | |"
            output.append(
                f"| … | +{len(diagram.nodes) - max_rows} more (use --json) {extra}"
            )

        output.extend(
            [
                "",
                "### Edges",
                "",
                "| source | target | label | style |",
                "|---|---|---|---|",
            ]
        )
        names = {
            node.id: _class_node_ref(node) if class_diagram else node.label.split("\n")[0]
            for node in diagram.nodes
        }
        for edge in diagram.edges[:max_rows]:
            marks = [edge.style, edge.kind or edge.arrowhead]
            if edge.bidirectional:
                marks.append("bidir")
            if edge.undirected:
                marks.append("undirected")
            if class_diagram and edge.navigable:
                marks.append(f"navigable {edge.navigable}")
            if class_diagram and (edge.source_cardinality or edge.target_cardinality):
                ends = []
                if edge.source_cardinality:
                    ends.append(f"{_escape_table(edge.source_cardinality)} (source)")
                if edge.target_cardinality:
                    ends.append(f"{_escape_table(edge.target_cardinality)} (target)")
                marks.append("cardinality " + " .. ".join(ends))
            output.append(
                f"| {_escape_table(names.get(edge.source, edge.source))} | "
                f"{_escape_table(names.get(edge.target, edge.target))} | "
                f"{_escape_table(edge.label) or '-'} | {' '.join(marks)} |"
            )
        if len(diagram.edges) > max_rows:
            output.append(
                f"| … | +{len(diagram.edges) - max_rows} more (use --json) | | |"
            )
    output.append("")
    return "\n".join(output)


_CLASS_EDGE_KEYS = ("kind", "source_cardinality", "target_cardinality", "navigable")


def _node_json(node: Node, kind: str) -> dict[str, Any]:
    payload = asdict(node)
    if kind != "classDiagram":
        payload.pop("stereotype", None)
    return payload


def _edge_json(edge: Edge, kind: str) -> dict[str, Any]:
    payload = asdict(edge)
    if kind != "classDiagram":
        for key in _CLASS_EDGE_KEYS:
            payload.pop(key, None)
    return payload


def _diagram_json(diagram: Diagram) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "index": diagram.index,
        "kind": diagram.kind,
        "source_line": diagram.source_line,
        "direction": diagram.direction,
        "analysis": analyze(diagram),
        "discarded": diagram.discarded,
        "fragments": diagram.fragments,
        "notes": diagram.notes,
        "autonumber": diagram.autonumber,
        "nodes": [_node_json(node, diagram.kind) for node in diagram.nodes],
        "edges": [_edge_json(edge, diagram.kind) for edge in diagram.edges],
    }
    if diagram.kind == "quadrant":
        payload["title"] = diagram.title
        payload["x_axis"] = dict(diagram.x_axis)
        payload["y_axis"] = dict(diagram.y_axis)
        payload["quadrants"] = dict(diagram.quadrants)
        payload["points"] = [dict(point) for point in diagram.points]
    if diagram.kind == "sankey":
        for node in payload["nodes"]:
            metrics = diagram.sankey_metrics.get(node["id"], {})
            node["inflow"] = metrics.get("inflow", 0.0)
            node["outflow"] = metrics.get("outflow", 0.0)
            node["throughput"] = metrics.get("throughput", 0.0)
            node["stage"] = metrics.get("stage", 0)
        payload["flows"] = [dict(item) for item in diagram.flows]
    if diagram.kind == "gitGraph":
        payload["lanes"] = [dict(lane) for lane in diagram.lanes]
        payload["commits"] = [dict(commit) for commit in diagram.commits]
    return payload


def to_json(path: Path, blocks: list[SourceBlock], selected: list[Diagram]) -> str:
    return json.dumps(
        {
            "source": str(path),
            "diagrams_total": len(blocks),
            "diagrams": [_diagram_json(diagram) for diagram in selected],
        },
        indent=2,
        ensure_ascii=False,
    )


def select_blocks(blocks: list[SourceBlock], selector: str | None) -> list[SourceBlock]:
    """Pick blocks before parsing, so a bad block fails only when selected."""
    if selector is None:
        return blocks[:1]
    if selector == "all":
        return blocks
    if selector.isdecimal():
        index = int(selector)
        selected = [block for block in blocks if block.index == index]
        if not selected:
            _fail(f"no diagram with index {index} (have 0..{len(blocks) - 1})")
        return selected
    _fail("--diagram must be an index or 'all'")


def main(argv: list[str] | None = None) -> int:
    try:
        return _run(argv)
    except ExtractError as error:
        print(f"mermaid_extract: {error}", file=sys.stderr)
        raise SystemExit(2) from None


def _run(argv: list[str] | None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("file", help=".mmd, .mermaid, or Markdown with mermaid fences")
    parser.add_argument(
        "--diagram", help="diagram index or 'all' (default: first diagram)"
    )
    parser.add_argument("--json", action="store_true", help="emit the full IR as JSON")
    parser.add_argument(
        "--max-rows",
        type=int,
        default=40,
        help="rows per table in the Markdown digest (default 40)",
    )
    parser.add_argument("--out", help="write to this path instead of stdout")
    args = parser.parse_args(argv)
    if args.max_rows < 1:
        _fail("--max-rows must be at least 1")

    path = Path(args.file)
    if not path.is_file():
        _fail(f"{path}: no such file")
    blocks = load_blocks(path)
    selected = [parse_block(block) for block in select_blocks(blocks, args.diagram)]
    output = (
        to_json(path, blocks, selected)
        if args.json
        else digest(path, blocks, selected, args.max_rows)
    )
    if args.out:
        try:
            Path(args.out).write_text(output, encoding="utf-8")
        except OSError as error:
            _fail(f"cannot write {args.out}: {error}")
        print(f"wrote {args.out} ({len(output)} bytes)")
    else:
        sys.stdout.write(output if output.endswith("\n") else output + "\n")
    return 0


if __name__ == "__main__":
    _configure_stdout_utf8()
    raise SystemExit(main())
