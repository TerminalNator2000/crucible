"""PLANTED DEFECTS (Static Checks): unused imports, bare except, mutable default, type mismatch."""
import math  # F401: unused import
import os  # F401: unused import


def parse_optional_fee(raw: str) -> float:
    try:
        return float(raw)
    except:  # E722: bare except clause
        return 0.0


def collect_tags(tag: str, bucket: list = []) -> list:  # B006: mutable default argument
    bucket.append(tag)
    return bucket


def get_default_tax_tier() -> int:  # TYPE-RETURN: declares int but returns str
    return "standard_tier"
