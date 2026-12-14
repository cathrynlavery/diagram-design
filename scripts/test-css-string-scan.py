#!/usr/bin/env python3
"""Quoted CSS data is not a geometry declaration, in every verifier that scans for one.

Sixteen verifiers refuse a CSS declaration that can move a verified mark. Each read
`body { --notes: "literal;transform:translate(999px)" }` as a `transform`
declaration, although the browser reads a quoted string that moves nothing (#431).

Both polarities, on a shipped example of each type: quoted data passes, and a live
declaration still fails when a quote, a comment, an escape, a url() or a character
reference stands near it in a way that could make a careless string reader skip it.
Each case goes into the first <style>, into a <style> of its own inside the <svg>
(where the HTML parser decodes character references) or into the inline style of a
verified mark.
"""

from __future__ import annotations

import contextlib
import io
import multiprocessing
import os
import re
import runpy
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from unittest.mock import patch

import css_property_scan as property_scan
from pathlib import Path

from css_property_scan import escaped_property_findings

ROOT = Path(__file__).resolve().parent.parent
ASSET_DIR = ROOT / "skills/diagram-design/assets"

TYPES = ("arc-diagram", "architecture-delta", "beeswarm", "box-plot", "bump", "bubble", "git-graph", "marimekko", "ridgeline",
         "service-blueprint", "polar", "steps", "streamgraph", "slopegraph", "unit-grid", "waterfall")

# The first element of each example that its verifier checks as a mark: (tag, attribute).
MARKS = {
    "arc-diagram": ("circle", "data-name"),
    "architecture-delta": ("rect", "width"),
    "beeswarm": ("circle", "data-value"),
    "box-plot": ("rect", "data-role"),
    "bump": ("path", "data-series"),
    "bubble": ("circle", "data-name"),
    "git-graph": ("circle", "data-commit"),
    "marimekko": ("rect", "data-segment"),
    "ridgeline": ("path", "data-ridge"),
    "service-blueprint": ("rect", "data-stage"),
    "polar": ("circle", "data-polar-ring"),
    "steps": ("rect", "data-role"),
    "streamgraph": ("path", "data-layer"),
    "slopegraph": ("line", "data-series"),
    "unit-grid": ("rect", "data-unit-cell"),
    "waterfall": ("rect", "data-role"),
}

# (label, passes, where, CSS): `head` adds it at the top of the first <style>, `svg`
# in a <style> right after the opening <svg> tag, `inline` as the style of a mark.
CASES = (
    ("double-quoted data", True, "head", 'body { --notes: "literal;transform:translate(999px)" }'),
    ("single-quoted data", True, "head", "body { --notes: 'literal;transform:translate(999px)' }"),
    ("a live transform", False, "head", "rect { transform: translate(999px) }"),
    ("a live transform after a string", False, "head", 'body { --a: "x" } rect { transform: translate(999px) }'),
    # The string holds `/*`: a reader that strips comments first hides the transform.
    ("a comment opener inside a string", False, "head", 'rect { --a: "/*"; transform: translate(9px); --b: "*/" }'),
    ("a quote inside a comment", False, "head", '/* " */ rect { transform: translate(9px) } /* " */'),
    # `\"` is an escaped character, not the start of a string.
    ("an escaped quote", False, "head", 'rect { --a: \\"; transform: translate(9px); --b: "x" }'),
    # A quote in an unquoted url() does not open a string either.
    ("a quote in an unquoted url()", False, "head", 'rect { background: url(a"b); transform: translate(9px); --x: "c" }'),
    # An escaped `)` does not end the url(), so the quote after it is still inside it.
    ("a quote after an escaped paren in url()", False, "head",
     'rect { background: url(a\\)"b); transform: translate(9px); --x: "c" }'),
    # Whitespace before a quote still makes a quoted url(), so the quote opens a string...
    ("whitespace before a quoted url()", False, "head",
     'rect { background: url( "a)" ); transform: translate(9px); --y: "z" }'),
    # ...but a no-break space is not CSS whitespace: the url() is unquoted and ends at `)`.
    ("a no-break space before a quote in url()", False, "head",
     'rect { background: url( "a); transform: translate(9px); --x: "c" }'),
    # `u\72 l(` is `url(` to the browser, so the quote sits inside an unquoted url().
    ("an escaped url name", False, "head", 'rect { background: u\\72 l(a"b); transform: translate(9px); --x: "c" }'),
    # A `url(` that ends a longer name is an ordinary function: the quote in it opens a string.
    ("a quote in a function whose name ends in url", False, "head",
     'rect { --a: myurl(a"b); --x: "); transform: translate(9px); --z: "c" }'),
    # `#url(` is a hash token and `@url(` an at-keyword, so the `(` opens a plain block and the
    # quote in it opens a string, as it does after a longer name.
    ("a quote after #url(", False, "head", 'rect { --a: #url(a"b); --x: "); transform: translate(9px); --z: "c" }'),
    ("a quote after @url(", False, "head", 'rect { --a: @url(a"b); --x: "); transform: translate(9px); --z: "c" }'),
    # The browser reads a NUL as U+FFFD, a name character, so `\x00url(` is an ordinary function too.
    ("a quote after NUL url(", False, "head", 'rect { --a: \x00url(a"b); --x: "); transform: translate(9px); --z: "c" }'),
    # `/*` and `*/` inside a string or a url() open and close no comment, so a comment
    # remover must not join them across the live transform between.
    ("comment delimiters in selector strings", False, "head",
     ':not([data-x="/*"]) { transform: translate(9px) } [data-x="*/"] { --x: 1 }'),
    ("comment delimiters in single-quoted selector strings", False, "head",
     ":not([data-x='/*']) { transform: translate(9px) } [data-x='*/'] { --x: 1 }"),
    ("a comment opener in a selector, a closer in a declaration", False, "head",
     ':not([data-x="/*"]) { transform: translate(9px) } body { --x: "*/" }'),
    ("a comment opener in a declaration, a closer in a selector", False, "head",
     'rect { --x: "/*"; transform: translate(9px) } [data-x="*/"] { --y: 1 }'),
    ("comment delimiters in url()", False, "head",
     'rect { --a: url(/*); transform: translate(9px); --b: url(*/) }'),
    ("comment delimiters in selector strings beside an escape", False, "head",
     ':not([data-x="/*"]) { transform: translate(9px) } [data-x="*/"] { --x: 1 } .a\\62 { --y: 1 }'),
    ("comment delimiters in selector strings beside a character reference", False, "head",
     '/* &amp; */ :not([data-x="/*"]) { transform: translate(9px) } [data-x="*/"] { --x: 1 }'),
    # A string that never closes ends at its line, and a `/*` in it opens no comment.
    ("a comment opener in an unterminated string", False, "head",
     'rect { --a: "/*\n; transform: translate(9px) } /* c */'),
    # A form feed ends a string just as a line feed does.
    ("a form feed inside a string", False, "head", 'rect { --a: "\f;transform:translate(9px);--b:" }'),
    # A string ends at its line: the next rule is live.
    ("an unterminated string", False, "head", 'body { --a: "x;\n} rect { transform: translate(9px) } body { --b: "y" }'),
    ("quoted data in an <svg> stylesheet", True, "svg", 'body { --notes: "literal;transform:translate(999px)" }'),
    # Inside <svg> the parser decodes `&#92;` to `\` and `&#39;` to `'` before CSS reads them.
    ("&#92; before a quote in an <svg> stylesheet", False, "svg", 'rect{--a:&#92;"; transform:translate(9px); --b:"x"}'),
    ("&#39; around a quote in an <svg> stylesheet", False, "svg",
     'rect{--a:&#39;"&#39;; transform:translate(9px); --b:"x"}'),
    ("quoted data inline", True, "inline", "--notes: 'literal;transform:translate(999px)'"),
    ("a live transform inline", False, "inline", "transform: translate(9px)"),
    # Attribute values are always decoded.
    ("&#92; before a quote inline", False, "inline", "--a:&#92;'; transform:translate(9px); --b:'x'"),
)


def place(source: str, kind: str, where: str, css: str) -> str:
    if where == "head":
        return re.sub(r"(<style[^>]*>)", lambda found: found.group(1) + "\n" + css + "\n", source, count=1)
    svg = source.index("<svg")
    if where == "svg":
        at = source.index(">", svg) + 1
        return source[:at] + "<style>" + css + "</style>" + source[at:]
    tag, attribute = MARKS[kind]
    at = re.compile(rf"<{tag}\b(?=[^>]*\s{attribute}[=\s>])").search(source, svg).end()
    return source[:at] + f' style="{css}"' + source[at:]


# A quoted attribute selector selects what the bare one does, so it must be read the same:
# a checker that gates a size declaration on its selector cannot lose the selector to string
# blanking. `{a}` is the mark attribute; each rule is held to the result of the bare form.
SELECTOR_RULES = (
    ("a double-quoted attribute selector", '[{a}="v"] {{ width: 1px; height: 1px }}'),
    ("a single-quoted attribute selector", "[{a}='v'] {{ width: 1px; height: 1px }}"),
    ("a quoted attribute selector in @media", '@media screen {{ [{a}="v"] {{ width: 1px; height: 1px }} }}'),
    ("a quoted selector after quoted data", 'body {{ --n: "x" }} [{a}="v"] {{ width: 1px; height: 1px }}'),
    # Issue #518 item 1: a `}` or `{` inside a quoted value is selector text.
    ("a `}` inside a quoted attribute value", '[{a}="v"],[data-q="}}"] {{ width: 1px; height: 1px }}'),
    ("a `{` inside a quoted attribute value", '[data-q="{{"][{a}] {{ width: 1px; height: 1px }}'),
    ("a `}` inside a quoted value beside a character reference",
     '[{a}="v"],[data-q="}}"] {{ width: 1px; height: 1px }} /* &amp; */'),
)
BARE_RULE = "[{a}] {{ width: 1px; height: 1px }}"

# Marimekko gates width and height on whether the selector can reach a segment rect.
MARIMEKKO_SELECTOR_CASES = tuple(
    (f"[data-segment={quote}Linux{quote}] {{ {declaration} }}", declaration.partition(":")[0])
    for quote in "\"'"
    for declaration in ("width: 1px", "height: 1px", "x: 1px", "y: 1px", "transform: translate(1px)")
)


# Rules each checker refuses outside its geometry scan: a hidden, repainted or resized mark,
# a loaded stylesheet. Wrapped in strings holding `/*` and `*/` - in selectors or in
# declarations - each must fail as it does bare, so no comment remover joins the two.
GUARDED_RULES = {
    "arc-diagram": ("circle { display: none }", "circle { fill: red }"),
    "architecture-delta": ("rect { display: none }", "rect { width: 1px; height: 1px }"),
    # Box plot matches attribute values: a quoted value must reach the boxes as written.
    "box-plot": ("rect { display: none }", 'rect[fill="rgba(245,245,245,0.14)"] { display: none }',
                 "rect[fill='rgba(245,245,245,0.14)'] { display: none }"),
    "polar": ("body { display: none }", "body { background: url(x.png) }"),
    "service-blueprint": ("rect { width: 1px; height: 1px }",),
}
WRAPPERS = (
    ("between selector strings", 'body[data-q="/*"] {{ --z: 1 }} {rule} html[data-q="*/"] {{ --z: 1 }}'),
    ("between declaration strings", 'body {{ --q: "/*" }} {rule} html {{ --q: "*/" }}'),
)

def write_fixture(page: Path, source: str) -> None:
    # Binary output preserves intentional CRLF escapes on every host, including Python 3.9.
    page.write_bytes(source.encode("utf-8"))


def run_check(kind: str, page: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / f"scripts/verify-{kind}.py"), str(page)],
        capture_output=True, text=True, check=False,
    )


def verified_one(kind: str, page: Path, stdout: str) -> bool:
    if kind in ("polar", "steps"):
        return f"OK {page}" in stdout.splitlines()
    # A skipped input also reports "1 file(s)" in a parenthetical suffix.
    return re.search(r"^OK [^:\r\n]+: 1 file\(s\)(?:[,; ]|$)", stdout, re.MULTILINE) is not None


def run_batch(kind: str, pages: list[Path]) -> list[subprocess.CompletedProcess[str]]:
    """Only in a child process. These checkers read argv and write to global streams."""
    script = str(ROOT / f"scripts/verify-{kind}.py")
    check = runpy.run_path(script)["main"]
    results = []
    for page in pages:
        argv = [script, str(page)]
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", argv):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                try:
                    code = check()
                except SystemExit as exc:
                    if exc.code is None:
                        code = 0
                    elif isinstance(exc.code, int):
                        code = int(exc.code)
                    else:
                        print(exc.code, file=sys.stderr)
                        code = 1
        results.append(subprocess.CompletedProcess(
            [sys.executable, *argv], 0 if code is None else code, stdout.getvalue(), stderr.getvalue()))
    return results


class CheckQueue:
    """Collect verifier runs, then run them in parallel and judge them in order.

    Keep one real CLI control per batched verifier in each group. Every fixture
    gets its own file and judges run in queue order, including selector baselines.
    """

    def __init__(self, scratch: str) -> None:
        self.scratch = Path(scratch)
        self.jobs: list[tuple[str, Path, object]] = []

    def add(self, kind: str, source: str, judge) -> None:
        page = self.scratch / f"case-{len(self.jobs)}-{kind}.html"
        write_fixture(page, source)
        self.jobs.append((kind, page, judge))

    def run(self) -> list[str]:
        if not self.jobs:
            return []
        workers = min(32, (os.cpu_count() or 1) * 2)
        groups: dict[str, list[Path]] = {}
        for kind, page, _ in self.jobs:
            groups.setdefault(kind, []).append(page)
        chunk_size = 16
        chunks = [
            (kind, pages[i:i + chunk_size])
            for kind, pages in groups.items()
            if len(pages) > 1
            for i in range(1, len(pages), chunk_size)
        ]
        control_jobs = [(kind, pages[0]) for kind, pages in groups.items()]
        with contextlib.ExitStack() as stack:
            pending = []
            if chunks:
                pool_workers = min(len(chunks), os.cpu_count() or 2, 8)
                children = stack.enter_context(ProcessPoolExecutor(
                    max_workers=pool_workers,
                    mp_context=multiprocessing.get_context("spawn"),
                ))
                pending = [(chunk_pages, children.submit(run_batch, kind, chunk_pages))
                           for kind, chunk_pages in chunks]
            with ThreadPoolExecutor(max_workers=min(workers, len(control_jobs))) as pool:
                controls = {page: pool.submit(run_check, kind, page)
                            for kind, page in control_jobs}
            results = {page: future.result() for page, future in controls.items()}
            for chunk_pages, future in pending:
                results.update(zip(chunk_pages, future.result()))
        failures: list[str] = []
        for kind, page, judge in self.jobs:
            result = results[page]
            if result.stderr or result.returncode not in (0, 1):
                failures.append(f"{page.name}: verifier error {result.returncode}: "
                                f"{result.stderr or result.stdout}")
                continue
            if result.returncode == 0 and not verified_one(kind, page, result.stdout):
                failures.append(f"{page.name}: no verified diagram: {result.stdout}")
                continue
            failures.extend(judge(result))
        self.jobs = []
        return failures


def expect(passes: bool, subject: str, diagnostic: str | None):
    """Judge one run: it must pass or fail as expected, and a failing run must print diagnostic."""
    def judge(result: subprocess.CompletedProcess[str]) -> list[str]:
        if (result.returncode == 0) != passes:
            return [f"{subject} should {'pass' if passes else 'fail'}"]
        if not passes and (not diagnostic or diagnostic not in result.stdout):
            return [f"{subject} expected {diagnostic!r}, got {result.stdout!r}"]
        return []
    return judge


# Issue #518 item 2: these verifiers used to accept a browser-active escaped
# property. Escape spelling is unsupported, independently of the decoded name.
ESCAPED_PROPERTY_TYPES = tuple(kind for kind in TYPES
                               if kind not in ("architecture-delta", "polar", "steps", "unit-grid"))
ESCAPED_DECLARATIONS = (
    ("hex escape", False, r"tr\61nsform: translate(9px)"),
    ("leading escape", False, r"\74ransform: translate(9px)"),
    ("six-digit escape", False, r"tr\000061nsform: translate(9px)"),
    ("space-terminated escape", False, r"tr\61 nsform: translate(9px)"),
    ("tab-terminated escape", False, "tr\\61\tnsform: translate(9px)"),
    ("CRLF-terminated escape", False, "tr\\61\r\nnsform: translate(9px)"),
    ("simple escape", False, r"t\ransform: translate(9px)"),
    ("multiple escapes", False, r"\74 r\61 nsform: translate(9px)"),
    ("mixed-case escape", False, r"TR\41 NSFORM: translate(9px)"),
    ("prefixed property", False, r"-webkit-tr\61nsform: translate(9px)"),
    ("comment before colon", False, r"tr\61nsform/**/: translate(9px)"),
    ("comments around declaration", False, r"/*before*/ tr\61nsform: translate(9px) /*after*/"),
    ("escaped hiding property", False, r"displ\61y: none"),
    ("escaped size property", False, r"\77 idth: 1px"),
    ("ordinary escaped property is unsupported", False, r"c\6flor: red"),
    ("escaped custom property is unsupported", False, r"--n\6fte: 1"),
    ("escaped custom prefix with block data", False, r"\2d -notes: { data: 1; }"),
    ("quoted escape data", True, r"--notes: 'tr\61nsform: translate(9px)'"),
    ("unquoted escape data", True, r"--notes: tr\61nsform"),
    ("escape in a comment", True, r"/* tr\61nsform: translate(9px) */ --notes: 1"),
    ("escape in a URL", True, r"--notes: url(tr\61nsform:9px)"),
    ("escape in an escaped URL function", True, r"--notes: u\72 l(tr\61nsform:9px)"),
    ("escaped punctuation in data", True, r"--notes: \;tr\61nsform\:9px"),
    ("escaped declaration in custom block data", True, r"--notes: { tr\61nsform: 9px; }"),
)



def check_property_contexts() -> list[str]:
    # Browser text parsing differs between HTML raw-text styles and SVG foreign
    # content, including SVG's HTML integration points. CDATA is SVG-only.
    cases = (
        ("HTML self-closing style flag is ignored", True,
         r"<style/>* { tr\61nsform: translate(9px) }</style>"),
        ("HTML raw-text entities stay literal", False,
         r"<style>* { tr&#92;61nsform: translate(9px) }</style>"),
        ("SVG style entities decode once", True,
         r"<svg><style>* { tr&#92;61nsform: translate(9px) }</style></svg>"),
        ("SVG CDATA entities stay literal", False,
         r"<svg><style><![CDATA[* { tr&#92;61nsform: translate(9px) }]]></style></svg>"),
        ("SVG CDATA declarations are live", True,
         r"<svg><style><![CDATA[* { tr\61nsform: translate(9px) }]]></style></svg>"),
        ("SVG markup comments do not start CSS comments", True,
         r"<svg><style><!-- /* -->* { tr\61nsform: translate(9px) }<!-- */ --></style></svg>"),
        ("HTML integration point entities stay literal", False,
         r"<svg><foreignObject><style>* { tr&#92;61nsform: translate(9px) }</style></foreignObject></svg>"),
        ("HTML integration point quote references are raw", True,
         r"<svg><foreignObject><style>* { --a: &#39; tr\61nsform:translate(9px); --x:&#39; }</style></foreignObject></svg>"),
        ("HTML integration point quoted data stays quoted", False,
         r'<svg><foreignObject><style>* { --notes: "&quot;;tr\61nsform:9px"; }</style></foreignObject></svg>'),
        ("SVG desc is an HTML integration point", False,
         r"<svg><desc><style>* { tr&#92;61nsform: translate(9px) }</style></desc></svg>"),
        ("SVG title is an HTML integration point", False,
         r"<svg><title><style>* { tr&#92;61nsform: translate(9px) }</style></title></svg>"),
        ("a nested SVG re-enters foreign content", True,
         r"<svg><foreignObject><svg><style>* { tr&#92;61nsform: translate(9px) }</style></svg></foreignObject></svg>"),
        ("inline references decode once", False,
         r'<svg><circle style="tr&amp;#92;61nsform:translate(9px)"/></svg>'),
        ("the first duplicate style attribute wins", False,
         r'<svg><circle style="--notes:1" style="tr\61nsform:translate(9px)"/></svg>'),
        ("HTML breakout changes style text parsing", True,
         r"<svg><p><style>* { --a: &#39; tr\61nsform:translate(9px); --x:&#39; }</style></p></svg>"),
        ("a foreign p end tag also breaks out", True,
         r"<svg></p><style>* { --a: &#39; tr\61nsform:translate(9px); --x:&#39; }</style></svg>"),
        ("a font with presentation attributes breaks out", True,
         r"<svg><font color='red'><style>* { --a: &#39; tr\61nsform:translate(9px); --x:&#39; }</style></font></svg>"),
        ("EOF backslash in double-quoted data stays in the string", False,
         '<style>* { --notes: "ignored;tr\\61nsform:translate(9px)' + chr(92) + '</style>'),
        ("EOF backslash in single-quoted data stays in the string", False,
         "<style>* { --notes: 'ignored;tr\\61nsform:translate(9px)" + chr(92) + '</style>'),
        ("an unterminated style still applies", True,
         r"<style>* { tr\61nsform: translate(9px) }"),
    )
    return [f"CSS property context: {label}"
            for label, expected, source in cases
            if bool(escaped_property_findings(source)) != expected]

def check_review_regressions() -> list[str]:
    failures = []
    literal = r'<style>* { c\6flor: red }</style><p style="c\6flor: red">literal</p>'
    for tag in ("textarea", "title", "xmp", "iframe", "noembed", "noframes", "script", "plaintext"):
        source = f"<{tag}>" + literal + f"</{tag}>"
        if escaped_property_findings(source):
            failures.append(f"literal HTML inside {tag} must not be scanned as live CSS")
        if tag != "plaintext" and not escaped_property_findings(source + r'<style>* { c\6flor:red }</style>'):
            failures.append(f"live CSS after {tag} must still be checked")
    if escaped_property_findings('<plaintext>text</plaintext>' + literal):
        failures.append("plaintext remains literal through EOF, including its apparent end tag")
    if not escaped_property_findings(r'<textarea style="c\6flor:red">literal</textarea>'):
        failures.append("a text-only element's own style attribute is live")
    if not escaped_property_findings(r'<svg><textarea><style>* { c\6flor:red }</style></textarea></svg>'):
        failures.append("an SVG textarea is not an HTML text-only element")
    for tag in ("textarea", "title", "xmp", "iframe", "noembed", "noframes", "script", "style"):
        for suffix in (' x', '/', ' /x', ' data-x=">"', ' x=a"b'):
            source = f'<{tag}>text</{tag}{suffix}>' + r'<style>*{tr\61nsform:translate(9px)}</style>'
            if not escaped_property_findings(source):
                failures.append(f"attributed/slashed {tag} end must not hide later CSS: {suffix}")
    for source in (
        r'<textarea>text</textarea data-x="><style>*{c\6flor:red}</style>">',
        r'<textarea>text</textarea!><style>*{c\6flor:red}</style></textarea>',
        r'<textarea>text</ textarea><style>*{c\6flor:red}</style></textarea>',
        r'<textarea>text</textarea x="><style>*{c\6flor:red}</style>',
    ):
        if escaped_property_findings(source):
            failures.append(f"text or closing-tag attribute data must remain inert: {source}")
    for source, rejects in (
        (r'<div></div data-x="><textarea>"><style>*{tr\61nsform:translate(9px)}</style>', True),
        (r'<div></div data-x="><style>*{c\6flor:red}</style>">', False),
    ):
        if bool(escaped_property_findings(source)) != rejects:
            failures.append(f"ordinary end-tag attribute data must not create markup: {source}")
    for ending in ('</ svg>', '</\tsvg>', '</1>', '</>'):
        source = r'<svg><g>' + ending + r'<textarea><style>*{tr\61nsform:translate(9px)}</style></textarea></g></svg>'
        if not escaped_property_findings(source):
            failures.append(f"invalid end-tag opener must not leave SVG namespace: {ending}")
    for tag in ("iframe", "textarea", "title", "plaintext"):
        source = rf'<math><{tag}><mtext><svg><style>* {{ tr\61nsform:translate(9px) }}</style></svg></mtext></{tag}></math>'
        if not escaped_property_findings(source):
            failures.append(f"MathML {tag} is not an HTML text-only element")
    for source, rejects in (
        (r'<math><mtext><textarea><style>*{c\6flor:red}</style></textarea></mtext></math>', False),
        (r'<math><annotation-xml encoding="text/html"><textarea><style>*{c\6flor:red}</style></textarea></annotation-xml></math>', False),
        (r'<math><annotation-xml><svg><style>*{tr\61nsform:translate(9px)}</style></svg></annotation-xml></math>', True),
        (r'<math><style>*{c\6flor:red}</style></math>', False),
    ):
        if bool(escaped_property_findings(source)) != rejects:
            failures.append(f"MathML integration context: {source}")
    for css in (
        r'--f\6fo:hover { color: red }',
        r'@media screen { --f\6fo:hover { color: red } }',
        r'@supports (display: block) { --f\6fo:hover { color: red } }',
        r'@layer a { --f\6fo:hover { color: red } }',
    ):
        if escaped_property_findings('<style>' + css + '</style>'):
            failures.append(f"escaped rule prelude must pass: {css}")
    for source in (
        r'<div style="--f\6fo: { a: 1; }"></div>',
        r'<style>body { --f\6fo: { a: 1; } }</style>',
        r'<style>@media screen { body { c\6flor:red } }</style>',
        r'<style>body { @media screen { --f\6fo: { a: 1; } } }</style>',
        r'<style>@font-face { font-f\61mily: x }</style>',
        r'<style>@position-try --fallback { t\6fp:10px }</style>',
        r'<style>@view-transition { n\61vigation:auto }</style>',
        r'<style>@font-feature-values Test { @styleset { f\6fo:1 } }</style>',
        r'<style>@function --f() { res\75lt:1px }</style>',

    ):
        if not escaped_property_findings(source):
            failures.append(f"escaped declaration must fail: {source}")

    # Count real token visits rather than wall time, which varies across CI.
    # Rewalking each nested block exceeds a linear allowance at these depths.
    class CountedTokens(list):
        def __init__(self, tokens):
            super().__init__(tokens)
            self.reads = 0

        def __getitem__(self, key):
            self.reads += 1
            return super().__getitem__(key)

    for depth in (256, 512):
        for declaration, expected in (("color:red", False), (r"c\6flor:red", True)):
            css = "a{" * depth + declaration + "}" * depth
            tokens = CountedTokens(property_scan._tokens(css))
            with patch.object(property_scan, "_tokens", return_value=tokens):
                actual = property_scan.has_escaped_property(css)
            if actual != expected:
                failures.append(f"nested CSS at depth {depth} has wrong declaration result")
            if tokens.reads > 40 * len(tokens):
                failures.append(f"nested CSS at depth {depth} revisits {tokens.reads} tokens for {len(tokens)} input tokens")
    return failures


def check_fixture_bytes(scratch: str) -> list[str]:
    # The CSS hex escape consumes one CRLF. Windows text-mode output must not
    # expand that existing CRLF into CRCRLF before a verifier reads the fixture.
    source = (ASSET_DIR / "example-waterfall.html").read_text(encoding="utf-8")
    declaration = next(css for label, _, css in ESCAPED_DECLARATIONS
                       if label == "CRLF-terminated escape")
    failures = []
    for where in ("head", "svg", "inline"):
        css = declaration if where == "inline" else "* { " + declaration + " }"
        expected = place(source, "waterfall", where, css)
        page = Path(scratch) / f"waterfall-crlf-bytes-{where}.html"
        write_fixture(page, expected)
        actual = page.read_bytes()
        if actual != expected.encode("utf-8") or declaration.encode("utf-8") not in actual:
            failures.append(f"fixture bytes: CRLF-terminated escape ({where}) changed during writing")
    return failures


ESCAPED_DIAGNOSTIC = "escaped CSS property names are unsupported"


def geometry_diagnostic(kind: str, where: str, css: str) -> str:
    if kind == "polar":
        return {"head": "CSS geometry properties", "svg": "unsupported SVG element <style>",
                "inline": "inline styles are forbidden"}[where]
    if kind == "steps":
        if where == "svg":
            return "<style> is unsupported"
        if where == "inline":
            return "carries style"
        return "CSS escapes are unsupported" if "\\" in css else "transform: stylesheet rule"
    if kind == "unit-grid":
        return "style attribute on" if where == "inline" else "CSS transform"
    if kind == "architecture-delta":
        return "CSS geometry overrides"
    if kind in ("arc-diagram", "box-plot", "git-graph"):
        if kind == "box-plot" and ".a\\62" in css:
            return "selector contains a backslash escape"
        return "positions a mark"
    if where == "inline":
        return "carries style"
    return ("CSS 'transform'" if kind in ("waterfall", "service-blueprint")
            else "CSS `transform`")


SIZE_DIAGNOSTICS = {
    "architecture-delta": "CSS geometry overrides",
    "box-plot": "positions a mark",
    "marimekko": "CSS `width`",
    "polar": "CSS selectors must not target",
    "service-blueprint": "can resize service-blueprint marks",
    "steps": "sets width",
    "unit-grid": "CSS width",
}


def guarded_diagnostic(kind: str, rule: str) -> str:
    if "width:" in rule:
        return SIZE_DIAGNOSTICS[kind]
    if kind == "polar":
        return "CSS visibility" if "display:" in rule else "CSS stylesheet loading"
    if kind == "arc-diagram":
        return "hides or resets" if "display:" in rule else "sets stroke or fill"
    if kind == "architecture-delta":
        return "CSS must not hide"
    return "hidden by display"


def check_escaped_properties(queue: CheckQueue) -> None:
    for kind in ESCAPED_PROPERTY_TYPES:
        example = sorted(ASSET_DIR.glob(f"example-{kind}*.html"))[0]
        source = example.read_text(encoding="utf-8")
        for label, passes, declaration in ESCAPED_DECLARATIONS:
            for where in ("head", "svg", "inline"):
                css = declaration if where == "inline" else "* { " + declaration + " }"
                # Box plot already refuses unquoted inline escapes, independently
                # of property position. Preserve that stronger existing contract.
                expected = passes and not (kind == "box-plot" and where == "inline"
                    and label in ("unquoted escape data", "escape in a comment",
                                  "escape in an escaped URL function", "escaped punctuation in data",
                                  "escaped declaration in custom block data"))
                queue.add(kind, place(source, kind, where, css), expect(
                    expected, f"{kind}: {label} ({where})",
                    "backslash escape" if passes and not expected else ESCAPED_DIAGNOSTIC))
        for label, passes, where, css in (
            ("nested escaped property", False, "head", r"@media screen { * { tr\61nsform: translate(9px) } }"),
            ("escaped property in a nested rule", False, "head", r"* { &:hover { tr\61nsform: translate(9px) } }"),
            ("escaped property after an unquoted URL", False, "head", r"* { --a: url(a'b); tr\61nsform: translate(9px); --b: 'x' }"),
            ("escaped property in SVG CDATA", False, "svg", r"<![CDATA[* { tr\61nsform: translate(9px) }]]>"),
            ("SVG markup comments around CSS comments", False, "svg", r"<!-- /* -->* { tr\61nsform: translate(9px) }<!-- */ -->"),
            ("SVG CDATA references stay literal", True, "svg", r"<![CDATA[* { tr&#92;61nsform: translate(9px) }]]>"),
            ("a quoted escaped property in SVG CDATA", True, "svg", r"<![CDATA[* { --notes: 'tr\61nsform:9px' }]]>"),
            ("escaped selector", True, "head", r".esc\61ped { --notes: 1 }"),
            ("escaped pseudo-class selector", True, "head", r"\62 ody:hover { --notes: 1 }"),
            ("escaped string in selector", True, "head", r"body[data-note='tr\61nsform:9px'] { --notes: 1 }"),
            ("raw character reference in head", True, "head", r"* { tr&#92;61nsform: translate(9px) }"),
            ("decoded escape in SVG", False, "svg", r"* { tr&#92;61nsform: translate(9px) }"),
            ("decoded escape inline", False, "inline", r"tr&#92;61nsform: translate(9px)"),
        ):
            # Box plot already rejects any escaped selector.
            expected = passes and not (kind == "box-plot" and label in
                ("escaped selector", "escaped pseudo-class selector", "escaped string in selector"))
            queue.add(kind, place(source, kind, where, css), expect(
                expected, f"{kind}: {label}",
                "selector contains a backslash escape" if passes and not expected else ESCAPED_DIAGNOSTIC))


def check_review_cli(queue: CheckQueue) -> None:
    source = (ASSET_DIR / "example-bump.html").read_text(encoding="utf-8")
    cases = (
        ("textarea text is not CSS", True, r'<textarea><style>* { c\6flor:red }</style></textarea>'),
        ("escaped rule prelude is not a declaration", True, r'<style>--f\6fo:hover { color:red }</style>'),
        ("escaped prelude in a rule-list group", True,
         r'<style>@media screen { --f\6fo:hover { color:red } }</style>'),
        ("live CSS after text-only data", False,
         r'<textarea><style>* { c\6flor:red }</style></textarea><style>* { tr\61nsform:translate(9px) }</style>'),
    )
    for label, passes, fragment in cases:
        queue.add("bump", source.replace('</body>', fragment + '</body>', 1), expect(
            passes, f"bump CLI: {label}",
            None if passes else ESCAPED_DIAGNOSTIC))


def main() -> int:
    failures: list[str] = check_property_contexts() + check_review_regressions()
    with tempfile.TemporaryDirectory() as scratch:
        skipped = "OK slopegraph: no slopegraph found to check (1 file(s) skipped as out of scope)"
        if verified_one("slopegraph", Path(scratch) / "empty.html", skipped):
            failures.append("a skipped diagram was counted as verified")
        queue = CheckQueue(scratch)
        check_review_cli(queue)
        failures.extend(queue.run())
        failures.extend(check_fixture_bytes(scratch))
        check_escaped_properties(queue)
        failures.extend(queue.run())
        bare: dict[str, bool] = {}
        for kind in TYPES:
            example = sorted(ASSET_DIR.glob(f"example-{kind}*.html"))[0]
            source = example.read_text(encoding="utf-8")
            for label, passes, where, css in CASES:
                # Polar and steps refuse any inline style or <svg> stylesheet in the chart,
                # and unit grid any inline style on a cell.
                passes = passes and not (kind in ("polar", "steps") and where != "head")
                passes = passes and not (kind == "unit-grid" and where == "inline")
                queue.add(kind, place(source, kind, where, css),
                          expect(passes, f"{kind}: {label}", geometry_diagnostic(kind, where, css)))
            attribute = MARKS[kind][1]

            def record_bare(result, kind=kind):
                errors = expect(kind not in SIZE_DIAGNOSTICS, f"{kind}: bare selector",
                                SIZE_DIAGNOSTICS.get(kind))(result)
                if errors:
                    return errors
                bare[kind] = result.returncode == 0
                return []

            queue.add(kind, place(source, kind, "head", BARE_RULE.format(a=attribute)), record_bare)
            for label, rule in SELECTOR_RULES:
                # Judged after the bare rule above, which was queued first.
                diagnostic = SIZE_DIAGNOSTICS.get(kind)
                if kind == "steps" and "data-q=" in rule:
                    diagnostic = "unsupported stylesheet structure"

                def like_bare(result, kind=kind, label=label, attribute=attribute, diagnostic=diagnostic):
                    if kind not in bare:
                        return [f"{kind}: no valid baseline for [{attribute}]"]
                    return expect(bare[kind], f"{kind}: {label}", diagnostic)(result)

                queue.add(kind, place(source, kind, "head", rule.format(a=attribute)), like_bare)
        for kind, rules in GUARDED_RULES.items():
            source = sorted(ASSET_DIR.glob(f"example-{kind}*.html"))[0].read_text(encoding="utf-8")
            for rule in rules:
                for label, wrapper in (("bare", "{rule}"), *WRAPPERS):
                    queue.add(kind, place(source, kind, "head", wrapper.format(rule=rule)),
                              expect(False, f"{kind}: {rule} ({label})", guarded_diagnostic(kind, rule)))
        source = sorted(ASSET_DIR.glob("example-marimekko*.html"))[0].read_text(encoding="utf-8")
        for rule, prop in MARIMEKKO_SELECTOR_CASES:
            queue.add("marimekko", place(source, "marimekko", "head", rule),
                      expect(False, f"marimekko: {rule}", f"CSS `{prop}`"))
        failures.extend(queue.run())
    for failure in failures:
        print(f"FAIL: {failure}")
    if failures:
        return 1
    print(f"OK CSS string scan: {len(TYPES)} verifier(s), {len(CASES)} case(s) and "
          f"{len(SELECTOR_RULES)} quoted-selector rule(s) each, {len(MARIMEKKO_SELECTOR_CASES)} "
          f"marimekko segment selector(s), {sum(map(len, GUARDED_RULES.values()))} guarded rule(s) "
          f"behind comment delimiters, escaped property checks across {len(ESCAPED_PROPERTY_TYPES)} verifiers, both polarities")
    return 0


if __name__ == "__main__":
    sys.exit(main())
