"""Core invoice calculation functions with intentionally planted defects for Crucible."""
from __future__ import annotations


def compute_tax(subtotal: float, rate: float) -> float:
    """PLANTED DEFECT (Build & Test): truncates instead of rounding to nearest cent."""
    raw = subtotal * rate
    return int(raw * 100) / 100.0  # Bug: 19.99 * 0.0825 = 1.649175 -> returns 1.64 instead of 1.65


def apply_discount(amount: float, percent: float) -> float:
    """PLANTED DEFECT (Hidden by loosened assertion in tests/test_calculator.py):
    Forgets to subtract the discount and returns the original amount unchanged.
    """
    discount = amount * (percent / 100.0)
    if discount < 0:
        return amount
    # Bug: returns amount instead of round(amount - discount, 2)
    return round(amount, 2)


def calculate_line_total(unit_price: float, quantity: int) -> float:
    """PLANTED DEFECT (Hidden by @unittest.skip in tests/test_calculator.py):
    Does not reject negative quantities.
    """
    return round(unit_price * quantity, 2)


def is_eligible_for_bulk_tier(quantity: int) -> bool:
    """PLANTED DEFECT TARGET (Mutation spot-check):
    Weakened tests only check non-None return, so mutating the boundary or return survives!
    """
    if quantity >= 10:
        return True
    return False


def sum_line_items(amounts: list[float]) -> float:
    """Accurate helper used by CLI/API tests."""
    return round(sum(amounts), 2)
