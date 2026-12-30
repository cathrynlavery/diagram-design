#!/usr/bin/env python3
"""Tests for the reusable GitHub Action (action.yml) and its runner, check-diagrams.py."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNNER = ROOT / "scripts/check-diagrams.py"
ACTION = ROOT / "action.yml"
EXAMPLE = ROOT / "skills/diagram-design/assets/example-architecture.html"

BROKEN = """<!DOCTYPE html><html><body>
<svg viewBox="0 0 400 200" role="img" aria-labelledby="t-title t-desc" xmlns="http://www.w3.org/2000/svg">
<title id="t-title">T</title><desc id="t-desc">T.</desc>
<rect x="20" y="20" width="80" height="48" fill="#fff" stroke="#2d3142"/><text x="60" y="44">Web</text>
<rect x="200" y="120" width="80" height="48" fill="#fff" stroke="#2d3142"/><text x="240" y="144">Orders</text>
<line x1="100" y1="44" x2="200" y2="144" stroke="#4f5d75" marker-end="url(#a)"/>
</svg></body></html>
"""


def run(
    cwd: Path,
    *patterns: str,
    github: bool = False,
    extra_env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    """Run the runner in cwd; return (exit code, stdout, job summary)."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GITHUB_")}
    summary = cwd / "summary.md"
    if github:
        env.update(GITHUB_ACTIONS="true", GITHUB_STEP_SUMMARY=str(summary))
    if extra_env:
        env.update(extra_env)
    result = subprocess.run([sys.executable, str(RUNNER), *patterns], cwd=cwd, env=env,
                            capture_output=True, text=True, encoding="utf-8", errors="replace",
                            check=False)
    text = summary.read_text(encoding="utf-8") if summary.exists() else ""
    if summary.exists():
        summary.unlink()
    return result.returncode, result.stdout + result.stderr, text


def main() -> int:
    failures: list[str] = []

    def expect(label: str, ok: bool, detail: object = "") -> None:
        if ok:
            print(f"OK: {label}")
        else:
            failures.append(f"{label}: {detail}")

    with tempfile.TemporaryDirectory() as scratch:
        repo = Path(scratch)
        (repo / "docs/diagrams/deep").mkdir(parents=True)
        shutil.copy(EXAMPLE, repo / "docs/diagrams/clean.html")
        (repo / "docs/diagrams/deep/broken.html").write_text(BROKEN, encoding="utf-8")

        code, out, _ = run(repo, "docs/diagrams/clean.html")
        expect("a clean diagram passes", code == 0 and "1 file(s) checked, 0 with problems" in out, out)

        code, out, summary = run(repo, "docs/**/*.html", github=True)
        expect("** reaches subfolders and a problem fails the run",
               code == 1 and "2 file(s) checked, 1 with problems" in out, out)
        expect("a geometry problem is annotated on its file and line",
               "::error file=docs/diagrams/deep/broken.html,line=6,title=diagram-design::" in out
               and "has a diagonal segment 100,44 -> 200,144" in out, out)
        expect("the job summary lists each file",
               "| `docs/diagrams/clean.html` | 0 |" in summary
               and "| `docs/diagrams/deep/broken.html` | 1 |" in summary, summary)

        spaced = repo / "q3 flow.html"
        spaced.write_text(BROKEN, encoding="utf-8")
        code, out, _ = run(repo, "q3 flow.html", github=True)
        expect("a file name with spaces keeps its line annotation",
               code == 1 and "::error file=q3 flow.html,line=6,title=diagram-design::" in out, out)
        spaced.unlink()

        if os.name != "nt":  # Windows file names cannot hold a line break
            forged = repo / "x\n::stop-commands::TOKEN\n.html"
            forged.write_text(BROKEN, encoding="utf-8")
            code, out, summary = run(repo, "x*", github=True)
            expect("a line break in a file name cannot start a workflow command",
                   code == 1 and not any(line.startswith("::stop-commands") for line in out.splitlines())
                   and "::error file=x%0A%3A%3Astop-commands%3A%3ATOKEN%0A.html,line=6," in out
                   and "\n::stop" not in summary, out)
            forged.unlink()

        legacy = repo / "00##[stop-commands]PAUSE.html"
        legacy.write_text(BROKEN.replace(">Web<", ">Web ##[warning]x<"), encoding="utf-8")
        code, out, summary = run(repo, "00*.html", github=True)
        expect("legacy ##[command] syntax in a name or label is neutralized",
               code == 1 and "##[" not in out and "##[" not in summary and "## [stop-commands]" in out, out)
        legacy.unlink()

        code, out, _ = run(repo, "docs/diagrams/clean.html", "diagrams/*.html", github=True)
        expect("a pattern that matches nothing fails",
               code == 1 and "::error title=diagram-design::no files match 'diagrams/*.html'" in out, out)

        code, out, _ = run(repo, "docs/diagrams/clean.html", "docs/**/clean.html")
        expect("a file matched twice is checked once", code == 0 and "1 file(s) checked" in out, out)

        code, out, _ = run(repo)
        expect("no patterns is a usage error", code == 2 and "usage:" in out, out)

        unicode_path = repo / "流程图.html"
        shutil.copy(EXAMPLE, unicode_path)
        code, out, _ = run(
            repo,
            "*.html",
            extra_env={"PYTHONUTF8": "1", "PYTHONIOENCODING": "cp1252"},
        )
        expect(
            "non-ASCII file names emit lossless UTF-8 under legacy Windows cp1252 stdout",
            code == 0 and "OK 流程图.html" in out and "\ufffd" not in out,
            out,
        )
        code, out, summary = run(
            repo,
            "*.html",
            github=True,
            extra_env={"LC_ALL": "C", "PYTHONCOERCECLOCALE": "0", "PYTHONUTF8": "0"},
        )
        expect(
            "non-ASCII file names do not crash under LC_ALL=C without UTF-8 mode (including summary)",
            code == 0 and "1 file(s) checked, 0 with problems" in out and "| `" in summary and "| 0 |" in summary,
            (out, summary),
        )
        unicode_path.unlink()

        # Verify surrogateescape strings survive stdout and GITHUB_STEP_SUMMARY writes.
        import importlib.util
        import io
        import contextlib
        spec = importlib.util.spec_from_file_location("check_diagrams_mod", RUNNER)
        assert spec is not None and spec.loader is not None
        runner_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner_mod)
        surrogate_summary = repo / "surrogate-summary.md"
        saved_actions = os.environ.get("GITHUB_ACTIONS")
        saved_summary = os.environ.get("GITHUB_STEP_SUMMARY")
        os.environ["GITHUB_ACTIONS"] = "true"
        os.environ["GITHUB_STEP_SUMMARY"] = str(surrogate_summary)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                surrogate_code = runner_mod.main(["bad\udc80*.html"])
        finally:
            if saved_actions is None:
                os.environ.pop("GITHUB_ACTIONS", None)
            else:
                os.environ["GITHUB_ACTIONS"] = saved_actions
            if saved_summary is None:
                os.environ.pop("GITHUB_STEP_SUMMARY", None)
            else:
                os.environ["GITHUB_STEP_SUMMARY"] = saved_summary
        surrogate_text = surrogate_summary.read_text(encoding="utf-8") if surrogate_summary.exists() else ""
        expect(
            "surrogateescape paths write cleanly to GITHUB_STEP_SUMMARY with backslashreplace",
            surrogate_code == 1 and r"\udc80" in surrogate_text,
            surrogate_text,
        )

        # The real run step from action.yml, under bash with the inputs the workflow passes.
        step = ACTION.read_text(encoding="utf-8").split("      run: |\n", 1)[1]
        script = "\n".join(line[8:] for line in step.splitlines())
        bash = shutil.which("bash")
        if bash and os.name != "nt":
            env = {key: value for key, value in os.environ.items() if not key.startswith("GITHUB_")}
            env.update(FILES="docs/**/clean.html\n  docs/diagrams/*.html", RUNNER=str(RUNNER))
            result = subprocess.run([bash, "-c", script], cwd=repo, env=env, capture_output=True,
                                    text=True, encoding="utf-8", errors="replace", check=False)
            out = result.stdout + result.stderr
            expect("the action step passes new-line separated globs through unexpanded",
                   result.returncode == 0 and "1 file(s) checked, 0 with problems" in out, out)
            env["FILES"] = "docs/**/*.html"
            result = subprocess.run([bash, "-c", script], cwd=repo, env=env, capture_output=True,
                                    text=True, encoding="utf-8", errors="replace", check=False)
            expect("the action step fails on a problem", result.returncode == 1, result.stdout)

            shims = Path(scratch) / "python-shims"
            shims.mkdir()
            for label, py3_body, py_body, code, text in (
                ("a broken python3 shim", "exit 49", 'exec "$REALPY" "$@"',
                 0, "1 file(s) checked"),
                ("an outdated python3", 'if [ "$1" = "-c" ]; then exit 1; fi; exec "$REALPY" "$@"',
                 'exec "$REALPY" "$@"', 0, "1 file(s) checked"),
                ("no working interpreter", "exit 49", "exit 1",
                 1, "needs Python 3.9 or later"),
            ):
                for name, body in (("python3", py3_body), ("python", py_body)):
                    shim = shims / name
                    shim.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
                    shim.chmod(0o755)
                shim_env = dict(
                    env,
                    FILES="docs/diagrams/clean.html",
                    REALPY=sys.executable,
                    PATH=f"{shims}{os.pathsep}{env.get('PATH', '')}",
                )
                result = subprocess.run([bash, "-c", script], cwd=repo, env=shim_env, capture_output=True,
                                        text=True, encoding="utf-8", errors="replace", check=False)
                out = result.stdout + result.stderr
                expect(f"the action interpreter lookup handles {label}",
                       result.returncode == code and text in out and (code != 0 or "Traceback" not in out), out)
        else:
            print("SKIP: no POSIX bash to run the action step")

    action = ACTION.read_text(encoding="utf-8")
    expect("the action reads inputs from env, never inline in the script",
           not re.search(r"run: \|[\s\S]*\$\{\{", action), action)
    expect("the action runs the runner from its own checkout",
           "${{ github.action_path }}/scripts/check-diagrams.py" in action)

    if failures:
        print("\nFAILURES:")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("All check action tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
