## 4. Universal Anti-patterns

These mark "AI slop" schematics of any type:

| Anti-pattern | Why it fails |
|---|---|
| Dark mode + cyan/purple glow | Looks "technical" without design decisions |
| JetBrains Mono as blanket "dev" font | Mono is for *technical* content — ports, commands, URLs. Names go in Geist sans. |
| Identical boxes for every node | Erases hierarchy |
| Legend floating inside the diagram area | Collides with nodes |
| Arrow labels with no masking rect | Bleeds through the line |
| Vertical `writing-mode` text on arrows | Unreadable |
| 3 equal-width summary cards as default | Generic grid — vary widths |
| Shadow on any element | Shadows are out. Borders are in. |
| `rounded-2xl` on boxes | Max radius 6–10px or none |
| Coral on every "important" node | Coral is 1–2 editorial accents, not a signaling system |
| Hidden-by-default disclosure (hover or `:target` panels) | The default, no-interaction frame must carry every fact; PNG export, print, and embeds capture only that frame (nested `<title>` excepted — see [animation.md](animation.md)) |
| Reproducing Mermaid's renderer layout | Imports automatic spacing and routing instead of making an editorial layout |
| Any breach of the six §6 connector rules | Automatic fail: diagonal slants, labels touching their stroke, masks clipped by a later node, overlapping paths, shared attach points, transit behind a non-endpoint box |

Type-specific anti-patterns live in each type reference linked in the guide.

---

## 6. Core SVG Primitives

Universal building blocks. Type-specialized primitives (lifeline, activation bar, region) live in the relevant type reference linked in the guide. Optional primitives:

- Editorial callouts → [primitive-annotation.md](primitive-annotation.md)
- Hand-drawn variant → [primitive-sketchy.md](primitive-sketchy.md)
- Icon set (laptop, server, DB, K8s, Docker, AWS, …) → [primitive-icons.md](primitive-icons.md). Browse the gallery at [`assets/icons.html`](../assets/icons.html).
- Terminal / CLI-window variant → [primitive-terminal.md](primitive-terminal.md)
- Optional explanatory motion → [animation.md](animation.md)

Exact markup (background, dotted paper, markers, node box, arrow label, legend) and the long form of each connector rule: [`references/primitives-core.md`](primitives-core.md). The static templates (`template.html`, `template-dark.html`, `template-full.html`) already define the background and the `arrow`, `arrow-accent`, and `arrow-link` markers; `template-motion.html` defines only its own prefixed marker, so add the others from primitives-core.md when a motion diagram needs them.

- **Arrows:** `muted` by default, `accent` for the headline path, `link` for HTTP/API and external calls, dashed `5,4` for optional, passive, return, or async. Draw arrows before boxes so lines sit behind nodes.
- **Node box:** an opaque paper mask rect, then the styled box at `rx=6`, a rectangular type tag at `rx=2` (not a pill), the name in Geist 600, and a Geist Mono sublabel.

The six mandatory connector rules are in `SKILL.md` §6; their long form is in [primitives-core.md § Mandatory connector rules](primitives-core.md#mandatory-connector-rules).

---

## 7. Layout & Spacing

Structural geometry sits on a 4px grid: node origins, widths, heights, gaps, and padding divide by 4. Type sizes follow the role ramp in [output-spec.md](output-spec.md), not the grid. Allowed values, the off-grid exceptions, and page layout: [`references/layout-budget.md`](layout-budget.md).

The universal complexity limits are in `SKILL.md` §7; per-type rows are in [layout-budget.md § Complexity budget](layout-budget.md#complexity-budget-per-diagram).

---

## 8. Summary Card Pattern

Don't use 3 identical generic cards. Vary the treatment: column widths such as `1.1fr 1fr 0.9fr`, a white background with a 1px hairline border and 6px radius, no `box-shadow`. Markup and the card-dot variants: [layout-budget.md § Summary Card Pattern](layout-budget.md#summary-card-pattern).

---

## 9. Pre-Output Checklist (Taste Gate)

Run before producing any diagram.

**Type fit:**

- [ ] If behavior matters, did I choose one semantic pattern before the visual type and load `semantic-patterns.md`?
- [ ] Right visual type for the layout? (§3 visual-type guide)
- [ ] Stated type, pattern, size preset, and planned cuts before drawing — confirmed, or assumptions noted? (§3)
- [ ] Would a table / paragraph do the same job? (If yes — don't draw.)
- [ ] Loaded the matching type reference linked in the visual-type guide?
- [ ] If this is an import — format, size, detail level, and audience set? `viewBox` and type ramp match the size preset? (§11, [output-spec.md §6](output-spec.md))
- [ ] If this is an import — fidelity ledger ready to report? (§11)

**Remove test:**

- [ ] Can I remove any node? (Would a reader still understand?)
- [ ] Can I merge any two nodes? (Do they always travel together?)
- [ ] Can I remove any arrow? (Is the relationship obvious from layout?)
- [ ] Can I remove any label? (Does color or shape already signal it?)

**Signal:**

- [ ] Coral used on ≤2 elements? If more, which actually deserve focal status?
- [ ] Legend covers every type used — and nothing extra?
- [ ] Within the type's complexity budget (§7)?

**Technical:**

- [ ] From the installed skill directory, did `python3 scripts/self_check.py <file>` pass? It covers the accessible-SVG contract (`role="img"`, `aria-labelledby`, `<title>` first, filled and prefixed `<title>` / `<desc>` IDs), single-file safety, document completeness, content inside the viewBox, and motion basics.
- [ ] All six §6 connector rules hold, and no box overlaps another? From the installed skill directory, run `python3 scripts/verify_geometry.py <file>` and fix each finding as it says, then check the rest on the render-and-look PNG (§10).
- [ ] Arrows drawn before boxes, every arrow label on an opaque `fill="{paper}"` rect, legend as a horizontal bottom strip with ~60px of extra `viewBox`, no vertical `writing-mode` text?
- [ ] **`min-width` equals the viewBox width, and the SVG sits in a local `overflow-x: auto` wrapper? (Otherwise a phone scrolls the whole page — or an `overflow: hidden` ancestor clips the diagram with no scrollbar at all. See [output-spec.md](output-spec.md).)**
- [ ] Node origins, dimensions, gaps, padding on the 4px grid; type sizes on the role ramp?
- [ ] If animated, does the complete static/no-JS frame work, does reduced motion hide/disable playback, and is the controller copied verbatim from `assets/template-motion.html`? From a repository checkout, also run `python3 <repo-root>/scripts/verify-motion.py path/to/generated.html` plus the skin linter; from an installed skill, manually check print and static-query states on top of the self-check.

**Typography:**

- [ ] Geist sans names, Geist Mono technical labels, serif title and [italic callouts](primitive-annotation.md) unless matching an all-sans brand on request? No JetBrains Mono?
- [ ] Brand match uses exact public families/weights, verified via `getComputedStyle`; fallbacks disclosed?

---
