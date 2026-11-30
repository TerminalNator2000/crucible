"""Demo HTTP API server with planted schema, rule, and consistency defects.

Run standalone: `python -m app.server --port 8787`
"""
from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer


class DemoApiHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        return

    def _send_json(self, payload: dict, status: int = 200) -> None:
        raw = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path in ("/", "/api/health"):
            self._send_json({"status": "ok", "service": "demo-ledger-service"})
            return

        if self.path == "/api/invoices/summary":
            # PLANTED DEFECTS:
            # 1. API Schema Violation: missing required 'currency', wrong type for 'item_count' ("3" vs int),
            #    and leaked forbidden field 'internal_debug_trace'.
            # 2. Consistency Violation: declared total (999.00) != sum of items (150 + 200 + 100 = 450.00).
            self._send_json(
                {
                    "invoice_batch_id": "BATCH-2026-Q4",
                    "total": 999.00,
                    "item_count": "3",
                    "items": [
                        {"id": "INV-101", "description": "Cloud compute hours", "amount": 150.00},
                        {"id": "INV-102", "description": "Managed database tier", "amount": 200.00},
                        {"id": "INV-103", "description": "Support retainer", "amount": 100.00},
                    ],
                    "internal_debug_trace": "sql_shard=us-west-2; elapsed_ms=14",
                }
            )
            return

        if self.path == "/api/records":
            # PLANTED DEFECTS (Rule Engine):
            # 1. REC-002 is missing its required 'citation' field (violates citation-or-UNKNOWN rule).
            # 2. REC-003 contains 'TODO' placeholder text (violates no-placeholder-text rule).
            self._send_json(
                {
                    "records": [
                        {
                            "id": "REC-001",
                            "title": "Q4 Cloud Infrastructure Spend",
                            "value": 150.00,
                            "citation": "ledger-export-2026-11.csv#L14",
                        },
                        {
                            "id": "REC-002",
                            "title": "Unattributed Consulting Fee",
                            "value": 200.00,
                        },
                        {
                            "id": "REC-003",
                            "title": "Support Retainer (TODO: verify renewal date)",
                            "value": 100.00,
                            "citation": "UNKNOWN",
                        },
                    ]
                }
            )
            return

        self._send_json({"error": "Not found"}, status=404)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    srv = HTTPServer(("127.0.0.1", args.port), DemoApiHandler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        srv.server_close()


if __name__ == "__main__":
    main()
