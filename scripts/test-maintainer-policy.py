#!/usr/bin/env python3
"""Keep maintainer policy aligned with package manifests and CI truth.

``gates.local_commands`` in ``.maintainer-policy.json`` must list exactly the
gates that ``.github/workflows/ci.yml`` runs, so the local suite a maintainer
runs on a pull request head is the same suite CI enforces. Every
``verify-*.py`` script must also have a registered CI gate and an adversarial
``test-verify-*.py`` gate. The two older exceptions below have their own test
arrangement. This prevents a new diagram contract from being implemented but
omitted from continuous checking. In a job that writes the
``$GITHUB_STEP_SUMMARY`` table, every step ``id`` must also have a row, so a
failing gate is never missing from the table that explains the failure.

The set of CI gates is derived from the workflow's ``run:`` steps with these
rules:

- Every ``python``/``python3`` invocation of a ``.py`` file is one gate, even
  inside ``$(...)`` or an ``if`` branch. ``python`` is spelled ``python3``
  locally.
- Shell glue is not a gate: the commands in ``SHELL_GLUE`` install or print
  tools (``playwright install``, ``python -c``, ``echo``) or
  steer control flow (``if``/``then``/``else``/``fi``, ``[``, ``git
  rev-parse``, ``exit``). The list is read off the run lines ci.yml has.
- A line starting with ``npx`` or the locked local Claude executable is one
  gate (the Claude plugin validator).
- A ``git diff ... --exit-code`` line checks what the command before it in
  the same step generated, so it joins that command with ``&&`` (the
  build-icons freshness gate). Backslash continuations are joined first.
- Matrix legs and ``if:`` guards (for example the ubuntu/3.12-only steps) do
  not matter: a step that runs on any leg is a gate.
- The version gate depends on the event. Pull requests run
  ``verify-plugin-package.py --require-no-bump <base>`` against a base that
  only exists in CI (``"$BASE_REF"`` or ``HEAD^1``). Locally the policy runs
  ``--require-no-bump origin/main``, which performs the current-tree checks
  plus the base comparison; the two are the same gate. Pushes run
  ``--current-only``, which skips the base comparison, so it is allowed in CI
  as the push leg but mirrors nothing: CI must still run a pull-request
  ``--require-no-bump`` for the policy entry to count.
- Every other command fails this test until the rules above say how it maps
  to a local command. Each command in a line (split on ``&&``, ``||``, and
  ``;``) counts, including an ``if`` condition; a pipeline is judged by its
  first command.
"""

from __future__ import annotations

import json
import posixpath
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
POLICY = ROOT / ".maintainer-policy.json"
CI_WORKFLOW = ROOT / ".github/workflows/ci.yml"
DEPENDABOT = ROOT / ".github/dependabot.yml"
SCRIPTS = ROOT / "scripts"

# These predate the verify-X/test-verify-X pairing: the import verifier carries
# its own adversarial cases, and package verification uses test-plugin-package.
ALTERNATE_TESTS = {
    "mermaid-import": None,
    "plugin-package": "test-plugin-package.py",
}

EXPECTED_MANIFESTS = {
    ".claude-plugin/plugin.json",
    ".codex-plugin/plugin.json",
    ".factory-plugin/plugin.json",
    ".qoder-plugin/plugin.json",
}

REQUIRED_COMMANDS = {
    "python3 scripts/test-maintainer-policy.py",
    "python3 scripts/test-verify-semantic-motion.py",
    "python3 scripts/test-verify-sequence-oauth.py",
    "python3 scripts/test-verify-doctor.py",
    "python3 scripts/test-verify-polar.py",
    "python3 scripts/verify-polar.py",
    "python3 scripts/test-verify-unit-grid.py",
    "python3 scripts/verify-unit-grid.py --all",
    "python3 scripts/verify-sankey.py --all",
    "python3 scripts/test-verify-sankey.py",
    "python3 scripts/verify-streamgraph.py --all",
    "python3 scripts/test-verify-streamgraph.py",
    "python3 scripts/verify-bump.py --all",
    "python3 scripts/test-verify-bump.py",
    "python3 scripts/verify-marimekko.py --all",
    "python3 scripts/test-verify-marimekko.py",
    "python3 scripts/verify-beeswarm.py --all",
    "python3 scripts/test-verify-beeswarm.py",
    "python3 scripts/verify-box-plot.py --all",
    "python3 scripts/test-verify-box-plot.py",
    "python3 scripts/verify-arc-diagram.py --all",
    "python3 scripts/test-verify-arc-diagram.py",
    "python3 scripts/verify-git-graph.py --all",
    "python3 scripts/test-verify-git-graph.py",
    "python3 scripts/test-css-string-scan.py",
    "python3 scripts/test-html-comment-forms.py",
    "python3 scripts/verify-skin-polarity.py --all",
    "python3 scripts/test-verify-skin-polarity.py",
    "python3 scripts/verify-architecture-delta.py --all",
    "python3 scripts/test-verify-architecture-delta.py",
    "python3 scripts/build-exploded-examples.py --check",
    "python3 scripts/verify-exploded.py --all",
    "python3 scripts/test-verify-exploded.py",
    "python3 scripts/build-axonometric-plan-examples.py --check",
    "python3 scripts/verify-axonometric-plan.py --all",
    "python3 scripts/test-verify-axonometric-plan.py",
    "python3 scripts/lint-render.py --self-test",
    "python3 scripts/lint-render.py --all",
}

VERSION_GATE = "python3 scripts/verify-plugin-package.py --require-no-bump <base-ref>"
LOCAL_VERSION_GATE = "python3 scripts/verify-plugin-package.py --require-no-bump origin/main"
CI_VERSION_GATES = {
    'python3 scripts/verify-plugin-package.py --require-no-bump "$BASE_REF"',
    "python3 scripts/verify-plugin-package.py --require-no-bump HEAD^1",
}
# The push leg of the CI version step: current-tree checks only, no base
# comparison, so it stands in for nothing the policy runs.
PUSH_ONLY_VERSION_CHECK = "python3 scripts/verify-plugin-package.py --current-only"

# Commands in ci.yml run steps that install or print tools or steer control
# flow, matched on their leading words (``python3`` read as ``python``).
# Anything not listed here, not a python gate, and not an npx gate fails closed.
SHELL_GLUE = (
    ("echo",),
    ("exit",),
    ("then",),
    ("else",),
    ("fi",),
    ("case",),
    ("esac",),
    ("[",),
    ("git", "rev-parse"),
    ("npm", "ci"),
    ("pip", "install"),
    ("python", "-m", "pip", "install"),
    ("playwright", "install"),
    ("python", "-m", "playwright", "install"),
    ("python", "-c"),
)
CONDITION = re.compile(r"^(?:if|elif)(?:\s+!)?(?:\s+(?P<condition>.*))?$")
# A `case` arm such as `SKIP:*) echo "skipped" && exit 1`: the pattern is glue,
# and the command after it is judged on its own.
CASE_ARM = re.compile(r"^[^\s()]+\)(?:\s+(?P<command>.*))?$")
# What is left of ``out="$(python scripts/x.py)"`` once the gate is taken out.
EMPTIED_ASSIGNMENT = re.compile(r"""^[A-Za-z_]\w*=(["']?)\$\(\s*\)\1$""")

RUN_KEY = re.compile(r"^(?P<prefix>\s*(?:-\s+)?)run:\s*(?P<value>.*?)\s*$")
PYTHON_SCRIPT = re.compile(
    r"(?<![\w./-])python3?\s+(?P<script>[\w./-]+\.py)(?P<args>(?:[ \t]+[^\s;&|()<>]+)*)"
)
UV_RUN = re.compile(r"\buv run --locked --project ci/python\s+")


def normalize(command: str) -> str:
    """Canonical form of a policy entry: CI spelling, version gate collapsed."""
    command = " ".join(command.split())
    command = re.sub(r"^npm ci --prefix ci/node && ", "", command)
    command = re.sub(r"^python(?=\s)", "python3", command)
    return VERSION_GATE if command == LOCAL_VERSION_GATE else command


def ci_gate(command: str) -> str | None:
    """Canonical form of a CI command, or None when it mirrors no local gate."""
    command = " ".join(command.split())
    command = re.sub(r"^python(?=\s)", "python3", command)
    if command in CI_VERSION_GATES:
        return VERSION_GATE
    if command == PUSH_ONLY_VERSION_CHECK:
        return None
    return command


def split_commands(line: str) -> list[str]:
    """Split a shell line on unquoted ``&&``, ``||``, and ``;``."""
    parts: list[str] = []
    current: list[str] = []
    quote = ""
    index = 0
    while index < len(line):
        char = line[index]
        if quote:
            if char == "\\" and quote == '"' and index + 1 < len(line):
                current.append(line[index : index + 2])
                index += 2
                continue
            if char == quote:
                quote = ""
        elif char in "'\"":
            quote = char
        elif line.startswith(("&&", "||"), index) or char == ";":
            parts.append("".join(current))
            current = []
            index += 2 if char in "&|" else 1
            continue
        current.append(char)
        index += 1
    parts.append("".join(current))
    return [part.strip() for part in parts if part.strip()]


def is_glue(command: str) -> bool:
    """Whether one command, gates already removed, is shell glue."""
    condition = CONDITION.match(command)
    if condition:
        return not condition.group("condition") or is_glue(condition.group("condition"))
    if EMPTIED_ASSIGNMENT.match(command):
        return True
    arm = CASE_ARM.match(command)
    if arm:
        return not arm.group("command") or is_glue(arm.group("command"))
    words = command.split()
    if words and words[0] == "python3":
        words[0] = "python"
    return any(tuple(words[: len(glue)]) == glue for glue in SHELL_GLUE)


def run_blocks(workflow: str) -> list[list[str]]:
    """Return the shell lines of every ``run:`` step, without YAML parsing."""
    lines = workflow.splitlines()
    blocks: list[list[str]] = []
    index = 0
    while index < len(lines):
        match = RUN_KEY.match(lines[index])
        index += 1
        if match is None:
            continue
        value = match.group("value")
        if not value.startswith(("|", ">")):
            blocks.append([value])
            continue
        key_column = len(match.group("prefix"))
        body: list[str] = []
        while index < len(lines):
            line = lines[index]
            if line.strip() and len(line) - len(line.lstrip()) <= key_column:
                break
            body.append(line)
            index += 1
        if value.startswith(">"):
            body = [" ".join(line.strip() for line in body if line.strip())]
        blocks.append(body)
    return blocks


def logical_lines(block: list[str]) -> list[str]:
    """Join backslash continuations and drop blank and comment lines."""
    joined: list[str] = []
    pending = ""
    for raw in block:
        line = raw.strip()
        if line.endswith("\\"):
            pending += line[:-1].rstrip() + " "
            continue
        line = (pending + line).strip()
        pending = ""
        if line and not line.startswith("#"):
            joined.append(line)
    if pending.strip():
        joined.append(pending.strip())
    return joined


def ci_gates(workflow: str) -> tuple[set[str], list[str]]:
    """Return (normalized CI gate commands, CI lines this test cannot map)."""
    gates: set[str] = set()
    unmapped: list[str] = []
    for block in run_blocks(workflow):
        commands: list[str] = []
        for line in logical_lines(block):
            line = UV_RUN.sub("", line)
            if line.startswith("git diff") and "--exit-code" in line:
                if commands:
                    commands[-1] = f"{commands[-1]} && {line}"
                else:
                    commands.append(line)
                continue
            if line.startswith(("npx ", "ci/node/node_modules/.bin/claude ")):
                commands.append(line)
                continue
            commands.extend(match.group(0) for match in PYTHON_SCRIPT.finditer(line))
            rest = PYTHON_SCRIPT.sub("", line)
            if "scripts/" in rest or not all(map(is_glue, split_commands(rest))):
                unmapped.append(line)
        gates.update(gate for gate in map(ci_gate, commands) if gate is not None)
    return gates, unmapped


def dependabot_failures(config: str, root: Path | None = None) -> list[str]:
    """Fail when non-Actions Dependabot ecosystems target /.github or missing dirs.

    GitHub Dependabot rejects PR creation for npm/uv/etc. updates that touch
    files under `.github/` with HTTP 400 `dependency_file_not_supported`.
    """
    entries: list[tuple[str | None, list[str]]] = []
    unparsed: list[str] = []
    in_updates = False
    updates_indent = -1
    item_indent: int | None = None
    ecosystem: str | None = None
    dirs: list[str] = []
    dirs_indent: int | None = None
    flow_dirs_buf: list[str] | None = None
    in_entry = False

    def parse_flow_items(content: str) -> None:
        for item in content.split(","):
            raw_item = item.strip()
            if not raw_item:
                continue
            dirs.append(raw_item.strip("'\""))

    def flush() -> None:
        nonlocal ecosystem, dirs, dirs_indent, flow_dirs_buf, in_entry
        if flow_dirs_buf is not None:
            unparsed.append(
                f"dependabot.yml {ecosystem or '<unknown>'} ecosystem has an unclosed directories flow list"
            )
        if in_entry:
            entries.append((ecosystem, list(dirs)))
        ecosystem = None
        dirs = []
        dirs_indent = None
        flow_dirs_buf = None
        in_entry = False

    def parse_kv(text: str, indent: int) -> None:
        nonlocal ecosystem, dirs_indent, flow_dirs_buf
        eco_match = re.match(r"^package-ecosystem:\s*(.+?)\s*$", text)
        if eco_match:
            ecosystem = eco_match.group(1).strip().strip("'\"")
            return
        dir_match = re.match(r"^directory:\s*(.*?)\s*$", text)
        if dir_match:
            dirs.append(dir_match.group(1).strip().strip("'\""))
            return
        inline_dirs = re.match(r"^directories:\s*\[(.*)\]\s*$", text)
        if inline_dirs:
            parse_flow_items(inline_dirs.group(1))
            return
        multiline_flow = re.match(r"^directories:\s*\[(.*)$", text)
        if multiline_flow:
            flow_dirs_buf = [multiline_flow.group(1)]
            return
        if re.match(r"^directories:\s*$", text):
            dirs_indent = indent
            return
        other_dirs = re.match(r"^directories:\s*(.+)$", text)
        if other_dirs:
            unparsed.append(
                f"dependabot.yml {ecosystem or '<unknown>'} ecosystem has unsupported directories syntax: {text}"
            )

    for raw in config.splitlines():
        line = re.sub(r"\s+#.*$", "", raw).rstrip()
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(stripped)

        if flow_dirs_buf is not None:
            if "]" in stripped:
                before, after = stripped.split("]", 1)
                flow_dirs_buf.append(before)
                parse_flow_items(",".join(flow_dirs_buf))
                flow_dirs_buf = None
                if after.strip():
                    unparsed.append(
                        f"dependabot.yml {ecosystem or '<unknown>'} ecosystem has unexpected trailing tokens after directories list: {after.strip()}"
                    )
            else:
                flow_dirs_buf.append(stripped)
            continue

        if not in_updates:
            if re.match(r"^updates:\s*$", stripped):
                in_updates = True
                updates_indent = indent
                item_indent = None
            continue

        if indent <= updates_indent and not stripped.startswith("-"):
            flush()
            in_updates = False
            continue

        if stripped.startswith("-") and (
            item_indent is None or indent == item_indent
        ):
            flush()
            item_indent = indent
            in_entry = True
            rest = stripped[1:].lstrip()
            if rest:
                parse_kv(rest, indent + 2)
            continue

        if not in_entry:
            continue

        if dirs_indent is not None:
            if indent >= dirs_indent and stripped.startswith("-"):
                dirs.append(stripped[1:].strip().strip("'\""))
                continue
            dirs_indent = None

        parse_kv(stripped, indent)

    flush()

    failures: list[str] = list(unparsed)
    for eco, eco_dirs in entries:
        label = eco or "<unknown>"
        for directory in eco_dirs:
            if not directory:
                failures.append(f"dependabot.yml {label} ecosystem has an empty directory")
                continue
            if directory.startswith("!"):
                continue
            cleaned = directory.replace("\\", "/")
            norm = posixpath.normpath("/" + cleaned.lstrip("/"))
            rel = norm.lstrip("/")
            rel_lower = rel.lower()
            if eco != "github-actions" and (
                rel_lower == ".github" or rel_lower.startswith(".github/")
            ):
                failures.append(
                    f"dependabot.yml {label} ecosystem targets {directory!r} under .github/ "
                    "(GitHub Dependabot rejects non-Actions updates under .github/)"
                )
            if root is not None and not any(ch in rel for ch in "*?[{"):
                target = root / rel if rel else root
                if not target.is_dir():
                    failures.append(
                        f"dependabot.yml {label} ecosystem directory {directory!r} does not exist"
                    )
    return failures


def policy_failures(policy: dict, workflow: str) -> list[str]:
    manifests = {entry["path"] for entry in policy["versioning"]["manifests"]}
    commands = set(policy["gates"]["local_commands"])

    failures = []
    if manifests != EXPECTED_MANIFESTS:
        failures.append(
            "versioning.manifests must be exactly {}; found {}".format(
                sorted(EXPECTED_MANIFESTS), sorted(manifests)
            )
        )
    missing_commands = sorted(REQUIRED_COMMANDS - commands)
    if missing_commands:
        failures.append(
            "gates.local_commands omits current CI gates: {}".format(
                ", ".join(missing_commands)
            )
        )

    gates, unmapped = ci_gates(workflow)
    local = {normalize(command) for command in commands}
    for line in unmapped:
        failures.append(
            "ci.yml runs a command this test cannot map to a local gate "
            "(extend scripts/test-maintainer-policy.py): {}".format(line)
        )
    unregistered = sorted(gates - local)
    if unregistered:
        failures.append(
            "gates.local_commands omits gates that ci.yml runs: {}".format(
                ", ".join(unregistered)
            )
        )
    stale = sorted(local - gates)
    if stale:
        failures.append(
            "gates.local_commands lists commands that ci.yml does not run: {}".format(
                ", ".join(stale)
            )
        )
    return failures


def verifier_coverage_failures(commands: set[str], scripts: set[str]) -> list[str]:
    """Require every verifier and its regression test in the CI-backed policy."""
    failures: list[str] = []
    commands = {normalize(command) for command in commands}
    for filename in sorted(
        s for s in scripts if s.startswith("verify-") and s.endswith(".py")
    ):
        stem = filename[len("verify-") : -len(".py")]
        verify_command = f"python3 scripts/{filename}"
        if not any(
            command.startswith(verify_command + " ") or command == verify_command
            for command in commands
        ):
            failures.append(f"{filename} has no registered CI gate")
        test_filename = ALTERNATE_TESTS.get(stem, f"test-verify-{stem}.py")
        if test_filename is None:
            continue
        if test_filename not in scripts:
            failures.append(f"{filename} has no adversarial test {test_filename}")
        test_command = f"python3 scripts/{test_filename}"
        if not any(
            command.startswith(test_command + " ") or command == test_command
            for command in commands
        ):
            failures.append(f"{test_filename} has no registered CI gate")
    return failures


JOB_HEADER = re.compile(r"^  (?P<job>[A-Za-z0-9_-]+):\s*$")
STEP_ID = re.compile(r"^\s+(?:-\s+)?id:\s*(?P<id>[A-Za-z_][\w-]*)\s*$")
SUMMARY_OUTCOME = re.compile(r"steps\.(?P<id>[A-Za-z_][\w-]*)\.outcome")


def summary_row_failures(workflow: str) -> list[str]:
    """Every step id in a job that writes a summary table has a row, and back.

    A gate without a row fails the job while the table leaves out why.
    """
    jobs: dict[str, list[str]] = {}
    current: list[str] | None = None
    in_jobs = False
    for line in workflow.splitlines():
        if not line.startswith(" ") and line.strip():
            in_jobs = line.rstrip() == "jobs:"
            current = None
            continue
        header = JOB_HEADER.match(line) if in_jobs else None
        if header:
            current = jobs.setdefault(header.group("job"), [])
            continue
        if current is not None:
            current.append(line)
    failures: list[str] = []
    for job, lines in jobs.items():
        body = "\n".join(lines)
        if "GITHUB_STEP_SUMMARY" not in body:
            continue
        ids = [match.group("id") for match in map(STEP_ID.match, lines) if match]
        rows = set(SUMMARY_OUTCOME.findall(body))
        for step in ids:
            if step not in rows:
                failures.append(f"ci.yml job '{job}': step id '{step}' has no row in the summary table")
        for step in sorted(rows - set(ids)):
            failures.append(f"ci.yml job '{job}': summary row reads steps.{step} but no step has that id")
    return failures


SUMMARY_JOB = """\
jobs:
  validate:
    steps:
      - name: Verify one thing
        if: always()
        id: one
        run: python scripts/verify-one.py

      - name: Generate CI execution summary table
        if: always()
        run: |
          echo "| Verification Gate | Outcome |" >> $GITHUB_STEP_SUMMARY
          echo "| One | ${{ steps.one.outcome }} |" >> $GITHUB_STEP_SUMMARY
"""


SYNTHETIC_POLICY_COMMANDS = [
    "python3 scripts/test-maintainer-policy.py",
    "python3 scripts/verify-plugin-package.py --require-no-bump origin/main",
    "npx --yes @anthropic-ai/claude-code@2.1.229 plugin validate . --strict",
    "python3 scripts/test-lint-a11y.py",
    "python3 scripts/lint-skin.py --all --baseline",
    "python3 scripts/test-verify-polar.py",
    "python3 scripts/verify-polar.py",
    "python3 scripts/test-build-readme-thumbs.py",
    "python3 scripts/build-readme-thumbs.py --check",
    "python3 scripts/lint-render.py --self-test",
    "python3 scripts/lint-render.py --all",
    "python3 scripts/build-icons.py && git diff --ignore-space-at-eol --exit-code -- "
    "skills/diagram-design/assets/icons.html "
    "skills/diagram-design/references/primitive-icons.md",
]

SYNTHETIC_CI = """\
jobs:
  plugin-package:
    steps:
      - name: Verify maintainer policy tracks package and CI truth
        run: python3 scripts/test-maintainer-policy.py

      - name: Forbid manifest version changes in pull requests
        env:
          BASE_REF: ${{ github.event.pull_request.base.sha || '' }}
        shell: bash
        run: |
          if [ "${{ github.event_name }}" = "pull_request" ]; then
            python3 scripts/verify-plugin-package.py --require-no-bump "$BASE_REF"
          else
            python3 scripts/verify-plugin-package.py --current-only
          fi

      - name: Validate Claude marketplace package without warnings
        run: npx --yes @anthropic-ai/claude-code@2.1.229 plugin validate . --strict

  validate:
    strategy:
      matrix:
        os: [ubuntu-latest, windows-latest]
        python-version: ["3.11", "3.12"]
    steps:
      - name: Verify accessible SVG contract
        if: always()
        run: python scripts/test-lint-a11y.py

      - name: Run skin linter
        run: python scripts/lint-skin.py --all --baseline

      - name: Verify quantitative polar chart
        shell: bash
        run: |
          python scripts/test-verify-polar.py
          python scripts/verify-polar.py

      - name: Install Pillow for README thumbnail verification
        if: always() && matrix.os == 'ubuntu-latest' && matrix.python-version == '3.12'
        run: |
          pip install "Pillow==${PILLOW_VERSION}"
          python -c "import PIL; print('Pillow', PIL.__version__)"

      - name: Verify README thumbnails
        if: always() && matrix.os == 'ubuntu-latest' && matrix.python-version == '3.12'
        run: |
          python scripts/test-build-readme-thumbs.py
          python scripts/build-readme-thumbs.py --check

      - name: Install Playwright Chromium
        run: |
          pip install "playwright==${PLAYWRIGHT_VERSION}"
          playwright install --with-deps chromium

      - name: Verify render linter checks
        run: python scripts/lint-render.py --self-test

      - name: Run render linter
        run: python scripts/lint-render.py --all

      - name: Verify generated icon assets
        shell: bash
        run: |
          python scripts/build-icons.py
          git diff --ignore-space-at-eol --exit-code -- \\
            skills/diagram-design/assets/icons.html \\
            skills/diagram-design/references/primitive-icons.md

      - name: Generate CI execution summary table
        run: |
          echo "| Verification Gate | Outcome |" >> $GITHUB_STEP_SUMMARY
"""

MERGE_PARENT_VERSION_GATE = """\
        run: |
          if [ "${{ github.event_name }}" = "pull_request" ]; then
            if ! git rev-parse -q --verify HEAD^2 >/dev/null; then
              echo "expected the pull request merge commit at HEAD" >&2
              exit 1
            fi
            python3 scripts/verify-plugin-package.py --require-no-bump HEAD^1
          else
            python3 scripts/verify-plugin-package.py --current-only
          fi
"""

EXTRA_GATE_STEP = """
      - name: Verify standalone SVG export
        if: always()
        run: python scripts/test-export-svg-standalone.py
"""

SUBSTITUTED_GATE_STEP = """
      - name: Verify export snippet stalled-load fallback
        if: always() && matrix.os == 'ubuntu-latest' && matrix.python-version == '3.12'
        shell: bash
        run: |
          out="$(python scripts/test-export-wait.py)"
          echo "$out" | grep -q "All export-wait cases passed"
"""

CASE_GUARDED_STEP = """
      - name: Verify export snippet stalled-load fallback
        shell: bash
        run: |
          out="$(python scripts/test-export-wait.py)"
          echo "$out"
          case "$out" in
            SKIP:*) echo "::error::export-wait tests skipped" && exit 1 ;;
          esac
          echo "$out" | grep -q "All export-wait cases passed"
"""

UV_PREFIXED_STEP = """
      - name: Verify browser-backed export
        run: |
          uv run --locked --project ci/python playwright install --with-deps chromium
          uv run --locked --project ci/python python scripts/test-export-svg-standalone.py
"""

LOCKED_CLAUDE_STEP = """
      - name: Validate Claude marketplace package with locked executable
        run: ci/node/node_modules/.bin/claude plugin validate . --strict
"""

UNMAPPED_STEP = """
      - name: Verify something with a shell script
        run: bash scripts/check-something.sh
"""

PUSH_ONLY_VERSION_STEP = """\
        run: |
          if [ "${{ github.event_name }}" = "pull_request" ]; then
            echo "pull requests skip the version gate"
          else
            python3 scripts/verify-plugin-package.py --current-only
          fi
"""

UNKNOWN_COMMAND_STEPS = {
    "npm run lint": """
      - name: Lint with npm
        run: npm run lint
""",
    "node tools/check.js": """
      - name: Check with node
        run: node tools/check.js
""",
    "python scripts/test-lint-a11y.py && make lint": """
      - name: Gate chained with an unknown command
        run: python scripts/test-lint-a11y.py && make lint
""",
    "if npm test; then": """
      - name: Unknown command as an if condition
        shell: bash
        run: |
          if npm test; then
            echo "tests passed"
          fi
""",
}


def synthetic_policy(commands: list[str]) -> dict:
    return {
        "versioning": {"manifests": [{"path": path} for path in sorted(EXPECTED_MANIFESTS)]},
        "gates": {"local_commands": list(REQUIRED_COMMANDS | set(commands))},
    }


def synthetic_ci(extra: str = "") -> str:
    """The synthetic workflow, plus a step running every REQUIRED_COMMANDS gate."""
    required = "".join(
        "\n      - name: Required gate\n        run: {}\n".format(command)
        for command in sorted(REQUIRED_COMMANDS)
    )
    return SYNTHETIC_CI + required + extra


def self_test() -> list[str]:
    """Check the CI-to-policy mapping rules on synthetic workflows."""
    problems: list[str] = []
    old_version_step = SYNTHETIC_CI[
        SYNTHETIC_CI.index("        run: |\n          if [") : SYNTHETIC_CI.index(
            "      - name: Validate Claude"
        )
    ]
    if old_version_step.count("--require-no-bump") != 1:
        return ["self-test fixture drifted: version gate step not found"]
    icons_command = SYNTHETIC_POLICY_COMMANDS[-1]
    cases: list[tuple[str, str, list[str], str | None]] = [
        ("matching workflow and policy", synthetic_ci(), SYNTHETIC_POLICY_COMMANDS, None),
        (
            "HEAD^1 version gate",
            synthetic_ci().replace(old_version_step, MERGE_PARENT_VERSION_GATE + "\n"),
            SYNTHETIC_POLICY_COMMANDS,
            None,
        ),
        (
            "CI gate missing from policy",
            synthetic_ci(EXTRA_GATE_STEP),
            SYNTHETIC_POLICY_COMMANDS,
            "gates.local_commands omits gates that ci.yml runs: "
            "python3 scripts/test-export-svg-standalone.py",
        ),
        (
            "CI gate inside command substitution missing from policy",
            synthetic_ci(SUBSTITUTED_GATE_STEP),
            SYNTHETIC_POLICY_COMMANDS,
            "gates.local_commands omits gates that ci.yml runs: "
            "python3 scripts/test-export-wait.py",
        ),
        (
            "policy command CI does not run",
            synthetic_ci(),
            SYNTHETIC_POLICY_COMMANDS + ["python3 scripts/test-retired.py"],
            "gates.local_commands lists commands that ci.yml does not run: "
            "python3 scripts/test-retired.py",
        ),
        (
            "policy drops the version gate",
            synthetic_ci(),
            [c for c in SYNTHETIC_POLICY_COMMANDS if "verify-plugin-package" not in c],
            "gates.local_commands omits gates that ci.yml runs: " + VERSION_GATE,
        ),
        (
            "icons diff flags drift from CI",
            synthetic_ci(),
            [c for c in SYNTHETIC_POLICY_COMMANDS if c != icons_command]
            + [icons_command.replace("--ignore-space-at-eol ", "")],
            "gates.local_commands lists commands that ci.yml does not run: "
            "python3 scripts/build-icons.py && git diff --exit-code",
        ),
        (
            "unmapped CI command",
            synthetic_ci(UNMAPPED_STEP),
            SYNTHETIC_POLICY_COMMANDS,
            "cannot map to a local gate (extend scripts/test-maintainer-policy.py): "
            "bash scripts/check-something.sh",
        ),
        (
            "CI gate inside command substitution registered",
            synthetic_ci(SUBSTITUTED_GATE_STEP),
            SYNTHETIC_POLICY_COMMANDS + ["python3 scripts/test-export-wait.py"],
            None,
        ),
        (
            "CI gate behind a case guard registered",
            synthetic_ci(CASE_GUARDED_STEP),
            SYNTHETIC_POLICY_COMMANDS + ["python3 scripts/test-export-wait.py"],
            None,
        ),
        (
            "uv-prefixed gate registered",
            synthetic_ci(UV_PREFIXED_STEP),
            SYNTHETIC_POLICY_COMMANDS
            + ["python3 scripts/test-export-svg-standalone.py"],
            None,
        ),
        (
            "locked Claude executable registered",
            synthetic_ci(LOCKED_CLAUDE_STEP),
            SYNTHETIC_POLICY_COMMANDS
            + [
                "npm ci --prefix ci/node && "
                "ci/node/node_modules/.bin/claude plugin validate . --strict"
            ],
            None,
        ),
        (
            "pull requests stop running the version gate",
            synthetic_ci().replace(old_version_step, PUSH_ONLY_VERSION_STEP + "\n"),
            SYNTHETIC_POLICY_COMMANDS,
            "gates.local_commands lists commands that ci.yml does not run: " + VERSION_GATE,
        ),
    ]
    cases.extend(
        (
            f"unknown CI command fails closed: {line}",
            synthetic_ci(step),
            SYNTHETIC_POLICY_COMMANDS,
            "cannot map to a local gate (extend scripts/test-maintainer-policy.py): " + line,
        )
        for line, step in UNKNOWN_COMMAND_STEPS.items()
    )
    for name, workflow, commands, expected in cases:
        failures = policy_failures(synthetic_policy(commands), workflow)
        if expected is None and failures:
            problems.append(f"self-test '{name}': expected no failures, got {failures}")
        elif expected is not None and not any(expected in failure for failure in failures):
            problems.append(f"self-test '{name}': expected {expected!r}, got {failures}")
    coverage_cases = (
        ("paired verifier and test", {"verify-waterfall.py", "test-verify-waterfall.py"},
         {"python3 scripts/verify-waterfall.py --all", "python3 scripts/test-verify-waterfall.py"}, None),
        ("normalized verifier and test commands", {"verify-waterfall.py", "test-verify-waterfall.py"},
         {"python   scripts/verify-waterfall.py   --all", "python scripts/test-verify-waterfall.py"}, None),
        ("unregistered verifier", {"verify-waterfall.py", "test-verify-waterfall.py"},
         {"python3 scripts/test-verify-waterfall.py"}, "verify-waterfall.py has no registered CI gate"),
        ("missing adversarial test", {"verify-waterfall.py"},
         {"python3 scripts/verify-waterfall.py --all"}, "verify-waterfall.py has no adversarial test"),
        ("unregistered adversarial test", {"verify-waterfall.py", "test-verify-waterfall.py"},
         {"python3 scripts/verify-waterfall.py --all"}, "test-verify-waterfall.py has no registered CI gate"),
    )
    row = '          echo "| One | ${{ steps.one.outcome }} |" >> $GITHUB_STEP_SUMMARY\n'
    summary_cases = (
        ("every step id has a summary row", SUMMARY_JOB, None),
        ("step id without a summary row", SUMMARY_JOB.replace(row, ""),
         "ci.yml job 'validate': step id 'one' has no row in the summary table"),
        ("summary row for a missing step id", SUMMARY_JOB.replace("id: one", "id: two"),
         "summary row reads steps.one but no step has that id"),
        ("job without a summary table",
         SUMMARY_JOB.replace(row, "").replace("$GITHUB_STEP_SUMMARY", "/dev/null"), None),
    )
    for name, workflow, expected in summary_cases:
        failures = summary_row_failures(workflow)
        if expected is None and failures:
            problems.append(f"self-test '{name}': expected no failures, got {failures}")
        elif expected is not None and not any(expected in failure for failure in failures):
            problems.append(f"self-test '{name}': expected {expected!r}, got {failures}")
    for name, scripts, commands, expected in coverage_cases:
        failures = verifier_coverage_failures(commands, scripts)
        if expected is None and failures:
            problems.append(f"self-test '{name}': expected no failures, got {failures}")
        elif expected is not None and not any(expected in failure for failure in failures):
            problems.append(f"self-test '{name}': expected {expected!r}, got {failures}")
    dependabot_cases = (
        (
            "dependabot allows github-actions at / and uv/npm under /ci",
            "updates:\n"
            "  - package-ecosystem: github-actions\n"
            "    directory: /\n"
            "  - package-ecosystem: uv\n"
            "    directory: /ci/python\n"
            "  - package-ecosystem: npm\n"
            "    directory: /ci/node\n",
            None,
            None,
        ),
        (
            "dependabot rejects uv under /.github/ci/python",
            "updates:\n"
            "  - package-ecosystem: uv\n"
            "    directory: /.github/ci/python\n",
            None,
            "dependabot.yml uv ecosystem targets '/.github/ci/python' under .github/",
        ),
        (
            "dependabot rejects npm under /.github/ci/node in directories list",
            "updates:\n"
            "  - package-ecosystem: npm\n"
            "    directories:\n"
            "      - /.github/ci/node\n",
            None,
            "dependabot.yml npm ecosystem targets '/.github/ci/node' under .github/",
        ),
        (
            "dependabot rejects inline directories list targeting /.github",
            "updates:\n"
            "  - package-ecosystem: npm\n"
            '    directories: ["/.github/ci/node"]\n',
            None,
            "dependabot.yml npm ecosystem targets '/.github/ci/node' under .github/",
        ),
        (
            "dependabot rejects reversed key order (directory before package-ecosystem)",
            "updates:\n"
            "  - package-ecosystem: github-actions\n"
            "    directory: /\n"
            "  - directory: /.github/ci/python\n"
            "    package-ecosystem: uv\n",
            None,
            "dependabot.yml uv ecosystem targets '/.github/ci/python' under .github/",
        ),
        (
            "dependabot rejects backslash and mixed-case /.GitHub path",
            "updates:\n"
            "  - package-ecosystem: uv\n"
            "    directory: \\.GitHub\\ci\\python\n",
            None,
            "dependabot.yml uv ecosystem targets '\\\\.GitHub\\\\ci\\\\python' under .github/",
        ),
        (
            "dependabot rejects empty quoted directory",
            "updates:\n"
            "  - package-ecosystem: npm\n"
            '    directory: ""\n',
            ROOT,
            "dependabot.yml npm ecosystem has an empty directory",
        ),
        (
            "dependabot rejects missing directory when root is checked",
            "updates:\n"
            "  - package-ecosystem: npm\n"
            "    directory: /ci/nonexistent-dir\n",
            ROOT,
            "dependabot.yml npm ecosystem directory '/ci/nonexistent-dir' does not exist",
        ),
        (
            "dependabot skips existence check for glob and negated patterns",
            "updates:\n"
            "  - package-ecosystem: npm\n"
            "    directories:\n"
            "      - /ci/?ode\n"
            "      - '!/.github/ci/node'\n",
            ROOT,
            None,
        ),
        (
            "dependabot rejects multiline flow directories list targeting /.github",
            "updates:\n"
            "  - package-ecosystem: npm\n"
            "    directories: [\n"
            "      '/.github/ci/node'\n"
            "    ]\n",
            None,
            "dependabot.yml npm ecosystem targets '/.github/ci/node' under .github/",
        ),
        (
            "dependabot fails closed on unsupported directories syntax",
            "updates:\n"
            "  - package-ecosystem: npm\n"
            "    directories: *alias\n",
            None,
            "dependabot.yml npm ecosystem has unsupported directories syntax",
        ),
    )
    for name, config, check_root, expected in dependabot_cases:
        failures = dependabot_failures(config, check_root)
        if expected is None and failures:
            problems.append(f"self-test '{name}': expected no failures, got {failures}")
        elif expected is not None and not any(expected in failure for failure in failures):
            problems.append(f"self-test '{name}': expected {expected!r}, got {failures}")
    return problems


def main() -> int:
    problems = self_test()
    if problems:
        print("FAIL maintainer policy self-test")
        for problem in problems:
            print("  - " + problem)
        return 1

    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")
    failures = policy_failures(policy, workflow)
    failures.extend(summary_row_failures(workflow))
    failures.extend(verifier_coverage_failures(
        set(policy["gates"]["local_commands"]), {path.name for path in SCRIPTS.glob("*.py")}
    ))
    failures.extend(
        dependabot_failures(DEPENDABOT.read_text(encoding="utf-8"), ROOT)
    )
    if failures:
        print("FAIL maintainer policy")
        for failure in failures:
            print("  - " + failure)
        return 1

    gates, _unmapped = ci_gates(workflow)
    print(
        "OK maintainer policy: {} manifests, {} required current gates, "
        "{} CI gates registered in local_commands".format(
            len(EXPECTED_MANIFESTS), len(REQUIRED_COMMANDS), len(gates)
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
