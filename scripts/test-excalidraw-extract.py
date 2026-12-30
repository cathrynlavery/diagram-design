#!/usr/bin/env python3
"""Unit tests for the Excalidraw extractor's failure and boundary branches.

``verify-excalidraw-import.py`` covers the documented input errors and the
element cap. This file pins the branches it leaves alone: the node and edge
caps (one under passes, one over fails), arrowhead type checks, overflow in
edge geometry and canvas arithmetic, and an unreadable source path. Each case
asserts the exit-2 contract and the specific diagnostic.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent
EXTRACT = ROOT / "skills/diagram-design/scripts/excalidraw_extract.py"


def load_extractor():
    spec = importlib.util.spec_from_file_location("excalidraw_extract_under_test", EXTRACT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclasses resolve annotations through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


EXTRACTOR = load_extractor()


def write_scene(tmp: Path, name: str, elements: list[dict]) -> Path:
    path = tmp / f"{name}.excalidraw"
    path.write_text(
        json.dumps(
            {
                "type": "excalidraw",
                "version": 2,
                "source": name,
                "elements": elements,
                "appState": {},
                "files": {},
            }
        ),
        encoding="utf-8",
    )
    return path


def run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(EXTRACT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def expect_ok(path: Path, *extra: str) -> str:
    result = run([str(path), *extra])
    if result.returncode != 0:
        raise AssertionError(
            f"{path.name} {list(extra)}: expected exit 0, got {result.returncode}: "
            f"{result.stderr.strip()!r}"
        )
    return result.stdout


def expect_fail(path: Path, message: str) -> None:
    # Both output modes compute bounds, so a branch must fire for each.
    for extra in ([], ["--json"]):
        result = run([str(path), *extra])
        if result.returncode != 2 or message not in result.stderr:
            raise AssertionError(
                f"{path.name} {extra}: expected exit 2 with {message!r}, got "
                f"{result.returncode}: {result.stderr.strip()!r}"
            )


def rect(index: int) -> dict:
    return {
        "id": f"n{index}",
        "type": "rectangle",
        "x": index * 10,
        "y": 0,
        "width": 8,
        "height": 8,
    }


def arrow(element_id: str, **fields) -> dict:
    element = {
        "id": element_id,
        "type": "arrow",
        "x": 0,
        "y": 0,
        "width": 10,
        "height": 0,
        "points": [[0, 0], [10, 0]],
    }
    element.update(fields)
    return element


def test_happy_path(tmp: Path) -> None:
    path = write_scene(
        tmp,
        "happy",
        [
            {"id": "a", "type": "rectangle", "x": 0, "y": 0, "width": 100, "height": 50},
            {"id": "a-label", "type": "text", "containerId": "a", "text": "Start"},
            {"id": "b", "type": "ellipse", "x": 200, "y": 0, "width": 100, "height": 50},
            {"id": "b-label", "type": "text", "containerId": "b", "text": "End"},
            arrow(
                "ab",
                x=100,
                y=25,
                width=100,
                points=[[0, 0], [100, 0]],
                startBinding={"elementId": "a"},
                endBinding={"elementId": "b"},
            ),
            {"id": "sel", "type": "selection"},
        ],
    )
    digest = expect_ok(path)
    if "(2n/1e)" not in digest or "source canvas: 300×50 px" not in digest:
        raise AssertionError(f"digest summary is wrong:\n{digest}")

    scene = json.loads(expect_ok(path, "--json"))["scene"]
    nodes = {node["id"]: node for node in scene["nodes"]}
    if set(nodes) != {"a", "b"}:
        raise AssertionError(f"editor-only selection leaked into nodes: {sorted(nodes)}")
    if nodes["a"]["label"] != "Start" or nodes["b"]["shape"] != "ellipse":
        raise AssertionError(f"node fields are wrong: {nodes}")
    (edge,) = scene["edges"]
    if (edge["source"], edge["target"]) != ("a", "b") or edge["undirected"]:
        raise AssertionError(f"edge direction is wrong: {edge}")
    if scene["bounds"] != {"x0": 0.0, "y0": 0.0, "x1": 300.0, "y1": 50.0}:
        raise AssertionError(f"bounds are wrong: {scene['bounds']}")
    print("OK: a bound two-node scene parses in digest and JSON modes")


def test_node_limit(tmp: Path) -> None:
    limit = EXTRACTOR.MAX_NODES
    at_cap = write_scene(tmp, "nodes-at-cap", [rect(i) for i in range(limit)])
    expect_ok(at_cap, "--json")
    over_cap = write_scene(tmp, "nodes-over-cap", [rect(i) for i in range(limit + 1)])
    expect_fail(over_cap, f"node limit exceeded (max {limit})")
    print(f"OK: {limit} nodes pass and {limit + 1} fail with the node-limit diagnostic")


def test_edge_limit(tmp: Path) -> None:
    limit = EXTRACTOR.MAX_EDGES
    at_cap = write_scene(tmp, "edges-at-cap", [arrow(f"e{i}") for i in range(limit)])
    expect_ok(at_cap, "--json")
    over_cap = write_scene(
        tmp, "edges-over-cap", [arrow(f"e{i}") for i in range(limit + 1)]
    )
    expect_fail(over_cap, f"edge limit exceeded (max {limit})")
    print(f"OK: {limit} edges pass and {limit + 1} fail with the edge-limit diagnostic")


def test_arrowhead_types(tmp: Path) -> None:
    nulls = write_scene(
        tmp, "arrowheads-null", [arrow("e", startArrowhead=None, endArrowhead=None)]
    )
    edge = json.loads(expect_ok(nulls, "--json"))["scene"]["edges"][0]
    if not edge["undirected"]:
        raise AssertionError(f"null arrowheads should read as undirected: {edge}")

    bad_start = write_scene(tmp, "bad-start-head", [arrow("e", startArrowhead=5)])
    expect_fail(bad_start, "invalid startArrowhead: expected a string or null")
    bad_end = write_scene(tmp, "bad-end-head", [arrow("e", endArrowhead=["arrow"])])
    expect_fail(bad_end, "invalid endArrowhead: expected a string or null")
    print("OK: null arrowheads are accepted and non-string arrowheads fail by name")


def test_edge_geometry_overflow(tmp: Path) -> None:
    cases = {
        # A finite origin plus a finite point offset that sums past float max.
        "point-overflow": (
            arrow("e", x=1e308, width=0, points=[[0, 0], [1e308, 0]]),
            "invalid geometry: bounding box overflow",
        ),
        # Fewer than two points falls back to x+width, which also overflows.
        "fallback-overflow": (
            arrow("e", x=1e308, width=1e308, points=[]),
            "invalid geometry: bounding box overflow",
        ),
        # Each endpoint is finite, but the rotation centre is not.
        "rotated-overflow": (
            arrow("e", angle=0.5, width=0, points=[[-1e308, 0], [1e308, 0]]),
            "invalid geometry: bounding box overflow",
        ),
        # Unrotated, the box itself is finite; only its width overflows.
        "canvas-overflow": (
            arrow("e", width=0, points=[[-1e308, 0], [1e308, 0]]),
            "invalid geometry: canvas arithmetic overflow",
        ),
    }
    for name, (element, message) in cases.items():
        expect_fail(write_scene(tmp, name, [element]), message)
    print("OK: edge point, fallback, rotation, and canvas overflow exit 2 by name")


def edge_bounds_exit(element: dict) -> tuple[object, str]:
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr):
        try:
            box = EXTRACTOR._edge_bounds(element)
        except SystemExit as exit_:
            return exit_.code, stderr.getvalue()
    raise AssertionError(f"_edge_bounds({element}) returned {box} instead of exiting")


def test_edge_bounds_unit() -> None:
    # Without the CLI, scene_bounds cannot catch what _edge_bounds lets through,
    # so this pins the guard inside _edge_bounds itself.
    overflowing = (
        {"x": 1e308, "y": 0, "points": [[0, 0], [1e308, 0]]},
        {"x": 1e308, "y": 0, "width": 1e308, "points": []},
        {"x": 0, "y": 0, "angle": 0.5, "points": [[-1e308, 0], [1e308, 0]]},
    )
    for element in overflowing:
        code, message = edge_bounds_exit(element)
        if code != 2 or "invalid geometry: bounding box overflow" not in message:
            raise AssertionError(f"_edge_bounds({element}): exit {code}, {message!r}")

    box = EXTRACTOR._edge_bounds({"x": 5, "y": 7, "points": [[0, 0], [10, -4]]})
    if box != (5.0, 3.0, 15.0, 7.0):
        raise AssertionError(f"finite edge box is wrong: {box}")
    for degenerate in (
        {"x": 5, "y": 5, "points": [[0, 0], [0, 0]]},
        {"x": 5, "y": 5, "points": [[0, 0]]},
        {"x": 5, "y": 5},
    ):
        box = EXTRACTOR._edge_bounds(degenerate)
        if box is not None:
            raise AssertionError(f"zero-extent edge {degenerate} returned {box}")
    print("OK: _edge_bounds rejects overflow itself and skips zero-extent edges")


def test_unreadable_source(tmp: Path) -> None:
    # main() screens out non-files first, so call the loader directly with a
    # path whose open() raises OSError on every platform.
    directory = tmp / "folder.excalidraw"
    directory.mkdir()
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr):
        try:
            EXTRACTOR.load_scene_data(directory)
        except SystemExit as exit_:
            code = exit_.code
        else:
            raise AssertionError("reading a directory unexpectedly succeeded")
    message = stderr.getvalue()
    if code != 2 or not message.startswith(f"excalidraw_extract: {directory}: "):
        raise AssertionError(f"unreadable source: exit {code}, stderr {message!r}")
    print("OK: an unreadable source path exits 2 with the OS error")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="diagram-design-excalidraw-extract-") as raw:
        tmp = Path(raw)
        test_happy_path(tmp)
        test_node_limit(tmp)
        test_edge_limit(tmp)
        test_arrowhead_types(tmp)
        test_edge_geometry_overflow(tmp)
        test_edge_bounds_unit()
        test_unreadable_source(tmp)
    print("All Excalidraw extractor branch tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
