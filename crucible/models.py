"""Domain helpers: severity ranking, verdict computation, and fingerprinting."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

SEVERITY_ORDER = {
    "critical": 0,
    "high": 1,
    "medium": 2,
    "low": 3,
    "info": 4,
}

VALID_SEVERITIES = tuple(SEVERITY_ORDER.keys())
VALID_ISSUE_STATUSES = ("open", "acknowledged", "resolved", "ignored")
VALID_PACK_STATUSES = ("queued", "running", "pass", "fail", "warn", "unverified", "error", "skipped")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize_location(location: str) -> str:
    """Normalize a location string for stable cross-run fingerprinting."""
    loc = (location or "").strip().replace("\\", "/")
    loc = re.sub(r"\s+", " ", loc)
    return loc.lower()


def compute_fingerprint(
    project_id: str,
    pack: str,
    category: str,
    location: str,
    key: str = "",
) -> str:
    """Deterministic fingerprint for deduplicating issues across runs."""
    raw = "|".join(
        [
            project_id.strip(),
            pack.strip().lower(),
            category.strip().lower(),
            normalize_location(location),
            key.strip().lower(),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


@dataclass
class IssueDraft:
    pack: str
    category: str
    severity: str
    title: str
    explanation: str
    evidence_type: str  # "log", "diff", "field_diff", "secret_redacted", "mutant", "json", "text"
    evidence_payload: Any
    location: str
    reproduction: str = ""
    suggested_fix: str = ""
    fingerprint_key: str = ""

    def to_fingerprint(self, project_id: str) -> str:
        return compute_fingerprint(
            project_id=project_id,
            pack=self.pack,
            category=self.category,
            location=self.location,
            key=self.fingerprint_key or self.title,
        )


@dataclass
class PackResult:
    pack_id: str
    status: str  # pass | fail | warn | unverified | error | skipped
    duration_ms: int = 0
    summary: str = ""
    issues: list[IssueDraft] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)


def compute_run_verdict(pack_results: dict[str, dict[str, Any]], issues: list[dict[str, Any]]) -> str:
    """Deterministic run verdict from pack statuses and issues.

    Rules:
    - Any pack with status 'fail' or 'error', or any critical/high issue -> FAIL
    - Else if any pack has 'warn', or any medium/low issue -> PASS WITH WARNINGS
    - Else if all executed packs are 'unverified' (no verified passes) -> UNVERIFIED
    - Else -> PASS
    """
    statuses = [p.get("status", "unverified") for p in pack_results.values()]
    severities = [i.get("severity", "info") for i in issues]

    if any(s in ("fail", "error") for s in statuses):
        return "FAIL"
    if any(sev in ("critical", "high") for sev in severities):
        return "FAIL"
    if any(s == "warn" for s in statuses) or any(sev in ("medium", "low") for sev in severities):
        return "PASS WITH WARNINGS"
    if statuses and all(s in ("unverified", "skipped") for s in statuses):
        return "UNVERIFIED"
    if any(s == "unverified" for s in statuses):
        # Some packs passed, some had no expectations
        return "PASS WITH WARNINGS"
    return "PASS"
