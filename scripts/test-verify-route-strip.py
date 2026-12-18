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


def figure(xs=(0, 100, 200, 300, 400), breaks=()):
    """Four 100 m spans with independently supplied pixel coordinates."""
    rows = ['<svg data-grammar="route-strip" data-route-strip="test" data-total-m="400" '
            'data-scale-px-per-m="1" data-unit="m" data-grid-tolerance="4">']
    for i, x in enumerate(xs):
        rows.append(f'<circle id="s{i}" data-kind="station" data-basis="measured" '
                    f'data-pos-m="{100*i}" data-cx="{x}" cx="{x}" cy="40" r="8"/>')
        if i:
            rows.append(f'<rect data-a="s{i-1}" data-z="s{i}" data-length-m="100" '
                        f'data-install="duct" data-basis="measured" x="{xs[i-1]}" '
                        f'y="32" width="{x-xs[i-1]}" height="16"/>')
    for start, end, x in breaks:
        rows.append(f'<g data-axis-break="{end-start}" data-from-m="{start}" '
                    f'data-to-m="{end}" data-cx="{x}"/>')
    return '\n'.join(rows + ['</svg>'])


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
        self.expect(figure().replace('</svg>', '<line data-pos-m="100" data-cx="100"/></svg>'))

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
            ('288,136', '296,136', 'marker.centre'),
            ('280,128', '280,129', 'grid.off'),
        ]:
            with self.subTest(old=old, new=new):
                self.expect(SOURCE.replace(old, new, 1), code)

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
            self.expect(figure().replace('</svg>', f'<line data-pos-m="{m}" data-cx="{x}"/></svg>'),
                        'axis.monotonic')

    def test_breaks(self):
        for start, end in [(0, 12), (380, 400), (72, 80), (24, 36), (120, 120), (128, 120)]:
            extra = f'<g data-axis-break="{end-start}" data-from-m="{start}" data-to-m="{end}" data-cx="12"/>'
            self.expect(TWO.replace('</svg>', extra + '</svg>'), 'break.range')
        for m, x, kind in [(797, 100, None), (2384, 900, None), (900, 300, None), (760, 520, None),
                           (760, 508, 'station'), (760, 516, 'drop')]:
            attrs = f'data-kind="{kind}"' if kind else ''
            point = f'<circle {attrs} data-pos-m="{m}" data-cx="{x}" cx="{x}" cy="72" r="4"/>'
            self.expect(SOURCE.replace('</svg>', point + '</svg>'), 'break.hides')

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
