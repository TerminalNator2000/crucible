"""Pack 1: Build & Test Runner.

Runs install, build, and test commands in an isolated scratch copy (or Docker container),
and parses test/build failures into structured issues.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from ..models import IssueDraft, PackResult
from ..sandbox import cleanup_scratch, make_scratch_copy
from ..stacks import get_stack_plugin
from . import CheckPack, PackContext


def _relativize_path(raw_path: str, scratch_dir: Path) -> str:
    try:
        p = Path(raw_path)
        if p.is_absolute():
            rel = os.path.relpath(p, scratch_dir)
            if not rel.startswith(".."):
                return rel.replace("\\", "/")
    except Exception:
        pass
    return raw_path.replace("\\", "/")


class BuildTestPack(CheckPack):
    pack_id = "build_test"
    name = "Build & Test Runner"

    def run(self, ctx: PackContext) -> PackResult:
        t0 = time.monotonic()
        logs: list[str] = []
        issues: list[IssueDraft] = []

        def emit(msg: str) -> None:
            logs.append(msg)
            ctx.log(self.pack_id, msg)

        if not ctx.source_dir or not ctx.source_dir.exists():
            emit("No source code workspace configured (API-only project); skipping Build & Test.")
            return PackResult(
                pack_id=self.pack_id,
                status="unverified",
                duration_ms=int((time.monotonic() - t0) * 1000),
                summary="No source repository attached (API-only project).",
                logs=logs,
            )

        commands = ctx.project.get("commands") or {}
        stack_name = ctx.project.get("detected_stack") or "unknown"
        plugin = get_stack_plugin(stack_name)

        steps = [
            ("install", commands.get("install", "").strip(), "high"),
            ("build", commands.get("build", "").strip(), "high"),
            ("test", commands.get("test", "").strip(), "high"),
        ]
        active_steps = [(phase, cmd, sev) for phase, cmd, sev in steps if cmd]
        if not active_steps:
            emit("No install/build/test commands configured for this project.")
            return PackResult(
                pack_id=self.pack_id,
                status="unverified",
                duration_ms=int((time.monotonic() - t0) * 1000),
                summary="No build or test commands configured.",
                logs=logs,
            )

        scratch_dir = make_scratch_copy(ctx.source_dir, prefix="crucible_bt_")
        metrics: dict[str, object] = {"stack": stack_name, "steps": {}}
        try:
            emit(f"Detected stack: {stack_name}. Running {len(active_steps)} phase(s) in {ctx.sandbox.mode} sandbox.")
            for phase, cmd, severity in active_steps:
                emit(f"── Phase: {phase.upper()} ──")
                res = ctx.sandbox.run_command(
                    cmd,
                    cwd=scratch_dir,
                    stack=stack_name,
                    allow_network=(phase == "install"),
                    on_log=emit,
                )
                combined_out = (res.stdout + "\n" + res.stderr).strip()
                if combined_out:
                    for line in combined_out.splitlines()[:120]:
                        emit(f"  {line}")
                metrics["steps"][phase] = {  # type: ignore[index]
                    "returncode": res.returncode,
                    "duration_ms": res.duration_ms,
                    "timed_out": res.timed_out,
                }

                if phase == "test" and plugin:
                    metrics["test_summary"] = plugin.parse_test_summary(res.stdout, res.stderr)

                if res.returncode != 0:
                    if phase == "test" and plugin:
                        parsed = plugin.parse_test_failures(res.stdout, res.stderr)
                        if parsed:
                            for fail in parsed:
                                rel_file = _relativize_path(fail.file_path, scratch_dir)
                                loc = f"{rel_file}:{fail.line}" if fail.line else f"{rel_file}::{fail.test_name}"
                                issues.append(
                                    IssueDraft(
                                        pack=self.pack_id,
                                        category="test_failure",
                                        severity="high",
                                        title=f"Failing test: {fail.test_name}",
                                        explanation=(
                                            f"Automated test '{fail.test_name}' failed during the test run. "
                                            "This indicates a behavioral bug or contract violation in the code under test."
                                        ),
                                        evidence_type="log",
                                        evidence_payload={
                                            "test_name": fail.test_name,
                                            "excerpt": fail.error_excerpt,
                                            "returncode": res.returncode,
                                        },
                                        location=loc,
                                        reproduction=cmd,
                                        suggested_fix=(
                                            f"Inspect {loc}, trace the assertion mismatch in the error excerpt, "
                                            "and fix the underlying implementation (never weaken the test to hide it)."
                                        ),
                                        fingerprint_key=f"test_failure:{fail.test_name}",
                                    )
                                )
                        else:
                            issues.append(
                                IssueDraft(
                                    pack=self.pack_id,
                                    category="test_failure",
                                    severity="high",
                                    title="Test suite exited with non-zero status",
                                    explanation=(
                                        f"The test command exited with code {res.returncode}. "
                                        "One or more tests failed or crashed before completing."
                                    ),
                                    evidence_type="log",
                                    evidence_payload={
                                        "excerpt": combined_out[-2500:] if combined_out else "No output captured.",
                                        "returncode": res.returncode,
                                        "timed_out": res.timed_out,
                                    },
                                    location=f"command:{phase}",
                                    reproduction=cmd,
                                    suggested_fix="Run the test command locally and resolve the reported error.",
                                    fingerprint_key=f"phase_fail:{phase}",
                                )
                            )
                    else:
                        issues.append(
                            IssueDraft(
                                pack=self.pack_id,
                                category=f"{phase}_failure",
                                severity=severity,
                                title=f"{phase.capitalize()} step failed (exit {res.returncode})",
                                explanation=(
                                    f"The {phase} command failed"
                                    + (" due to timeout." if res.timed_out else f" with exit code {res.returncode}.")
                                ),
                                evidence_type="log",
                                evidence_payload={
                                    "excerpt": combined_out[-2500:] if combined_out else "No output captured.",
                                    "returncode": res.returncode,
                                    "timed_out": res.timed_out,
                                },
                                location=f"command:{phase}",
                                reproduction=cmd,
                                suggested_fix=f"Fix the {phase} error reported in the log excerpt and re-run.",
                                fingerprint_key=f"phase_fail:{phase}",
                            )
                        )
                        if phase in ("install", "build"):
                            emit(f"Stopping remaining build/test phases because {phase} failed.")
                            break
        finally:
            cleanup_scratch(scratch_dir)

        status = "fail" if issues else "pass"
        summary = (
            f"{len(issues)} build/test issue(s) found."
            if issues
            else f"All {len(active_steps)} build/test phase(s) passed."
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
