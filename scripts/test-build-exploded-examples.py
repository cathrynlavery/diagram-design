#!/usr/bin/env python3
"""Unit tests for the exploded builder's error and boundary branches.

``test-verify-exploded.py`` drives the checker with builder output and swaps
``explode`` out to force a shut gap, so it never reaches the builder's own
guards. This file pins them: a leader crossing a part on its own level, two
labels colliding on one level, the gap raised past its floor for crowded
labels and for a leader across a lower part, how ``levels_of`` groups parts,
and both ``main()`` paths (write and ``--check``) against a temporary asset
directory. Checked-in examples are hashed before and after to prove the run
never touches them.

Usage: python3 scripts/test-build-exploded-examples.py
Exit: 0 all pass, 1 a case failed.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import math
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent
BUILDER = ROOT / "scripts/build-exploded-examples.py"
ASSETS = ROOT / "skills/diagram-design/assets"


def load_builder():
    spec = importlib.util.spec_from_file_location("build_exploded_examples_under_test", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclasses resolve annotations through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


B = load_builder()
Part, Rect = B.Part, B.Rect


def part(key: str, x0: float, y0: float, x1: float, y1: float, t: float, level: int | None = None) -> Part:
    return Part(key, key, "", Rect(x0, y0, x1, y1), t, level=level)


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


def bounded(call, limit: int = 2000):
    """Run call, failing instead of hanging if explode keeps raising the gap."""
    real = B.prism
    calls = 0

    def counting(*args):
        nonlocal calls
        calls += 1
        if calls > limit:
            raise AssertionError("explode kept raising the gap instead of failing")
        return real(*args)

    with patched("prism", counting):
        return call()


def floor_gap(parts: list, gap_k: float) -> int:
    """The gap explode starts from, before any raise."""
    top_h = max((p.rect.x1 - p.rect.x0 + p.rect.y1 - p.rect.y0) / 2 for p in parts)
    tmax = max(p.t for p in parts if p.kind != "housing")
    return math.ceil(max(gap_k * top_h, 3 * tmax) / 4) * 4


def anchors(parts: list) -> list:
    P = B.Proj(0, 0)
    return [B.prism(P, p.rect, p.z, p.z + p.t)["anchor"] for p in parts]


def test_levels_of() -> None:
    # Unleveled parts each get their own level; a shared level groups only
    # consecutive parts, and an unleveled part never joins its neighbour.
    parts = [part("a", 0, 0, 1, 1, 1), part("b", 0, 0, 1, 1, 1, level=2), part("c", 0, 0, 1, 1, 1, level=2),
             part("d", 0, 0, 1, 1, 1), part("e", 0, 0, 1, 1, 1), part("f", 0, 0, 1, 1, 1, level=2)]
    got = B.levels_of(parts)
    if got != [0, 1, 1, 2, 3, 4]:
        raise AssertionError(f"levels_of grouped wrongly: {got}")
    print("OK: levels_of groups consecutive shared levels and splits unleveled parts")


def test_leader_crosses_on_one_level() -> None:
    # b sits right of a's anchor on the same level, so a's leader runs
    # through it. Raising the gap cannot separate them, so without the guard
    # explode would loop forever; bounded() turns that into a failure.
    parts = [part("a", 0, 0, 40, 40, 8, level=1), part("b", 80, -60, 120, -20, 8, level=1)]
    expect_value_error(lambda: bounded(lambda: B.explode(parts, 0.5)), "leader of a crosses b on one level", "leader on one level")
    print("OK: explode raises when a leader crosses a part on its own level")


def test_labels_collide_on_one_level() -> None:
    # Side by side on one level: no leader crosses, but the labels land
    # closer than LABEL_PITCH and no gap can pull them apart.
    parts = [part("a", 0, 0, 40, 40, 8, level=1), part("b", 60, 0, 100, 40, 8, level=1)]
    expect_value_error(lambda: bounded(lambda: B.explode(parts, 0.5)), "labels of a and b collide on one level", "labels on one level")
    # The same two parts on separate levels explode cleanly.
    for p in parts:
        p.level = None
    B.explode(parts, 0.5)
    print("OK: explode raises when two labels collide on one level")


def test_gap_raised_for_crowded_labels() -> None:
    # Two thin identical slabs: at the floor gap their labels sit under
    # LABEL_PITCH apart, so explode widens the gap until they clear.
    parts = [part("a", 0, 0, 40, 40, 8), part("b", 0, 0, 40, 40, 8)]
    base = floor_gap(parts, 0.5)
    gap = B.explode(parts, 0.5)
    (_, y0), (_, y1) = anchors(parts)
    if gap <= base or gap % 4:
        raise AssertionError(f"crowded labels: gap {gap} not raised in 4-unit steps above the floor {base}")
    if abs(y1 - y0) < B.LABEL_PITCH or abs(y1 - y0) >= B.LABEL_PITCH + 4:
        raise AssertionError(f"crowded labels: gap {gap} left labels {abs(y1 - y0)} apart, not the first clear step")
    if parts[1].z != parts[0].t + gap:
        raise AssertionError(f"crowded labels: upper part at z={parts[1].z}, expected {parts[0].t + gap}")
    print(f"OK: explode raises the gap from {base} to {gap} until the labels clear")


def test_gap_raised_for_crossing_leader() -> None:
    # A small part under a wide one: at the floor gap the small part's leader
    # runs through the wide part above it, so the gap grows past it.
    parts = [part("a", 0, 0, 20, 20, 4), part("b", 0, 0, 200, 200, 4)]
    base = floor_gap(parts, 0.5)
    P = B.Proj(0, 0)

    def leader_crosses(gap: int) -> bool:
        lo = B.prism(P, parts[0].rect, 0, 4)
        hi = B.prism(P, parts[1].rect, 4 + gap, 8 + gap)
        right = max(lo["rx"], hi["rx"]) + 48
        return B.crosses(lo["anchor"][1], lo["anchor"][0] + 1, right, hi["poly"])

    if not leader_crosses(base):
        raise AssertionError("crossing leader: fixture no longer crosses at the floor gap")
    gap = B.explode(parts, 0.5)
    if gap <= base or leader_crosses(gap) or not leader_crosses(gap - 4):
        raise AssertionError(f"crossing leader: gap {gap} is not the first step that clears (floor {base})")
    print(f"OK: explode raises the gap from {base} to {gap} until no leader crosses a part")


def run_main(*args: str) -> tuple[int, str]:
    out = io.StringIO()
    argv = sys.argv
    sys.argv = ["build-exploded-examples.py", *args]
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

        stale = assets / "example-exploded.html"
        stale.write_text("stale", encoding="utf-8")
        (assets / "example-exploded-phone-animated.html").unlink()
        code, out = run_main("--check")
        listed = sorted(line.strip()[2:] for line in out.splitlines() if line.startswith("  - "))
        want = ["assets/example-exploded-phone-animated.html", "assets/example-exploded.html"]
        if code != 1 or listed != want:
            raise AssertionError(f"--check with one stale and one missing file: exit {code}\n{out}")
        if stale.read_text(encoding="utf-8") != "stale":
            raise AssertionError("--check rewrote a stale file")
    print(f"OK: main writes {total} files to a temp dir and --check flags stale and missing ones")


def snapshot() -> dict:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(ASSETS.glob("example-exploded*.html"))}


def main() -> int:
    before = snapshot()
    try:
        test_levels_of()
        test_leader_crosses_on_one_level()
        test_labels_collide_on_one_level()
        test_gap_raised_for_crowded_labels()
        test_gap_raised_for_crossing_leader()
        with tempfile.TemporaryDirectory(prefix="diagram-design-exploded-build-") as raw:
            test_main_write_and_check(Path(raw))
    except AssertionError as error:
        print(f"FAIL: {error}")
        return 1
    if snapshot() != before:
        print("FAIL: checked-in exploded examples changed during the run")
        return 1
    print("All exploded builder branch tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
