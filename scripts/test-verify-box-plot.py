#!/usr/bin/env python3
"""Adversarial cases for verify-box-plot.py, both polarities.

Every case is named for exactly what it asserts. The negative half matters
as much as the positive: a checker that fires on an honest figure, on the
parent scatter, or on a sibling contract's files gets widened or switched
off, and then it guards nothing.

The scope treaty is pinned here in both directions: fixtures prove that
`data-value` on a <circle> (the beeswarm contract) never claims a file for
this checker, and every sibling per-file verifier present on the branch is
run as a subprocess against the shipped box-plot examples and must skip
all three.

Fixtures live in a per-process temporary directory, never under the
repository root.

Exit: 0 all pass, 1 any failure.
"""

from __future__ import annotations

import itertools
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

verify = __import__("verify-box-plot")

ASSETS = ROOT / "skills/diagram-design/assets"
SHIPPED = [ASSETS / name for name in (
    "example-box-plot.html", "example-box-plot-dark.html",
    "example-box-plot-full.html",
)]

HEAD = """<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><title>t</title></head><body>
<svg viewBox="0 0 1000 500" xmlns="http://www.w3.org/2000/svg" role="img"
     aria-labelledby="box-plot-title box-plot-desc">
  <title id="box-plot-title">t</title>
  <desc id="box-plot-desc">Box plot fixture.</desc>
"""
TAIL = "</svg></body></html>\n"

INK = "rgba(45,49,66,0.15)"
STROKE = "#4f5d75"
ACCENT_FILL = "rgba(191,69,32,0.12)"
ACCENT_STROKE = "#bf4520"


def x(value: float) -> float:
    return 160 + 2 * value


def series(name, q1, q2, q3, wlo, whi, cy, *, focal=False, outliers=(),
           q1_x=None, q3_x=None, q2_x=None, wlo_x=None, whi_x=None,
           omit=None, extra="", outlier_x=None, outlier_inside=False,
           label=None, label_y=None, median_x2=None, box_fill=None):
    omit = omit or set()
    box_x = x(q1) if q1_x is None else q1_x
    box_r = x(q3) if q3_x is None else q3_x
    med = x(q2) if q2_x is None else q2_x
    lo = x(wlo) if wlo_x is None else wlo_x
    hi = x(whi) if whi_x is None else whi_x
    fill, stroke = (ACCENT_FILL, ACCENT_STROKE) if focal else (INK, STROKE)
    if box_fill is not None:
        fill = box_fill
    y = cy - 16
    attrs = []
    if "name" not in omit:
        attrs.append('data-name="%s"' % name)
    if "q1" not in omit:
        attrs.append('data-q1="%s"' % q1)
    if "q2" not in omit:
        attrs.append('data-q2="%s"' % q2)
    if "q3" not in omit:
        attrs.append('data-q3="%s"' % q3)
    if "wlo" not in omit:
        attrs.append('data-wlo="%s"' % wlo)
    if "whi" not in omit:
        attrs.append('data-whi="%s"' % whi)
    body = []
    if "whisker-lo" not in omit:
        body.append(
            '    <line data-role="whisker-lo" x1="%g" y1="%g" x2="%g" y2="%g" '
            'stroke="rgba(45,49,66,0.55)" stroke-width="1"/>'
            % (lo, cy, box_x, cy)
        )
    if "whisker-hi" not in omit:
        body.append(
            '    <line data-role="whisker-hi" x1="%g" y1="%g" x2="%g" y2="%g" '
            'stroke="rgba(45,49,66,0.55)" stroke-width="1"/>'
            % (box_r, cy, hi, cy)
        )
    if "box" not in omit:
        body.append(
            '    <rect data-role="box" x="%g" y="%g" width="%g" height="32" '
            'fill="%s" stroke="%s" stroke-width="1"/>'
            % (box_x, y, box_r - box_x, fill, stroke)
        )
    if "median" not in omit:
        body.append(
            '    <line data-role="median" x1="%g" y1="%g" x2="%g" y2="%g" '
            'stroke="#2d3142" stroke-width="1.5"/>'
            % (med, y, med if median_x2 is None else median_x2, y + 32)
        )
    for ov in outliers:
        ox = x(ov) if outlier_x is None else outlier_x
        if outlier_inside:
            ox = med
        body.append(
            '    <circle data-outlier="%s" data-x="%s" cx="%g" cy="%g" r="4" '
            'fill="rgba(45,49,66,0.55)" stroke="#4f5d75"/>'
            % (name, ov, ox, cy)
        )
    if "label" not in omit:
        body.append(
            '    <text data-name="%s" x="148" y="%g" text-anchor="end">%s</text>'
            % (name, cy + 4 if label_y is None else label_y,
               name if label is None else label)
        )
    return '  <g %s%s>\n%s\n  </g>\n' % (
        " ".join(attrs), (" " + extra) if extra else "", "\n".join(body)
    )


def tick(value, position=None, shown=None, declared=None, axis="x", extra=""):
    if position is None:
        position = x(value)
    bind = "" if declared == "omit" else \
        ' data-value="%s"' % (value if declared is None else declared)
    return (
        '  <text data-tick="%s"%s x="%g" y="440"%s>%s</text>\n'
        % (axis, bind, position, (" " + extra) if extra else "",
           ("%g" % value) if shown is None else shown)
    )


TICKS = tick(0) + tick(200) + tick(400)


def honest(*extra: str) -> str:
    return document(
        series("A", 20, 30, 40, 10, 50, 80),
        series("B", 40, 60, 90, 20, 120, 160, focal=True, outliers=(180,)),
        series("C", 15, 22, 28, 8, 40, 240),
        TICKS,
        *extra,
    )


def prepend_style(css: str) -> str:
    return honest().replace("<svg ", "<style>%s</style>\n<svg " % css, 1)


A_LABEL = '<text data-name="A" x="148" y="84" text-anchor="end">A</text>'
A_BOX = 'data-role="box" x="200"'

AUTH_G = '<g data-name="Auth"'
SVG_OPEN = '<svg viewBox="0 0 1000 500"'
AUTH_BOX = ('<rect data-role="box" x="196" y="64.0" width="20" height="32" rx="2" '
            'fill="rgba(45,49,66,0.15)" stroke="#4f5d75" stroke-width="1"/>')
AUTH_LABEL = ('<text data-name="Auth" x="148" y="84" fill="#2d3142" font-size="11" '
              'font-weight="600" font-family="\'Geist\', sans-serif" text-anchor="end">Auth</text>')
CHECKOUT_BOX = ('<rect data-role="box" x="320" y="200.0" width="240" height="32" '
                'rx="2" fill="rgba(191,69,32,0.12)" stroke="#bf4520"')
AUTH_MEDIAN = ('<line data-role="median" x1="204" y1="64.0" x2="204" y2="96.0" '
               'stroke="#2d3142" stroke-width="1.5"/>')
AUTH_WHISKER_LO = ('<line data-role="whisker-lo" x1="184" y1="80" x2="196" y2="80" '
                   'stroke="rgba(45,49,66,0.55)" stroke-width="1"/>')
AUTH_WHISKER_HI = ('<line data-role="whisker-hi" x1="216" y1="80" x2="240" y2="80" '
                   'stroke="rgba(45,49,66,0.55)" stroke-width="1"/>')
AUTH_CAP = ('<line data-role="cap" x1="184" y1="72" x2="184" y2="88" '
            'stroke="rgba(45,49,66,0.55)" stroke-width="1"/>')


def shipped_with(*swaps: tuple, index: int = 0) -> str:
    """A shipped example with each (old, new) swap applied exactly once."""
    source = SHIPPED[index].read_text(encoding="utf-8")
    for old, new in swaps:
        assert source.count(old) == 1, "fixture anchor %r is not unique" % old
        source = source.replace(old, new)
    return source


def auth_fill(paint: str) -> tuple:
    return AUTH_BOX, AUTH_BOX.replace('fill="rgba(45,49,66,0.15)"', paint, 1)


def styled(css: str) -> tuple:
    return "  </style>", "    %s\n  </style>" % css


def document(*blocks: str) -> str:
    return HEAD + "".join(blocks) + TAIL


class Harness:
    def __init__(self):
        self.failures = 0
        self.count = 0
        self.dir = Path(tempfile.mkdtemp(prefix="box-plot-fixtures-"))

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def path_for(self, name: str) -> Path:
        return self.dir / name

    def run(self, source: str, name: str = "example-box-plot-fixture.html") -> list:
        path = self.path_for(name)
        path.write_text(source, encoding="utf-8")
        try:
            return verify.check(path)
        except Exception as error:  # pragma: no cover - the checker must not raise
            return ["<exception> %s: %s" % (type(error).__name__, error)]

    def check(self, title: str, ok: bool, detail: str = "") -> None:
        self.count += 1
        if ok:
            print("ok    %s" % title)
            return
        self.failures += 1
        print("FAIL  %s" % title)
        if detail:
            print("      %s" % detail)

    def expect_clean(self, title: str, source: str, **kw) -> None:
        findings = self.run(source, **kw)
        self.check(title, findings == [], "findings=%s" % findings)

    def expect_findings(self, title: str, source: str, n: int, needle: str,
                        **kw) -> None:
        findings = self.run(source, **kw)
        ok = len(findings) == n and any(needle in item for item in findings)
        self.check(
            title, ok,
            "expected %d finding(s) containing %r; got %s"
            % (n, needle, findings),
        )

    def expect_named(self, title: str, source: str, needle: str, **kw) -> None:
        findings = self.run(source, **kw)
        self.check(
            title,
            bool(findings) and any(needle in item for item in findings),
            "expected at least one finding containing %r; got %s"
            % (needle, findings),
        )

    def expect_out_of_scope(self, title: str, source: str, name: str) -> None:
        path = self.path_for(name)
        path.write_text(
            "<!DOCTYPE html><html><body>%s</body></html>" % source,
            encoding="utf-8",
        )
        findings = verify.check(path)
        detected = verify.looks_like_box_plot(path, path.read_text(encoding="utf-8"))
        self.check(
            title,
            findings == [] and not detected,
            "detected=%s findings=%s" % (detected, findings),
        )


def main() -> int:
    h = Harness()
    try:
        return run_cases(h)
    finally:
        h.close()


def run_cases(h: Harness) -> int:
    for css, expected in (
        ("", False),
        (r".b\6fx { fill: red; }", True),
        (r'.box { content: "\62"; }', False),
        (r'.box { content: "\62"; } .b\6fx { fill: red; }', True),
        ("\\", False),
    ):
        h.check("selector escape detection for %r" % css,
                verify.selector_has_escape(css) == expected)

    h.check(
        "selector escape scan matches the original regex on short inputs",
        all(verify.selector_has_escape(css)
            == any("\\" in match.group(1)
                   for match in re.finditer(r"([^{}]+)\{", css))
            for length in range(7)
            for chars in itertools.product("a\\{}", repeat=length)
            for css in ("".join(chars),)),
    )

    try:
        result = subprocess.run(
            [sys.executable, "-c",
             "import sys; sys.path.insert(0, %r); "
             "verify = __import__('verify-box-plot'); "
             "assert not verify.selector_has_escape('.box {' + "
             "'color: red;' * 20000 + '}')" % str(ROOT / "scripts")],
            capture_output=True, text=True, timeout=10,
        )
        h.check("20,000 declarations scan within 10 seconds",
                result.returncode == 0, result.stderr.strip())
    except subprocess.TimeoutExpired:
        h.check("20,000 declarations scan within 10 seconds", False,
                "selector escape scan timed out")
    for path in SHIPPED:
        h.check("shipped %s exists" % path.name, path.is_file())
        parsed_document = verify.SelectorDocument(verify.blank_comments(path.read_text(encoding="utf-8")))
        positions = []
        original_matches = verify.css_matches

        def recording_matches(tag, tokens, chain, rules, at=None):
            positions.append((tag, at))
            return original_matches(tag, tokens, chain, rules, at)

        verify.css_matches = recording_matches
        try:
            findings = verify.check(path)
        finally:
            verify.css_matches = original_matches
        h.check(
            "every selector offset in shipped %s aligns with its parsed element" % path.name,
            bool(positions) and all(at in parsed_document.nodes and parsed_document.nodes[at][0] == tag
                                    for tag, at in positions),
            "unmapped positions=%s" % [(tag, at) for tag, at in positions
                                       if at not in parsed_document.nodes
                                       or parsed_document.nodes[at][0] != tag],
        )
        h.check(
            "shipped %s is clean" % path.name,
            findings == [],
            "findings=%s" % findings,
        )

    h.expect_clean("an honest synthetic box plot passes", honest())

    h.expect_findings(
        "a median drawn off q2 is one finding",
        honest().replace(
            series("B", 40, 60, 90, 20, 120, 160, focal=True, outliers=(180,)),
            series("B", 40, 60, 90, 20, 120, 160, focal=True, outliers=(180,),
                   q2_x=x(60) + 12),
            1,
        ),
        1, "median line",
    )

    h.expect_named(
        "a box whose right edge is not q3 is a finding",
        honest().replace(
            series("A", 20, 30, 40, 10, 50, 80),
            series("A", 20, 30, 40, 10, 50, 80, q3_x=x(40) + 20),
            1,
        ),
        "right edge",
    )

    h.expect_findings(
        "a low whisker that misses wlo is one finding",
        honest().replace(
            series("A", 20, 30, 40, 10, 50, 80),
            series("A", 20, 30, 40, 10, 50, 80, wlo_x=x(10) + 16),
            1,
        ),
        1, "low whisker",
    )

    h.expect_findings(
        "an outlier declared inside the whiskers is one finding",
        document(
            series("A", 20, 30, 40, 10, 50, 80),
            series("B", 40, 60, 90, 20, 120, 160, focal=True, outliers=(80,)),
            series("C", 15, 22, 28, 8, 40, 240),
            TICKS,
        ),
        1, "inside the whiskers",
    )

    h.expect_findings(
        "a second accent series is one finding",
        document(
            series("A", 20, 30, 40, 10, 50, 80, focal=True),
            series("B", 40, 60, 90, 20, 120, 160, focal=True),
            series("C", 15, 22, 28, 8, 40, 240),
            TICKS,
        ),
        1, "at most one focal",
    )

    h.expect_findings(
        "q2 greater than q3 is one finding",
        document(
            series("A", 20, 45, 40, 10, 50, 80),
            series("B", 40, 60, 90, 20, 120, 160, focal=True),
            series("C", 15, 22, 28, 8, 40, 240),
            TICKS,
        ),
        1, "ordered",
    )

    h.expect_named(
        "a transform on a box is a finding",
        honest().replace(
            series("A", 20, 30, 40, 10, 50, 80),
            series("A", 20, 30, 40, 10, 50, 80, extra='transform="translate(8,0)"'),
            1,
        ),
        "positions a mark",
    )

    h.expect_findings(
        "an outlier outside the whiskers but inside the Tukey fence is one finding",
        honest().replace(
            series("B", 40, 60, 90, 20, 120, 160, focal=True, outliers=(180,)),
            series("B", 40, 60, 90, 20, 120, 160, focal=True, outliers=(150,)),
            1,
        ),
        1, "Tukey fences",
    )

    h.expect_findings(
        "a whisker that reaches past the Tukey fence is one finding",
        honest().replace(
            series("A", 20, 30, 40, 10, 50, 80),
            series("A", 20, 30, 40, 10, 75, 80),
            1,
        ),
        1, "reach past the Tukey fences",
    )

    h.expect_findings(
        "a slanted median whose second end misses q2 is one finding",
        honest().replace(
            series("A", 20, 30, 40, 10, 50, 80),
            series("A", 20, 30, 40, 10, 50, 80, median_x2=x(30) + 40),
            1,
        ),
        1, "median line",
    )

    h.expect_findings(
        "a high whisker detached from the box is one finding",
        honest().replace(
            '<line data-role="whisker-hi" x1="%g" y1="80"' % x(40),
            '<line data-role="whisker-hi" x1="%g" y1="80"' % (x(40) + 10),
            1,
        ),
        1, "high whisker's box end",
    )

    h.expect_findings(
        "a whisker drawn on another row is one finding",
        honest().replace(
            'x2="%g" y2="80" stroke="rgba(45,49,66,0.55)"' % x(50),
            'x2="%g" y2="160" stroke="rgba(45,49,66,0.55)"' % x(50),
            1,
        ),
        1, "off the row centre",
    )

    h.expect_clean(
        "series wrapped in a plain <g> are all still read",
        document(
            "  <g class=\"series\">\n",
            series("A", 20, 30, 40, 10, 50, 80),
            series("B", 40, 60, 90, 20, 120, 160, focal=True, outliers=(180,)),
            series("C", 15, 22, 28, 8, 40, 240),
            "  </g>\n",
            TICKS,
        ),
    )

    h.expect_named(
        "a wrapped series is not dropped from the checks",
        document(
            "  <g class=\"series\">\n",
            series("A", 20, 30, 40, 10, 50, 80, q3_x=x(40) + 20),
            series("B", 40, 60, 90, 20, 120, 160, focal=True, outliers=(180,)),
            series("C", 15, 22, 28, 8, 40, 240),
            series("D", 12, 18, 24, 6, 36, 320),
            "  </g>\n",
            TICKS,
        ),
        "series 'A' the box's right edge",
    )

    h.expect_named(
        "an inline style width on a box is a finding",
        honest().replace(
            'width="40" height="32" fill="%s"' % INK,
            'width="40" height="32" style="width: 60px" fill="%s"' % INK,
            1,
        ),
        "the width property",
    )

    h.expect_findings(
        "a <style> rule sizing rect is one finding",
        honest().replace("<svg ", "<style>rect { width: 300px; }</style>\n<svg ", 1),
        1, "box-size",
    )

    h.expect_clean(
        "a <style> rule sizing only the <svg> is not a finding",
        honest().replace("<svg ", "<style>svg { width: 100%; }</style>\n<svg ", 1),
    )

    h.expect_findings(
        "a label that names another series is one finding",
        honest().replace(
            series("A", 20, 30, 40, 10, 50, 80),
            series("A", 20, 30, 40, 10, 50, 80, label="C"),
            1,
        ),
        1, "must name the series",
    )

    h.expect_findings(
        "a label parked beside another row is one finding",
        honest().replace(
            series("A", 20, 30, 40, 10, 50, 80),
            series("A", 20, 30, 40, 10, 50, 80, label_y=164),
            1,
        ),
        1, "off its row",
    )

    h.expect_findings(
        "a series with no bound label is one finding",
        honest().replace(
            series("A", 20, 30, 40, 10, 50, 80),
            series("A", 20, 30, 40, 10, 50, 80, omit={"label"}),
            1,
        ),
        1, "bound category labels",
    )

    for accent in (ACCENT_FILL, "rgba(240,138,89,0.12)"):
        h.expect_findings(
            "a second box with an accent fill %s and muted stroke is one finding"
            % accent,
            honest().replace(
                series("A", 20, 30, 40, 10, 50, 80),
                series("A", 20, 30, 40, 10, 50, 80, box_fill=accent),
                1,
            ),
            1, "at most one focal",
        )

    h.expect_findings(
        "an accent outlier on a muted series is one finding",
        honest().replace(
            series("C", 15, 22, 28, 8, 40, 240),
            series("C", 15, 22, 28, 8, 40, 240, outliers=(60,)).replace(
                'fill="rgba(45,49,66,0.55)" stroke="#4f5d75"/>',
                'fill="rgba(191,69,32,0.55)" stroke="#bf4520"/>'),
            1,
        ),
        1, "at most one focal",
    )

    h.expect_findings(
        "a declared outlier with no data-x is one finding",
        honest().replace('data-outlier="B" data-x="180" ', 'data-outlier="B" ', 1),
        1, "no data-x",
    )

    h.expect_findings(
        "a tick that prints the wrong number is one finding",
        honest().replace(tick(200), tick(200, shown="350"), 1),
        1, "prints",
    )

    h.expect_findings(
        "a data-tick=y label is one finding",
        honest() + tick(0, axis="y"),
        1, 'data-tick="y"' if False else "label rail",
    )

    h.expect_findings(
        "two series sharing a name is one finding",
        document(
            series("A", 20, 30, 40, 10, 50, 80),
            series("A", 40, 60, 90, 20, 120, 160, focal=True),
            series("C", 15, 22, 28, 8, 40, 240),
            TICKS,
        ),
        1, "share data-name",
    )

    h.expect_findings(
        "two series is fail-closed",
        document(
            series("A", 20, 30, 40, 10, 50, 80),
            series("B", 40, 60, 90, 20, 120, 160, focal=True),
            TICKS,
        ),
        1, "2 verifiable",
    )

    h.expect_named(
        "a missing median is a finding",
        document(
            series("A", 20, 30, 40, 10, 50, 80, omit={"median"}),
            series("B", 40, 60, 90, 20, 120, 160, focal=True),
            series("C", 15, 22, 28, 8, 40, 240),
            series("D", 12, 18, 24, 6, 36, 320),
            TICKS,
        ),
        "median",
    )

    h.expect_findings(
        "a data-outlier circle outside its series group is one finding",
        honest().replace(
            "</svg>",
            '  <circle data-outlier="B" data-x="300" cx="760" cy="160" r="4"/>\n'
            "</svg>",
            1,
        ),
        1, "not inside that",
    )

    b_dot = (
        '    <circle data-outlier="B" data-x="180" cx="%g" cy="160" r="4" '
        'fill="rgba(45,49,66,0.55)" stroke="#4f5d75"/>' % x(180)
    )
    h.expect_findings(
        "outliers moved into their own layer are one finding",
        honest().replace(b_dot + "\n", "").replace(
            "</svg>",
            '<g class="outliers">\n%s\n</g>\n</svg>'
            % b_dot.replace('data-x="180"', 'data-x="300"'),
            1,
        ),
        1, "not inside that",
    )

    h.expect_findings(
        "a :nth-child size rule reaches a box",
        prepend_style('g[data-name="A"] > :nth-child(6) { width: 300px }'),
        1, "box-size",
    )
    h.expect_findings(
        "a :not() size rule with no typed subject reaches a box",
        prepend_style("[data-q1] :not(text):not(line):not(circle) { width: 300px }"),
        1, "box-size",
    )
    h.expect_findings(
        "a backslash escape in a selector is one finding",
        prepend_style(r"r\000065ct { width: 300px }"),
        1, "backslash",
    )
    h.expect_findings(
        "a CSS comment hiding a width rule is one finding",
        prepend_style("rect{/**/width:300px}"),
        1, "box-size",
    )
    h.expect_findings(
        "a CSS comment hiding a transform is one finding",
        prepend_style("rect{/**/transform:translateX(100px)}"),
        1, "positions a mark",
    )
    h.expect_named(
        "an inline style comment hiding a width is a finding",
        honest().replace(
            'width="40" height="32" fill="%s"' % INK,
            'width="40" height="32" style="/**/width:300px" fill="%s"' % INK,
            1,
        ),
        "the width property",
    )
    h.expect_named(
        "a backslash escape in an inline style is a finding",
        honest().replace(
            'width="40" height="32" fill="%s"' % INK,
            'width="40" height="32" style="width:\\33 00px" fill="%s"' % INK,
            1,
        ),
        "backslash",
    )
    h.expect_findings(
        "a stylesheet link other than the font link is one finding",
        honest().replace(
            "<svg ",
            '<link rel="stylesheet" href="data:text/css,rect%7Bwidth:300px%7D">\n'
            "<svg ",
            1,
        ),
        1, "stylesheet link",
    )
    h.expect_clean(
        "the Google font stylesheet link is not a finding",
        honest().replace(
            "<svg ",
            '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?'
            'family=Geist&display=swap">\n<svg ',
            1,
        ),
    )
    h.expect_findings(
        "a <set> inside the figure is one finding",
        honest().replace(
            "    <rect %s" % A_BOX,
            '    <set attributeName="width" to="300"/>\n    <rect %s' % A_BOX,
            1,
        ),
        1, "<set>",
    )
    h.expect_findings(
        "an <animate> inside the figure is one finding",
        honest().replace(
            "</svg>",
            '  <animate attributeName="x" to="120"/>\n</svg>',
            1,
        ),
        1, "<animate>",
    )

    h.expect_findings(
        "dx/dy on a bound label is one finding",
        honest().replace(A_LABEL, A_LABEL.replace(" y=", ' dy="136" y=', 1), 1),
        1, "dx/dy",
    )
    h.expect_findings(
        "a positioned tspan in a bound label is one finding",
        honest().replace(
            A_LABEL,
            '<text data-name="A" x="148" y="84" text-anchor="end">'
            '<tspan y="220">A</tspan></text>',
            1,
        ),
        1, "<tspan>",
    )
    h.expect_clean(
        "an unpositioned tspan in a bound label is not a finding",
        honest().replace(
            A_LABEL,
            '<text data-name="A" x="148" y="84" text-anchor="end">'
            "<tspan>A</tspan></text>",
            1,
        ),
    )
    h.expect_findings(
        "a label drawn off the label rail is one finding",
        honest().replace(A_LABEL, A_LABEL.replace('x="148"', 'x="-500"', 1), 1),
        1, "label rail",
    )
    h.expect_findings(
        "a hidden bound label is one finding",
        honest().replace(
            A_LABEL,
            A_LABEL.replace("<text ", '<text opacity="0" ', 1)
            + '<text x="148" y="84">Catalog</text>',
            1,
        ),
        1, "hides its bound label",
    )

    h.expect_findings(
        "an inline accent fill on a muted box is one finding",
        honest().replace(
            'x="200" y="64" width="40" height="32" fill="%s"' % INK,
            'x="200" y="64" width="40" height="32" style="fill:#bf4520" fill="%s"'
            % INK,
            1,
        ),
        1, "at most one focal",
    )
    h.expect_findings(
        "a class rule painting a muted box with the accent is one finding",
        prepend_style(".hot{fill:#bf4520}").replace(
            A_BOX, 'data-role="box" class="hot" x="200"', 1),
        1, "at most one focal",
    )
    for accent in ("#bf4520ff", "rgb(191,69,32)"):
        h.expect_findings(
            "accent fill %s on a muted box is one finding" % accent,
            honest().replace(
                series("A", 20, 30, 40, 10, 50, 80),
                series("A", 20, 30, 40, 10, 50, 80, box_fill=accent),
                1,
            ),
            1, "at most one focal",
        )
    h.expect_findings(
        "an accent fill on the paper underlay is one finding",
        honest().replace(
            "    <rect %s" % A_BOX,
            '    <rect x="200" y="64" width="40" height="32" fill="#bf4520"/>\n'
            "    <rect %s" % A_BOX,
            1,
        ),
        1, "at most one focal",
    )
    h.expect_findings(
        "an accent stroke on the median is one finding",
        honest().replace(
            'data-role="median" x1="220" y1="64" x2="220" y2="96" stroke="#2d3142"',
            'data-role="median" x1="220" y1="64" x2="220" y2="96" stroke="#bf4520"',
            1,
        ),
        1, "at most one focal",
    )

    block = series("A", 20, 30, 40, 10, 50, 80)
    h.expect_findings(
        "a nested svg viewport shifting a series is one finding",
        honest().replace(
            block, '<svg x="120" overflow="visible">\n%s</svg>\n' % block, 1),
        1, "nested <svg>",
    )
    h.expect_findings(
        "a <use> shifting a series is one finding",
        honest().replace("</svg>", '  <use href="#auth" x="120"/>\n</svg>', 1),
        1, "<use>",
    )
    hidden = block.replace("<g ", '<g id="auth" ', 1)
    drawn = block.replace(' data-q1="20"', "", 1)
    stashed = honest().replace(
        block, "<defs>\n%s</defs>\n%s" % (hidden, drawn), 1)
    h.expect_named(
        "a series stashed in <defs> is a finding",
        stashed, "non-rendering",
    )
    h.expect_named(
        "a series stashed in <defs> after a self-closing <mask/> is a finding",
        honest().replace(
            block, "<defs>\n<mask/>\n%s</defs>\n%s" % (hidden, drawn), 1),
        "non-rendering",
    )
    h.expect_named(
        "a drawn copy with no data-q1 is a finding",
        stashed, "outside every series",
    )

    h.expect_findings(
        "a second median off q2 is one finding",
        honest().replace(
            'data-role="median" x1="220" y1="64" x2="220" y2="96" '
            'stroke="#2d3142" stroke-width="1.5"/>',
            'data-role="median" x1="220" y1="64" x2="220" y2="96" '
            'stroke="#2d3142" stroke-width="1.5"/>\n'
            '    <line data-role="median" x1="500" y1="64" x2="500" y2="96" '
            'stroke="#2d3142" stroke-width="1.5"/>',
            1,
        ),
        1, "median line",
    )
    h.expect_findings(
        "a cap off the whisker end is one finding",
        honest().replace(
            '    <line data-role="whisker-hi" x1="240" y1="80" x2="260" y2="80" '
            'stroke="rgba(45,49,66,0.55)" stroke-width="1"/>',
            '    <line data-role="whisker-hi" x1="240" y1="80" x2="260" y2="80" '
            'stroke="rgba(45,49,66,0.55)" stroke-width="1"/>\n'
            '    <line data-role="cap" x1="800" y1="72" x2="800" y2="88" '
            'stroke="#4f5d75"/>',
            1,
        ),
        1, "cap",
    )
    h.expect_findings(
        "an unbound circle inside a series is one finding",
        honest().replace(
            A_LABEL,
            '    <circle cx="300" cy="80" r="4" fill="#4f5d75"/>\n    ' + A_LABEL,
            1,
        ),
        1, "paper mask",
    )
    papered = honest().replace(
        "  <g ", '  <rect width="100%" height="100%" fill="#f5f5f5"/>\n  <g ', 1)
    mask = '<circle cx="520" cy="160" r="4" fill="#f5f5f5"/>\n    '
    h.expect_clean(
        "a paper mask on a bound outlier is not a finding",
        papered.replace('<circle data-outlier="B"', mask + '<circle data-outlier="B"', 1),
    )
    h.expect_findings(
        "a paper mask repainted by an inline style is one finding",
        papered.replace(
            '<circle data-outlier="B"',
            mask.replace("/>", ' style="fill:#4f5d75"/>', 1) + '<circle data-outlier="B"',
            1,
        ),
        1, "paper mask",
    )
    h.expect_findings(
        "an <animateColor> inside the figure is one finding",
        honest().replace(
            "</svg>", '  <animateColor attributeName="fill" to="#bf4520"/>\n</svg>', 1),
        1, "<animatecolor>",
    )
    h.expect_findings(
        "an accent fill inherited from a muted series group is one finding",
        honest().replace(block, block.replace("<g ", '<g fill="#bf4520" ', 1), 1),
        1, "at most one focal",
    )
    h.expect_findings(
        "an accent path inside a muted series is one finding",
        honest().replace(
            A_LABEL, '<path d="M200 64h40v32h-40z" fill="#bf4520"/>\n    ' + A_LABEL, 1),
        1, "at most one focal",
    )
    h.expect_findings(
        "a paper mask inheriting a group stroke is one finding",
        papered.replace(
            '<circle data-outlier="B"', mask + '<circle data-outlier="B"', 1,
        ).replace('<g data-name="B"', '<g stroke="#4f5d75" data-name="B"', 1),
        1, "paper mask",
    )
    h.expect_findings(
        "a paper mask inheriting a wrapper stroke is one finding",
        papered.replace(
            '<circle data-outlier="B"', mask + '<circle data-outlier="B"', 1,
        ).replace('  <g data-name="B"', '  <g stroke="#4f5d75">\n  <g data-name="B"', 1
        ).replace("</svg>", "  </g>\n</svg>", 1),
        1, "paper mask",
    )
    h.expect_findings(
        "a hidden tspan inside a bound label is one finding",
        honest().replace(
            A_LABEL,
            '<text data-name="A" x="148" y="84" text-anchor="end">'
            '<tspan opacity="0">A</tspan></text>',
            1,
        ),
        1, "hides its bound label",
    )
    h.expect_findings(
        "a descendant class rule painting a muted series with the accent is one finding",
        prepend_style(".hot rect{fill:#bf4520}").replace(
            block, block.replace("<g ", '<g class="hot" ', 1), 1),
        1, "at most one focal",
    )
    h.expect_findings(
        "a polygon class rule painting a muted series with the accent is one finding",
        prepend_style("polygon.hot{fill:#bf4520}").replace(
            A_LABEL,
            '<polygon class="hot" points="200,64 240,64 240,96"/>\n    ' + A_LABEL,
            1,
        ),
        1, "at most one focal",
    )
    h.expect_findings(
        "a cap on the whisker end but off its row is one finding",
        honest().replace(
            A_LABEL,
            '<line data-role="cap" x1="260" y1="200" x2="260" y2="216" '
            'stroke="#4f5d75"/>\n    ' + A_LABEL,
            1,
        ),
        1, "cap runs",
    )

    h.expect_out_of_scope(
        "the parent scatter is not a box plot",
        "<svg role='img'><title>t</title><desc>A scatter of latency against "
        "errors.</desc>"
        '<circle cx="200" cy="200" r="5" fill="rgba(45,49,66,0.20)"/>'
        "</svg>",
        "example-scatter-fixture.html",
    )

    a_block = series("A", 20, 30, 40, 10, 50, 80)
    h.expect_findings(
        "a second box rect in a series is one finding",
        honest().replace(
            A_LABEL,
            '<rect data-role="box" x="200" y="64" width="160" height="32" '
            'fill="rgba(45,49,66,0.06)" stroke="#4f5d75"/>\n    ' + A_LABEL,
            1,
        ),
        1, "data-role=box marks",
    )
    h.expect_findings(
        "a second whisker-hi in a series is one finding",
        honest().replace(
            A_LABEL,
            '<line data-role="whisker-hi" x1="240" y1="80" x2="400" y2="80" '
            'stroke="rgba(45,49,66,0.55)" stroke-width="1"/>\n    ' + A_LABEL,
            1,
        ),
        1, "data-role=whisker-hi marks",
    )
    h.expect_named(
        "bound marks wrapped in <defs> inside a visible series are a finding",
        honest().replace(
            a_block,
            a_block.replace('    <line data-role="whisker-lo"',
                            '    <defs>\n    <line data-role="whisker-lo"', 1)
            .replace("    " + A_LABEL, "    </defs>\n    " + A_LABEL, 1),
            1,
        ),
        "non-rendering container",
    )
    shared = prepend_style(".series.focal rect{fill:#bf4520}")
    for group in ('<g data-name="A"', '<g data-name="C"'):
        shared = shared.replace(group, group.replace("<g ", '<g class="series" '), 1)
    h.expect_clean(
        "a compound class rule does not paint groups carrying only one of its classes",
        shared.replace('<g data-name="B"', '<g class="series focal" data-name="B"', 1),
    )
    h.expect_findings(
        "a compound class rule painting a second series is one finding",
        shared.replace('<g class="series" data-name="A"',
                       '<g class="series focal" data-name="A"', 1),
        1, "at most one focal",
    )
    for rule in ("rect.hot:not(.muted){fill:#bf4520}", "rect:is(.hot){fill:#bf4520}"):
        h.expect_named(
            "a %s rule painting a muted box is a finding" % rule.split("{")[0],
            prepend_style(rule).replace(A_BOX, 'class="hot" ' + A_BOX, 1),
            "at most one focal",
        )
    h.expect_clean(
        "a stroked sibling group does not repaint a paper mask",
        papered.replace(
            '<circle data-outlier="B"', mask + '<circle data-outlier="B"', 1,
        ).replace(
            '    <line data-role="whisker-lo" x1="200"',
            '    <g stroke="#4f5d75"><line data-role="whisker-lo" x1="200"', 1,
        ).replace(
            'x2="240" y2="160" stroke="rgba(45,49,66,0.55)" stroke-width="1"/>',
            'x2="240" y2="160" stroke="rgba(45,49,66,0.55)" stroke-width="1"/></g>', 1,
        ),
    )
    for radius, change in (("missing", ""), ("zero", ' r="0"')):
        h.expect_findings(
            "a bound outlier with a %s radius is one finding" % radius,
            re.sub(r'(<circle data-outlier="B"[^>]*?) r="4"', r"\1" + change,
                   honest(), count=1),
            1, "positive radius",
        )
    stroked_root = papered.replace(
        '<circle data-outlier="B"', mask + '<circle data-outlier="B"', 1,
    ).replace("<svg viewBox", '<svg stroke="#4f5d75" viewBox', 1)
    h.expect_clean(
        "a series group's stroke=\"none\" overrides a root stroke on a paper mask",
        stroked_root.replace('<g data-name="B"', '<g stroke="none" data-name="B"', 1),
    )
    h.expect_findings(
        "a root stroke reaching a paper mask with no override is one finding",
        stroked_root,
        1, "paper mask",
    )
    h.expect_findings(
        "a class rule painting stroke:none on a series' rects does not "
        "override a root stroke on a paper mask",
        stroked_root.replace("  <g ", "  <style>.hot rect{stroke:none}</style>\n  <g ", 1
        ).replace('<g data-name="B"', '<g class="hot" data-name="B"', 1),
        1, "paper mask",
    )
    outer_stroke = papered.replace(
        '<circle data-outlier="B"', mask + '<circle data-outlier="B"', 1,
    ).replace('  <g data-name="B"', '  <g class="outer">\n  <g stroke="none" data-name="B"', 1
    ).replace("</svg>", "  </g>\n</svg>", 1)
    h.expect_clean(
        "stroke=\"none\" on a series overrides a class stroke on an outer group",
        outer_stroke.replace("  <g ", "  <style>.outer{stroke:#4f5d75}</style>\n  <g ", 1),
    )
    h.expect_findings(
        "a class rule stroking circles under an outer group reaches a paper mask "
        "through an inner stroke=\"none\"",
        outer_stroke.replace(
            "  <g ", "  <style>.outer circle{stroke:#4f5d75}</style>\n  <g ", 1),
        1, "paper mask",
    )
    h.expect_findings(
        "a class rule stroking groups under an outer group reaches a paper mask",
        papered.replace(
            '<circle data-outlier="B"', mask + '<circle data-outlier="B"', 1,
        ).replace('  <g data-name="B"', '  <g class="outer">\n  <g data-name="B"', 1
        ).replace("</svg>", "  </g>\n</svg>", 1
        ).replace("  <g ", "  <style>.outer g{stroke:#4f5d75}</style>\n  <g ", 1),
        1, "paper mask",
    )

    h.expect_findings(
        "a class selector listed after a type-only one still repaints a paper mask",
        papered.replace(
            '<circle data-outlier="B"',
            mask.replace("<circle ", '<circle class="m" ', 1) + '<circle data-outlier="B"', 1,
        ).replace("  <g ", "  <style>line, .m{stroke:#4f5d75}</style>\n  <g ", 1),
        1, "paper mask",
    )

    h.expect_clean(
        "a leaf-shape class rule (rect.m) cannot paint a paper mask circle with class m",
        papered.replace(
            '<circle data-outlier="B"',
            mask.replace("<circle ", '<circle class="m" ', 1) + '<circle data-outlier="B"', 1,
        ).replace("  <g ", "  <style>rect.m{stroke:#4f5d75}</style>\n  <g ", 1),
    )
    h.expect_clean(
        "a leaf-shape class rule (line.m) cannot paint a paper mask circle with class m",
        papered.replace(
            '<circle data-outlier="B"',
            mask.replace("<circle ", '<circle class="m" ', 1) + '<circle data-outlier="B"', 1,
        ).replace("  <g ", "  <style>line.m{stroke:#4f5d75}</style>\n  <g ", 1),
    )
    h.expect_clean(
        "a type-only rule on a leaf shape (rect) cannot paint a paper mask circle",
        papered.replace(
            '<circle data-outlier="B"', mask + '<circle data-outlier="B"', 1,
        ).replace("  <g ", "  <style>rect{stroke:#2d3142}</style>\n  <g ", 1),
    )
    h.expect_clean(
        "a type-only rule on a leaf shape (line) cannot paint a paper mask circle",
        papered.replace(
            '<circle data-outlier="B"', mask + '<circle data-outlier="B"', 1,
        ).replace("  <g ", "  <style>line{stroke:#2d3142}</style>\n  <g ", 1),
    )
    h.expect_clean(
        "a leaf-shape accent rule on the focal series rect leaves a paper mask clean",
        papered.replace(
            '<circle data-outlier="B"', mask + '<circle data-outlier="B"', 1,
        ).replace("  <g ", '  <style>[data-name="Checkout"] rect{stroke:var(--color-accent)}</style>\n  <g ', 1),
    )
    h.expect_clean(
        "a type-only rule on a type this figure never uses cannot paint a paper mask",
        papered.replace(
            '<circle data-outlier="B"', mask + '<circle data-outlier="B"', 1,
        ).replace("  <g ", '  <style>symbol{stroke:#bf4520}</style>\n  <g ', 1),
    )
    h.expect_clean(
        "a type-only rule that does select the mask paints it paper",
        papered.replace(
            '<circle data-outlier="B"',
            mask.replace(' fill="#f5f5f5"', "", 1) + '<circle data-outlier="B"', 1,
        ).replace("  <g ", '  <style>circle{fill:#f5f5f5}</style>\n  <g ', 1),
    )
    h.expect_clean(
        "a `g g` rule above a top-level series cannot stroke its own paper "
        "masks",
        papered.replace(
            '<circle data-outlier="B"', mask + '<circle data-outlier="B"', 1,
        ).replace("  <g ", '  <style>g g{stroke:#4f5d75}</style>\n  <g ', 1),
    )
    h.expect_clean(
        "an `svg svg` rule matches nothing in a single-SVG figure, so it "
        "cannot stroke a paper mask",
        papered.replace(
            '<circle data-outlier="B"', mask + '<circle data-outlier="B"', 1,
        ).replace("  <g ", '  <style>svg svg{stroke:#4f5d75}</style>\n  <g ', 1),
    )
    h.expect_findings(
        "a `g g` rule that does select the series group strokes its paper "
        "mask",
        papered.replace(
            '<circle data-outlier="B"', mask + '<circle data-outlier="B"', 1,
        ).replace('  <g data-name="B"', '  <g class="outer">\n  <g data-name="B"', 1
        ).replace("</svg>", "  </g>\n</svg>", 1
        ).replace("  <g ", '  <style>g g{stroke:#4f5d75}</style>\n  <g ', 1),
        1, "paper mask",
    )

    # The accent and visibility as a browser resolves them, on the shipped
    # example's muted Auth series: var(), hsl(), id and attribute selectors,
    # and display/visibility/opacity on the series or a mark.
    for title, swaps in (
        ("an inline var(--color-accent) fill",
         [(AUTH_BOX, AUTH_BOX.replace("/>", ' style="fill:var(--color-accent)"/>'))]),
        ("a var() chained to the accent through another custom property",
         [auth_fill('fill="var(--color-focus)"'),
          ("--color-accent: #bf4520;",
           "--color-accent: #bf4520;\n      --color-focus: var(--color-accent);")]),
        ("an hsl() spelling of the accent", [auth_fill('fill="hsl(14,71%,44%)"')]),
        ("an hsla() spelling one rounding step off the accent",
         [auth_fill('fill="hsla(13, 72%, 43%, 0.12)"')]),
        ("a space-separated hsl() with a turn hue",
         [auth_fill('fill="hsl(0.0388turn 71% 44% / 0.12)"')]),
        ("an attribute selector", [styled('[data-name="Auth"] rect{fill:#bf4520}')]),
        ("an id selector",
         [styled("#auth rect{fill:#bf4520}"), (AUTH_G, '<g id="auth" data-name="Auth"')]),
        ("a descendant attribute selector",
         [styled('g[data-name="Auth"] [data-role="box"]{fill:#bf4520}')]),
        ("a prefix attribute selector painting var(--color-accent)",
         [styled('[data-name^="Au"] rect{stroke:var(--color-accent)}')]),
        # currentColor resolves to the element's inherited CSS `color` (#487 item 5).
        ("a stylesheet color:#bf4520 paired with stroke:currentColor",
         [styled('[data-name="Auth"]{color:#bf4520}[data-name="Auth"] rect{stroke:currentColor}')]),
        ("an inline style color:var(--color-accent) on the series group with stroke=\"currentColor\"",
         [(AUTH_G, '<g style="color:var(--color-accent)" data-name="Auth"'),
          (AUTH_BOX, AUTH_BOX.replace('stroke="#4f5d75"', 'stroke="currentColor"'))]),
        ("a color=\"#bf4520\" presentation attribute with inline style fill:currentColor",
         [(AUTH_BOX, AUTH_BOX.replace("/>", ' color="#bf4520" style="fill:currentColor"/>'))]),
        ("an accent color inherited from <svg> paired with stroke=\"currentColor\"",
         [('<svg viewBox="0 0 1000 500"', '<svg style="color:#bf4520" viewBox="0 0 1000 500"'),
          (AUTH_BOX, AUTH_BOX.replace('stroke="#4f5d75"', 'stroke="currentColor"'))]),
        ("an inherited stroke=\"currentColor\" on the series group paired with stylesheet color:#bf4520",
         [(AUTH_G, '<g stroke="currentColor" data-name="Auth"'),
          styled('[data-name="Auth"]{color:#bf4520}')]),
        ("a custom property resolving to currentColor paired with accent color",
         [auth_fill('fill="var(--color-cc)"'),
          ("--color-accent: #bf4520;",
           "--color-accent: #bf4520;\n      --color-cc: currentColor;"),
          styled('[data-name="Auth"]{color:var(--color-accent)}')]),
        ("a case-insensitive CURRENTCOLOR stroke paired with an hsl() accent color",
         [styled('[data-name="Auth"]{color:hsl(14,71%,44%)}[data-name="Auth"] rect{stroke:CURRENTCOLOR}')]),
        ("an <a> wrapper carrying color:#bf4520 around a stroke=\"currentColor\" box",
         [(AUTH_BOX, '<a style="color:#bf4520">'
           + AUTH_BOX.replace('stroke="#4f5d75"', 'stroke="currentColor"') + '</a>')]),
        ("a <switch> wrapper carrying color:#bf4520 around a stroke=\"currentColor\" box",
         [(AUTH_BOX, '<switch style="color:#bf4520">'
           + AUTH_BOX.replace('stroke="#4f5d75"', 'stroke="currentColor"') + '</switch>')]),
        ("an <a> wrapper carrying fill=\"currentColor\" around a box with color:#bf4520",
         [(AUTH_BOX, '<a fill="currentColor">'
           + AUTH_BOX.replace("/>", ' style="color:#bf4520"/>') + '</a>')]),
        ("a nested <g style=\"color:#bf4520\"> around a stroke=\"currentColor\" box",
         [(AUTH_BOX, '<g style="color:#bf4520">'
           + AUTH_BOX.replace('stroke="#4f5d75"', 'stroke="currentColor"') + '</g>')]),
        ("a page ancestor .frame{color:#bf4520} paired with stroke=\"currentColor\"",
         [styled(".frame{color:#bf4520}"),
          (AUTH_BOX, AUTH_BOX.replace('stroke="#4f5d75"', 'stroke="currentColor"'))]),
        ("a CSS backslash escape stroke:currentC\\olor paired with color:#bf4520",
         [styled('[data-name="Auth"]{color:#bf4520}[data-name="Auth"] rect{stroke:currentC\\olor}')]),
        ("a hex CSS escape stroke:cur\\72 entColor paired with color:#bf4520",
         [styled('[data-name="Auth"]{color:#bf4520}[data-name="Auth"] rect{stroke:cur\\72 entColor}')]),
        ("an escaped var() call stroke:v\\61 r(--color-cc) resolving to currentColor",
         [styled(':root{--color-cc:currentColor}[data-name="Auth"]{color:#bf4520}'
                 '[data-name="Auth"] rect{stroke:v\\61 r(--color-cc)}')]),
        ("a CSS comment inside a custom property --cc/* */:currentColor",
         [styled(':root{--cc/* */:currentColor}[data-name="Auth"]{color:#bf4520}'
                 '[data-name="Auth"] rect{stroke:var(--cc)}')]),
        ("a CSS comment inside var(/* */--c1) chaining to currentColor",
         [styled(':root{--c1:currentColor;--c2:var(/* */--c1)}[data-name="Auth"]{color:#bf4520}'
                 '[data-name="Auth"] rect{stroke:var(--c2)}')]),
        ("a CSS comment with a quote before currentColor in a custom property",
         [styled(':root{--cc: /* " */ currentColor;}[data-name="Auth"]{color:#bf4520}'
                 '[data-name="Auth"] rect{stroke:var(--cc)}')]),
        ("an inline HTML entity &#x63;urrentColor in a custom property",
         [(AUTH_G, '<g style="--cc: &#x63;urrentColor; color: #bf4520" data-name="Auth"'),
          (AUTH_BOX, AUTH_BOX.replace('stroke="#4f5d75"', 'stroke="var(--cc)"'))]),
        ("a presentation attribute stroke=\"var(/* */--cc)\" resolving to currentColor",
         [styled(':root{--cc:currentColor}[data-name="Auth"]{color:#bf4520}'),
          (AUTH_BOX, AUTH_BOX.replace('stroke="#4f5d75"', 'stroke="var(/* */--cc)"'))]),
        ("a color/* x */:#bf4520 rule in the same <style> as an escaped currentC\\olor",
         [styled('[data-name="Auth"]{color/* x */:#bf4520}[data-name="Auth"] rect{stroke:currentC\\olor}')]),
        ("a var(--missing, currentColor) fallback paired with accent color",
         [styled('[data-name="Auth"]{color:#bf4520 !important}'
                 '[data-name="Auth"] rect{stroke:var(--missing, currentColor) !important}')]),
        ("a <path> with inline color:#bf4520 and escaped fill:currentC\\olor",
         [(AUTH_BOX, AUTH_BOX
           + '<path d="M196 64 h20 v32 h-20 z" style="color:#bf4520;fill:currentC\\olor"/>')]),
        ("a sibling combinator rule setting color:#bf4520 with stroke=\"currentColor\"",
         [(AUTH_G, '<g class="x"></g>' + AUTH_G),
          styled('.x + [data-name="Auth"]{color:#bf4520}'),
          (AUTH_BOX, AUTH_BOX.replace('stroke="#4f5d75"', 'stroke="currentColor"'))]),
        ("an SVG <style> character reference stroke:&#99;urrentColor paired with color:#bf4520",
         [(AUTH_G, '<style>[data-name="Auth"]{color:#bf4520}'
           '[data-name="Auth"] rect{stroke:&#99;urrentColor}</style>' + AUTH_G)]),
        ("an SVG <style> character reference in custom property and color:&#35;bf4520",
         [(AUTH_G, '<style>:root{--cc:&#x63;urrentColor}[data-name="Auth"]{color:&#35;bf4520}'
           '[data-name="Auth"] rect{stroke:var(--cc)}</style>' + AUTH_G)]),
        ("an SVG <style> CDATA section painting color:#bf4520 with stroke:currentColor",
         [(AUTH_G, '<style><![CDATA[[data-name="Auth"]{color:#bf4520}'
           '[data-name="Auth"] rect{stroke:currentColor}]]></style>' + AUTH_G)]),
    ):
        h.expect_findings(
            "%s on a muted series is one finding" % title,
            shipped_with(*swaps), 1, "at most one focal",
        )
    h.expect_findings(
        "an <a> wrapper around a series carrying color:#bf4520 with stroke=\"currentColor\" is one finding",
        shipped_with(
            (AUTH_G, '<a style="color:#bf4520">' + AUTH_G),
            (AUTH_BOX, AUTH_BOX.replace('stroke="#4f5d75"', 'stroke="currentColor"')),
            ('      </g>\n      <g data-name="Catalog"',
             '      </g></a>\n      <g data-name="Catalog"'),
        ),
        1, "at most one focal",
    )
    h.expect_findings(
        "an implied <body> rule body{color:#bf4520} paired with stroke=\"currentColor\" is one finding",
        shipped_with(
            styled('body{color:#bf4520}[data-name="Auth"] rect{stroke:currentColor}'),
            ("<body>", ""), ("</body>", ""),
        ),
        1, "at most one focal",
    )
    h.expect_findings(
        "dark accent #f08a59 via color + currentColor on a muted series is one finding",
        shipped_with(
            styled('[data-name="Auth"]{color:#f08a59}[data-name="Auth"] rect{stroke:currentColor}'),
            index=1),
        1, "at most one focal",
    )
    h.expect_findings(
        "an hsl() spelling of the dark accent on a muted series is one finding",
        shipped_with(
            ('x="196" y="64.0" width="20" height="32" rx="2" fill="rgba(245,245,245,0.14)"',
             'x="196" y="64.0" width="20" height="32" rx="2" fill="hsl(20,83%,64%)"'),
            index=1),
        1, "at most one focal",
    )
    h.expect_named(
        "a type selector painting the accent cannot be held to one series and "
        "is a finding",
        shipped_with(styled("rect{fill:#bf4520}")),
        "at most one focal",
    )
    for title, swaps in (
        ('display="none" on the series group', [(AUTH_G, '<g display="none" data-name="Auth"')]),
        ('visibility="hidden" on the series group',
         [(AUTH_G, '<g visibility="hidden" data-name="Auth"')]),
        ('style="display:none" on the series group',
         [(AUTH_G, '<g style="display:none" data-name="Auth"')]),
        ('style="visibility:hidden" on the box',
         [(AUTH_BOX, AUTH_BOX.replace("/>", ' style="visibility:hidden"/>'))]),
        ('opacity="0" on the box', [(AUTH_BOX, AUTH_BOX.replace("/>", ' opacity="0"/>'))]),
        ('display="none" on a wrapper group',
         [(AUTH_G, '<g display="none">\n      <g data-name="Auth"'),
          ('      <g data-name="Catalog"', '      </g>\n      <g data-name="Catalog"')]),
    ):
        h.expect_findings(
            "a series hidden by %s is one finding" % title,
            shipped_with(*swaps), 1, "never drawn",
        )

    # A CSS animation can leave an essential mark hidden after it finishes.
    # The browser keeps that terminal value only when the animation's fill
    # mode is forwards or both. A nonzero terminal value and the default none
    # fill mode are positive controls.
    for title, css in (
        ("animation shorthand with forwards",
         "@keyframes vanish { from { opacity: 1 } to { opacity: 0 } } "
         '[data-name="Auth"] line[data-role="median"]{animation:vanish 1s forwards}'),
        ("animation shorthand with both",
         "@keyframes vanish { 0% { opacity: 1 } 100% { opacity: 0 } } "
         '[data-name="Auth"] line[data-role="median"]{animation:vanish 1s both}'),
        ("separate animation name and forwards fill mode",
         "@keyframes vanish { from { opacity: 1 } to { opacity: 0 } } "
         '[data-name="Auth"] line[data-role="median"]{animation-name:vanish;animation-duration:1s;'
         'animation-fill-mode:forwards}'),
    ):
        h.expect_findings(
            "a bound mark hidden by %s is one finding" % title,
            shipped_with(styled(css)), 1, "never drawn",
        )
    vanish = styled("@keyframes vanish { from { opacity: 1 } to { opacity: 0 } }")
    median_selector = '[data-name="Auth"] line[data-role="median"]'
    vanish_css = "@keyframes vanish { from { opacity: 1 } to { opacity: 0 } } "
    for label, stylesheet, inline in (
        ("important animation fill mode", "animation-name: vanish; animation-fill-mode: forwards !important", ""),
        ("an inline fill mode with a stylesheet animation name", "animation-name: vanish; animation-duration: 1s",
         "animation-fill-mode: forwards"),
        ("an inline animation name with a stylesheet fill mode", "animation-fill-mode: forwards",
         "animation-name: vanish; animation-duration: 1s"),
        ("an important stylesheet fill mode overriding inline normal", "animation-fill-mode: forwards !important",
         "animation-name: vanish; animation-fill-mode: none"),
    ):
        h.expect_findings(
            "a bound mark hidden by %s is one finding" % label,
            shipped_with(
                styled(vanish_css + median_selector + "{" + stylesheet + "}"),
                (AUTH_MEDIAN, AUTH_MEDIAN.replace('data-role="median"',
                                                  'data-role="median" style="%s"' % inline)),
            ), 1, "never drawn",
        )
    for declaration in ('animation: "vanish now" 1s forwards',
                        "animation-name: 'vanish now'; animation-fill-mode: forwards"):
        h.expect_findings(
            "a bound mark hidden by a quoted animation name is one finding",
            shipped_with(styled(
                '@keyframes "vanish now" { to { opacity: 0 } } '
                + median_selector + "{" + declaration + "}"
            )), 1, "never drawn",
        )
    h.expect_clean(
        "an important declaration inside a keyframe is ignored",
        shipped_with(styled(
            "@keyframes vanish { to { opacity: 0 !important } } "
            + median_selector + "{animation: vanish 1s forwards}"
        )),
    )
    h.expect_findings(
        "an ignored important keyframe declaration cannot overwrite a hidden value",
        shipped_with(styled(
            "@keyframes vanish { to { opacity: 0; opacity: 1 !important } } "
            + median_selector + "{animation: vanish 1s forwards}"
        )), 1, "never drawn",
    )
    h.expect_clean(
        "a later animation's visible opacity replaces an earlier hidden opacity",
        shipped_with(styled(
            "@keyframes vanish { to { opacity: 0 } } "
            "@keyframes appear { to { opacity: 1 } } "
            + median_selector + "{animation: vanish 1s forwards, appear 1s forwards}"
        )),
    )
    h.expect_findings(
        "a later opacity animation leaves a retained visibility value in effect",
        shipped_with(styled(
            "@keyframes vanish { to { opacity: 0; visibility: hidden } } "
            "@keyframes appear { to { opacity: 1 } } "
            + median_selector + "{animation: vanish 1s forwards, appear 1s forwards}"
        )), 1, "never drawn",
    )
    h.expect_clean(
        "a later keyframe definition replaces an earlier hidden endpoint",
        shipped_with(styled(
            "@keyframes vanish { to { opacity: 0 } } "
            "@keyframes vanish { 50% { opacity: 1 } } "
            + median_selector + "{animation: vanish 1s forwards}"
        )),
    )
    h.expect_findings(
        "a bound mark hidden by an inline animation is one finding",
        shipped_with(vanish, (AUTH_MEDIAN, AUTH_MEDIAN.replace(
            'data-role="median"', 'data-role="median" style="animation: vanish 1s forwards"'
        ))), 1, "never drawn",
    )
    h.expect_findings(
        "a series hidden by an inline animation on its group is one finding",
        shipped_with(vanish, (AUTH_G, '<g style="animation: vanish 1s forwards" data-name="Auth"')),
        1, "never drawn",
    )
    # Greptile 2026-12-11 (head 51dabed): important declarations, animated wrappers, selector priority.
    h.expect_clean(
        "an important inline opacity outlasts an animation that ends hidden",
        shipped_with(vanish, (AUTH_MEDIAN, AUTH_MEDIAN.replace(
            'data-role="median"',
            'data-role="median" style="opacity: 1 !important; animation: vanish 1s forwards"'
        ))),
    )
    h.expect_clean(
        "an important stylesheet opacity outlasts an inline animation that ends hidden",
        shipped_with(styled(
            "@keyframes vanish { from { opacity: 1 } to { opacity: 0 } } "
            'line[data-role="median"] {opacity: 1 !important}'
        ), (AUTH_MEDIAN, AUTH_MEDIAN.replace(
            'data-role="median"', 'data-role="median" style="animation: vanish 1s forwards"'
        ))),
    )
    for wrapper in ("a", "switch"):
        h.expect_findings(
            "a median inside an animated <%s> wrapper is one finding" % wrapper,
            shipped_with(vanish, (AUTH_MEDIAN, '<%s style="animation: vanish 1s forwards">%s</%s>'
                                  % (wrapper, AUTH_MEDIAN, wrapper))),
            1, "never drawn",
        )
    h.expect_findings(
        "a :not() selector keeps its priority over a later plain reset",
        shipped_with(styled(
            "@keyframes vanish { from { opacity: 1 } to { opacity: 0 } } "
            ".target:not(.missing){animation: vanish 1s forwards} .target{animation: none}"
        ), (AUTH_MEDIAN, AUTH_MEDIAN.replace('data-role="median"', 'data-role="median" class="target"'))),
        1, "never drawn",
    )
    # An important declaration or a reset only excuses a hiding animation when the
    # checker knows the rule applies; a rule it can only approximate never does.
    inline_vanish = (AUTH_MEDIAN, AUTH_MEDIAN.replace(
        'data-role="median"', 'data-role="median" id="m" class="target kept" '
        'style="animation: vanish 1s forwards"'))
    for label, css in (
            ("a child combinator that does not reach the median",
             'svg > line[data-role="median"] {opacity: 1 !important}'),
            ("an attribute operator that does not match the median",
             'line[data-role^="whisker"] {opacity: 1 !important}'),
            ("a media query that never applies",
             '@media not all { line[data-role="median"] {opacity: 1 !important} }'),
            ("a pseudo-element",
             'line[data-role="median"]::before {opacity: 1 !important}'),
            ("an opacity that resolves to zero",
             'line[data-role="median"] {--alpha: 0; opacity: var(--alpha) !important}'),
            ("an opacity with an invalid unit",
             'line[data-role="median"] {opacity: 1px !important}')):
        h.expect_findings(
            "an important opacity from %s does not excuse a hiding animation" % label,
            shipped_with(styled("@keyframes vanish { from { opacity: 1 } to { opacity: 0 } } " + css),
                         inline_vanish),
            1, "never drawn",
        )
    class_median = (AUTH_MEDIAN, AUTH_MEDIAN.replace(
        'data-role="median"', 'data-role="median" id="m" class="target kept"'))
    for label, css in (
            ("a negation that does not match", ".target:not(.kept){animation: none} "
             ".target{animation: vanish 1s forwards}"),
            ("an :is() that does not match", ".target:is(.missing){animation: none} "
             ".target{animation: vanish 1s forwards}"),
            ("a quoted parenthesis inside :where()", 'line:where([data-note=")"], .target)'
             "{animation: none} .target{animation: vanish 1s forwards}"),
            ("a pseudo-element", ".target::before{animation: none} "
             ".target{animation: vanish 1s forwards}"),
            ("a legacy pseudo-element", ".target:after{animation: none} "
             ".target{animation: vanish 1s forwards}")):
        h.expect_findings(
            "a reset through %s does not cancel a hiding animation" % label,
            shipped_with(styled("@keyframes vanish { from { opacity: 1 } to { opacity: 0 } } " + css),
                         class_median),
            1, "never drawn",
        )
    for selector, priority in (
            ("line:nth-child(1 of #m)", (1, 1, 1)),
            ('line:where([data-note=")"], .target)', (0, 0, 1)),
            (".target:not(.missing)", (0, 2, 0)),
            (".target:is(.a, #b)", (1, 1, 0)),
            (":is(.a:not(.b, .c).d)", (0, 3, 0)),
            (".target::before", (0, 1, 1)),
            (".target:after", (0, 1, 1)),
            ('[data-name="Auth"] line[data-role="median"]', (0, 2, 1))):
        got = verify.selector_priority(selector)
        h.check("CSS priority of %s is %s" % (selector, priority), got == priority, "got %s" % (got,))
    h.expect_clean(
        "a definite later reset still cancels a hiding animation",
        shipped_with(styled(
            "@keyframes vanish { from { opacity: 1 } to { opacity: 0 } } "
            ".target{animation: vanish 1s forwards} .target.kept{animation: none}"
        ), class_median),
    )
    h.expect_clean(
        "an animation on a pseudo-element leaves the mark drawn",
        shipped_with(styled(
            "@keyframes vanish { from { opacity: 1 } to { opacity: 0 } } "
            ".target::after{animation: vanish 1s forwards}"
        ), class_median),
    )
    h.expect_findings(
        "deeply nested :is() is read without a crash",
        shipped_with(styled(
            "@keyframes vanish { from { opacity: 1 } to { opacity: 0 } } "
            + ":is(" * 1100 + ".target" + ")" * 1100 + "{animation: none}"
        ), inline_vanish),
        1, "never drawn",
    )
    # Second review (gpt-6.3-astra): certainty, cascade and label gaps.
    for label, css, swap in (
            ("a dropped universal ancestor", "#w * .target {opacity: 1 !important}",
             (AUTH_MEDIAN, '<g id="w">%s</g>' % inline_vanish[1])),
            ("an id that differs in case", "#M {opacity: 1 !important}", inline_vanish),
            ("an inactive stylesheet type", '</style><style type="text/plain">'
             "#m {opacity: 1 !important}", inline_vanish),
            ("a layered important animation over an unlayered important reset",
             ".target.target {animation: none !important} "
             "@layer motion { .target {animation: vanish 1s forwards !important} }", class_median),
            ("a deeply nested id that outranks a later reset",
             '[data-name="Auth"] line' + ":is(" * 33 + "#m" + ")" * 33
             + " {animation: vanish 1s forwards} line {animation: none}", class_median),
            ("a double colon inside a quoted attribute value",
             'line[data-key="Auth::median"] {animation: vanish 1s forwards}',
             (AUTH_MEDIAN, AUTH_MEDIAN.replace('data-role="median"',
                                               'data-role="median" data-key="Auth::median"')))):
        h.expect_findings(
            "%s does not excuse a hiding animation" % label,
            shipped_with(styled("@keyframes vanish { from { opacity: 1 } to { opacity: 0 } } " + css),
                         swap),
            1, "never drawn",
        )
    for label, style in (
            ("a later important opacity that may resolve to zero",
             "--alpha: 0; opacity: 1 !important; opacity: var(--alpha) !important; "
             "animation: vanish 1s forwards"),
            ("an opacity with a trailing decimal point",
             "opacity: 1. !important; animation: vanish 1s forwards"),
            ("a display value that does not exist",
             "display: visible !important; animation: off 1s forwards")):
        h.expect_findings(
            "%s does not excuse a hiding animation" % label,
            shipped_with(styled("@keyframes vanish { from { opacity: 1 } to { opacity: 0 } } "
                                "@keyframes off { to { display: none } }"),
                         (AUTH_MEDIAN, AUTH_MEDIAN.replace(
                             'data-role="median"', 'data-role="median" style="%s"' % style))),
            1, "never drawn",
        )
    h.expect_clean(
        "a pseudo-element rule on a wrapper leaves its median drawn",
        shipped_with(styled("#link::after {display: none}"),
                     (AUTH_MEDIAN, '<a id="link">%s</a>' % AUTH_MEDIAN)),
    )
    h.expect_findings(
        "an animated <a> around a label's text hides the label",
        shipped_with(vanish, (AUTH_LABEL, AUTH_LABEL.replace(
            '>Auth</text>', '><a style="animation: vanish 1s forwards">Auth</a></text>'))),
        1, "hides its bound label",
    )
    h.expect_findings(
        "an animation on the label itself hides it",
        shipped_with(vanish, (AUTH_LABEL, AUTH_LABEL.replace(
            '<text data-name="Auth"', '<text data-name="Auth" style="animation: vanish 1s forwards"'))),
        1, "hides its bound label",
    )
    for wrapper in ("a", "switch"):
        h.expect_findings(
            "a bound label inside an animated <%s> wrapper is one finding" % wrapper,
            shipped_with(vanish, (AUTH_LABEL, '<%s style="animation: vanish 1s forwards">%s</%s>'
                                  % (wrapper, AUTH_LABEL, wrapper))),
            1, "hides its bound label",
        )
        h.expect_findings(
            "a bound label inside a fill-opacity 0 <%s> wrapper is one finding" % wrapper,
            shipped_with((AUTH_LABEL, '<%s fill-opacity="0">%s</%s>'
                          % (wrapper, AUTH_LABEL, wrapper))),
            1, "hides its bound label",
        )
    # Greptile 2026-12-17 (head 09fcb5f): tspan positions, invalid keyframe values, shorthand options.
    tspan_label = (AUTH_LABEL, AUTH_LABEL.replace(">Auth</text>", "><tspan>Auth</tspan></text>"))
    nested_tspan_label = (
        AUTH_LABEL,
        AUTH_LABEL.replace(
            ">Auth</text>",
            '><tspan class="outer"><tspan class="inner">Auth</tspan></tspan></text>',
        ),
    )
    h.expect_clean(
        "an unmatched sibling opacity rule does not hide a label tspan",
        shipped_with(styled(".missing + tspan { opacity: 0 }"), tspan_label),
    )
    h.expect_clean(
        "an unmatched sibling animation rule does not hide a label tspan",
        shipped_with(styled(
            "@keyframes vanish { to { opacity: 0 } } "
            ".missing + tspan { animation: vanish 1s forwards }"
        ), tspan_label),
    )
    h.expect_clean(
        "an inverted nested tspan animation rule does not hide a label",
        shipped_with(styled(
            "@keyframes vanish { to { opacity: 0 } } "
            ".inner .outer { animation: vanish 1s forwards }"
        ), nested_tspan_label),
    )
    h.expect_findings(
        "a matching sibling animation rule on a label tspan hides the label",
        shipped_with(
            styled(
                "@keyframes vanish { to { opacity: 0 } } "
                "tspan + tspan { animation: vanish 1s forwards }"
            ),
            (AUTH_LABEL, AUTH_LABEL.replace(">Auth</text>", "><tspan>A</tspan><tspan>uth</tspan></text>")),
        ),
        1, "hides its bound label",
    )
    h.expect_findings(
        "a matching nested tspan animation rule hides the label",
        shipped_with(styled(
            "@keyframes vanish { to { opacity: 0 } } "
            ".outer .inner { animation: vanish 1s forwards }"
        ), nested_tspan_label),
        1, "hides its bound label",
    )
    h.expect_findings(
        "an animation rule matching an <a> ancestor inside a label hides its tspan",
        shipped_with(
            styled(
                "@keyframes vanish { to { opacity: 0 } } "
                "a.lnk tspan { animation: vanish 1s forwards }"
            ),
            (AUTH_LABEL, AUTH_LABEL.replace(">Auth</text>", '><a class="lnk"><tspan>Auth</tspan></a></text>')),
        ),
        1, "hides its bound label",
    )
    for label, keyframe_body in (
        ("an invalid length opacity", "to { opacity: 0; opacity: 1px }"),
        ("a trailing-dot opacity", "to { opacity: 0; opacity: 1. }"),
        ("an escaped-digit opacity ident", r"to { opacity: 0; opacity: \31 }"),
        ("an invalid visibility keyword", "to { visibility: hidden; visibility: none }"),
        ("an invalid display keyword", "to { display: none; display: visible }"),
        ("an invalid duplicate endpoint block", "to { opacity: 0 } to { opacity: 1px }"),
    ):
        h.expect_findings(
            "%s does not erase an earlier hidden keyframe endpoint" % label,
            shipped_with(styled(
                "@keyframes vanish { " + keyframe_body + " } "
                + median_selector + "{ animation: vanish 1s forwards }"
            )),
            1, "never drawn",
        )
    h.expect_findings(
        "a later animation with only an invalid opacity does not erase an earlier hidden opacity",
        shipped_with(styled(
            "@keyframes vanish { to { opacity: 0 } } "
            "@keyframes broken { to { opacity: 1px } } "
            + median_selector + "{ animation: vanish 1s forwards, broken 1s forwards }"
        )),
        1, "never drawn",
    )
    for label, keyframe_body in (
        ("a valid later opacity", "to { opacity: 0; opacity: 1 }"),
        ("a valid CSS-wide opacity reset", "to { opacity: 0; opacity: initial }"),
        ("a valid later visibility", "to { visibility: hidden; visibility: visible }"),
        ("a valid later single-keyword display", "to { display: none; display: inline }"),
        ("a valid later multi-keyword display", "to { display: none; display: inline flex }"),
        ("only invalid keyframe values on a visible mark", "to { opacity: 1px; visibility: none; display: visible }"),
    ):
        h.expect_clean(
            "%s leaves the mark visible" % label,
            shipped_with(styled(
                "@keyframes appear { " + keyframe_body + " } "
                + median_selector + "{ animation: appear 1s forwards }"
            )),
        )
    for label, rules in (
        ("timing keyword ease before animation name fade",
         "@keyframes ease { to { opacity: 0 } } @keyframes fade { to { opacity: 1 } } "
         + median_selector + "{ animation: 1s ease fade forwards }"),
        ("timing keyword ease before an undefined animation name",
         "@keyframes ease { to { opacity: 0 } } "
         + median_selector + "{ animation: 1s ease fade forwards }"),
        ("case-insensitive timing keyword Ease before animation name fade",
         "@keyframes Ease { to { opacity: 0 } } @keyframes fade { to { opacity: 1 } } "
         + median_selector + "{ animation: 1s Ease fade forwards }"),
        ("direction keyword reverse before animation name steady",
         "@keyframes reverse { from { opacity: 0 } to { opacity: 0 } } "
         "@keyframes steady { from { opacity: 1 } to { opacity: 1 } } "
         + median_selector + "{ animation: 1s reverse steady forwards }"),
        ("play-state keyword running before animation name fade",
         "@keyframes running { to { opacity: 0 } } @keyframes fade { to { opacity: 1 } } "
         + median_selector + "{ animation: 1s running fade forwards }"),
        ("fill keyword none before animation name forwards",
         "@keyframes forwards { to { opacity: 0 } } "
         + median_selector + "{ animation: none 1s forwards }"),
    ):
        h.expect_clean(
            "shorthand %s leaves the mark visible" % label,
            shipped_with(styled(rules)),
        )
    for label, rules in (
        ("a second timing keyword after linear names the animation",
         "@keyframes ease { to { opacity: 0 } } "
         + median_selector + "{ animation: 1s linear ease forwards }"),
        ("a timing keyword after cubic-bezier() names the animation",
         "@keyframes ease { to { opacity: 0 } } "
         + median_selector + "{ animation: 1s cubic-bezier(0.42, 0, 1, 1) ease forwards }"),
        ("a quoted timing keyword names the animation directly",
         '@keyframes "ease" { to { opacity: 0 } } '
         + median_selector + '{ animation: 1s "ease" forwards }'),
        ("a second fill keyword names the animation",
         "@keyframes forwards { to { opacity: 0 } } "
         + median_selector + "{ animation: 1s forwards forwards }"),
        ("an invalid later shorthand does not erase an earlier hiding animation",
         "@keyframes vanish { to { opacity: 0 } } "
         + median_selector + "{ animation: vanish 1s forwards; animation: 1s 2s 3s }"),
        ("an invalid later fill-mode longhand does not erase an earlier hiding animation",
         "@keyframes vanish { to { opacity: 0 } } "
         + median_selector + "{ animation: vanish 1s forwards; animation-fill-mode: bogus }"),
    ):
        h.expect_findings(
            "%s still reports the hidden mark" % label,
            shipped_with(styled(rules)),
            1, "never drawn",
        )
    vanish_to = "@keyframes vanish { to { opacity: 0 } } "
    gone = "@keyframes vanish { from { opacity: 0 } to { opacity: 0 } } "
    fade_in = "@keyframes vanish { from { opacity: 0 } to { opacity: 1 } } "
    for label, hidden, rules in (
        ("a separate easing rule that reaches the hidden end", True,
         vanish_to + median_selector + "{ animation: vanish 1s paused } "
         + median_selector + "{ animation-timing-function: step-start }"),
        ("a separate easing rule that keeps the hidden start", True,
         fade_in + median_selector + "{ animation: vanish 1s step-start paused } "
         + median_selector + "{ animation-timing-function: ease }"),
        ("an important easing on a shared selector", True,
         vanish_to + median_selector + "{ animation: vanish 1s paused } "
         "line { animation-timing-function: step-start !important }"),
        ("a prefixed easing rule for a finished animation", True,
         fade_in + median_selector + "{ animation: vanish 1s forwards } "
         + median_selector + "{ -webkit-animation-timing-function: linear(1, 0) }"),
        ("a separate easing rule that reaches the drawn end", False,
         fade_in + "line { animation: vanish 1s paused } "
         "line { animation-timing-function: step-start }"),
    ):
        source = shipped_with(styled(rules))
        if hidden:
            h.expect_findings("%s is reported" % label, source, 1, "never drawn")
        else:
            h.expect_clean("%s is accepted" % label, source)
    for label, frames, declarations in (
        ("a name starting with a hyphen", "@keyframes -vanish { to { opacity: 0 } } ",
         "animation: -vanish 1s forwards"),
        ("a name starting with two hyphens", "@keyframes --vanish { to { opacity: 0 } } ",
         "animation: --vanish 1s forwards"),
        ("calc() opacity 0", "@keyframes vanish { to { opacity: calc(0) } } ",
         "animation: vanish 1s forwards"),
        ("nested math opacity 0",
         "@keyframes vanish { to { opacity: clamp(0, min(1, 2) - 1, calc(3 * (1 + 1))) } } ",
         "animation: vanish 1s forwards"),
        ("calc() opacity of mixed units, which is invalid",
         "@keyframes vanish { to { opacity: 0; opacity: calc(1 + 50%) } } ",
         "animation: vanish 1s forwards"),
        ("an unresolved opacity", "@keyframes vanish { to { opacity: var(--end) } } ",
         "animation: vanish 1s forwards"),
        ("an inherited fill mode", vanish_to,
         "animation: vanish 1s; animation-fill-mode: inherit"),
        ("an inherited direction", fade_in,
         "animation: vanish 1s forwards; animation-direction: inherit"),
        ("an inherited animation", vanish_to, "animation: inherit"),
        ("a variable fill mode", vanish_to,
         "animation: vanish 1s; animation-fill-mode: var(--fill)"),
        ("a variable direction", fade_in,
         "animation: vanish 1s forwards; animation-direction: var(--direction)"),
        ("a variable name", vanish_to, "animation: 1s forwards; animation-name: var(--name)"),
        ("a variable play state", fade_in,
         "animation: vanish 1s both; animation-play-state: var(--state)"),
        ("a variable shorthand", fade_in, "animation: var(--animation)"),
        ("a variable name in the shorthand", vanish_to, "animation: var(--name) 1s forwards"),
        ("a var() without a name, which is invalid", vanish_to,
         "animation: vanish 1s forwards; animation-fill-mode: var()"),
        ("a fractional count between hidden endpoints", gone,
         "animation: vanish 1s 1.5 forwards"),
        ("a fractional count with a step easing", vanish_to,
         "animation: vanish 1s step-start 1.5 forwards"),
        ("a calc() count longhand", vanish_to,
         "animation: vanish 1s forwards; animation-iteration-count: calc(1)"),
        ("a calc() count in the shorthand", fade_in,
         "animation: vanish 1s alternate calc(1 + 1) forwards"),
        ("a zero count from a hidden first frame", fade_in, "animation: vanish 1s 0 forwards"),
        ("pausing on a hidden first frame", fade_in, "animation: vanish 1s paused"),
        ("a play-state longhand pausing on a hidden first frame", fade_in,
         "animation: vanish 1s; animation-play-state: paused"),
        ("pausing after a negative delay skips to the end", vanish_to,
         "animation: vanish 1s -2s forwards paused"),
        ("a later running play state", vanish_to,
         "animation: vanish 1s forwards paused; animation-play-state: running"),
        ("an invalid one-stop linear() that is dropped", vanish_to,
         "animation: vanish 1s forwards; animation: 1s linear(1) forwards"),
        ("pausing a step-start that is already at the hidden end", vanish_to,
         "animation: vanish 1s step-start paused"),
        ("a timing-function longhand that is already at the hidden end", vanish_to,
         "animation: vanish 1s paused; animation-timing-function: steps(1, jump-start)"),
        ("a keyframe easing that is already at the hidden end",
         "@keyframes vanish { from { opacity: 1; animation-timing-function: step-start } "
         "to { opacity: 0 } } ", "animation: vanish 1s paused"),
        ("a step-start to a hidden middle keyframe",
         "@keyframes vanish { from { opacity: 1 } 50% { opacity: 0 } to { opacity: 1 } } ",
         "animation: vanish 1s step-start paused"),
        ("pausing on an unresolved easing", vanish_to, "animation: vanish 1s var(--ease) paused"),
        ("a linear() that starts at the hidden end", vanish_to,
         "animation: vanish 1s linear(1, 0) paused"),
        ("a linear() that ends at the hidden start", fade_in,
         "animation: vanish 1s linear(0, 0) forwards"),
        ("a backwards step-start waiting on a hidden first frame", fade_in,
         "animation: vanish 1s step-start 1s backwards paused"),
        ("a zero count reversed step-end held before its jump", fade_in,
         "animation: vanish 1s step-end 0 reverse forwards"),
        ("opacity math nested too deeply to read",
         "@keyframes vanish { to { opacity: calc(" + "(" * 400 + "0" + ")" * 400 + ") } } ",
         "animation: vanish 1s forwards"),
        ("a variable duration before a negative delay", fade_in,
         "animation: vanish var(--d) -1s reverse forwards paused"),
        ("a variable duration before the delay", fade_in,
         "animation: vanish var(--d) 1s backwards paused"),
        ("a steps() count too large to read", vanish_to,
         "animation: vanish 1s steps(" + "9" * 400 + ", start) paused"),
        ("a steps() count with thousands of digits", vanish_to,
         "animation: vanish 1s steps(" + "9" * 5000 + ") forwards"),
        ("an easing with a percentage step count, which is invalid", vanish_to,
         "animation: vanish 1s step-start paused; animation-timing-function: steps(calc(1%))"),
        ("an easing with a time in cubic-bezier(), which is invalid", vanish_to,
         "animation: vanish 1s step-start paused; "
         "animation-timing-function: cubic-bezier(calc(1s), 0, 0, 1)"),
        ("a linear() stop with two numbers, which is invalid", vanish_to,
         "animation: vanish 1s step-start paused; "
         "animation-timing-function: linear(0 calc(1), 1)"),
        ("a linear() beyond two drawn keyframes",
         "@keyframes vanish { from { opacity: 1 } to { opacity: .4 } } ",
         "animation: vanish 1s linear(2, 0) paused"),
        ("an endless animation of no length", vanish_to,
         "animation: vanish 0s infinite forwards"),
        ("an endless animation of no length with a variable easing", vanish_to,
         "animation: vanish 0s var(--ease) infinite forwards"),
        ("an escaped step-start in a fractional count", vanish_to,
         r"animation: vanish 1s 1.5 st\000065p-start forwards"),
        ("a second first keyframe that sets another property and easing",
         "@keyframes vanish { 0% { opacity: 1; animation-timing-function: step-start } "
         "0% { visibility: visible; animation-timing-function: ease } to { opacity: 0 } } ",
         "animation: vanish 1s paused"),
        ("a second first keyframe that drops the easing of the one before",
         "@keyframes vanish { 0% { opacity: 1; animation-timing-function: ease } "
         "0% { opacity: 1 } to { opacity: 0 } } ", "animation: vanish 1s step-start paused"),
        ("the first of two last keyframes with different easings",
         "@keyframes vanish { from { opacity: 1 } to { opacity: 0; "
         "animation-timing-function: linear } to { opacity: 1 } } ",
         "animation: vanish 1s step-start paused"),
        ("keyframes after 1,000 nested @media blocks",
         "@media all { " * 1000 + "}" * 1000 + vanish_to, "animation: vanish 1s forwards"),
        ("a count nested too deeply to read", vanish_to,
         "animation: vanish 1s forwards; animation-iteration-count: "
         + "calc(" * 400 + "1" + ")" * 400),
    ):
        h.expect_findings(
            "%s still reports the hidden mark" % label,
            shipped_with(styled(frames + median_selector + "{ " + declarations + " }")),
            1, "never drawn",
        )
    for label, frames, declarations in (
        ("calc() opacity 1 after opacity 0",
         "@keyframes vanish { to { opacity: 0; opacity: calc(1) } } ",
         "animation: vanish 1s forwards"),
        ("a percentage calc() opacity", "@keyframes vanish { to { opacity: calc(100% / 2) } } ",
         "animation: vanish 1s forwards"),
        ("a CSS-wide fill mode that resets to none", vanish_to,
         "animation: vanish 1s forwards; animation-fill-mode: unset"),
        ("a fractional count partway through a smooth fade", vanish_to,
         "animation: vanish 1s 1.5 forwards"),
        ("a calc() count that ends on the drawn frame", fade_in,
         "animation: vanish 1s forwards; animation-iteration-count: calc(1)"),
        ("pausing on a drawn first frame", vanish_to, "animation: vanish 1s forwards paused"),
        ("a play-state longhand pausing on a drawn first frame", vanish_to,
         "animation: vanish 1s forwards; animation-play-state: paused"),
        ("pausing before a delay without a backwards fill", fade_in,
         "animation: vanish 1s 1s forwards paused"),
        ("a two-stop linear() that names no animation", vanish_to,
         "animation: vanish 1s forwards; animation: 1s linear(0, 1) forwards"),
        ("pausing a step-start that is already at the drawn end", fade_in,
         "animation: vanish 1s step-start paused"),
        ("pausing a step-end that holds the drawn start", vanish_to,
         "animation: vanish 1s step-end paused"),
        ("pausing the first of two early steps", vanish_to,
         "animation: vanish 1s steps(2, start) paused"),
        ("a step-start waiting on a drawn first frame", vanish_to,
         "animation: vanish 1s step-start 1s backwards paused"),
        ("a keyframe easing that overrides the element's step-start",
         "@keyframes vanish { from { opacity: 1; animation-timing-function: ease } "
         "to { opacity: 0 } } ", "animation: vanish 1s step-start paused"),
        ("a variable fill mode in a finished fade", fade_in,
         "animation: vanish 1s; animation-fill-mode: var(--fill)"),
        ("a variable shorthand before a named one", fade_in,
         "animation: var(--animation); animation: vanish 1s forwards"),
        ("a variable direction without a fill mode", fade_in,
         "animation: vanish 1s; animation-direction: var(--direction)"),
        ("a variable easing in a finished fade", fade_in,
         "animation: vanish 1s var(--ease) forwards"),
        ("a variable duration in a finished fade", fade_in,
         "animation: vanish var(--d) both"),
        ("a variable duration and no delay in an endless animation", vanish_to,
         "animation: vanish var(--d) var(--ease) 0s infinite alternate both"),
        ("a second first keyframe with an easing for another property", vanish_to.replace(
            "{ to", "{ 0% { opacity: 1 } 0% { color: red; animation-timing-function: step-start } to"),
         "animation: vanish 1s paused"),
        ("a second last keyframe that replaces the hidden one", vanish_to.replace(
            "} }", "} to { opacity: 1 } }"), "animation: vanish 1s step-start paused"),
        ("opacity math nested 32 levels",
         "@keyframes vanish { to { opacity: calc(" + "(" * 31 + "1" + ")" * 31 + ") } } ",
         "animation: vanish 1s forwards"),
    ):
        h.expect_clean(
            "%s leaves the mark visible" % label,
            shipped_with(styled(frames + median_selector + "{ " + declarations + " }")),
        )
    h.expect_findings(
        "animation-direction longhand is read independently",
        shipped_with(styled(
            "@keyframes vanish { from { opacity: 0 } to { opacity: 1 } } "
            '[data-name="Auth"] line[data-role="median"]{animation-name:vanish;'
            'animation-duration:1s;animation-direction:reverse;animation-fill-mode:forwards}'
        )), 1, "never drawn",
    )
    h.expect_findings(
        "animation-iteration-count longhand is read independently",
        shipped_with(styled(
            "@keyframes vanish { from { opacity: 0 } to { opacity: 1 } } "
            '[data-name="Auth"] line[data-role="median"]{animation-name:vanish;'
            'animation-duration:1s;animation-direction:alternate;'
            'animation-iteration-count:2;animation-fill-mode:forwards}'
        )), 1, "never drawn",
    )
    h.expect_clean(
        "a decimal animation duration is not an iteration count",
        shipped_with(styled(
            "@keyframes appear { from { opacity: 0 } to { opacity: 1 } } "
            '[data-name="Auth"] line[data-role="median"]{animation:appear 2.5s alternate forwards}'
        )),
    )
    h.expect_findings(
        "duplicate keyframe endpoints merge independent hidden properties",
        shipped_with(styled(
            "@keyframes vanish { from { opacity: 1; visibility:visible } "
            "to { opacity: 0 } to { visibility:visible } } "
            '[data-name="Auth"] line[data-role="median"]{animation:vanish 1s forwards}'
        )), 1, "never drawn",
    )
    h.expect_findings(
        "commas inside timing functions do not split animation lists",
        shipped_with(styled(
            "@keyframes vanish { from { opacity: 1 } to { opacity: 0 } } "
            '[data-name="Auth"] line[data-role="median"]{animation:vanish 1s '
            'cubic-bezier(0.42,0,1,1) forwards}'
        )), 1, "never drawn",
    )
    h.expect_findings(
        "short animation longhand lists cycle across animation names",
        shipped_with(styled(
            "@keyframes pulse { from { opacity: 1 } to { opacity: 1 } } "
            "@keyframes vanish { from { opacity: 1 } to { opacity: 0 } } "
            '[data-name="Auth"] line[data-role="median"]{animation:pulse 1s,vanish 1s '
            'forwards}'
        )), 1, "never drawn",
    )
    h.expect_clean(
        "a later explicit animation-fill-mode reset wins",
        shipped_with(styled(
            "@keyframes vanish { from { opacity: 1 } to { opacity: 0 } } "
            '[data-name="Auth"] line[data-role="median"]{animation:vanish 1s forwards;'
            'animation-fill-mode:none}'
        )),
    )
    h.expect_findings(
        "nested conditional rules are traversed without assuming inactivity",
        shipped_with(styled(
            "@media all { @keyframes vanish { from { opacity: 1 } to { opacity: 0 } } } "
            "@media all { [data-name=\"Auth\"] line[data-role=\"median\"]{"
            "animation:vanish 1s forwards} }"
        )), 1, "never drawn",
    )
    h.expect_clean(
        "an inline animation without persistent fill stays drawn after finishing",
        shipped_with(vanish, (AUTH_MEDIAN, AUTH_MEDIAN.replace(
            'data-role="median"', 'data-role="median" style="animation: vanish 1s"'
        ))),
    )
    h.expect_clean(
        "a bound mark with a nonzero animation endpoint stays drawn",
        shipped_with(styled(
            "@keyframes appear { from { opacity: 0 } to { opacity: 1 } } "
            '[data-name="Auth"] line[data-role="median"]{animation:appear 1s forwards}'
        )),
    )
    h.expect_clean(
        "a hidden animation endpoint without forwards fill mode does not persist",
        shipped_with(styled(
            "@keyframes vanish { from { opacity: 1 } to { opacity: 0 } } "
            '[data-name="Auth"] line[data-role="median"]{animation:vanish 1s}'
        )),
    )
    h.expect_clean(
        "a hidden 50 percent keyframe without an explicit 100 percent endpoint is not terminal",
        shipped_with(styled(
            "@keyframes vanish { from { opacity: 1 } 50% { opacity: 0 } } "
            '[data-name="Auth"] line[data-role="median"]{animation:vanish 1s forwards}'
        )),
    )
    h.expect_findings(
        "reverse direction retains the hidden 0 percent endpoint",
        shipped_with(styled(
            "@keyframes vanish { from { opacity: 0 } to { opacity: 1 } } "
            '[data-name="Auth"] line[data-role="median"]{animation:vanish 1s reverse forwards}'
        )), 1, "never drawn",
    )
    h.expect_clean(
        "alternate direction with one iteration retains the visible 100 percent endpoint",
        shipped_with(styled(
            "@keyframes vanish { from { opacity: 0 } to { opacity: 1 } } "
            '[data-name="Auth"] line[data-role="median"]{animation:vanish 1s alternate 1 forwards}'
        )),
    )
    h.expect_findings(
        "alternate direction with two iterations retains the hidden 0 percent endpoint",
        shipped_with(styled(
            "@keyframes vanish { from { opacity: 0 } to { opacity: 1 } } "
            '[data-name="Auth"] line[data-role="median"]{animation:vanish 1s alternate 2 forwards}'
        )), 1, "never drawn",
    )
    h.expect_clean(
        "animation names remain case-sensitive",
        shipped_with(styled(
            "@keyframes Vanish { from { opacity: 1 } to { opacity: 0 } } "
            '[data-name="Auth"] line[data-role="median"]{animation:vanish 1s forwards}'
        )),
    )
    h.expect_findings(
        "matching case-sensitive animation name hides the median",
        shipped_with(styled(
            "@keyframes Vanish { from { opacity: 1 } to { opacity: 0 } } "
            '[data-name="Auth"] line[data-role="median"]{animation:Vanish 1s forwards}'
        )), 1, "never drawn",
    )
    h.expect_findings(
        "a webkit animation with a webkit keyframe hides the median",
        shipped_with(styled(
            "@-webkit-keyframes vanish { from { opacity: 1 } to { opacity: 0 } } "
            '[data-name="Auth"] line[data-role="median"]{-webkit-animation:vanish 1s forwards}'
        )), 1, "never drawn",
    )
    h.expect_clean(
        "an invalid keyframe percentage is ignored without raising",
        shipped_with(styled(
            "@keyframes malformed { 25.% { opacity: 0 } nope% { opacity: 0 } } "
            '[data-name="Auth"] line[data-role="median"]{animation:malformed 1s forwards}'
        )),
    )
    h.expect_clean(
        "animated fill-opacity does not hide a stroked median",
        shipped_with(styled(
            "@keyframes fillaway { from { fill-opacity: 1 } to { fill-opacity: 0 } } "
            '[data-name="Auth"] line[data-role="median"]{animation:fillaway 1s forwards}'
        )),
    )
    h.expect_findings(
        "sibling animation rule hides only the matched series",
        shipped_with(
            (AUTH_G, '<g class="x"></g>' + AUTH_G),
            styled(
                "@keyframes vanish { from { opacity: 1 } to { opacity: 0 } } "
                '.x + [data-name="Auth"] line[data-role="median"]{animation:vanish 1s forwards}'
            ),
        ), 1, "series 'Auth'",
    )
    h.expect_clean(
        "impossible sibling animation rule passes",
        shipped_with(styled(
            "@keyframes vanish { from { opacity: 1 } to { opacity: 0 } } "
            '.missing + [data-name="Auth"] line[data-role="median"]{animation:vanish 1s forwards}'
        )),
    )
    quoted_selector_css = (
        '[data-note="@keyframes vanish {"] { color: inherit }\n'
        "@keyframes real {\n  from { --b: \"}\"; opacity: 1 }\n  to { opacity: 0 }\n}\n"
        '[data-name="Auth"] rect { display: none }\n'
    )
    masked_css = verify.mask_keyframes(quoted_selector_css)
    h.check(
        "mask_keyframes preserves exact length, newlines and surrounding rule offsets",
        len(masked_css) == len(quoted_selector_css)
        and [idx for idx, ch in enumerate(masked_css) if ch == "\n"]
        == [idx for idx, ch in enumerate(quoted_selector_css) if ch == "\n"]
        and masked_css.startswith('[data-note="@keyframes vanish {"] { color: inherit }\n')
        and masked_css.index('[data-name="Auth"] rect { display: none }')
        == quoted_selector_css.index('[data-name="Auth"] rect { display: none }')
        and "@keyframes real" not in masked_css,
        "masked_css=%r" % masked_css,
    )
    h.check(
        "mask_keyframes handles unclosed keyframe at EOF without raising",
        len(verify.mask_keyframes("@keyframes open {\n  from { opacity: 0 }"))
        == len("@keyframes open {\n  from { opacity: 0 }")
        and verify.mask_keyframes("@keyframes open {\n  from { opacity: 0 }") == "                 \n                     ",
    )
    for title, css in (
        ("double-quoted @keyframes with opening brace in selector",
         '[data-note="@keyframes vanish {"]{color:inherit}'
         '[data-name="Auth"] rect{display:none}'),
        ("single-quoted @-webkit-keyframes with opening brace in selector",
         "[data-note='@-webkit-keyframes vanish {']{color:inherit}"
         '[data-name="Auth"] line[data-role="median"]{opacity:0}'),
        ("negated quoted @keyframes selector on the hiding rule itself",
         ':not([data-note="@keyframes vanish {"]) [data-name="Auth"] rect{display:none}'),
        ("unquoted non-prelude @keyframes attribute selector before a hiding rule",
         '[data-note=@keyframes]{color:inherit}[data-name="Auth"] rect{display:none}'),
        ("semicolon-terminated @keyframes statement before a hiding rule",
         '@keyframes stray;[data-name="Auth"] rect{display:none}'),
        ("quoted semicolon in selector attribute on a hiding rule",
         ':not([data-note="a;b"]) [data-name="Auth"] rect{display:none}'),
        ("genuine @keyframes followed by a static hiding rule",
         "@keyframes pulse{from{opacity:1}to{opacity:1}}"
         '[data-name="Auth"] rect{display:none}'),
        ("quoted @keyframes selector before a genuine hidden keyframe animation",
         '[data-note="@keyframes fake {"]{color:inherit}'
         '@keyframes vanish{from{--note:"}";opacity:1}to{opacity:0}}'
         '[data-name="Auth"] line[data-role="median"]{animation:vanish 1s forwards}'),
        ("@layer statement before a genuine hidden keyframe animation",
         "@layer base; @keyframes vanish{from{opacity:1}to{opacity:0}}"
         '[data-name="Auth"] line[data-role="median"]{animation:vanish 1s forwards}'),
    ):
        h.expect_findings(
            "%s still flags the hidden mark" % title,
            shipped_with(styled(css)), 1, "never drawn",
        )
    h.expect_findings(
        "quoted @keyframes selector does not swallow a following sibling hide rule",
        shipped_with(
            (AUTH_G, '<g class="x"></g>' + AUTH_G),
            styled(
                '[data-note="@keyframes vanish {"]{color:inherit}'
                '.x + [data-name="Auth"] rect{display:none}'
            ),
        ), 1, "series 'Auth'",
    )
    h.expect_clean(
        "unmatched quoted @keyframes selector with opening brace does not false-flag",
        shipped_with(styled('[data-note="@keyframes vanish {"] rect{display:none}')),
    )
    h.expect_clean(
        "quoted @keyframes selector beside a genuine visible keyframe animation passes",
        shipped_with(styled(
            '[data-note="@keyframes fake {"]{color:inherit}'
            '@keyframes appear{from{--note:"}";opacity:0}to{opacity:1}}'
            '[data-name="Auth"] line[data-role="median"]{animation:appear 1s forwards}'
        )),
    )
    # The HTML parser also reads an unquoted value (`display=none`) and an
    # attribute with no value at all (`<div hidden>`), so the checker must
    # read them too (#487 item 4). Quoted text that only spells an attribute
    # is not one.
    for title, swaps, count, needle in (
        ("display=none unquoted on the series group",
         [(AUTH_G, '<g display=none data-name="Auth"')], 1, "never drawn"),
        ("visibility=hidden unquoted on the series group",
         [(AUTH_G, '<g visibility=hidden data-name="Auth"')], 1, "never drawn"),
        ("opacity=0 unquoted on the box",
         [(AUTH_BOX, AUTH_BOX.replace("/>", " opacity=0 />"))], 1, "never drawn"),
        ("a boolean hidden on the page element around the svg",
         [('<div class="frame">', '<div class="frame" hidden>')], 5, "never drawn"),
        ("stroke=none unquoted on the median",
         [(AUTH_MEDIAN, AUTH_MEDIAN.replace('stroke="#2d3142"', "stroke=none"))],
         1, "paints nothing"),
        ("display=none unquoted on the bound label",
         [(AUTH_LABEL, AUTH_LABEL.replace('<text ', "<text display=none ", 1))],
         1, "hides its bound label"),
        # An unquoted value runs to whitespace or `>`, so a quote, `=` or `<`
        # inside it does not end it before the hide token.
        ("display:none after a quote in an unquoted style",
         [(AUTH_G, "<g style=font-family:'Geist';display:none data-name=\"Auth\"")],
         1, "never drawn"),
        ("display:none after = in an unquoted style",
         [(AUTH_G, '<g style=a=b;display:none data-name="Auth"')], 1, "never drawn"),
        ("display=none after a stray quote in an unquoted value",
         [(AUTH_G, '<g title=x"y display=none data-name="Auth"')], 1, "never drawn"),
        # A quote inside an unquoted value does not open a quoted one, so the
        # wrapper's tag still ends at its `>`, before the <svg>, and hides it.
        ("an unquoted style holding =\" on a wrapper around the svg",
         [(SVG_OPEN, '<span style=display:none;x="y>' + SVG_OPEN)],
         5, "never drawn"),
        ("an unquoted style holding =' on a wrapper around the svg",
         [(SVG_OPEN, "<span style=display:none;x='y>" + SVG_OPEN)],
         5, "never drawn"),
    ):
        h.expect_findings(
            "%s is %d finding(s)" % (title, count),
            shipped_with(*swaps), count, needle,
        )
    for title, swaps in (
        ("unquoted rx and stroke-width on the box",
         [(AUTH_BOX, AUTH_BOX.replace('rx="2"', "rx=2").replace(
             'stroke-width="1"', "stroke-width=1"))]),
        ("a quoted value that spells display=none",
         [(AUTH_G, '<g aria-label="display=none" data-name="Auth"')]),
        ("a boolean data attribute on the series group",
         [(AUTH_G, '<g data-pinned data-name="Auth"')]),
        ("one valueless attribute whose name holds a dot",
         [(AUTH_G, '<g data-note.hidden data-name="Auth"')]),
        # A quoted `>` does not end the tag.
        ("a quoted > inside the series group's aria-label",
         [(AUTH_G, '<g aria-label="not hidden > threshold" data-name="Auth"')]),
        # HTML splits attributes only at ASCII whitespace, so NBSP is a value
        # character.
        ("an unquoted value holding a no-break space",
         [(AUTH_G, '<g data-note=foo\u00a0hidden data-name="Auth"')]),
        # A quote inside a name belongs to the name: this is `x"display`.
        ("a valueful attribute whose name holds a quote",
         [(AUTH_G, '<g x"display=none data-name="Auth"')]),
    ):
        h.expect_clean("%s passes" % title, shipped_with(*swaps))
    # A bound mark may state paint that draws nothing. Its coordinates still
    # land on the scale, so the checker used to read a summary no reader sees.
    # Only the mark's own attribute and inline style count: a channel it does
    # not state may be inherited, and a stylesheet rule is the other class.
    for title, swaps in (
        ('stroke="none" on the median',
         [(AUTH_MEDIAN, AUTH_MEDIAN.replace('stroke="#2d3142"', 'stroke="none"'))]),
        ('stroke-width="0" on the median',
         [(AUTH_MEDIAN, AUTH_MEDIAN.replace('stroke-width="1.5"', 'stroke-width="0"'))]),
        ('stroke-opacity="0" on the median',
         [(AUTH_MEDIAN, AUTH_MEDIAN.replace('stroke-width="1.5"',
                                            'stroke-width="1.5" stroke-opacity="0"'))]),
        ('stroke="none" on whisker-lo',
         [(AUTH_WHISKER_LO, AUTH_WHISKER_LO.replace(
             'stroke="rgba(45,49,66,0.55)"', 'stroke="none"'))]),
        ('stroke="transparent" on whisker-hi',
         [(AUTH_WHISKER_HI, AUTH_WHISKER_HI.replace(
             'stroke="rgba(45,49,66,0.55)"', 'stroke="transparent"'))]),
        ('stroke-width="0" on a cap',
         [(AUTH_CAP, AUTH_CAP.replace('stroke-width="1"', 'stroke-width="0"'))]),
        ('style="stroke:none" on the median',
         [(AUTH_MEDIAN, AUTH_MEDIAN.replace("/>", ' style="stroke:none"/>'))]),
        ('style="stroke-width:0" on the median',
         [(AUTH_MEDIAN, AUTH_MEDIAN.replace('stroke-width="1.5"', "").replace(
             "/>", ' style="stroke-width:0"/>'))]),
        ('fill="none" and stroke="none" on the box',
         [(AUTH_BOX, AUTH_BOX.replace('fill="rgba(45,49,66,0.15)"', 'fill="none"')
           .replace('stroke="#4f5d75"', 'stroke="none"'))]),
        ('style="stroke:transparent" on whisker-lo',
         [(AUTH_WHISKER_LO, AUTH_WHISKER_LO.replace(
             'stroke="rgba(45,49,66,0.55)"', 'stroke="#4f5d75"').replace(
             "/>", ' style="stroke:transparent"/>'))]),
        ('style="stroke:#2d3142; stroke:none !important" on the median',
         [(AUTH_MEDIAN, AUTH_MEDIAN.replace(' stroke="#2d3142"', "").replace(
             "/>", ' style="stroke:#2d3142; stroke:none !important"/>'))]),
    ):
        h.expect_findings(
            "a bound mark with %s is one finding" % title,
            shipped_with(*swaps), 1, "paints nothing",
        )

    # Both polarities of the same rule: a mark that paints through either
    # channel, or inherits a channel it does not state, is honest.
    for title, swaps in (
        ("a hollow box with fill=none still stroked",
         [(AUTH_BOX, AUTH_BOX.replace('fill="rgba(45,49,66,0.15)"', 'fill="none"'))]),
        ("a box with fill-opacity=0 still stroked",
         [(AUTH_BOX, AUTH_BOX.replace('fill="rgba(45,49,66,0.15)"',
                                      'fill="#2d3142" fill-opacity="0"'))]),
        ("a median with no stroke of its own under a stroked series group",
         [(AUTH_G, '<g stroke="#4f5d75" data-name="Auth"'),
          (AUTH_MEDIAN, AUTH_MEDIAN.replace(' stroke="#2d3142"', ""))]),
        ("a median with a hairline stroke-width=0.5",
         [(AUTH_MEDIAN, AUTH_MEDIAN.replace('stroke-width="1.5"', 'stroke-width="0.5"'))]),
        ("a median whose inline style restores a colour over stroke=none",
         [(AUTH_MEDIAN, AUTH_MEDIAN.replace('stroke="#2d3142"', 'stroke="none"').replace(
             "/>", ' style="stroke:#2d3142"/>'))]),
        ("a cap with stroke-opacity=0.25",
         [(AUTH_CAP, AUTH_CAP.replace('stroke-width="1"',
                                      'stroke-width="1" stroke-opacity="0.25"'))]),
        ("a stroke-width in percent, 100%",
         [(AUTH_MEDIAN, AUTH_MEDIAN.replace('stroke-width="1.5"', 'stroke-width="100%"'))]),
        ("a width this checker cannot read is held to paint",
         [(AUTH_MEDIAN, AUTH_MEDIAN.replace('stroke-width="1.5"',
                                            'stroke-width="calc(1px + 1px)"'))]),
        ("a median whose !important stroke beats a later stroke:none",
         [(AUTH_MEDIAN, AUTH_MEDIAN.replace(' stroke="#2d3142"', "").replace(
             "/>", ' style="stroke:#2d3142 !important; stroke:none"/>'))]),
        ("a median whose later !important stroke beats stroke:none",
         [(AUTH_MEDIAN, AUTH_MEDIAN.replace(' stroke="#2d3142"', "").replace(
             "/>", ' style="stroke:none; stroke:#2d3142 !important"/>'))]),
        ("a median whose last !important declaration wins",
         [(AUTH_MEDIAN, AUTH_MEDIAN.replace(' stroke="#2d3142"', "").replace(
             "/>", ' style="stroke:none !important; stroke:#2d3142 !important"/>'))]),
        ("a median whose ! important wins with a space after the bang",
         [(AUTH_MEDIAN, AUTH_MEDIAN.replace(' stroke="#2d3142"', "").replace(
             "/>", ' style="stroke:#2d3142 ! important; stroke:none"/>'))]),
    ):
        h.expect_clean("%s passes" % title, shipped_with(*swaps))
    h.expect_clean(
        "a stylesheet rule removing a bound stroke is the other class of the "
        "issue, and passes here",
        shipped_with(styled('line[data-role="median"]{stroke:none}')),
    )

    for title, swaps in (
        ("the focal series painted through var(--color-accent)",
         [(CHECKOUT_BOX, CHECKOUT_BOX.replace(
             'fill="rgba(191,69,32,0.12)" stroke="#bf4520"',
             'fill="var(--color-accent)" fill-opacity="0.12" stroke="var(--color-accent)"'))]),
        ("an attribute selector painting only the focal series",
         [styled('[data-name="Checkout"] rect{stroke:var(--color-accent)}')]),
        ("a muted box stroked through var(--color-muted)",
         [(AUTH_BOX, AUTH_BOX.replace('stroke="#4f5d75"', 'stroke="var(--color-muted)"'))]),
        ("a muted hsl() fill", [auth_fill('fill="hsl(218,19%,38%)"')]),
        ("a type selector painting a muted stroke", [styled("line{stroke:#4f5d75}")]),
        ("a series group that states visibility and a nonzero opacity",
         [(AUTH_G, '<g visibility="visible" opacity="0.9" data-name="Auth"')]),
        ("stroke=\"currentColor\" on a muted box when inherited color is house ink",
         [(AUTH_BOX, AUTH_BOX.replace('stroke="#4f5d75"', 'stroke="currentColor"'))]),
        ("an accent color on a muted series that never uses currentColor",
         [styled('[data-name="Auth"]{color:#bf4520}')]),
        ("accent color on the focal series while a muted sibling uses stroke=\"currentColor\"",
         [styled('[data-name="Checkout"]{color:#bf4520}'),
          (AUTH_BOX, AUTH_BOX.replace('stroke="#4f5d75"', 'stroke="currentColor"'))]),
        ("background-color:#bf4520 does not count as CSS color for currentColor",
         [styled('[data-name="Auth"]{background-color:#bf4520}'),
          (AUTH_BOX, AUTH_BOX.replace('stroke="#4f5d75"', 'stroke="currentColor"'))]),
        ("fill:url(#currentColor) under accent color is not the currentColor keyword",
         [styled('[data-name="Auth"]{color:#bf4520}[data-name="Auth"] rect{fill:url(#currentColor)}')]),
        ("a commented-out /* --muted: currentColor; */ does not taint --muted",
         [styled(':root{--muted:#4f5d75;/* --muted:currentColor; */}'
                 '[data-name="Auth"]{color:#bf4520}[data-name="Auth"] rect{stroke:var(--muted)}')]),
        ("disjoint sibling <g>s with accent color and currentColor do not combine",
         [(AUTH_BOX, '<g style="color:#bf4520"><line x1="0" y1="0" x2="0" y2="0"/></g>'
           '<g stroke="currentColor">' + AUTH_BOX + '</g>')]),
        ("an unrelated page element .eyebrow{color:#bf4520} does not reach currentColor",
         [styled(".eyebrow{color:#bf4520}"),
          (AUTH_BOX, AUTH_BOX.replace('stroke="#4f5d75"', 'stroke="currentColor"'))]),
        ("<text fill=\"currentColor\"> under accent color is excluded from mark accent",
         [styled('[data-name="Auth"]{color:#bf4520}'),
          (AUTH_BOX, AUTH_BOX + '<text x="0" y="0" fill="currentColor">note</text>')]),
        ("an impossible sibling combinator color:#bf4520 does not reach currentColor",
         [styled('.missing + [data-name="Auth"]{color:#bf4520}'),
          (AUTH_BOX, AUTH_BOX.replace('stroke="#4f5d75"', 'stroke="currentColor"'))]),
        ("an HTML <style> character reference stroke:&#99;urrentColor stays literal outside <svg>",
         [styled('[data-name="Auth"]{color:#bf4520}[data-name="Auth"] rect{stroke:&#99;urrentColor}')]),
        ("an SVG <style> CDATA character reference --cc:&#99;urrentColor stays literal",
         [(AUTH_G, '<style><![CDATA[:root{--cc:&#99;urrentColor}]]></style>' + AUTH_G),
          styled('[data-name="Auth"]{color:#bf4520}[data-name="Auth"] rect{stroke:var(--cc)}')]),
    ):
        h.expect_clean("%s passes" % title, shipped_with(*swaps))

    # A <style> rule hides as surely as an attribute. Rules tied to one
    # series count against it; type-only rules count against every series
    # they could reach, and so does a rule hiding an element around the svg.
    for title, swaps, count in (
        ('[data-name="Auth"]{display:none}',
         [styled('[data-name="Auth"]{display:none}')], 1),
        ("#auth{display:none} on the series id",
         [styled("#auth{display:none}"), (AUTH_G, '<g id="auth" data-name="Auth"')], 1),
        ('[data-name="Auth"] rect{visibility:hidden}',
         [styled('[data-name="Auth"] rect{visibility:hidden}')], 1),
        ('[data-name="Auth"] line{display:none !important}',
         [styled('[data-name="Auth"] line{display:none !important}')], 1),
        ("a type-only g{opacity:0}", [styled("g{opacity:0}")], 5),
        (".frame{display:none} on the page element around the svg",
         [styled(".frame{display:none}")], 5),
    ):
        h.expect_findings(
            "a stylesheet rule %s is %d never-drawn finding(s)" % (title, count),
            shipped_with(*swaps), count, "never drawn",
        )
    # A <style> rule can hide a bound label while its series still draws
    # (#487 item 1). A rule hiding the whole series stays one never-drawn
    # finding, above.
    for title, swaps, count in (
        ("text[data-name]{display:none}", [styled("text[data-name]{display:none}")], 5),
        ('[data-name="Auth"] text{visibility:hidden}',
         [styled('[data-name="Auth"] text{visibility:hidden}')], 1),
        ('text[data-name="Auth"]{opacity:0}', [styled('text[data-name="Auth"]{opacity:0}')], 1),
        ('text[data-name="Auth"]{fill-opacity:0}',
         [styled('text[data-name="Auth"]{fill-opacity:0}')], 1),
        (".tag{display:none} on a group around the label",
         [styled(".tag{display:none}"), (AUTH_LABEL, '<g class="tag">%s</g>' % AUTH_LABEL)], 1),
        (".tag{fill-opacity:0} on a group around the label",
         [styled(".tag{fill-opacity:0}"), (AUTH_LABEL, '<g class="tag">%s</g>' % AUTH_LABEL)], 1),
        ('fill-opacity="0" on a group around the label',
         [(AUTH_LABEL, '<g fill-opacity="0">%s</g>' % AUTH_LABEL)], 1),
        ("g[data-q1]{fill-opacity:0} on every series", [styled("g[data-q1]{fill-opacity:0}")], 5),
        ("svg{fill-opacity:0} on the page", [styled("svg{fill-opacity:0}")], 5),
        (".n{display:none} on the label's tspan",
         [styled(".n{display:none}"),
          (AUTH_LABEL, AUTH_LABEL.replace(">Auth</text>", '><tspan class="n">Auth</tspan></text>'))], 1),
        (".outer .inner{display:none} on a nested tspan",
         [styled(".outer .inner{display:none}"),
          (AUTH_LABEL, AUTH_LABEL.replace(
              ">Auth</text>", '><tspan class="outer"><tspan class="inner">Auth</tspan></tspan></text>'))], 1),
    ):
        h.expect_findings(
            "a stylesheet rule %s is %d hidden-label finding(s)" % (title, count),
            shipped_with(*swaps), count, "hides its bound label",
        )
    h.expect_clean(
        "a rule .inner .outer{display:none} on nested tspans with no .inner around "
        "the .outer matches nothing and passes",
        shipped_with(styled(".inner .outer{display:none}"),
                     (AUTH_LABEL, AUTH_LABEL.replace(
                         ">Auth</text>",
                         '><tspan class="outer"><tspan class="inner">Auth</tspan></tspan></text>'))),
    )
    for title, css in (
        ("a label rule that only paints", "text[data-name]{fill:#2d3142}"),
        ("a label rule with a nonzero opacity", "text[data-name]{opacity:0.8}"),
        ("a hollow box (fill-opacity:0 still draws its stroke)",
         '[data-role="box"]{fill-opacity:0}'),
    ):
        h.expect_clean("%s passes" % title, shipped_with(styled(css)))
    for title, css in (
        ("a hiding rule on a class used only outside the svg", ".eyebrow{display:none}"),
        ("a type-only hiding rule no chart element can match", "p{opacity:0}"),
    ):
        h.expect_clean("%s passes" % title, shipped_with(styled(css)))

    for bogus in ("</ g>", "</>"):
        h.expect_findings(
            "a bogus end tag does not break a sibling hide (%s)" % bogus,
            shipped_with(
                (AUTH_BOX, '<a class="x">%s</a>' % bogus + AUTH_BOX),
                styled("a.x + rect{display:none}"),
            ), 1, "series 'Auth'",
        )
        h.expect_clean(
            "an unrelated bogus-end-tag sibling rule passes (%s)" % bogus,
            shipped_with(
                (AUTH_BOX, '<a class="x">%s</a>' % bogus + AUTH_BOX),
                styled("a.y + rect{display:none}"),
            ),
        )

    for title, opening, closing, selector in (
        ("a paragraph implicitly closed by figure", '<p>intro<figure>', '</figure>',
         'p + figure rect'),
        ("a list item implicitly closed by another list item", '<ul><li>intro<li>', '</li></ul>',
         'li + li rect'),
        ("unreliable page-level child and descendant relationships",
         '<p>intro<figure>', '</figure>', 'body > p + figure > svg rect'),
    ):
        h.expect_findings(
            "%s cannot let hidden series pass" % title,
            shipped_with((SVG_OPEN, opening + SVG_OPEN), ('</svg>', '</svg>' + closing),
                         styled(selector + '{display:none}')),
            5, "never drawn",
        )

    h.expect_findings(
        "an HTML void name in SVG still contains its child before Auth",
        shipped_with((AUTH_G, '<source class="x"><g></g></source>' + AUTH_G),
                     styled('.x + [data-name="Auth"] rect{display:none}')),
        1, "series 'Auth'",
    )
    h.expect_findings(
        "a self-closing SVG source does not leave an open container",
        shipped_with((AUTH_G, '<source class="x"/>' + AUTH_G),
                     styled('.x + [data-name="Auth"] rect{display:none}')),
        1, "series 'Auth'",
    )
    h.expect_findings(
        "a browser-created body does not discard the sibling rule",
        shipped_with(('<body>', ''), ('</body>', ''),
                     (AUTH_G, '<g class="x"></g>' + AUTH_G),
                     styled('body .x + [data-name="Auth"] rect{display:none}')),
        1, "series 'Auth'",
    )
    for subject in ("p", "br", "unrecorded-element"):
        h.expect_clean(
            "a non-ancestor subject %s does not hide the page" % subject,
            shipped_with(styled('h1 + %s{display:none}' % subject)),
        )
    h.expect_findings(
        "a browser-created subject can hide its descendants",
        shipped_with(('<body>', ''), ('</body>', ''),
                     styled('head + body{display:none}')),
        5, "never drawn",
    )
    h.expect_findings(
        "browser-created head and body still hide every series",
        shipped_with(('<head>', ''), ('</head>', ''), ('<body>', ''), ('</body>', ''),
                     styled('head + body{display:none}')),
        5, "never drawn",
    )
    h.expect_findings(
        "an SVG namesake does not rule out a browser-created tbody ancestor",
        shipped_with((SVG_OPEN, '<table><tr><td>' + SVG_OPEN),
                     ('</svg>', '</svg></td></tr></table>'),
                     (AUTH_G, '<tbody></tbody><g class="x"></g>' + AUTH_G),
                     styled('tbody .x + [data-name="Auth"] rect{display:none}')),
        1, "series 'Auth'",
    )
    h.expect_named(
        "an HTML breakout makes later sibling relationships conservative",
        shipped_with((AUTH_G, '<span class="x"/>' + AUTH_G),
                     (AUTH_BOX, '<a class="y"></a>' + AUTH_BOX),
                     styled('.x [data-name="Auth"] .y + rect{display:none}')),
        "series 'Auth' has a bound <rect> hidden",
    )

    before_auth = (AUTH_G, '<g class="x"></g><!-- sibling -->' + AUTH_G)
    for selector in ('.x + [data-name="Auth"] rect',
                     '.x ~ [data-name="Auth"] rect',
                     'svg > .x + [data-name="Auth"] > rect',
                     '.frame svg .x + [data-name="Auth"] rect',
                     'svg|g.x + [data-name="Auth"] rect',
                     ':is(.x, .unknown) + [data-name="Auth"] rect'):
        findings = h.run(shipped_with(before_auth, styled(selector + '{display:none}')))
        h.check("sibling rule %s hides only Auth" % selector,
                len(findings) == 1 and "series 'Auth'" in findings[0]
                and "never drawn" in findings[0], "findings=%s" % findings)

    for selector in ('.missing + [data-name="Auth"] rect',
                     '.missing ~ [data-name="Auth"] rect',
                     '[data-name="Catalog"] + [data-name="Auth"] rect',
                     '[data-name="Auth"] + [data-name="Checkout"] rect',
                     '.x + [data-name="Auth"] > g rect',
                     '.x + .missing:is(.anything) rect'):
        h.expect_clean("impossible sibling rule %s passes" % selector,
                       shipped_with(before_auth, styled(selector + '{display:none}')))

    for selector, expected in (
        ('[data-name="Auth"] + [data-name="Catalog"] rect', "Catalog"),
        ('[data-name="Auth"] ~ [data-name="Checkout"] line', "Checkout"),
        ('[data-role="whisker-lo"] + [data-role="whisker-hi"]', "Auth"),
        ('.x + [data-name="Auth"]', "Auth"),
    ):
        if selector.startswith('[data-role'):
            selector = '[data-name="Auth"] ' + selector
        findings = h.run(shipped_with(before_auth, styled(selector + '{opacity:0}')))
        h.check("real sibling rule %s still hides %s" % (selector, expected),
                len(findings) == 1 and "series %r" % expected in findings[0]
                and "never drawn" in findings[0], "findings=%s" % findings)

    h.expect_findings(
        "sibling accent rule still catches a second focal series",
        shipped_with(before_auth, styled('.x + [data-name="Auth"] rect{fill:#bf4520}')),
        1, "at most one focal",
    )
    h.expect_clean(
        "impossible sibling accent rule does not add a focal series",
        shipped_with(styled('.missing + [data-name="Auth"] rect{fill:#bf4520}')),
    )
    h.expect_findings(
        "a sibling rule hides only Auth's label",
        shipped_with(before_auth, styled('.x + [data-name="Auth"] text{fill-opacity:0}')),
        1, "hides its bound label",
    )
    h.expect_findings(
        "a sibling tspan rule hides a bound label",
        shipped_with(styled('tspan + tspan{display:none}'),
                     (AUTH_LABEL, AUTH_LABEL.replace(
                         '>Auth</text>', '><tspan>A</tspan><tspan>uth</tspan></text>'))),
        1, "hides its bound label",
    )
    for combinator, names in (("+", ()), ("~", ("Auth",))):
        source = shipped_with(
            (AUTH_G, '<g class="x"></g><g></g>' + AUTH_G),
            styled('.x %s [data-name="Auth"] rect{display:none}' % combinator),
        )
        findings = h.run(source)
        h.check("%s respects intervening element siblings" % combinator,
                len(findings) == len(names)
                and all("series %r" % name in findings[index]
                        for index, name in enumerate(names)), "findings=%s" % findings)

    h.expect_findings(
        "a descendant sibling inside a nested group hides only Auth",
        shipped_with((AUTH_BOX, '<g class="nested"><g class="x"></g>' + AUTH_BOX + '</g>'),
                     styled('[data-name="Auth"] > .nested .x + rect{display:none}')),
        1, "series 'Auth'",
    )
    h.expect_findings(
        "a sibling rule on a page ancestor still hides every series",
        shipped_with(('<div class="frame">', '<div class="x"></div><div class="frame">'),
                     styled('.x + .frame{display:none}')),
        5, "never drawn",
    )
    h.expect_findings(
        "unknown pseudo-classes retain surrounding attribute constraints",
        shipped_with(before_auth,
                     (AUTH_G, '<g data-note="x:y" data-name="Auth"'),
                     styled('.x + [data-note="x:y"]:is(.unknown) rect{display:none}')),
        1, "series 'Auth'",
    )
    h.expect_findings(
        "duplicate sibling attributes use the browser's first attribute",
        shipped_with((AUTH_G, '<g class="x" class="missing"></g>' + AUTH_G),
                     styled('.x + [data-name="Auth"] rect{display:none}')),
        1, "series 'Auth'",
    )
    fallback_rules = verify.selector_rules(
        '<style>.x + [data-name="Auth"] rect{display:none}</style>', lambda css: True)
    h.check(
        "an unknown element position fails closed only within the selector suffix",
        verify.css_matches("rect", set(), [("g", {"[data-name=auth]"})], fallback_rules)
        and not verify.css_matches("rect", set(), [("g", {"[data-name=catalog]"})], fallback_rules)
        and not verify.css_matches("line", set(), [("g", {"[data-name=auth]"})], fallback_rules),
    )

    # Every compound left of the subject must match a strict ancestor, in
    # order: never the element itself, a sibling or a descendant.
    for title, css, count, needle in (
        ("body .frame{display:none} (a real ancestor)", "body .frame{display:none}",
         5, "never drawn"),
        ('svg > g[data-name="Auth"]{display:none} (its real parent)',
         'svg > g[data-name="Auth"]{display:none}', 1, "never drawn"),
        (".frame rect painting the accent (an ancestor outside the svg)",
         ".frame rect{fill:#bf4520}", 1, "at most one focal"),
        ('[role="img"] [data-name="Auth"] rect painting the accent',
         '[role="img"] [data-name="Auth"] rect{fill:#bf4520}', 1, "at most one focal"),
    ):
        h.expect_findings(
            "a rule %s is %d finding(s)" % (title, count),
            shipped_with(styled(css)), count, needle,
        )
    for title, css in (
        (".frame .frame{display:none} (no .frame around the .frame)",
         ".frame .frame{display:none}"),
        ('g g[data-name="Auth"]{display:none} (no <g> around Auth)',
         'g g[data-name="Auth"]{display:none}'),
        ('[data-name="Auth"] [data-name="Auth"] rect painting the accent',
         '[data-name="Auth"] [data-name="Auth"] rect{fill:#bf4520}'),
        ('g [data-name="Auth"] rect painting the accent (no <g> around Auth)',
         'g [data-name="Auth"] rect{fill:#bf4520}'),
    ):
        h.expect_clean("a rule %s matches nothing and passes" % title,
                       shipped_with(styled(css)))

    h.expect_out_of_scope(
        "data-value on a <circle> never claims a file — the beeswarm contract",
        "<svg role='img'><title>t</title><desc>A beeswarm of requests.</desc>"
        '<circle data-value="90" cx="260" cy="230" r="4"/>'
        "</svg>",
        "fixture.html",
    )

    h.check(
        "no shipped box-plot file declares data-value on a circle, data-series, "
        "data-ranks or data-size, so no sibling verifier claims one",
        all(not re.search(r"<circle[^>]*data-value\s*=",
                          path.read_text(encoding="utf-8"))
            and not re.search(r"data-(series|ranks|size)\s*=",
                              path.read_text(encoding="utf-8"))
            for path in SHIPPED),
    )

    for sibling in ("verify-slopegraph.py", "verify-bump.py",
                    "verify-bubble.py", "verify-beeswarm.py",
                    "verify-git-graph.py"):
        script = ROOT / "scripts" / sibling
        if not script.is_file():
            print("skip  %s not on this branch; treaty case not applicable"
                  % sibling)
            continue
        result = subprocess.run(
            [sys.executable, str(script)] + [str(p) for p in SHIPPED],
            capture_output=True, text=True,
        )
        h.check(
            "%s skips all three shipped box-plot files" % sibling,
            result.returncode == 0
            and "3 file(s) skipped as out of scope" in result.stdout,
            "exit=%d stdout=%s" % (result.returncode, result.stdout.strip()),
        )

    sentinel = ROOT / "example-box-plot-fixture.html"
    existed = sentinel.exists()
    if not existed:
        sentinel.write_text("KEEP ME\n", encoding="utf-8")
    try:
        h.run(honest())
        h.check(
            "a pre-existing file sharing a fixture name is never touched",
            sentinel.exists() and sentinel.read_text(encoding="utf-8") == "KEEP ME\n",
            "%s was overwritten or deleted by the harness" % sentinel,
        )
    finally:
        if not existed and sentinel.exists():
            sentinel.unlink()

    h.check(
        "fixtures are written outside the repository",
        not str(h.dir).startswith(str(ROOT)),
        "fixture dir %s is inside %s" % (h.dir, ROOT),
    )

    print()
    if h.failures:
        print("%d of %d case(s) failed." % (h.failures, h.count))
        return 1
    print("OK box-plot checker: %d case(s), both polarities" % h.count)
    return 0


if __name__ == "__main__":
    sys.exit(main())
