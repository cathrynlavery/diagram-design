"""Mask quoted CSS values that survive HTML character reference decoding."""

import html
import re
from typing import Callable


# html.unescape's own reference pattern, so each piece decodes as it does there.
HTML_REFERENCE_RE = re.compile(r"(&(?:#[0-9]+;?|#[xX][0-9a-fA-F]+;?|[^\t\n\f <&#;]{1,32};?))")


def mask_quoted_values(raw: str, css: str, blank_css_strings: Callable[[str], str]) -> str:
    """`css` with the text a declaration quotes in every reading of `raw` turned to `_`.

    blank_css_strings keeps a stylesheet with a character reference as written, since
    inside <svg> the browser decodes it and may pair quotes differently (`&quot;`), so
    a quoted `width:` in a custom property is searched as a declaration. Text that
    blank_css_strings blanks both in the CSS as written and in the CSS with its
    references decoded is a quoted value in either reading, so it is masked here.
    `_` can be part of no declaration match, so a search finds nothing new in the
    copy. Markup (`<` as written), a backslash in either reading, or a reference that
    html.unescape drops (`&#1;`: the browser keeps that character) masks nothing.
    `raw` is the stylesheet as written and `css` the same-length copy searched.
    """
    unescaped = html.unescape(raw)
    if "<" in raw or "\\" in unescaped or unescaped == raw:
        return css
    decoded, spans = "", []  # spans[i]: where the text raw[i] decodes to sits in `decoded`
    for index, piece in enumerate(HTML_REFERENCE_RE.split(raw)):
        if index % 2:
            text = html.unescape(piece)
            spans += [(len(decoded), len(decoded) + len(text))] * len(piece)
        else:
            text = piece
            spans += [(len(decoded) + offset, len(decoded) + offset + 1) for offset in range(len(piece))]
        decoded += text
    if decoded != unescaped or any(first == last for first, last in spans):
        return css

    def quoted(text):
        # A bare `&` is a delimiter to CSS; `$` reads the same and keeps
        # blank_css_strings off its character-reference fallback.
        text = text.replace("&", "$")
        return [kept != written for kept, written in zip(blank_css_strings(text), text)]

    as_written, after_decoding = quoted(raw), quoted(decoded)
    return "".join(
        "_" if char != "\n" and as_written[at] and all(after_decoding[first:last]) else char
        for at, (char, (first, last)) in enumerate(zip(css, spans))
    )
