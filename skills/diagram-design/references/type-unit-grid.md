# Unit Grid

**Best for:** one bounded whole expressed as equal, discrete units: completion, capacity, survey responses, inventory, or a checklist. Use the canonical waffle form when the reader needs to see an exact count out of 100.

Not for: category-by-category comparison (use a **bar chart**), a part-of-whole with unequal pieces (use a **treemap**), continuous change (use a **line chart**), or a matrix where row and column positions carry meaning (use the **punch card** variant below).

## Input contract

```yaml
title: "Release readiness"
total: 100
filled: 64
unit_label: "release check"
focal_index: 63
source_note: "Illustrative checklist"
```

Validation rules:

1. Version 1 is a 10 by 10 grid with exactly 100 cells.
2. `total` is exactly `100`; `filled` is an integer from `0` through `100`.
3. Every cell represents one unit. Do not use fractional cells, scaled cells, or merged cells.
4. At most one completed cell is focal. Accent is editorial emphasis, never a larger unit.
5. Cells fill in reading order, left to right and top to bottom. A different order needs an explicit future variant.
6. Rows and columns carry no category meaning in the canonical waffle form.

## Layout conventions

- Use a 10 by 10 grid of equal 20px cells with a 4px gutter. The shipped examples begin at `(382, 86)`, making the grid 236px square inside a `1000 × 390` viewBox.
- Every chart root carries `data-unit-grid="true"`, `data-unit-total="100"`, `data-unit-filled`, `data-unit-rows="10"`, and `data-unit-columns="10"`.
- Every cell is a `<rect>` with `data-unit-cell="filled"` or `data-unit-cell="empty"` and a unique `data-unit-index` from 0 through 99. `scripts/verify-unit-grid.py` checks count, geometry, indices, the declared filled value, and printed labels.
- Use one ink fill for completed cells, a quieter paper-relative fill for remaining cells, and no more than one accent completed cell. The count, not color, carries the value. Set each cell's literal fill on the `<rect>` (or a parent `<g>`): completed cells must match the page's `:root` `--ink` or `--accent`, and remaining cells share one other fill well away from both. Cells sit directly in the chart `<svg>` or in plain `<g>`/`<a>` groups with no `style`, `transform` or conditional attributes; cell strokes stay at or under 2px and corner radii at or under a quarter of the cell. The verifier rejects opacity, visibility, display, filter, mask, clip-path, paint-order and mix-blend-mode on cells or their ancestors, paint, stroke or hiding rules in `<style>` (after decoding escapes), `@import`, any linked stylesheet but Google Fonts, SMIL animation, and any element drawn after the first cell whose box touches the grid or cannot be computed from plain numeric attributes. It does not see HTML wrappers around the SVG or scripts.
- Mark the percentage text with `data-unit-percent="true"` and the count text with `data-unit-count="true"`. They must read `64%` and `64 complete · 36 remaining` for `filled: 64`; both are checked against `data-unit-filled`. Each label is plain visible `<text>` inside the chart SVG (no child elements, no hiding or `style` attributes), painted `--ink` or `--muted`, at least 8px, and inside the viewBox.
- Do not apply transforms to cells or their SVG/group ancestors, or move geometry through CSS. Bake movement into the coordinates so the verifier checks the rendered positions.
- Put the exact count in text near the grid and state the unit in the source line. The grid must remain understandable in grayscale.
- Keep the legend block below the grid. Label the focal cell as editorial emphasis, so it cannot be mistaken for a special unit.

## Honest-data rule

A unit grid claims that one mark equals one unit. Never round a 63.4% result to 64 filled cells without saying that the display is rounded. Never use a partial fill, larger focal cell, gradient, or area-sized mark to recover precision. If the denominator is not naturally bounded to 100, choose a number of whole cells that makes the unit honest or choose a different chart.

## Complexity budget

- Exactly 100 cells in a 10 by 10 grid.
- One count and one optional focal completed cell.
- One legend and one source note.
- Static output only.
- No categorical row or column axes in version 1.

## Anti-patterns

- Partial, merged, oversized, or differently shaped cells.
- Rainbow status fills or multiple accent cells.
- Using the grid for a denominator other than 100 without an explicit future variant.
- Treating rows and columns as categories in the canonical 10 × 10 waffle form. Use the **punch card** variant below when row and column positions carry category meaning.
- Gradients, heatmap ramps, 3-D treatments, or shadows.
- Filling in a non-reading order without explaining that order.

## Examples

- `assets/example-unit-grid.html` - minimal light.
- `assets/example-unit-grid-dark.html` - minimal dark with the same dataset and geometry.
- `assets/example-unit-grid-full.html` - full editorial with unchanged grid geometry.

## Punch card variant

**Best for:** frequency or magnitude across two discrete categorical axes (e.g., Day of week × UTC window, Service × Incident tier) where whitespace between marks preserves categorical boundaries and circle area encodes count or intensity.

### Input contract

```yaml
title: "Production deployments by day and UTC window"
rows: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
columns: ["00–03", "03–06", "06–09", "09–12", "12–15", "15–18", "18–21", "21–24"]
max_value: 24
focal_cell: [3, 5]   # Thu · 15–18 (24 deploys)
unit_label: "deployment"
source_note: "Illustrative weekly release cadence"
```

Validation rules:

1. Rows (2–10) and columns (2–16) are discrete ordered categories.
2. Every intersection `(row, col)` has a finite non-negative value; `max_value` is positive and at least the largest cell value.
3. **Area-proportional sizing:** every non-zero cell uses `r = K * sqrt(value)` for one shared `K` across the matrix and size legend (`r_max <= min(dx, dy) * 0.42` so adjacent circles never touch).
4. Zero-value cells render as quiet `1.5px` dots (`data-unit-cell="empty"`), with fill and any outline well away from `--ink` and `--accent`.
5. At most one filled cell is focal (`--accent`); all other filled cells wear `--ink`.

### Layout conventions

- Root `<svg>` carries `data-unit-grid="true"`, `data-unit-variant="punch-card"`, `data-unit-rows`, `data-unit-columns`, and `data-unit-max`.
- Each cell is a `<circle>` with `data-unit-cell="filled"` (when `value > 0`) or `"empty"` (when `value == 0`), `data-unit-row`, `data-unit-col`, `data-unit-value`, and uniform grid `(cx, cy)` pitch.
- Row headers carry `data-unit-row-label="<i>"` aligned to row `cy`; column headers carry `data-unit-col-label="<j>"` aligned to column `cx`.
- Include a 3-circle size legend outside the grid bounding box drawn with the same `K`, its circles and labels side by side without overlapping, each circle carrying `data-unit-legend-value`. Print each value to the right of its circle in a `<text>` with a matching `data-unit-legend-label`.
- All presentation, no-transform, no-inline-style, and no-overlapping-annotation rules from the canonical form apply equally to punch cards.

### Examples (punch card)

- `assets/example-punch-card.html` - minimal light.
- `assets/example-punch-card-dark.html` - minimal dark with the same dataset and geometry.
- `assets/example-punch-card-full.html` - full editorial with unchanged grid geometry.
