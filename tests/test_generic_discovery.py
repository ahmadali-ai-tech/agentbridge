"""Multi-ecosystem tests for project-agnostic metadata, commands, transient activity, and provenance."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from adapters.antigravity.hooks import handle_post_tool_use, handle_session_start
from continuity_core.models import PROVENANCE_INFERRED, PROVENANCE_UNKNOWN, PROVENANCE_VERIFIED
from continuity_core.store import ContinuityStore


class TestGenericProjectDiscovery(unittest.TestCase):
    def setUp(self) -> None:
        self._data_tmp = tempfile.TemporaryDirectory()
        self.data_root = Path(self._data_tmp.name)

    def tearDown(self) -> None:
        self._data_tmp.cleanup()

    def test_python_react_multiproject_and_egg_info_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "README.md").write_text(
                "# Nebula\n\n![badge](https://img.shields.io/badge/ok-green)\n\n"
                "Nebula is a local workflow runner with a Python API and a TypeScript UI.\n",
                encoding="utf-8",
            )
            (root / "server").mkdir()
            (root / "server" / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")
            (root / "server" / "requirements.txt").write_text("fastapi\npytest\n", encoding="utf-8")
            (root / "server" / "pkg.egg-info").mkdir()
            (root / "server" / "pkg.egg-info" / "PKG-INFO").write_text("Name: pkg\n", encoding="utf-8")
            (root / "web").mkdir()
            (root / "web" / "App.tsx").write_text("export function App() { return null; }\n", encoding="utf-8")
            (root / "web" / "package.json").write_text(
                '{"name":"web","scripts":{"dev":"vite","build":"vite build"},"dependencies":{"react":"^19.0.0","vite":"^6.0.0"}}',
                encoding="utf-8",
            )

            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync()
            state = store.load_state()
            structure = store.load_structure()

            self.assertEqual(state["project"]["overview_provenance"], PROVENANCE_VERIFIED)
            self.assertEqual(state["project"]["overview_source"], "README.md")
            self.assertIn("Nebula is a local workflow runner", state["project"]["overview"])
            self.assertIn("FastAPI", state["tech_stack"]["frameworks"])
            self.assertIn("React", state["tech_stack"]["frameworks"])
            self.assertNotIn("server/pkg.egg-info/PKG-INFO", structure["files"])
            cmds = {c["command"] for c in state["discovered_commands"]}
            self.assertIn("pytest", cmds)
            self.assertIn("npm run build", cmds)
            self.assertIn("server/main.py", state["entry_points"])

            handoff = store.handoff_path.read_text(encoding="utf-8")
            self.assertIn("No tasks recorded [UNKNOWN]", handoff)
            self.assertIn("## 7. Technical Decisions & Constraints", handoff)
            self.assertIn("## 8. Relevant Folder Structure & Component Links", handoff)

    def test_rust_cargo_fixture_without_readme(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "Cargo.toml").write_text(
                '[package]\nname = "pulse"\nversion = "0.1.0"\n'
                'description = "Fast async telemetry collector written in Rust."\n\n'
                '[dependencies]\ntokio = "1.0"\nserde = "1.0"\n',
                encoding="utf-8",
            )
            (root / "src").mkdir()
            (root / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")

            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync()
            state = store.load_state()

            self.assertEqual(state["project"]["overview_provenance"], PROVENANCE_VERIFIED)
            self.assertEqual(state["project"]["overview_source"], "Cargo.toml")
            self.assertIn("telemetry collector", state["project"]["overview"])
            self.assertIn("Rust", state["tech_stack"]["languages"])
            self.assertIn("Tokio", state["tech_stack"]["frameworks"])
            self.assertIn("cargo", state["tech_stack"]["package_managers"])
            cmds = {c["command"] for c in state["discovered_commands"]}
            self.assertIn("cargo test", cmds)
            self.assertIn("cargo build", cmds)
            self.assertIn("src/main.rs", state["entry_points"])

    def test_go_and_makefile_fixture(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "go.mod").write_text(
                "module example.com/gateway\n\ngo 1.22\n\nrequire github.com/gin-gonic/gin v1.10.0\n",
                encoding="utf-8",
            )
            (root / "main.go").write_text("package main\nfunc main() {}\n", encoding="utf-8")
            (root / "Makefile").write_text("test:\n\tgo test ./...\nbuild:\n\tgo build ./...\n", encoding="utf-8")

            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync()
            state = store.load_state()

            self.assertIn("Go", state["tech_stack"]["languages"])
            self.assertIn("Gin", state["tech_stack"]["frameworks"])
            cmds = {c["command"] for c in state["discovered_commands"]}
            self.assertIn("go test ./...", cmds)
            self.assertIn("make test", cmds)
            self.assertIn("main.go", state["entry_points"])

    def test_java_maven_and_cpp_cmake_fixtures(self) -> None:
        with tempfile.TemporaryDirectory() as ws_java:
            jroot = Path(ws_java)
            (jroot / "pom.xml").write_text(
                "<project><modelVersion>4.0.0</modelVersion><groupId>com.acme</groupId>"
                "<artifactId>ledger</artifactId><description>Double-entry ledger service.</description>"
                "<dependencies><dependency><artifactId>spring-boot-starter-web</artifactId></dependency>"
                "<dependency><artifactId>junit-jupiter</artifactId></dependency></dependencies></project>",
                encoding="utf-8",
            )
            (jroot / "src" / "main" / "java").mkdir(parents=True)
            (jroot / "src" / "main" / "java" / "Main.java").write_text("class Main {}\n", encoding="utf-8")

            jstore = ContinuityStore(jroot, data_root=self.data_root)
            jstore.initialize_or_sync()
            jstate = jstore.load_state()
            self.assertEqual(jstate["project"]["overview"], "Double-entry ledger service.")
            self.assertIn("Spring Boot", jstate["tech_stack"]["frameworks"])
            self.assertIn("mvn test", {c["command"] for c in jstate["discovered_commands"]})

        with tempfile.TemporaryDirectory() as ws_cpp:
            croot = Path(ws_cpp)
            (croot / "CMakeLists.txt").write_text(
                "cmake_minimum_required(VERSION 3.20)\nproject(engine)\nenable_testing()\n"
                "add_executable(engine src/engine_entry.cpp)\n",
                encoding="utf-8",
            )
            (croot / "src").mkdir()
            (croot / "src" / "engine_entry.cpp").write_text("int main() { return 0; }\n", encoding="utf-8")

            cstore = ContinuityStore(croot, data_root=self.data_root)
            cstore.initialize_or_sync()
            cstate = cstore.load_state()
            self.assertIn("CMake", cstate["tech_stack"]["tools"])
            self.assertIn("src/engine_entry.cpp", cstate["entry_points"])
            cmds = {c["command"] for c in cstate["discovered_commands"]}
            self.assertTrue(any("ctest" in c for c in cmds))

    def test_bare_project_without_readme_manifest_git_or_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "notes.py").write_text("x = 1\n", encoding="utf-8")

            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync()
            state = store.load_state()

            self.assertEqual(state["project"]["overview_provenance"], PROVENANCE_UNKNOWN)
            self.assertEqual(state["tasks"]["completed"], [])
            self.assertIsNone(state["tasks"]["current"])
            self.assertFalse(state["git"]["available"])
            self.assertIn("No .git repository detected", state["git"]["reason"])

            handoff = store.handoff_path.read_text(encoding="utf-8")
            self.assertIn("[UNKNOWN]", handoff)
            self.assertIn("N/A", handoff)
            self.assertFalse((root / ".continuity").exists())

    def test_generic_transient_file_and_ephemeral_prompt_filtering(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
            (root / "README.md").write_text("# Widget\n\nWidget processes event streams cleanly.\n", encoding="utf-8")

            # Substantive prompt first
            handle_session_start(
                {
                    "conversationId": "conv-generic",
                    "workspacePaths": [str(root)],
                    "modelName": "gemini-4",
                    "lastUserInput": "Refactor stream parser error handling",
                },
                data_root=self.data_root,
            )

            # Arbitrary scratch file (NOT named CONTINUITY_TEST.TXT) created, edited, then deleted
            scratch = root / "scratch_probe_99.txt"
            scratch.write_text("hello\n", encoding="utf-8")
            handle_post_tool_use(
                {
                    "conversationId": "conv-generic",
                    "workspacePaths": [str(root)],
                    "modelName": "gemini-4",
                    "lastUserInput": "create a scratch file",
                    "toolCall": {"id": "1", "name": "write_file", "args": {"Path": str(scratch)}},
                },
                data_root=self.data_root,
            )
            st = scratch.stat()
            scratch.write_text("hello\nworld\n", encoding="utf-8")
            os.utime(scratch, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
            handle_post_tool_use(
                {
                    "conversationId": "conv-generic",
                    "workspacePaths": [str(root)],
                    "modelName": "gemini-4",
                    "toolCall": {"id": "2", "name": "edit_file", "args": {"Path": str(scratch)}},
                },
                data_root=self.data_root,
            )
            scratch.unlink()
            handle_post_tool_use(
                {
                    "conversationId": "conv-generic",
                    "workspacePaths": [str(root)],
                    "modelName": "gemini-4",
                    "lastUserInput": "delete temp file",
                    "toolCall": {"id": "3", "name": "delete_file", "args": {"Path": str(scratch)}},
                },
                data_root=self.data_root,
            )

            store = ContinuityStore(root, data_root=self.data_root)
            state = store.load_state()
            self.assertEqual(state["agent_session"]["last_substantive_prompt"], "Refactor stream parser error handling")
            self.assertTrue(state["agent_session"]["last_user_prompt_ephemeral"])
            self.assertTrue(state["session_file_lifecycle"]["scratch_probe_99.txt"]["transient_in_session"])

            handoff = store.handoff_path.read_text(encoding="utf-8")
            self.assertIn("Transient Session Artifacts", handoff)
            self.assertIn("No application source files were modified in the last session", handoff)
            self.assertIn("Refactor stream parser error handling", handoff)

    def test_explicit_user_overview_never_overwritten_by_readme(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            root = Path(ws)
            (root / "README.md").write_text("# Auto\n\nAuto-extracted README summary here.\n", encoding="utf-8")

            store = ContinuityStore(root, data_root=self.data_root)
            store.initialize_or_sync()
            store.set_project_info(overview="Custom user-authored overview that must persist.")
            store.initialize_or_sync()

            state = store.load_state()
            self.assertEqual(state["project"]["overview"], "Custom user-authored overview that must persist.")
            self.assertEqual(state["project"]["overview_source"], "explicit")


if __name__ == "__main__":
    unittest.main()
