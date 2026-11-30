#!/usr/bin/env python3
"""One-command launcher for Crucible (`python run.py`)."""
from __future__ import annotations

import argparse
import os
import sys
import webbrowser

from crucible.sandbox import check_docker_available
from crucible.server import create_server


def main() -> None:
    parser = argparse.ArgumentParser(description="Start the Crucible QA & Output-Verification Console.")
    parser.add_argument("--host", default=os.environ.get("CRUCIBLE_HOST", "127.0.0.1"), help="Host to bind (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("CRUCIBLE_PORT", "8420")), help="Port to listen on (default: 8420)")
    parser.add_argument("--open", action="store_true", help="Open Crucible in the default web browser on start")
    args = parser.parse_args()

    docker_ok, docker_msg = check_docker_available()
    server = create_server(host=args.host, port=args.port)
    url = f"http://{args.host}:{args.port}"

    print("=" * 64)
    print("  CRUCIBLE — General-Purpose QA & Output-Verification Console")
    print("=" * 64)
    print(f"  UI & API : {url}")
    print(f"  Sandbox  : {'Docker container isolation' if docker_ok else 'Restricted subprocess fallback'}")
    if not docker_ok:
        print(f"  Notice   : {docker_msg}")
    print("  Press Ctrl+C to stop.")
    print("=" * 64, flush=True)

    if args.open:
        webbrowser.open(url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Crucible...")
        server.shutdown()
        server.server_close()
        sys.exit(0)


if __name__ == "__main__":
    main()
