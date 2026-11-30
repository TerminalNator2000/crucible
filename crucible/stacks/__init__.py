"""Pluggable stack detection and command/parser registry.

Adding support for a new stack (e.g., Go, Rust, Ruby) is a plugin registration
exercise: subclass StackPlugin and register an instance in STACK_REGISTRY.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ParsedTestFailure:
    test_name: str
    file_path: str
    line: int | None
    error_excerpt: str


class StackPlugin:
    name: str = "unknown"
    display_name: str = "Unknown"
    test_file_patterns: tuple[str, ...] = ()
    config_file_names: tuple[str, ...] = ()
    source_extensions: tuple[str, ...] = ()

    def detect(self, source_dir: Path) -> bool:
        raise NotImplementedError

    def default_commands(self, source_dir: Path) -> dict[str, str]:
        return {"install": "", "build": "", "test": "", "lint": "", "typecheck": ""}

    def parse_test_failures(self, stdout: str, stderr: str) -> list[ParsedTestFailure]:
        return []

    def parse_test_summary(self, stdout: str, stderr: str) -> dict[str, Any]:
        return {"ran": 0, "failed": 0, "skipped": 0}


from .node_stack import NodeStackPlugin  # noqa: E402
from .python_stack import PythonStackPlugin  # noqa: E402

STACK_REGISTRY: list[StackPlugin] = [
    NodeStackPlugin(),
    PythonStackPlugin(),
]


def get_stack_plugin(stack_name: str) -> StackPlugin | None:
    for plugin in STACK_REGISTRY:
        if plugin.name == stack_name:
            return plugin
    return None


def detect_stack(source_dir: Path | None) -> tuple[str, dict[str, str]]:
    """Detect the stack for a project directory and return (stack_name, default_commands)."""
    if not source_dir or not source_dir.exists():
        return "unknown", {"install": "", "build": "", "test": "", "lint": "", "typecheck": ""}
    for plugin in STACK_REGISTRY:
        if plugin.detect(source_dir):
            return plugin.name, plugin.default_commands(source_dir)
    return "unknown", {"install": "", "build": "", "test": "", "lint": "", "typecheck": ""}
