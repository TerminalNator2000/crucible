"""Sandboxed command execution: Docker container runner with restricted subprocess fallback.

Non-negotiable safety guarantees:
- Target project source directory is NEVER mutated. Commands always execute against
  either a read-only Docker mount (with writable scratch copy inside container) or
  an isolated temporary scratch copy on disk.
- Hard timeout per command (default 600s, configurable).
- Docker mode enforces --network=none, --cpus, and --memory limits by default.
- Restricted subprocess mode strips sensitive environment variables and disables
  proxy/network environment helpers, and surfaces a clear warning in the UI.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

IGNORED_COPY_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "node_modules",
    ".venv",
    "venv",
    ".crucible_scratch",
}

SENSITIVE_ENV_PREFIXES = (
    "AWS_",
    "AZURE_",
    "GCP_",
    "GOOGLE_",
    "OPENAI_",
    "ANTHROPIC_",
    "GEMINI_",
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "NPM_TOKEN",
    "PYPI_",
    "STRIPE_",
    "DATABASE_URL",
    "SECRET",
    "API_KEY",
)


@dataclass
class CommandResult:
    command: str
    returncode: int
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool
    sandbox_mode: str


def check_docker_available() -> tuple[bool, str]:
    """Detect whether the docker CLI and daemon are available."""
    docker_bin = shutil.which("docker")
    if not docker_bin:
        return False, "Docker CLI not found on PATH; running in restricted local subprocess mode."
    try:
        proc = subprocess.run(
            [docker_bin, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0:
            return True, f"Docker daemon reachable (v{proc.stdout.strip()})"
        return False, "Docker CLI found, but Docker daemon is not running; using restricted local subprocess mode."
    except Exception as exc:
        return False, f"Docker check failed ({exc}); using restricted local subprocess mode."


def _ignore_copy(_src: str, names: list[str]) -> set[str]:
    return {n for n in names if n in IGNORED_COPY_DIRS}


def make_scratch_copy(source_dir: Path, prefix: str = "crucible_scratch_") -> Path:
    """Create a clean temporary copy of source_dir so target source is never modified."""
    tmp_parent = Path(tempfile.mkdtemp(prefix=prefix))
    dest = tmp_parent / "project"
    shutil.copytree(source_dir, dest, ignore=_ignore_copy, dirs_exist_ok=False)
    return dest


def cleanup_scratch(scratch_project_dir: Path) -> None:
    """Safely remove the temporary scratch parent directory."""
    try:
        parent = scratch_project_dir.parent
        if parent.name.startswith("crucible_") and parent.exists():
            shutil.rmtree(parent, ignore_errors=True)
    except Exception:
        pass


def build_restricted_env(extra_env: dict[str, str] | None = None, allow_network: bool = False) -> dict[str, str]:
    """Create a sanitized subprocess environment that strips host credentials."""
    env: dict[str, str] = {}
    keep_keys = {
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "COMSPEC",
        "WINDIR",
        "TEMP",
        "TMP",
        "HOME",
        "USERPROFILE",
        "LANG",
        "LC_ALL",
        "PYTHONIOENCODING",
        "NODE_ENV",
    }
    for key, val in os.environ.items():
        upper = key.upper()
        if any(upper.startswith(p) for p in SENSITIVE_ENV_PREFIXES):
            continue
        if upper in keep_keys:
            env[key] = val

    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["CRUCIBLE_SANDBOX"] = "restricted_subprocess"
    if not allow_network:
        # Best-effort network egress deterrence in subprocess fallback
        env["HTTP_PROXY"] = "http://127.0.0.1:9"
        env["HTTPS_PROXY"] = "http://127.0.0.1:9"
        env["NO_PROXY"] = "127.0.0.1,localhost"
    if extra_env:
        env.update(extra_env)
    return env


class SandboxRunner:
    """Executes target commands safely in Docker (if available) or restricted subprocess."""

    def __init__(self, settings: dict[str, Any]):
        self.settings = settings
        self.docker_available, self.docker_message = check_docker_available()
        self.mode = "docker" if self.docker_available else "subprocess"
        self.warning = "" if self.docker_available else self.docker_message

    def run_command(
        self,
        command: str,
        *,
        cwd: Path,
        stack: str = "python",
        timeout_sec: int | None = None,
        allow_network: bool = False,
        extra_env: dict[str, str] | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> CommandResult:
        timeout = int(timeout_sec or self.settings.get("default_timeout_sec", 600))
        t0 = time.monotonic()

        if self.docker_available:
            return self._run_in_docker(
                command=command,
                cwd=cwd,
                stack=stack,
                timeout=timeout,
                allow_network=allow_network,
                extra_env=extra_env,
                on_log=on_log,
                t0=t0,
            )

        return self._run_in_subprocess(
            command=command,
            cwd=cwd,
            timeout=timeout,
            allow_network=allow_network,
            extra_env=extra_env,
            on_log=on_log,
            t0=t0,
        )

    def _run_in_docker(
        self,
        *,
        command: str,
        cwd: Path,
        stack: str,
        timeout: int,
        allow_network: bool,
        extra_env: dict[str, str] | None,
        on_log: Callable[[str], None] | None,
        t0: float,
    ) -> CommandResult:
        image = "node:20-alpine" if stack == "node" else "python:3.12-slim"
        cpus = str(self.settings.get("docker_cpu_limit", "1.5"))
        mem = str(self.settings.get("docker_memory_limit", "1g"))
        docker_cmd = [
            "docker",
            "run",
            "--rm",
            f"--cpus={cpus}",
            f"--memory={mem}",
            "--pids-limit=256",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,size=256m",
            "-v",
            f"{str(cwd.resolve())}:/workspace:ro",
            "-w",
            "/tmp/work",
        ]
        if not allow_network:
            docker_cmd.append("--network=none")
        for k, v in (extra_env or {}).items():
            docker_cmd.extend(["-e", f"{k}={v}"])
        wrapped = f"cp -r /workspace /tmp/work && cd /tmp/work && {command}"
        docker_cmd.extend([image, "sh", "-c", wrapped])

        if on_log:
            on_log(f"[docker:{image}] $ {command}")

        try:
            proc = subprocess.run(
                docker_cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                encoding="utf-8",
                errors="replace",
            )
            dur = int((time.monotonic() - t0) * 1000)
            return CommandResult(
                command=command,
                returncode=proc.returncode,
                stdout=proc.stdout,
                stderr=proc.stderr,
                duration_ms=dur,
                timed_out=False,
                sandbox_mode="docker",
            )
        except subprocess.TimeoutExpired as exc:
            dur = int((time.monotonic() - t0) * 1000)
            return CommandResult(
                command=command,
                returncode=124,
                stdout=(exc.stdout or "") if isinstance(exc.stdout, str) else "",
                stderr=f"Command timed out after {timeout}s",
                duration_ms=dur,
                timed_out=True,
                sandbox_mode="docker",
            )

    def _run_in_subprocess(
        self,
        *,
        command: str,
        cwd: Path,
        timeout: int,
        allow_network: bool,
        extra_env: dict[str, str] | None,
        on_log: Callable[[str], None] | None,
        t0: float,
    ) -> CommandResult:
        env = build_restricted_env(extra_env=extra_env, allow_network=allow_network)
        if on_log:
            on_log(f"[subprocess] $ {command}")

        try:
            proc = subprocess.run(
                command,
                shell=True,
                cwd=str(cwd),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
                encoding="utf-8",
                errors="replace",
            )
            dur = int((time.monotonic() - t0) * 1000)
            return CommandResult(
                command=command,
                returncode=proc.returncode,
                stdout=proc.stdout,
                stderr=proc.stderr,
                duration_ms=dur,
                timed_out=False,
                sandbox_mode="subprocess",
            )
        except subprocess.TimeoutExpired as exc:
            dur = int((time.monotonic() - t0) * 1000)
            out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            err = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            return CommandResult(
                command=command,
                returncode=124,
                stdout=out,
                stderr=(err + f"\nCommand timed out after {timeout}s").strip(),
                duration_ms=dur,
                timed_out=True,
                sandbox_mode="subprocess",
            )
