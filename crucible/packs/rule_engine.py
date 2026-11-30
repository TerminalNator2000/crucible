"""Pack 6: No-Code Rule Engine + Built-in Rule Templates.

Supports field/JSON paths with wildcard indexing (e.g. `records[*].citation` or `$`),
and conditions:
- exists, not_exists
- equals, not_equals
- contains, not_contains
- matches_regex, not_matches_regex
- numeric_range (min/max)
- list_length (min/max)
- valid_json
- non_empty
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

from ..models import IssueDraft, PackResult
from . import CheckPack, PackContext

BUILTIN_RULE_TEMPLATES: list[dict[str, Any]] = [
    {
        "template_id": "no_placeholder_text",
        "name": "No placeholder text (TODO/lorem/TBD) in output",
        "description": "Fails if any captured output contains placeholder markers such as TODO, FIXME, TBD, or lorem ipsum.",
        "target": "*",
        "payload": {
            "field_path": "$",
            "condition": "not_matches_regex",
            "value": r"(?i)\b(?:TODO|FIXME|TBD|lorem\s+ipsum|placeholder)\b",
            "severity": "medium",
            "description": "Outputs must not leak unfinished placeholder text.",
        },
    },
    {
        "template_id": "citation_or_unknown",
        "name": "Every record must carry a source/citation field or be marked UNKNOWN",
        "description": "Checks that every item in `records[*]` has a non-empty `citation` (or `source`) string or explicit 'UNKNOWN'.",
        "target": "*",
        "payload": {
            "field_path": "records[*].citation",
            "condition": "matches_regex",
            "value": r"^(?:UNKNOWN|\S.{2,})$",
            "severity": "high",
            "description": "Every emitted record must cite its source or explicitly declare UNKNOWN.",
        },
    },
    {
        "template_id": "no_empty_required_fields",
        "name": "No empty required fields",
        "description": "Ensures a targeted field (or wildcard field across items) exists and is not null, empty string, or empty list.",
        "target": "*",
        "payload": {
            "field_path": "items[*].id",
            "condition": "non_empty",
            "value": "",
            "severity": "high",
            "description": "Required fields must be populated and non-empty.",
        },
    },
    {
        "template_id": "valid_json_output",
        "name": "Output must be valid JSON",
        "description": "Verifies the raw output payload parses cleanly as strict JSON.",
        "target": "*",
        "payload": {
            "field_path": "$",
            "condition": "valid_json",
            "value": "",
            "severity": "high",
            "description": "Structured outputs must be valid JSON.",
        },
    },
]

_MISSING = object()


def resolve_path(data: Any, field_path: str) -> list[tuple[str, Any]]:
    """Resolve a dot/wildcard JSON path into a list of (concrete_path, value_or_MISSING).

    Examples:
      "$" -> [("$", data)]
      "records[*].citation" -> [("records[0].citation", "src-1"), ("records[1].citation", _MISSING)]
      "summary.total" -> [("summary.total", 42)]
    """
    path = (field_path or "$").strip()
    if path in ("", "$"):
        return [("$", data)]

    cleaned = path[2:] if path.startswith("$.") else path.lstrip("$")
    segments = [s for s in cleaned.split(".") if s]

    current: list[tuple[str, Any]] = [("$", data)]
    for seg in segments:
        next_nodes: list[tuple[str, Any]] = []
        is_wildcard = seg.endswith("[*]")
        idx_match = re.match(r"^([^\[]+)\[(\d+)\]$", seg)
        base_key = seg[:-3] if is_wildcard else (idx_match.group(1) if idx_match else seg)

        for cur_path, cur_val in current:
            if cur_val is _MISSING:
                next_nodes.append((f"{cur_path}.{seg}", _MISSING))
                continue

            if base_key:
                if isinstance(cur_val, dict) and base_key in cur_val:
                    sub = cur_val[base_key]
                    sub_path = f"{cur_path}.{base_key}"
                else:
                    next_nodes.append((f"{cur_path}.{seg}", _MISSING))
                    continue
            else:
                sub = cur_val
                sub_path = cur_path

            if is_wildcard:
                if isinstance(sub, list):
                    for i, elem in enumerate(sub):
                        next_nodes.append((f"{sub_path}[{i}]", elem))
                else:
                    next_nodes.append((f"{sub_path}[*]", _MISSING))
            elif idx_match:
                idx = int(idx_match.group(2))
                if isinstance(sub, list) and 0 <= idx < len(sub):
                    next_nodes.append((f"{sub_path}[{idx}]", sub[idx]))
                else:
                    next_nodes.append((f"{sub_path}[{idx}]", _MISSING))
            else:
                next_nodes.append((sub_path, sub))

        current = next_nodes
    return current


def evaluate_rule(
    rule: dict[str, Any],
    raw_text: str,
    parsed_json: Any,
    target_label: str,
) -> list[dict[str, Any]]:
    """Evaluate a single rule payload against an output artifact. Returns list of violations."""
    field_path = (rule.get("field_path") or "$").strip()
    condition = (rule.get("condition") or "exists").strip().lower()
    expected = rule.get("value")
    min_val = rule.get("min")
    max_val = rule.get("max")

    # Special raw-text condition: valid_json
    if condition == "valid_json":
        try:
            json.loads(raw_text)
            return []
        except Exception as exc:
            return [
                {
                    "target": target_label,
                    "path": "$",
                    "condition": condition,
                    "expected": "valid JSON",
                    "actual": raw_text[:200],
                    "message": f"Output is not valid JSON: {exc}",
                }
            ]

    # When field_path is "$" and text-based regex/contains runs on raw output
    if field_path in ("", "$") and condition in ("contains", "not_contains", "matches_regex", "not_matches_regex"):
        nodes = [("$", raw_text)]
    else:
        if parsed_json is None:
            # If the rule explicitly targets a JSON path on a non-JSON output, skip wildcard targets
            # unless target was explicitly bound.
            return []
        # If wildcard parent doesn't exist in this artifact (when target == "*"), don't false-positive
        if "[*]" in field_path:
            parent_key = field_path.lstrip("$.").split("[*]")[0].split(".")[0]
            if isinstance(parsed_json, dict) and parent_key not in parsed_json:
                return []
        nodes = resolve_path(parsed_json, field_path)

    violations: list[dict[str, Any]] = []
    for cpath, val in nodes:
        is_missing = val is _MISSING
        failed = False
        msg = ""

        if condition == "exists":
            if is_missing or val is None:
                failed = True
                msg = f"Expected field at '{cpath}' to exist, but it was missing/null."
        elif condition == "not_exists":
            if not is_missing and val is not None:
                failed = True
                msg = f"Field at '{cpath}' must not exist, but found {val!r}."
        elif condition == "non_empty":
            if is_missing or val is None or (isinstance(val, (str, list, dict)) and len(val) == 0) or (isinstance(val, str) and not val.strip()):
                failed = True
                msg = f"Field at '{cpath}' must be non-empty, got {('<missing>' if is_missing else repr(val))}."
        elif condition == "equals":
            if is_missing or str(val) != str(expected):
                # Also allow exact JSON equality
                if is_missing or val != expected:
                    failed = True
                    msg = f"Expected '{cpath}' == {expected!r}, got {('<missing>' if is_missing else repr(val))}."
        elif condition == "not_equals":
            if not is_missing and (val == expected or str(val) == str(expected)):
                failed = True
                msg = f"Expected '{cpath}' != {expected!r}, but it matched."
        elif condition == "contains":
            s = "" if is_missing or val is None else (val if isinstance(val, str) else json.dumps(val))
            if str(expected) not in s:
                failed = True
                msg = f"Expected '{cpath}' to contain {expected!r}."
        elif condition == "not_contains":
            s = "" if is_missing or val is None else (val if isinstance(val, str) else json.dumps(val))
            if str(expected) in s:
                failed = True
                msg = f"Expected '{cpath}' NOT to contain {expected!r}, but substring was found."
        elif condition == "matches_regex":
            s = "" if is_missing or val is None else str(val)
            if is_missing or not re.search(str(expected), s):
                failed = True
                msg = f"Value at '{cpath}' ({('<missing>' if is_missing else repr(val))}) did not match /{expected}/."
        elif condition == "not_matches_regex":
            s = "" if is_missing or val is None else (val if isinstance(val, str) else json.dumps(val))
            m = re.search(str(expected), s)
            if m:
                failed = True
                msg = f"Forbidden pattern /{expected}/ matched '{m.group(0)}' at '{cpath}'."
        elif condition == "numeric_range":
            if is_missing or not isinstance(val, (int, float)) or isinstance(val, bool):
                failed = True
                msg = f"Expected numeric value at '{cpath}', got {('<missing>' if is_missing else repr(val))}."
            else:
                lo = float(min_val) if min_val not in (None, "") else None
                hi = float(max_val) if max_val not in (None, "") else None
                if lo is not None and val < lo:
                    failed = True
                    msg = f"Numeric value {val} at '{cpath}' is below minimum {lo}."
                elif hi is not None and val > hi:
                    failed = True
                    msg = f"Numeric value {val} at '{cpath}' exceeds maximum {hi}."
        elif condition == "list_length":
            if is_missing or not isinstance(val, list):
                failed = True
                msg = f"Expected list at '{cpath}', got {('<missing>' if is_missing else type(val).__name__)}."
            else:
                lo = int(min_val) if min_val not in (None, "") else None
                hi = int(max_val) if max_val not in (None, "") else None
                if lo is not None and len(val) < lo:
                    failed = True
                    msg = f"List at '{cpath}' has length {len(val)}, below minimum {lo}."
                elif hi is not None and len(val) > hi:
                    failed = True
                    msg = f"List at '{cpath}' has length {len(val)}, above maximum {hi}."

        if failed:
            violations.append(
                {
                    "target": target_label,
                    "path": cpath,
                    "condition": condition,
                    "expected": expected if expected not in (None, "") else {"min": min_val, "max": max_val},
                    "actual": "<missing>" if is_missing else (val if not isinstance(val, str) or len(val) < 200 else val[:200] + "…"),
                    "message": msg,
                }
            )
    return violations


class RuleEnginePack(CheckPack):
    pack_id = "rule_engine"
    name = "Rule Engine"

    def run(self, ctx: PackContext) -> PackResult:
        t0 = time.monotonic()
        logs: list[str] = []
        issues: list[IssueDraft] = []

        def emit(msg: str) -> None:
            logs.append(msg)
            ctx.log(self.pack_id, msg)

        rules = ctx.db.list_expectations(ctx.project["id"], exp_type="rule")
        if not rules:
            emit("No rules configured for this project. Reporting UNVERIFIED.")
            return PackResult(
                pack_id=self.pack_id,
                status="unverified",
                duration_ms=int((time.monotonic() - t0) * 1000),
                summary="No output rules configured (unverified).",
                logs=logs,
            )

        if not ctx.captured_outputs:
            emit("Rules exist, but no outputs were captured in this run. Reporting UNVERIFIED.")
            return PackResult(
                pack_id=self.pack_id,
                status="unverified",
                duration_ms=int((time.monotonic() - t0) * 1000),
                summary="No captured outputs available for rule evaluation (unverified).",
                logs=logs,
            )

        emit(f"Evaluating {len(rules)} rule(s) across {len(ctx.captured_outputs)} captured output(s).")
        evaluated = 0
        for exp in rules:
            payload = exp["payload"] or {}
            target_pattern = (exp.get("target") or "*").strip()
            severity = payload.get("severity") or "high"
            matched_targets = [
                (k, v)
                for k, v in ctx.captured_outputs.items()
                if target_pattern in ("*", "", "all") or k == target_pattern or target_pattern in k
            ]
            if not matched_targets:
                emit(f"  - Rule '{exp['name']}' target '{target_pattern}' matched 0 captured outputs.")
                continue

            evaluated += 1
            all_violations: list[dict[str, Any]] = []
            for tname, cap in matched_targets:
                all_violations.extend(
                    evaluate_rule(payload, cap.get("text", ""), cap.get("parsed_json"), tname)
                )

            if all_violations:
                first = all_violations[0]
                loc = f"{first['target']} :: {first['path']}"
                emit(f"  ✗ Rule '{exp['name']}' failed with {len(all_violations)} violation(s) (e.g. {loc}).")
                issues.append(
                    IssueDraft(
                        pack=self.pack_id,
                        category="rule_violation",
                        severity=severity,
                        title=f"Rule violated: {exp['name']} ({len(all_violations)} hit{'s' if len(all_violations) != 1 else ''})",
                        explanation=(
                            (payload.get("description") or f"User rule '{exp['name']}' failed.")
                            + f" Detected {len(all_violations)} violation(s) on '{payload.get('field_path', '$')}' "
                            f"using condition '{payload.get('condition')}'."
                        ),
                        evidence_type="field_diff",
                        evidence_payload={
                            "rule_name": exp["name"],
                            "rule_definition": payload,
                            "violation_count": len(all_violations),
                            "diffs": all_violations[:30],
                        },
                        location=loc,
                        reproduction=f"Evaluate rule '{exp['name']}' against output '{first['target']}'.",
                        suggested_fix=(
                            "Fix the output producer so every matching record satisfies the rule constraint, "
                            "or review the rule definition in Expectations Manager → Rules."
                        ),
                        fingerprint_key=f"rule:{exp['id']}:{first['target']}",
                    )
                )
            else:
                emit(f"  ✓ Rule '{exp['name']}' passed across {len(matched_targets)} output(s).")

        if evaluated == 0:
            return PackResult(
                pack_id=self.pack_id,
                status="unverified",
                duration_ms=int((time.monotonic() - t0) * 1000),
                summary="Configured rules did not match any captured output targets.",
                logs=logs,
            )

        status = "fail" if any(i.severity in ("critical", "high") for i in issues) else ("warn" if issues else "pass")
        summary = (
            f"{len(issues)} rule(s) violated out of {evaluated} evaluated."
            if issues
            else f"All {evaluated} output rule(s) passed."
        )
        return PackResult(
            pack_id=self.pack_id,
            status=status,
            duration_ms=int((time.monotonic() - t0) * 1000),
            summary=summary,
            issues=issues,
            logs=logs,
            metrics={"evaluated": evaluated, "failed": len(issues)},
        )
