"""Regression tests for Patch 4: recovery integrity, output consistency, docs, and installer parity."""

from __future__ import annotations

import contextlib
import io
import json
import os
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
import hook_runner
from adapters.antigravity.hooks import (
    handle_post_tool_use,
    handle_pre_invocation,
    handle_session_start,
    handle_stop,
)
from adapters.antigravity.mcp_server import dispatch_jsonrpc
from continuity_core.models import PROVENANCE_INFERRED, PROVENANCE_UNKNOWN, PROVENANCE_VERIFIED
from continuity_core.renderer import (
    render_handoff_markdown,
    render_progress_markdown,
    render_session_briefing,
)
from continuity_core.store import ContinuityStore


class TestPatch4ReleaseReadiness(unittest.TestCase):
    def setUp(self) -> None:
        self._data_tmp = tempfile.TemporaryDirectory()
        self.data_root = Path(self._data_tmp.name)

    def tearDown(self) -> None:
        self._data_tmp.cleanup()

    def test_stale_file_tool_errors_resolve_while_genuine_blockers_stay_open(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            mod_file = root / "src" / "mod.py"
            mod_file.parent.mkdir(parents=True)
            mod_file.write_text("x = 1\n", encoding="utf-8")

            # Stale read_file failure + non-match edit_file failure + genuine pytest command error + agent blocker
            handle_post_tool_use(
                {
                    "conversationId": "conv-err",
                    "workspacePaths": [str(root)],
                    "toolCall": {"id": "r-err", "name": "read_file", "args": {"Path": str(mod_file)}},
                    "error": "Transient file read lock",
                },
                data_root=self.data_root,
            )
            handle_post_tool_use(
                {
                    "conversationId": "conv-err",
                    "workspacePaths": [str(root)],
                    "toolCall": {"id": "e-err", "name": "edit_file", "args": {"Path": str(mod_file)}},
                    "error": "UnicodeDecodeError: invalid byte sequence",
                },
                data_root=self.data_root,
            )
            handle_post_tool_use(
                {
                    "conversationId": "conv-err",
                    "workspacePaths": [str(root)],
                    "toolCall": {"id": "c-err", "name": "run_command", "args": {"CommandLine": "pytest"}},
                    "error": "AssertionError: test_api failed",
                },
                data_root=self.data_root,
            )
            store = ContinuityStore(root, data_root=self.data_root)
            store.record_issue(
                "open",
                title="Database migration deadlock",
                details="Schema lock blocks deploy",
                file_path="src/mod.py",
                source="agent",
                category="code",
            )

            # Successful read_file resolves read_file error ONLY (edit, command, agent stay open)
            handle_post_tool_use(
                {
                    "conversationId": "conv-err",
                    "workspacePaths": [str(root)],
                    "toolCall": {"id": "r-ok", "name": "read_file", "args": {"Path": str(mod_file)}},
                },
                data_root=self.data_root,
            )
            st_mid = store.load_state()
            by_src = {i["source"]: i["status"] for i in st_mid["errors_and_issues"]}
            self.assertEqual(by_src["hook:read_file"], "resolved")
            self.assertEqual(by_src["hook:edit_file"], "open")
            self.assertEqual(by_src["hook:run_command"], "open")
            self.assertEqual(by_src["agent"], "open")

            # Successful write/edit resolves prior edit_file error on same file, leaving genuine blockers open
            mod_file.write_text("x = 2\n", encoding="utf-8")
            handle_post_tool_use(
                {
                    "conversationId": "conv-err",
                    "workspacePaths": [str(root)],
                    "toolCall": {"id": "w-ok", "name": "write_file", "args": {"Path": str(mod_file)}},
                },
                data_root=self.data_root,
            )
            # Re-running run_command without hook error MUST NOT auto-close AssertionError test failure
            handle_post_tool_use(
                {
                    "conversationId": "conv-err",
                    "workspacePaths": [str(root)],
                    "toolCall": {"id": "c-ok", "name": "run_command", "args": {"CommandLine": "pytest"}},
                },
                data_root=self.data_root,
            )

            st_after = store.load_state()
            by_src_after = {i["source"]: i["status"] for i in st_after["errors_and_issues"]}
            self.assertEqual(by_src_after["hook:edit_file"], "resolved")
            self.assertEqual(by_src_after["hook:run_command"], "open")
            self.assertEqual(by_src_after["agent"], "open")
            self.assertEqual(st_after["development_stage"]["value"], "debugging")

    def test_in_flight_turn_and_tool_lifecycle_create_complete_and_crash_recover(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            work = root / "work.py"
            work.write_text("v = 1\n", encoding="utf-8")
            store = ContinuityStore(root, data_root=self.data_root)

            # 1. Normal PreInvocation -> PostToolUse -> PreInvocation -> Stop cleans IN_FLIGHT.json cleanly
            handle_session_start(
                {"conversationId": "conv-norm", "workspacePaths": [str(root)], "modelName": "gemini-4"},
                data_root=self.data_root,
            )
            pre1 = handle_pre_invocation(
                {"conversationId": "conv-norm", "workspacePaths": [str(root)], "lastUserInput": "Edit work.py"},
                data_root=self.data_root,
            )
            self.assertEqual(pre1, {})
            in_flight = store.load_in_flight()
            self.assertIsNotNone(in_flight)
            self.assertIn("conv-norm", in_flight["turns"])

            work.write_text("v = 2\n", encoding="utf-8")
            handle_post_tool_use(
                {
                    "conversationId": "conv-norm",
                    "workspacePaths": [str(root)],
                    "toolCall": {"id": "t-1", "name": "edit_file", "args": {"Path": str(work)}},
                },
                data_root=self.data_root,
            )
            # Same-turn second LLM invocation must NOT trigger false interruption
            pre2 = handle_pre_invocation(
                {"conversationId": "conv-norm", "workspacePaths": [str(root)]},
                data_root=self.data_root,
            )
            self.assertEqual(pre2, {})
            handle_stop(
                {"conversationId": "conv-norm", "workspacePaths": [str(root)], "terminationReason": "NO_TOOL_CALL"},
                data_root=self.data_root,
            )
            self.assertIsNone(store.load_in_flight())
            self.assertEqual(store.load_state()["interrupted_operations"], [])

            # 2. Mid-turn crash with sibling live turn + newer disk change -> SessionStart recovers cleanly
            handle_pre_invocation(
                {"conversationId": "conv-crash", "workspacePaths": [str(root)], "lastUserInput": "Add feature"},
                data_root=self.data_root,
            )
            handle_pre_invocation(
                {"conversationId": "conv-live", "workspacePaths": [str(root)], "lastUserInput": "Concurrent task"},
                data_root=self.data_root,
            )
            work.write_text("v = 3\n", encoding="utf-8")
            handle_post_tool_use(
                {
                    "conversationId": "conv-crash",
                    "workspacePaths": [str(root)],
                    "toolCall": {"id": "t-2", "name": "edit_file", "args": {"Path": str(work)}},
                },
                data_root=self.data_root,
            )
            # Unsaved/crashed edit & extra synced file happen before Stop runs
            extra = root / "extra.py"
            extra.write_text("extra = True\n", encoding="utf-8")
            st_before = work.stat()
            work.write_text("v = 4\n", encoding="utf-8")
            os.utime(work, ns=(st_before.st_atime_ns, st_before.st_mtime_ns + 2_000_000))

            res_rec = handle_session_start(
                {"conversationId": "conv-crash", "workspacePaths": [str(root)], "modelName": "gemini-4"},
                data_root=self.data_root,
            )
            briefing = res_rec["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("INTERRUPTED OPERATION", briefing)

            st_after = store.load_state()
            self.assertEqual(len(st_after["interrupted_operations"]), 1)
            int_op = st_after["interrupted_operations"][0]
            self.assertEqual(int_op["conversation_id"], "conv-crash")
            self.assertEqual(int_op["attribution_provenance"], PROVENANCE_VERIFIED)
            self.assertIn("extra.py", store.load_structure()["files"])
            # Sibling conv-live turn in IN_FLIGHT.json remains intact
            rem = store.load_in_flight()
            self.assertIsNotNone(rem)
            self.assertNotIn("conv-crash", rem.get("turns", {}))
            self.assertIn("conv-live", rem.get("turns", {}))

            # Clean up sibling turn then verify optional hook_runner pre_tool_use tool-level snapshot lifecycle
            handle_stop(
                {"conversationId": "conv-live", "workspacePaths": [str(root)], "terminationReason": "NO_TOOL_CALL"},
                data_root=self.data_root,
            )
            self.assertIsNone(store.load_in_flight())

            old_env = os.environ.get("CONTINUITY_DATA_DIR")
            os.environ["CONTINUITY_DATA_DIR"] = str(self.data_root)
            try:
                payload_bytes = json.dumps(
                    {
                        "conversationId": "conv-tool",
                        "workspacePaths": [str(root)],
                        "toolCall": {"id": "pt-1", "name": "write_file", "args": {"Path": str(work)}},
                    }
                ).encode("utf-8")
                old_stdin = sys.stdin
                sys.stdin = io.TextIOWrapper(io.BytesIO(payload_bytes), encoding="utf-8")
                try:
                    with contextlib.redirect_stdout(io.StringIO()):
                        hook_runner.main(["hook_runner.py", "pre_tool_use"])
                finally:
                    sys.stdin = old_stdin
            finally:
                if old_env is None:
                    os.environ.pop("CONTINUITY_DATA_DIR", None)
                else:
                    os.environ["CONTINUITY_DATA_DIR"] = old_env

            self.assertTrue(store.has_active_tool_in_flight())
            handle_session_start(
                {"conversationId": "conv-tool", "workspacePaths": [str(root)]},
                data_root=self.data_root,
            )
            self.assertFalse(store.has_active_tool_in_flight())
            self.assertIsNone(store.load_in_flight())

    def test_output_consistency_across_mcp_cli_dashboard_and_markdown_without_optional_files(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "only_script.py").write_text("print('ok')\n", encoding="utf-8")
            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync(source="manual_sync")

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["--workspace", str(root), "--data-dir", str(self.data_root), "status"])
            self.assertEqual(rc, 0)
            cli_status = json.loads(buf.getvalue())

            mcp_open = dispatch_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "continuity_open_dashboard", "arguments": {"workspace_path": str(root)}},
                },
                data_root=self.data_root,
            )
            mcp_text = mcp_open["result"]["content"][0]["text"]
            payload = mcp_open["result"]["structuredContent"]
            state = store.load_state()
            structure = store.load_structure()
            handoff = render_handoff_markdown(state, structure)
            progress_md = render_progress_markdown(state, structure)
            briefing = render_session_briefing(state, structure)

            # Consistent empty-queue, unknown-overall, zero-blocker reporting when Git/README/tasks are absent
            self.assertEqual(cli_status["open_blockers"], 0)
            self.assertEqual(cli_status["external_limits"], 0)
            self.assertEqual(cli_status["overview_provenance"], PROVENANCE_UNKNOWN)
            self.assertEqual(cli_status["progress"]["task_queue_label"], "No tasks recorded")
            self.assertIsNone(cli_status["progress"]["overall_project_percent"])
            self.assertEqual(cli_status["progress"]["overall_project_provenance"], PROVENANCE_UNKNOWN)
            self.assertFalse(payload["git"]["available"])

            for rendered in (mcp_text, handoff, progress_md, briefing):
                self.assertIn("No tasks recorded", rendered)
                self.assertNotIn("0% (0/0 tasks)", rendered)
                self.assertNotIn("**[BLOCKER]**", rendered)
                self.assertIn("UNKNOWN", rendered)

            # Task completion via MCP returns aligned progress while overall stays UNKNOWN without objectives
            task_resp = dispatch_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "continuity_manage_task", "arguments": {"workspace_path": str(root), "action": "complete", "title": "Init"}},
                },
                data_root=self.data_root,
            )
            task_json = json.loads(task_resp["result"]["content"][0]["text"])
            self.assertEqual(task_json["progress"]["percent"], 100)
            self.assertIsNone(task_json["progress"]["overall_project_percent"])

    def test_installer_safety_preserves_plugin_data_and_release_docs_complete(self) -> None:
        # Verify release docs and explicit licensing status (never invent an unapproved LICENSE)
        readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
        changelog = (ROOT_DIR / "CHANGELOG.md").read_text(encoding="utf-8")
        contributing = (ROOT_DIR / "CONTRIBUTING.md").read_text(encoding="utf-8")
        install_sh = (ROOT_DIR / "scripts" / "install.sh").read_text(encoding="utf-8")

        self.assertFalse((ROOT_DIR / "LICENSE").exists())
        self.assertIn("## License", readme)
        self.assertIn("PLUGIN_DATA", readme)
        self.assertIn("PreInvocation", readme)
        self.assertIn("2.2.0", changelog)
        self.assertIn("TemporaryDirectory", contributing)
        for sh_marker in ("CONTINUITY_INSTALL_DIR", "CONTINUITY_DATA_DIR", "python3", "mcp_config.json", "hooks.json", "RefreshMcpServers"):
            self.assertIn(sh_marker, install_sh)

        # Execute install.ps1 in isolated TempDirs with pre-existing sentinel user PLUGIN_DATA
        ps_exe = shutil.which("powershell") or shutil.which("pwsh")
        if ps_exe:
            with tempfile.TemporaryDirectory() as inst_tmp:
                inst_root = Path(inst_tmp) / "installed-plugin"
                data_root = Path(inst_tmp) / "plugin-data"
                proj_dir = data_root / "projects" / "sentinel-123"
                proj_dir.mkdir(parents=True)
                reg_sentinel = '{"selected_project_id": "sentinel-123", "projects": {"sentinel-123": {"id": "sentinel-123"}}}\n'
                state_sentinel = '{"project": {"name": "SentinelProj"}}\n'
                (data_root / "registry.json").write_text(reg_sentinel, encoding="utf-8")
                (proj_dir / "STATE.json").write_text(state_sentinel, encoding="utf-8")

                env = dict(os.environ)
                env["CONTINUITY_INSTALL_DIR"] = str(inst_root)
                env["CONTINUITY_DATA_DIR"] = str(data_root)
                env.pop("ANTIGRAVITY_LS_ADDRESS", None)
                env.pop("ANTIGRAVITY_CSRF_TOKEN", None)

                proc = subprocess.run(
                    [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT_DIR / "scripts" / "install.ps1")],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=30,
                    check=True,
                )
                self.assertIn("MCP stdio & sidebar entrypoint smoke OK", proc.stdout)
                self.assertEqual((data_root / "registry.json").read_text(encoding="utf-8"), reg_sentinel)
                self.assertEqual((proj_dir / "STATE.json").read_text(encoding="utf-8"), state_sentinel)
                self.assertFalse((inst_root / ".continuity").exists())
                installed_mcp = json.loads((inst_root / "mcp_config.json").read_text(encoding="utf-8"))
                self.assertTrue(Path(installed_mcp["mcpServers"]["continuity"]["command"]).exists())

    def test_audit_payload_robustness_and_external_read_error_suppression(self) -> None:
        from adapters.antigravity.hooks import resolve_workspace_root

        # Empty/malformed hook payloads must fail safely without throwing
        for fn in (handle_session_start, handle_pre_invocation, handle_post_tool_use, handle_stop):
            self.assertEqual(fn({}, data_root=self.data_root), {})

        with tempfile.TemporaryDirectory() as ws, tempfile.TemporaryDirectory() as outside_ws:
            root = Path(ws)
            outside_file = Path(outside_ws) / "missing_outside.log"
            inside_file = root / "app.py"
            inside_file.write_text("print('hi')\n", encoding="utf-8")

            # Singular & alternative workspace keys should resolve
            for payload_key in ("workspacePath", "workspace_path", "projectRoot", "workspaceFolder"):
                self.assertEqual(resolve_workspace_root({payload_key: str(root)}), root.resolve())
            self.assertEqual(resolve_workspace_root({"workspaceFolders": [{"uri": str(root)}]}), root.resolve())

            # UTF-8 BOM JSON dispatched via hook_runner.main creates IN_FLIGHT.json and Stop cleans it
            old_env = os.environ.get("CONTINUITY_DATA_DIR")
            old_stdin = sys.stdin
            os.environ["CONTINUITY_DATA_DIR"] = str(self.data_root)
            try:
                bom_pre = (
                    "\ufeff"
                    + json.dumps({"conversationId": "conv-bom", "workspacePath": str(root), "lastUserInput": "Run checks"})
                ).encode("utf-8")
                sys.stdin = io.TextIOWrapper(io.BytesIO(bom_pre), encoding="utf-8")
                self.assertEqual(hook_runner.main(["hook_runner.py", "pre_invocation"]), 0)

                store = ContinuityStore(root, data_root=self.data_root)
                inflight = store.load_in_flight()
                self.assertIsNotNone(inflight)
                self.assertIn("conv-bom", inflight.get("turns", {}))

                # Out-of-workspace read_file error must NOT become a codebase blocker
                handle_post_tool_use(
                    {
                        "conversationId": "conv-bom",
                        "workspacePaths": [str(root)],
                        "toolCall": {"id": "r-ext", "name": "read_file", "args": {"Path": str(outside_file)}},
                        "error": "File does not exist",
                    },
                    data_root=self.data_root,
                )
                self.assertEqual(store.load_state()["errors_and_issues"], [])

                # PostToolUse for a workspace command records active tool info even when PreInvocation didn't create conv-cmd
                handle_post_tool_use(
                    {
                        "conversationId": "conv-cmd",
                        "workspacePaths": [str(root)],
                        "toolCall": {"id": "c-1", "name": "run_command", "args": {"CommandLine": "pytest -q"}},
                        "error": "Tests failed with 1 assertion",
                    },
                    data_root=self.data_root,
                )
                inflight_cmd = store.load_in_flight()
                self.assertIsNotNone(inflight_cmd)
                self.assertEqual(inflight_cmd["turns"]["conv-cmd"]["tool_name"], "agent_turn")
                self.assertEqual(inflight_cmd["turns"]["conv-cmd"]["last_tool"], "run_command")
                self.assertEqual(inflight_cmd["turns"]["conv-cmd"]["command"], "pytest -q")
                self.assertEqual(len(store.load_state()["errors_and_issues"]), 1)

                # Stop cleans IN_FLIGHT.json entries cleanly
                handle_stop({"conversationId": "conv-bom", "workspacePaths": [str(root)]}, data_root=self.data_root)
                handle_stop({"conversationId": "conv-cmd", "workspacePaths": [str(root)]}, data_root=self.data_root)
                self.assertIsNone(store.load_in_flight())
            finally:
                sys.stdin = old_stdin
                if old_env is None:
                    os.environ.pop("CONTINUITY_DATA_DIR", None)
                else:
                    os.environ["CONTINUITY_DATA_DIR"] = old_env

    def test_audit_handoff_freshness_no_stale_disk_cache_and_complete_sections(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            src_file = root / "service.py"
            src_file.write_text("def run():\n    return True\n", encoding="utf-8")
            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync(source="manual_sync")
            handle_session_start({"conversationId": "conv-a", "workspacePaths": [str(root)], "modelName": "gemini-4"}, data_root=self.data_root)
            handle_session_start({"conversationId": "conv-live", "workspacePaths": [str(root)], "modelName": "gemini-4"}, data_root=self.data_root)

            store.manage_task(
                "start",
                title="Done task",
                objective="Ship auth",
                category="development",
                files=["service.py"],
                conversation_id="conv-a",
            )
            store.manage_task("complete", title="Done task", summary="Auth shipped.", conversation_id="conv-a")
            store.manage_task(
                "start",
                title="Verify endpoints",
                objective="Run pytest",
                category="testing",
                conversation_id="conv-a",
            )
            store.manage_task("add_pending", title="Rotate certs", priority="low", category="maintenance")
            store.record_decision("Use SQLite WAL", "Prevent lock contention", files=["service.py"], conversation_id="conv-a")
            store.record_issue("open", title="Null token crash", details="401 on empty header", file_path="service.py", source="agent")
            store.record_issue("open", title="Model quota exceeded", details="Host capacity limit", source="antigravity:host", category="external_limit")

            # Record an interrupted turn with command & a second live concurrent turn in IN_FLIGHT.json
            store.begin_in_flight_turn("conv-crash", conversation_id="conv-crash")
            store.update_in_flight_turn_tool("conv-crash", tool_name="run_command", command="pytest -q", conversation_id="conv-crash")
            store.reconcile_interrupted_operation(reason="session_end_without_stop", rec_key="conv-crash")
            store.begin_in_flight_turn("conv-live", conversation_id="conv-live")

            # Write stale disk HANDOFF.md & PROGRESS.md sentinels to confirm live getters NEVER serve stale caches
            store.handoff_path.write_text("STALE_DISK_HANDOFF_DO_NOT_SERVE\n", encoding="utf-8")
            store.progress_path.write_text("STALE_DISK_PROGRESS_DO_NOT_SERVE\n", encoding="utf-8")

            dash_handoff = store.get_dashboard_payload()["handoff_markdown"]
            exported_path = store.export_handoff(root / "EXPORTED_HANDOFF.md")
            exported_handoff = exported_path.read_text(encoding="utf-8")
            mcp_resp = dispatch_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 9,
                    "method": "tools/call",
                    "params": {"name": "continuity_get_handoff", "arguments": {"workspace_path": str(root)}},
                },
                data_root=self.data_root,
            )
            mcp_handoff = mcp_resp["result"]["content"][0]["text"]

            cli_handoff_buf = io.StringIO()
            with contextlib.redirect_stdout(cli_handoff_buf):
                self.assertEqual(cli.main(["--workspace", str(root), "--data-dir", str(self.data_root), "handoff"]), 0)
            cli_handoff = cli_handoff_buf.getvalue()

            cli_progress_buf = io.StringIO()
            with contextlib.redirect_stdout(cli_progress_buf):
                self.assertEqual(cli.main(["--workspace", str(root), "--data-dir", str(self.data_root), "progress"]), 0)
            self.assertNotIn("STALE_DISK_PROGRESS_DO_NOT_SERVE", cli_progress_buf.getvalue())

            for rendered in (dash_handoff, exported_handoff, mcp_handoff, cli_handoff):
                self.assertNotIn("STALE_DISK_HANDOFF_DO_NOT_SERVE", rendered)
                self.assertIn("Done task", rendered)
                self.assertIn("Verify endpoints", rendered)
                self.assertIn("Rotate certs", rendered)
                self.assertIn("Use SQLite WAL", rendered)
                self.assertIn("Null token crash", rendered)
                self.assertIn("Model quota exceeded", rendered)
                self.assertIn("External / Host Limits", rendered)
                self.assertIn("Active / Unclosed In-Flight Work", rendered)
                self.assertIn("[IN-FLIGHT — DO NOT TREAT AS COMPLETE]", rendered)
                self.assertIn("Session Recovery & Background Command Status", rendered)
                self.assertIn("[SESSION INTERRUPTED — COMMAND STATUS UNVERIFIED]", rendered)
                self.assertIn("Command: `pytest -q`", rendered)
                self.assertIn("`conv-crash`", rendered)
                self.assertIn("Concurrent / Recent Sessions", rendered)
                self.assertIn("Recent Recorded Events", rendered)

    def test_handoff_accuracy_validation_tasks_external_infra_and_quota_history(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            app_cpp = root / "app.cpp"
            app_cpp.write_text("int main() { return 0; }\n", encoding="utf-8")
            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync(source="manual_sync")

            with store.transaction():
                state = store.load_state()
                structure = store.load_structure()
                # Legacy 11 completed validation tasks without category field (must stay unclassified on disk)
                state["tasks"]["completed"] = [
                    {
                        "id": f"task_{i}",
                        "title": f"Create test_file_{i}.txt test file",
                        "summary": "Created temporary test file and verified.",
                        "files": ["patch_test.txt" if i % 2 else f"continuity_{i}.txt"],
                        "provenance": PROVENANCE_VERIFIED,
                    }
                    for i in range(11)
                ]
                state["tasks"]["current"] = None
                state["tasks"]["pending"] = []
                state["recent_files"] = [
                    {
                        "path": "patch_test.txt",
                        "action": "deleted",
                        "timestamp": "2026-12-16T05:03:20+00:00",
                        "provenance": PROVENANCE_VERIFIED,
                        "transient_in_session": True,
                    }
                ]
                # Historical legacy instructions.md read error stored as category="code" + historical 429 countdown
                ext_instr_path = "C:/Users/example/.gemini/antigravity/mcp/agent-continuity_continuity/instructions.md"
                state["errors_and_issues"] = [
                    {
                        "id": "err_instr",
                        "title": f"Tool error in `read_file` ({ext_instr_path})",
                        "details": "file does not exist",
                        "source": "hook:read_file",
                        "category": "code",
                        "file_path": ext_instr_path,
                        "status": "open",
                        "timestamp": "2026-12-08T04:37:50+00:00",
                        "provenance": PROVENANCE_VERIFIED,
                    },
                    {
                        "id": "err_quota",
                        "title": "Session stopped with limit/server error (QUOTA_EXHAUSTED)",
                        "details": "RESOURCE_EXHAUSTED (code 429): Individual quota reached. Resets in 167h25m16s.",
                        "source": "hook:Stop",
                        "category": "external_limit",
                        "file_path": "",
                        "status": "open",
                        "timestamp": "2026-12-16T04:17:52+00:00",
                        "provenance": PROVENANCE_VERIFIED,
                    },
                ]
                state["agent_session"]["last_termination_reason"] = ""
                state["agent_session"]["conversation_id"] = "conv-cur"
                state["agent_session"]["last_activity_summary"] = "Checkpoint `cp_ver1`: Turn-end verified state"
                state["agent_session"]["last_handoff_from"] = {
                    "conversation_id": "conv-cur",
                    "model": "gemini-4",
                    "ended_at": "2026-12-16T05:08:07+00:00",
                    "last_substantive_prompt": "Run Sleep check",
                    "last_activity": "Ran command: `Start-Sleep -Seconds 60`",
                }
                state["latest_checkpoint"] = {
                    "id": "cp_ver1",
                    "label": "Turn-end verified state",
                    "timestamp": "2026-12-16T05:08:07+00:00",
                    "active_task": None,
                    "provenance": PROVENANCE_VERIFIED,
                }
                state["last_command_run"] = {
                    "command": "Start-Sleep -Seconds 60",
                    "status": "ok",
                    "timestamp": "2026-12-16T05:07:51+00:00",
                    "provenance": PROVENANCE_INFERRED,
                }
                store.save_all(state, structure)

            # Sync after saving: stage must NOT stay 'debugging' without genuine codebase blockers
            store.initialize_or_sync(source="manual_sync")
            persisted = store.load_state()
            self.assertNotIn("category", persisted["tasks"]["completed"][0])
            self.assertNotEqual(persisted["development_stage"]["value"], "debugging")

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(cli.main(["--workspace", str(root), "--data-dir", str(self.data_root), "status"]), 0)
            cli_status = json.loads(buf.getvalue())
            self.assertEqual(cli_status["open_blockers"], 0)
            self.assertEqual(cli_status["external_limits"], 1)
            self.assertEqual(cli_status["external_integration_issues"], 1)

            payload = store.get_dashboard_payload()
            by_id = {iss["id"]: iss["category"] for iss in payload["errors_and_issues"]}
            self.assertEqual(by_id["err_instr"], "external_integration")
            self.assertEqual(by_id["err_quota"], "external_limit")

            handoff = payload["handoff_markdown"]
            progress_md = render_progress_markdown(persisted, store.load_structure())
            briefing = render_session_briefing(persisted, store.load_structure())

            # 1. Task completion vs overall project completion separation & stored vs inferred consistency
            self.assertIn("task queue only, not application completion", handoff)
            self.assertIn("stored categories: Development `0`, Testing `0`, Maintenance `0`, Unclassified `11`", handoff)
            self.assertIn("Stored Task Categories [VERIFIED]:** Development: `0` · Testing: `0` · Maintenance: `0` · Unclassified: `11`", handoff)
            self.assertIn("Inferred Display Task Classification:", handoff)
            self.assertIn("Inferred Display Classification & Scope", handoff)
            self.assertIn("`0` explicit `development` tasks recorded", handoff)
            self.assertIn("Overall Project Completion:** `UNKNOWN`", handoff)
            self.assertIn("[unclassified]", handoff)

            # Stage without substantive app edits must be UNKNOWN with separate INFERRED observation
            self.assertEqual(persisted["development_stage"]["value"], "UNKNOWN")
            self.assertEqual(persisted["development_stage"]["provenance"], PROVENANCE_UNKNOWN)
            self.assertIn("Development Stage:** `UNKNOWN` [UNKNOWN]", handoff)
            self.assertIn("Development Stage Observation:** No substantive application development", handoff)

            # 2. Plugin/MCP instructions.md read error separated as external integration, NOT project code blocker
            self.assertIn("No unresolved project source-code errors or blockers", handoff)
            self.assertNotIn("**[BLOCKER]** Tool error in `read_file`", handoff)
            self.assertIn("External / Plugin Integration Issues", handoff)
            self.assertIn("instructions.md", handoff)
            self.assertIn("2026-12-08T04:37:50+00:00", handoff)
            self.assertIn("EXTERNAL PLUGIN/MCP ISSUES", briefing)

            # 3. Historical quota countdown is annotated cleanly (never presented as currently valid)
            for doc in (handoff, progress_md, briefing):
                self.assertIn("historical countdown recorded at", doc.lower())
                self.assertIn("not a current remaining-time estimate", doc.lower())
                self.assertNotIn(": Individual quota reached. Resets in 167h25m16s", doc)

            # 4 & 5. Current vs Previous Session & Provenance accuracy
            self.assertIn("Stop / Handoff Reason:** `ACTIVE / MANUAL_HANDOFF` [INFERRED]", handoff)
            self.assertIn("Current Active Task (Explicit Active Task):** _None recorded", handoff)
            self.assertIn("Previous Session Request *(same conversation prior turn)*", handoff)
            self.assertIn("Last Observed Activity", handoff)
            self.assertIn("Last Verified Checkpoint", handoff)
            self.assertIn("cp_ver1", handoff)
            self.assertIn("historical execution only — not an active task", handoff)

    def test_task_category_consistency_stage_unknown_and_timestamp_separation(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "main.cpp").write_text("int main() { return 0; }\n", encoding="utf-8")
            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync(source="manual_sync")

            # Simulate legacy state: cached heuristic 'implementation' stage, 2 unclassified test tasks,
            # 1 explicit 'testing' task, distinct checkpoint vs sync timestamps
            with store.transaction():
                st = store.load_state()
                struct = store.load_structure()
                st["development_stage"] = {"value": "implementation", "provenance": PROVENANCE_INFERRED, "source": "heuristic"}
                st["tasks"]["completed"] = [
                    {"id": "t1", "title": "Create continuity.txt test file", "files": ["continuity.txt"], "provenance": PROVENANCE_VERIFIED},
                    {"id": "t2", "title": "Verify build harness", "category": "testing", "provenance": PROVENANCE_VERIFIED},
                ]
                st["agent_session"]["last_sync_at"] = "2026-12-16T05:08:22+00:00"
                st["agent_session"]["last_activity_summary"] = "Checkpoint `cp_ver2`: Turn-end verified state"
                st["recent_activities"] = [
                    {
                        "id": "act_1",
                        "timestamp": "2026-12-16T05:08:07+00:00",
                        "event_type": "checkpoint",
                        "summary": "Checkpoint `cp_ver2`: Turn-end verified state",
                        "provenance": PROVENANCE_VERIFIED,
                    }
                ]
                st["latest_checkpoint"] = {
                    "id": "cp_ver2",
                    "label": "Turn-end verified state",
                    "timestamp": "2026-12-16T05:08:07+00:00",
                    "active_task": None,
                    "provenance": PROVENANCE_VERIFIED,
                }
                _write_st = st
                store.save_all(_write_st, struct)

            # Read-only rendering must NOT mutate stored categories & must report UNKNOWN stage
            reloaded = store.load_state()
            actual_sync_ts = reloaded["agent_session"]["last_sync_at"]
            self.assertNotEqual(actual_sync_ts, "2026-12-16T05:08:07+00:00")
            self.assertNotIn("category", reloaded["tasks"]["completed"][0])
            self.assertEqual(reloaded["tasks"]["completed"][1]["category"], "testing")

            payload = store.get_dashboard_payload()
            handoff = payload["handoff_markdown"]
            self.assertEqual(payload["development_stage"], "UNKNOWN")
            self.assertEqual(payload["development_stage_provenance"], PROVENANCE_UNKNOWN)

            # Task Category Consistency: stored counts match across metadata & Section 2
            self.assertIn("stored categories: Development `0`, Testing `1`, Maintenance `0`, Unclassified `1`", handoff)
            self.assertIn("Stored Task Categories [VERIFIED]:** Development: `0` · Testing: `1` · Maintenance: `0` · Unclassified: `1`", handoff)
            self.assertIn("`1` of `1` stored `unclassified` task(s) (plus `1` stored `testing` task(s))", handoff)
            self.assertNotIn("Testing/Validation:", handoff)

            # Timestamp Provenance: distinct sync vs checkpoint timestamps & no sync->checkpoint implication
            self.assertIn(f"Last Synchronized (Metadata Sync Timestamp):** `{actual_sync_ts}`", handoff)
            self.assertIn("does not create or verify a checkpoint", handoff)
            self.assertIn("Latest Checkpoint (Explicit Snapshot Timestamp):** `cp_ver2` (`Turn-end verified state`, created `2026-12-16T05:08:07+00:00`", handoff)
            self.assertIn("Last Observed Activity [VERIFIED]:** Checkpoint `cp_ver2`: Turn-end verified state (event recorded @ `2026-12-16T05:08:07+00:00`)", handoff)
            self.assertNotIn(f"Turn-end verified state @ `{actual_sync_ts}`", handoff)

    def test_abrupt_session_exit_command_lifecycle_states(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "script.py").write_text("print('ok')\n", encoding="utf-8")
            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync(source="manual_sync")

            # 1. Agent turn starts, command runs in background, Antigravity closes forcefully (no Stop hook)
            handle_pre_invocation(
                {"conversationId": "conv-bg", "workspacePaths": [str(root)], "lastUserInput": "Run Start-Sleep"},
                data_root=self.data_root,
            )
            store.update_in_flight_turn_tool(
                "conv-bg",
                tool_name="run_command",
                command="Start-Sleep -Seconds 60",
                conversation_id="conv-bg",
            )

            # Reopen Antigravity -> SessionStart reconciles abrupt exit WITHOUT marking command interrupted/completed
            ss_res = handle_session_start(
                {"conversationId": "conv-bg", "workspacePaths": [str(root)], "modelName": "gemini-4"},
                data_root=self.data_root,
            )
            briefing_1 = ss_res["injectSteps"][0]["systemMessage"]["systemMessage"]
            st1 = store.load_state()
            op1 = st1["interrupted_operations"][-1]
            self.assertEqual(op1["status"], "session_ended_command_unverified")
            self.assertEqual(op1["command_status"], "unverified")
            self.assertEqual(op1["command_provenance"], PROVENANCE_UNKNOWN)
            self.assertEqual(op1["conversation_id"], "conv-bg")
            self.assertEqual(op1["attribution_provenance"], PROVENANCE_VERIFIED)
            self.assertIn("COMMAND UNVERIFIED", briefing_1)

            handoff_1 = store.get_dashboard_payload()["handoff_markdown"]
            self.assertIn("[SESSION INTERRUPTED — COMMAND STATUS UNVERIFIED]", handoff_1)
            self.assertNotIn("[INTERRUPTED — UNFINISHED]", handoff_1)
            self.assertNotIn("[COMPLETED AFTER SESSION EXIT]", handoff_1)

            # 2. Observed still-running background status event preserves running state honestly
            still_rec = store.reconcile_post_session_command(
                command="Start-Sleep -Seconds 60",
                conversation_id="conv-bg",
                still_running=True,
            )
            self.assertIsNotNone(still_rec)
            self.assertEqual(still_rec["status"], "command_still_running")
            self.assertEqual(still_rec["command_status"], "running_after_session_exit")
            handoff_2 = store.get_dashboard_payload()["handoff_markdown"]
            self.assertIn("[SESSION ENDED — COMMAND STILL RUNNING]", handoff_2)
            self.assertIn("completion/exit: [UNKNOWN]", handoff_2)

            # 3. Background command completes after Antigravity reopened -> PostToolUse transitions cleanly
            handle_post_tool_use(
                {
                    "conversationId": "conv-bg",
                    "workspacePaths": [str(root)],
                    "toolCall": {"id": "cmd-done", "name": "run_command", "args": {"CommandLine": "Start-Sleep -Seconds 60"}},
                },
                data_root=self.data_root,
            )
            st3 = store.load_state()
            op3 = st3["interrupted_operations"][-1]
            self.assertEqual(op3["status"], "command_completed_after_session_end")
            self.assertEqual(op3["command_status"], "completed_without_hook_error")
            self.assertFalse(op3["exit_verified"])
            self.assertEqual(op3["conversation_id"], "conv-bg")
            self.assertTrue(bool(op3["completed_at"]))
            handoff_3 = store.get_dashboard_payload()["handoff_markdown"]
            self.assertIn("[COMPLETED AFTER SESSION EXIT]", handoff_3)
            self.assertIn("Start-Sleep -Seconds 60", handoff_3)

            # 4. Separate command genuinely fails after session exit -> marks command_failed and updates last_command_run
            handle_pre_invocation(
                {"conversationId": "conv-fail", "workspacePaths": [str(root)], "lastUserInput": "Run tests"},
                data_root=self.data_root,
            )
            handle_session_start(
                {"conversationId": "conv-fail", "workspacePaths": [str(root)], "modelName": "gemini-4"},
                data_root=self.data_root,
            )
            handle_post_tool_use(
                {
                    "conversationId": "conv-fail",
                    "workspacePaths": [str(root)],
                    "toolCall": {"id": "cmd-err", "name": "run_command", "args": {"CommandLine": "pytest -q"}},
                    "error": "Process terminated with exit code 1",
                },
                data_root=self.data_root,
            )
            st4 = store.load_state()
            op4 = st4["interrupted_operations"][-1]
            self.assertEqual(op4["status"], "command_failed")
            self.assertEqual(op4["command_status"], "failed")
            self.assertEqual(op4["command"], "pytest -q")
            self.assertEqual(st4["last_command_run"]["status"], "failed")
            self.assertIn("[COMMAND FAILED AFTER SESSION EXIT]", store.get_dashboard_payload()["handoff_markdown"])

    def test_hook_records_external_mcp_instructions_read_error_as_external_integration(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "main.py").write_text("print(1)\n", encoding="utf-8")
            mcp_instr = "C:/Users/example/.gemini/antigravity/mcp/my_server/instructions.md"
            handle_post_tool_use(
                {
                    "conversationId": "conv-mcp",
                    "workspacePaths": [str(root)],
                    "toolCall": {"id": "r-mcp", "name": "read_file", "args": {"Path": mcp_instr}},
                    "error": "file does not exist",
                },
                data_root=self.data_root,
            )
            store = ContinuityStore(root, data_root=self.data_root)
            issues = store.load_state()["errors_and_issues"]
            self.assertEqual(len(issues), 1)
            self.assertEqual(issues[0]["category"], "external_integration")
            self.assertEqual(issues[0]["provenance"], PROVENANCE_VERIFIED)
            self.assertIn("instructions.md", issues[0]["file_path"])
            self.assertNotIn("OPEN BLOCKERS", render_session_briefing(store.load_state(), store.load_structure()))

    def test_session_start_reconciles_stale_agent_turn_across_conversations(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "main.py").write_text("print(1)\n", encoding="utf-8")
            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync(source="manual_sync")

            # Seed an older completed historical command turn including Stop (must NOT bleed into next turn)
            handle_post_tool_use(
                {
                    "conversationId": "fb8b0feb-stale",
                    "workspacePaths": [str(root)],
                    "toolCall": {"id": "old-cmd", "name": "run_command", "args": {"CommandLine": "Start-Sleep -Seconds 180"}},
                },
                data_root=self.data_root,
            )
            handle_stop(
                {"conversationId": "fb8b0feb-stale", "workspacePaths": [str(root)], "terminationReason": "NO_TOOL_CALL"},
                data_root=self.data_root,
            )

            # Seed a stale unclosed agent_turn (empty command & last_tool) + an active fresh sibling turn
            handle_pre_invocation(
                {"conversationId": "fb8b0feb-stale", "workspacePaths": [str(root)], "lastUserInput": "Run timer"},
                data_root=self.data_root,
            )
            handle_pre_invocation(
                {"conversationId": "conv-active-sibling", "workspacePaths": [str(root)], "lastUserInput": "Other tab"},
                data_root=self.data_root,
            )
            stale_ts = "2025-01-01T00:00:00+00:00"
            in_flight_cur = store.load_in_flight()
            self.assertIsNotNone(in_flight_cur)
            in_flight_cur["turns"]["fb8b0feb-stale"]["started_at"] = stale_ts
            in_flight_cur["turns"]["fb8b0feb-stale"]["updated_at"] = stale_ts
            store._write_or_unlink_in_flight(in_flight_cur)

            # Reopen in a NEW conversation -> reconciles stale turn, preserves active sibling & attribution
            handle_session_start(
                {"conversationId": "conv-reopened", "workspacePaths": [str(root)], "modelName": "gemini-4"},
                data_root=self.data_root,
            )

            remaining = store.load_in_flight()
            self.assertIsNotNone(remaining)
            self.assertNotIn("fb8b0feb-stale", remaining.get("turns", {}))
            self.assertIn("conv-active-sibling", remaining.get("turns", {}))

            state_after = store.load_state()
            self.assertEqual(len(state_after["interrupted_operations"]), 1)
            op = state_after["interrupted_operations"][0]
            self.assertEqual(op["tool_name"], "agent_turn")
            self.assertEqual(op["command"], "")
            self.assertEqual(op["status"], "session_ended_command_unverified")
            self.assertEqual(op["command_status"], "unverified")
            self.assertEqual(op["command_provenance"], PROVENANCE_UNKNOWN)
            self.assertEqual(op["conversation_id"], "fb8b0feb-stale")
            self.assertEqual(op["attribution_provenance"], PROVENANCE_VERIFIED)
            self.assertEqual(
                state_after["sessions_by_id"]["fb8b0feb-stale"].get("last_termination_reason"),
                "SESSION_INTERRUPTED_COMMAND_PENDING",
            )
            self.assertEqual(state_after["sessions_by_id"]["conv-reopened"].get("last_termination_reason", ""), "")

            activity_lines = [
                json.loads(ln)
                for ln in store.activity_path.read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            rec_events = [a for a in activity_lines if a.get("event_type") == "session_interrupted"]
            self.assertEqual(len(rec_events), 1)
            self.assertEqual(rec_events[0]["conversation_id"], "fb8b0feb-stale")


if __name__ == "__main__":
    unittest.main()
