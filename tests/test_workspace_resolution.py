"""Regression tests for Active Workspace Detection, Project Selection, and Isolation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from adapters.antigravity.hooks import handle_post_tool_use, handle_session_start
from adapters.antigravity.mcp_server import dispatch_jsonrpc
from continuity_core.store import ContinuityStore, ProjectRegistry
from continuity_core.watcher import WorkspaceWatcher


class TestWorkspaceResolutionAndIsolation(unittest.TestCase):
    def setUp(self) -> None:
        self._ws_a_tmp = tempfile.TemporaryDirectory()
        self._ws_b_tmp = tempfile.TemporaryDirectory()
        self._data_tmp = tempfile.TemporaryDirectory()
        self.proj_a = Path(self._ws_a_tmp.name)
        self.proj_b = Path(self._ws_b_tmp.name)
        self.data_root = Path(self._data_tmp.name)

        (self.proj_a / "alpha.py").write_text("ALPHA = 1\n", encoding="utf-8")
        (self.proj_a / "alpha_util.py").write_text("UTIL = 2\n", encoding="utf-8")
        (self.proj_b / "beta.ts").write_text("export const beta = true;\n", encoding="utf-8")

        self._old_data_env = os.environ.get("CONTINUITY_DATA_DIR")
        self._old_ws_env = os.environ.get("CONTINUITY_WORKSPACE")
        os.environ["CONTINUITY_DATA_DIR"] = str(self.data_root)
        os.environ.pop("CONTINUITY_WORKSPACE", None)

    def tearDown(self) -> None:
        if self._old_data_env is None:
            os.environ.pop("CONTINUITY_DATA_DIR", None)
        else:
            os.environ["CONTINUITY_DATA_DIR"] = self._old_data_env
        if self._old_ws_env is not None:
            os.environ["CONTINUITY_WORKSPACE"] = self._old_ws_env
        self._ws_a_tmp.cleanup()
        self._ws_b_tmp.cleanup()
        self._data_tmp.cleanup()

    def test_unselected_dashboard_never_falls_back_to_unrelated_project(self) -> None:
        # Register Project A via hook (no intentional dashboard selection yet)
        handle_session_start(
            {"conversationId": "conv-a", "workspacePaths": [str(self.proj_a)], "modelName": "gemini-4"}
        )

        # Dashboard opens with {} (no workspace_path, no CONTINUITY_WORKSPACE, no selected_project_id)
        resp = dispatch_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "app_get_dashboard_data", "arguments": {}},
            }
        )
        sc = resp["result"]["structuredContent"]
        self.assertTrue(sc["needs_workspace_selection"])
        self.assertEqual(sc["workspace_source"], "unselected")
        self.assertIsNone(sc["project"])
        # All registered projects appear in the switcher list
        self.assertEqual(len(sc["projects_registry"]), 1)
        self.assertEqual(Path(sc["projects_registry"][0]["root_path"]).resolve(), self.proj_a.resolve())

    def test_multi_project_switch_sync_restart_and_selection_stability(self) -> None:
        # 1. Open Project A and synchronize it via explicit registration/selection
        res_a = dispatch_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "app_register_project",
                    "arguments": {"workspace_path": str(self.proj_a), "project_name": "Project A"},
                },
            }
        )
        sc_a = res_a["result"]["structuredContent"]
        self.assertFalse(sc_a["needs_workspace_selection"])
        self.assertEqual(sc_a["project"]["name"], "Project A")
        self.assertEqual(sc_a["structure_stats"]["total_files"], 2)

        dispatch_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "continuity_manage_task",
                    "arguments": {
                        "workspace_path": str(self.proj_a),
                        "action": "start",
                        "title": "Alpha Task",
                    },
                },
            }
        )

        # 2. Open Project B and synchronize it
        res_b = dispatch_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "app_register_project",
                    "arguments": {"workspace_path": str(self.proj_b), "project_name": "Project B"},
                },
            }
        )
        sc_b = res_b["result"]["structuredContent"]
        self.assertEqual(sc_b["project"]["name"], "Project B")
        self.assertEqual(sc_b["structure_stats"]["total_files"], 1)
        self.assertIsNone(sc_b["tasks"]["current"])

        # 3. Switch back to Project A
        switch_a = dispatch_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "app_select_project", "arguments": {"workspace_path": str(self.proj_a)}},
            }
        )
        sc_back = switch_a["result"]["structuredContent"]
        self.assertEqual(sc_back["project"]["name"], "Project A")
        self.assertEqual(sc_back["tasks"]["current"]["title"], "Alpha Task")
        self.assertEqual(len(sc_back["projects_registry"]), 2)

        # 4 & 6. Verify read-only operations, hooks on Project B, and background watcher
        # do NOT unexpectedly hijack selected_project_id away from Project A
        selected_before = ProjectRegistry(self.data_root).get_selected_project_id()
        handle_post_tool_use(
            {
                "conversationId": "conv-b",
                "workspacePaths": [str(self.proj_b)],
                "modelName": "gemini-4",
                "toolCall": {"id": "r1", "name": "read_file", "args": {"Path": str(self.proj_b / "beta.ts")}},
            }
        )
        dispatch_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "continuity_get_handoff", "arguments": {"workspace_path": str(self.proj_b)}},
            }
        )
        # Background watcher ticks without fixed_workspace
        (self.proj_a / "alpha_new.py").write_text("NEW = 3\n", encoding="utf-8")
        watcher = WorkspaceWatcher(data_root=self.data_root)
        watcher.run_once()

        selected_after = ProjectRegistry(self.data_root).get_selected_project_id()
        self.assertEqual(selected_before, selected_after)

        # 5. Simulate Antigravity restart: fresh lookup with {} loads selected Project A,
        # while Project A and B each retain their own independent histories & files
        restarted_dash = dispatch_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {"name": "app_get_dashboard_data", "arguments": {}},
            }
        )
        sc_restart = restarted_dash["result"]["structuredContent"]
        self.assertEqual(sc_restart["project"]["name"], "Project A")
        self.assertEqual(sc_restart["structure_stats"]["total_files"], 3)
        self.assertEqual(sc_restart["tasks"]["current"]["title"], "Alpha Task")

        store_b = ContinuityStore(self.proj_b, data_root=self.data_root)
        self.assertEqual(store_b.load_structure()["stats"]["total_files"], 1)
        self.assertIsNone(store_b.load_state()["tasks"]["current"])
        self.assertFalse((self.proj_a / ".continuity").exists())
        self.assertFalse((self.proj_b / ".continuity").exists())

    def test_dashboard_html_contains_picker_and_no_hidden_single_project(self) -> None:
        res = dispatch_jsonrpc(
            {"jsonrpc": "2.0", "id": 1, "method": "resources/read", "params": {"uri": "ui://continuity/dashboard.html"}}
        )
        html = res["result"]["contents"][0]["text"]
        self.assertIn("registerManualWorkspace", html)
        self.assertIn("app_select_project", html)
        self.assertIn("app_register_project", html)
        self.assertIn("selection-view", html)


if __name__ == "__main__":
    unittest.main()
