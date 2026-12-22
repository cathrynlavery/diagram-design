# Swimlane

**Best for:** cross-functional processes, RACI-style flows, vendor handoffs, multi-team shipping workflows.

**Not this type:** what the customer sees vs what stays hidden, on one shared stage grid → **Service blueprint** (`type-service-blueprint.md`). A blueprint has no arrows; stage order is the sequence. What happens to each document at every step (created, delayed, inspected, filed), not only who owns the step → **Procedure chart** (`type-procedure-chart.md`).

## Layout conventions
- Horizontal lanes (or vertical columns) — one per actor/team. Label each lane in the left margin (or top) with an `eyebrow`-role label.
- Lane dividers: 1px hairlines.
- Process steps are rectangles placed inside the lane of the actor performing them; arrows show flow.
- Handoffs (arrows crossing lane boundaries) are the most important edges — consider coral on the handoff that introduces the most coupling or latency.
- Don't force equal step count per lane; a lane with one step is fine.

## Long lanes: repeating lane watermark (presenting)
A lane label that scrolls out of view leaves the audience guessing who owns a step. When a lane is longer than about one screen, repeat the lane name inside the lane as a grayed-out background label. This is a house rule for this install: apply it to every swimlane whose lanes run longer than 500 viewBox units along their long axis.

- **Spacing:** repeat every **400 viewBox units** along the lane's long axis. At the default 1200 px frame that is about 480 px, so at least one label is always on screen. The first repeat sits one interval below the lane header. Skip a repeat if fewer than 200 units remain before the lane ends.
- **Axis:** vertical lanes (columns) repeat downward. Horizontal lanes repeat to the right, every 600 units, starting after the label margin.
- **Style:** the lane name in the same eyebrow type as the header (mono, uppercase, letter-spacing `0.18em`) at 16px, filled `muted` at about 0.30 opacity (light skin and dark skin alike). Faint enough to stay in the background, large enough to read from across a room.
- **Position:** inside the lane, left-aligned 12 units from the lane edge, so it never sits on a step's centerline.
- **Layering:** draw after the lane dividers and before arrows and steps, so steps and arrows always sit on top. Never let a watermark overlap a step, an arrow or an arrow label. If one would, slide it along the lane by up to 100 units to the nearest free spot. If no spot is free, skip that repeat.
- **Accessibility:** the watermark is decoration. Wrap them in `<g aria-hidden="true">`. The real lane header keeps full contrast and stays the one label that screen readers read.
- **Short diagrams:** if no lane is longer than 500 units, add nothing.

## Anti-patterns
- Lanes without labels.
- A step drawn across two lanes (pick one owner).
- Arrows that snake back and forth — reorder steps so the flow is mostly straight.
- Watermarks at full contrast, or placed over steps or arrows. They are background, not content.
- Repeating a label on a short lane, where it only adds noise.

## Examples
- `assets/example-swimlane.html` — minimal light
- `assets/example-swimlane-long.html` — long vertical lanes with repeating lane watermarks
- `assets/example-swimlane-dark.html` — minimal dark
- `assets/example-swimlane-full.html` — full editorial
