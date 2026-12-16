"""Regression tests for Patch 2: optional task categories and separated progress accuracy."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import cli
from adapters.antigravity.dashboard_html import DASHBOARD_HTML
from adapters.antigravity.mcp_server import dispatch_jsonrpc
from continuity_core.models import PROVENANCE_UNKNOWN, PROVENANCE_VERIFIED, get_task_category_label
from continuity_core.renderer import (
    compute_overall_progress,
    render_handoff_markdown,
    render_progress_markdown,
    render_session_briefing,
)
from continuity_core.store import ContinuityStore


class TestPatch2TasksAndProgress(unittest.TestCase):
    def setUp(self) -> None:
        self._data_tmp = tempfile.TemporaryDirectory()
        self.data_root = Path(self._data_tmp.name)

    def tearDown(self) -> None:
        self._data_tmp.cleanup()

    def test_task_category_creation_update_transitions_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "app.py").write_text("x = 1\n", encoding="utf-8")
            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync(source="manual_sync")

            # Omitted category -> preserved as unclassified (no category key invented)
            store.manage_task("start", title="Initial setup")
            st = store.load_state()
            self.assertNotIn("category", st["tasks"]["current"])
            self.assertEqual(get_task_category_label(st["tasks"]["current"]), "unclassified")

            # Explicit update assigns category; complete preserves it
            store.manage_task("update", category="testing", notes="Write smoke tests")
            st = store.load_state()
            self.assertEqual(st["tasks"]["current"]["category"], "testing")
            store.manage_task("complete", summary="Smoke tests green")
            st = store.load_state()
            self.assertEqual(st["tasks"]["completed"][0]["category"], "testing")

            # Pending -> start -> move_to_pending preserves explicit category
            store.manage_task("add_pending", title="Rotate API schemas", category="maintenance", priority="high")
            store.manage_task("start", title="Rotate API schemas")
            st = store.load_state()
            self.assertEqual(st["tasks"]["current"]["category"], "maintenance")
            store.manage_task("move_to_pending")
            st = store.load_state()
            self.assertEqual(st["tasks"]["pending"][0]["category"], "maintenance")

            # Unclassified pending stays unclassified on start and complete
            store.manage_task("add_pending", title="Unclassified backlog item")
            store.manage_task("start", title="Unclassified backlog item")
            st = store.load_state()
            self.assertNotIn("category", st["tasks"]["current"])
            store.manage_task("complete", title="Unclassified backlog item")
            st = store.load_state()
            self.assertNotIn("category", st["tasks"]["completed"][-1])

            # Invalid category rejected cleanly
            with self.assertRaises(ValueError):
                store.manage_task("start", title="Invalid", category="research")

    def test_legacy_tasks_without_categories_never_reclassified_on_disk(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "main.py").write_text("print('hi')\n", encoding="utf-8")
            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync(source="manual_sync")

            state = store.load_state()
            state["tasks"] = {
                "completed": [
                    {
                        "id": "task_hist1",
                        "title": "Add unit tests for auth",
                        "summary": "Legacy completed task",
                        "completed_at": "2026-01-01T00:00:00Z",
                        "files": ["main.py"],
                        "agent_model": "unknown",
                        "provenance": PROVENANCE_VERIFIED,
                    }
                ],
                "current": {
                    "id": "task_hist2",
                    "title": "Maintain legacy cron",
                    "objective": "Legacy active task",
                    "stage": "implementation",
                    "started_at": "2026-01-01T01:00:00Z",
                    "updated_at": "2026-01-01T01:00:00Z",
                    "files_touched": [],
                    "notes": "",
                    "subtasks": [],
                    "provenance": PROVENANCE_VERIFIED,
                },
                "pending": [
                    {
                        "id": "task_hist3",
                        "title": "Refactor helper",
                        "priority": "medium",
                        "details": "",
                        "created_at": "2026-01-01T02:00:00Z",
                        "provenance": PROVENANCE_VERIFIED,
                    }
                ],
            }
            store.save_all(state, store.load_structure())
            store.initialize_or_sync(source="manual_sync")

            raw_disk = json.loads(store.state_path.read_text(encoding="utf-8"))
            self.assertNotIn("category", raw_disk["tasks"]["completed"][0])
            self.assertNotIn("category", raw_disk["tasks"]["current"])
            self.assertNotIn("category", raw_disk["tasks"]["pending"][0])

            prog = compute_overall_progress(raw_disk)
            self.assertEqual(prog["category_counts"]["unclassified"], 3)
            self.assertEqual(prog["category_counts"]["development"], 0)
            self.assertEqual(prog["category_counts"]["testing"], 0)
            self.assertEqual(prog["category_counts"]["maintenance"], 0)

    def test_empty_task_queue_and_overall_project_completion_accuracy(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync(source="manual_sync")

            state = store.load_state()
            structure = store.load_structure()
            prog = compute_overall_progress(state)
            self.assertFalse(prog["has_tasks"])
            self.assertIsNone(prog["percent"])
            self.assertEqual(prog["task_queue_label"], "No tasks recorded")
            self.assertIsNone(prog["overall_project_percent"])
            self.assertEqual(prog["overall_project_provenance"], PROVENANCE_UNKNOWN)

            handoff = render_handoff_markdown(state, structure)
            progress_md = render_progress_markdown(state, structure)
            briefing = render_session_briefing(state, structure)
            mcp_dash = dispatch_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {"name": "continuity_open_dashboard", "arguments": {"workspace_path": str(root)}},
                },
                data_root=self.data_root,
            )["result"]["content"][0]["text"]

            for output in (handoff, progress_md, briefing, mcp_dash):
                self.assertNotIn("0% (0/0 tasks)", output)
                self.assertNotIn("0/0 tasks", output)
                self.assertIn("No tasks recorded", output)
            self.assertIn("Overall Project Completion", briefing)
            self.assertIn("Overall Project Completion: UNKNOWN", mcp_dash)

            # 100% task queue completion MUST NOT derive overall project completion
            store.manage_task("start", title="Build module", category="development")
            store.manage_task("complete", summary="Built module")
            done_state = store.load_state()
            done_prog = compute_overall_progress(done_state)
            self.assertEqual(done_prog["percent"], 100)
            self.assertIsNone(done_prog["overall_project_percent"])
            self.assertEqual(done_prog["overall_project_provenance"], PROVENANCE_UNKNOWN)

            # Active objective without completion evidence stays UNKNOWN
            store.set_project_info(objectives=[{"title": "Deliver MVP", "status": "active"}])
            obj_active_prog = compute_overall_progress(store.load_state())
            self.assertIsNone(obj_active_prog["overall_project_percent"])
            self.assertEqual(obj_active_prog["overall_project_provenance"], PROVENANCE_UNKNOWN)

            # Synthetic completed objective with zero supporting evidence stays UNKNOWN
            empty_synthetic = {
                "tasks": {"completed": [], "current": None, "pending": []},
                "objectives": [{"title": "Finished claim", "status": "completed"}],
                "recent_files": [],
                "latest_checkpoint": None,
                "git": {},
            }
            synth_prog = compute_overall_progress(empty_synthetic)
            self.assertIsNone(synth_prog["overall_project_percent"])
            self.assertEqual(synth_prog["overall_project_provenance"], PROVENANCE_UNKNOWN)

            # Explicit objective + evidence produces verified overall completion
            store.set_project_info(
                objectives=[
                    {"title": "Core API", "status": "completed", "evidence": "Unit suite passing"},
                    {"title": "Packaging", "status": "active"},
                ]
            )
            ev_prog = compute_overall_progress(store.load_state())
            self.assertEqual(ev_prog["overall_project_percent"], 50)
            self.assertEqual(ev_prog["overall_project_provenance"], PROVENANCE_VERIFIED)
            self.assertEqual(ev_prog["completed_objectives"], 1)
            self.assertEqual(ev_prog["total_objectives"], 2)

    def test_mcp_and_cli_task_category_handling(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "svc.py").write_text("ok = True\n", encoding="utf-8")

            tools = dispatch_jsonrpc(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                data_root=self.data_root,
            )["result"]["tools"]
            task_tool = next(t for t in tools if t["name"] == "continuity_manage_task")
            self.assertEqual(
                task_tool["inputSchema"]["properties"]["category"]["enum"],
                ["development", "testing", "maintenance"],
            )

            # MCP call with category and omitted category
            resp = dispatch_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "continuity_manage_task",
                        "arguments": {"workspace_path": str(root), "action": "start", "title": "API route", "category": "development"},
                    },
                },
                data_root=self.data_root,
            )
            body = json.loads(resp["result"]["content"][0]["text"])
            self.assertEqual(body["current_task"]["category"], "development")

            resp_unclassified = dispatch_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "continuity_manage_task",
                        "arguments": {"workspace_path": str(root), "action": "add_pending", "title": "Ad-hoc item"},
                    },
                },
                data_root=self.data_root,
            )
            self.assertFalse(resp_unclassified["result"].get("isError", False))

            resp_invalid = dispatch_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "continuity_manage_task",
                        "arguments": {"workspace_path": str(root), "action": "add_pending", "title": "Bad", "category": "invalid_cat"},
                    },
                },
                data_root=self.data_root,
            )
            self.assertIn("error", resp_invalid)
            self.assertIn("Unsupported task category", resp_invalid["error"]["message"])

            # CLI calls with --category
            rc1 = cli.main(
                [
                    "--workspace",
                    str(root),
                    "--data-dir",
                    str(self.data_root),
                    "task",
                    "add_pending",
                    "--title",
                    "Upgrade deps",
                    "--category",
                    "maintenance",
                ]
            )
            rc2 = cli.main(
                [
                    "--workspace",
                    str(root),
                    "--data-dir",
                    str(self.data_root),
                    "task",
                    "add_pending",
                    "--title",
                    "Add regression tests",
                    "--category",
                    "testing",
                ]
            )
            self.assertEqual(rc1, 0)
            self.assertEqual(rc2, 0)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc3 = cli.main(["--workspace", str(root), "--data-dir", str(self.data_root), "status"])
            self.assertEqual(rc3, 0)
            status_obj = json.loads(buf.getvalue())
            counts = status_obj["progress"]["category_counts"]
            self.assertEqual(counts["development"], 1)
            self.assertEqual(counts["testing"], 1)
            self.assertEqual(counts["maintenance"], 1)
            self.assertEqual(counts["unclassified"], 1)

    def test_dashboard_and_markdown_render_mixed_categories_and_empty_queue(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "index.py").write_text("v = 1\n", encoding="utf-8")
            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync(source="manual_sync")

            empty_payload = store.get_dashboard_payload(workspace_source="selected_project")
            self.assertFalse(empty_payload["progress"]["has_tasks"])
            self.assertIsNone(empty_payload["progress"]["percent"])

            store.manage_task("start", title="Build core", category="development")
            store.manage_task("complete", summary="Core built")
            store.manage_task("add_pending", title="Run test suite", category="testing", priority="high")
            store.manage_task("add_pending", title="Clean cache", category="maintenance", priority="low")
            store.manage_task("start", title="Unclassified active")

            state = store.load_state()
            structure = store.load_structure()
            handoff = render_handoff_markdown(state, structure)
            progress_md = render_progress_markdown(state, structure)
            payload = store.get_dashboard_payload(workspace_source="selected_project")

            for doc in (handoff, progress_md):
                self.assertIn("`[development]`", doc)
                self.assertIn("`[testing]`", doc)
                self.assertIn("`[maintenance]`", doc)
                self.assertIn("`[unclassified]`", doc)
                self.assertIn("Development: `1` · Testing: `1` · Maintenance: `1` · Unclassified: `1`", doc)

            for marker in ("No tasks recorded", "Overall Project Completion", "overall-val", "tasks-cat-summary", "taskCatBadge"):
                self.assertIn(marker, DASHBOARD_HTML)

            node_exe = shutil.which("node")
            if node_exe:
                script_start = DASHBOARD_HTML.index("<script>") + len("<script>")
                script_end = DASHBOARD_HTML.index("</script>", script_start)
                dash_js = DASHBOARD_HTML[script_start:script_end]
                start_fn = dash_js.index("function taskCatBadge(rawCat)")
                end_fn = dash_js.index("}", dash_js.index("return '<span class=\"badge\">Unclassified</span>';", start_fn)) + 1
                fn_src = dash_js[start_fn:end_fn]
                out = subprocess.check_output(
                    [
                        node_exe,
                        "-e",
                        fn_src
                        + "\nconsole.log(JSON.stringify(["
                        "taskCatBadge('development'),"
                        "taskCatBadge('testing'),"
                        "taskCatBadge('maintenance'),"
                        "taskCatBadge(null),"
                        "taskCatBadge(undefined)"
                        "]));",
                    ],
                    text=True,
                )
                badges = json.loads(out)
                self.assertIn("Development", badges[0])
                self.assertIn("Testing", badges[1])
                self.assertIn("Maintenance", badges[2])
                self.assertIn("Unclassified", badges[3])
                self.assertIn("Unclassified", badges[4])


if __name__ == "__main__":
    unittest.main()
