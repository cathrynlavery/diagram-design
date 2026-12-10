#!/usr/bin/env python3
"""Unit tests for the axonometric plan builder's error and boundary branches.

``test-verify-axonometric-plan.py`` drives the checker with builder output;
it never reaches the builder's own guards. This file pins them: the depth
cycle in ``depth_sort``, a phase that would have to paint on both sides of a
static box, a phase painting in two runs, phases numbered front to back, and
both ``main()`` paths (write and ``--check``) against a temporary asset
directory. Checked-in assets are hashed before and after to prove the run
never touches them.

Usage: python3 scripts/test-build-axonometric-plan-examples.py
Exit: 0 all pass, 1 a case failed.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent
BUILDER = ROOT / "scripts/build-axonometric-plan-examples.py"
ASSETS = ROOT / "skills/diagram-design/assets"


def load_builder():
    spec = importlib.util.spec_from_file_location("build_axonometric_plan_under_test", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclasses resolve annotations through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


B = load_builder()
Box, Rect, Plan, P = B.Box, B.Rect, B.Plan, B.Proj(0, 0)


def expect_value_error(call, needle: str, label: str) -> None:
    try:
        call()
    except ValueError as error:
        if needle not in str(error):
            raise AssertionError(f"{label}: wrong message {str(error)!r}") from None
        return
    raise AssertionError(f"{label}: no ValueError raised")


@contextlib.contextmanager
def patched(name: str, value):
    original = getattr(B, name)
    setattr(B, name, value)
    try:
        yield
    finally:
        setattr(B, name, original)


def row(*steps: int) -> list:
    """Tall boxes in a row along x, each one behind the next, all overlapping on screen."""
    return [Box(Rect(10 * i, 0, 10 * i + 10, 30), 40, step=s) for i, s in enumerate(steps)]


def phased_plan(boxes: list, phases: dict) -> Plan:
    return Plan(slug="t", title="t", desc="t", plate=Rect(0, 0, 60, 40, 0), plate_t=6,
                boxes=boxes, phases=phases, steps=len(phases))


def test_depth_sort_cycle() -> None:
    # Footprints on one floor cannot form a depth cycle, so the guard is
    # reached by swapping in a cyclic "behind": 0 -> 1 -> 2 -> 0.
    boxes = row(0, 0, 0)
    pos = {id(b.rect): i for i, b in enumerate(boxes)}
    cyclic = lambda a, b: (pos[id(a)] + 1) % 3 == pos[id(b)]
    order = B.depth_sort(P, boxes, 0)
    if [boxes.index(b) for b in order] != [0, 1, 2]:
        raise AssertionError(f"acyclic row sorted out of order: {order}")
    with patched("behind", cyclic):
        expect_value_error(lambda: B.depth_sort(P, boxes, 0), "depth cycle", "depth_sort cycle")
    print("OK: depth_sort orders a row and raises on a depth cycle")


def test_phase_sandwich() -> None:
    # Phase 1 sits both behind and in front of a static box: no contiguous
    # order exists. The same row with the static box in phase 1 sorts fine.
    expect_value_error(lambda: B.depth_sort_phased(P, row(1, 0, 1), 0),
                       "paint on both sides", "phase sandwich")
    order = B.depth_sort_phased(P, row(1, 1, 1), 0)
    if len(order) != 3:
        raise AssertionError(f"one-phase row lost boxes: {order}")
    print("OK: depth_sort_phased rejects a phase split by a static box")


def test_phase_in_two_runs() -> None:
    # depth_sort_phased keeps phases contiguous, so build_phased's guard is
    # reached by feeding it an order that splits phase 1 around phase 2.
    boxes = row(1, 2, 1)
    plan = phased_plan(boxes, {1: "one", 2: "two"})
    with patched("depth_sort_phased", lambda _P, bs, _z: list(bs)):
        expect_value_error(lambda: B.build_svg(plan, "light", True, "t"),
                           "phase 1 paints in two runs", "phase in two runs")
    print("OK: build_phased raises when a phase paints in two runs")


def test_phase_order() -> None:
    # Phase 2 stands behind phase 1, so it paints first: out of narrative order.
    plan = phased_plan(row(2, 1), {1: "one", 2: "two"})
    expect_value_error(lambda: B.build_svg(plan, "light", True, "t"),
                       "phase 1 paints after phase 2", "phase order")
    # Numbered back to front, the same plan builds with one group per phase.
    plan = phased_plan(row(1, 2), {1: "one", 2: "two"})
    body, _ = B.build_svg(plan, "light", True, "t")
    for step in (1, 2):
        if body.count(f'data-step="{step}"') != 1:
            raise AssertionError(f"phase {step}: expected one motion group\n{body}")
    print("OK: build_phased raises when phases are numbered front to back")


def run_main(*args: str) -> tuple[int, str]:
    out = io.StringIO()
    argv = sys.argv
    sys.argv = ["build-axonometric-plan-examples.py", *args]
    try:
        with contextlib.redirect_stdout(out):
            code = B.main()
    finally:
        sys.argv = argv
    return code, out.getvalue()


def test_main_write_and_check(tmp: Path) -> None:
    assets = tmp / "assets"
    assets.mkdir()
    with patched("ROOT", tmp), patched("ASSETS", assets):
        code, out = run_main("--check")
        total = len(B.render_all())
        if code != 1 or out.count("  - assets/") != total:
            raise AssertionError(f"--check on an empty dir: exit {code}\n{out}")
        if any(assets.iterdir()):
            raise AssertionError("--check wrote files")

        code, out = run_main()
        if code != 0 or out.count("wrote assets/") != total:
            raise AssertionError(f"write: exit {code}\n{out}")
        code, out = run_main()
        if code != 0 or out:
            raise AssertionError(f"rewrite of fresh files was not a no-op: exit {code}\n{out!r}")
        code, out = run_main("--check")
        if code != 0 or f"{total} files up to date" not in out:
            raise AssertionError(f"--check on fresh files: exit {code}\n{out}")

        stale = assets / "example-axonometric-plan.html"
        stale.write_text("stale", encoding="utf-8")
        (assets / "example-axonometric-plan-dark.html").unlink()
        code, out = run_main("--check")
        listed = sorted(line.strip()[2:] for line in out.splitlines() if line.startswith("  - "))
        want = ["assets/example-axonometric-plan-dark.html", "assets/example-axonometric-plan.html"]
        if code != 1 or listed != want:
            raise AssertionError(f"--check with one stale and one missing file: exit {code}\n{out}")
        if stale.read_text(encoding="utf-8") != "stale":
            raise AssertionError("--check rewrote a stale file")
    print(f"OK: main writes {total} files to a temp dir and --check flags stale and missing ones")


def snapshot() -> dict:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(ASSETS.glob("example-axonometric-plan*.html"))}


def main() -> int:
    before = snapshot()
    try:
        test_depth_sort_cycle()
        test_phase_sandwich()
        test_phase_in_two_runs()
        test_phase_order()
        with tempfile.TemporaryDirectory(prefix="diagram-design-axo-plan-build-") as raw:
            test_main_write_and_check(Path(raw))
    except AssertionError as error:
        print(f"FAIL: {error}")
        return 1
    if snapshot() != before:
        print("FAIL: checked-in axonometric plan examples changed during the run")
        return 1
    print("All axonometric plan builder branch tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
