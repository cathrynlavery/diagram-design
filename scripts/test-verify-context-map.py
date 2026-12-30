#!/usr/bin/env python3
"""Adversarial cases for scripts/verify-context-map.py.

Both polarities (ADR 0005): every shipped context map passes clean, and each
mutation below is rejected with the finding that names it. Most mutations are
plausible authoring errors rather than syntax slips; the headline one keeps the
metadata right but draws the ACL chip at the upstream end, which would tell the
reader the wrong team owns the translation.
Run: python3 scripts/test-verify-context-map.py
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
ASSETS = ROOT / "skills/diagram-design/assets"
EXAMPLE = ASSETS / "example-architecture-context-map.html"
sys.path.insert(0, str(SCRIPTS))

SPEC = importlib.util.spec_from_file_location("verify_context_map", SCRIPTS / "verify-context-map.py")
verify = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = verify
SPEC.loader.exec_module(verify)

SOURCE = EXAMPLE.read_text(encoding="utf-8")
failures: list[str] = []


def once(source: str, old: str, new: str) -> str:
    assert source.count(old) == 1, f"fixture drifted: {old!r} occurs {source.count(old)} times"
    return source.replace(old, new)


def in_line(source: str, marker: str, old: str, new: str) -> str:
    """Replace old with new inside the single line that contains marker."""
    lines = source.split("\n")
    hits = [index for index, line in enumerate(lines) if marker in line]
    assert len(hits) == 1, f"fixture drifted: {marker!r} on {len(hits)} lines"
    line = lines[hits[0]]
    assert line.count(old) == 1, f"fixture drifted: {old!r} occurs {line.count(old)} times in {marker!r}"
    lines[hits[0]] = line.replace(old, new)
    return "\n".join(lines)


def expect(name: str, source: str, needle: str | None, *, warning: str | None = None) -> None:
    errors, warnings, _ = verify.check_source(source)
    if needle is None:
        if errors:
            failures.append(f"{name}: expected a pass, got {errors}")
    elif not any(needle in error for error in errors):
        failures.append(f"{name}: expected a finding containing {needle!r}, got {errors}")
    if warning is not None and not any(warning in item for item in warnings):
        failures.append(f"{name}: expected a warning containing {warning!r}, got {warnings}")


R2_DOWN = '<g data-cm-chip="R2" data-cm-end="downstream">'
R3_UP = '<g data-cm-chip="R3" data-cm-end="upstream">'
R3_DOWN = '<g data-cm-chip="R3" data-cm-end="downstream">'
R1_REL = 'data-cm-id="R1"'
R2_REL = 'data-cm-id="R2"'
R3_REL = 'data-cm-id="R3"'
R4_REL = 'data-cm-id="R4"'
CATALOG = 'data-context-id="CATALOG"'
EXTRA_CONTEXT = (
    '<g data-context-id="{id}" data-subdomain="generic"><rect x="40" y="400" width="80" height="40" rx="6"'
    ' fill="#f5f5f5" stroke="#2d3142" stroke-width="1"/><text x="44" y="412" fill="#4f5d75" font-size="8"'
    ' font-family="\'Geist Mono\', monospace">GENERIC</text><text x="44" y="424" fill="#2d3142" font-size="9"'
    ' font-family="\'Geist\', sans-serif">{id}</text><text x="44" y="436" fill="#4f5d75" font-size="8"'
    ' font-family="\'Geist Mono\', monospace">team: x</text></g>\n'
)
CHIPS_COMMENT = "<!-- Role chips drawn after contexts"


def acl_drawn_upstream(source: str) -> str:
    """Correct metadata, but the D · ACL chip sits at ERP and the U chip at Billing."""
    source = in_line(source, R3_DOWN, 'y="240"', 'y="108"')
    source = in_line(source, R3_DOWN, 'y="249"', 'y="117"')
    source = in_line(source, R3_UP, 'y="108"', 'y="240"')
    return in_line(source, R3_UP, 'y="117"', 'y="249"')


def shipped() -> None:
    maps = 0
    for path in sorted(ASSETS.glob("*.html")):
        errors, warnings, is_map = verify.check_source(path.read_text(encoding="utf-8"))
        maps += is_map
        if errors or warnings:
            failures.append(f"{path.name}: shipped asset must pass clean, got {errors + warnings}")
    if maps < 1:
        failures.append("no shipped context map found")
    result = subprocess.run([sys.executable, str(SCRIPTS / "verify-context-map.py"), "--all"],
                            capture_output=True, text=True)
    if result.returncode != 0:
        failures.append(f"--all exited {result.returncode}: {result.stdout}{result.stderr}")


def cml_rules() -> None:
    expect("rule 1: OHS on a downstream end",
           in_line(SOURCE, R1_REL, 'data-downstream-roles="CF"', 'data-downstream-roles="OHS"'), "CML rule 1")
    expect("rule 2: ACL on an upstream end",
           in_line(SOURCE, R1_REL, 'data-upstream-roles="OHS PL"', 'data-upstream-roles="OHS PL ACL"'), "CML rule 2")
    expect("rule 3: CF and ACL together",
           in_line(SOURCE, R3_REL, 'data-downstream-roles="ACL"', 'data-downstream-roles="CF ACL"'), "CML rule 3")
    expect("rule 4: roles on a partnership",
           in_line(SOURCE, R4_REL, 'data-cm-a="SHIPPING"', 'data-cm-a="SHIPPING" data-upstream-roles="OHS"'),
           "CML rule 4")
    expect("rule 4: U/D on a shared kernel",
           once(SOURCE, 'data-cm-a="ORDERING" data-cm-b="BILLING"',
                'data-cm-a="ORDERING" data-cm-b="BILLING" data-upstream="ORDERING"'), "CML rule 4")
    expect("rule 5: CF in customer-supplier",
           in_line(SOURCE, R2_REL, 'data-downstream-roles=""', 'data-downstream-roles="CF"'), "CML rule 5")
    expect("rule 6: OHS in customer-supplier",
           in_line(SOURCE, R2_REL, 'data-upstream-roles=""', 'data-upstream-roles="OHS"'), "CML rule 6")
    rule7 = in_line(SOURCE, R2_REL, 'data-downstream-roles=""', 'data-downstream-roles="ACL"')
    rule7 = in_line(rule7, R2_DOWN, ">D · CUSTOMER<", ">D · CUSTOMER · ACL<")
    rule7 = in_line(rule7, R2_DOWN, 'x="560" y="240" width="80"', 'x="544" y="240" width="112"')
    expect("rule 7: ACL in customer-supplier warns but passes", rule7, None, warning="CML rule 7")
    expect("unknown role", in_line(SOURCE, R1_REL, 'data-downstream-roles="CF"', 'data-downstream-roles="SK"'),
           "unknown downstream role")
    expect("roles attribute omitted", in_line(SOURCE, R2_REL, ' data-upstream-roles=""', ""),
           "declare data-upstream-roles")


def identities() -> None:
    expect("duplicate context ID", in_line(SOURCE, CATALOG, 'data-context-id="CATALOG"', 'data-context-id="ERP"'),
           'duplicate ID "ERP"')
    expect("duplicate relationship ID", in_line(SOURCE, R4_REL, 'data-cm-id="R4"', 'data-cm-id="R5"'),
           'duplicate ID "R5"')
    expect("context and relationship share an ID",
           in_line(SOURCE, R4_REL, 'data-cm-id="R4"', 'data-cm-id="BILLING"'), 'duplicate ID "BILLING"')
    expect("unresolved downstream", in_line(SOURCE, R2_REL, 'data-downstream="ORDERING"', 'data-downstream="CART"'),
           '"CART" does not name a context')
    expect("unresolved symmetric end", in_line(SOURCE, R4_REL, 'data-cm-a="SHIPPING"', 'data-cm-a="SHIPPNG"'),
           '"SHIPPNG" does not name a context')
    expect("chip names no relationship", once(SOURCE, 'data-cm-chip="R5"', 'data-cm-chip="R9"'),
           'does not name a relationship')
    expect("invalid relationship kind", in_line(SOURCE, R4_REL, 'data-cm-rel="partnership"', 'data-cm-rel="ally"'),
           "data-cm-rel must be")
    expect("Separate Ways drawn as a line",
           in_line(SOURCE, R4_REL, 'data-cm-rel="partnership"', 'data-cm-rel="separate-ways"'), "Separate Ways")
    expect("invalid subdomain", once(SOURCE, 'data-subdomain="mud"', 'data-subdomain="legacy"'), "data-subdomain")


def chips() -> None:
    expect("ACL drawn at the upstream end (plausible error)", acl_drawn_upstream(SOURCE), "sits at the wrong end")
    expect("chip text contradicts its roles", in_line(SOURCE, '<g data-cm-chip="R1" data-cm-end="downstream">',
                                                     ">D · CF<", ">D · ACL<"), "prints")
    expect("chip omits the customer role", in_line(SOURCE, R2_DOWN, ">D · CUSTOMER<", ">D<"), "prints")
    expect("chip detached from its context",
           in_line(SOURCE, '<g data-cm-chip="R1" data-cm-end="upstream">', 'y="108"', 'y="148"'), "not attached")
    expect("chip covers its context", in_line(SOURCE, R2_DOWN, 'y="240"', 'y="250"'), "covers its context")
    expect("chip off its connector", in_line(SOURCE, R2_DOWN, 'x="560"', 'x="652"'), "connector")
    expect("symmetric chip off center", once(SOURCE, '<rect x="364" y="286"', '<rect x="344" y="286"'), "centered")
    expect("missing symmetric chip",
           "\n".join(line for line in SOURCE.split("\n") if 'data-cm-chip="R5"' not in line),
           "needs exactly one both chip")
    expect("symmetric chip claims a side", once(SOURCE, 'data-cm-chip="R4" data-cm-end="both"',
                                                'data-cm-chip="R4" data-cm-end="upstream"'), "data-cm-end=both")
    expect("chip text drawn at the other end", in_line(SOURCE, R3_DOWN, 'y="249"', 'y="140"'), "not centred in its pill")
    expect("chip text shifted by dy", in_line(SOURCE, R3_DOWN, 'y="249"', 'y="249" dy="-120"'), "dx or dy")
    expect("chip text moved by a positioned tspan",
           in_line(SOURCE, R3_DOWN, ">D · ACL<", '><tspan y="140">D · ACL</tspan><'), "positioned on its own")
    expect("chip text split over two texts", in_line(SOURCE, R3_DOWN, "D · ACL</text>",
                                                     'D</text><text x="880" y="249"> · ACL</text>'), "exactly one <text>")
    rect = '<rect x="856" y="240" width="48" height="12" rx="2" fill="#f5f5f5" stroke="rgba(45,49,66,0.40)" stroke-width="0.8"/>'
    expect("chip rect drawn over its text", in_line(in_line(SOURCE, R3_DOWN, rect, ""), R3_DOWN, "</text></g>", "</text>" + rect + "</g>"),
           "covers it")
    expect("loose role token beside a context",
           once(SOURCE, CHIPS_COMMENT, '<text x="300" y="117" fill="#2d3142" font-size="8">ACL</text>\n' + CHIPS_COMMENT),
           "belongs to no relationship")
    expect("two downstream chips", in_line(SOURCE, R3_UP, 'data-cm-end="upstream"', 'data-cm-end="downstream"'),
           "needs exactly one upstream chip")


def legend_tiers_accent() -> None:
    expect("legend drops OHS · PL", once(SOURCE, ">OHS · PL</text>", ">HOST · LANGUAGE</text>"),
           "legend does not explain chip(s) in use: OHS, PL")
    expect("tier not printed", once(SOURCE, ">BIG BALL OF MUD</text>", ">LEGACY</text>"), 'tier "BIG BALL OF MUD"')
    expect("tier contradicts subdomain", in_line(SOURCE, CATALOG, ">SUPPORTING<", ">CORE<"), "prints tier CORE")
    expect("team missing", in_line(SOURCE, CATALOG, ">team: merchandising<", "><"), "owning team")
    expect("second accented context", in_line(SOURCE, CATALOG, 'stroke="#2d3142"', 'stroke="#bf4520"'),
           "only the core domain is accented")
    expect("accent on a non-core context", in_line(SOURCE, 'data-context-id="ORDERING"',
                                                   'data-subdomain="core"', 'data-subdomain="supporting"'),
           "is not the core domain")
    expect("tier unpainted", once(SOURCE, '<text x="792" y="50" fill="#4f5d75"', '<text x="792" y="50" fill="none"'),
           "unpainted")
    expect("chip text in the paper colour", in_line(SOURCE, R3_DOWN, 'fill="#2d3142"', 'fill="#f5f5f5"'), "unpainted")
    expect("tier shrunk to nothing", once(SOURCE, '<text x="792" y="50" fill="#4f5d75" font-size="8"',
                                          '<text x="792" y="50" fill="#4f5d75" font-size="0"'), "smaller than 8px")
    expect("role hidden in a tspan", once(SOURCE, ">U · OHS · PL</text>", '>U<tspan display="none"> · OHS · PL</tspan></text>'),
           "too faint")
    expect("box drawn over its tier", in_line(SOURCE, CATALOG, "</g>",
                                              '<rect x="460" y="32" width="200" height="72" rx="6" fill="#ffffff"/></g>'),
           "covers it")
    expect("accent by near colour", in_line(SOURCE, CATALOG, 'stroke="#2d3142"', 'stroke="#be4520"'),
           "only the core domain is accented")
    expect("accent by hsl", in_line(SOURCE, CATALOG, 'stroke="#2d3142"', 'stroke="hsl(14, 71%, 44%)"'),
           "only the core domain is accented")
    custom = once(SOURCE, "--color-accent:  #bf4520;", "--color-accent:  #2e8b57;")
    custom = once(custom, 'stroke="#bf4520" stroke-width="1.2"', 'stroke="#2e8b57" stroke-width="1.2"')
    expect("custom-skin accent on the core passes", in_line(custom, CATALOG, 'stroke="#2d3142"', 'stroke="#2d3142"'), None)
    expect("custom-skin accent on a second context", in_line(custom, CATALOG, 'stroke="#2d3142"', 'stroke="#2e8b57"'),
           "only the core domain is accented")
    expect("accent on a connector", in_line(SOURCE, R2_REL, 'stroke="#4f5d75"', 'stroke="#bf4520"'), "outside a context")
    expect("accent by class", in_line(SOURCE, CATALOG, '<rect x="460"', '<rect class="hot" x="460"'), "class on <rect>")
    expect("stylesheet repaints a mark", once(SOURCE, "</style>", "[data-context-id] rect { stroke: #bf4520; }\n</style>"),
           "stylesheet declares stroke")
    expect("stylesheet shrinks labels", once(SOURCE, "</style>", "svg text { font-size: 0; }\n</style>"), "shrink labels")
    expect("context box not rx=6", in_line(SOURCE, CATALOG, 'rx="6"', 'rx="2"'), "rx=6")
    expect("label outside its box", in_line(SOURCE, CATALOG, 'y="92"', 'y="140"'), "outside its box")


def geometry_and_budget() -> None:
    expect("upstream drawn below downstream",
           in_line(SOURCE, R3_REL, 'data-upstream="ERP" data-downstream="BILLING"',
                   'data-upstream="BILLING" data-downstream="ERP"'), "above or left")
    expect("connector stops short", in_line(SOURCE, R2_REL, 'y2="256"', 'y2="200"'), "does not reach")
    expect("arrowhead on a link", in_line(SOURCE, R2_REL, 'stroke-width="1"/>', 'stroke-width="1" marker-end="url(#a)"/>'),
           "arrowhead")
    expect("arrowhead polygon in a relationship",
           in_line(SOURCE, R2_REL, "</g>", '<polygon points="596,250 604,250 600,256"/></g>'), "polygon")
    expect("diagonal connector", in_line(SOURCE, R2_REL, 'x2="600"', 'x2="560"'), "diagonal")
    expect("curved connector", once(SOURCE, "Q 240,180 248,180", "Q 400,400 248,180"), "not one open orthogonal stroke")
    expect("arc in a connector", once(SOURCE, "Q 240,180 248,180", "A 8 8 0 0 0 248,180"), "not one open orthogonal stroke")
    expect("connector broken into two strokes", once(SOURCE, "V 172", "V 120 M 240,172"), "starts a second stroke")
    expect("connector closed back on itself", once(SOURCE, "V 172", "V 172 Z"), "Z closes the stroke")
    wide = in_line(SOURCE, R3_DOWN, 'x="856" y="240" width="48"', 'x="500" y="240" width="404"')
    expect("chip widened over its neighbours", in_line(wide, R3_DOWN, 'x="880" y="249"', 'x="702" y="249"'),
           "overlap; one paints over the other")
    anchored = in_line(in_line(SOURCE, R3_DOWN, 'x="880" y="249"', 'x="856" y="249"'), R3_DOWN,
                       'text-anchor="middle"', 'text-anchor="end"')
    expect("chip text anchored at the pill edge", anchored, 'text-anchor="middle"')
    expect("chip text wider than its pill", in_line(SOURCE, R3_DOWN, ">D · ACL<", ">D · ACL · ACL · ACL<"),
           "wider than its")
    expect("chip hidden in defs", in_line(in_line(SOURCE, R3_DOWN, "<g data-cm-chip", "<defs><g data-cm-chip"),
                                          R3_DOWN, "</g>", "</g></defs>"), "never drawn")
    catalog = next(line for line in SOURCE.split("\n") if CATALOG in line)
    expect("context hidden in defs", once(SOURCE, catalog, "<defs>" + catalog + "</defs>"), "never drawn")
    expect("map clipped by a short viewBox", once(SOURCE, 'viewBox="0 0 1080 544"', 'viewBox="0 0 1080 200"'),
           "outside the viewBox")
    expect("map without a viewBox", once(SOURCE, ' viewBox="0 0 1080 544"', ""), "needs a viewBox")
    expect("undeclared line between two contexts",
           once(SOURCE, CHIPS_COMMENT, '<line x1="240" y1="104" x2="240" y2="256" stroke="#4f5d75"/>\n' + CHIPS_COMMENT),
           "undeclared <line> touches")
    expect("opaque rect covers a chip",
           once(SOURCE, '<line x1="40" y1="376"', '<rect x="850" y="236" width="60" height="20" fill="#f5f5f5"/><line x1="40" y1="376"'),
           'covers chip "R3" downstream')
    expect("full-canvas rect drawn over the map",
           once(SOURCE, '<line x1="40" y1="376"', '<rect width="100%" height="100%" fill="#f5f5f5"/><line x1="40" y1="376"'),
           "covers context")
    expect("foreign element", once(SOURCE, CHIPS_COMMENT, '<use href="#dots" x="0" y="0"/>\n' + CHIPS_COMMENT),
           "<use> is not part of a context map")
    for value in ("font: 0px monospace", "all: initial"):
        expect(f"inline {value!r} overrides a role's font-size",
               in_line(SOURCE, R3_DOWN, '<text x="880"', f'<text style="{value}" x="880"'), "overrides the label size")
    expect("inline style moves a context", in_line(SOURCE, CATALOG, '<rect x="460"', '<rect style="y:420px" x="460"'),
           "inline style y")
    expect("self join", once(SOURCE, 'data-cm-a="SHIPPING" data-cm-b="ORDERING"', 'data-cm-a="ORDERING" data-cm-b="ORDERING"'),
           "joins a context to itself")
    expect("crossing line with both ends outside the contexts",
           once(SOURCE, CHIPS_COMMENT, '<line x1="120" y1="68" x2="1000" y2="68" stroke="#4f5d75"/>\n' + CHIPS_COMMENT),
           "undeclared <line> touches")
    expect("named colour", in_line(SOURCE, CATALOG, 'fill="#2d3142" font-size="12"', 'fill="white" font-size="12"'),
           "write context map colours as hex")
    expect("label in its box colour", in_line(SOURCE, CATALOG, 'fill="#2d3142" font-size="12"', 'fill="#ffffff" font-size="12"'),
           "too faint")
    expect("role budget", in_line(SOURCE, R1_REL, 'data-upstream-roles="OHS PL"', 'data-upstream-roles="OHS PL OHS PL"'),
           "more than 3")
    expect("repeated role", in_line(SOURCE, R1_REL, 'data-upstream-roles="OHS PL"', 'data-upstream-roles="OHS OHS"'),
           "roles repeat")
    rels = "".join(f'<g data-cm-rel="partnership" data-cm-id="P{index}" data-cm-a="SHIPPING" data-cm-b="ORDERING">'
                   '<line x1="340" y1="292" x2="460" y2="292" stroke="#4f5d75" stroke-width="1"/></g>\n' for index in range(6))
    expect("relationship budget", once(SOURCE, CHIPS_COMMENT, rels + CHIPS_COMMENT), "budget: 11 relationships")
    bare = "\n".join(line for line in SOURCE.split("\n")
                      if not line.startswith(("<g data-context-id", "<g data-cm-rel", "<g data-cm-chip")))
    expect("map with no contexts or relationships", bare, "at least two contexts and one relationship")
    expect("non-finite colour does not crash", in_line(SOURCE, CATALOG, 'stroke="#2d3142"', 'stroke="rgb(1e999, 0, 0)"'),
           "outline is missing")
    extra = "".join(EXTRA_CONTEXT.format(id=f"X{index}") for index in range(3))
    expect("context budget", once(SOURCE, CHIPS_COMMENT, extra + CHIPS_COMMENT), "budget: 9 contexts")


def hiding() -> None:
    expect("chip faded inline", once(SOURCE, R2_DOWN, R2_DOWN.replace(">", ' style="opacity:0.2">')),
           "too faint")
    expect("chip display none", once(SOURCE, R2_DOWN, R2_DOWN.replace(">", ' display="none">')),
           "too faint")
    expect("connector faded", in_line(SOURCE, R2_REL, 'stroke-width="1"/>', 'stroke-width="1" stroke-opacity="0.1"/>'),
           "connector is missing, hidden or too faint")
    expect("role painted with a transparent currentColor",
           in_line(SOURCE, R3_DOWN, '<text x="880" y="249" fill="#2d3142"',
                   '<text x="880" y="249" fill="currentColor" color="transparent"'), "currentColor")
    expect("connector painted with currentColor",
           in_line(SOURCE, R2_REL, 'stroke="#4f5d75"', 'stroke="currentColor" color="#4f5d75"'), "currentColor")
    expect("connector dashed to nothing",
           in_line(SOURCE, R2_REL, 'stroke-width="1"/>', 'stroke-width="1" stroke-dasharray="0 1000"/>'),
           "connector is dashed")
    expect("connector dashed inline", in_line(SOURCE, R2_REL, 'stroke-width="1"/>',
                                              'stroke-width="1" style="stroke-dasharray:0 1000"/>'),
           "connector is dashed")
    expect("connector dashed through its group", once(SOURCE, R2_REL, R2_REL + ' stroke-dasharray="0 1000"'),
           "connector is dashed")
    expect("stylesheet dashes connectors", once(SOURCE, "</style>", "line { stroke-dasharray: 0 1000; }\n</style>"),
           "stylesheet declares stroke-dasharray")
    expect("stylesheet hides chips", once(SOURCE, "</style>", "[data-cm-chip] { display: none; }\n</style>"),
           "display")
    expect("stylesheet fades chips", once(SOURCE, "</style>", "[data-cm-chip] { opacity: 0; }\n</style>"), "opacity")
    expect("escaped stylesheet property", once(SOURCE, "</style>", "[data-cm-chip] { op\\61city: 0; }\n</style>"),
           "escaped CSS property")
    expect("stylesheet moves a chip", once(SOURCE, "</style>", "[data-cm-chip] { transform: translateY(80px); }\n</style>"),
           "transform")
    expect("transform attribute on a chip", once(SOURCE, R2_DOWN, R2_DOWN.replace(">", ' transform="translate(0,80)">')),
           "transform on <g>")
    expect("animated chip", in_line(SOURCE, R2_DOWN, "</g>", '<animate attributeName="y" to="300" dur="1s"/></g>'),
           "always static")


def contract_scope() -> None:
    expect("data-cm-* outside the map", once(SOURCE, '<p class="eyebrow">', '<p class="eyebrow" data-cm-rel="x">'),
           "outside a context map")
    expect("unknown data-cm attribute", in_line(SOURCE, R4_REL, 'data-cm-id="R4"', 'data-cm-id="R4" data-cm-weight="2"'),
           "unknown context map attribute data-cm-weight")
    expect("uppercase contract attribute", in_line(SOURCE, R4_REL, "data-cm-a=", "Data-Cm-A="), "must be lowercase")
    expect("unquoted diagram type", once(SOURCE, 'data-diagram-type="context-map"', "data-diagram-type=context-map"),
           "well-formed")
    errors, _, is_map = verify.check_source('<html><body><svg viewBox="0 0 10 10"><g data-cm-chip="R1"/></svg></body></html>')
    if not any("outside a context map" in error for error in errors) or is_map:
        failures.append(f"stray data-cm-* in another SVG: expected a finding, got {errors}")
    errors, _, is_map = verify.check_source('<html><body><p>No map here.</p></body></html>')
    if errors or is_map:
        failures.append(f"page without a map or data-cm-*: expected a silent pass, got {errors}")


def main() -> int:
    shipped()
    cml_rules()
    identities()
    chips()
    legend_tiers_accent()
    geometry_and_budget()
    hiding()
    contract_scope()
    for failure in failures:
        print(f"FAIL {failure}")
    if failures:
        print(f"{len(failures)} context map test failure(s).")
        return 1
    print("OK context map verifier: shipped maps pass; every mutation is rejected.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
