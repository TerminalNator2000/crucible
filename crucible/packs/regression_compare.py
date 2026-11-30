"""Pack 8: Regression Compare.

Provides both:
- `compare_two_runs(db, base_run_id, target_run_id)` for the Run History & Compare UI.
- `RegressionComparePack` which compares the current run against the most recent
  completed prior run for the same project to highlight newly introduced issues,
  fixed issues, and output drifts.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from ..db import Database
from ..models import IssueDraft, PackResult
from . import CheckPack, PackContext
from .golden_compare import compute_side_by_side_diff


def compare_two_runs(db: Database, base_run_id: str, target_run_id: str) -> dict[str, Any]:
    """Compare Run A (base) vs Run B (target): issues fixed, introduced, persisting, and outputs drifted."""
    base_run = db.get_run(base_run_id)
    target_run = db.get_run(target_run_id)
    if not base_run or not target_run:
        raise ValueError("One or both run IDs were not found.")

    base_issues = db.list_issues(run_id=base_run_id)
    target_issues = db.list_issues(run_id=target_run_id)

    base_by_fp = {i["fingerprint"]: i for i in base_issues}
    target_by_fp = {i["fingerprint"]: i for i in target_issues}

    fixed = [i for fp, i in base_by_fp.items() if fp not in target_by_fp]
    introduced = [i for fp, i in target_by_fp.items() if fp not in base_by_fp]
    persisting = [i for fp, i in target_by_fp.items() if fp in base_by_fp]

    # Compare captured outputs by artifact name
    base_arts = {a["name"]: a for a in db.list_run_artifacts(base_run_id)}
    target_arts = {a["name"]: a for a in db.list_run_artifacts(target_run_id)}
    output_drifts: list[dict[str, Any]] = []

    for name, t_art in target_arts.items():
        b_art = base_arts.get(name)
        if not b_art:
            continue
        if b_art["sha256"] != t_art["sha256"]:
            b_text = Path(b_art["file_path"]).read_text(encoding="utf-8", errors="replace") if Path(b_art["file_path"]).exists() else ""
            t_text = Path(t_art["file_path"]).read_text(encoding="utf-8", errors="replace") if Path(t_art["file_path"]).exists() else ""
            diff = compute_side_by_side_diff(b_text, t_text, label=name)
            if diff["changed"]:
                output_drifts.append(
                    {
                        "name": name,
                        "base_sha256": b_art["sha256"][:12],
                        "target_sha256": t_art["sha256"][:12],
                        "added_lines": diff["added_lines"],
                        "removed_lines": diff["removed_lines"],
                        "rows": diff["rows"][:150],
                        "unified_diff": diff["unified_diff"],
                    }
                )

    return {
        "base_run": base_run,
        "target_run": target_run,
        "verdict_delta": f"{base_run['verdict']} -> {target_run['verdict']}",
        "summary": {
            "fixed_count": len(fixed),
            "introduced_count": len(introduced),
            "persisting_count": len(persisting),
            "output_drift_count": len(output_drifts),
        },
        "fixed": fixed,
        "introduced": introduced,
        "persisting": persisting,
        "output_drifts": output_drifts,
    }


class RegressionComparePack(CheckPack):
    pack_id = "regression_compare"
    name = "Regression Compare"

    def run(self, ctx: PackContext) -> PackResult:
        t0 = time.monotonic()
        logs: list[str] = []
        issues: list[IssueDraft] = []

        def emit(msg: str) -> None:
            logs.append(msg)
            ctx.log(self.pack_id, msg)

        runs = ctx.db.list_runs(project_id=ctx.project["id"], limit=10)
        prior_runs = [r for r in runs if r["id"] != ctx.run_id and r["status"] == "completed"]
        if not prior_runs:
            emit("No prior completed run exists yet to compare against. Reporting UNVERIFIED (baseline run).")
            return PackResult(
                pack_id=self.pack_id,
                status="unverified",
                duration_ms=int((time.monotonic() - t0) * 1000),
                summary="First completed run for this project — establishes regression baseline.",
                logs=logs,
            )

        prev = prior_runs[0]
        emit(f"Comparing current run ({ctx.run_id}) against prior run ({prev['id']} — {prev['verdict']}).")
        comparison = compare_two_runs(ctx.db, prev["id"], ctx.run_id)
        s = comparison["summary"]
        emit(
            f"Delta vs {prev['id']}: +{s['introduced_count']} newly introduced, "
            f"-{s['fixed_count']} fixed, {s['persisting_count']} persisting, "
            f"{s['output_drift_count']} output drift(s)."
        )

        # Report output drift between runs if outputs changed unexpectedly
        for drift in comparison["output_drifts"]:
            issues.append(
                IssueDraft(
                    pack=self.pack_id,
                    category="run_output_drift",
                    severity="medium",
                    title=f"Output changed since prior run: {drift['name']}",
                    explanation=(
                        f"Captured output '{drift['name']}' changed compared to prior run {prev['id']} "
                        f"(+{drift['added_lines']} / -{drift['removed_lines']} lines)."
                    ),
                    evidence_type="diff",
                    evidence_payload={
                        "base_run_id": prev["id"],
                        "target": drift["name"],
                        "added_lines": drift["added_lines"],
                        "removed_lines": drift["removed_lines"],
                        "unified_diff": drift["unified_diff"],
                        "rows": drift["rows"],
                    },
                    location=drift["name"],
                    reproduction=f"Open Run History & Compare and select {prev['id']} vs {ctx.run_id}.",
                    suggested_fix="Verify whether the output change since the previous run was intentional.",
                    fingerprint_key=f"run_drift:{drift['name']}",
                )
            )

        status = "warn" if (s["introduced_count"] > 0 or issues) else "pass"
        summary = (
            f"vs {prev['id']}: +{s['introduced_count']} new, -{s['fixed_count']} fixed, "
            f"{s['output_drift_count']} output drift(s)."
        )
        return PackResult(
            pack_id=self.pack_id,
            status=status,
            duration_ms=int((time.monotonic() - t0) * 1000),
            summary=summary,
            issues=issues,
            logs=logs,
            metrics={"prior_run_id": prev["id"], **s},
        )
