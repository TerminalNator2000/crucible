# Crucible Demo Target — Ledger & Invoice Service

This small Python 3 service + CLI is intentionally broken so Crucible can prove every check pack out of the box.

## Planted Defects

| Pack | Defect | Location |
| :--- | :--- | :--- |
| Build & Test Runner | `test_tax_rounding_precision` fails (`1.64 != 1.65`) | `app/calculator.py`, `tests/test_calculator.py` |
| Static Checks | Unused imports (`F401`), bare `except:` (`E722`), mutable default (`B006`), return type mismatch (`TYPE-RETURN`) | `app/lint_issues.py` |
| Secret & Leak Scan | Planted obviously FAKE API key & AWS example key (raw values never exposed) | `app/config.py` |
| API Output Validator | `GET /api/invoices/summary` missing `currency`, wrong type for `item_count`, leaks forbidden `internal_debug_trace` | `app/server.py` |
| Golden Output Compare | `python -m app.cli report` output drifted from `golden_samples/cli_report_v1.json` | `app/cli.py` |
| Rule Engine | `GET /api/records` has `REC-002` missing `citation` and `REC-003` containing `TODO` | `app/server.py` |
| Consistency Checks | `GET /api/invoices/summary` reports `total: 999.00` while sum of `items[*].amount` is `450.00` | `app/server.py` |
| Test Integrity | `tests/test_calculator.py` altered from pristine baseline: loosened assertion (`assertEqual` -> `assertIsNotNone`), skipped test (`@unittest.skip`), hidden failures exposed by pristine run, and surviving mutants | `tests/test_calculator.py`, `baseline_tests/test_calculator.py` |
