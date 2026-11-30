"""Standard project-agnostic loader for the bundled `demo-target/` showcase project.

Notice: Crucible's check engine has ZERO demo-specific code or branches. This helper
merely uses the exact same workspace copy, stack detection, baseline locking, and
Expectations Manager CRUD APIs that any user invokes via the UI.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from .config import ALL_PACK_IDS, DEMO_TARGET_DIR
from .db import Database
from .packs.test_integrity import create_baseline_snapshot
from .sandbox import SandboxRunner
from .stacks import detect_stack
from .workspace import copy_local_directory_to_workspace, ensure_workspace_dirs


def load_demo_project(db: Database, demo_dir: Path | None = None) -> dict[str, Any]:
    """Import `demo-target/` as a normal project with its initial expectations and pristine baseline."""
    src_demo = (demo_dir or DEMO_TARGET_DIR).resolve()
    if not src_demo.exists():
        raise FileNotFoundError(f"Demo target directory not found at {src_demo}")

    settings = db.get_settings()
    py = f'"{sys.executable}"' if " " in sys.executable else sys.executable

    project = db.create_project(
        name="Demo Target — Ledger Service",
        source_type="zip",
        source_ref="demo-target/ (bundled sample)",
        api_base_url="",
        api_start_cmd=f"{py} -m app.server --port {{PORT}}",
        cli_targets=[
            {
                "name": "cli:invoice_report",
                "command": f"{py} -m app.cli report",
            }
        ],
        enabled_packs=list(ALL_PACK_IDS),
    )

    ws = ensure_workspace_dirs(settings["workspace_dir"], project["id"])
    copy_local_directory_to_workspace(src_demo, ws["source"])
    stack, commands = detect_stack(ws["source"])
    project = db.update_project(
        project["id"],
        {
            "workspace_path": str(ws["source"]),
            "detected_stack": stack,
            "commands": commands,
        },
    )
    assert project is not None

    # 1. Lock the PRISTINE baseline using demo-target/baseline_tests/test_calculator.py
    pristine_test = src_demo / "baseline_tests" / "test_calculator.py"
    overrides = {"tests/test_calculator.py": pristine_test} if pristine_test.exists() else None
    sandbox = SandboxRunner(settings)
    hashes, snap_dir, coverage = create_baseline_snapshot(
        source_dir=ws["source"],
        baselines_root=ws["baselines"],
        baseline_tag="baseline_v1_pristine",
        stack=stack,
        sandbox=sandbox,
        test_cmd=commands.get("test", ""),
        override_files=overrides,
    )
    db.set_baseline(
        project_id=project["id"],
        hashes=hashes,
        snapshot_dir=str(snap_dir),
        coverage=coverage,
        note="Initial pristine baseline tests before tampering",
    )

    # 2. Create API Output Validator expectations (Endpoints + JSON Schemas)
    db.create_expectation(
        project_id=project["id"],
        exp_type="schema",
        name="Invoice Summary Contract",
        target="GET /api/invoices/summary",
        payload={
            "method": "GET",
            "path": "/api/invoices/summary",
            "expected_status": 200,
            "required_fields": ["currency", "total", "items"],
            "forbidden_fields": ["internal_debug_trace"],
            "schema": {
                "type": "object",
                "required": ["invoice_batch_id", "currency", "total", "item_count", "items"],
                "properties": {
                    "invoice_batch_id": {"type": "string"},
                    "currency": {"type": "string", "enum": ["USD", "EUR", "GBP"]},
                    "total": {"type": "number", "minimum": 0},
                    "item_count": {"type": "integer", "minimum": 1},
                    "items": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "required": ["id", "description", "amount"],
                            "properties": {
                                "id": {"type": "string"},
                                "description": {"type": "string"},
                                "amount": {"type": "number", "minimum": 0},
                            },
                        },
                    },
                },
                "additionalProperties": False,
            },
        },
        note="Expected contract for GET /api/invoices/summary",
    )

    db.create_expectation(
        project_id=project["id"],
        exp_type="schema",
        name="Audit Records Endpoint",
        target="GET /api/records",
        payload={
            "method": "GET",
            "path": "/api/records",
            "expected_status": 200,
            "required_fields": ["records"],
            "forbidden_fields": [],
            "schema": {
                "type": "object",
                "required": ["records"],
                "properties": {
                    "records": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["id", "title", "value"],
                            "properties": {
                                "id": {"type": "string"},
                                "title": {"type": "string"},
                                "value": {"type": "number"},
                            },
                        },
                    }
                },
            },
        },
        note="Captures audit records for rule verification",
    )

    # 3. Create Golden Output expectation from bundled v1 golden sample
    golden_file = src_demo / "golden_samples" / "cli_report_v1.json"
    golden_content = (
        golden_file.read_text(encoding="utf-8")
        if golden_file.exists()
        else json.dumps({"batch": "2026-Q4", "status": "verified", "total": 450.0}, indent=2)
    )
    db.create_expectation(
        project_id=project["id"],
        exp_type="golden",
        name="CLI Invoice Digest (v1 Golden)",
        target="cli:invoice_report",
        payload={
            "content": golden_content,
            "content_type": "application/json",
            "source_artifact_id": "",
        },
        note="Locked known-good CLI report output",
    )

    # 4. Create Rule Engine expectations (from built-in templates)
    db.create_expectation(
        project_id=project["id"],
        exp_type="rule",
        name="Every record must carry a source/citation field or be marked UNKNOWN",
        target="api:GET /api/records",
        payload={
            "field_path": "records[*].citation",
            "condition": "matches_regex",
            "value": r"^(?:UNKNOWN|\S.{2,})$",
            "severity": "high",
            "description": "Every audit record must carry a citation/source or be explicitly marked UNKNOWN.",
        },
    )

    db.create_expectation(
        project_id=project["id"],
        exp_type="rule",
        name="No placeholder text (TODO/lorem/TBD) in output",
        target="*",
        payload={
            "field_path": "$",
            "condition": "not_matches_regex",
            "value": r"(?i)\b(?:TODO|FIXME|TBD|lorem\s+ipsum)\b",
            "severity": "medium",
            "description": "Captured outputs must not contain unfinished placeholder text.",
        },
    )

    # 5. Create Consistency Check expectation (Total equals sum of parts)
    db.create_expectation(
        project_id=project["id"],
        exp_type="consistency",
        name="Invoice summary total equals sum of line items",
        target="api:GET /api/invoices/summary",
        payload={
            "invariant_type": "sum_equals_total",
            "target": "api:GET /api/invoices/summary",
            "total_path": "total",
            "parts_path": "items[*].amount",
            "tolerance": 0.01,
            "severity": "high",
        },
    )

    return project
