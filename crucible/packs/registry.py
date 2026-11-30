"""Central Check Pack registry — execution order and lookup.

To register a new check pack, import it and add an instance to `PACK_REGISTRY`.
"""
from __future__ import annotations

from . import CheckPack
from .api_validator import ApiValidatorPack
from .build_test import BuildTestPack
from .consistency_checks import ConsistencyChecksPack
from .golden_compare import GoldenComparePack
from .regression_compare import RegressionComparePack
from .rule_engine import RuleEnginePack
from .secret_scan import SecretScanPack
from .static_checks import StaticChecksPack
from .test_integrity import TestIntegrityPack

# Execution order matters so that output-producing packs (api_validator) run BEFORE
# output-consuming packs (golden_compare, rule_engine, consistency_checks, secret_scan, regression_compare).
PACK_EXECUTION_ORDER: list[str] = [
    "build_test",
    "static_checks",
    "api_validator",
    "golden_compare",
    "rule_engine",
    "consistency_checks",
    "secret_scan",
    "test_integrity",
    "regression_compare",
]

PACK_REGISTRY: dict[str, CheckPack] = {
    "build_test": BuildTestPack(),
    "static_checks": StaticChecksPack(),
    "api_validator": ApiValidatorPack(),
    "golden_compare": GoldenComparePack(),
    "rule_engine": RuleEnginePack(),
    "consistency_checks": ConsistencyChecksPack(),
    "secret_scan": SecretScanPack(),
    "test_integrity": TestIntegrityPack(),
    "regression_compare": RegressionComparePack(),
}
