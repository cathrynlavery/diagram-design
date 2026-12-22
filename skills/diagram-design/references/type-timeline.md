# Timeline

**Best for:** release history, project milestones, incident timelines, roadmaps, changelog visualizations. For sites along a linear asset to scale, use [Route strip](semantic-patterns.md#11-route-strip).

## Layout conventions
- Horizontal hairline baseline across the middle (`stroke-width=1`).
- Tick marks at time boundaries (quarters, months, sprints) with date labels below in the `arrow-label` role.
- Events: small filled circles (`r=4`) on the baseline. Labels alternate above and below to prevent collision, connected to the circle with a 1px hairline drop.
- Major milestones: `accent` circle (`r=6`) + bold `node-name`-role label.
- Time scale must be honest: if intervals are non-equal, space the circles non-equally. Don't fake linear spacing for aesthetics. Break the axis visibly if a region is too dense.

## Metric axes for time or distance

- **Units** — Declare `data-unit` once on the axis or root. Print it once at the axis end and use bare numbers on ticks.
- **Span length** — When the interval matters, draw a solid 16px band of width `Δvalue × scale` in place of a hairline.
- **Rounding contract** — Calculate proportional positions from a common origin, then snap to the 4px grid. Keep the distance between any two snapped points within one grid step of the scaled interval. Declare `data-grid-tolerance="4"`.
- **How to break the axis** — Remove the omitted interval before scaling. Overlay an 8px paper-coloured gap with two diagonal slashes across both band and axis. Print the omitted amount as a single coral (`accent`) number. On a route, declare `data-axis-break`, `data-from-m`, `data-to-m` and `data-cx`. Keep every event clear of the omitted range and the slashes.
- **Complexity budget** — Follow the Timeline row in the [layout budget](layout-budget.md#complexity-budget-per-diagram). Include a legend for more than two marker kinds. Above budget, split the overview strip from per-segment detail.

## Anti-patterns
- Equal-spacing events that aren't equally spaced in time.
- Missing axis labels ("what unit is this?").
- Crowded labels without vertical offset — illegible.

## Examples
- `assets/example-timeline.html` — minimal light
- `assets/example-timeline-dark.html` — minimal dark
- `assets/example-timeline-full.html` — full editorial
- `assets/example-timeline-route-strip.html` — Route strip, light
- `assets/example-timeline-route-strip-dark.html` — Route strip, dark
- `assets/example-timeline-route-strip-full.html` — Route strip, full editorial
