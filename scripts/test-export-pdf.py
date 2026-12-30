#!/usr/bin/env python3
"""Deterministic tests for the packaged vector PDF exporter.

Drives ``skills/diagram-design/scripts/export_pdf.py`` against shipped diagrams
and local fixtures:

- static structural anchors (stalled-load cancellation, ?motion=static, no bare except);
- CLI validation (missing input, gallery refusal, missing/invalid viewBox exit 2);
- exact viewBox-sized single-page vector PDF output on light, dark, and animated diagrams,
  including the animated diagram's final-step labels and a broken-controller refusal;
- landscape sheet sizing (--page-size a4) and --full-page editorial wrapper capture;
- stalled stylesheet cancellation via window.stop() with fallback typography warning.

Requires Playwright (and Chromium); skips browser cases otherwise, matching
``scripts/test-export-wait.py``.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXPORT_PDF = ROOT / "skills/diagram-design/scripts/export_pdf.py"
ASSETS = ROOT / "skills/diagram-design/assets"

FAST_IDLE_TIMEOUT_MS = 1_500
FAST_SETTLE_MS = 150
STALL_HOLD_SECONDS = 30
FALLBACK_BUDGET_SECONDS = 15.0
WARNING_ANCHOR = "fallback typography"


def check_source_anchors() -> None:
    source = EXPORT_PDF.read_text(encoding="utf-8")
    for anchor in (
        "except PlaywrightTimeoutError:",
        'page.evaluate("window.stop()")',
        "NETWORK_IDLE_TIMEOUT_MS = 15_000",
        "?motion=static",
        "document.fonts.ready",
        "[data-motion-root]",
        "print_background=True",
    ):
        if anchor not in source:
            raise AssertionError(f"export_pdf.py missing required anchor {anchor!r}")
    if "except Exception" in source or "except:" in source:
        raise AssertionError("export_pdf.py must not swallow non-timeout errors")
    print("OK: source anchors verified")


def parse_pdf_mediaboxes(pdf_bytes: bytes) -> list[tuple[float, float, float, float]]:
    if not pdf_bytes.startswith(b"%PDF-"):
        raise AssertionError("output does not start with %PDF- header")
    boxes: list[tuple[float, float, float, float]] = []
    for match in re.finditer(
        rb"/MediaBox\s*\[\s*([0-9.+-]+)\s+([0-9.+-]+)\s+([0-9.+-]+)\s+([0-9.+-]+)\s*\]",
        pdf_bytes,
    ):
        boxes.append(tuple(float(v) for v in match.groups()))  # type: ignore[arg-type]
    return boxes


def pdf_has_vector_content(pdf_bytes: bytes) -> bool:
    """Confirm at least one Flate-compressed content stream contains PDF drawing/text ops."""
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf_bytes, re.DOTALL):
        raw = match.group(1)
        try:
            decoded = zlib.decompress(raw)
        except zlib.error:
            decoded = raw
        if b"BT" in decoded or b" re" in decoded or b" m\n" in decoded:
            return True
    return False


def _iter_pdf_objects(pdf_bytes: bytes):
    """Yield ``(obj_num, dict_bytes, stream_or_none)`` for each body object."""
    position = 0
    while True:
        match = re.search(rb"(\d+)\s+0\s+obj", pdf_bytes[position:])
        if match is None:
            break
        cursor = position + match.end()
        while cursor < len(pdf_bytes) and pdf_bytes[cursor] in b" \r\n\t":
            cursor += 1
        if not pdf_bytes.startswith(b"<<", cursor):
            position = position + match.end()
            continue
        depth = 0
        end = cursor
        while end < len(pdf_bytes):
            if pdf_bytes.startswith(b"<<", end):
                depth += 1
                end += 2
                continue
            if pdf_bytes.startswith(b">>", end):
                depth -= 1
                end += 2
                if depth == 0:
                    break
                continue
            end += 1
        dict_bytes = pdf_bytes[cursor:end]
        cursor = end
        while cursor < len(pdf_bytes) and pdf_bytes[cursor] in b" \r\n\t":
            cursor += 1
        stream = None
        if pdf_bytes.startswith(b"stream", cursor):
            cursor += len(b"stream")
            if pdf_bytes.startswith(b"\r\n", cursor):
                cursor += 2
            elif pdf_bytes.startswith(b"\n", cursor):
                cursor += 1
            length_match = re.search(rb"/Length\s+(\d+)\b(?!\s+0\s+R)", dict_bytes)
            if length_match is None:
                endstream = pdf_bytes.find(b"endstream", cursor)
                raw = pdf_bytes[cursor:endstream]
                if raw.endswith(b"\r\n"):
                    raw = raw[:-2]
                elif raw.endswith(b"\n"):
                    raw = raw[:-1]
                cursor = endstream + len(b"endstream")
            else:
                length = int(length_match.group(1))
                raw = pdf_bytes[cursor : cursor + length]
                cursor += length
            try:
                stream = zlib.decompress(raw)
            except zlib.error:
                stream = raw
        yield int(match.group(1)), dict_bytes, stream
        position = cursor


def _decode_pdf_unicode(hex_text: bytes) -> str:
    raw = bytes.fromhex(hex_text.decode())
    if len(raw) == 1:
        return raw.decode("latin-1")
    if len(raw) % 2:
        raw = raw[:-1]
    return raw.decode("utf-16-be", "replace")


def _parse_tounicode(cmap: bytes) -> tuple[dict[int, str], int]:
    """Map glyph ids from a ToUnicode CMap, plus the source code width in bytes."""
    mapping: dict[int, str] = {}
    width = 1

    def remember(source: bytes, character: str) -> None:
        nonlocal width
        width = max(width, max(1, len(source) // 2))
        mapping[int(source, 16)] = character

    for block in re.finditer(rb"beginbfchar(.*?)endbfchar", cmap, re.DOTALL):
        for source, dest in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block.group(1)):
            remember(source, _decode_pdf_unicode(dest))
    for block in re.finditer(rb"beginbfrange(.*?)endbfrange", cmap, re.DOTALL):
        body = block.group(1)
        for source_start, _source_end, array in re.findall(
            rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*\[(.*?)\]",
            body,
            re.DOTALL,
        ):
            padded = len(source_start)
            for offset, dest in enumerate(re.findall(rb"<([0-9A-Fa-f]+)>", array)):
                glyph = int(source_start, 16) + offset
                remember(format(glyph, f"0{padded}X").encode(), _decode_pdf_unicode(dest))
        body = re.sub(
            rb"<[0-9A-Fa-f]+>\s*<[0-9A-Fa-f]+>\s*\[.*?\]",
            b"",
            body,
            flags=re.DOTALL,
        )
        for source_start, source_end, dest in re.findall(
            rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>",
            body,
        ):
            start, end = int(source_start, 16), int(source_end, 16)
            character = _decode_pdf_unicode(dest)
            padded = len(source_start)
            if len(character) != 1:
                remember(source_start, character)
                continue
            base = ord(character)
            for glyph in range(start, end + 1):
                remember(format(glyph, f"0{padded}X").encode(), chr(base + glyph - start))
    return mapping, width


def _decode_pdf_literal(body: bytes) -> str:
    output = bytearray()
    index = 0
    escapes = {ord("n"): b"\n", ord("r"): b"\r", ord("t"): b"\t", ord("b"): b"\b", ord("f"): b"\f", ord("("): b"(", ord(")"): b")", ord("\\"): b"\\"}
    while index < len(body):
        byte = body[index]
        if byte != 0x5C:
            output.append(byte)
            index += 1
            continue
        index += 1
        if index >= len(body):
            break
        escaped = body[index]
        if escaped in escapes:
            output.extend(escapes[escaped])
            index += 1
        elif 48 <= escaped <= 55:
            octal = bytearray((escaped,))
            index += 1
            for _ in range(2):
                if index < len(body) and 48 <= body[index] <= 55:
                    octal.append(body[index])
                    index += 1
                else:
                    break
            output.append(int(octal, 8) & 0xFF)
        elif escaped in (10, 13):
            index += 1
            if escaped == 13 and index < len(body) and body[index] == 10:
                index += 1
        else:
            output.append(escaped)
            index += 1
    return output.decode("utf-8", "replace")


def _decode_show_text(hex_body: bytes, mapping: dict[int, str], width: int) -> str:
    compact = re.sub(rb"\s+", b"", hex_body)
    if not compact:
        return ""
    if len(compact) % 2:
        compact = b"0" + compact
    raw = bytes.fromhex(compact.decode())
    step = width if width > 0 else 1
    if step > 1 and len(raw) % step:
        step = 1
    characters: list[str] = []
    for index in range(0, len(raw), step):
        glyph = raw[index : index + step]
        if len(glyph) < step:
            break
        characters.append(mapping.get(int.from_bytes(glyph, "big"), ""))
    return "".join(characters)


def _decode_content_stream(content: bytes, fonts: dict[str, tuple[dict[int, str], int]]) -> str:
    current: tuple[dict[int, str], int] | None = next(iter(fonts.values())) if len(fonts) == 1 else None
    pieces: list[str] = []
    show = re.compile(
        rb"/([A-Za-z0-9]+)\s+[0-9.]+\s+Tf"
        rb"|<([0-9A-Fa-f\s]*)>\s*Tj"
        rb"|\(((?:\\.|[^\\)])*)\)\s*Tj"
        rb"|\[(.*?)\]\s*TJ",
        re.DOTALL,
    )
    inner = re.compile(rb"<([0-9A-Fa-f\s]*)>|\(((?:\\.|[^\\)])*)\)")
    for match in show.finditer(content):
        font_name, hex_text, literal, array = match.groups()
        if font_name is not None:
            current = fonts.get(font_name.decode(), current)
            continue
        if current is None:
            continue
        mapping, width = current
        if hex_text is not None:
            pieces.append(_decode_show_text(hex_text, mapping, width))
        elif literal is not None:
            pieces.append(_decode_pdf_literal(literal))
        elif array is not None:
            for inner_hex, inner_literal in inner.findall(array):
                if inner_hex:
                    pieces.append(_decode_show_text(inner_hex, mapping, width))
                else:
                    pieces.append(_decode_pdf_literal(inner_literal))
    return "".join(pieces)


def pdf_text(pdf_bytes: bytes) -> str:
    """Extract shown text using each font's ToUnicode CMap.

    Chromium writes glyph ids rather than literal characters. This is the text
    half of the vector-stream check ``pdf_has_vector_content`` already applies
    to light and dark exports.
    """
    objects = {
        number: (dictionary, stream)
        for number, dictionary, stream in _iter_pdf_objects(pdf_bytes)
    }
    cmaps: dict[int, tuple[dict[int, str], int]] = {}
    for number, (_dictionary, stream) in objects.items():
        if stream and (b"beginbfchar" in stream or b"beginbfrange" in stream):
            cmaps[number] = _parse_tounicode(stream)
    font_cmaps: dict[int, tuple[dict[int, str], int]] = {}
    for number, (dictionary, _stream) in objects.items():
        link = re.search(rb"/ToUnicode\s+(\d+)\s+0\s+R", dictionary)
        if link and int(link.group(1)) in cmaps:
            font_cmaps[number] = cmaps[int(link.group(1))]
    chunks: list[str] = []
    for dictionary, _stream in objects.values():
        array = re.search(rb"/Contents\s*\[(.*?)\]", dictionary, re.DOTALL)
        if array:
            contents = [int(number) for number in re.findall(rb"(\d+)\s+0\s+R", array.group(1))]
        else:
            contents = [int(number) for number in re.findall(rb"/Contents\s+(\d+)\s+0\s+R", dictionary)]
        if not contents:
            continue
        font_block = re.search(rb"/Font\s*<<(.*?)>>", dictionary, re.DOTALL)
        fonts: dict[str, tuple[dict[int, str], int]] = {}
        if font_block:
            for name, ref in re.findall(rb"/([A-Za-z0-9]+)\s+(\d+)\s+0\s+R", font_block.group(1)):
                cmap = font_cmaps.get(int(ref))
                if cmap is not None:
                    fonts[name.decode()] = cmap
        for content_number in contents:
            content = objects.get(content_number, (b"", None))[1]
            if content:
                chunks.append(_decode_content_stream(content, fonts))
    return re.sub(r"\s+", " ", "".join(chunks)).strip()


def last_motion_step_labels(html: str) -> list[str]:
    """Visible ``<text>`` labels on the highest ``data-step`` group."""
    count_match = re.search(r'data-step-count="(\d+)"', html)
    if count_match is None:
        return []
    step = count_match.group(1)
    group = re.search(rf'<g\b[^>]*\bdata-step="{step}"[^>]*>(.*?)</g>', html, re.DOTALL)
    if group is None:
        return []
    labels: list[str] = []
    for raw in re.findall(r"<text\b[^>]*>(.*?)</text>", group.group(1), re.DOTALL):
        label = re.sub(r"<[^>]+>", "", raw)
        label = label.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
        label = re.sub(r"\s+", " ", label).strip()
        if label and label not in labels:
            labels.append(label)
    return labels


class _StallHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/stall"):
            time.sleep(STALL_HOLD_SECONDS)
            self.send_error(500)
            return
        self.send_error(404)

    def log_message(self, *args: object) -> None:
        pass


def start_stall_server() -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _StallHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def run_cli(*args: str, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(EXPORT_PDF), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def require_cli_errors(tmp: Path) -> None:
    # Missing input
    r = run_cli(str(tmp / "does-not-exist.html"), str(tmp / "out.pdf"))
    if r.returncode != 2:
        raise AssertionError(f"missing file should exit 2, got {r.returncode}: {r.stderr}")

    # Gallery refusal
    gallery = ASSETS / "index.html"
    if gallery.is_file():
        r = run_cli(str(gallery), str(tmp / "gallery.pdf"))
        if r.returncode != 2 or "gallery" not in r.stderr.lower():
            raise AssertionError(f"gallery refusal expected exit 2, got {r.returncode}: {r.stderr}")

    # Invalid --page-size
    r = run_cli("--page-size", "tabloid", str(tmp / "x.html"))
    if r.returncode != 2:
        raise AssertionError(f"invalid page-size should exit 2, got {r.returncode}")

    # Missing SVG
    no_svg = tmp / "no-svg.html"
    no_svg.write_text("<!doctype html><html><body><p>text only</p></body></html>\n", encoding="utf-8")
    r = run_cli(str(no_svg), str(tmp / "no-svg.pdf"))
    if r.returncode != 2:
        raise AssertionError(f"no-svg should exit 2, got {r.returncode}: {r.stderr}")

    # Missing viewBox
    bad_vb = tmp / "no-viewbox.html"
    bad_vb.write_text(
        "<!doctype html><html><body><svg width='200' height='100'><rect width='200' height='100'/></svg></body></html>\n",
        encoding="utf-8",
    )
    r = run_cli(str(bad_vb), str(tmp / "no-viewbox.pdf"))
    if r.returncode != 2:
        raise AssertionError(f"missing viewBox should exit 2, got {r.returncode}: {r.stderr}")

    print("OK: CLI fail-closed error cases verified")


def _red_rect_pdf_box(joined_stream: bytes) -> tuple[float, float, float, float] | None:
    """Track PDF q/Q and cm matrices to return the painted red rect's (x0, y0, x1, y1) in pt."""
    def mat_mul(m1: tuple[float, ...], m2: tuple[float, ...]) -> tuple[float, ...]:
        a1, b1, c1, d1, e1, f1 = m1
        a2, b2, c2, d2, e2, f2 = m2
        return (
            a2 * a1 + b2 * c1,
            a2 * b1 + b2 * d1,
            c2 * a1 + d2 * c1,
            c2 * b1 + d2 * d1,
            e2 * a1 + f2 * c1 + e1,
            e2 * b1 + f2 * d1 + f1,
        )

    def apply(m: tuple[float, ...], x: float, y: float) -> tuple[float, float]:
        a, b, c, d, e, f = m
        return (a * x + c * y + e, b * x + d * y + f)

    ctm: tuple[float, ...] = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    stack: list[tuple[tuple[float, ...], bool]] = []
    red_fill = False
    nums: list[float] = []
    for token in re.findall(rb"[+-]?(?:\d+\.?\d*|\.\d+)|[A-Za-z*']+|\S", joined_stream):
        if token == b"q":
            stack.append((ctm, red_fill))
            nums.clear()
        elif token == b"Q" and stack:
            ctm, red_fill = stack.pop()
            nums.clear()
        elif token == b"cm" and len(nums) >= 6:
            ctm = mat_mul(ctm, tuple(nums[-6:]))
            nums.clear()
        elif token == b"rg" and len(nums) >= 3:
            r, g, b = nums[-3:]
            red_fill = r > 0.9 and g < 0.1 and b < 0.1
            nums.clear()
        elif token == b"re" and len(nums) >= 4:
            x, y, w, h = nums[-4:]
            nums.clear()
            if red_fill:
                pts = [apply(ctm, px, py) for px, py in ((x, y), (x + w, y), (x + w, y + h), (x, y + h))]
                return (
                    min(p[0] for p in pts),
                    min(p[1] for p in pts),
                    max(p[0] for p in pts),
                    max(p[1] for p in pts),
                )
        else:
            try:
                nums.append(float(token))
            except ValueError:
                nums.clear()
    return None


def require_diagram_exports(tmp: Path) -> None:
    # Light diagram (default output path next to copy)
    light_src = ASSETS / "example-architecture.html"
    light_out = tmp / "arch-light.pdf"
    r = run_cli(str(light_src), str(light_out))
    if r.returncode != 0:
        raise AssertionError(f"light export failed ({r.returncode}): {r.stderr}")
    data = light_out.read_bytes()
    boxes = parse_pdf_mediaboxes(data)
    if len(boxes) != 1:
        raise AssertionError(f"expected single-page exact-bounds PDF, got {len(boxes)} MediaBoxes: {boxes}")
    w_pt, h_pt = boxes[0][2] - boxes[0][0], boxes[0][3] - boxes[0][1]
    # Parse actual viewBox from example-architecture.html (px * 72/96 -> PDF pt)
    vb_match = re.search(r'viewBox="([^"]+)"', light_src.read_text(encoding="utf-8"))
    if not vb_match:
        raise AssertionError("example-architecture.html missing viewBox")
    _, _, vb_w, vb_h = (float(v) for v in vb_match.group(1).split())
    exp_w, exp_h = vb_w * 0.75, vb_h * 0.75
    if not (exp_w - 5 <= w_pt <= exp_w + 5 and exp_h - 5 <= h_pt <= exp_h + 5):
        raise AssertionError(
            f"unexpected MediaBox for {vb_w:.0f}x{vb_h:.0f} viewBox: {w_pt:.1f}x{h_pt:.1f}pt "
            f"(expected {exp_w:.1f}x{exp_h:.1f}pt)"
        )
    if not pdf_has_vector_content(data):
        raise AssertionError("light PDF missing vector drawing/text operations")
    print(f"OK: light exact-bounds PDF verified ({w_pt:.0f}x{h_pt:.0f}pt, {len(data)} bytes)")

    # Dark diagram
    dark_src = ASSETS / "example-architecture-dark.html"
    dark_out = tmp / "arch-dark.pdf"
    r = run_cli(str(dark_src), str(dark_out))
    if r.returncode != 0:
        raise AssertionError(f"dark export failed ({r.returncode}): {r.stderr}")
    dark_boxes = parse_pdf_mediaboxes(dark_out.read_bytes())
    if len(dark_boxes) != 1:
        raise AssertionError(f"expected single-page dark PDF, got {len(dark_boxes)}")
    print(f"OK: dark exact-bounds PDF verified ({dark_out.stat().st_size} bytes)")

    # Ancestor-scoped CSS rules, body <style>, sibling <svg><defs>, and wrapper
    # pseudo-elements / aspect-ratio / individual transforms must behave cleanly
    # in both diagram-only exact-bounds and --page-size modes.
    scoped_src = tmp / "ancestor-scoped-color.html"
    scoped_src.write_text(
        "<!doctype html><html><head><style>"
        "body::before { content: ''; display: block; height: 60px; }"
        ".diagram-container::before { content: ''; display: block; height: 60px; }"
        ".diagram-container { aspect-ratio: 1 / 3; scale: 0.3; translate: 40px 40px; }"
        "</style></head>"
        "<body>"
        "<style>.diagram-container rect.body-styled { fill: #ff0000; }</style>"
        "<div class='diagram-container'>"
        "<svg viewBox='0 0 100 100'>"
        "<rect class='body-styled' width='50' height='100'/>"
        "<rect x='50' width='50' height='100' fill='url(#shared-grad)'/>"
        "</svg>"
        "</div>"
        "<svg width='0' height='0'><defs>"
        "<linearGradient id='shared-grad'><stop offset='0%' stop-color='#00ff00'/></linearGradient>"
        "</defs></svg>"
        "</body></html>\n",
        encoding="utf-8",
    )
    for label, extra_args in (("exact-bounds", []), ("a4", ["--page-size", "a4"])):
        scoped_out = tmp / f"ancestor-scoped-{label}.pdf"
        r = run_cli(*extra_args, str(scoped_src), str(scoped_out))
        if r.returncode != 0:
            raise AssertionError(f"ancestor-scoped {label} export failed ({r.returncode}): {r.stderr}")
        pdf_bytes = scoped_out.read_bytes()
        scoped_boxes = parse_pdf_mediaboxes(pdf_bytes)
        if len(scoped_boxes) != 1:
            raise AssertionError(
                f"wrapper pseudo-element or aspect-ratio caused {len(scoped_boxes)} pages in {label} PDF"
            )
        streams = []
        for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf_bytes, re.DOTALL):
            raw = match.group(1)
            try:
                streams.append(zlib.decompress(raw))
            except zlib.error:
                streams.append(raw)
        joined = b"\n".join(streams)
        if b"1 0 0 rg" not in joined:
            raise AssertionError(
                f"ancestor-scoped red fill lost in {label} diagram-only PDF (expected '1 0 0 rg')"
            )
        if b"0 1 0" not in pdf_bytes and b"0 1 0" not in joined:
            raise AssertionError(
                f"sibling SVG <defs> gradient fill lost in {label} diagram-only PDF"
            )
        red_box = _red_rect_pdf_box(joined)
        if red_box is None:
            raise AssertionError(f"could not locate painted red rect bounds in {label} PDF")
        rx0, ry0, rx1, ry1 = red_box
        rw, rh = rx1 - rx0, ry1 - ry0
        page_w = scoped_boxes[0][2] - scoped_boxes[0][0]
        page_h = scoped_boxes[0][3] - scoped_boxes[0][1]
        if label == "exact-bounds":
            if not (
                rx0 <= 2.0
                and ry0 <= 2.0
                and abs(rw - page_w / 2.0) <= 3.0
                and abs(rh - page_h) <= 3.0
            ):
                raise AssertionError(
                    f"exact-bounds red rect displaced or scaled unexpectedly: box={red_box} page=({page_w:.1f},{page_h:.1f})"
                )
        else:
            # A4 landscape (842x596pt, 12mm margin -> ~528pt square, centered on sheet).
            # The red rect is the left half of the 100x100 square (width = height / 2).
            svg_center_x = rx0 + rw
            svg_center_y = (ry0 + ry1) / 2.0
            if not (
                500.0 <= rh <= 550.0
                and abs(rw - rh / 2.0) <= 3.0
                and abs(svg_center_x - page_w / 2.0) <= 10.0
                and abs(svg_center_y - page_h / 2.0) <= 15.0
            ):
                raise AssertionError(
                    f"a4 red rect displaced or scaled unexpectedly: box={red_box} page=({page_w:.1f},{page_h:.1f})"
                )
    print("OK: ancestor-scoped colors, body styles, sibling defs, and wrapper resets verified")

    # Animated diagram (?motion=static enforcement). The final frame has to carry
    # the last step's labels; a header-only check would accept a blank page.
    anim_src = ASSETS / "example-policy-trace-animated.html"
    if anim_src.is_file():
        anim_html = anim_src.read_text(encoding="utf-8")
        labels = last_motion_step_labels(anim_html)
        if not labels:
            raise AssertionError("example-policy-trace-animated.html has no last-step labels")
        anim_out = tmp / "anim.pdf"
        r = run_cli(str(anim_src), str(anim_out))
        if r.returncode != 0:
            raise AssertionError(f"animated export failed ({r.returncode}): {r.stderr}")
        anim_bytes = anim_out.read_bytes()
        parse_pdf_mediaboxes(anim_bytes)
        if not pdf_has_vector_content(anim_bytes):
            raise AssertionError("animated PDF missing vector drawing/text operations")
        extracted = pdf_text(anim_bytes)
        missing = [label for label in labels if label not in extracted]
        if missing:
            raise AssertionError(
                f"animated PDF missing last-step labels {missing!r}; extracted text starts {extracted[:500]!r}"
            )
        print(f"OK: animated ?motion=static PDF verified ({len(anim_bytes)} bytes, last step {labels[0]!r})")

        # A broken controller must fail closed instead of writing a partial frame.
        broken_html = re.sub(r"<link\b[^>]*>", "", anim_html, flags=re.I)
        broken_html = re.sub(r"<script\b[^>]*>.*?</script>", "", broken_html, flags=re.I | re.S)
        broken_html = broken_html.replace(
            'data-frame="static" data-static-frame=',
            'data-frame="start" data-static-frame=',
            1,
        )
        broken_src = tmp / "broken-motion.html"
        broken_out = tmp / "broken-motion.pdf"
        broken_src.write_text(broken_html, encoding="utf-8")
        r = run_cli(str(broken_src), str(broken_out))
        if r.returncode == 0 or broken_out.exists():
            raise AssertionError(
                "broken motion controller should exit non-zero and write no PDF, "
                f"got exit {r.returncode}, pdf_exists={broken_out.exists()}: {r.stderr}"
            )
        if "static" not in r.stderr:
            raise AssertionError(f"broken motion controller failed without a static-frame diagnostic: {r.stderr}")
        print("OK: broken motion controller writes no PDF")

    # Landscape A4 sheet mode
    a4_out = tmp / "arch-a4.pdf"
    r = run_cli("--page-size", "a4", str(light_src), str(a4_out))
    if r.returncode != 0:
        raise AssertionError(f"A4 export failed ({r.returncode}): {r.stderr}")
    a4_boxes = parse_pdf_mediaboxes(a4_out.read_bytes())
    if len(a4_boxes) != 1:
        raise AssertionError(f"expected 1 A4 page, got {len(a4_boxes)}")
    aw, ah = a4_boxes[0][2] - a4_boxes[0][0], a4_boxes[0][3] - a4_boxes[0][1]
    # 11.69in x 8.27in -> ~841.7pt x 595.4pt
    if not (835 <= aw <= 848 and 590 <= ah <= 602):
        raise AssertionError(f"unexpected A4 landscape MediaBox: {aw:.1f}x{ah:.1f}pt")
    print(f"OK: --page-size a4 landscape PDF verified ({aw:.0f}x{ah:.0f}pt)")

    # A diagram taller than the sheet's aspect (960x720 viewBox on landscape A4)
    # must scale to the printable height and stay on one page.
    tall_src = ASSETS / "example-sequence-oauth.html"
    tall_out = tmp / "sequence-a4.pdf"
    r = run_cli("--page-size", "a4", str(tall_src), str(tall_out))
    if r.returncode != 0:
        raise AssertionError(f"tall A4 export failed ({r.returncode}): {r.stderr}")
    tall_boxes = parse_pdf_mediaboxes(tall_out.read_bytes())
    if len(tall_boxes) != 1:
        raise AssertionError(f"tall diagram overflowed A4: expected 1 page, got {len(tall_boxes)}")
    print("OK: --page-size a4 fits a 960x720 diagram on one page")

    # Full-page editorial wrapper mode
    full_src = ASSETS / "example-architecture-full.html"
    if full_src.is_file():
        full_out = tmp / "arch-full.pdf"
        r = run_cli("--full-page", str(full_src), str(full_out))
        if r.returncode != 0:
            raise AssertionError(f"full-page export failed ({r.returncode}): {r.stderr}")
        full_boxes = parse_pdf_mediaboxes(full_out.read_bytes())
        if not full_boxes:
            raise AssertionError("full-page PDF has no MediaBox")
        fh = full_boxes[0][3] - full_boxes[0][1]
        if fh <= h_pt:
            raise AssertionError(f"full-page height ({fh:.1f}pt) should exceed diagram-only height ({h_pt:.1f}pt)")
        print(f"OK: --full-page editorial PDF verified ({full_boxes[0][2]:.0f}x{fh:.0f}pt)")

    # Full-page wrapper on a sheet: the whole layout scales onto one landscape page.
    sheet_src = ASSETS / "example-sequence-oauth-full.html"
    sheet_out = tmp / "sequence-full-a4.pdf"
    r = run_cli("--page-size", "a4", "--full-page", str(sheet_src), str(sheet_out))
    if r.returncode != 0:
        raise AssertionError(f"full-page A4 export failed ({r.returncode}): {r.stderr}")
    sheet_bytes = sheet_out.read_bytes()
    sheet_boxes = parse_pdf_mediaboxes(sheet_bytes)
    if len(sheet_boxes) != 1:
        raise AssertionError(f"full-page layout overflowed A4: expected 1 page, got {len(sheet_boxes)}")
    sw, sh = sheet_boxes[0][2] - sheet_boxes[0][0], sheet_boxes[0][3] - sheet_boxes[0][1]
    if not (835 <= sw <= 848 and 590 <= sh <= 602):
        raise AssertionError(f"unexpected full-page A4 MediaBox: {sw:.1f}x{sh:.1f}pt")
    sheet_text = pdf_text(sheet_bytes)
    for expected in ("Bearer call with refresh", "Valid token is one hop", "alt refresh sequence"):
        if expected not in sheet_text:
            raise AssertionError(f"full-page A4 PDF is missing {expected!r}")
    print("OK: --page-size a4 --full-page fits header, cards and footer on one sheet")

    # A width-limited layout on another sheet size stays on one page too.
    wide_out = tmp / "arch-full-letter.pdf"
    r = run_cli("--page-size", "letter", "--full-page", str(full_src), str(wide_out))
    if r.returncode != 0:
        raise AssertionError(f"full-page letter export failed ({r.returncode}): {r.stderr}")
    wide_boxes = parse_pdf_mediaboxes(wide_out.read_bytes())
    if len(wide_boxes) != 1:
        raise AssertionError(f"full-page layout overflowed letter: expected 1 page, got {len(wide_boxes)}")
    print("OK: --page-size letter --full-page fits a full architecture layout on one sheet")


def require_outside_content_blocked(tmp: Path) -> None:
    """A local image must not reach the exported PDF."""
    (tmp / "secret.svg").write_text(
        "<svg xmlns='http://www.w3.org/2000/svg' width='90' height='90'><text y='20'>LOCALSECRET</text></svg>",
        encoding="utf-8",
    )
    source = tmp / "outside.html"
    source.write_text(
        '<!doctype html><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 90 90"><text y="60">DIAGRAM</text>'
        '<image href="secret.svg" width="90" height="90"/></svg>',
        encoding="utf-8",
    )
    output = tmp / "outside.pdf"
    result = run_cli(str(source), str(output))
    if result.returncode != 0 or "warning: blocked" not in result.stderr:
        raise AssertionError(f"local image was not blocked: {result.returncode} {result.stderr!r}")
    text = pdf_text(output.read_bytes())
    if "DIAGRAM" not in text or "LOCALSECRET" in text:
        raise AssertionError(f"unexpected PDF text: {text!r}")
    print("OK: a local image is blocked from the PDF")


def require_stalled_fallback(tmp: Path) -> None:
    server = start_stall_server()
    try:
        port = server.server_address[1]
        src = tmp / "stall-pdf.html"
        src.write_text(
            "<!doctype html>\n<html>\n<head>\n<meta charset='utf-8'>\n"
            f"<link rel='stylesheet' href='http://127.0.0.1:{port}/stall.css'>\n"
            "</head>\n<body>\n"
            "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 400 240' "
            "width='400' height='240' role='img' aria-labelledby='s-title'>\n"
            "<title id='s-title'>Stall PDF fixture</title>\n"
            "<rect width='400' height='240' fill='#ffffff'/>\n"
            "<text x='200' y='124' text-anchor='middle' font-family='sans-serif' "
            "font-size='20' fill='#111111'>stall fixture</text>\n"
            "</svg>\n</body>\n</html>\n",
            encoding="utf-8",
        )
        out = tmp / "stall-pdf.pdf"
        runner = (
            "import importlib.util, pathlib, sys; "
            "spec = importlib.util.spec_from_file_location('export_pdf', sys.argv[1]); "
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); "
            "m.export_pdf(pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3]), "
            "network_idle_timeout_ms=int(sys.argv[4]), fallback_settle_ms=int(sys.argv[5]))"
        )
        started = time.monotonic()
        res = subprocess.run(
            [
                sys.executable,
                "-c",
                runner,
                str(EXPORT_PDF),
                str(src),
                str(out),
                str(FAST_IDLE_TIMEOUT_MS),
                str(FAST_SETTLE_MS),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=FALLBACK_BUDGET_SECONDS,
        )
        elapsed = time.monotonic() - started
        if not out.is_file() or not out.read_bytes().startswith(b"%PDF-"):
            raise AssertionError("stalled-fallback did not produce a valid PDF")
        if WARNING_ANCHOR not in res.stderr:
            raise AssertionError(f"expected {WARNING_ANCHOR!r} warning on stderr, got {res.stderr!r}")
        print(f"OK: stalled stylesheet fallback verified in {elapsed:.1f}s")
    finally:
        server.shutdown()
        server.server_close()


def main() -> int:
    check_source_anchors()
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except ImportError:
        print("SKIP: playwright not installed; skipped browser PDF export tests")
        return 0

    with tempfile.TemporaryDirectory(prefix="diagram-export-pdf-") as raw_tmp:
        tmp = Path(raw_tmp)
        require_cli_errors(tmp)
        require_diagram_exports(tmp)
        require_outside_content_blocked(tmp)
        require_stalled_fallback(tmp)
    print("ALL PDF EXPORT TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
