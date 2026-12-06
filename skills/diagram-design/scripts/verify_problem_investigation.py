#!/usr/bin/env python3
"""Verify the declared topology of a problem-investigation decomposition."""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = SKILL_ROOT / "assets/example-problem-investigation.html"
QUESTION_ID = re.compile(r"SP[1-9][0-9]*")


@dataclass
class ProblemNode:
    """One declared investigation question."""

    identifier: str
    kind: str
    known: str
    unknown: str
    focal: bool
    line: int


@dataclass
class Dependency:
    """One declared findings dependency."""

    source: str
    target: str
    line: int


@dataclass
class ParsedPage:
    """Problem-investigation attributes found in one HTML page."""

    statement_seen: bool = False
    statement_text: str = ""
    annotations_seen: bool = False
    annotations_text: str = ""
    nodes: list[ProblemNode] = field(default_factory=list)
    dependencies: list[Dependency] = field(default_factory=list)
    _statement_depth: int = 0
    _annotations_depth: int = 0


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.page = ParsedPage()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = {name.casefold(): value or "" for name, value in attrs}
        if self.page._statement_depth:
            self.page._statement_depth += 1
        if self.page._annotations_depth:
            self.page._annotations_depth += 1
        if "data-problem-statement" in data:
            self.page.statement_seen = True
            self.page._statement_depth = 1
        if "data-problem-annotations" in data:
            self.page.annotations_seen = True
            self.page._annotations_depth = 1
        if "data-problem-question" in data:
            self.page.nodes.append(
                ProblemNode(
                    identifier=data.get("data-problem-question", ""),
                    kind=data.get("data-problem-kind", ""),
                    known=data.get("data-problem-known", ""),
                    unknown=data.get("data-problem-unknown", ""),
                    focal=data.get("data-problem-focal", "").casefold() == "true",
                    line=self.getpos()[0],
                )
            )
        if "data-problem-from" in data or "data-problem-to" in data:
            self.page.dependencies.append(
                Dependency(
                    source=data.get("data-problem-from", ""),
                    target=data.get("data-problem-to", ""),
                    line=self.getpos()[0],
                )
            )

    def handle_startendtag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        statement_depth = self.page._statement_depth
        annotations_depth = self.page._annotations_depth
        self.handle_starttag(tag, attrs)
        self.page._statement_depth = statement_depth
        self.page._annotations_depth = annotations_depth

    def handle_endtag(self, tag: str) -> None:
        if self.page._statement_depth:
            self.page._statement_depth -= 1
        if self.page._annotations_depth:
            self.page._annotations_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.page._statement_depth and data.strip():
            self.page.statement_text += " " + data.strip()
        if self.page._annotations_depth and data.strip():
            self.page.annotations_text += " " + data.strip()


def _has_cycle(nodes: set[str], dependencies: list[Dependency]) -> bool:
    graph: dict[str, set[str]] = defaultdict(set)
    for dependency in dependencies:
        graph[dependency.source].add(dependency.target)

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node: str) -> bool:
        if node in visiting:
            return True
        if node in visited:
            return False
        visiting.add(node)
        for target in graph.get(node, set()):
            if visit(target):
                return True
        visiting.remove(node)
        visited.add(node)
        return False

    return any(visit(node) for node in nodes)


def verify(source: str, *, source_name: str = "example") -> list[str]:
    """Return every violated problem-investigation topology rule."""
    errors: list[str] = []
    if not source.strip():
        return [f"{source_name}: empty HTML source"]

    parser = _Parser()
    parser.feed(source)
    parser.close()
    page = parser.page

    if not page.statement_seen or not page.statement_text.strip():
        errors.append(
            f"{source_name}: missing normalized problem statement "
            "(data-problem-statement with visible text)"
        )
    if not page.annotations_seen or not page.annotations_text.strip():
        errors.append(
            f"{source_name}: missing visible known/unknown annotations "
            "(data-problem-annotations with visible text)"
        )

    identifiers = [node.identifier for node in page.nodes]
    duplicates = sorted(
        identifier
        for identifier, count in Counter(identifiers).items()
        if identifier and count > 1
    )
    for identifier in duplicates:
        errors.append(f"{source_name}: duplicate question ID {identifier}")

    for node in page.nodes:
        if not QUESTION_ID.fullmatch(node.identifier):
            errors.append(
                f"{source_name}: invalid question ID {node.identifier!r} on line {node.line}"
            )
        if node.kind not in {"question", "integration"}:
            errors.append(
                f"{source_name}: unsupported question kind {node.kind or 'missing'} "
                f"for {node.identifier or 'unknown'} on line {node.line}"
            )
        if not node.known.strip():
            errors.append(
                f"{source_name}: {node.identifier or 'unknown'} is missing known information"
            )
        if not node.unknown.strip():
            errors.append(
                f"{source_name}: {node.identifier or 'unknown'} is missing unknown information"
            )

    questions = [node for node in page.nodes if node.kind == "question"]
    integrations = [node for node in page.nodes if node.kind == "integration"]
    if not 3 <= len(questions) <= 6:
        errors.append(
            f"{source_name}: expected 3-6 investigation questions; found {len(questions)}"
        )
    if len(integrations) != 1:
        errors.append(
            f"{source_name}: expected exactly one integration question; found "
            f"{len(integrations)}"
        )

    focal = [node for node in page.nodes if node.focal]
    if len(focal) != 1 or len(integrations) != 1 or focal[0] is not integrations[0]:
        errors.append(
            f"{source_name}: expected exactly one focal integration question; "
            f"found {len(focal)} focal nodes"
        )

    if not 1 <= len(page.dependencies) <= 9:
        errors.append(
            f"{source_name}: expected 1-9 unique dependencies; found "
            f"{len(page.dependencies)}"
        )
    dependency_keys = [
        (dependency.source, dependency.target) for dependency in page.dependencies
    ]
    duplicate_dependencies = sorted(
        pair for pair, count in Counter(dependency_keys).items() if count > 1
    )
    for source_id, target_id in duplicate_dependencies:
        errors.append(
            f"{source_name}: duplicate dependency {source_id} -> {target_id}"
        )

    node_ids = {node.identifier for node in page.nodes if node.identifier}
    valid_dependencies: list[Dependency] = []
    for dependency in page.dependencies:
        if not dependency.source or dependency.source not in node_ids:
            errors.append(
                f"{source_name}: unknown dependency endpoint "
                f"{dependency.source or 'missing'} on line {dependency.line}"
            )
        if not dependency.target or dependency.target not in node_ids:
            errors.append(
                f"{source_name}: unknown dependency endpoint "
                f"{dependency.target or 'missing'} on line {dependency.line}"
            )
        if dependency.source in node_ids and dependency.target in node_ids:
            valid_dependencies.append(dependency)

    incoming = Counter(dependency.target for dependency in valid_dependencies)
    if not any(count >= 2 for count in incoming.values()):
        errors.append(
            f"{source_name}: no question consumes findings from two incoming dependencies"
        )

    if _has_cycle(node_ids, valid_dependencies):
        errors.append(f"{source_name}: dependency cycle found")

    for integration in integrations:
        outgoing = [
            dependency
            for dependency in valid_dependencies
            if dependency.source == integration.identifier
        ]
        if outgoing:
            errors.append(
                f"{source_name}: integration question {integration.identifier} "
                "has outgoing dependencies"
            )

    return errors


def _paths(args: argparse.Namespace) -> list[Path]:
    paths = [Path(value) for value in args.files]
    if args.all:
        paths.append(EXAMPLE)
    return paths


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(
        description="Verify problem-investigation decomposition topology."
    )
    parser.add_argument("files", nargs="*", help="HTML files to verify")
    parser.add_argument("--all", action="store_true", help="verify the shipped example")
    args = parser.parse_args(argv)
    paths = _paths(args)
    if not paths:
        parser.error("provide at least one HTML file or --all")

    failed = False
    for path in paths:
        source = path.read_text(encoding="utf-8")
        errors = verify(source, source_name=str(path))
        if errors:
            failed = True
            for error in errors:
                print(f"ERROR: {error}", file=sys.stderr)
        else:
            print(f"OK {path}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
