#!/usr/bin/env python3
"""Adversarial tests for verify-doctor.py."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
VERIFY = ROOT / "scripts" / "verify-doctor.py"


def load_verify_module():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("diagram_design_verify_doctor", VERIFY)
    if spec is None or spec.loader is None:
        raise AssertionError("could not load verify-doctor.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def touch(path: Path, content: str = "placeholder\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def seed_repo(module, root: Path) -> None:
    touch(root / "skills/diagram-design/SKILL.md", "# Skill\n")
    for relative in module.MAINTAINER_MARKERS:
        touch(root / relative)
    for relative in module.EXPECTED_SCRIPTS:
        touch(root / relative)
    for relative, reference in module.ROUTING_SURFACES.items():
        touch(root / relative, f"Routes to {reference}.\n")


class FakeCompletedProcess:
    """Just enough of subprocess.CompletedProcess for the probe to read."""

    def __init__(self, returncode: int, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


@contextlib.contextmanager
def fake_python_path(module, resolved: dict[str, str], responses: dict[str, object]):
    """Pretend PATH resolves `resolved` and each interpreter answers `responses`."""
    real_which, real_run = module.shutil.which, module.run_command
    module.shutil.which = lambda name: resolved.get(name)
    module.run_command = lambda command: responses[command[0]]
    try:
        yield
    finally:
        module.shutil.which, module.run_command = real_which, real_run


def expect_status(check, status: str, needle: str) -> None:
    if check.status != status or needle not in check.message:
        raise AssertionError(
            f"expected ({status}, contains {needle!r}); got ({check.status}, {check.message!r})"
        )


def check_full_git_installs(verify, root: Path) -> None:
    for name, host_arg, environ, expected_channel in (
        # Marker-complete checkout outside any .pi path. A Pi session marker
        # selects the host profile only; the channel stays maintainer-checkout.
        (
            "maintainer-pi-session",
            verify.AUTO_HOST,
            {"PI_SESSION_ID": "test"},
            verify.CHANNEL_MAINTAINER,
        ),
        (
            "maintainer-pi-home",
            verify.AUTO_HOST,
            {"PI_HOME": "/tmp/pi-home"},
            verify.CHANNEL_MAINTAINER,
        ),
        (".pi/agent/git/diagram-design", verify.AUTO_HOST, {}, verify.CHANNEL_GIT),
        ("maintainer", verify.AUTO_HOST, {}, verify.CHANNEL_MAINTAINER),
        ("maintainer-host-pi", "pi", {}, verify.CHANNEL_MAINTAINER),
    ):
        install_root = root / name
        seed_repo(verify, install_root)
        for head in ("ref: refs/heads/main", "0123456789abcdef0123456789abcdef01234567"):
            touch(install_root / ".git/HEAD", head + "\n")
            # Isolate machine readiness while exercising host resolution, channel
            # detection, pinning, and reporting together on a full repository.
            report = io.StringIO()
            with (
                patch.dict(verify.os.environ, environ, clear=True),
                patch.object(
                    verify, "check_python_runtime",
                    return_value=(verify.CheckResult("Python", verify.PASS, "ready"), "python3"),
                ),
                patch.object(
                    verify, "check_playwright",
                    return_value=verify.CheckResult("Playwright", verify.PASS, "ready"),
                ),
                contextlib.redirect_stdout(report),
            ):
                exit_code = verify.run_doctor(
                    install_root, install_root, strict=True, emit_json=True, host_arg=host_arg
                )
            output = report.getvalue()
            pi_managed = expected_channel == verify.CHANNEL_GIT
            session_pi = any(environ.get(marker) for marker in ("PI_SESSION_ID", "PI_HOME"))
            unpinned = head.startswith("ref:")
            expected_exit = 1 if pi_managed and unpinned else 0
            if exit_code != expected_exit:
                raise AssertionError(f"{name}: expected exit {expected_exit}; got {exit_code}: {output}")
            needles = [f'"install_channel": "{expected_channel}"']
            if pi_managed:
                needles.extend([
                    '"host": "pi"',
                    "pi update --extensions",
                    "unpinned git branch" if unpinned else "pinned to a fixed git ref",
                ])
                if "git pull" in output or "unpinned-ref check is not applicable" in output:
                    raise AssertionError(f"{name}: Pi-managed install received maintainer guidance: {output}")
            else:
                needles.append("git pull")
                if host_arg == "pi" or session_pi:
                    needles.extend(['"host": "pi"', "unpinned-ref check is not applicable"])
                    if "pi update --extensions" in output or "unpinned git branch" in output:
                        raise AssertionError(
                            f"{name}: maintainer checkout received Pi install guidance: {output}"
                        )
                else:
                    needles.append("Host profile is not pi")
            for needle in needles:
                if needle not in output:
                    raise AssertionError(f"{name}: report missing {needle!r}: {output}")
    print(
        "OK: Pi-managed installs classify from the .pi path only; "
        "marker-complete checkouts stay maintainer-checkout under PI_SESSION_ID, PI_HOME, and --host pi"
    )


def ready_timeout_probe(module, command: list[str], child_marker: Path):
    """Separate fixture startup from the unchanged short cleanup wait."""
    real_popen = module.subprocess.Popen
    ready_at, child_pid, setup_error = None, None, None

    def fixture_popen(probe_command, **kwargs):
        setup_deadline = time.monotonic() + 5
        process = real_popen(probe_command, **kwargs)
        if probe_command != command:
            return process  # e.g. Windows taskkill during owned-tree cleanup
        real_wait = process.wait
        setup_checked = False

        def wait_after_ready(timeout=None):
            nonlocal setup_checked, ready_at, child_pid, setup_error
            if setup_checked:
                return real_wait(timeout=timeout)
            setup_checked = True
            while time.monotonic() < setup_deadline:
                try:
                    pid = int(child_marker.read_text())
                except (OSError, ValueError):
                    pid = 0  # the file may not exist yet or still be written
                if pid > 0:
                    child_pid, ready_at = pid, time.monotonic()
                    return real_wait(timeout=timeout)
                if process.poll() is not None:
                    setup_error = f"parent exited {process.returncode} before writing a child PID"
                    break
                time.sleep(0.01)
            if setup_error is None:
                setup_error = "child PID was not ready within the separate 5-second startup budget"
            # Enter the real verifier's owned-tree cleanup even when setup
            # failed; never raise out of it with a freshly spawned tree alive.
            raise subprocess.TimeoutExpired(command, timeout)

        process.wait = wait_after_ready
        return process

    module.subprocess.Popen = fixture_popen
    try:
        result = module.run_command(command, timeout=0.5)
    finally:
        module.subprocess.Popen = real_popen
    if setup_error is not None:
        raise AssertionError(f"Cleanup fixture setup failed: {setup_error}; {result.stderr}")
    if ready_at is None or child_pid is None:
        raise AssertionError("Cleanup fixture did not reach the readiness handshake")
    return result, child_pid, time.monotonic() - ready_at


def main() -> int:
    verify = load_verify_module()

    with tempfile.TemporaryDirectory(prefix="verify-doctor-") as temp_dir:
        root = Path(temp_dir)
        seed_repo(verify, root)

        check = verify.check_expected_scripts(root)
        expect_status(check, verify.PASS, "All required scripts are present")
        print("OK: expected scripts pass when all are present")

        missing = root / verify.EXPECTED_SCRIPTS[0]
        missing.unlink()
        check = verify.check_expected_scripts(root)
        expect_status(check, verify.FAIL, "Missing required script")
        print("OK: missing expected script fails")
        touch(missing)

        check = verify.check_routing_surfaces(root)
        expect_status(check, verify.PASS, "routing surfaces")
        print("OK: routing surfaces pass when all are wired")

        broken_surface = root / next(iter(verify.ROUTING_SURFACES.keys()))
        broken_surface.write_text("stale standalone instructions\n", encoding="utf-8")
        check = verify.check_routing_surfaces(root)
        expect_status(check, verify.FAIL, "reference mismatches")
        print("OK: routing mismatch fails")

        check = verify.check_common_path_mistakes(root, root)
        if check.status not in (verify.PASS, verify.WARN):
            raise AssertionError(f"unexpected common path status: {check.status}")
        print("OK: common path check returns non-fail in normal repository roots")

        installed_root = root / "installed-skill"
        touch(installed_root / "SKILL.md", "# Installed skill\n")
        unrelated_project = root / "user-project"
        unrelated_project.mkdir()
        if verify.is_maintainer_checkout(installed_root):
            raise AssertionError("standalone skill was misidentified as a maintainer checkout")
        for installed_check in (
            verify.check_expected_scripts(installed_root),
            verify.check_routing_surfaces(installed_root),
            verify.check_common_path_mistakes(installed_root, unrelated_project),
        ):
            if installed_check.status != verify.PASS:
                raise AssertionError(
                    "healthy installed skill outside the maintainer repository did not pass: "
                    f"{installed_check}"
                )
        print("OK: installed skill in an arbitrary user project does not require maintainer files")

        # A name on PATH is not an interpreter. Windows ships a `python3` App
        # Execution Alias that exits non-zero with a Microsoft Store prompt, so
        # the probe has to fall through to `python` rather than report that a
        # perfectly healthy machine has no usable Python.
        alias_path = r"C:\Users\dev\AppData\Local\Microsoft\WindowsApps\python3.exe"
        real_path = r"C:\Program Files\Python312\python.exe"
        store_alias = FakeCompletedProcess(
            9009,
            stderr=(
                "Python was not found; run without arguments to install from the "
                "Microsoft Store, or disable this shortcut from Settings"
            ),
        )
        working_python = FakeCompletedProcess(0, stdout="3.12.9\n")

        with fake_python_path(
            verify,
            {"python3": alias_path, "python": real_path},
            {"python3": store_alias, "python": working_python},
        ):
            check, python_cmd = verify.check_python_runtime()
            expect_status(check, verify.PASS, "Python 3.12.9 found via python")
            if python_cmd != "python":
                raise AssertionError(f"expected downstream checks to use python, got {python_cmd!r}")
            probe = verify.probe_python_command()
            if (probe.command, probe.version) != ("python", "3.12.9"):
                raise AssertionError(f"probe did not fall through a non-running python3: {probe}")
        print("OK: a python3 that cannot report its version falls through to python")

        # When nothing on PATH runs, the failure still names the first candidate
        # tried and carries that interpreter's own stderr.
        with fake_python_path(
            verify,
            {"python3": alias_path, "python": alias_path},
            {"python3": store_alias, "python": store_alias},
        ):
            check, python_cmd = verify.check_python_runtime()
            expect_status(check, verify.FAIL, "Could not query version via python3")
            if "Microsoft Store" not in check.message:
                raise AssertionError("probe failure dropped the interpreter's own stderr")
            # That FAIL still hands a command name downstream, so the Playwright
            # check runs against an interpreter already known not to answer.
            expect_status(
                verify.check_playwright(python_cmd),
                verify.WARN,
                "Playwright package is not available",
            )
        print("OK: no runnable interpreter still fails, naming the first candidate")

        # Some names on PATH cannot be launched at all rather than exiting
        # non-zero. A directory stands in for the broken alias or dangling
        # symlink: spawning it raises OSError on every platform we support.
        launch_failure = verify.run_command([str(root), "-c", verify.VERSION_PROBE])
        if launch_failure.returncode == 0 or not launch_failure.stderr:
            raise AssertionError(
                f"unlaunchable command did not report a failure: {launch_failure}"
            )
        print("OK: a command that cannot be launched is reported, not raised")

        # And that reported shape has to fall through like any other dud, or the
        # doctor dies on the candidate this fallback exists to survive.
        with fake_python_path(
            verify,
            {"python3": alias_path, "python": real_path},
            {
                "python3": FakeCompletedProcess(1, stderr=str(launch_failure.stderr)),
                "python": working_python,
            },
        ):
            probe = verify.probe_python_command()
            if (probe.command, probe.version) != ("python", "3.12.9"):
                raise AssertionError(f"a python3 that cannot be launched did not fall through: {probe}")
        print("OK: a python3 that cannot be launched falls through to python")

        # No interpreter on PATH at all remains a hard failure.
        with fake_python_path(verify, {}, {}):
            check, python_cmd = verify.check_python_runtime()
            expect_status(check, verify.FAIL, "No python3 or python command was found")
            if python_cmd is not None:
                raise AssertionError(f"expected no python command, got {python_cmd!r}")
        print("OK: an empty PATH fails without naming a command")
        host, evidence = verify.detect_host(installed_root, environ={"CLAUDECODE": "1"})
        if host != "claude-code" or "CLAUDECODE" not in evidence:
            raise AssertionError(f"expected claude-code from env marker; got {host} ({evidence})")
        host, _ = verify.detect_host(
            installed_root, environ={"COWORK_SESSION_ID": "abc", "CLAUDECODE": "1"}
        )
        if host != "cowork":
            raise AssertionError(f"cowork markers must outrank claude-code; got {host}")
        host, evidence = verify.detect_host(
            root / ".cursor" / "skills" / "diagram-design", environ={}
        )
        if host != "cursor":
            raise AssertionError(f"expected cursor from path hint; got {host} ({evidence})")
        host, _ = verify.detect_host(installed_root, environ={})
        if host is not None:
            raise AssertionError(f"expected unknown host without markers; got {host}")
        print("OK: host detection honors env markers, precedence, and path hints")

        channel, _ = verify.detect_install_channel(root)
        if channel != verify.CHANNEL_MAINTAINER:
            raise AssertionError(f"seeded repo should be maintainer-checkout; got {channel}")
        git_root = root / "git-install"
        touch(git_root / "SKILL.md", "# Installed skill\n")
        (git_root / ".git").mkdir(parents=True)
        channel, _ = verify.detect_install_channel(git_root)
        if channel != verify.CHANNEL_GIT:
            raise AssertionError(f"git metadata should classify as git channel; got {channel}")
        marketplace_root = root / "plugins" / "diagram-design"
        touch(marketplace_root / "SKILL.md", '# Skill\nmetadata:\n  version: "2.6"\n')
        channel, _ = verify.detect_install_channel(marketplace_root)
        if channel != verify.CHANNEL_MARKETPLACE:
            raise AssertionError(f"plugin cache path should classify as marketplace; got {channel}")
        channel, _ = verify.detect_install_channel(installed_root)
        if channel != verify.CHANNEL_COPIED:
            raise AssertionError(f"plain copy should classify as copied; got {channel}")
        # The marketplace packages the repository root, so a cached package
        # carries every maintainer marker (and, for marketplace clones, .git).
        for cached in (
            root / ".claude" / "plugins" / "cache" / "diagram-design" / "diagram-design" / "2.6.165",
            root / ".claude" / "plugins" / "marketplaces" / "diagram-design",
        ):
            seed_repo(verify, cached)
            (cached / ".git").mkdir(parents=True, exist_ok=True)
            channel, evidence = verify.detect_install_channel(cached)
            if channel != verify.CHANNEL_MARKETPLACE or ".claude/plugins" not in evidence:
                raise AssertionError(
                    f"marker-complete package under .claude/plugins should be marketplace; got {channel} ({evidence})"
                )
        print("OK: install channel detection covers maintainer/git/marketplace/copied, marker-complete marketplace packages included")
        check_full_git_installs(verify, root)

        for host_name, channel_name, needle in (
            ("pi", verify.CHANNEL_GIT, "pi update --extensions"),
            ("cowork", verify.CHANNEL_MARKETPLACE, "mirror"),
            ("codex", verify.CHANNEL_MARKETPLACE, "codex plugin marketplace upgrade"),
            ("claude-code", verify.CHANNEL_MARKETPLACE, "/plugin install diagram-design@diagram-design"),
            ("cursor", verify.CHANNEL_COPIED, "newer checkout"),
        ):
            recipe = verify.update_recipe(host_name, channel_name)
            if needle not in recipe:
                raise AssertionError(
                    f"update recipe for ({host_name}, {channel_name}) missing {needle!r}: {recipe}"
                )
        print("OK: update recipes match each host/channel pair")

        fix = verify.playwright_fix(None, None)
        if fix != verify.PLAYWRIGHT_PROVISION_HINT:
            raise AssertionError(f"bare playwright fix must be the provisioning hint: {fix}")
        fix = verify.playwright_fix("claude-code", verify.CHANNEL_MARKETPLACE)
        for needle in (verify.PLAYWRIGHT_PROVISION_HINT, "/reload-plugins", "restart the"):
            if needle not in fix:
                raise AssertionError(f"host-aware playwright fix missing {needle!r}: {fix}")
        for host_name in (None, *verify.HOST_PLAYWRIGHT_HINTS):
            text = verify.playwright_fix(host_name, verify.CHANNEL_MARKETPLACE)
            if "pip install" in text or "playwright install" in text:
                raise AssertionError(f"playwright fix must not carry an install command: {text}")
        print("OK: playwright fix keeps the provisioning wording and gains host-specific one-shot hints")

        check = verify.check_marketplace_version(marketplace_root, "claude-code", verify.CHANNEL_MARKETPLACE)
        expect_status(check, verify.PASS, "MAJOR.MINOR only")
        touch(marketplace_root / ".claude-plugin" / "plugin.json", '{"version": "2.6.136"}\n')
        check = verify.check_marketplace_version(marketplace_root, "claude-code", verify.CHANNEL_MARKETPLACE)
        expect_status(check, verify.PASS, "is 2.6.136 before debugging")
        touch(marketplace_root / ".claude-plugin" / "plugin.json", '{"version": "2.5.9"}\n')
        check = verify.check_marketplace_version(marketplace_root, "claude-code", verify.CHANNEL_MARKETPLACE)
        expect_status(check, verify.WARN, "does not match")
        touch(marketplace_root / ".claude-plugin" / "plugin.json", '{"version": "2.6.136"}\n')
        versionless_root = root / "plugins" / "versionless"
        touch(versionless_root / "SKILL.md", "# Skill without metadata\n")
        check = verify.check_marketplace_version(
            versionless_root, "claude-code", verify.CHANNEL_MARKETPLACE
        )
        expect_status(check, verify.WARN, "metadata.version")
        undecodable_root = root / "plugins" / "undecodable"
        undecodable_root.mkdir(parents=True)
        (undecodable_root / "SKILL.md").write_bytes(b"metadata:\n  version: \xff\xfe\n")
        check = verify.check_marketplace_version(
            undecodable_root, "claude-code", verify.CHANNEL_MARKETPLACE
        )
        expect_status(check, verify.WARN, "metadata.version")
        check = verify.check_marketplace_version(root, None, verify.CHANNEL_MAINTAINER)
        expect_status(check, verify.PASS, "not applicable")
        print("OK: marketplace version alignment uses the full manifest version, compares SKILL.md at MAJOR.MINOR, warns on missing or undecodable metadata, and skips non-marketplace")

        touch(git_root / ".git" / "HEAD", "ref: refs/heads/main\n")
        check = verify.check_pi_install_pinning(git_root, "pi", verify.CHANNEL_GIT)
        expect_status(check, verify.WARN, "unpinned git branch")
        touch(git_root / ".git" / "HEAD", "0123456789abcdef0123456789abcdef01234567\n")
        check = verify.check_pi_install_pinning(git_root, "pi", verify.CHANNEL_GIT)
        expect_status(check, verify.PASS, "pinned")
        (git_root / ".git" / "HEAD").write_bytes(b"ref: refs/heads/\xff\n")
        check = verify.check_pi_install_pinning(git_root, "pi", verify.CHANNEL_GIT)
        expect_status(check, verify.WARN, "Could not read .git/HEAD")
        touch(git_root / ".git" / "HEAD", "0123456789abcdef0123456789abcdef01234567\n")
        check = verify.check_pi_install_pinning(git_root, "claude-code", verify.CHANNEL_GIT)
        expect_status(check, verify.PASS, "not pi")
        check = verify.check_pi_install_pinning(marketplace_root, "pi", verify.CHANNEL_MARKETPLACE)
        expect_status(check, verify.PASS, "not applicable")
        print("OK: Pi pinning warns on branch refs or an unreadable HEAD and passes on pinned or non-git installs")

        missing_skill_root = root / "cowork-broken"
        missing_skill_root.mkdir()
        check = verify.check_cowork_mirror(missing_skill_root, "cowork", verify.CHANNEL_COPIED)
        expect_status(check, verify.FAIL, "private or internal mirror")
        touch(
            git_root / ".git" / "config",
            "[remote \"origin\"]\n\turl = https://github.com/cathrynlavery/diagram-design\n",
        )
        check = verify.check_cowork_mirror(git_root, "cowork", verify.CHANNEL_GIT)
        expect_status(check, verify.WARN, "public repository")
        config_text = (git_root / ".git" / "config").read_text(encoding="utf-8")
        touch(
            git_root / ".git" / "config",
            "[remote \"origin\"]\n\turl = https://x-access-token:ghp_secret123@github.com/cathrynlavery/diagram-design.git\n",
        )
        check = verify.check_cowork_mirror(git_root, "cowork", verify.CHANNEL_GIT)
        expect_status(check, verify.WARN, "https://github.com/cathrynlavery/diagram-design.git")
        if "ghp_secret123" in check.message or "x-access-token" in check.message:
            raise AssertionError(f"Cowork mirror message leaked remote credentials: {check.message}")
        if verify.redact_remote_url("git@github.com:cathrynlavery/diagram-design.git") != "git@github.com:cathrynlavery/diagram-design.git":
            raise AssertionError("scp-style remote should pass through unchanged")
        (git_root / ".git" / "config").write_bytes(b"[remote \"origin\"]\n\turl = \xff\n")
        check = verify.check_cowork_mirror(git_root, "cowork", verify.CHANNEL_GIT)
        expect_status(check, verify.WARN, "Could not read .git/config")
        touch(git_root / ".git" / "config", config_text)
        mirror_config = (
            "[remote \"origin\"]\n\turl = https://github.com/acme-internal/diagram-design.git\n"
            "[remote \"upstream\"]\n\turl = https://github.com/cathrynlavery/diagram-design.git\n"
            "[branch \"main\"]\n\tremote = origin\n\tmerge = refs/heads/main\n"
        )
        touch(git_root / ".git" / "config", mirror_config)
        check = verify.check_cowork_mirror(git_root, "cowork", verify.CHANNEL_GIT)
        expect_status(check, verify.PASS, "does not point directly")
        touch(git_root / ".git" / "HEAD", "ref: refs/heads/main\n")
        check = verify.check_cowork_mirror(git_root, "cowork", verify.CHANNEL_GIT)
        expect_status(check, verify.PASS, "does not point directly")
        touch(
            git_root / ".git" / "config",
            mirror_config.replace("\tremote = origin", "\tremote = upstream"),
        )
        check = verify.check_cowork_mirror(git_root, "cowork", verify.CHANNEL_GIT)
        expect_status(check, verify.WARN, "'upstream' remote")
        # Git strips quotes and trailing comments from values, so a quoted
        # branch remote must still resolve to the public upstream.
        touch(
            git_root / ".git" / "config",
            mirror_config.replace("\tremote = origin", '\tremote = "upstream" # tracks public'),
        )
        check = verify.check_cowork_mirror(git_root, "cowork", verify.CHANNEL_GIT)
        expect_status(check, verify.WARN, "'upstream' remote")
        touch(
            git_root / ".git" / "config",
            mirror_config.replace(
                "\turl = https://github.com/acme-internal/diagram-design.git",
                '\turl = "https://github.com/cathrynlavery/diagram-design.git" ; public',
            ),
        )
        check = verify.check_cowork_mirror(git_root, "cowork", verify.CHANNEL_GIT)
        expect_status(check, verify.WARN, "public repository")
        for raw, expected in (
            (' "upstream"', "upstream"),
            (" upstream # note", "upstream"),
            (' "x#y" ; note', "x#y"),
            (' "a  b"   c   d ', "a  b c d"),
            (' a\\"b', 'a"b'),
            (' ""', ""),
        ):
            got = verify.parse_git_config_value(raw)
            if got != expected:
                raise AssertionError(f"parse_git_config_value({raw!r}) = {got!r}, expected {expected!r}")
        touch(git_root / ".git" / "HEAD", "0123456789abcdef0123456789abcdef01234567\n")
        touch(git_root / ".git" / "config", config_text)
        check = verify.check_cowork_mirror(marketplace_root, "cowork", verify.CHANNEL_MARKETPLACE)
        expect_status(check, verify.PASS, "resolves under Cowork")
        # A linked worktree (git worktree add) has a .git file; the check must
        # follow it to the worktree HEAD and the shared config.
        main_repo = root / "cowork-main"
        touch(main_repo / ".git" / "HEAD", "ref: refs/heads/main\n")
        touch(main_repo / ".git" / "config", mirror_config.replace("\tremote = origin", "\tremote = upstream"))
        wt_git_dir = main_repo / ".git" / "worktrees" / "cowork-wt"
        touch(wt_git_dir / "HEAD", "ref: refs/heads/main\n")
        touch(wt_git_dir / "commondir", "../..\n")
        worktree_root = root / "cowork-wt"
        touch(worktree_root / "SKILL.md", "# Installed skill\n")
        touch(worktree_root / ".git", f"gitdir: {wt_git_dir}\n")
        check = verify.check_cowork_mirror(worktree_root, "cowork", verify.CHANNEL_GIT)
        expect_status(check, verify.WARN, "'upstream' remote")
        touch(wt_git_dir / "HEAD", "0123456789abcdef0123456789abcdef01234567\n")
        check = verify.check_cowork_mirror(worktree_root, "cowork", verify.CHANNEL_GIT)
        expect_status(check, verify.PASS, "does not point directly")
        touch(worktree_root / ".git", "gitdir: ../cowork-main/.git/worktrees/cowork-wt\n")
        check = verify.check_cowork_mirror(worktree_root, "cowork", verify.CHANNEL_GIT)
        expect_status(check, verify.PASS, "does not point directly")
        touch(
            wt_git_dir / "config.worktree",
            "[remote \"origin\"]\n\turl = https://github.com/cathrynlavery/diagram-design.git\n",
        )
        check = verify.check_cowork_mirror(worktree_root, "cowork", verify.CHANNEL_GIT)
        expect_status(check, verify.PASS, "does not point directly")
        main_config = (main_repo / ".git" / "config").read_text(encoding="utf-8")
        touch(main_repo / ".git" / "config", main_config + "[extensions]\n\tworktreeConfig = true\n")
        check = verify.check_cowork_mirror(worktree_root, "cowork", verify.CHANNEL_GIT)
        expect_status(check, verify.WARN, "'origin' remote")
        touch(worktree_root / ".git", "gitdir: ../missing/.git/worktrees/cowork-wt\n")
        check = verify.check_cowork_mirror(worktree_root, "cowork", verify.CHANNEL_GIT)
        expect_status(check, verify.WARN, "worktree .git file")
        check = verify.check_pi_install_pinning(worktree_root, "pi", verify.CHANNEL_GIT)
        expect_status(check, verify.WARN, "Could not read .git/HEAD")
        check = verify.check_cowork_mirror(missing_skill_root, None, verify.CHANNEL_COPIED)
        expect_status(check, verify.PASS, "not cowork")
        print("OK: Cowork mirror check fails without skill resolution, warns when the install remote is public or unreadable, passes a private origin beside a public upstream, follows linked worktrees, and redacts remote credentials")

        check = verify.check_common_path_mistakes(
            missing_skill_root, unrelated_project, "claude-code", verify.CHANNEL_MARKETPLACE
        )
        if check.status != verify.WARN or "/plugin install diagram-design@diagram-design" not in (check.fix or ""):
            raise AssertionError(
                f"missing skill after marketplace install must print the reinstall recipe: {check}"
            )
        print("OK: missing skill after a marketplace install prints the one-shot reinstall recipe")

        args = verify.parse_args(["--host", "pi", "--strict", "--channel", "msedge"])
        if args.host != "pi" or not args.strict or args.channel != "msedge":
            raise AssertionError(f"--host/--channel parsing failed: {args}")
        args = verify.parse_args([])
        if args.host != verify.AUTO_HOST or args.channel is not None:
            raise AssertionError(f"default host/channel mismatch; got {args}")
        print("OK: --host and --channel flags parse with defaults")

        # Exercise the probe through a real subprocess against Playwright's
        # import contract: the package need not expose a __version__ attribute.
        fake_package = root / "import-probe" / "playwright"
        touch(fake_package / "__init__.py", "# No __version__ attribute.\n")
        # A supported headless-only installation has no full Chromium path.
        # Model the public launch/close contract in a real probe subprocess.
        browser_path = root / "import-probe" / "missing-full-chromium"
        closed_path = root / "import-probe" / "browser-closed"
        api_source = (
            "from pathlib import Path\n"
            "from types import SimpleNamespace\n"
            "class Browser:\n"
            "    version = 'test-chromium'\n"
            f"    def close(self): Path({str(closed_path)!r}).write_text('closed')\n"
            "class Chromium:\n"
            f"    executable_path = {str(browser_path)!r}\n"
            "    def launch(self, *, timeout):\n"
            "        assert timeout == 5000, timeout\n"
            "        return Browser()\n"
            "class sync_playwright:\n"
            "    def __enter__(self): return SimpleNamespace(chromium=Chromium())\n"
            "    def __exit__(self, *args): pass\n"
        )
        touch(fake_package / "sync_api.py", api_source)
        original_pythonpath = os.environ.get("PYTHONPATH")
        os.environ["PYTHONPATH"] = str(fake_package.parent)
        real_run = verify.run_command
        calls = []

        def record_probe(command, **kwargs):
            calls.append((command, kwargs))
            return real_run(command, **kwargs)

        verify.run_command = record_probe
        try:
            expect_status(verify.check_playwright(sys.executable), verify.PASS,
                          "Chromium test-chromium launches for PNG export")
            if browser_path.exists() or closed_path.read_text() != "closed":
                raise AssertionError("headless-only readiness did not launch and close the browser")
            if calls[-1][1] != {"timeout": 10}:
                raise AssertionError(f"browser subprocess probe must be bounded: {calls[-1]}")
            print("OK: working default headless browser passes without a full executable path")

            closed_path.unlink()
            touch(fake_package / "sync_api.py", api_source.replace(
                "        return Browser()\n",
                "        raise RuntimeError('Chromium browser unavailable')\n",
            ))
            expect_status(verify.check_playwright(sys.executable), verify.WARN,
                          "Chromium browser unavailable")
            if closed_path.exists():
                raise AssertionError("failed launch must not pretend a browser was created")
            print("OK: unlaunchable Chromium stays WARN with its actual failure")

            touch(fake_package / "sync_api.py", api_source.replace(
                "    version = 'test-chromium'\n",
                "    @property\n"
                "    def version(self): raise RuntimeError('version query failed')\n",
            ))
            expect_status(verify.check_playwright(sys.executable), verify.WARN,
                          "version query failed")
            if closed_path.read_text() != "closed":
                raise AssertionError("readiness probe must close a browser even if inspection fails")
            print("OK: browser is closed when its version inspection fails")

            # Channel-aware readiness: default fails, msedge succeeds and is closed,
            # Doctor passes while surfacing the default failure.
            channel_log = root / "import-probe" / "channel-calls.log"
            channel_api = (
                "from pathlib import Path\n"
                "from types import SimpleNamespace\n"
                f"LOG = Path({str(channel_log)!r})\n"
                f"CLOSED = Path({str(closed_path)!r})\n"
                "class Browser:\n"
                "    def __init__(self, version):\n"
                "        self.version = version\n"
                "    def close(self):\n"
                "        CLOSED.write_text('closed:' + self.version)\n"
                "class Chromium:\n"
                "    def launch(self, *, timeout, channel=None):\n"
                "        assert timeout == 5000, timeout\n"
                "        with LOG.open('a', encoding='utf-8') as f:\n"
                "            f.write(f'{channel}\\n')\n"
                "        __BODY__\n"
                "class sync_playwright:\n"
                "    def __enter__(self): return SimpleNamespace(chromium=Chromium())\n"
                "    def __exit__(self, *args): pass\n"
            )

            closed_path.unlink()
            touch(
                fake_package / "sync_api.py",
                channel_api.replace(
                    "__BODY__",
                    "if channel is None: raise RuntimeError('Chromium browser unavailable')\n"
                    "        if channel == 'msedge': return Browser('msedge-130')\n"
                    "        raise RuntimeError(f'{channel} unavailable')",
                ),
            )
            check = verify.check_playwright(sys.executable)
            expect_status(check, verify.PASS, "msedge")
            for needle in ("msedge-130", "--channel msedge", "Chromium browser unavailable"):
                if needle not in check.message:
                    raise AssertionError(f"msedge fallback message missing {needle!r}: {check.message}")
            if closed_path.read_text() != "closed:msedge-130":
                raise AssertionError("msedge browser was not closed after readiness probe")
            print("OK: default failure falls back to msedge, closes it, and keeps the default error visible")

            closed_path.unlink()
            channel_log.unlink()
            touch(
                fake_package / "sync_api.py",
                channel_api.replace(
                    "__BODY__",
                    "if channel == 'chrome': return Browser('chrome-131')\n"
                    "        raise RuntimeError(f'{channel or \"default\"} unavailable')",
                ),
            )
            check = verify.check_playwright(sys.executable)
            expect_status(check, verify.PASS, "chrome")
            for needle in ("chrome-131", "--channel chrome", "default unavailable", "msedge unavailable"):
                if needle not in check.message:
                    raise AssertionError(f"chrome fallback message missing {needle!r}: {check.message}")
            if closed_path.read_text() != "closed:chrome-131":
                raise AssertionError("chrome browser was not closed after readiness probe")
            print("OK: default and msedge failures fall back to chrome and close it")

            closed_path.unlink()
            channel_log.unlink()
            touch(
                fake_package / "sync_api.py",
                channel_api.replace(
                    "__BODY__",
                    "raise RuntimeError(f'{channel or \"default\"} missing')",
                ),
            )
            check = verify.check_playwright(sys.executable)
            expect_status(check, verify.WARN, "default missing")
            for needle in ("msedge", "chrome"):
                if needle not in check.message:
                    raise AssertionError(f"all-failed message missing {needle!r}: {check.message}")
            if closed_path.exists() or not check.fix:
                raise AssertionError(f"all-failed probe should keep fix and not claim close: {check}")
            print("OK: all supported browsers failing stays WARN with actionable diagnostics")

            # Explicit --channel probes only that channel without falling back.
            channel_log.unlink()
            touch(
                fake_package / "sync_api.py",
                channel_api.replace(
                    "__BODY__",
                    "if channel == 'msedge': return Browser('msedge-130')\n"
                    "        if channel is None: return Browser('bundled-130')\n"
                    "        raise RuntimeError('chrome missing')",
                ),
            )
            check = verify.check_playwright(sys.executable, browser_channel="msedge")
            expect_status(check, verify.PASS, "msedge-130")
            if channel_log.read_text().splitlines() != ["msedge"]:
                raise AssertionError(f"explicit msedge probed extra channels: {channel_log.read_text()!r}")
            if closed_path.read_text() != "closed:msedge-130":
                raise AssertionError("explicit msedge browser was not closed")
            channel_log.unlink()
            closed_path.unlink()
            check = verify.check_playwright(sys.executable, browser_channel="chrome")
            expect_status(check, verify.WARN, "chrome missing")
            if channel_log.read_text().splitlines() != ["chrome"] or closed_path.exists():
                raise AssertionError(f"explicit failing channel must not fall back: {channel_log.read_text()!r}")
            print("OK: explicit --channel probes only the requested channel and never silently falls back")

            # Slow failing probes for default bundled Chromium and msedge must each
            # get their own bounded subprocess budget so a working chrome channel
            # still launches and both earlier failure errors remain visible.
            channel_log.unlink()
            touch(
                fake_package / "sync_api.py",
                "import time\n" + channel_api.replace(
                    "__BODY__",
                    "if channel is None:\n"
                    "            time.sleep(0.9)\n"
                    "            raise RuntimeError('default launch timed out')\n"
                    "        if channel == 'msedge':\n"
                    "            time.sleep(0.9)\n"
                    "            raise RuntimeError('msedge launch timed out')\n"
                    "        if channel == 'chrome':\n"
                    "            return Browser('chrome-132')\n"
                    "        raise RuntimeError(f'{channel} unavailable')",
                ),
            )
            check = verify.check_playwright(sys.executable, probe_timeout=1.5)
            expect_status(check, verify.PASS, "chrome-132")
            for needle in (
                "--channel chrome",
                "default launch timed out",
                "msedge launch timed out",
            ):
                if needle not in check.message:
                    raise AssertionError(
                        f"slow-fallback message missing {needle!r}: {check.message}"
                    )
            if closed_path.read_text() != "closed:chrome-132":
                raise AssertionError("chrome browser was not closed after slow fallback")
            print("OK: slow failed bundled and msedge launches still reach working chrome and keep earlier errors")

            # Hard-hung earlier probes that hit the subprocess timeout are killed
            # independently so a later working channel still succeeds with timeout diagnostics kept.
            channel_log.unlink()
            closed_path.unlink()
            touch(
                fake_package / "sync_api.py",
                "import time\n" + channel_api.replace(
                    "__BODY__",
                    "if channel in (None, 'msedge'):\n"
                    "            time.sleep(10)\n"
                    "        if channel == 'chrome':\n"
                    "            return Browser('chrome-133')\n"
                    "        raise RuntimeError(f'{channel} unavailable')",
                ),
            )
            check = verify.check_playwright(sys.executable, probe_timeout=1.0)
            expect_status(check, verify.PASS, "chrome-133")
            for needle in (
                "--channel chrome",
                "default bundled Chromium failed: Command timed out",
                "'msedge' failed: Command timed out",
            ):
                if needle not in check.message:
                    raise AssertionError(
                        f"hung-fallback message missing {needle!r}: {check.message}"
                    )
            if closed_path.read_text() != "closed:chrome-133":
                raise AssertionError("chrome browser was not closed after hung-probe fallback")
            print("OK: timed-out bundled and msedge probes still fall back to working chrome with diagnostics kept")

            # If an earlier timed-out probe reports a cleanup failure, keep WARN
            # even when a later fallback channel launches cleanly.
            for cleanup_msg in (
                "Command timed out after 10 seconds. Process-tree cleanup failed.",
                "Command timed out after 10 seconds. Probe cleanup did not finish.",
            ):
                def stub_cleanup_failure(cmd, **kw):
                    if len(cmd) >= 3 and cmd[2] == "import playwright":
                        return subprocess.CompletedProcess(cmd, 0, "", "")
                    spec = json.loads(cmd[3])
                    if spec["channel"] is None:
                        return subprocess.CompletedProcess(cmd, 1, "", cleanup_msg)
                    return subprocess.CompletedProcess(
                        cmd, 0, json.dumps({"channel": spec["channel"], "version": "msedge-134"}), ""
                    )

                verify.run_command = stub_cleanup_failure
                try:
                    check = verify.check_playwright(sys.executable)
                finally:
                    verify.run_command = record_probe
                expect_status(check, verify.WARN, "msedge-134")
                for needle in ("--channel msedge", cleanup_msg):
                    if needle not in check.message:
                        raise AssertionError(
                            f"cleanup-failure fallback message missing {needle!r}: {check.message}"
                        )
                if not check.fix:
                    raise AssertionError(f"cleanup-failure fallback must include a fix hint: {check}")
            print("OK: failed timeout cleanup stays WARN even when a fallback channel launches")

            touch(fake_package / "__init__.py", "raise ModuleNotFoundError('playwright unavailable')\n")
            expect_status(verify.check_playwright(sys.executable), verify.WARN,
                          "Playwright package is not available")
        finally:
            verify.run_command = real_run
            if original_pythonpath is None:
                os.environ.pop("PYTHONPATH", None)
            else:
                os.environ["PYTHONPATH"] = original_pythonpath
        print("OK: real import probe does not require Playwright version metadata")

        timeout_probe = verify.run_command(
            [sys.executable, "-c", "import time; time.sleep(10)"], timeout=0.1,
        )
        if timeout_probe.returncode == 0 or "timed out" not in timeout_probe.stderr:
            raise AssertionError(f"stalled probe was not reported as a bounded failure: {timeout_probe}")
        print("OK: a stalled subprocess probe becomes a diagnostic failure")

        # The child inherits the probe's output handles and outlives its parent
        # unless timeout cleanup owns the entire freshly launched process tree.
        child_marker = root / "timeout-child.pid"
        child_code = "import time; time.sleep(10)"
        parent_code = (
            "import subprocess, sys, time; from pathlib import Path; "
            f"child = subprocess.Popen([sys.executable, '-c', {child_code!r}]); "
            f"Path({str(child_marker)!r}).write_text(str(child.pid)); time.sleep(10)"
        )
        descendant_probe, child_pid, elapsed = ready_timeout_probe(
            verify, [sys.executable, "-c", parent_code], child_marker,
        )
        if descendant_probe.returncode == 0 or "timed out" not in descendant_probe.stderr:
            raise AssertionError(f"descendant probe did not time out: {descendant_probe}")
        if elapsed > 5:
            raise AssertionError(f"inherited output handles stalled cleanup: {elapsed:.2f}s")
        if os.name == "posix":
            state = subprocess.run(
                ["ps", "-p", str(child_pid), "-o", "stat="],
                capture_output=True, text=True, check=False,
            ).stdout.strip()
            # A reparented zombie has exited; it cannot be waited on here.
            if state and not state.startswith("Z"):
                raise AssertionError(f"timed probe left a running child: {child_pid} {state}")
        else:
            if "cleanup failed" in descendant_probe.stderr:
                raise AssertionError(descendant_probe.stderr)
            state = subprocess.run(
                ["tasklist", "/FI", f"PID eq {child_pid}", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, check=False, timeout=2,
            ).stdout
            if f'"{child_pid}"' in state:
                raise AssertionError(f"timed probe left a running child: {state}")
        print("OK: inherited output handles cannot stall timeout tree cleanup")

        summary_checks = [
            verify.CheckResult("a", verify.PASS, "ok"),
            verify.CheckResult("b", verify.WARN, "warn", "fix warn"),
        ]
        status, counts, exit_code = verify.summarize(summary_checks, strict=False)
        if (status, counts[verify.WARN], exit_code) != ("WARN", 1, 0):
            raise AssertionError("non-strict summarize did not preserve WARN semantics")
        status, counts, exit_code = verify.summarize(summary_checks, strict=True)
        if (status, counts[verify.WARN], exit_code) != ("WARN", 1, 1):
            raise AssertionError("strict summarize did not treat WARN as failure")
        print("OK: strict mode elevates WARN to failing exit code")

        report_out = io.StringIO()
        with contextlib.redirect_stdout(report_out):
            code = verify.print_report(summary_checks, strict=True, emit_json=True)
        report_text = report_out.getvalue()
        if code != 1:
            raise AssertionError(f"expected strict WARN report to exit 1, got {code}")
        for needle in (
            "Doctor summary: WARN",
            "Next actions",
            '"status": "WARN"',
            '"checks"',
        ):
            if needle not in report_text:
                raise AssertionError(f"report missing {needle!r}")
        print("OK: report prints summary, next actions, and JSON payload")

    print("All doctor verifier tests passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
