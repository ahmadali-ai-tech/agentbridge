"""Core engine tests: external storage, security redaction, provenance, watcher, and Git probe."""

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

from continuity_core.models import PROVENANCE_INFERRED, PROVENANCE_UNKNOWN, PROVENANCE_VERIFIED
from continuity_core.security import is_secret_file, redact_secrets
from continuity_core.store import ContinuityStore, ProjectRegistry
from continuity_core.watcher import WorkspaceWatcher


class TestCoreEngineAndSecurity(unittest.TestCase):
    def setUp(self) -> None:
        self._ws_tmp = tempfile.TemporaryDirectory()
        self._data_tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._ws_tmp.name)
        self.data_root = Path(self._data_tmp.name)

        (self.root / "src").mkdir()
        (self.root / "src" / "helper.py").write_text(
            "def greet(name: str) -> str:\n    return f'Hello, {name}'\n",
            encoding="utf-8",
        )
        (self.root / "src" / "main.py").write_text(
            "from helper import greet\n\ndef run():\n    print(greet('World'))\n",
            encoding="utf-8",
        )
        (self.root / "requirements.txt").write_text("fastapi==0.115.0\npytest\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._ws_tmp.cleanup()
        self._data_tmp.cleanup()

    def test_external_storage_keeps_source_repo_untouched(self) -> None:
        before_entries = set(p.name for p in self.root.iterdir())
        store = ContinuityStore(self.root, data_root=self.data_root)
        res = store.initialize_or_sync(project_name="CleanRepo")
        self.assertTrue(res["initialized_new"])

        after_entries = set(p.name for p in self.root.iterdir())
        self.assertEqual(before_entries, after_entries)
        self.assertFalse((self.root / ".continuity").exists())
        self.assertTrue(store.state_path.exists())
        self.assertTrue(str(store.state_path).startswith(str(self.data_root)))

    def test_secret_files_and_tokens_never_leak(self) -> None:
        self.assertTrue(is_secret_file(".env"))
        self.assertTrue(is_secret_file("config/secrets.json"))
        self.assertTrue(is_secret_file("certs/server.pem"))
        self.assertFalse(is_secret_file(".env.example"))

        secret_key = "sk-1234567890abcdefghijklmnop"
        google_key = "AIzaSyD1234567890abcdefghijklmno"
        self.assertNotIn(secret_key, redact_secrets(f"OPENAI_API_KEY={secret_key}"))
        self.assertNotIn(google_key, redact_secrets(f"token={google_key}"))

        # Write a .env file and a normal python file containing a literal token
        (self.root / ".env").write_text(f"SECRET_TOKEN={secret_key}\n", encoding="utf-8")
        main_p = self.root / "src" / "main.py"
        st = main_p.stat()
        main_p.write_text(
            f"from helper import greet\nAPI_KEY = '{secret_key}'\n",
            encoding="utf-8",
        )
        os.utime(main_p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))

        store = ContinuityStore(self.root, data_root=self.data_root)
        store.initialize_or_sync()
        # Modify main.py again to generate diff hunks
        st2 = main_p.stat()
        main_p.write_text(
            f"from helper import greet\nAPI_KEY = '{secret_key}'\nDEBUG = True\n",
            encoding="utf-8",
        )
        os.utime(main_p, ns=(st2.st_atime_ns, st2.st_mtime_ns + 2_000_000))
        store.initialize_or_sync()

        raw_state = store.state_path.read_text(encoding="utf-8")
        raw_struct = store.structure_path.read_text(encoding="utf-8")
        raw_handoff = store.handoff_path.read_text(encoding="utf-8")
        for blob in (raw_state, raw_struct, raw_handoff):
            self.assertNotIn(secret_key, blob)

    def test_provenance_tags_verified_inferred_unknown(self) -> None:
        store = ContinuityStore(self.root, data_root=self.data_root)
        store.initialize_or_sync()
        state = store.load_state()
        self.assertEqual(state["project"]["overview_provenance"], PROVENANCE_UNKNOWN)
        self.assertEqual(state["development_stage"]["value"], "UNKNOWN")
        self.assertEqual(state["development_stage"]["provenance"], PROVENANCE_UNKNOWN)
        self.assertEqual(state["tech_stack"]["provenance"], PROVENANCE_VERIFIED)

        handoff = store.handoff_path.read_text(encoding="utf-8")
        progress = store.progress_path.read_text(encoding="utf-8")
        for doc in (handoff, progress):
            self.assertIn("[VERIFIED]", doc)
            self.assertIn("[INFERRED]", doc)
            self.assertIn("[UNKNOWN]", doc)

    def test_background_watcher_captures_external_edits(self) -> None:
        store = ContinuityStore(self.root, data_root=self.data_root)
        store.initialize_or_sync()

        (self.root / "src" / "manual_edit.py").write_text("X = 99\n", encoding="utf-8")
        watcher = WorkspaceWatcher(data_root=self.data_root, fixed_workspace=self.root)
        self.assertTrue(watcher.run_once())

        state = store.load_state()
        self.assertTrue(any(rf["path"] == "src/manual_edit.py" for rf in state["recent_files"]))
        self.assertEqual(state["recent_files"][0]["source"], "filesystem_watcher")

    def test_multiple_projects_registry_isolation(self) -> None:
        ws2_tmp = tempfile.TemporaryDirectory()
        try:
            root2 = Path(ws2_tmp.name)
            (root2 / "index.ts").write_text("export const ok = true;\n", encoding="utf-8")

            s1 = ContinuityStore(self.root, data_root=self.data_root)
            s2 = ContinuityStore(root2, data_root=self.data_root)
            s1.initialize_or_sync(project_name="Alpha")
            s2.initialize_or_sync(project_name="Beta")

            self.assertNotEqual(s1.project_id, s2.project_id)
            projects = ProjectRegistry(self.data_root).list_projects()
            names = {p["name"] for p in projects}
            self.assertEqual(names, {"Alpha", "Beta"})
            self.assertFalse((self.root / ".continuity").exists())
            self.assertFalse((root2 / ".continuity").exists())
        finally:
            ws2_tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
