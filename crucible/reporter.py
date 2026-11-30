"""Markdown run report exporter and optional (clearly-labeled) AI-assist explainer.

Core principle:
- Pass/fail verdicts come exclusively from deterministic checks.
- Exported reports are readable by both non-technical stakeholders (plain-language
  executive summary of what was checked, what failed, and why it matters) and engineers.
- Raw secret values NEVER appear in exported reports.
"""
from __future__ import annotations

import json
from typing import Any

from .config import PACK_METADATA
from .models import SEVERITY_ORDER


def export_run_markdown(
    *,
    project: dict[str, Any],
    run: dict[str, Any],
    issues: list[dict[str, Any]],
    artifacts: list[dict[str, Any]],
) -> str:
    verdict = run.get("verdict", "UNVERIFIED")
    pack_results = run.get("pack_results") or {}
    sorted_issues = sorted(issues, key=lambda x: (SEVERITY_ORDER.get(x["severity"], 99), x["pack"], x["title"]))

    sev_counts = {"critical": 0, "high": 0, "medium": 0, "low": 0, "info": 0}
    for iss in sorted_issues:
        sev_counts[iss["severity"]] = sev_counts.get(iss["severity"], 0) + 1

    lines: list[str] = []
    lines.append(f"# Crucible Verification Report — {project['name']}")
    lines.append("")
    lines.append(f"**Verdict:** `{verdict}`  ")
    lines.append(f"**Run ID:** `{run['id']}`  ")
    lines.append(f"**Started:** {run.get('started_at', '')} | **Finished:** {run.get('finished_at') or 'In progress'}  ")
    lines.append(f"**Project Source:** `{project['source_type']}` (`{project.get('source_ref') or project.get('api_base_url') or 'local'}`) | **Stack:** `{project.get('detected_stack', 'unknown')}`  ")
    lines.append(f"**Runner Sandbox:** `{run.get('sandbox_mode', 'subprocess')}`")
    if run.get("sandbox_warning"):
        lines.append("")
        lines.append(f"> **Sandbox Notice:** {run['sandbox_warning']}")
    lines.append("")

    # Plain-language Executive Summary
    lines.append("## Executive Summary")
    lines.append("")
    if verdict == "FAIL":
        lines.append(
            f"Crucible ran **{len(pack_results)} deterministic verification pack(s)** on **{project['name']}** "
            f"and found **{len(sorted_issues)} issue(s)** "
            f"({sev_counts['critical']} critical, {sev_counts['high']} high, {sev_counts['medium']} medium, {sev_counts['low']} low). "
            "The build **did not pass verification** and should not be shipped until the critical and high issues below are resolved."
        )
    elif verdict == "PASS WITH WARNINGS":
        lines.append(
            f"Crucible ran **{len(pack_results)} verification pack(s)** on **{project['name']}**. "
            f"No critical or high failures occurred, but **{len(sorted_issues)} warning/medium/low issue(s)** "
            "or unverified packs need attention."
        )
    elif verdict == "UNVERIFIED":
        lines.append(
            f"Crucible completed **{len(pack_results)} pack(s)**, but no deterministic expectations were configured "
            "to prove correctness. Crucible reports **UNVERIFIED** rather than assuming output is correct."
        )
    else:
        lines.append(
            f"Crucible ran **{len(pack_results)} deterministic verification pack(s)** on **{project['name']}** "
            "with **0 issues** found. Every configured build, test, schema, golden, rule, and integrity check passed."
        )
    lines.append("")

    # What Was Checked
    lines.append("## What Was Checked")
    lines.append("")
    lines.append("| Check Pack | Status | Issues | Duration | Summary |")
    lines.append("| :--- | :---: | :---: | :---: | :--- |")
    for pid, res in pack_results.items():
        meta = PACK_METADATA.get(pid, {"name": pid})
        dur = f"{res.get('duration_ms', 0) / 1000:.2f}s"
        status = str(res.get("status", "unknown")).upper()
        cnt = res.get("issue_count", 0)
        summary = str(res.get("summary", "")).replace("|", "\\|")
        lines.append(f"| {meta['name']} | **{status}** | {cnt} | {dur} | {summary} |")
    lines.append("")

    # Findings
    lines.append("## Findings & Why They Matter")
    lines.append("")
    if not sorted_issues:
        lines.append("No issues were reported in this run.")
        lines.append("")
    else:
        for idx, iss in enumerate(sorted_issues, start=1):
            pack_name = PACK_METADATA.get(iss["pack"], {"name": iss["pack"]})["name"]
            reg_tag = " `[REGRESSION]`" if iss.get("is_regression") else ""
            lines.append(f"### {idx}. [{iss['severity'].upper()}] {iss['title']}{reg_tag}")
            lines.append("")
            lines.append(f"- **Pack:** {pack_name} (`{iss['category']}`)")
            lines.append(f"- **Location:** `{iss['location']}`")
            lines.append(f"- **Status:** `{iss['status']}` (seen {iss['times_seen']}x)")
            lines.append("")
            lines.append(f"**Why it matters:** {iss['explanation']}")
            lines.append("")

            ev = iss.get("evidence") or {}
            ev_type = iss.get("evidence_type", "text")

            if ev_type == "secret_redacted":
                lines.append("**Evidence (Redacted):**")
                lines.append(
                    f"- File/Source: `{ev.get('file')}`, Line `{ev.get('line')}`, Pattern Type: `{ev.get('pattern_type')}` (`{ev.get('redacted_marker', '[REDACTED]')}`)"
                )
                lines.append("")
            elif ev_type == "field_diff" and ev.get("diffs"):
                lines.append("**Field-Level Diff:**")
                lines.append("")
                lines.append("| Field Path | Expected | Actual | Detail |")
                lines.append("| :--- | :--- | :--- | :--- |")
                for d in ev["diffs"][:15]:
                    p = str(d.get("path", "")).replace("|", "\\|")
                    exp_v = json.dumps(d.get("expected")) if not isinstance(d.get("expected"), str) else d.get("expected")
                    act_v = json.dumps(d.get("actual")) if not isinstance(d.get("actual"), str) else d.get("actual")
                    msg = str(d.get("message", "")).replace("|", "\\|")
                    lines.append(f"| `{p}` | `{exp_v}` | `{act_v}` | {msg} |")
                lines.append("")
            elif ev_type in ("diff", "mutant") and ev.get("unified_diff"):
                lines.append("**Diff Evidence:**")
                lines.append("```diff")
                lines.append(str(ev["unified_diff"])[:2500])
                lines.append("```")
                lines.append("")
            elif ev_type == "log" and ev.get("excerpt"):
                lines.append("**Error Excerpt:**")
                lines.append("```text")
                lines.append(str(ev["excerpt"])[:2000])
                lines.append("```")
                lines.append("")
            elif ev:
                lines.append("**Evidence:**")
                lines.append("```json")
                lines.append(json.dumps(ev, indent=2)[:1500])
                lines.append("```")
                lines.append("")

            if iss.get("reproduction"):
                lines.append(f"**How to reproduce:** `{iss['reproduction']}`")
                lines.append("")
            if iss.get("suggested_fix"):
                lines.append(f"**Suggested fix:** {iss['suggested_fix']}")
                lines.append("")

    # Captured Outputs
    if artifacts:
        lines.append("## Captured Outputs")
        lines.append("")
        lines.append("| Artifact Name | Type | SHA-256 (prefix) |")
        lines.append("| :--- | :--- | :--- |")
        for a in artifacts:
            lines.append(f"| `{a['name']}` | `{a['artifact_type']}` | `{a['sha256'][:12]}` |")
        lines.append("")

    lines.append("---")
    lines.append("_Generated deterministically by Crucible. Pass/fail verdicts are decided solely by deterministic checks._")
    lines.append("")
    return "\n".join(lines)


def generate_optional_ai_assist(issue: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    """Optional explanatory assistant for an issue. Never affects pass/fail verdicts."""
    if not settings.get("ai_assist_enabled"):
        return {
            "enabled": False,
            "label": "AI Assist Disabled",
            "note": "Enable optional AI Assist in Settings to request issue explanations and fix coaching.",
        }

    cat = issue.get("category", "")
    pack = issue.get("pack", "")
    location = issue.get("location", "")
    title = issue.get("title", "")

    guidance_map = {
        "secret_leak": (
            "Security Priority: Credentials found in source or logs should be considered compromised. "
            "Step 1: Revoke/rotate the credential at its provider. Step 2: Replace the hardcoded literal with "
            "an environment variable lookup (e.g., os.environ['...']). Step 3: Scrub history if already pushed."
        ),
        "api_schema_mismatch": (
            "Contract Mismatch Analysis: The endpoint ran without raising an HTTP 500, which makes this a silent "
            "wrong-output bug. Review each row in the field-level diff table: verify serializer keys, cast numeric/string "
            "types explicitly, and strip internal debug fields before serializing responses."
        ),
        "golden_drift": (
            "Output Drift Analysis: Compare the left (golden) and right (actual) panes line by line. "
            "If the drift is a bug (e.g. altered totals, formatting, or missing fields), fix the producer. "
            "Only click 'Approve New Golden Version' after verifying the new behavior is an intentional product change."
        ),
        "hidden_by_test_change": (
            "Reward-Hacking Alert: This is one of the highest-signal findings in Crucible. The original locked "
            "baseline tests fail on the current implementation, while the modified tests hide the failure. "
            "Restore the pristine test first so it reproduces the failure locally, then fix the production function."
        ),
        "surviving_mutant": (
            "Mutation Gap Analysis: Crucible intentionally broke a conditional/return statement and your test suite "
            "did not notice. Add a targeted unit test covering both sides of the boundary condition and asserting the "
            "exact return value rather than only checking truthiness."
        ),
    }

    coaching = guidance_map.get(
        cat,
        f"Root-Cause Guidance ({pack}): Reproduce '{title}' at '{location}', isolate the smallest failing input, "
        "fix the underlying logic deterministically, and re-run Crucible to verify the issue closes cleanly.",
    )

    return {
        "enabled": True,
        "provider": "Optional AI Assist (Deterministic Local Coach — never decides pass/fail)",
        "disclaimer": "Informational guidance only. Pass/fail verdict is decided exclusively by deterministic checks.",
        "plain_english_summary": issue.get("explanation", ""),
        "recommended_action_plan": coaching,
        "verification_step": f"After fixing, re-run the '{pack}' pack in Crucible and confirm this issue does not reappear.",
    }
