"""Release-candidate regression tests for generic discovery, handoff completeness, UI data, concurrency, and MCP startup."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from adapters.antigravity.dashboard_html import DASHBOARD_HTML
from adapters.antigravity.mcp_server import dispatch_jsonrpc
from continuity_core.models import PROVENANCE_INFERRED, PROVENANCE_UNKNOWN, PROVENANCE_VERIFIED
from continuity_core.store import ContinuityStore, ProjectRegistry


class TestReleaseHardening(unittest.TestCase):
    def setUp(self) -> None:
        self._data_tmp = tempfile.TemporaryDirectory()
        self.data_root = Path(self._data_tmp.name)

    def tearDown(self) -> None:
        self._data_tmp.cleanup()

    def test_cpp_and_python_unittest_generic_discovery_without_hardcoding(self) -> None:
        with tempfile.TemporaryDirectory() as ws_cpp, tempfile.TemporaryDirectory() as ws_py:
            cpp_root = Path(ws_cpp)
            (cpp_root / "addressbook.cpp").write_text(
                "#include <iostream>\nvoid menu() {}\nint main() {\n  menu();\n  return 0;\n}\n",
                encoding="utf-8",
            )
            (cpp_root / "records.txt").write_text("alice,123\n", encoding="utf-8")

            cpp_store = ContinuityStore(cpp_root, data_root=self.data_root)
            cpp_store.initialize_or_sync(source="manual_sync")
            cpp_state = cpp_store.load_state()
            cpp_struct = cpp_store.load_structure()

            self.assertEqual(cpp_state["tech_stack"]["languages"], ["C++"])
            self.assertIn("addressbook.cpp", cpp_state["entry_points"])
            self.assertTrue(any(kf["path"] == "addressbook.cpp" for kf in cpp_state["key_files"]))
            self.assertIn("addressbook.cpp", cpp_struct["directories"]["."]["sample_files"])
            self.assertEqual(cpp_state["project"]["overview_provenance"], PROVENANCE_UNKNOWN)

            py_root = Path(ws_py)
            (py_root / "README.md").write_text(
                "# QueueRunner\n\nQueueRunner executes local background jobs.\n\n"
                "```bash\npython -m unittest discover -s tests\n```\n",
                encoding="utf-8",
            )
            (py_root / "pyproject.toml").write_text(
                '[project]\nname = "qrunner"\nversion = "0.1.0"\ndependencies = ["httpx>=0.27"]\n',
                encoding="utf-8",
            )
            (py_root / "worker.py").write_text(
                "def run_job():\n    return True\n\nif __name__ == '__main__':\n    run_job()\n",
                encoding="utf-8",
            )
            (py_root / "tests").mkdir()
            (py_root / "tests" / "test_worker.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): pass\n",
                encoding="utf-8",
            )

            py_store = ContinuityStore(py_root, data_root=self.data_root)
            py_store.initialize_or_sync(source="manual_sync")
            py_state = py_store.load_state()

            self.assertEqual(py_state["tech_stack"]["languages"], ["Python"])
            self.assertIn("worker.py", py_state["entry_points"])
            dep_names = {d["name"] for d in py_state["discovered_dependencies"]}
            self.assertIn("httpx", dep_names)
            cmds = {c["command"] for c in py_state["discovered_commands"]}
            self.assertTrue(any("unittest discover" in c for c in cmds))

    def test_handoff_14_sections_and_separated_progress_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "package.json").write_text(
                '{"name":"web-portal","description":"Web portal for scheduling.","scripts":{"test":"vitest"},"dependencies":{"react":"^19.0.0"}}',
                encoding="utf-8",
            )
            (root / "src").mkdir()
            (root / "src" / "index.tsx").write_text("export function App() { return null; }\n", encoding="utf-8")

            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync(source="manual_sync")
            handoff = store.handoff_path.read_text(encoding="utf-8")

            expected_sections = [
                "## Quick Resume Instructions (Read First)",
                "Provenance Legend:",
                "## Handoff Metadata",
                "Session Task Completion:",
                "Explicit Task Queue Progress:",
                "Overall Project Completion:",
                "`UNKNOWN`",
                "Codebase Footprint:",
                "## 1. Project Overview, Tech Stack & Commands",
                "Key Dependencies",
                "Key Source & Config Files",
                "`src/index.tsx`",
                "Documented Commands",
                "## 2. Completed Work",
                "## 3. Current Progress & Observed Session Activity",
                "## 4. Modified Files & Change Summaries",
                "## 5. Pending Work (Priority Order)",
                "## 6. Known Issues, Blockers & Attempted Solutions",
                "## 7. Technical Decisions & Constraints",
                "## 8. Relevant Folder Structure & Component Links",
                "## 9. Next Steps",
                "## 10. Known Tracking Limitations",
                "Confirm the next development objective with the user",
            ]
            for marker in expected_sections:
                self.assertIn(marker, handoff)

            payload = store.get_dashboard_payload(workspace_source="selected_project")
            self.assertIsNone(payload["progress"]["overall_project_percent"])
            self.assertEqual(payload["progress"]["overall_project_provenance"], PROVENANCE_UNKNOWN)
            self.assertTrue(any(kf["path"] == "src/index.tsx" for kf in payload["key_files"]))
            self.assertTrue(any(d["name"] == "react" for d in payload["discovered_dependencies"]))
            self.assertIn("proj-overview-text", DASHBOARD_HTML)
            self.assertIn("key-files-wrap", DASHBOARD_HTML)
            self.assertIn("Task Queue Progress", DASHBOARD_HTML)

    def test_concurrent_registry_and_store_writes_preserve_selection(self) -> None:
        with tempfile.TemporaryDirectory() as ws1, tempfile.TemporaryDirectory() as ws2:
            r1 = Path(ws1)
            r2 = Path(ws2)
            (r1 / "a.py").write_text("a = 1\n", encoding="utf-8")
            (r2 / "b.py").write_text("b = 2\n", encoding="utf-8")

            s1 = ContinuityStore(r1, data_root=self.data_root)
            s2 = ContinuityStore(r2, data_root=self.data_root)
            s1.initialize_or_sync(set_selected=True)
            s2.initialize_or_sync(set_selected=False)

            errors: list[Exception] = []

            def worker(store: ContinuityStore, count: int) -> None:
                try:
                    for _ in range(count):
                        store.initialize_or_sync(source="watcher", set_selected=False)
                except Exception as exc:
                    errors.append(exc)

            threads = [
                threading.Thread(target=worker, args=(s1, 6)),
                threading.Thread(target=worker, args=(s2, 6)),
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertEqual(errors, [])
            reg = ProjectRegistry(self.data_root)
            self.assertEqual(reg.get_selected_project_id(), s1.project_id)
            self.assertEqual(len(reg.list_projects()), 2)

    def test_mcp_stdio_handshake_sidebar_entrypoints_and_restart_persistence(self) -> None:
        for cfg_name in ("plugin.json", "mcp_config.json", "hooks.json"):
            data = json.loads((ROOT_DIR / cfg_name).read_text(encoding="utf-8"))
            self.assertIsInstance(data, dict)

        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "app.py").write_text("def run(): pass\n", encoding="utf-8")

            # Seed persistent state before spawning fresh MCP subprocess (simulates restart)
            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync(project_name="SidebarPersistApp", set_selected=True)
            store.manage_task(action="start", title="Verify sidebar persistence")
            store.record_decision(title="External store", rationale="Keep source clean")

            requests = "\n".join(
                [
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "initialize",
                            "params": {"protocolVersion": "2025-03-26", "capabilities": {}},
                        }
                    ),
                    json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}),
                    json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 3,
                            "method": "tools/call",
                            "params": {"name": "app_get_dashboard_data", "arguments": {}},
                        }
                    ),
                ]
            ) + "\n"

            proc = subprocess.run(
                [sys.executable, str(SRC_DIR / "mcp_server.py"), "--data-dir", str(self.data_root)],
                input=requests,
                text=True,
                capture_output=True,
                timeout=15,
                check=True,
            )
            responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
            self.assertEqual(len(responses), 3)  # notification yields no response
            tools = responses[1]["result"]["tools"]
            dash = next(t for t in tools if t["name"] == "continuity_open_dashboard")
            eps = dash["_meta"]["com.google.antigravity/ui"]["entrypoints"]
            self.assertEqual({e["type"] for e in eps}, {"aux_pane", "global"})

            dash_payload = responses[2]["result"]["structuredContent"]
            self.assertFalse(dash_payload["needs_workspace_selection"])
            self.assertEqual(dash_payload["project"]["name"], "SidebarPersistApp")
            self.assertEqual(dash_payload["tasks"]["current"]["title"], "Verify sidebar persistence")
            self.assertEqual(len(dash_payload["decisions"]), 1)
            self.assertTrue(responses[0]["result"]["capabilities"]["tools"]["listChanged"])
            self.assertEqual(responses[0]["result"]["serverInfo"]["version"], "2.2.0")

    def test_v22_startup_notification_version_alignment_and_handoff_details(self) -> None:
        plugin_meta = json.loads((ROOT_DIR / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(plugin_meta["version"], "2.2.0")

        for ui_marker in ("active-pill", "btn-copy-tab", "handoff-stats", "overview-decisions-list", "overview-stats-list"):
            self.assertIn(ui_marker, DASHBOARD_HTML)

        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "app.py").write_text("def run():\n    return True\n", encoding="utf-8")
            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync(project_name="HandoffPriorityApp", set_selected=True)
            store.set_project_info(objectives=["Ship reliable startup"])
            store.manage_task(action="add_pending", title="Low task", priority="low")
            store.manage_task(action="add_pending", title="Critical task", priority="critical")
            issue = store.record_issue(action="open", title="Port conflict", details="Port 8080 busy")
            store.record_issue(action="resolve", issue_id=issue["id"], resolution="Moved service to 8090")

            state = store.load_state()
            self.assertEqual(state["schema_version"], "2.2.0")
            handoff = store.handoff_path.read_text(encoding="utf-8")
            self.assertIn("Project Objectives", handoff)
            self.assertIn("Ship reliable startup", handoff)
            self.assertIn("Resolved Issues / Attempted Solutions", handoff)
            self.assertIn("Moved service to 8090", handoff)
            self.assertLess(handoff.index("[CRITICAL] Critical task"), handoff.index("[LOW] Low task"))

        # Verify exactly ONE notifications/tools/list_changed is emitted after notifications/initialized
        env = dict(os.environ)
        env["CONTINUITY_LIST_CHANGED_DELAY"] = "0.05"
        proc = subprocess.Popen(
            [sys.executable, str(SRC_DIR / "mcp_server.py"), "--data-dir", str(self.data_root), "--no-watcher"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2025-03-26", "capabilities": {}},
                }
            )
            + "\n"
        )
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}) + "\n")
        proc.stdin.flush()
        init_line = proc.stdout.readline()
        self.assertTrue(init_line.strip())
        notif_line = proc.stdout.readline()
        self.assertTrue(notif_line.strip())
        proc.stdin.close()
        rest_out, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0, err)
        msgs = [json.loads(line) for line in (init_line + notif_line + rest_out).splitlines() if line.strip()]
        list_changed_msgs = [m for m in msgs if m.get("method") == "notifications/tools/list_changed"]
        self.assertEqual(len(list_changed_msgs), 1)
