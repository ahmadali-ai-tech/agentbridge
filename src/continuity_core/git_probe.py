"""Read-only Git repository discovery and inspection with safe no-CLI fallback."""

from __future__ import annotations

from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

from .models import PROVENANCE_UNKNOWN, PROVENANCE_VERIFIED, utc_now_iso
from .security import redact_secrets


URL_USERINFO_RE = re.compile(r"(https?://)([^@/\s]+)@", re.IGNORECASE)
HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{40,64}$")
REMOTE_HEADER_RE = re.compile(r'^\s*\[remote\s+"([^"]+)"\]\s*$')
REMOTE_URL_RE = re.compile(r"^\s*url\s*=\s*(.+?)\s*$")


def _sanitize_remote_url(raw_url: str) -> str:
    """Strip any embedded user/token credentials from remote URLs."""
    cleaned = URL_USERINFO_RE.sub(r"\1[REDACTED]@", raw_url.strip())
    return redact_secrets(cleaned)


def _run_git(repo_root: Path, args: list[str], timeout: float = 4.0) -> tuple[bool, str]:
    """Run a read-only git command safely."""
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            return False, (proc.stderr or "").strip()
        return True, proc.stdout
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def _resolve_git_pointer(dot_git_file: Path, parent_dir: Path) -> tuple[Path, Path] | None:
    """Resolve a .git pointer file (worktree/submodule) to (git_dir, common_dir)."""
    try:
        raw = dot_git_file.read_text(encoding="utf-8", errors="replace")[:4096]
    except OSError:
        return None
    for line in raw.splitlines():
        stripped = line.strip()
        if stripped.lower().startswith("gitdir:"):
            target_raw = stripped.split(":", 1)[1].strip()
            git_dir = Path(target_raw)
            if not git_dir.is_absolute():
                git_dir = (parent_dir / git_dir).resolve()
            else:
                git_dir = git_dir.resolve()
            if not git_dir.exists() or not git_dir.is_dir():
                return None

            common_dir = git_dir
            commondir_file = git_dir / "commondir"
            if commondir_file.exists() and commondir_file.is_file():
                try:
                    cd_raw = commondir_file.read_text(encoding="utf-8", errors="replace").strip()
                    if cd_raw:
                        cd_path = Path(cd_raw)
                        common_dir = (git_dir / cd_path).resolve() if not cd_path.is_absolute() else cd_path.resolve()
                        if not common_dir.exists():
                            common_dir = git_dir
                except OSError:
                    pass
            return git_dir, common_dir
    return None


def find_git_root(project_root: Path) -> tuple[Path, Path, Path] | None:
    """Walk upward from project_root to find nearest Git repository (repo_root, git_dir, common_dir)."""
    resolved = project_root.resolve()
    for candidate in (resolved, *resolved.parents):
        dot_git = candidate / ".git"
        if dot_git.is_dir():
            return candidate, dot_git, dot_git
        if dot_git.is_file():
            resolved_ptr = _resolve_git_pointer(dot_git, candidate)
            if resolved_ptr is not None:
                git_dir, common_dir = resolved_ptr
                return candidate, git_dir, common_dir
    return None


def _read_remotes_from_config(common_dir: Path) -> list[dict[str, str]]:
    """Read and sanitize remote names/URLs from .git/config."""
    cfg_path = common_dir / "config"
    if not cfg_path.exists() or not cfg_path.is_file():
        return []
    try:
        text = cfg_path.read_text(encoding="utf-8", errors="replace")[:128 * 1024]
    except OSError:
        return []

    remotes: list[dict[str, str]] = []
    current_remote: str | None = None
    for line in text.splitlines():
        m_hdr = REMOTE_HEADER_RE.match(line)
        if m_hdr:
            current_remote = m_hdr.group(1)
            continue
        if line.strip().startswith("["):
            current_remote = None
            continue
        if current_remote:
            m_url = REMOTE_URL_RE.match(line)
            if m_url:
                remotes.append(
                    {"name": current_remote, "url": _sanitize_remote_url(m_url.group(1))}
                )
    return remotes[:10]


def _resolve_ref_sha(common_dir: Path, ref_path: str) -> str:
    """Resolve a git ref (e.g., refs/heads/main) to a short commit SHA from loose or packed refs."""
    loose = common_dir / Path(ref_path)
    if loose.exists() and loose.is_file():
        try:
            val = loose.read_text(encoding="utf-8", errors="replace").strip()
            if HEX_SHA_RE.match(val):
                return val[:7]
        except OSError:
            pass
    packed = common_dir / "packed-refs"
    if packed.exists() and packed.is_file():
        try:
            for line in packed.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line or line.startswith(("#", "^")):
                    continue
                parts = line.split(" ", 1)
                if len(parts) == 2 and parts[1].strip() == ref_path and HEX_SHA_RE.match(parts[0]):
                    return parts[0][:7]
        except OSError:
            pass
    return ""


def _read_commits_from_reflog(git_dir: Path, common_dir: Path, limit: int = 5) -> list[dict[str, str]]:
    """Extract recent verified commit entries from .git/logs/HEAD when git CLI is absent."""
    candidates = [git_dir / "logs" / "HEAD"]
    if common_dir != git_dir:
        candidates.append(common_dir / "logs" / "HEAD")
    log_file = next((c for c in candidates if c.exists() and c.is_file()), None)
    if not log_file:
        return []
    try:
        lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []

    commits: list[dict[str, str]] = []
    seen_shas: set[str] = set()
    for line in reversed(lines[-50:]):
        if "\t" not in line:
            continue
        meta_part, msg_part = line.split("\t", 1)
        tokens = meta_part.split()
        if len(tokens) < 2:
            continue
        new_sha = tokens[1]
        if not HEX_SHA_RE.match(new_sha) or new_sha in seen_shas:
            continue
        # Only include actual commits/merges/rebases rather than branch checkout switches
        lower_msg = msg_part.lower()
        if lower_msg.startswith("checkout:"):
            continue
        seen_shas.add(new_sha)
        subject = msg_part.split(":", 1)[1].strip() if ":" in msg_part else msg_part.strip()
        commits.append(
            {
                "hash": new_sha[:7],
                "date": "",
                "subject": redact_secrets(subject[:160]),
            }
        )
        if len(commits) >= limit:
            break
    return commits


def _probe_without_cli(
    repo_root: Path,
    git_dir: Path,
    common_dir: Path,
    project_rel_path: str,
    now: str,
) -> dict[str, Any]:
    """Read-only inspection of .git metadata files when git CLI is unavailable."""
    head_file = git_dir / "HEAD"
    branch = "unknown"
    head_commit = ""
    if head_file.exists() and head_file.is_file():
        try:
            head_raw = head_file.read_text(encoding="utf-8", errors="replace").strip()
            if head_raw.startswith("ref:"):
                ref_target = head_raw.split(":", 1)[1].strip()
                if ref_target.startswith("refs/heads/"):
                    branch = ref_target[len("refs/heads/"):]
                else:
                    branch = ref_target
                head_commit = _resolve_ref_sha(common_dir, ref_target)
            elif HEX_SHA_RE.match(head_raw):
                branch = "HEAD (detached)"
                head_commit = head_raw[:7]
        except OSError:
            pass

    commits = _read_commits_from_reflog(git_dir, common_dir, limit=5)
    if not head_commit and commits:
        head_commit = commits[0]["hash"]
    remotes = _read_remotes_from_config(common_dir)
    is_nested = project_rel_path != "."

    return {
        "available": True,
        "cli_available": False,
        "has_git_dir": True,
        "provenance": PROVENANCE_VERIFIED,
        "repo_root": str(repo_root),
        "project_rel_path": project_rel_path,
        "is_nested": is_nested,
        "branch": branch,
        "head_commit": head_commit,
        "working_tree_status": "unknown",
        "working_tree_provenance": PROVENANCE_UNKNOWN,
        "working_tree_reason": (
            "Git CLI is unavailable on PATH; working-tree staged, modified, and untracked files "
            "cannot be verified reliably without git."
        ),
        "staged_files": [],
        "modified_files": [],
        "untracked_files": [],
        "diff_stat": "",
        "recent_commits": commits,
        "commits_scope": "repository" if is_nested else "project",
        "remotes": remotes,
        "checked_at": now,
    }


def probe_git(project_root: Path) -> dict[str, Any]:
    """Discover nearest parent Git repository and inspect branch, commits, and working-tree status."""
    now = utc_now_iso()
    resolved_project = project_root.resolve()
    found = find_git_root(resolved_project)

    if found is None:
        return {
            "available": False,
            "cli_available": bool(shutil.which("git")),
            "has_git_dir": False,
            "provenance": PROVENANCE_UNKNOWN,
            "repo_root": "",
            "project_rel_path": "",
            "is_nested": False,
            "working_tree_status": "unknown",
            "working_tree_provenance": PROVENANCE_UNKNOWN,
            "reason": (
                "No .git repository detected at project root or any parent directory; "
                "version-control history is unavailable (changes are tracked via SHA-256 and mtime_ns snapshots)."
            ),
            "checked_at": now,
        }

    repo_root, git_dir, common_dir = found
    try:
        project_rel_path = resolved_project.relative_to(repo_root).as_posix() or "."
    except ValueError:
        project_rel_path = "."
    is_nested = project_rel_path != "."

    if not shutil.which("git"):
        return _probe_without_cli(repo_root, git_dir, common_dir, project_rel_path, now)

    ok_root, top_out = _run_git(repo_root, ["rev-parse", "--show-toplevel"])
    if not ok_root:
        return _probe_without_cli(repo_root, git_dir, common_dir, project_rel_path, now)

    verified_root = Path(top_out.strip()).resolve() if top_out.strip() else repo_root

    ok_branch, branch_out = _run_git(verified_root, ["rev-parse", "--abbrev-ref", "HEAD"])
    branch = branch_out.strip() if ok_branch and branch_out.strip() else "HEAD"
    if branch == "HEAD":
        branch = "HEAD (detached)"

    ok_head, head_out = _run_git(verified_root, ["rev-parse", "--short", "HEAD"])
    head_commit = head_out.strip() if ok_head else ""

    pathspec = ["--", project_rel_path] if is_nested else []

    _, status_out = _run_git(verified_root, ["status", "--porcelain", "--untracked-files=normal", *pathspec])
    modified: list[str] = []
    staged: list[str] = []
    untracked: list[str] = []
    for line in status_out.splitlines():
        if len(line) < 4:
            continue
        x, y, rel = line[0], line[1], line[3:].strip()
        if x == "?" and y == "?":
            untracked.append(rel)
        else:
            if x not in (" ", "?"):
                staged.append(rel)
            if y not in (" ", "?"):
                modified.append(rel)

    _, diff_stat_out = _run_git(verified_root, ["diff", "--stat", *pathspec])
    diff_stat = redact_secrets(diff_stat_out.strip())

    ok_log, log_out = _run_git(
        verified_root, ["log", "-n", "5", "--pretty=format:%h|%cs|%s", *pathspec]
    )
    commits: list[dict[str, str]] = []
    if ok_log and log_out.strip():
        for line in log_out.splitlines():
            parts = line.split("|", 2)
            if len(parts) == 3:
                commits.append(
                    {
                        "hash": parts[0],
                        "date": parts[1],
                        "subject": redact_secrets(parts[2]),
                    }
                )

    remotes = _read_remotes_from_config(common_dir)
    is_dirty = bool(staged or modified or untracked)

    return {
        "available": True,
        "cli_available": True,
        "has_git_dir": True,
        "provenance": PROVENANCE_VERIFIED,
        "repo_root": str(verified_root),
        "project_rel_path": project_rel_path,
        "is_nested": is_nested,
        "branch": branch,
        "head_commit": head_commit,
        "working_tree_status": "dirty" if is_dirty else "clean",
        "working_tree_provenance": PROVENANCE_VERIFIED,
        "working_tree_reason": "",
        "staged_files": staged[:30],
        "modified_files": modified[:30],
        "untracked_files": untracked[:30],
        "diff_stat": diff_stat[:1000],
        "recent_commits": commits,
        "commits_scope": "project" if is_nested else "repository",
        "remotes": remotes,
        "checked_at": now,
    }
