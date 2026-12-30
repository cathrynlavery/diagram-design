#!/usr/bin/env python3
"""Adversarial cases for verify-arc-diagram.py, both polarities.

Every case is named for exactly what it asserts. The negative half matters
as much as the positive: a checker that fires on an honest figure, on the
parent dependency graph, or on a sibling contract's files gets widened or
switched off, and then it guards nothing.

The scope treaty is pinned here in both directions: fixtures prove that
`data-value` on a <circle> (the beeswarm contract) never claims a file for
this checker, and every sibling per-file verifier present on the branch is
run as a subprocess against the shipped arc-diagram examples and must skip
all three.

Fixtures live in a per-process temporary directory, never under the
repository root.

Exit: 0 all pass, 1 any failure.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

verify = __import__("verify-arc-diagram")

ASSETS = ROOT / "skills/diagram-design/assets"
SHIPPED = [ASSETS / name for name in (
    "example-arc-diagram.html", "example-arc-diagram-dark.html",
    "example-arc-diagram-full.html",
)]

HEAD = """<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><title>t</title></head><body>
<svg viewBox="0 0 1000 500" xmlns="http://www.w3.org/2000/svg" role="img"
     aria-labelledby="arc-diagram-title arc-diagram-desc">
  <title id="arc-diagram-title">t</title>
  <desc id="arc-diagram-desc">Arc diagram fixture.</desc>
"""
TAIL = "</svg></body></html>\n"

Y = 400
PITCH = 140
ORIGIN = 80
INK = "rgba(45,49,66,0.45)"
ACCENT = "#bf4520"


def x_of(index: int) -> float:
    return ORIGIN + index * PITCH


def node(name: str, index: int, *, cy=None, cx=None, extra=""):
    cx = x_of(index) if cx is None else cx
    cy = Y if cy is None else cy
    return (
        '  <circle data-name="%s" cx="%g" cy="%g" r="6" fill="rgba(45,49,66,0.55)" '
        'stroke="#4f5d75"%s/>\n'
        '  <text data-name="%s" x="%g" y="428">%s</text>\n'
        % (name, cx, cy, (" " + extra) if extra else "", name, cx, name)
    )


def arc(frm: str, to: str, span: int, i: int, j: int, *,
        r=None, sweep="1", stroke=None, extra="", d=None):
    xa, xb = sorted([x_of(i), x_of(j)])
    radius = (xb - xa) / 2.0 if r is None else r
    stroke = INK if stroke is None else stroke
    if d is None:
        d = "M %g,%g A %g,%g 0 0 %s %g,%g" % (xa, Y, radius, radius, sweep, xb, Y)
    return (
        '  <path data-from="%s" data-to="%s" data-span="%s" d="%s" fill="none" '
        'stroke="%s" stroke-width="1.2"%s/>\n'
        % (frm, to, span, d, stroke, (" " + extra) if extra else "")
    )


def honest(*extra: str) -> str:
    return document(
        node("A", 0), node("B", 1), node("C", 2), node("D", 3), node("E", 4),
        arc("A", "B", 1, 0, 1),
        arc("B", "C", 1, 1, 2),
        arc("C", "D", 1, 2, 3),
        arc("D", "E", 1, 3, 4),
        arc("A", "C", 2, 0, 2),
        arc("A", "E", 4, 0, 4, stroke=ACCENT),
        *extra,
    )


def document(*blocks: str) -> str:
    return HEAD + "".join(blocks) + TAIL


class Harness:
    def __init__(self):
        self.failures = 0
        self.count = 0
        self.dir = Path(tempfile.mkdtemp(prefix="arc-diagram-fixtures-"))

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def path_for(self, name: str) -> Path:
        return self.dir / name

    def run(self, source: str, name: str = "example-arc-diagram-fixture.html") -> list:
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
        detected = verify.looks_like_arc_diagram(
            path, path.read_text(encoding="utf-8")
        )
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
    for path in SHIPPED:
        h.check("shipped %s exists" % path.name, path.is_file())
        findings = verify.check(path)
        h.check(
            "shipped %s is clean" % path.name,
            findings == [],
            "findings=%s" % findings,
        )

    h.expect_clean("an honest synthetic arc diagram passes", honest())

    # A <style> rule outranks every stroke and visibility attribute, so it can
    # repaint or hide the imports the checker read. Paint is refused outright
    # (stroke and fill are SVG-only); a hiding rule is refused when its
    # selector can reach the figure.
    def styled(css: str) -> str:
        return honest().replace("</head>", "<style>%s</style></head>" % css, 1)

    for css in ("path[data-from]{stroke:#bf4520 !important}",
                "path{stroke:#bf4520}",
                "[data-span]{fill:#bf4520}",
                "path[data-from]{display:none}",
                "circle{visibility:hidden}",
                "svg{opacity:0}",
                "svg{opacity:0 !important}",
                "[data-span]{stroke-opacity:0}",
                "[role]{display:none}",
                "body{display:none}",
                "@media print{path{display:none}}"):
        h.expect_findings("a <style> rule %s is one finding" % css,
                          styled(css), 1, "<style> rule")
    for css in ("svg{display:block;width:100%}",
                "body{display:flex}",
                "h1{display:none}",
                ".footer{display:none}",
                "g{visibility:hidden}",
                "p.note{opacity:0}",
                "path{stroke-width:2}",
                "svg{opacity:0.9}"):
        h.expect_clean("a <style> rule %s passes" % css, styled(css))

    h.expect_findings(
        "a hiding rule reaching a mark with a quoted > in an attribute is one finding",
        styled(".concealed{display:none}").replace(
            node("C", 2),
            node("C", 2).replace('<circle ', '<circle aria-label="x>y" class="concealed" ', 1),
            1,
        ),
        1,
        "<style> rule",
    )

    def headed(block: str) -> str:
        return honest().replace("</head>", block + "</head>", 1)

    for title, block in (
        ("rules wrapped in <!-- --> inside <style>",
         "<style><!--\npath[data-from]{stroke:#bf4520}\n--></style>"),
        ("an end tag written </style >", "<style>path[data-from]{stroke:#bf4520}</style >"),
        ("an unclosed <style>", "<style>path[data-from]{stroke:#bf4520}"),
        ("a nested rule after stroke", "<style>path[data-from]{stroke:#bf4520;&:hover{color:red}}</style>"),
        ("a nested rule after display:none",
         "<style>path[data-from]{display:none;&:hover{color:red}}</style>"),
        ("an attribute value holding a space",
         '<style>circle[data-name="Order Service"]{display:none}</style>'),
        ("the all shorthand", "<style>path[data-from]{all:unset}</style>"),
        ("stroke-width:0", "<style>path{stroke-width:0}</style>"),
        ("stroke-width:0px !important", "<style>path{stroke-width:0px !important}</style>"),
        ("a block left open at the end", "<style>path[data-from]{display:none</style>"),
    ):
        h.expect_findings("a <style> block with %s is one finding" % title,
                          headed(block), 1, "<style> rule")
    # A custom skin's --color-accent is the accent: its leftward import is
    # legal and a second arc in that color is a second focal claim.
    custom = re.sub("(?i)#bf4520", "#2a6fdb", SHIPPED[0].read_text(encoding="utf-8"))
    h.expect_clean("the light example re-skinned with a custom accent passes", custom)
    muted = [m for m in re.finditer(r"<path[^>]*data-from[^>]*>", custom)
             if "2a6fdb" not in m.group(0)][0]
    h.expect_findings(
        "a second arc in the custom accent is one finding",
        custom[:muted.start()]
        + re.sub(r'stroke="[^"]+"', 'stroke="#2a6fdb"', muted.group(0), count=1)
        + custom[muted.end():],
        1, "wear the accent",
    )
    light = SHIPPED[0].read_text(encoding="utf-8")
    logo = '<svg class="logo" viewBox="0 0 10 10"><circle cx="5" cy="5" r="4"/></svg>'
    first_svg = light.index("<svg")
    h.expect_findings(
        "a hiding rule still reaches the imports when a logo <svg> comes first",
        (light[:first_svg] + logo + light[first_svg:]).replace(
            "</head>", "<style>path[data-from]{display:none}</style></head>", 1),
        1, "<style> rule",
    )
    h.expect_findings(
        "a rule hiding the unbound arrowhead inside the diagram is one finding",
        light.replace("</head>", "<style>polygon{display:none}</style></head>", 1),
        1, "<style> rule",
    )
    h.expect_clean(
        "another component's --color-accent does not re-skin the diagram",
        custom.replace("</style>", ".card{--color-accent:#008800}\n</style>", 1),
    )
    h.expect_clean(
        "a nested skin's accent wins over its parent's",
        custom.replace("--color-accent: #2a6fdb;",
                       "--color-accent: #bf4520;\n      .frame { --color-accent: #2a6fdb; }", 1),
    )
    h.expect_clean(
        "a final --color-accent in a block left open at the end of <style> counts",
        custom.replace("--color-accent: #2a6fdb;", "--color-accent: #bf4520;", 1).replace(
            "</head>", "<style>:root{--color-accent:#2a6fdb</style></head>", 1),
    )
    h.expect_clean(
        "a --color-accent inside a CSS comment is ignored",
        light.replace("</style>", "/* --color-accent: #2d3142; */\n</style>", 1),
    )
    h.expect_clean(
        "an earlier --color-accent overridden by the skin's own is ignored",
        light.replace("<style>", "<style>:root{--color-accent:#2d3142}", 1),
    )
    h.expect_named(
        "a <style> rule that moves marks inside <!-- --> is still refused",
        headed("<style><!--\npath{transform:translate(1px)}\n--></style>"),
        "positions a mark with CSS",
    )
    for title, block in (
        ("a <style> inside a real HTML comment",
         "<!-- <style>path{stroke:#bf4520}</style> -->"),
        ("a 0%/100% fade keyframe", "<style>@keyframes fade{0%{opacity:0}100%{opacity:1}}</style>"),
        ("a from/to fade keyframe", "<style>@keyframes fade{from{opacity:0}to{opacity:1}}</style>"),
        ("a prefixed fade keyframe",
         "<style>@-webkit-keyframes fade{0%{opacity:0}to{opacity:1}}</style>"),
        ("an all reset on page chrome", "<style>button{all:unset}</style>"),
    ):
        h.expect_clean("%s passes" % title, headed(block))

    tall = honest().replace(
        arc("A", "B", 1, 0, 1),
        arc("A", "B", 1, 0, 1, r=140),
        1,
    )
    h.expect_findings(
        "a neighbour drawn at a skip's radius is one finding",
        tall, 1, "height encodes the skip",
    )

    wrong_span = honest().replace(
        'data-from="A" data-to="E" data-span="4"',
        'data-from="A" data-to="E" data-span="2"',
        1,
    )
    h.expect_named(
        "a declared span that is not the seat count is a finding",
        wrong_span, "seats are",
    )

    h.expect_findings(
        "a second accent arc is one finding",
        document(
            node("A", 0), node("B", 1), node("C", 2), node("D", 3),
            arc("A", "B", 1, 0, 1, stroke=ACCENT),
            arc("B", "C", 1, 1, 2, stroke=ACCENT),
            arc("C", "D", 1, 2, 3),
        ),
        1, "at most one focal",
    )

    h.expect_findings(
        "a muted arc that imports leftward is one finding",
        honest().replace(
            'data-from="C" data-to="D"', 'data-from="D" data-to="C"', 1,
        ),
        1, "imports leftward",
    )

    h.expect_clean(
        "the accent arc may import leftward",
        honest().replace(
            'data-from="A" data-to="E"', 'data-from="E" data-to="A"', 1,
        ),
    )

    h.expect_findings(
        "sweep 0 draws the import under the seats",
        honest().replace(
            arc("A", "C", 2, 0, 2),
            arc("A", "C", 2, 0, 2, sweep="0"),
            1,
        ),
        1, "sweep=0",
    )

    h.expect_named(
        "a transform on an arc is a finding",
        honest().replace(
            arc("A", "B", 1, 0, 1),
            arc("A", "B", 1, 0, 1, extra='transform="translate(8,0)"'),
            1,
        ),
        "positions a mark",
    )

    for wrapper in ('<svg x="40">', '<svg y="12">',
                    '<svg viewBox="40 0 1000 500">'):
        h.expect_named(
            "an import inside nested %s is a finding" % wrapper,
            honest().replace(
                arc("A", "B", 1, 0, 1),
                wrapper + "\n" + arc("A", "B", 1, 0, 1) + "  </svg>\n",
                1,
            ),
            "nested <svg> viewport",
        )

    h.expect_clean(
        "a nested <svg> with no viewport attributes passes",
        honest().replace(
            arc("A", "B", 1, 0, 1),
            "<svg>\n" + arc("A", "B", 1, 0, 1) + "  </svg>\n",
            1,
        ),
    )

    for hide in ('style="display:none"', 'display="none"',
                 'visibility="hidden"', 'style="opacity: 0"',
                 'opacity="0%"'):
        h.expect_named(
            "a bound node with %s is a finding" % hide,
            honest().replace(
                node("C", 2), node("C", 2, extra=hide), 1,
            ),
            "hides a bound mark",
        )

    # The HTML tokenizer also reads unquoted attribute values and valueless
    # attributes. A hide declaration or transform written without quotes on
    # a mark or ancestor group moves or hides the mark in the browser.
    for hide in ('display=none', 'visibility=hidden', 'opacity=0', 'hidden'):
        h.expect_named(
            "a bound node with unquoted %s is a finding" % hide,
            honest().replace(
                node("C", 2), node("C", 2, extra=hide + " "), 1,
            ),
            "hides a bound mark",
        )

    h.expect_named(
        "a hidden import path with unquoted stroke-opacity is a finding",
        honest().replace(
            arc("A", "C", 2, 0, 2),
            arc("A", "C", 2, 0, 2, extra='stroke-opacity=0 '),
            1,
        ),
        "hides a bound mark",
    )

    for wrapper, close in (('<g display=none>', "</g>"),
                           ('<g visibility=hidden>', "</g>"),
                           ('<g style=display:none>', "</g>"),
                           ('<g hidden>', "</g>")):
        h.expect_named(
            "a bound node inside unquoted %s is a finding" % wrapper,
            honest().replace(
                node("C", 2),
                wrapper + "\n" + node("C", 2) + "  " + close + "\n",
                1,
            ),
            "hides a bound mark",
        )

    for title, wrapper, close in (
        ("a boolean data attribute on a wrapper", '<g data-pinned>', "</g>"),
        ("one valueless attribute whose name holds a dot", '<g data-note.hidden>', "</g>"),
        ("a quoted value that spells display=none", '<g aria-label="display=none">', "</g>"),
        ("a quoted > inside an attribute", '<g aria-label="not hidden > threshold">', "</g>"),
    ):
        h.expect_clean(
            "%s passes" % title,
            honest().replace(
                node("C", 2),
                wrapper + "\n" + node("C", 2) + "  " + close + "\n",
                1,
            ),
        )

    h.expect_named(
        "a hidden import path is a finding",
        honest().replace(
            arc("A", "C", 2, 0, 2),
            arc("A", "C", 2, 0, 2, extra='stroke-opacity="0"'),
            1,
        ),
        "hides a bound mark",
    )

    for wrapper, close in (('<g style="display: none">', "</g>"),
                           ('<g visibility="hidden">', "</g>"),
                           ("<defs>", "</defs>"),
                           ('<symbol id="s">', "</symbol>")):
        h.expect_named(
            "a bound node inside %s is a finding" % wrapper,
            honest().replace(
                node("C", 2),
                wrapper + "\n" + node("C", 2) + "  " + close + "\n",
                1,
            ),
            "hides a bound mark",
        )

    h.expect_clean(
        "an unbound decorative circle in <defs> passes",
        honest('  <defs><pattern id="p" width="4" height="4">'
               '<circle cx="2" cy="2" r="1" fill="#000"/></pattern></defs>\n'),
    )

    h.expect_clean(
        "a visible opacity on a bound node passes",
        honest().replace(
            node("C", 2), node("C", 2, extra='opacity="0.8"'), 1,
        ),
    )

    h.expect_named(
        "two nodes sharing a name is a finding",
        document(
            node("A", 0), node("A", 1), node("C", 2), node("D", 3),
            arc("A", "C", 2, 0, 2),
            arc("C", "D", 1, 2, 3),
            arc("A", "D", 3, 0, 3, stroke=ACCENT),
        ),
        "share data-name",
    )

    h.expect_findings(
        "three nodes is fail-closed",
        document(
            node("A", 0), node("B", 1), node("C", 2),
            arc("A", "B", 1, 0, 1),
            arc("B", "C", 1, 1, 2),
            arc("A", "C", 2, 0, 2, stroke=ACCENT),
        ),
        1, "3 verifiable",
    )

    h.expect_named(
        "an omitted fill is a finding",
        honest().replace('fill="none" stroke="%s"' % INK,
                         'stroke="%s"' % INK, 1),
        "fill=",
    )

    reversed_d = "M %g,%g A %g,%g 0 0 1 %g,%g" % (x_of(2), Y, PITCH, PITCH, x_of(0), Y)
    h.expect_named(
        "an arc drawn right to left is a finding",
        honest(arc("A", "C", 2, 0, 2, d=reversed_d)),
        "right to left",
    )

    h.expect_named(
        "an import path missing data-span is a finding",
        honest().replace('data-from="B" data-to="C" data-span="1" ',
                         'data-from="B" data-to="C" ', 1),
        "missing data-span",
    )

    h.expect_named(
        "a label without a readable x is a finding",
        honest().replace('<text data-name="B" x="%g" ' % x_of(1),
                         '<text data-name="B" ', 1),
        "no readable x",
    )

    for stroke in ("none", " Transparent ", "#abc0", "#2d314200",
                   "rgba(45,49,66,0)", "RGB(45 49 66 / 0%)", "rgba(0,0,0,-.1)",
                   "rgb(45 49 66 / none)", "rgba(45,49,66,/*note*/0)",
                   "rgb(45 49 66 /*c*/ / /*note*/ 0%)",
                   "rgba(45,49,66,/*unclosed)"):
        h.expect_findings(
            "an invisible %s stroke leaves the import undrawn" % stroke,
            honest().replace(INK, stroke, 1),
            1, "arc A→B has an invisible stroke",
        )

    for stroke in ("#abc1", "#2d314201", "rgb(0,0,0)", "rgba(45,49,66,0.28)",
                   "rgb(45 49 66 / 1%)", "rgba(45,49,66,/*note*/0.28)"):
        h.expect_clean(
            "a visible %s stroke passes" % stroke,
            honest().replace(INK, stroke, 1),
        )

    h.expect_named(
        "an invisible import does not count toward the three required arcs",
        document(
            node("A", 0), node("B", 1), node("C", 2), node("D", 3),
            arc("A", "B", 1, 0, 1),
            arc("B", "C", 1, 1, 2),
            arc("A", "D", 3, 0, 3, stroke="none"),
        ),
        "2 verifiable arc(s)",
    )

    for title, paint in (
        ("a CSS-variable stroke is a finding", 'stroke="var(--color-accent)"'),
        ("a currentColor stroke is a finding", 'stroke="currentColor"'),
        ("a class-painted arc is a finding", 'stroke="%s" class="accent"' % INK),
        ("an inline-style stroke is a finding", 'stroke="%s" style="stroke: %s"' % (INK, ACCENT)),
    ):
        h.expect_named(
            title,
            honest().replace('d="M %g,%g A %g,%g 0 0 1 %g,%g" fill="none" stroke="%s"'
                             % (x_of(1), Y, PITCH / 2, PITCH / 2, x_of(2), Y, INK),
                             'd="M %g,%g A %g,%g 0 0 1 %g,%g" fill="none" %s'
                             % (x_of(1), Y, PITCH / 2, PITCH / 2, x_of(2), Y, paint), 1),
            "paint the checker cannot read",
        )

    uneven = honest().replace(
        node("C", 2),
        node("C", 2, cx=x_of(2) + 40),
        1,
    )
    h.expect_named(
        "an uneven pitch is a finding",
        uneven, "pitch is shared",
    )

    h.expect_out_of_scope(
        "the parent dependency graph is not an arc diagram",
        "<svg role='img'><title>t</title><desc>A ranked dependency graph of "
        "packages.</desc>"
        '<rect x="80" y="80" width="160" height="56" rx="6"/>'
        "</svg>",
        "example-dependency-fixture.html",
    )

    h.expect_out_of_scope(
        "data-value on a <circle> never claims a file — the beeswarm contract",
        "<svg role='img'><title>t</title><desc>A beeswarm of requests.</desc>"
        '<circle data-value="90" cx="260" cy="230" r="4"/>'
        "</svg>",
        "fixture.html",
    )

    h.check(
        "no shipped arc-diagram file declares data-value on a circle, "
        "data-q1, data-series, data-ranks or data-size, so no sibling "
        "verifier claims one",
        all(not re.search(r"<circle[^>]*data-value\s*=",
                          path.read_text(encoding="utf-8"))
            and not re.search(r"data-(q1|series|ranks|size)\s*=",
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
            "%s skips all three shipped arc-diagram files" % sibling,
            result.returncode == 0
            and "3 file(s) skipped as out of scope" in result.stdout,
            "exit=%d stdout=%s" % (result.returncode, result.stdout.strip()),
        )

    sentinel = ROOT / "example-arc-diagram-fixture.html"
    existed = sentinel.exists()
    if existed:
        original = sentinel.read_bytes()
    else:
        original = b"KEEP ME\n"
        sentinel.write_bytes(original)
    try:
        h.run(honest())
        h.check(
            "a pre-existing file sharing a fixture name is never touched",
            sentinel.exists() and sentinel.read_bytes() == original,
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
    print("OK arc-diagram checker: %d case(s), both polarities" % h.count)
    return 0


if __name__ == "__main__":
    sys.exit(main())
