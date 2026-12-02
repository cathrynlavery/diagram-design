#!/usr/bin/env python3
"""Adversarial tests for verify-motion.py and its canonical template."""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERIFIER = ROOT / "scripts/verify-motion.py"
SEMANTIC_VERIFIER = ROOT / "scripts/verify-semantic-motion.py"
TEMPLATE = ROOT / "skills/diagram-design/assets/template-motion.html"
EXAMPLE = ROOT / "skills/diagram-design/assets/example-policy-trace-animated.html"
SELF_CHECK = ROOT / "skills/diagram-design/scripts/self_check.py"


def load_self_check():
    spec = importlib.util.spec_from_file_location("self_check", SELF_CHECK)
    if spec is None or spec.loader is None:
        raise AssertionError("could not load self_check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def svg_names(parser) -> list[tuple[object, ...]]:
    """Summarize what a parser captured as each SVG's accessible name."""
    summary = []
    for svg in parser.svgs:
        title, desc = svg["title"], svg["desc"]
        summary.append(
            (
                svg["first"],
                title.get("attrs", {}).get("id"),
                str(title.get("text", "")).strip(),
                desc.get("attrs", {}).get("id"),
                str(desc.get("text", "")).strip(),
            )
        )
    return summary


def load_verifier():
    spec = importlib.util.spec_from_file_location("verify_motion", VERIFIER)
    if spec is None or spec.loader is None:
        raise AssertionError("could not load verify-motion.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_semantic_verifier():
    spec = importlib.util.spec_from_file_location("verify_semantic_motion", SEMANTIC_VERIFIER)
    if spec is None or spec.loader is None:
        raise AssertionError("could not load verify-semantic-motion.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    module = load_verifier()
    semantic_module = load_semantic_verifier()
    self_check_module = load_self_check()
    source = TEMPLATE.read_text(encoding="utf-8")

    with tempfile.TemporaryDirectory(prefix="verify-motion-") as temporary:
        directory = Path(temporary)

        def check(name: str, html: str, expected: str | None) -> None:
            path = directory / f"{name}.html"
            path.write_text(html, encoding="utf-8")
            errors = module.verify(path)
            if expected is None:
                if errors:
                    raise AssertionError(f"{name}: expected pass, got {errors}")
                print(f"OK: {name} accepted")
            else:
                if not any(expected in error for error in errors):
                    raise AssertionError(f"{name}: expected {expected!r}, got {errors}")
                print(f"OK: {name} rejected — {expected}")

        check("canonical-template", source, None)
        decorative = ('<svg aria-hidden="true" focusable="false" viewBox="0 0 12 12">'
                      '<path d="M2 2 L10 2 L10 10 L2 10 Z"/></svg>')
        check("decorative-header-icon", source.replace("<body>", "<body>" + decorative, 1), None)
        check("only-decorative-svgs", source.replace('<svg ', '<svg aria-hidden="true" ', 1),
              "motion document needs an accessible SVG")
        check("unnamed-accessible-header-icon", source.replace("<body>",
              "<body>" + decorative.replace(' aria-hidden="true"', ''), 1), "needs role=img")
        script_free_none = re.sub(
            r"<script\b[^>]*>.*?</script\s*>", "", source, flags=re.IGNORECASE | re.DOTALL
        )
        script_free_none = re.sub(
            r"<div data-motion-controls.*?</div>", "", script_free_none, flags=re.DOTALL
        )
        script_free_none = re.sub(
            r"<p class=\"sr-only\" data-motion-status.*?</p>", "", script_free_none, flags=re.DOTALL
        )
        script_free_none = re.sub(
            r"\sdata-motion-item\sdata-step=\"\d+\"", "", script_free_none
        )
        script_free_none = script_free_none.replace(
            'data-motion-mode="step" data-step-count="5"',
            'data-motion-mode="none" data-step-count="0"',
            1,
        )
        check("script-free-none", script_free_none, None)
        none_with_controls = script_free_none.replace(
            "</main>", '<div data-motion-controls></div></main>', 1
        )
        check(
            "none-with-controls",
            none_with_controls,
            "none mode must not expose playback controls or live status",
        )
        loop_two = script_free_none.replace(
            'data-motion-mode="none" data-step-count="0"',
            'data-motion-mode="loop" data-step-count="2"',
            1,
        ).replace(
            "</main>",
            '<span data-motion-item data-step="1" aria-label="one"></span>'
            '<span data-motion-item data-step="2" aria-label="two"></span></main>',
            1,
        )
        check(
            "loop-two-semantic-items",
            loop_two,
            "loop mode allows at most one semantic item",
        )
        example_errors = module.verify(EXAMPLE)
        if example_errors:
            raise AssertionError(f"shipped example: expected pass, got {example_errors}")
        print("OK: shipped animated example accepted")

        shipped = module.shipped_motion_files()
        required_shipped = {TEMPLATE, EXAMPLE}
        if not required_shipped.issubset(set(shipped)):
            raise AssertionError(f"incomplete shipped motion inventory: {shipped}")
        print("OK: required shipped motion inventory is parsed and complete")
        check(
            "bad-mode",
            source.replace('data-motion-mode="step"', 'data-motion-mode="cinematic"', 1),
            "data-motion-mode must be one of",
        )
        check(
            "too-many-steps",
            source.replace('data-step-count="5"', 'data-step-count="9"', 1),
            "semantic step count must be 1..8",
        )
        check(
            "step-gap",
            source.replace('data-step="4" aria-label="Step 4', 'data-step="3" aria-label="Step 4', 1),
            "semantic steps must be contiguous",
        )
        check(
            "missing-pause",
            source.replace('data-motion-action="pause"', 'data-motion-action="stop"', 1),
            "missing actions: pause",
        )
        check(
            "bad-live-region",
            source.replace('aria-live="polite"', 'aria-live="assertive"', 1),
            "motion status needs role=status",
        )
        status_line = (
            '    <p class="sr-only" data-motion-status role="status" '
            'aria-live="polite" aria-atomic="true"></p>'
        )
        check(
            "status-inside-hidden-controls",
            source.replace(
                f"    </div>\n{status_line}",
                f"{status_line}\n    </div>",
                1,
            ),
            "motion status must be outside data-motion-controls",
        )
        check(
            "hidden-fallback",
            source.replace('data-motion-item data-step="1"', 'data-motion-item data-step="1" style="opacity:0"', 1),
            "fallback must be visible",
        )
        check(
            "decorative-focus",
            source.replace('data-motion-decorative aria-hidden="true" focusable="false"', 'data-motion-decorative aria-hidden="false" focusable="true"', 1),
            "needs aria-hidden=true and focusable=false",
        )
        check(
            "missing-reduced-motion",
            source.replace("prefers-reduced-motion", "user-reduced-motion"),
            "missing reduced-motion CSS fallback",
        )
        check(
            "comment-cannot-spoof-reduced-motion",
            source.replace(
                "@media (prefers-reduced-motion: reduce)",
                "@media (user-reduced-motion: reduce)",
                1,
            ).replace("</style>", "  /* prefers-reduced-motion */\n  </style>", 1),
            "missing reduced-motion CSS fallback",
        )
        check(
            "string-cannot-spoof-reduced-motion",
            source.replace(
                "@media (prefers-reduced-motion: reduce)",
                "@media (user-reduced-motion: reduce)",
                1,
            ).replace(
                "</style>",
                '  .fake::after { content: "@media (prefers-reduced-motion: reduce) { '
                '[data-motion-controls] { display: none !important; } }"; }\n  </style>',
                1,
            ),
            "missing reduced-motion CSS fallback",
        )
        check(
            "string-cannot-spoof-print",
            source.replace("@media print", "@media screen", 1).replace(
                "</style>",
                '  .fake::after { content: "@media print { '
                '[data-motion-controls] { display: none !important; } }"; }\n  </style>',
                1,
            ),
            "missing print CSS fallback",
        )
        check(
            "multiline-bad-string-cannot-spoof-print",
            source.replace("@media print", "@media screen", 1).replace(
                "</style>",
                '  .fake::after {\n    content: "@media print {\n'
                '      [data-motion-controls] { display: none !important; }\n    }";\n  }\n  </style>',
                1,
            ),
            "missing print CSS fallback",
        )
        check(
            "string-brace-inside-media-block",
            source.replace(
                "      [data-motion-controls] { display: none !important; }\n    }",
                '      .note::after { content: "}"; }\n'
                "      [data-motion-controls] { display: none !important; }\n    }",
                1,
            ),
            None,
        )
        check(
            "string-cannot-spoof-static-override",
            source.replace('data-motion="static"', 'data-motion="still"').replace(
                "</style>",
                '  .fake::after { content: "html[data-motion=\'static\']"; }\n  </style>',
                1,
            ),
            "missing deterministic static override",
        )
        if module.css_at_rule_blocks('.fake { content: "@media print { x }"; }', r"@media\s+print\b"):
            raise AssertionError("css_at_rule_blocks matched @media inside quoted string")
        print("OK: css_at_rule_blocks ignores quoted strings")
        check(
            "unclosed-url-does-not-hide-next-style",
            source.replace(
                "</style>",
                "  .unused { background: url(foo\n  </style>\n  <style>\n"
                "    [data-motion-item] { opacity: 0; }\n  </style>",
                1,
            ),
            "unscoped data-motion-item hiding",
        )
        check(
            "unclosed-brace-does-not-hide-next-style",
            source.replace(
                "</style>",
                "  .unused {\n  </style>\n  <style>\n"
                "    [data-motion-item] { opacity: 0; }\n  </style>",
                1,
            ),
            "unscoped data-motion-item hiding",
        )
        check(
            "escaped-media-print-cannot-satisfy-print-fallback",
            source.replace("@media print", r"@media\z print", 1),
            "missing print CSS fallback",
        )
        check(
            "escaped-newline-media-print-cannot-satisfy-print-fallback",
            source.replace("@media print", "@media\\\nprint", 1),
            "missing print CSS fallback",
        )
        check(
            "escaped-reduced-motion-cannot-satisfy-fallback",
            source.replace(
                "prefers-reduced-motion: reduce",
                r"prefers-reduced-motion\z: reduce",
                1,
            ),
            "missing reduced-motion CSS fallback",
        )
        check(
            "reduced-motion-controls-visible",
            source.replace(
                "[data-motion-controls] { display: none !important; }",
                "[data-motion-controls] { display: flex !important; }",
                1,
            ),
            "missing reduced-motion hidden controls",
        )
        check(
            "hidden-controls-overridden",
            source.replace("[data-motion-controls][hidden] { display: none !important; }", "", 1),
            "missing hidden control override",
        )
        check(
            "comment-cannot-spoof-script-contract",
            source.replace("'visibilitychange'", "'pagehide'", 1).replace(
                "    })();",
                "      // visibilitychange\n    })();",
                1,
            ),
            "missing background-tab pause",
        )
        check(
            "missing-static-override",
            source.replace('data-motion="static"', 'data-motion="still"'),
            "missing deterministic static override",
        )
        check(
            "late-title",
            source.replace(
                '<title id="template-motion-title">',
                '<g></g><title id="template-motion-title">',
                1,
            ),
            "title must be its first child",
        )

        # Only the root <svg>'s direct <title>/<desc> name the diagram, as in
        # self_check.py. A descendant title (a tooltip on a group, or inside an
        # aria-hidden icon <svg>) must neither fail a valid root name nor stand
        # in for a missing, empty, or mislabelled one.
        root_title = '<title id="template-motion-title">Request evaluation</title>'
        root_desc = (
            '<desc id="template-motion-desc">A request is validated, evaluated '
            "against a policy, queued, and appended to an audit log.</desc>"
        )
        step_two = '<g data-motion-item data-step="2" aria-label="Step 2: Policy passed">'
        for fragment in (root_title, root_desc, step_two):
            if source.count(fragment) != 1:
                raise AssertionError(f"template fixture anchor drifted: {fragment!r}")

        def nested(html: str, child: str) -> str:
            return html.replace(step_two, f"{step_two}\n        {child}", 1)

        nested_title_cases = [
            (
                "nested-group-title",
                nested(source, "<title>Policy rule 2 passed</title>"),
                None,
            ),
            (
                "nested-group-desc",
                nested(source, "<desc>Rule 2 allows the request.</desc>"),
                None,
            ),
            (
                "nested-icon-title",
                nested(
                    source,
                    '<svg x="364" y="136" width="24" height="24" viewBox="0 0 24 24" '
                    'aria-hidden="true"><title>Shield</title>'
                    '<path d="M12 3l8 4v5c0 5-8 9-8 9s-8-4-8-9V7z"/></svg>',
                ),
                None,
            ),
            (
                "nested-title-masks-wrong-root-id",
                nested(
                    source.replace(
                        root_title, '<title id="motion-title">Request evaluation</title>', 1
                    ),
                    '<title id="template-motion-title">Policy rule 2 passed</title>',
                ),
                "aria-labelledby must name title then desc",
            ),
            (
                "nested-title-fills-empty-root-title",
                nested(
                    source.replace(root_title, '<title id="template-motion-title"></title>', 1),
                    '<title id="template-motion-title">Policy rule 2 passed</title>',
                ),
                "needs non-empty title and desc",
            ),
            (
                "nested-desc-replaces-missing-root-desc",
                nested(source.replace(root_desc, "", 1), root_desc),
                "needs non-empty title and desc",
            ),
            (
                "nested-title-replaces-missing-root-title",
                nested(source.replace(root_title, "", 1), root_title),
                "needs non-empty title and desc",
            ),
        ]
        for name, html, expected in nested_title_cases:
            check(name, html, expected)
            motion_names = svg_names(module.parsed_document(html))
            self_check_names = svg_names(self_check_module.parsed_document(html))
            if motion_names != self_check_names:
                raise AssertionError(
                    f"{name}: verify-motion captured {motion_names}, "
                    f"self_check captured {self_check_names}"
                )
            print(f"OK: {name} parsed identically by verify-motion and self_check")

        check(
            "color-only-stage",
            source.replace('aria-label="Step 1: Request received"', 'aria-description="accent stage"', 1),
            "needs a non-color aria-label",
        )
        check(
            "unicode-step-count",
            source.replace('data-step-count="5"', 'data-step-count="٥"', 1),
            "data-step-count must be an ASCII decimal integer",
        )
        check(
            "underscored-item-step",
            source.replace('data-step="1"', 'data-step="1_0"', 1),
            "non-ASCII-decimal data-step",
        )
        check(
            "double-space-ready-scope",
            source.replace(
                ".motion-ready [data-motion-item] {",
                ".motion-ready  [data-motion-item] {",
                1,
            ),
            None,
        )
        check(
            "comma-unscoped-opacity",
            source.replace(
                ".motion-ready [data-motion-item] {\n      opacity: .12;",
                ".motion-ready [data-motion-item], [data-motion-item] {\n      opacity: 0;",
                1,
            ),
            "unscoped data-motion-item hiding",
        )
        check(
            "unscoped-visibility",
            source.replace(
                "</style>",
                "  [data-motion-root] > [data-motion-item] { visibility: hidden; }\n  </style>",
                1,
            ),
            "unscoped data-motion-item hiding",
        )
        check(
            "unscoped-display",
            source.replace(
                "</style>",
                "  [data-motion-item] { display: none; }\n  </style>",
                1,
            ),
            "unscoped data-motion-item hiding",
        )
        check(
            "unscoped-infinite-iteration-count",
            source.replace(
                "</style>",
                "  .motion-ready [data-motion-item] { animation-iteration-count: infinite; }\n  </style>",
                1,
            ),
            "infinite animation must be scoped to data-motion-mode=loop",
        )
        check(
            "null-test-frame",
            source.replace("requestedStep !== null", "true", 1),
            "missing non-null test frame validation",
        )
        check(
            "fractional-test-frame",
            source.replace("Number.isSafeInteger(parsedStep)", "Number.isFinite(parsedStep)", 1),
            "missing integer test frame validation",
        )
        check(
            "negative-test-frame",
            source.replace("/^\\d+$/.test(requestedStep)", "/^-?\\d+$/.test(requestedStep)", 1),
            "missing non-negative decimal test frame validation",
        )
        check(
            "modified-replay-shortcut",
            source.replace(
                "!event.ctrlKey && !event.metaKey && !event.altKey && ",
                "",
                1,
            ),
            "missing modified-shortcut guard",
        )
        check(
            "over-budget-test-frame",
            source.replace(" && parsedStep <= count", "", 1),
            "missing bounded test frame validation",
        )
        check(
            "modified-controller",
            source.replace(
                "const params = new URLSearchParams(location.search);",
                "const params = new URLSearchParams(location.search); void 0;",
                1,
            ),
            "must exactly match the controller in template-motion.html",
        )
        ready_line = "        root.classList.add('motion-ready');\n"
        check(
            "early-motion-ready",
            source.replace(ready_line, "", 1).replace(
                "        if (staticOverride) {",
                ready_line + "        if (staticOverride) {",
                1,
            ),
            "motion-ready must be added only after the initial render succeeds",
        )
        check(
            "remote-controller",
            source.replace(
                "<script data-diagram-controls>",
                '<script data-diagram-controls src="https://example.invalid/controller.js">',
                1,
            ),
            "must carry only the canonical data-diagram-controls attribute",
        )
        check(
            "duplicate-controller-attribute",
            source.replace(
                "<script data-diagram-controls>",
                "<script data-diagram-controls data-diagram-controls>",
                1,
            ),
            "must carry only the canonical data-diagram-controls attribute",
        )
        controls_outside = source.replace(
            "    <div data-motion-controls",
            "  </main>\n    <div data-motion-controls",
            1,
        ).replace("  </main>\n\n  <script data-diagram-controls>", "\n  <script data-diagram-controls>", 1)
        check(
            "controls-outside-root",
            controls_outside,
            "controlled mode needs one in-root control group; found 0",
        )
        check(
            "unclosed-controller",
            source.replace("</script>", "", 1),
            "must have a closing script tag",
        )

        broken_trace = directory / "broken-trace.html"
        broken_trace.write_text(
            EXAMPLE.read_text(encoding="utf-8").replace(
                'data-trace-connector="trace-b" x1="936" y1="104" x2="936" y2="336"',
                'data-trace-connector="trace-b" x1="936" y1="104" x2="936" y2="576"',
                1,
            ),
            encoding="utf-8",
        )
        trace_errors = semantic_module.verify_example(broken_trace)
        if not any("must terminate at the first FAIL" in error for error in trace_errors):
            raise AssertionError(f"broken Trace B connector was accepted: {trace_errors}")
        print("OK: Trace B connector cannot continue through terminal rows")

        decorative_example = directory / "decorative-trace.html"
        decorative_example.write_text(
            EXAMPLE.read_text(encoding="utf-8").replace(
                "      </svg>",
                '        <circle data-motion-item data-step="3" data-motion-decorative '
                'aria-hidden="true" focusable="false" cx="0" cy="0" r="1"/>\n'
                "      </svg>",
                1,
            ),
            encoding="utf-8",
        )
        decorative_errors = semantic_module.verify_example(decorative_example)
        if decorative_errors:
            raise AssertionError(
                f"decorative semantic-verifier item was rejected: {decorative_errors}"
            )
        print("OK: semantic verifier accepts an accessible decorative motion item")

        original_skill = semantic_module.SKILL
        try:
            missing_router = directory / "missing-router.md"
            missing_router.write_text(
                original_skill.read_text(encoding="utf-8").replace(
                    "semantic-patterns.md", "patterns.md"
                ),
                encoding="utf-8",
            )
            semantic_module.SKILL = missing_router
            markdown_errors = semantic_module.verify_markdown()
        finally:
            semantic_module.SKILL = original_skill
        if not any("must link to semantic-patterns.md" in error for error in markdown_errors):
            raise AssertionError(f"missing semantic router was accepted: {markdown_errors}")
        print("OK: missing semantic-pattern router anchor is rejected")

        try:
            missing_guide = directory / "missing-guide.md"
            missing_guide.write_text(
                original_skill.read_text(encoding="utf-8").replace(
                    f"### Visual-type guide ({semantic_module.VISUAL_TYPE_COUNT})", "### Visual guide"
                ),
                encoding="utf-8",
            )
            semantic_module.SKILL = missing_guide
            markdown_errors = semantic_module.verify_markdown()
        finally:
            semantic_module.SKILL = original_skill
        if not any(f"must contain the {semantic_module.VISUAL_TYPE_COUNT}-row visual-type guide" in error for error in markdown_errors):
            raise AssertionError(f"missing visual-guide anchor was accepted: {markdown_errors}")
        print("OK: missing visual-type guide anchor is rejected")

        cli_result = subprocess.run(
            [sys.executable, str(VERIFIER), str(TEMPLATE)],
            capture_output=True,
            text=True,
            check=False,
        )
        if cli_result.returncode != 0 or f"OK {TEMPLATE}" not in cli_result.stdout:
            raise AssertionError(f"CLI smoke test failed\n{cli_result.stdout}{cli_result.stderr}")
        print("OK: CLI accepts canonical template")

    print("All motion contract tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
