"""Pack 7: Consistency Checks (cross-field & cross-record invariants).

Built-in templates:
1. sum_equals_total — declared total field equals the sum of part amounts (with float tolerance).
2. cross_count_match — count field in output A equals list length (or count) in output B.
3. referential_integrity — every ID referenced in output A exists in the ID set of output B.
4. unique_ids — no duplicate IDs inside a list in an output.
"""
from __future__ import annotations

import time
from collections import Counter
from typing import Any

from ..models import IssueDraft, PackResult
from . import CheckPack, PackContext
from .rule_engine import _MISSING, resolve_path

CONSISTENCY_TEMPLATES: list[dict[str, Any]] = [
    {
        "template_id": "sum_equals_total",
        "name": "Total equals sum of parts",
        "description": "Verifies that a summary total field matches the arithmetic sum of line-item amounts.",
        "payload": {
            "invariant_type": "sum_equals_total",
            "total_path": "total",
            "parts_path": "items[*].amount",
            "tolerance": 0.01,
            "severity": "high",
        },
    },
    {
        "template_id": "cross_count_match",
        "name": "Counts match across endpoints/outputs",
        "description": "Verifies that a count value in one output equals the actual item count in another output.",
        "payload": {
            "invariant_type": "cross_count_match",
            "left_target": "api:GET /api/invoices/summary",
            "left_path": "item_count",
            "right_target": "api:GET /api/invoices",
            "right_path": "invoices",
            "severity": "high",
        },
    },
    {
        "template_id": "referential_integrity",
        "name": "Referenced IDs exist in target output",
        "description": "Checks that every foreign-key ID referenced in one output exists in the master ID list of another.",
        "payload": {
            "invariant_type": "referential_integrity",
            "source_target": "api:GET /api/invoices",
            "source_path": "invoices[*].customer_id",
            "ref_target": "api:GET /api/customers",
            "ref_path": "customers[*].id",
            "severity": "high",
        },
    },
    {
        "template_id": "unique_ids",
        "name": "No duplicate IDs",
        "description": "Verifies that every record in a list carries a unique identifier.",
        "payload": {
            "invariant_type": "unique_ids",
            "id_path": "invoices[*].id",
            "severity": "high",
        },
    },
]


def _extract_values(data: Any, path: str) -> list[Any]:
    return [v for _p, v in resolve_path(data, path) if v is not _MISSING]


def evaluate_consistency_invariant(
    invariant: dict[str, Any],
    default_target: str,
    captured_outputs: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    """Evaluate a consistency invariant. Returns a violation dict or None if passed/unapplicable."""
    itype = invariant.get("invariant_type")

    if itype == "sum_equals_total":
        target = invariant.get("target") or default_target
        cap = captured_outputs.get(target)
        if not cap or cap.get("parsed_json") is None:
            return None
        data = cap["parsed_json"]
        totals = _extract_values(data, invariant.get("total_path", "total"))
        parts = _extract_values(data, invariant.get("parts_path", "items[*].amount"))
        if not totals:
            return {
                "kind": "missing_total",
                "target": target,
                "message": f"Declared total field '{invariant.get('total_path')}' not found in '{target}'.",
                "expected": "numeric total",
                "actual": "<missing>",
            }
        try:
            declared = float(totals[0])
            computed = round(sum(float(x) for x in parts), 6)
        except (TypeError, ValueError) as exc:
            return {
                "kind": "non_numeric_total",
                "target": target,
                "message": f"Non-numeric value encountered while summing parts: {exc}",
                "expected": "numeric values",
                "actual": {"declared": totals[0], "parts": parts},
            }
        tol = float(invariant.get("tolerance", 0.01))
        delta = round(declared - computed, 6)
        if abs(delta) > tol:
            return {
                "kind": "sum_mismatch",
                "target": target,
                "declared_total": declared,
                "computed_sum": computed,
                "delta": delta,
                "parts_count": len(parts),
                "parts": parts,
                "message": (
                    f"Declared total ({declared}) does not equal sum of {len(parts)} part(s) "
                    f"({computed}); discrepancy = {delta:+.2f}."
                ),
            }
        return None

    if itype == "unique_ids":
        target = invariant.get("target") or default_target
        cap = captured_outputs.get(target)
        if not cap or cap.get("parsed_json") is None:
            return None
        ids = _extract_values(cap["parsed_json"], invariant.get("id_path", "items[*].id"))
        counts = Counter(ids)
        dupes = {str(k): v for k, v in counts.items() if v > 1}
        if dupes:
            return {
                "kind": "duplicate_ids",
                "target": target,
                "id_path": invariant.get("id_path"),
                "duplicates": dupes,
                "total_records": len(ids),
                "message": f"Found {len(dupes)} duplicate ID(s) at '{invariant.get('id_path')}': {', '.join(dupes.keys())}.",
            }
        return None

    if itype == "cross_count_match":
        left_target = invariant.get("left_target") or default_target
        right_target = invariant.get("right_target") or default_target
        lcap = captured_outputs.get(left_target)
        rcap = captured_outputs.get(right_target)
        if not lcap or not rcap or lcap.get("parsed_json") is None or rcap.get("parsed_json") is None:
            return None
        lvals = _extract_values(lcap["parsed_json"], invariant.get("left_path", "count"))
        rvals = _extract_values(rcap["parsed_json"], invariant.get("right_path", "items"))
        if not lvals or not rvals:
            return None
        left_count = len(lvals[0]) if isinstance(lvals[0], list) else int(lvals[0])
        right_count = len(rvals[0]) if isinstance(rvals[0], list) else int(rvals[0])
        if left_count != right_count:
            return {
                "kind": "cross_count_mismatch",
                "left_target": left_target,
                "left_count": left_count,
                "right_target": right_target,
                "right_count": right_count,
                "message": (
                    f"Count mismatch: '{left_target}' ({invariant.get('left_path')}) reports {left_count}, "
                    f"but '{right_target}' ({invariant.get('right_path')}) has {right_count}."
                ),
            }
        return None

    if itype == "referential_integrity":
        src_target = invariant.get("source_target") or default_target
        ref_target = invariant.get("ref_target") or default_target
        scap = captured_outputs.get(src_target)
        rcap = captured_outputs.get(ref_target)
        if not scap or not rcap or scap.get("parsed_json") is None or rcap.get("parsed_json") is None:
            return None
        src_ids = _extract_values(scap["parsed_json"], invariant.get("source_path", ""))
        ref_ids = set(_extract_values(rcap["parsed_json"], invariant.get("ref_path", "")))
        missing = sorted({str(x) for x in src_ids if x not in ref_ids})
        if missing:
            return {
                "kind": "dangling_references",
                "source_target": src_target,
                "ref_target": ref_target,
                "missing_ids": missing,
                "message": f"{len(missing)} ID(s) referenced in '{src_target}' do not exist in '{ref_target}': {', '.join(missing[:10])}.",
            }
        return None

    return None


class ConsistencyChecksPack(CheckPack):
    pack_id = "consistency_checks"
    name = "Consistency Checks"

    def run(self, ctx: PackContext) -> PackResult:
        t0 = time.monotonic()
        logs: list[str] = []
        issues: list[IssueDraft] = []

        def emit(msg: str) -> None:
            logs.append(msg)
            ctx.log(self.pack_id, msg)

        checks = ctx.db.list_expectations(ctx.project["id"], exp_type="consistency")
        if not checks:
            emit("No consistency invariants configured for this project. Reporting UNVERIFIED.")
            return PackResult(
                pack_id=self.pack_id,
                status="unverified",
                duration_ms=int((time.monotonic() - t0) * 1000),
                summary="No consistency invariants configured (unverified).",
                logs=logs,
            )

        if not ctx.captured_outputs:
            emit("Consistency checks exist, but no outputs were captured in this run. Reporting UNVERIFIED.")
            return PackResult(
                pack_id=self.pack_id,
                status="unverified",
                duration_ms=int((time.monotonic() - t0) * 1000),
                summary="No captured outputs available for consistency checks.",
                logs=logs,
            )

        emit(f"Evaluating {len(checks)} cross-field / cross-record consistency invariant(s).")
        for exp in checks:
            payload = exp["payload"] or {}
            severity = payload.get("severity") or "high"
            violation = evaluate_consistency_invariant(payload, exp["target"], ctx.captured_outputs)
            if violation:
                emit(f"  ✗ Invariant '{exp['name']}' failed: {violation['message']}")
                issues.append(
                    IssueDraft(
                        pack=self.pack_id,
                        category=f"consistency_{violation['kind']}",
                        severity=severity,
                        title=f"Consistency invariant failed: {exp['name']}",
                        explanation=(
                            f"{violation['message']} Cross-field/cross-record invariants catch silent data corruption "
                            "even when individual fields appear syntactically valid."
                        ),
                        evidence_type="json",
                        evidence_payload={
                            "invariant_name": exp["name"],
                            "invariant_config": payload,
                            "violation": violation,
                        },
                        location=exp["target"] or payload.get("left_target") or payload.get("source_target") or "outputs",
                        reproduction=f"Re-fetch target outputs and verify invariant '{exp['name']}'.",
                        suggested_fix="Audit the aggregation, deduplication, or join logic producing the inconsistent outputs.",
                        fingerprint_key=f"consistency:{exp['id']}",
                    )
                )
            else:
                emit(f"  ✓ Invariant '{exp['name']}' passed.")

        status = "fail" if issues else "pass"
        summary = (
            f"{len(issues)} consistency invariant(s) failed out of {len(checks)}."
            if issues
            else f"All {len(checks)} consistency invariant(s) passed."
        )
        return PackResult(
            pack_id=self.pack_id,
            status=status,
            duration_ms=int((time.monotonic() - t0) * 1000),
            summary=summary,
            issues=issues,
            logs=logs,
            metrics={"checked": len(checks), "failed": len(issues)},
        )
