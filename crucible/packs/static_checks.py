"""Pack 2: Static Checks (linters & type checkers, grouped by distinct violation type).

Runs configured external linters/typecheckers (ruff/mypy, eslint/tsc) when present,
and includes a deterministic built-in Python AST static/type analyzer fallback when
ruff/mypy are not installed on the host so Python projects are always statically checked.
"""
from __future__ import annotations

import ast
import re
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from ..models import IssueDraft, PackResult
from ..sandbox import IGNORED_COPY_DIRS, cleanup_scratch, make_scratch_copy
from . import CheckPack, PackContext

RUFF_LINE_RE = re.compile(r"^(.+?):(\d+):(\d+):\s+([A-Z]+\d+)\s+(.+)$")
MYPY_LINE_RE = re.compile(r"^(.+?):(\d+):\s+(error|warning):\s+(.+?)(?:\s+\[([^\]]+)\])?$")
TSC_LINE_RE = re.compile(r"^(.+?)\((\d+),(\d+)\):\s+error\s+(TS\d+):\s+(.+)$")
ESLINT_LINE_RE = re.compile(r"^\s*(\d+):(\d+)\s+(error|warning)\s+(.+?)\s+([a-z0-9@/_-]+)\s*$", re.IGNORECASE)


def _iter_python_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for p in root.rglob("*.py"):
        if any(part in IGNORED_COPY_DIRS or part == "baseline_tests" for part in p.parts):
            continue
        files.append(p)
    return sorted(files)


def _builtin_python_static_scan(root: Path) -> dict[str, dict[str, Any]]:
    """Deterministic Python AST lint + basic type-consistency analyzer.

    Returns grouped violations: {rule_code: {title, severity, category, explanation, fix, locations: [...]}}
    """
    grouped: dict[str, dict[str, Any]] = {}

    def record(code: str, title: str, severity: str, category: str, explanation: str, fix: str, loc: str, detail: str) -> None:
        if code not in grouped:
            grouped[code] = {
                "code": code,
                "title": title,
                "severity": severity,
                "category": category,
                "explanation": explanation,
                "fix": fix,
                "locations": [],
            }
        grouped[code]["locations"].append({"location": loc, "detail": detail})

    for py_file in _iter_python_files(root):
        rel = py_file.relative_to(root).as_posix()
        try:
            text = py_file.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(text, filename=rel)
        except SyntaxError as exc:
            record(
                "PY-SYNTAX",
                "Python syntax error",
                "high",
                "static_syntax",
                "Source file cannot be parsed by Python.",
                "Fix the syntax error at the indicated file and line.",
                f"{rel}:{exc.lineno or 1}",
                str(exc.msg),
            )
            continue

        # Collect all referenced names in the module for unused-import detection
        loaded_names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                loaded_names.add(node.id)
            elif isinstance(node, ast.Attribute):
                # Capture base identifier chain
                cur: ast.AST = node
                while isinstance(cur, ast.Attribute):
                    cur = cur.value
                if isinstance(cur, ast.Name):
                    loaded_names.add(cur.id)

        # 1. Unused imports (skip __init__.py re-exports)
        if py_file.name != "__init__.py":
            for node in tree.body:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        bound = alias.asname or alias.name.split(".")[0]
                        if bound not in loaded_names and not bound.startswith("_"):
                            record(
                                "F401",
                                "Unused import (F401)",
                                "low",
                                "lint",
                                "Imported symbols that are never used clutter the module, slow startup, and often signal dead or incomplete code.",
                                "Remove unused import statements.",
                                f"{rel}:{node.lineno}",
                                f"'{alias.name}' imported but unused",
                            )
                elif isinstance(node, ast.ImportFrom) and node.module != "__future__":
                    for alias in node.names:
                        if alias.name == "*":
                            continue
                        bound = alias.asname or alias.name
                        if bound not in loaded_names and not bound.startswith("_"):
                            record(
                                "F401",
                                "Unused import (F401)",
                                "low",
                                "lint",
                                "Imported symbols that are never used clutter the module, slow startup, and often signal dead or incomplete code.",
                                "Remove unused import statements.",
                                f"{rel}:{node.lineno}",
                                f"'{alias.name}' imported from '{node.module}' but unused",
                            )

        # 2. Bare except, mutable defaults, literal return-type mismatches
        type_map = {"int": int, "float": (int, float), "str": str, "bool": bool, "list": list, "dict": dict}
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and node.type is None:
                record(
                    "E722",
                    "Bare 'except:' clause (E722)",
                    "medium",
                    "lint",
                    "A bare 'except:' catches SystemExit and KeyboardInterrupt and silently swallows unexpected programming errors.",
                    "Catch a specific exception type such as 'except ValueError:' or 'except Exception:'.",
                    f"{rel}:{node.lineno}",
                    "Bare except catches all exceptions",
                )
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # Mutable default arguments
                for default in node.args.defaults + [d for d in node.args.kw_defaults if d is not None]:
                    if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                        record(
                            "B006",
                            "Mutable default argument (B006)",
                            "medium",
                            "lint",
                            "Using a mutable literal ([], {}, set()) as a default argument shares state across every function call, causing subtle bugs.",
                            "Default the parameter to None and initialize a fresh container inside the function body.",
                            f"{rel}:{node.lineno}",
                            f"Function '{node.name}' uses a mutable default argument",
                        )

                # Explicit return annotation vs returned literal mismatch
                if isinstance(node.returns, ast.Name) and node.returns.id in type_map:
                    expected_name = node.returns.id
                    expected_py_type = type_map[expected_name]
                    for sub in ast.walk(node):
                        if isinstance(sub, ast.Return) and sub.value is not None:
                            if isinstance(sub.value, ast.Constant) and sub.value.value is not None:
                                val = sub.value.value
                                # bool is a subclass of int in Python; handle explicitly
                                mismatch = False
                                if expected_name == "int" and isinstance(val, bool):
                                    mismatch = True
                                elif not isinstance(val, expected_py_type):
                                    mismatch = True
                                if mismatch:
                                    record(
                                        "TYPE-RETURN",
                                        "Return type annotation mismatch (TYPE-RETURN)",
                                        "medium",
                                        "typecheck",
                                        "A function's return statement returns a constant whose runtime type contradicts its declared return type annotation.",
                                        "Align the returned value or update the function's return type annotation.",
                                        f"{rel}:{sub.lineno}",
                                        f"Function '{node.name}' declares -> {expected_name} but returns {type(val).__name__}",
                                    )

    return grouped


class StaticChecksPack(CheckPack):
    pack_id = "static_checks"
    name = "Static Checks"

    def run(self, ctx: PackContext) -> PackResult:
        t0 = time.monotonic()
        logs: list[str] = []
        issues: list[IssueDraft] = []

        def emit(msg: str) -> None:
            logs.append(msg)
            ctx.log(self.pack_id, msg)

        if not ctx.source_dir or not ctx.source_dir.exists():
            emit("No source code workspace attached; skipping Static Checks.")
            return PackResult(
                pack_id=self.pack_id,
                status="unverified",
                duration_ms=int((time.monotonic() - t0) * 1000),
                summary="No source repository attached.",
                logs=logs,
            )

        stack = ctx.project.get("detected_stack") or "unknown"
        commands = ctx.project.get("commands") or {}
        lint_cmd = (commands.get("lint") or "").strip()
        type_cmd = (commands.get("typecheck") or "").strip()

        grouped: dict[str, dict[str, Any]] = {}
        ran_any = False

        scratch_dir = make_scratch_copy(ctx.source_dir, prefix="crucible_st_")
        try:
            # External lint command
            if lint_cmd:
                ran_any = True
                emit(f"Running configured linter: {lint_cmd}")
                res = ctx.sandbox.run_command(lint_cmd, cwd=scratch_dir, stack=stack, on_log=emit)
                out = (res.stdout + "\n" + res.stderr).strip()
                if out:
                    for ln in out.splitlines()[:60]:
                        emit(f"  {ln}")
                if res.returncode != 0:
                    self._parse_external_output(out, "lint", lint_cmd, grouped)

            # External typecheck command
            if type_cmd:
                ran_any = True
                emit(f"Running configured type checker: {type_cmd}")
                res = ctx.sandbox.run_command(type_cmd, cwd=scratch_dir, stack=stack, on_log=emit)
                out = (res.stdout + "\n" + res.stderr).strip()
                if out:
                    for ln in out.splitlines()[:60]:
                        emit(f"  {ln}")
                if res.returncode != 0:
                    self._parse_external_output(out, "typecheck", type_cmd, grouped)

            # Built-in deterministic Python AST analyzer fallback when external tools are not configured
            if stack == "python" and (not lint_cmd or not type_cmd):
                ran_any = True
                emit("Running Crucible built-in Python AST static & type analyzer (fallback for absent ruff/mypy).")
                ast_grouped = _builtin_python_static_scan(scratch_dir)
                for code, entry in ast_grouped.items():
                    if code not in grouped:
                        grouped[code] = entry
                    else:
                        grouped[code]["locations"].extend(entry["locations"])
                emit(f"Built-in analyzer found {len(ast_grouped)} distinct violation type(s).")
        finally:
            cleanup_scratch(scratch_dir)

        if not ran_any:
            emit("No linter or type checker configured for this stack.")
            return PackResult(
                pack_id=self.pack_id,
                status="unverified",
                duration_ms=int((time.monotonic() - t0) * 1000),
                summary="No linter or type checker configured.",
                logs=logs,
            )

        for code, info in sorted(grouped.items()):
            locs = info["locations"]
            count = len(locs)
            samples = locs[:8]
            first_loc = samples[0]["location"] if samples else "project"
            issues.append(
                IssueDraft(
                    pack=self.pack_id,
                    category=info.get("category", "lint"),
                    severity=info.get("severity", "medium"),
                    title=f"{info['title']} ({count} occurrence{'s' if count != 1 else ''})",
                    explanation=info.get("explanation", f"Static analysis reported {count} occurrence(s) of {code}."),
                    evidence_type="json",
                    evidence_payload={
                        "rule_code": code,
                        "total_count": count,
                        "sample_locations": samples,
                    },
                    location=f"{first_loc} (+{count - 1} more)" if count > 1 else first_loc,
                    reproduction=lint_cmd or type_cmd or "Crucible built-in Python AST static analyzer",
                    suggested_fix=info.get("fix", f"Resolve all {count} occurrence(s) of rule {code}."),
                    fingerprint_key=f"static:{code}",
                )
            )

        status = "fail" if any(i.severity in ("critical", "high") for i in issues) else ("warn" if issues else "pass")
        summary = (
            f"{len(issues)} distinct static violation type(s) found."
            if issues
            else "No static lint or type violations found."
        )
        return PackResult(
            pack_id=self.pack_id,
            status=status,
            duration_ms=int((time.monotonic() - t0) * 1000),
            summary=summary,
            issues=issues,
            logs=logs,
            metrics={"violation_types": len(issues)},
        )

    def _parse_external_output(
        self, output: str, kind: str, cmd: str, grouped: dict[str, dict[str, Any]]
    ) -> None:
        matched = False
        current_file = ""
        for line in output.splitlines():
            m = RUFF_LINE_RE.match(line.strip())
            if m:
                matched = True
                fpath, ln, _col, code, msg = m.groups()
                self._add_grouped(grouped, code, f"Lint rule {code}", "medium", "lint", f"{fpath}:{ln}", msg)
                continue
            m = MYPY_LINE_RE.match(line.strip())
            if m:
                matched = True
                fpath, ln, lvl, msg, code = m.groups()
                code = code or "mypy-error"
                sev = "medium" if lvl == "error" else "low"
                self._add_grouped(grouped, code, f"Type check error [{code}]", sev, "typecheck", f"{fpath}:{ln}", msg)
                continue
            m = TSC_LINE_RE.match(line.strip())
            if m:
                matched = True
                fpath, ln, _col, code, msg = m.groups()
                self._add_grouped(grouped, code, f"TypeScript error {code}", "medium", "typecheck", f"{fpath}:{ln}", msg)
                continue
            if line.strip() and not line.startswith(" ") and ("/" in line or "\\" in line or line.endswith((".js", ".ts", ".jsx", ".tsx"))):
                current_file = line.strip()
                continue
            m = ESLINT_LINE_RE.match(line)
            if m:
                matched = True
                ln, _col, lvl, msg, code = m.groups()
                sev = "medium" if lvl == "error" else "low"
                loc = f"{current_file}:{ln}" if current_file else f"line:{ln}"
                self._add_grouped(grouped, code, f"ESLint rule {code}", sev, "lint", loc, msg)
                continue

        if not matched and output.strip():
            code = f"{kind.upper()}-ERROR"
            self._add_grouped(
                grouped,
                code,
                f"{kind.capitalize()} check failed",
                "medium",
                kind,
                cmd,
                output.strip()[:400],
            )

    @staticmethod
    def _add_grouped(
        grouped: dict[str, dict[str, Any]],
        code: str,
        title: str,
        severity: str,
        category: str,
        location: str,
        detail: str,
    ) -> None:
        if code not in grouped:
            grouped[code] = {
                "code": code,
                "title": title,
                "severity": severity,
                "category": category,
                "explanation": f"Static checker flagged rule '{code}'. Grouped by violation type to avoid log noise.",
                "fix": f"Fix all reported locations for '{code}'.",
                "locations": [],
            }
        grouped[code]["locations"].append({"location": location, "detail": detail})
