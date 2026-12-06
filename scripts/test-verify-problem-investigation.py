#!/usr/bin/env python3
"""Regression tests for the problem-investigation topology verifier."""

from __future__ import annotations

import importlib.util
import re
import sys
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


if __name__ == "__main__":
    unittest.main()
