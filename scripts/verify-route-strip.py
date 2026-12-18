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

from html_comments import TokenizerComments

ASSETS = Path(__file__).resolve().parents[1] / 'skills/diagram-design/assets'
KINDS = {'terminal', 'station', 'junction', 'enclosure', 'chamber', 'support', 'drop'}
VOCAB = {
    'data-install': {'buried', 'duct', 'aerial', 'surface', 'indoor', 'subsea'},
    'data-basis': {'measured', 'surveyed', 'estimated'},
}
COORDS = set('x y width height cx cy x1 y1 x2 y2 points data-cx'.split())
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

    def num(self, name):
        return number(self.attrs.get(name))


class StripParser(TokenizerComments, HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements = []
        self.stack = []
        self.units = 0

    def handle_starttag(self, tag, attrs):
        data = {k: v or '' for k, v in attrs}
        if not self.stack and (self.elements or data.get('data-grammar') != 'route-strip'):
            return
        self.units += sum(key == 'data-unit' for key, _ in attrs)
        node = Element(tag, data, self.getpos()[0], [])
        if self.stack:
            self.stack[-1].children.append(node)
        self.stack.append(node)
        self.elements.append(node)

    def handle_endtag(self, tag):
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
    node: Element


def coordinates(key, value):
    parts = re.split(r'[\s,]+', value.strip()) if key == 'points' else [value]
    return [number(part) for part in parts]


def centre(node):
    if node.tag == 'g':
        shapes = [c for c in node.children if c.tag in ('circle', 'rect', 'polygon')]
        return centre(shapes[0]) if len(shapes) == 1 else None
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


def check_sections(nodes, points, total, fail):
    sites = {p.node.attrs['id']: p for p in points if 'id' in p.node.attrs}
    lengths = []
    seen = set()
    for node in nodes:
        attrs = node.attrs
        if not {'data-a', 'data-z', 'data-length-m'}.intersection(attrs):
            continue
        ends = (attrs.get('data-a'), attrs.get('data-z'))
        a, z = (sites.get(key) for key in ends)
        length, x, width = node.num('data-length-m'), node.num('x'), node.num('width')
        lengths.append(length)
        if (node.tag != 'rect' or ends in seen or not a or not z
                or None in (length, x, width) or length <= 0 or width <= 0
                or abs(x - a.x) > .01 or abs(x + width - z.x) > .01
                or abs(length - (z.m - a.m)) > .05 + 1e-9):
            fail(node, 'section.width', f'expected one band between {ends[0]} and {ends[1]}')
        seen.add(ends)
    if (not points or None in lengths or
            any(abs(sum(lengths) - n) > .05 + 1e-9 for n in
                (total, points[-1].m - points[0].m) if n is not None)):
        fail(nodes[0], 'section.sum', 'span lengths must match total and positioned extent')


def read_breaks(nodes, points, fail):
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
        breaks.append(Break(start, end, x, node))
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
    if pairs and not failed and abs(error(axis[0], axis[-1])) > GRID:
        fail(root, 'axis.scale', 'cumulative drift exceeds 4 px')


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
    if (not root.attrs.get('data-unit', '').strip() or root.attrs.get('data-grid-tolerance') != '4'
            or parser.units != 1):
        fail(root, 'strip.contract', 'declare the unit once on the root and grid tolerance 4')
    points = []
    for node in nodes:
        attrs = node.attrs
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
        if 'data-kind' in attrs:
            if attrs['data-kind'] not in KINDS:
                fail(node, 'marker.kind', 'unknown marker kind')
            drawn = centre(node)
            if x is None or drawn is None or abs(drawn - x) > .01:
                fail(node, 'marker.centre', 'align the marker with data-cx')
    points.sort(key=lambda p: p.m)
    check_sections(nodes, points, total, fail)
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
