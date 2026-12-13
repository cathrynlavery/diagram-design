#!/usr/bin/env python3
"""Adversarial tests for the label geometry verifier (verify_geometry.py)."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERIFIER = ROOT / "skills/diagram-design/scripts/verify_geometry.py"
REPO_ENTRY = ROOT / "scripts/verify-geometry.py"
ASSET_DIR = ROOT / "skills/diagram-design/assets"
ARCHITECTURE = ASSET_DIR / "example-architecture.html"
SWIMLANE = ASSET_DIR / "example-swimlane.html"
ZONED = ASSET_DIR / "example-dp-integration.html"
SEQUENCE_OAUTH = ASSET_DIR / "example-sequence-oauth.html"
HIGH_LEVEL = ASSET_DIR / "example-high-level.html"
QUEUE_ANIMATED = ASSET_DIR / "example-queue-animated.html"
MEDALLION = ASSET_DIR / "example-medallion.html"
DB_SCHEMA = ASSET_DIR / "example-db-schema.html"


def load_verifier():
    spec = importlib.util.spec_from_file_location("verify_geometry", VERIFIER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SVG_HEAD = (
    '<svg viewBox="0 0 400 200" xmlns="http://www.w3.org/2000/svg" role="img" '
    'aria-labelledby="t-title t-desc">'
    "<title id=\"t-title\">T</title><desc id=\"t-desc\">T.</desc>"
)


def document(body: str) -> str:
    return f"<!DOCTYPE html><html><body>{SVG_HEAD}{body}</svg></body></html>"


def main() -> int:
    module = load_verifier()
    failures: list[str] = []

    def check(label: str, source: str, expect_findings: int) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            candidate = Path(scratch) / "candidate.html"
            candidate.write_text(source, encoding="utf-8")
            findings = module.check(candidate)
        if len(findings) != expect_findings:
            failures.append(
                f"{label}: expected {expect_findings} finding(s), got "
                f"{len(findings)}: {findings}"
            )
        else:
            print(f"OK: {label}")

    def check_message(label: str, source: str, expect_text: str) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            candidate = Path(scratch) / "candidate.html"
            candidate.write_text(source, encoding="utf-8")
            findings = module.check(candidate)
        if len(findings) != 1 or expect_text not in findings[0]:
            failures.append(f"{label}: expected one finding naming {expect_text!r}, got {findings}")
        else:
            print(f"OK: {label}")

    def check_file(label: str, path: Path, expect_findings: int) -> None:
        findings = module.check(path)
        if len(findings) != expect_findings:
            failures.append(
                f"{label}: expected {expect_findings} finding(s), got "
                f"{len(findings)}: {findings}"
            )
        else:
            print(f"OK: {label}")

    node = '<rect x="100" y="60" width="160" height="64" rx="6" fill="#f5f5f5"/>'
    badge = '<rect x="108" y="68" width="32" height="12" rx="2" fill="#f5f5f5"/>'
    zone = '<rect x="80" y="40" width="240" height="120" rx="8" fill="#eee"/>'

    # A label mask straddling a node declared later is the defect being caught.
    check(
        "mask clipped by a later node",
        document('<rect x="240" y="80" width="48" height="12" rx="2" fill="#f5f5f5"/>' + node),
        1,
    )
    check(
        "single-quoted mask clipped by a single-quoted node",
        document("<rect x='240' y='80' width='48' height='12' fill='#f5f5f5'/>"
                 "<rect x='100' y='60' width='160' height='64' fill='#eee'/>"),
        1,
    )
    check(
        "attribute-like text inside a value does not replace real coordinates",
        document("<rect data-note=\"x='10' y='10'\" x='240' y='80' width='48' height='12' fill='#fff'/>"
                 + node),
        1,
    )
    # Same geometry, but the node is painted first, so the label stays on top.
    check(
        "mask over an earlier node is legal",
        document(node + '<rect x="240" y="80" width="48" height="12" rx="2" fill="#f5f5f5"/>'),
        0,
    )
    # A badge chip fully inside its own node is legal regardless of order.
    check("badge chip inside a node", document(badge + node), 0)
    # A zone eyebrow overlaps the zone container, which is painted first.
    check(
        "zone eyebrow on a zone container",
        document(zone + '<rect x="160" y="34" width="60" height="12" rx="2" fill="#f5f5f5"/>'),
        0,
    )
    # A mask entirely in open canvas is legal.
    check(
        "mask clear of every node",
        document('<rect x="10" y="10" width="48" height="12" rx="2" fill="#f5f5f5"/>' + node),
        0,
    )
    # Touching within the 1px tolerance is not a finding.
    check(
        "mask abutting a node edge",
        document('<rect x="52" y="80" width="48" height="12" rx="2" fill="#f5f5f5"/>' + node),
        0,
    )

    # Snapshot panels use their own local coordinates, but masking happens in
    # the shared canvas after enclosing and per-element translations.
    mask = '<rect x="50" y="80" width="80" height="12" fill="#fff"/>'
    panel_node = '<rect x="100" y="70" width="100" height="60" fill="#eee"/>'
    check("translated panels keep clear masks separate", document(
        mask + '<g transform="translate(300 0)">' + panel_node + '</g>'), 0)
    translated_mask = '<rect x="350" y="80" width="80" height="12" fill="#fff"/>'
    check("translated mask is clipped in canvas space", document(
        '<g transform="translate(-200 0)">' + translated_mask + '</g>' + panel_node), 1)
    check("single-quoted group translation is applied", document(
        "<g transform='translate(-200 0)'>" + translated_mask + '</g>' + panel_node), 1)
    check("nested translations accumulate", document(
        '<g transform="translate(-100 0)"><g transform="translate(-100 0)">'
        + translated_mask + '</g></g>' + panel_node), 1)
    check("element translation joins group translation", document(
        '<g transform="translate(-100 0)">'
        + translated_mask.replace('<rect ', '<rect transform="translate(-100 0)" ')
        + '</g>' + panel_node), 1)
    check("translated earlier node remains legal", document(
        panel_node + '<g transform="translate(-200 0)">' + translated_mask + '</g>'), 0)
    check("translated contained badge remains legal", document(
        '<g transform="translate(300 0)">' + badge + node + '</g>'), 0)

    # Definitions are reusable geometry, not paint at their local coordinates.
    mask = '<rect x="50" y="80" width="80" height="12" fill="#fff"/>'
    prototype = '<rect x="100" y="70" width="100" height="60" fill="#eee" stroke="#000"/>'
    check("unpainted reusable node cannot clip a mask", document(mask
        + '<defs><g id="prototype">' + prototype + '</g></defs>'
        + '<use href="#prototype" x="300"/>'), 0)
    for container in ("symbol", "marker", "pattern", "clipPath", "mask"):
        check(f"{container} definition is not a painted node", document(mask
            + f'<{container} id="definition">' + prototype + f'</{container}>'), 0)
    check("painted rectangle after definitions is still checked", document(mask
        + '<defs><g id="prototype">' + prototype + '</g></defs>' + prototype), 1)
    check("commented definition opening cannot hide painted nodes", document(mask
        + '<!-- Reusable shapes can be placed under <defs>. -->' + prototype), 1)
    check("commented definition close cannot expose prototypes", document(mask
        + '<defs><!-- Close this section with </defs>. -->' + prototype + '</defs>'), 0)
    check("commented definition wrapper cannot alter paint custody", document(mask
        + '<!-- <defs><g>prototype</g></defs> -->' + prototype), 1)
    check("ordinary painted group is still checked", document(mask + '<g>' + prototype + '</g>'), 1)
    check("self-closing definitions do not hide following paint", document(mask + '<defs/>' + prototype), 1)
    for quote in ('"', "'"):
        for container in ("defs", "symbol", "marker", "pattern", "clipPath", "mask"):
            quoted = f"<{container} data-note={quote}a > b{quote}/>"
            check(f"quoted {container} self-close cannot hide following node ({quote})",
                document(mask + quoted + prototype), 1)
        check(f"quoted definition attribute keeps prototypes unpainted ({quote})",
            document(mask + f"<defs data-note={quote}a > b{quote}>" + prototype + '</defs>'), 0)
        check(f"quoted painted group preserves following connector ({quote})", document(
            f"<g data-note={quote}a > b{quote}/>"
            + '<path d="M 10 10 L 60 40" stroke="#000" marker-end="url(#arrow)"/>'), 1)
    check("nested definition containers keep prototypes unpainted", document(mask
        + '<defs><symbol id="prototype">' + prototype + '</symbol></defs>'), 0)
    check("painted group after nested definitions is still checked", document(mask
        + '<defs><symbol id="prototype">' + prototype + '</symbol></defs><g>'
        + prototype + '</g>'), 1)
    check("connector prototypes are not painted arrows", document(
        '<defs><path d="M 10 10 L 60 40" stroke="#000" marker-end="url(#arrow)"/></defs>'), 0)

    # A long mono plate (128px, as shipped in example-sequence-oauth.html) or a
    # wide CJK label plate must be recognized as a mask and checked like any other.
    check(
        "wide mono mask clipped by a later node",
        document('<rect x="180" y="80" width="128" height="12" rx="2" fill="#f5f5f5"/>' + node),
        1,
    )
    check(
        "wide mono mask over an earlier node is legal",
        document(node + '<rect x="180" y="80" width="128" height="12" rx="2" fill="#f5f5f5"/>'),
        0,
    )
    # Wide-but-tall rects are container header bars or row stripes, not masks —
    # the height cap stays at 14 so they are never reported.
    check(
        "container header bar is not a mask",
        document('<rect x="80" y="80" width="188" height="16" rx="2" fill="#eee"/>' + node),
        0,
    )

    # Connector routing. A stroked node; arrows carry a marker to count.
    stroked = '<rect x="100" y="60" width="160" height="64" rx="6" fill="#fff" stroke="#2d3142"/>'
    arrow = 'fill="none" stroke="#4f5d75" marker-end="url(#arrow)"'

    # The reported defect: leave the top edge, then run flat along the border,
    # so the arrow appears to grow out of the top-right corner.
    check(
        "connector riding a node's top border",
        document(f'<path d="M 180,60 H 332 Q 340,60 340,52 V 20" {arrow}/>' + stroked),
        1,
    )
    check(
        "connector leaving the side edge at its own port",
        document(f'<path d="M 260,84 H 332 Q 340,84 340,76 V 20" {arrow}/>' + stroked),
        0,
    )
    check(
        "diagonal connector",
        document(f'<line x1="10" y1="10" x2="60" y2="40" {arrow}/>'),
        1,
    )
    check(
        "single-quoted diagonal connector",
        document("<line x1='10' y1='10' x2='60' y2='40' "
                 "stroke='#4f5d75' marker-end='url(#arrow)'/>"),
        1,
    )
    check(
        "diagonal connector with adjacent attributes",
        document(f'<line x1="10" y1="10"x2="60" y2="40" {arrow}/>'),
        1,
    )
    check(
        "diagonal connector with slash between attributes",
        document(f'<line x1="10" y1="10"/x2="60" y2="40" {arrow}/>'),
        1,
    )
    check(
        "attribute-like coordinates inside an unusual name are ignored",
        document(f'<line @click=" x1=\'10\' y1=\'10\' x2=\'60\' y2=\'10\'" '
                 f'x1="10" y1="10" x2="60" y2="40" {arrow}/>'),
        1,
    )
    check(
        "single-quoted arrowed path",
        document("<path d='M 10 10 L 60 40' stroke='#4f5d75' marker-end='url(#arrow)'/>"),
        1,
    )
    check(
        "diagonal line without a marker is not a connector",
        document('<line x1="10" y1="10" x2="60" y2="40" stroke="#4f5d75"/>'),
        0,
    )
    # Loop write-back spokes are the documented radial exception.
    check(
        "loop spoke is exempt from the diagonal rule",
        document(f'<path class="spoke" d="M 10 10 L 60 40" {arrow}/>'),
        0,
    )
    check(
        "connector landing on a node corner",
        document(f'<line x1="40" y1="60" x2="100" y2="60" {arrow}/>' + stroked),
        1,
    )
    # A fork shares the port and stacks its first 20px: both rules fire.
    def fork(attrs: str) -> str:
        return (
            f'<path d="M 260,84 H 300" {attrs}/>'
            f'<path d="M 260,84 H 280 Q 288,84 288,92 V 120" {attrs}/>'
        )

    direct = document(fork(arrow) + stroked)
    check("two connectors forking from one port", direct, 2)
    # Inheriting a marker must trigger the same port and stacking checks (#609).
    candidate = Path("fork.html")
    grouped = document(f'<g {arrow}><g>{fork("")}</g></g>' + stroked)
    expected = module.check_connectors(candidate, direct)
    actual = module.check_connectors(candidate, grouped)
    if actual != expected:
        failures.append(f"inherited fork markers: direct {expected}, grouped {actual}")

    diagonal = '<line x1="10" y1="10" x2="60" y2="40"/>'
    check_message(
        "group marker applies to a diagonal line but not its sibling outside",
        document(f'<g {arrow}><g marker-end="none">{diagonal}</g>{diagonal}</g>{diagonal}'),
        "diagonal segment",
    )
    check(
        "child and group can each cancel an inherited marker",
        document(f'<g {arrow}><g marker-end="none">{diagonal}</g>'
                 '<path marker-end="none" d="M 10 10 L 60 40"/></g>'),
        0,
    )
    check_message(
        "an SVG start marker survives an end marker override",
        document(f'<g marker-end="none">{diagonal}</g><g marker-start="none">{diagonal}</g>').replace(
            "<svg ", '<svg marker-start="url(#arrow)" '),
        "diagonal segment",
    )
    # Inline styles take precedence over presentation attributes, including
    # those on the element itself. Each marker still inherits independently.
    check(
        "inline none clears a group arrow on a path",
        document(f'<g {arrow}><path style="marker-end:none" d="M 10 10 L 60 40"/></g>'),
        0,
    )
    check(
        "important inline none beats a group attribute and a later normal declaration",
        document(f'<g {arrow} style="stroke:red; MARKER-END: none !important; '
                 f'marker-end:url(#arrow)">{diagonal}</g>'),
        0,
    )
    check_message(
        "inline start overrides none and survives an end override",
        document(f'<g marker-start="none" style="marker-start:none; marker-start:url(#arrow)">'
                 f'<g style="marker-end:none">{diagonal}</g></g>'),
        "diagonal segment",
    )
    check_message(
        "marker shorthand clears both ends until a longhand restores one",
        document(f'<g {arrow} style="marker:none">{diagonal}'
                 f'<g style="marker:none; marker-start:url(#arrow)">{diagonal}</g></g>'),
        "diagonal segment",
    )
    check_message(
        "quoted and commented marker declarations do not cancel an arrow",
        document(f'<g {arrow} style="--data: url(data:x;marker-end:none;); '
                 '--note: &quot;;marker-end:none;&quot;; '
                 f'/* ;marker-end:none; */">{diagonal}</g>'),
        "diagonal segment",
    )
    # One arrow lands where the next leaves: a chain the reader follows in order.
    check(
        "head-to-tail chain joint is legal",
        document(
            f'<path d="M 60,60 C 60,0 180,0 180,60" {arrow}/>'
            f'<path d="M 180,60 C 180,0 300,0 300,60" {arrow}/>' + stroked
        ),
        0,
    )
    # Identical local geometry in two translated panels must not collide.
    panel = f'<path d="M 260,84 H 300" {arrow}/>' + stroked
    check(
        "translated panels are compared in canvas space",
        document(f'<g transform="translate(0 0)">{panel}</g><g transform="translate(400 0)">{panel}</g>'),
        0,
    )
    # An arrowed axis along an unstroked quadrant fill is not a border ride.
    check(
        "unstroked fill rect is not a node",
        document(
            '<rect x="100" y="60" width="160" height="64" fill="rgba(191,69,32,0.04)"/>'
            f'<line x1="100" y1="40" x2="100" y2="200" {arrow}/>'
        ),
        0,
    )
    # Compact arc flags (`0120 20` = flags 0 and 1, then 20 20) must parse, so a
    # diagonal after the arc is still found rather than the path being dropped.
    check_message(
        "diagonal after a compact-flag arc is found",
        document(f'<path d="M 20,20 A 8 8 0 0128 28 L 60 60" {arrow}/>'),
        "diagonal segment",
    )
    check_message(
        "unparseable arrowed path fails closed",
        document(f'<path d="M 10 10 L 20" {arrow}/>'),
        "cannot parse",
    )
    # Rule 4: 12px between ports on a normal edge, 8px on a very small box.
    check(
        "ports 10px apart on a 64px edge",
        document(
            f'<path d="M 260,80 H 300" {arrow}/><path d="M 260,90 H 280 Q 288,90 288,98 V 140" {arrow}/>'
            + stroked
        ),
        1,
    )
    check(
        "ports 10px apart on a 40px edge",
        document(
            f'<path d="M 260,72 H 300" {arrow}/><path d="M 260,82 H 280 Q 288,82 288,90 V 140" {arrow}/>'
            '<rect x="100" y="60" width="160" height="40" rx="6" fill="#fff" stroke="#2d3142"/>'
        ),
        0,
    )
    # Rule 3: two sources sharing one trunk stack their strokes.
    check(
        "two connectors stacked on one trunk",
        document(
            f'<path d="M 20,200 H 52 Q 60,200 60,192 V 100" {arrow}/>'
            f'<path d="M 20,240 H 52 Q 60,240 60,232 V 120" {arrow}/>'
        ),
        1,
    )
    # Shared curved run with separate straight runs: only curve sampling sees it.
    check_message(
        "two connectors sharing a curved run",
        document(
            f'<path d="M 10,100 Q 50,100 50,60 H 90" {arrow}/>'
            f'<path d="M 10,110 V 100 Q 50,100 50,60 V 20" {arrow}/>'
        ),
        "runs on top of",
    )
    # Two connectors that only cross at a right angle are not stacked.
    check(
        "perpendicular crossing is not a stacked run",
        document(f'<path d="M 10,50 H 90" {arrow}/><path d="M 50,10 V 90" {arrow}/>'),
        0,
    )
    # Two separate right-angle crossings touch briefly twice; they must not add
    # up to a shared run.
    check(
        "two separate crossings are not a stacked run",
        document(f'<path d="M 10,50 H 90" {arrow}/><path d="M 30,10 V 90 H 70 V 10" {arrow}/>'),
        0,
    )
    # A fork away from any node shares a short stroke from one start point;
    # only head-to-tail joints are exempt, so it is measured from that point.
    check_message(
        "short fork from a shared start with no node",
        document(f'<path d="M 10,50 H 16 V 10" {arrow}/><path d="M 10,50 H 16 V 90" {arrow}/>'),
        "runs on top of",
    )
    # Coordinates under a rotate are not canvas space; skip rather than misjudge.
    check(
        "connector under a non-translate transform is skipped",
        document(f'<g transform="rotate(45)"><line x1="10" y1="10" x2="60" y2="40" {arrow}/></g>'),
        0,
    )

    # Findings name parts by their own label and say how far to move what.
    def labelled(x: int, y: int, w: int, h: int, name: str) -> str:
        return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="#fff" stroke="#2d3142"/>'
                f'<text x="{x + w // 2}" y="{y + h // 2}" text-anchor="middle">{name}</text>')

    check_message(
        "clipped mask names its label, the node, and the move",
        document('<rect x="240" y="80" width="48" height="12" fill="#fff"/>'
                 '<text x="264" y="89" text-anchor="middle">HTTPS</text>' + labelled(100, 60, 160, 64, "API")),
        "the label 'HTTPS' is covered by 'API', drawn later at line 1, by 20x12px"
        " - move the label and its mask right 24px (mask to 264,80)",
    )
    check_message(
        "connector findings name both ends",
        document(labelled(20, 20, 80, 48, "Web &amp; App") + labelled(200, 120, 80, 48, "Orders")
                 + f'<line x1="100" y1="44" x2="200" y2="144" {arrow}/>'),
        "the arrow from 'Web & App' to 'Orders' has a diagonal segment 100,44 -> 200,144"
        " - make it a right-angle elbow: run to 152,44, then to 152,144, then to 200,144",
    )
    check_message(
        "a corner port says where to slide it",
        document(labelled(100, 60, 160, 64, "API") + f'<path d="M 104,60 V 20" {arrow}/>'),
        "only 4px from the top-left corner of 'API' (line 1), where the rounded corner hides"
        " which side it uses - slide the port to 112,60, 12px from the corner",
    )
    check_message(
        "crowded ports give the distance to add",
        document(labelled(100, 60, 160, 64, "API")
                 + f'<path d="M 260,80 H 300" {arrow}/><path d="M 260,90 H 280 Q 288,90 288,98 V 140" {arrow}/>'),
        "both leave the right edge of 'API' (line 1) only 10px apart - space the 2 ports on that"
        " edge at y=81, 103 (evenly, rule 4), keeping their order",
    )
    # Two ports near the bottom corner: the spacing must not push one into the corner.
    check_message(
        "crowded ports near a corner are spread clear of it",
        document(labelled(100, 60, 160, 64, "API")
                 + f'<path d="M 260,112 H 300" {arrow}/><path d="M 260,116 H 280 Q 288,116 288,124 V 160" {arrow}/>'),
        "space the 2 ports on that edge at y=81, 103",
    )
    # A self-loop leaves and re-enters one edge: both of its ports count toward the spacing.
    check_message(
        "a self-loop's two ports are both spaced",
        document(labelled(100, 60, 160, 64, "API")
                 + f'<path d="M 260,80 H 300 V 100 H 260" {arrow}/><path d="M 260,90 H 280 Q 288,90 288,98 V 160" {arrow}/>'),
        "space the 3 ports on that edge at y=76, 92, 108",
    )
    # Applying a suggested repair must clear the finding, not trade it for another.
    five = labelled(100, 60, 160, 64, "API") + "".join(
        f'<path d="M 260,{y} H 300" {arrow}/>' for y in (68, 76, 92, 100, 116))
    check_message(
        "an edge too short for its ports says how long it must be",
        document(five),
        "grow 'API' to a height of 72px, then space the 5 ports on that edge at y=72, 84, 96, 108, 120",
    )
    check("the grown edge with the suggested ports is clean", document(
        labelled(100, 60, 160, 72, "API") + "".join(
            f'<path d="M 260,{y} H 300" {arrow}/>' for y in (72, 84, 96, 108, 120))), 0)
    diagonal = labelled(20, 20, 80, 48, "Web") + labelled(200, 120, 80, 48, "Orders")
    check_message(
        "a diagonal into a side edge gets a Z-shaped elbow",
        document(diagonal + f'<line x1="100" y1="44" x2="200" y2="144" {arrow}/>'),
        "make it a right-angle elbow: run to 152,44, then to 152,144, then to 200,144",
    )
    check("the suggested elbow is clean", document(diagonal + f'<path d="M 100,44 H 152 V 144 H 200" {arrow}/>'), 0)
    top_entry = labelled(20, 20, 80, 48, "Web") + labelled(200, 120, 80, 48, "Orders")
    check_message(
        "a diagonal into a top edge turns down into it",
        document(top_entry + f'<line x1="100" y1="44" x2="240" y2="120" {arrow}/>'),
        "run to 240,44, then to 240,120",
    )
    check("the suggested L-route is clean", document(top_entry + f'<path d="M 100,44 H 240 V 120" {arrow}/>'), 0)
    # The suggested elbow must not run through a box the diagonal itself misses.
    detour = (labelled(20, 20, 80, 48, "Web") + labelled(300, 300, 80, 48, "DB")
              + labelled(160, 80, 80, 40, "Cache"))
    check_message(
        "an elbow that would cross a third box bends elsewhere",
        document(detour + f'<line x1="100" y1="44" x2="300" y2="324" {arrow}/>'),
        "make it a right-angle elbow: run to 124,44, then to 124,324, then to 300,324",
    )
    check("the elbow around the third box is clean",
          document(detour + f'<path d="M 100,44 H 124 V 324 H 300" {arrow}/>'), 0)
    boxed_in = (labelled(20, 20, 80, 48, "Web") + labelled(300, 300, 80, 48, "DB")
                + labelled(104, 80, 192, 200, "Wall"))
    # This diagonal also runs through Wall, so the crossing is reported too; the elbow names it.
    with tempfile.TemporaryDirectory() as scratch:
        candidate = Path(scratch) / "candidate.html"
        candidate.write_text(document(boxed_in + f'<line x1="100" y1="44" x2="300" y2="324" {arrow}/>'),
                             encoding="utf-8")
        found = module.check(candidate)
    if not any("(this still passes 'Wall'; route around it)" in f for f in found):
        failures.append(f"an elbow with no clear bend should name the box in its way: {found}")
    else:
        print("OK: an elbow with no clear bend names the box in its way")
    # A zone around both ends is not an obstacle for the suggested elbow.
    zoned_ends = (labelled(0, 0, 400, 360, "ZONE") + labelled(20, 20, 80, 48, "Web")
                  + labelled(300, 300, 80, 48, "DB"))
    check_message(
        "a zone holding the arrow is not in the elbow's way",
        document(zoned_ends + f'<line x1="100" y1="44" x2="300" y2="324" {arrow}/>'),
        "make it a right-angle elbow: run to 200,44, then to 200,324, then to 300,324",
    )
    # A fallback bend may not run inside the target before reaching its port.
    near_target = (labelled(20, 20, 80, 48, "Web") + labelled(116, 300, 80, 48, "DB")
                   + labelled(48, 100, 64, 40, "Cache"))
    with tempfile.TemporaryDirectory() as scratch:
        candidate = Path(scratch) / "candidate.html"
        candidate.write_text(document(near_target + f'<line x1="100" y1="44" x2="116" y2="324" {arrow}/>'),
                             encoding="utf-8")
        found = [f for f in module.check(candidate) if "elbow" in f]
    if not found or "then to 124," in found[0] and "still passes" not in found[0]:
        failures.append(f"an elbow must not bend inside its target unflagged: {found}")
    else:
        print("OK: an elbow never bends inside its target unflagged")
    # Only the arrow's own ends are exempt: a box that merely sits near an end is still crossed.
    check_message(
        "a box near an arrow's end is still checked for crossings",
        document(labelled(20, 60, 80, 48, "Web") + labelled(160, 60, 80, 48, "API")
                 + labelled(260, 60, 80, 48, "DB") + f'<path d="M 100,84 H 252" {arrow}/>'),
        "runs through 'API'",
    )

    # An arrow stopping just short of a box inside a zone points at the box, not the zone.
    check_message(
        "an arrow end inside a zone names the box it points at",
        document(labelled(0, 0, 400, 200, "INGEST") + labelled(20, 20, 80, 48, "Web")
                 + labelled(188, 64, 80, 48, "NiFi") + f'<line x1="100" y1="44" x2="187" y2="88" {arrow}/>'),
        "the arrow from 'Web' to 'NiFi' has a diagonal segment",
    )

    # Each top-level SVG is its own figure: boxes in different figures never collide.
    two_figures = (f"<!DOCTYPE html><html><body>{SVG_HEAD}" + labelled(100, 60, 160, 64, "A") + "</svg>"
                   + SVG_HEAD + labelled(120, 60, 160, 64, "B") + "</svg></body></html>")
    check("boxes in two separate SVGs", two_figures, 0)

    # Targets are the values to type into the file, inside any translate.
    check_message(
        "overlap target is local to its translate",
        document('<g transform="translate(400 0)">' + labelled(100, 60, 160, 64, "API")
                 + labelled(248, 60, 160, 64, "Cache") + "</g>"),
        "move 'Cache' right 36px (to x=284)",
    )
    check_message(
        "crossing detour is local to the arrow's translate",
        document('<g transform="translate(0 100)">' + labelled(20, 60, 80, 48, "Web") + labelled(160, 60, 80, 48, "API")
                 + labelled(300, 60, 80, 48, "DB") + f'<path d="M 100,84 H 300" {arrow}/></g>'),
        "from x=163 to x=237 at y=84, so it reads as attached to 'API' - route it above it at y=48",
    )

    # Two nodes that partly overlap: move the later one the shortest way out.
    check_message(
        "overlapping nodes",
        document(labelled(100, 60, 160, 64, "API") + labelled(248, 60, 160, 64, "Cache")),
        "'API' (line 1) and 'Cache' overlap by 12x64px - move 'Cache' right 36px (to x=284),"
        " which leaves a 24px gap",
    )
    check(
        "nodes side by side with a gap",
        document(labelled(100, 60, 160, 64, "API") + labelled(284, 60, 160, 64, "Cache")),
        0,
    )
    check(
        "nodes touching edge to edge",
        document(labelled(100, 60, 160, 64, "API") + labelled(260, 60, 160, 64, "Cache")),
        0,
    )
    check(
        "a node nested in a zone",
        document(labelled(40, 40, 320, 200, "CORE") + labelled(100, 60, 160, 64, "API")),
        0,
    )
    check_message(
        "a node poking out of its zone",
        document(labelled(40, 40, 320, 200, "CORE") + labelled(100, 200, 160, 64, "Postgres")),
        "'Postgres' sticks 24px out of the bottom edge of 'CORE' (line 1), so it is unclear which"
        " group it belongs to - move 'Postgres' up 40px, or grow 'CORE' 40px at its bottom edge",
    )

    # Rule 5: a connector must not run through a box it does not attach to.
    three = labelled(20, 60, 80, 48, "Web") + labelled(160, 60, 80, 48, "API") + labelled(300, 60, 80, 48, "DB")
    check_message(
        "connector through a node it skips",
        document(three + f'<path d="M 100,84 H 300" {arrow}/>'),
        "the arrow from 'Web' to 'DB' runs through 'API' (line 1) from x=163 to x=237 at y=84,"
        " so it reads as attached to 'API' - route it above it at y=48, or move 'API' out of its way",
    )
    # A huge straight arrow is clipped to each box before sampling, so it stays cheap.
    import time
    began = time.monotonic()
    check(
        "a two-billion-unit arrow through a box",
        document(labelled(160, 60, 80, 48, "API") + f'<path d="M -1000000000,84 H 1000000000" {arrow}/>'),
        1,
    )
    if time.monotonic() - began > 5:
        failures.append("a two-billion-unit arrow took more than 5s to check")
    check(
        "connector routed around a node",
        document(three + f'<path d="M 60,60 V 40 H 340 V 60" {arrow}/>'),
        0,
    )
    check(
        "connector ending inside a zone that holds its target",
        document(labelled(140, 20, 260, 140, "CORE") + labelled(20, 60, 80, 48, "Web")
                 + labelled(300, 60, 80, 48, "DB") + f'<path d="M 100,84 H 300" {arrow}/>'),
        0,
    )

    check_file("shipped architecture example", ARCHITECTURE, 0)
    check_file("shipped swimlane example", SWIMLANE, 0)
    check_file("shipped high-level example", HIGH_LEVEL, 0)
    check_file("shipped queue animation", QUEUE_ANIMATED, 0)
    # Medallion's promotion arcs meet head to tail at each tier; that joint stays legal.
    check_file("shipped medallion chain joints", MEDALLION, 0)
    check_file("shipped db-schema example", DB_SCHEMA, 0)
    check_file("shipped zoned example", ZONED, 0)
    check_file("shipped sequence-oauth example", SEQUENCE_OAUTH, 0)

    # Text labels: a `>` inside a quoted attribute is part of the tag, not the label.
    label_cases = (
        ("double-quoted outer attribute",
         '<text data-note="a > b" x="176" y="261" font-size="8">HTTPS</text>', "HTTPS"),
        ("single-quoted outer attribute",
         "<text data-note='a > b' x=\"176\" y=\"261\" font-size=\"8\">HTTPS</text>", "HTTPS"),
        ("nested tspan attribute",
         '<text x="176" y="261" font-size="8"><tspan data-note="a > b">HTTPS</tspan></text>',
         "HTTPS"),
        ("literal > in text content",
         '<text x="176" y="261" font-size="8">a > b</text>', "a > b"),
        ("comment holding a quote",
         '<text x="176" y="261" font-size="8">HTTPS<!-- don\'t rename --></text>', "HTTPS"),
    )
    for label, body, expect in label_cases:
        found = module.texts(document(body))
        words = [entry[3] for entry in found]
        if words != [expect]:
            failures.append(f"text label with {label}: expected [{expect!r}], got {words}")
        else:
            print(f"OK: text label with {label}")

    def run(script: Path, *args: str, cwd: Path = ROOT) -> tuple[int, str]:
        result = subprocess.run(
            [sys.executable, str(script), *args],
            cwd=cwd, capture_output=True, text=True, check=False,
        )
        return result.returncode, result.stdout + result.stderr

    clipped = document('<rect x="240" y="80" width="48" height="12" fill="#fff"/>' + node)
    with tempfile.TemporaryDirectory() as scratch:
        candidate = Path(scratch) / "candidate.html"
        candidate.write_text(clipped, encoding="utf-8")
        for args in (("--all",), (str(candidate),)):
            repo, packaged = run(REPO_ENTRY, *args), run(VERIFIER, *args)
            if repo != packaged:
                failures.append(f"repo entry point drifts from packaged checker on {args}: "
                                f"{repo} != {packaged}")
            else:
                print(f"OK: repo entry point matches packaged checker ({args[0]})")
        code, output = run(REPO_ENTRY, str(candidate))
        if code != 1 or "is covered by" not in output:
            failures.append(f"repo entry point did not report the clipped mask: {code} {output}")
        else:
            print("OK: repo entry point reports findings and exits 1")

        # A legacy Windows codepage cannot encode an emoji label the finding
        # quotes (#610). Run as a subprocess: in-process output is already UTF-8.
        emoji = Path(scratch) / "emoji.html"
        emoji.write_text(document(
            labelled(20, 60, 80, 48, "\U0001f4f1 A") + labelled(300, 120, 80, 48, "B")
            + f'<path d="M 100,84 L 300,140" {arrow}/>'), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(VERIFIER), str(emoji)],
            cwd=ROOT, capture_output=True, check=False,
            env={**os.environ, "PYTHONIOENCODING": "cp932", "PYTHONUTF8": "0"},
        )
        output = (result.stdout + result.stderr).decode("cp932", errors="replace")
        if (result.returncode != 1 or "Traceback" in output
                or "\\U0001f4f1 A" not in output or "1 finding(s)" not in output):
            failures.append(f"cp932 console did not get every finding: {result.returncode} {output}")
        else:
            print("OK: cp932 console prints an emoji finding as an escape")

        # An installed skill has only its own directory; --all must read its assets.
        skill = Path(scratch) / "skill"
        (skill / "scripts").mkdir(parents=True)
        (skill / "assets").mkdir()
        shutil.copy(VERIFIER, skill / "scripts/verify_geometry.py")
        (skill / "assets/example-bad.html").write_text(clipped, encoding="utf-8")
        code, output = run(Path("scripts/verify_geometry.py"), "--all", cwd=skill)
        if code != 1 or "1 file(s) checked, 1 finding(s)" not in output:
            failures.append(f"installed copy did not check its own assets: {code} {output}")
        else:
            print("OK: installed copy checks its own assets")

    if failures:
        print("\nFAILURES:")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("All label geometry tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
