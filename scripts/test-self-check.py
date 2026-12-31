#!/usr/bin/env python3
"""Adversarial tests for the packaged skill self-check (self_check.py)."""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SELF_CHECK = ROOT / "skills/diagram-design/scripts/self_check.py"
ASSET_DIR = ROOT / "skills/diagram-design/assets"
TEMPLATE = ASSET_DIR / "template-motion.html"
EXAMPLE = ASSET_DIR / "example-policy-trace-animated.html"
STATIC_EXAMPLE = ASSET_DIR / "example-architecture.html"
PROBLEM_EXAMPLE = ASSET_DIR / "example-problem-investigation.html"


def load_self_check():
    spec = importlib.util.spec_from_file_location("self_check", SELF_CHECK)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    module = load_self_check()
    failures: list[str] = []

    def check_pass(label: str, path: Path) -> None:
        errors = module.verify(path)
        if errors:
            failures.append(f"{label}: expected pass, got {errors}")
        else:
            print(f"OK: {label} passes")

    def check_fail(label: str, source: str, needle: str) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            candidate = Path(scratch) / "candidate.html"
            candidate.write_text(source, encoding="utf-8")
            errors = module.verify(candidate)
        if not any(needle in error for error in errors):
            failures.append(f"{label}: expected an error containing {needle!r}, got {errors}")
        else:
            print(f"OK: {label} rejected")

    def check_source_pass(label: str, source: str) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            candidate = Path(scratch) / "candidate.html"
            candidate.write_text(source, encoding="utf-8")
            check_pass(label, candidate)

    explore_template = ASSET_DIR / "template-explore.html"
    explore = explore_template.read_text(encoding="utf-8")
    check_pass("shipped exploration template", explore_template)
    motion_spec = importlib.util.spec_from_file_location("verify_motion", ROOT / "scripts/verify-motion.py")
    assert motion_spec is not None and motion_spec.loader is not None
    motion = importlib.util.module_from_spec(motion_spec)
    motion_spec.loader.exec_module(motion)
    detail_match = re.search(r'<div data-detail="gateway">.*?</div>', explore)
    status_match = re.search(r'<p role="status" data-status.*?</p>', explore)
    assert detail_match is not None and status_match is not None
    detail, status = detail_match.group(), status_match.group()
    mutations = [
        ("missing directory", re.sub(r'<div data-detail="[^"]+">.*?</div>', "", explore), "expected one data-detail"),
        ("missing description", explore.replace(detail, ""), "expected one data-detail"),
        ("duplicate description", explore.replace(detail, detail + detail), "expected one data-detail"),
        ("unknown description", explore.replace('data-detail="gateway"', 'data-detail="unknown"'), "unknown node"),
        ("empty description", explore.replace(detail, '<div data-detail="gateway"><dt>Gateway</dt><dd> </dd></div>'), "readable description"),
        ("hidden description", explore.replace('<div data-detail="gateway">', '<div data-detail="gateway" hidden>'), "readable description"),
        ("description outside root", explore.replace(detail, "").replace("</main>", "</main>" + detail), "expected one data-detail"),
        ("status outside root", explore.replace(status, "").replace("</main>", "</main>" + status), "exactly one data-status"),
        ("missing status", explore.replace(status, ""), "exactly one data-status"),
        ("duplicate status", explore.replace(status, status + status), "exactly one data-status"),
        ("status role", explore.replace('role="status"', 'role="note"'), 'needs role="status"'),
        ("status overview", explore.replace('data-overview="All connection types enabled."', 'data-overview=" "'), "nonempty data-overview"),
        ("status none", explore.replace('data-none="No connection types selected."', 'data-none=""'), "nonempty data-none"),
        ("status UI", explore.replace('data-status data-explore-ui', 'data-status'), "needs data-explore-ui"),
    ]
    check_source_pass("description with inline markup", explore.replace(
        "Routes incoming order requests", "<strong>Routes</strong> incoming order requests"))
    check_source_pass("description with implied dt end", explore.replace(
        detail, '<div data-detail="gateway"><dt>Gateway<dd>Routes orders.</dd></div>'))
    check_source_pass("description with consecutive implied dt ends", explore.replace(
        detail, '<div data-detail="gateway"><dt>A<dt>B<dd>text</dd></div>'))
    check_source_pass("description with explicit dt end", explore.replace(
        detail, '<div data-detail="gateway"><dt>Gateway</dt><dd>Routes orders.</dd></div>'))
    check_source_pass("description list closing implied dt", explore.replace(
        detail, '<div data-detail="gateway"><dl><dt>Gateway</dl>Routes orders.</div>'))
    check_source_pass("description with alternating implied ends", explore.replace(
        detail, '<div data-detail="gateway"><dt>A<dd>one<dt>B<dd>two</dd></div>'))
    mutations.append(("empty description with implied dt end", explore.replace(
        detail, '<div data-detail="gateway"><dt>Gateway<dd> </dd></div>'), "readable description"))
    mutations.append(("nested list inside implied dt", explore.replace(
        detail, '<div data-detail="gateway"><dt>A<dl><dd>Inner</dd></dl></div>'), "readable description"))
    for label, source, needle in mutations:
        check_fail(label, source, needle)
        with tempfile.TemporaryDirectory() as scratch:
            candidate = Path(scratch) / "candidate.html"
            candidate.write_text(source, encoding="utf-8")
            if not any(needle in error for error in motion.verify(candidate)):
                failures.append(f"verify-motion accepted {label}")
    opening = "<script data-diagram-explore>"
    check_fail(
        "modified exploration controller",
        explore.replace(opening, opening + "void 0;", 1),
        "must exactly match the controller in template-explore.html",
    )
    check_fail(
        "missing exploration controller",
        re.sub(r"<script data-diagram-explore>.*?</script>", "", explore, count=1, flags=re.DOTALL),
        "needs the canonical data-diagram-explore controller",
    )
    check_fail(
        "unknown exploration endpoint",
        re.sub(r'data-to="[^"]+"', 'data-to="missing-endpoint"', explore, count=1),
        "unknown data-to node",
    )
    check_fail(
        "missing exploration kind",
        re.sub(r' data-kind="[^"]+"', "", explore, count=1),
        "needs data-kind",
    )
    check_fail(
        "duplicate exploration node",
        re.sub(r'data-node="[^"]+"', 'data-node="repeated"', explore, count=2),
        "duplicate data-node ID",
    )
    check_fail(
        "motion and exploration roots",
        explore.replace("<main data-explore-root", "<main data-motion-root data-explore-root", 1),
        "exploration and motion cannot share the same document",
    )
    check_fail(
        "connection type without its own filter",
        explore.replace('data-filter="http"', 'data-filter="sql"', 1),
        "expected one filter per connection type",
    )
    check_pass("shipped template", TEMPLATE)
    check_pass("shipped animated example", EXAMPLE)
    check_pass("shipped static example", STATIC_EXAMPLE)
    check_pass("shipped problem-investigation example", PROBLEM_EXAMPLE)

    static = STATIC_EXAMPLE.read_text(encoding="utf-8")
    animated = EXAMPLE.read_text(encoding="utf-8")
    problem = PROBLEM_EXAMPLE.read_text(encoding="utf-8")
    check_fail(
        "problem-investigation topology",
        problem.replace(' data-problem-focal="true"', "", 1),
        "exactly one focal integration",
    )

    # Document completeness: truncation, mojibake and unbalanced markup must all fail.
    # The negative controls below are valid HTML that the balance count must not flag.
    def check_mutation_fail(
        label: str, find: str, replace: str, needle: str, limit: int = 1
    ) -> None:
        if find not in static:
            failures.append(f"{label}: fixture has no {find!r} to mutate")
            return
        check_fail(label, static.replace(find, replace, limit), needle)

    def check_mutation_pass(label: str, find: str, replace: str, limit: int = 1) -> None:
        if find not in static:
            failures.append(f"{label}: fixture has no {find!r} to mutate")
            return
        check_source_pass(label, static.replace(find, replace, limit))

    check_fail("truncated document", static[: len(static) // 2], "does not end with </html>")
    check_fail("mojibake", "\ufffd" + static, "U+FFFD")
    check_mutation_fail("dropped closing tag", "</text>", "", "<text> opens")
    check_mutation_fail("swapped closing tag", "</div>", "</span>", "<div> opens")
    check_mutation_fail("stray closing tag", "</body>", "</body></span>", "<span> opens")
    check_mutation_fail("unclosed span", "<body>", "<body><span>tip", "<span> opens")
    check_mutation_fail("incomplete shell", "</html>", "", "does not end with </html>")
    # Titles and text areas are RCDATA: tag names in them are text, not elements.
    check_mutation_pass("tag names in a page title", "<title>", "<title>Using <span> and <div> labels in ")
    check_mutation_pass(
        "problem contract names in a page title",
        "<title>",
        "<title>Using data-problem-question in ",
    )
    check_mutation_pass("tag names in a textarea", "<body>", "<body><textarea>Using <span> labels</textarea>")
    check_mutation_pass("trailing comment after the html end tag", "</html>", "</html>\n<!-- generated -->")
    check_mutation_pass("space before the html end tag's >", "</html>", "</html >")
    check_mutation_pass("newline inside the html end tag", "</html>", "</html\n>")
    check_mutation_fail("unclosed textarea", "<body>", "<body><textarea>x", "is never closed")
    check_mutation_pass("optional end tag", "</p>", "")
    check_mutation_pass("optional head end tag", "</head>", "")
    check_mutation_pass("optional body end tag", "</body>", "")
    check_mutation_pass("void element", "<body>", "<body><br>")
    check_mutation_pass(
        "opening tag text in an attribute",
        "<body>",
        '<body><span title="<div>">tip</span>',
    )
    check_mutation_pass(
        "closing tag text in an attribute",
        "<body>",
        '<body><span title="</div>">tip</span>',
    )
    check_mutation_pass(
        "markup and an unclosed CSS comment in a stylesheet",
        "</style>",
        "/* <!-- */ .probe { fill: red }</style>",
    )

    for location, markup in (
        ("heading before SVG", '<h2 id="architecture-title">Monthly traffic summary</h2>'),
        ("description duplicate", '<p id="architecture-desc">Unrelated description</p>'),
    ):
        check_fail(location, static.replace("<body>", "<body>" + markup, 1),
                   "duplicate accessible SVG naming ID")
    check_fail(
        "heading after SVG", static.replace("</body>",
            '<h2 id="architecture-title">Monthly traffic summary</h2></body>', 1),
        "duplicate accessible SVG naming ID",
    )
    check_source_pass("distinct heading ID", static.replace("<body>",
        '<body><h2 id="monthly-summary">Monthly traffic summary</h2>', 1))
    check_source_pass("unreferenced duplicate IDs", static.replace("<body>",
        '<body><span id="unused">One</span><span id="unused">Two</span>', 1))

    check_fail(
        "executable attribute",
        static.replace("<body>", '<body onload="fetch(1)">', 1),
        "executable attribute",
    )
    check_fail(
        "remote image",
        static.replace("<body>", '<body><img src="https://tracker.example/p.gif">', 1),
        "remote reference",
    )
    check_fail(
        "CSS import",
        static.replace(
            "</style>", '@import "https://tracker.example/theme.css";</style>', 1
        ),
        "CSS @import",
    )
    check_fail(
        "external CSS URL",
        static.replace(
            "</style>",
            ".tracked { background: url(https://tracker.example/p.gif); }</style>",
            1,
        ),
        "non-fragment CSS url()",
    )
    check_fail(
        "escaped CSS import",
        static.replace(
            "</style>", '@\\69mport "https://tracker.example/theme.css";</style>', 1
        ),
        "CSS @import",
    )
    check_fail(
        "escaped CSS URL",
        static.replace(
            "</style>",
            ".tracked { background: \\75rl(https\\3a //tracker.example/p.gif); }</style>",
            1,
        ),
        "non-fragment CSS url()",
    )
    continuation = chr(92) + "\n"
    check_fail(
        "CSS continuation URL",
        static.replace(
            "</style>",
            ".tracked { background: "
            f'\\75rl("https:{continuation}/{continuation}/tracker.example/p.gif"); '
            "}</style>",
            1,
        ),
        "non-fragment CSS url()",
    )
    for label, newline in (
        ("LF", "\n"),
        ("CRLF", "\r\n"),
        ("CR", "\r"),
        ("form feed", "\f"),
    ):
        continuation = chr(92) + newline
        normalized = module.normalize_css_escapes(
            f'url("https:{continuation}/{continuation}/tracker.example/p.gif")'
        )
        if normalized != 'url("https://tracker.example/p.gif")':
            failures.append(f"CSS {label} continuation was not removed: {normalized!r}")
        else:
            print(f"OK: CSS {label} continuation normalized")
    check_fail(
        "CSS image set",
        static.replace(
            "</style>",
            '.tracked { background: image-set("https://tracker.example/p.gif" 1x); }</style>',
            1,
        ),
        "CSS image-set()",
    )
    check_fail(
        "inline style URL",
        static.replace("<body>", '<body style="background:url(local.png)">', 1),
        "non-fragment CSS url()",
    )
    check_fail(
        "SVG presentation URL",
        static.replace(
            "</svg>",
            '<rect fill="url(https://tracker.example/p.svg#paint)"></rect></svg>',
            1,
        ),
        "non-fragment CSS url()",
    )
    check_fail(
        "duplicate style URL",
        static.replace(
            "<body>",
            '<body style="background:url(remote.png)" style="background:none">',
            1,
        ),
        "non-fragment CSS url()",
    )
    check_fail(
        "CSS string comment bypass",
        static.replace(
            "</style>",
            '.tracked { content: "/*"; background: url(remote.png); --x: "*/"; }</style>',
            1,
        ),
        "non-fragment CSS url()",
    )
    check_source_pass(
        "CSS-looking prose",
        static.replace(
            "<body>", "<body><p>Document @import and url(example) syntax.</p>", 1
        ),
    )
    check_fail(
        "lookalike fonts host",
        static.replace(
            "https://fonts.googleapis.com/css2",
            "https://fonts.googleapis.com.evil.tld/css2",
            1,
        ),
        "approved Google Fonts",
    )
    check_fail(
        "javascript URL",
        static.replace("<body>", '<body><a href="javascript:alert(1)">x</a>', 1),
        "executable URL",
    )
    check_fail(
        "data html URL",
        static.replace("<body>", '<body><a href="data:text/html,x">x</a>', 1),
        "executable URL",
    )
    check_fail(
        "iframe injection",
        static.replace("<body>", "<body><iframe></iframe>", 1),
        "not allowed",
    )
    check_fail(
        "arbitrary script",
        static.replace("</body>", "<script></script></body>", 1),
        "canonical data-diagram-controls attribute",
    )
    # Namespace-prefixed active elements and attributes are treated like their
    # unprefixed forms, while harmless namespaced editor metadata stays allowed.
    for label, markup, needle in (
        (
            "prefixed script element",
            '<g xmlns:x="http://www.w3.org/2000/svg"><x:script></x:script></g>',
            "not allowed",
        ),
        (
            "self-closing prefixed script element",
            '<g xmlns:svg="http://www.w3.org/2000/svg"><svg:script/></g>',
            "not allowed",
        ),
        (
            "prefixed iframe element",
            '<g xmlns:h="http://www.w3.org/1999/xhtml"><h:iframe></h:iframe></g>',
            "not allowed",
        ),
        (
            "prefixed object element",
            '<g xmlns:h="http://www.w3.org/1999/xhtml"><h:object></h:object></g>',
            "not allowed",
        ),
        (
            "prefixed embed element",
            '<g xmlns:h="http://www.w3.org/1999/xhtml"><h:embed/></g>',
            "not allowed",
        ),
        (
            "prefixed base element",
            '<g xmlns:h="http://www.w3.org/1999/xhtml"><h:base href="/"/></g>',
            "not allowed",
        ),
        (
            "prefixed handler element",
            '<g xmlns:svg="http://www.w3.org/2000/svg"><svg:handler></svg:handler></g>',
            "not allowed",
        ),
        (
            "prefixed style with CSS @import",
            '<g xmlns:svg="http://www.w3.org/2000/svg"><svg:style>@import "https://example.invalid/a.css";</svg:style></g>',
            "CSS @import",
        ),
        (
            "prefixed executable attribute",
            '<g xmlns:ev="http://www.w3.org/2001/xml-events"><rect ev:onload="" width="1" height="1"/></g>',
            "executable attribute",
        ),
        (
            "prefixed executable href",
            '<g xmlns:x="http://www.w3.org/1999/xlink"><a x:href="javascript:void(0)"></a></g>',
            "executable URL",
        ),
        ("animated href", '<a href="#ok"><set attributeName="href" to="#other"/></a>', "animates the href"),
        (
            "animated xlink:href",
            '<a href="#ok"><animate attributeName="xlink:href" values="#a;#b"/></a>',
            "animates the xlink:href",
        ),
        (
            "prefixed remote href",
            '<g xmlns:x="http://www.w3.org/1999/xlink"><image x:href="https://example.invalid/a.png" width="1" height="1"/></g>',
            "remote reference",
        ),
    ):
        check_fail(label, static.replace("</svg>", markup + "</svg>", 1), needle)

    editor_metadata = (
        '<metadata><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
        'xmlns:cc="http://creativecommons.org/ns#" xmlns:dc="http://purl.org/dc/elements/1.1/">'
        '<cc:Work rdf:about=""><dc:format>image/svg+xml</dc:format>'
        '<dc:type rdf:resource="http://purl.org/dc/dcmitype/StillImage"/>'
        '<dc:title/></cc:Work></rdf:RDF></metadata>'
        '<sodipodi:namedview xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd" '
        'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" inkscape:zoom="1" inkscape:cx="12"/>'
        '<use xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="#ok"/>'
        '<circle r="1"><animate attributeName="r" values="1;2"/></circle>'
    )
    check_source_pass(
        "harmless namespaced editor metadata",
        static.replace("</svg>", editor_metadata + "</svg>", 1),
    )
    check_fail(
        "missing svg role",
        static.replace('role="img"', 'role="presentation"', 1),
        "role=img",
    )
    check_fail(
        "modified controller",
        animated.replace("'motion-ready'", "'motion-ready' /* patched */", 1),
        "exactly match the controller",
    )
    check_fail(
        "second script",
        animated.replace("</body>", "<script data-x></script></body>", 1),
        "at most one script",
    )
    check_fail(
        "hidden motion item",
        animated.replace(
            '<g data-motion-item data-step="1"',
            '<g style="opacity:0" data-motion-item data-step="1"',
            1,
        ),
        "hidden in source",
    )
    check_fail(
        "missing noscript",
        animated.replace("<noscript>", "<div>", 1).replace("</noscript>", "</div>", 1),
        "<noscript>",
    )
    check_fail(
        "non-decimal step count",
        animated.replace('data-step-count="5"', 'data-step-count="٥"', 1),
        "ASCII decimal",
    )

    # Content past the viewBox is clipped silently in the render (#406).
    clipped_legend = static.replace('viewBox="0 0 1000 480"', 'viewBox="0 0 1000 400"', 1)
    check_fail("legend below the viewBox", clipped_legend, "past the viewBox bottom edge")
    for label, markup, needle in (
        ("rect past the right edge", '<rect x="980" y="10" width="40" height="10"/>',
         "past the viewBox right edge"),
        # The message gives the viewBox that holds the content, rounded to the 4px grid.
        ("right overshoot says what viewBox to use", '<rect x="980" y="10" width="38" height="10"/>',
         '18px past the viewBox right edge and is clipped; grow the viewBox to "0 0 1020 480"'
         " or move it 20px left"),
        ("line past the left edge grows the origin", '<line x1="-20" y1="5" x2="10" y2="5"/>',
         'grow the viewBox to "-20 0 1020 480" or move it 20px right'),
        # Two clipped sides share one viewBox, so applying either message fixes both.
        ("both sides clipped give one viewBox",
         '<line x1="-20" y1="5" x2="10" y2="5"/><rect x="990" y="10" width="30" height="10"/>',
         'past the viewBox right edge and is clipped; grow the viewBox to "-20 0 1040 480"'),
        ("translated text above the top edge",
         '<g transform="translate(10, -30)"><text x="5" y="10">Late</text></g>',
         "past the viewBox top edge"),
        ("line past the left edge", '<line x1="-20" y1="5" x2="10" y2="5"/>',
         "past the viewBox left edge"),
        ("circle past the bottom edge", '<circle cx="500" cy="478" r="10"/>',
         "past the viewBox bottom edge"),
        ("polygon past the right edge", '<polygon points="990,10 1010,20 990,30"/>',
         "past the viewBox right edge"),
        ("square-cornered rect past the right edge",
         '<rect x="1100" y="20" width="10" height="10" rx="0" ry="0"/>',
         "past the viewBox right edge"),
    ):
        check_fail(label, static.replace("</svg>", markup + "</svg>", 1), needle)
    for label, markup in (
        ("rect on the viewBox edges", '<rect x="0" y="0" width="1000" height="480"/>'),
        ("overhang within tolerance", '<rect x="990" y="0" width="12" height="5"/>'),
        ("definitions off-canvas", '<defs><rect x="5000" y="5000" width="1" height="1"/></defs>'),
        ("rotated group", '<g transform="rotate(90)"><rect x="5000" y="0" width="1" height="1"/></g>'),
        ("percentage size", '<rect x="0" y="0" width="200%" height="200%"/>'),
        ("display none group", '<g display="none"><rect x="1100" y="20" width="10" height="10"/></g>'),
        ("inline display none", '<rect style="display: none" x="1100" y="20" width="10" height="10"/>'),
        ("visibility hidden group", '<g visibility="hidden"><rect x="1100" y="20" width="10" height="10"/></g>'),
        ("oversized artwork clipped inside the canvas",
         '<clipPath id="inside"><rect x="10" y="10" width="200" height="100"/></clipPath>'
         '<g clip-path="url(#inside)"><rect x="-100" y="20" width="1200" height="40"/></g>'),
        ("masked group", '<g mask="url(#m)"><rect x="1100" y="20" width="10" height="10"/></g>'),
        ("zero-width rect placeholder", '<rect x="1100" y="20" width="0" height="10"/>'),
        ("zero-height rect placeholder", '<rect x="1100" y="20" width="10" height="0"/>'),
        ("zero-radius circle placeholder", '<circle cx="1100" cy="20" r="0"/>'),
        ("zero-radius ellipse placeholder", '<ellipse cx="1100" cy="20" rx="0" ry="5"/>'),
    ):
        check_source_pass(label, static.replace("</svg>", markup + "</svg>", 1))
    def styled(rule: str, markup: str) -> str:
        return static.replace("</style>", rule + "</style>", 1).replace("</svg>", markup + "</svg>", 1)

    placed_rect = '<rect class="placed" x="1100" y="20" width="10" height="10"/>'
    check_source_pass("stylesheet transform moves it inside",
                      styled(".placed { transform: translateX(-200px); }", placed_rect))
    check_source_pass("stylesheet display none on an ancestor",
                      styled("g.off { display: none; }",
                             '<g class="off"><rect x="1100" y="20" width="10" height="10"/></g>'))
    check_source_pass("stylesheet transform under a combinator",
                      styled(".motion-ready svg > .placed:hover { transform: none; }", placed_rect))
    check_fail("stylesheet rule that only colors it",
               styled(".placed { fill: #bf4520; }", placed_rect), "past the viewBox right edge")
    check_fail("transform keyframes alone do not exempt it",
               styled("@keyframes slide { 0% { transform: translateX(0); } }", placed_rect),
               "past the viewBox right edge")
    check_source_pass("aria-hidden decorative SVG", static.replace("</body>",
        '<svg aria-hidden="true" viewBox="0 0 10 10"><rect x="50" y="50" width="5" height="5"/></svg></body>', 1))
    outside_assets = []
    for asset in sorted(ASSET_DIR.glob("*.html")):
        viewbox_errors: list[str] = []
        module.check_viewbox(asset.read_text(encoding="utf-8"), viewbox_errors)
        if viewbox_errors:
            outside_assets.append(f"{asset.name}: {viewbox_errors}")
    if outside_assets:
        failures.append(f"shipped assets reported outside their viewBox: {outside_assets}")
    else:
        print("OK: every shipped asset stays inside its viewBox")

    # Text fit: a label budgeted wider than the visible box it sits in (0.60em sans,
    # 0.62em mono per character, style-guide.md) overflows its border.
    check_mutation_fail("sans node name overflows its box", ">Astro Origin</text>",
                        ">Astro Origin Server Cluster</text>", "overflows its 160px box")
    # The message says how wide the box must be, or how short the label.
    check_mutation_fail("text fit gives the box width and the label length", ">Astro Origin</text>",
                        ">Astro Origin Server Cluster</text>",
                        "is about 194px wide and overflows its 160px box by 17px on both sides; "
                        "widen the box to 212px, or cut the label to 20 characters")
    check_mutation_fail("mono sublabel overflows its box", ">src/content/*.mdx</text>",
                        ">src/content/blog/posts/*.mdx</text>", "overflows its 144px box")
    check_mutation_fail("end-anchored ghost number flipped to start",
                        'text-anchor="end">01</text>', 'text-anchor="start">01</text>',
                        "overflows its 144px box")
    check_mutation_pass("longer name that still fits", ">Astro Origin</text>",
                        ">Astro Origin SSR</text>")
    check_mutation_pass("connector label past its paper mask", ">HTTPS</text>",
                        ">HTTPS H2</text>")
    check_mutation_pass("free caption with no box",
                        "</svg>", '<text x="20" y="470" font-size="12">'
                        + "A caption with no box behind it runs as long as it likes</text></svg>")
    check_source_pass("stylesheet font size leaves the estimate to the browser",
                      styled("text.wide { font-size: 4px; }", "").replace(
                          '>Astro Origin</text>', ' class="wide">Astro Origin Server Cluster</text>', 1))
    def fit_svg(body: str, root: str = "") -> str:
        return re.sub(r"(<svg viewBox=\"0 0 1000 480\"[^>]*)>", r"\1" + root + ">", static, count=1).replace(
            "</svg>", body + "</svg>", 1)

    box = '<rect x="0" y="12" width="100" height="40" fill="#ececec" stroke="#2d3142"/>'
    check_source_pass("root svg text-anchor centers the label",
                      fit_svg(box + '<text x="50" y="32" font-size="10">ABCDEFGHIJ</text>',
                              ' text-anchor="middle"'))
    check_fail("root svg font-size is inherited",
               fit_svg(box + '<text x="4" y="32">ABCDEFGHIJKLMNOPQRST</text>', ' font-size="10"'),
               "overflows its 100px box")
    # A start-anchored label keeps its own inset, here 8px, on both sides of the wider box.
    check_fail("start-anchored overflow keeps its inset",
               fit_svg(box + '<text x="8" y="32" font-size="10">ABCDEFGHIJKLMNOPQRST</text>'),
               "overflows its 100px box by 28px on the right; widen the box to 136px, keeping its left edge,"
               " or cut the label to 14 characters")
    # CJK glyphs cost 1em and Latin 0.6em: the cut is counted with each glyph's own width,
    # so applying it fits (7 CJK + 2 Latin = 82px of the 84px room).
    check_fail("mixed CJK and Latin cut is measured per glyph",
               fit_svg(box + '<text x="8" y="32" font-size="10">日本語漢字仮名ABCDEFGH</text>'),
               "or cut the label to 9 characters")
    check_source_pass("the suggested cut fits",
                      fit_svg(box + '<text x="8" y="32" font-size="10">日本語漢字仮名AB</text>'))
    # An off-centre middle anchor: only the room on its nearer side counts, twice.
    check_fail("off-centre middle-anchored overflow",
               fit_svg(box + '<text x="10" y="32" font-size="10" text-anchor="middle">ABCDEFGHIJKLMNOPQRST</text>'),
               "overflows its 100px box by 50px on the left; widen the box to 136px centered on x=10")
    check_fail("box painted through inline style",
               fit_svg('<rect x="0" y="12" width="100" height="40" style="fill:#ececec;stroke:#2d3142"/>'
                       '<text x="4" y="32" font-size="10">ABCDEFGHIJKLMNOPQRST</text>'),
               "overflows its 100px box")
    check_fail("box painted by its group",
               fit_svg('<g fill="#ececec" stroke="#2d3142"><rect x="0" y="12" width="100" height="40"/></g>'
                       '<text x="4" y="32" font-size="10">ABCDEFGHIJKLMNOPQRST</text>'),
               "overflows its 100px box")
    check_source_pass("box painted by a stylesheet rule is left alone",
                      styled(".box { fill: #f5f5f5; }",
                             '<rect class="box" x="0" y="12" width="100" height="40"/>'
                             '<text x="4" y="32" font-size="10">ABCDEFGHIJKLMNOPQRST</text>'))
    for attribute in ('dx="-40"', 'dy="2"', 'rotate="0"', 'textLength="90"'):
        check_source_pass(f"text with {attribute} is not measured",
                          fit_svg(box + f'<text x="60" y="32" {attribute} font-size="10">ABCDEFGHIJ</text>'))
    long_label = '<text x="4" y="32" font-size="10">ABCDEFGHIJKLMNOPQRST</text>'
    for hidden in ('opacity="0"', 'fill-opacity="0"', 'fill="rgba(0,0,0,0)"', 'fill="#0000"',
                   'fill="#ececec00"', 'fill="hsl(0 0% 50% / 0%)"'):
        check_source_pass(f"label over a box that draws nothing ({hidden})",
                          fit_svg(f'<rect x="0" y="12" width="100" height="40" {hidden}/>' + long_label))
    check_source_pass("label over a box inside a transparent group",
                      fit_svg('<g opacity="0"><rect x="0" y="12" width="100" height="40" fill="#ececec"'
                              ' stroke="#2d3142"/></g>' + long_label))
    check_fail("stroke still draws when only the fill is transparent",
               fit_svg('<rect x="0" y="12" width="100" height="40" fill-opacity="0" stroke="#2d3142"/>'
                       + long_label), "overflows its 100px box")
    check_fail("box still draws when a child resets opacity",
               fit_svg('<g opacity="0.5"><rect x="0" y="12" width="100" height="40" fill="#ececec"/></g>'
                       + long_label), "overflows its 100px box")
    for layout in ('direction="rtl"', 'unicode-bidi="bidi-override"', 'writing-mode="tb"',
                   'xml:space="preserve"', 'style="white-space:pre"', 'style="direction:rtl"'):
        check_source_pass(f"text with {layout} is not measured",
                          fit_svg(box + f'<text x="96" y="32" {layout} font-size="10">ABCDEFGHIJ</text>'))
    check_source_pass("root svg direction is inherited",
                      fit_svg(box + '<text x="96" y="32" font-size="10">ABCDEFGHIJ</text>', ' direction="rtl"'))
    check_source_pass("stylesheet direction leaves the text alone",
                      styled("text.r { direction: rtl; }", box + '<text class="r" x="96" y="32" '
                             'font-size="10">ABCDEFGHIJ</text>'))
    # Free-standing labels (no rect behind their anchor) must not run into
    # neighbouring nodes or other free-standing labels on the same line band.
    def free_svg(body: str) -> str:
        return re.sub(
            r'(<svg viewBox="0 0 1000 480"[^>]*>.*?<desc id="architecture-desc">.*?</desc>).*?(</svg>)',
            lambda match: match.group(1) + body + match.group(2),
            static,
            count=1,
            flags=re.DOTALL,
        )

    node_right = '<rect x="120" y="228" width="200" height="56" fill="#ffffff" stroke="#2d3142"/>'
    node_left = '<rect x="0" y="160" width="120" height="56" fill="#ffffff" stroke="#2d3142"/>'
    node_gap_right = '<rect x="160" y="160" width="120" height="56" fill="#ffffff" stroke="#2d3142"/>'
    check_fail(
        "free-standing row label running into neighbouring node",
        free_svg(
            '<rect width="100%" height="100%" fill="#f5f5f5"/>'
            + node_right
            + '<text x="40" y="262" font-size="8" font-family="\'Geist Mono\', ui-monospace, monospace" '
            'letter-spacing="0.18em" text-anchor="start">GRUPPI DI INSERZIONI</text>'
        ),
        "overlaps node rect (120, 228, 200x56)",
    )
    check_source_pass(
        "short free-standing row label clear of neighbouring node",
        free_svg(
            '<rect width="100%" height="100%" fill="#f5f5f5"/>'
            + node_right
            + '<text x="40" y="262" font-size="8" font-family="\'Geist Mono\', ui-monospace, monospace" '
            'letter-spacing="0.18em" text-anchor="start">GROUPS</text>'
        ),
    )
    check_fail(
        "unboxed annotation label bridging between two nodes",
        free_svg(
            '<rect width="100%" height="100%" fill="#f5f5f5"/>'
            + node_left
            + node_gap_right
            + '<text x="140" y="192" font-size="8" font-family="\'Geist Mono\', ui-monospace, monospace" '
            'letter-spacing="0.12em" text-anchor="middle">FRAME 0-3 S</text>'
        ),
        "overlaps node rect",
    )
    check_fail(
        "free-standing labels overlapping on the same line band",
        free_svg(
            '<text x="20" y="40" font-size="10">FIRST LABEL</text>'
            '<text x="60" y="40" font-size="10">SECOND LABEL</text>'
        ),
        "on the same line band",
    )
    check_source_pass(
        "free-standing heading and smaller caption with non-overlapping vertical bounds",
        free_svg(
            '<text x="20" y="80" font-size="40">HEADING</text>'
            '<text x="20" y="96" font-size="8">CAPTION</text>'
        ),
    )
    for baseline_case, shifted_markup in (
        ('tspan baseline-shift="40px"', '<text x="20" y="40" font-size="10"><tspan baseline-shift="40px">SECOND LABEL</tspan></text>'),
        ('dominant-baseline="hanging"', '<text x="20" y="40" dominant-baseline="hanging" font-size="10">SECOND LABEL</text>'),
        ('alignment-baseline="before-edge"', '<text x="20" y="40" alignment-baseline="before-edge" font-size="10">SECOND LABEL</text>'),
        ('style="baseline-shift: 40px"', '<text x="20" y="40" style="baseline-shift: 40px" font-size="10">SECOND LABEL</text>'),
    ):
        check_source_pass(
            f"free-standing labels separated by {baseline_case}",
            free_svg('<text x="20" y="40" font-size="10">FIRST LABEL</text>' + shifted_markup),
        )
    check_source_pass(
        "faint background numeral under foreground label",
        free_svg(
            '<text x="60" y="100" fill="rgba(45,49,66,0.06)" font-size="72">2025</text>'
            '<text x="64" y="88" fill="#2d3142" font-size="12">First post</text>'
        ),
    )
    check_source_pass(
        "faint background numeral using element opacity",
        free_svg(
            '<text x="60" y="100" fill="#2d3142" opacity="0.06" font-size="72">2025</text>'
            '<text x="64" y="88" fill="#2d3142" font-size="12">First post</text>'
        ),
    )
    check_source_pass(
        "stylesheet-hidden text does not trigger free-label collisions",
        free_svg(
            '<text x="20" y="40" font-size="10" class="hidden">HIDDEN LONG LABEL</text>'
            '<text x="60" y="40" font-size="10">VISIBLE LABEL</text>'
        ).replace("</style>", "\n.hidden { opacity: 0; }\n</style>", 1),
    )
    check_source_pass(
        "free-standing label clear above node vertical bounds",
        free_svg(node_right + '<text x="120" y="210" font-size="10">COLUMN HEADER</text>'),
    )
    check_source_pass(
        "free-standing label crossing dashed zone border",
        free_svg(
            '<rect x="120" y="40" width="200" height="180" fill="rgba(45,49,66,0.02)" '
            'stroke="#2d3142" stroke-dasharray="4,4"/>'
            '<text x="100" y="130" font-size="9">HTTPS TRAFFIC</text>'
        ),
    )
    check_source_pass(
        "free-standing label crossing dashed zone with fill-opacity",
        free_svg(
            '<rect x="120" y="40" width="200" height="180" fill="#2d3142" fill-opacity="0.02" '
            'stroke="#2d3142" stroke-dasharray="4,4"/>'
            '<text x="100" y="130" font-size="9">HTTPS TRAFFIC</text>'
        ),
    )
    check_source_pass(
        "free-standing label anchored inside standalone dashed zone crossing right border",
        free_svg(
            '<rect x="120" y="40" width="200" height="180" fill="rgba(45,49,66,0.02)" '
            'stroke="#2d3142" stroke-dasharray="4,4"/>'
            '<text x="300" y="130" font-size="10">HTTPS TRAFFIC</text>'
        ),
    )
    check_fail(
        "free-standing label overlapping low-alpha outlined node card",
        free_svg(
            '<rect x="170" y="170" width="120" height="54" rx="6" '
            'fill="rgba(45,49,66,0.03)" stroke="rgba(45,49,66,0.30)" stroke-width="1"/>'
            '<text x="140" y="192" font-size="8" font-family="\'Geist Mono\', ui-monospace, monospace" '
            'letter-spacing="0.12em" text-anchor="middle">FRAME 0-3 S</text>'
        ),
        "overlaps node rect",
    )
    check_fail(
        "free-standing label overlapping faint optional dashed card",
        free_svg(
            '<rect x="170" y="170" width="144" height="56" rx="6" '
            'fill="rgba(45,49,66,0.02)" stroke="rgba(45,49,66,0.20)" stroke-width="1" stroke-dasharray="4,3"/>'
            '<text x="140" y="196" font-size="10">OPTIONAL CARD OVERLAP</text>'
        ),
        "overlaps node rect",
    )
    check_fail(
        "free-standing label overlapping security dashed card",
        free_svg(
            '<rect x="170" y="170" width="168" height="48" rx="4" '
            'fill="rgba(191,69,32,0.05)" stroke="rgba(191,69,32,0.50)" stroke-width="1" stroke-dasharray="4,4"/>'
            '<text x="140" y="196" font-size="10">SECURITY CARD OVERLAP</text>'
        ),
        "overlaps node rect",
    )
    check_fail(
        "tall faint dashed optional card with overflowing name rejected",
        free_svg(
            '<rect x="80" y="60" width="160" height="120" rx="6" '
            'fill="rgba(45,49,66,0.02)" stroke="rgba(45,49,66,0.20)" stroke-width="1" stroke-dasharray="4,3"/>'
            '<text x="160" y="120" font-size="11" text-anchor="middle">EXTREMELY LONG OPTIONAL CARD HEADING TEXT</text>'
        ),
        "overflows its 160px box",
    )
    check_mutation_fail(
        "masked arrow label running into both neighbouring nodes",
        ">HTTPS</text>",
        ">HTTPS RICHIESTE IN ENTRATA</text>",
        "overlaps node rect",
    )
    check_fail(
        "free-standing label overlapping paper-filled outlined node card",
        free_svg(
            '<rect width="100%" height="100%" fill="#f5f5f5"/>'
            '<rect x="170" y="128" width="200" height="104" rx="8" fill="#f5f5f5" stroke="#2d3142"/>'
            '<text x="140" y="170" font-size="10">PAPER CARD OVERLAP LABEL</text>'
        ),
        "overlaps node rect",
    )
    check_fail(
        "masked arrow label inside dashed zone running into neighbouring node",
        free_svg(
            '<rect width="100%" height="100%" fill="#f5f5f5"/>'
            '<rect x="40" y="40" width="420" height="220" fill="rgba(45,49,66,0.02)" '
            'stroke="#2d3142" stroke-dasharray="4,4"/>'
            '<rect x="220" y="100" width="140" height="60" fill="#ffffff" stroke="#2d3142"/>'
            '<rect x="145" y="118" width="60" height="20" fill="#f5f5f5"/>'
            '<text x="175" y="132" font-size="10" text-anchor="middle">HTTPS VERY LONG ARROW LABEL</text>'
        ),
        "overlaps node rect",
    )
    check_fail(
        "unmasked arrow label inside dashed zone running into neighbouring node",
        free_svg(
            '<rect width="100%" height="100%" fill="#f5f5f5"/>'
            '<rect x="40" y="40" width="420" height="220" fill="rgba(45,49,66,0.02)" '
            'stroke="#2d3142" stroke-dasharray="4,4"/>'
            '<rect x="220" y="100" width="140" height="60" fill="#ffffff" stroke="#2d3142"/>'
            '<text x="175" y="132" font-size="10" text-anchor="middle">HTTPS VERY LONG ARROW LABEL</text>'
        ),
        "overlaps node rect",
    )
    check_source_pass(
        "short masked arrow label inside dashed zone passes",
        free_svg(
            '<rect width="100%" height="100%" fill="#f5f5f5"/>'
            '<rect x="40" y="40" width="420" height="220" fill="rgba(45,49,66,0.02)" '
            'stroke="#2d3142" stroke-dasharray="4,4"/>'
            '<rect x="220" y="100" width="140" height="60" fill="#ffffff" stroke="#2d3142"/>'
            '<rect x="145" y="118" width="60" height="20" fill="#f5f5f5"/>'
            '<text x="175" y="132" font-size="10" text-anchor="middle">HTTPS</text>'
        ),
    )
    tspan_node = '<rect x="140" y="40" width="140" height="56" fill="#ffffff" stroke="#2d3142"/>'
    check_source_pass(
        "visible short prefix followed by invisible tspan fill=none passes",
        free_svg(
            tspan_node
            + '<text x="40" y="68" font-size="10">A<tspan fill="none">VERY LONG INVISIBLE TEXT EXTENDING INTO NODE</tspan></text>'
        ),
    )
    check_fail(
        "visible tspan after invisible text colliding with node rejected",
        free_svg(
            tspan_node
            + '<text x="90" y="68" font-size="10"><tspan fill="none">INVIS</tspan>COLLIDING TEXT</text>'
        ),
        "overlaps node rect",
    )
    check_fail(
        "outlined tspan with fill=none and visible stroke colliding with node rejected",
        free_svg(
            tspan_node
            + '<text x="40" y="68" font-size="10">A<tspan fill="none" stroke="#2d3142">VERY LONG OUTLINED TEXT EXTENDING INTO NODE</tspan></text>'
        ),
        "overlaps node rect",
    )
    check_source_pass(
        "outlined tspan with fill=none and stroke-width=0px ignored as invisible",
        free_svg(
            tspan_node
            + '<text x="40" y="68" font-size="10">A<tspan fill="none" stroke="#2d3142" stroke-width="0px">VERY LONG INVISIBLE TEXT EXTENDING INTO NODE</tspan></text>'
        ),
    )
    check_source_pass(
        "outlined tspan with fill=none and stroke-width=0.0 ignored as invisible",
        free_svg(
            tspan_node
            + '<text x="40" y="68" font-size="10">A<tspan fill="none" stroke="#2d3142" stroke-width="0.0">VERY LONG INVISIBLE TEXT EXTENDING INTO NODE</tspan></text>'
        ),
    )
    check_fail(
        "later node covering an earlier free-standing label rejected",
        free_svg(
            '<text x="140" y="80" font-size="12">COVERED</text>'
            '<rect x="120" y="50" width="100" height="60" fill="#ffffff" stroke="#d8dbe2"/>'
        ),
        "overlaps node rect",
    )
    check_source_pass(
        "earlier enclosing node before text still exempt from self-collision",
        free_svg(
            '<rect x="120" y="50" width="100" height="60" fill="#ffffff" stroke="#d8dbe2"/>'
            '<text x="140" y="80" font-size="12">INSIDE</text>'
        ),
    )
    overflowing_assets = []
    for asset in sorted(ASSET_DIR.glob("*.html")):
        fit_errors: list[str] = []
        module.check_text_fit(asset.read_text(encoding="utf-8"), fit_errors)
        if fit_errors:
            overflowing_assets.append(f"{asset.name}: {fit_errors}")
    if overflowing_assets:
        failures.append(f"shipped assets reported text overflowing its box: {overflowing_assets}")
    else:
        print("OK: every shipped asset's boxed text fits the width budget")

    # --offline: system-font output must make no network request, so the one
    # remote stylesheet the default contract allows becomes a failure.
    if module.verify(STATIC_EXAMPLE, offline=False):
        failures.append("offline off: the Google Fonts link must still pass by default")
    offline_errors = module.verify(STATIC_EXAMPLE, offline=True)
    if not any("offline: file loads Google Fonts" in error for error in offline_errors):
        failures.append(f"offline: Google Fonts link not rejected, got {offline_errors}")
    else:
        print("OK: offline mode rejects the Google Fonts link")
    system_font = re.sub(r'<link[^>]*fonts\.googleapis\.com[^>]*>', "", static)
    with tempfile.TemporaryDirectory() as scratch:
        candidate = Path(scratch) / "candidate.html"
        candidate.write_text(system_font, encoding="utf-8")
        errors = module.verify(candidate, offline=True)
    if errors:
        failures.append(f"offline: a system-font file should pass, got {errors}")
    else:
        print("OK: offline mode passes a file without the font link")

    # CSS that never closes must not stall the checker, and a real url() before it
    # is still caught. Nothing may follow the payload: a later ")" would end the scan.
    started = time.monotonic()
    for css in ("/* url(" + " " * 8_000 + " */", "url(" * 60_000):
        errors = []
        document = f"<style>.x{{fill:url( 'https://cdn.example/a.svg' )}}{css}</style>"
        module.check_css_references(module.parsed_document(document), errors)
        if errors != ["non-fragment CSS url() is not allowed"]:
            failures.append(f"a remote url() before {css[:12]!r}... was misread: {errors}")
    if module.unstatic_css_subjects("<style>.x{display:none}" + "a" * 100_000 + "</style>") != [("", {"x"}, set(), set())]:
        failures.append("a rule before trailing CSS text was misread")
    if time.monotonic() - started > 5.0:
        failures.append("unclosed CSS stalled the checker")
    else:
        print("OK: unclosed CSS is checked without rescanning")

    # A legacy Windows codepage cannot encode every path or label (#634). Run as
    # a subprocess: only the command line writes to the console's own encoding.
    with tempfile.TemporaryDirectory() as scratch:
        valid = Path(scratch) / "\u56fe.html"
        valid.write_text(static, encoding="utf-8")
        broken = Path(scratch) / "broken.html"
        broken.write_text(static.replace("</html>", '<img src="//cdn.example/\u56fe.png"></html>'), encoding="utf-8")
        for label, candidate, code, expected in (
            ("a non-ASCII path", valid, 0, "\\u56fe.html"),
            ("a non-ASCII finding", broken, 1, "\\u56fe.png"),
        ):
            result = subprocess.run(
                [sys.executable, str(SELF_CHECK), str(candidate)],
                cwd=ROOT, capture_output=True, check=False,
                env={**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"},
            )
            output = (result.stdout + result.stderr).decode("cp1252", errors="replace")
            if result.returncode != code or "Traceback" in output or expected not in output:
                failures.append(f"cp1252 console did not get {label}: {result.returncode} {output}")
            else:
                print(f"OK: cp1252 console prints {label} as an escape")

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1
    print("All self-check tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
