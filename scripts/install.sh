#!/usr/bin/env bash
# Installs or updates AgentBridge into ~/.gemini/config/plugins/agent-continuity
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET_DIR="${CONTINUITY_INSTALL_DIR:-${HOME}/.gemini/config/plugins/agent-continuity}"
DATA_DIR="${CONTINUITY_DATA_DIR:-${HOME}/.gemini/antigravity/plugin_data/agent-continuity}"

mkdir -p "$TARGET_DIR"

for item in plugin.json hooks.json mcp_config.json README.md assets rules skills src; do
  if [ -e "${REPO_ROOT}/${item}" ]; then
    if [ -d "${REPO_ROOT}/${item}" ]; then
      if [ "$item" = "src" ] && [ -d "${TARGET_DIR}/${item}" ]; then
        rm -rf "${TARGET_DIR}/${item}"
      fi
      mkdir -p "${TARGET_DIR}/${item}"
      cp -R "${REPO_ROOT}/${item}/." "${TARGET_DIR}/${item}/"
    else
      cp -f "${REPO_ROOT}/${item}" "${TARGET_DIR}/${item}"
    fi
  fi
done

# Remove __pycache__ and any stray local .continuity from installed plugin copy
# (never touching persistent PLUGIN_DATA under ~/.gemini/antigravity/plugin_data/agent-continuity)
find "$TARGET_DIR" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
rm -rf "${TARGET_DIR}/.continuity"

# Locate Python >= 3.10 and pin absolute executable into installed mcp_config.json and hooks.json
PYTHON_EXE=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1; then
    if "$candidate" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" 2>/dev/null; then
      PYTHON_EXE="$("$candidate" -c "import sys; print(sys.executable)")"
      break
    fi
  fi
done

if [ -z "$PYTHON_EXE" ]; then
  echo "Error: Python 3.10+ is required on PATH to install AgentBridge." >&2
  exit 1
fi

"$PYTHON_EXE" - "$TARGET_DIR" "$PYTHON_EXE" <<'PYEOF'
import json
from pathlib import Path
import re
import sys

target_dir = Path(sys.argv[1])
py_exe = sys.argv[2]

mcp_path = target_dir / "mcp_config.json"
if mcp_path.exists():
    mcp_obj = json.loads(mcp_path.read_text(encoding="utf-8"))
    continuity = mcp_obj.get("mcpServers", {}).get("continuity")
    if isinstance(continuity, dict):
        continuity["command"] = py_exe
        mcp_path.write_text(json.dumps(mcp_obj, indent=2) + "\n", encoding="utf-8")

hooks_path = target_dir / "hooks.json"
if hooks_path.exists():
    quoted = f'"{py_exe}"' if " " in py_exe else py_exe
    hook_raw = hooks_path.read_text(encoding="utf-8")
    hook_updated = re.sub(
        r'"command":\s*"python\s+src/hook_runner\.py\s+',
        lambda _m: f'"command": "{quoted.replace(chr(34), chr(92) + chr(34))} src/hook_runner.py ',
        hook_raw,
    )
    hooks_path.write_text(hook_updated, encoding="utf-8")

for cfg in ("plugin.json", "mcp_config.json", "hooks.json"):
    json.loads((target_dir / cfg).read_text(encoding="utf-8"))
PYEOF

# Verify MCP stdio initialize + global sidebar entrypoint metadata
"$PYTHON_EXE" - "${TARGET_DIR}/src/mcp_server.py" "$DATA_DIR" <<'SMOKEEOF'
import json
import subprocess
import sys

proc = subprocess.Popen(
    [sys.executable, sys.argv[1], "--data-dir", sys.argv[2], "--no-watcher"],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
)
reqs = "\n".join([
    json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}}}),
    json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
]) + "\n"
out, err = proc.communicate(reqs.encode("utf-8"), timeout=10)
if proc.returncode != 0:
    raise SystemExit(f"MCP smoke failed rc={proc.returncode}: {err.decode('utf-8', 'replace')}")
lines = [json.loads(line) for line in out.decode("utf-8").splitlines() if line.strip()]
tools = lines[1]["result"]["tools"]
dash = next(t for t in tools if t["name"] == "continuity_open_dashboard")
eps = dash["_meta"]["com.google.antigravity/ui"]["entrypoints"]
assert any(e.get("type") == "global" for e in eps), "Missing global sidebar entrypoint"
print("MCP stdio & sidebar entrypoint smoke OK")
SMOKEEOF

# Refresh live Antigravity MCP server if running inside Antigravity
if [ -n "${ANTIGRAVITY_LS_ADDRESS:-}" ] && [ -n "${ANTIGRAVITY_CSRF_TOKEN:-}" ] && command -v curl >/dev/null 2>&1; then
  if curl -fsS -m 5 -X POST \
    "http://${ANTIGRAVITY_LS_ADDRESS}/exa.language_server_pb.LanguageServerService/RefreshMcpServers" \
    -H "Content-Type: application/json" \
    -H "x-codeium-csrf-token: ${ANTIGRAVITY_CSRF_TOKEN}" \
    -d '{"serverName":"agent-continuity_continuity"}' >/dev/null; then
    echo "Refreshed Antigravity MCP server: agent-continuity_continuity"
  else
    echo "Warning: Could not refresh running MCP server via LS RPC" >&2
  fi
fi

echo "Installed AgentBridge plugin to: $TARGET_DIR (persistent data preserved at: $DATA_DIR)"
