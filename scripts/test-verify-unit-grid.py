#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERIFIER = ROOT / "scripts/verify-unit-grid.py"


def load_verifier():
    spec = importlib.util.spec_from_file_location("verify_unit_grid", VERIFIER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


TOKENS = "<style>:root{--ink:#2d3142;--accent:#bf4520}</style>"
INK, ACCENT, EMPTY = "#2d3142", "#bf4520", "#ececec"
CELL_RE = re.compile(r'<rect data-unit-cell="[a-z]+" data-unit-index="(\d+)"')


def chart(cells: str, filled: int = 2) -> str:
    return (
        TOKENS + '<svg data-unit-grid="true" data-unit-total="100" data-unit-filled="' + str(filled)
        + '" data-unit-rows="10" data-unit-columns="10" viewBox="0 0 480 300">'
        + f'<text data-unit-percent="true" x="250" y="40" fill="{INK}" font-size="12">{filled}%</text>'
        + f'<text data-unit-count="true" x="250" y="60" fill="{INK}" font-size="12">{filled} complete · {100 - filled} remaining</text>'
        + cells + '</svg>'
    )


def cell(index: int, state: str = "empty", width: int = 20) -> str:
    return (
        f'<rect data-unit-cell="{state}" data-unit-index="{index}" '
        f'x="{index % 10 * 24}" y="{index // 10 * 24}" width="{width}" height="20" '
        f'fill="{INK if state == "filled" else EMPTY}"/>'
    )


def edit_cell(source: str, index: int, attrs: str = "", fill: str | None = None) -> str:
    """Add attributes to, or repaint, the unit cell with this index."""
    match = next(m for m in CELL_RE.finditer(source) if int(m.group(1)) == index)
    end = source.index(">", match.end())
    end -= source[end - 1] == "/"  # keep the element self-closing
    tag = source[match.start():end]
    if fill is not None:
        tag = re.sub(r'fill="[^"]*"', f'fill="{fill}"', tag, count=1)
    return source[:match.start()] + tag + " " + attrs + source[end:]


def cell_tag(source: str, index: int) -> str:
    match = next(m for m in CELL_RE.finditer(source) if int(m.group(1)) == index)
    return source[match.start():source.index(">", match.end()) + 1]


def wrap(source: str, first: int, last: int, opening: str, closing: str) -> str:
    """Wrap cells first..last (inclusive) in an element."""
    start = source.index(cell_tag(source, first))
    end = source.index(cell_tag(source, last)) + len(cell_tag(source, last))
    return source[:start] + opening + source[start:end] + closing + source[end:]


def after_cells(source: str, snippet: str) -> str:
    end = source.index(cell_tag(source, 99)) + len(cell_tag(source, 99))
    return source[:end] + snippet + source[end:]


def adversarial(source: str, ink: str, empty: str, accent: str = ACCENT) -> list[tuple[str, str, str | tuple[str, ...] | None]]:
    """Edits that change what a browser draws while the declared state stays the same."""
    def css(rule: str) -> str:
        return source.replace("</style>", rule + "</style>", 1)
    tag0, tag99 = cell_tag(source, 0), cell_tag(source, 99)
    return [
        # 1. cells are found by the HTML parser, so text that only looks like cells does not count
        ("cells in HTML comment", wrap(source, 53, 62, "<!--", "-->"), "has 90 data-unit-cell"),
        ("cells in text/plain script", wrap(source, 53, 62, '<script type="text/plain">', "</script>"), "has 90 data-unit-cell"),
        ("duplicate fill attribute", source.replace(tag99, tag99.replace(f'fill="{empty}"', f'fill="{ink}" fill="{empty}"', 1), 1), "repeats attribute fill"),
        ("duplicate x attribute", source.replace(tag0, tag0.replace(" x=", ' x="5000" x=', 1), 1), "repeats attribute x"),
        ("fake root in comment", '<!-- <svg data-unit-grid="true" data-unit-filled="1"> -->' + source, None),
        # 2. unrendered, conditional or moving ancestors
        *[(f"cells in <{tag}>", wrap(source, 53, 62, f"<{tag}>", f"</{tag}>"), f"<{tag.lower()}> ancestor")
          for tag in ("desc", "text", "foreignObject", "switch", "metadata", "svg", "symbol", "clipPath")],
        # Python 3.13+ parses <title> as raw text (cells vanish); older versions see a <title> ancestor.
        ("cells in title", wrap(source, 53, 62, "<title>", "</title>"), ("has 90 data-unit-cell", "<title> ancestor")),
        *[(f"group {attr}", wrap(source, 53, 62, f'<g {attr}="zz">', "</g>"), attr.lower())
          for attr in ("systemLanguage", "requiredExtensions", "requiredFeatures")],
        ("anchor transform", wrap(source, 53, 62, '<a href="#" transform="translate(5000 0)">', "</a>"), "transform"),
        ("anchor style transform", wrap(source, 53, 62, '<a href="#" style="transform:translate(5000px,0)">', "</a>"), "style attribute"),
        ("group style", wrap(source, 53, 62, '<g style="color:red">', "</g>"), "style attribute"),
        ("anchor allowed", wrap(source, 53, 62, '<a href="#">', "</a>"), None),
        # 3. cell paint beyond fill
        ("wide stroke on empty", source.replace(tag99, tag99.replace('stroke-width="0.8"', 'stroke-width="20"'), 1), "stroke-width"),
        ("wide stroke from group", wrap(source, 53, 53, '<g stroke-width="20">', "</g>").replace(cell_tag(source, 53), cell_tag(source, 53).replace(' stroke-width="0.8"', ""), 1), "stroke-width"),
        ("paint-order", source.replace(tag0, tag0.replace("<rect ", '<rect paint-order="stroke" ', 1), 1), "paint-order"),
        ("mix-blend-mode", source.replace(tag0, tag0.replace("<rect ", '<rect mix-blend-mode="lighten" ', 1), 1), "mix-blend-mode"),
        ("empty fill near ink", source.replace(f'fill="{empty}"', f'fill="#{(int(ink[1:], 16) ^ 1):06x}"'), "too close"),
        ("huge corner radius", source.replace(tag0, tag0.replace('rx="2"', 'rx="100"'), 1), "rx"),
        # 4. stylesheet tricks
        ("CSS hex escape", css("rect{f\\69ll:#000}"), "CSS fill"),
        ("CSS six-digit escape", css("rect{f\\000069 ll:#000}"), "CSS fill"),
        ("CSS char reference", source.replace("</svg>", "<style>rect{&#102;ill:#000}</style></svg>", 1), "CSS fill"),
        ("CSS @import", source.replace("<style>", "<style>@import url('x.css');", 1), "@import"),
        ("extra stylesheet link", source.replace("</head>", '<link rel="stylesheet" href="x.css"></head>', 1), "stylesheet"),
        ("CSS stroke", css("rect{stroke:#000;stroke-width:20px}"), "CSS stroke"),
        ("CSS stroke-width", css("rect{stroke-width:20px}"), "CSS stroke-width"),
        ("CSS all", css("rect{all:unset}"), "CSS all"),
        ("CSS mix-blend-mode", css("rect{mix-blend-mode:lighten}"), "CSS mix-blend-mode"),
        ("CSS paint-order", css("rect{paint-order:stroke}"), "CSS paint-order"),
        # 5. anything drawn after the first cell must be bounded outside the grid
        *[(f"overlay {name}", after_cells(source, snippet), "later <")
          for name, snippet in (
              ("path", f'<path d="M382 206h236v134h-236z" fill="{empty}"/>'),
              ("relative path", f'<path d="m300 200 l100 0 l0 50 z" fill="{empty}"/>'),
              ("arc path", f'<path d="M0 0 A500 500 0 0 1 900 0" fill="{empty}"/>'),
              ("circle", f'<circle cx="500" cy="300" r="60" fill="{ink}"/>'),
              ("ellipse", f'<ellipse cx="500" cy="300" rx="60" ry="10" fill="{ink}"/>'),
              ("polygon", f'<polygon points="382,230 618,230 618,330 382,330" fill="{ink}"/>'),
              ("polyline", f'<polyline points="382,230 618,330" stroke="{ink}" stroke-width="80"/>'),
              ("line", f'<line x1="382" y1="285" x2="618" y2="285" stroke="{ink}" stroke-width="120"/>'),
              ("thick line beside grid", f'<line x1="300" y1="90" x2="300" y2="300" stroke="{ink}" stroke-width="200"/>'),
              ("text", f'<text x="370" y="340" font-size="140" fill="{ink}">&#9608;&#9608;</text>'),
              ("text with tspan", '<text x="40" y="380" font-size="9"><tspan x="400" y="200">X</tspan></text>'),
              ("image", '<image x="382" y="230" width="236" height="110" href="#"/>'),
              ("use", '<use href="#c0" x="100" y="100"/>'),
              ("foreignObject", '<foreignObject x="382" y="230" width="236" height="110"></foreignObject>'),
              ("stroked empty rect", f'<rect x="440" y="250" width="120" height="40" fill="none" stroke="{ink}" stroke-width="130"/>'),
              ("rect px units", f'<rect x="382px" y="230px" width="236" height="110" fill="{ink}"/>'),
              ("rect percent", f'<rect x="38.2%" y="58.97%" width="236" height="110" fill="{ink}"/>'),
              ("rect CSS position", f'<rect style="x:382px;y:230px" width="236" height="110" fill="{ink}"/>'),
              ("rect transform", f'<rect transform="translate(382 230)" width="236" height="110" fill="{ink}"/>'),
              ("rect in moved group", f'<g transform="translate(382 230)"><rect width="1" height="1" fill="{ink}"/></g>'),
          )],
        ("label outside grid", after_cells(source, '<text x="40" y="380" font-size="9">Note</text>'), None),
        ("source note beside grid", after_cells(source, '<text x="40" y="130" font-size="11">Source: illustrative release checklist</text>'), None),
        ("note with plain tspan", after_cells(source, '<text x="660" y="230" font-size="11">Focal <tspan font-weight="600">check 64</tspan></text>'), None),
        ("source note reaching grid", after_cells(source, '<text x="300" y="130" font-size="11">Source: illustrative release checklist</text>'), "later <text> covers"),
        ("note with inherited font-size on grid", after_cells(source, '<g font-size="40"><text x="200" y="200">WWWWWWWW</text></g>'), "later <text> covers"),
        ("note with inherited end anchor on grid", after_cells(source, '<g text-anchor="end"><text x="700" y="200" font-size="11">Source note here</text></g>'), "later <text> covers"),
        ("note with positioned tspan", after_cells(source, '<text x="660" y="230" font-size="11">Focal <tspan x="400">check</tspan></text>'), "later <text> cannot be bounded"),
        ("path outside grid", after_cells(source, f'<path d="M40 340 h200 c10 0 10 10 0 10 z" fill="{ink}"/>'), None),
        # 7. CSS geometry: a stylesheet rule that can reach a cell may not resize it
        *[(f"CSS {prop} on a cell", css(f'rect[data-unit-index="0"]{{{prop}:40px}}'), f"CSS {prop}")
          for prop in ("width", "height", "rx", "ry", "r", "cx", "cy")],
        ("CSS width on every element", css("*{width:40px}"), "CSS width"),
        ("CSS width by id", source.replace(tag0, tag0.replace("<rect ", '<rect id="c0" ', 1), 1).replace("</style>", "#c0{width:40px}</style>", 1), "CSS width"),
        ("CSS width by class", source.replace(tag0, tag0.replace("<rect ", '<rect class="c" ', 1), 1).replace("</style>", ".c{width:40px}</style>", 1), "class"),
        ("inline width on a cell", source.replace(tag0, tag0.replace("<rect ", '<rect style="width:40px" ', 1), 1), "style attribute"),
        ("CSS width on page elements allowed", css(".note{width:10px}div.chart p{height:2px}"), None),
        # 8. the printed labels must be visible ink text inside the chart
        ("both labels display none", source.replace("data-unit-percent=\"true\"", 'data-unit-percent="true" display="none"', 1).replace("data-unit-count=\"true\"", 'data-unit-count="true" display="none"', 1), "the data-unit-percent label"),
        ("count label visibility hidden", source.replace("data-unit-count=\"true\"", 'data-unit-count="true" visibility="hidden"', 1), "the data-unit-count label"),
        ("percent label opacity zero", source.replace("data-unit-percent=\"true\"", 'data-unit-percent="true" opacity="0"', 1), "the data-unit-percent label"),
        ("percent label style", source.replace("data-unit-percent=\"true\"", 'data-unit-percent="true" style="font-size:1px"', 1), "the data-unit-percent label"),
        ("percent label in hidden group", source.replace("<text data-unit-percent", '<g display="none"><text data-unit-percent', 1).replace(">64%</text>", ">64%</text></g>", 1), "the data-unit-percent label"),
        ("percent label in defs", source.replace("<text data-unit-percent", "<defs><text data-unit-percent", 1).replace(">64%</text>", ">64%</text></defs>", 1), "the data-unit-percent label"),
        ("percent label painted empty", source.replace("data-unit-percent=\"true\"", "data-unit-percent=\"true\"", 1).replace(re.search(r'<text data-unit-percent[^>]*>', source).group(0), re.sub(r'fill="[^"]*"', f'fill="{empty}"', re.search(r'<text data-unit-percent[^>]*>', source).group(0), count=1), 1), "the data-unit-percent label"),
        ("percent label tiny", source.replace(re.search(r'<text data-unit-percent[^>]*>', source).group(0), re.sub(r'font-size="[^"]*"', 'font-size="4"', re.search(r'<text data-unit-percent[^>]*>', source).group(0), count=1), 1), "the data-unit-percent label"),
        ("percent label off canvas", source.replace(re.search(r'<text data-unit-percent[^>]*>', source).group(0), re.sub(r' x="[^"]*"', ' x="5000"', re.search(r'<text data-unit-percent[^>]*>', source).group(0), count=1), 1), "the data-unit-percent label"),
        ("percent label hides a tspan", source.replace(">64%</text>", '><tspan display="none">64%</tspan></text>', 1).replace(">64%</text>", ">64%</text>"), "the data-unit-percent label"),
        ("count label outside the svg", source.replace("<text data-unit-count=\"true\"", "<text data-x=\"true\"", 1).replace("</svg>", "</svg><p data-unit-count=\"true\">64 complete · 36 remaining</p>", 1), "the data-unit-count label"),
        # 9. smooth curves reflect control points the path box does not track
        ("overlay smooth quadratic", after_cells(source, f'<path d="M650 100 Q800 200 650 200 T650 300" fill="{ink}"/>'), "later <path> cannot be bounded"),
        ("overlay smooth cubic", after_cells(source, f'<path d="M650 100 C700 100 700 150 650 150 S700 300 650 300" fill="{ink}"/>'), "later <path> cannot be bounded"),
        # 10. percent rgb() channels sit on the same 0..255 scale as hex
        ("empty fill percent rgb near ink", source.replace(f'fill="{empty}"', f'fill="{percent_rgb(ink, 0.4)}"'), "too close"),
        ("empty fill percent rgb near accent", source.replace(f'fill="{empty}"', f'fill="{percent_rgb(accent, 0.4)}"'), "too close"),
        ("empty fill as percent rgb allowed", source.replace(f'fill="{empty}"', f'fill="{percent_rgb(empty)}"'), None),
        # 11. a stroke widens a later text's box
        ("stroked X beside grid", after_cells(source, f'<text x="626" y="200" font-size="20" stroke="{ink}" stroke-width="40">X</text>'), "later <text> covers"),
        ("group-stroked X beside grid", after_cells(source, f'<g stroke="{ink}" stroke-width="40"><text x="626" y="200" font-size="20">X</text></g>'), "later <text> covers"),
        ("stroked tspan beside grid", after_cells(source, f'<text x="626" y="200" font-size="20">X<tspan stroke="{ink}" stroke-width="40">Y</tspan></text>'), "later <text> cannot be bounded"),
        ("unstroked X beside grid allowed", after_cells(source, '<text x="626" y="200" font-size="20">X</text>'), None),
        # 6. a second :root rule must not break token parsing
        ("second :root rule", re.sub(r"(:root\{[^}]*?)(--accent:[^;}]*);([^}]*)\}", r"\1\3;\2}", source, count=1).replace("</style>", ":root{--grid-gap:4px}</style>", 1), None),
        ("later :root moves --ink", source.replace("</style>", f":root{{--ink:{empty}}}</style>", 1), "painted"),
    ]


def percent_rgb(hex_color: str, nudge: float = 0.0) -> str:
    """The same colour written as rgb() percentages, optionally nudged by a fraction of a percent."""
    channels = [int(hex_color[i:i + 2], 16) / 2.55 for i in (1, 3, 5)]
    return "rgb(" + ",".join(f"{min(100.0, channel + nudge):.1f}%" for channel in channels) + ")"


def cell_fill(source: str, index: int) -> str:
    match = next(m for m in CELL_RE.finditer(source) if int(m.group(1)) == index)
    return re.search(r'fill="([^"]*)"', source[match.start():source.index(">", match.end())]).group(1)


def scale_radii(source: str, factor: float) -> str:
    """Scale every value-bearing circle and size-key circle together, so only their size changes."""
    return re.sub(r'(<circle data-unit-(?:cell="filled"|legend-value)[^>]* r=")([\d.]+)"',
                  lambda m: f'{m.group(1)}{float(m.group(2)) * factor:.2f}"', source)


def main() -> int:
    verifier = load_verifier()
    valid_cells = "".join(cell(index, "filled" if index < 2 else "empty") for index in range(100))
    swapped_indices = (
        valid_cells.replace('data-unit-index="0"', 'data-unit-index="swap"', 1)
        .replace('data-unit-index="1"', 'data-unit-index="0"', 1)
        .replace('data-unit-index="swap"', 'data-unit-index="1"', 1)
    )
    out_of_order_fill = (
        valid_cells.replace('data-unit-cell="filled"', 'data-unit-cell="swap"', 1)
        .replace('data-unit-cell="empty"', 'data-unit-cell="filled"', 1)
        .replace('data-unit-cell="swap"', 'data-unit-cell="empty"', 1)
    )
    cases = [
        ("valid chart", chart(valid_cells), None),
        ("wrong filled count", chart(valid_cells, 3), "declares 3 filled units"),
        ("nonuniform cell", chart(valid_cells.replace('width="20"', 'width="24"', 1)), "identical dimensions"),
        ("duplicate index", chart(valid_cells.replace('data-unit-index="99"', 'data-unit-index="98"')), "indices"),
        ("missing cell", chart(valid_cells.rsplit("<rect", 1)[0]), "has 99 data-unit-cell"),
        ("overlapping cells", chart(valid_cells.replace(' x="24"', ' x="19"')), "must not overlap"),
        ("irregular gutter", chart(valid_cells.replace(' x="24"', ' x="25"')), "4px gutter"),
        ("indices out of reading order", chart(swapped_indices), "reading order"),
        ("filled cells out of reading order", chart(out_of_order_fill), "filled cells must occupy"),
    ]
    valid = chart(valid_cells)
    cases.extend([
        ("single quoted chart", valid.replace('"', "'"), None),
        ("wrong headline", valid.replace(">2%</text>", ">74%</text>"), "printed percentage"),
        ("wrong printed count", valid.replace("2 complete", "3 complete"), "printed count"),
        ("wrong remaining count", valid.replace("98 remaining", "97 remaining"), "printed count"),
        ("missing headline", valid.replace('data-unit-percent="true"', ''), "printed percentage"),
        ("missing count", valid.replace('data-unit-count="true"', ''), "printed count"),
        ("cell transform", valid.replace('<rect ', '<rect transform="translate(300 0)" ', 1), "transform"),
        ("inline transform", valid.replace('<rect ', '<rect style="transform:translateX(300px)" ', 1), "transform"),
        ("group transform", valid.replace('<rect ', '<g transform="translate(300 0)"><rect ', 1).replace('</svg>', '</g></svg>'), "transform"),
        ("root transform", valid.replace('<svg ', '<svg transform="translate(300 0)" ', 1), "transform"),
        ("CSS transform", '<style>rect { transform:translateX(300px); }</style>' + valid, "transform"),
        ("CSS translate", '<style>rect { translate:300px; }</style>' + valid, "translate"),
        ("group inline translate", valid.replace('<rect ', '<g style="translate:300px"><rect ', 1).replace('</svg>', '</g></svg>'), "translate"),
        ("inline rotate", valid.replace('<rect ', '<rect style="rotate:45deg" ', 1), "rotate"),
        ("inline scale", valid.replace('<rect ', '<rect style="scale:2" ', 1), "scale"),
        ("vendor transform", '<style>rect { -webkit-transform:translateX(300px); }</style>' + valid, "transform"),
        ("CSS position", '<style>rect { x:300px; }</style>' + valid, "CSS x"),
        ("CSS offset", '<style>rect { offset-path:path(\'M 0 0 L 300 0\'); }</style>' + valid, "offset-path"),
        ("CSS comment allowed", '<style>/* rect { transform:scale(2); } */</style>' + valid, None),
        ("HTML comment allowed", '<!-- <g transform="translate(300 0)"> -->' + valid, None),
        ("CSS text transform allowed", '<style>text { text-transform:uppercase; }</style>' + valid, None),
        ("single quoted transform", valid.replace('<rect ', "<rect transform='translate(300 0)' ", 1), "transform"),
    ])
    cases.extend([
        ("group fill inherited", valid.replace(f'data-unit-index="1" x="24" y="0" width="20" height="20" fill="{INK}"', 'data-unit-index="1" x="24" y="0" width="20" height="20"').replace('<rect data-unit-cell="filled" data-unit-index="1"', f'<g fill="{EMPTY}"><rect data-unit-cell="filled" data-unit-index="1"').replace('<rect data-unit-cell="empty" data-unit-index="2"', '</g><rect data-unit-cell="empty" data-unit-index="2"'), "painted"),
        ("default black fill", valid.replace(f'width="20" height="20" fill="{INK}"/>', 'width="20" height="20"/>', 1), "painted"),
        ("group opacity", valid.replace('<rect data-unit-cell="filled" data-unit-index="0"', '<g opacity="0"><rect data-unit-cell="filled" data-unit-index="0"').replace('<rect data-unit-cell="filled" data-unit-index="1"', '</g><rect data-unit-cell="filled" data-unit-index="1"'), "hidden by opacity"),
        ("root inline opacity", valid.replace('<svg ', '<svg style="opacity:0" ', 1), "hidden by opacity"),
        ("cell in defs", valid.replace('<rect data-unit-cell="filled" data-unit-index="0"', '<defs><rect data-unit-cell="filled" data-unit-index="0"').replace('<rect data-unit-cell="filled" data-unit-index="1"', '</defs><rect data-unit-cell="filled" data-unit-index="1"'), "<defs> ancestor"),
        ("cell in mask", valid.replace('<rect data-unit-cell="filled" data-unit-index="0"', '<mask id="m"><rect data-unit-cell="filled" data-unit-index="0"').replace('<rect data-unit-cell="filled" data-unit-index="1"', '</mask><rect data-unit-cell="filled" data-unit-index="1"'), "<mask> ancestor"),
        ("missing tokens", valid.replace(TOKENS, ""), "--ink"),
        ("second accent", edit_cell(edit_cell(valid, 0, fill=ACCENT), 1, fill=ACCENT), "--accent"),
        ("one accent allowed", edit_cell(valid, 1, fill=ACCENT), None),
        ("opacity one allowed", edit_cell(valid, 0, 'opacity="1"'), None),
    ])
    for filled in (0, 100):
        marks = "".join(cell(index, "filled" if index < filled else "empty") for index in range(100))
        cases.append((f"{filled} filled cells", chart(marks, filled), None))
    for path in sorted((ROOT / "skills/diagram-design/assets").glob("example-unit-grid*.html")):
        source = path.read_text(encoding="utf-8")
        cases.append((f"{path.name} valid", source, None))
        cases.append((f"{path.name} wrong headline", source.replace('>64%</text>', '>74%</text>'), "printed percentage"))
        ink, empty = cell_fill(source, 0), cell_fill(source, 99)
        accent = re.search(r"--accent:(#[0-9a-f]{6})", source).group(1)
        cases.extend([
            (f"{path.name} filled cell painted empty", edit_cell(source, 0, fill=empty), "painted"),
            (f"{path.name} empty cell painted filled", edit_cell(source, 99, fill=ink), "painted"),
            (f"{path.name} filled cell fill none", edit_cell(source, 0, fill="none"), "painted"),
            (f"{path.name} filled cell inline fill", edit_cell(source, 0, f'style="fill:{empty}"'), "painted"),
            (f"{path.name} filled cell translucent fill", edit_cell(source, 0, fill="rgba(45,49,66,0)"), "painted"),
            (f"{path.name} opacity zero", edit_cell(source, 0, 'opacity="0"'), "hidden by opacity"),
            (f"{path.name} fill-opacity zero", edit_cell(source, 0, 'fill-opacity="0"'), "hidden by fill-opacity"),
            (f"{path.name} inline opacity", edit_cell(source, 0, 'style="opacity:.0"'), "hidden by opacity"),
            (f"{path.name} visibility hidden", edit_cell(source, 0, 'visibility="hidden"'), "hidden by visibility"),
            (f"{path.name} display none", edit_cell(source, 0, 'display="none"'), "hidden by display"),
            (f"{path.name} mask", edit_cell(source, 0, 'mask="url(#m)"'), "hidden by mask"),
            (f"{path.name} CSS fill", source.replace("</style>", f'rect[data-unit-index="0"]{{fill:{empty}}}</style>', 1), "CSS fill"),
            (f"{path.name} CSS opacity", source.replace("</style>", "rect{opacity:0}</style>", 1), "CSS opacity"),
            (f"{path.name} CSS display none", source.replace("</style>", "rect{display:none}</style>", 1), "CSS display"),
            (f"{path.name} SMIL set", source.replace("</svg>", f'<set href="#c0" attributeName="fill" to="{empty}"/></svg>', 1), "can repaint or move"),
            (f"{path.name} overlay rect", source.replace("</svg>", f'<rect x="0" y="0" width="1000" height="390" fill="{empty}"/></svg>', 1), "later <rect>"),
        ])
        cases.extend((f"{path.name} {name}", mutated, expected) for name, mutated, expected in adversarial(source, ink, empty, accent))
        cases.append((f"{path.name} moved cell", source.replace('<rect data-unit-cell=', '<rect transform="translate(300 0)" data-unit-cell=', 1), "transform"))
        cases.append((f"{path.name} circle waffle cell", source.replace('<rect data-unit-cell=', '<circle data-unit-cell=', 1), "must be <rect>"))
    for path in sorted((ROOT / "skills/diagram-design/assets").glob("example-punch-card*.html")):
        source = path.read_text(encoding="utf-8")
        accent = re.search(r"--accent:(#[0-9a-f]{6})", source).group(1)
        panel = re.search(r"--panel:(#[0-9a-f]{6})", source).group(1)
        scaled = re.sub(r'data-unit-max="24"', 'data-unit-max="24000000"',
                        re.sub(r'data-unit-(?:legend-)?value="([1-9]\d*)"',
                               lambda m: f'{m.group(0).split("=")[0]}="{int(m.group(1)) * 1000000}"', source))
        ink = re.search(r"--ink:(#[0-9a-f]{6})", source).group(1)
        one_col = re.sub(r'\s*<circle[^>]*data-unit-col="[1-7]"[^>]*/>', "", source).replace('data-unit-columns="8"', 'data-unit-columns="1"', 1)
        one_row = re.sub(r'\s*<circle[^>]*data-unit-row="[1-6]"[^>]*/>', "", source).replace('data-unit-rows="7"', 'data-unit-rows="1"', 1)
        cases.extend([
            (f"{path.name} valid", source, None),
            (f"{path.name} one column does not crash", one_col, "columns (1) must be 2..16"),
            (f"{path.name} one row does not crash", one_row, "rows (1) must be 2..10"),
            (f"{path.name} stroked filled cell", source.replace('data-unit-row="0" data-unit-col="1" data-unit-value="1" cx="488" cy="110" r="2.65"', f'data-unit-row="0" data-unit-col="1" data-unit-value="1" cx="488" cy="110" r="2.65" stroke="{ink}" stroke-width="2"', 1), "stroke"),
            (f"{path.name} inherited stroke on filled cell", source.replace(f'<circle data-unit-cell="filled" data-unit-row="0" data-unit-col="1" data-unit-value="1" cx="488" cy="110" r="2.65" fill="{ink}"/>', f'<g stroke="{ink}" stroke-width="2"><circle data-unit-cell="filled" data-unit-row="0" data-unit-col="1" data-unit-value="1" cx="488" cy="110" r="2.65" fill="{ink}"/></g>', 1), "stroke"),
            (f"{path.name} stroked legend circle", source.replace('data-unit-legend-value="4" cx="48" cy="388" r="5.31"', f'data-unit-legend-value="4" cx="48" cy="388" r="5.31" stroke="{ink}" stroke-width="2"', 1), "stroke"),
            (f"{path.name} broken area scale", source.replace('data-unit-value="14" cx="624" cy="146" r="9.93"', 'data-unit-value="14" cx="624" cy="146" r="14.00"', 1), "area-proportional"),
            (f"{path.name} large-value broken area scale", scaled.replace('data-unit-value="1000000" cx="488" cy="110" r="2.65"', 'data-unit-value="1000000" cx="488" cy="110" r="7.95"', 1), "area-proportional"),
            (f"{path.name} uneven pitch", source.replace('cx="896"', 'cx="910"'), "uniform pitch"),
            (f"{path.name} missing row label", source.replace('data-unit-row-label="0"', 'data-other="0"', 1), "data-unit-row-label"),
            (f"{path.name} missing col label", source.replace('data-unit-col-label="0"', 'data-other="0"', 1), "data-unit-col-label"),
            (f"{path.name} empty row label", source.replace('>Mon</text>', '></text>', 1), "readable text"),
            (f"{path.name} panel-painted row label", source.replace('data-unit-row-label="0" x="388" y="114" fill="#2d3142"', f'data-unit-row-label="0" x="388" y="114" fill="{panel}"', 1).replace('data-unit-row-label="0" x="388" y="114" fill="#f5f5f5"', f'data-unit-row-label="0" x="388" y="114" fill="{panel}"', 1), "--ink or --muted"),
            (f"{path.name} off-canvas col label", source.replace('data-unit-col-label="0" x="420" y="82"', 'data-unit-col-label="0" x="420" y="-20"', 1), "inside the chart viewBox"),
            (f"{path.name} misaligned row label", source.replace('data-unit-row-label="0" x="388" y="114"', 'data-unit-row-label="0" x="388" y="150"', 1), "must align with its grid row"),
            (f"{path.name} missing legend circle", source.replace('data-unit-legend-value="4"', 'data-other="4"', 1), "3-circle size legend"),
            (f"{path.name} mismatched legend radius", source.replace('data-unit-legend-value="4" cx="48" cy="388" r="5.31"', 'data-unit-legend-value="4" cx="48" cy="388" r="11.00"', 1), "does not match grid scale"),
            (f"{path.name} second accent", source.replace('data-unit-row="1" data-unit-col="4" data-unit-value="18" cx="692" cy="146" r="11.26" fill="#2d3142"', f'data-unit-row="1" data-unit-col="4" data-unit-value="18" cx="692" cy="146" r="11.26" fill="{accent}"', 1).replace('data-unit-row="1" data-unit-col="4" data-unit-value="18" cx="692" cy="146" r="11.26" fill="#f5f5f5"', f'data-unit-row="1" data-unit-col="4" data-unit-value="18" cx="692" cy="146" r="11.26" fill="{accent}"', 1), "--accent"),
            (f"{path.name} oversized empty dot", source.replace('data-unit-cell="empty" data-unit-row="0" data-unit-col="0" data-unit-value="0" cx="420" cy="110" r="1.5"', 'data-unit-cell="empty" data-unit-row="0" data-unit-col="0" data-unit-value="0" cx="420" cy="110" r="6.0"', 1), "2.5px quiet dot cap"),
            (f"{path.name} zero marked filled", source.replace('data-unit-cell="empty" data-unit-row="0" data-unit-col="0" data-unit-value="0"', 'data-unit-cell="filled" data-unit-row="0" data-unit-col="0" data-unit-value="0"', 1), "must be empty"),
            (f"{path.name} overlay rect", source.replace("</svg>", '<rect x="400" y="100" width="500" height="250" fill="#ececec"/></svg>', 1), "later <rect>"),
            (f"{path.name} moved cell", source.replace('<circle data-unit-cell=', '<circle transform="translate(20 0)" data-unit-cell=', 1), "transform"),
        ])
        key = re.search(r'<circle data-unit-legend-value="4"[^>]*/>', source).group(0)
        keys = re.findall(r'<circle data-unit-legend-value=[^>]*/>', source)
        row0 = re.search(r'<text data-unit-row-label="0"[^>]*>Mon</text>', source).group(0)
        col0 = re.search(r'<text data-unit-col-label="0"[^>]*>', source).group(0)
        top = re.search(r'viewBox="0 0 1000 420"', source).group(0)
        cells_as_key = source
        for circle in keys:
            cells_as_key = cells_as_key.replace(circle, "")
        for value, row, col in (("1", 0, 1), ("14", 1, 3), ("18", 1, 4)):
            mark = f'data-unit-row="{row}" data-unit-col="{col}" data-unit-value="{value}"'
            assert mark in cells_as_key
            cells_as_key = cells_as_key.replace(mark, f'{mark} data-unit-legend-value="{value}"', 1)
        dot = re.search(r'<circle data-unit-cell="empty"[^>]*/>', source).group(0)
        label4 = re.search(r'<text data-unit-legend-label="4"[^>]*>4</text>', source).group(0)
        first_cell = re.search(r"<circle data-unit-cell=[^>]*/>", source).group(0)
        filled1 = re.search(r'<circle data-unit-cell="filled"[^>]*/>', source).group(0)
        early_key = source.replace(key, "", 1).replace(label4, "", 1).replace(
            first_cell, key.replace('cx="48" cy="388"', 'cx="522" cy="128"')
            + label4.replace('x="61.3" y="392"', 'x="535.3" y="132"') + first_cell, 1)
        all_zero = re.sub(r'data-unit-cell="filled"([^>]*)data-unit-value="\d+"([^>]*) r="[\d.]+" fill="[^"]*"',
                          lambda m: f'data-unit-cell="empty"{m.group(1)}data-unit-value="0"{m.group(2)} r="1.5" fill="{re.search(chr(32) + "fill=" + chr(34) + "([^" + chr(34) + "]*)", dot).group(1)}"', source)
        cases.extend([
            (f"{path.name} negative stroke width on filled cell", source.replace(filled1, filled1.replace("/>", f' stroke="{ink}" stroke-width="-1"/>'), 1), "must not carry a stroke"),
            (f"{path.name} ink stroke on empty dot", source.replace(dot, re.sub('stroke="[^"]*"', f'stroke="{ink}"', dot), 1), "well away from --ink and --accent"),
            (f"{path.name} accent stroke on empty dot", source.replace(dot, re.sub('stroke="[^"]*"', f'stroke="{accent}"', dot), 1), "well away from --ink and --accent"),
            (f"{path.name} named stroke on empty dot", source.replace(dot, re.sub('stroke="[^"]*"', 'stroke="black"', dot), 1), "well away from --ink and --accent"),
            (f"{path.name} legend drawn before and inside the grid", early_key, "must sit outside the punch card grid"),
            (f"{path.name} row label drawn before and inside the grid", source.replace(row0, row0.replace('x="388"', 'x="470"'), 1), "data-unit-row-label 0 must sit outside"),
            (f"{path.name} col label drawn before and inside the grid", source.replace(col0, col0.replace('y="82"', 'y="128"'), 1), "data-unit-col-label 0 must sit outside"),
            (f"{path.name} blended legend circle", source.replace(key, key.replace("<circle ", '<circle mix-blend-mode="difference" '), 1), "legend circle is hidden or moved by mix-blend-mode"),
            (f"{path.name} blended legend group", source.replace(key, f'<g mix-blend-mode="difference">{key}</g>', 1), "legend circle is hidden or moved by mix-blend-mode"),
            (f"{path.name} blended row label", source.replace(row0, row0.replace("<text ", '<text paint-order="stroke" '), 1), "label is hidden or moved by paint-order"),
            (f"{path.name} circles over the crowding cap", scale_radii(source, 15.4 / 13), "too large for grid pitch"),
            (f"{path.name} circles under the crowding cap", scale_radii(source, 15.0 / 13).replace('x="165.0"', 'x="167.0"'), None),
            (f"{path.name} all-zero", all_zero, None),
            (f"{path.name} all-zero mismatched legend", all_zero.replace('cx="48" cy="388" r="5.31"', 'cx="48" cy="388" r="9.00"', 1), "does not match grid scale"),
            (f"{path.name} overlapping legend circles", source.replace('cx="92" cy="388"', 'cx="56" cy="388"', 1).replace('x="109.2" y="392"', 'x="73.2" y="392"', 1), "must not overlap each other"),
            (f"{path.name} hidden legend circle", source.replace(key, key.replace("<circle ", '<circle visibility="hidden" '), 1), "legend circle is hidden or moved by visibility"),
            (f"{path.name} legend circle in defs", source.replace(key, f"<defs>{key}</defs>", 1), "legend circle is hidden or moved by <defs> ancestor"),
            (f"{path.name} legend circle in hidden group", source.replace(key, f'<g display="none">{key}</g>', 1), "legend circle is hidden or moved by display"),
            (f"{path.name} legend circle without fill", source.replace(key, re.sub('fill="[^"]*"', 'fill="none"', key), 1), "size legend circle is painted none"),
            (f"{path.name} wrong printed legend value", source.replace(">24</text>", ">240</text>", 1), "must print 24"),
            (f"{path.name} missing legend label", re.sub(r"<text data-unit-legend-label=\"24\"[^<]*</text>", "", source), "one data-unit-legend-label"),
            (f"{path.name} legend label on the wrong circle", source.replace('data-unit-legend-label="12" x="109.2"', 'data-unit-legend-label="12" x="165.0"', 1), "just right of its circle"),
            (f"{path.name} legend label off its row", source.replace('data-unit-legend-label="4" x="61.3" y="392"', 'data-unit-legend-label="4" x="61.3" y="360"', 1), "must align with its grid row"),
            (f"{path.name} legend circle class", source.replace(key, key.replace("<circle ", '<circle class="key" '), 1), "legend circle class"),
            (f"{path.name} all-zero stroked legend", re.sub(r'data-unit-cell="filled"([^>]*)data-unit-value="\d+"([^>]*) r="[\d.]+"', r'data-unit-cell="empty"\1data-unit-value="0"\2 r="1.5"', source).replace(key, key.replace("<circle ", f'<circle stroke="{ink}" '), 1), "size legend circle must not carry a stroke"),
            (f"{path.name} radius SVG cannot draw", source.replace('r="13.00" fill="' + accent, 'r="1_3.00" fill="' + accent, 1), "needs numeric row, col, value, cx, cy, and r"),
            (f"{path.name} grid cells as legend", cells_as_key, "separate from the grid cells"),
            (f"{path.name} off-canvas legend circle", source.replace(key, key.replace('cx="48"', 'cx="2"'), 1), "must fit inside the chart viewBox"),
            (f"{path.name} clipped grid circles", source.replace(top, 'viewBox="0 0 890 420"', 1), "must fit inside the chart viewBox"),
            (f"{path.name} hidden axis text", source.replace(row0, row0.replace("Mon", '<tspan display="none">Mon</tspan>'), 1), "contains <tspan>"),
            (f"{path.name} duplicate row label", source.replace(row0, row0.replace("Mon", "") + row0, 1), "one data-unit-row-label"),
            (f"{path.name} inherited tiny axis text", source.replace(row0, '<g font-size="2">' + row0.replace(' font-size="11"', "") + "</g>", 1), "font-size must be at least 8"),
            (f"{path.name} start-anchored col label", source.replace(col0, col0.replace('text-anchor="middle"', 'text-anchor="start"'), 1), "text-anchor middle"),
            (f"{path.name} inherited middle anchor", source.replace(col0 + "00–03</text>", '<g text-anchor="middle">' + col0.replace(' text-anchor="middle"', "") + "00–03</text></g>", 1), None),
        ])
    failures: list[str] = []
    with tempfile.TemporaryDirectory() as directory:
        for name, source, expected in cases:
            path = Path(directory) / "fixture.html"
            path.write_text(source, encoding="utf-8")
            findings = verifier.check(path)
            if expected is None and findings:
                failures.append(f"{name} failed: {findings}")
            elif expected is not None and not any(wanted in finding for finding in findings
                                                  for wanted in (expected if isinstance(expected, tuple) else (expected,))):
                failures.append(f"{name} did not report {expected!r}: {findings}")
            else:
                print(f"OK: {name}")
    if failures:
        print("\n".join(failures))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
