#!/usr/bin/env python3
"""Positive examples and isolated mutations for all sixteen Route strip rules."""
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name('verify-route-strip.py')
spec = importlib.util.spec_from_file_location('route_strip', SCRIPT)
route = importlib.util.module_from_spec(spec)
spec.loader.exec_module(route)
LIGHT = route.ASSETS / 'example-timeline-route-strip.html'
SOURCE = LIGHT.read_text(encoding='utf-8')


SHAPES = {
    'terminal': '<rect x="{l}" y="32" width="16" height="16"',
    'station': '<circle cx="{x}" cy="40" r="8"',
    'junction': '<polygon points="{x},32 {r},40 {x},48 {l},40"',
    'enclosure': '<rect x="{x4}" y="32" width="8" height="16"',
    'chamber': '<polygon points="{x4},32 {x6},32 {r},40 {x6},48 {x4},48 {l},40"',
    'support': '<polygon points="{x},32 {r},48 {l},48"',
}


def marker(kind, x):
    """Opening tag of a site marker of this kind centred on x."""
    return SHAPES[kind].format(x=x, l=x-8, r=x+8, x4=x-4, x6=x+4)


def figure(xs=(0, 100, 200, 300, 400), breaks=(), kinds=None):
    """Four 100 m spans with independently supplied pixel coordinates."""
    kinds = kinds or ['station'] * len(xs)
    rows = ['<svg data-grammar="route-strip" data-route-strip="test" data-total-m="400" '
            'data-scale-px-per-m="1" data-unit="m" data-grid-tolerance="4">']
    for i, (x, kind) in enumerate(zip(xs, kinds)):
        rows.append(f'{marker(kind, x)} id="s{i}" data-kind="{kind}" data-basis="measured" '
                    f'data-pos-m="{100*i}" data-cx="{x}"/>')
        if i:
            rows.append(f'<rect data-a="s{i-1}" data-z="s{i}" data-length-m="100" '
                        f'data-install="duct" data-basis="measured" x="{xs[i-1]}" '
                        f'y="32" width="{x-xs[i-1]}" height="16"/>')
    for start, end, x in breaks:
        rows.append(f'<g data-axis-break="{end-start}" data-from-m="{start}" '
                    f'data-to-m="{end}" data-cx="{x}"><text>{end-start}</text>'
                    f'<rect x="{x-4}" y="28" width="8" height="24"/>'
                    f'<line x1="{x-8}" y1="48" x2="{x}" y2="32"/>'
                    f'<line x1="{x}" y1="48" x2="{x+8}" y2="32"/></g>')
    return '\n'.join(rows + ['</svg>'])


def tick(m, x):
    return f'<line data-pos-m="{m}" data-cx="{x}" x1="{x}" y1="64" x2="{x}" y2="72"/>'


TWO = figure((0, 60, 160, 220, 320), [(32, 72, 32), (232, 272, 192)])


class RouteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'strip.html'

    def expect(self, source, *codes):
        self.path.write_text(source, encoding='utf-8')
        errors = route.check(self.path)
        self.assertEqual([e.split(': ')[1] for e in errors], list(codes), errors)

    def test_examples(self):
        for suffix in ('', '-dark', '-full'):
            path = LIGHT.with_name(f'{LIGHT.stem}{suffix}.html')
            self.assertEqual(route.check(path), [])
        # print-a4-landscape uses the same coordinates and type ramp.
        self.expect(SOURCE.replace('960 352', '1120 792').replace('960px', '1120px'))
        self.expect(SOURCE.replace('North corridor', 'Southern loop'))
        self.expect(figure())
        self.expect(TWO)
        self.expect(TWO.replace('data-axis-break="40"', 'data-axis-break="40.05"'))
        self.expect(SOURCE + '<svg data-grammar="route-strip"/>')
        self.expect(figure().replace('</svg>', tick(100, 100) + '</svg>'))
        self.expect(figure(kinds=['terminal', 'junction', 'enclosure', 'chamber', 'support']))

    def test_drawing_overrides(self):
        for old, new, codes in [
            ('<circle cx="460"', '<circle transform="translate(80 0)" cx="460"', ('grid.off',)),
            ('<circle cx="460"', '<circle display="none" cx="460"', ('grid.off',)),
            ('<rect data-a="route-B"', '<rect style="x:400px" data-a="route-B"', ('grid.off',)),
            ('cx="460" cy="136"', 'cx="460" cy="320"', ('marker.centre',)),
            ('x="160" y="128" width="120"', 'x="160" y="32" width="120"', ('section.width',)),
            ('data-unit="m"', 'data-unit="km"', ('strip.contract',)),
            ('>1587</text>', '>15</text>', ('break.range',)),
            ('<rect x="516" y="124" width="8"', '<rect x="416" y="124" width="208"', ('break.position',)),
            ('<rect x="516" y="124" width="8" height="24" fill="#f5f5f5"/>', '', ('break.position',)),
            ('y1="224" x2="520" y2="200"', 'y1="24" x2="520" y2="0"', ('break.position',)),
        ]:
            with self.subTest(old=old, new=new):
                self.assertIn(old, SOURCE)
                self.expect(SOURCE.replace(old, new, 1), *codes)

    def test_contract(self):
        for old, new, code in [
            ('data-route-strip="north"', 'data-route-strip=" "', 'strip.missing'),
            ('data-scale-px-per-m="0.5"', 'data-scale-px-per-m="nan"', 'strip.missing'),
            ('data-grid-tolerance="4"', 'data-grid-tolerance="8"', 'strip.contract'),
            ('data-unit="m"', 'data-unit="m" data-unit="m"', 'strip.contract'),
            ('<rect ', '<rect data-unit="m" ', 'strip.contract'),
            ('data-install="buried"', 'data-install="unknown"', 'strip.vocab'),
            ('data-basis="estimated"', 'data-basis="guess"', 'strip.vocab'),
            ('data-pos-m="440"', 'data-pos-m="bad"', 'axis.position'),
            ('data-scale-px-per-m="0.5"', 'data-scale-px-per-m="2"', 'axis.scale'),
            ('data-axis-break="1587"', 'data-axis-break="1586"', 'break.range'),
            ('data-cx="520"', '', 'break.position'),
            ('data-cx="520"', 'data-cx="528"', 'break.position'),
            ('data-total-m="2989"', 'data-total-m="2990"', 'section.sum'),
            ('width="116"', 'width="112"', 'section.width'),
            ('data-kind="station"', 'data-kind="unknown"', 'marker.kind'),
            ('cx="160" cy="136"', 'cx="164" cy="136"', 'marker.centre'),
            ('x="112" y="128"', 'x="116" y="128"', 'marker.centre'),
            ('288,136', '296,136', ('marker.kind', 'marker.centre')),
            ('416,292', '416,293', 'grid.off'),
        ]:
            with self.subTest(old=old, new=new):
                codes = code if isinstance(code, tuple) else (code,)
                self.expect(SOURCE.replace(old, new, 1), *codes)

    def test_distances(self):
        self.expect(figure((0, 108, 208, 308, 408)), 'axis.scale')
        self.expect(figure((0, 92, 192, 292, 392)), 'axis.break-undeclared')
        self.expect(figure((0, 68, 168, 268, 368), [(32, 72, 32)]), 'break.amount')
        # At exactly four pixels per interval the declared scale ties the median.
        # Only the end-to-end error distinguishes these from a clean strip.
        for step in (96, 104):
            self.expect(figure([step*i for i in range(5)]), 'axis.scale')
        self.expect(figure((0, 104, 204, 304, 404)))
        for m, x in [(100, 104), (108, 96)]:
            self.expect(figure().replace('</svg>', tick(m, x) + '</svg>'), 'axis.monotonic')

    def test_internal_drift(self):
        # Each neighbour and the two ends are within 4 px, but 0 to 200 m is 8 px wide.
        self.expect(figure((0, 104, 208, 304, 400)), 'axis.scale')
        self.expect(figure((0, 96, 192, 296, 400)), 'axis.scale')
        # A spread of exactly 4 px is still inside the tolerance.
        self.expect(figure((0, 104, 204, 300, 400)))

    def test_band_cover(self):
        spans = figure().split('\n')
        stations = [row for row in spans if not row.startswith('<rect')]

        def band(a, z, x, width):
            return (f'<rect data-a="s{a}" data-z="s{z}" data-length-m="{width}" '
                    f'data-install="duct" data-basis="measured" x="{x}" y="32" '
                    f'width="{width}" height="16"/>')
        # Two 200 m bands overlap from 100 to 200 m and leave 300 to 400 m bare,
        # yet their lengths still sum to the route total.
        overlap = stations[:-1] + [band(0, 2, 0, 200), band(1, 3, 100, 200), '</svg>']
        self.expect('\n'.join(overlap), *['section.width'] * 6)
        # Dropping one band leaves a gap that is reported even when lengths agree.
        gap = figure().replace(band(1, 2, 100, 100), band(1, 2, 100, 100).replace(
            'data-a="s1" data-z="s2"', 'data-a="s1" data-z="s3"'))
        self.expect(gap, 'section.width', 'section.width')
        self.expect(figure().replace('height="16"/>', 'height="12"/>', 1), 'section.width')

    def test_breaks(self):
        for start, end in [(0, 12), (380, 400), (72, 80), (24, 36), (120, 120), (128, 120)]:
            extra = f'<g data-axis-break="{end-start}" data-from-m="{start}" data-to-m="{end}" data-cx="12"/>'
            self.expect(TWO.replace('</svg>', extra + '</svg>'), 'break.range')
        span = SOURCE[SOURCE.index('<rect data-a="route-D"'):]
        span = span[:span.index('/>') + 2]
        # A hidden site still gets its own pair of bands, so only the break fails.
        split = (span.replace('data-z="route-E" data-length-m="1820"',
                              'data-z="route-X" data-length-m="80"').replace('width="116"', 'width="48"')
                 + span.replace('data-a="route-D"', 'data-a="route-X"')
                 .replace('data-length-m="1820"', 'data-length-m="1740"')
                 .replace('x="460"', 'x="508"').replace('width="116"', 'width="68"'))
        for m, x, kind in [(797, 100, None), (2384, 900, None), (900, 300, None), (760, 520, None),
                           (760, 508, 'station'), (760, 516, 'drop')]:
            attrs = f'data-kind="{kind}" data-basis="measured"' if kind else ''
            radius = 8 if kind == 'station' else 4
            point = (f'<circle id="route-X" {attrs} data-pos-m="{m}" data-cx="{x}" '
                     f'cx="{x}" cy="{136 if kind == 'station' else 72}" r="{radius}"/>')
            source = SOURCE.replace(span, split) if kind == 'station' else SOURCE
            self.expect(source.replace('</svg>', point + '</svg>'), 'break.hides')

    def test_drawn_positions(self):
        # A tick moved off its data-cx, or slanted, is caught where it is drawn.
        self.expect(SOURCE.replace('x1="160" y1="204" x2="160"', 'x1="168" y1="204" x2="168"'),
                    'marker.centre')
        self.expect(SOURCE.replace('x1="160" y1="204" x2="160"', 'x1="160" y1="204" x2="164"'),
                    'marker.centre')
        self.expect(figure().replace('</svg>', tick(100, 100).replace(' x2="100"', '') + '</svg>'),
                    'marker.centre')
        slash = '<line x1="520" y1="148" x2="528" y2="124" stroke="#4f5d75" stroke-width="1"/>'
        for old, new in [
            (slash, ''),
            (slash, slash.replace('520', '528').replace('"528" y2', '"536" y2')),
            ('<rect x="516" y="124"', '<rect x="524" y="124"'),
        ]:
            with self.subTest(old=old, new=new):
                self.assertEqual(SOURCE.count(old), 1)
                self.expect(SOURCE.replace(old, new), 'break.position')
        # A break with no slashes at all is silent compression.
        bare = TWO.split('<line x1="24"')[0] + '</g>' + TWO.split('</g>', 1)[1]
        self.expect(bare, 'break.position')
        # Shifting every slash by the same amount moves the drawn break off data-cx.
        self.expect(TWO.replace('x1="24" y1="48" x2="32"', 'x1="28" y1="48" x2="36"')
                    .replace('x1="32" y1="48" x2="40"', 'x1="36" y1="48" x2="44"'),
                    'break.position')

    def test_required_fields(self):
        for old, new in [
            ('data-install="buried" ', ''),
            ('data-length-m="80" data-install="buried" data-basis="surveyed"',
             'data-length-m="80" data-install="buried"'),
            ('data-kind="terminal" data-basis="surveyed"', 'data-kind="terminal"'),
            ('data-kind="drop" data-basis="measured"', 'data-kind="drop"'),
        ]:
            with self.subTest(old=old, new=new):
                self.assertIn(old, SOURCE)
                self.expect(SOURCE.replace(old, new, 1), 'strip.vocab')

    def test_polygon_closing_point(self):
        for kind in ('junction', 'chamber', 'support'):
            with self.subTest(kind=kind):
                source = figure(kinds=['station', kind, 'station', 'station', 'station'])
                polygon = marker(kind, 100)
                first = polygon.split('"')[1].split()[0]
                closed = polygon[:-1] + ' ' + first + '"'
                self.expect(source.replace(polygon, closed))
                self.expect(source.replace(polygon, polygon[:-1] + ' 100,40"'), 'marker.kind')
                self.expect(source.replace(polygon, closed[:-1] + ' ' + first + '"'), 'marker.kind')

    def test_marker_shapes(self):
        for old, new in [
            ('data-kind="station"', 'data-kind="terminal"'),
            ('data-kind="terminal"', 'data-kind="enclosure"'),
            ('data-kind="junction"', 'data-kind="chamber"'),
            ('cy="72" r="4"', 'cy="72" r="40"'),
            ('cx="160" cy="136" r="8"', 'cx="160" cy="136" r="12"'),
            ('x="112" y="128" width="16" height="16"', 'x="112" y="128" width="16" height="20"'),
        ]:
            with self.subTest(old=old, new=new):
                self.assertIn(old, SOURCE)
                self.expect(SOURCE.replace(old, new, 1), 'marker.kind')
        kinds = ['terminal', 'junction', 'enclosure', 'chamber', 'support']
        for i, wrong in enumerate(['station', 'support', 'terminal', 'junction', 'chamber']):
            with self.subTest(kind=kinds[i], drawn_as=wrong):
                swapped = list(kinds)
                swapped[i] = wrong
                source = figure(kinds=swapped).replace(
                    f'data-kind="{wrong}" data-basis="measured" data-pos-m="{100*i}"',
                    f'data-kind="{kinds[i]}" data-basis="measured" data-pos-m="{100*i}"')
                self.expect(source, 'marker.kind')

    def test_comments(self):
        for opening in ('<!-->', '<!--->', '<!-- text --!>', '<!-- text -->'):
            self.expect(SOURCE.replace('</svg>', opening + '<rect x="3"/><!-- --></svg>'), 'grid.off')
        self.expect(SOURCE.replace('</svg>', '<!-- <rect x="3"/> --></svg>'))

    def test_cli(self):
        def run(*paths):
            return subprocess.run([sys.executable, str(SCRIPT), *paths], capture_output=True, text=True)
        self.assertEqual(run().returncode, 2)
        self.assertEqual(run(self.path).returncode, 2)
        self.assertEqual(run(LIGHT).returncode, 0)
        self.path.write_text('<svg/>', encoding='utf-8')
        skipped = run(self.path)
        self.assertEqual(skipped.returncode, 0)
        self.assertEqual(skipped.stdout.strip(), f'SKIP {self.path}: not a route-strip figure')
        self.path.write_text('<svg data-grammar="route-strip"/>', encoding='utf-8')
        self.assertEqual(run(self.path).returncode, 1)


if __name__ == '__main__':
    unittest.main()
