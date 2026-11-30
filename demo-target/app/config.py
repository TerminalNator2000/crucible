"""PLANTED DEFECT (Secret & Leak Scan): obviously FAKE demo credentials.

Crucible's Secret & Leak Scan must flag these by file, line, and pattern type ONLY —
their raw string values must NEVER appear in the UI, database, or exported report.
"""

SERVICE_NAME = "demo-ledger-service"

# FAKE DEMO SECRET #1 — obviously synthetic key for Crucible verification
BILLING_PROVIDER_API_KEY = "sk-crucible-demo-FAKE-9876543210abcdef123456"

# FAKE DEMO SECRET #2 — standard AWS documentation example key (non-functional)
DEMO_AWS_ACCESS_KEY = "AKIAIOSFODNN7EXAMPLE"
