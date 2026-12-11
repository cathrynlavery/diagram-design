"""Tell whether a CSS amount draws nothing.

verify-arc-diagram.py and verify-git-graph.py both treat a mark whose opacity,
stroke width or similar amount is zero or below as invisible. The value may come
from an attribute or a declaration, so it can carry `!important` or a percent.
"""

from __future__ import annotations

import math


def invisible_amount(value) -> bool:
    text = str(value).split("!")[0].strip().lower()
    scale = 1.0
    if text.endswith("%"):
        text, scale = text[:-1], 0.01
    try:
        amount = float(text) * scale
    except ValueError:
        return False
    return math.isfinite(amount) and amount <= 0
