# ADR 0021 — Optional connection exploration controller

**Status:** accepted
**Date:** 2026-12-05

## Context

ADR 0001 keeps output static and allows exactly one reviewed controller, the motion controller in `assets/template-motion.html`. A diagram needing bespoke interaction is out of scope.

Readers of a large architecture or data-flow document ask a different question from the one motion answers: which services talk to this one, and over what? A static frame shows every connection at once. Tracing one service's incoming and outgoing links, then following a neighbor, means scanning the whole graph by eye. Per-diagram scripts would solve that and bring back the security and review burden ADR 0001 removed.

## Decision

A requested interactive architecture or data-flow document may carry one second reviewed controller: the `<script data-diagram-explore>` block in `assets/template-explore.html`.

- **Byte-pinned like motion.** The body must match the template controller exactly. `lint-skin.py`, `verify-motion.py` and the packaged `scripts/self_check.py` enforce the match the same way they enforce it for `data-diagram-controls`. Any behavior change is a change to `template-explore.html`, reviewed once.
- **Document data, not code.** The author supplies node keys (`data-node`), typed endpoints on each connector group (`data-from`, `data-to`, `data-kind`), a labeled filter per kind, and visible service descriptions (`data-detail`). The controller only reads those relationships for local navigation and filtering.
- **One controller per document.** A document carries either the motion controller or the exploration controller, never both. Mixing them would introduce competing visibility and selection states.
- **Complete without the script.** The full graph and every description stay readable in the initial, script-free and printed document, consistent with ADR 0019's rule against hidden-by-default disclosure. Exploration emphasizes; it never conceals.
- **Static remains the default.** Exploration is used only when the reader asks for an interactive document.

This amends ADR 0001's one-controller rule only for this case.

## Consequences

- `lint-skin.py`, `verify-motion.py` and `self_check.py` accept exactly two canonical controller attributes, each pinned to its template, and reject a document that carries both.
- The verifiers check the exploration data: one root, one graph, unique node keys, endpoints that match nodes, a filter for every kind, one readable description per node and one status region.
- ADR 0010's boundary still holds for block registry diagrams: they stay static, and filter-by-ID is not part of this controller.
- No `plugin.json` version changes.
