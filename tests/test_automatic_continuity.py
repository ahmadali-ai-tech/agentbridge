"""Regression tests for Automatic Sync, Cross-Agent Handoff/Recovery, and Self-Contained Handoffs."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from adapters.antigravity.dashboard_html import DASHBOARD_HTML
from adapters.antigravity.hooks import (
    handle_post_tool_use,
    handle_pre_invocation,
    handle_session_start,
    handle_stop,
)
from adapters.antigravity.mcp_server import dispatch_jsonrpc
import hook_runner
from continuity_core.store import ContinuityStore, ProjectRegistry, _interprocess_lock
from continuity_core.watcher import WorkspaceWatcher


class TestAutomaticContinuity(unittest.TestCase):
    def setUp(self) -> None:
        self._ws_tmp = tempfile.TemporaryDirectory()
        self._data_tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._ws_tmp.name)
        self.data_root = Path(self._data_tmp.name)
        (self.root / "app.py").write_text("def main():\n    return 1\n", encoding="utf-8")
        self._old_data_env = os.environ.get("CONTINUITY_DATA_DIR")
        os.environ["CONTINUITY_DATA_DIR"] = str(self.data_root)

    def tearDown(self) -> None:
        if self._old_data_env is None:
            os.environ.pop("CONTINUITY_DATA_DIR", None)
        else:
            os.environ["CONTINUITY_DATA_DIR"] = self._old_data_env
        self._ws_tmp.cleanup()
        self._data_tmp.cleanup()

    def test_phase1_interprocess_lock_raises_on_timeout(self) -> None:
        import subprocess

        lock_file = self.data_root / ".test.lock"
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        src_dir = Path(__file__).resolve().parents[1] / "src"
        holder = subprocess.Popen(
            [
                sys.executable,
                "-c",
                (
                    f"import sys, time\nsys.path.insert(0, {str(src_dir)!r})\n"
                    "from pathlib import Path\nfrom continuity_core.store import _interprocess_lock\n"
                    f"with _interprocess_lock(Path({str(lock_file)!r}), timeout_seconds=5.0):\n"
                    "    print('LOCKED', flush=True)\n"
                    "    time.sleep(2.0)\n"
                ),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            assert holder.stdout is not None
            ready = holder.stdout.readline().strip()
            err_msg = "" if ready == "LOCKED" else (holder.stderr.read() if holder.stderr else "")
            self.assertEqual(ready, "LOCKED", err_msg)
            with self.assertRaises(TimeoutError):
                with _interprocess_lock(lock_file, timeout_seconds=0.05):
                    pass
        finally:
            if holder.poll() is None:
                holder.kill()
            holder.wait(timeout=5)
            if holder.stdout:
                holder.stdout.close()
            if holder.stderr:
                holder.stderr.close()

    def test_phase1_concurrent_task_and_sync_preserves_state(self) -> None:
        store = ContinuityStore(self.root, data_root=self.data_root)
        store.initialize_or_sync(project_name="ConcurrentApp", set_selected=True)
        errors: list[Exception] = []

        def sync_worker() -> None:
            try:
                for i in range(6):
                    (self.root / f"mod_{i}.py").write_text(f"VAL = {i}\n", encoding="utf-8")
                    store.initialize_or_sync(source="filesystem_watcher", skip_save_if_unchanged=True)
            except Exception as exc:
                errors.append(exc)

        def task_worker() -> None:
            try:
                for i in range(4):
                    store.manage_task(action="start", title=f"Task {i}")
                    store.manage_task(action="complete", title=f"Task {i}", summary=f"Done {i}")
            except Exception as exc:
                errors.append(exc)

        t1 = threading.Thread(target=sync_worker)
        t2 = threading.Thread(target=task_worker)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        self.assertEqual(errors, [])
        state = store.load_state()
        self.assertEqual(len(state["tasks"]["completed"]), 4)

    def test_phase1_multi_workspace_watcher_without_hijacking_selection(self) -> None:
        with tempfile.TemporaryDirectory() as ws_b:
            root_b = Path(ws_b)
            (root_b / "b.py").write_text("B = 1\n", encoding="utf-8")

            store_a = ContinuityStore(self.root, data_root=self.data_root)
            store_a.initialize_or_sync(project_name="ProjA", set_selected=True)
            handle_session_start(
                {"conversationId": "conv-b", "workspacePaths": [str(root_b)], "modelName": "gemini-4"}
            )

            # Edit unselected but recently active Project B
            (root_b / "b_extra.py").write_text("B2 = 2\n", encoding="utf-8")
            watcher = WorkspaceWatcher(data_root=self.data_root)
            self.assertTrue(watcher.run_once())

            store_b = ContinuityStore(root_b, data_root=self.data_root)
            self.assertEqual(store_b.load_structure()["stats"]["total_files"], 2)
            self.assertEqual(ProjectRegistry(self.data_root).get_selected_project_id(), store_a.project_id)

    def test_phase1_dashboard_auto_sync_on_stale_read(self) -> None:
        store = ContinuityStore(self.root, data_root=self.data_root)
        store.initialize_or_sync(project_name="AutoDashApp", set_selected=True)

        # Simulate stale sync timestamp + new file written outside hooks
        import json as _json

        state = store.load_state()
        state["agent_session"]["last_sync_at"] = "2020-01-01T00:00:00+00:00"
        store.state_path.write_text(_json.dumps(state, indent=2), encoding="utf-8")
        (self.root / "new_feature.py").write_text("def feat(): return 42\n", encoding="utf-8")

        resp = dispatch_jsonrpc(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "app_get_dashboard_data", "arguments": {}}}
        )
        sc = resp["result"]["structuredContent"]
        self.assertEqual(sc["structure_stats"]["total_files"], 2)
        self.assertTrue(any(rf["path"] == "new_feature.py" for rf in sc["recent_files"]))

    def test_phase1_iframe_auto_refresh_polling_present(self) -> None:
        self.assertIn("pollInFlight", DASHBOARD_HTML)
        self.assertIn("computeStateSig", DASHBOARD_HTML)

    def test_phase1_post_tool_use_deduplicates_identical_step(self) -> None:
        payload = {
            "conversationId": "conv-dup",
            "workspacePaths": [str(self.root)],
            "modelName": "gemini-4",
            "stepIdx": 7,
            "toolCall": {"id": "call-7", "name": "read_file", "args": {"Path": str(self.root / "app.py")}},
        }
        handle_session_start({"conversationId": "conv-dup", "workspacePaths": [str(self.root)], "modelName": "gemini-4"})
        handle_post_tool_use(payload)
        handle_post_tool_use(payload)

        state = ContinuityStore(self.root, data_root=self.data_root).load_state()
        reads = [a for a in state["recent_activities"] if a.get("event_type") == "file_read"]
        self.assertEqual(len(reads), 1)

    def test_phase2_quota_429_and_same_conversation_recovery_no_duplicate(self) -> None:
        handle_session_start(
            {
                "conversationId": "conv-q",
                "workspacePaths": [str(self.root)],
                "modelName": "gemini-4",
                "lastUserInput": "Refactor auth tokens",
            }
        )
        # First turn PreInvocation saves prompt and does not duplicate SessionStart briefing
        pre1 = handle_pre_invocation(
            {
                "conversationId": "conv-q",
                "workspacePaths": [str(self.root)],
                "modelName": "gemini-4",
                "lastUserInput": "Implement token refresh",
            }
        )
        self.assertEqual(pre1, {})

        # Model stops due to quota 429; repeated identical Stop error deduplicates
        err = "RESOURCE_EXHAUSTED (code 429): Individual quota reached."
        for _ in range(2):
            handle_stop(
                {
                    "conversationId": "conv-q",
                    "workspacePaths": [str(self.root)],
                    "modelName": "gemini-4",
                    "terminationReason": "NO_TOOL_CALL",
                    "error": err,
                }
            )
        state = ContinuityStore(self.root, data_root=self.data_root).load_state()
        self.assertEqual(state["agent_session"]["last_termination_reason"], "QUOTA_EXHAUSTED")
        self.assertEqual(len(state["errors_and_issues"]), 1)
        self.assertEqual(state["errors_and_issues"][0]["category"], "external_limit")
        self.assertEqual(state["errors_and_issues"][0]["occurrences"], 2)

        # User retries in the SAME conversation -> PreInvocation injects recovery once
        pre_rec = handle_pre_invocation(
            {
                "conversationId": "conv-q",
                "workspacePaths": [str(self.root)],
                "modelName": "claude-4",
                "lastUserInput": "Please continue",
            }
        )
        self.assertIn("injectSteps", pre_rec)
        msg = pre_rec["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("AUTOMATIC RECOVERY", msg)
        self.assertIn("QUOTA_EXHAUSTED", msg)

        # Subsequent PreInvocation in same turn does not repeat recovery injection
        pre_next = handle_pre_invocation(
            {
                "conversationId": "conv-q",
                "workspacePaths": [str(self.root)],
                "modelName": "claude-4",
                "lastUserInput": "Please continue",
            }
        )
        self.assertEqual(pre_next, {})

    def test_phase2_new_conversation_preserves_prev_prompt_and_ignores_pasted_handoff(self) -> None:
        handle_session_start(
            {
                "conversationId": "conv-1",
                "workspacePaths": [str(self.root)],
                "modelName": "gemini-4",
                "lastUserInput": "Build cache invalidation",
            }
        )
        handle_stop(
            {
                "conversationId": "conv-1",
                "workspacePaths": [str(self.root)],
                "modelName": "gemini-4",
                "terminationReason": "ERROR",
                "error": "503 Service Unavailable",
            }
        )
        # New conversation pastes a HANDOFF.md document as prompt
        handle_session_start(
            {
                "conversationId": "conv-2",
                "workspacePaths": [str(self.root)],
                "modelName": "gpt-5",
                "lastUserInput": "# Agent Handoff Document — Project\n\n## Quick Resume",
            }
        )
        state = ContinuityStore(self.root, data_root=self.data_root).load_state()
        self.assertEqual(state["agent_session"]["last_substantive_prompt"], "Build cache invalidation")
        self.assertEqual(state["agent_session"]["last_handoff_from"]["last_substantive_prompt"], "Build cache invalidation")
        self.assertEqual(state["agent_session"]["last_handoff_from"]["termination_reason"], "SERVER_OR_MODEL_UNAVAILABLE")

    def test_phase2_concurrent_conversations_isolated_and_external_reads_ignored(self) -> None:
        handle_session_start(
            {"conversationId": "conv-a", "workspacePaths": [str(self.root)], "modelName": "gemini-4"}
        )
        scratch_a = self.root / "scratch_a.txt"
        scratch_a.write_text("temp\n", encoding="utf-8")
        handle_post_tool_use(
            {
                "conversationId": "conv-a",
                "workspacePaths": [str(self.root)],
                "modelName": "gemini-4",
                "toolCall": {"id": "a1", "name": "write_file", "args": {"Path": str(scratch_a)}},
            }
        )
        # Parallel conversation B starts and reads an external schema file outside workspace
        handle_session_start(
            {"conversationId": "conv-b", "workspacePaths": [str(self.root)], "modelName": "claude-4"}
        )
        ext_file = self.data_root / "external_schema.json"
        ext_file.write_text("{}\n", encoding="utf-8")
        handle_post_tool_use(
            {
                "conversationId": "conv-b",
                "workspacePaths": [str(self.root)],
                "modelName": "claude-4",
                "toolCall": {"id": "b1", "name": "read_file", "args": {"Path": str(ext_file)}},
            }
        )
        # Switch back to conv-a and delete scratch_a -> still recognized as transient for conv-a
        scratch_a.unlink()
        handle_post_tool_use(
            {
                "conversationId": "conv-a",
                "workspacePaths": [str(self.root)],
                "modelName": "gemini-4",
                "toolCall": {"id": "a2", "name": "delete_file", "args": {"Path": str(scratch_a)}},
            }
        )
        state = ContinuityStore(self.root, data_root=self.data_root).load_state()
        self.assertNotIn(str(ext_file), state["agent_session"].get("files_accessed", []))
        rf_a = next(rf for rf in state["recent_files"] if rf["path"] == "scratch_a.txt")
        self.assertTrue(rf_a["transient_in_session"])

    def test_phase2_utf8_stdin_and_hooks_json_never_bypass_permissions(self) -> None:
        import io
        import json as _json

        hooks_cfg = _json.loads((Path(__file__).resolve().parents[1] / "hooks.json").read_text(encoding="utf-8"))
        tracker_cfg = hooks_cfg["agent-continuity-tracker"]
        self.assertNotIn("PreToolUse", tracker_cfg)
        self.assertIn("PreInvocation", tracker_cfg)

        payload_bytes = _json.dumps(
            {
                "conversationId": "conv-utf8",
                "workspacePaths": [str(self.root)],
                "modelName": "gemini-4",
                "lastUserInput": "AgentBridge 2.2 — UTF-8 check",
            },
            ensure_ascii=False,
        ).encode("utf-8")
        fake_stdin = io.TextIOWrapper(io.BytesIO(payload_bytes), encoding="cp1252")
        old_stdin = sys.stdin
        sys.stdin = fake_stdin
        try:
            hook_runner.main(["hook_runner.py", "session_start"])
        finally:
            sys.stdin = old_stdin

        state = ContinuityStore(self.root, data_root=self.data_root).load_state()
        self.assertEqual(state["agent_session"]["last_substantive_prompt"], "AgentBridge 2.2 — UTF-8 check")

    def test_phase2_edit_error_superseded_only_when_same_file_written(self) -> None:
        target = self.root / "app.py"
        handle_post_tool_use(
            {
                "conversationId": "conv-e",
                "workspacePaths": [str(self.root)],
                "toolCall": {"id": "e1", "name": "edit_file", "args": {"Path": str(target)}},
                "error": "target content not found in the file",
            }
        )
        handle_post_tool_use(
            {
                "conversationId": "conv-e",
                "workspacePaths": [str(self.root)],
                "toolCall": {"id": "e2", "name": "run_command", "args": {"CommandLine": "pytest"}},
                "error": "AssertionError: test_fail",
            }
        )
        target.write_text("def main():\n    return 2\n", encoding="utf-8")
        handle_post_tool_use(
            {
                "conversationId": "conv-e",
                "workspacePaths": [str(self.root)],
                "toolCall": {"id": "e3", "name": "edit_file", "args": {"Path": str(target)}},
            }
        )
        issues = ContinuityStore(self.root, data_root=self.data_root).load_state()["errors_and_issues"]
        edit_iss = next(i for i in issues if "edit_file" in i["title"])
        cmd_iss = next(i for i in issues if "run_command" in i["title"])
        self.assertEqual(edit_iss["status"], "resolved")
        self.assertEqual(cmd_iss["status"], "open")

    def test_phase3_handoff_accuracy_tech_stack_deleted_next_steps_and_verification(self) -> None:
        (self.root / ".env.example").write_text("API_KEY=changeme\n", encoding="utf-8")
        (self.root / "startup.log").write_text("boot ok\n", encoding="utf-8")
        (self.root / "README.md").write_text(
            "# Demo\n\nDemo service description.\n\n```powershell\n.\\scripts\\install.ps1\npython src/cli.py --open\n```\n",
            encoding="utf-8",
        )
        (self.root / "pyproject.toml").write_text(
            '[project]\nname = "demo"\ndependencies = ["fastapi", "pytest"]\n',
            encoding="utf-8",
        )
        (self.root / "main.cpp").write_text("int main() { return 0; }\n", encoding="utf-8")
        temp_file = self.root / "CONTINUITY_TEST.TXT"
        temp_file.write_text("scratch\n", encoding="utf-8")

        handle_session_start(
            {
                "conversationId": "conv-p3a",
                "workspacePaths": [str(self.root)],
                "modelName": "gemini-4",
                "lastUserInput": "Set up API",
            }
        )
        # Delete scratch file in a DIFFERENT conversation -> lifecycle evidence marks transient
        temp_file.unlink()
        handle_session_start(
            {"conversationId": "conv-p3b", "workspacePaths": [str(self.root)], "modelName": "gemini-4"}
        )
        # Run command without hook error, then edit app.py -> verification marked STALE & unverified exit code
        handle_post_tool_use(
            {
                "conversationId": "conv-p3b",
                "workspacePaths": [str(self.root)],
                "toolCall": {"id": "c1", "name": "run_command", "args": {"CommandLine": "pytest"}},
            }
        )
        import time as _time

        _time.sleep(1.1)
        (self.root / "app.py").write_text("def main():\n    return 99\n", encoding="utf-8")
        handle_post_tool_use(
            {
                "conversationId": "conv-p3b",
                "workspacePaths": [str(self.root)],
                "toolCall": {"id": "w1", "name": "edit_file", "args": {"Path": str(self.root / "app.py")}},
            }
        )
        # Quota error on Stop does NOT force debugging stage or codebase Next Step
        handle_stop(
            {
                "conversationId": "conv-p3b",
                "workspacePaths": [str(self.root)],
                "modelName": "gemini-4",
                "terminationReason": "NO_TOOL_CALL",
                "error": "RESOURCE_EXHAUSTED (code 429)",
            }
        )

        store = ContinuityStore(self.root, data_root=self.data_root)
        state = store.load_state()
        structure = store.load_structure()
        handoff = store.handoff_path.read_text(encoding="utf-8")

        self.assertNotIn("EXAMPLE", state["tech_stack"]["languages"])
        self.assertNotIn("pytest", state["tech_stack"]["frameworks"])
        self.assertIn("pytest", state["tech_stack"]["tools"])
        self.assertNotIn("startup.log", structure["files"])
        self.assertIn("main", structure["files"]["main.cpp"]["symbols"])
        cmds = {c["command"] for c in state["discovered_commands"]}
        self.assertIn(".\\scripts\\install.ps1", cmds)
        self.assertIn("python src/cli.py --open", cmds)
        self.assertNotEqual(state["development_stage"]["value"], "debugging")
        self.assertNotIn("Start at: `CONTINUITY_TEST.TXT`", handoff)
        self.assertIn("exit code unverified", handoff)
        self.assertIn("STALE", handoff)
        self.assertIn("Previous Session Request", handoff)
        self.assertIn("Never treat **Pending Work** or **Next Steps** as completed", handoff)

    def test_patch1_legacy_quota_and_host_model_errors_not_treated_as_blockers(self) -> None:
        from continuity_core.renderer import (
            render_handoff_markdown,
            render_progress_markdown,
            render_session_briefing,
        )

        (self.root / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
        store = ContinuityStore(self.root, data_root=self.data_root)
        store.initialize_or_sync(source="test_init")

        # Inject historical/legacy STATE.json records matching real pre-patch data (never rewriting on disk)
        state = store.load_state()
        state["errors_and_issues"] = [
            {
                "id": "err_legacy429",
                "title": "Session stopped with error (ERROR)",
                "details": "RESOURCE_EXHAUSTED (code 429)",
                "source": "hook:Stop",
                "category": None,
                "file_path": "",
                "status": "open",
                "resolution": "",
                "timestamp": "2026-12-16T00:00:00Z",
                "resolved_at": "",
                "provenance": "verified",
            },
            {
                "id": "err_hostmodel",
                "title": "Session stopped with error (ERROR)",
                "details": "generating and executing: unknown model key MODEL_PLACEHOLDER_M525: model not found",
                "source": "hook:Stop",
                "category": "code",
                "file_path": "",
                "status": "open",
                "resolution": "",
                "timestamp": "2026-12-16T00:01:00Z",
                "resolved_at": "",
                "provenance": "verified",
            },
        ]
        structure = store.load_structure()
        store.save_all(state, structure)
        store.initialize_or_sync(source="manual_sync")

        reloaded = store.load_state()
        reloaded_struct = store.load_structure()
        # Historical legacy category=None on disk stays untouched; stage/renders classify read-time
        self.assertIsNone(reloaded["errors_and_issues"][0]["category"])
        self.assertNotEqual(reloaded["development_stage"]["value"], "debugging")

        handoff_md = render_handoff_markdown(reloaded, reloaded_struct)
        progress_md = render_progress_markdown(reloaded, reloaded_struct)
        briefing = render_session_briefing(reloaded, reloaded_struct)
        dash = store.get_dashboard_payload()

        self.assertNotIn("**[BLOCKER]**", handoff_md)
        self.assertIn("**[EXTERNAL LIMIT]**", handoff_md)
        self.assertNotIn("- **[OPEN]**", progress_md)
        self.assertIn("- **[EXTERNAL LIMIT]**", progress_md)
        self.assertNotIn("OPEN BLOCKERS", briefing)
        self.assertIn("EXTERNAL LIMIT / SERVER NOTE", briefing)
        self.assertNotIn("Investigate and resolve open issue:", briefing)
        self.assertTrue(all(iss["category"] == "external_limit" for iss in dash["errors_and_issues"]))

        # Live Stop hook classifies host model-not-found as SERVER_OR_MODEL_UNAVAILABLE / external_limit
        handle_stop(
            {
                "conversationId": "conv-m525",
                "workspacePaths": [str(self.root)],
                "modelName": "gemini-4",
                "terminationReason": "ERROR",
                "error": "unknown model key MODEL_PLACEHOLDER_M999: model not found",
            }
        )
        post_stop_state = store.load_state()
        self.assertEqual(
            post_stop_state["agent_session"]["last_handoff_from"]["termination_reason"],
            "SERVER_OR_MODEL_UNAVAILABLE",
        )
        self.assertEqual(post_stop_state["errors_and_issues"][-1]["category"], "external_limit")

        # Explicit agent code issue mentioning "429" stays a real code blocker
        store.record_issue(
            "open",
            title="Fix 429 retry backoff bug",
            details="HTTP 429 handler drops Retry-After header",
            file_path="app.py",
            source="agent",
            category="code",
        )
        store.initialize_or_sync(source="manual_sync")
        with_blocker = store.load_state()
        self.assertEqual(with_blocker["development_stage"]["value"], "debugging")
        self.assertIn("**[BLOCKER]** Fix 429 retry backoff bug", render_handoff_markdown(with_blocker, store.load_structure()))

    def test_patch1_pre_invocation_recovery_preserves_synced_state_and_empty_conv_id(self) -> None:
        (self.root / "app.py").write_text("def a():\n    return 1\n", encoding="utf-8")
        # SessionStart & Stop with empty conversationId -> normalized to "_default"
        handle_session_start({"conversationId": "", "workspacePaths": [str(self.root)], "modelName": "gemini-4"})
        handle_stop(
            {
                "conversationId": "",
                "workspacePaths": [str(self.root)],
                "modelName": "gemini-4",
                "terminationReason": "ERROR",
                "error": "RESOURCE_EXHAUSTED (code 429)",
            }
        )
        store = ContinuityStore(self.root, data_root=self.data_root)
        after_stop = store.load_state()
        self.assertIn("_default", after_stop["sessions_by_id"])
        self.assertEqual(after_stop["sessions_by_id"]["_default"]["pending_recovery"]["reason"], "QUOTA_EXHAUSTED")

        # Create a new file on disk between turns; PreInvocation recovery sync must NOT overwrite it
        (self.root / "new_feature.py").write_text("def feat():\n    return 42\n", encoding="utf-8")
        res = handle_pre_invocation(
            {
                "conversationId": "",
                "workspacePaths": [str(self.root)],
                "modelName": "claude-4",
                "lastUserInput": "Continue after quota",
            }
        )
        self.assertIn("injectSteps", res)
        injected_text = res["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("QUOTA_EXHAUSTED", injected_text)
        self.assertIn("new_feature.py", injected_text)
        self.assertNotIn("OPEN BLOCKERS", injected_text)

        after_pre = store.load_state()
        after_struct = store.load_structure()
        self.assertNotIn("pending_recovery", after_pre["sessions_by_id"]["_default"])
        self.assertIn("new_feature.py", after_struct["files"])
        self.assertTrue(any(rf["path"] == "new_feature.py" for rf in after_pre["recent_files"]))

        # Empty conversationId on SessionStart also clears pending_recovery consistently
        handle_stop(
            {
                "conversationId": "",
                "workspacePaths": [str(self.root)],
                "modelName": "claude-4",
                "terminationReason": "ERROR",
                "error": "RESOURCE_EXHAUSTED (code 429)",
            }
        )
        handle_session_start({"conversationId": "", "workspacePaths": [str(self.root)], "modelName": "claude-4"})
        after_restart = store.load_state()
        self.assertNotIn("pending_recovery", after_restart["sessions_by_id"]["_default"])


if __name__ == "__main__":
    unittest.main()
