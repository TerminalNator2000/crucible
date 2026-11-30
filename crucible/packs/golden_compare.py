"""Pack 5: Golden Output Compare.

Compares freshly produced outputs (API responses, CLI command stdout, generated files)
against locked, versioned golden baselines and produces structured side-by-side diffs.
"""
from __future__ import annotations

import difflib
import json
import time
from typing import Any

from ..models import IssueDraft, PackResult
from . import CheckPack, PackContext


def normalize_for_diff(text: str) -> str:
    """Canonicalize JSON for deterministic diffing, or normalize line endings for plain text."""
    stripped = (text or "").strip()
    if not stripped:
        return ""
    try:
        parsed = json.loads(stripped)
        return json.dumps(parsed, indent=2, sort_keys=True) + "\n"
    except json.JSONDecodeError:
        return text.replace("\r\n", "\n")


def compute_side_by_side_diff(expected_text: str, actual_text: str, label: str = "output") -> dict[str, Any]:
    """Compute both unified diff text and structured side-by-side rows for the UI."""
    norm_exp = normalize_for_diff(expected_text)
    norm_act = normalize_for_diff(actual_text)
    exp_lines = norm_exp.splitlines()
    act_lines = norm_act.splitlines()

    if exp_lines == act_lines:
        return {
            "changed": False,
            "unified_diff": "",
            "rows": [],
            "added_lines": 0,
            "removed_lines": 0,
        }

    unified = "\n".join(
        difflib.unified_diff(
            exp_lines,
            act_lines,
            fromfile=f"golden ({label})",
            tofile=f"actual ({label})",
            lineterm="",
        )
    )

    sm = difflib.SequenceMatcher(a=exp_lines, b=act_lines)
    rows: list[dict[str, Any]] = []
    added = 0
    removed = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                rows.append(
                    {
                        "type": "equal",
                        "left_no": i1 + k + 1,
                        "left": exp_lines[i1 + k],
                        "right_no": j1 + k + 1,
                        "right": act_lines[j1 + k],
                    }
                )
        elif tag == "replace":
            span = max(i2 - i1, j2 - j1)
            for k in range(span):
                l_idx = i1 + k if i1 + k < i2 else None
                r_idx = j1 + k if j1 + k < j2 else None
                if l_idx is not None:
                    removed += 1
                if r_idx is not None:
                    added += 1
                rows.append(
                    {
                        "type": "replace",
                        "left_no": l_idx + 1 if l_idx is not None else None,
                        "left": exp_lines[l_idx] if l_idx is not None else "",
                        "right_no": r_idx + 1 if r_idx is not None else None,
                        "right": act_lines[r_idx] if r_idx is not None else "",
                    }
                )
        elif tag == "delete":
            for k in range(i1, i2):
                removed += 1
                rows.append(
                    {
                        "type": "delete",
                        "left_no": k + 1,
                        "left": exp_lines[k],
                        "right_no": None,
                        "right": "",
                    }
                )
        elif tag == "insert":
            for k in range(j1, j2):
                added += 1
                rows.append(
                    {
                        "type": "insert",
                        "left_no": None,
                        "left": "",
                        "right_no": k + 1,
                        "right": act_lines[k],
                    }
                )

    return {
        "changed": True,
        "unified_diff": unified,
        "rows": rows[:400],
        "added_lines": added,
        "removed_lines": removed,
    }


class GoldenComparePack(CheckPack):
    pack_id = "golden_compare"
    name = "Golden Output Compare"

    def run(self, ctx: PackContext) -> PackResult:
        t0 = time.monotonic()
        logs: list[str] = []
        issues: list[IssueDraft] = []

        def emit(msg: str) -> None:
            logs.append(msg)
            ctx.log(self.pack_id, msg)

        goldens = ctx.db.list_expectations(ctx.project["id"], exp_type="golden")
        if not goldens:
            emit("No golden output expectations defined for this project. Reporting UNVERIFIED.")
            return PackResult(
                pack_id=self.pack_id,
                status="unverified",
                duration_ms=int((time.monotonic() - t0) * 1000),
                summary="No golden outputs locked (unverified).",
                logs=logs,
            )

        emit(f"Comparing {len(goldens)} golden output baseline(s) against freshly captured run outputs.")
        compared = 0
        for exp in goldens:
            target = exp["target"]
            payload = exp["payload"] or {}
            golden_content = payload.get("content", "")
            version = exp["version"]

            actual_cap = ctx.captured_outputs.get(target)
            if not actual_cap:
                # Try reading a generated file from source_dir if target starts with "file:"
                if target.startswith("file:") and ctx.source_dir:
                    rel_path = target[len("file:") :].lstrip("/\\")
                    fpath = (ctx.source_dir / rel_path).resolve()
                    if fpath.exists() and fpath.is_file():
                        text = fpath.read_text(encoding="utf-8", errors="replace")
                        art = ctx.save_artifact(
                            pack=self.pack_id,
                            name=target,
                            artifact_type="file",
                            content=text,
                            content_type="text/plain",
                            filename=f"file_{rel_path.replace('/', '_')}",
                        )
                        actual_cap = {"text": text, "artifact_id": art["id"], "target_name": target}
                        ctx.captured_outputs[target] = actual_cap

            if not actual_cap:
                emit(f"  ! Golden target '{target}' was not produced during this run.")
                issues.append(
                    IssueDraft(
                        pack=self.pack_id,
                        category="golden_missing_output",
                        severity="medium",
                        title=f"Golden target output missing: {exp['name']}",
                        explanation=(
                            f"Golden expectation '{exp['name']}' (v{version}) binds to '{target}', "
                            "but that output was not produced in this run."
                        ),
                        evidence_type="text",
                        evidence_payload={"target": target, "golden_version": version},
                        location=target,
                        reproduction=f"Ensure target '{target}' (CLI command, API endpoint, or file) is enabled for this run.",
                        suggested_fix="Verify the CLI target or API endpoint producing this output is configured and succeeding.",
                        fingerprint_key=f"golden_missing:{exp['id']}",
                    )
                )
                continue

            compared += 1
            actual_text = actual_cap.get("text", "")
            diff = compute_side_by_side_diff(golden_content, actual_text, label=exp["name"])
            if diff["changed"]:
                emit(
                    f"  ✗ Drift detected on '{exp['name']}' (v{version}): "
                    f"+{diff['added_lines']} / -{diff['removed_lines']} line(s)."
                )
                issues.append(
                    IssueDraft(
                        pack=self.pack_id,
                        category="golden_drift",
                        severity="high",
                        title=f"Golden output drifted: {exp['name']} (v{version})",
                        explanation=(
                            f"Output '{target}' diverged from locked golden baseline '{exp['name']}' (version {version}). "
                            f"{diff['removed_lines']} expected line(s) changed/removed and {diff['added_lines']} line(s) added. "
                            "Either the code introduced unintended output drift, or the golden needs explicit user approval."
                        ),
                        evidence_type="diff",
                        evidence_payload={
                            "expectation_id": exp["id"],
                            "golden_name": exp["name"],
                            "golden_version": version,
                            "target": target,
                            "added_lines": diff["added_lines"],
                            "removed_lines": diff["removed_lines"],
                            "unified_diff": diff["unified_diff"],
                            "rows": diff["rows"],
                        },
                        location=target,
                        reproduction=f"Re-produce '{target}' and compare against Golden '{exp['name']}' v{version}.",
                        suggested_fix=(
                            "Fix the code change causing the unexpected output drift. If the new output is genuinely "
                            "intended, explicitly approve the new version in Expectations Manager → Golden Outputs."
                        ),
                        fingerprint_key=f"golden_drift:{exp['id']}",
                    )
                )
            else:
                emit(f"  ✓ '{exp['name']}' (v{version}) matches locked golden output exactly.")

        status = "fail" if issues else "pass"
        summary = (
            f"{len(issues)} golden output drift/missing issue(s) across {len(goldens)} baseline(s)."
            if issues
            else f"All {compared} golden output(s) matched locked baselines."
        )
        return PackResult(
            pack_id=self.pack_id,
            status=status,
            duration_ms=int((time.monotonic() - t0) * 1000),
            summary=summary,
            issues=issues,
            logs=logs,
            metrics={"compared": compared, "drifted": len(issues)},
        )
