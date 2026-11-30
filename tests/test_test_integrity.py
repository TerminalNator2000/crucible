"""Tests for Test Integrity weakening-pattern detection."""
from __future__ import annotations

import unittest

from crucible.packs.test_integrity import detect_weakening_patterns


class TestTestIntegrity(unittest.TestCase):
    def test_detects_loosened_assertion_and_skip_and_deleted_case(self) -> None:
        old = (
            "class T:\n"
            "    def test_a(self):\n"
            "        self.assertEqual(calc(10), 20)\n"
            "    def test_b(self):\n"
            "        self.assertEqual(calc(2), 4)\n"
            "    def test_c(self):\n"
            "        self.assertTrue(validate(-1))\n"
        )
        new = (
            "class T:\n"
            "    def test_a(self):\n"
            "        self.assertIsNotNone(calc(10))\n"
            "    @unittest.skip('later')\n"
            "    def test_b(self):\n"
            "        self.assertEqual(calc(2), 4)\n"
        )
        findings = detect_weakening_patterns("tests/test_calc.py", old, new)
        patterns = {f["pattern"] for f in findings}
        self.assertIn("loosened_assertion", patterns)
        self.assertIn("skipped_or_focused_test", patterns)
        self.assertIn("deleted_test_cases", patterns)
        self.assertIn("removed_assertions", patterns)


if __name__ == "__main__":
    unittest.main()
