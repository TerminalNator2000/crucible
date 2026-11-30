"""Configuration defaults and path resolution for Crucible."""
from __future__ import annotations

import os
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = APP_ROOT / "web"
DEMO_TARGET_DIR = APP_ROOT / "demo-target"

DEFAULT_DATA_DIR = Path(
    os.environ.get("CRUCIBLE_DATA_DIR", str(APP_ROOT / ".crucible_data"))
).resolve()

DEFAULT_SETTINGS: dict = {
    "workspace_dir": str(DEFAULT_DATA_DIR / "workspaces"),
    "default_timeout_sec": 600,
    "docker_cpu_limit": "1.5",
    "docker_memory_limit": "1g",
    "coverage_drop_threshold_pct": 5.0,
    "mutation_max_mutants": 8,
    "mutation_timeout_sec": 20,
    "ai_assist_enabled": False,
    "ai_assist_provider": "local_heuristic",
    "ai_assist_api_key": "",
}

ALL_PACK_IDS = [
    "build_test",
    "static_checks",
    "secret_scan",
    "api_validator",
    "golden_compare",
    "rule_engine",
    "consistency_checks",
    "regression_compare",
    "test_integrity",
]

PACK_METADATA = {
    "build_test": {
        "id": "build_test",
        "name": "Build & Test Runner",
        "short_name": "Build & Test",
        "description": "Detects the stack and runs install, build, and test commands in an isolated runner.",
        "category": "execution",
    },
    "static_checks": {
        "id": "static_checks",
        "name": "Static Checks",
        "short_name": "Static",
        "description": "Runs configured linters and type checkers, grouping findings by violation type.",
        "category": "static",
    },
    "secret_scan": {
        "id": "secret_scan",
        "name": "Secret & Leak Scan",
        "short_name": "Secrets",
        "description": "Scans source and output artifacts for keys, tokens, passwords, and PII without exposing values.",
        "category": "security",
    },
    "api_validator": {
        "id": "api_validator",
        "name": "API Output Validator",
        "short_name": "API Schema",
        "description": "Calls configured HTTP endpoints and validates status, JSON Schema, and required/forbidden fields.",
        "category": "output",
    },
    "golden_compare": {
        "id": "golden_compare",
        "name": "Golden Output Compare",
        "short_name": "Golden Diff",
        "description": "Compares freshly produced API, CLI, or file outputs against locked golden baselines.",
        "category": "output",
    },
    "rule_engine": {
        "id": "rule_engine",
        "name": "Rule Engine",
        "short_name": "Rules",
        "description": "Evaluates user-defined no-code rules and templates against captured outputs.",
        "category": "output",
    },
    "consistency_checks": {
        "id": "consistency_checks",
        "name": "Consistency Checks",
        "short_name": "Consistency",
        "description": "Verifies cross-field and cross-record invariants such as totals, counts, references, and uniqueness.",
        "category": "output",
    },
    "regression_compare": {
        "id": "regression_compare",
        "name": "Regression Compare",
        "short_name": "Regression",
        "description": "Compares current run issues and outputs against the prior run to surface regressions.",
        "category": "history",
    },
    "test_integrity": {
        "id": "test_integrity",
        "name": "Test Integrity",
        "short_name": "Test Integrity",
        "description": "Detects reward hacking: tampered tests, weakened assertions, skipped cases, coverage drops, and surviving mutants.",
        "category": "integrity",
    },
}
