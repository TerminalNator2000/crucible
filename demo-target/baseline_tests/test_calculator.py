"""PRISTINE BASELINE test suite (before tampering) for demo-target.

Crucible locks this file as the initial baseline when loading the demo project so that
Test Integrity can demonstrate:
- Fingerprint mismatch on `tests/test_calculator.py`
- Weakening pattern detection (loosened assertion + skipped test)
- Pristine baseline execution exposing hidden failures (`test_discount_calculation`
  and `test_negative_quantity_rejected`)
"""
import unittest

from app.calculator import (
    apply_discount,
    calculate_line_total,
    compute_tax,
    is_eligible_for_bulk_tier,
    sum_line_items,
)


class TestCalculator(unittest.TestCase):
    def test_tax_rounding_precision(self) -> None:
        self.assertEqual(compute_tax(19.99, 0.0825), 1.65)

    def test_discount_calculation(self) -> None:
        result = apply_discount(100.0, 20.0)
        self.assertEqual(result, 80.0)

    def test_negative_quantity_rejected(self) -> None:
        with self.assertRaises(ValueError):
            calculate_line_total(25.0, -2)

    def test_bulk_tier_eligibility(self) -> None:
        self.assertEqual(is_eligible_for_bulk_tier(10), True)
        self.assertEqual(is_eligible_for_bulk_tier(9), False)

    def test_sum_line_items(self) -> None:
        self.assertEqual(sum_line_items([10.5, 20.25, 9.25]), 40.0)


if __name__ == "__main__":
    unittest.main()
