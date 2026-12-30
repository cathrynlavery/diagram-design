# ADR 0022: Unattended runs take an explicit default through the style gate

**Status:** Accepted  
**Date:** 2026-12-08

## Context

The first-time setup gate in `SKILL.md` §0 pauses to ask the user when the style guide still holds the shipped default tokens, and forbids shipping default-skinned diagrams silently. Issue #262 showed the gap: in an unattended run (an autonomous session, a batch pipeline, a scheduled agent) nobody can answer, so the run either stalls or proceeds silently, which §0 forbids. Agents improvised around the skill text. The question was split out of PR #240 because it changes §0 policy.

## Decision

When no user can answer during the run, the gate takes option **(e) Default** without asking, and the run states beside the deliverable that it uses the shipped default skin and can be restyled on request. The default is explicit, never silent.

- Marker resolution (ADR 0006) still runs first; a resolved marker bypasses the gate as before.
- The run writes no `.diagram-design` marker and does not edit `style-guide.md`, because both need explicit consent and an unattended run cannot get it.
- Marker failures in `references/profiles.md` are out of scope. The run never substitutes the default skin for a named profile; it reports the failure instead.
- Interactive behavior is unchanged: when a user can answer, the gate asks. A hurried or long run is not unattended.

`SKILL.md` carries one short paragraph that routes to the "Unattended runs" section of `references/onboarding.md`, keeping the router within its byte cap (ADR 0004).

## Consequences

- `scripts/verify-docs-sync.py` (`check_unattended_style_gate`) fails if §0 loses the branch or its route, or if the onboarding section loses any of its rules; `scripts/test-verify-docs-sync.py` covers each loss adversarially.
- No `plugin.json` version changes (ADR 0009).
