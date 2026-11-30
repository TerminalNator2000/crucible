"""Managed workspace ingestion: GitHub repo URL, ZIP upload, and safe directory extraction."""
from __future__ import annotations

import hashlib
import io
import re
import shutil
import subprocess
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

GITHUB_URL_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?(?:/tree/([A-Za-z0-9_./-]+))?/?$"
)


def ensure_workspace_dirs(workspace_root: str | Path, project_id: str) -> dict[str, Path]:
    root = Path(workspace_root).resolve() / project_id
    source = root / "source"
    artifacts = root / "artifacts"
    baselines = root / "baselines"
    for p in (root, source, artifacts, baselines):
        p.mkdir(parents=True, exist_ok=True)
    return {
        "root": root,
        "source": source,
        "artifacts": artifacts,
        "baselines": baselines,
    }


def _safe_extract_zip(zf: zipfile.ZipFile, dest_dir: Path) -> None:
    """Extract zip safely, blocking zip-slip path traversal and flattening single top folder."""
    dest_resolved = dest_dir.resolve()
    members = [m for m in zf.infolist() if not m.filename.startswith("__MACOSX/")]
    if not members:
        raise ValueError("ZIP archive is empty.")

    # Detect if every entry shares a single top-level directory
    top_levels = {Path(m.filename).parts[0] for m in members if Path(m.filename).parts}
    strip_prefix = None
    if len(top_levels) == 1:
        only_top = next(iter(top_levels))
        # Only strip if it is a directory wrapper
        if any(len(Path(m.filename).parts) > 1 for m in members):
            strip_prefix = only_top

    for member in members:
        parts = Path(member.filename).parts
        if not parts:
            continue
        if strip_prefix and parts[0] == strip_prefix:
            parts = parts[1:]
        if not parts:
            continue
        target = (dest_resolved / Path(*parts)).resolve()
        if not str(target).startswith(str(dest_resolved)):
            raise ValueError(f"Unsafe path detected in ZIP archive: {member.filename}")
        if member.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member, "r") as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)


def ingest_zip_bytes(zip_bytes: bytes, dest_source_dir: Path) -> Path:
    """Extract uploaded ZIP bytes into a clean managed workspace source folder."""
    if dest_source_dir.exists():
        shutil.rmtree(dest_source_dir, ignore_errors=True)
    dest_source_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        _safe_extract_zip(zf, dest_source_dir)
    return dest_source_dir


def ingest_github_url(repo_url: str, dest_source_dir: Path) -> Path:
    """Clone a GitHub repository via git (if installed) or fall back to HTTPS ZIP archive download."""
    url = repo_url.strip()
    match = GITHUB_URL_RE.match(url)
    if not match:
        raise ValueError(
            "Invalid GitHub URL. Expected format: https://github.com/<owner>/<repo> (optionally /tree/<branch>)."
        )
    owner, repo, branch = match.group(1), match.group(2), match.group(3)

    if dest_source_dir.exists():
        shutil.rmtree(dest_source_dir, ignore_errors=True)
    dest_source_dir.mkdir(parents=True, exist_ok=True)

    git_bin = shutil.which("git")
    if git_bin:
        clone_url = f"https://github.com/{owner}/{repo}.git"
        cmd = [git_bin, "clone", "--depth", "1"]
        if branch:
            cmd.extend(["--branch", branch])
        cmd.extend([clone_url, str(dest_source_dir)])
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if proc.returncode == 0:
            return dest_source_dir

    # Fallback: GitHub archive ZIP download (works even when git is not installed)
    candidates = (
        [f"https://github.com/{owner}/{repo}/archive/refs/heads/{branch}.zip"]
        if branch
        else [
            f"https://github.com/{owner}/{repo}/archive/HEAD.zip",
            f"https://github.com/{owner}/{repo}/archive/refs/heads/main.zip",
            f"https://github.com/{owner}/{repo}/archive/refs/heads/master.zip",
        ]
    )
    last_err: Exception | None = None
    for archive_url in candidates:
        try:
            req = urllib.request.Request(archive_url, headers={"User-Agent": "Crucible-QA/1.0"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = resp.read()
            return ingest_zip_bytes(data, dest_source_dir)
        except Exception as exc:
            last_err = exc
            continue
    raise RuntimeError(f"Failed to fetch GitHub repository '{url}': {last_err}")


def copy_local_directory_to_workspace(src_dir: Path, dest_source_dir: Path) -> Path:
    """Copy a local directory into the managed workspace (used for demo-target import)."""
    if dest_source_dir.exists():
        shutil.rmtree(dest_source_dir, ignore_errors=True)
    shutil.copytree(
        src_dir,
        dest_source_dir,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git", ".pytest_cache", "node_modules"),
    )
    return dest_source_dir


def write_artifact_file(artifacts_dir: Path, run_id: str, filename: str, content: bytes | str) -> tuple[Path, str]:
    """Persist an artifact file under workspace/<project>/artifacts/<run_id>/ and return (path, sha256)."""
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", filename).strip("_") or "artifact.txt"
    run_dir = artifacts_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / safe_name
    raw = content.encode("utf-8") if isinstance(content, str) else content
    path.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    return path, digest
