"""Tests for Golden Output normalization and side-by-side diff generation."""
from __future__ import annotations

import json
import unittest

from crucible.packs.golden_compare import compute_side_by_side_diff


class TestGoldenDiff(unittest.TestCase):
    def test_identical_json_with_different_key_order_is_unchanged(self) -> None:
        a = json.dumps({"b": 2, "a": 1})
        b = json.dumps({"a": 1, "b": 2}, indent=4)
        diff = compute_side_by_side_diff(a, b, label="report")
        self.assertFalse(diff["changed"])
        self.assertEqual(diff["rows"], [])

    def test_drifted_json_produces_readable_side_by_side_diff(self) -> None:
        golden = json.dumps({"status": "verified", "total": 450.0})
        actual = json.dumps({"status": "draft", "total": 475.5})
        diff = compute_side_by_side_diff(golden, actual, label="cli_report")
        self.assertTrue(diff["changed"])
        self.assertGreater(diff["added_lines"], 0)
        self.assertGreater(diff["removed_lines"], 0)
        self.assertIn("450.0", diff["unified_diff"])
        self.assertIn("475.5", diff["unified_diff"])
        self.assertTrue(any(r["type"] == "replace" for r in diff["rows"]))


if __name__ == "__main__":
    unittest.main()
