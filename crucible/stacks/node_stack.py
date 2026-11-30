"""Node.js / TypeScript stack plugin: detection, auto-commands, test output parsing."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import ParsedTestFailure, StackPlugin

JEST_FAIL_RE = re.compile(r"^\s*[●✕×]\s+(.+)$", re.MULTILINE)
NODE_TEST_FAIL_RE = re.compile(r"^\s*not ok\s+\d+\s+-\s+(.+)$", re.MULTILINE)


class NodeStackPlugin(StackPlugin):
    name = "node"
    display_name = "Node.js / TypeScript"
    test_file_patterns = (
        "*.test.js",
        "*.spec.js",
        "*.test.ts",
        "*.spec.ts",
        "*.test.jsx",
        "*.test.tsx",
        "__tests__/**/*",
        "tests/**/*",
        "__snapshots__/**/*",
        "fixtures/**/*",
    )
    config_file_names = (
        "package.json",
        "tsconfig.json",
        "jest.config.js",
        "jest.config.ts",
        "jest.config.mjs",
        "vitest.config.ts",
        "vitest.config.js",
        ".eslintrc",
        ".eslintrc.json",
        ".eslintrc.js",
        "eslint.config.js",
        "eslint.config.mjs",
    )
    source_extensions = (".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs")

    def detect(self, source_dir: Path) -> bool:
        return (source_dir / "package.json").exists()

    def default_commands(self, source_dir: Path) -> dict[str, str]:
        pkg_path = source_dir / "package.json"
        scripts: dict[str, str] = {}
        deps: dict[str, str] = {}
        if pkg_path.exists():
            try:
                data = json.loads(pkg_path.read_text(encoding="utf-8", errors="replace"))
                scripts = data.get("scripts") or {}
                deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})}
            except json.JSONDecodeError:
                pass

        install_cmd = "npm ci" if (source_dir / "package-lock.json").exists() else "npm install"
        build_cmd = "npm run build" if "build" in scripts else ""
        test_cmd = "npm test" if "test" in scripts else "node --test"
        lint_cmd = (
            "npm run lint"
            if "lint" in scripts
            else ("npx eslint ." if "eslint" in deps else "")
        )
        typecheck_cmd = (
            "npm run typecheck"
            if "typecheck" in scripts
            else ("npx tsc --noEmit" if (source_dir / "tsconfig.json").exists() or "typescript" in deps else "")
        )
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
        for m in JEST_FAIL_RE.finditer(combined):
            name = m.group(1).strip()
            start = m.start()
            snippet = combined[start : start + 600].strip()
            failures.append(
                ParsedTestFailure(test_name=name, file_path="tests", line=None, error_excerpt=snippet)
            )
        if not failures:
            for m in NODE_TEST_FAIL_RE.finditer(combined):
                name = m.group(1).strip()
                failures.append(
                    ParsedTestFailure(test_name=name, file_path="tests", line=None, error_excerpt=m.group(0))
                )
        return failures

    def parse_test_summary(self, stdout: str, stderr: str) -> dict[str, Any]:
        combined = f"{stdout}\n{stderr}"
        failed = len(self.parse_test_failures(stdout, stderr))
        m_total = re.search(r"Tests:\s+.*?(\d+)\s+total", combined)
        ran = int(m_total.group(1)) if m_total else failed
        return {"ran": ran, "failed": failed, "skipped": 0}
