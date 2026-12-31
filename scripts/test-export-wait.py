#!/usr/bin/env python3
"""Deterministic tests for the packaged PNG exporter's load and browser policy.

Drives ``skills/diagram-design/scripts/export_png.py`` against local fixtures:

- without a browser: Chromium tries its sandbox first with no warning when it
  succeeds, retries once without the sandbox and prints a clear warning when
  sandbox startup specifically fails, keeps name resolution blocked except for
  the Google Fonts hosts (matching ``lint-render.py --fonts``), locked-down
  context settings, and the request allowlist identical in both modes, and
  propagates unrelated launch failures without retrying;
- loopback stylesheet, font, WebSocket, fetch, EventSource and image requests
  never reach a local listener;
- local sibling stylesheets, images and iframes are blocked and never paint
  into the PNG, while embedded data: images still load;
- a stalled Google Fonts stylesheet behind a proxy is cancelled with
  window.stop(), the renderer warns about fallback typography, and capture
  completes quickly;
- an actual stalled Google Fonts download is cancelled and font readiness finishes;
- a normal load captures cleanly with no warning;
- fractional scales produce exact viewBox-sized PNGs; invalid scales and
  viewBoxes fail;
- non-timeout errors are not swallowed by the fallback.

Requires Playwright (and its Chromium) for browser cases; skips browser cases
otherwise, matching the export procedure's own detection step.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from http.client import HTTPMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
EXPORT_PNG = ROOT / "skills/diagram-design/scripts/export_png.py"
LINT_RENDER = ROOT / "scripts/lint-render.py"

# Fast-but-deterministic substitutes for the renderer's production waits.
FAST_IDLE_TIMEOUT_MS = 1_500
FAST_SETTLE_MS = 150
STALL_HOLD_SECONDS = 30  # must outlast the test's networkidle timeout
WARNING_ANCHOR = "fallback typography"
# The full fallback (fast timeout + settle + capture) must stay far below the
# production path's 15s networkidle + 4s settle budget.
FALLBACK_BUDGET_SECONDS = 15.0


def load_exporter():
    source = EXPORT_PNG.read_text(encoding="utf-8")
    for anchor in (
        "except PlaywrightTimeoutError:",
        'page.evaluate("window.stop()")',
        "NETWORK_IDLE_TIMEOUT_MS = 15_000",
        "?motion=static",
        "document.fonts.ready",
        "[data-motion-root]",
    ):
        if anchor not in source:
            raise AssertionError(f"packaged exporter is missing required anchor {anchor!r}")
    if "except Exception" in source or "except:" in source:
        raise AssertionError(
            "packaged exporter must not swallow non-timeout errors with a "
            "broad or bare except"
        )
    spec = importlib.util.spec_from_file_location("diagram_export_png", EXPORT_PNG)
    if spec is None or spec.loader is None:
        raise AssertionError(f"could not import {EXPORT_PNG}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _StallProxy(BaseHTTPRequestHandler):
    """A proxy that accepts CONNECT and never answers, so the load never settles."""

    def do_CONNECT(self) -> None:  # noqa: N802 - stdlib naming
        self.server.targets.append(self.path)
        time.sleep(STALL_HOLD_SECONDS)

    def log_message(self, *args: object) -> None:
        pass


def start_stall_proxy() -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _StallProxy)
    server.daemon_threads = True
    server.targets = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def run_export(exporter, src: Path, out: Path, **kwargs: int) -> str:
    """Run the packaged renderer and return captured stderr."""
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr):
        exporter.rasterize(src, out, 2, **kwargs)
    return stderr.getvalue()


def run_export_with_timeout(src: Path, out: Path, proxy: str = "") -> str:
    """Run the packaged renderer with fast waits in a killable subprocess.

    ``proxy`` sends the browser through a local proxy, the way a proxied
    network reaches the font hosts. The exporter's sandbox, context and request
    allowlist still apply; only the proxy's address is excluded from its
    resolver block.
    """
    runner = """
import importlib.util
import pathlib
import sys

from playwright.sync_api import BrowserType

if len(sys.argv) > 6:
    launch = BrowserType.launch

    def proxied(self, args=(), **kwargs):
        args = [arg + ",EXCLUDE 127.0.0.1" if arg.startswith("--host-resolver-rules=") else arg for arg in args]
        return launch(self, args=args, proxy={"server": sys.argv[6]}, **kwargs)

    BrowserType.launch = proxied

spec = importlib.util.spec_from_file_location("diagram_export_png", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.rasterize(
    pathlib.Path(sys.argv[2]),
    pathlib.Path(sys.argv[3]),
    2,
    network_idle_timeout_ms=int(sys.argv[4]),
    fallback_settle_ms=int(sys.argv[5]),
)
"""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            runner,
            str(EXPORT_PNG),
            str(src),
            str(out),
            str(FAST_IDLE_TIMEOUT_MS),
            str(FAST_SETTLE_MS),
            *([proxy] if proxy else []),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=FALLBACK_BUDGET_SECONDS,
    )
    return result.stderr


def require_png(out: Path, name: str) -> None:
    if not out.exists() or out.stat().st_size == 0:
        raise AssertionError(f"{name}: expected a non-empty screenshot at {out}")


def run_cli_without_scale(src: Path, out: Path) -> str:
    run = subprocess.run(
        [sys.executable, str(EXPORT_PNG), str(src), str(out)],
        capture_output=True,
        text=True,
        timeout=FALLBACK_BUDGET_SECONDS,
    )
    if run.returncode != 0:
        raise AssertionError(f"normal-load: packaged renderer failed\n{run.stderr}")
    return run.stderr


def png_dimensions(out: Path) -> tuple[int, int]:
    png = out.read_bytes()
    if not png.startswith(b"\x89PNG\r\n\x1a\n") or len(png) < 24:
        raise AssertionError("normal-load: renderer did not produce a valid PNG header")
    return struct.unpack(">II", png[16:24])


def require_stalled_fallback(tmp: Path) -> None:
    server = start_stall_proxy()
    try:
        proxy = f"http://127.0.0.1:{server.server_address[1]}"
        src = tmp / "stall-fixture.html"
        src.write_text(
            "<!doctype html>\n<html>\n<head>\n<meta charset='utf-8'>\n"
            "<link rel='stylesheet' href='https://fonts.googleapis.com/css2?family=Stall+Fixture'>\n"
            "</head>\n<body>\n"
            "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 400 240' "
            "width='400' height='240' role='img' aria-labelledby='stall-title'>\n"
            "<title id='stall-title'>Stall fixture diagram</title>\n"
            "<rect width='400' height='240' fill='#ffffff'/>\n"
            "<text x='200' y='124' text-anchor='middle' font-family='sans-serif' "
            "font-size='24' fill='#111111'>stall fixture</text>\n"
            "</svg>\n</body>\n</html>\n",
            encoding="utf-8",
        )
        out = tmp / "stall-fixture.png"

        started = time.monotonic()
        stderr = run_export_with_timeout(src, out, proxy)
        elapsed = time.monotonic() - started

        if "fonts.googleapis.com:443" not in server.targets:
            raise AssertionError(f"stalled-fallback: fixture never reached the Google Fonts host: {server.targets}")
        require_png(out, "stalled-fallback")
        if WARNING_ANCHOR not in stderr:
            raise AssertionError(
                f"stalled-fallback: expected a {WARNING_ANCHOR!r} warning on stderr\n{stderr}"
            )
        if elapsed > FALLBACK_BUDGET_SECONDS:
            raise AssertionError(
                f"stalled-fallback: capture took {elapsed:.1f}s, over the "
                f"{FALLBACK_BUDGET_SECONDS:.0f}s budget - window.stop() did not "
                "release the stalled load"
            )
        print(
            f"OK: stalled Google Fonts stylesheet cancels via window.stop(), warns, "
            f"and captures in {elapsed:.1f}s"
        )
    finally:
        server.shutdown()
        server.server_close()


def require_stalled_font_fallback(tmp: Path) -> None:
    server = start_stall_proxy()
    try:
        proxy = f"http://127.0.0.1:{server.server_address[1]}"
        src = tmp / "stalled-font.html"
        src.write_text(
            "<!doctype html><meta charset='utf-8'><style>"
            "@font-face{font-family:OwnedStalledFont;src:url("
            "https://fonts.gstatic.com/s/stall/v1/stall.woff2) format('woff2')}"
            "</style><svg xmlns='http://www.w3.org/2000/svg' "
            "viewBox='0 0 400 240' width='400' height='240'>"
            "<text x='20' y='120' font-family='OwnedStalledFont,sans-serif'>"
            "stalled font fixture</text></svg>",
            encoding="utf-8",
        )
        out = tmp / "stalled-font.png"
        started = time.monotonic()
        stderr = run_export_with_timeout(src, out, proxy)
        elapsed = time.monotonic() - started
        if "fonts.gstatic.com:443" not in server.targets:
            raise AssertionError(f"stalled-font: fixture never started its font download: {server.targets}")
        require_png(out, "stalled-font")
        if not out.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"):
            raise AssertionError("stalled-font: output is not a PNG")
        if WARNING_ANCHOR not in stderr:
            raise AssertionError(f"stalled-font: fallback warning did not fire\n{stderr}")
        if elapsed > FALLBACK_BUDGET_SECONDS:
            raise AssertionError(
                f"stalled-font: capture took {elapsed:.1f}s, over the "
                f"{FALLBACK_BUDGET_SECONDS:.0f}s budget after font cancellation"
            )
        print(f"OK: actual stalled Google font cancels, fonts.ready finishes, and PNG captures in {elapsed:.1f}s")
    finally:
        server.shutdown()
        server.server_close()


class _StopBeforePage(Exception):
    pass


def run_with_fake_launch(exporter, src: Path, launch_errors: tuple[Exception, ...] = ()) -> dict:
    """Run rasterize against a fake Playwright that records launch/context setup."""
    seen: dict = {"launches": [], "routes": [], "stderr": "", "error": None}
    errors = list(launch_errors)

    class Context:
        def route(self, pattern, handler):
            seen["routes"].append((pattern, handler))

        def new_page(self, **kwargs):
            raise _StopBeforePage

    class Browser:
        def new_context(self, **kwargs):
            seen["context"] = kwargs
            return Context()

        def new_page(self, **kwargs):
            raise _StopBeforePage

        def close(self):
            pass

    class Chromium:
        def launch(self, **kwargs):
            seen["launches"].append(kwargs)
            if errors:
                err = errors.pop(0)
                if err is not None:
                    raise err
            return Browser()

    @contextlib.contextmanager
    def fake_playwright():
        yield SimpleNamespace(chromium=Chromium())

    stderr = io.StringIO()
    with mock.patch.object(exporter, "sync_playwright", fake_playwright), contextlib.redirect_stderr(stderr):
        try:
            exporter.rasterize(src, src.with_suffix(".png"))
        except _StopBeforePage:
            pass
        except Exception as exc:
            seen["error"] = exc
    seen["stderr"] = stderr.getvalue()
    return seen


class FramelessRequest:
    """A popup's first navigation: Playwright raises when its frame is read."""

    def __init__(self, url: str, kind: str) -> None:
        self.url, self.resource_type = url, kind

    @property
    def frame(self):
        from playwright.sync_api import Error as PlaywrightError

        raise PlaywrightError("Frame for this navigation request is not available")


def route_decision(
    handler, url: str, kind: str, *, subframe: bool = False, frameless: bool = False
) -> str:
    decisions: list[str] = []
    frame = SimpleNamespace(parent_frame=SimpleNamespace() if subframe else None)
    request = (
        FramelessRequest(url, kind)
        if frameless
        else SimpleNamespace(url=url, resource_type=kind, frame=frame)
    )
    route = SimpleNamespace(
        request=request,
        continue_=lambda: decisions.append("continue"),
        abort=lambda *args: decisions.append("abort"),
    )
    # Keep the decision independent of a proxy configured on the test host.
    with mock.patch("urllib.request.getproxies", return_value={}), \
            contextlib.redirect_stderr(io.StringIO()):
        try:
            handler(route, request)
        except TypeError:
            handler(route)
    if len(decisions) != 1:
        raise AssertionError(f"request-policy: {url} got {decisions}, expected one decision")
    return decisions[0]


def verify_context_and_routes(seen: dict, src: Path, tmp: Path, label: str) -> None:
    expected_context = {
        "accept_downloads": False,
        "bypass_csp": False,
        "ignore_https_errors": False,
        "permissions": [],
        "service_workers": "block",
    }
    context = seen.get("context", {})
    wrong = {key: context.get(key, "<unset>") for key, value in expected_context.items() if context.get(key, "<unset>") != value}
    if wrong:
        raise AssertionError(f"launch-policy ({label}): browser context settings are not locked down: {wrong}")

    if [pattern for pattern, _ in seen["routes"]] != ["**/*"]:
        raise AssertionError(f"request-policy ({label}): expected one context '**/*' route, got {seen['routes']}")
    handler = seen["routes"][0][1]
    source_uri = src.resolve().as_uri()
    allowed = [
        (source_uri, "document"),
        (source_uri + "?motion=static", "document"),
        ("data:image/svg+xml,%3Csvg/%3E", "image"),
        ("blob:null/1b2c", "image"),
        ("https://fonts.googleapis.com/css2?family=Geist", "stylesheet"),
        ("https://fonts.gstatic.com/s/geist/v5/gyByhwUxId8gMEwRGFWfOw.woff2", "font"),
        ("https://fonts.gstatic.com/s/geist/v5/gyBhhwUxId8gMGYQMKR3pzfaWI_RQuQ4nQ.ttf", "font"),
        ("https://fonts.gstatic.com/ea/notosanskr/v2/NotoSansKR-Regular.woff2", "font"),
        (
            "https://fonts.gstatic.com/l/font?kit=gyBUhwUxId8gMGYQMKR3pzfaWI_RnONalrErE8iusq2KkpeJNBi4zg"
            "&skey=70a816dcd17c8a3c&v=v5",
            "font",
        ),
    ]
    denied = [
        ((tmp / "sibling.png").resolve().as_uri(), "image"),
        ((tmp / "sibling.css").resolve().as_uri(), "stylesheet"),
        ((tmp / "diagram #1.html.png").resolve().as_uri(), "image"),
        ((tmp / "other.html").resolve().as_uri(), "document"),
        ((tmp / "other.css").resolve().as_uri(), "stylesheet"),
        (source_uri, "stylesheet"),
        ("http://127.0.0.1:8080/style.css", "stylesheet"),
        ("http://127.0.0.1:8080/font.woff2", "font"),
        ("http://fonts.googleapis.com/css2?family=Geist", "stylesheet"),
        ("https://fonts.googleapis.com.example/css2", "stylesheet"),
        ("https://fonts.googleapis.com:444/css2", "stylesheet"),
        ("https://user@fonts.googleapis.com/css2", "stylesheet"),
        ("https://fonts.googleapis.com/css2", "script"),
        ("https://fonts.googleapis.com/css", "stylesheet"),
        ("http://fonts.gstatic.com/l/font?kit=abc", "font"),
        ("https://fonts.gstatic.com.example/l/font?kit=abc", "font"),
        ("https://fonts.gstatic.com:444/s/geist/v1/font.woff2", "font"),
        ("https://fonts.gstatic.com:444/l/font?kit=abc", "font"),
        ("https://user@fonts.gstatic.com/l/font?kit=abc", "font"),
        ("https://fonts.gstatic.com/s/geist/v1/file.js", "font"),
        ("https://fonts.gstatic.com/other/font.woff2", "font"),
        ("https://fonts.gstatic.com/l/other?kit=abc", "font"),
        ("https://fonts.gstatic.com/l/font/extra", "font"),
        ("https://fonts.gstatic.com/s/../other/font.woff2", "font"),
        ("https://fonts.gstatic.com/s/geist/v1/font.woff2", "fetch"),
        ("https://fonts.gstatic.com/l/font?kit=abc", "fetch"),
        ("https://fonts.gstatic.com/l/font?kit=abc", "stylesheet"),
        ("https://127.0.0.1/private", "fetch"),
        ("http://10.0.0.1/private.css", "stylesheet"),
        ("https://example.invalid/pixel.png", "image"),
        ("https://example.invalid/other.css", "stylesheet"),
        ("https://example.invalid/other.woff2", "font"),
    ]
    for url, kind in allowed:
        if route_decision(handler, url, kind) != "continue":
            raise AssertionError(f"request-policy ({label}): allowed {kind} {url} was aborted")
    for url, kind in denied:
        if route_decision(handler, url, kind) != "abort":
            raise AssertionError(f"request-policy ({label}): prohibited {kind} {url} was allowed")
    if route_decision(handler, source_uri, "document", subframe=True) != "abort":
        raise AssertionError(f"request-policy ({label}): subframe self-navigation was allowed")
    if route_decision(handler, source_uri, "document", frameless=True) != "abort":
        raise AssertionError(f"request-policy ({label}): popup navigation was allowed")


def require_proxy_fonts(exporter) -> None:
    """Behind a proxy, allowed fonts are fetched here and Chromium never uses the proxy."""
    css = "https://fonts.googleapis.com/css2?family=Geist"

    class Response(io.BytesIO):
        status = 200
        headers = HTTPMessage()
        headers["Content-Type"] = "text/css"
        headers["Set-Cookie"] = "x=1"

    def decide(
        url: str, kind: str, urlopen, budget: float = 5.0, scheme: str = "https"
    ) -> tuple[list, str]:
        calls: list = []
        request = SimpleNamespace(
            url=url, resource_type=kind, headers={"user-agent": "UA", "accept-encoding": "br"}
        )
        route = SimpleNamespace(
            request=request,
            continue_=lambda: calls.append("continue"),
            abort=lambda *args: calls.append("abort"),
            fulfill=lambda **kwargs: calls.append(kwargs),
        )
        stderr = io.StringIO()
        with mock.patch("urllib.request.getproxies", return_value={scheme: "http://proxy.invalid:1"}), \
                mock.patch("urllib.request.proxy_bypass", return_value=False), \
                mock.patch("urllib.request.OpenerDirector.open", urlopen), contextlib.redirect_stderr(stderr):
            exporter.block_outside_content(
                route, request, "file:///diagram.html", time.monotonic() + budget
            )
        return calls, stderr.getvalue()

    opened = mock.Mock(return_value=Response(b"css"))
    calls, _ = decide(css, "stylesheet", opened)
    if calls != [{"status": 200, "headers": {"Content-Type": "text/css"}, "body": b"css"}]:
        raise AssertionError(f"proxied stylesheet was not fulfilled: {calls}")
    if opened.call_args.args[0].headers != {"User-agent": "UA"}:
        raise AssertionError("proxied font request sent the wrong headers")
    all_proxy = mock.Mock(return_value=Response(b"css"))
    decide(css, "stylesheet", all_proxy, scheme="all")
    if not all_proxy.called:
        raise AssertionError("ALL_PROXY was ignored for a font request")
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr):
        for url, failure in ((css, "net::ERR_PROXY_CONNECTION_FAILED"), (css, "net::ERR_ABORTED"),
                             ("https://example.invalid/", "net::ERR_NAME_NOT_RESOLVED")):
            exporter.warn_failed_font(SimpleNamespace(url=url, failure=failure))
    if stderr.getvalue().count("warning:") != 1 or "HTTPS_PROXY" not in stderr.getvalue():
        raise AssertionError(f"unreachable font warning is wrong: {stderr.getvalue()!r}")
    calls, warning = decide(css, "stylesheet", mock.Mock(side_effect=OSError("down")))
    if calls != ["abort"] or "fallback typography" not in warning:
        raise AssertionError(f"failed proxy fetch was not reported: {calls} {warning}")
    release = threading.Event()

    def trickle(*args, **kwargs):
        release.wait(30)
        raise OSError("released")

    started = time.monotonic()
    calls, warning = decide(css, "stylesheet", trickle, budget=0.2)
    release.set()
    if calls != ["abort"] or "timed out" not in warning or time.monotonic() - started > 10:
        raise AssertionError(f"slow proxy download was not cut off: {calls} {warning}")
    closed = threading.Event()

    class Trickle(Response):
        def read1(self, size: int = -1) -> bytes:
            time.sleep(0.05)
            return b"x"

        def close(self) -> None:
            closed.set()
            super().close()

    decide(css, "stylesheet", mock.Mock(return_value=Trickle()), budget=0.2)
    if not closed.wait(5):
        raise AssertionError("a proxied download kept running after its deadline")
    unused = mock.Mock()
    if decide(css, "stylesheet", unused, budget=0)[0] != ["abort"] or unused.called:
        raise AssertionError("a font download started after the deadline")
    for url, kind in (("https://example.invalid/a.css", "stylesheet"), ("http://example.invalid/a.png", "image")):
        if decide(url, kind, unused)[0] != ["abort"] or unused.called:
            raise AssertionError(f"{url} was fetched through the proxy")
    print("OK: allowed fonts load through a configured proxy; nothing else does")


def require_launch_policy(exporter, tmp: Path) -> None:
    """Unit level: verify sandbox-first launch, single fallback retry, and request policy without a browser."""
    from playwright.sync_api import Error as PlaywrightError

    src = tmp / "diagram #1.html"
    spec = importlib.util.spec_from_file_location("diagram_lint_render", LINT_RENDER)
    lint_render = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(lint_render)
    resolver_arg = f"--host-resolver-rules={lint_render.resolver_rule(True)}"

    # 1. Working sandbox: one launch with chromium_sandbox=True, no warning.
    working = run_with_fake_launch(exporter, src)
    if working["error"] is not None:
        raise AssertionError(f"launch-policy: unexpected error on working sandbox: {working['error']}")
    if [call.get("chromium_sandbox") for call in working["launches"]] != [True]:
        raise AssertionError(f"launch-policy: expected one sandboxed launch, got {working['launches']}")
    if resolver_arg not in working["launches"][0].get("args", []):
        raise AssertionError(
            f"launch-policy: launch args {working['launches'][0].get('args')} lack {resolver_arg!r}, "
            "the rule lint-render.py --fonts uses"
        )
    if working["stderr"]:
        raise AssertionError(f"launch-policy: working sandbox emitted a warning: {working['stderr']!r}")
    verify_context_and_routes(working, src, tmp, "sandboxed")

    # 2. Real Linux sandbox launch failures: warn once, retry once without sandbox,
    #    keeping the resolver rule, locked-down context, and request allowlist intact.
    sandbox_errors = (
        (
            "ubuntu-24.04/pwuser",
            "BrowserType.launch: Target page, context or browser has been closed\n"
            "Browser logs:\n"
            "Chromium sandboxing failed!\n"
            "================================\n"
            "To avoid the sandboxing issue, do either of the following:\n"
            "  - (preferred): Configure your environment to support sandboxing\n"
            "  - (alternative): Launch Chromium without sandbox using 'chromiumSandbox: false' option\n"
            "================================\n\n"
            "Call log:\n"
            "  - <launching> /ms-playwright/chromium_headless_shell-1208/chrome-linux/headless_shell --headless\n"
            "  - <launched> pid=77\n"
            "  - [pid=77][err] [1230/195324.256892:FATAL:content/browser/zygote_host/zygote_host_impl_linux.cc:128] "
            "No usable sandbox! If you are running on Ubuntu 23.10+ or another Linux distro that has disabled "
            "unprivileged user namespaces with AppArmor, see https://chromium.googlesource.com/chromium/src/+/main/docs/security/apparmor-userns-restrictions.md.\n",
        ),
        (
            "root-container",
            "BrowserType.launch: Target page, context or browser has been closed\n"
            "Browser logs:\n"
            "Chromium sandboxing failed!\n"
            "================================\n"
            "Call log:\n"
            "  - <launching> /ms-playwright/chromium_headless_shell-1208/chrome-linux/headless_shell --headless\n"
            "  - [pid=77][err] [1230/195323.405962:ERROR:content/browser/zygote_host/zygote_host_impl_linux.cc:101] "
            "Running as root without --no-sandbox is not supported. See https://crbug.com/638180.\n",
        ),
        (
            "bare-no-usable-sandbox",
            "BrowserType.launch: FATAL:zygote_host_impl_linux.cc:128 No usable sandbox!",
        ),
        (
            "suid-sandbox",
            "BrowserType.launch: The SUID sandbox helper binary was found, but is not configured correctly. "
            "See https://crbug.com/357670.",
        ),
    )
    for label, error_text in sandbox_errors:
        fallback = run_with_fake_launch(exporter, src, launch_errors=(PlaywrightError(error_text),))
        if fallback["error"] is not None:
            raise AssertionError(f"launch-policy ({label}): sandbox fallback did not recover: {fallback['error']}")
        if [call.get("chromium_sandbox") for call in fallback["launches"]] != [True, False]:
            raise AssertionError(
                f"launch-policy ({label}): expected one sandboxed attempt then one unsandboxed retry, "
                f"got {fallback['launches']}"
            )
        for idx, call in enumerate(fallback["launches"]):
            if resolver_arg not in call.get("args", []):
                raise AssertionError(
                    f"launch-policy ({label}): attempt {idx + 1} args {call.get('args')} lack {resolver_arg!r}"
                )
        warning_lines = [line for line in fallback["stderr"].splitlines() if line.strip()]
        if len(warning_lines) != 1:
            raise AssertionError(
                f"launch-policy ({label}): expected one warning line on stderr, got {warning_lines!r}"
            )
        warning_lower = warning_lines[0].lower()
        if (
            not warning_lower.startswith("warning:")
            or "without chromium's sandbox" not in warning_lower
            or "user namespace" not in warning_lower
        ):
            raise AssertionError(
                f"launch-policy ({label}): warning did not clearly explain unsandboxed run and restoration: "
                f"{warning_lines[0]!r}"
            )
        if WARNING_ANCHOR in warning_lower or "warning: blocked" in warning_lower:
            raise AssertionError(f"launch-policy ({label}): warning collided with other warning anchors: {warning_lines[0]!r}")
        verify_context_and_routes(fallback, src, tmp, f"fallback-{label}")

    # 3. If the single unsandboxed retry also fails, propagate without further retries.
    double_fail = run_with_fake_launch(
        exporter,
        src,
        launch_errors=(
            PlaywrightError("Chromium sandboxing failed!\nNo usable sandbox!"),
            PlaywrightError("Chromium sandboxing failed!\nNo usable sandbox!"),
        ),
    )
    if not isinstance(double_fail["error"], PlaywrightError):
        raise AssertionError(f"launch-policy: double failure did not propagate: {double_fail}")
    if [call.get("chromium_sandbox") for call in double_fail["launches"]] != [True, False]:
        raise AssertionError(f"launch-policy: double failure retried more than once: {double_fail['launches']}")

    # 4. Unrelated launch errors (including echoed --no-sandbox or paths containing
    #    "sandbox") must propagate with zero retries and zero sandbox warnings.
    unrelated_errors = (
        (
            "missing-executable",
            "BrowserType.launch: Failed to launch chromium because executable doesn't exist at /ms-playwright/chrome",
        ),
        (
            "sandbox-in-path",
            "BrowserType.launch: Failed to launch chromium because executable doesn't exist at /tmp/sandbox/chrome",
        ),
        (
            "echoed-no-sandbox-arg",
            "BrowserType.launch: Target page, context or browser has been closed\n"
            "Browser logs:\n\n"
            "<launching> /bin/false --headless --no-sandbox --user-data-dir=/tmp/sandbox-profile\n"
            "<launched> pid=18\n"
            "Call log:\n"
            "  - <launching> /bin/false --headless --no-sandbox --user-data-dir=/tmp/sandbox-profile\n"
            "  - <launched> pid=18\n"
            "  - [pid=18] <process did exit: exitCode=1, signal=null>\n",
        ),
        (
            "no-sandbox-text-in-unrelated-error",
            "BrowserType.launch: unexpected launch failure mentioning --no-sandbox",
        ),
    )
    for label, error_text in unrelated_errors:
        unrelated = run_with_fake_launch(exporter, src, launch_errors=(PlaywrightError(error_text),))
        if not isinstance(unrelated["error"], PlaywrightError):
            raise AssertionError(f"launch-policy ({label}): unrelated error was swallowed: {unrelated}")
        if [call.get("chromium_sandbox") for call in unrelated["launches"]] != [True]:
            raise AssertionError(
                f"launch-policy ({label}): unrelated launch failure was retried: {unrelated['launches']}"
            )
        if unrelated["stderr"]:
            raise AssertionError(
                f"launch-policy ({label}): unrelated launch failure emitted stderr: {unrelated['stderr']!r}"
            )

    print(
        "OK: Chromium tries sandbox first (no warning when working), warns and retries once on "
        "sandbox failure with identical policy, and propagates unrelated launch failures without retry"
    )


def strip_sandbox_warning(exporter, stderr: str) -> str:
    """Drop at most one host sandbox-fallback warning so tests work on sandboxed and Linux hosts."""
    lines = [line for line in stderr.splitlines() if line.strip()]
    warning = getattr(exporter, "SANDBOX_FALLBACK_WARNING", "")
    if warning:
        count = sum(1 for line in lines if line == warning)
        if count > 1:
            raise AssertionError(f"sandbox fallback warning printed {count} times: {stderr!r}")
        lines = [line for line in lines if line != warning]
    return "\n".join(lines)


def require_network_canary(tmp: Path) -> None:
    """Stylesheet, font, WebSocket, fetch, EventSource and image aimed at localhost never connect."""
    connections: list[object] = []
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(16)
    port = listener.getsockname()[1]

    def accept_loop() -> None:
        while True:
            try:
                connection, address = listener.accept()
            except OSError:
                return
            connections.append(address)
            connection.close()

    threading.Thread(target=accept_loop, daemon=True).start()
    try:
        src = tmp / "network-canary.html"
        src.write_text(
            "<!doctype html><meta charset='utf-8'>"
            f"<link rel='stylesheet' href='http://127.0.0.1:{port}/leak.css'>"
            f"<style>@font-face{{font-family:Leak;src:url(http://127.0.0.1:{port}/leak.woff2) format('woff2')}}"
            "text{font-family:Leak,sans-serif}</style>"
            "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 400 240' width='400' height='240'>"
            "<rect width='400' height='240' fill='#ffffff'/><text x='10' y='40'>canary</text></svg><script>\n"
            f"const target = '127.0.0.1:{port}';\n"
            "try { new WebSocket('ws://' + target + '/ws'); } catch (e) {}\n"
            "try { fetch('http://' + target + '/fetch').catch(() => {}); } catch (e) {}\n"
            "try { new EventSource('http://' + target + '/sse'); } catch (e) {}\n"
            "const img = new Image(); img.src = 'http://' + target + '/image';\n"
            "</script>",
            encoding="utf-8",
        )
        out = tmp / "network-canary.png"
        stderr = run_export_with_timeout(src, out)
        time.sleep(0.25)
    finally:
        listener.close()
    require_png(out, "network-canary")
    if connections:
        raise AssertionError(f"network-canary: {len(connections)} connection(s) reached a local listener")
    if "warning: blocked" not in stderr:
        raise AssertionError(f"network-canary: blocked requests were not reported: {stderr!r}")
    print("OK: loopback stylesheet, font, WebSocket, fetch, EventSource and image never reach a local listener")


def require_normal_load(exporter, tmp: Path) -> None:
    src = tmp / "normal-fixture.html"
    src.write_text(
        "<!doctype html>\n<html>\n<head>\n<meta charset='utf-8'>\n</head>\n<body>\n"
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 400 240' "
        "width='400' height='240' role='img' aria-labelledby='normal-title'>\n"
        "<title id='normal-title'>Normal fixture diagram</title>\n"
        "<rect width='400' height='240' fill='#ffffff'/>\n"
        "<text x='200' y='124' text-anchor='middle' font-family='sans-serif' "
        "font-size='24' fill='#111111'>normal fixture</text>\n"
        "</svg>\n</body>\n</html>\n",
        encoding="utf-8",
    )
    out = tmp / "normal-fixture.png"

    stderr = run_cli_without_scale(src, out)

    require_png(out, "normal-load")
    if png_dimensions(out) != (800, 480):
        raise AssertionError(
            "normal-load: omitted CLI scale did not produce the default 2x dimensions"
        )
    if WARNING_ANCHOR in stderr:
        raise AssertionError(f"normal-load: fallback warning fired unexpectedly\n{stderr}")
    print("OK: normal load captures with no fallback warning")


def require_encoded_paths(exporter, tmp: Path) -> None:
    # Both characters are legal filename content, not a URL fragment/escape.
    original = tmp / "normal-fixture.html"
    for filename in ("diagram #1.html", "diagram %25.html", "diagram ?draft.html"):
        # Question marks are not valid Windows filename characters.
        if "?" in filename and sys.platform == "win32":
            continue
        source = tmp / filename
        source.write_text(original.read_text(encoding="utf-8"), encoding="utf-8")
        output = tmp / (filename + ".png")
        stderr = strip_sandbox_warning(exporter, run_export(exporter, source, output))
        require_png(output, filename)
        if stderr:
            raise AssertionError(f"encoded-path capture emitted a warning: {stderr}")
    print("OK: legal filename characters are encoded in the file URL")


def run_cli_with_scale(src: Path, out: Path, scale: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(EXPORT_PNG), str(src), str(out), scale],
        capture_output=True,
        text=True,
        timeout=FALLBACK_BUDGET_SECONDS,
    )


def require_fractional_scales(exporter, tmp: Path) -> None:
    source = tmp / "normal-fixture.html"  # 400 by 240 viewBox units
    # Page layout must not change dimensions promised by the viewBox contract.
    source.write_text(source.read_text(encoding="utf-8").replace("</head>", "<style>svg { width:1200px; min-width:1200px; height:auto; }</style></head>"), encoding="utf-8")
    for scale, dimensions in (("1", (400, 240)), ("1.25", (500, 300)),
                               ("1.5", (600, 360)), ("3", (1200, 720)), ("4", (1600, 960))):
        output = tmp / f"scale-{scale}.png"
        run = run_cli_with_scale(source, output, scale)
        if run.returncode != 0:
            raise AssertionError(f"scale {scale}: packaged renderer failed\n{run.stderr}")
        require_png(output, scale)
        actual = struct.unpack(">II", output.read_bytes()[16:24])
        if actual != dimensions:
            raise AssertionError(f"scale {scale}: expected {dimensions}, got {actual}")
    for viewbox in ("0 0 0 240", "0 0 400 0", "not-a-viewbox"):
        broken = tmp / "invalid-viewbox.html"
        broken.write_text(source.read_text(encoding="utf-8").replace("viewBox='0 0 400 240'", f"viewBox='{viewbox}'"), encoding="utf-8")
        output = tmp / "invalid-viewbox.png"
        try:
            run_export(exporter, broken, output)
        except Exception as exc:
            if "viewBox" not in str(exc) or output.exists():
                raise AssertionError(f"invalid viewBox failed incorrectly: {exc}")
        else:
            raise AssertionError(f"invalid viewBox {viewbox!r} was accepted")
    for scale in ("0.5", "4.1", "nan", "inf", "not-a-number"):
        output = tmp / "invalid-scale.png"
        run = run_cli_with_scale(source, output, scale)
        if run.returncode == 0:
            raise AssertionError(f"invalid scale {scale} was accepted")
        if "scale" not in run.stderr:
            raise AssertionError(f"invalid scale {scale} failed without a scale diagnostic\n{run.stderr}")
        if output.exists():
            raise AssertionError(f"invalid scale {scale} wrote a PNG")
    print("OK: fractional scales produce exact dimensions; invalid scales fail")


def require_other_errors_propagate(exporter, tmp: Path) -> None:
    missing = tmp / "does-not-exist.html"
    out = tmp / "never.png"
    try:
        run_export(exporter, missing, out)
    except Exception as exc:
        if type(exc).__name__ == "TimeoutError":
            raise AssertionError(
                "missing-source: goto failure surfaced as a TimeoutError; "
                "the fallback caught the wrong error class"
            )
        print(f"OK: non-timeout failure propagates ({type(exc).__name__})")
        return
    raise AssertionError("missing-source: expected goto on a missing file to raise")



def require_outside_content_blocked(exporter, tmp: Path) -> None:
    """Local images, frames and stylesheets must not reach the exported picture."""
    (tmp / "secret.svg").write_text(
        "<svg xmlns='http://www.w3.org/2000/svg' width='400' height='240'><rect width='400' height='240' fill='#f00'/></svg>",
        encoding="utf-8",
    )
    (tmp / "secret.css").write_text("svg rect { fill: #00f !important; }", encoding="utf-8")
    pixel = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='9' height='9'/%3E"
    source = tmp / "outside.html"
    body = (
        '<!doctype html>%s'
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 240"><rect width="400" height="240" fill="#cccccc"/>%s</svg>'
    )
    inline = f'<image href="{pixel}" width="9" height="9"/>'
    source.write_text(body % ("", inline), encoding="utf-8")
    clean = tmp / "outside-clean.png"
    clean_stderr = strip_sandbox_warning(exporter, run_export(exporter, source, clean))
    if clean_stderr:
        raise AssertionError(f"a data: image was blocked: {clean_stderr!r}")
    clean_bytes = clean.read_bytes()

    # A local sibling stylesheet must be blocked and must not change the PNG.
    source.write_text(body % ('<link rel="stylesheet" href="secret.css">', inline), encoding="utf-8")
    css_out = tmp / "outside-css.png"
    css_stderr = run_export(exporter, source, css_out)
    if "warning: blocked" not in css_stderr or "secret.css" not in css_stderr:
        raise AssertionError(f"local stylesheet was not reported as blocked: {css_stderr!r}")
    if css_out.read_bytes() != clean_bytes:
        raise AssertionError("local sibling stylesheet altered the exported PNG")

    for content in (
        '<image href="secret.svg" width="400" height="240"/>',
        '<foreignObject width="400" height="240"><iframe src="secret.svg" width="400" height="240"></iframe></foreignObject>',
    ):
        # A file that exists must look exactly like one that does not.
        outputs = []
        for name in ("secret.svg", "absent.svg"):
            source.write_text(body % ("", inline + content.replace("secret.svg", name)), encoding="utf-8")
            output = tmp / f"outside-{name}.png"
            stderr = run_export(exporter, source, output)
            if "warning: blocked" not in stderr or name not in stderr:
                raise AssertionError(f"outside content was not reported: {stderr!r}")
            outputs.append(output.read_bytes())
        if outputs[0] != outputs[1]:
            raise AssertionError(f"outside content was drawn into the PNG: {content}")
    print("OK: local stylesheets, images and frames are blocked; data: images load")


def require_static_motion_frame(exporter, tmp: Path) -> None:
    # Exercise the exact shipped controller, avoiding external font requests.
    source = (ROOT / "skills/diagram-design/assets/example-policy-trace-animated.html").read_text(encoding="utf-8")
    source = re.sub(r"<link\b[^>]*>", "", source, flags=re.I)
    src = tmp / "motion-fixture.html"
    src.write_text(source, encoding="utf-8")
    first, second = tmp / "motion-first.png", tmp / "motion-second.png"
    run_export(exporter, src, first)
    run_export(exporter, src, second)
    require_png(first, "static-motion")
    if first.read_bytes() != second.read_bytes():
        raise AssertionError("motion captures from the same static source are not identical")

    # A broken controller must fail rather than silently capture hidden steps.
    broken = re.sub(r"<script\b[^>]*>.*?</script>", "", source, flags=re.I | re.S)
    broken = broken.replace('data-frame="static" data-static-frame=', 'data-frame="start" data-static-frame=', 1)
    src.write_text(broken, encoding="utf-8")
    never = tmp / "incomplete.png"
    try:
        run_export(exporter, src, never)
    except RuntimeError as exc:
        if "static" not in str(exc) or never.exists():
            raise AssertionError(f"incomplete motion frame failed incorrectly: {exc}")
    else:
        raise AssertionError("incomplete motion frame was exported without an error")
    print("OK: motion exports show the complete static frame, repeat identically, and reject incomplete roots")

def require_channel_contract(exporter) -> None:
    """Channel selection is explicit; defaults and launch errors are preserved."""
    for options, channel in (([], None), (["--channel", "msedge"], "msedge")):
        for scale_args, scale in (([], 2), (["1.25"], 1.25)):
            with patch.object(sys, "argv", [str(EXPORT_PNG), "in.html", "out.png", *scale_args, *options]):
                with patch.object(exporter, "rasterize") as render:
                    assert exporter.main() == 0
                    render.assert_called_once_with(Path("in.html"), Path("out.png"), scale, channel=channel)
    for channel in (None, "msedge", "chrome", "unavailable-channel"):
        context = MagicMock()
        launch = context.__enter__.return_value.chromium.launch
        launch.side_effect = RuntimeError("browser unavailable")
        with patch.object(exporter, "sync_playwright", return_value=context):
            try:
                if channel is None:
                    exporter.rasterize(Path("in.html"), Path("out.png"))
                else:
                    exporter.rasterize(Path("in.html"), Path("out.png"), channel=channel)
            except RuntimeError as exc:
                assert str(exc) == "browser unavailable"
            else:
                raise AssertionError("browser launch failure was swallowed")
        launch.assert_called_once_with(
            channel=channel, chromium_sandbox=True, args=[f"--host-resolver-rules={exporter.RESOLVER_RULE}"]
        )
    # The sandbox retry must stay on the browser the caller chose.
    from playwright.sync_api import Error as PlaywrightError

    playwright = MagicMock()
    playwright.chromium.launch.side_effect = [PlaywrightError("No usable sandbox!"), MagicMock()]
    with contextlib.redirect_stderr(io.StringIO()):
        exporter.launch_chromium(playwright, "chrome")
    calls = [(call.kwargs["channel"], call.kwargs["chromium_sandbox"]) for call in playwright.chromium.launch.call_args_list]
    assert calls == [("chrome", True), ("chrome", False)], calls
    print("OK: CLI/API channels preserve defaults, fractional scales, and launch failures")


def ignore_host_proxy() -> None:
    """The stall fixtures supply their own proxy; the exporter must not see the host's."""
    for name in [name for name in os.environ if name.lower().endswith("_proxy")]:
        del os.environ[name]
    os.environ["no_proxy"] = "*"  # also stops urllib reading system settings


def main() -> int:
    ignore_host_proxy()
    try:
        import playwright  # noqa: F401
    except ImportError:
        print("SKIP: playwright is not installed; packaged export tests skipped")
        return 0

    exporter = load_exporter()
    require_channel_contract(exporter)
    with tempfile.TemporaryDirectory(prefix="diagram-export-wait-") as raw_tmp:
        tmp = Path(raw_tmp)
        require_launch_policy(exporter, tmp)
        require_proxy_fonts(exporter)
        require_network_canary(tmp)
        require_stalled_fallback(tmp)
        require_stalled_font_fallback(tmp)
        require_normal_load(exporter, tmp)
        require_encoded_paths(exporter, tmp)
        require_fractional_scales(exporter, tmp)
        require_other_errors_propagate(exporter, tmp)
        require_static_motion_frame(exporter, tmp)
        require_outside_content_blocked(exporter, tmp)
    print("All export-wait cases passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
