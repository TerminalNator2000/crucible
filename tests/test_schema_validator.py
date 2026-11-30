"""Tests for JSON Schema validator and schema generator."""
from __future__ import annotations

import unittest

from crucible.packs.api_validator import generate_schema_from_sample, validate_json_schema


class TestSchemaValidator(unittest.TestCase):
    def test_generate_schema_from_sample_and_validate_passing(self) -> None:
        sample = {
            "id": "INV-1",
            "total": 450.0,
            "count": 2,
            "active": True,
            "items": [{"sku": "A1", "amount": 225.0}],
        }
        schema = generate_schema_from_sample(sample)
        self.assertEqual(schema["type"], "object")
        self.assertIn("total", schema["required"])
        self.assertEqual(validate_json_schema(sample, schema), [])

    def test_field_level_diffs_catch_missing_type_and_extra_fields(self) -> None:
        schema = {
            "type": "object",
            "required": ["currency", "total", "item_count"],
            "properties": {
                "currency": {"type": "string", "enum": ["USD", "EUR"]},
                "total": {"type": "number", "minimum": 0},
                "item_count": {"type": "integer"},
            },
            "additionalProperties": False,
        }
        bad = {"total": -5, "item_count": "3", "debug": "leak"}
        diffs = validate_json_schema(bad, schema)
        kinds = {d["kind"] for d in diffs}
        self.assertIn("missing_required_field", kinds)
        self.assertIn("minimum", kinds)
        self.assertIn("type_mismatch", kinds)
        self.assertIn("unexpected_property", kinds)


if __name__ == "__main__":
    unittest.main()
