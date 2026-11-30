"""End-to-end acceptance test verifying Crucible against demo-target/ and live HTTP API."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from crucible.db import Database
from crucible.demo_loader import load_demo_project
from crucible.packs.regression_compare import compare_two_runs
from crucible.reporter import export_run_markdown
from crucible.runner import RunOrchestrator
from crucible.server import create_server


class TestEndToEndDemoAcceptance(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.db_path = self.tmp_dir / "crucible_e2e.db"
        self.db = Database(self.db_path)
        self.db.update_settings({"workspace_dir": str(self.tmp_dir / "workspaces")})
        self.orchestrator = RunOrchestrator(self.db)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_full_demo_acceptance_checklist(self) -> None:
        project = load_demo_project(self.db)

        # ── Run #1: Execute ALL 9 packs against demo-target ──────────────
        run1 = self.orchestrator.start_run(project["id"], sync=True)
        self.assertEqual(run1["status"], "completed")
        self.assertEqual(run1["verdict"], "FAIL")

        issues1 = self.db.list_issues(project_id=project["id"])
        by_pack: dict[str, list[dict]] = {}
        for iss in issues1:
            by_pack.setdefault(iss["pack"], []).append(iss)

        # 1. Build & Test Runner caught failing test_tax_rounding_precision
        self.assertIn("build_test", by_pack)
        self.assertTrue(any("test_tax_rounding_precision" in i["title"] for i in by_pack["build_test"]))

        # 2. Static Checks caught grouped lint & type issues
        self.assertIn("static_checks", by_pack)
        static_titles = " ".join(i["title"] for i in by_pack["static_checks"])
        self.assertIn("F401", static_titles)
        self.assertIn("E722", static_titles)
        self.assertIn("B006", static_titles)
        self.assertIn("TYPE-RETURN", static_titles)

        # 3. Secret & Leak Scan caught planted fake secrets with ZERO raw secret leakage
        self.assertIn("secret_scan", by_pack)
        secret_types = {i["evidence"]["pattern_type"] for i in by_pack["secret_scan"]}
        self.assertIn("API_SECRET_KEY_PREFIX", secret_types)
        self.assertIn("AWS_ACCESS_KEY_ID", secret_types)

        # 4. API Output Validator caught schema violations with field-level diff
        self.assertIn("api_validator", by_pack)
        api_issue = by_pack["api_validator"][0]
        self.assertEqual(api_issue["evidence_type"], "field_diff")
        diff_kinds = {d["kind"] for d in api_issue["evidence"]["diffs"]}
        self.assertIn("missing_required_field", diff_kinds)
        self.assertIn("forbidden_field_present", diff_kinds)
        self.assertIn("type_mismatch", diff_kinds)

        # 5. Golden Output Compare caught CLI report drift with readable side-by-side diff
        self.assertIn("golden_compare", by_pack)
        gold_issue = by_pack["golden_compare"][0]
        self.assertEqual(gold_issue["category"], "golden_drift")
        self.assertTrue(gold_issue["evidence"]["rows"])
        self.assertIn("450.0", gold_issue["evidence"]["unified_diff"])
        self.assertIn("475.5", gold_issue["evidence"]["unified_diff"])

        # 6. Rule Engine caught missing citation AND placeholder TODO text
        self.assertIn("rule_engine", by_pack)
        rule_titles = " ".join(i["title"] for i in by_pack["rule_engine"])
        self.assertIn("citation", rule_titles.lower())
        self.assertIn("placeholder", rule_titles.lower())

        # 7. Consistency Checks caught total (999) != sum of parts (450)
        self.assertIn("consistency_checks", by_pack)
        cons_issue = by_pack["consistency_checks"][0]
        self.assertEqual(cons_issue["evidence"]["violation"]["computed_sum"], 450.0)
        self.assertEqual(cons_issue["evidence"]["violation"]["declared_total"], 999.0)

        # 8. Test Integrity caught fingerprint change, loosened assertion, skipped test,
        #    hidden failure under pristine run, AND at least one surviving mutant!
        self.assertIn("test_integrity", by_pack)
        ti_cats = {i["category"] for i in by_pack["test_integrity"]}
        self.assertIn("test_fingerprint_changed", ti_cats)
        self.assertIn("test_weakening_loosened_assertion", ti_cats)
        self.assertIn("test_weakening_skipped_or_focused_test", ti_cats)
        self.assertIn("hidden_by_test_change", ti_cats)
        self.assertIn("surviving_mutant", ti_cats)

        # ── Export Markdown report & verify ZERO raw secrets anywhere ────
        artifacts1 = self.db.list_run_artifacts(run1["id"])
        md_report = export_run_markdown(project=project, run=run1, issues=issues1, artifacts=artifacts1)
        self.assertIn("Crucible Verification Report", md_report)
        self.assertIn("`FAIL`", md_report)

        raw_secret_1 = "sk-crucible-demo-FAKE-9876543210abcdef123456"
        raw_secret_2 = "AKIAIOSFODNN7EXAMPLE"
        # Check Markdown report
        self.assertNotIn(raw_secret_1, md_report)
        self.assertNotIn(raw_secret_2, md_report)
        # Check serialized issues
        issues_json = json.dumps(issues1)
        self.assertNotIn(raw_secret_1, issues_json)
        self.assertNotIn(raw_secret_2, issues_json)
        # Check the raw SQLite database file bytes!
        db_raw = self.db_path.read_bytes().decode("latin-1", errors="ignore")
        self.assertNotIn(raw_secret_1, db_raw)
        self.assertNotIn(raw_secret_2, db_raw)

        # ── Run #2: Fix nothing, re-run -> deduplicated (times_seen == 2) ─
        # Also resolve one issue first to verify automatic regression reopen!
        target_iss = by_pack["consistency_checks"][0]
        self.db.update_issue_status(target_iss["id"], status="resolved")

        run2 = self.orchestrator.start_run(project["id"], sync=True)
        self.assertEqual(run2["verdict"], "FAIL")

        issues2 = self.db.list_issues(project_id=project["id"])
        self.assertEqual(len(issues2), len(issues1), "Re-run with no changes must not create duplicate issues")
        for iss in issues2:
            self.assertEqual(iss["times_seen"], 2, f"Expected times_seen=2 for {iss['title']}")

        reopened = self.db.get_issue(target_iss["id"])
        self.assertEqual(reopened["status"], "open")
        self.assertTrue(reopened["is_regression"])

        # Regression compare between Run 1 and Run 2
        cmp = compare_two_runs(self.db, run1["id"], run2["id"])
        self.assertEqual(cmp["summary"]["introduced_count"], 0)
        self.assertEqual(cmp["summary"]["fixed_count"], 0)
        self.assertEqual(cmp["summary"]["persisting_count"], len(issues1))

    def test_http_server_serves_spa_and_api(self) -> None:
        server = create_server(host="127.0.0.1", port=0, db_path=self.db_path)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
                html = r.read().decode("utf-8")
                self.assertEqual(r.status, 200)
                self.assertIn("Crucible", html)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=5) as r:
                health = json.loads(r.read().decode("utf-8"))
                self.assertEqual(health["status"], "ok")
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/meta", timeout=5) as r:
                meta = json.loads(r.read().decode("utf-8"))
                self.assertEqual(len(meta["packs"]), 9)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
