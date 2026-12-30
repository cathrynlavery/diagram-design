#!/usr/bin/env python3
"""Rasterize the first SVG in a diagram HTML file with Playwright.

The source HTML may be untrusted and its inline script runs, so Chromium tries
to launch with its sandbox enabled first and may load only the source document,
embedded data:/blob: URIs, and HTTPS Google Fonts (fonts.googleapis.com/css2
stylesheets and fonts.gstatic.com font paths such as /s/*, /ea/*, and /l/font).
Name resolution is blocked for every other host, stopping WebSockets and other
connections outside request routing. If the host cannot start Chromium's
sandbox (for example on Linux with restricted user namespaces or in a
container), the exporter prints a warning to stderr and retries once without
Chromium's sandbox while keeping the resolver block, locked-down context, and
request allowlist active.
"""

from __future__ import annotations

import argparse
import math
import pathlib
import sys
import threading
import time
import urllib.request
from http.client import HTTPException
from urllib.parse import urlsplit

from playwright.sync_api import (
    Error as PlaywrightError,
    Request,
    Route,
    TimeoutError as PlaywrightTimeoutError,
    sync_playwright,
)

NETWORK_IDLE_TIMEOUT_MS = 15_000
FALLBACK_SETTLE_MS = 4_000
PROXY_SOCKET_TIMEOUT_S = 10
FONT_HOSTS = ("fonts.googleapis.com", "fonts.gstatic.com")
GOOGLE_FONT_EXTENSIONS = (".woff2", ".woff", ".ttf", ".otf")
# Match scripts/lint-render.py --fonts.
RESOLVER_RULE = ",".join(["MAP * ~NOTFOUND"] + [f"EXCLUDE {host}" for host in FONT_HOSTS])
# Exact Playwright/Chromium Linux sandbox-startup diagnostics (never bare "sandbox").
SANDBOX_FAILURE_MARKERS = (
    "chromium sandboxing failed!",
    "no usable sandbox!",
    "running as root without --no-sandbox is not supported",
    "the suid sandbox helper binary was found, but is not configured correctly",
    "crbug.com/357670",
    "crbug.com/638180",
)
SANDBOX_FALLBACK_WARNING = (
    "warning: Chromium's sandbox could not start on this host; this export is "
    "running without Chromium's sandbox (network and file blocking remain active). "
    "To restore the sandbox on Linux, run as a non-root user and allow Chromium "
    "unprivileged user namespaces (AppArmor profile or container seccomp policy)."
)


def is_sandbox_launch_error(exc: BaseException) -> bool:
    """Return True only when Playwright/Chromium failed specifically to start the sandbox."""
    # Ignore echoed launch command lines ("<launching> ... --no-sandbox ...") so
    # unrelated launch failures whose arguments or path mention "sandbox" are not retried.
    diagnostic = "\n".join(
        line.lower()
        for line in str(exc).splitlines()
        if not line.lstrip(" -").startswith("<launching>")
    )
    return any(marker in diagnostic for marker in SANDBOX_FAILURE_MARKERS)


def launch_chromium(playwright, channel: str | None = None):
    """Launch Chromium sandboxed first; retry once unsandboxed only if sandboxing fails."""
    args = [f"--host-resolver-rules={RESOLVER_RULE}"]
    try:
        return playwright.chromium.launch(channel=channel, chromium_sandbox=True, args=args)
    except PlaywrightError as exc:
        if not is_sandbox_launch_error(exc):
            raise
        browser = playwright.chromium.launch(channel=channel, chromium_sandbox=False, args=args)
        print(SANDBOX_FALLBACK_WARNING, file=sys.stderr)
        return browser


def exact_size_scale(value: str) -> float:
    try:
        scale = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("scale must be a number") from exc
    if not math.isfinite(scale) or not 1 <= scale <= 4:
        raise argparse.ArgumentTypeError("scale must be between 1 and 4")
    return scale


def is_google_font_path(path: str) -> bool:
    """Match font paths served by fonts.gstatic.com (/s/*, /ea/*, and /l/font)."""
    if ".." in path.split("/"):
        return False
    if path == "/l/font":
        return True
    return path.startswith(("/s/", "/ea/")) and path.endswith(GOOGLE_FONT_EXTENSIONS)


def request_allowed(request: Request, source_uri: str) -> bool:
    """Allow only the source document, embedded data:/blob: URIs, and HTTPS Google Fonts."""
    url = urlsplit(request.url)
    if url.scheme == "file":
        if request.resource_type != "document":
            return False
        try:
            parent_frame = request.frame.parent_frame
        except PlaywrightError:
            # A popup's first navigation has no frame yet; only the diagram page may load.
            return False
        if parent_frame is not None:
            return False
        return url._replace(query="", fragment="").geturl() == source_uri
    if url.scheme in ("data", "blob"):
        return True
    if url.scheme != "https":
        return False
    # Exact netloc: Chromium drops the default port, so any custom port or userinfo fails closed.
    if request.resource_type == "stylesheet":
        return url.netloc == "fonts.googleapis.com" and url.path == "/css2"
    if request.resource_type == "font":
        return url.netloc == "fonts.gstatic.com" and is_google_font_path(url.path)
    return False


def proxy_for(url: str) -> str | None:
    """The environment or system proxy this host uses for the URL, as urllib reports it."""
    proxies = urllib.request.getproxies()
    proxy = proxies.get("https") or proxies.get("all")
    return None if urllib.request.proxy_bypass(urlsplit(url).hostname or "") else proxy


def warn_failed_font(request: Request) -> None:
    """Report a font Chromium could not reach, such as behind a proxy urllib cannot see."""
    failure = request.failure or ""
    # Requests this exporter aborts are already reported.
    if urlsplit(request.url).hostname in FONT_HOSTS and failure not in ("net::ERR_ABORTED", "net::ERR_FAILED"):
        print(
            f"warning: could not load {request.url} ({failure}); captured with fallback "
            "typography. Behind a proxy, set HTTPS_PROXY.",
            file=sys.stderr,
        )


def fetch_font(url: str, proxy: str, headers: dict[str, str], deadline: float):
    """Return (status, headers, body), or the error, never later than the deadline."""
    outcome: list = []
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"https": proxy}))

    def download() -> None:
        try:
            with opener.open(
                urllib.request.Request(url, headers=headers), timeout=PROXY_SOCKET_TIMEOUT_S
            ) as response:
                kept = {
                    name: response.headers[name]
                    for name in ("Content-Type", "Access-Control-Allow-Origin")
                    if response.headers[name]
                }
                body = bytearray()
                while chunk := response.read1(65536):
                    if time.monotonic() > deadline:
                        return
                    body += chunk
                outcome.append((response.status, kept, bytes(body)))
        except (OSError, HTTPException) as exc:
            outcome.append(exc)

    if time.monotonic() >= deadline:
        return TimeoutError("timed out")
    # A socket timeout bounds each wait, not a slow trickle, so bound the whole download.
    worker = threading.Thread(target=download, daemon=True)
    worker.start()
    worker.join(max(0.0, deadline - time.monotonic()))
    return outcome[0] if outcome else TimeoutError("timed out")


def fulfill_through_proxy(
    route: Route, request: Request, proxy: str, deadline: float
) -> None:
    """Fetch an allowed font file here; the resolver rule keeps Chromium off the proxy."""
    headers = {k: v for k, v in request.headers.items() if k.lower() != "accept-encoding"}
    result = fetch_font(request.url, proxy, headers, deadline)
    if isinstance(result, Exception):
        print(
            f"warning: could not load {request.url} through the proxy ({result}); "
            "captured with fallback typography",
            file=sys.stderr,
        )
        route.abort()
        return
    status, kept, body = result
    route.fulfill(status=status, headers=kept, body=body)


def block_outside_content(
    route: Route, request: Request, source_uri: str, font_deadline: float
) -> None:
    """Enforce the request allowlist and report blocked resources on stderr."""
    if request_allowed(request, source_uri):
        proxy = proxy_for(request.url) if urlsplit(request.url).scheme == "https" else None
        if proxy:
            fulfill_through_proxy(route, request, proxy, font_deadline)
        else:
            route.continue_()
        return
    print(f"warning: blocked {request.url}; embed it as a data: URI to export it", file=sys.stderr)
    route.abort()


def rasterize(
    src: pathlib.Path,
    out: pathlib.Path,
    scale: float = 2,
    *,
    channel: str | None = None,
    network_idle_timeout_ms: int = NETWORK_IDLE_TIMEOUT_MS,
    fallback_settle_ms: int = FALLBACK_SETTLE_MS,
) -> None:
    source_uri = src.resolve().as_uri()
    with sync_playwright() as playwright:
        browser = launch_chromium(playwright, channel)
        try:
            context = browser.new_context(
                device_scale_factor=scale,
                accept_downloads=False,
                bypass_csp=False,
                ignore_https_errors=False,
                permissions=[],
                service_workers="block",
            )
            # One budget for every proxied font, so slow downloads cannot outlast the font wait.
            font_deadline = time.monotonic() + network_idle_timeout_ms / 1000
            context.route(
                "**/*",
                lambda route, request=None: block_outside_content(
                    route, request or route.request, source_uri, font_deadline
                ),
            )
            page = context.new_page()
            page.on("requestfailed", warn_failed_font)
            page.goto(
                source_uri + "?motion=static",
                wait_until="domcontentloaded",
            )
            try:
                page.wait_for_load_state("networkidle", timeout=network_idle_timeout_ms)
            except PlaywrightTimeoutError:
                # Proxied networks may stall webfont subrequests past any deadline.
                # Cancel the outstanding load so capture cannot block on it again.
                page.evaluate("window.stop()")
                page.wait_for_timeout(fallback_settle_ms)
                print(
                    "warning: webfont request stalled - captured with fallback "
                    "typography; the PNG may not match the intended fonts",
                    file=sys.stderr,
                )
            page.evaluate("document.fonts.ready")
            if not page.locator("[data-motion-root]").evaluate_all(
                "roots => roots.every(root => root.dataset.frame === 'static')"
            ):
                raise RuntimeError("motion export requires a complete static frame")
            svg = page.locator("svg").first
            # Capture at one CSS pixel per viewBox unit before applying the multiplier.
            svg.evaluate(
                """el => {
                    const box = el.viewBox.baseVal;
                    if (![box.width, box.height].every(n => Number.isFinite(n) && n > 0))
                        throw new Error('PNG export requires a nonzero finite viewBox');
                    for (const [axis, size] of [['width', box.width], ['height', box.height]])
                        for (const prefix of ['', 'min-', 'max-'])
                            el.style.setProperty(prefix + axis, size + 'px', 'important');
                }"""
            )
            # Release every clipping ancestor so a wide SVG is captured whole.
            svg.evaluate(
                "el => { for (let a = el.parentElement; a; a = a.parentElement) "
                "a.style.setProperty('overflow', 'visible', 'important'); }"
            )
            svg.screenshot(path=out, omit_background=True)
        finally:
            browser.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", type=pathlib.Path, help="diagram HTML input")
    parser.add_argument("out", type=pathlib.Path, help="PNG output")
    parser.add_argument("scale", nargs="?", type=exact_size_scale, default=2)
    parser.add_argument(
        "--channel",
        help="Installed Chromium browser channel, e.g. msedge or chrome; "
        "default: Playwright's bundled Chromium",
    )
    args = parser.parse_args()
    rasterize(args.src, args.out, args.scale, channel=args.channel)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
