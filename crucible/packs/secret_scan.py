"""Pack 3: Secret & Leak Scan.

CRITICAL SECURITY INVARIANT:
Reports show ONLY file/artifact, line number, and pattern TYPE.
Raw secret values MUST NEVER appear in any issue title, explanation, evidence,
log line, database column, or exported report.
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from ..models import IssueDraft, PackResult
from ..sandbox import IGNORED_COPY_DIRS
from . import CheckPack, PackContext

BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".zip", ".gz", ".tar",
    ".woff", ".woff2", ".ttf", ".eot", ".mp3", ".mp4", ".exe", ".dll", ".so",
    ".pyc", ".sqlite", ".db",
}

SECRET_PATTERNS: list[dict[str, Any]] = [
    {
        "type": "AWS_ACCESS_KEY_ID",
        "severity": "critical",
        "regex": re.compile(r"\b((?:AKIA|ASIA)[0-9A-Z]{16})\b"),
        "description": "AWS Access Key ID detected.",
    },
    {
        "type": "GITHUB_PERSONAL_ACCESS_TOKEN",
        "severity": "critical",
        "regex": re.compile(r"\b(gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
        "description": "GitHub personal access token detected.",
    },
    {
        "type": "PRIVATE_KEY_BLOCK",
        "severity": "critical",
        "regex": re.compile(r"(-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----)"),
        "description": "PEM-encoded private key header detected.",
    },
    {
        "type": "API_SECRET_KEY_PREFIX",
        "severity": "critical",
        "regex": re.compile(r"\b((?:sk|pk)_(?:live|test|prod|crucible)[A-Za-z0-9_-]{12,}|sk-[A-Za-z0-9_-]{16,})\b"),
        "description": "Prefixed API secret key (e.g., sk-/sk_live_) detected.",
    },
    {
        "type": "DATABASE_URL_WITH_CREDENTIALS",
        "severity": "critical",
        "regex": re.compile(r"\b((?:postgres|postgresql|mysql|mongodb(?:\+srv)?|redis)://[^/\s:@]+:[^/\s@]+@[^\s'\"]+)\b", re.IGNORECASE),
        "description": "Database connection URI containing embedded username and password.",
    },
    {
        "type": "HARDCODED_SECRET_ASSIGNMENT",
        "severity": "high",
        "regex": re.compile(
            r"""(?i)\b(?:api[_-]?key|api[_-]?secret|auth[_-]?token|access[_-]?token|secret[_-]?key|client[_-]?secret|password|passwd|db[_-]?pass)\b\s*[:=]\s*['"]([^'"\s]{12,})['"]"""
        ),
        "description": "Hardcoded credential or API key assigned to a sensitive variable name.",
    },
    {
        "type": "BEARER_TOKEN_LITERAL",
        "severity": "high",
        "regex": re.compile(r"\b(Bearer\s+[A-Za-z0-9\-._~+/]{20,}=*)\b"),
        "description": "Hardcoded HTTP Bearer authentication token.",
    },
    {
        "type": "PII_US_SSN",
        "severity": "high",
        "regex": re.compile(r"\b(\d{3}-\d{2}-\d{4})\b"),
        "description": "Potential US Social Security Number (PII) pattern detected.",
    },
    {
        "type": "PII_CREDIT_CARD",
        "severity": "high",
        "regex": re.compile(r"\b((?:4\d{3}|5[1-5]\d{2}|3[47]\d{2}|6011)[-\s]?\d{4}[-\s]?\d{4}[-\s]?\d{3,4})\b"),
        "description": "Potential payment card number (PII) detected.",
    },
]


def _luhn_valid(digits: str) -> bool:
    nums = [int(ch) for ch in digits if ch.isdigit()]
    if len(nums) < 13 or len(nums) > 19:
        return False
    total = 0
    for idx, n in enumerate(reversed(nums)):
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def scan_text_for_secrets(text: str, source_label: str) -> list[dict[str, Any]]:
    """Scan text and return findings containing ONLY source_label, line, and pattern_type.

    Raw matched secret values are NEVER returned.
    """
    findings: list[dict[str, Any]] = []
    seen_line_types: set[tuple[int, str]] = set()
    for line_no, line in enumerate(text.splitlines(), start=1):
        for pat in SECRET_PATTERNS:
            for match in pat["regex"].finditer(line):
                ptype = pat["type"]
                if ptype == "PII_CREDIT_CARD":
                    if not _luhn_valid(match.group(1)):
                        continue
                key = (line_no, ptype)
                if key in seen_line_types:
                    continue
                seen_line_types.add(key)
                findings.append(
                    {
                        "source": source_label,
                        "line": line_no,
                        "pattern_type": ptype,
                        "severity": pat["severity"],
                        "description": pat["description"],
                        "redacted_preview": f"[REDACTED:{ptype}]",
                    }
                )
    return findings


class SecretScanPack(CheckPack):
    pack_id = "secret_scan"
    name = "Secret & Leak Scan"

    def run(self, ctx: PackContext) -> PackResult:
        t0 = time.monotonic()
        logs: list[str] = []
        issues: list[IssueDraft] = []
        files_scanned = 0
        artifacts_scanned = 0

        def emit(msg: str) -> None:
            logs.append(msg)
            ctx.log(self.pack_id, msg)

        findings: list[dict[str, Any]] = []

        # 1. Scan source files
        if ctx.source_dir and ctx.source_dir.exists():
            for path in sorted(ctx.source_dir.rglob("*")):
                if not path.is_file():
                    continue
                if any(part in IGNORED_COPY_DIRS or part == "baseline_tests" for part in path.parts):
                    continue
                if path.suffix.lower() in BINARY_EXTENSIONS:
                    continue
                try:
                    if path.stat().st_size > 2 * 1024 * 1024:
                        continue
                    text = path.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                files_scanned += 1
                rel = path.relative_to(ctx.source_dir).as_posix()
                findings.extend(scan_text_for_secrets(text, rel))

        # 2. Scan captured output artifacts from this run
        for target_key, cap in ctx.captured_outputs.items():
            text = cap.get("text") or ""
            if text:
                artifacts_scanned += 1
                findings.extend(scan_text_for_secrets(text, f"output:{target_key}"))

        emit(
            f"Scanned {files_scanned} source file(s) and {artifacts_scanned} captured output artifact(s). "
            f"Detected {len(findings)} potential secret/PII leak(s). Raw values are strictly redacted."
        )

        if files_scanned == 0 and artifacts_scanned == 0:
            return PackResult(
                pack_id=self.pack_id,
                status="unverified",
                duration_ms=int((time.monotonic() - t0) * 1000),
                summary="No source files or captured outputs available to scan.",
                logs=logs,
            )

        for f in findings:
            loc = f"{f['source']}:{f['line']}"
            ptype = f["pattern_type"]
            emit(f"  [REDACTED] {ptype} at {loc}")
            issues.append(
                IssueDraft(
                    pack=self.pack_id,
                    category="secret_leak",
                    severity=f["severity"],
                    title=f"Secret/PII leak detected: {ptype}",
                    explanation=(
                        f"{f['description']} Found at {loc}. "
                        "Crucible never stores or displays the raw secret value to avoid secondary exposure."
                    ),
                    evidence_type="secret_redacted",
                    evidence_payload={
                        "file": f["source"],
                        "line": f["line"],
                        "pattern_type": ptype,
                        "redacted_marker": f["redacted_preview"],
                    },
                    location=loc,
                    reproduction=f"Inspect line {f['line']} of {f['source']} for {ptype}.",
                    suggested_fix=(
                        "Remove the hardcoded credential or PII from source/output immediately, "
                        "rotate the exposed credential, and load secrets from environment variables or a secret manager."
                    ),
                    fingerprint_key=f"secret:{ptype}:{loc}",
                )
            )

        status = "fail" if issues else "pass"
        summary = (
            f"{len(issues)} secret/PII leak(s) detected (values redacted)."
            if issues
            else f"Clean: 0 secrets/PII found across {files_scanned} file(s) and {artifacts_scanned} output(s)."
        )
        return PackResult(
            pack_id=self.pack_id,
            status=status,
            duration_ms=int((time.monotonic() - t0) * 1000),
            summary=summary,
            issues=issues,
            logs=logs,
            metrics={"files_scanned": files_scanned, "artifacts_scanned": artifacts_scanned, "findings": len(issues)},
        )
