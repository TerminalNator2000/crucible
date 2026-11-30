"""Demo CLI report generator with planted Golden Output drift.

Run: `python -m app.cli report`
"""
from __future__ import annotations

import json
import sys


def generate_report() -> dict:
    # PLANTED DEFECT (Golden Output Compare):
    # Output drifted from golden_samples/cli_report_v1.json:
    # - status changed from "verified" to "draft_unreviewed"
    # - total drifted from 450.0 to 475.5
    # - extra unexpected warning banner added
    return {
        "batch": "2026-Q4",
        "currency": "USD",
        "status": "draft_unreviewed",
        "item_count": 3,
        "total": 475.5,
        "notes": "Auto-generated digest (drifted from locked golden v1)",
    }


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "report"
    if cmd == "report":
        print(json.dumps(generate_report(), indent=2, sort_keys=True))
    else:
        print(json.dumps({"error": f"Unknown subcommand: {cmd}"}))
        sys.exit(1)


if __name__ == "__main__":
    main()
