#!/usr/bin/env python3
"""Regression tests for the problem-investigation topology verifier."""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERIFIER = (
    ROOT
    / "skills/diagram-design/scripts/verify_problem_investigation.py"
)
EXAMPLE = ROOT / "skills/diagram-design/assets/example-problem-investigation.html"


def load_verifier():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location(
        "diagram_design_verify_problem_investigation", VERIFIER
    )
    if spec is None or spec.loader is None:
        raise AssertionError("could not load verify-problem-investigation.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def remove_dependency(source: str, start: str, end: str) -> str:
    return re.sub(
        rf'<(?:path|line)\b[^>]*data-problem-from="{re.escape(start)}"'
        rf'[^>]*data-problem-to="{re.escape(end)}"[^>]*/>',
        "",
        source,
        flags=re.DOTALL,
    )


def swap_dependency_targets(source: str, first: str, second: str) -> str:
    first_marker = "__PROBLEM_TARGET_FIRST__"
    second_marker = "__PROBLEM_TARGET_SECOND__"
    return (
        source.replace(f'data-problem-to="{first}"', f'data-problem-to="{first_marker}"', 1)
        .replace(f'data-problem-to="{second}"', f'data-problem-to="{second_marker}"', 1)
        .replace(first_marker, second)
        .replace(second_marker, first)
    )


class ProblemInvestigationVerifierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_verifier()
        cls.source = EXAMPLE.read_text(encoding="utf-8")

    def assert_error(self, source: str, needle: str) -> None:
        errors = self.module.verify(source, source_name="fixture")
        self.assertTrue(
            any(needle in error for error in errors),
            f"expected {needle!r}; got {errors!r}",
        )

    def test_accepts_the_shipped_example(self):
        self.assertEqual(self.module.verify(self.source, source_name="example"), [])

    def test_cli_legacy_console_escapes_non_ascii_paths(self):
        with tempfile.TemporaryDirectory() as scratch:
            candidate = Path(scratch) / "\u56fe.html"
            for content, code in ((self.source, 0), ("<html></html>", 1)):
                with self.subTest(code=code):
                    candidate.write_text(content, encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, str(VERIFIER), str(candidate)],
                        cwd=ROOT,
                        capture_output=True,
                        check=False,
                        env={**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"},
                    )
                    output = (result.stdout + result.stderr).decode(
                        "cp1252", errors="replace"
                    )
                    self.assertEqual(result.returncode, code, output)
                    self.assertNotIn("Traceback", output)
                    self.assertIn("\\u56fe.html", output)

    def test_self_closing_annotation_child_does_not_capture_later_text(self):
        parser = self.module._Parser()
        parser.feed(
            '<svg><g data-problem-annotations><line/></g>'
            "<text>outside annotation</text></svg>"
        )
        self.assertNotIn("outside annotation", parser.page.annotations_text)

    def test_rejects_missing_normalized_statement(self):
        source = self.source.replace(" data-problem-statement", "", 1)
        self.assert_error(source, "normalized problem statement")

    def test_rejects_duplicate_question_ids(self):
        source = self.source.replace(
            'data-problem-question="SP2"', 'data-problem-question="SP1"', 1
        )
        self.assert_error(source, "duplicate question ID SP1")

    def test_rejects_unresolved_dependency_endpoint(self):
        source = self.source.replace(
            'data-problem-to="SP2"', 'data-problem-to="SP99"', 1
        )
        self.assert_error(source, "unknown dependency endpoint SP99")

    def test_rejects_connector_that_does_not_join_its_declared_question(self):
        source = swap_dependency_targets(self.source, "SP2", "SP4")
        self.assert_error(source, "arrowhead does not join SP4")

    def test_rejects_connector_drawn_in_the_opposite_direction(self):
        source = self.source.replace(
            'x1="640" y1="406" x2="640" y2="510"',
            'x1="640" y1="510" x2="640" y2="406"',
            1,
        )
        self.assert_error(source, "tail does not join SP5")

    def test_rejects_disconnected_connector_subpaths(self):
        source = self.source.replace(
            'd="M570 104 V142 H196 Q188 142 188 150 V190"',
            'd="M570 104 V114 M188 180 V190"',
            1,
        )
        self.assert_error(source, "connector geometry cannot be parsed")

    def test_rejects_connector_with_no_painted_arrowhead(self):
        source = self.source.replace(
            'marker-end="url(#arrow)"',
            'marker-end="none"',
            1,
        )
        self.assert_error(source, "needs exactly one arrowhead")

    def test_rejects_connector_marker_that_does_not_exist(self):
        source = self.source.replace(
            'marker-end="url(#arrow)"',
            'marker-end="url(#missing)"',
            1,
        )
        self.assert_error(source, "missing marker #missing")

    def test_rejects_connector_marker_without_visible_paint(self):
        source = self.source.replace(
            '<polygon points="0 0, 8 3, 0 6" fill="#4f5d75"/>',
            '<polygon points="0 0, 8 3, 0 6" fill="none" stroke="none"/>',
            1,
        )
        self.assert_error(source, "marker #arrow does not paint")

    def test_rejects_stylesheet_marker_override(self):
        source = self.source.replace(
            "</style>",
            "[data-problem-from]{marker-end:none}</style>",
            1,
        )
        self.assert_error(source, "marker styles must use element attributes")

    def test_accepts_inline_styled_arrowhead(self):
        source = self.source.replace(
            'marker-end="url(#arrow)"',
            'style="marker-end:url(#arrow)"',
            1,
        )
        self.assertEqual(self.module.verify(source), [])

    def test_rejects_dependency_cycle(self):
        source = self.source.replace(
            "</svg>",
            '<path data-problem-from="SP5" data-problem-to="SP1" d="M0 0"/>'
            "</svg>",
            1,
        )
        self.assert_error(source, "dependency cycle")

    def test_rejects_missing_convergence(self):
        source = remove_dependency(self.source, "SP2", "SP5")
        source = remove_dependency(source, "SP3", "SP5")
        self.assert_error(source, "two incoming dependencies")

    def test_rejects_missing_focal_integration(self):
        source = self.source.replace(' data-problem-focal="true"', "", 1)
        self.assert_error(source, "exactly one focal integration")

    def test_rejects_two_focal_integrations(self):
        source = self.source.replace(
            '<g data-problem-question="SP5"',
            '<g data-problem-focal="true" data-problem-question="SP5"',
            1,
        )
        self.assert_error(source, "exactly one focal integration")

    def test_rejects_outgoing_dependency_from_integration(self):
        source = self.source.replace(
            "</svg>",
            '<path data-problem-from="SP6" data-problem-to="SP1" d="M0 0"/>'
            "</svg>",
            1,
        )
        self.assert_error(source, "integration question SP6 has outgoing dependencies")

    def test_rejects_empty_known_or_unknown_annotation(self):
        source = re.sub(
            r'data-problem-known="[^"]*"',
            'data-problem-known=""',
            self.source,
            count=1,
        )
        self.assert_error(source, "known information")

    def test_rejects_missing_visible_annotation_strip(self):
        source = self.source.replace(" data-problem-annotations", "", 1)
        self.assert_error(source, "visible known/unknown annotations")

    def test_rejects_solution_node(self):
        source = self.source.replace(
            'data-problem-kind="question"',
            'data-problem-kind="solution"',
            1,
        )
        self.assert_error(source, "unsupported question kind solution")


    def test_rejects_hidden_annotations(self):
        for attribute in ('hidden', 'style="display:none"', 'opacity="0"'):
            with self.subTest(attribute=attribute):
                self.assert_error(self.source.replace('data-problem-annotations', attribute + ' data-problem-annotations', 1), 'visible known/unknown')

    def test_rejects_nonrendering_statement(self):
        source = self.source.replace(' data-problem-statement', '', 1)
        source = source.replace('</svg>', '<desc data-problem-statement>Invisible statement</desc></svg>', 1)
        self.assert_error(source, 'normalized problem statement')

    def test_rejects_hidden_statement_ancestor(self):
        source = self.source.replace('<main class="frame">', '<main class="frame" style="visibility:hidden">', 1)
        self.assert_error(source, 'normalized problem statement')

    def test_rejects_stylesheet_hidden_annotations(self):
        for rule in ('[data-problem-annotations]{display:none}', 'svg g[data-problem-annotations]{opacity:0}', '[data-problem-annotations] text{visibility:hidden}', 'svg{opacity:0}', r'[data-problem-annotations]{d\69splay:none}'):
            with self.subTest(rule=rule):
                self.assert_error(self.source.replace('</style>', rule + '</style>', 1), 'visible known/unknown')

    def test_page_only_hidden_chrome_does_not_hide_diagram(self):
        source = self.source.replace('</style>', '.eyebrow{display:none}</style>', 1)
        self.assertEqual(self.module.verify(source), [])

    def test_rejects_isolated_integration(self):
        self.assert_error(remove_dependency(self.source, 'SP5', 'SP6'), 'reach integration')

    def test_rejects_investigation_not_feeding_integration(self):
        self.assert_error(remove_dependency(self.source, 'SP4', 'SP5'), 'reach integration')

    def test_rejects_missing_visible_known_and_unknown_entries(self):
        source = re.sub(r'<g data-problem-annotations>.*?</g>', '<g data-problem-annotations><text>Hello</text></g>', self.source, count=1, flags=re.DOTALL)
        self.assert_error(source, 'visible known/unknown')

    def test_rejects_hidden_known_entry(self):
        source = self.source.replace('data-problem-information="known"', 'data-problem-information="known" style="display:none"', 1)
        self.assert_error(source, 'visible known/unknown')

    def test_rejects_more_than_four_dependency_ranks(self):
        source = re.sub(r'<(?:path|line)\b[^>]*data-problem-from="[^>]*?/>', '', self.source, flags=re.DOTALL)
        edges = [('SP1','SP2'),('SP2','SP3'),('SP3','SP4'),('SP4','SP5'),('SP5','SP6'),('SP1','SP5')]
        source = source.replace('</svg>', ''.join(f'<line data-problem-from="{a}" data-problem-to="{b}" x1="0" y1="0" x2="1" y2="1"/>' for a,b in edges) + '</svg>', 1)
        self.assert_error(source, 'four dependency ranks')

    def test_rejects_multiple_normalized_problems(self):
        self.assert_error(self.source.replace('</main>', '<p data-problem-statement>Another normalized problem</p></main>', 1), 'exactly one normalized')

    def test_rejects_hidden_question_and_edge(self):
        for marker in ('data-problem-question="SP2"', 'data-problem-from="SP2"'):
            with self.subTest(marker=marker):
                self.assert_error(self.source.replace(marker, 'style="display:none" ' + marker, 1), 'hidden declaration')

    def test_rejects_hidden_question_box(self):
        target = (
            '<rect x="98" y="190" width="180" height="56" rx="6" '
            'fill="#ffffff" stroke="#2d3142" stroke-width="1"/>'
        )
        replacements = (
            (
                '<rect style="display:none" x="98" y="190" width="180" '
                'height="56" rx="6" fill="#ffffff" stroke="#2d3142" '
                'stroke-width="1"/>'
            ),
            '<rect x="98" y="190" width="180" height="56" rx="6" fill="none"/>',
        )
        for replacement in replacements:
            with self.subTest(replacement=replacement):
                source = self.source.replace(target, replacement, 1)
                self.assertNotEqual(source, self.source)
                self.assert_error(source, "node box is not visible")

    def test_rejects_inline_position_override_on_question_box(self):
        source = self.source.replace(
            '<rect x="98" y="190" width="180" height="56"',
            '<rect style="x:0px" x="98" y="190" width="180" height="56"',
            1,
        )
        self.assert_error(source, "node box geometry styles must use element attributes")

    def test_rejects_inline_path_override_on_connector(self):
        source = self.source.replace(
            'd="M570 104 V142 H196 Q188 142 188 150 V190"',
            'style="d:path(\'M0 0 L1 1\')" d="M570 104 V142 H196 Q188 142 188 150 V190"',
            1,
        )
        self.assert_error(source, "connector geometry styles must use element attributes")

    def test_rejects_stylesheet_geometry_overrides(self):
        cases = (
            (
                '[data-problem-question="SP2"] rect{x:0px}',
                "node box geometry styles must use element attributes",
            ),
            (
                '[data-problem-from="SP1"]{d:path(\'M0 0 L1 1\')}',
                "connector geometry styles must use element attributes",
            ),
        )
        for rule, expected in cases:
            with self.subTest(rule=rule):
                source = self.source.replace("</style>", rule + "</style>", 1)
                self.assert_error(source, expected)


    def test_rejects_transparent_known_text(self):
        for attribute in ('style="fill:none"', 'style="fill:transparent"', 'opacity=".0"', 'opacity="0e0"', 'fill="rgba(0,0,0,0)"'):
            with self.subTest(attribute=attribute):
                source = self.source.replace('data-problem-information="known"', attribute + ' data-problem-information="known"', 1)
                self.assert_error(source, 'visible known/unknown')

    def test_rejects_stylesheet_transparent_known_text(self):
        source = self.source.replace('</style>', '[data-problem-information="known"]{fill:none}</style>', 1)
        self.assert_error(source, 'visible known/unknown')

    def test_rejects_empty_dependency_carriers(self):
        source = re.sub(r'<(?:path|line)\b([^>]*data-problem-from="[^>]*?)/>', r'<g\1></g>', self.source, flags=re.DOTALL)
        self.assert_error(source, 'drawable connector')

    def test_rejects_invisible_dependency_stroke(self):
        for attribute in ('stroke="none"', 'stroke="transparent"'):
            with self.subTest(attribute=attribute):
                source = re.sub(r'(<(?:path|line)\b[^>]*data-problem-from="[^>]*?)stroke="[^"]*"', lambda match: match[1] + attribute, self.source, flags=re.DOTALL)
                self.assert_error(source, 'drawable connector')

    def test_rejects_zero_length_dependency(self):
        source = self.source.replace('y1="104" x2="640" y2="190"', 'y1="104" x2="640" y2="104"', 1)
        self.assert_error(source, 'drawable connector')

    def test_unfilled_stroked_paths_remain_visible(self):
        source = self.source.replace('</style>', 'path{fill:none}</style>', 1)
        self.assertEqual(self.module.verify(source), [])


    def test_rejects_zero_width_dependency_stroke(self):
        source = re.sub(r'(<(?:path|line)\b[^>]*data-problem-from="[^>]*?)stroke-width="[^"]*"', r'\1stroke-width="0"', self.source, flags=re.DOTALL)
        self.assert_error(source, 'drawable connector')


    def test_rejects_stylesheet_zero_width_dependency(self):
        source = self.source.replace('</style>', '[data-problem-from]{stroke-width:0;marker-end:none}</style>', 1)
        self.assert_error(source, 'drawable connector')


if __name__ == "__main__":
    unittest.main()
