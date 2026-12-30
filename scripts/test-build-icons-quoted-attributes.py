#!/usr/bin/env python3
"""Regression tests for quote-independent URL SVG normalization."""

from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from build_icons_module import load_build_module  # noqa: E402


def main() -> int:
    build_icons = load_build_module()
    svg = (
        "<svg viewBox='0 0 32 16'>"
        "<path style='fill:#123456;stroke:#654321;opacity:.5' d='M0 0h32v16H0z'/>"
        "<circle fill='#abcdef' stroke='#111111' cx='8' cy='8' r='4'/>"
        "</svg>"
    )
    normalized = build_icons.normalize_url(svg)
    if 'viewBox="0 0 32 16"' not in normalized:
        raise AssertionError(f"single-quoted viewBox was not preserved: {normalized}")
    exponent = '<svg viewBox="0 0 1e2 5E+1"><path d="M0 0"/></svg>'
    for normalize in (build_icons.normalize_url, build_icons.normalize_devicon):
        if 'viewBox="0 0 1e2 5E+1"' not in normalize(exponent):
            raise AssertionError("viewBox numbers with exponents were not preserved")
    if any(color in normalized for color in ("#123456", "#654321", "#abcdef", "#111111")):
        raise AssertionError(f"source colors escaped normalization: {normalized}")
    path = re.search(r"<path\b([^>]*)>", normalized)
    if path is None:
        raise AssertionError(f"normalized path is missing: {normalized}")
    path_attributes = path.group(1)
    for declaration in ("fill:currentColor", "stroke:currentColor", "opacity:.5"):
        if declaration not in path_attributes:
            raise AssertionError(
                f"path lost or failed to normalize {declaration}: {normalized}"
            )
    if (
        'fill="currentColor"' not in normalized
        or 'stroke="currentColor"' not in normalized
    ):
        raise AssertionError(f"standalone quoted colours were not normalized: {normalized}")
    print("PASS: URL SVG normalization handles single-quoted attributes")

    if build_icons.refuse_active_svg(normalized) != normalized:
        raise AssertionError("passive geometry must pass unchanged")
    build_icons.refuse_active_svg('<svg><g transform="rotate(45 12 12)"><path d="M0 0"/></g></svg>')
    for label, raw in (
        ("script", "<svg><script>alert(1)</script></svg>"),
        ("event handler", '<svg><path onload="alert(1)" d="M0 0"/></svg>'),
        ("viewBox breakout", """<svg viewBox='0 0 1 1" onload="alert(1)'><path d="M0 0"/></svg>"""),
        ("outside reference", '<svg><use href="https://example.invalid/a.svg#x"/></svg>'),
        ("linked path", '<svg><path xlink:href="javascript:alert(1)" d="M0 0"/></svg>'),
        ("stylesheet url", '<svg><path style="fill:url(https://example.invalid/a)" d="M0 0"/></svg>'),
        ("HTML-escaped url", '<svg><path style="background-image:&#117;rl(https://example.invalid/a)" d="M0 0"/></svg>'),
        ("CSS-escaped url", r'<svg><path style="background-image:\75 rl(https://example.invalid/a)" d="M0 0"/></svg>'),
        ("escaped parenthesis", '<svg><path fill="url&#40;https://example.invalid/a&#41;" d="M0 0"/></svg>'),
        ("image-set", """<svg><path style="background:image-set('https://example.invalid/a' 1x)" d="M0 0"/></svg>"""),
        ("unquoted handler", "<svg><path onload=alert(1) /></svg>"),
        ("slash-separated handler", '<svg><path/onload="alert(1)"/></svg>'),
        ("foreignObject", "<svg><foreignObject><p>x</p></foreignObject></svg>"),
        ("comment", "<svg><!--><script>alert(1)</script>--></svg>"),
        (
            "prefixed script element",
            '<svg viewBox="0 0 24 24"><g xmlns:x="http://www.w3.org/2000/svg">'
            "<x:script/></g></svg>",
        ),
        (
            "prefixed unknown tag",
            '<svg viewBox="0 0 24 24"><svg:animate attributeName="x"/></svg>',
        ),
        (
            "xmlns binding on child",
            '<svg viewBox="0 0 24 24"><g xmlns:x="http://www.w3.org/2000/svg"><path d="M0 0"/></g></svg>',
        ),
        (
            "malformed viewBox attribute",
            """<svg viewBox='0 0 24 24" data-extra="1'><path d="M0 0"/></svg>""",
        ),
    ):
        try:
            build_icons.refuse_active_svg(build_icons.normalize_url(raw))
        except ValueError:
            continue
        raise AssertionError(f"icon with {label} was accepted")

    # All five normalizers must refuse active elements and malformed viewBox values.
    for norm_name, raw in (
        ("normalize_tabler", '<svg viewBox="0 0 24 24"><script></script><path d="M0 0"/></svg>'),
        ("normalize_simple", '<svg viewBox="0 0 24 24"><path onload="" d="M0 0"/></svg>'),
        ("normalize_devicon", """<svg viewBox='0 0 128 128" data-extra="1'><path d="M0 0"/></svg>"""),
        ("normalize_logz", '<svg viewBox="0 0 100 100"><animate attributeName="x"/></svg>'),
    ):
        try:
            build_icons.refuse_active_svg(getattr(build_icons, norm_name)(raw))
        except ValueError:
            continue
        raise AssertionError(f"{norm_name} accepted disallowed SVG: {raw}")

    # A rejected upstream fetch must not be written to the vendor cache.
    with tempfile.TemporaryDirectory(prefix="build-icons-cache-") as raw_tmp:
        vendor_dir = Path(raw_tmp) / "vendor"
        rejected = '<svg viewBox="0 0 24 24"><script></script><path d="M0 0"/></svg>'
        with (
            mock.patch.object(build_icons, "VENDOR_DIR", vendor_dir),
            mock.patch.object(
                build_icons,
                "ICONS",
                {"Test": [("probe", "url", "https://example.invalid/probe.svg", "Probe.")]},
            ),
            mock.patch.object(build_icons, "fetch_url", return_value=rejected),
        ):
            _md, _gallery, misses = build_icons.build()
        if not misses:
            raise AssertionError("rejected upstream icon was not reported as a miss")
        cached = vendor_dir / "url" / "probe.svg"
        if cached.exists():
            raise AssertionError(f"rejected upstream SVG was still written to vendor cache: {cached}")
    print("PASS: icons with active or outside content are refused and never cached")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
