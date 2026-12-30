# ADR 0021 — Optional connection exploration controller

**Status:** accepted
**Date:** 2026-12-05

## Context

ADR 0001 keeps output static and allows exactly one reviewed controller, the motion controller in `assets/template-motion.html`. A diagram needing bespoke interaction is out of scope.

Readers of a large architecture or data-flow document ask a different question from the one motion answers: which services talk to this one, and over what? A static frame shows every connection at once. Tracing one service's incoming and outgoing links, then following a neighbor, means scanning the whole graph by eye. Per-diagram scripts would solve that and bring back the security and review burden ADR 0001 removed.

## Decision

A requested interactive architecture or data-flow document may carry one second reviewed controller: the `<script data-diagram-explore>` block in `assets/template-explore.html`.

- **Byte-pinned like motion.** The body must match the template controller exactly after line-ending normalization. `lint-skin.py` compares its SHA-256 with the template controller and the packaged `scripts/self_check.py` compares the strings. `verify-motion.py` does not compare the body itself: for a document with an exploration root or controller it returns the packaged `self_check.py` result. Any behavior change is a change to `template-explore.html`, reviewed once.
- **Document data, not code.** The author supplies node keys (`data-node`), typed endpoints on each connector group (`data-from`, `data-to`, `data-kind`), a labeled filter per kind, and visible service descriptions (`data-detail`). The controller only reads those relationships for local navigation and filtering.
- **One controller per document.** A document carries either the motion controller or the exploration controller, never both. Mixing them would introduce competing visibility and selection states.
- **Complete without the script.** The full graph and every description stay readable in the initial, script-free and printed document, consistent with ADR 0019's rule against hidden-by-default disclosure. Exploration emphasizes; it never conceals.
- **Static remains the default.** Exploration is used only when the reader asks for an interactive document.

This amends ADR 0001's one-controller rule only for this case.

## Consequences

- `lint-skin.py` and `self_check.py` accept exactly two canonical controller attributes, each pinned to its template, and reject a document that carries both. `verify-motion.py` reaches the same result through `self_check.py`.
- As in ADR 0001, the pin compares against the template in the same commit. A change that weakens the template controller and its copies together still passes the identity check, so reviewer attention on `template-explore.html` diffs is the real gate.
- The verifiers check the exploration data: one root, one graph, unique node keys, endpoints that match nodes, a filter for every kind, one readable description per node and one status region.
- ADR 0010's boundary still holds for block registry diagrams: they stay static, and filter-by-ID is not part of this controller.
- No `plugin.json` version changes.
