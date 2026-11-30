"""Asynchronous Run Orchestrator.

Coordinates pack execution in deterministic order, manages optional ephemeral target
API server lifecycle (if `api_start_cmd` is configured on a project), captures CLI
targets before output packs run, streams live per-pack logs/status to SSE subscribers,
and persists all deduplicated issues and run verdicts to SQLite.
"""
from __future__ import annotations

import json
import queue
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from .db import Database
from .models import compute_run_verdict, utc_now_iso
from .packs import PackContext
from .packs.registry import PACK_EXECUTION_ORDER, PACK_REGISTRY
from .sandbox import SandboxRunner, build_restricted_env, cleanup_scratch, make_scratch_copy
from .workspace import ensure_workspace_dirs


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_port(port: int, timeout_sec: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.4):
                return True
        except OSError:
            time.sleep(0.15)
    return False


class RunOrchestrator:
    """Manages background QA runs and live event streaming."""

    def __init__(self, db: Database):
        self.db = db
        self._lock = threading.RLock()
        self._subscribers: dict[str, list[queue.Queue[dict[str, Any]]]] = {}
        self._active_threads: dict[str, threading.Thread] = {}

    def subscribe(self, run_id: str) -> queue.Queue[dict[str, Any]]:
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=500)
        with self._lock:
            self._subscribers.setdefault(run_id, []).append(q)
        return q

    def unsubscribe(self, run_id: str, q: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            subs = self._subscribers.get(run_id)
            if subs and q in subs:
                subs.remove(q)

    def _broadcast(self, run_id: str, event: dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subscribers.get(run_id, []))
        for q in subs:
            try:
                q.put_nowait(event)
            except queue.Full:
                pass

    def start_run(
        self,
        project_id: str,
        *,
        selected_packs: list[str] | None = None,
        options: dict[str, Any] | None = None,
        sync: bool = False,
    ) -> dict[str, Any]:
        project = self.db.get_project(project_id)
        if not project:
            raise ValueError(f"Project not found: {project_id}")

        settings = self.db.get_settings()
        sandbox = SandboxRunner(settings)

        raw_packs = selected_packs if selected_packs is not None else project.get("enabled_packs") or []
        ordered_packs = [p for p in PACK_EXECUTION_ORDER if p in raw_packs and p in PACK_REGISTRY]
        if not ordered_packs:
            raise ValueError("No valid check packs selected for this run.")

        run = self.db.create_run(
            project_id=project_id,
            selected_packs=ordered_packs,
            sandbox_mode=sandbox.mode,
            sandbox_warning=sandbox.warning,
            options=options or {},
        )

        if sync:
            self._execute_run(run["id"], project, ordered_packs, settings, sandbox, options or {})
            return self.db.get_run(run["id"])  # type: ignore[return-value]

        t = threading.Thread(
            target=self._execute_run,
            args=(run["id"], project, ordered_packs, settings, sandbox, options or {}),
            daemon=True,
            name=f"crucible-run-{run['id']}",
        )
        with self._lock:
            self._active_threads[run["id"]] = t
        t.start()
        return run

    def _capture_cli_targets(self, ctx: PackContext, pack_results: dict[str, Any]) -> None:
        """Execute any configured project CLI capture targets in a scratch copy before output packs run."""
        cli_targets = ctx.project.get("cli_targets") or []
        if not cli_targets or not ctx.source_dir or not ctx.source_dir.exists():
            return

        scratch = make_scratch_copy(ctx.source_dir, prefix="crucible_cli_")
        stack = ctx.project.get("detected_stack") or "python"
        try:
            for item in cli_targets:
                name = (item.get("name") or "cli").strip()
                cmd = (item.get("command") or "").strip()
                if not cmd:
                    continue
                target_key = name if name.startswith("cli:") else f"cli:{name}"
                res = ctx.sandbox.run_command(cmd, cwd=scratch, stack=stack, timeout_sec=60)
                raw_out = res.stdout if res.stdout.strip() else res.stderr
                parsed = None
                try:
                    parsed = json.loads(raw_out)
                    pretty = json.dumps(parsed, indent=2, sort_keys=True)
                    ctype = "application/json"
                except Exception:
                    pretty = raw_out
                    ctype = "text/plain"

                art = ctx.save_artifact(
                    pack="golden_compare",
                    name=target_key,
                    artifact_type="cli_output",
                    content=pretty,
                    content_type=ctype,
                    filename=f"{target_key.replace(':', '_')}.{'json' if parsed is not None else 'txt'}",
                    meta={"command": cmd, "returncode": res.returncode},
                )
                ctx.captured_outputs[target_key] = {
                    "target_name": target_key,
                    "artifact_id": art["id"],
                    "file_path": art["file_path"],
                    "text": pretty,
                    "parsed_json": parsed,
                    "returncode": res.returncode,
                    "content_type": ctype,
                }
        finally:
            cleanup_scratch(scratch)

    def _start_ephemeral_api_server(
        self, project: dict[str, Any], source_dir: Path | None
    ) -> tuple[str, subprocess.Popen[str] | None, Path | None]:
        """If the project defines `api_start_cmd` and needs a local service, launch it in a scratch copy."""
        start_cmd = (project.get("api_start_cmd") or "").strip()
        configured_base = (project.get("api_base_url") or "").strip()
        if not start_cmd or not source_dir or not source_dir.exists():
            return configured_base, None, None

        # If a configured URL is already responding, use it directly
        if configured_base:
            try:
                urllib.request.urlopen(configured_base.rstrip("/") + "/", timeout=1.5)
                return configured_base, None, None
            except Exception:
                pass

        port = _find_free_port()
        scratch = make_scratch_copy(source_dir, prefix="crucible_api_")
        cmd = start_cmd.replace("{PORT}", str(port)).replace("{port}", str(port))
        env = build_restricted_env(extra_env={"PORT": str(port), "CRUCIBLE_API_PORT": str(port)}, allow_network=True)
        proc = subprocess.Popen(
            cmd,
            shell=True,
            cwd=str(scratch),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if _wait_for_port(port, timeout_sec=8.0):
            return f"http://127.0.0.1:{port}", proc, scratch

        # Failed to boot — tear down cleanly and fall back
        self._stop_ephemeral_api_server(proc, scratch)
        return configured_base, None, None

    def _stop_ephemeral_api_server(self, proc: subprocess.Popen[str] | None, scratch: Path | None) -> None:
        if proc:
            try:
                proc.terminate()
                proc.wait(timeout=4)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            finally:
                for stream in (proc.stdout, proc.stderr):
                    try:
                        if stream:
                            stream.close()
                    except Exception:
                        pass
        if scratch:
            cleanup_scratch(scratch)

    def _execute_run(
        self,
        run_id: str,
        project: dict[str, Any],
        ordered_packs: list[str],
        settings: dict[str, Any],
        sandbox: SandboxRunner,
        options: dict[str, Any],
    ) -> None:
        run_record = self.db.get_run(run_id)
        if not run_record:
            return
        pack_results: dict[str, dict[str, Any]] = dict(run_record["pack_results"])
        self.db.update_run(run_id, {"status": "running"})
        self._broadcast(run_id, {"type": "run_status", "run_id": run_id, "status": "running"})

        ws = ensure_workspace_dirs(settings["workspace_dir"], project["id"])
        source_dir = Path(project["workspace_path"]) if project.get("workspace_path") else None
        if source_dir and not source_dir.exists():
            source_dir = None

        needs_api = any(p in ordered_packs for p in ("api_validator", "golden_compare", "rule_engine", "consistency_checks"))
        api_base_runtime = project.get("api_base_url") or ""
        api_proc = None
        api_scratch = None

        def on_log(pack_id: str, line: str) -> None:
            if pack_id in pack_results:
                pack_results[pack_id].setdefault("logs", []).append(line)
            self._broadcast(run_id, {"type": "pack_log", "run_id": run_id, "pack_id": pack_id, "line": line})

        ctx = PackContext(
            project=project,
            run_id=run_id,
            db=self.db,
            sandbox=sandbox,
            source_dir=source_dir,
            artifacts_dir=ws["artifacts"],
            settings=settings,
            options=options,
            api_base_url_runtime=api_base_runtime,
            on_log=on_log,
        )

        all_recorded_issues: list[dict[str, Any]] = []
        try:
            if needs_api:
                api_base_runtime, api_proc, api_scratch = self._start_ephemeral_api_server(project, source_dir)
                ctx.api_base_url_runtime = api_base_runtime

            # Capture CLI targets ahead of output-consuming packs
            if any(p in ordered_packs for p in ("golden_compare", "rule_engine", "consistency_checks", "secret_scan")):
                self._capture_cli_targets(ctx, pack_results)

            for pack_id in ordered_packs:
                pack = PACK_REGISTRY[pack_id]
                pack_results[pack_id] = {
                    "pack_id": pack_id,
                    "status": "running",
                    "duration_ms": 0,
                    "summary": "Running...",
                    "logs": [],
                    "issue_count": 0,
                    "metrics": {},
                }
                self.db.update_run(run_id, {"pack_results": pack_results})
                self._broadcast(run_id, {"type": "pack_status", "run_id": run_id, "pack_id": pack_id, "status": "running"})

                try:
                    result = pack.run(ctx)
                    recorded_for_pack = []
                    for draft in result.issues:
                        rec = self.db.record_issue(project["id"], run_id, draft)
                        recorded_for_pack.append(rec)
                        all_recorded_issues.append(rec)

                    pack_results[pack_id] = {
                        "pack_id": pack_id,
                        "status": result.status,
                        "duration_ms": result.duration_ms,
                        "summary": result.summary,
                        "logs": result.logs[-250:],
                        "issue_count": len(recorded_for_pack),
                        "metrics": result.metrics,
                    }
                except Exception as exc:
                    pack_results[pack_id] = {
                        "pack_id": pack_id,
                        "status": "error",
                        "duration_ms": 0,
                        "summary": f"Pack crashed: {exc}",
                        "logs": pack_results[pack_id].get("logs", []) + [f"INTERNAL PACK ERROR: {exc}"],
                        "issue_count": 0,
                        "metrics": {},
                    }

                self.db.update_run(run_id, {"pack_results": pack_results})
                self._broadcast(
                    run_id,
                    {
                        "type": "pack_status",
                        "run_id": run_id,
                        "pack_id": pack_id,
                        "status": pack_results[pack_id]["status"],
                        "summary": pack_results[pack_id]["summary"],
                        "duration_ms": pack_results[pack_id]["duration_ms"],
                        "issue_count": pack_results[pack_id]["issue_count"],
                    },
                )

            verdict = compute_run_verdict(pack_results, all_recorded_issues)
            now = utc_now_iso()
            self.db.update_run(
                run_id,
                {
                    "status": "completed",
                    "verdict": verdict,
                    "finished_at": now,
                    "pack_results": pack_results,
                },
            )
            self.db.update_project(project["id"], {"last_run_at": now})
            self._broadcast(
                run_id,
                {"type": "run_complete", "run_id": run_id, "status": "completed", "verdict": verdict},
            )
        except Exception as exc:
            now = utc_now_iso()
            self.db.update_run(
                run_id,
                {
                    "status": "failed",
                    "verdict": "FAIL",
                    "finished_at": now,
                    "pack_results": pack_results,
                },
            )
            self._broadcast(
                run_id,
                {"type": "run_complete", "run_id": run_id, "status": "failed", "verdict": "FAIL", "error": str(exc)},
            )
        finally:
            self._stop_ephemeral_api_server(api_proc, api_scratch)
            with self._lock:
                self._active_threads.pop(run_id, None)
