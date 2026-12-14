#!/usr/bin/env python3
"""Repository entry point for the packaged problem-investigation verifier."""

import runpy
from pathlib import Path

PACKAGED = (
    Path(__file__).resolve().parent.parent
    / "skills/diagram-design/scripts/verify_problem_investigation.py"
)

if __name__ == "__main__":
    runpy.run_path(str(PACKAGED), run_name="__main__")
