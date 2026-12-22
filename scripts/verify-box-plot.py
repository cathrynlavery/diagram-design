#!/usr/bin/env python3
"""Verify that a box plot's drawn marks match the five-number values they declare.

A box plot makes one hard claim: every box, median, whisker and outlier sits
EXACTLY at its value on one shared linear value axis. The perpendicular
(category) axis is a label rail — it carries no value. Both halves can be
broken without anything erroring: a box nudged along the value axis "to open
up space" renders fine and reads as a different quartile, and an outlier
drawn inside the whisker turns a genuine extreme into a point on the fence.

`lint-skin.py` reads colors and fonts and `verify-geometry.py` reads label
masks; neither compares a drawn coordinate against the five-number summary
bound to it.

Ten invariants:

1. SHARED VALUE SCALE - every mark's position on the value axis must sit
   where one linear scale puts its declared value. The scale is derived from
   the distinct values (Theil-Sen, leave-one-out), so one dishonest mark
   cannot drag the line it is measured against.

2. FIVE-NUMBER ORDER - each series declares wlo ≤ q1 ≤ q2 ≤ q3 ≤ whi as
   finite numbers. A median outside its box, or a whisker that grows inward,
   is not a five-number summary.

3. BOX GEOMETRY - the stroked box rect's left edge is q1 and its right edge
   is q3 on that scale. Width is not decoration.

4. MEDIAN GEOMETRY - the median is a vertical line at q2, both ends, running
   from the box's top edge to its bottom edge.

5. WHISKER GEOMETRY - whisker-lo runs from wlo to q1 and whisker-hi from q3
   to whi, horizontal through the box's row centre.

6. TUKEY FENCES - whiskers stay inside [q1 - 1.5 IQR, q3 + 1.5 IQR], and
   every outlier sits strictly outside both the whiskers and those fences,
   at its declared value. A circle with data-outlier must bind data-x and
   must sit inside the series group that name points at. An inlier drawn
   as a dot is a box plot wearing a beeswarm costume. A cap, when drawn,
   sits on a whisker end and crosses the whisker's row. An unbound circle
   inside a series is allowed only as a paper mask sharing an outlier's
   centre, painted only with the paper colour.

7. AT MOST ONE ACCENT SERIES - one focal claim per figure, on either skin.
   Fill and stroke are read from the attribute, the inline style and
   <style> rules, on the series group, any nested group, and every shape
   inside it: underlay, box, median, whiskers, caps, outliers and any
   path, and on any group, the <svg> or page element around the series,
   since paint inherits. Hex may carry alpha; rgb() counts as rgba();
   hsl()/hsla() is converted and held to the accent within whole-number
   rounding; var() resolves through every custom property the document
   declares, unscoped; CSS `color` combined with `currentColor` in fill or
   stroke (including across `<g>`, `<a>`, `<switch>`, `<svg>` and page
   ancestors) counts too. A rule counts on an element its selector matches:
   the subject by type, class, id and attribute, every other compound on
   a strict ancestor, in order. A type-only rule reaches every element of
   that type.

8. BOUND LABELS - each series carries exactly one <text data-name> whose
   data-name and printed text both match the series, on the series' row
   and on the label rail left of the value axis. dx/dy, a positioned
   <tspan>, and a hidden label are refused: display, visibility, opacity
   or fill-opacity from an attribute, inline style or <style> rule on the
   label, its <tspan>, a group around it or the page. There is no cascade, so a
   label that restores its own visibility under a hiding group is still
   refused.

9. UNPOSITIONED GEOMETRY - every coordinate read here is a raw attribute.
   A `transform` attribute, an inline `style`, or a rule in a <style> block
   on a mark, a bound label or tick, or an ancestor is refused rather than
   resolved, as in verify-beeswarm.py. CSS width/height on a box rect is
   refused too (a <style> rule only when its selector can reach a box).
   CSS comments are whitespace. A size rule whose subject has no type,
   class, id or attribute reaches a box. Backslash escapes, stylesheet
   links other than the font link, `<use>`, `<set>`/`<animate*>` and a
   nested `<svg>` viewport are refused. A series inside `<defs>` is not
   the series that gets drawn, and neither is a bound mark hidden by
   display, visibility or opacity on itself, a group around it, the <svg>
   or a page element around that. An attribute, an inline style and a
   <style> rule all count; a rule's selector is held to the element it
   names, and a type-only rule reaches every element of that type. Nor is a
   bound box, median, whisker or cap whose own stated paint draws it nothing:
   a colour of `none`, or a stroke-width, stroke-opacity or fill-opacity of 0,
   leaves coordinates for a mark no reader sees. A channel the mark does not
   state may be inherited, so it counts as drawn.

10. FAIL CLOSED - a file that presents as a box plot but yields fewer than
   three series on three distinct medians is a finding, never a pass. Three
   because the scale test is leave-one-out and each fit needs two intervals.

Vocabulary treaty: `data-q1` ON A <g> is the box-plot contract. Detection is
deliberately element-scoped so a source-wide regex cannot claim a sibling.
`data-value` on a <circle> is the beeswarm contract and is never bound here.
`data-size` (bubble), `data-series` (slopegraph) and `data-ranks` (bump) are
never bound here either.

Usage:
    python3 scripts/verify-box-plot.py --all
    python3 scripts/verify-box-plot.py skills/diagram-design/assets/example-box-plot.html

Exit: 0 clean, 1 findings, 2 usage.
"""

from __future__ import annotations

from css_property_scan import HTML_END_TAG_RE, escaped_property_findings

import argparse
import colorsys
import html
import math
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from html_comments import TokenizerComments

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
RECT_RE = re.compile(r"<rect\b(?P<attrs>" + TAG_BODY + r"*?)/?>", re.IGNORECASE)
LINE_RE = re.compile(r"<line\b(?P<attrs>" + TAG_BODY + r"*?)/?>", re.IGNORECASE)
TEXT_RE = re.compile(r"<text\b(?P<attrs>" + TAG_BODY + r"*)>(?P<body>.*?)</text>",
                     re.IGNORECASE | re.DOTALL)
G_OPEN_RE = re.compile(r"<g\b(?P<attrs>" + TAG_BODY + r"*?)(?P<selfclose>/?)>", re.IGNORECASE)
G_CLOSE_RE = re.compile(r"</g\s*>", re.IGNORECASE)
COMMENT_RE = re.compile(r"<!--(?:-?>|.*?--!?>)", re.DOTALL)
NAMED_RE = re.compile(r"<(?P<tag>title|desc)\b" + TAG_BODY + r"*>(?P<body>.*?)</(?P=tag)>",
                      re.IGNORECASE | re.DOTALL)
GROUP_OPEN_RE = re.compile(r"<(?:g|svg)\b(?P<attrs>" + TAG_BODY + r"*?)(?P<selfclose>/?)>",
                           re.IGNORECASE)
GROUP_CLOSE_RE = re.compile(r"</(?:g|svg)\s*>", re.IGNORECASE)
STYLE_RE = re.compile(r"<style\b" + TAG_BODY + r"*>(?P<body>.*?)</style>",
                      re.IGNORECASE | re.DOTALL)
CSS_MOVES_MARK_RE = re.compile(
    r"(?:^|[{;}\n])\s*(?:-(?:webkit|moz|ms|o)-)?"
    r"(?P<prop>transform|translate|rotate|scale"
    r"|cx|cy|r|x|y|width|height"
    r"|offset(?:-(?:path|distance|position|anchor|rotate))?)"
    r"\s*:",
    re.IGNORECASE,
)
# SVG 2 makes width/height CSS geometry properties on a <rect>, so they can
# resize a box the checked attributes never state. Every shipped page sizes
# its <svg> and HTML chrome with them in the stylesheet, so a <style> rule
# with one is only reported when its selector can reach a box rect, as in
# verify-marimekko.py; an inline style on a rect is reported outright.
# Comments are blanked first: a browser treats `/* */` as whitespace, so
# `rect{/**/width:300px}` is a live size rule. A subject with no type, class,
# id or attribute (`:nth-child`, `:not(...)`) can still be that rect.
CSS_SIZE_PROPS = ("width", "height")
FORBIDDEN_RE = re.compile(
    r"<(?P<tag>use|set|animate[\w-]*|foreignobject)\b",
    re.IGNORECASE,
)
LINK_RE = re.compile(r"<link\b(?P<attrs>" + TAG_BODY + r"*)>", re.IGNORECASE)
TSPAN_RE = re.compile(r"<tspan\b(?P<attrs>" + TAG_BODY + r"*)>", re.IGNORECASE)
NONRENDER_OPEN_RE = re.compile(
    r"<(?P<tag>defs|symbol|clipPath|mask|pattern|marker)\b" + TAG_BODY + r"*?(?P<selfclose>/?)>",
    re.IGNORECASE,
)
NONRENDER_CLOSE_RE = re.compile(
    r"</(?P<tag>defs|symbol|clipPath|mask|pattern|marker)\s*>",
    re.IGNORECASE,
)
PAINT_DECL_RE = re.compile(
    r"(?:^|[{;])\s*(?:fill|stroke)\s*:\s*([^;}{]+)",
    re.IGNORECASE,
)
COLOR_DECL_RE = re.compile(
    r"(?:^|[{;])\s*color\s*:\s*([^;}{]+)",
    re.IGNORECASE,
)
CURRENTCOLOR_RE = re.compile(
    r"(?<![\w#-])currentcolor(?![\w-])",
    re.IGNORECASE,
)
CSS_ESCAPE_RE = re.compile(r"\\([0-9a-fA-F]{1,6}[ \t\r\n\f]?|[^\r\n\f])")
CONTAINER_OPEN_RE = re.compile(
    r"<(?P<tag>g|a|switch)\b(?P<attrs>" + TAG_BODY + r"*?)(?P<selfclose>/?)>",
    re.IGNORECASE,
)
CONTAINER_CLOSE_RE = re.compile(
    r"</(?P<tag>g|a|switch)\s*>",
    re.IGNORECASE,
)
STROKE_DECL_RE = re.compile(r"(?:^|[{;])\s*stroke\s*:\s*([^;}{]+)", re.IGNORECASE)
PAINT_PAIR_RE = re.compile(
    r"(?:^|[{;])\s*(fill|stroke)\s*:\s*([^;}{]+)", re.IGNORECASE)
HIDE_DECL_RE = re.compile(
    r"(?:^|[{;])\s*(opacity|fill-opacity|stroke-opacity|visibility|display)"
    r"\s*:\s*([^;}{]+)",
    re.IGNORECASE,
)
ANIMATION_DECL_RE = re.compile(
    r"(?:^|[{;])\s*((?:-webkit-)?animation(?:-name|-fill-mode|-direction|-iteration-count|-duration|-delay|-play-state|-timing-function)?)\s*:\s*([^;}{]+)",
    re.IGNORECASE,
)
TAG_RE = re.compile(r"<" + TAG_BODY + r"+>")
OPEN_TAG_RE = re.compile(r"<(?P<tag>[A-Za-z][\w-]*)\b(?P<attrs>" + TAG_BODY + r"*)>")
NON_MARK_TAGS = {"text", "tspan", "title", "desc"}
NUMBER_RE = re.compile(
    r"[-+]?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)(?:[eE][-+]?\d+)?"
)
DIGIT_RE = re.compile(r"\d")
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
DECLARES_Q1_RE = re.compile(r"\bdata-q1\s*=", re.IGNORECASE)
TUKEY_K = 1.5
ACCENT_RE = re.compile(
    r"#(?:bf4520|f08a59)(?:[0-9a-f]{2})?\b|"
    r"rgba?\(\s*191\s*,\s*69\s*,\s*32\b|"
    r"rgba?\(\s*240\s*,\s*138\s*,\s*89\b",
    re.IGNORECASE,
)
ACCENT_RGBS = ((191, 69, 32), (240, 138, 89))
HSL_RE = re.compile(
    r"hsla?\(\s*([-+]?[\d.]+)(deg|grad|rad|turn)?[\s,]+([\d.]+)%?[\s,]+([\d.]+)%?",
    re.IGNORECASE,
)
HUE_DEGREES = {"deg": 1.0, "grad": 0.9, "rad": 180 / math.pi, "turn": 360.0}
# Every whole-number hsl() spelling of either accent (each part rounded up
# or down) converts to within 4.1 of it on a 0-255 channel.
HSL_TOLERANCE = 4.5
VAR_REF_RE = re.compile(r"var\(\s*(--[\w-]+)", re.IGNORECASE)
CUSTOM_PROP_RE = re.compile(r"(?<![\w-])(--[\w-]+)\s*:\s*([^;{}]*)")
COMPOUND_RE = re.compile(r"(?:\[[^\]]*\]|\([^)]*\)|[^\s>+~\[\]()])+")
ATTR_SELECTOR_RE = re.compile(
    r"\[\s*([\w:-]+)\s*(?:([~|^$*]?=)\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s\]\"']+)))?"
    r"\s*([a-zA-Z]?)\s*\]"
)
MARK_ROLES = {"box", "median", "whisker-lo", "whisker-hi", "cap"}

RESIDUAL_TOLERANCE = 1.0
VALUE_TOLERANCE = 0.001
TICK_TOLERANCE = 6.0
SAME_ROW_TOLERANCE = 1.0
MIN_SERIES, MAX_SERIES = 3, 8
MAX_OUTLIERS = 8


class Series:
    __slots__ = (
        "name", "q1", "q2", "q3", "wlo", "whi", "cy", "box_x", "box_w",
        "box_y", "box_h", "median_x", "median_x2", "median_y", "wlo_x",
        "wlo_inner", "whi_x", "whi_inner", "whisker_y", "accent", "offset",
        "outliers", "labels", "body_at", "body_end", "medians", "caps",
    )

    def __init__(self, **kw):
        for key, value in kw.items():
            setattr(self, key, value)


class GroupMatch:
    """One <g> element with its full body, nested groups included."""
    __slots__ = ("_start", "_attrs", "_body", "_body_at")

    def __init__(self, start: int, attrs: str, body: str, body_at: int):
        self._start, self._attrs, self._body, self._body_at = (
            start, attrs, body, body_at)

    def start(self) -> int:
        return self._start

    def body_at(self) -> int:
        return self._body_at

    def group(self, key: str) -> str:
        return self._attrs if key == "attrs" else self._body


def groups_of(source: str) -> list:
    """Every <g> in document order, matched to its own closing tag.

    A non-greedy `<g>.*?</g>` stops at the first close, so a plain wrapper
    around the series would swallow the first series and hide it.
    """
    events = []
    for match in G_OPEN_RE.finditer(source):
        events.append((match.start(), 0, match))
    for match in G_CLOSE_RE.finditer(source):
        events.append((match.start(), 1, match))
    events.sort(key=lambda event: (event[0], event[1]))
    stack, found = [], []
    for _position, kind, match in events:
        if kind == 0:
            if match.group("selfclose"):
                found.append(GroupMatch(match.start(), match.group("attrs"),
                                        "", match.end()))
            else:
                stack.append(match)
        elif stack:
            opened = stack.pop()
            found.append(GroupMatch(opened.start(), opened.group("attrs"),
                                    source[opened.end():match.start()],
                                    opened.end()))
    for opened in stack:
        found.append(GroupMatch(opened.start(), opened.group("attrs"),
                                source[opened.end():], opened.end()))
    found.sort(key=lambda group: group.start())
    return found


def svg_containers_of(source: str) -> list:
    """Every <g>, and every <a>/<switch> from the first <svg> onward, matched to its close.

    Returns (tag, start, attrs_str, body_at, body_end) tuples in document order.
    """
    svg_found = re.search(r"<svg\b", source, re.IGNORECASE)
    svg_start = svg_found.start() if svg_found is not None else 0
    events = []
    for match in CONTAINER_OPEN_RE.finditer(source):
        tag = match.group("tag").lower()
        if tag != "g" and match.start() < svg_start:
            continue
        events.append((match.start(), 0, tag, match))
    for match in CONTAINER_CLOSE_RE.finditer(source):
        tag = match.group("tag").lower()
        if tag != "g" and match.start() < svg_start:
            continue
        events.append((match.start(), 1, tag, match))
    events.sort(key=lambda event: (event[0], event[1]))
    stack, found = [], []
    for _position, kind, tag, match in events:
        if kind == 0:
            if match.group("selfclose"):
                found.append((tag, match.start(), match.group("attrs"),
                              match.end(), match.end()))
            else:
                stack.append((tag, match))
        else:
            for index in range(len(stack) - 1, -1, -1):
                if stack[index][0] == tag:
                    opened_tag, opened = stack.pop(index)
                    found.append((opened_tag, opened.start(), opened.group("attrs"),
                                  opened.end(), match.start()))
                    break
    for opened_tag, opened in stack:
        found.append((opened_tag, opened.start(), opened.group("attrs"),
                      opened.end(), len(source)))
    found.sort(key=lambda entry: entry[1])
    return found


def line_of(source: str, offset: int) -> int:
    return source.count("\n", 0, offset) + 1


def blank_comments(source: str) -> str:
    return COMMENT_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), source)


def blank_css_comments(css: str) -> str:
    """CSS with quoted data blanked and every comment replaced by whitespace a browser would see.

    Newlines inside the comment are kept so a match still counts lines.
    """
    return blank_comments_outside_strings(blank_css_strings(css))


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


def printed_number(body: str):
    match = NUMBER_RE.search(body)
    if match is None:
        return None, "prints no number"
    outside = body[:match.start()] + body[match.end():]
    if DIGIT_RE.search(outside):
        return None, "prints more than one numeric token"
    value = number(match.group())
    if value is None:
        return None, "prints a number this checker cannot read"
    return value, None


def median(values: list) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def fit(points: list) -> tuple:
    slopes = [
        (cb - ca) / (vb - va)
        for index, (va, ca) in enumerate(points)
        for vb, cb in points[index + 1:]
        if vb != va
    ]
    if not slopes:
        return None, None
    slope = median(slopes)
    return slope, median([c - slope * v for v, c in points])


def named_text(source: str) -> str:
    return " ".join(plain(m.group("body")) for m in NAMED_RE.finditer(source)).casefold()


def looks_like_box_plot(path: Path, source: str) -> bool:
    """Does this file present itself as a box plot?

    Filename, accessible name, or a <g> that binds data-q1. The group
    restriction is the treaty line — a source-wide data-q1 search is fine
    here because no sibling binds that attribute.
    """
    if path.name.startswith("example-box-plot"):
        return True
    if DECLARES_Q1_RE.search(source):
        for match in groups_of(source):
            if DECLARES_Q1_RE.search(match.group("attrs")):
                return True
    text = named_text(source)
    return "box plot" in text or "boxplot" in text.replace("-", " ")


def transform_carrier(attrs: dict, sizes: bool = False):
    if "transform" in attrs:
        return "transform=%r" % attrs["transform"]
    style = attrs.get("style")
    if style is None:
        return None
    plain_style = blank_css_comments(blank_css_strings(style))
    if "\\" in plain_style:
        return "style=%r (a backslash escape)" % style
    for found in CSS_MOVES_MARK_RE.finditer(plain_style):
        prop = found.group("prop").lower()
        if prop in CSS_SIZE_PROPS and not sizes:
            continue
        return "style=%r (the %s property)" % (style, prop)
    return None


def selector_reaches_box(selector: str, boxes: list) -> bool:
    """Could this selector's subject be a box rect? Coarse on purpose.

    A `rect` type selector or a `*` claims it; a subject naming any other
    element cannot be a rect; a subject of classes, ids and attributes alone
    reaches a box when some box rect carries one of them. A subject with
    none of those (`:nth-child`, a bare `:not(...)`) can still be a rect, so
    it reaches one too. Misreads err towards a finding.
    """
    for alternative in selector.split(","):
        if "\\" in alternative or re.search(r"\brect\b|\*", alternative, re.IGNORECASE):
            return True
        compounds = [part for part in re.split(r"[\s>+~]+", alternative.strip()) if part]
        if not compounds:
            continue
        subject = re.sub(r"::?[\w-]+(?:\([^)]*\))?", "", compounds[-1])
        if re.match(r"[A-Za-z]", subject):
            continue
        classes = set(re.findall(r"\.([\w-]+)", subject))
        ids = set(re.findall(r"#([\w-]+)", subject))
        names = {name.lower() for name in re.findall(r"\[\s*([\w-]+)", subject)}
        if not classes and not ids and not names:
            return True
        for attrs in boxes:
            if (classes & set(attrs.get("class", "").split())
                    or attrs.get("id") in ids
                    or names & set(attrs)):
                return True
    return False


def selector_has_escape(css: str) -> bool:
    escaped = False
    for char in css:
        if char == "{" and escaped:
            return True
        if char in "{}":
            escaped = False
        elif char == "\\":
            escaped = True
    return False


def css_moves_mark(css: str, boxes: list):
    css = blank_css_comments(css)
    for found in CSS_MOVES_MARK_RE.finditer(css):
        if found.group("prop").lower() not in CSS_SIZE_PROPS:
            return found
        opened = css.rfind("{", 0, found.start("prop"))
        if opened < 0:
            continue
        previous = max(css.rfind("}", 0, opened), css.rfind("{", 0, opened))
        if selector_reaches_box(css[previous + 1:opened], boxes):
            return found
    return None


def transformed_spans(source: str) -> list:
    events = []
    for match in GROUP_OPEN_RE.finditer(source):
        if match.group("selfclose"):
            continue
        attrs = attrs_of(match.group("attrs"))
        how = None
        if "transform" in attrs:
            how = "an ancestor <g>/<svg> transform"
        elif transform_carrier(attrs) is not None:
            how = "an ancestor <g>/<svg> style transform"
        events.append((match.start(), 0, how))
    for match in GROUP_CLOSE_RE.finditer(source):
        events.append((match.start(), 1, None))
    events.sort(key=lambda event: (event[0], event[1]))
    stack, spans = [], []
    for position, kind, how in events:
        if kind == 0:
            stack.append((position, how))
        elif stack:
            start, was_transformed = stack.pop()
            if was_transformed:
                spans.append((start, position, was_transformed))
    for start, was_transformed in stack:
        if was_transformed:
            spans.append((start, len(source), was_transformed))
    return spans


def check_transforms(source: str, findings: list, name: str) -> None:
    boxes = [attrs for attrs in (attrs_of(m.group("attrs"))
                                 for m in RECT_RE.finditer(source))
             if attrs.get("data-role") == "box"]
    for match in STYLE_RE.finditer(source):
        css = blank_css_comments(match.group("body"))
        where = "%s:%d" % (name, line_of(source, match.start()))
        if selector_has_escape(css):
            findings.append(
                "%s: a <style> selector contains a backslash escape — "
                "an escaped selector can rename the element a size rule reaches"
                % where
            )
        elif css_moves_mark(blank_css_strings(match.group("body")), boxes) is not None:
            findings.append(
                "%s: a <style> rule positions a mark with CSS "
                "(transform/translate/rotate/scale, a geometry or box-size "
                "property, or a motion path) — bake the offset into the attributes; a "
                "partial transform stack is worse than an honest refusal"
                % where
            )
    spans = transformed_spans(source)
    rects = list(RECT_RE.finditer(source))
    tagged = list(CIRCLE_RE.finditer(source)) + rects
    tagged += list(LINE_RE.finditer(source)) + list(TEXT_RE.finditer(source))
    tagged += groups_of(source)
    for match in tagged:
        attrs = attrs_of(match.group("attrs"))
        how = transform_carrier(attrs, sizes=match in rects)
        if how is not None:
            findings.append(
                "%s:%d: %s positions a mark — the checker reads raw "
                "coordinates, so anything applied afterwards invalidates "
                "the check that passed. Bake the offset into the attributes"
                % (name, line_of(source, match.start()), how)
            )
            continue
        for start, end, ancestor in spans:
            if start < match.start() < end:
                findings.append(
                    "%s:%d: %s positions a mark — the checker reads raw "
                    "coordinates, so anything applied afterwards invalidates "
                    "the check that passed. Bake the offset into the attributes"
                    % (name, line_of(source, match.start()), ancestor)
                )
                break


def first_rect(body: str, role: str):
    for match in RECT_RE.finditer(body):
        attrs = attrs_of(match.group("attrs"))
        if attrs.get("data-role") == role and "stroke" in attrs:
            return attrs, match.start()
    return None, None


def lines_with_role(body: str, role: str) -> list:
    found = []
    for match in LINE_RE.finditer(body):
        attrs = attrs_of(match.group("attrs"))
        if attrs.get("data-role") == role:
            found.append(attrs)
    return found


# A bound mark is read from its coordinates, so a mark whose own paint draws
# nothing is a summary a reader never sees. These helpers read only what the
# element states for itself, from its attributes and inline style; a rule in a
# <style> block, an inherited channel, and a colour hidden by its alpha rather
# than spelled `none` are all held to paint.
STROKED_MARKS = {"line", "path", "polygon", "polyline"}
PAINTED_MARKS = STROKED_MARKS | {"rect"}
NO_COLOUR = {"none", "transparent"}
CHANNEL_PROPS = {
    # Channel -> the colour that fills it, then the sizes that stop it at 0.
    "fill": ("fill", ("fill-opacity",)),
    "stroke": ("stroke", ("stroke-width", "stroke-opacity")),
}


def stated_value(attrs: dict, prop: str):
    """The value this element states for one paint property, inline style last.

    An inline style overrides the presentation attribute, so the style's last
    declaration wins, unless an earlier declaration is `!important`: then only
    a later `!important` can take the property from it. With no style
    declaration the attribute stands.
    """
    value, important = attrs.get(prop), False
    for match in re.finditer(r"(?:^|[{;])\s*%s\s*:\s*([^;{}]+)" % re.escape(prop),
                             blank_css_comments(attrs.get("style", "")), re.IGNORECASE):
        declared = match.group(1)
        priority = re.search(r"!\s*important\s*$", declared, re.IGNORECASE)
        if important and priority is None:
            continue
        value, important = declared.split("!")[0], priority is not None
    return value.strip().lower() if value is not None else None


def channel_paints(attrs: dict, channel: str) -> bool:
    """Does this element state paint that draws one channel of itself?

    A channel it does not state may be inherited, so it counts as drawing. A
    colour of `none` or `transparent` paints nothing, a zero width or opacity
    paints nothing, and a size this checker cannot read is held to paint.
    """
    colour, sizes = CHANNEL_PROPS[channel]
    if stated_value(attrs, colour) in NO_COLOUR:
        return False
    for prop in sizes:
        size = number((stated_value(attrs, prop) or "").rstrip("%"))
        if size is not None and size <= 0:
            return False
    return True


def bound_mark_draws(tag: str, attrs: dict) -> bool:
    """Does a bound mark state paint that draws it?

    A rect draws through either channel — a hollow box with no stroke is still
    a box. A stroked shape draws only through its stroke.
    """
    if tag == "rect":
        return channel_paints(attrs, "fill") or channel_paints(attrs, "stroke")
    if tag in STROKED_MARKS:
        return channel_paints(attrs, "stroke")
    return True


def decode_css_escapes(text: str) -> str:
    """Decode CSS Syntax Level 3 backslash escapes in a CSS value or declaration."""
    if "\\" not in text:
        return text

    def replace(match) -> str:
        token = match.group(1)
        if token[0] in "0123456789abcdefABCDEF":
            code = int(token.strip(), 16)
            if code == 0 or code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
                return "\uFFFD"
            return chr(code)
        return token

    return CSS_ESCAPE_RE.sub(replace, text)


def clean_css_value(value: str) -> str:
    """Strip CSS comments and decode CSS backslash escapes in a value."""
    return decode_css_escapes(blank_comments_outside_strings(value))


def declared_paints(style: str) -> list:
    values = [match.group(1).strip()
              for match in PAINT_DECL_RE.finditer(blank_css_comments(style))]
    if "\\" in style or html.unescape(style) != style:
        values.extend(match.group(1).strip()
                      for match in PAINT_DECL_RE.finditer(blank_comments_outside_strings(style)))
    return values


def declared_colors(style: str) -> list:
    values = [match.group(1).strip()
              for match in COLOR_DECL_RE.finditer(blank_css_comments(style))]
    if "\\" in style or html.unescape(style) != style:
        values.extend(match.group(1).strip()
                      for match in COLOR_DECL_RE.finditer(blank_comments_outside_strings(style)))
    return values


NEGATION_RE = re.compile(r":not\([^()]*\)", re.IGNORECASE)
FUNCTIONAL_PSEUDO_RE = re.compile(r":[\w-]+\(")


def literal_accent(value: str) -> bool:
    """Does this paint spell the accent as hex, rgb() or hsl()?"""
    if ACCENT_RE.search(value):
        return True
    for found in HSL_RE.finditer(value):
        hue, sat, light = (number(found.group(index)) for index in (1, 3, 4))
        if None in (hue, sat, light):
            continue
        hue *= HUE_DEGREES[(found.group(2) or "deg").lower()]
        rgb = [255 * part for part in colorsys.hls_to_rgb(
            hue / 360 % 1, min(light, 100) / 100, min(sat, 100) / 100)]
        if any(max(abs(a - b) for a, b in zip(rgb, accent)) <= HSL_TOLERANCE
               for accent in ACCENT_RGBS):
            return True
    return False


CDATA_RE = re.compile(r"<!\[CDATA\[(.*?)(?:\]\]>|\Z)", re.DOTALL)


def decode_svg_text(text: str) -> str:
    """Decode HTML character references in SVG foreign-content text outside CDATA."""
    if "<![CDATA[" not in text:
        return html.unescape(text)
    parts = []
    cursor = 0
    for found in CDATA_RE.finditer(text):
        parts.append(html.unescape(text[cursor:found.start()]))
        parts.append(found.group(1))
        cursor = found.end()
    parts.append(html.unescape(text[cursor:]))
    return "".join(parts)


def style_body(match, document) -> str:
    """CSS text a browser parses from one <style> block.

    In HTML5, <style> inside SVG foreign content parses character references
    outside CDATA sections before handing the text to CSS, whereas an HTML
    <style> is raw text and keeps them literal.
    """
    body = match.group("body")
    if document is not None and match.start() in document.svg_scope:
        return decode_svg_text(body)
    return body


def css_sources(source: str, document=None) -> list:
    """Cleaned CSS from every <style> block and every element's inline style."""
    if document is None and STYLE_RE.search(source):
        document = SelectorDocument(source)
    chunks = [clean_css_value(style_body(match, document))
              for match in STYLE_RE.finditer(source)]
    for match in OPEN_TAG_RE.finditer(source):
        style = attrs_of(match.group("attrs")).get("style", "")
        if style:
            chunks.append(clean_css_value(style))
    return chunks


def matching_properties(source: str, matcher, document=None) -> set:
    """Custom properties whose value matches, or refers on to a match.

    Declarations are read from every <style> block and inline style in the
    document, with comments stripped and CSS escapes decoded, unscoped: a
    name set to a matching value anywhere counts everywhere it is used. A
    var() fallback is part of the value, so it is read too.
    """
    matched, used_by = set(), {}
    for chunk in css_sources(source, document):
        for found in CUSTOM_PROP_RE.finditer(chunk):
            name, value = found.group(1), found.group(2)
            if matcher(value):
                matched.add(name)
            for used in VAR_REF_RE.findall(value):
                used_by.setdefault(used, []).append(name)
    queue = list(matched)
    while queue:
        for name in used_by.get(queue.pop(), ()):
            if name not in matched:
                matched.add(name)
                queue.append(name)
    return matched


def accent_properties(source: str, document=None) -> set:
    """Custom properties whose value is, or refers on to, the accent."""
    return matching_properties(source, literal_accent, document)


def currentcolor_properties(source: str, document=None) -> set:
    """Custom properties whose value is, or refers on to, currentColor."""
    return matching_properties(
        source, lambda value: bool(CURRENTCOLOR_RE.search(value)), document)


def is_accent(value: str, accent_vars: set) -> bool:
    cleaned = clean_css_value(value)
    return literal_accent(cleaned) or any(
        name in accent_vars for name in VAR_REF_RE.findall(cleaned))


def is_currentcolor(value: str, cc_vars: set) -> bool:
    cleaned = clean_css_value(value)
    return bool(CURRENTCOLOR_RE.search(cleaned)) or any(
        name in cc_vars for name in VAR_REF_RE.findall(cleaned))


def compound_requirement(compound: str):
    """What an element must carry for one compound selector to match it.

    Classes stay bare names; `#id` and `[attr]` / `[attr=value]` become
    tokens that element_tokens() produces. Ids and values compare lowercased
    and any operator other than `=` reads as presence, so a misread only
    widens the match. None: the compound names nothing an element carries
    (a type, `*`, a pseudo-class). frozenset(): not modelled, so it matches
    every element.
    """
    # A negation never adds a requirement, so dropping it can only widen
    # what the rule paints.
    positive = NEGATION_RE.sub("", compound)
    if FUNCTIONAL_PSEUDO_RE.search(positive):
        # :is(), :where(), :has() and the like are not modelled. Fail
        # closed: the paint reaches every element.
        return frozenset()
    bare = re.sub(r"\[[^\]]*\]", " ", positive)
    tokens = set(re.findall(r"\.([\w-]+)", bare))
    tokens.update("#" + name.lower() for name in re.findall(r"#([\w-]+)", bare))
    for bracket in re.findall(r"\[[^\]]*\]", positive):
        parsed = ATTR_SELECTOR_RE.fullmatch(bracket)
        if parsed is None:
            return frozenset()
        name = parsed.group(1).lower()
        value = next((part for part in parsed.group(3, 4, 5) if part is not None), None)
        if parsed.group(2) == "=" and not parsed.group(6) and value is not None:
            tokens.add("[%s=%s]" % (name, value.lower()))
        else:
            tokens.add("[%s]" % name)
    return frozenset(tokens) if tokens else None


QUOTED_CSS_RE = re.compile(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'')
LEGACY_PSEUDO_ELEMENTS = ("before", "after", "first-line", "first-letter")
PSEUDO_ELEMENT_RE = re.compile(
    r"::|:(?:%s)(?![\w-])" % "|".join(LEGACY_PSEUDO_ELEMENTS), re.IGNORECASE)
SELECTOR_NESTING_LIMIT = 32


def _split_top_commas(text: str) -> list:
    parts, depth, start = [], 0, 0
    for index, char in enumerate(text):
        if char in "([":
            depth += 1
        elif char in ")]" and depth:
            depth -= 1
        elif char == "," and not depth:
            parts.append(text[start:index])
            start = index + 1
    parts.append(text[start:])
    return parts


def selector_priority(selector: str, _depth: int = 0) -> tuple:
    """CSS priority (ids, classes/attributes/pseudo-classes, types) of the
    original selector text. `:not()`, `:is()` and `:has()` count their most
    specific argument, `:nth-child(An+B of S)` adds S's, and `:where()`
    counts nothing, so a negation that compound_requirement() drops still
    raises the rule's priority. Quoted strings never read as structure, and
    nesting past SELECTOR_NESTING_LIMIT stops counting instead of recursing.
    """
    rest = QUOTED_CSS_RE.sub('""', selector)
    ids = classes = types = 0
    index = 0
    out = []
    while index < len(rest):
        match = re.match(r"::?([\w-]+)\(", rest[index:])
        if match:
            depth, end = 1, index + match.end()
            while end < len(rest) and depth:
                depth += {"(": 1, ")": -1}.get(rest[end], 0)
                end += 1
            name = match.group(1).lower()
            inner = rest[index + match.end():end - 1]
            if rest[index:index + 2] == "::":
                types += 1
            elif name in ("not", "is", "has", "matches"):
                if _depth < SELECTOR_NESTING_LIMIT:
                    best = max((selector_priority(part, _depth + 1)
                                for part in _split_top_commas(inner)), default=(0, 0, 0))
                    ids, classes, types = ids + best[0], classes + best[1], types + best[2]
            elif name in ("nth-child", "nth-last-child"):
                classes += 1
                of = re.search(r"\bof\b", inner, re.IGNORECASE)
                if of and _depth < SELECTOR_NESTING_LIMIT:
                    best = max((selector_priority(part, _depth + 1)
                                for part in _split_top_commas(inner[of.end():])), default=(0, 0, 0))
                    ids, classes, types = ids + best[0], classes + best[1], types + best[2]
            elif name != "where":
                classes += 1
            out.append(" ")
            index = end
            continue
        out.append(rest[index])
        index += 1
    flat = re.sub(r"\[[^\]]*\]", lambda m: " .__attr ", "".join(out))
    legacy = r"(?<!:):(?:%s)(?![\w-])" % "|".join(LEGACY_PSEUDO_ELEMENTS)
    types += len(re.findall(legacy, flat, re.IGNORECASE))
    flat = re.sub(legacy, " ", flat, flags=re.IGNORECASE)
    ids += len(re.findall(r"#[\w-]+", flat))
    classes += len(re.findall(r"\.[\w-]+", flat))
    classes += len(re.findall(r"(?<!:):(?!:)[\w-]+", flat))
    types += len(re.findall(r"::[\w-]+", flat))
    types += len(re.findall(r"(?:^|[\s>+~])([a-zA-Z][\w-]*)", flat))
    return ids, classes, types


def selector_is_exact(compounds: list, relations: list) -> bool:
    """Whether the matcher reads this selector exactly, so a match is certain.

    The matcher widens on purpose (a `>` reads as any ancestor, pseudo-classes
    and negations drop out, attribute operators other than `=` read as
    presence), which is safe for finding a hide but never for excusing one.
    Only descendant combinators, types, classes, ids and `[attr]` /
    `[attr=value]` without a flag are exact. Ids and values compare lowercased,
    so an ancestor may not use them (subject_case_checks() covers the subject),
    and a `*` ancestor, which the matcher drops, is not exact either.
    """
    if any(relation != " " for relation in relations):
        return False
    for index, compound in enumerate(compounds):
        if ":" in compound or "\\" in compound or "|" in compound:
            return False
        ancestor = index < len(compounds) - 1
        if ancestor and (compound.startswith("*") or "#" in compound
                         or compound_requirement(compound) is None and not re.match(
                             r"[A-Za-z]", compound)):
            return False
        for bracket in re.findall(r"\[[^\]]*\]", compound):
            parsed = ATTR_SELECTOR_RE.fullmatch(bracket)
            if parsed is None or parsed.group(6) or parsed.group(2) not in (None, "="):
                return False
            if ancestor and parsed.group(2):
                return False
    return True


def subject_case_checks(compound: str) -> tuple:
    """(attribute, exact value) pairs the subject's ids and `[attr=value]`
    require, case preserved: the matcher lowercases both, the browser does not."""
    bare = re.sub(r"\[[^\]]*\]", " ", compound)
    checks = [("id", name) for name in re.findall(r"#([\w-]+)", bare)]
    for bracket in re.findall(r"\[[^\]]*\]", compound):
        parsed = ATTR_SELECTOR_RE.fullmatch(bracket)
        if parsed and parsed.group(2) == "=":
            value = next((part for part in parsed.group(3, 4, 5) if part is not None), "")
            checks.append((parsed.group(1).lower(), value))
    return tuple(checks)


def subject_pseudo_element(compound: str) -> bool:
    """Whether the subject compound names a pseudo-element, read outside
    quoted strings and attribute brackets."""
    bare = re.sub(r"\[[^\]]*\]", " ", QUOTED_CSS_RE.sub('""', compound))
    return bool(PSEUDO_ELEMENT_RE.search(bare))


def selector_nesting(selector: str) -> int:
    """Deepest parenthesis nesting in the selector, quoted strings masked."""
    deepest = depth = 0
    for char in QUOTED_CSS_RE.sub('""', selector):
        if char == "(":
            depth += 1
            deepest = max(deepest, depth)
        elif char == ")" and depth:
            depth -= 1
    return deepest


def element_tokens(attrs: dict) -> set:
    tokens = set(attrs.get("class", "").split())
    if "id" in attrs:
        tokens.add("#" + attrs["id"].lower())
    for name, value in attrs.items():
        tokens.update(("[%s]" % name, "[%s=%s]" % (name, value.lower())))
    return tokens


def selector_paints(source: str, document=None) -> list:
    """Fill and stroke values per accepted <style> rule, matched like a browser.

    The paper-mask check reads paint from an element's attribute, inline style
    and <style> rules. A rule counts only on an element its subject compound
    matches by type, class, id and attribute, with every other compound on a
    strict ancestor, in order — the same matching `selector_rules()` gives the
    accent check. A type-only rule therefore reaches exactly the elements of
    that type (`rect{fill:#fff}` paints no circle), and one naming a type this
    figure never uses paints nothing at all.

    One (kind, subject tokens, ancestors, sibling positions,
    ((property, value), ...)) entry per accepted rule alternative.
    """
    rules = []
    if document is None and STYLE_RE.search(source):
        document = SelectorDocument(source)
    for match in STYLE_RE.finditer(source):
        css = blank_css_comments(style_body(match, document))
        for rule in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
            declared = [(property.lower(), value.strip().lower())
                        for property, value in PAINT_PAIR_RE.findall(rule.group(2))]
            if not declared:
                continue
            for compounds, relations in selector_steps(rule.group(1)):
                kinds = [compound_kind(compound) for compound in compounds]
                if not kinds:
                    continue
                if any(relation in ("+", "~") for relation in relations):
                    if document is None:
                        document = SelectorDocument(source)
                    positions = sibling_positions(compounds, relations, document)
                    last_sibling = max(index for index, relation in enumerate(relations)
                                       if relation in ("+", "~"))
                    suffix = [sibling_kind(compound)
                              for compound in compounds[last_sibling + 1:-1]]
                    rules.append(sibling_kind(compounds[-1])
                                 + (suffix, (positions, document.nodes)) + (declared,))
                    continue
                ancestors = [
                    kind for kind in kinds[:-1] if kind != (None, frozenset())]
                rules.append(kinds[-1] + (ancestors, None) + (declared,))
    return rules


def rule_selects(kind, subject, ancestors, positions, tag: str, tokens: set,
                 chain: list, at=None) -> bool:
    """Does one selector rule select this element? See selector_rules()."""
    if positions is not None:
        matched, nodes = positions
        if at in matched:
            return True
        if at in nodes:
            return False
    if kind not in (None, tag) or not subject <= tokens:
        return False
    index = len(chain)
    for need_kind, need in reversed(ancestors):
        while index:
            index -= 1
            if need_kind in (None, chain[index][0]) and need <= chain[index][1]:
                break
        else:
            return False
    return True


def element_rule_paints(tag: str, tokens: set, chain: list, rules: list,
                        at=None) -> list:
    """(property, value) pairs the rules that select this element declare."""
    return [pair for kind, subject, ancestors, positions, declared in rules
            if rule_selects(kind, subject, ancestors, positions, tag, tokens,
                            chain, at)
            for pair in declared]


def element_paints(attrs: dict) -> list:
    """Paint values an element states itself, by attribute or inline style."""
    values = [attrs[key] for key in ("fill", "stroke") if key in attrs]
    values.extend(declared_paints(attrs.get("style", "")))
    return values


def element_colors(attrs: dict) -> list:
    """CSS color values an element states itself, by attribute or inline style."""
    values = [attrs["color"]] if "color" in attrs else []
    values.extend(declared_colors(attrs.get("style", "")))
    return values


def stroke_paints(attrs: dict) -> list:
    """Stroke values an element states itself (attribute or inline style)."""
    values = [attrs["stroke"]] if "stroke" in attrs else []
    values.extend(value.strip() for value in
                  STROKE_DECL_RE.findall(blank_css_comments(attrs.get("style", ""))))
    return values


def wears_accent(tag: str, attrs: dict, chain: list, accent_vars: set, rules: list,
                 at=None) -> bool:
    """Accent from the element's own attribute or inline style, or a <style> rule selecting it."""
    return any(is_accent(value, accent_vars) for value in element_paints(attrs)) \
        or css_matches(tag, element_tokens(attrs), chain, rules, at)


def wears_accent_color(tag: str, attrs: dict, chain: list, accent_vars: set,
                       rules: list, at=None) -> bool:
    """CSS color set to the accent on the element itself or via a matching <style> rule."""
    return any(is_accent(value, accent_vars) for value in element_colors(attrs)) \
        or css_matches(tag, element_tokens(attrs), chain, rules, at)


def wears_currentcolor(tag: str, attrs: dict, chain: list, cc_vars: set,
                       rules: list, at=None) -> bool:
    """Fill or stroke referencing currentColor on the element itself or via a matching <style> rule."""
    return any(is_currentcolor(value, cc_vars) for value in element_paints(attrs)) \
        or css_matches(tag, element_tokens(attrs), chain, rules, at)


def figure_paper(source: str):
    """Fill of the full-bleed paper rect, if this figure states one."""
    for match in RECT_RE.finditer(source):
        attrs = attrs_of(match.group("attrs"))
        if attrs.get("width", "").strip() != "100%":
            continue
        fill = attrs.get("fill", "").strip().lower()
        if fill.startswith("#"):
            return fill
    return None


def hides(attrs: dict, opacities=("opacity", "fill-opacity", "stroke-opacity")) -> bool:
    if "hidden" in attrs:
        return True
    if attrs.get("visibility", "").strip().lower() in {"hidden", "collapse"}:
        return True
    if attrs.get("display", "").strip().lower() == "none":
        return True
    for key in opacities:
        raw = attrs.get(key)
        if raw is None:
            continue
        value = number(str(raw).strip().rstrip("%"))
        if value is not None and value <= 0:
            return True
    return declares_hidden(blank_css_comments(attrs.get("style", "")), opacities)


def declares_hidden(css: str, opacities) -> bool:
    """Does this declaration block set display:none, visibility:hidden or an opacity of 0?"""
    for match in HIDE_DECL_RE.finditer(css):
        prop = match.group(1).lower()
        raw = match.group(2).split("!")[0].strip().lower()
        if prop == "display" and raw == "none":
            return True
        if prop == "visibility" and raw in {"hidden", "collapse"}:
            return True
        if prop in opacities:
            value = number(raw.rstrip("%"))
            if value is not None and value <= 0:
                return True
    return False


def mask_css_tokens(css: str) -> str:
    """Same-length CSS with comments, strings, unquoted url() and escapes blanked."""
    return CSS_STRING_RE.sub(
        lambda found: re.sub(r"[^\r\n]", " ", found.group()),
        css,
    )


def css_blocks(css: str):
    """Yield top-level CSS (prelude, body) blocks, retaining nested blocks."""
    css = blank_comments_outside_strings(css)
    scanned = mask_css_tokens(css)
    start = 0
    depth = 0
    body_start = None
    for index, char in enumerate(scanned):
        if char == ";" and depth == 0:
            start = index + 1
        elif char == "{":
            if depth == 0:
                prelude = css[start:index].strip()
                body_start = index + 1
            depth += 1
        elif char == "}" and depth:
            depth -= 1
            if depth == 0:
                yield prelude, css[body_start:index]
                start = index + 1


CSS_ESCAPE_ATOM = r"\\(?:[0-9a-fA-F]{1,6}[ \t\r\n\f]?|[^\r\n\f])"
CSS_IDENT_START = r"(?:[A-Za-z_\x80-\U0010ffff]|" + CSS_ESCAPE_ATOM + r")"
CSS_IDENT_CHAR = r"(?:[A-Za-z0-9_-\x80-\U0010ffff]|" + CSS_ESCAPE_ATOM + r")"
CSS_CUSTOM_IDENT_BODY = r"(?:--|-?" + CSS_IDENT_START + r")" + CSS_IDENT_CHAR + r"*"
CSS_CUSTOM_IDENT_RE = re.compile(r"^" + CSS_CUSTOM_IDENT_BODY + r"$")
CSS_QUOTED_NAME = (
    r'''(?:"(?:\\(?:\r\n|[\s\S])|[^"\\\r\n\f])*"|'(?:\\(?:\r\n|[\s\S])|[^'\\\r\n\f])*')'''
)
KEYFRAME_RE = re.compile(
    r"^@(?:-webkit-)?keyframes\s+(" + CSS_QUOTED_NAME + r"|" + CSS_CUSTOM_IDENT_BODY + r")\s*$",
    re.IGNORECASE,
)
CSS_IMPORTANT_RE = re.compile(r"\s*!\s*important\s*$", re.IGNORECASE)
CSS_WIDE_KEYWORDS = {"initial", "inherit", "unset", "revert", "revert-layer"}
CSS_OPACITY_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:e[+-]?\d+)?%?$", re.IGNORECASE)
CSS_SIGNED_NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:e[+-]?\d+)?$", re.IGNORECASE)
CSS_NUMERIC_PREFIX_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:e[+-]?\d+)?", re.IGNORECASE)
DISPLAY_OUTSIDE_KEYWORDS = {"block", "inline", "run-in"}
DISPLAY_INSIDE_KEYWORDS = {"flow", "flow-root", "table", "flex", "grid", "ruby"}
DISPLAY_SINGLE_KEYWORDS = (
    DISPLAY_OUTSIDE_KEYWORDS
    | DISPLAY_INSIDE_KEYWORDS
    | CSS_WIDE_KEYWORDS
    | {
        "none", "contents", "list-item",
        "inline-block", "inline-table", "inline-flex", "inline-grid",
        "table-row-group", "table-header-group", "table-footer-group",
        "table-row", "table-cell", "table-column-group", "table-column",
        "table-caption", "ruby-base", "ruby-text",
        "ruby-base-container", "ruby-text-container",
        "-webkit-box", "-webkit-inline-box",
    }
)
ANIMATION_TIMING_KEYWORDS = {
    "linear", "ease", "ease-in", "ease-out", "ease-in-out", "step-start", "step-end",
}
ANIMATION_FILL_KEYWORDS = {"none", "forwards", "backwards", "both"}
ANIMATION_DIRECTION_KEYWORDS = {"normal", "reverse", "alternate", "alternate-reverse"}
ANIMATION_PLAY_KEYWORDS = {"running", "paused"}
ANIMATION_FORBIDDEN_NAMES = CSS_WIDE_KEYWORDS | {"default"}
ANIMATION_MATH_FUNCTIONS = ("calc(", "min(", "max(", "clamp(", "var(", "env(")
KEYFRAME_LABEL_RE = re.compile(r"^(?:from|to|[+]?(?:\d+(?:\.\d+)?|\.\d+)%)$", re.IGNORECASE)
CSS_MATH_FUNCTIONS = {"calc", "min", "max", "clamp"}
# Valid CSS whose value this checker does not work out.
CSS_UNRESOLVED_FUNCTIONS = {
    "var", "env", "round", "mod", "rem", "abs", "sign", "sin", "cos", "tan", "asin",
    "acos", "atan", "atan2", "pow", "sqrt", "hypot", "log", "exp",
}
CSS_MATH_TOKEN_RE = re.compile(
    r"\s+(?P<sum>[+-])\s+"
    r"|\s*(?:(?P<num>[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:e[+-]?\d+)?)(?P<unit>%|[a-z]+)?"
    r"|(?P<func>[a-z-][a-z0-9-]*)\(|(?P<word>[a-z-]+)|(?P<op>[*/(),]))",
    re.IGNORECASE,
)
# An animation setting that is valid CSS but whose value is not worked out here.
UNKNOWN = object()
# Levels of nested math this checker reads. CSS asks browsers for at least 32.
CSS_MATH_MAX_DEPTH = 100
# Easings that can reach an endpoint value before the interval ends.
ABRUPT_EASING_RE = re.compile(r"\b(?:step-start|step-end|(?:steps|cubic-bezier|linear|var|env)\()",
                              re.IGNORECASE)
# What a smooth easing outputs where an animation rests; see parse_easing().
SMOOTH_EASING = (0.0, 1.0, 0.0, 1.0)
# The same for an easing in a var(): any but a linear() that starts or ends elsewhere.
VARIABLE_EASING = (UNKNOWN, 1.0, 0.0, UNKNOWN)
ANIMATION_DEFAULTS = {
    "name": None, "fill-mode": "none", "direction": "normal", "iteration-count": "1",
    "duration": 0.0, "delay": 0.0, "play-state": "running", "timing-function": SMOOTH_EASING,
}
KEYFRAME_OPEN_RE = re.compile(
    r"(?:^|(?<=[{;}]))\s*(@(?:-(?:webkit|moz)-)?keyframes(?![-\w\x80-\U0010ffff])[^{};]*\{)",
    re.IGNORECASE,
)


def mask_keyframes(css: str) -> str:
    """Blank balanced keyframe blocks outside quoted CSS, comments and url()."""
    scanned = mask_css_tokens(css)
    masked = list(css)
    cursor = 0
    while True:
        match = KEYFRAME_OPEN_RE.search(scanned, cursor)
        if match is None:
            break
        depth = 1
        index = match.end(1)
        while index < len(scanned) and depth:
            if scanned[index] == "{":
                depth += 1
            elif scanned[index] == "}":
                depth -= 1
            index += 1
        for position in range(match.start(1), index):
            if masked[position] not in "\r\n":
                masked[position] = " "
        cursor = index
    return "".join(masked)


def css_declarations(css: str):
    """Read declaration values without splitting quoted strings at semicolons."""
    css = blank_comments_outside_strings(css)
    for part in re.finditer(r"[^;]+", mask_css_tokens(css)):
        declaration = css[part.start():part.end()]
        name, separator, value = declaration.partition(":")
        if separator:
            important = CSS_IMPORTANT_RE.search(value)
            if important:
                value = value[:important.start()]
            yield name.strip().lower(), value.strip(), bool(important)


class UnresolvedMath(Exception):
    """A math function that may be valid CSS but is not evaluated here."""


def css_math(text: str):
    """(unit, value) of a CSS math function, UNKNOWN if unresolved, None if invalid.

    The unit is "" for a number, "%" for a percentage or "s" for a time.
    """
    text = text.strip()
    tokens, index = [], 0
    while index < len(text):
        match = CSS_MATH_TOKEN_RE.match(text, index)
        if match is None:
            if not text[index:].strip():
                break
            return UNKNOWN if "\\" in text or "#" in text else None
        kind = match.lastgroup if match.lastgroup != "unit" else "num"
        if kind == "num":
            tokens.append((kind, (float(match.group("num")), (match.group("unit") or "").lower())))
        else:
            tokens.append((kind, match.group(kind).lower()))
        index = match.end()
    at = depth = 0

    def take(kind, value=None):
        nonlocal at
        if at < len(tokens) and tokens[at][0] == kind and value in (None, tokens[at][1]):
            at += 1
            return tokens[at - 1][1]
        return None

    def total():
        unit, value = product()
        while (sign := take("sum")) is not None:
            other, amount = product()
            if other != unit:
                raise ValueError
            value += amount if sign == "+" else -amount
        return unit, value

    def product():
        unit, value = term()
        while True:
            if take("op", "*"):
                other, amount = term()
                if unit and other:
                    raise ValueError
                unit, value = unit or other, value * amount
            elif take("op", "/"):
                other, amount = term()
                if other or not amount:
                    raise UnresolvedMath
                value /= amount
            else:
                return unit, value

    def nested():
        nonlocal depth
        depth += 1
        if depth > CSS_MATH_MAX_DEPTH:
            raise UnresolvedMath
        result = total()
        depth -= 1
        return result

    def term():
        literal = take("num")
        if literal is not None:
            value, unit = literal
            if unit == "ms":
                return "s", value / 1000
            if unit not in ("", "%", "s"):
                raise UnresolvedMath
            return unit, value
        if take("op", "("):
            result = nested()
            if not take("op", ")"):
                raise ValueError
            return result
        name = take("func")
        if name is None:
            if take("word") is not None:
                raise UnresolvedMath
            raise ValueError
        if name in CSS_UNRESOLVED_FUNCTIONS:
            raise UnresolvedMath
        if name not in CSS_MATH_FUNCTIONS:
            raise ValueError
        args = [nested()]
        while take("op", ","):
            args.append(nested())
        if not take("op", ")") or len({unit for unit, _value in args}) != 1:
            raise ValueError
        unit, values = args[0][0], [value for _unit, value in args]
        if name == "calc" and len(values) == 1:
            return unit, values[0]
        if name == "clamp" and len(values) == 3:
            return unit, max(values[0], min(values[1], values[2]))
        if name in ("min", "max"):
            return unit, (min if name == "min" else max)(values)
        raise ValueError

    try:
        result = total()
    except UnresolvedMath:
        return UNKNOWN
    except (ValueError, OverflowError):
        return None
    if at != len(tokens):
        return None
    return result if math.isfinite(result[1]) else UNKNOWN


def css_function_value(value: str):
    """css_math() for a value that is one known function, else None."""
    tokens = animation_tokens(value)
    if tokens is None or len(tokens) != 1:
        return None
    function = split_css_function(tokens[0])
    if function is None or function[0] not in CSS_MATH_FUNCTIONS | CSS_UNRESOLVED_FUNCTIONS:
        return None
    return css_math(function[0] + "(" + function[1] + ")") if function[1].strip() else None


def valid_display_tokens(tokens: list) -> bool:
    """Whether decoded lowercase identifier tokens spell a valid CSS display value."""
    if not tokens or len(tokens) != len(set(tokens)):
        return False
    if len(tokens) == 1:
        return tokens[0] in DISPLAY_SINGLE_KEYWORDS
    rest = set(tokens)
    if "list-item" in rest:
        rest.remove("list-item")
        return (
            rest <= (DISPLAY_OUTSIDE_KEYWORDS | {"flow", "flow-root"})
            and len(rest & DISPLAY_OUTSIDE_KEYWORDS) <= 1
            and len(rest & {"flow", "flow-root"}) <= 1
        )
    return (
        len(tokens) == 2
        and bool(rest & DISPLAY_OUTSIDE_KEYWORDS)
        and bool(rest & DISPLAY_INSIDE_KEYWORDS)
    )


def terminal_visibility(css: str):
    """Return terminal visibility for each independently animated property."""
    state = {}
    for name, value, important in css_declarations(css):
        if important or not value:
            continue
        if name == "display":
            raw_tokens = value.split()
            if not all(CSS_CUSTOM_IDENT_RE.fullmatch(tok) for tok in raw_tokens):
                continue
            tokens = [decode_css_escapes(tok).lower() for tok in raw_tokens]
            if valid_display_tokens(tokens):
                state["display"] = tokens == ["none"]
        elif name == "visibility":
            if not CSS_CUSTOM_IDENT_RE.fullmatch(value):
                continue
            keyword = decode_css_escapes(value).lower()
            if keyword in {"hidden", "collapse"}:
                state["visibility"] = True
            elif keyword == "visible" or keyword in CSS_WIDE_KEYWORDS:
                state["visibility"] = False
        elif name == "opacity":
            if CSS_OPACITY_RE.fullmatch(value):
                state["opacity"] = float(value.rstrip("%")) <= 0
            elif CSS_CUSTOM_IDENT_RE.fullmatch(value) and decode_css_escapes(value).lower() in CSS_WIDE_KEYWORDS:
                state["opacity"] = False
            else:
                resolved = css_function_value(value)
                if resolved is UNKNOWN:
                    # Valid, but it may resolve to 0: fail closed.
                    state["opacity"] = True
                elif resolved is not None and resolved[0] != "s":
                    state["opacity"] = resolved[1] <= 0
    return state


def nested_css_blocks(css: str):
    """Yield each CSS block, including blocks nested in conditional rules."""
    open_blocks = [css_blocks(css)]
    while open_blocks:
        block = next(open_blocks[-1], None)
        if block is None:
            open_blocks.pop()
        else:
            yield block
            open_blocks.append(css_blocks(block[1]))


def split_css_commas(value: str):
    """Split a CSS comma list outside functions and strings, or None if malformed."""
    if not value.strip():
        return None
    parts, start, depth, quote = [], 0, 0, None
    index = 0
    while index < len(value):
        char = value[index]
        if quote:
            if char == "\\":
                if index + 1 >= len(value):
                    return None
                index += 3 if value[index + 1:index + 3] == "\r\n" else 2
                continue
            if char in "\r\n\f":
                return None
            if char == quote:
                quote = None
        elif char == "\\":
            if index + 1 >= len(value) or value[index + 1] in "\r\n\f":
                return None
            index += 2
            continue
        elif char in "\"'":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            if depth == 0:
                return None
            depth -= 1
        elif char == "," and depth == 0:
            item = value[start:index].strip()
            if not item:
                return None
            parts.append(item)
            start = index + 1
        index += 1
    if quote is not None or depth != 0:
        return None
    last = value[start:].strip()
    if not last:
        return None
    parts.append(last)
    return parts


def animation_tokens(spec: str):
    """Tokenize one <single-animation> item into strings, functions and raw tokens, or None."""
    tokens = []
    index, length = 0, len(spec)
    while index < length:
        if spec[index] in " \t\r\n\f":
            index += 1
            continue
        if spec[index] in "\"'":
            quote = spec[index]
            end = index + 1
            while end < length:
                if spec[end] == "\\":
                    if end + 1 >= length:
                        return None
                    end += 3 if spec[end + 1:end + 3] == "\r\n" else 2
                    continue
                if spec[end] in "\r\n\f":
                    return None
                if spec[end] == quote:
                    break
                end += 1
            else:
                return None
            tokens.append(spec[index:end + 1])
            index = end + 1
            continue
        if spec[index] in "()":
            return None
        start = index
        depth = 0
        quote = None
        while index < length:
            char = spec[index]
            if quote:
                if char == "\\":
                    if index + 1 >= length:
                        return None
                    index += 3 if spec[index + 1:index + 3] == "\r\n" else 2
                    continue
                if char in "\r\n\f":
                    return None
                if char == quote:
                    quote = None
                index += 1
                continue
            if char == "\\":
                if index + 1 >= length or spec[index + 1] in "\r\n\f":
                    return None
                index += 2
                continue
            if char in "\"'":
                if depth == 0:
                    break
                quote = char
            elif char == "(":
                depth += 1
            elif char == ")":
                if depth == 0:
                    return None
                depth -= 1
                if depth == 0:
                    index += 1
                    break
            elif depth == 0 and char in " \t\r\n\f":
                break
            index += 1
        if quote is not None or depth != 0:
            return None
        tokens.append(spec[start:index])
    return tokens or None


def split_css_function(token: str):
    """Return (decoded lowercase function name, inner arguments) for a function token, or None."""
    index = 0
    while index < len(token):
        if token[index] == "\\":
            index += 2
            continue
        if token[index] == "(":
            raw_name = token[:index]
            if not CSS_CUSTOM_IDENT_RE.fullmatch(raw_name) or not token.endswith(")"):
                return None
            return decode_css_escapes(raw_name).lower(), token[index + 1:-1]
        index += 1
    return None


def valid_easing_function(fname: str, args_str: str) -> bool:
    """Validate cubic-bezier(), steps() and linear() arguments."""
    parts = split_css_commas(args_str)
    if parts is None:
        return False
    if fname == "cubic-bezier":
        if len(parts) != 4:
            return False
        for index, part in enumerate(parts):
            if CSS_SIGNED_NUMBER_RE.fullmatch(part):
                if index in (0, 2) and not (0.0 <= float(part) <= 1.0):
                    return False
            elif (number := css_easing_number(part)) is None or number is not UNKNOWN and number[0]:
                return False
        return True
    if fname == "steps":
        if len(parts) not in (1, 2):
            return False
        min_steps = 1
        if len(parts) == 2:
            pos = parts[1]
            if CSS_CUSTOM_IDENT_RE.fullmatch(pos):
                pos_kw = decode_css_escapes(pos).lower()
                if pos_kw not in {"jump-start", "jump-end", "jump-none", "jump-both", "start", "end"}:
                    return False
                if pos_kw == "jump-none":
                    min_steps = 2
            elif not (
                (ftoks := animation_tokens(pos)) is not None
                and len(ftoks) == 1
                and ftoks[0].lower().startswith(("var(", "env("))
            ):
                return False
        first = parts[0]
        if re.fullmatch(r"[+]?\d+", first):
            return float(first) >= min_steps
        count = None if CSS_SIGNED_NUMBER_RE.fullmatch(first) else css_easing_number(first)
        return count is UNKNOWN or count is not None and not count[0]
    if fname == "linear":
        if len(parts) < 2 and not re.search(r"\b(?:var|env)\(", args_str, re.IGNORECASE):
            return False
        for stop in parts:
            stoks = animation_tokens(stop)
            if stoks is None or not (1 <= len(stoks) <= 3):
                return False
            if any(tok.lower().startswith(("var(", "env(")) for tok in stoks):
                continue
            plain_nums = sum(bool(CSS_SIGNED_NUMBER_RE.fullmatch(tok)) for tok in stoks)
            math_fns = sum(bool(tok.lower().startswith(ANIMATION_MATH_FUNCTIONS)) for tok in stoks)
            pcts = sum(
                bool(tok.endswith("%") and CSS_OPACITY_RE.fullmatch(tok))
                for tok in stoks
            )
            if plain_nums > 1 or plain_nums + math_fns < 1 or plain_nums + math_fns + pcts != len(stoks):
                return False
        return True
    return False


def parse_easing(token: str):
    """What a valid easing outputs where an animation rests, or None if it is invalid.

    The outputs at the start and at the end of a keyframe interval, then the same two
    with the "before" flag of CSS easing, which holds a step back from its jump. UNKNOWN
    stands for an output that is not worked out, or for the whole easing in a var().
    """
    if CSS_CUSTOM_IDENT_RE.fullmatch(token):
        keyword = decode_css_escapes(token).lower()
        if keyword not in ANIMATION_TIMING_KEYWORDS:
            return None
        return step_outputs(1, keyword.removeprefix("step-")) if keyword.startswith("step-") \
            else SMOOTH_EASING
    function = split_css_function(token)
    if function is None:
        return None
    fname, args_str = function
    if fname in ("var", "env"):
        return UNKNOWN if args_str.strip() else None
    if fname not in ("cubic-bezier", "steps", "linear") or not valid_easing_function(fname, args_str):
        return None
    parts = split_css_commas(args_str)
    if fname == "cubic-bezier":
        return SMOOTH_EASING
    if fname == "linear":
        return linear_outputs(parts)
    count, position = css_easing_number(parts[0]), "end"
    if len(parts) == 2:
        if not CSS_CUSTOM_IDENT_RE.fullmatch(parts[1]):
            return UNKNOWN
        position = decode_css_escapes(parts[1]).lower()
    if count is UNKNOWN:
        return UNKNOWN
    count = max(1, math.floor(count[1] + 0.5))
    # Browsers may raise a calc() to the two steps that jump-none needs, or drop the easing.
    return (UNKNOWN,) * 4 if position == "jump-none" and count < 2 else step_outputs(count, position)


def css_easing_number(token: str):
    """(unit, value) of a number or percentage inside an easing, UNKNOWN, or None if invalid."""
    number = token.removesuffix("%")
    resolved = ("%" if token.endswith("%") else "", float(number)) \
        if CSS_SIGNED_NUMBER_RE.fullmatch(number) else css_function_value(token)
    if resolved is None or resolved is UNKNOWN:
        return resolved
    if resolved[0] not in ("", "%"):
        return None
    return resolved if math.isfinite(resolved[1]) else UNKNOWN


def step_outputs(count: int, position: str) -> tuple:
    """parse_easing() outputs of steps(count, position)."""
    jumps = count + {"jump-none": -1, "jump-both": 1}.get(position, 0)
    early = position in ("start", "jump-start", "jump-both")
    return tuple(min(max(end * count + early - before, 0), jumps) / jumps
                 for before in (0, 1) for end in (0, 1))


def linear_outputs(stops: list):
    """parse_easing() outputs of linear(), not worked out if a percentage moves its first or last stop."""
    outputs, moved = [], False
    for index, stop in enumerate(stops):
        values = [css_easing_number(token) for token in animation_tokens(stop)]
        if None in values:
            return None
        if UNKNOWN in values:
            return UNKNOWN
        inputs = [value for unit, value in values if unit == "%"]
        moved = moved or any(not (0 <= value <= 100) or (value == 0 and index > 0) for value in inputs) \
            or bool(inputs) and (index == 0 and inputs[0] > 0
                                 or index == len(stops) - 1 and max(inputs) < 100)
        numbers = [value for unit, value in values if unit == ""]
        if len(numbers) != 1:
            return None
        outputs += numbers
    return (UNKNOWN,) * 4 if moved else (outputs[0], outputs[-1]) * 2



def animation_name(token: str):
    if token.startswith(("'", '"')):
        return decode_css_escapes(re.sub(r"\\(?:\r\n|[\r\n\f])", "", token[1:-1]))
    decoded = decode_css_escapes(token)
    if decoded.lower() in {"none"} | ANIMATION_FORBIDDEN_NAMES:
        return None
    return decoded


def parse_single_animation(spec: str):
    """Settings of one CSS <single-animation> in spec disambiguation order, or None if invalid."""
    tokens = animation_tokens(spec)
    if tokens is None:
        return None
    has_name = ambiguous = variable = variable_first = False
    duration = delay = count = direction = fill = play = name = timing = None
    for token in tokens:
        if token[0] in "\"'":
            if has_name:
                return None
            has_name = True
            name = animation_name(token)
            continue
        if token.endswith(")") and not CSS_CUSTOM_IDENT_RE.fullmatch(token):
            fn = split_css_function(token)
            if fn is None:
                return None
            fname, args_str = fn
            if fname in {"cubic-bezier", "steps", "linear"}:
                if timing not in (None, UNKNOWN) or (easing := parse_easing(token)) is None:
                    return None
                timing = easing
            elif fname in {"calc", "min", "max", "clamp"}:
                resolved = css_function_value(token)
                if resolved is None or (resolved is not UNKNOWN and resolved[0] == "%"):
                    return None
                if resolved is UNKNOWN:
                    # A time or an iteration count: which one is not known.
                    ambiguous = True
                    if duration is None:
                        duration = UNKNOWN
                    elif delay is None:
                        delay = UNKNOWN
                    elif count is None:
                        count = UNKNOWN
                    else:
                        return None
                elif resolved[0] == "":
                    if count is not None:
                        return None
                    count = str(max(0.0, resolved[1]))
                elif duration is None:
                    duration = max(0.0, resolved[1])
                elif delay is None:
                    delay = resolved[1]
                else:
                    return None
            elif fname in {"var", "env"}:
                if not args_str.strip():
                    return None
                # It may stand for the easing or for a time.
                timing, variable = timing or UNKNOWN, True
                variable_first = variable_first or duration is None
            else:
                return None
            continue
        num_match = CSS_NUMERIC_PREFIX_RE.match(token)
        if num_match is not None:
            num_str, raw_unit = num_match.group(0), token[num_match.end():]
            if not raw_unit:
                if count is not None or float(num_str) < 0:
                    return None
                count = num_str
            else:
                if not CSS_CUSTOM_IDENT_RE.fullmatch(raw_unit):
                    return None
                unit = decode_css_escapes(raw_unit).lower()
                if unit not in {"s", "ms"}:
                    return None
                seconds = float(num_str) / (1000 if unit == "ms" else 1)
                if duration is None and seconds < 0:
                    if not variable:
                        return None
                    # Only a delay can be negative, so the variable is the duration.
                    duration, delay = UNKNOWN, seconds
                elif duration is None:
                    duration = seconds
                elif delay is None:
                    delay = seconds
                else:
                    return None
            continue
        if not CSS_CUSTOM_IDENT_RE.fullmatch(token):
            return None
        decoded = decode_css_escapes(token)
        low = decoded.lower()
        if low in ANIMATION_FORBIDDEN_NAMES:
            return None
        if low in ANIMATION_TIMING_KEYWORDS and timing in (None, UNKNOWN):
            timing = parse_easing(token)
        elif low == "infinite" and count is None:
            count = "infinite"
        elif low in ANIMATION_DIRECTION_KEYWORDS and direction is None:
            direction = low
        elif low in ANIMATION_FILL_KEYWORDS and fill is None:
            fill = low
        elif low in ANIMATION_PLAY_KEYWORDS and play is None:
            play = low
        elif not has_name:
            has_name = True
            name = None if low == "none" else decoded
        else:
            return None
    if ambiguous and count is None:
        count = UNKNOWN
    if variable and not has_name:
        # An animation needs a name, so the variable holds it, or every setting if it is alone.
        if all(value is None for value in (duration, delay, count, direction, fill, play)) \
                and timing is UNKNOWN:
            return dict.fromkeys(ANIMATION_DEFAULTS, UNKNOWN)
        name = UNKNOWN
    if variable and delay is None:
        # A single time is the delay if the variable before it is the duration.
        duration, delay = UNKNOWN if variable_first or duration is None else duration, UNKNOWN
    found = {"name": name, "fill-mode": fill, "direction": direction, "iteration-count": count,
             "duration": duration, "delay": delay, "play-state": play, "timing-function": timing}
    return {prop: ANIMATION_DEFAULTS[prop] if value is None else value
            for prop, value in found.items()}


def parse_animation_longhand(longhand: str, value: str):
    """Parse one tracked animation-* longhand value list, or None if invalid."""
    if not value:
        return None
    if CSS_CUSTOM_IDENT_RE.fullmatch(value) and decode_css_escapes(value).lower() in CSS_WIDE_KEYWORDS:
        # The parent's value is not read here, so an inherited one stays unknown. No
        # animation property inherits by default: the other keywords mean the initial value.
        inherited = decode_css_escapes(value).lower() == "inherit"
        return [UNKNOWN if inherited else ANIMATION_DEFAULTS[longhand]]
    parts = split_css_commas(value)
    if parts is None:
        return None
    parsed = []
    for part in parts:
        function = split_css_function(part)
        if longhand in ("name", "fill-mode", "direction", "play-state") \
                and function is not None and function[0] in ("var", "env"):
            if not function[1].strip():
                return None
            parsed.append(UNKNOWN)
        elif longhand == "name":
            tokens = animation_tokens(part)
            if tokens is None or len(tokens) != 1:
                return None
            tok = tokens[0]
            if tok[0] in "\"'":
                parsed.append(animation_name(tok))
            elif CSS_CUSTOM_IDENT_RE.fullmatch(tok):
                decoded = decode_css_escapes(tok)
                if decoded.lower() in ANIMATION_FORBIDDEN_NAMES:
                    return None
                parsed.append(None if decoded.lower() == "none" else decoded)
            else:
                return None
        elif longhand == "fill-mode":
            if not CSS_CUSTOM_IDENT_RE.fullmatch(part):
                return None
            kw = decode_css_escapes(part).lower()
            if kw not in ANIMATION_FILL_KEYWORDS:
                return None
            parsed.append(kw)
        elif longhand == "direction":
            if not CSS_CUSTOM_IDENT_RE.fullmatch(part):
                return None
            kw = decode_css_escapes(part).lower()
            if kw not in ANIMATION_DIRECTION_KEYWORDS:
                return None
            parsed.append(kw)
        elif longhand == "iteration-count":
            if CSS_CUSTOM_IDENT_RE.fullmatch(part) and decode_css_escapes(part).lower() == "infinite":
                parsed.append("infinite")
            elif CSS_SIGNED_NUMBER_RE.fullmatch(part) and float(part) >= 0:
                parsed.append(part.lower())
            else:
                resolved = css_function_value(part)
                if resolved is UNKNOWN:
                    parsed.append(UNKNOWN)
                elif resolved is not None and resolved[0] == "":
                    parsed.append(str(max(0.0, resolved[1])))
                else:
                    return None
        elif longhand == "play-state":
            if not CSS_CUSTOM_IDENT_RE.fullmatch(part):
                return None
            kw = decode_css_escapes(part).lower()
            if kw not in ANIMATION_PLAY_KEYWORDS:
                return None
            parsed.append(kw)
        elif longhand == "timing-function":
            tokens = animation_tokens(part)
            easing = parse_easing(tokens[0]) if tokens is not None and len(tokens) == 1 else None
            if easing is None:
                return None
            parsed.append(easing)
        elif longhand in ("duration", "delay"):
            literal = re.fullmatch(r"(" + CSS_NUMERIC_PREFIX_RE.pattern.lstrip("^") + r")(m?s)",
                                   part, re.IGNORECASE)
            if literal:
                seconds = float(literal.group(1)) / (1000 if literal.group(2).lower() == "ms" else 1)
                if longhand == "duration" and seconds < 0:
                    return None
            else:
                resolved = css_function_value(part)
                if resolved is None or (resolved is not UNKNOWN and resolved[0] != "s"):
                    return None
                seconds = UNKNOWN if resolved is UNKNOWN else resolved[1]
                if longhand == "duration" and seconds is not UNKNOWN:
                    seconds = max(0.0, seconds)
            parsed.append(seconds)
    return parsed


def keyframe_visibility(source: str, document) -> dict:
    """Visibility states of CSS keyframes at 0%, at 100% and anywhere between ("mid").

    "abrupt" says an easing inside the keyframes may jump to or past an endpoint. "stops"
    has the keyframes at each percentage as {easing text: (easing, states)}: CSS merges
    those with the same easing, and the others stay apart in the order they end in.
    """
    found = {}
    for style in STYLE_RE.finditer(source):
        for prelude, body in nested_css_blocks(style_body(style, document)):
            match = KEYFRAME_RE.match(prelude)
            if not match:
                continue
            kname = animation_name(match.group(1))
            if kname is None:
                continue
            frames = {"abrupt": bool(ABRUPT_EASING_RE.search(decode_css_escapes(blank_css_comments(body)))),
                      "stops": {}}
            for frame, declarations in css_blocks(body):
                for label in frame.split(","):
                    label = label.strip().lower()
                    if not KEYFRAME_LABEL_RE.fullmatch(label):
                        continue
                    percent = {"from": 0.0, "to": 100.0}.get(label)
                    if percent is None:
                        percent = float(label.rstrip("%"))
                    if percent > 100:
                        continue
                    visibility = terminal_visibility(declarations)
                    easing = text = None
                    for prop, value, important in css_declarations(declarations):
                        if prop.removeprefix("-webkit-") == "animation-timing-function" and not important \
                                and (parsed := parse_animation_longhand("timing-function", value)):
                            easing, text = parsed[0], value.lower()
                    stops = frames["stops"].setdefault(percent, {})
                    stops[text] = easing, {**stops.pop(text, (None, {}))[1], **visibility}
                    if percent in (0, 100):
                        frames.setdefault(int(percent // 100), {}).update(visibility)
                        continue
                    middle = frames.setdefault("mid", {})
                    for prop, hidden in visibility.items():
                        middle[prop] = middle.get(prop, False) or hidden
            # The last definition controls even when it has no explicit endpoint.
            found[kname] = frames
    return found


def frames_between(frames: dict, abrupt: bool) -> dict:
    """Visibility partway through an iteration, hidden wherever it cannot be ruled out.

    Opacity eased smoothly between a drawn and a transparent endpoint is above 0, and
    visibility and display stay drawn for the whole interval, so one hidden endpoint
    is not enough unless the easing can jump to it.
    """
    start, end, middle = (frames.get(key, {}) for key in (0, 1, "mid"))
    return {
        prop: middle.get(prop, False)
        or (start.get(prop, False) and end.get(prop, False))
        or ((abrupt or frames["abrupt"]) and (start.get(prop, False) or end.get(prop, False)))
        for prop in {*start, *end, *middle}
    }


def frames_at(frames: dict, easing, end: bool, before: bool) -> list:
    """Keyframe values an animation may show resting at the start or `end` of its keyframes.

    The easing there decides: `step-start` is already at the next keyframe at the start.
    A property is left out where it keeps the value it has without the animation, or is
    only partway from that value to a hidden keyframe.
    """
    found = [{}, {}]
    for prop in {prop for stops in frames["stops"].values() for _, states in stops.values() for prop in states}:
        order = {0.0: [(None, None)], 100.0: [(None, None)]}
        for percent, stops in frames["stops"].items():
            if stated := [(own, states[prop]) for own, states in stops.values() if prop in states]:
                order[percent] = stated
        start, stop = sorted(order)[-2:] if end else sorted(order)[:2]
        own, near = order[start][-1]
        outputs = own or easing
        output = (VARIABLE_EASING if outputs is UNKNOWN else outputs)[2 * before + end]
        values = set()
        # Leaving a keyframe leads to the first of those at the next percentage. The last
        # one holds at the end, or everywhere if their easings turn out to be the same.
        for far in {order[stop][-1][1], order[stop][-1 if end else 0][1]}:
            if output is UNKNOWN:
                values |= {near, far}
            elif not 0 <= output <= 1:
                # Beyond either keyframe, opacity may reach 0 although both draw the mark.
                values |= {True} if prop == "opacity" else {near, far}
            elif output in (0, 1):
                values.add(far if output else near)
            else:
                values.add(False if False in (near, far) else near if near == far else None)
            if end and len(order[stop]) > 1:
                values.add(far)
        if values != {None}:
            found[0][prop] = True in values
            if None not in values:
                found[1][prop] = False not in values
    return found


def plays_backwards(direction: str, iteration: int) -> bool:
    """Whether an iteration, counted from 0, runs from the last keyframe to the first."""
    return direction.endswith("reverse") != (direction.startswith("alternate") and iteration % 2 == 1)


def frames_after(frames: dict, setting: dict, abrupt: bool) -> list:
    """Keyframe values an animation may stop on after its last iteration."""
    direction, count = setting["direction"], setting["iteration-count"]
    if count is UNKNOWN:
        return [frames.get(0, {}), frames.get(1, {}), frames_between(frames, abrupt)]
    count = math.inf if count == "infinite" else float(count)
    if count == math.inf and setting["duration"] != 0:
        return [{}]
    if count != math.inf and not count.is_integer():
        return [frames_between(frames, abrupt)]
    found = []
    for each in ANIMATION_DIRECTION_KEYWORDS if direction is UNKNOWN else {direction}:
        # Endless iterations of no length are over at once. Browsers end alternate-reverse on
        # its first keyframe, and the specification on its last.
        for last in (0, 1) if count == math.inf and each == "alternate-reverse" \
                else (0,) if count == math.inf else (max(int(count) - 1, 0),):
            backwards = plays_backwards(each, last)
            # Zero iterations hold the first frame of the first one.
            found += frames_at(frames, setting["timing-function"], (count > 0) != backwards, backwards)
    return found


def frames_first(frames: dict, setting: dict, waiting: bool) -> list:
    """Keyframe values on the first frame, `waiting` for the delay to end or just started."""
    direction, found = setting["direction"], []
    for each in ANIMATION_DIRECTION_KEYWORDS if direction is UNKNOWN else {direction}:
        backwards = plays_backwards(each, 0)
        found += frames_at(frames, setting["timing-function"], backwards, waiting and not backwards)
    return found


def frames_paused(frames: dict, setting: dict, abrupt: bool) -> list:
    """Keyframe values an animation that never leaves its starting time may show."""
    duration, delay, fill = setting["duration"], setting["delay"], setting["fill-mode"]
    first = frames_first(frames, setting, waiting=False)
    ended = [{}] if fill in ("none", "backwards") else frames_after(frames, setting, abrupt)
    if fill is UNKNOWN:
        ended = ended + [{}]
    if delay is UNKNOWN or duration is UNKNOWN and delay < 0:
        return first + frames_first(frames, setting, waiting=True) + ended + [
            frames_between(frames, abrupt), {}]
    if delay > 0:
        waiting = [{}] if fill in ("none", "forwards") else frames_first(frames, setting, waiting=True)
        return waiting + [{}] if fill is UNKNOWN else waiting
    if duration is UNKNOWN:
        return first + ended
    count = setting["iteration-count"]
    if count is UNKNOWN:
        return first + ended + [frames_between(frames, abrupt)]
    length = duration * (math.inf if count == "infinite" else float(count)) if duration else 0.0
    if -delay >= length:
        return ended
    if delay == 0:
        return first
    return [frames_between(frames, abrupt), *first, *frames_after(
        frames, {**setting, "iteration-count": "1"}, abrupt)] if (-delay / duration).is_integer() \
        else [frames_between(frames, abrupt)]


CSS_NUMBER_RE = re.compile(r"[+]?(?:\d+(?:\.\d+)?|\.\d+)(?:e[+-]?\d+)?%?", re.IGNORECASE)
VISIBLE_DISPLAY_VALUES = {
    "inline", "block", "inline-block", "flex", "inline-flex", "grid", "inline-grid",
    "flow-root", "list-item", "table", "inline-table", "run-in",
}


def important_properties_of(css: str) -> set:
    """Properties an `!important` declaration in `css` sets; animations cannot override them."""
    return {prop for prop, _value, important in css_declarations(css) if important}


def important_visibility_locks(css: str) -> set:
    """Visibility properties an `!important` declaration in `css` provably keeps visible.

    An animation cannot override an important declaration, so these never take
    a keyframe value. Only a literal the browser accepts counts: a `var()`, a
    `calc()` or an invalid value may resolve to hidden or be dropped, so it
    excuses nothing.
    """
    return {prop for prop, value, important in css_declarations(css)
            if important and keeps_visible(prop, value)}


def keeps_visible(prop: str, value: str) -> bool:
    value = value.strip().lower()
    if prop == "opacity":
        return bool(CSS_NUMBER_RE.fullmatch(value)) and float(value.rstrip("%")) > 0
    if prop == "visibility":
        return value == "visible"
    return prop == "display" and value in VISIBLE_DISPLAY_VALUES


def important_visibility_props(css: str) -> set:
    """Visibility properties any `!important` declaration in `css` sets, whatever its value."""
    return important_properties_of(css) & {"opacity", "visibility", "display"}


def important_visibility_doubts(css: str) -> set:
    """Visibility properties some `!important` declaration in `css` sets to a value
    that may hide the element or that a browser drops, so it may win over a lock."""
    return {prop for prop, value, important in css_declarations(css)
            if important and prop in ("opacity", "visibility", "display")
            and not keeps_visible(prop, value)}


def declares_hidden_animation(css: str, keyframes: dict, locked: frozenset = frozenset()) -> bool:
    """Whether cascaded declarations retain a hidden terminal keyframe value.

    `locked`: properties an important declaration fixes on the element. A CSS
    animation cannot override those, so their keyframe values never apply.
    """
    state = {prop: [default] for prop, default in ANIMATION_DEFAULTS.items()}
    important_properties = set()

    def remember(prop, values, important):
        if important or prop not in important_properties:
            state[prop] = values
        if important:
            important_properties.add(prop)

    abrupt = False
    for prop, value, important in css_declarations(css):
        prop = prop.removeprefix("-webkit-")
        if prop.startswith("animation"):
            abrupt = abrupt or bool(ABRUPT_EASING_RE.search(decode_css_escapes(value)))
        if prop == "animation":
            if CSS_CUSTOM_IDENT_RE.fullmatch(value) \
                    and decode_css_escapes(value).lower() in CSS_WIDE_KEYWORDS:
                for longhand in state:
                    remember(longhand, parse_animation_longhand(longhand, value), important)
                continue
            settings = [parse_single_animation(spec) for spec in split_css_commas(value) or [""]]
            if None not in settings:
                for longhand in state:
                    remember(longhand, [setting[longhand] for setting in settings], important)
        elif prop.startswith("animation-") and (longhand := prop.removeprefix("animation-")) in state:
            parsed = parse_animation_longhand(longhand, value)
            if parsed is not None:
                remember(longhand, parsed, important)

    # Per property, every value the animations may leave (True hides). A setting that is
    # not known contributes each value it could give, so a possible hide fails closed.
    retained = {}
    for index, name in enumerate(state["name"]):
        setting = {prop: values[index % len(values)] for prop, values in state.items()}
        named = list(keyframes.values()) if name is UNKNOWN else [keyframes.get(name)]
        outcomes = [{}] if name is UNKNOWN else []
        for frames in named:
            if frames is None:
                continue
            if setting["play-state"] != "running":
                outcomes += frames_paused(frames, setting, abrupt)
            if setting["play-state"] != "paused":
                if setting["fill-mode"] in ("forwards", "both", UNKNOWN):
                    outcomes += frames_after(frames, setting, abrupt)
                if setting["fill-mode"] not in ("forwards", "both"):
                    outcomes.append({})
        for prop in {prop for outcome in outcomes for prop in outcome}:
            values = {outcome[prop] for outcome in outcomes if prop in outcome}
            # Later animations replace the values of properties they always animate.
            if any(prop not in outcome for outcome in outcomes):
                values |= retained.get(prop, set())
            retained[prop] = values
    return any(True in values for prop, values in retained.items() if prop not in locked)


def animation_selector_rules(source: str, keyframes: dict, document=None) -> list:
    """Animation declarations and matching selectors, ordered by specificity."""
    if not keyframes:
        return []
    rules = selector_rules(source, lambda body: ANIMATION_DECL_RE.search(blank_css_comments(body)),
                           document, with_declarations=True)
    return sorted(rules, key=lambda rule: rule[-3])


VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
             "meta", "source", "track", "wbr"}
ANY_TAG_RE = re.compile(
    r"<(?P<close>/?)(?P<tag>[A-Za-z][\w:-]*)\b(?P<attrs>" + TAG_BODY + r"*?)(?P<selfclose>/?)>")


def svg_ancestors(source: str) -> list:
    """(tag, attrs) for the first <svg> and every element open around it."""
    found = re.search(r"<svg\b", source, re.IGNORECASE)
    if found is None:
        return []
    stack = []
    for tag in ANY_TAG_RE.finditer(source, 0, found.start()):
        name = tag.group("tag").lower()
        if tag.group("close"):
            if any(open_name == name for open_name, _attrs in stack):
                while stack.pop()[0] != name:
                    pass
        elif not tag.group("selfclose") and name not in VOID_TAGS:
            stack.append((name, attrs_of(tag.group("attrs"))))
    svg = ANY_TAG_RE.match(source, found.start())
    return stack + [("svg", attrs_of(svg.group("attrs")) if svg else {})]


def compound_kind(compound: str) -> tuple:
    """(type or None, required tokens) for one compound selector."""
    typed = re.match(r"[A-Za-z][\w-]*", compound)
    return (typed.group().lower() if typed else None,
            compound_requirement(compound) or frozenset())


SVG_BREAKOUT_TAGS = {
    "b", "big", "blockquote", "body", "br", "center", "code", "dd", "div", "dl", "dt",
    "em", "embed", "h1", "h2", "h3", "h4", "h5", "h6", "head", "hr", "i", "img", "li",
    "listing", "menu", "meta", "nobr", "ol", "p", "pre", "ruby", "s", "small", "span",
    "strong", "strike", "sub", "sup", "table", "tt", "u", "ul", "var",
}
IMPLIED_HTML_TAGS = {"html", "head", "body", "tbody", "colgroup", "tr", "p", "br"}
IMPLIED_HTML_ANCESTORS = {"html", "body", "tbody", "tr"}


class SelectorDocument(TokenizerComments, HTMLParser):
    """Element positions, parents and preceding element siblings for CSS matching."""

    def __init__(self, source: str):
        super().__init__(convert_charrefs=False)
        self.lines = [0] + [match.end() for match in re.finditer("\n", source)]
        self.nodes = {}
        self.svg_scope = set()
        self.svg_elements = set()
        self.unreliable_svg = False
        self.stack = []
        self.last_child = {}
        self.feed(source)

    def parse_endtag(self, i):
        # HTML treats </ followed by anything but an ASCII letter as a bogus
        # comment. Do not let an older HTMLParser close a real SVG element.
        if self.cdata_elem is None and not HTML_END_TAG_RE.match(self.rawdata, i):
            return self.parse_bogus_comment(i)
        return super().parse_endtag(i)

    def handle_starttag(self, tag, attrs):
        line, column = self.getpos()
        at = self.lines[line - 1] + column
        parent = self.stack[-1] if self.stack else None
        foreign_content = parent in self.svg_scope and self.nodes[parent][0] not in (
            "foreignobject", "desc", "title")
        if foreign_content and (tag in SVG_BREAKOUT_TAGS or (
                tag == "font" and any(name in ("color", "face", "size") for name, _ in attrs))):
            self.unreliable_svg = True
        if tag == "svg":
            self.svg_elements.add(at)
        if not self.unreliable_svg and (tag == "svg" or foreign_content):
            self.svg_scope.add(at)
        first_attrs = {}
        for name, value in attrs:
            first_attrs.setdefault(name, value or "")
        self.nodes[at] = (tag, element_tokens(first_attrs),
            parent, self.last_child.get(parent))
        self.last_child[parent] = at
        if tag not in VOID_TAGS or at in self.svg_scope:
            self.stack.append(at)

    def handle_startendtag(self, tag, attrs):
        depth = len(self.stack)
        self.handle_starttag(tag, attrs)
        if len(self.stack) > depth:
            self.stack.pop()

    def handle_endtag(self, tag):
        if tag in ("br", "p") and self.stack and self.stack[-1] in self.svg_scope:
            self.unreliable_svg = True
        for index in range(len(self.stack) - 1, -1, -1):
            if self.nodes[self.stack[index]][0] == tag:
                del self.stack[index:]
                break


def selector_steps(selector: str) -> list:
    """Selector alternatives as compounds and their top-level combinators."""
    alternatives, compounds, relations, current = [], [], [], []
    brackets = parentheses = 0
    quote = None
    relation = " "
    escaped = False
    for char in selector + ",":
        if not quote and not brackets and not parentheses and char in " \t\n\r\f>+~,":
            if current:
                if compounds:
                    relations.append(relation)
                compounds.append("".join(current))
                current = []
                relation = " "
            if char == ",":
                if compounds:
                    alternatives.append((compounds, relations))
                compounds, relations = [], []
                relation = " "
            elif char in ">+~":
                relation = char
            continue
        current.append(char)
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif quote:
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char == "[":
            brackets += 1
        elif char == "]":
            brackets = max(0, brackets - 1)
        elif not brackets:
            if char == "(":
                parentheses += 1
            elif char == ")":
                parentheses = max(0, parentheses - 1)
    return alternatives


def sibling_kind(compound: str) -> tuple:
    """Keep outer requirements; unsupported pseudo-classes can only widen a match."""
    positive, depth, brackets = [], 0, 0
    quote = None
    pseudo = escaped = False
    for char in compound:
        if escaped:
            if not depth:
                positive.append(char)
            escaped = False
        elif char == "\\":
            escaped = True
            if not depth:
                positive.append(char)
        elif quote:
            if not depth:
                positive.append(char)
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
            if not depth:
                positive.append(char)
        elif char == "[" and not depth:
            pseudo = False
            brackets += 1
            positive.append(char)
        elif char == "]" and not depth:
            brackets = max(0, brackets - 1)
            positive.append(char)
        elif char == "(" and not brackets:
            pseudo = False
            depth += 1
        elif char == ")" and not brackets:
            depth = max(0, depth - 1)
        elif not brackets and not depth and char == ":":
            pseudo = True
        elif not depth:
            if pseudo and (char.isalnum() or char in "_-"):
                continue
            pseudo = False
            positive.append(char)
    positive = "".join(positive)
    positive = re.sub(r"^(?:[\w*-]+)?\|", "", positive)
    return compound_kind(positive)


def sibling_positions(compounds: list, relations: list, document) -> set:
    """Match reliable SVG edges; widen HTML edges that a browser may repair."""
    previous = set()
    missing_element = False
    recorded_kinds = {node[0] for node in document.nodes.values()}
    for index, compound in enumerate(compounds):
        kind, required = sibling_kind(compound)
        matched, reaches = set(), {}
        relation = relations[index - 1] if index else None
        uncertain_previous = missing_element or any(
            at not in document.svg_scope
            or (relation in ("+", "~") and at in document.svg_elements)
            for at in previous)
        for at, (tag, tokens, parent, sibling) in document.nodes.items():
            if relation == " ":
                reaches[at] = parent in previous or reaches.get(parent, False)
            elif relation == "~":
                reaches[at] = sibling in previous or reaches.get(sibling, False)
            else:
                reaches[at] = not index or (parent if relation == ">" else sibling) in previous
            reachable = (reaches[at] or uncertain_previous or at not in document.svg_scope
                         or at in document.svg_elements)
            if reachable and kind in (None, tag) and required <= tokens:
                matched.add(at)
        previous = matched
        missing_element = (kind is not None and not required
                           and (kind not in recorded_kinds or kind in IMPLIED_HTML_TAGS))
    if missing_element and kind in IMPLIED_HTML_ANCESTORS:
        return set(document.nodes)
    return previous


def style_rule_blocks(css: str, with_nesting: bool = False):
    """(prelude, declarations) for each innermost rule. With `with_nesting`, a
    third item says whether the rule sits inside another block (an @media,
    @supports, @container, @layer or nesting rule) whose condition is not read."""
    css = mask_keyframes(css)
    masked = mask_css_tokens(css)
    for rule in re.finditer(r"([^{};]+)\{([^{}]*)\}", masked):
        found = css[rule.start(1):rule.end(1)], css[rule.start(2):rule.end(2)]
        if with_nesting:
            before = masked[:rule.start()]
            found += (before.count("{") > before.count("}"),)
        yield found


def selector_rules(source: str, wanted, document=None, *, with_declarations=False) -> list:
    """(type, subject tokens, ancestors, sibling positions) for accepted rules.

    The subject compound must match the element itself, by type when it
    names one. `ancestors` holds (type, tokens) for every other compound,
    outermost first, and they must match the element's strict ancestors in
    that order. Without siblings, `>` still reads as any ancestor. Sibling
    selectors preserve combinators within SVG, widening relationships in
    HTML where implicit end tags can change the parsed structure.
    """
    rules = []
    if document is None and STYLE_RE.search(source):
        document = SelectorDocument(source)
    for match in STYLE_RE.finditer(source):
        body = style_body(match, document)
        if with_declarations:
            variants = [blank_comments_outside_strings(body)]
        else:
            variants = [blank_css_comments(body)]
        if not with_declarations and ("\\" in body or html.unescape(body) != body):
            variants.append(blank_comments_outside_strings(body))
        media = attrs_of(re.match(r"<style\b(" + TAG_BODY + r"*)>", match.group(0),
                                  re.IGNORECASE).group(1)).get("media", "").strip().lower()
        sheet_type = attrs_of(re.match(r"<style\b(" + TAG_BODY + r"*)>", match.group(0),
                                       re.IGNORECASE).group(1)).get("type", "").strip().lower()
        conditional_sheet = media not in ("", "all") or sheet_type not in ("", "text/css")
        for css in variants:
            for prelude, declarations, nested in style_rule_blocks(css, with_nesting=True):
                if not wanted(declarations):
                    continue
                for compounds, relations in selector_steps(prelude):
                    kinds = [compound_kind(compound) for compound in compounds]
                    if not kinds:
                        continue
                    pseudo = subject_pseudo_element(compounds[-1])
                    if pseudo and not with_declarations:
                        # A pseudo-element rule never styles the element itself.
                        continue
                    extra = ()
                    if with_declarations:
                        # Priority from the original selector: compound_requirement() drops
                        # :not(...), which still counts toward CSS priority. `exact`: the
                        # match is certain, so the rule may excuse a hide; `pseudo`: the
                        # rule styles a pseudo-element, never the mark itself; `floating`:
                        # its precedence is not known (a layer, a condition, or nesting
                        # past what selector_priority() counts); `checks`: case-exact
                        # id and value requirements of the subject.
                        selector = " ".join(compounds)
                        exact = (not nested and not conditional_sheet
                                 and selector_is_exact(compounds, relations))
                        floating = nested or selector_nesting(selector) > SELECTOR_NESTING_LIMIT
                        extra = (selector_priority(selector), declarations,
                                 (exact, pseudo, floating, subject_case_checks(compounds[-1])))
                    if any(relation in ("+", "~") for relation in relations):
                        if document is None:
                            document = SelectorDocument(source)
                        positions = sibling_positions(compounds, relations, document)
                        last_sibling = max(index for index, relation in enumerate(relations)
                                           if relation in ("+", "~"))
                        suffix = [sibling_kind(compound)
                                  for compound in compounds[last_sibling + 1:-1]]
                        rules.append(sibling_kind(compounds[-1])
                                     + (suffix, (positions, document.nodes)) + extra)
                        continue
                    ancestors = [
                        kind for kind in kinds[:-1] if kind != (None, frozenset())]
                    rules.append(kinds[-1] + (ancestors, None) + extra)
    return rules


def css_matches(tag: str, tokens: set, chain: list, rules: list, at=None) -> bool:
    """Does a rule select this element? `chain`: (tag, tokens) of its strict ancestors, outermost first."""
    for kind, subject, ancestors, positions in rules:
        if rule_selects(kind, subject, ancestors, positions, tag, tokens,
                        chain, at):
            return True
    return False


LABEL_TAG_RE = re.compile(
    r"<(?P<close>/?)(?P<tag>tspan|a|switch|g)\b(?P<attrs>" + TAG_BODY + r"*?)(?P<selfclose>/?)>",
    re.IGNORECASE,
)


def tspan_chains(body: str, chain: list, body_at: int) -> list:
    """(attrs, tokens, strict ancestors, position) for every <tspan> in a label."""
    found, stack = [], []
    for tag in LABEL_TAG_RE.finditer(body):
        kind = tag.group("tag").lower()
        if tag.group("close"):
            for index in range(len(stack) - 1, -1, -1):
                if stack[index][0] == kind:
                    del stack[index:]
                    break
            continue
        s_attrs = attrs_of(tag.group("attrs"))
        tokens = element_tokens(s_attrs)
        if kind == "tspan":
            found.append((s_attrs, tokens, chain + stack, body_at + tag.start()))
        if not tag.group("selfclose"):
            stack.append((kind, tokens))
    return found


def positioned_tspan(body: str) -> bool:
    for match in TSPAN_RE.finditer(body):
        attrs = attrs_of(match.group("attrs"))
        if any(key in attrs for key in ("x", "y", "dx", "dy")):
            return True
    return False


def font_stylesheet(href: str) -> bool:
    return href.startswith("https://fonts.googleapis.com/")


def nonrendering_spans(source: str) -> list:
    events = [(m.start(), 0, m.group("tag").lower())
              for m in NONRENDER_OPEN_RE.finditer(source)
              if not m.group("selfclose")]
    events += [(m.start(), 1, m.group("tag").lower())
               for m in NONRENDER_CLOSE_RE.finditer(source)]
    events.sort(key=lambda event: (event[0], event[1]))
    stack, spans = [], []
    for position, kind, tag in events:
        if kind == 0:
            stack.append((tag, position))
        elif stack and stack[-1][0] == tag:
            spans.append((stack.pop()[1], position))
        elif stack:
            stack.pop()
    return spans


def axis_left(items: list, source: str) -> float:
    lefts = []
    for item in items:
        lefts.extend((item.box_x, item.wlo_x))
    for match in TEXT_RE.finditer(source):
        attrs = attrs_of(match.group("attrs"))
        if attrs.get("data-tick", "").strip().casefold() != "x":
            continue
        tick_x = number(attrs.get("x"))
        if tick_x is not None:
            lefts.append(tick_x)
    return min(lefts) if lefts else 0.0


def view_x_span(source: str) -> tuple:
    match = re.search(r"<svg\b(?P<attrs>[^>]*)>", source, re.IGNORECASE)
    raw = "0 0 1000 500"
    if match is not None:
        raw = attrs_of(match.group("attrs")).get("viewbox", raw)
    parts = [number(part) for part in raw.replace(",", " ").split()[:4]]
    if len(parts) == 4 and all(part is not None for part in parts) and parts[2] > 0:
        return parts[0], parts[0] + parts[2]
    return 0.0, 1000.0


def parse_series(source: str, findings: list, name: str) -> list:
    document = SelectorDocument(source)
    accent_vars = accent_properties(source, document)
    cc_vars = currentcolor_properties(source, document)
    paper = figure_paper(source)
    hidden = nonrendering_spans(source)
    series = []
    groups = groups_of(source)
    containers = svg_containers_of(source)
    paint_rules = selector_paints(source, document)
    # fail closed: no cascade, so a later rule that restores visibility does not clear a hide
    hide_rules = selector_rules(source, lambda css: declares_hidden(css, ("opacity",)), document)
    keyframes = keyframe_visibility(source, document)
    animation_rules = animation_selector_rules(source, keyframes, document)
    important_rules = selector_rules(
        source, lambda css: bool(important_visibility_props(blank_css_comments(css))),
        document, with_declarations=True) if keyframes else []

    def hides_mark(tag, attrs, chain, at=None):
        tokens = element_tokens(attrs)
        if hides(attrs, ("opacity",)) or css_matches(tag, tokens, chain, hide_rules, at):
            return True
        if not keyframes:
            return False
        # A pseudo-element rule never styles the mark. A rule the matcher only
        # approximates may or may not apply, so try the cascade with and without it.
        def certain(meta):
            exact, pseudo, _floating, checks = meta
            return exact and not pseudo and all(attrs.get(name) == value for name, value in checks)

        matching = [(css, meta) for kind, subject, ancestors, positions, _, css, meta
                    in animation_rules
                    if not meta[1]
                    and rule_selects(kind, subject, ancestors, positions, tag, tokens, chain, at)]
        # Important opacity, visibility or display that provably keeps the mark visible,
        # from the inline style or a rule certain to apply, outlasts an animation (CSS
        # animations cannot override important declarations). Any other important
        # declaration of the property that may apply could win instead, so it cancels the lock.
        inline = attrs.get("style", "")
        locked = important_visibility_locks(inline)
        doubtful = important_visibility_doubts(inline)
        for kind, subject, ancestors, positions, _, css, meta in important_rules:
            if meta[1] or not rule_selects(kind, subject, ancestors, positions, tag, tokens,
                                           chain, at):
                continue
            keeps = important_visibility_locks(css)
            if certain(meta):
                locked |= keeps
            doubtful |= important_visibility_doubts(css)
        locked = frozenset(locked - doubtful)
        optional = [index for index, (_css, meta) in enumerate(matching) if not certain(meta)]
        if len(optional) > 10:
            # Too many uncertain rules to try each combination: fail closed.
            return True
        for mask in range(1 << len(optional)):
            skipped = {index for bit, index in enumerate(optional) if mask >> bit & 1}
            kept = [(css, meta) for index, (css, meta) in enumerate(matching)
                    if index not in skipped]
            orders = [kept]
            if any(meta[2] for _css, meta in kept):
                # A rule whose precedence is unknown may also outrank every other one.
                orders.append([rule for rule in kept if not rule[1][2]]
                              + [rule for rule in kept if rule[1][2]])
            for order in orders:
                declarations = [css for css, _meta in order] + [inline]
                if declares_hidden_animation(";".join(declarations), keyframes, locked):
                    return True
        return False

    label_hide_rules = selector_rules(
        source, lambda css: declares_hidden(css, ("opacity", "fill-opacity")), document)
    accent_rules = selector_rules(source, lambda css: any(
        is_accent(value, accent_vars) for value in declared_paints(css)), document)
    accent_color_rules = selector_rules(source, lambda css: any(
        is_accent(value, accent_vars) for value in declared_colors(css)), document)
    cc_rules = selector_rules(source, lambda css: any(
        is_currentcolor(value, cc_vars) for value in declared_paints(css)), document)
    page = svg_ancestors(source)
    outer = [(tag, element_tokens(attrs)) for tag, attrs in page]
    page_positions = []
    svg_at = next((at for at, node in document.nodes.items() if node[0] == "svg"), None)
    while svg_at is not None:
        page_positions.append(svg_at)
        svg_at = document.nodes[svg_at][2]
    page_positions.reverse()
    if len(page_positions) != len(page):
        page_positions = [None] * len(page)
    # HTML always implies <html> and <body> around <svg> when omitted, so
    # rules like `body { color: #bf4520 }` reach the figure even in fragments.
    explicit_page_tags = {tag for tag, _attrs in page}
    implied = []
    if page and "html" not in explicit_page_tags:
        implied.append(("html", {}))
    if page and "body" not in explicit_page_tags:
        implied.append(("body", {}))
    if implied:
        insert_at = 1 if page and page[0][0] == "html" else 0
        page = page[:insert_at] + implied + page[insert_at:]
        outer = outer[:insert_at] + [(tag, set()) for tag, _attrs in implied] + outer[insert_at:]
        page_positions = (page_positions[:insert_at] + [None] * len(implied)
                          + page_positions[insert_at:])
    # Hiding or painting the <svg> or a page element around it reaches every
    # series. Only whole-element opacity counts: a box with fill-opacity 0
    # still draws its stroke.
    page_hidden = any(hides_mark(tag, attrs, outer[:index], page_positions[index])
                      for index, (tag, attrs) in enumerate(page))
    page_accent = any(wears_accent(tag, attrs, outer[:index], accent_vars, accent_rules,
                                  page_positions[index])
                      for index, (tag, attrs) in enumerate(page))
    page_accent_color = any(
        wears_accent_color(tag, attrs, outer[:index], accent_vars, accent_color_rules,
                           page_positions[index])
        for index, (tag, attrs) in enumerate(page))
    page_cc = any(
        wears_currentcolor(tag, attrs, outer[:index], cc_vars, cc_rules,
                           page_positions[index])
        for index, (tag, attrs) in enumerate(page))
    # Each SVG container's (<g>, <a>, <switch>) strict ancestors, outermost
    # first, and whether it or one of them wears the accent (or inherits
    # accent `color` / `currentColor` paint), which every series inside inherits.
    around, accented, accent_colored, currentcolored, stack = {}, {}, {}, {}, []
    for ctag, cstart, cattrs_raw, _cbody_at, cbody_end in containers:
        while stack and stack[-1][0] <= cstart:
            stack.pop()
        cattrs = attrs_of(cattrs_raw)
        around[cstart] = outer + [entry for _end, entry, *_flags in stack]
        accented[cstart] = (stack[-1][2] if stack else page_accent) or wears_accent(
            ctag, cattrs, around[cstart], accent_vars, accent_rules, cstart)
        accent_colored[cstart] = (
            stack[-1][3] if stack else page_accent_color
        ) or wears_accent_color(
            ctag, cattrs, around[cstart], accent_vars, accent_color_rules, cstart)
        currentcolored[cstart] = (
            stack[-1][4] if stack else page_cc
        ) or wears_currentcolor(
            ctag, cattrs, around[cstart], cc_vars, cc_rules, cstart)
        stack.append((cbody_end,
                      (ctag, element_tokens(cattrs)),
                      accented[cstart],
                      accent_colored[cstart],
                      currentcolored[cstart]))
    # Groups that stop everything inside them drawing.
    # Every supported container (<g>, <a>, <switch>), not only groups: an animated <a> hides its marks too.
    hiding = [(cbody_at, cbody_end)
              for ctag, cstart, cattrs_raw, cbody_at, cbody_end in containers
              if hides_mark(ctag, attrs_of(cattrs_raw), around[cstart], cstart)]
    # A label is drawn by its fill, so fill-opacity 0 on it or anything
    # around it hides it too, though a box with fill-opacity 0 still draws.
    text_opacities = ("opacity", "fill-opacity")
    page_hides_labels = any(hides(attrs, text_opacities)
                            or css_matches(tag, outer[index][1], outer[:index], label_hide_rules,
                                           page_positions[index])
                            for index, (tag, attrs) in enumerate(page))
    # Every supported container again, and the containers that hide marks
    # (`hiding`, animations included) take their labels with them too.
    label_hiding = hiding + [
        (cbody_at, cbody_end)
        for ctag, cstart, cattrs_raw, cbody_at, cbody_end in containers
        if hides(attrs_of(cattrs_raw), text_opacities)
        or css_matches(ctag, element_tokens(attrs_of(cattrs_raw)),
                       around[cstart], label_hide_rules, cstart)]
    # `outer` ends with the root <svg> itself, so the root's strict ancestors are outer[:-1];
    # a nested <svg> sits inside the root, so its chain keeps the root.
    svgs = [("svg", attrs_of(m.group("attrs")), m.start(), outer if index else outer[:-1])
            for index, m in enumerate(m for m in GROUP_OPEN_RE.finditer(source)
                                      if m.group(0)[:4].lower() == "<svg")]
    for match in groups:
        raw = match.group("attrs")
        if not DECLARES_Q1_RE.search(raw):
            continue
        attrs = attrs_of(raw)
        where = "%s:%d" % (name, line_of(source, match.start()))
        keys = ("data-name", "data-q1", "data-q2", "data-q3", "data-wlo",
                "data-whi")
        missing = [key for key in keys if key not in attrs]
        if missing:
            findings.append(
                "%s: a box-plot series is missing %s — each series declares "
                "its name and the five-number summary"
                % (where, ", ".join(missing))
            )
            continue
        parsed = {
            "q1": number(attrs["data-q1"]),
            "q2": number(attrs["data-q2"]),
            "q3": number(attrs["data-q3"]),
            "wlo": number(attrs["data-wlo"]),
            "whi": number(attrs["data-whi"]),
        }
        if any(value is None for value in parsed.values()):
            findings.append(
                "%s: series %r has a five-number value that is not a finite "
                "number — cannot verify its geometry"
                % (where, attrs["data-name"])
            )
            continue
        body = match.group("body")
        body_at = match.body_at()
        box, _ = first_rect(body, "box")
        median_lines = lines_with_role(body, "median")
        whisker_lines = lines_with_role(body, "whisker-lo")
        whisker_hi_lines = lines_with_role(body, "whisker-hi")
        if box is None or not median_lines or not whisker_lines \
                or not whisker_hi_lines:
            findings.append(
                "%s: series %r is missing a stroked data-role=box rect, a "
                "data-role=median line, or a whisker-lo/whisker-hi pair"
                % (where, attrs["data-name"])
            )
            continue
        # A mark that paints nothing still passes the geometry below: it is a
        # five-number summary no reader sees.
        for mark in OPEN_TAG_RE.finditer(body):
            mattrs = attrs_of(mark.group("attrs"))
            role = mattrs.get("data-role", "").strip().lower()
            tag = mark.group("tag").lower()
            if role not in MARK_ROLES or tag not in PAINTED_MARKS:
                continue
            if bound_mark_draws(tag, mattrs):
                continue
            findings.append(
                "%s:%d: series %r has a data-role=%s %s that paints nothing "
                "— a colour of none, or a zero stroke-width, stroke-opacity "
                "or fill-opacity, so the checker reads a summary in a mark "
                "that is never drawn"
                % (name, line_of(source, body_at + mark.start()),
                   attrs["data-name"], role, tag)
            )
        boxes = [m for m in RECT_RE.finditer(body)
                 if attrs_of(m.group("attrs")).get("data-role") == "box"]
        for role, count in (("box", len(boxes)),
                            ("whisker-lo", len(whisker_lines)),
                            ("whisker-hi", len(whisker_hi_lines))):
            if count > 1:
                findings.append(
                    "%s: series %r draws %d data-role=%s marks; a series has "
                    "exactly one, and an extra mark shows a value the checker "
                    "never reads" % (where, attrs["data-name"], count, role)
                )
        drawn = True
        body_end = body_at + len(body)
        series_chain = around[match.start()] + [("g", element_tokens(attrs))]
        inner = [(cbody_at, cbody_end,
                  (ctag, element_tokens(attrs_of(cattrs_raw))),
                  cstart)
                 for ctag, cstart, cattrs_raw, cbody_at, cbody_end in containers
                 if body_at <= cstart < body_end]

        def chain_at(offset: int) -> list:
            """Strict ancestors of the element starting at `offset`, outermost first."""
            return series_chain + [entry for start, end, entry, _gstart in inner
                                   if start <= offset < end]

        def mark_wears_accent(mark) -> bool:
            tag = mark.group("tag").lower()
            mattrs = attrs_of(mark.group("attrs"))
            at = body_at + mark.start()
            chain = chain_at(at)
            if wears_accent(tag, mattrs, chain, accent_vars, accent_rules, at):
                return True
            has_accent_color = (
                accent_colored[match.start()]
                or any(accent_colored[gstart] for start, end, _entry, gstart in inner
                       if start <= at < end)
                or wears_accent_color(tag, mattrs, chain, accent_vars, accent_color_rules, at)
            )
            if not has_accent_color:
                return False
            return (
                currentcolored[match.start()]
                or any(currentcolored[gstart] for start, end, _entry, gstart in inner
                       if start <= at < end)
                or wears_currentcolor(tag, mattrs, chain, cc_vars, cc_rules, at)
            )

        for mark in OPEN_TAG_RE.finditer(body):
            mattrs = attrs_of(mark.group("attrs"))
            if not ({"data-role", "data-outlier", "data-name"} & set(mattrs)):
                continue
            # check_structure reports a series whose own group is hidden.
            if inside_span(body_at + mark.start(), hidden) \
                    and not inside_span(match.start(), hidden):
                findings.append(
                    "%s:%d: series %r has a bound <%s> inside a non-rendering "
                    "container, so the checker reads a mark that is never drawn"
                    % (name, line_of(source, body_at + mark.start()),
                       attrs["data-name"], mark.group("tag").lower())
                )
            # The series group's own span is in `hiding` when it hides itself.
            at = body_at + mark.start()
            if drawn and {"data-role", "data-outlier"} & set(mattrs) and (
                    page_hidden or inside_span(at, hiding)
                    or hides_mark(mark.group("tag").lower(), mattrs, chain_at(at), at)):
                drawn = False
                findings.append(
                    "%s:%d: series %r has a bound <%s> hidden by display, "
                    "visibility or opacity (an attribute, inline style or "
                    "<style> rule) on the mark or an element around it, so the "
                    "checker reads a mark that is never drawn"
                    % (name, line_of(source, body_at + mark.start()),
                       attrs["data-name"], mark.group("tag").lower())
                )
        whisker_lo, whisker_hi = whisker_lines[0], whisker_hi_lines[0]
        medians = []
        bad_coord = False
        for median_line in median_lines:
            med_nums = [number(median_line.get(key)) for key in ("x1", "y1", "x2", "y2")]
            if any(value is None for value in med_nums):
                bad_coord = True
                break
            medians.append(tuple(med_nums))
        box_nums = [number(box.get(key)) for key in ("x", "y", "width", "height")]
        lo_nums = [number(whisker_lo.get(key)) for key in ("x1", "y1", "x2", "y2")]
        hi_nums = [number(whisker_hi.get(key)) for key in ("x1", "y1", "x2", "y2")]
        if bad_coord or any(value is None for value in box_nums + lo_nums + hi_nums):
            findings.append(
                "%s: series %r has a coordinate that is not a finite number"
                % (where, attrs["data-name"])
            )
            continue
        caps = []
        for cap in lines_with_role(body, "cap"):
            cap_xs = [number(cap.get(key)) for key in ("x1", "y1", "x2", "y2")]
            if any(value is None for value in cap_xs):
                findings.append(
                    "%s: series %r has a cap coordinate that is not a finite "
                    "number" % (where, attrs["data-name"])
                )
                continue
            caps.append(tuple(cap_xs))
        cy = box_nums[1] + box_nums[3] / 2.0
        # Paint inherits, so the series <g> itself, any group or page element
        # around it and any nested group count, and so does any shape the
        # series draws, not only the rect/line/circle marks bound above.
        accent = accented[match.start()] or any(
            mark_wears_accent(mark)
            for mark in OPEN_TAG_RE.finditer(body)
            if mark.group("tag").lower() not in NON_MARK_TAGS
        )
        outliers = []
        unbound = []
        for circle in CIRCLE_RE.finditer(body):
            cattrs = attrs_of(circle.group("attrs"))
            if "data-outlier" not in cattrs:
                unbound.append((cattrs, body_at + circle.start()))
                continue
            if "data-x" not in cattrs:
                findings.append(
                    "%s: an outlier on %r declares data-outlier but no "
                    "data-x — a visible mark with no bound value is never "
                    "checked" % (where, attrs["data-name"])
                )
                continue
            cx = number(cattrs.get("cx"))
            ccy = number(cattrs.get("cy"))
            value = number(cattrs.get("data-x"))
            if None in (cx, ccy, value):
                findings.append(
                    "%s: an outlier on %r has a value or coordinate that is "
                    "not a finite number"
                    % (where, attrs["data-name"])
                )
                continue
            radius = number(cattrs.get("r"))
            if radius is None or radius <= 0:
                findings.append(
                    "%s: an outlier on %r has no positive radius — a dot "
                    "with r missing or 0 is never drawn"
                    % (where, attrs["data-name"])
                )
                continue
            outliers.append((value, cx, ccy))
        # Paint inherits: a mask that states no stroke of its own takes the
        # stroke of the nearest ancestor that sets one (the <svg> itself, a
        # wrapper, the series group, a group inside it), so an inner
        # stroke="none" overrides an outer stroke. Only the circle's own
        # ancestors count: a sibling group's stroke never reaches it. A rule
        # counts on the element its subject selects — the mask itself, or one
        # of its ancestors — so `.outer{stroke:...}` paints the group and
        # inherits, `.hot circle` paints the mask, and `.hot rect` paints
        # neither.
        for cattrs, at in unbound:
            chain = chain_at(at)
            tokens = element_tokens(cattrs)
            holders = sorted(
                svgs + [
                    ("g", attrs_of(g.group("attrs")), g.start(),
                     around[g.start()])
                    for g in groups
                    if g.body_at() <= at < g.body_at() + len(g.group("body"))
                ],
                key=lambda holder: holder[2])
            rule_values = element_rule_paints("circle", tokens, chain, paint_rules, at)
            painted = {value.strip().lower() for value in element_paints(cattrs)}
            painted |= {value for _property, value in rule_values}
            # Paint inherits: the nearest ancestor that states a stroke wins,
            # and an inner stroke="none" overrides an outer stroke. A rule that
            # selects the circle counts as its own paint above, and only the
            # circle's own ancestors count — a sibling group's stroke never
            # reaches it.
            if not ({value.strip().lower() for value in stroke_paints(cattrs)}
                    or any(property == "stroke" for property, _value in rule_values)):
                inherited = set()
                for tag, hattrs, holder_at, holder_chain in holders:
                    stated = {value.strip().lower() for value in stroke_paints(hattrs)}
                    stated |= {value for property, value in
                               element_rule_paints(tag, element_tokens(hattrs),
                                                   holder_chain, paint_rules, holder_at)
                               if property == "stroke"}
                    if stated:
                        inherited = stated
                painted |= inherited
            cx = number(cattrs.get("cx"))
            ccy = number(cattrs.get("cy"))
            fill = cattrs.get("fill", "").strip().lower()
            rule_fills = {value for property, value in rule_values if property == "fill"}
            if not fill and len(rule_fills) == 1:
                fill = next(iter(rule_fills))
            colocated = (
                cx is not None and ccy is not None
                and any(abs(cx - ox) <= 0.5 and abs(ccy - oy) <= 0.5
                        for _value, ox, oy in outliers)
            )
            if not (colocated and paper is not None and fill == paper
                    and painted <= {paper, "none"}):
                findings.append(
                    "%s: series %r has an unbound circle — a circle without "
                    "data-outlier must be a paper mask on a bound outlier"
                    % (where, attrs["data-name"])
                )
        labels = []
        for text in TEXT_RE.finditer(body):
            tattrs = attrs_of(text.group("attrs"))
            if "data-name" not in tattrs:
                continue
            labels.append((tattrs["data-name"], plain(text.group("body")),
                           number(tattrs.get("x")), number(tattrs.get("y"))))
            if "dx" in tattrs or "dy" in tattrs:
                findings.append(
                    "%s: series %r bound label carries dx/dy — a shift the "
                    "checked x/y attributes never state"
                    % (where, attrs["data-name"])
                )
            if positioned_tspan(text.group("body")):
                findings.append(
                    "%s: series %r bound label has a positioned <tspan> — "
                    "the visible name is not where x/y say it is"
                    % (where, attrs["data-name"])
                )
            at = body_at + text.start()
            text_chain = chain_at(at) + [("text", element_tokens(tattrs))]
            tspans = tspan_chains(text.group("body"), text_chain,
                                  body_at + text.start("body"))
            # A series already reported never drawn takes its label with it.
            if hides(tattrs) or any(
                    hides(s_attrs) for s_attrs, _tokens, _ancestors, _position in tspans) or (
                    drawn and (
                        page_hides_labels or inside_span(at, label_hiding)
                        # A hiding container inside the label (an animated <a> around its
                        # text) or an animation on the label or its tspans hides it too.
                        or any(body_at + text.start("body") <= span_start
                               < body_at + text.end("body")
                               for span_start, _span_end in label_hiding)
                        or hides_mark("text", tattrs, chain_at(at), at)
                        or any(hides_mark("tspan", s_attrs, ancestors, position)
                               for s_attrs, _tokens, ancestors, position in tspans)
                        or css_matches("text", element_tokens(tattrs), chain_at(at),
                                       label_hide_rules, at)
                        or any(css_matches("tspan", tokens, ancestors, label_hide_rules, position)
                               for _s_attrs, tokens, ancestors, position in tspans))):
                findings.append(
                    "%s: series %r hides its bound label — the name the "
                    "checker reads is not the name a reader sees"
                    % (where, attrs["data-name"])
                )
        med_nums = medians[0]
        series.append(Series(
            name=attrs["data-name"],
            q1=parsed["q1"], q2=parsed["q2"], q3=parsed["q3"],
            wlo=parsed["wlo"], whi=parsed["whi"],
            cy=cy,
            box_x=box_nums[0], box_w=box_nums[2],
            box_y=box_nums[1], box_h=box_nums[3],
            median_x=med_nums[0], median_x2=med_nums[2],
            median_y=(med_nums[1], med_nums[3]),
            wlo_x=min(lo_nums[0], lo_nums[2]),
            wlo_inner=max(lo_nums[0], lo_nums[2]),
            whi_x=max(hi_nums[0], hi_nums[2]),
            whi_inner=min(hi_nums[0], hi_nums[2]),
            whisker_y=(lo_nums[1], lo_nums[3], hi_nums[1], hi_nums[3]),
            accent=accent,
            offset=match.start(),
            outliers=outliers,
            labels=labels,
            body_at=body_at,
            body_end=body_at + len(body),
            medians=medians,
            caps=caps,
        ))
    return series


def check_scale(items: list, findings: list, source: str, name: str):
    points = []
    for item in items:
        points.extend([
            (item.q1, item.box_x),
            (item.q3, item.box_x + item.box_w),
            (item.q2, item.median_x),
            (item.wlo, item.wlo_x),
            (item.whi, item.whi_x),
        ])
        for value, cx, _cy in item.outliers:
            points.append((value, cx))
    distinct = {(v, x) for v, x in points}
    if len({v for v, _x in distinct}) < 2:
        findings.append(
            "%s: every declared value is the same — a box plot needs a "
            "finite nonzero value axis" % name
        )
        return None
    slope, intercept = fit(list(distinct))
    if slope is None or abs(slope) < 1e-9:
        findings.append(
            "%s: the value axis is not a finite nonzero linear scale"
            % name
        )
        return None
    # Leave-one-out: dropping any one point must still recover this slope
    # within 5%, so one dishonest mark cannot set the line it is judged on.
    if len(distinct) >= 3:
        for skip in distinct:
            rest = [point for point in distinct if point != skip]
            other_slope, _ = fit(rest)
            if other_slope is None:
                continue
            if abs(other_slope - slope) > 0.05 * abs(slope):
                findings.append(
                    "%s: the shared value scale is unstable — leaving out "
                    "value %g moves the slope from %g to %g. One mark is "
                    "setting the line it is measured against"
                    % (name, skip[0], slope, other_slope)
                )
                break

    def at(value: float) -> float:
        return slope * value + intercept

    for item in items:
        where = "%s:%d" % (name, source.count("\n", 0, item.offset) + 1)
        median_drawn = max((item.median_x, item.median_x2),
                           key=lambda drawn: abs(drawn - at(item.q2)))
        checks = [
            ("q1", item.q1, item.box_x, "the box's left edge"),
            ("q3", item.q3, item.box_x + item.box_w, "the box's right edge"),
            ("q2", item.q2, median_drawn, "the median line"),
            ("wlo", item.wlo, item.wlo_x, "the low whisker"),
            ("q1", item.q1, item.wlo_inner, "the low whisker's box end"),
            ("whi", item.whi, item.whi_x, "the high whisker"),
            ("q3", item.q3, item.whi_inner, "the high whisker's box end"),
        ]
        for label, value, drawn, role in checks:
            expected = at(value)
            if abs(drawn - expected) > RESIDUAL_TOLERANCE:
                findings.append(
                    "%s: series %r %s is drawn at x=%g, but its declared "
                    "%s=%g sits at x=%g on the shared scale — move the "
                    "geometry, never the number"
                    % (where, item.name, role, drawn, label, value, expected)
                )
        for x1, _y1, x2, _y2 in item.medians[1:]:
            expected = at(item.q2)
            for drawn in (x1, x2):
                if abs(drawn - expected) > RESIDUAL_TOLERANCE:
                    findings.append(
                        "%s: series %r the median line is drawn at x=%g, but "
                        "its declared q2=%g sits at x=%g on the shared scale "
                        "— move the geometry, never the number"
                        % (where, item.name, drawn, item.q2, expected)
                    )
                    break
        if abs(item.box_w - abs(at(item.q3) - at(item.q1))) > RESIDUAL_TOLERANCE:
            findings.append(
                "%s: series %r box width is %g, but q3−q1 spans %gpx on the "
                "shared scale — width encodes the IQR"
                % (where, item.name, item.box_w,
                   abs(at(item.q3) - at(item.q1)))
            )
        iqr = item.q3 - item.q1
        fence_lo, fence_hi = item.q1 - TUKEY_K * iqr, item.q3 + TUKEY_K * iqr
        for value, cx, ccy in item.outliers:
            expected = at(value)
            if abs(cx - expected) > RESIDUAL_TOLERANCE:
                findings.append(
                    "%s: series %r outlier %g is drawn at x=%g, but the "
                    "shared scale puts it at x=%g"
                    % (where, item.name, value, cx, expected)
                )
            if abs(ccy - item.cy) > SAME_ROW_TOLERANCE:
                findings.append(
                    "%s: series %r outlier %g sits at y=%g, off the series "
                    "row y=%g — the category axis is a label rail"
                    % (where, item.name, value, ccy, item.cy)
                )
            if item.wlo - VALUE_TOLERANCE <= value <= item.whi + VALUE_TOLERANCE:
                findings.append(
                    "%s: series %r outlier %g sits inside the whiskers "
                    "[%g, %g] — an outlier is strictly outside the fence"
                    % (where, item.name, value, item.wlo, item.whi)
                )
            elif fence_lo - VALUE_TOLERANCE <= value <= fence_hi + VALUE_TOLERANCE:
                findings.append(
                    "%s: series %r outlier %g sits inside the Tukey fences "
                    "[%g, %g] (q1 − 1.5·IQR, q3 + 1.5·IQR) — it is an inlier, "
                    "and the whisker should reach it"
                    % (where, item.name, value, fence_lo, fence_hi)
                )
    return (slope, intercept, at)


def check_focal(items: list, findings: list, name: str) -> None:
    accents = [item for item in items if item.accent]
    if len(accents) > 1:
        findings.append(
            "%s: %d series wear the accent (a box, underlay, median, "
            "whisker, cap or outlier) — a box plot has at most "
            "one focal series" % (name, len(accents))
        )


def check_shapes(items: list, findings: list, source: str, name: str) -> None:
    """The perpendicular half of the geometry: the scale test reads only x."""
    for item in items:
        where = "%s:%d" % (name, line_of(source, item.offset))
        top, bottom = item.box_y, item.box_y + item.box_h
        for _x1, y1, _x2, y2 in item.medians:
            if abs(min(y1, y2) - top) > SAME_ROW_TOLERANCE \
                    or abs(max(y1, y2) - bottom) > SAME_ROW_TOLERANCE:
                findings.append(
                    "%s: series %r median runs y=%g..%g, but the box spans "
                    "y=%g..%g — the median crosses the box from edge to edge"
                    % (where, item.name, min(y1, y2), max(y1, y2), top, bottom)
                )
        ends = (item.wlo_x, item.whi_x)
        for x1, y1, x2, y2 in item.caps:
            if not any(abs(x1 - end) <= RESIDUAL_TOLERANCE
                       and abs(x2 - end) <= RESIDUAL_TOLERANCE for end in ends):
                findings.append(
                    "%s: series %r cap is drawn at x=%g, but the whiskers "
                    "end at x=%g and x=%g — a cap marks a whisker's end"
                    % (where, item.name, x1, item.wlo_x, item.whi_x)
                )
            low, high = min(y1, y2), max(y1, y2)
            if not (low - SAME_ROW_TOLERANCE <= item.cy <= high + SAME_ROW_TOLERANCE
                    and low >= top - SAME_ROW_TOLERANCE
                    and high <= bottom + SAME_ROW_TOLERANCE):
                findings.append(
                    "%s: series %r cap runs y=%g..%g, off the whisker at "
                    "y=%g inside the box's rows y=%g..%g — a cap crosses its "
                    "whisker end" % (where, item.name, low, high, item.cy,
                                     top, bottom)
                )
        if any(abs(y - item.cy) > SAME_ROW_TOLERANCE for y in item.whisker_y):
            findings.append(
                "%s: series %r has a whisker endpoint off the row centre "
                "y=%g — whiskers are horizontal through the middle of the box"
                % (where, item.name, item.cy)
            )
        iqr = item.q3 - item.q1
        fence_lo, fence_hi = item.q1 - TUKEY_K * iqr, item.q3 + TUKEY_K * iqr
        if item.wlo < fence_lo - VALUE_TOLERANCE or item.whi > fence_hi + VALUE_TOLERANCE:
            findings.append(
                "%s: series %r whiskers [%g, %g] reach past the Tukey fences "
                "[%g, %g] — a value past the fence is an outlier, not the "
                "whisker end" % (where, item.name, item.wlo, item.whi,
                                 fence_lo, fence_hi)
            )


def check_labels(items: list, findings: list, source: str, name: str) -> None:
    left = axis_left(items, source)
    view_lo, view_hi = view_x_span(source)
    xs = [label[2] for item in items if len(item.labels) == 1
          for label in (item.labels[0],) if label[2] is not None]
    rail = median(xs) if xs else None
    for item in items:
        where = "%s:%d" % (name, line_of(source, item.offset))
        if len(item.labels) != 1:
            findings.append(
                "%s: series %r has %d bound category labels (<text data-name>) "
                "— each series names itself with exactly one"
                % (where, item.name, len(item.labels))
            )
            continue
        bound, shown, x, y = item.labels[0]
        if bound.strip() != item.name.strip() or shown != item.name.strip():
            findings.append(
                "%s: series %r is labelled data-name=%r printing %r — the "
                "visible label must name the series it sits beside"
                % (where, item.name, bound, shown)
            )
        if y is None or abs(y - item.cy) > item.box_h / 2.0:
            findings.append(
                "%s: series %r label sits at y=%s, off its row at y=%g"
                % (where, item.name, "?" if y is None else "%g" % y, item.cy)
            )
        off_rail = (
            x is None or x < view_lo - 0.5 or x > view_hi + 0.5
            or x >= left - 0.5
            or (rail is not None and abs(x - rail) > 1.0)
        )
        if off_rail:
            findings.append(
                "%s: series %r label sits at x=%s, off the label rail "
                "(the category gutter left of the value axis at x=%g)"
                % (where, item.name, "?" if x is None else "%g" % x, left)
            )


def check_names(items: list, findings: list, name: str) -> None:
    seen = {}
    for item in items:
        key = item.name.strip()
        if not key:
            findings.append(
                "%s: a series has an empty data-name — identity is a map key"
                % name
            )
            continue
        if key in seen:
            findings.append(
                "%s: two series share data-name=%r — a name that identifies "
                "two marks identifies neither" % (name, key)
            )
        seen[key] = item
    total_outliers = sum(len(item.outliers) for item in items)
    if total_outliers > MAX_OUTLIERS:
        findings.append(
            "%s: %d outliers against a budget of %d — past that the tail is "
            "a list, not a story" % (name, total_outliers, MAX_OUTLIERS)
        )


def check_ticks(scale, source: str, findings: list, name: str) -> None:
    if scale is None:
        return
    _slope, _intercept, at = scale
    ticks = []
    for match in TEXT_RE.finditer(source):
        attrs = attrs_of(match.group("attrs"))
        if "data-tick" not in attrs:
            continue
        axis = attrs.get("data-tick", "").strip().casefold()
        if axis != "x":
            findings.append(
                "%s:%d: a tick label has data-tick=%r — a box plot has one "
                "value axis (data-tick=\"x\"); the category axis is a label "
                "rail and has no scale to tick"
                % (name, line_of(source, match.start()), attrs.get("data-tick"))
            )
            continue
        declared = number(attrs.get("data-value"))
        x = number(attrs.get("x"))
        shown, reason = printed_number(plain(match.group("body")))
        if declared is None or x is None:
            findings.append(
                "%s:%d: a value-axis tick is missing a finite data-value or x"
                % (name, line_of(source, match.start()))
            )
            continue
        if shown is None:
            findings.append(
                "%s:%d: a value-axis tick %s"
                % (name, line_of(source, match.start()), reason)
            )
            continue
        if abs(shown - declared) > VALUE_TOLERANCE:
            findings.append(
                "%s:%d: a tick declares data-value=%g but prints %g"
                % (name, line_of(source, match.start()), declared, shown)
            )
        expected = at(declared)
        if abs(x - expected) > TICK_TOLERANCE:
            findings.append(
                "%s:%d: a tick for %g is drawn at x=%g, but the boxes' scale "
                "puts that value at x=%g"
                % (name, line_of(source, match.start()), declared, x, expected)
            )
        ticks.append(declared)
    if len(set(ticks)) < 2:
        findings.append(
            "%s: the value axis needs at least two bound ticks so the printed "
            "scale and the drawn boxes cannot drift apart" % name
        )


def inside_span(offset: int, spans: list) -> bool:
    return any(start <= offset < end for start, end in spans)


def check_structure(source: str, items: list, findings: list, name: str) -> None:
    """Carriers that move or hide a series without touching a checked attribute."""
    for match in FORBIDDEN_RE.finditer(source):
        tag = match.group("tag").lower()
        findings.append(
            "%s:%d: <%s> is unsupported — it can move a series after the "
            "checker has read its raw coordinates"
            % (name, line_of(source, match.start()), tag)
        )
    opens = [match.start() for match in re.finditer(r"<svg\b", source, re.IGNORECASE)]
    if len(opens) > 1:
        findings.append(
            "%s:%d: a nested <svg> viewport shifts the series it wraps "
            "without a transform on the marks"
            % (name, line_of(source, opens[1]))
        )
    for match in LINK_RE.finditer(source):
        attrs = attrs_of(match.group("attrs"))
        rel = attrs.get("rel", "").casefold().split()
        if "stylesheet" not in rel:
            continue
        if font_stylesheet(attrs.get("href", "").strip()):
            continue
        findings.append(
            "%s:%d: a stylesheet link other than the font link can restyle "
            "a box the attributes never state"
            % (name, line_of(source, match.start()))
        )
    hidden = nonrendering_spans(source)
    for item in items:
        if inside_span(item.offset, hidden):
            findings.append(
                "%s:%d: series %r is inside a non-rendering container — a "
                "copy in <defs> is not the series that gets drawn"
                % (name, line_of(source, item.offset), item.name)
            )
    spans = [(item.body_at, item.body_end) for item in items]
    for circle in CIRCLE_RE.finditer(source):
        cattrs = attrs_of(circle.group("attrs"))
        if "data-outlier" not in cattrs:
            continue
        owner = cattrs["data-outlier"].strip()
        home = any(
            item.name.strip() == owner
            and item.body_at <= circle.start() < item.body_end
            for item in items
        )
        if not home:
            findings.append(
                "%s:%d: a data-outlier circle for %r is not inside that "
                "series group — a mark read outside the group it names is "
                "never checked against the fence"
                % (name, line_of(source, circle.start()), owner)
            )
    for regex in (RECT_RE, LINE_RE):
        for match in regex.finditer(source):
            role = attrs_of(match.group("attrs")).get("data-role")
            if role not in MARK_ROLES or inside_span(match.start(), spans):
                continue
            findings.append(
                "%s:%d: a data-role=%r mark sits outside every series group "
                "— geometry the checker does not bind to a five-number summary"
                % (name, line_of(source, match.start()), role)
            )


def check_source(path: Path, raw: str) -> list:
    escaped = escaped_property_findings(raw)
    if escaped:
        return [f"{path.name}: {finding}" for finding in escaped]
    source = blank_comments(raw)
    findings: list = []
    name = path.name
    items = parse_series(source, findings, name)
    names_ok = True
    check_names(items, findings, name)
    check_structure(source, items, findings, name)
    if len(items) > MAX_SERIES:
        findings.append(
            "%s: %d series against a budget of %d-%d — split an overview "
            "from per-series detail"
            % (name, len(items), MIN_SERIES, MAX_SERIES)
        )
    elif len(items) < MIN_SERIES:
        findings.append(
            "%s: presents as a box plot but declares %d verifiable "
            "series — below %d there is no distribution to summarise, and a "
            "table says it shorter" % (name, len(items), MIN_SERIES)
        )
        names_ok = False
    if names_ok and items:
        for item in items:
            if not (item.wlo <= item.q1 <= item.q2 <= item.q3 <= item.whi):
                findings.append(
                    "%s:%d: series %r declares wlo=%g, q1=%g, q2=%g, q3=%g, "
                    "whi=%g — a five-number summary is ordered "
                    "wlo ≤ q1 ≤ q2 ≤ q3 ≤ whi"
                    % (name, source.count("\n", 0, item.offset) + 1, item.name,
                       item.wlo, item.q1, item.q2, item.q3, item.whi)
                )
        check_transforms(source, findings, name)
        scale = check_scale(items, findings, source, name)
        check_shapes(items, findings, source, name)
        check_labels(items, findings, source, name)
        check_focal(items, findings, name)
        check_ticks(scale, source, findings, name)
    elif items:
        check_transforms(source, findings, name)
    return findings


def check(path: Path) -> list:
    raw = path.read_text(encoding="utf-8")
    if not looks_like_box_plot(path, raw):
        return []
    return check_source(path, raw)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify box-plot geometry against the five-number values "
                    "they declare."
    )
    parser.add_argument("paths", nargs="*", help="HTML files to check")
    parser.add_argument(
        "--all", action="store_true",
        help="check every shipped example that presents as a box plot",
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
        if not looks_like_box_plot(path, raw):
            skipped += 1
            continue
        findings.extend(check_source(path, raw))
        checked += 1

    for finding in findings:
        print(finding)
    tail = " (%d file(s) skipped as out of scope)" % skipped if skipped else ""
    if findings:
        print("\n%d box-plot finding(s) across %d file(s).%s"
              % (len(findings), checked, tail))
        return 1
    if not checked:
        print("OK box plot: no box plot found to check%s" % tail)
        return 0
    print("OK box plot: %d file(s), every box, median, whisker and outlier "
          "exactly at its value on one shared scale, ordered five-number "
          "summaries, at most one accent series, and every bound tick agreeing "
          "with the mark it names%s" % (checked, tail))
    return 0


if __name__ == "__main__":
    sys.exit(main())
