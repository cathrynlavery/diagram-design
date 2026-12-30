#!/usr/bin/env python3
"""Check the first Route strip in each HTML file against semantic pattern §11."""
from __future__ import annotations

import argparse
import math
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from statistics import median
from typing import NamedTuple

from css_property_scan import blank_css_strings, has_escaped_property
from html_comments import TokenizerComments

ASSETS = Path(__file__).resolve().parents[1] / 'skills/diagram-design/assets'
KINDS = {'terminal', 'station', 'junction', 'enclosure', 'chamber', 'support', 'drop'}
VOCAB = {
    'data-install': {'buried', 'duct', 'aerial', 'surface', 'indoor', 'subsea'},
    'data-basis': {'measured', 'surveyed', 'estimated'},
}
SPAN = {'data-a', 'data-z', 'data-length-m'}
# Spans need both vocabulary fields; markers need a basis.
REQUIRED = {'span': ('data-install', 'data-basis'), 'marker': ('data-basis',)}
SHAPES = {
    'terminal': 'a 16x16 square rect',
    'station': 'a circle of r=8',
    'junction': 'a diamond polygon in a 16x16 box',
    'enclosure': 'a 16 px high rect narrower than 16 px',
    'chamber': 'a hexagon polygon in a 16x16 box',
    'support': 'a triangle polygon in a 16x16 box',
    'drop': 'a circle of r=4',
}
COORDS = set('x y width height cx cy x1 y1 x2 y2 points data-cx'.split())
# Inside the root only what the checks model is allowed. Anything else (dx,
# rotate, transform, style, tspan, path, ...) can move or cover a checked mark.
TAGS = {'g', 'rect', 'circle', 'polygon', 'line', 'text', 'title', 'desc'}
ATTRS = set('id x y width height cx cy r x1 y1 x2 y2 points fill stroke stroke-width '
            'opacity fill-opacity stroke-opacity text-anchor font-family font-size '
            'font-weight font-style class rx ry role stroke-linecap stroke-linejoin '
            'stroke-miterlimit shape-rendering text-rendering vector-effect'.split())
# Presentation attributes a mark takes from its ancestors.
INHERITED = ('fill', 'stroke', 'stroke-width', 'fill-opacity', 'stroke-opacity', 'text-anchor')
# CSS that can move, resize or hide SVG content.
MOVES = set('all transform transform-origin transform-box translate rotate scale zoom '
            'offset offset-path offset-distance offset-position animation animation-name '
            'x y cx cy r rx ry d width height dx dy text-anchor letter-spacing word-spacing '
            'writing-mode direction dominant-baseline alignment-baseline baseline-shift '
            'display visibility'.split())
GRID = 4


def number(value):
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


class Element(NamedTuple):
    tag: str
    attrs: dict[str, str]
    line: int
    children: list[Element]
    text: list[str]
    paint: dict[str, str]

    def num(self, name):
        return number(self.attrs.get(name))


class StripParser(TokenizerComments, HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements = []
        self.stack = []
        self.units = 0
        self.repeated = []
        self.styles = []
        self.in_style = False

    def handle_starttag(self, tag, attrs):
        data = {k: v or '' for k, v in attrs}
        if tag == 'style':
            self.in_style = True
            self.styles.append([self.getpos()[0], ''])
        if not self.stack and (self.elements or data.get('data-grammar') != 'route-strip'):
            return
        self.units += sum(key == 'data-unit' for key, _ in attrs)
        # Browsers keep the first of a repeated attribute; dict() keeps the last.
        if len(data) != len(attrs):
            self.repeated.append(self.getpos()[0])
        node = Element(tag, data, self.getpos()[0], [], [], {})
        if self.stack:
            node.paint.update(self.stack[-1].paint)
        node.paint.update((k, data[k]) for k in INHERITED if k in data)
        if self.stack:
            self.stack[-1].children.append(node)
        self.stack.append(node)
        self.elements.append(node)

    def handle_data(self, data):
        if self.in_style:
            self.styles[-1][1] += data
        elif self.stack:
            self.stack[-1].text.append(data)

    def handle_endtag(self, tag):
        if tag == 'style':
            self.in_style = False
        if self.stack and self.stack[-1].tag == tag:
            self.stack.pop()


class Point(NamedTuple):
    m: float
    x: float
    node: Element


class Break(NamedTuple):
    start: float
    end: float
    x: float | None
    drawn: bool
    node: Element


def coordinates(key, value):
    parts = re.split(r'[\s,]+', value.strip()) if key == 'points' else [value]
    return [number(part) for part in parts]


def descendants(node):
    for child in node.children:
        yield child
        yield from descendants(child)


def shape_of(node):
    if node.tag != 'g':
        return node
    shapes = [c for c in node.children if c.tag in ('circle', 'rect', 'polygon')]
    return shapes[0] if len(shapes) == 1 else None


def centre(node):
    if node.tag == 'g':
        shape = shape_of(node)
        return centre(shape) if shape else None
    if node.tag == 'circle':
        return node.num('cx')
    if node.tag == 'rect':
        x, width = node.num('x'), node.num('width')
        if None not in (x, width):
            return x + width / 2
    if node.tag == 'polygon':
        coords = coordinates('points', node.attrs.get('points', ''))
        if len(coords) >= 6 and len(coords) % 2 == 0 and None not in coords:
            return (min(coords[::2]) + max(coords[::2])) / 2
    return None


def centre_y(node):
    """Vertical centre of a marker's shape."""
    shape = shape_of(node)
    if shape is None:
        return None
    if shape.tag == 'circle':
        return shape.num('cy')
    if shape.tag == 'rect':
        y, height = shape.num('y'), shape.num('height')
        return None if None in (y, height) else y + height / 2
    ys = coordinates('points', shape.attrs.get('points', ''))[1::2]
    return (min(ys) + max(ys)) / 2 if ys and None not in ys else None


def drawn_x(node):
    """Where a mark is drawn: a vertical tick line's x, or a shape's centre."""
    if node.tag == 'line':
        x1, x2 = node.num('x1'), node.num('x2')
        return x1 if x1 is not None and x1 == x2 else None
    return centre(node)


def shape_error(kind, node):
    """Return a message if the drawn shape does not match its marker kind."""
    shape = shape_of(node)
    wanted = f'{kind} must be {SHAPES[kind]}'
    if shape is None:
        return wanted
    if kind in ('station', 'drop'):
        ok = shape.tag == 'circle' and shape.num('r') == (8 if kind == 'station' else 4)
    elif kind in ('terminal', 'enclosure'):
        width, height = shape.num('width'), shape.num('height')
        ok = (shape.tag == 'rect' and None not in (width, height) and height == 16
              and (width == 16 if kind == 'terminal' else 0 < width < 16))
    else:
        coords = coordinates('points', shape.attrs.get('points', ''))
        sides = {'junction': 4, 'chamber': 6, 'support': 3}[kind]
        if len(coords) == 2 * (sides + 1) and coords[-2:] == coords[:2]:
            coords = coords[:-2]
        ok = (shape.tag == 'polygon' and None not in coords and len(coords) == 2 * sides)
        if ok:
            xs, ys = coords[::2], coords[1::2]
            left, right, top, bottom = min(xs), max(xs), min(ys), max(ys)
            ok = right - left == 16 and bottom - top == 16 and len(set(zip(xs, ys))) == sides
            if ok and kind == 'junction':
                mx, my = (left + right) / 2, (top + bottom) / 2
                ok = all((x == mx and y in (top, bottom)) or (y == my and x in (left, right))
                         for x, y in zip(xs, ys))
    return None if ok else wanted


def break_drawn(node, x, crossings):
    """True when 8 px masks and slash pairs on data-cx cross the band and axis."""
    rows, masks = {}, []
    for child in descendants(node):
        if child.tag == 'rect':
            mid, y, height = centre(child), child.num('y'), child.num('height')
            if (mid is None or abs(mid - x) > .01 or child.num('width') != 8
                    or None in (y, height)):
                return False
            masks.append((y, y + height))
        if child.tag != 'line':
            continue
        x1, y1, x2, y2 = map(child.num, ('x1', 'y1', 'x2', 'y2'))
        if None in (x1, y1, x2, y2) or x1 == x2:
            continue
        rows.setdefault((min(y1, y2), max(y1, y2)), []).append((x1, x2))
    for (top, bottom), slashes in rows.items():
        xs = [v for pair in slashes for v in pair]
        if len(slashes) != 2 or abs((min(xs) + max(xs)) / 2 - x) > .01:
            return False
        if any(abs((x1 + x2) / 2 - x) > GRID for x1, x2 in slashes):
            return False
        if not any(low <= top + GRID and high >= bottom - GRID for low, high in masks):
            return False
    return bool(rows) and all(
        any(top <= low and bottom >= high for top, bottom in rows) for low, high in crossings)


def unpainted(node, key):
    """True when the effective fill or stroke of a mark draws nothing."""
    default = 'black' if key == 'fill' else 'none'
    return (node.paint.get(key, default).strip().lower() in ('', 'none', 'transparent')
            or (number(node.paint.get(f'{key}-opacity', '1')) or 0) <= 0
            or (key == 'stroke' and number(node.paint.get('stroke-width', '1')) == 0))


def check_painted(nodes, fail):
    """Literal attributes that make marks or breaks invisible; no CSS or colour matching."""
    spans = [i for i, n in enumerate(nodes) if SPAN.intersection(n.attrs)]
    for i, node in enumerate(nodes):
        if (number(node.attrs.get('opacity', '1')) or 0) <= 0:
            fail(node, 'grid.off', 'opacity must be a number above 0')
        # A hollow estimate has no fill, so a mark needs only one of the two.
        mark = 'data-kind' in node.attrs or 'data-pos-m' in node.attrs
        drawn = shape_of(node) if mark else None
        if (drawn and unpainted(drawn, 'fill') and unpainted(drawn, 'stroke')
                or node.tag == 'text' and unpainted(node, 'fill')):
            fail(node, 'grid.off', 'paint the mark or label')
        if SPAN.intersection(node.attrs) and unpainted(node, 'fill'):
            fail(node, 'section.width', 'fill the band')
        if 'data-axis-break' not in node.attrs:
            continue
        if spans and i < spans[-1]:
            fail(node, 'break.position', 'paint the break after every band')
        for child in descendants(node):
            if ((child.tag == 'rect' and unpainted(child, 'fill'))
                    or (child.tag == 'line' and unpainted(child, 'stroke'))):
                fail(child, 'break.position', 'paint the break masks and slashes')


def check_labels(nodes, fail):
    """Each band has one data-span="A Z" text that prints its length under it."""
    labels = [n for n in nodes if n.tag == 'text' and 'data-span' in n.attrs]
    for node in nodes:
        if not SPAN.intersection(node.attrs):
            continue
        ends = f"{node.attrs.get('data-a')} {node.attrs.get('data-z')}"
        found = [n for n in labels if n.attrs['data-span'] == ends]
        length, left, width, top = map(node.num, ('data-length-m', 'x', 'width', 'y'))
        if len(found) != 1:
            fail(node, 'section.label', f'add one text with data-span="{ends}"')
            continue
        label = found[0]
        printed = number(''.join(label.text).strip().replace(',', '').removesuffix(' m'))
        if printed is None or length is None or abs(printed - length) > .5:
            fail(label, 'section.label', f'print the data-length-m of {ends}')
        x, y = label.num('x'), label.num('y')
        if (label.paint.get('text-anchor') != 'middle' or label.children
                or None in (x, y, left, width, top) or not left <= x <= left + width
                or not top + 16 < y <= top + 64):
            fail(label, 'section.label', f'centre the {ends} label under its band')


def check_drops_and_ticks(nodes, fail):
    """Drops reach the band by a vertical leader; ticks share one row below it."""
    band = next((n.num('y') for n in nodes if SPAN.intersection(n.attrs)), None)
    if band is None:
        return
    lines = [n for n in nodes if n.tag == 'line' and 'data-pos-m' not in n.attrs
             and not unpainted(n, 'stroke')]
    ticks = None
    for node in nodes:
        if node.tag == 'line' and 'data-pos-m' in node.attrs:
            row = (node.num('y1'), node.num('y2'))
            ticks = ticks or row
            if None in row or row != ticks or min(row) <= band + 16:
                fail(node, 'axis.position', 'keep all ticks on one row below the band')
        if node.attrs.get('data-kind') != 'drop':
            continue
        x, y = node.num('data-cx'), centre_y(node)
        if y is None or band <= y <= band + 16:
            continue
        for line in lines:
            x1, y1, x2, y2 = map(line.num, ('x1', 'y1', 'x2', 'y2'))
            if None in (x1, y1, x2, y2) or not x == x1 == x2:
                continue
            ends = (y1, y2)
            if (any(abs(end - y) <= 4 for end in ends)
                    and any(band <= end <= band + 16 for end in ends)):
                break
        else:
            fail(node, 'marker.centre', 'join the drop to the band with a vertical leader')


def check_axis_line(nodes, fail):
    """Horizontal lines on the tick row cover the ticks, open only at a break."""
    ticks = [n for n in nodes if n.tag == 'line' and 'data-pos-m' in n.attrs]
    xs = [n.num('data-cx') for n in ticks]
    if not ticks or None in xs or None in (ticks[0].num('y1'), ticks[0].num('y2')):
        return
    y = (ticks[0].num('y1') + ticks[0].num('y2')) / 2
    pieces = [sorted((n.num('x1'), n.num('x2'))) for n in nodes
              if n.tag == 'line' and 'data-pos-m' not in n.attrs
              and not unpainted(n, 'stroke') and n.num('y1') == n.num('y2') == y
              and None not in (n.num('x1'), n.num('x2'))]
    # A break may open the axis under its 8 px mask.
    pieces += [[x - GRID, x + GRID] for x in
               (n.num('data-cx') for n in nodes if 'data-axis-break' in n.attrs)
               if x is not None]
    reach = min(xs)
    for low, high in sorted(pieces):
        if low <= reach:
            reach = max(reach, high)
    if reach < max(xs):
        fail(ticks[0], 'axis.position', f'draw the axis along the tick row; it stops at x={reach:g}')


def box(node):
    """Bounding box of a rect or line, or None."""
    if node.tag == 'rect':
        x, y, width, height = map(node.num, ('x', 'y', 'width', 'height'))
        return None if None in (x, y, width, height) else (x, y, x + width, y + height)
    if node.tag == 'line':
        x1, y1, x2, y2 = map(node.num, ('x1', 'y1', 'x2', 'y2'))
        if None not in (x1, y1, x2, y2):
            return min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)
    return None


def check_repaint(nodes, fail):
    """No later rect or line, the axis included, paints across a break's gap."""
    for i, node in enumerate(nodes):
        if 'data-axis-break' not in node.attrs:
            continue
        own = list(descendants(node))
        masks = [b for b in (box(c) for c in own if c.tag == 'rect') if b]
        for later in nodes[i + 1:]:
            b = None if any(later is c for c in own) else box(later)
            if b and any(b[0] < m[2] and b[2] > m[0] and b[1] < m[3] and b[3] > m[1]
                         for m in masks):
                fail(later, 'break.position', 'do not paint over the break gap')


def check_sections(nodes, points, total, fail):
    sites = [p for p in points if p.node.attrs.get('data-kind') not in (None, 'drop')]
    by_id = {p.node.attrs['id']: p for p in sites if 'id' in p.node.attrs}

    def name(p):
        return p.node.attrs.get('id') or f'{p.m:g} m'

    # Each neighbouring pair of sites needs exactly one band, so overlaps
    # cannot hide a gap that the length sum alone would miss.
    expected = {(name(p), name(q)): q for p, q in zip(sites, sites[1:])}
    lengths = []
    seen = set()
    band_y = None
    for node in nodes:
        attrs = node.attrs
        if not SPAN.intersection(attrs):
            continue
        ends = (attrs.get('data-a'), attrs.get('data-z'))
        if band_y is None:
            band_y = node.num('y')
        elif node.num('y') != band_y:
            fail(node, 'section.width', 'all bands must share one row')
        a, z = (by_id.get(key) for key in ends)
        length, x, width = node.num('data-length-m'), node.num('x'), node.num('width')
        lengths.append(length)
        if ends not in expected and a and z:
            fail(node, 'section.width', f'band {ends[0]} to {ends[1]} must join neighbouring sites')
        elif (node.tag != 'rect' or ends in seen or not a or not z
                or None in (length, x, width) or length <= 0 or width <= 0
                or node.num('height') != 16
                or abs(x - a.x) > .01 or abs(x + width - z.x) > .01
                or abs(length - (z.m - a.m)) > .05 + 1e-9):
            fail(node, 'section.width',
                 f'expected one 16 px high band between {ends[0]} and {ends[1]}')
        seen.add(ends)
    for p in sites:
        kind = p.node.attrs['data-kind']
        mid = centre_y(p.node) if kind in KINDS else None
        # A wrong shape already reports marker.kind.
        if (band_y is not None and mid is not None and mid != band_y + 8
                and not shape_error(kind, p.node)):
            fail(p.node, 'marker.centre', 'centre the site marker on the band row')
    for ends, q in expected.items():
        if ends not in seen:
            fail(q.node, 'section.width', f'missing band between {ends[0]} and {ends[1]}')
    if (not points or None in lengths or
            any(abs(sum(lengths) - n) > .05 + 1e-9 for n in
                (total, points[-1].m - points[0].m) if n is not None)):
        fail(nodes[0], 'section.sum', 'span lengths must match total and positioned extent')


def read_breaks(nodes, points, fail):
    # The break must cross the band and, where ticks exist, the axis.
    band = next((n.num('y') for n in nodes if SPAN.intersection(n.attrs)), None)
    crossings = [] if band is None else [(band, band + 16)]
    tick = next((n for n in nodes if n.tag == 'line' and 'data-pos-m' in n.attrs), None)
    if tick and None not in (tick.num('y1'), tick.num('y2')):
        axis_y = (tick.num('y1') + tick.num('y2')) / 2
        crossings.append((axis_y, axis_y))
    sites = [p.m for p in points if p.node.attrs.get('data-kind') not in (None, 'drop')]
    breaks = []
    for node in nodes:
        if 'data-axis-break' not in node.attrs:
            continue
        start, end, amount, x = map(node.num, ('data-from-m', 'data-to-m', 'data-axis-break', 'data-cx'))
        if (None in (start, end) or start >= end or len(sites) < 2
                or not sites[0] < start < end < sites[-1]
                or any(start <= b.end and end >= b.start for b in breaks)):
            fail(node, 'break.range', 'breaks must be disjoint and strictly inside the route')
            continue
        if amount is None or abs(amount - (end - start)) > .05 + 1e-9:
            fail(node, 'break.range', 'omitted length must equal end minus start')
        printed = [''.join(c.text).strip().replace(',', '')
                   for c in descendants(node)
                   if c.tag == 'text' and c.paint.get('text-anchor') == 'middle']
        if not any(p == f'{end - start:.0f}'
                   or number(p) is not None and abs(number(p) - (end - start)) <= .05 + 1e-9
                   for p in printed):
            fail(node, 'break.range', 'print the omitted length inside the break group')
        breaks.append(Break(start, end, x, x is not None and break_drawn(node, x, crossings), node))
    return breaks


def check_axis(root, points, breaks, scale, fail):
    def visible(m):
        return m - sum(b.end - b.start for b in breaks if b.end <= m)

    axis = []
    for p in points:
        kind = p.node.attrs.get('data-kind')
        clearance = 8 if kind == 'drop' else 16 if kind else 4
        if any(b.start <= p.m <= b.end or (b.x is not None and abs(b.x - p.x) < clearance)
               for b in breaks):
            fail(p.node, 'break.hides', f'break obscures point at {p.m:g} m')
            continue
        if axis:
            prev = axis[-1]
            if p.x < prev.x or (p.m == prev.m and p.x != prev.x):
                fail(p.node, 'axis.monotonic', 'positions must increase and identical metres must align')
                continue
            if p.m == prev.m:
                continue
        axis.append(p)
    if not scale or scale <= 0:
        return

    pairs = list(zip(axis, axis[1:]))
    plain = [(q.m - p.m, q.x - p.x) for p, q in pairs
             if not any(p.m < b.start < q.m for b in breaks)]

    def fits(s):
        return sum(abs(dx - dm * s) <= GRID for dm, dx in plain)

    # A single bad interval must not displace a better declared scale.
    failed = False
    if plain:
        candidate = median(dx / dm for dm, dx in plain)
        if candidate > 0 and fits(candidate) > fits(scale):
            fail(root, 'axis.scale', f'declared scale fits fewer intervals than {candidate:g} px/m')
            scale = candidate
            failed = True

    for b in breaks:
        before = next((p for p in reversed(axis) if p.m < b.start), None)
        if before:
            expected = before.x + (visible(b.start) - visible(before.m)) * scale
        if b.x is None or (before and abs(b.x - expected) > GRID):
            fail(b.node, 'break.position', 'align the break centre with the last visible point')
        elif not b.drawn:
            fail(b.node, 'break.position', 'draw 8 px masks and two slashes on data-cx across band and axis')

    def error(p, q):
        return q.x - p.x - (visible(q.m) - visible(p.m)) * scale

    for p, q in pairs:
        delta = error(p, q)
        if abs(delta) <= GRID:
            continue
        if any(p.m < b.start < q.m for b in breaks):
            code = 'break.amount'
        else:
            code = 'axis.scale' if delta > 0 else 'axis.break-undeclared'
        fail(q.node, code, f'{p.m:g} to {q.m:g} m deviates by {delta:g} px')
        failed = True
    # Every pair, not just neighbours and ends, must stay within the grid
    # tolerance: that holds exactly when the offsets span at most 4 px.
    if pairs and not failed:
        offsets = sorted(axis, key=lambda p: p.x - visible(p.m) * scale)
        low, high = offsets[0], offsets[-1]
        drift = error(low, high)
        if abs(drift) > GRID:
            p, q = sorted((low, high), key=lambda p: p.m)
            fail(root, 'axis.scale', f'cumulative drift from {p.m:g} to {q.m:g} m exceeds 4 px')


# A whole bracket, quoted values included, and the two forms evaluated: [a], [a="v"].
BRACKET = re.compile(r'''\[(?:"[^"]*"|'[^']*'|[^\]"'])*\]''')
ATTRIBUTE = re.compile(r'''\[\s*([\w-]+)\s*(?:=\s*(?:"([^"]*)"|'([^']*)'|([\w-]+))\s*)?\]''')


def element_matches(node, compound, brackets):
    """False only when a simple part of the compound rules this element out."""
    name = re.match(r'[A-Za-z][\w-]*', compound)
    if name and name[0].lower() != node.tag:
        return False
    if any(c not in node.attrs.get('class', '').split()
           for c in re.findall(r'\.([\w-]+)', compound)):
        return False
    if any(i != node.attrs.get('id') for i in re.findall(r'#([\w-]+)', compound)):
        return False
    for index in re.findall('\0(\\d+)', compound):
        simple = ATTRIBUTE.fullmatch(brackets[int(index)])
        if not simple:
            continue  # ^=, flags, namespaces: assume it can match
        key = simple[1].lower()
        value = next((v for v in simple.groups()[1:] if v is not None), None)
        if key not in node.attrs or value not in (None, node.attrs[key]):
            return False
    return True


def may_match(selector, nodes):
    """False only when the selector's last compound matches nothing in the strip."""
    if '\\' in selector or '&' in selector:
        return True
    brackets = []

    def hold(found):
        brackets.append(found[0])
        return f'\0{len(brackets) - 1}'

    plain = BRACKET.sub(hold, selector)
    plain = re.sub(r'\([^()]*(?:\([^()]*\))?[^()]*\)', '', plain)
    for part in plain.split(','):
        last = (re.split(r'[\s>+~]+', part.strip()) or [''])[-1]
        if '::' not in last and any(element_matches(n, last, brackets) for n in nodes):
            return True
    return False


def check_styles(path, styles, nodes, findings):
    """Reject page CSS that may move route-strip content. Not a cascade engine."""
    for line, source in styles:
        css = re.sub(r'/\*.*?\*/', ' ', blank_css_strings(source), flags=re.S)

        def fail(what):
            findings.append(f'{path}:{line}: grid.off: style {what}')

        if has_escaped_property(source) or '@import' in css.lower():
            fail('uses an escaped property or @import')
        selectors, start = [], 0
        for mark in re.finditer(r'[{};]|$', css):
            chunk = css[start:mark.start()].strip()
            start = mark.end()
            if mark[0] == '{':
                selectors.append(chunk)
                continue
            prop, colon, value = chunk.partition(':')
            rules = [s for s in selectors if not s.startswith('@')]
            name = re.sub(r'^-(webkit|moz|ms|o)-', '', prop.strip().lower())
            zero = number(value.split('!')[0].strip().removesuffix('%')) == 0
            if (colon and rules and (name in MOVES or name == 'opacity' and zero)
                    and may_match(rules[-1], nodes[1:])):
                fail(f'"{rules[-1]}" may move or hide the strip with {name}')
            if mark[0] == '}' and selectors:
                selectors.pop()


def check(path: Path) -> list[str]:
    parser = StripParser()
    parser.feed(Path(path).read_text(encoding='utf-8'))
    parser.close()
    nodes = parser.elements
    if not nodes:
        print(f'SKIP {path}: not a route-strip figure')
        return []
    findings = []

    def fail(node, code, message):
        findings.append(f'{path}:{node.line}: {code}: {message}')

    root = nodes[0]
    total, scale = root.num('data-total-m'), root.num('data-scale-px-per-m')
    if not root.attrs.get('data-route-strip', '').strip() or (total or 0) <= 0 or (scale or 0) <= 0:
        fail(root, 'strip.missing', 'provide a route name, positive total and positive scale')
    if (root.attrs.get('data-unit') != 'm' or root.attrs.get('data-grid-tolerance') != '4'
            or parser.units != 1):
        fail(root, 'strip.contract', 'declare data-unit="m" once on the root and grid tolerance 4')
    for line in parser.repeated:
        findings.append(f'{path}:{line}: grid.off: repeated attribute')
    points = []
    for node in nodes:
        attrs = node.attrs
        if node is not root:
            if node.tag not in TAGS:
                fail(node, 'grid.off', f'<{node.tag}> is not a checked element')
            extra = sorted(k for k in attrs if k not in ATTRS and not k.startswith('data-'))
            if extra:
                fail(node, 'grid.off', f'unchecked attribute: {", ".join(extra)}')
        role = 'span' if SPAN.intersection(attrs) else 'marker' if 'data-kind' in attrs else None
        for key in REQUIRED.get(role, ()):
            if key not in attrs:
                fail(node, 'strip.vocab', f'missing {key}')
        for key, allowed in VOCAB.items():
            if key in attrs and attrs[key] not in allowed:
                fail(node, 'strip.vocab', f'unknown {key}={attrs[key]!r}')
        for key in sorted(COORDS.intersection(attrs)):
            if any(v is None or v % GRID for v in coordinates(key, attrs[key])):
                fail(node, 'grid.off', f'{key} must be on the 4 px grid')
        m, x = node.num('data-pos-m'), node.num('data-cx')
        if 'data-pos-m' in attrs:
            if None in (m, x):
                fail(node, 'axis.position', 'provide numeric data-pos-m and data-cx')
            else:
                points.append(Point(m, x, node))
        elif ((set(attrs) & {'data-kind', 'data-cx', 'data-basis'})
              and not SPAN.intersection(attrs) and 'data-axis-break' not in attrs):
            fail(node, 'axis.position', 'a positioned mark needs data-pos-m and data-cx')
        if 'data-kind' in attrs:
            kind = attrs['data-kind']
            message = 'unknown marker kind' if kind not in KINDS else shape_error(kind, node)
            if message:
                fail(node, 'marker.kind', message)
        # Ticks are checked where they are drawn, not only by their data-cx.
        if 'data-kind' in attrs or ('data-pos-m' in attrs and x is not None):
            drawn = drawn_x(node)
            if x is None or drawn is None or abs(drawn - x) > .01:
                fail(node, 'marker.centre', 'draw the mark at data-cx')
    points.sort(key=lambda p: p.m)
    check_sections(nodes, points, total, fail)
    check_labels(nodes, fail)
    check_drops_and_ticks(nodes, fail)
    check_painted(nodes, fail)
    check_axis_line(nodes, fail)
    check_repaint(nodes, fail)
    check_styles(path, parser.styles, nodes, findings)
    breaks = read_breaks(nodes, points, fail)
    check_axis(root, points, breaks, scale, fail)
    return findings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--all', action='store_true')
    parser.add_argument('paths', nargs='*', type=Path)
    args = parser.parse_args()
    if args.all and args.paths:
        parser.error('use either explicit paths or --all')
    paths = sorted(ASSETS.glob('example-*.html')) if args.all else args.paths
    if not paths:
        parser.error('provide paths or --all')
    status = 0
    for path in paths:
        try:
            findings = check(path)
        except (OSError, UnicodeError) as exc:
            print(exc, file=sys.stderr)
            status = 2
            continue
        for finding in findings:
            print(finding)
            status = max(status, 1)
    return status


if __name__ == '__main__':
    sys.exit(main())
