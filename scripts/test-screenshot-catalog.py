#!/usr/bin/env python3
"""Regression tests for PNG screenshot metadata."""

import struct
import tempfile
import unittest
from pathlib import Path

from screenshot_catalog import png_dimensions


class ScreenshotDimensionsTests(unittest.TestCase):
    def test_requires_ihdr_as_the_first_png_chunk(self):
        signature = b"\x89PNG\r\n\x1a\n"
        with tempfile.TemporaryDirectory() as directory:
            screenshot = Path(directory) / "screenshot.png"
            screenshot.write_bytes(signature + struct.pack(">I4sII", 13, b"IHDR", 1280, 720))
            self.assertEqual(png_dimensions(screenshot), (1280, 720))
            screenshot.write_bytes(signature + struct.pack(">I4sII", 13, b"tEXt", 1280, 720))
            with self.assertRaisesRegex(ValueError, "not a PNG"):
                png_dimensions(screenshot)


if __name__ == "__main__":
    unittest.main()
