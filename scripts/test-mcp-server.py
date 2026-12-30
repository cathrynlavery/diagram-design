#!/usr/bin/env python3
"""Drive the packaged MCP server over real stdio, the way an MCP app does."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "skills/diagram-design/scripts/mcp_server.py"
EXAMPLE = ROOT / "skills/diagram-design/assets/example-architecture.html"
HAS_PLAYWRIGHT = importlib.util.find_spec("playwright") is not None

BROKEN = """<!DOCTYPE html><html><body>
<svg viewBox="0 0 400 200" role="img" aria-labelledby="t-title t-desc" xmlns="http://www.w3.org/2000/svg">
<title id="t-title">T</title><desc id="t-desc">T.</desc>
<rect x="20" y="20" width="80" height="48" fill="#fff" stroke="#2d3142"/><text x="60" y="44">Web</text>
<rect x="200" y="120" width="80" height="48" fill="#fff" stroke="#2d3142"/><text x="240" y="144">Orders</text>
<line x1="100" y1="44" x2="200" y2="144" stroke="#4f5d75" marker-end="url(#a)"/>
</svg></body></html>
"""


def session(*messages: dict) -> list[dict]:
    """Send messages in one server run and return every reply, in order."""
    lines = "".join(json.dumps(message) + "\n" for message in messages)
    result = subprocess.run(
        [sys.executable, str(SERVER)], input=lines, capture_output=True, text=True, timeout=180, check=False
    )
    if result.returncode != 0:
        raise AssertionError(f"server exited {result.returncode}: {result.stderr}")
    # Every stdout line must be protocol JSON; a stray print would break the client.
    return [json.loads(line) for line in result.stdout.splitlines()]


def call(ident: int, name: str, arguments: dict) -> dict:
    return {"jsonrpc": "2.0", "id": ident, "method": "tools/call", "params": {"name": name, "arguments": arguments}}


def text_of(reply: dict) -> str:
    return "\n".join(item["text"] for item in reply["result"]["content"] if item["type"] == "text")


def main() -> int:
    failures: list[str] = []

    def expect(label: str, ok: bool, detail: object = "") -> None:
        if ok:
            print(f"OK: {label}")
        else:
            failures.append(f"{label}: {detail}")

    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}
    old = dict(init, id=2, params=dict(init["params"], protocolVersion="2024-11-05"))
    future = dict(init, id=3, params=dict(init["params"], protocolVersion="2099-01-01"))
    replies = session(
        init, {"jsonrpc": "2.0", "method": "notifications/initialized"}, old, future,
        {"jsonrpc": "2.0", "id": 4, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 5, "method": "ping"},
        {"jsonrpc": "2.0", "id": 6, "method": "resources/list"},
        call(7, "draw", {}),
    )
    by_id = {reply["id"]: reply for reply in replies}
    expect("notification gets no reply", [r["id"] for r in replies] == [1, 2, 3, 4, 5, 6, 7], replies)
    expect("initialize names the server and offers tools",
           by_id[1]["result"]["serverInfo"]["name"] == "diagram-design"
           and by_id[1]["result"]["capabilities"] == {"tools": {}}, by_id[1])
    expect("a supported older protocol version is echoed", by_id[2]["result"]["protocolVersion"] == "2024-11-05")
    expect("an unknown protocol version gets the newest", by_id[3]["result"]["protocolVersion"] == "2025-06-18")
    expect("tools/list offers check, render and export",
           [tool["name"] for tool in by_id[4]["result"]["tools"]] == ["check", "render", "export"], by_id[4])
    export_schema = by_id[4]["result"]["tools"][2]["inputSchema"]
    pdf_source = (SERVER.parent / "export_pdf.py").read_text(encoding="utf-8")
    pdf_sizes_block = re.search(r"PAGE_SIZES[^=]*=\s*\{(.*?)\}", pdf_source, re.DOTALL)
    pdf_sizes = re.findall(r'"([a-z0-9]+)"\s*:', pdf_sizes_block.group(1)) if pdf_sizes_block else []
    expect("export tool exposes the SVG and PDF options as optional inputs",
           set(export_schema["properties"]) == {"path", "format", "systemFonts", "pageSize", "fullPage"}
           and export_schema["required"] == ["path", "format"], export_schema)
    expect("export page sizes match export_pdf.PAGE_SIZES",
           export_schema["properties"]["pageSize"]["enum"] == pdf_sizes == ["a4", "a3", "letter"],
           (export_schema["properties"]["pageSize"], pdf_sizes))
    expect("check advertises problem-investigation topology",
           "problem-investigation" in by_id[4]["result"]["tools"][0]["description"], by_id[4])
    expect("ping answers", by_id[5].get("result") == {}, by_id[5])
    expect("unknown method is -32601", by_id[6].get("error", {}).get("code") == -32601, by_id[6])
    expect("unknown tool is -32602", by_id[7].get("error", {}).get("code") == -32602, by_id[7])

    # Wrongly typed values are errors for that one call; the server keeps answering.
    replies = session(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": []},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": ["check"]}},
        call(3, "export", {"path": str(EXAMPLE), "format": []}),
        call(4, "check", {"path": 7}),
        {"jsonrpc": "2.0", "id": 5, "method": "initialize", "params": "x"},
        {"jsonrpc": "2.0", "id": 6, "method": "ping"},
    )
    by_id = {reply["id"]: reply for reply in replies}
    expect("non-object params and a list tool name are -32602",
           by_id[1]["error"]["code"] == -32602 and by_id[2]["error"]["code"] == -32602, replies)
    expect("wrongly typed arguments are tool errors",
           by_id[3]["result"]["isError"] and by_id[4]["result"]["isError"], replies)
    expect("the server still answers after bad requests",
           "result" in by_id[5] and by_id[6].get("result") == {}, replies)

    hostile = "{not json\n[]\n" + '{"jsonrpc":"2.0","id":1,"method":"ping","params":' + "9" * 5000 + "}\n" \
        + "[" * 5000 + "]" * 5000 + "\n" + '{"jsonrpc":"2.0","id":2,"method":"ping"}\n'
    raw = subprocess.run([sys.executable, str(SERVER)], input=hostile, capture_output=True,
                         text=True, timeout=60, check=False)
    replies = [json.loads(line) for line in raw.stdout.splitlines()]
    codes = [reply.get("error", {}).get("code") for reply in replies]
    expect("bad JSON and non-objects get protocol errors", codes[:2] == [-32700, -32600], raw.stdout[:500])
    expect("a huge number and deep nesting do not stop the server",
           len(replies) == 5 and replies[-1] == {"jsonrpc": "2.0", "id": 2, "result": {}}, raw.stdout[-500:])

    with tempfile.TemporaryDirectory() as scratch:
        broken = Path(scratch) / "broken.html"
        broken.write_text(BROKEN, encoding="utf-8")
        copy = Path(scratch) / "copy.html"
        shutil.copy(EXAMPLE, copy)
        options_copy = Path(scratch) / "options.html"
        shutil.copy(EXAMPLE, options_copy)
        note = Path(scratch) / "notes.txt"
        note.write_text("not a diagram", encoding="utf-8")

        replies = session(
            call(1, "check", {"path": str(EXAMPLE)}),
            call(2, "check", {"path": str(broken)}),
            call(3, "check", {"path": str(note)}),
            call(4, "check", {"path": str(Path(scratch) / "missing.html")}),
            call(5, "check", {}),
            call(6, "export", {"path": str(copy), "format": "svg"}),
            call(7, "export", {"path": str(copy), "format": "gif"}),
            call(8, "render", {"path": str(copy), "scale": 9}),
            call(9, "export", {"path": str(options_copy), "format": "svg", "systemFonts": True}),
            call(10, "export", {"path": str(options_copy), "format": "svg", "systemFonts": "yes"}),
            call(11, "export", {"path": str(options_copy), "format": "png", "systemFonts": True}),
            call(12, "export", {"path": str(options_copy), "format": "pdf", "pageSize": "poster"}),
            call(13, "export", {"path": str(options_copy), "format": "png", "pageSize": "a4"}),
            call(14, "export", {"path": str(options_copy), "format": "svg", "fullPage": True}),
            call(15, "export", {"path": str(options_copy), "format": "pdf", "fullPage": 1}),
        )
        by_id = {reply["id"]: reply for reply in replies}
        expect("a shipped example checks clean",
               text_of(by_id[1]) == "0 problem(s) in example-architecture.html"
               and by_id[1]["result"]["isError"] is False, by_id[1])
        broken_text = text_of(by_id[2])
        expect("findings name the parts and the fix",
               "1 problem(s) in broken.html" in broken_text
               and "has a diagonal segment 100,44 -> 200,144" in broken_text
               and broken_text.endswith("Fix each problem as it says, then call check again."), broken_text)
        expect("a finding is a result, not a tool error", by_id[2]["result"]["isError"] is False)
        for ident, needle in ((3, "is not an .html file"), (4, "does not exist"), (5, "path is required"),
                              (7, "format must be svg, png or pdf"), (8, "scale must be a number from 1 to 4")):
            reply = by_id[ident]
            expect(f"bad input {ident} is a tool error",
                   reply["result"]["isError"] is True and needle in text_of(reply), reply)
        # The gallery page is refused for render and every export format: its first SVG is a menu icon.
        gallery = ROOT / "skills/diagram-design/assets/index.html"
        refusals = session(call(1, "render", {"path": str(gallery)}),
                           *(call(i, "export", {"path": str(gallery), "format": f})
                             for i, f in ((2, "svg"), (3, "png"), (4, "pdf"))))
        expect("the gallery page is refused for render and export",
               all(r["result"]["isError"] and "pick a specific diagram file" in text_of(r) for r in refusals)
               and not (gallery.parent / "index.png").exists(), refusals)
        # A non-ASCII path survives the stdio round trip.
        accented = Path(scratch) / "café.html"
        shutil.copy(EXAMPLE, accented)
        replies_utf8 = session(call(1, "check", {"path": str(accented)}))
        expect("a non-ASCII path is read", "0 problem(s) in café.html" in text_of(replies_utf8[0]), replies_utf8)
        # A symlink at the output name is replaced, never written through.
        if os.name != "nt":
            elsewhere = Path(scratch) / "elsewhere.svg"
            elsewhere.write_text("keep", encoding="utf-8")
            target = accented.with_suffix(".svg")
            target.symlink_to(elsewhere)
            session(call(1, "export", {"path": str(accented), "format": "svg"}))
            expect("export does not write through a symlink",
                   elsewhere.read_text(encoding="utf-8") == "keep" and not target.is_symlink()
                   and target.read_text(encoding="utf-8").lstrip().startswith("<"), target)
            expect("export leaves no staging file", not list(Path(scratch).glob(".diagram-design-*")))
        svg = copy.with_suffix(".svg")
        expect("export writes the SVG beside its source",
               text_of(by_id[6]) == f"Wrote {svg.resolve()}" and svg.read_text(encoding="utf-8").lstrip().startswith("<"),
               by_id[6])
        expect("default SVG export keeps the Google Fonts import",
               "fonts.googleapis.com" in svg.read_text(encoding="utf-8"), svg)
        options_svg = options_copy.with_suffix(".svg")
        options_text = options_svg.read_text(encoding="utf-8") if options_svg.is_file() else ""
        expect("SVG export with systemFonts omits the web-font request",
               text_of(by_id[9]) == f"Wrote {options_svg.resolve()}"
               and options_text.lstrip().startswith("<?xml")
               and "fonts.googleapis.com" not in options_text, by_id[9])
        for ident, needle in (
            (10, "systemFonts must be true or false"),
            (11, "systemFonts applies only to format svg"),
            (12, "pageSize must be a4, a3 or letter"),
            (13, "pageSize and fullPage apply only to format pdf"),
            (14, "pageSize and fullPage apply only to format pdf"),
            (15, "fullPage must be true or false"),
        ):
            reply = by_id[ident]
            expect(f"invalid export option {ident} is a tool error",
                   reply["result"]["isError"] is True and needle in text_of(reply), reply)
        expect("rejected export options write nothing",
               not options_copy.with_suffix(".png").exists() and not options_copy.with_suffix(".pdf").exists())

        no_svg = Path(scratch) / "no-svg.html"
        no_svg.write_text("<!DOCTYPE html><html><body><p>No diagram.</p></body></html>", encoding="utf-8")
        replies = session(
            call(1, "render", {"path": str(copy)}),
            call(2, "export", {"path": str(copy), "format": "png"}),
            call(3, "export", {"path": str(copy), "format": "pdf"}),
            call(4, "export", {"path": str(no_svg), "format": "pdf"}),
            call(5, "export", {"path": str(broken), "format": "svg"}),
            {"jsonrpc": "2.0", "id": 6, "method": "ping"},
        )
        render, png, pdf, refused, refused_geometry, ping = replies
        # The checks run before the write: a file that fails them is refused, and
        # nothing is left on disk. Exporting it would ship the defect.
        expect("an export refuses a file that fails the checks",
               refused["result"]["isError"] is True
               and "fails 1 check(s), so nothing was exported" in text_of(refused)
               and "needs at least one accessible" in text_of(refused), refused)
        expect("a refused export writes nothing",
               not no_svg.with_suffix(".pdf").exists())
        expect("an export refuses a file that fails verify_geometry",
               refused_geometry["result"]["isError"] is True
               and "fails 1 check(s), so nothing was exported" in text_of(refused_geometry)
               and "has a diagonal segment 100,44 -> 200,144" in text_of(refused_geometry), refused_geometry)
        expect("a geometry-refused export writes nothing",
               not broken.with_suffix(".svg").exists())
        expect("the server answers after a refused export", ping.get("result") == {}, replies)
        if HAS_PLAYWRIGHT:
            images = [item for item in render["result"]["content"] if item["type"] == "image"]
            expect("render returns a PNG picture",
                   render["result"]["isError"] is False and len(images) == 1
                   and images[0]["mimeType"] == "image/png" and images[0]["data"].startswith("iVBORw0KGgo"), render)
            expect("export writes the PNG beside its source",
                   png["result"]["isError"] is False and copy.with_suffix(".png").read_bytes()[:4] == b"\x89PNG", png)
            expect("export writes the PDF beside its source",
                   pdf["result"]["isError"] is False and copy.with_suffix(".pdf").read_bytes()[:5] == b"%PDF-", pdf)
            pdf_options = session(
                call(1, "export", {"path": str(options_copy), "format": "pdf", "pageSize": "a4", "fullPage": True})
            )
            expect("PDF export honors pageSize and fullPage",
                   pdf_options[0]["result"]["isError"] is False
                   and text_of(pdf_options[0]) == f"Wrote {options_copy.with_suffix('.pdf').resolve()}"
                   and options_copy.with_suffix(".pdf").read_bytes()[:5] == b"%PDF-", pdf_options[0])
        else:
            for label, reply in (("render", render), ("png export", png), ("pdf export", pdf)):
                expect(f"{label} without Playwright says how to install it",
                       reply["result"]["isError"] is True and "pip install playwright" in text_of(reply), reply)

    if failures:
        print("\nFAILURES:")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("All MCP server tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
