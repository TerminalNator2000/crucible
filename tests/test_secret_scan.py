"""Tests for Secret & Leak Scan including strict zero-raw-secret guarantee."""
from __future__ import annotations

import json
import unittest

from crucible.packs.secret_scan import scan_text_for_secrets


class TestSecretScan(unittest.TestCase):
    def test_detects_fake_secrets_and_never_exposes_raw_value(self) -> None:
        fake_sk = "sk-crucible-test-FAKE-00001111222233334444"
        fake_aws = "AKIAIOSFODNN7EXAMPLE"
        sample = f'API_KEY = "{fake_sk}"\nAWS = "{fake_aws}"\n'
        findings = scan_text_for_secrets(sample, "app/config.py")
        self.assertGreaterEqual(len(findings), 2)
        types = {f["pattern_type"] for f in findings}
        self.assertIn("API_SECRET_KEY_PREFIX", types)
        self.assertIn("AWS_ACCESS_KEY_ID", types)

        serialized = json.dumps(findings)
        self.assertNotIn(fake_sk, serialized)
        self.assertNotIn(fake_aws, serialized)


if __name__ == "__main__":
    unittest.main()
