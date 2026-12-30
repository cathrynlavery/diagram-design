#!/usr/bin/env python3
"""One-shot environment diagnostics verifier for Diagram Design.

Runs read-only checks for local readiness and exits non-zero only on hard failures
(or warnings when --strict is supplied).
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL_RELATIVE = Path("skills/diagram-design/SKILL.md")

MAINTAINER_MARKERS = (
    Path("CONTRIBUTING.md"),
    Path(".github/workflows/ci.yml"),
    Path("scripts/verify-plugin-package.py"),
)

HOST_PROFILES = ("claude-code", "cowork", "codex", "cursor", "pi")
AUTO_HOST = "auto"

PUBLIC_REPO_SLUG = "cathrynlavery/diagram-design"

# Ordered: Cowork first because Cowork sessions can also carry Claude Code markers.
HOST_ENV_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("cowork", ("COWORK_SESSION_ID", "CLAUDE_COWORK_SESSION")),
    ("claude-code", ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")),
    ("cursor", ("CURSOR_AGENT", "CURSOR_TRACE_ID")),
    ("codex", ("CODEX_HOME", "CODEX_SANDBOX")),
    ("pi", ("PI_SESSION_ID", "PI_HOME")),
)

HOST_PATH_HINTS: tuple[tuple[str, str], ...] = (
    ("cowork", "cowork"),
    ("claude-code", ".claude"),
    ("codex", ".codex"),
    ("cursor", ".cursor"),
    ("pi", ".pi"),
)

CHANNEL_MAINTAINER = "maintainer-checkout"
CHANNEL_GIT = "git"
CHANNEL_MARKETPLACE = "marketplace"
CHANNEL_COPIED = "copied"

MARKETPLACE_PATH_SEGMENTS = frozenset(
    {"plugins", "plugin-cache", "marketplace", "marketplaces"}
)

# Host configuration directories whose `plugins` subtree is a host-managed
# marketplace install. The marketplace packages the repository root, so these
# installs carry every maintainer marker and may carry .git metadata.
HOST_PLUGIN_HOMES = frozenset({".claude", ".codex", ".cursor"})

PLUGIN_MANIFEST_RELATIVE = Path(".claude-plugin/plugin.json")

SKILL_VERSION_PATTERN = re.compile(
    r'^\s*version:\s*"?([0-9][0-9A-Za-z.\-]*)"?\s*$', re.MULTILINE
)

PLAYWRIGHT_PROVISION_HINT = (
    "Provision an approved Playwright renderer in the host environment, then "
    "re-run this check."
)

SUPPORTED_BROWSER_CHANNELS = ("msedge", "chrome")
BROWSER_LAUNCH_TIMEOUT_MS = 5000
BROWSER_PROBE_TIMEOUT_SECONDS = 10
CLEANUP_TREE_FAILED = "Process-tree cleanup failed."
CLEANUP_REAP_FAILED = "Probe cleanup did not finish."
CLEANUP_FAILURE_MARKERS = (CLEANUP_TREE_FAILED, CLEANUP_REAP_FAILED)

BROWSER_PROBE_SCRIPT = (
    "import json, sys\n"
    "from playwright.sync_api import sync_playwright\n"
    "spec = json.loads(sys.argv[1])\n"
    "candidate = spec['channel']\n"
    "timeout_ms = spec['timeout_ms']\n"
    "try:\n"
    "    with sync_playwright() as p:\n"
    "        if candidate is None:\n"
    "            browser = p.chromium.launch(timeout=timeout_ms)\n"
    "        else:\n"
    "            browser = p.chromium.launch(channel=candidate, timeout=timeout_ms)\n"
    "        try:\n"
    "            version = browser.version\n"
    "        finally:\n"
    "            browser.close()\n"
    "    print(json.dumps({'channel': candidate, 'version': version}))\n"
    "    raise SystemExit(0)\n"
    "except Exception as exc:\n"
    "    print(str(exc).strip() or type(exc).__name__, file=sys.stderr)\n"
    "    raise SystemExit(1)\n"
)

HOST_PLAYWRIGHT_HINTS = {
    "claude-code": (
        "Provision it in the same Python environment Claude Code invokes, then run "
        "/reload-plugins so the session picks it up."
    ),
    "cowork": (
        "Provision it inside the Cowork session environment; sandboxed sessions do not "
        "see packages installed on the host machine."
    ),
    "codex": "Provision it in the Codex workspace environment, then start a new session.",
    "cursor": (
        "Provision it for the interpreter the Cursor agent terminal uses, which is the one "
        "used for PNG export."
    ),
    "pi": (
        "Provision it in the interpreter Pi uses, then run /reload in the open session."
    ),
}

EXPECTED_SCRIPTS = (
    Path("scripts/verify-drawio-import.py"),
    Path("scripts/verify-mermaid-import.py"),
    Path("scripts/verify-excalidraw-import.py"),
    Path("scripts/verify-plantuml-import.py"),
    Path("scripts/verify-motion.py"),
    Path("scripts/lint-skin.py"),
    Path("scripts/verify-docs-sync.py"),
)

ROUTING_SURFACES = {
    Path("commands/export-diagram.md"): "references/export.md",
    Path("commands/import-drawio.md"): "references/import-drawio.md",
    Path("commands/import-mermaid.md"): "references/import-mermaid.md",
    Path("commands/import-excalidraw.md"): "references/import-excalidraw.md",
    Path("commands/import-plantuml.md"): "references/import-plantuml.md",
    Path("commands/profile.md"): "references/profiles.md",
    Path("commands/doctor.md"): "references/doctor.md",
    Path("prompts/export-diagram.md"): "references/export.md",
    Path("prompts/import-mermaid.md"): "references/import-mermaid.md",
    Path("prompts/import-excalidraw.md"): "references/import-excalidraw.md",
    Path("prompts/import-plantuml.md"): "references/import-plantuml.md",
    Path("prompts/profile.md"): "references/profiles.md",
    Path("prompts/doctor.md"): "references/doctor.md",
}

VERSION_PROBE = "import sys; print('.'.join(str(p) for p in sys.version_info[:3]))"

PASS = "pass"
WARN = "warn"
FAIL = "fail"


@dataclass
class CheckResult:
    name: str
    status: str
    message: str
    fix: str | None = None


def run_command(
    command: list[str], *, timeout: float | None = None
) -> subprocess.CompletedProcess[str]:
    """Run a command, reporting a failure to launch the way a bad exit is reported.

    A name on PATH is not always a runnable program: an App Execution Alias for
    an uninstalled app, a dangling symlink, or a file without the exec bit raise
    instead of exiting. Every caller here only asks whether the command answered,
    so surface that as a non-zero result carrying the OS error rather than letting
    it unwind the whole doctor.
    """
    try:
        if timeout is None:
            return subprocess.run(
                command, capture_output=True, text=True, encoding="utf-8",
                errors="replace", check=False,
            )
        # Descendants can inherit capture pipes. Temporary files let waiting and
        # cleanup stay bounded even when a child keeps its output handle open.
        with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
            process = subprocess.Popen(
                command, stdout=stdout, stderr=stderr,
                start_new_session=(os.name == "posix"),
            )
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                cleanup_error = ""
                if os.name == "posix":
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    # /T targets only descendants of this freshly owned probe.
                    try:
                        cleanup = subprocess.run(
                            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            timeout=2, check=False,
                        )
                        if cleanup.returncode != 0:
                            cleanup_error = f" {CLEANUP_TREE_FAILED}"
                    except (OSError, subprocess.TimeoutExpired):
                        cleanup_error = f" {CLEANUP_TREE_FAILED}"
                    process.kill()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    cleanup_error += f" {CLEANUP_REAP_FAILED}"
                return subprocess.CompletedProcess(
                    command, 1, "",
                    f"Command timed out after {timeout:g} seconds.{cleanup_error}",
                )
            stdout.seek(0)
            stderr.seek(0)
            return subprocess.CompletedProcess(
                command, process.returncode,
                stdout.read().decode("utf-8", errors="replace"),
                stderr.read().decode("utf-8", errors="replace"),
            )
    except OSError as exc:
        return subprocess.CompletedProcess(command, 1, "", str(exc))


@dataclass
class PythonProbe:
    """What resolving an interpreter name actually turned up."""

    command: str | None = None
    executable: str | None = None
    version: str | None = None
    error: str | None = None


def probe_python_command() -> PythonProbe:
    """Resolve python3 first, then python, preferring a name that actually runs.

    Presence on PATH is not evidence of an interpreter. On Windows the
    ``python3`` App Execution Alias ships on PATH by default and exits
    non-zero with a Microsoft Store prompt, so a machine with a working
    ``python`` is otherwise reported as having no usable Python at all. Fall
    through to the next candidate when the preferred name cannot report its
    own version, and keep the first name found so a total failure still says
    what was tried.
    """
    fallback = PythonProbe()
    for candidate in ("python3", "python"):
        executable = shutil.which(candidate)
        if executable is None:
            continue
        probe = run_command([candidate, "-c", VERSION_PROBE])
        version = probe.stdout.strip()
        if probe.returncode == 0 and version:
            return PythonProbe(command=candidate, executable=executable, version=version)
        if fallback.command is None:
            fallback = PythonProbe(
                command=candidate,
                executable=executable,
                error=probe.stderr.strip() or "version probe failed",
            )
    return fallback


def check_python_runtime() -> tuple[CheckResult, str | None]:
    probe = probe_python_command()
    command_name, executable = probe.command, probe.executable
    if command_name is None or executable is None:
        return (
            CheckResult(
                name="Python runtime",
                status=FAIL,
                message="No python3 or python command was found on PATH.",
                fix="Install Python 3.10+ and ensure python3 or python is available on PATH.",
            ),
            None,
        )

    if probe.version is None:
        detail = probe.error or "version probe failed"
        return (
            CheckResult(
                name="Python runtime",
                status=FAIL,
                message=f"Could not query version via {command_name}: {detail}",
                fix="Ensure the selected Python command is executable and not blocked by shell aliases.",
            ),
            command_name,
        )

    version_text = probe.version
    try:
        major, minor, patch = (int(part) for part in version_text.split(".", 2))
    except ValueError:
        return (
            CheckResult(
                name="Python runtime",
                status=FAIL,
                message=f"Unexpected Python version format from {command_name}: {version_text!r}",
                fix="Use a standard CPython installation with semantic version output.",
            ),
            command_name,
        )

    if (major, minor) < (3, 10):
        return (
            CheckResult(
                name="Python runtime",
                status=FAIL,
                message=(
                    f"Python {major}.{minor}.{patch} found via {command_name} at {executable}; "
                    "Diagram Design requires Python >= 3.10."
                ),
                fix="Upgrade Python to 3.10+ and re-run /diagram-design:doctor.",
            ),
            command_name,
        )

    return (
        CheckResult(
            name="Python runtime",
            status=PASS,
            message=f"Python {major}.{minor}.{patch} found via {command_name} at {executable}.",
        ),
        command_name,
    )


def playwright_fix(
    host: str | None = None,
    channel: str | None = None,
    base: str = PLAYWRIGHT_PROVISION_HINT,
) -> str:
    """Compose the one-shot Playwright remediation for the resolved host/channel."""
    hints: list[str] = []
    host_hint = HOST_PLAYWRIGHT_HINTS.get(host or "")
    if host_hint:
        hints.append(host_hint)
    if channel == CHANNEL_MARKETPLACE:
        hints.append(
            "If PNG export still fails after a marketplace install, restart the "
            "session so the host reloads the plugin environment."
        )
    if not hints:
        return base
    return f"{base} ({' '.join(hints)})"


def check_playwright(
    python_cmd: str | None,
    host: str | None = None,
    channel: str | None = None,
    browser_channel: str | None = None,
    *,
    launch_timeout_ms: int = BROWSER_LAUNCH_TIMEOUT_MS,
    probe_timeout: float = BROWSER_PROBE_TIMEOUT_SECONDS,
) -> CheckResult:
    if python_cmd is None:
        return CheckResult(
            name="Playwright PNG export readiness",
            status=FAIL,
            message="Playwright check skipped because no Python command was available.",
            fix=playwright_fix(
                host,
                channel,
                "Provision an approved Playwright renderer after resolving Python, "
                "then re-run this check.",
            ),
        )

    import_probe = run_command([python_cmd, "-c", "import playwright"])
    if import_probe.returncode != 0:
        return CheckResult(
            name="Playwright PNG export readiness",
            status=WARN,
            message="Playwright package is not available in the active Python interpreter.",
            fix=playwright_fix(host, channel),
        )

    candidates: list[str | None] = (
        [browser_channel]
        if browser_channel is not None
        else [None, *SUPPORTED_BROWSER_CHANNELS]
    )
    prior_errors: list[tuple[str | None, str]] = []
    for candidate in candidates:
        spec = json.dumps({"channel": candidate, "timeout_ms": launch_timeout_ms})
        chromium_probe = run_command(
            [python_cmd, "-c", BROWSER_PROBE_SCRIPT, spec],
            timeout=probe_timeout,
        )
        if chromium_probe.returncode == 0:
            raw_stdout = chromium_probe.stdout.strip()
            try:
                payload = json.loads(raw_stdout)
            except json.JSONDecodeError:
                selected = candidate
                version = raw_stdout
            else:
                selected = payload.get("channel", candidate)
                version = str(payload.get("version") or "").strip()
            if selected is None:
                return CheckResult(
                    name="Playwright PNG export readiness",
                    status=PASS,
                    message=f"Playwright is installed and Chromium {version} launches for PNG export.",
                )
            if prior_errors:
                prior_summary = "; ".join(
                    f"{'default bundled Chromium' if ch is None else repr(ch)} failed: {err}"
                    for ch, err in prior_errors
                )
                message = (
                    f"Playwright is installed and installed browser channel {selected!r} ({version}) "
                    f"launches for PNG export (use --channel {selected} with export_png.py; "
                    f"{prior_summary})."
                )
            else:
                message = (
                    f"Playwright is installed and browser channel {selected!r} ({version}) "
                    f"launches for PNG export (use --channel {selected} with export_png.py)."
                )
            cleanup_failed = any(
                marker in err
                for _, err in prior_errors
                for marker in CLEANUP_FAILURE_MARKERS
            )
            if cleanup_failed:
                return CheckResult(
                    name="Playwright PNG export readiness",
                    status=WARN,
                    message=message,
                    fix=(
                        "Check for lingering browser probe processes from the timed-out launch, "
                        f"then re-run this check (or pass --channel {selected} directly)."
                    ),
                )
            return CheckResult(
                name="Playwright PNG export readiness",
                status=PASS,
                message=message,
            )

        err_detail = chromium_probe.stderr.strip() or (
            f"browser channel {candidate!r} could not be launched"
            if candidate is not None
            else "Chromium could not be launched"
        )
        prior_errors.append((candidate, err_detail))

    if browser_channel is not None:
        detail = prior_errors[0][1] if prior_errors else "browser could not be launched"
        return CheckResult(
            name="Playwright PNG export readiness",
            status=WARN,
            message=(
                f"Playwright is installed but browser channel {browser_channel!r} "
                f"is not ready: {detail}"
            ),
            fix=playwright_fix(
                host,
                channel,
                "Verify the requested browser channel is installed or provision an "
                "approved browser for the existing Playwright installation, then "
                "re-run this check.",
            ),
        )

    detail = "; ".join(
        f"{'default bundled Chromium' if ch is None else ch}: {err}"
        for ch, err in prior_errors
    ) or "Chromium could not be launched"

    return CheckResult(
        name="Playwright PNG export readiness",
        status=WARN,
        message=f"Playwright is installed but Chromium is not ready: {detail}",
        fix=playwright_fix(
            host,
            channel,
            "Provision an approved browser for the existing Playwright installation, "
            "or install a supported channel (msedge or chrome) and pass --channel "
            "to export_png.py, then re-run this check.",
        ),
    )


def detect_host(root: Path, environ: dict[str, str] | None = None) -> tuple[str | None, str]:
    """Best-effort host detection from environment markers, then install path."""
    env = os.environ if environ is None else environ
    for host, markers in HOST_ENV_MARKERS:
        for marker in markers:
            if env.get(marker):
                return host, f"environment variable {marker} is set"

    segments = [part.lower() for part in root.resolve().parts]
    for host, hint in HOST_PATH_HINTS:
        if any(hint in segment for segment in segments):
            return host, f"installation path contains {hint!r}"

    return None, "no host markers detected; pass --host to select a profile"


def host_plugin_cache_path(root: Path) -> str | None:
    """Return the host plugin path (for example `.claude/plugins`) holding root, if any."""
    parts = [part.lower() for part in root.resolve().parts]
    for index, part in enumerate(parts[:-1]):
        if part in HOST_PLUGIN_HOMES and parts[index + 1] == "plugins":
            return f"{part}/plugins"
    if "plugin-cache" in parts:
        return "plugin-cache"
    return None


def detect_install_channel(root: Path, host: str | None = None) -> tuple[str, str]:
    """Classify how this installation arrived: maintainer checkout, git, marketplace, or copy."""
    # Marketplace packages ship the repository root, maintainer markers included,
    # so a host plugin path wins over the maintainer and git branches.
    host_plugin_path = host_plugin_cache_path(root)
    if host_plugin_path is not None:
        return (
            CHANNEL_MARKETPLACE,
            f"installation path is under the host plugin directory {host_plugin_path!r}",
        )
    # Pi Git packages contain the full repository, including maintainer markers.
    # A checkout under a .pi path is that managed install. PI_SESSION_ID, PI_HOME,
    # and --host select only the host profile, so a marker-complete checkout
    # outside any .pi path stays maintainer-checkout.
    pi_hint = next(hint for name, hint in HOST_PATH_HINTS if name == "pi")
    pi_managed_git = (root / ".git").exists() and any(
        pi_hint in part.lower() for part in root.resolve().parts
    )
    if is_maintainer_checkout(root) and not pi_managed_git:
        return CHANNEL_MAINTAINER, "maintainer repository markers are present"
    if pi_managed_git:
        return CHANNEL_GIT, f"installation path contains {pi_hint!r} and .git metadata is present"
    if (root / ".git").exists():
        return CHANNEL_GIT, ".git metadata is present at the installation root"
    segments = {part.lower() for part in root.resolve().parts}
    marketplace_hits = sorted(segments & MARKETPLACE_PATH_SEGMENTS)
    if marketplace_hits:
        return (
            CHANNEL_MARKETPLACE,
            f"installation path contains marketplace cache segment {marketplace_hits[0]!r}",
        )
    return CHANNEL_COPIED, "no git metadata or marketplace cache path detected"


def update_recipe(host: str | None, channel: str | None) -> str:
    """Return the copy-pastable update/reinstall recipe for the resolved host/channel."""
    if channel == CHANNEL_MAINTAINER:
        return (
            "Maintainer checkout: update with `git pull` and re-run the "
            "CONTRIBUTING validation gates."
        )
    if channel == CHANNEL_MARKETPLACE:
        if host == "cowork":
            return (
                "Cowork updates flow through your organization's private mirror: "
                "merge a plugin version-bump PR to the mirror's default branch to "
                "trigger sync, then reinstall from the organization marketplace if "
                "the plugin is missing (README: Install -> Claude Cowork)."
            )
        if host == "codex":
            return (
                "Update with: codex plugin marketplace upgrade diagram-design, "
                "then start a new session."
            )
        return (
            "Update via /plugin -> Marketplaces -> diagram-design -> Enable "
            "auto-update, then run /reload-plugins when prompted. Reinstall with: "
            "/plugin install diagram-design@diagram-design."
        )
    if channel == CHANNEL_GIT:
        if host == "pi":
            return (
                "Update with: pi update --extensions, then run /reload in an open "
                "Pi session."
            )
        return (
            "Update with: git pull inside the installation checkout, then reload "
            "the skill in your host."
        )
    if host == "cursor":
        return (
            "Agent-installed copy: ask the agent to reinstall, or replace the "
            "copied skills/diagram-design directory from a newer checkout."
        )
    return (
        "Copied install: replace the skills/diagram-design directory from a newer "
        "checkout to update."
    )


def check_host_install_channel(
    host: str | None,
    host_evidence: str,
    channel: str,
    channel_evidence: str,
) -> CheckResult:
    host_label = host or "unknown"
    return CheckResult(
        name="Host profile and install channel",
        status=PASS,
        message=(
            f"Host profile: {host_label} ({host_evidence}). Install channel: "
            f"{channel} ({channel_evidence}). Update recipe: "
            f"{update_recipe(host, channel)}"
        ),
    )


def read_skill_metadata_version(root: Path) -> str | None:
    skill = resolve_skill_file(root)
    if skill is None:
        return None
    source = read_text_or_none(skill)
    if source is None:
        return None
    match = SKILL_VERSION_PATTERN.search(source)
    if match is None:
        return None
    return match.group(1)


def check_marketplace_version(
    root: Path,
    host: str | None,
    channel: str,
) -> CheckResult:
    name = "Marketplace plugin version alignment"
    if channel != CHANNEL_MARKETPLACE:
        return CheckResult(
            name=name,
            status=PASS,
            message=(
                f"Install channel is {channel}; marketplace version alignment is "
                "not applicable."
            ),
        )

    version = read_skill_metadata_version(root)
    if version is None:
        return CheckResult(
            name=name,
            status=WARN,
            message=(
                "Could not read metadata.version from the installed SKILL.md, so the "
                "installed plugin version cannot be checked."
            ),
            fix=update_recipe(host, channel),
        )

    plugin_version = read_plugin_manifest_version(root)
    if plugin_version is None:
        return CheckResult(
            name=name,
            status=PASS,
            message=(
                f"Installed SKILL.md metadata.version is {version} (MAJOR.MINOR only). "
                "No readable .claude-plugin/plugin.json version under the installation "
                "root, so compare the active plugin version your host reports (for "
                "example /plugin in Claude Code) by MAJOR.MINOR only; marketplace "
                "auto-update can lag until the session reloads."
            ),
        )

    if major_minor(plugin_version) != major_minor(version):
        return CheckResult(
            name=name,
            status=WARN,
            message=(
                f"Installed plugin manifest version {plugin_version} does not match "
                f"SKILL.md metadata.version {version} at MAJOR.MINOR, so this install "
                "is incomplete or mixed across releases."
            ),
            fix=update_recipe(host, channel),
        )

    return CheckResult(
        name=name,
        status=PASS,
        message=(
            f"Installed plugin manifest version is {plugin_version} (SKILL.md "
            f"metadata.version {version} matches at MAJOR.MINOR). Confirm the active "
            "plugin version your host reports (for example /plugin in Claude Code) "
            f"is {plugin_version} before debugging stale-behavior reports; "
            "marketplace auto-update can lag until the session reloads."
        ),
    )


def read_plugin_manifest_version(root: Path) -> str | None:
    """Return the full version from the installed .claude-plugin/plugin.json, if readable."""
    manifest = root / PLUGIN_MANIFEST_RELATIVE
    if not manifest.is_file():
        return None
    source = read_text_or_none(manifest)
    if source is None:
        return None
    try:
        payload = json.loads(source)
    except json.JSONDecodeError:
        return None
    version = payload.get("version") if isinstance(payload, dict) else None
    return version if isinstance(version, str) and version.strip() else None


def major_minor(version: str) -> str:
    return ".".join(version.strip().split(".")[:2])


def read_text_or_none(path: Path) -> str | None:
    """Read a UTF-8 file, returning None when it is unreadable or not valid UTF-8."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def parse_git_config(source: str) -> dict[tuple[str, str | None], dict[str, str]]:
    """Parse .git/config into {(section, subsection): {key: value}}; last value wins."""
    sections: dict[tuple[str, str | None], dict[str, str]] = {}
    current: dict[str, str] | None = None
    for raw in source.splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        header = re.match(r'^\[\s*([A-Za-z0-9.-]+)(?:\s+"((?:[^"\\]|\\.)*)")?\s*\]', line)
        if header:
            section = header.group(1).lower()
            subsection = header.group(2)
            if subsection is None and "." in section:
                section, _, subsection = section.partition(".")
            current = sections.setdefault((section, subsection), {})
            continue
        if current is None:
            continue
        key, sep, value = line.partition("=")
        current[key.strip().lower()] = parse_git_config_value(value) if sep else "true"
    return sections


GIT_CONFIG_ESCAPES = {"n": "\n", "t": "\t", "b": "\b", '"': '"', "\\": "\\"}


def parse_git_config_value(raw: str) -> str:
    """Decode one git config value the way git reads it.

    Double quotes are removed, an unquoted # or ; starts a comment, the
    escapes \\n, \\t, \\b, \\" and \\\\ are decoded, unquoted whitespace is
    trimmed at the ends and collapsed to one space inside, so
    `remote = "upstream" # note` reads as upstream.
    """
    out: list[str] = []
    in_quote = False
    pending_space = False
    i = 0
    while i < len(raw):
        ch = raw[i]
        if not in_quote and ch.isspace():
            pending_space = bool(out)
            i += 1
            continue
        if not in_quote and ch in "#;":
            break
        if pending_space:
            out.append(" ")
            pending_space = False
        if ch == "\\" and i + 1 < len(raw):
            out.append(GIT_CONFIG_ESCAPES.get(raw[i + 1], raw[i + 1]))
            i += 2
            continue
        if ch == '"':
            in_quote = not in_quote
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def git_dirs(root: Path) -> tuple[Path, Path] | None:
    """Return (git dir, common dir) for the checkout at root.

    A plain checkout keeps both in root/.git. A linked worktree (git worktree
    add) or a submodule has a .git file whose `gitdir:` line points at its own
    git dir, which holds HEAD; a `commondir` file there points at the shared
    directory that holds config. Returns None when .git is missing, or is a
    file that cannot be read or does not name an existing git dir.
    """
    dotgit = root / ".git"
    if dotgit.is_dir():
        return (dotgit, dotgit)
    if not dotgit.is_file():
        return None
    source = read_text_or_none(dotgit)
    if source is None:
        return None
    pointer = source.strip()
    if not pointer.startswith("gitdir:"):
        return None
    git_dir = Path(pointer.removeprefix("gitdir:").strip())
    if not git_dir.is_absolute():
        git_dir = root / git_dir
    if not git_dir.is_dir():
        return None
    common_dir = git_dir
    commondir_file = git_dir / "commondir"
    if commondir_file.is_file():
        common = read_text_or_none(commondir_file)
        if common is None or not common.strip():
            return None
        common_dir = Path(common.strip())
        if not common_dir.is_absolute():
            common_dir = git_dir / common_dir
        if not common_dir.is_dir():
            return None
    return (git_dir, common_dir)


def git_install_remote_url(root: Path) -> tuple[str, str | None] | None:
    """Return (remote name, URL) for the remote the install updates from.

    That is the current branch's configured remote (branch.<name>.remote),
    falling back to origin for a detached HEAD or a branch with no upstream.
    Other remotes, such as a public upstream kept beside a private mirror,
    are ignored. Linked worktrees are followed to their shared config, plus
    config.worktree when extensions.worktreeConfig is on. URL is
    None when there is no .git or no such remote; returns None when the git
    config or HEAD is unreadable, or a .git file cannot be followed.
    """
    dotgit = root / ".git"
    if not dotgit.exists():
        return ("origin", None)
    dirs = git_dirs(root)
    if dirs is None:
        return None
    git_dir, common_dir = dirs
    config = common_dir / "config"
    if not config.is_file():
        if dotgit.is_dir():
            return ("origin", None)
        return None
    source = read_text_or_none(config)
    if source is None:
        return None
    sections = parse_git_config(source)
    worktree_config = git_dir / "config.worktree"
    if (
        sections.get(("extensions", None), {}).get("worktreeconfig", "").lower()
        in ("true", "yes", "on", "1")
        and worktree_config.is_file()
    ):
        worktree_source = read_text_or_none(worktree_config)
        if worktree_source is None:
            return None
        for key, values in parse_git_config(worktree_source).items():
            sections.setdefault(key, {}).update(values)
    remote_name = "origin"
    if (git_dir / "HEAD").is_file():
        head = git_head_ref(root)
        if head is None:
            return None
        if head.startswith("ref: refs/heads/"):
            branch = head.removeprefix("ref: refs/heads/")
            configured = sections.get(("branch", branch), {}).get("remote")
            if configured and configured != ".":
                remote_name = configured
    url = sections.get(("remote", remote_name), {}).get("url")
    return (remote_name, url)


def redact_remote_url(url: str) -> str:
    """Drop userinfo (user:token@) from a URL remote so reports never carry credentials."""
    return re.sub(r"^([A-Za-z][A-Za-z0-9+.-]*://)[^/]*@", r"\1", url)


def git_head_ref(root: Path) -> str | None:
    dirs = git_dirs(root)
    if dirs is None:
        return None
    head = dirs[0] / "HEAD"
    if not head.is_file():
        return None
    source = read_text_or_none(head)
    if source is None:
        return None
    return source.strip()


def check_pi_install_pinning(root: Path, host: str | None, channel: str) -> CheckResult:
    name = "Pi install pinning"
    if host != "pi":
        return CheckResult(
            name=name,
            status=PASS,
            message=(
                "Host profile is not pi; the unpinned-ref check only applies to Pi "
                "git installs (run with --host pi to force it)."
            ),
        )
    if channel != CHANNEL_GIT:
        return CheckResult(
            name=name,
            status=PASS,
            message=(
                f"Install channel is {channel}, not a git checkout; the "
                "unpinned-ref check is not applicable."
            ),
        )

    head = git_head_ref(root)
    if head is None:
        return CheckResult(
            name=name,
            status=WARN,
            message="Could not read .git/HEAD to determine whether the Pi install is pinned.",
            fix=(
                "Reinstall from a readable git checkout, or pin a tag or commit "
                "before pi install."
            ),
        )

    if head.startswith("ref: refs/heads/"):
        branch = head.removeprefix("ref: refs/heads/")
        return CheckResult(
            name=name,
            status=WARN,
            message=(
                f"Pi install tracks the unpinned git branch {branch!r}; "
                "pi update --extensions moves it to whatever that branch points at, "
                "which can change behavior between sessions."
            ),
            fix=(
                "Pin for reproducibility: check out a release tag or commit in the "
                "package checkout before pi install, or review upstream changes "
                "before running pi update --extensions."
            ),
        )

    return CheckResult(
        name=name,
        status=PASS,
        message="Pi install is pinned to a fixed git ref (detached tag or commit).",
    )


def check_cowork_mirror(root: Path, host: str | None, channel: str) -> CheckResult:
    name = "Cowork organization mirror"
    mirror_fix = (
        "Mirror the public repository into a private or internal repository owned "
        "by your organization, add it via Organization settings -> Plugins -> Add "
        "plugin -> GitHub, enable Sync automatically, and install Diagram Design "
        "from the resulting organization marketplace (README: Install -> Claude "
        "Cowork)."
    )
    if host != "cowork":
        return CheckResult(
            name=name,
            status=PASS,
            message=(
                "Host profile is not cowork; the organization-mirror check only "
                "applies to Cowork (run with --host cowork to force it)."
            ),
        )

    if resolve_skill_file(root) is None:
        return CheckResult(
            name=name,
            status=FAIL,
            message=(
                "Cowork could not resolve the installed skill (no SKILL.md under "
                "the installation root). Cowork organization marketplaces require "
                "a private or internal mirror of this public repository; without "
                "one, skill resolution fails after install."
            ),
            fix=mirror_fix,
        )

    install_remote = git_install_remote_url(root)
    if install_remote is None:
        return CheckResult(
            name=name,
            status=WARN,
            message=(
                "Could not read .git/config or .git/HEAD (or follow a worktree .git file) "
                "to determine whether this "
                "Cowork install points directly at the public repository."
            ),
            fix=mirror_fix,
        )
    remote_name, remote_url = install_remote
    if remote_url is not None and PUBLIC_REPO_SLUG in remote_url:
        return CheckResult(
            name=name,
            status=WARN,
            message=(
                f"This Cowork install updates from its {remote_name!r} remote, which "
                "points directly at the public repository "
                f"({redact_remote_url(remote_url)}). Organization marketplaces require a "
                "private or internal mirror, so updates will not sync through "
                "Cowork from this remote."
            ),
            fix=mirror_fix,
        )

    return CheckResult(
        name=name,
        status=PASS,
        message=(
            "Skill resolves under Cowork and the install does not point directly "
            "at the public repository."
        ),
    )


def is_maintainer_checkout(root: Path) -> bool:
    """Return whether root is a source checkout with maintainer-only surfaces."""
    return all((root / marker).is_file() for marker in MAINTAINER_MARKERS)


def resolve_skill_file(root: Path) -> Path | None:
    """Find SKILL.md in either a repository/plugin root or standalone skill root."""
    repository_skill = root / SKILL_RELATIVE
    if repository_skill.is_file():
        return repository_skill
    standalone_skill = root / "SKILL.md"
    if standalone_skill.is_file():
        return standalone_skill
    return None


def check_expected_scripts(root: Path) -> CheckResult:
    if not is_maintainer_checkout(root):
        return CheckResult(
            name="Expected script presence",
            status=PASS,
            message="Installed-skill mode detected; maintainer-only repository scripts are not required.",
        )

    missing = [path.as_posix() for path in EXPECTED_SCRIPTS if not (root / path).is_file()]
    if missing:
        return CheckResult(
            name="Expected script presence",
            status=FAIL,
            message="Missing required script(s): " + ", ".join(missing),
            fix="Restore missing scripts from the repository root and re-run diagnostics.",
        )
    return CheckResult(
        name="Expected script presence",
        status=PASS,
        message=f"All required scripts are present ({len(EXPECTED_SCRIPTS)} checked).",
    )


def check_routing_surfaces(root: Path) -> CheckResult:
    if not is_maintainer_checkout(root):
        return CheckResult(
            name="Plugin wiring surfaces",
            status=PASS,
            message="Installed-skill mode detected; maintainer command/prompt wiring is not required.",
        )

    missing_files: list[str] = []
    mismatched: list[str] = []

    for relative_path, reference in ROUTING_SURFACES.items():
        path = root / relative_path
        if not path.is_file():
            missing_files.append(relative_path.as_posix())
            continue
        source = path.read_text(encoding="utf-8")
        if reference not in source:
            mismatched.append(f"{relative_path.as_posix()} -> {reference}")

    if missing_files or mismatched:
        issues: list[str] = []
        if missing_files:
            issues.append("missing files: " + ", ".join(missing_files))
        if mismatched:
            issues.append("reference mismatches: " + ", ".join(mismatched))
        return CheckResult(
            name="Plugin wiring surfaces",
            status=FAIL,
            message="; ".join(issues),
            fix="Ensure each command/prompt file exists and routes to the matching references/*.md file.",
        )

    return CheckResult(
        name="Plugin wiring surfaces",
        status=PASS,
        message=f"All command/prompt routing surfaces are present and wired ({len(ROUTING_SURFACES)} checked).",
    )


def check_common_path_mistakes(
    root: Path,
    cwd: Path,
    host: str | None = None,
    channel: str | None = None,
) -> CheckResult:
    warnings: list[str] = []
    fixes: list[str] = []

    if resolve_skill_file(root) is None:
        warnings.append(
            "Diagram Design SKILL.md was not found under the resolved installation root."
        )
        skill_fix = "Reinstall or update Diagram Design, then run the doctor again."
        if channel is not None:
            skill_fix += " " + update_recipe(host, channel)
        fixes.append(skill_fix)

    if platform.system().lower().startswith("win") and " " in str(cwd):
        warnings.append(
            "Path contains spaces on Windows; unquoted shell examples can fail for import/export commands."
        )
        fixes.append('Use quoted paths, e.g. "C:/path with spaces/diagram.html".')

    if not warnings:
        return CheckResult(
            name="Common path mistakes",
            status=PASS,
            message="No common path mistakes were detected.",
        )

    return CheckResult(
        name="Common path mistakes",
        status=WARN,
        message=" ".join(warnings),
        fix=" ".join(fixes),
    )


def summarize(checks: list[CheckResult], strict: bool) -> tuple[str, dict[str, int], int]:
    counts = {PASS: 0, WARN: 0, FAIL: 0}
    for check in checks:
        counts[check.status] += 1

    if counts[FAIL] > 0:
        status = "FAIL"
    elif counts[WARN] > 0:
        status = "WARN"
    else:
        status = "PASS"

    exit_code = 0
    if counts[FAIL] > 0:
        exit_code = 1
    elif strict and counts[WARN] > 0:
        exit_code = 1

    return status, counts, exit_code


def print_report(
    checks: list[CheckResult],
    strict: bool,
    emit_json: bool,
    host: str | None = None,
    channel: str | None = None,
) -> int:
    status, counts, exit_code = summarize(checks, strict)
    print(
        f"Doctor summary: {status} ({counts[PASS]} pass, {counts[WARN]} warn, {counts[FAIL]} fail)"
    )

    markers = {PASS: "PASS", WARN: "WARN", FAIL: "FAIL"}
    for check in checks:
        print(f"[{markers[check.status]}] {check.name}: {check.message}")

    needs_next_actions = counts[WARN] > 0 or counts[FAIL] > 0
    if needs_next_actions:
        print("\nNext actions")
        for check in checks:
            if check.status in (WARN, FAIL) and check.fix:
                print(f"- {check.fix}")

    if emit_json:
        payload = {
            "status": status,
            "counts": counts,
            "checks": [asdict(check) for check in checks],
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "strict": strict,
            "host": host or "unknown",
            "install_channel": channel or "unknown",
            "platform": {
                "system": platform.system(),
                "release": platform.release(),
                "python": sys.version.split()[0],
                "cwd": str(Path.cwd()),
                "root": str(ROOT),
            },
        }
        print(json.dumps(payload, indent=2))

    return exit_code


def run_doctor(
    root: Path,
    cwd: Path,
    strict: bool,
    emit_json: bool,
    host_arg: str = AUTO_HOST,
    browser_channel: str | None = None,
) -> int:
    if host_arg == AUTO_HOST:
        host, host_evidence = detect_host(root)
    else:
        host, host_evidence = host_arg, "selected via --host"
    channel, channel_evidence = detect_install_channel(root, host)

    checks: list[CheckResult] = []

    python_check, python_cmd = check_python_runtime()
    checks.append(python_check)
    checks.append(check_playwright(python_cmd, host, channel, browser_channel=browser_channel))
    checks.append(check_host_install_channel(host, host_evidence, channel, channel_evidence))
    checks.append(check_expected_scripts(root))
    checks.append(check_routing_surfaces(root))
    checks.append(check_marketplace_version(root, host, channel))
    checks.append(check_pi_install_pinning(root, host, channel))
    checks.append(check_cowork_mirror(root, host, channel))
    checks.append(check_common_path_mistakes(root, cwd, host, channel))

    return print_report(checks, strict, emit_json, host, channel)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run one-shot Diagram Design environment diagnostics."
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Treat warnings as failures.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON report after the human summary.",
    )
    parser.add_argument(
        "--host",
        choices=(AUTO_HOST, *HOST_PROFILES),
        default=AUTO_HOST,
        help=(
            "Host profile to diagnose against (default: auto-detect from "
            "environment markers and installation path)."
        ),
    )
    parser.add_argument(
        "--channel",
        default=None,
        help=(
            "Explicit installed Chromium browser channel to probe for PNG export "
            "(e.g. msedge or chrome). When omitted, probes bundled Chromium first "
            "and falls back to supported installed channels (msedge, chrome)."
        ),
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    root = ROOT
    cwd = Path.cwd()
    return run_doctor(root, cwd, args.strict, args.json, args.host, browser_channel=args.channel)


if __name__ == "__main__":
    raise SystemExit(main())
