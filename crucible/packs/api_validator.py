"""Pack 4: API Output Validator + deterministic JSON Schema Validator & Schema Generator.

Calls configured endpoints, records responses as captured artifacts, and validates:
- HTTP status code
- JSON Schema (recursive Draft 7 / 2020-12 subset: type, required, properties, items,
  enum, const, minimum, maximum, minLength, maxLength, pattern, minItems, maxItems,
  additionalProperties, nullable/union types)
- Required dot-paths and forbidden dot-paths
Emits field-level diffs for every mismatch.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from ..models import IssueDraft, PackResult
from . import CheckPack, PackContext


def _json_type_name(val: Any) -> str:
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "boolean"
    if isinstance(val, int):
        return "integer"
    if isinstance(val, float):
        return "number"
    if isinstance(val, str):
        return "string"
    if isinstance(val, list):
        return "array"
    if isinstance(val, dict):
        return "object"
    return type(val).__name__


def _matches_type(val: Any, expected: str | list[str]) -> bool:
    allowed = expected if isinstance(expected, list) else [expected]
    actual = _json_type_name(val)
    for t in allowed:
        if t == actual:
            return True
        if t == "number" and actual == "integer":
            return True
    return False


def validate_json_schema(data: Any, schema: dict[str, Any], path: str = "$") -> list[dict[str, Any]]:
    """Validate JSON data against a JSON Schema dict and return a list of field-level diffs."""
    errors: list[dict[str, Any]] = []
    if not isinstance(schema, dict):
        return errors

    if "type" in schema:
        if not _matches_type(data, schema["type"]):
            errors.append(
                {
                    "path": path,
                    "kind": "type_mismatch",
                    "expected": schema["type"],
                    "actual": _json_type_name(data),
                    "actual_value": data,
                    "message": f"Expected type {schema['type']}, got {_json_type_name(data)}",
                }
            )
            return errors

    if "const" in schema and data != schema["const"]:
        errors.append(
            {
                "path": path,
                "kind": "const_mismatch",
                "expected": schema["const"],
                "actual": data,
                "message": f"Expected constant value {schema['const']!r}, got {data!r}",
            }
        )

    if "enum" in schema and data not in schema["enum"]:
        errors.append(
            {
                "path": path,
                "kind": "enum_mismatch",
                "expected": schema["enum"],
                "actual": data,
                "message": f"Value {data!r} is not in allowed enum {schema['enum']}",
            }
        )

    if isinstance(data, str):
        if "minLength" in schema and len(data) < schema["minLength"]:
            errors.append(
                {
                    "path": path,
                    "kind": "min_length",
                    "expected": f"length >= {schema['minLength']}",
                    "actual": f"length {len(data)}",
                    "message": f"String shorter than minLength {schema['minLength']}",
                }
            )
        if "maxLength" in schema and len(data) > schema["maxLength"]:
            errors.append(
                {
                    "path": path,
                    "kind": "max_length",
                    "expected": f"length <= {schema['maxLength']}",
                    "actual": f"length {len(data)}",
                    "message": f"String longer than maxLength {schema['maxLength']}",
                }
            )
        if "pattern" in schema and not re.search(schema["pattern"], data):
            errors.append(
                {
                    "path": path,
                    "kind": "pattern_mismatch",
                    "expected": f"regex /{schema['pattern']}/",
                    "actual": data,
                    "message": f"String {data!r} does not match pattern {schema['pattern']!r}",
                }
            )

    if isinstance(data, (int, float)) and not isinstance(data, bool):
        if "minimum" in schema and data < schema["minimum"]:
            errors.append(
                {
                    "path": path,
                    "kind": "minimum",
                    "expected": f">= {schema['minimum']}",
                    "actual": data,
                    "message": f"Value {data} is below minimum {schema['minimum']}",
                }
            )
        if "maximum" in schema and data > schema["maximum"]:
            errors.append(
                {
                    "path": path,
                    "kind": "maximum",
                    "expected": f"<= {schema['maximum']}",
                    "actual": data,
                    "message": f"Value {data} exceeds maximum {schema['maximum']}",
                }
            )

    if isinstance(data, dict):
        required = schema.get("required") or []
        for req_key in required:
            if req_key not in data:
                errors.append(
                    {
                        "path": f"{path}.{req_key}",
                        "kind": "missing_required_field",
                        "expected": "present",
                        "actual": "<missing>",
                        "message": f"Required property '{req_key}' is missing",
                    }
                )
        props = schema.get("properties") or {}
        for k, subschema in props.items():
            if k in data:
                errors.extend(validate_json_schema(data[k], subschema, f"{path}.{k}"))

        if schema.get("additionalProperties") is False:
            extra_keys = sorted(set(data.keys()) - set(props.keys()))
            for ek in extra_keys:
                errors.append(
                    {
                        "path": f"{path}.{ek}",
                        "kind": "unexpected_property",
                        "expected": "not allowed (additionalProperties: false)",
                        "actual": data[ek],
                        "message": f"Unexpected property '{ek}' is not allowed by schema",
                    }
                )

    if isinstance(data, list):
        if "minItems" in schema and len(data) < schema["minItems"]:
            errors.append(
                {
                    "path": path,
                    "kind": "min_items",
                    "expected": f"len >= {schema['minItems']}",
                    "actual": f"len {len(data)}",
                    "message": f"Array has {len(data)} items, fewer than minItems {schema['minItems']}",
                }
            )
        if "maxItems" in schema and len(data) > schema["maxItems"]:
            errors.append(
                {
                    "path": path,
                    "kind": "max_items",
                    "expected": f"len <= {schema['maxItems']}",
                    "actual": f"len {len(data)}",
                    "message": f"Array has {len(data)} items, more than maxItems {schema['maxItems']}",
                }
            )
        if "items" in schema and isinstance(schema["items"], dict):
            for idx, item in enumerate(data):
                errors.extend(validate_json_schema(item, schema["items"], f"{path}[{idx}]"))

    return errors


def generate_schema_from_sample(sample: Any) -> dict[str, Any]:
    """Infer an editable JSON Schema from a sample JSON response."""
    t = _json_type_name(sample)
    if t == "object":
        props = {k: generate_schema_from_sample(v) for k, v in sample.items()}
        return {
            "type": "object",
            "required": sorted(sample.keys()),
            "properties": props,
            "additionalProperties": True,
        }
    if t == "array":
        schema: dict[str, Any] = {"type": "array"}
        if sample:
            schema["items"] = generate_schema_from_sample(sample[0])
        return schema
    return {"type": t}


def _resolve_dot_path(data: Any, dot_path: str) -> tuple[bool, Any]:
    """Check whether a dot-separated field path exists in JSON data."""
    parts = [p for p in dot_path.lstrip("$.").split(".") if p]
    cur = data
    for p in parts:
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return False, None
    return True, cur


def call_http_endpoint(
    base_url: str,
    method: str,
    path: str,
    headers: dict[str, str] | None = None,
    body: Any = None,
    timeout_sec: int = 15,
) -> tuple[int, str, dict[str, str]]:
    """Perform an HTTP call to the target service and return (status_code, body_text, response_headers)."""
    if path.startswith("http://") or path.startswith("https://"):
        url = path
    else:
        url = base_url.rstrip("/") + "/" + path.lstrip("/")

    req_headers = {"Accept": "application/json", "User-Agent": "Crucible-API-Validator/1.0"}
    if headers:
        req_headers.update(headers)

    data_bytes = None
    if body is not None and method.upper() not in ("GET", "HEAD"):
        if isinstance(body, (dict, list)):
            data_bytes = json.dumps(body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        elif isinstance(body, str) and body.strip():
            data_bytes = body.encode("utf-8")

    req = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, raw, dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
        return exc.code, raw, dict(exc.headers.items()) if exc.headers else {}


class ApiValidatorPack(CheckPack):
    pack_id = "api_validator"
    name = "API Output Validator"

    def run(self, ctx: PackContext) -> PackResult:
        t0 = time.monotonic()
        logs: list[str] = []
        issues: list[IssueDraft] = []

        def emit(msg: str) -> None:
            logs.append(msg)
            ctx.log(self.pack_id, msg)

        expectations = ctx.db.list_expectations(ctx.project["id"], exp_type="schema")
        if not expectations:
            emit("No API endpoint/schema expectations configured. Reporting UNVERIFIED.")
            return PackResult(
                pack_id=self.pack_id,
                status="unverified",
                duration_ms=int((time.monotonic() - t0) * 1000),
                summary="No API schema expectations defined (unverified).",
                logs=logs,
            )

        base_url = (ctx.api_base_url_runtime or ctx.project.get("api_base_url") or "").strip()
        if not base_url:
            emit("API expectations exist, but no API Base URL is configured on the project.")
            return PackResult(
                pack_id=self.pack_id,
                status="unverified",
                duration_ms=int((time.monotonic() - t0) * 1000),
                summary="API Base URL not configured.",
                logs=logs,
            )

        emit(f"Validating {len(expectations)} endpoint expectation(s) against {base_url}")
        checked = 0
        for exp in expectations:
            payload = exp["payload"] or {}
            method = (payload.get("method") or "GET").upper()
            path = payload.get("path") or exp.get("target") or "/"
            headers = payload.get("headers") or {}
            req_body = payload.get("request_body")
            expected_status = int(payload.get("expected_status", 200))
            schema = payload.get("schema") or {}
            required_fields = payload.get("required_fields") or []
            forbidden_fields = payload.get("forbidden_fields") or []

            endpoint_key = f"{method} {path}"
            repro = f"curl -X {method} {base_url.rstrip('/')}/{path.lstrip('/')}"
            emit(f"  → Calling {endpoint_key} ...")

            try:
                status_code, body_text, resp_headers = call_http_endpoint(
                    base_url=base_url,
                    method=method,
                    path=path,
                    headers=headers,
                    body=req_body,
                )
            except Exception as exc:
                emit(f"    ✗ Request failed: {exc}")
                issues.append(
                    IssueDraft(
                        pack=self.pack_id,
                        category="api_unreachable",
                        severity="high",
                        title=f"API endpoint unreachable: {endpoint_key}",
                        explanation=f"Crucible could not reach {endpoint_key} at {base_url}: {exc}",
                        evidence_type="text",
                        evidence_payload={"url": f"{base_url.rstrip('/')}/{path.lstrip('/')}", "error": str(exc)},
                        location=endpoint_key,
                        reproduction=repro,
                        suggested_fix="Ensure the target API service is running and the configured API Base URL is reachable.",
                        fingerprint_key=f"api_unreachable:{endpoint_key}",
                    )
                )
                continue

            checked += 1
            parsed_json = None
            json_error = None
            try:
                parsed_json = json.loads(body_text)
            except json.JSONDecodeError as exc:
                json_error = str(exc)

            # Save captured output artifact for Golden Compare, Rule Engine, Consistency, Secret Scan
            artifact_name = f"api:{endpoint_key}"
            pretty_content = json.dumps(parsed_json, indent=2, sort_keys=True) if parsed_json is not None else body_text
            art = ctx.save_artifact(
                pack=self.pack_id,
                name=artifact_name,
                artifact_type="api_response",
                content=pretty_content,
                content_type="application/json" if parsed_json is not None else "text/plain",
                filename=f"api_{method}_{path.strip('/').replace('/', '_') or 'root'}.json",
                meta={"method": method, "path": path, "status_code": status_code, "expectation_id": exp["id"]},
            )
            ctx.captured_outputs[artifact_name] = {
                "target_name": artifact_name,
                "artifact_id": art["id"],
                "file_path": art["file_path"],
                "text": pretty_content,
                "parsed_json": parsed_json,
                "status_code": status_code,
                "content_type": art["content_type"],
            }

            field_diffs: list[dict[str, Any]] = []
            if status_code != expected_status:
                field_diffs.append(
                    {
                        "path": "$status",
                        "kind": "status_mismatch",
                        "expected": expected_status,
                        "actual": status_code,
                        "message": f"Expected HTTP {expected_status}, received HTTP {status_code}",
                    }
                )

            if json_error and (schema or required_fields or forbidden_fields):
                field_diffs.append(
                    {
                        "path": "$body",
                        "kind": "invalid_json",
                        "expected": "valid JSON",
                        "actual": body_text[:300],
                        "message": f"Response is not valid JSON: {json_error}",
                    }
                )
            elif parsed_json is not None:
                if schema:
                    field_diffs.extend(validate_json_schema(parsed_json, schema))
                for rf in required_fields:
                    exists, _ = _resolve_dot_path(parsed_json, rf)
                    if not exists:
                        field_diffs.append(
                            {
                                "path": f"$.{rf.lstrip('$.')}",
                                "kind": "missing_required_field",
                                "expected": "field present",
                                "actual": "<missing>",
                                "message": f"Required field '{rf}' is missing from response",
                            }
                        )
                for ff in forbidden_fields:
                    exists, fval = _resolve_dot_path(parsed_json, ff)
                    if exists:
                        field_diffs.append(
                            {
                                "path": f"$.{ff.lstrip('$.')}",
                                "kind": "forbidden_field_present",
                                "expected": "field absent",
                                "actual": fval,
                                "message": f"Forbidden field '{ff}' was leaked in response",
                            }
                        )

            if field_diffs:
                emit(f"    ✗ {endpoint_key} failed validation with {len(field_diffs)} field mismatch(es).")
                issues.append(
                    IssueDraft(
                        pack=self.pack_id,
                        category="api_schema_mismatch",
                        severity="high",
                        title=f"API output mismatch on {endpoint_key} ({len(field_diffs)} diff{'s' if len(field_diffs) != 1 else ''})",
                        explanation=(
                            f"The endpoint {endpoint_key} responded with HTTP {status_code}, but its payload "
                            f"violated expectation '{exp['name']}' across {len(field_diffs)} field(s). "
                            "The service returned without crashing, yet produced wrong output."
                        ),
                        evidence_type="field_diff",
                        evidence_payload={
                            "endpoint": endpoint_key,
                            "expectation_name": exp["name"],
                            "status_code": status_code,
                            "expected_status": expected_status,
                            "diffs": field_diffs,
                            "sample_response": parsed_json if parsed_json is not None else body_text[:1000],
                        },
                        location=endpoint_key,
                        reproduction=repro,
                        suggested_fix=(
                            "Compare the field-level diff table against the contract schema and fix the API handler's "
                            "serialization, types, or stripped internal fields."
                        ),
                        fingerprint_key=f"api_mismatch:{endpoint_key}:{exp['id']}",
                    )
                )
            else:
                emit(f"    ✓ {endpoint_key} passed HTTP {status_code} & schema validation.")

        status = "fail" if issues else "pass"
        summary = (
            f"{len(issues)} endpoint(s) violated output expectations out of {len(expectations)}."
            if issues
            else f"All {checked} endpoint expectation(s) matched schema and status."
        )
        return PackResult(
            pack_id=self.pack_id,
            status=status,
            duration_ms=int((time.monotonic() - t0) * 1000),
            summary=summary,
            issues=issues,
            logs=logs,
            metrics={"checked": checked, "failed": len(issues)},
        )
