"""Crucible HTTP REST API, SSE live-stream, and SPA static file server."""
from __future__ import annotations

import base64
import json
import mimetypes
import queue
import re
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .config import ALL_PACK_IDS, PACK_METADATA, WEB_DIR
from .db import Database
from .demo_loader import load_demo_project
from .packs.api_validator import call_http_endpoint, generate_schema_from_sample
from .packs.consistency_checks import CONSISTENCY_TEMPLATES
from .packs.golden_compare import compute_side_by_side_diff
from .packs.regression_compare import compare_two_runs
from .packs.rule_engine import BUILTIN_RULE_TEMPLATES
from .packs.test_integrity import create_baseline_snapshot
from .reporter import export_run_markdown, generate_optional_ai_assist
from .runner import RunOrchestrator
from .sandbox import SandboxRunner, check_docker_available
from .stacks import detect_stack
from .workspace import ensure_workspace_dirs, ingest_github_url, ingest_zip_bytes


class CrucibleServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], db: Database, orchestrator: RunOrchestrator):
        self.db = db
        self.orchestrator = orchestrator
        super().__init__(server_address, CrucibleRequestHandler)


class CrucibleRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # quiet clean stdout
        return

    @property
    def db(self) -> Database:
        return self.server.db  # type: ignore[attr-defined]

    @property
    def orchestrator(self) -> RunOrchestrator:
        return self.server.orchestrator  # type: ignore[attr-defined]

    def _send_json(self, data: Any, status: int = 200) -> None:
        raw = json.dumps(data, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_text(self, text: str, content_type: str = "text/plain; charset=utf-8", status: int = 200, filename: str | None = None) -> None:
        raw = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    def _serve_static(self, req_path: str) -> None:
        rel = req_path.lstrip("/") or "index.html"
        target = (WEB_DIR / rel).resolve()
        if not str(target).startswith(str(WEB_DIR.resolve())) or not target.exists() or target.is_dir():
            # SPA route fallback
            target = (WEB_DIR / "index.html").resolve()
        if not target.exists():
            self._send_text("Frontend files missing.", status=404)
            return
        mime, _ = mimetypes.guess_type(str(target))
        if target.suffix == ".js":
            mime = "application/javascript; charset=utf-8"
        elif target.suffix == ".css":
            mime = "text/css; charset=utf-8"
        elif target.suffix == ".html":
            mime = "text/html; charset=utf-8"
        raw = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(raw)

    # ── HTTP Dispatchers ──────────────────────────────────────────────────

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if not path.startswith("/api/"):
            self._serve_static(path)
            return

        try:
            self._handle_get_api(path, qs)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            self._send_json({"error": f"Server error: {exc}"}, status=500)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            self._handle_post_api(path)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            self._send_json({"error": f"Server error: {exc}"}, status=500)

    def do_PATCH(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            self._handle_patch_api(path)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            self._send_json({"error": f"Server error: {exc}"}, status=500)

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            self._handle_delete_api(path)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            self._send_json({"error": f"Server error: {exc}"}, status=500)

    # ── GET API ───────────────────────────────────────────────────────────

    def _handle_get_api(self, path: str, qs: dict[str, list[str]]) -> None:
        if path == "/api/health":
            docker_ok, docker_msg = check_docker_available()
            self._send_json({"status": "ok", "docker_available": docker_ok, "docker_message": docker_msg})
            return

        if path == "/api/meta":
            docker_ok, docker_msg = check_docker_available()
            self._send_json(
                {
                    "packs": [PACK_METADATA[p] for p in ALL_PACK_IDS],
                    "rule_templates": BUILTIN_RULE_TEMPLATES,
                    "consistency_templates": CONSISTENCY_TEMPLATES,
                    "docker_available": docker_ok,
                    "docker_message": docker_msg,
                }
            )
            return

        if path == "/api/settings":
            settings = self.db.get_settings()
            docker_ok, docker_msg = check_docker_available()
            self._send_json({**settings, "docker_available": docker_ok, "docker_message": docker_msg})
            return

        if path == "/api/dashboard":
            projects = self.db.list_projects()
            cards = []
            totals = {"projects": len(projects), "open_critical": 0, "open_high": 0, "open_total": 0, "regressions": 0}
            for p in projects:
                summary = self.db.get_project_dashboard_summary(p["id"])
                totals["open_critical"] += summary["open_counts"]["critical"]
                totals["open_high"] += summary["open_counts"]["high"]
                totals["open_total"] += summary["open_total"]
                totals["regressions"] += summary["regressions"]
                cards.append({"project": p, "summary": summary})
            docker_ok, docker_msg = check_docker_available()
            self._send_json({"totals": totals, "projects": cards, "docker_available": docker_ok, "docker_message": docker_msg})
            return

        if path == "/api/projects":
            self._send_json({"projects": self.db.list_projects()})
            return

        m = re.match(r"^/api/projects/([^/]+)$", path)
        if m:
            pid = m.group(1)
            proj = self.db.get_project(pid)
            if not proj:
                self._send_json({"error": "Project not found"}, status=404)
                return
            baseline = self.db.get_active_baseline(pid)
            baselines = self.db.list_baselines(pid)
            summary = self.db.get_project_dashboard_summary(pid)
            self._send_json({"project": proj, "active_baseline": baseline, "baselines": baselines, "summary": summary})
            return

        m = re.match(r"^/api/projects/([^/]+)/expectations$", path)
        if m:
            pid = m.group(1)
            exp_type = qs.get("type", [None])[0]
            exps = self.db.list_expectations(pid, exp_type=exp_type)
            # Enrich golden expectations with latest captured artifact diff preview
            for exp in exps:
                if exp["type"] == "golden":
                    latest = self.db.get_latest_artifact_for_target(pid, exp["target"])
                    if latest and Path(latest["file_path"]).exists():
                        actual_text = Path(latest["file_path"]).read_text(encoding="utf-8", errors="replace")
                        diff = compute_side_by_side_diff(exp["payload"].get("content", ""), actual_text, label=exp["name"])
                        exp["latest_artifact"] = {
                            "id": latest["id"],
                            "run_id": latest["run_id"],
                            "created_at": latest["created_at"],
                            "content": actual_text,
                            "changed": diff["changed"],
                            "added_lines": diff["added_lines"],
                            "removed_lines": diff["removed_lines"],
                            "rows": diff["rows"][:200],
                        }
            self._send_json({"expectations": exps})
            return

        m = re.match(r"^/api/projects/([^/]+)/baselines$", path)
        if m:
            pid = m.group(1)
            self._send_json(
                {
                    "active": self.db.get_active_baseline(pid),
                    "history": self.db.list_baselines(pid),
                }
            )
            return

        if path == "/api/runs":
            pid = qs.get("project_id", [None])[0]
            runs = self.db.list_runs(project_id=pid, limit=50)
            for r in runs:
                r["issue_count"] = len(self.db.get_run_issue_ids(r["id"]))
            self._send_json({"runs": runs})
            return

        if path == "/api/runs/compare":
            base_id = qs.get("base", [None])[0]
            target_id = qs.get("target", [None])[0]
            if not base_id or not target_id:
                raise ValueError("Provide both 'base' and 'target' run IDs.")
            self._send_json(compare_two_runs(self.db, base_id, target_id))
            return

        m = re.match(r"^/api/runs/([^/]+)$", path)
        if m:
            rid = m.group(1)
            run = self.db.get_run(rid)
            if not run:
                self._send_json({"error": "Run not found"}, status=404)
                return
            issues = self.db.list_issues(run_id=rid)
            artifacts = self.db.list_run_artifacts(rid)
            for a in artifacts:
                p = Path(a["file_path"])
                a["preview"] = p.read_text(encoding="utf-8", errors="replace")[:4000] if p.exists() else ""
            project = self.db.get_project(run["project_id"])
            self._send_json({"run": run, "project": project, "issues": issues, "artifacts": artifacts})
            return

        m = re.match(r"^/api/runs/([^/]+)/report\.md$", path)
        if m:
            rid = m.group(1)
            run = self.db.get_run(rid)
            if not run:
                self._send_json({"error": "Run not found"}, status=404)
                return
            project = self.db.get_project(run["project_id"])
            issues = self.db.list_issues(run_id=rid)
            artifacts = self.db.list_run_artifacts(rid)
            md = export_run_markdown(project=project, run=run, issues=issues, artifacts=artifacts)  # type: ignore[arg-type]
            self._send_text(md, content_type="text/markdown; charset=utf-8", filename=f"crucible-report-{rid}.md")
            return

        m = re.match(r"^/api/runs/([^/]+)/stream$", path)
        if m:
            self._handle_sse_stream(m.group(1))
            return

        if path == "/api/issues":
            issues = self.db.list_issues(
                project_id=qs.get("project_id", [None])[0],
                run_id=qs.get("run_id", [None])[0],
                severity=qs.get("severity", [None])[0],
                pack=qs.get("pack", [None])[0],
                status=qs.get("status", [None])[0],
                regression_only=(qs.get("regression", ["0"])[0] in ("1", "true", "yes")),
                search=qs.get("q", [None])[0],
            )
            self._send_json({"issues": issues})
            return

        m = re.match(r"^/api/issues/([^/]+)$", path)
        if m:
            iss = self.db.get_issue(m.group(1))
            if not iss:
                self._send_json({"error": "Issue not found"}, status=404)
                return
            settings = self.db.get_settings()
            ai_assist = generate_optional_ai_assist(iss, settings)
            project = self.db.get_project(iss["project_id"])
            self._send_json({"issue": iss, "project": project, "ai_assist": ai_assist})
            return

        self._send_json({"error": f"Unknown endpoint: {path}"}, status=404)

    def _handle_sse_stream(self, run_id: str) -> None:
        run = self.db.get_run(run_id)
        if not run:
            self._send_json({"error": "Run not found"}, status=404)
            return
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        def write_event(payload: dict[str, Any]) -> bool:
            try:
                msg = f"data: {json.dumps(payload, default=str)}\n\n".encode("utf-8")
                self.wfile.write(msg)
                self.wfile.flush()
                return True
            except Exception:
                return False

        # Send initial snapshot
        if not write_event({"type": "snapshot", "run": run}):
            return
        if run["status"] in ("completed", "failed"):
            return

        q = self.orchestrator.subscribe(run_id)
        try:
            while True:
                try:
                    ev = q.get(timeout=15.0)
                    if not write_event(ev):
                        break
                    if ev.get("type") == "run_complete":
                        break
                except queue.Empty:
                    cur = self.db.get_run(run_id)
                    if not cur or cur["status"] in ("completed", "failed"):
                        write_event({"type": "snapshot", "run": cur})
                        break
                    if not write_event({"type": "heartbeat"}):
                        break
        finally:
            self.orchestrator.unsubscribe(run_id, q)

    # ── POST API ──────────────────────────────────────────────────────────

    def _handle_post_api(self, path: str) -> None:
        body = self._read_json_body()

        if path == "/api/demo/load":
            project = load_demo_project(self.db)
            self._send_json({"project": project}, status=201)
            return

        if path == "/api/projects":
            self._create_project_handler(body)
            return

        if path == "/api/schema/generate":
            sample = body.get("sample")
            if sample is None and body.get("url"):
                status_code, resp_text, _ = call_http_endpoint(
                    base_url=body.get("base_url", ""),
                    method=body.get("method", "GET"),
                    path=body.get("url", ""),
                    headers=body.get("headers") or {},
                    body=body.get("request_body"),
                )
                sample = json.loads(resp_text)
                schema = generate_schema_from_sample(sample)
                self._send_json({"schema": schema, "sample": sample, "status_code": status_code})
                return
            if isinstance(sample, str):
                sample = json.loads(sample)
            if sample is None:
                raise ValueError("Provide a JSON 'sample' or live 'url' to generate a JSON Schema.")
            self._send_json({"schema": generate_schema_from_sample(sample)})
            return

        m = re.match(r"^/api/projects/([^/]+)/runs$", path)
        if m:
            pid = m.group(1)
            run = self.orchestrator.start_run(
                pid,
                selected_packs=body.get("selected_packs"),
                options=body.get("options") or {},
                sync=bool(body.get("sync", False)),
            )
            self._send_json({"run": run}, status=201)
            return

        m = re.match(r"^/api/projects/([^/]+)/expectations$", path)
        if m:
            pid = m.group(1)
            exp = self.db.create_expectation(
                project_id=pid,
                exp_type=body["type"],
                name=body["name"],
                target=body.get("target", ""),
                payload=body.get("payload") or {},
                note=body.get("note", "Initial version"),
            )
            self._send_json({"expectation": exp}, status=201)
            return

        m = re.match(r"^/api/projects/([^/]+)/baseline$", path)
        if m:
            pid = m.group(1)
            proj = self.db.get_project(pid)
            if not proj:
                self._send_json({"error": "Project not found"}, status=404)
                return
            if not proj.get("workspace_path") or not Path(proj["workspace_path"]).exists():
                raise ValueError("Project has no source directory to baseline.")
            settings = self.db.get_settings()
            ws = ensure_workspace_dirs(settings["workspace_dir"], pid)
            existing = self.db.list_baselines(pid)
            tag = f"baseline_v{len(existing) + 1}"
            sandbox = SandboxRunner(settings)
            hashes, snap_dir, coverage = create_baseline_snapshot(
                source_dir=Path(proj["workspace_path"]),
                baselines_root=ws["baselines"],
                baseline_tag=tag,
                stack=proj.get("detected_stack", "unknown"),
                sandbox=sandbox,
                test_cmd=(proj.get("commands") or {}).get("test", ""),
            )
            base = self.db.set_baseline(
                project_id=pid,
                hashes=hashes,
                snapshot_dir=str(snap_dir),
                coverage=coverage,
                note=body.get("note") or f"Explicit user baseline update ({tag})",
            )
            self._send_json({"baseline": base}, status=201)
            return

        m = re.match(r"^/api/artifacts/([^/]+)/mark-golden$", path)
        if m:
            aid = m.group(1)
            art = self.db.get_artifact(aid)
            if not art:
                self._send_json({"error": "Artifact not found"}, status=404)
                return
            content = Path(art["file_path"]).read_text(encoding="utf-8", errors="replace") if Path(art["file_path"]).exists() else ""
            # Check if a golden already exists for this target
            existing_goldens = [
                g for g in self.db.list_expectations(art["project_id"], exp_type="golden") if g["target"] == art["name"]
            ]
            note = body.get("note") or f"Marked golden from run {art['run_id']}"
            if existing_goldens:
                exp = self.db.update_expectation(
                    existing_goldens[0]["id"],
                    payload={
                        "content": content,
                        "content_type": art["content_type"],
                        "source_artifact_id": art["id"],
                        "source_run_id": art["run_id"],
                    },
                    bump_version=True,
                    note=note,
                )
            else:
                exp = self.db.create_expectation(
                    project_id=art["project_id"],
                    exp_type="golden",
                    name=body.get("name") or f"Golden: {art['name']}",
                    target=art["name"],
                    payload={
                        "content": content,
                        "content_type": art["content_type"],
                        "source_artifact_id": art["id"],
                        "source_run_id": art["run_id"],
                    },
                    note=note,
                )
            self._send_json({"expectation": exp}, status=201)
            return

        m = re.match(r"^/api/expectations/([^/]+)/approve-latest$", path)
        if m:
            eid = m.group(1)
            exp = self.db.get_expectation(eid)
            if not exp or exp["type"] != "golden":
                self._send_json({"error": "Golden expectation not found"}, status=404)
                return
            latest = self.db.get_latest_artifact_for_target(exp["project_id"], exp["target"])
            if not latest or not Path(latest["file_path"]).exists():
                raise ValueError("No latest captured output found to approve for this golden target.")
            content = Path(latest["file_path"]).read_text(encoding="utf-8", errors="replace")
            updated = self.db.update_expectation(
                eid,
                payload={
                    "content": content,
                    "content_type": latest["content_type"],
                    "source_artifact_id": latest["id"],
                    "source_run_id": latest["run_id"],
                },
                bump_version=True,
                note=body.get("note") or f"Explicitly approved from run {latest['run_id']}",
            )
            self._send_json({"expectation": updated})
            return

        self._send_json({"error": f"Unknown endpoint: {path}"}, status=404)

    def _create_project_handler(self, body: dict[str, Any]) -> None:
        name = (body.get("name") or "").strip()
        source_type = (body.get("source_type") or "").strip().lower()
        if source_type not in ("github", "zip", "api"):
            raise ValueError("source_type must be 'github', 'zip', or 'api'.")
        if not name:
            raise ValueError("Project name is required.")

        settings = self.db.get_settings()
        source_ref = (body.get("source_ref") or "").strip()
        api_base_url = (body.get("api_base_url") or "").strip()
        api_start_cmd = (body.get("api_start_cmd") or "").strip()

        if source_type == "api" and not api_base_url:
            raise ValueError("API Base URL is required for API projects.")
        if source_type == "github" and not source_ref:
            raise ValueError("GitHub repo URL is required.")
        if source_type == "zip" and not body.get("zip_base64"):
            raise ValueError("ZIP file upload payload is required.")

        project = self.db.create_project(
            name=name,
            source_type=source_type,
            source_ref=source_ref or api_base_url,
            api_base_url=api_base_url,
            api_start_cmd=api_start_cmd,
        )
        ws = ensure_workspace_dirs(settings["workspace_dir"], project["id"])

        try:
            if source_type == "github":
                ingest_github_url(source_ref, ws["source"])
            elif source_type == "zip":
                zip_bytes = base64.b64decode(body["zip_base64"])
                ingest_zip_bytes(zip_bytes, ws["source"])
        except Exception:
            self.db.delete_project(project["id"])
            raise

        if source_type in ("github", "zip"):
            stack, commands = detect_stack(ws["source"])
            project = self.db.update_project(
                project["id"],
                {
                    "workspace_path": str(ws["source"]),
                    "detected_stack": stack,
                    "commands": commands,
                },
            )
            assert project is not None
            # Automatically lock initial test baseline upon ingestion
            sandbox = SandboxRunner(settings)
            hashes, snap_dir, coverage = create_baseline_snapshot(
                source_dir=ws["source"],
                baselines_root=ws["baselines"],
                baseline_tag="baseline_v1_initial",
                stack=stack,
                sandbox=sandbox,
                test_cmd=commands.get("test", ""),
            )
            if hashes:
                self.db.set_baseline(
                    project_id=project["id"],
                    hashes=hashes,
                    snapshot_dir=str(snap_dir),
                    coverage=coverage,
                    note="Initial baseline locked on project import",
                )

        self._send_json({"project": project}, status=201)

    # ── PATCH & DELETE API ────────────────────────────────────────────────

    def _handle_patch_api(self, path: str) -> None:
        body = self._read_json_body()

        if path == "/api/settings":
            updated = self.db.update_settings(body)
            self._send_json(updated)
            return

        m = re.match(r"^/api/projects/([^/]+)$", path)
        if m:
            updated = self.db.update_project(m.group(1), body)
            if not updated:
                self._send_json({"error": "Project not found"}, status=404)
                return
            self._send_json({"project": updated})
            return

        m = re.match(r"^/api/expectations/([^/]+)$", path)
        if m:
            updated = self.db.update_expectation(
                m.group(1),
                name=body.get("name"),
                target=body.get("target"),
                payload=body.get("payload"),
                bump_version=bool(body.get("bump_version", False)),
                note=body.get("note", "Updated via UI"),
            )
            if not updated:
                self._send_json({"error": "Expectation not found"}, status=404)
                return
            self._send_json({"expectation": updated})
            return

        m = re.match(r"^/api/issues/([^/]+)$", path)
        if m:
            status = body.get("status")
            if not status:
                raise ValueError("status field is required.")
            updated = self.db.update_issue_status(
                m.group(1),
                status=status,
                ignore_reason=body.get("ignore_reason", ""),
            )
            if not updated:
                self._send_json({"error": "Issue not found"}, status=404)
                return
            self._send_json({"issue": updated})
            return

        self._send_json({"error": f"Unknown endpoint: {path}"}, status=404)

    def _handle_delete_api(self, path: str) -> None:
        m = re.match(r"^/api/projects/([^/]+)$", path)
        if m:
            ok = self.db.delete_project(m.group(1))
            self._send_json({"deleted": ok}, status=200 if ok else 404)
            return

        m = re.match(r"^/api/expectations/([^/]+)$", path)
        if m:
            ok = self.db.delete_expectation(m.group(1))
            self._send_json({"deleted": ok}, status=200 if ok else 404)
            return

        self._send_json({"error": f"Unknown endpoint: {path}"}, status=404)


def create_server(host: str = "127.0.0.1", port: int = 8420, db_path: Path | str | None = None) -> CrucibleServer:
    db = Database(db_path=db_path)
    orchestrator = RunOrchestrator(db)
    return CrucibleServer((host, port), db, orchestrator)
