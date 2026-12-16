"""Phase 4 scenario tests for Antigravity hooks, crash recovery, MCP, and Dashboard."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from adapters.antigravity.hooks import handle_post_tool_use, handle_session_start, handle_stop
from adapters.antigravity.mcp_server import APP_MIME, APP_URI, dispatch_jsonrpc
from continuity_core.store import ContinuityStore
from web import make_dashboard_server


class TestPhase4Scenarios(unittest.TestCase):
    def setUp(self) -> None:
        self._ws_tmp = tempfile.TemporaryDirectory()
        self._data_tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._ws_tmp.name)
        self.data_root = Path(self._data_tmp.name)
        (self.root / "app.py").write_text("def main():\n    return 'v1'\n", encoding="utf-8")

        self._old_data_env = os.environ.get("CONTINUITY_DATA_DIR")
        os.environ["CONTINUITY_DATA_DIR"] = str(self.data_root)

    def tearDown(self) -> None:
        if self._old_data_env is None:
            os.environ.pop("CONTINUITY_DATA_DIR", None)
        else:
            os.environ["CONTINUITY_DATA_DIR"] = self._old_data_env
        self._ws_tmp.cleanup()
        self._data_tmp.cleanup()

    def test_scenario_1_normal_completion_and_stop(self) -> None:
        handle_session_start(
            {"conversationId": "c1", "workspacePaths": [str(self.root)], "modelName": "gemini-4"}
        )
        dispatch_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "continuity_manage_task",
                    "arguments": {"workspace_path": str(self.root), "action": "start", "title": "Build CLI"},
                },
            }
        )
        dispatch_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "continuity_manage_task",
                    "arguments": {
                        "workspace_path": str(self.root),
                        "action": "complete",
                        "title": "Build CLI",
                        "summary": "CLI commands verified.",
                    },
                },
            }
        )
        handle_stop(
            {
                "conversationId": "c1",
                "workspacePaths": [str(self.root)],
                "modelName": "gemini-4",
                "terminationReason": "NO_TOOL_CALL",
            }
        )
        store = ContinuityStore(self.root, data_root=self.data_root)
        state = store.load_state()
        self.assertEqual(len(state["tasks"]["completed"]), 1)
        self.assertIsNotNone(state["latest_checkpoint"])

    def test_scenario_2_and_4_usage_limit_then_agent_switch(self) -> None:
        # Agent A begins work
        handle_session_start(
            {
                "conversationId": "conv-a",
                "workspacePaths": [str(self.root)],
                "modelName": "gemini-3-pro",
                "lastUserInput": "Implement auth middleware",
            }
        )
        dispatch_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {
                    "name": "continuity_manage_task",
                    "arguments": {
                        "workspace_path": str(self.root),
                        "action": "start",
                        "title": "JWT verification",
                        "objective": "Verify bearer tokens",
                    },
                },
            }
        )
        auth_file = self.root / "auth.py"
        auth_file.write_text("def verify(t):\n    return True\n", encoding="utf-8")
        handle_post_tool_use(
            {
                "conversationId": "conv-a",
                "workspacePaths": [str(self.root)],
                "modelName": "gemini-3-pro",
                "toolCall": {"id": "t1", "name": "write_file", "args": {"Path": str(auth_file)}},
            }
        )
        handle_post_tool_use(
            {
                "conversationId": "conv-a",
                "workspacePaths": [str(self.root)],
                "modelName": "gemini-3-pro",
                "toolCall": {"id": "t2", "name": "run_command", "args": {"CommandLine": "pytest"}},
                "error": "AssertionError: expired token accepted",
            }
        )
        # Sudden usage/token limit stop
        handle_stop(
            {
                "conversationId": "conv-a",
                "workspacePaths": [str(self.root)],
                "modelName": "gemini-3-pro",
                "terminationReason": "MAX_TOKEN_BUDGET_EXCEEDED",
            }
        )

        # Agent B resumes
        res_b = handle_session_start(
            {
                "conversationId": "conv-b",
                "workspacePaths": [str(self.root)],
                "modelName": "claude-sonnet-4",
                "lastUserInput": "Continue work",
            }
        )
        briefing = res_b["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("Previous Model: gemini-3-pro", briefing)
        self.assertIn("MAX_TOKEN_BUDGET_EXCEEDED", briefing)
        self.assertIn("JWT verification", briefing)
        self.assertIn("auth.py", briefing)
        self.assertIn("expired token accepted", briefing)

    def test_scenario_3_mid_tool_interruption_recovery(self) -> None:
        store = ContinuityStore(self.root, data_root=self.data_root)
        store.initialize_or_sync()
        app_path = self.root / "app.py"
        # Simulate PreToolUse snapshot right before modifying app.py
        store.set_in_flight(tool_call_id="call-crash", tool_name="edit_file", target_file=str(app_path))

        # Simulate partial saved edit to disk followed by crash (PostToolUse never fired)
        st = app_path.stat()
        app_path.write_text("def main():\n    return 'v2-partial'\n", encoding="utf-8")
        os.utime(app_path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000))

        # Next SessionStart reconciles the unclosed in-flight operation
        res = handle_session_start(
            {"conversationId": "conv-recover", "workspacePaths": [str(self.root)], "modelName": "gemini-4"}
        )
        briefing = res["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("INTERRUPTED OPERATION", briefing)
        self.assertIn("app.py", briefing)

        state = store.load_state()
        self.assertIsNone(store.load_in_flight())
        self.assertEqual(len(state["interrupted_operations"]), 1)
        self.assertTrue(any(rf["path"] == "app.py" for rf in state["recent_files"]))

    def test_scenario_5_restart_persistence_and_explicit_export(self) -> None:
        store1 = ContinuityStore(self.root, data_root=self.data_root)
        store1.initialize_or_sync(project_name="RestartableApp", overview="Survives restarts")
        store1.record_next_steps(["Verify production config"])
        cp = store1.create_checkpoint(label="Pre-restart")

        # Fresh instance simulating app/PC restart
        store2 = ContinuityStore(self.root, data_root=self.data_root)
        state2 = store2.load_state()
        self.assertEqual(state2["project"]["name"], "RestartableApp")
        self.assertEqual(state2["latest_checkpoint"]["id"], cp["id"])
        self.assertEqual(state2["next_steps"][0]["step"], "Verify production config")

        # Explicit handoff export works without polluting repo until requested
        export_target = Path(self._data_tmp.name) / "exported_handoff.md"
        res = dispatch_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 22,
                "method": "tools/call",
                "params": {
                    "name": "continuity_export_handoff",
                    "arguments": {"workspace_path": str(self.root), "destination_path": str(export_target)},
                },
            }
        )
        self.assertIn("Exported", res["result"]["content"][0]["text"])
        self.assertTrue(export_target.exists())

    def test_mcp_app_dashboard_and_standalone_web(self) -> None:
        tools_resp = dispatch_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        tools = {t["name"]: t for t in tools_resp["result"]["tools"]}
        self.assertEqual(tools["continuity_open_dashboard"]["_meta"]["ui"]["resourceUri"], APP_URI)
        self.assertIn("continuity_list_projects", tools)

        res_read = dispatch_jsonrpc(
            {"jsonrpc": "2.0", "id": 2, "method": "resources/read", "params": {"uri": APP_URI}}
        )
        self.assertEqual(res_read["result"]["contents"][0]["mimeType"], APP_MIME)
        self.assertIn("project-select", res_read["result"]["contents"][0]["text"])

        dash = dispatch_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "continuity_open_dashboard", "arguments": {"workspace_path": str(self.root)}},
            }
        )
        sc = dash["result"]["structuredContent"]
        self.assertIn("known_limitations", sc)
        self.assertIn("projects_registry", sc)

        # Standalone web server
        server = make_dashboard_server(self.root, host="127.0.0.1", port=0, data_root=self.data_root)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(data["project"]["name"], self.root.name)
        finally:
            server.shutdown()
            server.server_close()

    def test_hook_runner_and_mcp_stdio_subprocesses(self) -> None:
        runner = Path(__file__).resolve().parents[1] / "src" / "hook_runner.py"
        hook_in = json.dumps(
            {"conversationId": "sub-1", "workspacePaths": [str(self.root)], "modelName": "gemini-4"}
        )
        p1 = subprocess.run(
            [sys.executable, str(runner), "session_start"],
            input=hook_in.encode("utf-8"),
            capture_output=True,
            timeout=10,
            check=True,
        )
        self.assertIn("injectSteps", json.loads(p1.stdout.decode("utf-8")))

        mcp_script = Path(__file__).resolve().parents[1] / "src" / "mcp_server.py"
        req = json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}) + "\n"
        p2 = subprocess.run(
            [sys.executable, str(mcp_script), "--no-watcher", "--workspace", str(self.root)],
            input=req.encode("utf-8"),
            capture_output=True,
            timeout=10,
            check=True,
        )
        self.assertEqual(json.loads(p2.stdout.decode("utf-8"))["id"], 9)


if __name__ == "__main__":
    unittest.main()
