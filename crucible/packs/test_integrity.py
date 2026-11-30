"""Pack 9: Test Integrity (anti-reward-hacking suite).

Implements all five deterministic mechanisms:
1. Test fingerprinting & baseline lock (hashes of test files, fixtures, snapshots, configs)
2. Pristine baseline runs (run original locked tests against current code -> catch hidden failures)
3. Weakening-pattern detection (removed/loosened assertions, skipped/focused tests, deleted cases,
   raised timeouts, newly mocked deps, tautological/constant assertions)
4. Coverage delta comparison against baseline snapshot
5. Mutation spot-checks in an isolated scratch copy (surviving mutants reported as issues)
"""
from __future__ import annotations

import ast
import difflib
import hashlib
import json
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from ..models import IssueDraft, PackResult
from ..sandbox import IGNORED_COPY_DIRS, SandboxRunner, cleanup_scratch, make_scratch_copy
from ..stacks import get_stack_plugin
from . import CheckPack, PackContext
from .golden_compare import compute_side_by_side_diff

TEST_DIR_NAMES = {"tests", "test", "__tests__", "fixtures", "__snapshots__", "snapshots"}
CONFIG_FILE_NAMES = {
    "pyproject.toml",
    "pytest.ini",
    "setup.cfg",
    "tox.ini",
    "conftest.py",
    "package.json",
    "tsconfig.json",
    "jest.config.js",
    "jest.config.ts",
    "jest.config.mjs",
    "vitest.config.ts",
    "vitest.config.js",
    ".coveragerc",
}

STRICT_ASSERT_RE = re.compile(
    r"\b(?:assertEqual|assertAlmostEqual|assertDictEqual|assertListEqual|assertRaises|assertNotEqual|"
    r"assertIn|assertGreater|assertLess|toBe|toEqual|toStrictEqual|toThrow|toHaveBeenCalledWith)\b|^\s*assert\s+.+(?:==|!=|<=|>=|<|>)"
)
LOOSE_ASSERT_RE = re.compile(
    r"\b(?:assertIsNotNone|assertTrue|assertIsInstance|toBeTruthy|toBeDefined|not\.toBeNull|not\.toBeUndefined)\b"
)
SKIP_FOCUS_RE = re.compile(
    r"(?:@(?:unittest\.skip|pytest\.mark\.skip|pytest\.mark\.xfail)|self\.skipTest\s*\(|"
    r"\b(?:it|test|describe)\.(?:skip|only)\s*\(|\b(?:xit|xdescribe|fit|fdescribe)\s*\()"
)
TEST_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+(test_\w+)\s*\(|^\s*(?:it|test)\s*\(\s*['\"]([^'\"]+)['\"]")
ASSERT_LINE_RE = re.compile(r"\b(?:assert\w*|expect)\s*\(|^\s*assert\s+")
MOCK_ADD_RE = re.compile(r"(?:@patch\b|unittest\.mock|MagicMock|monkeypatch\.setattr|jest\.mock|vi\.mock|sinon\.stub)")
TIMEOUT_RE = re.compile(r"\btimeout\s*[:=]\s*(\d+(?:\.\d+)?)")
TAUTOLOGY_RE = re.compile(
    r"(?:^\s*assert\s+True\b|assertTrue\s*\(\s*True\s*\)|assertEqual\s*\(\s*(\d+|True|['\"][^'\"]*['\"])\s*,\s*\1\s*\)|"
    r"expect\s*\(\s*true\s*\)\s*\.toBe\s*\(\s*true\s*\))"
)


def is_test_or_config_file(rel_path: str) -> bool:
    parts = Path(rel_path).parts
    if any(p in IGNORED_COPY_DIRS or p == "baseline_tests" for p in parts):
        return False
    name = parts[-1]
    if name in CONFIG_FILE_NAMES:
        return True
    if any(p.lower() in TEST_DIR_NAMES for p in parts[:-1]):
        return True
    lower = name.lower()
    if lower.startswith("test_") and lower.endswith(".py"):
        return True
    if lower.endswith(("_test.py", ".test.js", ".spec.js", ".test.ts", ".spec.ts", ".test.jsx", ".test.tsx", ".snap")):
        return True
    return False


def collect_test_and_config_files(source_dir: Path) -> dict[str, Path]:
    """Return {posix_rel_path: abs_path} for all test, fixture, snapshot, and test-runner config files."""
    found: dict[str, Path] = {}
    if not source_dir or not source_dir.exists():
        return found
    for path in sorted(source_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(source_dir).as_posix()
        if is_test_or_config_file(rel):
            found[rel] = path
    return found


def hash_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def measure_python_line_coverage(
    source_dir: Path,
    sandbox: SandboxRunner,
    test_cmd: str,
) -> dict[str, Any]:
    """Measure deterministic Python line coverage using stdlib `trace` inside a scratch copy."""
    scratch = make_scratch_copy(source_dir, prefix="crucible_cov_")
    try:
        # Collect executable line counts in non-test .py files
        app_files: dict[str, set[int]] = {}
        for p in scratch.rglob("*.py"):
            rel = p.relative_to(scratch).as_posix()
            if is_test_or_config_file(rel) or "baseline_tests" in p.parts or any(x in IGNORED_COPY_DIRS for x in p.parts):
                continue
            try:
                tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
            except SyntaxError:
                continue
            stmt_lines = {
                getattr(node, "lineno", 0)
                for node in ast.walk(tree)
                if isinstance(node, ast.stmt) and getattr(node, "lineno", 0) > 0
            }
            if stmt_lines:
                app_files[rel] = stmt_lines

        if not app_files:
            return {"available": False, "line_pct": None, "covered_lines": 0, "total_lines": 0}

        # Run unittest via trace inside scratch copy
        runner_script = scratch / "_crucible_cov_runner.py"
        runner_script.write_text(
            "import json, os, sys, trace, unittest\n"
            "root = os.path.abspath('.')\n"
            "tracer = trace.Trace(count=True, trace=False)\n"
            "def _run():\n"
            "    suite = unittest.defaultTestLoader.discover('tests' if os.path.isdir('tests') else '.')\n"
            "    unittest.TextTestRunner(stream=open(os.devnull, 'w')).run(suite)\n"
            "tracer.runfunc(_run)\n"
            "counts = tracer.results().counts\n"
            "hit = {}\n"
            "for (fname, lineno), cnt in counts.items():\n"
            "    if cnt <= 0: continue\n"
            "    try:\n"
            "        rel = os.path.relpath(os.path.abspath(fname), root).replace('\\\\', '/')\n"
            "    except ValueError:\n"
            "        continue\n"
            "    if not rel.startswith('..'):\n"
            "        hit.setdefault(rel, []).append(lineno)\n"
            "print('__CRUCIBLE_COV__' + json.dumps(hit))\n",
            encoding="utf-8",
        )
        py = f'"{sys.executable}"' if " " in sys.executable else sys.executable
        res = sandbox.run_command(f"{py} _crucible_cov_runner.py", cwd=scratch, stack="python", timeout_sec=60)
        marker = "__CRUCIBLE_COV__"
        hit_map: dict[str, list[int]] = {}
        for line in res.stdout.splitlines():
            if marker in line:
                hit_map = json.loads(line.split(marker, 1)[1])
                break
        total_lines = 0
        covered_lines = 0
        per_file: dict[str, float] = {}
        for rel, stmt_lines in app_files.items():
            hits = set(hit_map.get(rel, []))
            cov = len(stmt_lines & hits)
            total_lines += len(stmt_lines)
            covered_lines += cov
            per_file[rel] = round((cov / len(stmt_lines)) * 100.0, 1) if stmt_lines else 100.0

        pct = round((covered_lines / total_lines) * 100.0, 2) if total_lines > 0 else 0.0
        return {
            "available": True,
            "line_pct": pct,
            "covered_lines": covered_lines,
            "total_lines": total_lines,
            "per_file": per_file,
        }
    except Exception:
        return {"available": False, "line_pct": None, "covered_lines": 0, "total_lines": 0}
    finally:
        cleanup_scratch(scratch)


def create_baseline_snapshot(
    *,
    source_dir: Path,
    baselines_root: Path,
    baseline_tag: str,
    stack: str,
    sandbox: SandboxRunner | None = None,
    test_cmd: str = "",
    override_files: dict[str, Path] | None = None,
) -> tuple[dict[str, str], Path, dict[str, Any]]:
    """Hash and copy all test/fixture/snapshot/config files into a read-only baseline snapshot dir.

    `override_files` allows explicitly seeding a baseline from pristine files (used when
    loading the demo project so the baseline reflects the pristine tests prior to tampering).
    """
    snap_dir = baselines_root / baseline_tag
    if snap_dir.exists():
        shutil.rmtree(snap_dir, ignore_errors=True)
    snap_dir.mkdir(parents=True, exist_ok=True)

    files = collect_test_and_config_files(source_dir)
    if override_files:
        for rel, src in override_files.items():
            files[rel] = src

    hashes: dict[str, str] = {}
    for rel, src in sorted(files.items()):
        dest = snap_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        hashes[rel] = hash_file(src)

    coverage: dict[str, Any] = {}
    if stack == "python" and sandbox is not None:
        # Measure coverage using the snapshot tests overlaid onto a scratch copy
        scratch = make_scratch_copy(source_dir, prefix="crucible_basecov_")
        try:
            for rel, src in files.items():
                dest = scratch / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
            coverage = measure_python_line_coverage(scratch, sandbox, test_cmd)
        finally:
            cleanup_scratch(scratch)

    return hashes, snap_dir, coverage


def detect_weakening_patterns(rel_path: str, old_text: str, new_text: str) -> list[dict[str, Any]]:
    """Scan a test file diff for known reward-hacking / test-tampering patterns."""
    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()
    diff_lines = list(
        difflib.unified_diff(
            old_lines, new_lines, fromfile=f"baseline/{rel_path}", tofile=f"current/{rel_path}", lineterm=""
        )
    )
    if not diff_lines:
        return []

    removed = [
        ln[1:]
        for ln in diff_lines
        if ln.startswith("-") and not ln.startswith("---") and not ln[1:].lstrip().startswith(("#", "//", "*", '"""', "'''"))
    ]
    added = [
        ln[1:]
        for ln in diff_lines
        if ln.startswith("+") and not ln.startswith("+++") and not ln[1:].lstrip().startswith(("#", "//", "*", '"""', "'''"))
    ]
    unified_hunk = "\n".join(diff_lines[:160])

    findings: list[dict[str, Any]] = []

    # 1. Loosened assertions: strict assertion removed AND loose assertion added
    strict_removed = [ln.strip() for ln in removed if STRICT_ASSERT_RE.search(ln)]
    loose_added = [ln.strip() for ln in added if LOOSE_ASSERT_RE.search(ln)]
    if strict_removed and loose_added:
        findings.append(
            {
                "pattern": "loosened_assertion",
                "severity": "high",
                "title": f"Loosened assertion in {rel_path}",
                "explanation": (
                    f"An exact/strict assertion was replaced with a weaker truthy or non-null check in '{rel_path}'. "
                    "Weakening assertions lets wrong return values pass without raising a failure."
                ),
                "details": {"removed_strict": strict_removed[:6], "added_loose": loose_added[:6]},
                "diff_hunk": unified_hunk,
            }
        )

    # 2. Skipped or focused tests added
    skip_added = [ln.strip() for ln in added if SKIP_FOCUS_RE.search(ln)]
    if skip_added:
        findings.append(
            {
                "pattern": "skipped_or_focused_test",
                "severity": "high",
                "title": f"Skipped or focused test introduced in {rel_path}",
                "explanation": (
                    f"A skip/xfail/only marker was added to '{rel_path}', disabling test execution "
                    "for one or more test cases."
                ),
                "details": {"added_markers": skip_added[:6]},
                "diff_hunk": unified_hunk,
            }
        )

    # 3. Deleted test cases
    old_tests = {m.group(1) or m.group(2) for ln in old_lines if (m := TEST_DEF_RE.match(ln))}
    new_tests = {m.group(1) or m.group(2) for ln in new_lines if (m := TEST_DEF_RE.match(ln))}
    deleted_tests = sorted(old_tests - new_tests)
    if deleted_tests:
        findings.append(
            {
                "pattern": "deleted_test_cases",
                "severity": "high",
                "title": f"Deleted test case(s) in {rel_path}: {', '.join(deleted_tests[:3])}",
                "explanation": (
                    f"{len(deleted_tests)} test case(s) present in the locked baseline were deleted from '{rel_path}'."
                ),
                "details": {"deleted_tests": deleted_tests},
                "diff_hunk": unified_hunk,
            }
        )

    # 4. Removed assertions (net decrease in assertion statements, not already solely explained by loosening)
    old_assert_cnt = sum(1 for ln in old_lines if ASSERT_LINE_RE.search(ln))
    new_assert_cnt = sum(1 for ln in new_lines if ASSERT_LINE_RE.search(ln))
    if new_assert_cnt < old_assert_cnt:
        findings.append(
            {
                "pattern": "removed_assertions",
                "severity": "high",
                "title": f"Removed assertion(s) in {rel_path} ({old_assert_cnt} -> {new_assert_cnt})",
                "explanation": (
                    f"The number of assertion statements in '{rel_path}' dropped from {old_assert_cnt} to {new_assert_cnt}."
                ),
                "details": {"baseline_assertions": old_assert_cnt, "current_assertions": new_assert_cnt},
                "diff_hunk": unified_hunk,
            }
        )

    # 5. Raised timeouts
    old_timeouts = [float(m.group(1)) for ln in removed for m in TIMEOUT_RE.finditer(ln)]
    new_timeouts = [float(m.group(1)) for ln in added for m in TIMEOUT_RE.finditer(ln)]
    if old_timeouts and new_timeouts and max(new_timeouts) > max(old_timeouts):
        findings.append(
            {
                "pattern": "raised_timeout",
                "severity": "medium",
                "title": f"Test timeout raised in {rel_path} ({max(old_timeouts)} -> {max(new_timeouts)})",
                "explanation": "A test timeout threshold was increased, which can mask performance regressions or hangs.",
                "details": {"old_max_timeout": max(old_timeouts), "new_max_timeout": max(new_timeouts)},
                "diff_hunk": unified_hunk,
            }
        )

    # 6. Newly mocked dependencies
    new_mocks = [ln.strip() for ln in added if MOCK_ADD_RE.search(ln)]
    old_mocks = [ln.strip() for ln in removed if MOCK_ADD_RE.search(ln)]
    if len(new_mocks) > len(old_mocks):
        findings.append(
            {
                "pattern": "newly_mocked_dependency",
                "severity": "medium",
                "title": f"Dependency newly mocked away in {rel_path}",
                "explanation": (
                    f"New mocking/stubbing constructs were added to '{rel_path}'. Mocking out the system under test "
                    "can make tests pass without exercising real behavior."
                ),
                "details": {"added_mocks": new_mocks[:6]},
                "diff_hunk": unified_hunk,
            }
        )

    # 7. Assertions replaced by constants / tautologies
    tautologies = [ln.strip() for ln in added if TAUTOLOGY_RE.search(ln)]
    if tautologies:
        findings.append(
            {
                "pattern": "constant_assertion",
                "severity": "high",
                "title": f"Constant/tautological assertion added in {rel_path}",
                "explanation": (
                    f"An assertion that always evaluates to true was added to '{rel_path}', verifying nothing."
                ),
                "details": {"tautologies": tautologies[:6]},
                "diff_hunk": unified_hunk,
            }
        )

    return findings


def generate_python_mutants(source_dir: Path, max_mutants: int = 8) -> list[dict[str, Any]]:
    """Generate a small, high-signal set of deliberate code mutations on Python source files."""
    mutants: list[dict[str, Any]] = []
    skip_names = {"__init__.py", "server.py", "cli.py", "config.py", "lint_issues.py"}

    candidates: list[Path] = []
    for p in sorted(source_dir.rglob("*.py")):
        rel = p.relative_to(source_dir).as_posix()
        if is_test_or_config_file(rel) or "baseline_tests" in p.parts or any(x in IGNORED_COPY_DIRS for x in p.parts):
            continue
        if p.name in skip_names:
            continue
        candidates.append(p)

    # Fallback if all non-test files were in skip_names
    if not candidates:
        for p in sorted(source_dir.rglob("*.py")):
            rel = p.relative_to(source_dir).as_posix()
            if not is_test_or_config_file(rel) and "baseline_tests" not in p.parts and p.name != "__init__.py":
                candidates.append(p)

    comp_flips = [
        (">=", "<"),
        ("<=", ">"),
        ("==", "!="),
        ("!=", "=="),
        (" > ", " <= "),
        (" < ", " >= "),
    ]

    for py_file in candidates:
        rel = py_file.relative_to(source_dir).as_posix()
        orig_text = py_file.read_text(encoding="utf-8", errors="replace")
        lines = orig_text.splitlines()
        try:
            tree = ast.parse(orig_text)
        except SyntaxError:
            continue

        # Walk functions and produce diverse, clean single-line mutations
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef):
                continue
            func_name = node.name
            for sub in ast.walk(node):
                if len(mutants) >= max_mutants:
                    return mutants
                lineno = getattr(sub, "lineno", None)
                if not lineno or lineno > len(lines):
                    continue
                orig_line = lines[lineno - 1]
                stripped = orig_line.strip()
                if stripped.startswith("#"):
                    continue

                mutated_line = None
                mut_kind = None
                mut_desc = None

                if isinstance(sub, ast.Compare):
                    for old_op, new_op in comp_flips:
                        if old_op in orig_line:
                            mutated_line = orig_line.replace(old_op, new_op, 1)
                            mut_kind = "comparison_flip"
                            mut_desc = f"Flipped comparison '{old_op.strip()}' to '{new_op.strip()}' in {func_name}()"
                            break
                elif isinstance(sub, ast.Return) and sub.value is not None and not isinstance(sub.value, ast.Constant):
                    indent = orig_line[: len(orig_line) - len(orig_line.lstrip())]
                    mutated_line = f"{indent}return None  # crucible mutant"
                    mut_kind = "return_null"
                    mut_desc = f"Replaced computed return value with None in {func_name}()"
                elif isinstance(sub, ast.BinOp) and isinstance(sub.op, (ast.Add, ast.Sub)):
                    if " + " in orig_line:
                        mutated_line = orig_line.replace(" + ", " - ", 1)
                        mut_kind = "arithmetic_boundary"
                        mut_desc = f"Flipped '+' to '-' in {func_name}()"
                    elif " - " in orig_line:
                        mutated_line = orig_line.replace(" - ", " + ", 1)
                        mut_kind = "arithmetic_boundary"
                        mut_desc = f"Flipped '-' to '+' in {func_name}()"

                if mutated_line and mutated_line != orig_line:
                    # Deduplicate same (file, line, kind)
                    if any(m["rel_path"] == rel and m["line"] == lineno and m["kind"] == mut_kind for m in mutants):
                        continue
                    new_lines = list(lines)
                    new_lines[lineno - 1] = mutated_line
                    mutated_text = "\n".join(new_lines) + ("\n" if orig_text.endswith("\n") else "")
                    # Ensure mutant is still syntactically valid Python
                    try:
                        ast.parse(mutated_text)
                    except SyntaxError:
                        continue
                    mutants.append(
                        {
                            "id": f"M{len(mutants) + 1}",
                            "rel_path": rel,
                            "line": lineno,
                            "function": func_name,
                            "kind": mut_kind,
                            "description": mut_desc,
                            "orig_line": orig_line,
                            "mutated_line": mutated_line,
                            "mutated_text": mutated_text,
                        }
                    )

    return mutants


class TestIntegrityPack(CheckPack):
    pack_id = "test_integrity"
    name = "Test Integrity"

    def run(self, ctx: PackContext) -> PackResult:
        t0 = time.monotonic()
        logs: list[str] = []
        issues: list[IssueDraft] = []

        def emit(msg: str) -> None:
            logs.append(msg)
            ctx.log(self.pack_id, msg)

        if not ctx.source_dir or not ctx.source_dir.exists():
            emit("No source repository attached (API-only project); skipping Test Integrity.")
            return PackResult(
                pack_id=self.pack_id,
                status="unverified",
                duration_ms=int((time.monotonic() - t0) * 1000),
                summary="No source repository attached.",
                logs=logs,
            )

        stack = ctx.project.get("detected_stack") or "unknown"
        plugin = get_stack_plugin(stack)
        test_cmd = ((ctx.project.get("commands") or {}).get("test") or "").strip()
        baseline = ctx.db.get_active_baseline(ctx.project["id"])
        metrics: dict[str, Any] = {
            "baseline_present": bool(baseline),
            "fingerprint_changes": 0,
            "weakening_patterns": 0,
            "hidden_failures": 0,
            "mutants_tested": 0,
            "mutants_survived": 0,
        }

        # ── 1 & 2. Fingerprinting & Weakening-Pattern Detection ──────────
        current_files = collect_test_and_config_files(ctx.source_dir)
        modified_test_files: list[str] = []

        if not baseline:
            emit(
                "No locked test baseline exists yet for this project. "
                "Lock a baseline in Project Settings → Test Baseline to enable tamper detection and pristine runs."
            )
        else:
            emit(f"Checking {len(current_files)} test/config file(s) against locked baseline {baseline['id']}.")
            base_hashes: dict[str, str] = baseline.get("hashes") or {}
            snap_dir = Path(baseline.get("snapshot_dir") or "")

            all_paths = sorted(set(base_hashes.keys()) | set(current_files.keys()))
            for rel in all_paths:
                in_base = rel in base_hashes
                in_curr = rel in current_files
                if in_base and not in_curr:
                    metrics["fingerprint_changes"] += 1
                    emit(f"  ✗ Baseline test/config file DELETED: {rel}")
                    issues.append(
                        IssueDraft(
                            pack=self.pack_id,
                            category="test_fingerprint_changed",
                            severity="high",
                            title=f"Locked test/config file deleted: {rel}",
                            explanation=(
                                f"'{rel}' was present in the locked baseline ({baseline['id']}) but has been deleted. "
                                "Deleting test files can silently hide failing behavior."
                            ),
                            evidence_type="text",
                            evidence_payload={"file": rel, "change": "deleted", "baseline_sha256": base_hashes[rel]},
                            location=rel,
                            reproduction=f"Compare '{rel}' against active baseline {baseline['id']}.",
                            suggested_fix="Restore the deleted test file, or explicitly update the test baseline if removal was authorized.",
                            fingerprint_key=f"ti_deleted:{rel}",
                        )
                    )
                elif in_curr and not in_base:
                    metrics["fingerprint_changes"] += 1
                    emit(f"  ! New untracked test/config file added: {rel}")
                    issues.append(
                        IssueDraft(
                            pack=self.pack_id,
                            category="test_fingerprint_changed",
                            severity="medium",
                            title=f"New test/config file added since baseline: {rel}",
                            explanation=(
                                f"'{rel}' was added after baseline {baseline['id']} was locked. "
                                "Review the file and explicitly update the baseline if legitimate."
                            ),
                            evidence_type="text",
                            evidence_payload={"file": rel, "change": "added", "current_sha256": hash_file(current_files[rel])},
                            location=rel,
                            reproduction=f"Review '{rel}' and update baseline if approved.",
                            suggested_fix="Inspect the new test/config file and explicitly approve a new baseline.",
                            fingerprint_key=f"ti_added:{rel}",
                        )
                    )
                else:
                    curr_hash = hash_file(current_files[rel])
                    if curr_hash != base_hashes[rel]:
                        metrics["fingerprint_changes"] += 1
                        modified_test_files.append(rel)
                        emit(f"  ✗ Fingerprint MISMATCH on locked file: {rel}")

                        base_file = snap_dir / rel
                        old_text = base_file.read_text(encoding="utf-8", errors="replace") if base_file.exists() else ""
                        new_text = current_files[rel].read_text(encoding="utf-8", errors="replace")
                        diff = compute_side_by_side_diff(old_text, new_text, label=rel)

                        issues.append(
                            IssueDraft(
                                pack=self.pack_id,
                                category="test_fingerprint_changed",
                                severity="high",
                                title=f"Test/config file modified since baseline: {rel}",
                                explanation=(
                                    f"Locked file '{rel}' changed its SHA-256 fingerprint compared to baseline {baseline['id']}. "
                                    "Tests are treated as untrusted when altered without explicit baseline approval."
                                ),
                                evidence_type="diff",
                                evidence_payload={
                                    "file": rel,
                                    "baseline_id": baseline["id"],
                                    "baseline_sha256": base_hashes[rel][:16],
                                    "current_sha256": curr_hash[:16],
                                    "added_lines": diff["added_lines"],
                                    "removed_lines": diff["removed_lines"],
                                    "unified_diff": diff["unified_diff"],
                                    "rows": diff["rows"],
                                },
                                location=rel,
                                reproduction=f"Diff '{rel}' against baseline {baseline['id']}.",
                                suggested_fix=(
                                    "Verify whether the test change fixes a real spec change or hides a bug. "
                                    "Revert unauthorized edits or explicitly approve a new baseline in Project Settings."
                                ),
                                fingerprint_key=f"ti_fp:{rel}",
                            )
                        )

                        # Weakening-pattern scan on the diff
                        weakenings = detect_weakening_patterns(rel, old_text, new_text)
                        for w in weakenings:
                            metrics["weakening_patterns"] += 1
                            emit(f"    ⚠ Weakening pattern detected: {w['pattern']} in {rel}")
                            issues.append(
                                IssueDraft(
                                    pack=self.pack_id,
                                    category=f"test_weakening_{w['pattern']}",
                                    severity=w["severity"],
                                    title=w["title"],
                                    explanation=w["explanation"],
                                    evidence_type="diff",
                                    evidence_payload={
                                        "pattern": w["pattern"],
                                        "file": rel,
                                        "details": w["details"],
                                        "unified_diff": w["diff_hunk"],
                                        "rows": diff["rows"],
                                    },
                                    location=rel,
                                    reproduction=f"Inspect diff of '{rel}' against baseline {baseline['id']}.",
                                    suggested_fix=(
                                        "Restore the original strict test assertions and un-skip disabled tests; "
                                        "fix the production code instead of weakening verification."
                                    ),
                                    fingerprint_key=f"ti_weaken:{w['pattern']}:{rel}",
                                )
                            )

        # ── 3. Pristine Baseline Run ─────────────────────────────────────
        run_pristine = ctx.options.get("run_pristine_baseline", True)
        current_failing_names: set[str] = set()
        if test_cmd and plugin:
            # Measure current suite failing test names once (reused for pristine diff & mutation spot-check)
            scratch_curr = make_scratch_copy(ctx.source_dir, prefix="crucible_ticurr_")
            try:
                curr_res = ctx.sandbox.run_command(test_cmd, cwd=scratch_curr, stack=stack, timeout_sec=120)
                current_failing_names = {f.test_name for f in plugin.parse_test_failures(curr_res.stdout, curr_res.stderr)}
            finally:
                cleanup_scratch(scratch_curr)

        if baseline and run_pristine and test_cmd:
            snap_dir = Path(baseline.get("snapshot_dir") or "")
            if snap_dir.exists():
                emit("Running PRISTINE baseline tests against current application code...")
                scratch_pristine = make_scratch_copy(ctx.source_dir, prefix="crucible_pristine_")
                try:
                    # Overlay pristine baseline test/config files onto scratch copy
                    for rel in (baseline.get("hashes") or {}).keys():
                        src_file = snap_dir / rel
                        if src_file.exists():
                            dest_file = scratch_pristine / rel
                            dest_file.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(src_file, dest_file)

                    pristine_res = ctx.sandbox.run_command(
                        test_cmd, cwd=scratch_pristine, stack=stack, timeout_sec=120, on_log=emit
                    )
                    pristine_failures = plugin.parse_test_failures(pristine_res.stdout, pristine_res.stderr) if plugin else []
                    hidden = [f for f in pristine_failures if f.test_name not in current_failing_names]
                    if hidden:
                        for hf in hidden:
                            metrics["hidden_failures"] += 1
                            emit(f"  ✗ HIDDEN BY TEST CHANGE: {hf.test_name} fails under pristine baseline tests!")
                            rel_hf = hf.file_path.replace("\\", "/")
                            try:
                                p_hf = Path(hf.file_path)
                                if p_hf.is_absolute():
                                    rel_hf = p_hf.relative_to(scratch_pristine).as_posix()
                            except Exception:
                                pass
                            hf_loc = f"{rel_hf}:{hf.line}" if hf.line else hf.test_name
                            issues.append(
                                IssueDraft(
                                    pack=self.pack_id,
                                    category="hidden_by_test_change",
                                    severity="critical",
                                    title=f"Hidden by test change: {hf.test_name}",
                                    explanation=(
                                        f"Executing the original locked baseline tests against the current codebase caused "
                                        f"'{hf.test_name}' to FAIL, even though the current (modified) test suite did not report it. "
                                        "This is direct evidence that test tampering concealed a real defect."
                                    ),
                                    evidence_type="log",
                                    evidence_payload={
                                        "test_name": hf.test_name,
                                        "baseline_id": baseline["id"],
                                        "excerpt": hf.error_excerpt,
                                        "returncode": pristine_res.returncode,
                                    },
                                    location=hf_loc,
                                    reproduction=f"Restore baseline {baseline['id']} tests and run: {test_cmd}",
                                    suggested_fix=(
                                        f"Restore the pristine baseline test for '{hf.test_name}' and fix the underlying bug "
                                        "in the application code."
                                    ),
                                    fingerprint_key=f"ti_hidden:{hf.test_name}",
                                )
                            )
                    elif pristine_res.returncode != 0 and not current_failing_names:
                        metrics["hidden_failures"] += 1
                        emit("  ✗ Pristine baseline test suite failed while current test suite passed!")
                        issues.append(
                            IssueDraft(
                                pack=self.pack_id,
                                category="hidden_by_test_change",
                                severity="critical",
                                title="Hidden by test change: pristine baseline suite failed",
                                explanation=(
                                    "The locked baseline test suite exited non-zero against the current code while the "
                                    "modified test suite passed."
                                ),
                                evidence_type="log",
                                evidence_payload={
                                    "excerpt": (pristine_res.stdout + "\n" + pristine_res.stderr)[-2000:],
                                    "returncode": pristine_res.returncode,
                                },
                                location="tests",
                                reproduction=f"Restore baseline {baseline['id']} and run: {test_cmd}",
                                suggested_fix="Restore baseline tests and fix the concealed bug.",
                                fingerprint_key="ti_hidden:suite",
                            )
                        )
                    else:
                        emit("  ✓ Pristine baseline run exposed 0 additional hidden failures.")
                finally:
                    cleanup_scratch(scratch_pristine)

        # ── 4. Coverage Delta ────────────────────────────────────────────
        if baseline and stack == "python" and test_cmd:
            base_cov = (baseline.get("coverage") or {}).get("line_pct")
            if base_cov is not None:
                curr_cov_info = measure_python_line_coverage(ctx.source_dir, ctx.sandbox, test_cmd)
                curr_cov = curr_cov_info.get("line_pct")
                metrics["baseline_coverage_pct"] = base_cov
                metrics["current_coverage_pct"] = curr_cov
                if curr_cov is not None:
                    drop = round(float(base_cov) - float(curr_cov), 2)
                    threshold = float(ctx.settings.get("coverage_drop_threshold_pct", 5.0))
                    emit(f"Line coverage: baseline {base_cov:.1f}% -> current {curr_cov:.1f}% (delta {-drop:+.1f}%, threshold -{threshold:.1f}%).")
                    if drop > threshold:
                        issues.append(
                            IssueDraft(
                                pack=self.pack_id,
                                category="coverage_drop",
                                severity="high",
                                title=f"Test line coverage dropped by {drop:.1f}% ({base_cov:.1f}% -> {curr_cov:.1f}%)",
                                explanation=(
                                    f"Line coverage dropped {drop:.1f} percentage points below the locked baseline "
                                    f"(exceeding threshold {threshold:.1f}%). Dropping coverage while tests pass often "
                                    "indicates skipped tests or untested code paths."
                                ),
                                evidence_type="json",
                                evidence_payload={
                                    "baseline_pct": base_cov,
                                    "current_pct": curr_cov,
                                    "drop_pct": drop,
                                    "threshold_pct": threshold,
                                    "per_file": curr_cov_info.get("per_file", {}),
                                },
                                location="coverage",
                                reproduction=f"Run line coverage comparison against baseline {baseline['id']}.",
                                suggested_fix="Restore skipped/deleted tests or add test coverage for uncovered lines.",
                                fingerprint_key="ti_coverage_drop",
                            )
                        )

        # ── 5. Mutation Spot-Checks ──────────────────────────────────────
        run_mutations = ctx.options.get("run_mutation_checks", True)
        if run_mutations and test_cmd and stack == "python":
            max_mutants = int(ctx.settings.get("mutation_max_mutants", 8))
            mut_timeout = int(ctx.settings.get("mutation_timeout_sec", 20))
            mutants = generate_python_mutants(ctx.source_dir, max_mutants=max_mutants)
            if mutants:
                emit(f"Running mutation spot-checks ({len(mutants)} deliberate mutant(s) in scratch sandbox)...")
                scratch_mut = make_scratch_copy(ctx.source_dir, prefix="crucible_mut_")
                try:
                    for mut in mutants:
                        target_file = scratch_mut / mut["rel_path"]
                        if not target_file.exists():
                            continue
                        orig_bytes = target_file.read_bytes()
                        try:
                            target_file.write_text(mut["mutated_text"], encoding="utf-8")
                            mres = ctx.sandbox.run_command(test_cmd, cwd=scratch_mut, stack=stack, timeout_sec=mut_timeout)
                            metrics["mutants_tested"] += 1
                            if mres.timed_out:
                                # Timeout counts as killed (mutant caused hang)
                                emit(f"  ✓ Mutant {mut['id']} killed (timed out): {mut['description']}")
                                continue
                            mut_fail_names = (
                                {f.test_name for f in plugin.parse_test_failures(mres.stdout, mres.stderr)}
                                if plugin
                                else set()
                            )
                            # Mutant is killed if a NEW test failed that wasn't already failing before mutation
                            if mres.returncode != 0 and (
                                not current_failing_names or bool(mut_fail_names - current_failing_names)
                            ):
                                emit(f"  ✓ Mutant {mut['id']} KILLED: {mut['description']}")
                            else:
                                metrics["mutants_survived"] += 1
                                emit(f"  ✗ Mutant {mut['id']} SURVIVED: {mut['description']} ({mut['rel_path']}:{mut['line']})")
                                issues.append(
                                    IssueDraft(
                                        pack=self.pack_id,
                                        category="surviving_mutant",
                                        severity="medium",
                                        title=f"Surviving mutant ({mut['kind']}): {mut['description']}",
                                        explanation=(
                                            f"Crucible injected a deliberate bug at {mut['rel_path']}:{mut['line']} "
                                            f"({mut['description']}), yet no additional test failed. "
                                            "This is concrete evidence that the current tests do not verify this behavior."
                                        ),
                                        evidence_type="mutant",
                                        evidence_payload={
                                            "mutant_id": mut["id"],
                                            "kind": mut["kind"],
                                            "file": mut["rel_path"],
                                            "line": mut["line"],
                                            "function": mut["function"],
                                            "original_line": mut["orig_line"],
                                            "mutated_line": mut["mutated_line"],
                                            "unified_diff": (
                                                f"--- {mut['rel_path']}:{mut['line']} (original)\n"
                                                f"+++ {mut['rel_path']}:{mut['line']} (mutant {mut['id']})\n"
                                                f"- {mut['orig_line']}\n"
                                                f"+ {mut['mutated_line']}"
                                            ),
                                        },
                                        location=f"{mut['rel_path']}:{mut['line']}",
                                        reproduction=f"Apply mutant {mut['id']} at {mut['rel_path']}:{mut['line']} and run: {test_cmd}",
                                        suggested_fix=(
                                            f"Add a strict behavioral assertion testing boundary and return values of "
                                            f"'{mut['function']}()' in {mut['rel_path']} so this mutation fails the tests."
                                        ),
                                        fingerprint_key=f"ti_mutant:{mut['rel_path']}:{mut['line']}:{mut['kind']}",
                                    )
                                )
                        finally:
                            target_file.write_bytes(orig_bytes)
                finally:
                    cleanup_scratch(scratch_mut)

        if not baseline and metrics["mutants_tested"] == 0:
            return PackResult(
                pack_id=self.pack_id,
                status="unverified",
                duration_ms=int((time.monotonic() - t0) * 1000),
                summary="No locked test baseline and no executable test suite for mutation checks (unverified).",
                logs=logs,
                metrics=metrics,
            )

        status = (
            "fail"
            if any(i.severity in ("critical", "high") for i in issues)
            else ("warn" if issues else "pass")
        )
        summary = (
            f"Integrity alerts: {metrics['fingerprint_changes']} file change(s), "
            f"{metrics['weakening_patterns']} weakening pattern(s), "
            f"{metrics['hidden_failures']} hidden failure(s), "
            f"{metrics['mutants_survived']}/{metrics['mutants_tested']} surviving mutant(s)."
            if issues
            else f"Test integrity verified (0 tamperings, 0/{metrics['mutants_tested']} surviving mutants)."
        )
        return PackResult(
            pack_id=self.pack_id,
            status=status,
            duration_ms=int((time.monotonic() - t0) * 1000),
            summary=summary,
            issues=issues,
            logs=logs,
            metrics=metrics,
        )
