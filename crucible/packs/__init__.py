"""Pluggable check pack base classes and execution context.

To add a new check pack:
1. Create a module in `crucible/packs/` defining a subclass of `CheckPack`.
2. Register the instance in `PACK_REGISTRY` in `crucible/packs/registry.py` and add its
   metadata to `crucible/config.py`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..db import Database
from ..models import PackResult
from ..sandbox import SandboxRunner
from ..workspace import write_artifact_file


@dataclass
class PackContext:
    project: dict[str, Any]
    run_id: str
    db: Database
    sandbox: SandboxRunner
    source_dir: Path | None
    artifacts_dir: Path
    settings: dict[str, Any]
    options: dict[str, Any] = field(default_factory=dict)
    captured_outputs: dict[str, dict[str, Any]] = field(default_factory=dict)
    api_base_url_runtime: str = ""
    on_log: Callable[[str, str], None] | None = None

    def log(self, pack_id: str, message: str) -> None:
        if self.on_log:
            self.on_log(pack_id, message)

    def save_artifact(
        self,
        *,
        pack: str,
        name: str,
        artifact_type: str,
        content: str | bytes,
        content_type: str = "application/json",
        filename: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        fname = filename or f"{pack}_{name}.txt"
        file_path, digest = write_artifact_file(self.artifacts_dir, self.run_id, fname, content)
        return self.db.add_run_artifact(
            run_id=self.run_id,
            project_id=self.project["id"],
            pack=pack,
            name=name,
            artifact_type=artifact_type,
            content_type=content_type,
            file_path=str(file_path),
            sha256=digest,
            meta=meta or {},
        )


class CheckPack:
    pack_id: str = ""
    name: str = ""

    def run(self, ctx: PackContext) -> PackResult:
        raise NotImplementedError
