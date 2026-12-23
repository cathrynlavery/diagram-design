#!/usr/bin/env python3
"""Run the diagram-design checks and exports as an MCP server, with no third-party deps.

An MCP app (Claude Desktop, Claude Code, Cursor) starts this script and talks to
it over stdin and stdout. It never writes the diagram for the agent: the agent
still writes the HTML from the type guides. The server gives it three actions on
a file it has written:

* check: run self_check.py and verify_geometry.py and return every finding.
  Each one names the parts, the measured gap or overlap, and the move that
  fixes it, so the agent can fix the file without looking at a picture.
* render: rasterize the diagram to a scratch PNG and return the picture, for
  the render-and-look step. Needs Playwright.
* export: write <name>.svg, .png or .pdf next to the HTML file. SVG needs
  nothing else and accepts systemFonts; PDF accepts pageSize and fullPage.
  PNG and PDF need Playwright.

Only .html and .htm files are read, and export writes only beside its source.

    python3 <skill-dir>/scripts/mcp_server.py

Messages are newline-delimited JSON-RPC 2.0 (MCP stdio transport).
"""

from __future__ import annotations

import base64
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
SERVER_INFO = {"name": "diagram-design", "version": "1.0.0"}
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
PLAYWRIGHT_HINT = (
    "this needs Playwright: run `python3 -m pip install playwright` and "
    "`python3 -m playwright install chromium`, then try again"
)
INSTRUCTIONS = (
    "diagram-design checks and exports diagrams you write as HTML/SVG with the diagram-design "
    "skill. After writing or editing a diagram file, call check with its path and fix every "
    "finding as the message says, then call check again until it reports 0 problems. Call "
    "render to look at the result. Call export only when the user asks for an SVG, PNG or PDF."
)

PATH_SCHEMA = {"type": "string", "description": "Absolute path to the diagram .html file"}
# Keep in step with PAGE_SIZES in export_pdf.py; test-mcp-server.py compares both.
PDF_PAGE_SIZES = ("a4", "a3", "letter")
TOOLS = [
    {
        "name": "check",
        "description": (
            "Check a diagram HTML file: accessible SVG, single-file safety, text that fits its box, "
            "content inside the viewBox, overlapping boxes, arrows through boxes, clipped labels, "
            "crowded ports, and problem-investigation question dependencies. Each problem names the "
            "parts and says what to move and by how many px. "
            "Fix them all and check again until it reports 0 problems."
        ),
        "inputSchema": {"type": "object", "properties": {"path": PATH_SCHEMA}, "required": ["path"]},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "render",
        "description": (
            "Rasterize the diagram to a PNG preview at real size and return the picture, so you can "
            "look for what the checks cannot see. Writes only to a temporary folder. The browser loads "
            "the fonts the diagram links."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": PATH_SCHEMA,
                "scale": {"type": "number", "minimum": 1, "maximum": 4, "default": 1,
                          "description": "Device pixels per viewBox unit"},
            },
            "required": ["path"],
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": True},
    },
    {
        "name": "export",
        "description": (
            "Export the diagram (the <svg> only) to <name>.svg, <name>.png (2x) or <name>.pdf next to "
            "the HTML file, replacing a file of that name. Refused while check reports any problem. "
            "SVG takes systemFonts to omit web fonts; PDF takes pageSize (a4, a3 or letter) and "
            "fullPage for the editorial layout. Only when the user asks for an export."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": PATH_SCHEMA,
                "format": {"type": "string", "enum": ["svg", "png", "pdf"]},
                "systemFonts": {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        "SVG only: omit the Google Fonts @import and @font-face rules so the file "
                        "makes no network request"
                    ),
                },
                "pageSize": {
                    "type": "string",
                    "enum": list(PDF_PAGE_SIZES),
                    "description": (
                        "PDF only: fit the diagram on a landscape sheet (a4, a3 or letter) with 10 mm margins"
                    ),
                },
                "fullPage": {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        "PDF only: keep the editorial header, summary cards and footer instead of "
                        "the diagram-only SVG"
                    ),
                },
            },
            "required": ["path", "format"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": True},
    },
]


class ToolError(Exception):
    """A problem to report back to the agent as a failed tool call."""


def load(name: str):
    """Import a sibling script as a module, without putting the folder on sys.path."""
    spec = importlib.util.spec_from_file_location(f"diagram_design_{name}", SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def diagram_path(arguments: dict) -> Path:
    raw = arguments.get("path")
    if not isinstance(raw, str) or not raw.strip():
        raise ToolError("path is required: the absolute path to a diagram .html file")
    path = Path(raw).expanduser()
    if path.suffix.lower() not in {".html", ".htm"}:
        raise ToolError(f"{path} is not an .html file; pass the diagram HTML the skill wrote")
    if not path.is_file():
        raise ToolError(f"{path} does not exist")
    return path.resolve()


def check(arguments: dict) -> list[dict]:
    path = diagram_path(arguments)
    try:
        problems = load("self_check").verify(path) + load("verify_geometry").check(path)
    except (OSError, UnicodeError) as exc:
        raise ToolError(f"cannot read {path}: {exc}") from None
    lines = [f"{len(problems)} problem(s) in {path.name}"] + [f"- {problem}" for problem in problems]
    if problems:
        lines.append("Fix each problem as it says, then call check again.")
    return [{"type": "text", "text": "\n".join(lines)}]


def single_diagram(path: Path) -> Path:
    """Refuse the gallery page: its first SVG is a menu icon, not a diagram (the exporters refuse it too)."""
    if path.name == "index.html" and path.parent.name == "assets":
        raise ToolError("that is the gallery (assets/index.html); pick a specific diagram file")
    return path


def playwright_module(name: str):
    try:
        return load(name)
    except ImportError:
        raise ToolError(PLAYWRIGHT_HINT) from None


def run_browser(action, *args, **kwargs) -> None:
    said = io.StringIO()
    try:
        with contextlib.redirect_stderr(said):
            action(*args, **kwargs)
    except SystemExit:  # the PDF exporter prints why it refused, then exits
        raise ToolError(said.getvalue().strip() or "the export refused this file") from None
    except Exception as exc:  # Playwright raises its own types, and a missing browser is one of them
        message = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
        if "Executable doesn't exist" in str(exc) or "playwright install" in str(exc):
            raise ToolError(PLAYWRIGHT_HINT) from None
        raise ToolError(f"the browser could not draw the diagram: {message}") from None
    finally:
        sys.stderr.write(said.getvalue())


def render(arguments: dict) -> list[dict]:
    path = single_diagram(diagram_path(arguments))
    scale = arguments.get("scale", 1)
    if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not 1 <= scale <= 4:
        raise ToolError("scale must be a number from 1 to 4")
    export_png = playwright_module("export_png")
    with tempfile.TemporaryDirectory(prefix="diagram-design-") as scratch:
        png = Path(scratch) / "preview.png"
        run_browser(export_png.rasterize, path, png, float(scale))
        data = base64.b64encode(png.read_bytes()).decode("ascii")
    return [
        {"type": "text", "text": f"Preview of {path.name} at scale {scale:g}. Not an export."},
        {"type": "image", "data": data, "mimeType": "image/png"},
    ]


def export(arguments: dict) -> list[dict]:
    path = single_diagram(diagram_path(arguments))
    fmt = arguments.get("format")
    if not isinstance(fmt, str) or fmt not in {"svg", "png", "pdf"}:
        raise ToolError("format must be svg, png or pdf")
    system_fonts = arguments.get("systemFonts", False)
    if not isinstance(system_fonts, bool):
        raise ToolError("systemFonts must be true or false")
    page_size = arguments.get("pageSize")
    if page_size is not None and (not isinstance(page_size, str) or page_size not in PDF_PAGE_SIZES):
        raise ToolError("pageSize must be a4, a3 or letter")
    full_page = arguments.get("fullPage", False)
    if not isinstance(full_page, bool):
        raise ToolError("fullPage must be true or false")
    if fmt != "svg" and system_fonts:
        raise ToolError("systemFonts applies only to format svg")
    if fmt != "pdf" and (page_size is not None or full_page):
        raise ToolError("pageSize and fullPage apply only to format pdf")
    # The checks are the skill's contract; exporting a file that fails them now
    # would ship the defect instead of reporting it, so refuse before writing.
    problems = load("self_check").verify(path) + load("verify_geometry").check(path)
    if problems:
        raise ToolError(
            f"{path.name} fails {len(problems)} check(s), so nothing was exported:\n"
            + "\n".join(f"- {problem}" for problem in problems)
            + "\nFix them as each says, then export again."
        )
    out = path.with_suffix(f".{fmt}")
    if out.is_dir():
        raise ToolError(f"{out} is a folder; move it before exporting")
    # Write into a private, unpredictable folder beside the source (mkdtemp, mode 0700), then
    # swap the file in. Nobody else can plant a link at the staging path, and os.replace swaps
    # the directory entry itself, so a symlink at the output name is replaced, never followed.
    with tempfile.TemporaryDirectory(prefix=".diagram-design-", dir=out.parent) as private:
        staged = Path(private) / f"export{out.suffix}"  # exporters read the format from the suffix
        if fmt == "svg":
            errors = io.StringIO()
            argv = [str(path), str(staged)]
            if system_fonts:
                argv.append("--system-fonts")
            with contextlib.redirect_stderr(errors):
                code = load("export_svg").main(argv)
            if code:
                raise ToolError(errors.getvalue().strip() or f"SVG export failed with code {code}")
        elif fmt == "png":
            run_browser(playwright_module("export_png").rasterize, path, staged, 2.0)
        else:
            run_browser(
                playwright_module("export_pdf").export_pdf,
                path,
                staged,
                page_size=page_size,
                full_page=full_page,
            )
        os.replace(staged, out)
    return [{"type": "text", "text": f"Wrote {out}"}]


HANDLERS = {"check": check, "render": render, "export": export}


def call_tool(params: object) -> dict:
    params = params if isinstance(params, dict) else {}
    name = params.get("name")
    arguments = params.get("arguments")
    if not isinstance(name, str) or name not in HANDLERS:
        raise LookupError(f"unknown tool {name!r}")
    try:
        # stdout carries the protocol; anything a helper prints goes to stderr instead.
        with contextlib.redirect_stdout(sys.stderr):
            content = HANDLERS[name](arguments if isinstance(arguments, dict) else {})
    except ToolError as exc:
        return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    except (Exception, SystemExit) as exc:  # one bad call must not take down the other tools
        return {"content": [{"type": "text", "text": f"{name} failed: {type(exc).__name__}: {exc}"}], "isError": True}
    return {"content": content, "isError": False}


def respond(message: dict) -> dict | None:
    """Answer one JSON-RPC message; None for a notification."""
    method, ident = message.get("method"), message.get("id")
    if "id" not in message:
        return None  # notifications/initialized, notifications/cancelled, ...
    try:
        if method == "initialize":
            params = message.get("params")
            asked = params.get("protocolVersion") if isinstance(params, dict) else None
            result = {
                "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
                "instructions": INSTRUCTIONS,
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            result = call_tool(message.get("params"))
        else:
            return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": f"method not found: {method}"}}
    except LookupError as exc:
        return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32602, "message": str(exc)}}
    return {"jsonrpc": "2.0", "id": ident, "result": result}


def serve(stdin=sys.stdin, stdout=sys.stdout) -> None:
    for line in stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except (ValueError, RecursionError) as exc:  # bad JSON, a huge number, or deep nesting
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"parse error: {exc}"}}
        else:
            if not isinstance(message, dict):
                reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "expected an object"}}
            else:
                try:
                    reply = respond(message)
                except (Exception, RecursionError) as exc:  # one message must never stop the server
                    ident = message.get("id") if isinstance(message.get("id"), (str, int)) else None
                    reply = {"jsonrpc": "2.0", "id": ident, "error": {"code": -32603, "message": f"internal error: {exc}"}}
        if reply is not None:
            stdout.write(json.dumps(reply) + "\n")
            stdout.flush()


if __name__ == "__main__":
    # MCP stdio is UTF-8 whatever the console code page, so a path like café.html survives on Windows.
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    serve()
