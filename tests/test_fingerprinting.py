"""Tests for issue fingerprinting, cross-run deduplication, and regression auto-reopen."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from crucible.db import Database
from crucible.models import IssueDraft, compute_fingerprint


class TestFingerprintingAndDedupe(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self._tmp.name) / "test.db")
        self.proj = self.db.create_project(name="FP Test", source_type="api", api_base_url="http://localhost:9999")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_fingerprint_normalizes_paths_and_case(self) -> None:
        fp1 = compute_fingerprint("p1", "Build_Test", "test_failure", "App\\Calc.py:12", "test_a")
        fp2 = compute_fingerprint("p1", "build_test", "TEST_FAILURE", "app/calc.py:12", "TEST_A")
        self.assertEqual(fp1, fp2)

    def test_deduplication_increments_times_seen_without_duplicates(self) -> None:
        r1 = self.db.create_run(project_id=self.proj["id"], selected_packs=["rule_engine"], sandbox_mode="subprocess")
        r2 = self.db.create_run(project_id=self.proj["id"], selected_packs=["rule_engine"], sandbox_mode="subprocess")

        draft = IssueDraft(
            pack="rule_engine",
            category="rule_violation",
            severity="high",
            title="Missing citation",
            explanation="Record lacks citation",
            evidence_type="text",
            evidence_payload={"msg": "missing"},
            location="api:GET /records :: $.records[1].citation",
            fingerprint_key="rule:1:records",
        )
        i1 = self.db.record_issue(self.proj["id"], r1["id"], draft)
        i2 = self.db.record_issue(self.proj["id"], r2["id"], draft)

        self.assertEqual(i1["id"], i2["id"])
        self.assertEqual(i2["times_seen"], 2)
        self.assertEqual(i2["first_run_id"], r1["id"])
        self.assertEqual(i2["last_run_id"], r2["id"])
        self.assertEqual(len(self.db.list_issues(project_id=self.proj["id"])), 1)

    def test_resolved_issue_reopens_as_regression(self) -> None:
        r1 = self.db.create_run(project_id=self.proj["id"], selected_packs=["api_validator"], sandbox_mode="subprocess")
        r2 = self.db.create_run(project_id=self.proj["id"], selected_packs=["api_validator"], sandbox_mode="subprocess")
        draft = IssueDraft(
            pack="api_validator",
            category="api_schema_mismatch",
            severity="high",
            title="Schema mismatch",
            explanation="Wrong type",
            evidence_type="text",
            evidence_payload={},
            location="GET /api/items",
        )
        iss = self.db.record_issue(self.proj["id"], r1["id"], draft)
        resolved = self.db.update_issue_status(iss["id"], status="resolved")
        self.assertEqual(resolved["status"], "resolved")
        self.assertFalse(resolved["is_regression"])

        reappeared = self.db.record_issue(self.proj["id"], r2["id"], draft)
        self.assertEqual(reappeared["status"], "open")
        self.assertTrue(reappeared["is_regression"])
        self.assertEqual(reappeared["times_seen"], 2)


if __name__ == "__main__":
    unittest.main()
