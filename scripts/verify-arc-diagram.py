#!/usr/bin/env python3
"""Verify that an arc diagram's drawn arcs match the spans they declare.

An arc diagram makes one hard claim: nodes sit on one baseline at one shared
pitch, and every pairwise import is a semicircle whose height is exactly how
many seats it skips. Both halves can be broken without anything erroring: a
decorative tall arc on a neighbour reads as a skip-layer import, and a node
nudged off the pitch makes two spans of the same count draw at two heights.

`lint-skin.py` reads colors and fonts and `verify-geometry.py` reads label
masks; neither compares a drawn radius against the span bound to it.

Nine invariants:

1. ONE BASELINE - every node shares one y. The line is a seat rail, not a
   value axis; a node off the rail is a different layout grammar.

2. ONE PITCH - consecutive nodes, ordered by x, share one spacing. Height
   can only encode span when a seat is a constant.

3. SEMICIRCLE ARCS - each arc is `M x1,y A r,r 0 0 1 x2,y` with y on the
   baseline, sweep 1 (the arc rises in SVG coordinates), and r equal to
   half the endpoint distance. A quadratic that peaks wherever the author
   liked is not this variant.

4. SPAN IS THE SEAT COUNT - `data-span` equals how many seats sit between
   the two named nodes, inclusive of the far one (`|i-j|`). r must also
   equal pitch · span / 2, so a neighbour cannot wear a skip's height.

5. ENDPOINTS ARE THE NAMED NODES - the path starts and ends at the `data-from`
   / `data-to` node x positions. A path that names Auth and Checkout but
   lands on Catalog is a different import.

6. AT MOST ONE ACCENT ARC - one focal claim per figure, on either skin.
   The accent is the shipped orange or the active --color-accent (the last
   one set by a <style> rule that reaches the figure), compared as RGB.
   A <style> rule that sets stroke or fill is refused: it outranks the
   stroke attributes this count reads.

7. UNPOSITIONED GEOMETRY - every coordinate read here is a raw attribute.
   A `transform` attribute, an inline `style`, or a rule in a <style> block
   on a mark, a bound label, or an ancestor is refused rather than resolved,
   and so is a nested <svg> carrying x, y or viewBox, which remaps every
   coordinate inside it.

7b. EVERY COUNTED MARK IS DRAWN - a bound node, label or import that is
   hidden (display none, visibility hidden, zero opacity) or sits inside a
   hidden ancestor or a non-rendered container (<defs>, <symbol>, <marker>,
   <mask>, <clipPath>, <pattern>) is refused: a seat readers cannot see
   must not count toward a span. So is a <style> rule that hides or resets
   (display, visibility, zero opacity, zero stroke width or the all
   shorthand) when its subject can match an <svg> holding a checked mark,
   anything inside it or anything around it (by type, class, id or attribute
   name); a subject with nothing to match, such as `*` or :root, reaches
   everything. Nested rules count; @keyframes steps do not.

8. BOUND NAMES, BOTH WAYS - every node circle has exactly one label bound
   to the same `data-name`, the visible text matches, and the name is
   non-empty and unique.

9. FAIL CLOSED - a file that presents as an arc diagram but yields fewer
   than four nodes or three arcs is a finding, never a pass. Four nodes
   give three pitches, which is the minimum that can confirm a shared seat.

Vocabulary treaty: `data-span` ON A <path> is the arc-diagram contract.
`data-value` on a <circle> is the beeswarm contract, `data-size` is bubble,
`data-series` is slopegraph and `data-ranks` is bump — none of them are
bound here, so no sibling checker claims an arc-diagram file and this one
claims none of theirs.

Usage:
    python3 scripts/verify-arc-diagram.py --all
    python3 scripts/verify-arc-diagram.py skills/diagram-design/assets/example-arc-diagram.html

Exit: 0 clean, 1 findings, 2 usage.
"""

from __future__ import annotations

from css_property_scan import escaped_property_findings

import argparse
import html
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSET_DIR = ROOT / "skills/diagram-design/assets"

# One unit of a tag's inside, read as the HTML tokenizer does: a separator
# (ASCII whitespace or `/`), or one attribute. A name runs to whitespace, `/`,
# `>` or `=`; a quoted value opens only right after `name=`, so a `>` in it
# does not end the tag; an unquoted value runs to whitespace or `>`, quotes
# and all. The lookaheads keep every name and value whole, so each input has
# one parse and a tag with no end fails in linear time.
TAG_BODY = (
    r"""(?:[\t\n\f\r /]|[^\t\n\f\r />][^\t\n\f\r />=]*(?![^\t\n\f\r />=])"""
    r"""(?:[\t\n\f\r ]*=[\t\n\f\r ]*(?:"[^"]*"|'[^']*'"""
    r"""|[^\t\n\f\r >"'][^\t\n\f\r >]*(?![^\t\n\f\r >])|(?=>))"""
    r"""|(?![\t\n\f\r ]*=)))"""
)
CIRCLE_RE = re.compile(r"<circle\b(?P<attrs>" + TAG_BODY + r"*?)/?>", re.IGNORECASE)
PATH_RE = re.compile(r"<path\b(?P<attrs>" + TAG_BODY + r"*?)/?>", re.IGNORECASE)
TEXT_RE = re.compile(r"<text\b(?P<attrs>" + TAG_BODY + r"*)>(?P<body>.*?)</text>",
                     re.IGNORECASE | re.DOTALL)
COMMENT_RE = re.compile(r"<!--(?:-?>|.*?--!?>)", re.DOTALL)
NAMED_RE = re.compile(r"<(?P<tag>title|desc)\b" + TAG_BODY + r"*>(?P<body>.*?)</(?P=tag)>",
                      re.IGNORECASE | re.DOTALL)
CONTAINER_TAGS = r"g|svg|defs|symbol|marker|mask|clipPath|pattern"
GROUP_OPEN_RE = re.compile(
    r"<(?P<tag>%s)\b(?P<attrs>%s*?)(?P<selfclose>/?)>" % (CONTAINER_TAGS, TAG_BODY),
    re.IGNORECASE,
)
GROUP_CLOSE_RE = re.compile(r"</(?:%s)\s*>" % CONTAINER_TAGS, re.IGNORECASE)
NON_RENDERED = {"defs", "symbol", "marker", "mask", "clippath", "pattern"}
VIEWPORT_ATTRS = ("x", "y", "viewbox")
CSS_HIDES_RE = re.compile(
    r"(?:^|[{;}\n])\s*(?:"
    r"(?P<display>display)\s*:\s*none"
    r"|(?P<visibility>visibility)\s*:\s*(?:hidden|collapse)"
    r"|(?P<opacity>(?:fill-|stroke-)?opacity)\s*:\s*(?P<amount>[^;}]*)"
    r")",
    re.IGNORECASE,
)
STYLE_RE = re.compile(r"<style\b" + TAG_BODY + r"*>(?P<body>.*?)(?:</style\s*>|\Z)",
                      re.IGNORECASE | re.DOTALL)
CSS_MOVES_MARK_RE = re.compile(
    r"(?:^|[{;}\n])\s*(?:-(?:webkit|moz|ms|o)-)?"
    r"(?P<prop>transform|translate|rotate|scale"
    r"|cx|cy|r|x|y"
    r"|offset(?:-(?:path|distance|position|anchor|rotate))?)"
    r"\s*:",
    re.IGNORECASE,
)
TAG_RE = re.compile(r"<" + TAG_BODY + r"+>")
# An attribute as the HTML tokenizer reads it: a quoted value, an unquoted
# value (`display=none`), or no value at all (`<div hidden>`), which a
# browser treats as present with an empty value. An unquoted value ends only
# at whitespace or `>`, and a name at whitespace, `/`, `=` or `>` (a quote is
# part of it), as in TAG_BODY. Whitespace is ASCII only, as in HTML: a
# no-break space is a value character.
ATTR_RE = re.compile(
    r"""(?P<name>[^\t\n\f\r />][^\t\n\f\r />=]*)(?:[\t\n\f\r ]*=[\t\n\f\r ]*"""
    r"""(?:(?P<quote>["'])(?P<value>.*?)(?P=quote)|(?P<bare>[^\t\n\f\r >]*)))?""",
    re.DOTALL,
)
DECLARES_SPAN_RE = re.compile(r"\bdata-span\s*=", re.IGNORECASE)
DECLARES_ARC_RE = re.compile(r"\bdata-(?:span|from|to)\s*=", re.IGNORECASE)
LITERAL_PAINT_RE = re.compile(
    r"^\s*(?:#[0-9a-f]{3,8}|rgba?\([^()]*\)|[a-z]+)\s*$", re.IGNORECASE
)
UNREADABLE_PAINT = {"currentcolor", "inherit", "initial", "unset", "revert", "context-stroke"}
# The shipped accent on the light and dark skins; a custom skin adds its own
# --color-accent, read from the document.
DEFAULT_ACCENTS = {(191, 69, 32), (240, 138, 89)}
COLOR_ACCENT_RE = re.compile(r"--color-accent\s*:\s*(?P<value>[^;}]+)", re.IGNORECASE)
HEX_RE = re.compile(r"#([0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})", re.IGNORECASE)
RGB_RE = re.compile(r"rgba?\(\s*([\d.]+)\s*[,\s]\s*([\d.]+)\s*[,\s]\s*([\d.]+)", re.IGNORECASE)


def rgb_of(value: str):
    """(r, g, b) of a literal hex or rgb()/rgba() paint, else None."""
    text = value.split("!")[0].strip()
    found = HEX_RE.fullmatch(text)
    if found:
        digits = found.group(1)
        if len(digits) in (3, 4):
            digits = "".join(char * 2 for char in digits[:3])
        return tuple(int(digits[i:i + 2], 16) for i in (0, 2, 4))
    found = RGB_RE.match(text)
    if found:
        return tuple(round(float(part)) for part in found.groups())
    return None


def accent_colors(source: str) -> set:
    """The shipped accents plus the active --color-accent.

    Declarations are read in document order, each belonging to the innermost
    block around it; only blocks whose selector reaches the figure count, and
    the last such declaration outside comments wins, so another component's
    accent never re-skins the diagram.
    shortcut: an inline style="--color-accent:..." is not read; add it if a
    template ever sets the skin inline.
    """
    elements = figure_elements(source)
    declared = []
    for match in STYLE_RE.finditer(source):
        css = blank_comments_outside_strings(blank_css_strings(match.group("body")))
        css = css.replace("<!--", " ").replace("-->", " ")
        stack, text = [], ""
        for char in css:
            if char not in ";{}":
                text += char
                continue
            if char == "{":
                inside = bool(stack) and (stack[-1][1] or KEYFRAMES_RE.match(stack[-1][0]) is not None)
                stack.append((text.strip(), inside))
            else:
                declared += accent_declared(text, stack, elements)
                if char == "}" and stack:
                    stack.pop()
            text = ""
        # CSS closes a declaration and its blocks left open at the end of a stylesheet.
        declared += accent_declared(text, stack, elements)
    return DEFAULT_ACCENTS | set(declared[-1:])


def accent_declared(text: str, stack: list, elements: set) -> list:
    """The accent one declaration sets, if its innermost block reaches the figure."""
    found = COLOR_ACCENT_RE.search(text)
    if not (found and stack and not stack[-1][1] and reaches_figure(stack[-1][0], elements)):
        return []
    color = rgb_of(found.group("value"))
    return [] if color is None else [color]
ARC_D_RE = re.compile(
    r"^\s*M\s*(?P<x1>-?\d+(?:\.\d+)?)\s*,\s*(?P<y1>-?\d+(?:\.\d+)?)"
    r"\s*A\s*(?P<rx>-?\d+(?:\.\d+)?)\s*,\s*(?P<ry>-?\d+(?:\.\d+)?)"
    r"\s+(?P<rot>-?\d+(?:\.\d+)?)\s+(?P<large>[01])\s+(?P<sweep>[01])"
    r"\s+(?P<x2>-?\d+(?:\.\d+)?)\s*,\s*(?P<y2>-?\d+(?:\.\d+)?)\s*$",
    re.IGNORECASE,
)

COORD_TOLERANCE = 1.0
PITCH_TOLERANCE = 1.0
MIN_NODES, MAX_NODES = 4, 9
MIN_ARCS, MAX_ARCS = 3, 14


class Node:
    __slots__ = ("name", "cx", "cy", "r", "offset")

    def __init__(self, **kw):
        for key, value in kw.items():
            setattr(self, key, value)


class Arc:
    __slots__ = (
        "frm", "to", "span", "x1", "y1", "x2", "y2", "rx", "ry",
        "sweep", "accent", "offset",
    )

    def __init__(self, **kw):
        for key, value in kw.items():
            setattr(self, key, value)


def line_of(source: str, offset: int) -> int:
    return source.count("\n", 0, offset) + 1


# A <style> body is raw text, so comment markers inside it do not hide its
# rules; the leftmost match wins, so a <style> inside a real comment is blanked.
STYLE_OR_COMMENT_RE = re.compile(
    r"<style\b" + TAG_BODY + r"*>.*?(?:</style\s*>|\Z)|<!--(?:-?>|.*?--!?>)", re.IGNORECASE | re.DOTALL)


def blank_comments(source: str) -> str:
    return STYLE_OR_COMMENT_RE.sub(
        lambda m: m.group(0) if m.group(0)[:6].lower() == "<style"
        else re.sub(r"[^\n]", " ", m.group(0)), source)


def attrs_of(raw: str) -> dict:
    found = {}
    for match in ATTR_RE.finditer(raw):
        name = match.group("name").lower()
        if name not in found:
            value = match.group("value") if match.group("quote") else match.group("bare")
            found[name] = html.unescape(value or "")
    return found


def plain(body: str) -> str:
    return html.unescape(TAG_RE.sub("", body)).strip()


def number(value):
    if value is None:
        return None
    try:
        parsed = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def median(values: list) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def named_text(source: str) -> str:
    return " ".join(plain(m.group("body")) for m in NAMED_RE.finditer(source)).casefold()


def looks_like_arc_diagram(path: Path, source: str) -> bool:
    """Does this file present itself as an arc diagram?

    Filename, accessible name, or a <path> that binds data-span. The
    element restriction is the treaty line — a source-wide data-span
    search is fine here because no sibling binds that attribute.
    """
    if path.name.startswith("example-arc-diagram"):
        return True
    if DECLARES_SPAN_RE.search(source):
        for match in PATH_RE.finditer(source):
            if DECLARES_SPAN_RE.search(match.group("attrs")):
                return True
    text = named_text(source)
    return "arc diagram" in text or "arcdiagram" in text.replace("-", " ")


# Quoted CSS data is not a declaration: `--note: "a;transform:b"` moves nothing (#431).
# A quote opens a string only where the browser tokenizes one, so a comment, an
# unquoted url() (escapes included, so `url(a\)"b)` is one token; not a `url(` right
# after a name character, `#`, `@` or a NUL (read as U+FFFD), as in `myurl(`, `#url(` or
# `@url(`) and an escaped character are consumed first and kept as written. A string
# that never closes on its line is kept as well - a line feed, carriage return or form
# feed ends it - so the checker still fails closed on it, though its `/*` and `*/`
# become spaces: they open and close no comment. Every other character of a string becomes a space and its newlines
# stay, so each offset and line number still points into the CSS as written.
# Only a string in a declaration is blanked. One the next `{` follows before any `;` or `}`
# sits in a selector or an at-rule prelude, as does one in a statement that starts with
# `@`; it is kept exactly as written, because selectors are matched against it. Inside
# a url() every character but a name character becomes `_`. Comments are removed with
# blank_comments_outside_strings, never a bare `/* ... */` regex, so a `/*` or `*/` in a
# kept string opens and closes no comment.
# CSS the browser may read differently comes back unblanked: a character reference
# (decoded before CSS sees it inside <svg> and in every attribute value) or an escape
# left outside a string (`u\72 l(` is `url(`). Its `/*` and `*/` become spaces, since
# a string may hold them, so no comment remover can hide a declaration in it.
CSS_STRING_RE = re.compile(
    r"""/\*.*?(?:\*/|\Z)|(?<![-#@\w\x00\x80-\U0010ffff])url\((?![ \t\n\r\f]*["'])(?:\\[\s\S]|[^)\\])*\)|\\[\s\S]"""
    r"""|(?P<string>"(?:\\[\s\S]|[^"\\\n\r\f])*"|'(?:\\[\s\S]|[^'\\\n\r\f])*')"""
    r"""|(?P<bad>"(?:\\[\s\S]|[^"\\\n\r\f])*|'(?:\\[\s\S]|[^'\\\n\r\f])*)""",
    re.DOTALL | re.IGNORECASE,
)


def blank_css_strings(css: str) -> str:
    """CSS with the contents of every quoted string in a declaration blanked, same length and lines."""
    masked = CSS_STRING_RE.sub(lambda found: " " * len(found.group()), css)

    def blank(found):
        text = found.group()
        if text[0] in "/\\":
            return text  # a comment or an escape
        if found.group("bad") is not None:
            return text.replace("/*", "  ").replace("*/", "  ")
        if text[0] not in "\"'":
            return text[:4] + re.sub(r"[^\w\n-]", "_", text[4:-1]) + ")"  # url()
        after = re.compile(r"[{;}]").search(masked, found.end())
        start = max(masked.rfind(mark, 0, found.start()) for mark in "{;}") + 1
        if (after and after.group() == "{") or masked[start:found.start()].lstrip().startswith("@"):
            return text
        return re.sub(r"[^\n]", " ", text)

    blanked = CSS_STRING_RE.sub(blank, css)
    if "\\" in blanked or html.unescape(css) != css:
        return css.replace("/*", "  ").replace("*/", "  ")
    return blanked


def blank_comments_outside_strings(css: str) -> str:
    """CSS with every comment the browser sees turned to spaces, newlines kept, same length.

    A `/*` inside a string or a url() opens no comment, as in the CSS tokenizer.
    """
    return CSS_STRING_RE.sub(
        lambda found: re.sub(r"[^\n]", " ", found.group()) if found.group().startswith("/*") else found.group(),
        css,
    )


def transform_carrier(attrs: dict):
    if "transform" in attrs:
        return "transform=%r" % attrs["transform"]
    style = attrs.get("style")
    if style is not None:
        found = CSS_MOVES_MARK_RE.search(blank_css_strings(style))
        if found is not None:
            return "style=%r (the %s property)" % (
                style, found.group("prop").lower()
            )
    return None


def invisible_amount(value) -> bool:
    text = str(value).split("!")[0].strip().lower()
    scale = 1.0
    if text.endswith("%"):
        text, scale = text[:-1], 0.01
    try:
        amount = float(text) * scale
    except ValueError:
        return False
    return math.isfinite(amount) and amount <= 0


def hidden_carrier(attrs: dict):
    if "hidden" in attrs:
        return "hidden"
    if attrs.get("display", "").strip().lower() == "none":
        return "display=%r" % attrs["display"]
    if attrs.get("visibility", "").strip().lower() in ("hidden", "collapse"):
        return "visibility=%r" % attrs["visibility"]
    for key in ("opacity", "fill-opacity", "stroke-opacity"):
        if key in attrs and invisible_amount(attrs[key]):
            return "%s=%r" % (key, attrs[key])
    style = attrs.get("style")
    if style is not None:
        for found in CSS_HIDES_RE.finditer(style):
            if found.group("opacity") and not invisible_amount(found.group("amount")):
                continue
            prop = found.group("display") or found.group("visibility") \
                or found.group("opacity")
            return "style=%r (the %s property)" % (style, prop.lower())
    return None


def transformed_spans(source: str) -> list:
    """Spans of containers that move or hide what they wrap.

    Each span is (start, end, how, kind): kind "moves" for a transform or a
    nested <svg> viewport, kind "hides" for a hidden or non-rendered
    container. The outermost <svg> may carry a viewBox; a nested one with
    x, y or viewBox remaps every coordinate inside it.
    """
    events = []
    for match in GROUP_OPEN_RE.finditer(source):
        if match.group("selfclose"):
            continue
        events.append((match.start(), 0, match.group("tag").lower(),
                       attrs_of(match.group("attrs"))))
    for match in GROUP_CLOSE_RE.finditer(source):
        events.append((match.start(), 1, None, None))
    events.sort(key=lambda event: (event[0], event[1]))
    stack, spans = [], []
    for position, kind, tag, attrs in events:
        if kind == 0:
            how, effect = None, None
            nested_svg = tag == "svg" and any(
                entry[1] == "svg" for entry in stack
            )
            if "transform" in attrs:
                how, effect = "an ancestor <g>/<svg> transform", "moves"
            elif transform_carrier(attrs) is not None:
                how, effect = "an ancestor <g>/<svg> style transform", "moves"
            elif nested_svg and any(key in attrs for key in VIEWPORT_ATTRS):
                how, effect = (
                    "a nested <svg> viewport (%s)" % ", ".join(
                        key for key in VIEWPORT_ATTRS if key in attrs
                    ),
                    "moves",
                )
            elif tag in NON_RENDERED:
                how, effect = "a non-rendered <%s> container" % tag, "hides"
            elif hidden_carrier(attrs) is not None:
                how, effect = (
                    "an ancestor <%s> %s" % (tag, hidden_carrier(attrs)),
                    "hides",
                )
            stack.append((position, tag, how, effect))
        elif stack:
            start, _tag, how, effect = stack.pop()
            if how:
                spans.append((start, position, how, effect))
    for start, _tag, how, effect in stack:
        if how:
            spans.append((start, len(source), how, effect))
    return spans


def is_bound(match) -> bool:
    raw = match.group("attrs")
    if match.re is PATH_RE:
        return DECLARES_ARC_RE.search(raw) is not None
    return "data-name" in attrs_of(raw)


CSS_PAINT_RE = re.compile(r"(?:^|[{};\s])(?P<prop>stroke|fill)\s*:", re.IGNORECASE)
CSS_ALL_RE = re.compile(r"(?:^|[{};\s])all\s*:", re.IGNORECASE)
KEYFRAMES_RE = re.compile(r"@(?:-[a-z]+-)?keyframes\b", re.IGNORECASE)
CSS_STROKE_WIDTH_RE = re.compile(r"(?:^|[{};\s])stroke-width\s*:\s*(?P<amount>[^;}]*)",
                                 re.IGNORECASE)
OPEN_TAG_RE = re.compile(
    r"<(?P<close>/?)(?P<tag>[A-Za-z][\w:-]*)\b(?P<attrs>" + TAG_BODY + r"*?)(?P<selfclose>/?)>")
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
             "meta", "source", "track", "wbr"}


def tokens_of(attrs: dict) -> set:
    tokens = {"attr:" + key.lower() for key in attrs}
    tokens |= {"class:" + name for name in attrs.get("class", "").split()}
    if attrs.get("id"):
        tokens.add("id:" + attrs["id"].strip())
    return tokens


def is_checked_mark(tag: str, raw_attrs: str) -> bool:
    if tag == "path":
        return DECLARES_ARC_RE.search(raw_attrs) is not None
    return tag in ("circle", "text") and "data-name" in attrs_of(raw_attrs)


def figure_elements(source: str) -> set:
    """(tag, tokens) for each <svg> holding a checked mark, everything inside it and everything around it.

    An <svg> with no checked mark, such as a logo, is left out.
    """
    found, stack, capture = set(), [], None
    for tag in OPEN_TAG_RE.finditer(source):
        name = tag.group("tag").lower()
        if tag.group("close"):
            if any(open_name == name for open_name, _tokens in stack):
                while stack.pop()[0] != name:
                    pass
            if capture is not None and len(stack) <= capture["depth"]:
                if capture["marked"]:
                    found.update(capture["elements"] + capture["around"])
                capture = None
            continue
        entry = (name, frozenset(tokens_of(attrs_of(tag.group("attrs")))))
        if capture is None and name == "svg":
            capture = {"depth": len(stack), "around": list(stack), "elements": [], "marked": False}
        if capture is not None:
            capture["elements"].append(entry)
            capture["marked"] |= is_checked_mark(name, tag.group("attrs"))
        if not tag.group("selfclose") and name not in VOID_TAGS:
            stack.append(entry)
    if capture is not None and capture["marked"]:
        found.update(capture["elements"] + capture["around"])
    return found


def css_hides(declarations: str) -> bool:
    for found in CSS_HIDES_RE.finditer(declarations):
        if found.group("opacity") and not invisible_amount(found.group("amount")):
            continue
        return True
    return any(invisible_amount(found.group("amount").split("!")[0].strip().lower().removesuffix("px"))
               for found in CSS_STROKE_WIDTH_RE.finditer(declarations))


def css_blocks(css: str) -> list:
    """(selector, its own declarations, inside @keyframes) for every block, nested ones included."""
    blocks, stack, text = [], [], ""
    for char in css:
        if char == "{":
            own, _sep, selector = text.rpartition(";")
            if stack:
                stack[-1][1].append(own)
            inside = bool(stack) and (stack[-1][2] or KEYFRAMES_RE.match(stack[-1][0]) is not None)
            stack.append([selector.strip(), [], inside])
            text = ""
        elif char == "}":
            if stack:
                selector, own, inside = stack.pop()
                blocks.append((selector, ";".join(own + [text]), inside))
            text = ""
        else:
            text += char
    # CSS closes blocks left open at the end of a stylesheet.
    while stack:
        selector, own, inside = stack.pop()
        blocks.append((selector, ";".join(own + [text]), inside))
        text = ""
    return blocks


def reaches_figure(selector: str, elements: set) -> bool:
    """Could a selector's subject match a checked mark, an element inside one or one around it?

    Only the subject compound is matched (type, classes, id, attribute
    names), so a rule naming page-only chrome such as .footer passes. A
    subject with nothing to match (`*`, :root, &) reaches everything.
    """
    selector = re.sub(r"\"[^\"]*\"|'[^']*'", '""', selector)
    selector = re.sub(r"\([^)]*\)", "()", selector)
    selector = re.sub(r"\[\s*([\w:-]+)[^\]]*\]", r"[\1]", selector)
    for alternative in selector.split(","):
        subject = re.split(r"\s*[\s>+~]\s*", alternative.strip())[-1]
        typed = re.match(r"[A-Za-z][\w-]*", subject)
        tag = typed.group().lower() if typed else None
        need = {"class:" + name for name in re.findall(r"\.([\w-]+)", subject)}
        need |= {"id:" + name for name in re.findall(r"#([\w-]+)", subject)}
        need |= {"attr:" + name.lower() for name in re.findall(r"\[([\w:-]+)\]", subject)}
        if tag is None and not need:
            return True
        if any((tag is None or tag == element) and need <= tokens
               for element, tokens in elements):
            return True
    return False


def check_style_rules(source: str, findings: list, name: str) -> None:
    """A <style> rule outranks every stroke and visibility attribute read here."""
    elements = figure_elements(source)
    for match in STYLE_RE.finditer(source):
        css = blank_comments_outside_strings(blank_css_strings(match.group("body")))
        css = css.replace("<!--", " ").replace("-->", " ")
        for selector, body, in_keyframes in css_blocks(css):
            if CSS_PAINT_RE.search(body):
                findings.append(
                    "%s:%d: a <style> rule %r sets stroke or fill, which outranks "
                    "the stroke attributes the one-accent count reads — paint "
                    "each mark with its own literal attribute"
                    % (name, line_of(source, match.start()), selector)
                )
            elif (CSS_ALL_RE.search(body) or (not in_keyframes and css_hides(body))) \
                    and reaches_figure(selector, elements):
                findings.append(
                    "%s:%d: a <style> rule %r hides or resets elements the figure "
                    "is drawn from (display, visibility, zero opacity, zero stroke "
                    "width or the all shorthand), so a seat or "
                    "import readers cannot see could still count — remove the "
                    "rule or aim it at a non-SVG element"
                    % (name, line_of(source, match.start()), selector)
                )


def check_transforms(source: str, findings: list, name: str) -> None:
    check_style_rules(source, findings, name)
    for match in STYLE_RE.finditer(source):
        if CSS_MOVES_MARK_RE.search(blank_css_strings(match.group("body"))):
            findings.append(
                "%s:%d: a <style> rule positions a mark with CSS "
                "(transform/translate/rotate/scale, a geometry property, or "
                "a motion path) — bake the offset into the attributes; a "
                "partial transform stack is worse than an honest refusal"
                % (name, line_of(source, match.start()))
            )
    spans = transformed_spans(source)
    tagged = list(CIRCLE_RE.finditer(source)) + list(PATH_RE.finditer(source))
    tagged += list(TEXT_RE.finditer(source))
    for match in tagged:
        attrs = attrs_of(match.group("attrs"))
        how = transform_carrier(attrs)
        if how is not None:
            findings.append(
                "%s:%d: %s positions a mark — the checker reads raw "
                "coordinates, so anything applied afterwards invalidates "
                "the check that passed. Bake the offset into the attributes"
                % (name, line_of(source, match.start()), how)
            )
            continue
        bound = is_bound(match)
        hidden = hidden_carrier(attrs) if bound else None
        if hidden is not None:
            findings.append(
                "%s:%d: %s hides a bound mark — a seat or import readers "
                "cannot see still counts toward the spans that passed. "
                "Remove it or draw it" % (name, line_of(source, match.start()), hidden)
            )
            continue
        for start, end, ancestor, effect in spans:
            if not start < match.start() < end:
                continue
            if effect == "moves":
                findings.append(
                    "%s:%d: %s positions a mark — the checker reads raw "
                    "coordinates, so anything applied afterwards invalidates "
                    "the check that passed. Bake the offset into the attributes"
                    % (name, line_of(source, match.start()), ancestor)
                )
                break
            if bound:
                findings.append(
                    "%s:%d: %s hides a bound mark — a seat or import readers "
                    "cannot see still counts toward the spans that passed. "
                    "Remove it or draw it"
                    % (name, line_of(source, match.start()), ancestor)
                )
                break


def parse_nodes(source: str, findings: list, name: str) -> list:
    nodes = []
    for match in CIRCLE_RE.finditer(source):
        attrs = attrs_of(match.group("attrs"))
        if "data-name" not in attrs:
            continue
        where = "%s:%d" % (name, line_of(source, match.start()))
        cx = number(attrs.get("cx"))
        cy = number(attrs.get("cy"))
        radius = number(attrs.get("r"))
        label = attrs["data-name"].strip()
        if not label:
            findings.append(
                "%s: a node has an empty data-name — identity is a map key"
                % where
            )
            continue
        if None in (cx, cy, radius):
            findings.append(
                "%s: node %r has a coordinate that is not a finite number"
                % (where, label)
            )
            continue
        if radius <= 0:
            findings.append(
                "%s: node %r has r=%g — an invisible node is an uncounted "
                "omission" % (where, label, radius)
            )
            continue
        nodes.append(Node(name=label, cx=cx, cy=cy, r=radius, offset=match.start()))
    return nodes


def parse_arcs(source: str, findings: list, name: str) -> list:
    arcs = []
    accents = accent_colors(source)
    for match in PATH_RE.finditer(source):
        raw = match.group("attrs")
        # A path that binds any endpoint or span is an import; only fully
        # unbound paths are decorative.
        if not DECLARES_ARC_RE.search(raw):
            continue
        attrs = attrs_of(raw)
        where = "%s:%d" % (name, line_of(source, match.start()))
        missing = [key for key in ("data-from", "data-to", "data-span", "d")
                   if key not in attrs]
        if missing:
            findings.append(
                "%s: an arc is missing %s — each arc declares the two nodes "
                "it joins, the seat-count it spans, and a path"
                % (where, ", ".join(missing))
            )
            continue
        span = number(attrs["data-span"])
        if span is None or span != int(span) or span < 1:
            findings.append(
                "%s: data-span=%r is not a positive integer seat count"
                % (where, attrs["data-span"])
            )
            continue
        parsed = ARC_D_RE.match(attrs["d"].strip())
        if parsed is None:
            findings.append(
                "%s: arc %s→%s is not a semicircle of the form "
                "M x1,y A r,r 0 0 1 x2,y — bake a rising semicircle into d"
                % (where, attrs["data-from"], attrs["data-to"])
            )
            continue
        nums = {key: number(parsed.group(key))
                for key in ("x1", "y1", "x2", "y2", "rx", "ry", "rot")}
        if any(value is None for value in nums.values()):
            findings.append(
                "%s: arc %s→%s has a coordinate that is not a finite number"
                % (where, attrs["data-from"], attrs["data-to"])
            )
            continue
        if nums["rot"] != 0 or parsed.group("large") != "0":
            findings.append(
                "%s: arc %s→%s uses a rotated or large-arc flag — this "
                "variant is a rising semicircle (rotation 0, large-arc 0, "
                "sweep 1)" % (where, attrs["data-from"], attrs["data-to"])
            )
            continue
        if parsed.group("sweep") != "1":
            findings.append(
                "%s: arc %s→%s has sweep=0 — sweep 1 rises above the "
                "baseline; sweep 0 draws the import under the seats"
                % (where, attrs["data-from"], attrs["data-to"])
            )
            continue
        if nums["x1"] >= nums["x2"]:
            findings.append(
                "%s: arc %s→%s is drawn right to left (x1=%g, x2=%g) — with "
                "sweep 1 that bulges below the rail; draw every arc from its "
                "left seat to its right seat"
                % (where, attrs["data-from"], attrs["data-to"], nums["x1"], nums["x2"])
            )
            continue
        stroke = attrs.get("stroke")
        unreadable = (
            stroke is None
            or not LITERAL_PAINT_RE.match(stroke)
            or stroke.strip().casefold() in UNREADABLE_PAINT
            or "stroke" in attrs.get("style", "").casefold()
            or "class" in attrs
        )
        if unreadable:
            findings.append(
                "%s: arc %s→%s has paint the checker cannot read (stroke=%r%s) "
                "— set a literal stroke color on the path, with no class or "
                "style, so the one-accent rule can be checked"
                % (where, attrs["data-from"], attrs["data-to"], stroke,
                   ", class/style set" if ("class" in attrs or "style" in attrs) else "")
            )
            continue
        fill = (attrs.get("fill") or "").strip().casefold()
        if fill not in ("none", "transparent"):
            findings.append(
                "%s: arc %s→%s has fill=%r — an arc is a stroke, not a wedge; "
                "set fill=\"none\""
                % (where, attrs["data-from"], attrs["data-to"],
                   attrs.get("fill", "(omitted, defaults to black)"))
            )
            continue
        arcs.append(Arc(
            frm=attrs["data-from"].strip(),
            to=attrs["data-to"].strip(),
            span=int(span),
            x1=nums["x1"], y1=nums["y1"], x2=nums["x2"], y2=nums["y2"],
            rx=nums["rx"], ry=nums["ry"],
            sweep=parsed.group("sweep"),
            accent=rgb_of(attrs.get("stroke", "")) in accents,
            offset=match.start(),
        ))
    return arcs


def check_names(nodes: list, source: str, findings: list, name: str) -> dict:
    seen = {}
    for node in nodes:
        if node.name in seen:
            findings.append(
                "%s: two nodes share data-name=%r — a name that identifies "
                "two marks identifies neither" % (name, node.name)
            )
        seen[node.name] = node

    labels = {}
    for match in TEXT_RE.finditer(source):
        attrs = attrs_of(match.group("attrs"))
        if "data-name" not in attrs:
            continue
        label = attrs["data-name"].strip()
        body = plain(match.group("body"))
        x = number(attrs.get("x"))
        if label in labels:
            findings.append(
                "%s:%d: a second label for %r — one name, one label"
                % (name, line_of(source, match.start()), label)
            )
            continue
        labels[label] = (body, x, match.start())

    for node_name, node in seen.items():
        if node_name not in labels:
            findings.append(
                "%s: node %r has no bound label — a binding nothing "
                "cross-checks" % (name, node_name)
            )
            continue
        body, x, _offset = labels[node_name]
        if body.casefold() != node_name.casefold():
            findings.append(
                "%s: label for %r prints %r — the visible text has to match "
                "the binding" % (name, node_name, body)
            )
        if x is None:
            findings.append(
                "%s: label for %r has no readable x — without one the browser "
                "places it at x=0, not under its node" % (name, node_name)
            )
        elif abs(x - node.cx) > COORD_TOLERANCE:
            findings.append(
                "%s: label for %r sits at x=%g, off the node at x=%g"
                % (name, node_name, x, node.cx)
            )
    for label in labels:
        if label not in seen:
            findings.append(
                "%s: a label names %r, which is not a node"
                % (name, label)
            )
    return seen


def check_geometry(nodes: list, arcs: list, findings: list, name: str) -> None:
    if len(nodes) < MIN_NODES:
        return
    ordered = sorted(nodes, key=lambda node: node.cx)
    baseline = median([node.cy for node in ordered])
    for node in ordered:
        if abs(node.cy - baseline) > COORD_TOLERANCE:
            findings.append(
                "%s: node %r sits at y=%g, off the baseline y=%g — the "
                "line is a seat rail" % (name, node.name, node.cy, baseline)
            )

    pitches = [ordered[i + 1].cx - ordered[i].cx for i in range(len(ordered) - 1)]
    if any(p <= 0 for p in pitches):
        findings.append(
            "%s: two nodes share an x (or reverse order) — seats are a "
            "strict left-to-right rail" % name
        )
        return
    pitch = median(pitches)
    if pitch < 1:
        findings.append(
            "%s: the shared seat pitch is not a finite positive spacing"
            % name
        )
        return
    for gap in pitches:
        if abs(gap - pitch) > PITCH_TOLERANCE:
            findings.append(
                "%s: consecutive seats are spaced %gpx and %gpx — arc height "
                "can only encode span when the pitch is shared"
                % (name, pitch, gap)
            )
            break

    index = {node.name: i for i, node in enumerate(ordered)}
    by_name = {node.name: node for node in ordered}

    for arc in arcs:
        where = "%s" % name
        if arc.frm not in by_name or arc.to not in by_name:
            missing = [n for n in (arc.frm, arc.to) if n not in by_name]
            findings.append(
                "%s: arc %s→%s names %s, which is not a node"
                % (where, arc.frm, arc.to, ", ".join(missing))
            )
            continue
        if arc.frm == arc.to:
            findings.append(
                "%s: arc %s→%s joins a node to itself — a span of zero is "
                "not an import" % (where, arc.frm, arc.to)
            )
            continue
        expected_span = abs(index[arc.frm] - index[arc.to])
        if arc.span != expected_span:
            findings.append(
                "%s: arc %s→%s declares data-span=%d but the seats are %d "
                "apart — span is |i−j| on the rail"
                % (where, arc.frm, arc.to, arc.span, expected_span)
            )
        if not arc.accent and index[arc.frm] > index[arc.to]:
            findings.append(
                "%s: muted arc %s→%s imports leftward — ordinary arcs read "
                "left to right (the left seat imports the right one), so an "
                "import against the rail must be the accent arc with an "
                "arrowhead at the package it imports" % (where, arc.frm, arc.to)
            )
        left = min(by_name[arc.frm].cx, by_name[arc.to].cx)
        right = max(by_name[arc.frm].cx, by_name[arc.to].cx)
        ends = sorted([arc.x1, arc.x2])
        if abs(ends[0] - left) > COORD_TOLERANCE or abs(ends[1] - right) > COORD_TOLERANCE:
            findings.append(
                "%s: arc %s→%s is drawn from x=%g to x=%g, but those nodes "
                "sit at x=%g and x=%g — move the path, never the names"
                % (where, arc.frm, arc.to, arc.x1, arc.x2,
                   by_name[arc.frm].cx, by_name[arc.to].cx)
            )
        if abs(arc.y1 - baseline) > COORD_TOLERANCE or abs(arc.y2 - baseline) > COORD_TOLERANCE:
            findings.append(
                "%s: arc %s→%s leaves the baseline (y=%g / %g vs %g)"
                % (where, arc.frm, arc.to, arc.y1, arc.y2, baseline)
            )
        expected_r = abs(right - left) / 2.0
        span_r = pitch * arc.span / 2.0
        if abs(arc.rx - expected_r) > COORD_TOLERANCE or abs(arc.ry - expected_r) > COORD_TOLERANCE:
            findings.append(
                "%s: arc %s→%s has r=%g, but a semicircle between its "
                "nodes has r=%g — height encodes the skip"
                % (where, arc.frm, arc.to, arc.rx, expected_r)
            )
        elif abs(arc.rx - span_r) > COORD_TOLERANCE:
            findings.append(
                "%s: arc %s→%s has r=%g, but span %d at pitch %g wants "
                "r=%g — a neighbour cannot wear a skip's height"
                % (where, arc.frm, arc.to, arc.rx, arc.span, pitch, span_r)
            )


def check_focal(arcs: list, findings: list, name: str) -> None:
    accents = [arc for arc in arcs if arc.accent]
    if len(accents) > 1:
        findings.append(
            "%s: %d arcs wear the accent stroke — an arc diagram has at "
            "most one focal import" % (name, len(accents))
        )


def check_source(path: Path, raw: str) -> list:
    escaped = escaped_property_findings(raw)
    if escaped:
        return [f"{path.name}: {finding}" for finding in escaped]
    source = blank_comments(raw)
    findings: list = []
    name = path.name
    nodes = parse_nodes(source, findings, name)
    arcs = parse_arcs(source, findings, name)
    check_names(nodes, source, findings, name)
    if len(nodes) > MAX_NODES:
        findings.append(
            "%s: %d nodes against a budget of %d-%d — split an overview "
            "from per-cluster detail"
            % (name, len(nodes), MIN_NODES, MAX_NODES)
        )
    elif len(nodes) < MIN_NODES:
        findings.append(
            "%s: presents as an arc diagram but declares %d verifiable "
            "node(s) — below %d there is no rail to skip along"
            % (name, len(nodes), MIN_NODES)
        )
    if len(arcs) > MAX_ARCS:
        findings.append(
            "%s: %d arcs against a budget of %d — past that the figure is "
            "a hairball, not a span story" % (name, len(arcs), MAX_ARCS)
        )
    elif len(arcs) < MIN_ARCS:
        findings.append(
            "%s: presents as an arc diagram but declares %d verifiable "
            "arc(s) — below %d there is no skip to compare against a "
            "neighbour" % (name, len(arcs), MIN_ARCS)
        )
    if len(nodes) >= MIN_NODES and len(arcs) >= MIN_ARCS:
        check_transforms(source, findings, name)
        check_geometry(nodes, arcs, findings, name)
        check_focal(arcs, findings, name)
    elif nodes or arcs:
        check_transforms(source, findings, name)
    return findings


def check(path: Path) -> list:
    raw = path.read_text(encoding="utf-8")
    if not looks_like_arc_diagram(path, raw):
        return []
    return check_source(path, raw)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify arc-diagram geometry against the spans the arcs declare."
    )
    parser.add_argument("paths", nargs="*", help="HTML files to check")
    parser.add_argument(
        "--all", action="store_true",
        help="check every shipped example that presents as an arc diagram",
    )
    args = parser.parse_args()
    if not args.all and not args.paths:
        parser.print_help()
        return 2

    if args.all:
        targets = sorted(ASSET_DIR.glob("example-*.html"))
    else:
        targets = [Path(p) for p in args.paths]

    findings: list = []
    checked = 0
    skipped = 0
    for path in targets:
        if not path.is_file():
            print("error: %s is not a readable file" % path, file=sys.stderr)
            return 2
        try:
            raw = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            print("error: cannot read %s: %s" % (path, error), file=sys.stderr)
            return 2
        if not looks_like_arc_diagram(path, raw):
            skipped += 1
            continue
        findings.extend(check_source(path, raw))
        checked += 1

    for finding in findings:
        print(finding)
    tail = " (%d file(s) skipped as out of scope)" % skipped if skipped else ""
    if findings:
        print("\n%d arc-diagram finding(s) across %d file(s).%s"
              % (len(findings), checked, tail))
        return 1
    if not checked:
        print("OK arc diagram: no arc diagram found to check%s" % tail)
        return 0
    print("OK arc diagram: %d file(s), every arc a rising semicircle on one "
          "shared pitch, span equal to the seat count, at most one accent "
          "import, and every bound label agreeing with the node it names%s"
          % (checked, tail))
    return 0


if __name__ == "__main__":
    sys.exit(main())
