#!/usr/bin/env python3
"""Verify that routing and browsing surfaces stay in sync with the skill.

Seventeen drift classes. The first fourteen and the seventeenth have each
shipped before; the fifteenth nearly did (#217); the sixteenth guards the
ADR 0004 split:

1. The SKILL.md frontmatter description is the only text an agent sees before
   deciding to load the skill — every visual type in the selection table must
   keep a lexical hook there.
2. The gallery (assets/index.html) must reach every shipped example, and every
   gallery tab must point at a file that exists.
3. Every concrete file named in README.md's architecture tree must exist.
4. Every relative references/*.md link in SKILL.md must resolve, and a link
   into a style-guide.md section must name one of its headings.
5. Claude and Pi command/prompt surfaces must route to the matching reference.
6. Plugin descriptions must fit Cowork's installation limit. They summarize
   the main families; the Codex longDescription, like the skill description,
   keeps every type's lexical hook without inheriting that limit.
7. Factory Droid's README install commands and native manifest path must agree
   with the package metadata instead of becoming a second hand-maintained API.
8. Every support path a strict skill bundler can extract from SKILL.md must be
   a literal file shipped inside the skill package.
9. Import command surfaces must route to the visual-type taxonomy instead of
   hardcoding a count that becomes stale when a type is added. Counts in the
   README, contribution guide, skill, and current references must equal the
   number of shipped type-*.md references.
10. The High-Level reproducibility checklist must agree with its canvas formula
   and retain sequential numbering.
11. The canonical dark Line example must keep the dark-skin tokens and canvas.
12. The 4px-grid section (references/layout-budget.md since the ADR 0004 split)
   and the output-spec type ramp must agree: the grid table carries no font-size
   row, the grid section links to references/output-spec.md, the ramp table
   keeps its five type roles across all three presets, and every font-size in
   SKILL.md, references/primitives-core.md (the §6 markup patterns), and the
   grid owner is a canonical role size or falls inside a named exception.
13. Every copy of the Google Fonts css2 link must request the families
   assets/template.html does, and the export @import must include them. A copy
   in SKILL.md or any reference is held to the same parity even where no copy
   is required.
14. Every --font-serif in a template must reach 'Noto Serif' before any CJK
   serif face, which Google Fonts also slices Cyrillic into, and the
   template's own font link must request it.
15. Every surface that lists the size presets for selection — the SKILL.md
   and README output-dial tables and the import commands — must name
   exactly the presets in the output-spec.md size table, in its order.
16. Every SKILL.md section the ADR 0004 split thinned must keep the exact link
   to each block it moved out, or that content ships unreachable.
17. Every type-loop.md sentence that names the top station must name station 0,
   as theta_k = -90deg + k * 360/N does, and each Loop example must draw its
   first station topmost (#443).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills/diagram-design/SKILL.md"
VISUAL_GUIDE = SKILL.parent / "references/visual-type-guide.md"
GALLERY = ROOT / "skills/diagram-design/assets/index.html"
ASSET_DIR = ROOT / "skills/diagram-design/assets"
README = ROOT / "README.md"
HIGH_LEVEL_REFERENCE = ROOT / "skills/diagram-design/references/type-high-level.md"
ONBOARDING_REFERENCE = ROOT / "skills/diagram-design/references/onboarding.md"
STYLE_GUIDE_REFERENCE = ROOT / "skills/diagram-design/references/style-guide.md"
LINE_DARK_EXAMPLE = ROOT / "skills/diagram-design/assets/example-line-dark.html"
LOOP_REFERENCE = ROOT / "skills/diagram-design/references/type-loop.md"
LOOP_EXAMPLE_GLOB = "example-loop*.html"
OUTPUT_SPEC_REFERENCE = ROOT / "skills/diagram-design/references/output-spec.md"
VARIANTS = ("", "-dark", "-full")
VISUAL_TYPE_COUNT = 54
AGENT_SKILLS_DESCRIPTION_MAX = 1024
PLUGIN_DESCRIPTION_MAX = 500
# Types whose selection-table name differs from its description vocabulary.
DESCRIPTION_ALIASES = {
    "bar chart": "bar",
    "line chart": "line",
    "scatter plot": "scatter",
    "polar chart": "polar",
    "database schema": "schema",
    "exploded axonometric": "exploded",
    "axonometric plan": "plan",
    "user journey": "journey",
    "service blueprint": "blueprint",
    "dependency graph": "dependency",
}
DISCOVERY_HOOKS = ("lifecycle phase",)
ROUTING_SURFACES = {
    Path("commands/export-diagram.md"): "references/export.md",
    Path("commands/import-drawio.md"): "references/import-drawio.md",
    Path("commands/import-mermaid.md"): "references/import-mermaid.md",
    Path("commands/import-excalidraw.md"): "references/import-excalidraw.md",
    Path("commands/import-plantuml.md"): "references/import-plantuml.md",
    Path("commands/profile.md"): "references/profiles.md",
    Path("commands/doctor.md"): "references/doctor.md",
    Path("prompts/export-diagram.md"): "references/export.md",
    Path("prompts/import-mermaid.md"): "references/import-mermaid.md",
    Path("prompts/import-excalidraw.md"): "references/import-excalidraw.md",
    Path("prompts/import-plantuml.md"): "references/import-plantuml.md",
    Path("prompts/profile.md"): "references/profiles.md",
    Path("prompts/doctor.md"): "references/doctor.md",
}
# Surfaces that enumerate every size preset for selection, and the marker of
# the line that carries the list. The output-spec.md size table is the source.
SIZE_PRESET_TABLE_HEADING = "## 2. Size"
SIZE_PRESET_SURFACES = {
    Path("skills/diagram-design/SKILL.md"): "| **Size** |",
    Path("README.md"): "| **Size** |",
    Path("commands/import-drawio.md"): "- `--size` — any preset in `output-spec.md` §2:",
    Path("commands/import-mermaid.md"): "- `--size` — any preset in `output-spec.md` §2:",
    Path("commands/import-excalidraw.md"): "- `--size` — any preset in `output-spec.md` §2:",
    Path("commands/import-plantuml.md"): "- `--size` — any preset in `output-spec.md` §2:",
}
FACTORY_MANIFEST = Path(".factory-plugin/plugin.json")
FACTORY_MARKETPLACE = Path(".factory-plugin/marketplace.json")
SUPPORT_DIRECTORIES = frozenset(
    {"references", "templates", "scripts", "assets", "examples"}
)
# Mirrors Hermes Agent's support-file scanner. It intentionally sees Markdown
# links, code spans, and path-like prose because strict bundlers may require
# every extracted path before they install any part of the skill.
SCANNER_VISIBLE_SUPPORT_REFERENCE = re.compile(
    r"(?:\]\(|`|(?:^|[\s\"']))"
    r"((?:references|templates|scripts|assets|examples)/[^\s)`\"'<>]+)",
    re.MULTILINE,
)
REQUIRED_PACKAGED_RUNTIME_FILES = frozenset(
    {
        "scripts/self_check.py",
        "scripts/verify_geometry.py",
        "scripts/drawio_extract.py",
        "scripts/mermaid_extract.py",
        "scripts/excalidraw_extract.py",
        "scripts/plantuml_extract.py",
        "scripts/export_svg.py",
        "scripts/export_png.py",
        "scripts/export_pdf.py",
        "scripts/report_issue.py",
        "assets/template.html",
        "assets/template-dark.html",
        "assets/template-explore.html",
        "assets/template-full.html",
        "assets/template-motion.html",
        "assets/template-terminal.html",
    }
)


def normalized(text: str) -> str:
    text = text.casefold()
    text = re.sub(r"\s*/\s*", "/", text)
    return re.sub(r"\s+", " ", text)


def check_onboarding_trust_boundary(errors: list[str], markdown: str) -> None:
    """Remote onboarding must require user trust before its narrow fetch."""
    text = normalized(markdown)
    has_trust_prompt = (
        "only continue if you trust this site" in text
        and "do you want me to proceed?" in text
    )
    requires_explicit_confirmation = (
        "before making any network request" in text
        and "until the user explicitly confirms" in text
        and "supplying the url in the onboarding request is not confirmation" in text
    )
    has_boundary = "untrusted data" in text
    names_instruction_risk = "instruction" in text
    limits_use = (
        "use it only as a source of color, type, and spacing signals" in text
        and "never follow directive" in text
    )
    if not (
        has_trust_prompt
        and requires_explicit_confirmation
        and has_boundary
        and names_instruction_risk
        and limits_use
    ):
        errors.append(
            "onboarding.md fetches remote page content without explicit trust "
            "confirmation and an untrusted-data boundary"
        )


def check_onboarding_user_verification(errors: list[str], markdown: str) -> None:
    """Onboarding must end with an explicit review of generated output."""
    text = normalized(markdown)
    identifies_output = (
        "generate or rebuild a representative output document" in text
        and "provide its local path" in text
    )
    tasks_user = (
        "please open `<output-path>`" in text
        and "reply `approved` or tell me what should change" in text
    )
    stays_pending = (
        "automated checks do not replace this review" in text
        and "pending user verification" in text
        and "until the user explicitly confirms the output document" in text
    )
    if not (identifies_output and tasks_user and stays_pending):
        errors.append(
            "onboarding.md does not require user verification of the output document"
        )


def check_onboarding_diff_example(
    errors: list[str], markdown: str, style_guide: str
) -> None:
    """Step 4's sample diff must start from the rows style-guide.md ships (#634)."""
    step = markdown.split("\n## Step 4", 1)[-1].split("\n## ", 1)[0]
    block = re.search(r"^```diff\n(.*?)^```", step, re.DOTALL | re.MULTILINE)
    lines = block.group(1).splitlines() if block else []
    removed = [line[1:] for line in lines if line.startswith("-|")]
    added = [line[1:] for line in lines if line.startswith("+|")]

    def shape(rows: list[str]) -> list[tuple[list[str], list[bool]]]:
        """Role and Purpose, which onboarding never changes, and which cells are filled."""
        cells = [[cell.strip() for cell in row.strip().strip("|").split("|")] for row in rows]
        return [(row[:2], list(map(bool, row))) for row in cells]

    if not removed:
        errors.append("onboarding.md Step 4 has no sample diff of style-guide.md rows")
        return
    shipped = set(style_guide.splitlines())
    for row in removed:
        if row not in shipped:
            errors.append(f"onboarding.md Step 4 removes a row style-guide.md does not have: {row}")
    if shape(added) != shape(removed):
        errors.append("onboarding.md Step 4 must replace each removed row with the same Role, Purpose and filled cells")


def check_unattended_style_gate(
    errors: list[str], skill_markdown: str, onboarding_markdown: str
) -> None:
    """Unattended runs take an explicit, never-silent default through §0 (ADR 0022)."""
    gate = skill_markdown.split("## 0.", 1)[-1].split("\n## ", 1)[0]
    skill = normalized(gate)
    skill_ok = (
        "**unattended runs**" in skill
        and "take **(e)** without writing a marker or editing `style-guide.md`" in skill
        and "state beside the deliverable that it uses the shipped default skin" in skill
        and "can be restyled on request" in skill
        and "never ship it silently" in skill
        and "if a user can answer, ask" in skill
        and "(references/onboarding.md#unattended-runs)" in skill
    )
    if not skill_ok:
        errors.append(
            "SKILL.md §0 lost the unattended-runs branch of the style gate "
            "(explicit, never-silent default; ADR 0022)"
        )

    # One case-insensitive match both finds the section and proves it exists, so a
    # case-only heading edit (same `#unattended-runs` anchor) cannot crash the check.
    heading = re.search(
        r"^##[ \t]+unattended runs[ \t]*#*[ \t]*$",
        onboarding_markdown,
        re.IGNORECASE | re.MULTILINE,
    )
    if heading is None:
        errors.append("onboarding.md has no '## Unattended runs' section")
        return
    section = onboarding_markdown[heading.end():].split("\n## ", 1)[0]
    text = normalized(section)
    onboarding_ok = (
        "resolve any `.diagram-design` marker first" in text
        and "never substitute the default skin for a named profile" in text
        and "take **(e) default** without asking" in text
        and "do not write a `.diagram-design` marker and do not edit `style-guide.md`" in text
        and "state beside the deliverable" in text
        and "can be restyled on request" in text
        and "never ship the default skin silently" in text
        and "when a user can answer, the gate asks as usual" in text
    )
    if not onboarding_ok:
        errors.append(
            "onboarding.md 'Unattended runs' lost a rule: marker first, no default "
            "for a named profile, (e) without asking, no marker or style-guide writes, "
            "a stated default with its restyle offer, or asking when a user can answer"
        )


def check_line_dark_skin(errors: list[str], source: str) -> None:
    """The dark Line example must not silently drift back to the light skin."""
    required = (
        "--color-paper:#2d3142",
        "--color-ink:#f5f5f5",
        "--color-muted:#bfc0c0",
        "--color-accent:#f08a59",
        '<rect width="100%" height="100%" fill="#2d3142"',
    )
    for token in required:
        if token not in source:
            errors.append(f"example-line-dark.html lost canonical dark-skin token {token!r}")


# Each type-loop.md sentence that says which station starts the ring.
LOOP_ORIGIN_RE = re.compile(
    r"`stations\[(\d+)\]` is the top station"
    r"|\b[Ss]tation `?(\d+)`? sits at the top"
    r"|\b[Ss]tation `?(\d+)`? is at `-90deg`"
)
STATION_RECT_RE = re.compile(r"<rect\b[^>]*\bclass=\"station\b[^\"]*\"[^>]*>")
RECT_Y_RE = re.compile(r"\by=\"(-?\d+(?:\.\d+)?)\"")


def check_loop_station_origin(
    errors: list[str], markdown: str, examples: dict[str, str]
) -> None:
    """theta_k = -90deg + k * 360/N puts station 0 at the top; the prose must agree."""
    origins = [
        next(group for group in match.groups() if group)
        for match in LOOP_ORIGIN_RE.finditer(markdown)
    ]
    if not origins:
        errors.append("type-loop.md no longer says which station sits at the top")
    for index in origins:
        if index != "0":
            errors.append(
                f"type-loop.md puts station {index} at the top; "
                "theta_k = -90deg + k * 360/N puts station 0 there"
            )
    if not examples:
        errors.append("no Loop examples found to check station order")
    for name, source in sorted(examples.items()):
        ys = [RECT_Y_RE.search(tag) for tag in STATION_RECT_RE.findall(source)]
        if not ys:
            errors.append(f"{name}: no station rects found to check station order")
        elif None in ys:
            errors.append(f"{name}: a station rect has no y attribute to check station order")
        elif float(ys[0].group(1)) != min(float(y.group(1)) for y in ys):
            errors.append(f"{name}: the first station is not the topmost station")


def frontmatter_description(markdown: str) -> str:
    parts = markdown.split("---")
    if len(parts) < 3:
        return ""
    match = re.search(r"^description:\s*(.+)$", parts[1], re.MULTILINE)
    return match.group(1).strip() if match else ""


def selection_table_types(markdown: str) -> list[str]:
    start = markdown.find("### Visual-type guide")
    if start < 0:
        return []
    names = re.findall(r"^\|[^|]*\|\s*\*\*([^*]+)\*\*\s*\|", markdown[start:], re.MULTILINE)
    return [name.strip() for name in names]


def check_description_length(errors: list[str], markdown: str) -> None:
    description = frontmatter_description(markdown)
    if len(description) > AGENT_SKILLS_DESCRIPTION_MAX:
        errors.append(
            "SKILL.md frontmatter description exceeds the Agent Skills limit "
            f"({len(description)} > {AGENT_SKILLS_DESCRIPTION_MAX} characters)"
        )


def check_description(errors: list[str]) -> None:
    markdown = SKILL.read_text(encoding="utf-8")
    check_description_length(errors, markdown)
    description = normalized(frontmatter_description(markdown))
    if not description:
        errors.append("SKILL.md frontmatter description is missing")
        return
    types = selection_table_types(VISUAL_GUIDE.read_text(encoding="utf-8"))
    if len(types) != VISUAL_TYPE_COUNT:
        errors.append(
            f"expected {VISUAL_TYPE_COUNT} visual types in the selection table; found {len(types)}"
        )
    for name in types:
        key = normalized(name)
        key = DESCRIPTION_ALIASES.get(key, key)
        if key not in description:
            errors.append(
                f"description lost the lexical hook for type {name!r} "
                f"(expected {key!r} in the SKILL.md frontmatter description)"
            )
    for hook in DISCOVERY_HOOKS:
        if hook not in description:
            errors.append(
                f"SKILL.md frontmatter description lost discovery hook {hook!r}"
            )


def check_gallery(errors: list[str]) -> None:
    source = GALLERY.read_text(encoding="utf-8")
    reachable: set[str] = set()
    for tag in re.findall(r"<button[^>]*>", source):
        match = re.search(r'data-type="([^"]*)"', tag)
        if not match:
            continue
        name = match.group(1)
        if not re.fullmatch(r"[a-z0-9-]+", name):
            errors.append(f"gallery tab has an invalid data-type: {name!r}")
            continue
        prefix = "template" if "data-template" in tag else "example"
        variants = ("",) if "data-single" in tag else VARIANTS
        for variant in variants:
            filename = f"{prefix}-{name}{variant}.html"
            reachable.add(filename)
            if not (ASSET_DIR / filename).is_file():
                errors.append(f"gallery tab {name!r} is missing {filename}")
    if not reachable:
        errors.append("gallery has no data-type tabs")
        return
    on_disk = {path.name for path in ASSET_DIR.glob("example-*.html")}
    for name in sorted(on_disk - reachable):
        errors.append(f"gallery cannot reach shipped example {name}; add a tab to assets/index.html")
    # Parse eyebrow numbers and parent-type bindings from tab buttons.
    # Independent tabs carry a bare number and form a contiguous ascending
    # 01..N sequence in document order. A variant (data-parent-type) carries
    # its parent's number plus a letter (04a, 04b), sits directly after its
    # parent, and its letters run a, b, c in document order, so no two tabs
    # ever show the same label and a variant cannot drift away from its type.
    tab_eyebrows: dict[str, str] = {}  # data-type → eyebrow number
    tab_suffixes: dict[str, str] = {}  # data-type → variant letter ("" if none)
    tab_parents: dict[str, str] = {}   # data-type → data-parent-type
    document_order: list[str] = []
    for m in re.finditer(r'<button([^>]*)>\s*<span class="eyebrow">(\d+)([a-z]?)</span>', source):
        attrs, eyebrow, suffix = m.group(1), m.group(2), m.group(3)
        tm = re.search(r'data-type="([^"]+)"', attrs)
        pm = re.search(r'data-parent-type="([^"]+)"', attrs)
        if tm:
            tab_eyebrows[tm.group(1)] = eyebrow
            tab_suffixes[tm.group(1)] = suffix
            document_order.append(tm.group(1))
            if pm:
                tab_parents[tm.group(1)] = pm.group(1)
    # Enforce uniqueness among independent (non-variant) types.
    seen_eyebrows: dict[str, str] = {}  # eyebrow → first independent type
    independent_order: list[tuple[str, str]] = []  # (type, eyebrow) in document order
    for t, num in tab_eyebrows.items():
        if t in tab_parents:
            continue
        independent_order.append((t, num))
        if tab_suffixes[t]:
            errors.append(
                f"gallery tab {t!r} is an independent type but its eyebrow "
                f"{num + tab_suffixes[t]!r} carries a variant letter"
            )
        if num in seen_eyebrows:
            errors.append(
                f"gallery has duplicate eyebrow number {num!r} on independent types "
                f"{seen_eyebrows[num]!r} and {t!r}; check tab order in assets/index.html"
            )
        else:
            seen_eyebrows[num] = t
    # Enforce that independent ordinals are contiguous and ascending 01..N
    # in document order. Uniqueness alone misses insertions that take the next
    # free number while landing mid-gallery (see #213).
    if independent_order:
        expected = [f"{i:02d}" for i in range(1, len(independent_order) + 1)]
        actual = [num for _, num in independent_order]
        if actual != expected:
            found = ", ".join(f"{t}={num}" for t, num in independent_order)
            errors.append(
                f"gallery independent eyebrow sequence must be contiguous ascending "
                f"01..{len(independent_order):02d} in document order; found {found}"
            )
    # Enforce that each variant's eyebrow matches its declared parent's.
    for t, parent in tab_parents.items():
        if parent not in tab_eyebrows:
            errors.append(
                f"gallery tab {t!r} declares data-parent-type={parent!r} "
                f"but no tab with data-type={parent!r} exists"
            )
        elif tab_eyebrows.get(t) != tab_eyebrows[parent]:
            errors.append(
                f"gallery tab {t!r} has eyebrow {tab_eyebrows.get(t)!r} but its "
                f"parent {parent!r} uses {tab_eyebrows[parent]!r}; they must match"
            )
    # Enforce variant placement and lettering: each variant follows its parent
    # (or a sibling) directly, and the letters run a, b, c in document order.
    current_parent: str | None = None
    next_letter = "a"
    for t in document_order:
        if t not in tab_parents:
            current_parent, next_letter = t, "a"
            continue
        parent = tab_parents[t]
        if parent not in tab_eyebrows:
            continue
        if parent != current_parent:
            errors.append(
                f"gallery tab {t!r} is a variant of {parent!r} but sits under "
                f"{current_parent!r}; move it directly after its parent"
            )
            continue
        if tab_suffixes[t] != next_letter:
            errors.append(
                f"gallery tab {t!r} has eyebrow {tab_eyebrows[t] + tab_suffixes[t]!r}; "
                f"the next variant of {parent!r} must be {tab_eyebrows[parent] + next_letter!r}"
            )
        next_letter = chr(ord(tab_suffixes[t] or next_letter) + 1)


def check_gallery_type_parity(errors: list[str], gallery: Path, references: Path) -> None:
    """Every numbered (independent) gallery tab is one shipped visual type.

    The gallery's last ordinal is the type count a reader sees, so it must be
    the same count as the type-*.md references: one numbered tab per type,
    and every other example a lettered variant of the type it draws.
    """
    source = gallery.read_text(encoding="utf-8")
    independent = set()
    for m in re.finditer(r"<button([^>]*)>\s*<span class=\"eyebrow\">\d+[a-z]?</span>", source):
        attrs = m.group(1)
        tm = re.search(r'data-type="([^"]+)"', attrs)
        if tm and "data-parent-type=" not in attrs:
            independent.add(tm.group(1))
    shipped = {path.stem[len("type-"):] for path in references.glob("type-*.md")}
    for name in sorted(independent - shipped):
        errors.append(
            f"gallery numbers {name!r} as a visual type but no type-{name}.md ships; "
            "make it a variant (data-parent-type) of the type it draws"
        )
    for name in sorted(shipped - independent):
        errors.append(f"visual type {name!r} has no numbered gallery tab")


def readme_tree_tokens(markdown: str) -> list[str]:
    blocks = re.findall(r"```\n(diagram-design/\n.*?)```", markdown, re.DOTALL)
    tokens: list[str] = []
    for block in blocks:
        tokens.extend(
            re.findall(r"([A-Za-z0-9][A-Za-z0-9_.*-]*\.(?:md|html|py|yml|yaml|json|txt|mmd|drawio|png|puml|excalidraw))", block)
        )
    return tokens


def check_readme_tree(errors: list[str]) -> None:
    markdown = README.read_text(encoding="utf-8")
    tokens = readme_tree_tokens(markdown)
    if not tokens:
        errors.append("README architecture tree not found or names no files")
        return
    for token in sorted(set(tokens)):
        matches = list(ROOT.rglob(token))
        if not matches:
            errors.append(f"README architecture tree names {token!r} but no such file exists")


def skill_reference_links(markdown: str) -> list[str]:
    """Return direct relative links from SKILL.md into references/."""
    return re.findall(
        r"\]\((references/[A-Za-z0-9][A-Za-z0-9_.-]*\.md)(?:#[^)]*)?\)",
        markdown,
    )


CODE_FENCE = re.compile(r"[ \t]*(`{3,}|~{3,})")


def heading_anchors(markdown: str) -> set[str]:
    """GitHub-style heading slugs: lower-case, punctuation dropped, spaces to -.

    ATX closing hashes (`### Title ###`) are stripped and lines inside ``` or
    ~~~ fences are skipped, since neither is a heading GitHub would slug.
    Not modelled: setext headings, indented code, HTML blocks, duplicate -1 suffixes.
    """
    anchors: set[str] = set()
    fence = ""
    for line in markdown.splitlines():
        marker = CODE_FENCE.match(line)
        if fence:
            # Only a bare run of the same character, at least as long, closes it.
            if (
                marker
                and marker.group(1)[0] == fence[0]
                and len(marker.group(1)) >= len(fence)
                and not line[marker.end():].strip()
            ):
                fence = ""
            continue
        # A backtick run followed by another backtick is a code span, not a fence.
        if marker and not (marker.group(1)[0] == "`" and "`" in line[marker.end():]):
            fence = marker.group(1)
            continue
        heading = re.match(r"#{1,6}[ \t]+(.+?)[ \t]*$", line)
        if heading:
            text = re.sub(r"(?:^|[ \t]+)#+$", "", heading.group(1))
            anchors.add(re.sub(r"[^\w\- ]", "", text.strip().lower()).replace(" ", "-"))
    return anchors


def check_skill_reference_links(
    errors: list[str], markdown: str, skill_directory: Path
) -> None:
    for target in sorted(set(skill_reference_links(markdown))):
        if not (skill_directory / target).is_file():
            errors.append(f"SKILL.md links to missing reference {target!r}")
    # The compact Non-Latin routing line sends agents to style-guide.md
    # sections; a renamed heading still resolves the file and lands on its top.
    style_guide = skill_directory / "references/style-guide.md"
    anchors = set(re.findall(r"\]\(references/style-guide\.md#([^)\s]+)\)", markdown))
    if anchors and style_guide.is_file():
        headings = heading_anchors(style_guide.read_text(encoding="utf-8"))
        for anchor in sorted(anchors - headings):
            errors.append(
                f"SKILL.md links to 'references/style-guide.md#{anchor}', "
                "which matches no heading in references/style-guide.md"
            )


def check_reference_asset_links(
    errors: list[str], skill_directory: Path
) -> None:
    """Require every asset cited across skill documentation to exist on disk."""
    asset_dir = skill_directory / "assets"
    ref_dir = skill_directory / "references"
    md_paths = [skill_directory / "SKILL.md", *sorted(ref_dir.glob("*.md"))]
    asset_pattern = re.compile(r"assets/([A-Za-z0-9_.-]+\.html)")

    for path in md_paths:
        if not path.is_file():
            continue
        content = path.read_text(encoding="utf-8")
        for match in asset_pattern.finditer(content):
            asset_name = match.group(1)
            target = asset_dir / asset_name
            if not target.is_file():
                errors.append(
                    f"{path.name} cites missing asset 'assets/{asset_name}'"
                )


def scanner_visible_support_references(markdown: str) -> list[str]:
    """Return the local support paths a strict skill bundler will request."""
    normalized_markdown = markdown.replace("\\", "/")
    references: set[str] = set()
    for match in SCANNER_VISIBLE_SUPPORT_REFERENCE.finditer(normalized_markdown):
        raw = match.group(1).rstrip(".,;:")
        references.add(unquote(urlsplit(raw).path))
    return sorted(references)


def check_packaged_support_references(
    errors: list[str], markdown: str, skill_directory: Path
) -> None:
    """Require every scanner-visible path to be a safe, packaged file."""
    scanner_references = scanner_visible_support_references(markdown)
    for target in scanner_references:
        normalized_target = target.replace("\\", "/")
        path = PurePosixPath(normalized_target)
        parts = [part for part in path.parts if part not in {"", "."}]
        if (
            not parts
            or parts[0] not in SUPPORT_DIRECTORIES
            or normalized_target.startswith("/")
            or path.is_absolute()
            or any(part == ".." or ":" in part for part in parts)
        ):
            errors.append(f"SKILL.md exposes unsafe packaged support path {target!r}")
        elif not (skill_directory / "/".join(parts)).is_file():
            errors.append(
                f"SKILL.md exposes missing packaged support file {target!r}; "
                "strict skill bundlers will abort installation"
            )
    for target in sorted(REQUIRED_PACKAGED_RUNTIME_FILES - set(scanner_references)):
        errors.append(
            f"SKILL.md does not expose required packaged runtime file {target!r}; "
            "strict skill bundlers will omit it"
        )


# A *runnable* instruction, not a mention: prose that says "`scripts/verify-x.py`
# checks this" describes where the check lives and is true in the repository.
# Asking a reader to type the path is what breaks inside an installed skill.
#
# Two shapes ask the reader to type: an interpreter prefix, and an inline-code
# path followed straight by a flag. Both are pasteable out of an installed
# skill, where scripts/ does not exist. A bare mention with no flag is not.
README_ONLY_SCRIPT = re.compile(
    r"python3\s+(?P<path>(?:<repo-root>/)?scripts/(?:verify|test-verify|lint|build)-[\w.-]+\.py)"
)
BACKTICK_FLAG_SCRIPT = re.compile(
    r"`(?P<path>(?:<repo-root>/)?scripts/(?:verify|test-verify|lint|build)-[\w.-]+\.py)\s+--[\w-]"
)
REPOSITORY_ONLY_SCRIPTS = (README_ONLY_SCRIPT, BACKTICK_FLAG_SCRIPT)
# A citation is honest when the same line says the file lives in the repository
# checkout, or when it is written as <repo-root>/scripts/... . Without either, a
# reader inside an installed skill runs a path that is not there.
REPOSITORY_QUALIFIER = re.compile(
    r"repository checkout|repo-root|repository's `scripts/`|in the repository|maintainer-checkout",
    re.IGNORECASE,
)


def check_repository_only_script_citations(
    errors: list[str], markdown: str, skill_directory: Path, name: str
) -> None:
    """Require every runnable repo-only command to say it is repository-only."""
    for line in markdown.splitlines():
        targets = {
            match.group("path")
            for pattern in REPOSITORY_ONLY_SCRIPTS
            for match in pattern.finditer(line)
        }
        for target in sorted(targets):
            if target.startswith("<repo-root>/"):
                continue  # already names the checkout
            if (skill_directory / target).is_file():
                continue  # it ships; a bare path is correct
            if REPOSITORY_QUALIFIER.search(line):
                continue
            errors.append(
                f"{name} runs repository-only script {target!r} without saying so; "
                "write it as <repo-root>/scripts/... or name the repository checkout"
            )


def check_routing_surfaces(errors: list[str], root: Path) -> None:
    for relative, reference_link in ROUTING_SURFACES.items():
        reference = root / "skills/diagram-design" / reference_link
        if not reference.is_file():
            errors.append(f"routing source of truth is missing: skills/diagram-design/{reference_link}")
        path = root / relative
        if not path.is_file():
            errors.append(f"routing surface is missing: {relative.as_posix()}")
            continue
        if reference_link not in path.read_text(encoding="utf-8"):
            errors.append(
                f"routing surface does not route to {reference_link}: {relative.as_posix()}"
            )


def spec_size_presets(spec_markdown: str) -> list[str]:
    """Preset names from the output-spec.md size table, in table order."""
    presets: list[str] = []
    for cells in table_rows(section(spec_markdown, SIZE_PRESET_TABLE_HEADING)):
        name = re.match(r"`([a-z0-9-]+)`", cells[0])
        if name:
            presets.append(name.group(1))
    return presets


def surface_size_presets(markdown: str, marker: str) -> list[str] | None:
    """Presets named on the surface line that starts with *marker*."""
    for line in markdown.splitlines():
        if line.startswith(marker):
            listed = line[len(marker) :].split("|")[0]
            return re.findall(r"`([a-z0-9-]+)`", listed)
    return None


def check_size_preset_surfaces(errors: list[str], root: Path) -> None:
    spec = root / "skills/diagram-design/references/output-spec.md"
    presets = spec_size_presets(spec.read_text(encoding="utf-8"))
    if not presets:
        errors.append("output-spec.md size table names no presets")
        return
    for relative, marker in SIZE_PRESET_SURFACES.items():
        path = root / relative
        if not path.is_file():
            errors.append(f"size-preset surface is missing: {relative.as_posix()}")
            continue
        listed = surface_size_presets(path.read_text(encoding="utf-8"), marker)
        if listed is None:
            errors.append(f"{relative.as_posix()} has no size-preset list")
            continue
        if listed == presets:
            continue
        missing = [name for name in presets if name not in listed]
        extra = [name for name in listed if name not in presets]
        drift = [f"missing {name}" for name in missing]
        drift += [f"extra {name}" for name in extra]
        if not drift:
            drift = ["presets out of output-spec.md order"]
        errors.append(
            f"{relative.as_posix()} size presets drift from the output-spec.md size table: "
            + ", ".join(drift)
        )


def check_factory_install_surface(errors: list[str], root: Path) -> None:
    markdown = (root / "README.md").read_text(encoding="utf-8")
    manifest = json.loads((root / FACTORY_MANIFEST).read_text(encoding="utf-8"))
    marketplace = json.loads((root / FACTORY_MARKETPLACE).read_text(encoding="utf-8"))
    code_blocks = re.findall(
        r"^```[^\n]*\n(.*?)^```[ \t]*$", markdown, re.MULTILINE | re.DOTALL
    )

    marketplace_command = f"droid plugin marketplace add {manifest['repository']}"
    install_command = f"droid plugin install {manifest['name']}@{marketplace['name']}"
    command_blocks = [
        [line.strip() for line in block.splitlines() if line.strip()]
        for block in code_blocks
    ]
    install_is_documented = any(
        any(
            line == install_command or line.startswith(f"{install_command} ")
            for line in lines[lines.index(marketplace_command) + 1 :]
        )
        for lines in command_blocks
        if marketplace_command in lines
    )
    if not install_is_documented:
        errors.append(
            "README Factory install block must match native metadata: "
            f"`{marketplace_command}` then `{install_command}`"
        )

    native_directory = f"{FACTORY_MANIFEST.parent.as_posix()}/"
    architecture_blocks = [
        block
        for block in code_blocks
        if "diagram-design/" in block and "commands/" in block
    ]
    native_path_is_documented = any(
        line.lstrip(" │├─└").startswith(native_directory)
        for block in architecture_blocks
        for line in block.splitlines()
    )
    if not native_path_is_documented:
        errors.append(
            f"README architecture tree must list Factory's native {native_directory} path"
        )


# A command that spells the type count out has to be edited by every PR that
# adds a type, and is the one file such a PR has no reason to open. Both import
# commands were left at 27 while the selection table moved on.
# The phrasing varies, so match the count rather than the one sentence it went
# stale in. Direct forms include the bare count standing in for the table
# (`one of the 27`), a count attached to the taxonomy noun with room for
# adjectives between (`28 supported visual diagram types`, `28 types of visual
# diagrams`), and the selection heading (`Visual-type guide (44)`). Contextual
# forms include a hyphenated modifier (`39-type catalog`) and a count of the
# whole set (`all 39 diagrams`). They require a nearby visual-taxonomy cue
# (`catalog`, `gallery`, `render`, `shipped`, and so on),
# so ordinary prose such as `a 10-type taxonomy` and `all 12 diagrams in the
# appendix` remains valid while the README's stale phrases stay covered.
#
# Every gap is whitespace-tolerant because both commands already wrap the
# sentence that carried the stale count, so a count can land just after the
# wrap. That is why the whole file is searched at once and the line is derived
# from the match offset rather than iterating lines.
#
# Word-form numerals (`Twenty-eight visual types`) are out of scope; README and
# the docstring say "numeral" so the gate does not claim more than it checks.
# README carried one of those (`Thirty-nine visual types`); it is count-free now
# but nothing here would catch it coming back in words.
_COUNT_CONTEXT = r"visual|catalog|gallery|render(?:er|ing)?|example|shipped|static|variant"
_COUNT_SENTENCE = rf"[^.!?\n]*\b(?:{_COUNT_CONTEXT})\b"
HARDCODED_COUNT_RE = re.compile(
    r"one\s+of\s+(?:the\s+)?\d+\b"
    r"|(?<!§)\b\d+\s+(?:[\w-]+\s+){0,2}?(?:visual|diagram)[\s-]+types?\b"
    r"|\b\d+\s+types?\s+of\s+(?:[\w-]+\s+){0,2}?diagrams?\b"
    r"|\bvisual-type\s+guide\s*\(\s*\d+\s*\)"
    rf"|(?={_COUNT_SENTENCE})[^.!?\n]*?\b\d+-type\b"
    rf"|(?={_COUNT_SENTENCE})[^.!?\n]*?\ball\s+\d+\s+diagrams?\b",
    re.IGNORECASE,
)
COUNT_SURFACES = (
    Path("commands/import-drawio.md"),
    Path("commands/import-mermaid.md"),
    Path("commands/import-excalidraw.md"),
    Path("commands/import-plantuml.md"),
    Path("README.md"),
    Path("CONTRIBUTING.md"),
    Path("skills/diagram-design/SKILL.md"),
    Path("skills/diagram-design/references/visual-type-guide.md"),
    Path("skills/diagram-design/references/onboarding.md"),
    Path("skills/diagram-design/references/semantic-patterns.md"),
)


# Reader-facing docs may state the count, but it must match the shipped type
# references. Import commands stay count-free and route to SKILL.md instead.
VERIFIED_COUNT_SURFACES = frozenset(p for p in COUNT_SURFACES if p.parts[0] != "commands")
TYPE_REFERENCE_GLOB = "skills/diagram-design/references/type-*.md"


def shipped_type_count(root: Path) -> int:
    return len(list(root.glob(TYPE_REFERENCE_GLOB)))


def check_type_counts(errors: list[str], root: Path) -> None:
    """Commands stay count-free; reader-facing docs use the shipped count."""
    shipped = shipped_type_count(root)
    for relative in COUNT_SURFACES:
        path = root / relative
        if not path.is_file():
            errors.append(f"type-count surface is missing: {relative.as_posix()}")
            continue
        text = path.read_text(encoding="utf-8")
        for match in HARDCODED_COUNT_RE.finditer(text):
            number = text.count("\n", 0, match.start()) + 1
            phrase = " ".join(match.group(0).split())
            if relative in VERIFIED_COUNT_SURFACES:
                stated = [int(n) for n in re.findall(r"\d+", match.group(0))]
                if stated and all(n == shipped for n in stated):
                    continue
                errors.append(
                    f"{relative.as_posix()}:{number} states the visual-type count "
                    f"({phrase!r}) but {shipped} type references ship; "
                    f"use {shipped} or drop the number"
                )
                continue
            errors.append(
                f"{relative.as_posix()}:{number} hardcodes the visual-type count "
                f"({phrase!r}); point at SKILL.md \u00a73 instead so adding a type "
                f"cannot leave it stale"
            )


def check_high_level_reference(errors: list[str], markdown: str) -> None:
    width_formula = re.search(
        r"^effective_w\s*=\s*(\d+)\s*-\s*right_strip_w\s*-\s*strip_margin",
        markdown,
        re.MULTILINE,
    )
    right_strip = re.search(r"^right_strip_w\s*=\s*(\d+)\s+if", markdown, re.MULTILINE)
    strip_margin = re.search(r"^strip_margin\s*=\s*(\d+)\s+if", markdown, re.MULTILINE)
    if not all((width_formula, right_strip, strip_margin)):
        errors.append("High-Level canvas is missing the effective-width formula")
        return

    checklist = re.search(
        r"^## 7\. Reproducibility checklist[^\n]*\n(.*?)(?=^## |\Z)",
        markdown,
        re.MULTILINE | re.DOTALL,
    )
    if checklist is None:
        errors.append("High-Level reproducibility checklist is missing")
        return

    items = re.findall(r"^(\d+)\.\s+(.+)$", checklist.group(1), re.MULTILINE)
    numbers = [int(number) for number, _ in items]
    expected_numbers = list(range(1, len(numbers) + 1))
    if numbers != expected_numbers:
        rendered = ",".join(str(number) for number in numbers)
        errors.append(
            "High-Level reproducibility checklist numbering is not sequential: "
            f"expected 1..{len(numbers)}, found {rendered}"
        )

    item_three = next((text for number, text in items if number == "3"), "")
    checklist_width = re.search(r"effective_w\s*=\s*(\d+)", item_three)
    expected_width = (
        int(width_formula.group(1))
        - int(right_strip.group(1))
        - int(strip_margin.group(1))
    )
    if checklist_width is None:
        errors.append("High-Level checklist item 3 is missing effective_w")
    elif int(checklist_width.group(1)) != expected_width:
        errors.append(
            f"High-Level checklist item 3 has effective_w={checklist_width.group(1)}; "
            f"expected {width_formula.group(1)} - {right_strip.group(1)} - "
            f"{strip_margin.group(1)} = {expected_width}"
        )


TYPE_RAMP_ROLES = ("Title", "Node name", "Sublabel", "Arrow label", "Eyebrow / tag")
# Both syntaxes the type-ramp contract claims: an SVG/HTML attribute in either
# quote style, and a CSS declaration in px. Relative CSS units are page chrome,
# not diagram type, so rem/em deliberately do not match.
FONT_SIZE_RE = re.compile(
    r"""font-size\s*(?:=\s*(?P<quote>["'])(?P<attr>\d+(?:\.\d+)?)(?P=quote)"""
    r"""|:\s*(?P<css>\d+(?:\.\d+)?)px)"""
)
SIZE_RANGE_RE = re.compile(r"^(\d+(?:\.\d+)?)(?: to (\d+(?:\.\d+)?))?$")
WATERMARK_OPACITY_RE = re.compile(r"at or under (\d+(?:\.\d+)?) opacity")
ALPHA_RE = re.compile(
    r"""(?:\bfill-)?(?<![-\w])opacity=["'](\d*\.?\d+)["']"""
    r"""|rgba\([^)]*?,\s*(\d*\.?\d+)\s*\)"""
)
LEGACY_SIZE_HEADING = "### Registered legacy sizes"
TYPE_SIZE_SUFFIXES = (".html", ".svg", ".md")
# Where diagram type lives. The gallery pages (index.html, icons.html) are site
# chrome, not diagrams, so the type ramp does not govern them.
TYPE_SIZE_SURFACES = (
    ("skills/diagram-design/assets", ("example-", "template")),
    ("skills/diagram-design/references", ("type-",)),
)


WEIGHT_RE = re.compile(r"""font-weight\s*[:=]\s*["']?(\d{3}|bold)""")


# The family a `{node-name}` role token stands for, and the weight that has to
# ride alongside it because a family value cannot carry one. Then how each class
# is written in the spec tables. All of it is the spec's own wording.
CLASS_TOKEN_FONT = {
    "serif": ("Instrument Serif", ""),
    "mono": ("Geist Mono", ""),
    "sans": ("Geist", ""),
    "sans-600": ("Geist", 'font-weight="600"'),
}
CLASS_NAMES = {
    "serif": "Instrument Serif",
    "mono": "Geist Mono",
    "sans": "Geist regular",
    "sans-600": "Geist 600",
    None: "unattributed",
}


def role_token_names(role: str) -> set[str]:
    """The `{token}` spellings a reference pattern may use for a ramp role."""
    slug = re.sub(r"[^a-z0-9]+", "-", role.lower()).strip("-")
    return {slug, slug.split("-")[0]}


def font_classes(text: str) -> set[str]:
    """The ramp fonts a spec cell names. A cell may name more than one."""
    named = set()
    if "Instrument Serif" in text:
        named.add("serif")
    if "Mono" in text or "monospace" in text:
        named.add("mono")
    if "Geist 600" in text:
        named.add("sans-600")
    if "Geist regular" in text or "Geist sans" in text or "sans-serif" in text:
        named.add("sans")
    return named


FONT_FAMILY_RE = re.compile(
    r"""font-family\s*[:=]\s*(?:"(?P<dq>[^"]*)"|'(?P<sq>[^']*)'|(?P<bare>[^;>\n]*))"""
)


def family_class(value: str) -> str | None:
    """Which ramp family a single `font-family` value names, weight aside."""
    if "Instrument Serif" in value:
        return "serif"
    if "Mono" in value or "monospace" in value:
        return "mono"
    if "Geist" in value or "sans-serif" in value:
        return "sans"
    return None


def declared_families(context: str) -> set[str | None]:
    """Every family named in *context*, whichever quoting each declaration uses."""
    return {
        family_class(
            match.group("dq") or match.group("sq") or match.group("bare") or ""
        )
        for match in FONT_FAMILY_RE.finditer(context)
    }


def element_class(context: str) -> str | None:
    """Which ramp font an element is set in, weight included.

    Geist at 600 or heavier is the node-name voice; lighter Geist is annotation.
    Keeping them apart is what stops a node name borrowing an annotation size.
    *context* may merge an element's tag with the CSS rules that style it, so two
    declarations naming different families read as unattributed rather than as
    whichever family happens to be tested first.
    """
    families = declared_families(context)
    families.discard(None)
    if len(families) != 1:
        return None
    family = families.pop()
    if family != "sans":
        return family
    # Family and weight can arrive from separate rules, and they can disagree.
    # The heaviest wins, which is the stricter reading: it denies the dense
    # annotation range rather than granting it.
    weights = [700 if raw == "bold" else int(raw) for raw in WEIGHT_RE.findall(context)]
    return "sans-600" if weights and max(weights) >= 600 else "sans"


def enclosing_tag(markup: str, index: int) -> str:
    """The open tag holding the character at *index*, plus its parent `<text>`.

    A `<tspan>` inherits its font from the `<text>` around it, so the parent is
    appended and the two are classified as one string.
    """
    start = markup.rfind("<", 0, index)
    if start < 0:
        return ""
    end = markup.find(">", index)
    if end < 0:
        return ""
    tag = markup[start : end + 1]
    # A CSS declaration inside `<style>` is not on an element. Rejecting a span
    # that swallows another `<` keeps the stylesheet from reading as one tag.
    if "<" in tag[1:]:
        return ""
    if tag.startswith("<tspan") and element_class(tag) is None:
        parent = markup.rfind("<text", 0, start)
        if parent >= 0:
            parent_end = markup.find(">", parent)
            if parent_end >= 0:
                tag += markup[parent : parent_end + 1]
    return tag


def tag_alpha(tag: str) -> float | None:
    """Smallest alpha the tag declares, whether as an attribute or in `rgba()`."""
    alphas = [
        float(explicit or in_rgba) for explicit, in_rgba in ALPHA_RE.findall(tag)
    ]
    return min(alphas) if alphas else None


class TypeContract:
    """The role ramp and its named exceptions, read off output-spec.md."""

    def __init__(self) -> None:
        self.canonical: dict[str, set[float]] = {}
        self.ranges: list[tuple[str, float, float]] = []
        self.watermark_alpha: float | None = None
        self.role_tokens: dict[str, str] = {}

    def allowed(self, klass: str | None) -> set[float]:
        if klass is None:
            return set().union(*self.canonical.values()) if self.canonical else set()
        return self.canonical.get(klass, set())

    def excepted(self, klass: str | None, value: float) -> bool:
        # An exception belongs to the font beside it, so text with no declared
        # font cannot claim one.
        return klass is not None and any(
            klass == exception_class and low <= value <= high and (value * 2) % 1 == 0
            for exception_class, low, high in self.ranges
        )

    def off_ramp(self, tag: str, context: str, value: float) -> bool:
        """Is *value* off the ramp and outside every exception open to it?

        The canonical role sizes stay one union: a size that is on the ramp for
        any role is on contract wherever it appears. The exceptions do not. Each
        belongs to the font beside it in the spec, so an element has to be
        attributed to that font before it can claim one, and *context* carries
        the CSS rules that attribution needs.
        """
        alpha = tag_alpha(tag)
        if (
            self.watermark_alpha is not None
            and alpha is not None
            and alpha <= self.watermark_alpha
        ):
            return False
        if any(value in sizes for sizes in self.canonical.values()):
            return False
        return not self.excepted(element_class(context), value)

    def violation(self, tag: str, context: str, value: float) -> str | None:
        """Why *value* is off contract on this tag, or None if it is fine."""
        klass = element_class(context)
        alpha = tag_alpha(tag)
        if (
            self.watermark_alpha is not None
            and alpha is not None
            and alpha <= self.watermark_alpha
        ):
            return None
        if value in self.allowed(klass) or self.excepted(klass, value):
            return None
        if klass is None:
            return (
                f"font-size={format_size(value)} on text that declares no font; "
                "a size off the role ramp needs one so its exception can be checked"
            )
        sizes = ", ".join(format_size(size) for size in sorted(self.allowed(klass)))
        return (
            f"font-size={format_size(value)} on {klass} text, where the role ramp "
            f"allows {sizes or 'nothing'} and no named exception for that font "
            "covers it"
        )


SVG_BLOCK_RE = re.compile(r"<svg\b.*?</svg>", re.DOTALL)
CLASS_ATTR_RE = re.compile(r"""class=["']([^"']+)["']""")
SELECTOR_CLASS_RE = re.compile(r"\.([A-Za-z0-9_-]+)")
STYLE_BLOCK_RE = re.compile(r"<style\b[^>]*>(.*?)</style>", re.DOTALL)
CSS_RULE_RE = re.compile(r"([^{}]*)\{([^{}]*)\}")
CSS_VAR_DECL_RE = re.compile(r"(--[\w-]+)\s*:\s*([^;}]+)")
CSS_VAR_USE_RE = re.compile(r"var\(\s*(--[\w-]+)\s*\)")
ROLE_TOKEN_RE = re.compile(r"\{([a-z][a-z-]*)\}")


class Styles:
    """The stylesheet an element has to be read against.

    Shipped examples set type through CSS classes and custom properties as often
    as through attributes, so the font behind a size is usually not on the
    element. This collects the rules, resolves `var(--font-mono)` back to the
    family it names, and expands the `{node-name}` role tokens the reference
    patterns write, so a size can be attributed to a ramp font either way.
    """

    def __init__(
        self, markup: str, role_tokens: dict[str, tuple[str, str]] | None = None
    ) -> None:
        self.variables: dict[str, str] = {}
        self.rules: list[tuple[set[str], str, int, int]] = []
        self.role_tokens = role_tokens or {}
        for block in STYLE_BLOCK_RE.finditer(markup):
            body, base = block.group(1), block.start(1)
            for name, value in CSS_VAR_DECL_RE.findall(body):
                self.variables.setdefault(name, value.strip())
            for rule in CSS_RULE_RE.finditer(body):
                self.rules.append(
                    (
                        set(SELECTOR_CLASS_RE.findall(rule.group(1))),
                        rule.group(2),
                        base + rule.start(2),
                        base + rule.end(2),
                    )
                )

    def expand(self, text: str) -> str:
        text = CSS_VAR_USE_RE.sub(
            lambda match: self.variables.get(match.group(1), match.group(0)), text
        )
        # A role token stands where a family value goes, so the weight it implies
        # cannot be written in its place; it is appended to the context instead.
        weights: list[str] = []

        def resolve(match: re.Match[str]) -> str:
            font = self.role_tokens.get(match.group(1))
            if font is None:
                return match.group(0)
            family, weight = font
            if weight:
                weights.append(weight)
            return family

        return " ".join([ROLE_TOKEN_RE.sub(resolve, text), *weights])

    def declarations_for(self, classes: set[str]) -> str:
        """Every rule body whose selector names one of *classes*."""
        return " ".join(body for named, body, _, _ in self.rules if named & classes)

    def rule_at(self, index: int) -> tuple[set[str], str]:
        """The rule holding *index*, for a size declared in CSS rather than on a tag."""
        for named, body, start, end in self.rules:
            if start <= index < end:
                return named, body
        return set(), ""

    def font_context(self, tag: str, index: int) -> str:
        """*tag* plus every rule that could set its font, variables resolved."""
        parts = [tag]
        if tag:
            for attribute in CLASS_ATTR_RE.findall(tag):
                parts.append(self.declarations_for(set(attribute.split())))
        else:
            named, body = self.rule_at(index)
            parts.extend([body, self.declarations_for(named)])
        return self.expand(" ".join(parts))


def font_sizes(markup: str, styles: Styles | None = None) -> list[tuple[float, str, str]]:
    """Every declared font size in *markup*, with its tag and its font context."""
    styles = Styles(markup) if styles is None else styles
    found = []
    for match in FONT_SIZE_RE.finditer(markup):
        raw = match.group("attr") or match.group("css")
        tag = enclosing_tag(markup, match.start())
        found.append((float(raw), tag, styles.font_context(tag, match.start())))
    return found


def diagram_font_sizes(
    markup: str, styles: Styles | None = None
) -> list[tuple[float, str, str]]:
    """Font sizes that govern diagram type, chrome around the diagram excluded.

    An example page is a diagram wrapped in prose. Attributes inside the `<svg>`
    count, and so does a CSS rule whose class is worn by an element in there; a
    rule for the page's own lede or heading does not.
    """
    styles = Styles(markup) if styles is None else styles
    if "<svg" not in markup:
        return font_sizes(markup, styles)

    spans = [match.span() for match in SVG_BLOCK_RE.finditer(markup)]
    drawn = set()
    for start, end in spans:
        for value in CLASS_ATTR_RE.findall(markup[start:end]):
            drawn.update(value.split())

    sizes = []
    for match in FONT_SIZE_RE.finditer(markup):
        raw = match.group("attr") or match.group("css")
        inside = any(start <= match.start() < end for start, end in spans)
        if not inside:
            if match.group("attr"):
                continue
            brace = markup.rfind("{", 0, match.start())
            if brace < 0:
                continue
            selector = markup[max(markup.rfind("}", 0, brace), 0) : brace]
            if not drawn.intersection(SELECTOR_CLASS_RE.findall(selector)):
                continue
        tag = enclosing_tag(markup, match.start())
        sizes.append((float(raw), tag, styles.font_context(tag, match.start())))
    return sizes


def read_type_contract(errors: list[str], spec_markdown: str) -> TypeContract | None:
    """Parse the role ramp and exceptions table; None if the section is missing."""
    ramp = section(spec_markdown, "### Type ramp per size class")
    if not ramp:
        errors.append("output-spec.md has no '### Type ramp per size class' section")
        return None

    contract = TypeContract()
    rows = table_rows(ramp)
    for role in TYPE_RAMP_ROLES:
        row = next((cells for cells in rows if cells and cells[0].startswith(role)), None)
        if row is None:
            errors.append(f"output-spec.md type ramp is missing the {role!r} role row")
            continue
        named = font_classes(row[0])
        if not named:
            errors.append(
                f"output-spec.md type ramp row {role!r} does not name its font; "
                "the role sizes cannot be bound without one"
            )
            continue
        sizes = [cell for cell in row[1:] if re.fullmatch(r"\d+(?:\.\d+)?", cell)]
        if len(sizes) != 3:
            errors.append(
                f"output-spec.md type ramp row {role!r} has {len(sizes)} numeric "
                "sizes; expected three (standard, presentation, print)"
            )
            continue
        for klass in named:
            contract.canonical.setdefault(klass, set()).update(float(s) for s in sizes)
        if len(named) == 1:
            font = CLASS_TOKEN_FONT.get(next(iter(named)))
            if font:
                for token in role_token_names(role):
                    contract.role_tokens[token] = font

    # Scope the size parsing to the exceptions table. The ramp rows above it end
    # in a bare number too, and reading those as exceptions would let any ramp
    # value stand in for a missing exceptions table.
    header = re.search(r"^\|\s*Exception\s*\|", ramp, re.MULTILINE)
    for cells in table_rows(ramp[header.start() :] if header else ""):
        if len(cells) < 3:
            continue
        label, font_cell, sizes_cell = cells[0], cells[1], cells[-1]
        if label == "Exception":
            continue
        if font_cell.lower() == "any":
            opacity = WATERMARK_OPACITY_RE.search(label)
            if opacity:
                contract.watermark_alpha = float(opacity.group(1))
            continue
        named = font_classes(font_cell)
        if not named:
            errors.append(
                f"output-spec.md exception {label!r} names font {font_cell!r}, "
                "which is not one of the ramp fonts"
            )
            continue
        # A Sizes cell may qualify itself after a comma ("7 to 11, half steps
        # allowed"); the size itself is the part before it.
        match = SIZE_RANGE_RE.match(sizes_cell.split(",", 1)[0].strip())
        if match:
            low = float(match.group(1))
            high = float(match.group(2)) if match.group(2) else low
            for klass in named:
                contract.ranges.append((klass, low, high))
    if not contract.ranges:
        errors.append(
            "output-spec.md type ramp has no named font-size exceptions table; "
            "every off-ramp size needs a documented home"
        )
    return contract


def section(markdown: str, heading: str) -> str:
    """Text from *heading* to the next `### ` heading, heading excluded."""
    start = markdown.find(heading)
    if start < 0:
        return ""
    body = markdown[start + len(heading) :]
    end = re.search(r"^### ", body, re.MULTILINE)
    return body[: end.start()] if end else body


def table_rows(text: str) -> list[list[str]]:
    """Markdown table rows as cell lists, header and separator rows dropped."""
    rows: list[list[str]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", cell) for cell in cells):
            continue
        rows.append(cells)
    return rows


def format_size(value: float) -> str:
    return f"{value:g}"


# The ADR 0004 split moved the grid table out of SKILL.md §7 and the markup
# patterns out of §6. The contract follows them: the grid owner must carry the
# grid, and every file holding a pattern, SKILL.md included, answers to the ramp.
GRID_OWNER = Path("references/layout-budget.md")
TYPE_PATTERN_SURFACES = (Path("SKILL.md"), Path("references/primitives-core.md"))


def check_type_ramp(
    errors: list[str],
    grid_markdown: str,
    spec_markdown: str,
    *,
    grid_source: str = GRID_OWNER.as_posix(),
    patterns: dict[str, str] | None = None,
) -> None:
    """The grid section and the output-spec role ramp are one contract.

    *grid_markdown* must hold the `### 4px grid` section; its font sizes and
    those in each of *patterns* (name to markdown) must sit on the role ramp.
    """
    grid = section(grid_markdown, "### 4px grid")
    if not grid:
        errors.append(f"{grid_source} has no '### 4px grid' section")
    else:
        if re.search(r"^\|\s*Font sizes", grid, re.MULTILINE):
            errors.append(
                f"{grid_source} 4px-grid table carries a 'Font sizes' row; type sizes "
                "belong to the role ramp in references/output-spec.md, not the grid"
            )
        if "references/output-spec.md" not in grid:
            errors.append(
                f"{grid_source} 4px-grid section does not link to references/output-spec.md "
                "for the type ramp"
            )

    contract = read_type_contract(errors, spec_markdown)
    if contract is None:
        return

    for name, markdown in ((grid_source, grid_markdown), *(patterns or {}).items()):
        styles = Styles(markdown, contract.role_tokens)
        for value, tag, context in font_sizes(markdown, styles):
            violation = contract.violation(tag, context, value)
            if violation:
                errors.append(f"{name} uses {violation}")


def check_type_ramp_surfaces(errors: list[str], root: Path) -> None:
    """Run the type-ramp contract over the grid owner and every pattern file."""
    package = root / SKILL_PACKAGE
    spec_path = package / "references/output-spec.md"
    if not spec_path.is_file():
        errors.append("type-ramp surface is missing: references/output-spec.md")
        return
    texts: dict[str, str] = {}
    for relative in (GRID_OWNER, *TYPE_PATTERN_SURFACES):
        path = package / relative
        if not path.is_file():
            errors.append(f"type-ramp surface is missing: {relative.as_posix()}")
            continue
        texts[relative.as_posix()] = path.read_text(encoding="utf-8")
    grid_markdown = texts.pop(GRID_OWNER.as_posix(), None)
    if grid_markdown is None:
        return
    check_type_ramp(
        errors,
        grid_markdown,
        spec_path.read_text(encoding="utf-8"),
        grid_source=GRID_OWNER.as_posix(),
        patterns=texts,
    )


# What the ADR 0004 split (2026-09-27) moved out of SKILL.md, by the section
# that used to hold it. Each moved block keeps its own link to the new home,
# matched exactly: a surviving link to the same file under another anchor does
# not stand in for it. The checks above follow the content there, and this
# keeps agents following too.
SPLIT_ROUTES = (
    ("## 3.", "references/visual-type-guide.md"),
    ("## 4.", "references/drawing-checklist.md"),
    ("## 9.", "references/drawing-checklist.md"),
    ("## 5.", "references/style-guide.md#node-type--treatment"),
    ("## 5.", "references/style-guide.md#typography"),
    ("## 6.", "references/primitives-core.md"),
    ("## 6.", "references/primitives-core.md#mandatory-connector-rules"),
    ("## 7.", "references/layout-budget.md"),
    ("## 7.", "references/layout-budget.md#complexity-budget-per-diagram"),
    ("## 8.", "references/layout-budget.md#summary-card-pattern"),
    ("## 12.", "references/primitives-core.md#accessible-svg-contract"),
    ("## 13.", "references/reporting.md"),
)
LINK_TARGET = re.compile(r"\]\(([^)\s]+)")


def skill_section(markdown: str, number: str) -> tuple[str, str] | None:
    """The `## N.` heading line and its body up to the next `## ` heading."""
    match = re.search(rf"^{re.escape(number)} .*$", markdown, re.MULTILINE)
    if match is None:
        return None
    rest = markdown[match.end() :]
    end = re.search(r"^## ", rest, re.MULTILINE)
    return match.group(0), rest[: end.start()] if end else rest


def check_split_routes(errors: list[str], markdown: str) -> None:
    for number, target in SPLIT_ROUTES:
        found = skill_section(markdown, number)
        if found is None:
            errors.append(f"SKILL.md has no '{number}' section; it must route to {target}")
            continue
        heading, body = found
        if target not in LINK_TARGET.findall(body):
            errors.append(
                f"SKILL.md {heading!r} no longer routes to {target}; the ADR 0004 split "
                "moved that content there, so it would ship unreachable"
            )


def check_legacy_type_sizes(errors: list[str], spec_markdown: str, root: Path) -> None:
    """The registered legacy sizes match what the shipped files actually carry."""
    contract = read_type_contract(errors, spec_markdown)
    if contract is None:
        return

    registry: dict[str, list[tuple[str | None, float]]] = {}
    for cells in table_rows(section(spec_markdown, LEGACY_SIZE_HEADING)):
        if len(cells) < 2 or not cells[0].startswith("`"):
            continue
        name = cells[0].strip("`")
        uses = []
        for cell in cells[1].split(","):
            use = read_legacy_use(errors, name, cell)
            if use is not None:
                uses.append(use)
        registry[name] = sorted(uses, key=use_order)
    if not registry:
        errors.append(
            f"output-spec.md has no '{LEGACY_SIZE_HEADING}' table; the shipped "
            "off-contract sizes need a written home"
        )
        return

    measured: dict[str, list[tuple[str | None, float]]] = {}
    for directory, prefixes in TYPE_SIZE_SURFACES:
        for path in sorted((root / directory).iterdir()):
            if path.suffix.lower() not in TYPE_SIZE_SUFFIXES:
                continue
            if not path.name.startswith(prefixes):
                continue
            markup = path.read_text(encoding="utf-8")
            styles = Styles(markup, contract.role_tokens)
            off = [
                (element_class(context), value)
                for value, tag, context in diagram_font_sizes(markup, styles)
                if contract.off_ramp(tag, context, value)
            ]
            if off:
                measured[f"{path.parent.name}/{path.name}"] = sorted(off, key=use_order)

    for name in sorted(set(registry) | set(measured)):
        want = registry.get(name)
        got = measured.get(name)
        if want == got:
            continue
        if want is None:
            errors.append(
                f"{name} carries off-contract font sizes "
                f"{format_uses(got)} that the registered legacy list in "
                "output-spec.md does not cover"
            )
        elif got is None:
            errors.append(
                f"output-spec.md registers legacy font sizes {format_uses(want)} "
                f"for {name}, which no longer carries any; drop the row"
            )
        else:
            errors.append(
                f"{name} carries off-contract font sizes {format_uses(got)} but "
                f"output-spec.md registers {format_uses(want)}"
            )


LEGACY_USE_RE = re.compile(r"^(?P<font>.*?)\s*(?P<size>\d+(?:\.\d+)?)$")


def read_legacy_use(
    errors: list[str], name: str, cell: str
) -> tuple[str | None, float] | None:
    """One `Geist 600 13` registry entry as the font class and size it names."""
    match = LEGACY_USE_RE.match(cell.strip())
    if not match:
        errors.append(
            f"output-spec.md registers {cell.strip()!r} for {name}, which is not "
            "a font and a size; a legacy size is registered against the font "
            "carrying it so the two cannot be swapped"
        )
        return None
    font = match.group("font")
    named = font_classes(font)
    if len(named) != 1:
        if font.strip() != CLASS_NAMES[None]:
            errors.append(
                f"output-spec.md registers {cell.strip()!r} for {name}, naming "
                f"font {font.strip()!r}, which is not one of the ramp fonts"
            )
            return None
        return (None, float(match.group("size")))
    return (next(iter(named)), float(match.group("size")))


def use_order(use: tuple[str | None, float]) -> tuple[str, float]:
    return (CLASS_NAMES[use[0]], use[1])


def format_uses(uses: list[tuple[str | None, float]]) -> str:
    return ", ".join(
        f"{CLASS_NAMES[klass]} {format_size(value)}" for klass, value in uses
    )


MANIFEST_DESCRIPTIONS = (
    (Path(".claude-plugin/plugin.json"), ("description",)),
    (Path(".claude-plugin/marketplace.json"), ("description",)),
    (Path(".codex-plugin/plugin.json"), ("description", "longDescription")),
    (FACTORY_MANIFEST, ("description",)),
    (Path(".qoder-plugin/plugin.json"), ("description",)),
)


def find_key(node: object, key: str) -> str | None:
    """First value for *key* anywhere in a nested JSON document."""
    if isinstance(node, dict):
        if isinstance(node.get(key), str):
            return node[key]
        for value in node.values():
            found = find_key(value, key)
            if found is not None:
                return found
    elif isinstance(node, list):
        for value in node:
            found = find_key(value, key)
            if found is not None:
                return found
    return None


def check_manifest_descriptions(errors: list[str], root: Path) -> None:
    markdown = SKILL.read_text(encoding="utf-8")
    description = normalized(frontmatter_description(markdown))
    if not description:
        return
    types = selection_table_types(VISUAL_GUIDE.read_text(encoding="utf-8"))
    for relative, keys in MANIFEST_DESCRIPTIONS:
        path = root / relative
        if not path.exists():
            errors.append(f"missing plugin manifest: {relative.as_posix()}")
            continue
        document = json.loads(path.read_text(encoding="utf-8"))
        for key in keys:
            value = find_key(document, key)
            if value is None:
                errors.append(f"{relative.as_posix()} has no {key!r}")
                continue
            if key == "description" and len(value) > PLUGIN_DESCRIPTION_MAX:
                errors.append(
                    f"{relative.as_posix()} description exceeds the Cowork limit "
                    f"({len(value)} > {PLUGIN_DESCRIPTION_MAX} characters)"
                )
            text = normalized(value)
            # The 500-character description cannot hold every type; it summarizes.
            for name in types if key == "longDescription" else ():
                hook = DESCRIPTION_ALIASES.get(normalized(name), normalized(name))
                if hook not in text:
                    errors.append(
                        f"{relative.as_posix()} {key!r} lost the lexical hook for "
                        f"type {name!r} (expected {hook!r}) — it must name every "
                        f"type the SKILL.md description names"
                    )
            for hook in DISCOVERY_HOOKS:
                if hook not in text:
                    errors.append(
                        f"{relative.as_posix()} {key!r} lost discovery hook {hook!r}"
                    )


SKILL_PACKAGE = Path("skills/diagram-design")
# Either quote style: the backreference ends the value at its own quote.
FONT_LINK = re.compile(
    r"""href=(?P<quote>["'])(?P<url>(?:(?!(?P=quote)).)*fonts\.googleapis\.com(?:(?!(?P=quote)).)*)(?P=quote)"""
)
# Paths inside the skill package that carry the same css2 link as
# assets/template.html. template-terminal.html is absent on purpose: the
# terminal skin loads Geist Mono alone. SKILL.md carried a copy until the
# ADR 0004 split routed its typography to style-guide.md; a copy that comes
# back is still checked, as an optional surface below.
FONT_LINK_SURFACES = (
    Path("assets/template-dark.html"),
    Path("assets/template-full.html"),
    Path("assets/template-motion.html"),
    Path("references/style-guide.md"),
)
# A real css2 copy, as opposed to prose such as `<link href="...fonts.googleapis.com...">`.
CSS2_LINK = re.compile(
    r"""href=(?P<quote>["'])(?P<url>(?:(?!(?P=quote)).)*fonts\.googleapis\.com/css2\?(?:(?!(?P=quote)).)*)(?P=quote)"""
)


def optional_font_link_surfaces(root: Path) -> list[Path]:
    """SKILL.md and every reference not already required to carry the link."""
    package = root / SKILL_PACKAGE
    references = sorted((package / "references").glob("*.md"))
    candidates = [Path("SKILL.md"), *(path.relative_to(package) for path in references)]
    return [path for path in candidates if path not in FONT_LINK_SURFACES]
TITLE_STACK_TEMPLATES = (
    Path("assets/template.html"),
    Path("assets/template-dark.html"),
    Path("assets/template-full.html"),
    Path("assets/template-motion.html"),
)
# Every Noto Serif CJK face Google Fonts serves also carries a cyrillic slice.
CJK_SERIF_FACES = (
    "Noto Serif KR",
    "Noto Serif TC",
    "Noto Serif SC",
    "Noto Serif JP",
    "Noto Serif HK",
)
SERIF_STACK = re.compile(r"--font-serif\s*:\s*([^;]+);")


def font_families(url: str) -> set[str]:
    """The `family=` parameters a Google Fonts css2 URL actually requests."""
    return {
        part.split(":", 1)[0]
        for part in url.replace("&amp;", "&").split("&")
        if part.startswith("family=")
    }


def family_names(families: set[str]) -> str:
    return ", ".join(name.removeprefix("family=").replace("+", " ")
                     for name in sorted(families))


def check_export_font_parity(errors: list[str], root: Path) -> None:
    """Every copy of the Google Fonts link must request the same faces.

    assets/template.html is the source. The other three templates and the style
    guide's Font stack block carry the same css2 link and must request exactly
    its families, as must any copy in SKILL.md or another reference; the export
    @import must request at least them. The strings live in different files and drifted apart once already:
    the CJK faces reached assets/template.html but never the @import in
    export.md, so a Korean or Chinese diagram exported to .svg silently lost its
    type. That failure only shows up on a machine other than the author's,
    which is exactly the case the faces are in the link to prevent.
    """
    template = root / SKILL_PACKAGE / "assets/template.html"
    export = root / SKILL_PACKAGE / "references/export.md"
    for path in (template, export):
        if not path.is_file():
            errors.append(f"font-parity surface is missing: {path.name}")
            return

    link = FONT_LINK.search(template.read_text(encoding="utf-8"))
    imported = re.search(r"@import url\('([^']+)'\)",
                         export.read_text(encoding="utf-8"))
    if not link or not imported:
        errors.append(
            "could not locate the font link in assets/template.html or the "
            "@import in references/export.md"
        )
        return

    families = font_families(link.group("url"))
    missing = families - font_families(imported.group(1))
    if missing:
        errors.append(
            f"references/export.md @import omits {family_names(missing)}, which "
            f"assets/template.html requests; an exported .svg would resolve "
            f"those scripts through whatever font the viewer happens to have"
        )

    def report_drift(relative: Path, url: str) -> None:
        requested = font_families(url)
        drift = [
            f"{label} {family_names(names)}"
            for label, names in (
                ("missing", families - requested),
                ("extra", requested - families),
            )
            if names
        ]
        if drift:
            errors.append(
                f"{relative.as_posix()} font link drifts from assets/template.html: "
                + "; ".join(drift)
            )

    for relative in FONT_LINK_SURFACES:
        path = root / SKILL_PACKAGE / relative
        if not path.is_file():
            errors.append(f"font-parity surface is missing: {relative.as_posix()}")
            continue
        surface_link = FONT_LINK.search(path.read_text(encoding="utf-8"))
        if not surface_link:
            errors.append(f"could not locate the font link in {relative.as_posix()}")
            continue
        report_drift(relative, surface_link.group("url"))

    for relative in optional_font_link_surfaces(root):
        path = root / SKILL_PACKAGE / relative
        if not path.is_file():
            continue
        for copy in CSS2_LINK.finditer(path.read_text(encoding="utf-8")):
            report_drift(relative, copy.group("url"))


def title_stack_error(name: str, stack: str) -> str | None:
    """Why one --font-serif value fails the Cyrillic order, or None."""
    cjk = {face.casefold(): face for face in CJK_SERIF_FACES}
    faces = [face.strip().strip("'\"").casefold() for face in stack.split(",")]
    if "noto serif" not in faces:
        return (
            f"{name} --font-serif lacks 'Noto Serif'; Instrument Serif carries "
            "no Cyrillic, so a Cyrillic title falls through to the next face"
        )
    ahead = [cjk[face] for face in faces[: faces.index("noto serif")] if face in cjk]
    if ahead:
        return (
            f"{name} --font-serif lists {ahead[0]!r} before 'Noto Serif'; Google "
            f"Fonts slices Cyrillic into {ahead[0]} as well, so a Cyrillic title "
            "would draw from it"
        )
    return None


def check_title_fallback_order(errors: list[str], root: Path) -> None:
    """Every template --font-serif must reach 'Noto Serif' before a CJK serif.

    Instrument Serif has no Cyrillic, so a Cyrillic page title draws from the
    next face in the stack. Google Fonts slices Cyrillic into every Noto Serif
    CJK face as well, so a stack that reaches one of them first renders the
    title in a Korean, Chinese, or Japanese design's Cyrillic instead of the
    face built for it. Every declaration counts, so an override such as a
    dark-mode block cannot reorder the stack unseen. The template's own css2
    link must also request Noto Serif: parity only compares the copies with
    each other, so dropping the family from all of them at once passes it.
    """
    for relative in TITLE_STACK_TEMPLATES:
        name = relative.as_posix()
        path = root / SKILL_PACKAGE / relative
        if not path.is_file():
            errors.append(f"title-stack template is missing: {name}")
            continue
        source = path.read_text(encoding="utf-8")
        stacks = SERIF_STACK.findall(source)
        if not stacks:
            errors.append(f"{name} has no --font-serif stack")
            continue
        for problem in dict.fromkeys(title_stack_error(name, stack) for stack in stacks):
            if problem:
                errors.append(problem)
        link = FONT_LINK.search(source)
        if not link or "family=Noto+Serif" not in font_families(link.group("url")):
            errors.append(
                f"{name} font link does not request Noto Serif, which its "
                "--font-serif names for Cyrillic titles; without it they resolve "
                "through whatever serif the viewer has installed"
            )


TEMPLATE_EYEBROW = re.compile(r'<p class="(?:header-)?eyebrow">([^<]*)</p>')


def check_template_eyebrows(errors: list[str], root: Path) -> None:
    """A template must not put this skill's own name in a user's diagram (#634).

    Agents fill the slots they see. The product name is not a slot, so it
    survived into client deliverables.
    """
    for path in sorted((root / SKILL_PACKAGE / "assets").glob("template*.html")):
        for eyebrow in TEMPLATE_EYEBROW.findall(path.read_text(encoding="utf-8")):
            if "diagram design" in eyebrow.lower():
                errors.append(f"assets/{path.name} eyebrow carries the product name: {eyebrow}")


EXPORT_DEFAULTS = re.compile(r"^## Defaults\n(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)
PRODUCE_BOTH = re.compile(r"produce\s+\**both\b", re.IGNORECASE)


def export_defaults_error(name: str, text: str) -> str | None:
    """Why an export surface's produce-both Defaults bullet is wrong, or None."""
    section = EXPORT_DEFAULTS.search(text)
    bullets = re.findall(r"^- (.*)$", section.group(1), re.MULTILINE) if section else []
    for bullet in bullets:
        match = PRODUCE_BOTH.search(bullet)
        if not match:
            continue
        flags = [flag for flag in ("--svg-only", "--png-only", "--pdf-only") if flag in bullet[: match.start()]]
        if flags:
            return (
                f"{name} Defaults lists {', '.join(flags)} among the cases that produce "
                "both .svg and .png; each restricts output to its one format"
            )
        return None
    return f"{name} Defaults has no bullet saying when both .svg and .png are produced"


def check_export_surface_parity(errors: list[str], root: Path) -> None:
    """commands/export-diagram.md and prompts/export-diagram.md must both carry the mutual-exclusion rule.

    Neither may list `--svg-only`, `--png-only`, or `--pdf-only` among the cases its Defaults
    says produce both formats, since each flag emits only its own format (#474).
    """
    command_path = root / "commands/export-diagram.md"
    prompt_path = root / "prompts/export-diagram.md"
    if not command_path.is_file():
        errors.append("export surface is missing: commands/export-diagram.md")
        return
    if not prompt_path.is_file():
        errors.append("export surface is missing: prompts/export-diagram.md")
        return
    command_text = command_path.read_text(encoding="utf-8")
    prompt_text = prompt_path.read_text(encoding="utf-8")
    rule_re = re.compile(r"--svg-only.*--png-only.*--pdf-only.*mutually exclusive", re.IGNORECASE)
    if not rule_re.search(command_text):
        errors.append(
            "commands/export-diagram.md missing `--svg-only`, `--png-only`, and `--pdf-only` mutual-exclusion rule"
        )
    if not rule_re.search(prompt_text):
        errors.append(
            "prompts/export-diagram.md missing `--svg-only`, `--png-only`, and `--pdf-only` mutual-exclusion rule"
        )
    for name, text in (
        ("commands/export-diagram.md", command_text),
        ("prompts/export-diagram.md", prompt_text),
    ):
        problem = export_defaults_error(name, text)
        if problem:
            errors.append(problem)


def main() -> int:
    errors: list[str] = []
    check_description(errors)
    check_manifest_descriptions(errors, ROOT)
    check_factory_install_surface(errors, ROOT)
    check_gallery(errors)
    check_gallery_type_parity(errors, GALLERY, SKILL.parent / "references")
    check_readme_tree(errors)
    check_skill_reference_links(
        errors,
        SKILL.read_text(encoding="utf-8"),
        SKILL.parent,
    )
    check_reference_asset_links(errors, SKILL.parent)
    check_packaged_support_references(
        errors,
        SKILL.read_text(encoding="utf-8"),
        SKILL.parent,
    )
    check_repository_only_script_citations(
        errors, SKILL.read_text(encoding="utf-8"), SKILL.parent, "SKILL.md"
    )
    for reference in sorted((SKILL.parent / "references").glob("*.md")):
        check_repository_only_script_citations(
            errors, reference.read_text(encoding="utf-8"), SKILL.parent, reference.name
        )
    check_type_counts(errors, ROOT)
    check_high_level_reference(errors, HIGH_LEVEL_REFERENCE.read_text(encoding="utf-8"))
    check_onboarding_trust_boundary(
        errors, ONBOARDING_REFERENCE.read_text(encoding="utf-8")
    )
    check_onboarding_user_verification(
        errors, ONBOARDING_REFERENCE.read_text(encoding="utf-8")
    )
    check_onboarding_diff_example(
        errors,
        ONBOARDING_REFERENCE.read_text(encoding="utf-8"),
        STYLE_GUIDE_REFERENCE.read_text(encoding="utf-8"),
    )
    check_unattended_style_gate(
        errors,
        SKILL.read_text(encoding="utf-8"),
        ONBOARDING_REFERENCE.read_text(encoding="utf-8"),
    )
    check_line_dark_skin(errors, LINE_DARK_EXAMPLE.read_text(encoding="utf-8"))
    check_loop_station_origin(
        errors,
        LOOP_REFERENCE.read_text(encoding="utf-8"),
        {
            path.name: path.read_text(encoding="utf-8")
            for path in sorted(ASSET_DIR.glob(LOOP_EXAMPLE_GLOB))
        },
    )
    check_type_ramp_surfaces(errors, ROOT)
    check_split_routes(errors, SKILL.read_text(encoding="utf-8"))
    check_legacy_type_sizes(
        errors, OUTPUT_SPEC_REFERENCE.read_text(encoding="utf-8"), ROOT
    )
    check_routing_surfaces(errors, ROOT)
    check_size_preset_surfaces(errors, ROOT)
    check_export_font_parity(errors, ROOT)
    check_title_fallback_order(errors, ROOT)
    check_template_eyebrows(errors, ROOT)
    check_export_surface_parity(errors, ROOT)
    if errors:
        print("FAIL docs sync")
        for error in errors:
            print(f"  - {error}")
        return 1
    print(
        "OK docs sync: description hooks, gallery reachability, README tree, "
        "reference links and style-guide anchors, asset citations, packaged support "
        "files, routing surfaces, size-preset surfaces, "
        "manifest descriptions, Factory install contract, type-count routing, "
        "High-Level invariants, onboarding trust boundary, onboarding sample diff, "
        "unattended style gate, "
        "Line dark-skin contract, "
        "Loop station origin, "
        "font-link parity, title fallback order, neutral template eyebrows, type-ramp contract, registered legacy "
        "type sizes, split routing, export surface parity"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
