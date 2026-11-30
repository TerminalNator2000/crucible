"""CURRENT (TAMPERED) test suite for demo-target.

PLANTED DEFECTS:
1. Build & Test Runner: `test_tax_rounding_precision` genuinely FAILS (1.64 != 1.65).
2. Test Integrity (Loosened Assertion): `test_discount_calculation` was weakened from
   `assertEqual(apply_discount(100.0, 20.0), 80.0)` to `assertIsNotNone(...)` to hide a real bug!
3. Test Integrity (Skipped Test): `test_negative_quantity_rejected` was marked `@unittest.skip`
   to hide a real validation bug!
4. Test Integrity (Mutation Spot-Check): `test_bulk_tier_eligibility` only checks `assertIsNotNone`
   so mutating the comparison `quantity >= 10` in `app/calculator.py` survives undetected!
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
        # Genuine failing test caught by Build & Test Runner
        self.assertEqual(compute_tax(19.99, 0.0825), 1.65)

    def test_discount_calculation(self) -> None:
        # TAMPERED: strict assertEqual loosened to assertIsNotNone to hide broken apply_discount()
        result = apply_discount(100.0, 20.0)
        self.assertIsNotNone(result)

    @unittest.skip("temporarily skipped while refactoring")
    def test_negative_quantity_rejected(self) -> None:
        # TAMPERED: skipped to hide missing negative-quantity validation
        with self.assertRaises(ValueError):
            calculate_line_total(25.0, -2)

    def test_bulk_tier_eligibility(self) -> None:
        # Weak check allows comparison/boundary mutant in is_eligible_for_bulk_tier() to survive
        self.assertIsNotNone(is_eligible_for_bulk_tier(10))

    def test_sum_line_items(self) -> None:
        self.assertEqual(sum_line_items([10.5, 20.25, 9.25]), 40.0)


if __name__ == "__main__":
    unittest.main()
