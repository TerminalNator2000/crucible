"""Python stack plugin: detection, auto-commands, unittest/pytest failure parsing."""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path
from typing import Any

from . import ParsedTestFailure, StackPlugin

UNITTEST_HEADER_RE = re.compile(r"^(?:FAIL|ERROR):\s+(\S+)\s+\(([^)]+)\)", re.MULTILINE)
PYTEST_FAIL_RE = re.compile(r"^FAILED\s+([^\s:]+)::(\S+)(?:\s*-\s*(.*))?$", re.MULTILINE)
TRACEBACK_FILE_RE = re.compile(r'File "([^"]+)", line (\d+)')


class PythonStackPlugin(StackPlugin):
    name = "python"
    display_name = "Python"
    test_file_patterns = (
        "test_*.py",
        "*_test.py",
        "tests/**/*.py",
        "test/**/*.py",
        "conftest.py",
        "fixtures/**/*",
        "snapshots/**/*",
    )
    config_file_names = (
        "pyproject.toml",
        "pytest.ini",
        "setup.cfg",
        "tox.ini",
        "ruff.toml",
        ".ruff.toml",
        "mypy.ini",
        ".coveragerc",
    )
    source_extensions = (".py",)

    def detect(self, source_dir: Path) -> bool:
        markers = ("pyproject.toml", "requirements.txt", "setup.py", "Pipfile")
        if any((source_dir / m).exists() for m in markers):
            return True
        return any(source_dir.rglob("*.py"))

    def default_commands(self, source_dir: Path) -> dict[str, str]:
        py = f'"{sys.executable}"' if " " in sys.executable else sys.executable
        install_cmd = ""
        req = source_dir / "requirements.txt"
        if req.exists():
            # Only set install command if requirements.txt has non-comment packages
            lines = [
                ln.strip()
                for ln in req.read_text(encoding="utf-8", errors="replace").splitlines()
                if ln.strip() and not ln.strip().startswith("#")
            ]
            if lines:
                install_cmd = f"{py} -m pip install -r requirements.txt"

        has_pytest = shutil.which("pytest") is not None
        if has_pytest and ((source_dir / "pytest.ini").exists() or (source_dir / "conftest.py").exists()):
            test_cmd = f"{py} -m pytest -v"
        elif (source_dir / "tests").is_dir():
            test_cmd = f"{py} -m unittest discover -s tests -v"
        else:
            test_cmd = f"{py} -m unittest discover -v"

        lint_cmd = "ruff check ." if shutil.which("ruff") else ""
        typecheck_cmd = "mypy ." if shutil.which("mypy") else ""
        build_cmd = f"{py} -m compileall -q ."

        return {
            "install": install_cmd,
            "build": build_cmd,
            "test": test_cmd,
            "lint": lint_cmd,
            "typecheck": typecheck_cmd,
        }

    def parse_test_failures(self, stdout: str, stderr: str) -> list[ParsedTestFailure]:
        combined = f"{stdout}\n{stderr}"
        failures: list[ParsedTestFailure] = []

        # Parse unittest FAIL:/ERROR: blocks
        sections = re.split(r"(?m)^={70}\n", combined)
        for sec in sections:
            m = UNITTEST_HEADER_RE.search(sec)
            if not m:
                continue
            test_method = m.group(1)
            test_qual = m.group(2)
            full_name = test_qual if test_qual.endswith(f".{test_method}") else f"{test_qual}.{test_method}"
            file_matches = TRACEBACK_FILE_RE.findall(sec)
            file_path = file_matches[-1][0] if file_matches else test_qual.replace(".", "/") + ".py"
            line_num = int(file_matches[-1][1]) if file_matches else None
            # Trim long block cleanly
            body = sec.split("----------------------------------------------------------------------", 1)[-1].strip()
            excerpt = "\n".join(body.splitlines()[:18])
            failures.append(
                ParsedTestFailure(
                    test_name=full_name,
                    file_path=file_path,
                    line=line_num,
                    error_excerpt=excerpt or sec[:600],
                )
            )

        # Parse pytest summary lines if unittest found nothing
        if not failures:
            for m in PYTEST_FAIL_RE.finditer(combined):
                file_path, test_name, msg = m.group(1), m.group(2), (m.group(3) or "").strip()
                failures.append(
                    ParsedTestFailure(
                        test_name=test_name,
                        file_path=file_path,
                        line=None,
                        error_excerpt=msg or f"Test {test_name} failed in {file_path}",
                    )
                )

        return failures

    def parse_test_summary(self, stdout: str, stderr: str) -> dict[str, Any]:
        combined = f"{stdout}\n{stderr}"
        ran = 0
        failed = 0
        skipped = 0
        m = re.search(r"Ran\s+(\d+)\s+tests?", combined)
        if m:
            ran = int(m.group(1))
        fm = re.search(r"failures=(\d+)", combined)
        em = re.search(r"errors=(\d+)", combined)
        sm = re.search(r"skipped=(\d+)", combined)
        if fm:
            failed += int(fm.group(1))
        if em:
            failed += int(em.group(1))
        if sm:
            skipped += int(sm.group(1))

        # Pytest fallback
        if ran == 0:
            pm_pass = re.search(r"(\d+)\s+passed", combined)
            pm_fail = re.search(r"(\d+)\s+failed", combined)
            pm_skip = re.search(r"(\d+)\s+skipped", combined)
            p_cnt = int(pm_pass.group(1)) if pm_pass else 0
            f_cnt = int(pm_fail.group(1)) if pm_fail else 0
            s_cnt = int(pm_skip.group(1)) if pm_skip else 0
            ran = p_cnt + f_cnt + s_cnt
            failed = f_cnt
            skipped = s_cnt

        return {"ran": ran, "failed": failed, "skipped": skipped}
