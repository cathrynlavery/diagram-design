#!/usr/bin/env python3
"""Regression tests for Devicon viewBox preservation."""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from build_icons_module import load_build_module  # noqa: E402


def main() -> int:
    build_icons = load_build_module()
    svg = '<svg viewBox="0 0 32 32"><path fill="#123456" d="M0 0h32v32H0z"/></svg>'
    normalized = build_icons.normalize_devicon(svg)
    if 'viewBox="0 0 32 32"' not in normalized:
        raise AssertionError(f"source viewBox was not preserved: {normalized}")
    if 'fill="#123456"' in normalized:
        raise AssertionError("source fill escaped currentColor normalization")
    if ET.fromstring(normalized).find("path").get("fill") != "currentColor":
        raise AssertionError("the path itself must use currentColor")

    unscaled = (
        '<svg><title>Vendor</title><style>.brand { fill: red }</style>'
        '<path class="brand" stroke="#abc" d="M0 0h128"/></svg>'
    )
    root = ET.fromstring(build_icons.normalize_devicon(unscaled))
    if root.get("viewBox") != "0 0 128 128":
        raise AssertionError("missing viewBox must default to the Devicon canvas")
    if [child.tag for child in root] != ["path"]:
        raise AssertionError("vendor title and stylesheet must be removed")
    if root[0].attrib != {"fill": "currentColor", "stroke": "currentColor", "d": "M0 0h128"}:
        raise AssertionError(f"unexpected normalized path: {root[0].attrib}")

    try:
        build_icons.normalize_devicon("<html>Not found</html>")
    except ValueError as error:
        if "no <svg>" not in str(error):
            raise
    else:
        raise AssertionError("a non-SVG response must not produce an icon")
    print("PASS: Devicon canvas, paint normalization and missing SVG")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
