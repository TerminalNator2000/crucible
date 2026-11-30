"""SQLite storage layer for Crucible with issue deduplication and regression tracking."""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any

from .config import ALL_PACK_IDS, DEFAULT_DATA_DIR, DEFAULT_SETTINGS
from .models import IssueDraft, SEVERITY_ORDER, VALID_ISSUE_STATUSES, utc_now_iso


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    source_type TEXT NOT NULL,           -- github | zip | api
    source_ref TEXT NOT NULL DEFAULT '',
    workspace_path TEXT NOT NULL DEFAULT '',
    detected_stack TEXT NOT NULL DEFAULT 'unknown',
    commands_json TEXT NOT NULL DEFAULT '{}',
    api_base_url TEXT NOT NULL DEFAULT '',
    api_start_cmd TEXT NOT NULL DEFAULT '',
    cli_targets_json TEXT NOT NULL DEFAULT '[]',
    enabled_packs_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_run_at TEXT
);

CREATE TABLE IF NOT EXISTS expectations (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    type TEXT NOT NULL,                  -- schema | golden | rule | consistency
    name TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',     -- endpoint key, artifact name, or file path
    payload_json TEXT NOT NULL DEFAULT '{}',
    version INTEGER NOT NULL DEFAULT 1,
    history_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS baselines (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    set_at TEXT NOT NULL,
    hashes_json TEXT NOT NULL DEFAULT '{}',
    snapshot_dir TEXT NOT NULL DEFAULT '',
    coverage_json TEXT NOT NULL DEFAULT '{}',
    note TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'queued',  -- queued | running | completed | failed
    verdict TEXT NOT NULL DEFAULT 'UNVERIFIED',
    sandbox_mode TEXT NOT NULL DEFAULT 'subprocess',
    sandbox_warning TEXT NOT NULL DEFAULT '',
    selected_packs_json TEXT NOT NULL DEFAULT '[]',
    pack_results_json TEXT NOT NULL DEFAULT '{}',
    options_json TEXT NOT NULL DEFAULT '{}',
    triggered_by TEXT NOT NULL DEFAULT 'manual',
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS run_artifacts (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    pack TEXT NOT NULL,
    name TEXT NOT NULL,
    artifact_type TEXT NOT NULL,         -- api_response | cli_output | file | log
    content_type TEXT NOT NULL DEFAULT 'application/json',
    file_path TEXT NOT NULL,
    sha256 TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS issues (
    id TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    project_id TEXT NOT NULL,
    first_run_id TEXT NOT NULL,
    last_run_id TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    times_seen INTEGER NOT NULL DEFAULT 1,
    pack TEXT NOT NULL,
    category TEXT NOT NULL,
    severity TEXT NOT NULL,
    title TEXT NOT NULL,
    explanation TEXT NOT NULL,
    evidence_type TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    location TEXT NOT NULL,
    reproduction TEXT NOT NULL DEFAULT '',
    suggested_fix TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open', -- open | acknowledged | resolved | ignored
    ignore_reason TEXT NOT NULL DEFAULT '',
    is_regression INTEGER NOT NULL DEFAULT 0,
    UNIQUE(project_id, fingerprint),
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS run_issues (
    run_id TEXT NOT NULL,
    issue_id TEXT NOT NULL,
    severity TEXT NOT NULL,
    pack TEXT NOT NULL,
    was_new INTEGER NOT NULL DEFAULT 0,
    was_reopened INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (run_id, issue_id),
    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE,
    FOREIGN KEY (issue_id) REFERENCES issues(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_issues_project ON issues(project_id, status, severity);
CREATE INDEX IF NOT EXISTS idx_runs_project ON runs(project_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_expectations_project ON expectations(project_id, type);
CREATE INDEX IF NOT EXISTS idx_artifacts_run ON run_artifacts(run_id);
"""


class Database:
    """Thread-safe SQLite store for Crucible."""

    def __init__(self, db_path: Path | str | None = None):
        if db_path is None:
            DEFAULT_DATA_DIR.mkdir(parents=True, exist_ok=True)
            db_path = DEFAULT_DATA_DIR / "crucible.db"
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(SCHEMA_SQL)
                now = utc_now_iso()
                for k, v in DEFAULT_SETTINGS.items():
                    conn.execute(
                        "INSERT OR IGNORE INTO settings(key, value_json, updated_at) VALUES (?, ?, ?)",
                        (k, json.dumps(v), now),
                    )
                conn.commit()
            finally:
                conn.close()

    # ── Settings ──────────────────────────────────────────────────────────

    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT key, value_json FROM settings").fetchall()
                merged = dict(DEFAULT_SETTINGS)
                for row in rows:
                    try:
                        merged[row["key"]] = json.loads(row["value_json"])
                    except json.JSONDecodeError:
                        merged[row["key"]] = row["value_json"]
                return merged
            finally:
                conn.close()

    def update_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                for key, value in updates.items():
                    if key in DEFAULT_SETTINGS:
                        conn.execute(
                            """
                            INSERT INTO settings(key, value_json, updated_at)
                            VALUES (?, ?, ?)
                            ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                            """,
                            (key, json.dumps(value), now),
                        )
                conn.commit()
            finally:
                conn.close()
        return self.get_settings()

    # ── Projects ──────────────────────────────────────────────────────────

    def _row_to_project(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "source_type": row["source_type"],
            "source_ref": row["source_ref"],
            "workspace_path": row["workspace_path"],
            "detected_stack": row["detected_stack"],
            "commands": json.loads(row["commands_json"] or "{}"),
            "api_base_url": row["api_base_url"],
            "api_start_cmd": row["api_start_cmd"],
            "cli_targets": json.loads(row["cli_targets_json"] or "[]"),
            "enabled_packs": json.loads(row["enabled_packs_json"] or "[]"),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "last_run_at": row["last_run_at"],
        }

    def create_project(
        self,
        *,
        name: str,
        source_type: str,
        source_ref: str = "",
        workspace_path: str = "",
        detected_stack: str = "unknown",
        commands: dict[str, str] | None = None,
        api_base_url: str = "",
        api_start_cmd: str = "",
        cli_targets: list[dict[str, Any]] | None = None,
        enabled_packs: list[str] | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        pid = project_id or new_id("proj")
        now = utc_now_iso()
        packs = enabled_packs if enabled_packs is not None else list(ALL_PACK_IDS)
        if source_type == "api" and enabled_packs is None:
            packs = [
                "api_validator",
                "golden_compare",
                "rule_engine",
                "consistency_checks",
                "secret_scan",
                "regression_compare",
            ]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO projects(
                        id, name, source_type, source_ref, workspace_path,
                        detected_stack, commands_json, api_base_url, api_start_cmd,
                        cli_targets_json, enabled_packs_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        name,
                        source_type,
                        source_ref,
                        workspace_path,
                        detected_stack,
                        json.dumps(commands or {}),
                        api_base_url,
                        api_start_cmd,
                        json.dumps(cli_targets or []),
                        json.dumps(packs),
                        now,
                        now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_project(pid)  # type: ignore[return-value]

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
                return self._row_to_project(row) if row else None
            finally:
                conn.close()

    def list_projects(self) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM projects ORDER BY created_at DESC").fetchall()
                return [self._row_to_project(r) for r in rows]
            finally:
                conn.close()

    def update_project(self, project_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_project(project_id)
        if not existing:
            return None
        now = utc_now_iso()
        fields = {
            "name": updates.get("name", existing["name"]),
            "source_ref": updates.get("source_ref", existing["source_ref"]),
            "workspace_path": updates.get("workspace_path", existing["workspace_path"]),
            "detected_stack": updates.get("detected_stack", existing["detected_stack"]),
            "commands_json": json.dumps(updates.get("commands", existing["commands"])),
            "api_base_url": updates.get("api_base_url", existing["api_base_url"]),
            "api_start_cmd": updates.get("api_start_cmd", existing["api_start_cmd"]),
            "cli_targets_json": json.dumps(updates.get("cli_targets", existing["cli_targets"])),
            "enabled_packs_json": json.dumps(updates.get("enabled_packs", existing["enabled_packs"])),
            "updated_at": now,
        }
        if "last_run_at" in updates:
            fields["last_run_at"] = updates["last_run_at"]
        with self._lock:
            conn = self._connect()
            try:
                set_clause = ", ".join(f"{k} = ?" for k in fields)
                conn.execute(
                    f"UPDATE projects SET {set_clause} WHERE id = ?",
                    [*fields.values(), project_id],
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_project(project_id)

    def delete_project(self, project_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # ── Expectations ──────────────────────────────────────────────────────

    def _row_to_expectation(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "type": row["type"],
            "name": row["name"],
            "target": row["target"],
            "payload": json.loads(row["payload_json"] or "{}"),
            "version": row["version"],
            "history": json.loads(row["history_json"] or "[]"),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def create_expectation(
        self,
        *,
        project_id: str,
        exp_type: str,
        name: str,
        target: str,
        payload: dict[str, Any],
        note: str = "Initial version",
    ) -> dict[str, Any]:
        eid = new_id("exp")
        now = utc_now_iso()
        history = [{"version": 1, "updated_at": now, "note": note}]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO expectations(
                        id, project_id, type, name, target, payload_json,
                        version, history_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                    """,
                    (eid, project_id, exp_type, name, target, json.dumps(payload), json.dumps(history), now, now),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_expectation(eid)  # type: ignore[return-value]

    def get_expectation(self, expectation_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM expectations WHERE id = ?", (expectation_id,)).fetchone()
                return self._row_to_expectation(row) if row else None
            finally:
                conn.close()

    def list_expectations(self, project_id: str, exp_type: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if exp_type:
                    rows = conn.execute(
                        "SELECT * FROM expectations WHERE project_id = ? AND type = ? ORDER BY created_at DESC",
                        (project_id, exp_type),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM expectations WHERE project_id = ? ORDER BY type, created_at DESC",
                        (project_id,),
                    ).fetchall()
                return [self._row_to_expectation(r) for r in rows]
            finally:
                conn.close()

    def update_expectation(
        self,
        expectation_id: str,
        *,
        name: str | None = None,
        target: str | None = None,
        payload: dict[str, Any] | None = None,
        bump_version: bool = False,
        note: str = "Updated",
    ) -> dict[str, Any] | None:
        existing = self.get_expectation(expectation_id)
        if not existing:
            return None
        now = utc_now_iso()
        new_version = existing["version"] + 1 if bump_version else existing["version"]
        history = list(existing["history"])
        if bump_version:
            history.append({"version": new_version, "updated_at": now, "note": note})
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE expectations
                    SET name = ?, target = ?, payload_json = ?, version = ?, history_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        name if name is not None else existing["name"],
                        target if target is not None else existing["target"],
                        json.dumps(payload if payload is not None else existing["payload"]),
                        new_version,
                        json.dumps(history),
                        now,
                        expectation_id,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_expectation(expectation_id)

    def delete_expectation(self, expectation_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM expectations WHERE id = ?", (expectation_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # ── Baselines ─────────────────────────────────────────────────────────

    def _row_to_baseline(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "set_at": row["set_at"],
            "hashes": json.loads(row["hashes_json"] or "{}"),
            "snapshot_dir": row["snapshot_dir"],
            "coverage": json.loads(row["coverage_json"] or "{}"),
            "note": row["note"],
            "is_active": bool(row["is_active"]),
        }

    def set_baseline(
        self,
        *,
        project_id: str,
        hashes: dict[str, str],
        snapshot_dir: str,
        coverage: dict[str, Any] | None = None,
        note: str = "Baseline locked",
    ) -> dict[str, Any]:
        bid = new_id("base")
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("UPDATE baselines SET is_active = 0 WHERE project_id = ?", (project_id,))
                conn.execute(
                    """
                    INSERT INTO baselines(
                        id, project_id, set_at, hashes_json, snapshot_dir, coverage_json, note, is_active
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                    """,
                    (bid, project_id, now, json.dumps(hashes), snapshot_dir, json.dumps(coverage or {}), note),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_active_baseline(project_id)  # type: ignore[return-value]

    def get_active_baseline(self, project_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM baselines WHERE project_id = ? AND is_active = 1 ORDER BY set_at DESC LIMIT 1",
                    (project_id,),
                ).fetchone()
                return self._row_to_baseline(row) if row else None
            finally:
                conn.close()

    def list_baselines(self, project_id: str) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM baselines WHERE project_id = ? ORDER BY set_at DESC",
                    (project_id,),
                ).fetchall()
                return [self._row_to_baseline(r) for r in rows]
            finally:
                conn.close()

    # ── Runs & Artifacts ──────────────────────────────────────────────────

    def _row_to_run(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "status": row["status"],
            "verdict": row["verdict"],
            "sandbox_mode": row["sandbox_mode"],
            "sandbox_warning": row["sandbox_warning"],
            "selected_packs": json.loads(row["selected_packs_json"] or "[]"),
            "pack_results": json.loads(row["pack_results_json"] or "{}"),
            "options": json.loads(row["options_json"] or "{}"),
            "triggered_by": row["triggered_by"],
        }

    def create_run(
        self,
        *,
        project_id: str,
        selected_packs: list[str],
        sandbox_mode: str,
        sandbox_warning: str = "",
        options: dict[str, Any] | None = None,
        triggered_by: str = "manual",
    ) -> dict[str, Any]:
        rid = new_id("run")
        now = utc_now_iso()
        initial_pack_results = {
            p: {"pack_id": p, "status": "queued", "duration_ms": 0, "summary": "Queued", "logs": [], "issue_count": 0}
            for p in selected_packs
        }
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO runs(
                        id, project_id, started_at, status, verdict,
                        sandbox_mode, sandbox_warning, selected_packs_json,
                        pack_results_json, options_json, triggered_by
                    ) VALUES (?, ?, ?, 'queued', 'UNVERIFIED', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rid,
                        project_id,
                        now,
                        sandbox_mode,
                        sandbox_warning,
                        json.dumps(selected_packs),
                        json.dumps(initial_pack_results),
                        json.dumps(options or {}),
                        triggered_by,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_run(rid)  # type: ignore[return-value]

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
                return self._row_to_run(row) if row else None
            finally:
                conn.close()

    def list_runs(self, project_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if project_id:
                    rows = conn.execute(
                        "SELECT * FROM runs WHERE project_id = ? ORDER BY started_at DESC LIMIT ?",
                        (project_id, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM runs ORDER BY started_at DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                return [self._row_to_run(r) for r in rows]
            finally:
                conn.close()

    def update_run(self, run_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_run(run_id)
        if not existing:
            return None
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE runs
                    SET finished_at = ?, status = ?, verdict = ?,
                        sandbox_mode = ?, sandbox_warning = ?, pack_results_json = ?
                    WHERE id = ?
                    """,
                    (
                        updates.get("finished_at", existing["finished_at"]),
                        updates.get("status", existing["status"]),
                        updates.get("verdict", existing["verdict"]),
                        updates.get("sandbox_mode", existing["sandbox_mode"]),
                        updates.get("sandbox_warning", existing["sandbox_warning"]),
                        json.dumps(updates.get("pack_results", existing["pack_results"])),
                        run_id,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_run(run_id)

    def add_run_artifact(
        self,
        *,
        run_id: str,
        project_id: str,
        pack: str,
        name: str,
        artifact_type: str,
        content_type: str,
        file_path: str,
        sha256: str,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        aid = new_id("art")
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO run_artifacts(
                        id, run_id, project_id, pack, name, artifact_type,
                        content_type, file_path, sha256, meta_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (aid, run_id, project_id, pack, name, artifact_type, content_type, file_path, sha256, json.dumps(meta or {}), now),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_artifact(aid)  # type: ignore[return-value]

    def get_artifact(self, artifact_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM run_artifacts WHERE id = ?", (artifact_id,)).fetchone()
                if not row:
                    return None
                return {
                    "id": row["id"],
                    "run_id": row["run_id"],
                    "project_id": row["project_id"],
                    "pack": row["pack"],
                    "name": row["name"],
                    "artifact_type": row["artifact_type"],
                    "content_type": row["content_type"],
                    "file_path": row["file_path"],
                    "sha256": row["sha256"],
                    "meta": json.loads(row["meta_json"] or "{}"),
                    "created_at": row["created_at"],
                }
            finally:
                conn.close()

    def list_run_artifacts(self, run_id: str) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM run_artifacts WHERE run_id = ? ORDER BY created_at ASC",
                    (run_id,),
                ).fetchall()
                return [
                    {
                        "id": r["id"],
                        "run_id": r["run_id"],
                        "project_id": r["project_id"],
                        "pack": r["pack"],
                        "name": r["name"],
                        "artifact_type": r["artifact_type"],
                        "content_type": r["content_type"],
                        "file_path": r["file_path"],
                        "sha256": r["sha256"],
                        "meta": json.loads(r["meta_json"] or "{}"),
                        "created_at": r["created_at"],
                    }
                    for r in rows
                ]
            finally:
                conn.close()

    def get_latest_artifact_for_target(self, project_id: str, name: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT * FROM run_artifacts
                    WHERE project_id = ? AND name = ?
                    ORDER BY created_at DESC LIMIT 1
                    """,
                    (project_id, name),
                ).fetchone()
                if not row:
                    return None
                return {
                    "id": row["id"],
                    "run_id": row["run_id"],
                    "project_id": row["project_id"],
                    "pack": row["pack"],
                    "name": row["name"],
                    "artifact_type": row["artifact_type"],
                    "content_type": row["content_type"],
                    "file_path": row["file_path"],
                    "sha256": row["sha256"],
                    "meta": json.loads(row["meta_json"] or "{}"),
                    "created_at": row["created_at"],
                }
            finally:
                conn.close()

    # ── Issues & Deduplication ────────────────────────────────────────────

    def _row_to_issue(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "fingerprint": row["fingerprint"],
            "project_id": row["project_id"],
            "first_run_id": row["first_run_id"],
            "last_run_id": row["last_run_id"],
            "first_seen_at": row["first_seen_at"],
            "last_seen_at": row["last_seen_at"],
            "times_seen": row["times_seen"],
            "pack": row["pack"],
            "category": row["category"],
            "severity": row["severity"],
            "title": row["title"],
            "explanation": row["explanation"],
            "evidence_type": row["evidence_type"],
            "evidence": json.loads(row["evidence_json"] or "{}"),
            "location": row["location"],
            "reproduction": row["reproduction"],
            "suggested_fix": row["suggested_fix"],
            "status": row["status"],
            "ignore_reason": row["ignore_reason"],
            "is_regression": bool(row["is_regression"]),
        }

    def record_issue(self, project_id: str, run_id: str, draft: IssueDraft) -> dict[str, Any]:
        """Insert or deduplicate an issue by (project_id, fingerprint).

        - If existing issue found: increment times_seen, update last_run_id, last_seen_at,
          and latest evidence/explanation.
        - If existing issue was 'resolved': auto-reopen to 'open' and mark is_regression = 1!
        - Always link the issue to this run in run_issues.
        """
        fp = draft.to_fingerprint(project_id)
        now = utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT * FROM issues WHERE project_id = ? AND fingerprint = ?",
                    (project_id, fp),
                ).fetchone()

                was_new = 0
                was_reopened = 0

                if existing:
                    issue_id = existing["id"]
                    new_status = existing["status"]
                    is_regression = existing["is_regression"]
                    if existing["status"] == "resolved":
                        new_status = "open"
                        is_regression = 1
                        was_reopened = 1

                    # Avoid double-counting if same run emits duplicate fingerprint
                    already_in_run = conn.execute(
                        "SELECT 1 FROM run_issues WHERE run_id = ? AND issue_id = ?",
                        (run_id, issue_id),
                    ).fetchone()
                    new_times_seen = existing["times_seen"] if already_in_run else existing["times_seen"] + 1

                    conn.execute(
                        """
                        UPDATE issues
                        SET last_run_id = ?, last_seen_at = ?, times_seen = ?,
                            severity = ?, title = ?, explanation = ?,
                            evidence_type = ?, evidence_json = ?, location = ?,
                            reproduction = ?, suggested_fix = ?, status = ?, is_regression = ?
                        WHERE id = ?
                        """,
                        (
                            run_id,
                            now,
                            new_times_seen,
                            draft.severity,
                            draft.title,
                            draft.explanation,
                            draft.evidence_type,
                            json.dumps(draft.evidence_payload),
                            draft.location,
                            draft.reproduction,
                            draft.suggested_fix,
                            new_status,
                            is_regression,
                            issue_id,
                        ),
                    )
                else:
                    issue_id = new_id("iss")
                    was_new = 1
                    conn.execute(
                        """
                        INSERT INTO issues(
                            id, fingerprint, project_id, first_run_id, last_run_id,
                            first_seen_at, last_seen_at, times_seen, pack, category,
                            severity, title, explanation, evidence_type, evidence_json,
                            location, reproduction, suggested_fix, status, ignore_reason, is_regression
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', '', 0)
                        """,
                        (
                            issue_id,
                            fp,
                            project_id,
                            run_id,
                            run_id,
                            now,
                            now,
                            draft.pack,
                            draft.category,
                            draft.severity,
                            draft.title,
                            draft.explanation,
                            draft.evidence_type,
                            json.dumps(draft.evidence_payload),
                            draft.location,
                            draft.reproduction,
                            draft.suggested_fix,
                        ),
                    )

                conn.execute(
                    """
                    INSERT OR IGNORE INTO run_issues(run_id, issue_id, severity, pack, was_new, was_reopened)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (run_id, issue_id, draft.severity, draft.pack, was_new, was_reopened),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_issue(issue_id)  # type: ignore[return-value]

    def get_issue(self, issue_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM issues WHERE id = ?", (issue_id,)).fetchone()
                return self._row_to_issue(row) if row else None
            finally:
                conn.close()

    def list_issues(
        self,
        *,
        project_id: str | None = None,
        run_id: str | None = None,
        severity: str | None = None,
        pack: str | None = None,
        status: str | None = None,
        regression_only: bool = False,
        search: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                clauses: list[str] = []
                params: list[Any] = []
                base = "SELECT i.* FROM issues i"
                if run_id:
                    base += " INNER JOIN run_issues ri ON ri.issue_id = i.id"
                    clauses.append("ri.run_id = ?")
                    params.append(run_id)
                if project_id:
                    clauses.append("i.project_id = ?")
                    params.append(project_id)
                if severity:
                    clauses.append("i.severity = ?")
                    params.append(severity)
                if pack:
                    clauses.append("i.pack = ?")
                    params.append(pack)
                if status:
                    clauses.append("i.status = ?")
                    params.append(status)
                if regression_only:
                    clauses.append("i.is_regression = 1")
                if search:
                    clauses.append("(LOWER(i.title) LIKE ? OR LOWER(i.location) LIKE ? OR LOWER(i.explanation) LIKE ?)")
                    q = f"%{search.lower()}%"
                    params.extend([q, q, q])

                where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
                rows = conn.execute(base + where, params).fetchall()
                items = [self._row_to_issue(r) for r in rows]
                items.sort(key=lambda x: (SEVERITY_ORDER.get(x["severity"], 99), x["last_seen_at"]), reverse=False)
                return items
            finally:
                conn.close()

    def update_issue_status(
        self,
        issue_id: str,
        *,
        status: str,
        ignore_reason: str = "",
    ) -> dict[str, Any] | None:
        if status not in VALID_ISSUE_STATUSES:
            raise ValueError(f"Invalid status: {status}")
        existing = self.get_issue(issue_id)
        if not existing:
            return None
        is_regression = 0 if status in ("resolved", "ignored") else existing["is_regression"]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE issues SET status = ?, ignore_reason = ?, is_regression = ? WHERE id = ?",
                    (status, ignore_reason if status == "ignored" else "", is_regression, issue_id),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_issue(issue_id)

    def get_run_issue_ids(self, run_id: str) -> set[str]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT issue_id FROM run_issues WHERE run_id = ?", (run_id,)).fetchall()
                return {r["issue_id"] for r in rows}
            finally:
                conn.close()

    # ── Dashboard Aggregates ──────────────────────────────────────────────

    def get_project_dashboard_summary(self, project_id: str) -> dict[str, Any]:
        runs = self.list_runs(project_id=project_id, limit=12)
        issues = self.list_issues(project_id=project_id)
        open_counts = {"critical": 0, "high": 0, "medium": 0, "low": 0, "info": 0}
        regressions = 0
        for iss in issues:
            if iss["status"] in ("open", "acknowledged"):
                open_counts[iss["severity"]] = open_counts.get(iss["severity"], 0) + 1
                if iss["is_regression"]:
                    regressions += 1

        trend = []
        for r in reversed(runs):
            issue_count = len(self.get_run_issue_ids(r["id"]))
            trend.append(
                {
                    "run_id": r["id"],
                    "started_at": r["started_at"],
                    "verdict": r["verdict"],
                    "issue_count": issue_count,
                }
            )

        last_run = runs[0] if runs else None
        return {
            "last_run": last_run,
            "open_counts": open_counts,
            "open_total": sum(open_counts.values()),
            "regressions": regressions,
            "total_runs": len(runs),
            "trend": trend,
        }
