#!/usr/bin/env python3
"""Check committed diagram files with the packaged checkers; the runner behind action.yml.

    python3 scripts/check-diagrams.py 'docs/diagrams/**/*.html' [more patterns...]

Each pattern is a glob relative to the current folder (`**` reaches into
subfolders) or a plain path. Every matched file gets self_check.py and
verify_geometry.py, the same checks the skill runs on its own output. The
exit status is 1 when any file has a problem or a pattern matches nothing, so
a renamed folder cannot turn the check into a silent pass.

Under GitHub Actions each problem also becomes an error annotation on the
file (and line, when the checker knows it), and a table goes to the job
summary.
"""

from __future__ import annotations

import glob
import importlib.util
import os
import re
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "skills/diagram-design/scripts"


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def expand(patterns: list[str]) -> tuple[list[Path], list[str]]:
    """Matched files in pattern order without repeats, and the patterns that matched nothing."""
    files: dict[Path, None] = {}
    empty = []
    for pattern in patterns:
        matches = sorted(Path(m) for m in glob.glob(pattern, recursive=True) if Path(m).is_file())
        if not matches:
            empty.append(pattern)
        files.update(dict.fromkeys(matches))
    return list(files), empty


def flat(text: str) -> str:
    """One inert log line from a file name or label.

    A line break could start a `::` workflow command, and the runner's legacy
    `##[command]` syntax works anywhere in a line, so both are neutralized.
    """
    return re.sub(r"[\r\n]+", " ", text).replace("##[", "## [")


def escape(text: str, *, prop: bool = False) -> str:
    """GitHub workflow-command escaping, so a label cannot end or forge the annotation."""
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A").replace("##[", "## [")
    return text.replace(":", "%3A").replace(",", "%2C") if prop else text


def cell(text: str) -> str:
    """Text safe inside a Markdown table cell."""
    return flat(text).replace("|", "\\|").replace("`", "'")


def main(argv: list[str]) -> int:
    patterns = argv
    if not patterns:
        print("usage: check-diagrams.py PATTERN [PATTERN...]", file=sys.stderr)
        return 2
    self_check, geometry = load("self_check"), load("verify_geometry")
    files, empty = expand(patterns)
    annotate = os.environ.get("GITHUB_ACTIONS") == "true"
    rows = []
    for pattern in empty:
        print(f"no files match {flat(repr(pattern))}")
        if annotate:
            print(f"::error title=diagram-design::{escape(f'no files match {pattern!r}')}")
    for path in files:
        try:
            problems = self_check.verify(path) + geometry.check(path)
        except (OSError, UnicodeError) as exc:
            problems = [f"cannot read: {exc}"]
        rows.append((path, len(problems)))
        print(f"{'FAIL' if problems else 'OK'} {flat(str(path))}")
        # verify_geometry prefixes "<file name>:<line>: "; the name may hold spaces.
        line_prefix = re.compile(re.escape(path.name) + r":(\d+): ")
        for problem in problems:
            print(f"  - {flat(problem)}")
            if annotate:
                line = line_prefix.match(problem)
                where = f"file={escape(path.as_posix(), prop=True)}"
                if line:
                    where += f",line={line.group(1)}"
                    problem = problem[line.end():]
                print(f"::error {where},title=diagram-design::{escape(problem)}")
    failed = sum(1 for _, count in rows if count)
    print(f"Summary: {len(files)} file(s) checked, {failed} with problems, {len(empty)} pattern(s) matched nothing.")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8", errors="backslashreplace") as out:
            out.write("### Diagram checks\n\n| File | Problems |\n|---|---|\n")
            out.writelines(f"| `{cell(path.as_posix())}` | {count} |\n" for path, count in rows)
            out.writelines(f"| `{cell(pattern)}` | matched no files |\n" for pattern in empty)
    return 1 if failed or empty else 0


def _configure_stdio_utf8() -> None:
    """Emit UTF-8 on CLI stdout/stderr even when Windows selects a legacy codepage.

    Uses ``backslashreplace`` so surrogateescape filenames under Linux ``LC_ALL=C``
    still print cleanly instead of raising ``UnicodeEncodeError``.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="backslashreplace")


if __name__ == "__main__":
    _configure_stdio_utf8()
    sys.exit(main(sys.argv[1:]))
