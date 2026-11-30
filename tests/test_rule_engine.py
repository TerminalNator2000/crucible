"""Tests for Crucible's no-code Rule Engine and built-in rule templates."""
from __future__ import annotations

import json
import unittest

from crucible.packs.rule_engine import BUILTIN_RULE_TEMPLATES, evaluate_rule, resolve_path


class TestRuleEngine(unittest.TestCase):
    def test_wildcard_path_resolution(self) -> None:
        data = {"records": [{"id": "1", "citation": "doc.pdf"}, {"id": "2"}]}
        nodes = resolve_path(data, "records[*].citation")
        self.assertEqual(len(nodes), 2)
        self.assertEqual(nodes[0][1], "doc.pdf")
        self.assertEqual(nodes[1][0], "$.records[1].citation")

    def test_citation_or_unknown_template(self) -> None:
        tpl = next(t for t in BUILTIN_RULE_TEMPLATES if t["template_id"] == "citation_or_unknown")
        payload = {
            "records": [
                {"id": "1", "citation": "ledger.csv#L1"},
                {"id": "2", "citation": "UNKNOWN"},
                {"id": "3"},  # violation
            ]
        }
        v = evaluate_rule(tpl["payload"], json.dumps(payload), payload, "api:GET /records")
        self.assertEqual(len(v), 1)
        self.assertIn("records[2].citation", v[0]["path"])

    def test_no_placeholder_text_template(self) -> None:
        tpl = next(t for t in BUILTIN_RULE_TEMPLATES if t["template_id"] == "no_placeholder_text")
        bad = '{"note": "TODO: replace lorem ipsum"}'
        v = evaluate_rule(tpl["payload"], bad, json.loads(bad), "cli:report")
        self.assertEqual(len(v), 1)
        good = '{"note": "Final verified report"}'
        self.assertEqual(evaluate_rule(tpl["payload"], good, json.loads(good), "cli:report"), [])

    def test_numeric_range_and_list_length_and_valid_json(self) -> None:
        data = {"score": 150, "items": [1]}
        raw = json.dumps(data)
        v_num = evaluate_rule({"field_path": "score", "condition": "numeric_range", "min": 0, "max": 100}, raw, data, "t")
        self.assertEqual(len(v_num), 1)

        v_len = evaluate_rule({"field_path": "items", "condition": "list_length", "min": 2, "max": 5}, raw, data, "t")
        self.assertEqual(len(v_len), 1)

        v_json_bad = evaluate_rule({"field_path": "$", "condition": "valid_json"}, "{not valid json", None, "t")
        self.assertEqual(len(v_json_bad), 1)
        self.assertEqual(evaluate_rule({"field_path": "$", "condition": "valid_json"}, raw, data, "t"), [])


if __name__ == "__main__":
    unittest.main()
