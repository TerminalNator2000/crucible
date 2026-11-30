"""Tests for Consistency Checks (sum-of-parts, cross-counts, referential integrity, unique IDs)."""
from __future__ import annotations

import unittest

from crucible.packs.consistency_checks import evaluate_consistency_invariant


class TestConsistencyChecks(unittest.TestCase):
    def test_sum_equals_total_catches_mismatch(self) -> None:
        caps = {
            "api:GET /summary": {
                "parsed_json": {
                    "total": 999.0,
                    "items": [{"amount": 150.0}, {"amount": 200.0}, {"amount": 100.0}],
                }
            }
        }
        v = evaluate_consistency_invariant(
            {"invariant_type": "sum_equals_total", "total_path": "total", "parts_path": "items[*].amount", "tolerance": 0.01},
            "api:GET /summary",
            caps,
        )
        self.assertIsNotNone(v)
        self.assertEqual(v["computed_sum"], 450.0)
        self.assertEqual(v["declared_total"], 999.0)

    def test_unique_ids_and_referential_integrity(self) -> None:
        caps = {
            "orders": {"parsed_json": {"orders": [{"id": "O1", "cust": "C1"}, {"id": "O1", "cust": "C99"}]}},
            "customers": {"parsed_json": {"customers": [{"id": "C1"}]}},
        }
        v_dup = evaluate_consistency_invariant(
            {"invariant_type": "unique_ids", "target": "orders", "id_path": "orders[*].id"},
            "orders",
            caps,
        )
        self.assertIsNotNone(v_dup)
        self.assertIn("O1", v_dup["duplicates"])

        v_fk = evaluate_consistency_invariant(
            {
                "invariant_type": "referential_integrity",
                "source_target": "orders",
                "source_path": "orders[*].cust",
                "ref_target": "customers",
                "ref_path": "customers[*].id",
            },
            "orders",
            caps,
        )
        self.assertIsNotNone(v_fk)
        self.assertEqual(v_fk["missing_ids"], ["C99"])


if __name__ == "__main__":
    unittest.main()
