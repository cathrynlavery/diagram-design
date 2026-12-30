#!/usr/bin/env python3
"""Regression tests for the PlantUML import verifier."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
REFERENCE = Path("skills/diagram-design/references/import-plantuml.md")
EXAMPLE = Path("skills/diagram-design/assets/example-import-plantuml.html")
COMMAND = Path("commands/import-plantuml.md")
EXTRACTOR = Path("skills/diagram-design/scripts/plantuml_extract.py")
FIXTURE = Path("scripts/fixtures/sample-sequence.puml")
VERIFIER = Path("scripts/verify-plantuml-import.py")


def run_verifier(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(root / VERIFIER)],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def replace_in(path: Path, old: str, new: str, missing: str | None = None) -> None:
    text = path.read_text(encoding="utf-8")
    if missing is not None and old not in text:
        raise AssertionError(missing)
    path.write_text(text.replace(old, new), encoding="utf-8")


# Each case breaks one thing in its own copy of the repository. None means the
# pristine copy, which must pass. The verifier takes most of this test's time,
# and the cases do not share files, so they run at the same time.
CASES = (
    ("pristine tree", None, None),
    ("stale slash command", "slash command", lambda root: replace_in(
        root / REFERENCE, "/diagram-design:import-plantuml", "/diagram-design:import",
        "test fixture lacks the valid slash name")),
    ("command unlinked from its reference", "unlinked", lambda root: replace_in(
        root / COMMAND, "references/import-plantuml.md", "references/import.md")),
    ("wrong kinds message", "sequence, class", lambda root: replace_in(
        root / EXTRACTOR, 'SUPPORTED_KINDS = "sequence, class"', 'SUPPORTED_KINDS = "sequence"')),
    ("off-preset worked example", "doc-inline viewBox", lambda root: replace_in(
        root / EXAMPLE, 'viewBox="0 0 960 600"', 'viewBox="0 0 1000 600"',
        "worked-example fixture lacks the doc-inline viewBox")),
    ("worked example without its local scroller", "local horizontal scroller",
     lambda root: replace_in(root / EXAMPLE, '<div class="diagram-container">', "")),
    ("missing sequence fixture", "missing", lambda root: (root / FIXTURE).unlink()),
)


def run_case(tmp_dir: str, number: int, case) -> str | None:
    """Return a failure message, or None when the verifier behaved."""
    label, diagnostic, mutate = case
    clone = Path(tmp_dir) / f"repo-{number}"
    shutil.copytree(
        ROOT,
        clone,
        ignore=shutil.ignore_patterns(".git", "__pycache__", ".venv", "node_modules"),
    )
    if mutate is not None:
        mutate(clone)
    result = run_verifier(clone)
    if mutate is None:
        if result.returncode != 0:
            return f"{label} failed verification:\n{result.stdout}\n{result.stderr}"
        return None
    if result.returncode == 0:
        return f"{label} unexpectedly passed verification"
    if diagnostic not in result.stderr:
        return f"{label} lacked a focused diagnostic:\n{result.stderr}"
    return None


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="diagram-design-plantuml-test-") as tmp_dir:
        with ThreadPoolExecutor(max_workers=len(CASES)) as pool:
            failures = list(pool.map(lambda item: run_case(tmp_dir, *item), enumerate(CASES)))
    failures = [failure for failure in failures if failure is not None]
    if failures:
        raise AssertionError("\n".join(failures))

    print(
        "OK: PlantUML verifier rejects stale command names, unlinked commands, "
        "wrong kinds messages, off-preset examples, mobile overflow, and missing fixtures"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
