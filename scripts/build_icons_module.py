"""Load scripts/build-icons.py as a module.

The file name has a hyphen, so it cannot be imported directly.
test-build-icons-devicon.py and test-build-icons-quoted-attributes.py both
load it this way to reach its normalizers.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

BUILD = Path(__file__).resolve().parent / "build-icons.py"


def load_build_module():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("diagram_design_build_icons", BUILD)
    if spec is None or spec.loader is None:
        raise AssertionError("could not load build-icons.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
