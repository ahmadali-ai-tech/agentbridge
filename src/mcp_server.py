"""Entrypoint for Antigravity mcp_config.json stdio server."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

SRC_DIR = Path(__file__).resolve().parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from adapters.antigravity.mcp_server import serve_stdio


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AgentBridge MCP Server — Persistent Context & Handoff for AI Coding Agents.")
    parser.add_argument("--data-dir", default="", help="Persistent external plugin data directory")
    parser.add_argument("--workspace", default="", help="Default workspace root")
    parser.add_argument("--no-watcher", action="store_true", help="Disable background FS polling")
    args = parser.parse_args(argv)

    if args.data_dir:
        os.environ["CONTINUITY_DATA_DIR"] = args.data_dir
    if args.workspace:
        os.environ["CONTINUITY_WORKSPACE"] = args.workspace

    serve_stdio(enable_watcher=not args.no_watcher)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
