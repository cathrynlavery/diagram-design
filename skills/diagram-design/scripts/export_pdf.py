#!/usr/bin/env python3
"""Export a diagram-design HTML file to a print-ready vector PDF with Playwright.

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


def launch_chromium(playwright):
    """Launch Chromium sandboxed first; retry once unsandboxed only if sandboxing fails."""
    args = [f"--host-resolver-rules={RESOLVER_RULE}"]
    try:
        return playwright.chromium.launch(chromium_sandbox=True, args=args)
    except PlaywrightError as exc:
        if not is_sandbox_launch_error(exc):
            raise
        browser = playwright.chromium.launch(chromium_sandbox=False, args=args)
        print(SANDBOX_FALLBACK_WARNING, file=sys.stderr)
        return browser

# Margin on every side of a --page-size sheet.
PAGE_MARGIN_MM = 10

# Standard landscape sheet dimensions (width, height) in inches.
PAGE_SIZES: dict[str, tuple[str, str]] = {
    "a4": ("11.69in", "8.27in"),
    "a3": ("16.54in", "11.69in"),
    "letter": ("11in", "8.5in"),
}


_ISOLATE_SVG_JS = """
const isolateSvg = (svg) => {
    const helperStyle = document.createElement('style');
    helperStyle.textContent =
        '[data-dd-pdf-ancestor]::before, [data-dd-pdf-ancestor]::after ' +
        '{ content: none !important; display: none !important; }';
    (document.head || document.documentElement).appendChild(helperStyle);
    document.body.setAttribute('data-dd-pdf-ancestor', '');
    const keepSibling = (node) => {
        if (node.nodeType !== 1) return false;
        const tag = node.tagName.toLowerCase();
        if (tag === 'style') return true;
        if (tag === 'link' && /\\bstylesheet\\b/i.test(node.getAttribute('rel') || '')) return true;
        if (tag === 'svg' && node.querySelector('defs')) {
            for (const [prop, val] of [
                ['position', 'absolute'], ['width', '0'], ['height', '0'],
                ['overflow', 'hidden'], ['pointer-events', 'none'],
                ['margin', '0'], ['padding', '0'], ['border', '0'],
            ]) {
                node.style.setProperty(prop, val, 'important');
            }
            return true;
        }
        return false;
    };
    let child = svg;
    while (child && child !== document.body && child.parentElement) {
        const parent = child.parentElement;
        for (const node of Array.from(parent.childNodes)) {
            if (node !== child && !keepSibling(node)) node.remove();
        }
        if (parent !== document.body) {
            const wasHidden = getComputedStyle(parent).display === 'none';
            parent.setAttribute('data-dd-pdf-ancestor', '');
            for (const [prop, val] of [
                ['margin', '0'], ['padding', '0'], ['border', '0'],
                ['background', 'transparent'], ['box-shadow', 'none'],
                ['border-radius', '0'], ['width', 'auto'],
                ['max-width', 'none'], ['min-width', '0'],
                ['height', 'auto'], ['max-height', 'none'],
                ['min-height', '0'], ['aspect-ratio', 'auto'],
                ['overflow', 'visible'], ['position', 'static'],
                ['float', 'none'], ['columns', 'auto'],
                ['transform', 'none'], ['scale', 'none'],
                ['rotate', 'none'], ['translate', 'none'],
                ['zoom', '1'], ['filter', 'none'],
                ['clip-path', 'none'], ['mask', 'none'],
            ]) {
                parent.style.setProperty(prop, val, 'important');
            }
            if (!wasHidden) {
                parent.style.setProperty('display', 'block', 'important');
            }
        }
        child = parent;
    }
};
"""


def _fail(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(2)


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


def export_pdf(
    src: pathlib.Path,
    out: pathlib.Path,
    *,
    page_size: str | None = None,
    full_page: bool = False,
    network_idle_timeout_ms: int = NETWORK_IDLE_TIMEOUT_MS,
    fallback_settle_ms: int = FALLBACK_SETTLE_MS,
) -> None:
    if not src.is_file():
        _fail(f"source file not found: {src}")
    if page_size is not None and page_size not in PAGE_SIZES:
        _fail(f"unsupported page size {page_size!r}; choose from {', '.join(sorted(PAGE_SIZES))}")

    resolved = src.resolve()
    if resolved.name == "index.html" and resolved.parent.name == "assets":
        _fail("refusing to export gallery assets/index.html; specify a single diagram HTML file")

    source_uri = resolved.as_uri()
    with sync_playwright() as playwright:
        browser = launch_chromium(playwright)
        try:
            context = browser.new_context(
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
                    "typography; the PDF may not match the intended fonts",
                    file=sys.stderr,
                )
            page.evaluate("document.fonts.ready")
            if not page.locator("[data-motion-root]").evaluate_all(
                "roots => roots.every(root => root.dataset.frame === 'static')"
            ):
                raise RuntimeError("motion export requires a complete static frame")

            if page.locator("svg").count() == 0:
                _fail(f"no <svg> element found in {src}")

            svg = page.locator("svg").first
            dims = svg.evaluate(
                """el => {
                    const box = el.viewBox && el.viewBox.baseVal;
                    if (!box || ![box.width, box.height].every(n => Number.isFinite(n) && n > 0)) {
                        return null;
                    }
                    return { width: box.width, height: box.height };
                }"""
            )
            if dims is None:
                _fail("PDF export requires a nonzero finite viewBox on the root <svg>")

            if page_size is not None:
                page.emulate_media(media="print")
                if not full_page:
                    sheet_w, sheet_h = PAGE_SIZES[page_size]
                    page.evaluate(
                        f"""({{sheetW, sheetH, marginMm}}) => {{
                            const svg = document.querySelector('svg');
                            if (!svg) return;
                            const bg = getComputedStyle(document.body).backgroundColor || '#ffffff';
                            document.documentElement.style.background = bg;
                            {_ISOLATE_SVG_JS}
                            isolateSvg(svg);
                            document.body.style.margin = '0';
                            document.body.style.padding = '0';
                            document.body.style.minHeight = '0';
                            document.body.style.display = 'flex';
                            document.body.style.alignItems = 'center';
                            document.body.style.justifyContent = 'center';
                            document.body.style.background = bg;
                            // Fit the viewBox inside the printable area on both axes, so a
                            // diagram taller than the sheet's aspect is not cut off.
                            const px = inches => parseFloat(inches) * 96;
                            const margin = (marginMm / 25.4) * 96;
                            const availW = px(sheetW) - 2 * margin;
                            const availH = px(sheetH) - 2 * margin;
                            const vb = svg.viewBox.baseVal;
                            const scale = Math.min(availW / vb.width, availH / vb.height);
                            const w = Math.floor(vb.width * scale);
                            const h = Math.floor(vb.height * scale);
                            document.body.style.height = `${{Math.floor(availH)}}px`;
                            svg.style.setProperty('width', `${{w}}px`, 'important');
                            svg.style.setProperty('height', `${{h}}px`, 'important');
                            svg.style.setProperty('min-width', '0', 'important');
                            svg.style.setProperty('max-width', 'none', 'important');
                            svg.style.setProperty('display', 'block', 'important');
                        }}""",
                        {"sheetW": sheet_w, "sheetH": sheet_h, "marginMm": PAGE_MARGIN_MM},
                    )
                else:
                    sheet_w, sheet_h = PAGE_SIZES[page_size]
                    page.evaluate(
                        """({sheetW, sheetH, marginMm}) => {
                            document.querySelectorAll('[data-motion-controls], [data-motion-decorative]')
                                .forEach(el => el.remove());
                            // Freeze the layout width, then zoom the whole page so it fits
                            // the printable area on both axes and prints on one sheet.
                            const px = inches => parseFloat(inches) * 96;
                            const margin = (marginMm / 25.4) * 96;
                            // 2px reserve so zoom rounding cannot push the footer onto page 2.
                            const availW = Math.floor(px(sheetW) - 2 * margin) - 2;
                            const availH = Math.floor(px(sheetH) - 2 * margin) - 2;
                            document.querySelectorAll('.diagram-container').forEach(el => {
                                el.style.setProperty('overflow', 'visible', 'important');
                            });
                            const root = document.documentElement;
                            const width = Math.max(root.clientWidth, root.scrollWidth);
                            root.style.width = `${width}px`;
                            const height = root.scrollHeight;
                            const scale = Math.min(1, availW / width, availH / height);
                            root.style.zoom = String(Math.floor(scale * 1000) / 1000);
                            root.style.margin = '0 auto';
                        }""",
                        {"sheetW": sheet_w, "sheetH": sheet_h, "marginMm": PAGE_MARGIN_MM},
                    )
                width, height = PAGE_SIZES[page_size]
                page.pdf(
                    path=str(out),
                    width=width,
                    height=height,
                    print_background=True,
                    margin={side: f"{PAGE_MARGIN_MM}mm" for side in ("top", "right", "bottom", "left")},
                )
            elif full_page:
                page.emulate_media(media="screen")
                page.evaluate(
                    """() => {
                        document.querySelectorAll('[data-motion-controls], [data-motion-decorative]')
                            .forEach(el => el.remove());
                        document.querySelectorAll('.diagram-container').forEach(el => {
                            el.style.setProperty('overflow', 'visible', 'important');
                        });
                    }"""
                )
                body_box = page.evaluate(
                    """() => {
                        const rect = document.documentElement.getBoundingClientRect();
                        return {
                            width: Math.max(Math.ceil(document.documentElement.scrollWidth), Math.ceil(rect.width)),
                            height: Math.max(Math.ceil(document.documentElement.scrollHeight), Math.ceil(rect.height)),
                        };
                    }"""
                )
                page.pdf(
                    path=str(out),
                    width=f"{body_box['width']}px",
                    height=f"{body_box['height']}px",
                    print_background=True,
                    margin={"top": "0", "right": "0", "bottom": "0", "left": "0"},
                )
            else:
                # Diagram-only exact-bounds vector PDF: preserve screen palette (dark/light)
                # and size the page to exactly 1 CSS px per viewBox unit.
                page.emulate_media(media="screen")
                page.evaluate(
                    f"""({{width, height}}) => {{
                        const svg = document.querySelector('svg');
                        if (!svg) return;
                        const bg = getComputedStyle(document.body).backgroundColor || '#ffffff';
                        const style = document.createElement('style');
                        style.textContent = `@page {{ size: ${{width}}px ${{height}}px; margin: 0; }}`;
                        document.head.appendChild(style);
                        document.documentElement.style.margin = '0';
                        document.documentElement.style.padding = '0';
                        document.documentElement.style.background = bg;
                        {_ISOLATE_SVG_JS}
                        isolateSvg(svg);
                        document.body.style.margin = '0';
                        document.body.style.padding = '0';
                        document.body.style.minHeight = '0';
                        document.body.style.width = `${{width}}px`;
                        document.body.style.height = `${{height}}px`;
                        document.body.style.overflow = 'hidden';
                        document.body.style.background = bg;
                        for (const [axis, size] of [['width', width], ['height', height]]) {{
                            for (const prefix of ['', 'min-', 'max-']) {{
                                svg.style.setProperty(prefix + axis, `${{size}}px`, 'important');
                            }}
                        }}
                        svg.style.setProperty('display', 'block', 'important');
                    }}""",
                    dims,
                )
                page.pdf(
                    path=str(out),
                    width=f"{dims['width']}px",
                    height=f"{dims['height']}px",
                    print_background=True,
                    margin={"top": "0", "right": "0", "bottom": "0", "left": "0"},
                )
        finally:
            browser.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", type=pathlib.Path, help="diagram HTML input")
    parser.add_argument("out", nargs="?", type=pathlib.Path, default=None, help="PDF output (default: <src>.pdf)")
    parser.add_argument(
        "--page-size",
        choices=sorted(PAGE_SIZES),
        default=None,
        help="fit onto a landscape sheet (a4, a3, letter) instead of exact viewBox bounds",
    )
    parser.add_argument(
        "--full-page",
        action="store_true",
        help="include editorial header, cards, and footer instead of diagram-only SVG",
    )
    args = parser.parse_args(argv)
    out = args.out if args.out is not None else args.src.with_suffix(".pdf")
    export_pdf(args.src, out, page_size=args.page_size, full_page=args.full_page)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
