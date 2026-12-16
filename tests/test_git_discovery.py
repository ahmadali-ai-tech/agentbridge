"""Tests for generic parent Git discovery, CLI vs no-CLI fallback, worktrees, and redaction."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from continuity_core.git_probe import find_git_root, probe_git
from continuity_core.models import PROVENANCE_UNKNOWN, PROVENANCE_VERIFIED
from continuity_core.store import ContinuityStore


class TestGitDiscovery(unittest.TestCase):
    def _create_mock_git_dir(self, repo_root: Path, branch: str = "main", sha: str = "a1b2c3d4e5f6789012345678901234567890abcd") -> Path:
        git_dir = repo_root / ".git"
        (git_dir / "refs" / "heads").mkdir(parents=True)
        (git_dir / "logs").mkdir(parents=True)
        (git_dir / "HEAD").write_text(f"ref: refs/heads/{branch}\n", encoding="utf-8")
        ref_file = git_dir / "refs" / "heads" / branch
        ref_file.parent.mkdir(parents=True, exist_ok=True)
        ref_file.write_text(f"{sha}\n", encoding="utf-8")
        (git_dir / "logs" / "HEAD").write_text(
            f"0000000000000000000000000000000000000000 {sha} User <u@example.com> 1700000000 +0000\tcommit (initial): Add initial module\n",
            encoding="utf-8",
        )
        (git_dir / "config").write_text(
            '[remote "origin"]\n\turl = https://github.com/example/course-repo.git\n',
            encoding="utf-8",
        )
        return git_dir

    def test_nested_project_without_git_cli_discovers_parent_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp) / "course-repo"
            nested = repo_root / "projects" / "Contact Management"
            nested.mkdir(parents=True)
            (nested / "main.cpp").write_text("int main() { return 0; }\n", encoding="utf-8")
            self._create_mock_git_dir(repo_root, branch="main")

            with mock.patch("continuity_core.git_probe.shutil.which", return_value=None):
                info = probe_git(nested)

            self.assertTrue(info["available"])
            self.assertFalse(info["cli_available"])
            self.assertTrue(info["has_git_dir"])
            self.assertTrue(info["is_nested"])
            self.assertEqual(Path(info["repo_root"]).resolve(), repo_root.resolve())
            self.assertEqual(info["project_rel_path"], "projects/Contact Management")
            self.assertEqual(info["branch"], "main")
            self.assertEqual(info["head_commit"], "a1b2c3d")
            self.assertEqual(info["working_tree_status"], "unknown")
            self.assertEqual(info["working_tree_provenance"], PROVENANCE_UNKNOWN)
            self.assertEqual(info["staged_files"], [])
            self.assertEqual(info["modified_files"], [])
            self.assertEqual(info["untracked_files"], [])
            self.assertEqual(info["recent_commits"][0]["subject"], "Add initial module")
            self.assertEqual(info["remotes"][0]["url"], "https://github.com/example/course-repo.git")

    def test_nested_project_with_git_cli_available_scopes_status_and_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp) / "mono"
            proj_a = repo_root / "apps" / "alpha"
            proj_b = repo_root / "apps" / "beta"
            proj_a.mkdir(parents=True)
            proj_b.mkdir(parents=True)
            self._create_mock_git_dir(repo_root, branch="feature/auth")

            recorded_cmds: list[list[str]] = []

            def fake_run_git(cwd: Path, args: list[str], timeout: float = 4.0) -> tuple[bool, str]:
                recorded_cmds.append(args)
                if args == ["rev-parse", "--show-toplevel"]:
                    return True, str(repo_root)
                if args == ["rev-parse", "--abbrev-ref", "HEAD"]:
                    return True, "feature/auth\n"
                if args == ["rev-parse", "--short", "HEAD"]:
                    return True, "deadbee\n"
                if args[:2] == ["status", "--porcelain"]:
                    rel = args[-1]
                    if rel == "apps/alpha":
                        return True, " M apps/alpha/app.py\n?? apps/alpha/new.py\n"
                    return True, ""
                if args[:2] == ["diff", "--stat"]:
                    return True, " apps/alpha/app.py | 4 ++--\n"
                if args[:2] == ["log", "-n"]:
                    rel = args[-1]
                    if rel == "apps/alpha":
                        return True, "deadbee|2026-12-01|Update alpha auth\n"
                    return True, "cafe123|2026-11-30|Init beta\n"
                return False, ""

            with (
                mock.patch("continuity_core.git_probe.shutil.which", return_value="git"),
                mock.patch("continuity_core.git_probe._run_git", side_effect=fake_run_git),
            ):
                info_a = probe_git(proj_a)
                info_b = probe_git(proj_b)

            self.assertTrue(info_a["available"])
            self.assertTrue(info_a["cli_available"])
            self.assertEqual(info_a["working_tree_status"], "dirty")
            self.assertEqual(info_a["working_tree_provenance"], PROVENANCE_VERIFIED)
            self.assertEqual(info_a["modified_files"], ["apps/alpha/app.py"])
            self.assertEqual(info_a["untracked_files"], ["apps/alpha/new.py"])
            self.assertEqual(info_a["recent_commits"][0]["subject"], "Update alpha auth")

            # Sibling project B in the same repo gets its own clean scoped status & commit
            self.assertTrue(info_b["available"])
            self.assertEqual(info_b["project_rel_path"], "apps/beta")
            self.assertEqual(info_b["working_tree_status"], "clean")
            self.assertEqual(info_b["recent_commits"][0]["subject"], "Init beta")
            self.assertTrue(any("--" in cmd and "apps/alpha" in cmd for cmd in recorded_cmds))
            self.assertTrue(any("--" in cmd and "apps/beta" in cmd for cmd in recorded_cmds))

    def test_worktree_git_pointer_file_and_commondir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            main_git = self._create_mock_git_dir(base / "main-repo", branch="main")
            wt_meta = main_git / "worktrees" / "wt-1"
            wt_meta.mkdir(parents=True)
            (wt_meta / "HEAD").write_text("ref: refs/heads/wt-branch\n", encoding="utf-8")
            (wt_meta / "commondir").write_text("../..\n", encoding="utf-8")
            wt_sha = "1234567890abcdef1234567890abcdef12345678"
            (main_git / "refs" / "heads" / "wt-branch").write_text(f"{wt_sha}\n", encoding="utf-8")

            wt_root = base / "wt-checkout"
            wt_nested = wt_root / "services" / "api"
            wt_nested.mkdir(parents=True)
            (wt_root / ".git").write_text(f"gitdir: {wt_meta}\n", encoding="utf-8")

            found = find_git_root(wt_nested)
            self.assertIsNotNone(found)
            assert found is not None
            self.assertEqual(found[0].resolve(), wt_root.resolve())
            self.assertEqual(found[1].resolve(), wt_meta.resolve())
            self.assertEqual(found[2].resolve(), main_git.resolve())

            with mock.patch("continuity_core.git_probe.shutil.which", return_value=None):
                info = probe_git(wt_nested)
            self.assertTrue(info["available"])
            self.assertEqual(info["branch"], "wt-branch")
            self.assertEqual(info["head_commit"], "1234567")
            self.assertEqual(info["project_rel_path"], "services/api")

    def test_standalone_project_outside_any_git_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            standalone = Path(tmp) / "no-git-here"
            standalone.mkdir()
            (standalone / "app.py").write_text("print('hi')\n", encoding="utf-8")

            info = probe_git(standalone)
            self.assertFalse(info["available"])
            self.assertFalse(info["has_git_dir"])
            self.assertEqual(info["repo_root"], "")
            self.assertEqual(info["provenance"], PROVENANCE_UNKNOWN)
            self.assertIn("No .git repository detected", info["reason"])

    def test_remote_url_credentials_and_tokens_are_redacted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp) / "secret-remote-repo"
            repo_root.mkdir()
            git_dir = self._create_mock_git_dir(repo_root)
            tok = "ghp_superSecretToken1234567890abcdef"
            (git_dir / "config").write_text(
                f'[remote "origin"]\n\turl = https://alice:mypassword123@github.com/org/repo.git\n'
                f'[remote "backup"]\n\turl = https://{tok}@github.com/org/backup.git\n',
                encoding="utf-8",
            )
            (repo_root / "main.py").write_text("x = 1\n", encoding="utf-8")

            data_tmp = Path(tmp) / "ext_data"
            with mock.patch("continuity_core.git_probe.shutil.which", return_value=None):
                store = ContinuityStore(repo_root, data_root=data_tmp)
                store.initialize_or_sync()

            state_text = store.state_path.read_text(encoding="utf-8")
            handoff_text = store.handoff_path.read_text(encoding="utf-8")
            for blob in (state_text, handoff_text):
                self.assertNotIn("mypassword123", blob)
                self.assertNotIn(tok, blob)
                self.assertIn("[REDACTED]@github.com/org/repo.git", blob)


if __name__ == "__main__":
    unittest.main()
