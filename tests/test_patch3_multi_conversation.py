"""Regression tests for Patch 3: multi-conversation concurrency, locking, attribution, and isolation."""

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

from adapters.antigravity.hooks import (
    handle_post_tool_use,
    handle_pre_invocation,
    handle_session_start,
    handle_stop,
)
from continuity_core.models import PROVENANCE_UNKNOWN, PROVENANCE_VERIFIED
from continuity_core.renderer import render_handoff_markdown, render_progress_markdown
from continuity_core.store import ContinuityStore, _interprocess_lock


class TestPatch3MultiConversationReliability(unittest.TestCase):
    def setUp(self) -> None:
        self._data_tmp = tempfile.TemporaryDirectory()
        self.data_root = Path(self._data_tmp.name)

    def tearDown(self) -> None:
        self._data_tmp.cleanup()

    def test_concurrent_thread_and_process_updates_no_lost_updates(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "base.py").write_text("base = 0\n", encoding="utf-8")
            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync(project_name="SharedConcurrentRepo")

            errors: list[Exception] = []

            def conv_worker(conv_id: str, idx_prefix: str) -> None:
                try:
                    for i in range(4):
                        fp = root / f"{idx_prefix}_{i}.py"
                        fp.write_text(f"val = {i}\n", encoding="utf-8")
                        handle_post_tool_use(
                            {
                                "conversationId": conv_id,
                                "workspacePaths": [str(root)],
                                "modelName": "gemini-4" if conv_id == "conv-t1" else "claude-4",
                                "toolCall": {"id": f"{conv_id}-{i}", "name": "write_file", "args": {"Path": str(fp)}},
                            },
                            data_root=self.data_root,
                        )
                        store.record_decision(
                            f"Decision {idx_prefix}-{i}",
                            f"Rationale {idx_prefix}-{i}",
                            conversation_id=conv_id,
                        )
                except Exception as exc:
                    errors.append(exc)

            def watcher_worker() -> None:
                try:
                    for _ in range(4):
                        store.initialize_or_sync(source="watcher", skip_save_if_unchanged=True)
                except Exception as exc:
                    errors.append(exc)

            threads = [
                threading.Thread(target=conv_worker, args=("conv-t1", "a")),
                threading.Thread(target=conv_worker, args=("conv-t2", "b")),
                threading.Thread(target=watcher_worker),
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errors, [])

            state = store.load_state()
            structure = store.load_structure()
            dec_titles = {d["title"] for d in state["decisions"]}
            for i in range(4):
                self.assertIn(f"Decision a-{i}", dec_titles)
                self.assertIn(f"Decision b-{i}", dec_titles)
                self.assertIn(f"a_{i}.py", structure["files"])
                self.assertIn(f"b_{i}.py", structure["files"])
            self.assertIn("conv-t1", state["sessions_by_id"])
            self.assertIn("conv-t2", state["sessions_by_id"])

            # Cross-process concurrent hook_runner calls
            runner = SRC_DIR / "hook_runner.py"
            env = dict(os.environ)
            env["CONTINUITY_DATA_DIR"] = str(self.data_root)
            procs = []
            for p_conv in ("conv-proc-1", "conv-proc-2"):
                payload = json.dumps(
                    {
                        "conversationId": p_conv,
                        "workspacePaths": [str(root)],
                        "modelName": "gemini-4",
                        "lastUserInput": f"Work in {p_conv}",
                    }
                ).encode("utf-8")
                proc = subprocess.Popen(
                    [sys.executable, str(runner), "session_start"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=env,
                )
                procs.append((proc, payload))

            for proc, payload in procs:
                out, err = proc.communicate(input=payload, timeout=15)
                self.assertEqual(proc.returncode, 0, err.decode("utf-8", errors="replace"))
                self.assertIn("injectSteps", json.loads(out.decode("utf-8")))

            final_state = store.load_state()
            self.assertIn("conv-proc-1", final_state["sessions_by_id"])
            self.assertIn("conv-proc-2", final_state["sessions_by_id"])

    def test_session_isolation_with_shared_project_info(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            api_file = root / "api.py"
            css_file = root / "styles.css"
            api_file.write_text("def endpoint():\n    return 1\n", encoding="utf-8")
            css_file.write_text("body { color: black; }\n", encoding="utf-8")

            handle_session_start(
                {
                    "conversationId": "conv-a",
                    "workspacePaths": [str(root)],
                    "modelName": "gemini-4",
                    "lastUserInput": "Build backend API",
                },
                data_root=self.data_root,
            )
            handle_post_tool_use(
                {
                    "conversationId": "conv-a",
                    "workspacePaths": [str(root)],
                    "modelName": "gemini-4",
                    "toolCall": {"id": "r-a1", "name": "read_file", "args": {"Path": str(api_file)}},
                },
                data_root=self.data_root,
            )
            handle_session_start(
                {
                    "conversationId": "conv-b",
                    "workspacePaths": [str(root)],
                    "modelName": "claude-4",
                    "lastUserInput": "Fix CSS layout",
                },
                data_root=self.data_root,
            )
            handle_post_tool_use(
                {
                    "conversationId": "conv-b",
                    "workspacePaths": [str(root)],
                    "modelName": "claude-4",
                    "toolCall": {"id": "r-b1", "name": "read_file", "args": {"Path": str(css_file)}},
                },
                data_root=self.data_root,
            )

            # Interleaving back to active conv-a must not trigger spurious switch recovery or overwrite conv-b
            pre_a = handle_pre_invocation(
                {
                    "conversationId": "conv-a",
                    "workspacePaths": [str(root)],
                },
                data_root=self.data_root,
            )
            self.assertEqual(pre_a, {})

            store = ContinuityStore(root, data_root=self.data_root)
            store.set_project_info(overview="Shared platform codebase.")
            state = store.load_state()

            rec_a = state["sessions_by_id"]["conv-a"]
            rec_b = state["sessions_by_id"]["conv-b"]
            self.assertEqual(rec_a["model"], "gemini-4")
            self.assertEqual(rec_a["last_substantive_prompt"], "Build backend API")
            self.assertEqual(rec_a["files_accessed"], ["api.py"])
            self.assertEqual(rec_b["model"], "claude-4")
            self.assertEqual(rec_b["last_substantive_prompt"], "Fix CSS layout")
            self.assertEqual(rec_b["files_accessed"], ["styles.css"])
            self.assertEqual(state["project"]["overview"], "Shared platform codebase.")

            # Updating conv-a prompt later updates only conv-a while keeping conv-b isolated
            handle_pre_invocation(
                {
                    "conversationId": "conv-a",
                    "workspacePaths": [str(root)],
                    "lastUserInput": "Continue backend work",
                },
                data_root=self.data_root,
            )
            after_prompt = store.load_state()
            self.assertEqual(after_prompt["sessions_by_id"]["conv-a"]["last_substantive_prompt"], "Continue backend work")
            self.assertEqual(after_prompt["sessions_by_id"]["conv-b"]["last_substantive_prompt"], "Fix CSS layout")

    def test_file_change_and_event_attribution_and_unknown_watcher_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            f_a = root / "feature_a.py"
            f_b = root / "feature_b.py"
            f_ext = root / "external_edit.py"
            f_a.write_text("a = 1\n", encoding="utf-8")

            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync(project_name="AttrRepo")
            store.manage_task("start", title="Conv-A Feature", conversation_id="conv-a")

            handle_session_start(
                {"conversationId": "conv-a", "workspacePaths": [str(root)], "modelName": "gemini-4"},
                data_root=self.data_root,
            )
            f_a.write_text("a = 2\n", encoding="utf-8")
            handle_post_tool_use(
                {
                    "conversationId": "conv-a",
                    "workspacePaths": [str(root)],
                    "modelName": "gemini-4",
                    "toolCall": {"id": "w-a1", "name": "write_file", "args": {"Path": str(f_a)}},
                },
                data_root=self.data_root,
            )

            # Another conversation edits f_b -> must NOT attach f_b to conv-a's active task
            f_b.write_text("b = 1\n", encoding="utf-8")
            handle_post_tool_use(
                {
                    "conversationId": "conv-b",
                    "workspacePaths": [str(root)],
                    "modelName": "claude-4",
                    "toolCall": {"id": "w-b1", "name": "write_file", "args": {"Path": str(f_b)}},
                },
                data_root=self.data_root,
            )

            # Background watcher detects an unattributed disk edit -> MUST mark attribution unknown
            f_ext.write_text("ext = 99\n", encoding="utf-8")
            store.initialize_or_sync(source="watcher")

            state = store.load_state()
            by_path = {rf["path"]: rf for rf in state["recent_files"]}
            self.assertEqual(by_path["feature_a.py"]["conversation_id"], "conv-a")
            self.assertEqual(by_path["feature_a.py"]["attribution_provenance"], PROVENANCE_VERIFIED)
            self.assertEqual(by_path["feature_b.py"]["conversation_id"], "conv-b")
            self.assertEqual(by_path["feature_b.py"]["attribution_provenance"], PROVENANCE_VERIFIED)
            self.assertEqual(by_path["external_edit.py"]["conversation_id"], "unknown")
            self.assertEqual(by_path["external_edit.py"]["attribution_provenance"], PROVENANCE_UNKNOWN)

            cur_files = state["tasks"]["current"]["files_touched"]
            self.assertIn("feature_a.py", cur_files)
            self.assertNotIn("feature_b.py", cur_files)
            self.assertNotIn("external_edit.py", cur_files)

            ext_act = next(a for a in state["recent_activities"] if a.get("file_path") == "external_edit.py")
            self.assertEqual(ext_act["conversation_id"], "unknown")
            self.assertEqual(ext_act["attribution_provenance"], PROVENANCE_UNKNOWN)

            handoff = render_handoff_markdown(state, store.load_structure())
            self.assertIn("**Session Attribution:** `conv-a` [VERIFIED]", handoff)
            self.assertIn("**Session Attribution:** `unknown` [UNKNOWN]", handoff)

    def test_concurrent_checkpoints_and_deterministic_per_conversation_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "app.py").write_text("v = 1\n", encoding="utf-8")

            handle_session_start(
                {"conversationId": "conv-r1", "workspacePaths": [str(root)], "modelName": "gemini-4"},
                data_root=self.data_root,
            )
            handle_stop(
                {
                    "conversationId": "conv-r1",
                    "workspacePaths": [str(root)],
                    "modelName": "gemini-4",
                    "terminationReason": "ERROR",
                    "error": "RESOURCE_EXHAUSTED (code 429)",
                },
                data_root=self.data_root,
            )

            # Concurrent conv-r2 runs and hits 503 independently
            (root / "new_r2.py").write_text("r2 = True\n", encoding="utf-8")
            handle_session_start(
                {"conversationId": "conv-r2", "workspacePaths": [str(root)], "modelName": "claude-4"},
                data_root=self.data_root,
            )
            handle_stop(
                {
                    "conversationId": "conv-r2",
                    "workspacePaths": [str(root)],
                    "modelName": "claude-4",
                    "terminationReason": "ERROR",
                    "error": "503 Service Unavailable",
                },
                data_root=self.data_root,
            )

            store = ContinuityStore(root, data_root=self.data_root)
            pre1 = handle_pre_invocation(
                {"conversationId": "conv-r1", "workspacePaths": [str(root)], "lastUserInput": "Resume r1"},
                data_root=self.data_root,
            )
            self.assertIn("QUOTA_EXHAUSTED", pre1["injectSteps"][0]["systemMessage"]["systemMessage"])

            mid_state = store.load_state()
            self.assertNotIn("pending_recovery", mid_state["sessions_by_id"]["conv-r1"])
            self.assertEqual(mid_state["sessions_by_id"]["conv-r2"]["pending_recovery"]["reason"], "SERVER_OR_MODEL_UNAVAILABLE")
            self.assertIn("new_r2.py", store.load_structure()["files"])

            # Concurrent checkpoints serialize cleanly without corrupted files
            cp_errs: list[Exception] = []

            def cp_worker(tag: str) -> None:
                try:
                    store.create_checkpoint(label=f"CP-{tag}", conversation_id=f"conv-{tag}", sync_first=True)
                except Exception as exc:
                    cp_errs.append(exc)

            t1 = threading.Thread(target=cp_worker, args=("r1",))
            t2 = threading.Thread(target=cp_worker, args=("r2",))
            t1.start()
            t2.start()
            t1.join()
            t2.join()
            self.assertEqual(cp_errs, [])

            cp_files = list(store.checkpoints_dir.glob("cp_*.json"))
            self.assertGreaterEqual(len(cp_files), 2)
            for cpf in cp_files:
                parsed = json.loads(cpf.read_text(encoding="utf-8"))
                self.assertIn("checkpoint", parsed)

    def test_lock_released_after_exception_and_reentrant_transaction_safe(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "x.py").write_text("x = 1\n", encoding="utf-8")
            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync()
            lock_path = store.storage_dir / ".store.lock"

            with self.assertRaises(RuntimeError):
                with store.transaction():
                    # Re-entrant save inside transaction works without self-deadlock
                    store.save_all(store.load_state(), store.load_structure())
                    # Second process MUST fail to acquire lock while held in transaction
                    probe_busy = subprocess.run(
                        [
                            sys.executable,
                            "-c",
                            (
                                f"import sys\nsys.path.insert(0, {str(SRC_DIR)!r})\n"
                                "from pathlib import Path\nfrom continuity_core.store import _interprocess_lock\n"
                                f"with _interprocess_lock(Path({str(lock_path)!r}), timeout_seconds=0.1):\n"
                                "    pass\n"
                            ),
                        ],
                        capture_output=True,
                        text=True,
                        timeout=5,
                    )
                    self.assertNotEqual(probe_busy.returncode, 0)
                    self.assertIn("TimeoutError", probe_busy.stderr)
                    raise RuntimeError("simulated crash inside transaction")

            # After exception unwind, a separate process can immediately acquire the released lock
            probe_free = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        f"import sys\nsys.path.insert(0, {str(SRC_DIR)!r})\n"
                        "from pathlib import Path\nfrom continuity_core.store import _interprocess_lock\n"
                        f"with _interprocess_lock(Path({str(lock_path)!r}), timeout_seconds=1.0):\n"
                        "    print('ACQUIRED')\n"
                    ),
                ],
                capture_output=True,
                text=True,
                timeout=5,
                check=True,
            )
            self.assertEqual(probe_free.stdout.strip(), "ACQUIRED")

            res = store.initialize_or_sync(source="post_exception_sync")
            self.assertIn("project_id", res)

            # Raw _interprocess_lock also releases cleanly on exception for another process
            raw_lock = self.data_root / ".raw.lock"
            with self.assertRaises(ValueError):
                with _interprocess_lock(raw_lock, timeout_seconds=1.0):
                    raise ValueError("raw failure")
            with _interprocess_lock(raw_lock, timeout_seconds=1.0):
                pass

    def test_lock_held_beyond_20_seconds_and_crash_releases_os_lock(self) -> None:
        import time as _time

        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "long_op.py").write_text("v = 1\n", encoding="utf-8")
            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync(project_name="LockSafetyApp")
            lock_path = store.storage_dir / ".store.lock"
            marker = Path(ws) / "owner_done.txt"

            # 1. Process 1 holds transaction > 20s; Process 2 must NEVER steal lock based on age
            owner = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    (
                        f"import sys, time\nsys.path.insert(0, {str(SRC_DIR)!r})\n"
                        "from pathlib import Path\nfrom continuity_core.store import ContinuityStore\n"
                        f"st = ContinuityStore(Path({str(root)!r}), data_root=Path({str(self.data_root)!r}))\n"
                        "with st.transaction(timeout_seconds=5.0):\n"
                        "    print('LOCKED', flush=True)\n"
                        "    time.sleep(21.2)\n"
                        f"    Path({str(marker)!r}).write_text('done', encoding='utf-8')\n"
                    ),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                assert owner.stdout is not None
                ready = owner.stdout.readline().strip()
                owner_err = "" if ready == "LOCKED" else (owner.stderr.read() if owner.stderr else "")
                self.assertEqual(ready, "LOCKED", owner_err)
                start_t = _time.monotonic()
                # Verify blocked immediately
                with self.assertRaises(TimeoutError):
                    with _interprocess_lock(lock_path, timeout_seconds=0.15):
                        pass
                # Sleep past legacy 20s threshold and confirm lock STILL cannot be stolen
                _time.sleep(max(0.0, 20.4 - (_time.monotonic() - start_t)))
                with self.assertRaises(TimeoutError):
                    with _interprocess_lock(lock_path, timeout_seconds=0.15):
                        pass
                out, err = owner.communicate(timeout=10)
                self.assertEqual(owner.returncode, 0, err)
                self.assertTrue(marker.exists())
            finally:
                if owner.poll() is None:
                    owner.kill()
                    owner.wait(timeout=5)
                if owner.stdout:
                    owner.stdout.close()
                if owner.stderr:
                    owner.stderr.close()

            # Subsequent process can acquire immediately once owner completes normally
            with _interprocess_lock(lock_path, timeout_seconds=2.0):
                pass

            # 2. Abrupt OS process crash/kill releases kernel lock immediately
            crasher = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    (
                        f"import sys, time\nsys.path.insert(0, {str(SRC_DIR)!r})\n"
                        "from pathlib import Path\nfrom continuity_core.store import ContinuityStore\n"
                        f"st = ContinuityStore(Path({str(root)!r}), data_root=Path({str(self.data_root)!r}))\n"
                        "with st.transaction(timeout_seconds=5.0):\n"
                        "    print('CRASH_READY', flush=True)\n"
                        "    time.sleep(60.0)\n"
                    ),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                assert crasher.stdout is not None
                c_ready = crasher.stdout.readline().strip()
                c_err = "" if c_ready == "CRASH_READY" else (crasher.stderr.read() if crasher.stderr else "")
                self.assertEqual(c_ready, "CRASH_READY", c_err)
                with self.assertRaises(TimeoutError):
                    with _interprocess_lock(lock_path, timeout_seconds=0.1):
                        pass
                crasher.kill()
                crasher.wait(timeout=5)
            finally:
                if crasher.poll() is None:
                    crasher.kill()
                    crasher.wait(timeout=5)
                if crasher.stdout:
                    crasher.stdout.close()
                if crasher.stderr:
                    crasher.stderr.close()

            # OS kernel immediately released the lock on process termination
            next_proc = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        f"import sys\nsys.path.insert(0, {str(SRC_DIR)!r})\n"
                        "from pathlib import Path\nfrom continuity_core.store import ContinuityStore\n"
                        f"st = ContinuityStore(Path({str(root)!r}), data_root=Path({str(self.data_root)!r}))\n"
                        "with st.transaction(timeout_seconds=1.5):\n"
                        "    st.record_decision('Post-crash recovery', 'Kernel released lock')\n"
                        "    print('RECOVERED')\n"
                    ),
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=True,
            )
            self.assertEqual(next_proc.stdout.strip(), "RECOVERED")
            self.assertEqual(store.load_state()["decisions"][-1]["title"], "Post-crash recovery")

    def test_missing_conversation_id_and_legacy_state_backward_compatibility(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "legacy.py").write_text("legacy = 1\n", encoding="utf-8")
            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync(project_name="LegacyCompat")

            # Seed active conv-a plus legacy entries lacking conversation_id / attribution_provenance
            handle_session_start(
                {"conversationId": "conv-a", "workspacePaths": [str(root)], "modelName": "gemini-4"},
                data_root=self.data_root,
            )
            state = store.load_state()
            state["recent_files"].append(
                {
                    "path": "old_file.py",
                    "action": "modified",
                    "timestamp": "2026-01-01T00:00:00Z",
                    "task_id": None,
                    "source": "legacy_sync",
                    "provenance": PROVENANCE_VERIFIED,
                    "summary": "Legacy change",
                }
            )
            store.save_all(state, store.load_structure())

            # Hook with missing conversationId must isolate recovery in "_default" and mark file change unknown
            (root / "anon.py").write_text("anon = 1\n", encoding="utf-8")
            handle_post_tool_use(
                {
                    "workspacePaths": [str(root)],
                    "toolCall": {"id": "anon-1", "name": "write_file", "args": {"Path": str(root / "anon.py")}},
                },
                data_root=self.data_root,
            )
            handle_stop(
                {"workspacePaths": [str(root)], "terminationReason": "ERROR", "error": "RESOURCE_EXHAUSTED (code 429)"},
                data_root=self.data_root,
            )

            after = store.load_state()
            self.assertIn("_default", after["sessions_by_id"])
            self.assertNotIn("pending_recovery", after["sessions_by_id"]["conv-a"])
            anon_rf = next(rf for rf in after["recent_files"] if rf["path"] == "anon.py")
            self.assertEqual(anon_rf["conversation_id"], "unknown")
            self.assertEqual(anon_rf["attribution_provenance"], PROVENANCE_UNKNOWN)

            legacy_rf = next(rf for rf in after["recent_files"] if rf["path"] == "old_file.py")
            self.assertNotIn("conversation_id", legacy_rf)
            self.assertIn("old_file.py", render_handoff_markdown(after, store.load_structure()))
            self.assertIn("old_file.py", render_progress_markdown(after, store.load_structure()))


if __name__ == "__main__":
    unittest.main()
