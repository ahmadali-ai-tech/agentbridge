"""CLI runner invoked by Antigravity hooks.json."""

from __future__ import annotations

import json
import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from adapters.antigravity.hooks import (
    handle_post_tool_use,
    handle_pre_invocation,
    handle_pre_tool_use,
    handle_session_start,
    handle_stop,
)


def _read_stdin_utf8() -> str:
    """Read hook JSON payload strictly as UTF-8 (stripping optional BOM) to avoid cp1252 mojibake."""
    buf = getattr(sys.stdin, "buffer", None)
    if buf is not None:
        return buf.read().decode("utf-8-sig", errors="replace")
    return sys.stdin.read().lstrip("\ufeff")


def main(argv: list[str]) -> int:
    event = argv[1] if len(argv) > 1 else ""
    try:
        raw = _read_stdin_utf8()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        payload = {}

    try:
        if event == "session_start":
            result = handle_session_start(payload)
        elif event == "pre_invocation":
            result = handle_pre_invocation(payload)
        elif event == "pre_tool_use":
            result = handle_pre_tool_use(payload)
        elif event == "post_tool_use":
            result = handle_post_tool_use(payload)
        elif event == "stop":
            result = handle_stop(payload)
        else:
            result = {}
    except Exception:
        result = {}

    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
