"""Core data models, provenance tags, and external storage path resolution."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
from typing import Any
import uuid


# Provenance classifications (Section 6)
PROVENANCE_VERIFIED = "verified"
PROVENANCE_INFERRED = "inferred"
PROVENANCE_UNKNOWN = "unknown"

STATE_FILE_NAME = "STATE.json"
STRUCTURE_FILE_NAME = "STRUCTURE.json"
ACTIVITY_FILE_NAME = "ACTIVITY.jsonl"
IN_FLIGHT_FILE_NAME = "IN_FLIGHT.json"
PROGRESS_FILE_NAME = "PROGRESS.md"
HANDOFF_FILE_NAME = "HANDOFF.md"
CHECKPOINTS_DIR_NAME = "CHECKPOINTS"
REGISTRY_FILE_NAME = "registry.json"

IGNORED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".continuity",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".venv",
        "venv",
        "env",
        ".tox",
        "dist",
        "build",
        "target",
        ".next",
        ".nuxt",
        ".output",
        "coverage",
        ".idea",
        ".vscode",
        ".gradle",
        "out",
        "bin",
        "obj",
    }
)

IGNORED_DIR_SUFFIXES = (".egg-info", ".dist-info")
IGNORED_DIR_PREFIXES = ("cmake-build-",)


def is_ignored_dir_name(name: str) -> bool:
    """Return True if a directory name represents VCS, cache, or build artifact metadata."""
    if name in IGNORED_DIRS:
        return True
    lower = name.lower()
    if lower.endswith(IGNORED_DIR_SUFFIXES) or lower.startswith(IGNORED_DIR_PREFIXES):
        return True
    if name.startswith(".") and name not in {".agents", ".github"}:
        return True
    return False

IGNORED_EXTENSIONS = frozenset(
    {
        ".pyc",
        ".pyo",
        ".pyd",
        ".so",
        ".dll",
        ".dylib",
        ".exe",
        ".bin",
        ".obj",
        ".o",
        ".a",
        ".class",
        ".jar",
        ".war",
        ".lock",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".mp3",
        ".mp4",
        ".wav",
        ".zip",
        ".tar",
        ".gz",
        ".7z",
        ".pdf",
        ".db",
        ".sqlite",
        ".sqlite3",
        ".log",
    }
)

MAX_TRACKED_FILE_BYTES = 512 * 1024
MAX_RECENT_FILES = 40
MAX_ACTIVITY_IN_STATE = 60
MAX_SESSIONS_HISTORY = 25

EXTENSION_LANGUAGE_MAP = {
    ".py": "Python",
    ".pyw": "Python",
    ".js": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".jsx": "JavaScript (React)",
    ".ts": "TypeScript",
    ".mts": "TypeScript",
    ".tsx": "TypeScript (React)",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "SCSS",
    ".sass": "Sass",
    ".less": "Less",
    ".json": "JSON",
    ".jsonc": "JSONC",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".toml": "TOML",
    ".md": "Markdown",
    ".mdx": "MDX",
    ".go": "Go",
    ".rs": "Rust",
    ".java": "Java",
    ".kt": "Kotlin",
    ".cs": "C#",
    ".cpp": "C++",
    ".cc": "C++",
    ".c": "C",
    ".h": "C/C++ Header",
    ".hpp": "C++ Header",
    ".rb": "Ruby",
    ".php": "PHP",
    ".swift": "Swift",
    ".sql": "SQL",
    ".sh": "Shell",
    ".bash": "Shell",
    ".ps1": "PowerShell",
    ".bat": "Batch",
    ".cmd": "Batch",
    ".xml": "XML",
    ".svg": "SVG",
}

DEPENDENCY_AND_CONFIG_FILES = frozenset(
    {
        "package.json",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "requirements.txt",
        "pyproject.toml",
        "setup.py",
        "setup.cfg",
        "pipfile",
        "poetry.lock",
        "cargo.toml",
        "cargo.lock",
        "go.mod",
        "go.sum",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "gemfile",
        "composer.json",
        "tsconfig.json",
        "vite.config.ts",
        "vite.config.js",
        "next.config.js",
        "next.config.mjs",
        "dockerfile",
        "docker-compose.yml",
        "docker-compose.yaml",
        ".env.example",
        "plugin.json",
        "hooks.json",
        "mcp_config.json",
    }
)


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def new_id(prefix: str) -> str:
    """Generate a short unique identifier."""
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def get_data_root(explicit_data_dir: str | Path | None = None) -> Path:
    """Resolve external storage root separate from tracked project repositories."""
    candidates = [
        explicit_data_dir,
        os.environ.get("CONTINUITY_DATA_DIR"),
        os.environ.get("PLUGIN_DATA"),
    ]
    for cand in candidates:
        if cand:
            return Path(cand).expanduser().resolve()
    return (Path.home() / ".gemini" / "antigravity" / "plugin_data" / "agent-continuity").resolve()


def compute_project_id(project_root: Path) -> str:
    """Compute a stable, filesystem-safe unique ID for a workspace path."""
    resolved = str(project_root.resolve())
    norm_key = resolved.lower() if os.name == "nt" else resolved
    digest = hashlib.sha256(norm_key.encode("utf-8")).hexdigest()[:10]
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", project_root.resolve().name).strip("-").lower() or "project"
    return f"{slug[:32]}-{digest}"


def normalize_rel_path(path: str | Path, root: Path) -> str:
    """Normalize a path relative to project root using forward slashes."""
    p = Path(path)
    if not p.is_absolute():
        p = (root / p).resolve()
    else:
        p = p.resolve()
    root_resolved = root.resolve()
    try:
        return p.relative_to(root_resolved).as_posix()
    except ValueError:
        return Path(path).as_posix()


def is_dependency_or_config(rel_path: str) -> bool:
    """Check if a relative path represents a dependency or configuration file."""
    name = Path(rel_path).name.lower()
    return name in DEPENDENCY_AND_CONFIG_FILES


def detect_language(rel_path: str) -> str:
    """Infer programming/markup language from file extension or name."""
    p = Path(rel_path)
    ext = p.suffix.lower()
    if ext in EXTENSION_LANGUAGE_MAP:
        return EXTENSION_LANGUAGE_MAP[ext]
    name = p.name.lower()
    if name == "dockerfile":
        return "Dockerfile"
    if name == "makefile":
        return "Makefile"
    return "Text" if not ext else ext.lstrip(".").upper()


def classify_component_role(rel_path: str) -> str:
    """Heuristically classify a file's architectural role."""
    lower = rel_path.lower()
    name = Path(lower).name
    parts = lower.split("/")

    if any(p in ("test", "tests", "__tests__", "spec", "specs") for p in parts) or (
        name.startswith("test_") or ".test." in name or ".spec." in name or name.endswith("_test.py")
    ):
        return "test"
    if is_dependency_or_config(rel_path) or any(p in ("config", "configs", ".github") for p in parts):
        return "config"
    if lower.endswith((".md", ".mdx", ".rst", ".txt")) or "docs" in parts:
        return "docs"
    if any(p in ("scripts", "bin", "tools") for p in parts):
        return "script"
    if any(p in ("ui", "frontend", "web", "components", "pages", "views") for p in parts) or lower.endswith(
        (".html", ".css", ".scss", ".tsx", ".jsx", ".vue", ".svelte")
    ):
        return "ui"
    if any(p in ("api", "routes", "controllers", "server", "handlers") for p in parts):
        return "api"
    if any(p in ("models", "schemas", "db", "database", "migrations") for p in parts):
        return "data"
    return "core"


def default_state(project_root: Path, project_id: str, storage_dir: Path) -> dict[str, Any]:
    """Create initial persistent STATE.json structure with explicit provenance fields."""
    now = utc_now_iso()
    project_name = project_root.resolve().name or "Untitled Project"
    return {
        "schema_version": "2.2.0",
        "project": {
            "id": project_id,
            "name": project_name,
            "overview": "No README or manifest description found; project overview is unknown.",
            "overview_provenance": PROVENANCE_UNKNOWN,
            "overview_source": "none",
            "root_path": str(project_root.resolve()),
            "storage_path": str(storage_dir.resolve()),
            "created_at": now,
        },
        "objectives": [],
        "tech_stack": {
            "languages": [],
            "frameworks": [],
            "tools": [],
            "package_managers": [],
            "detected_configs": [],
            "provenance": PROVENANCE_VERIFIED,
        },
        "discovered_commands": [],
        "discovered_dependencies": [],
        "entry_points": [],
        "key_files": [],
        "development_stage": {
            "value": "initialization",
            "provenance": PROVENANCE_INFERRED,
            "source": "auto-init",
        },
        "stage_history": [
            {"stage": "initialization", "timestamp": now, "provenance": PROVENANCE_INFERRED, "note": "Initialized."}
        ],
        "tasks": {
            "completed": [],
            "current": None,
            "pending": [],
        },
        "recent_files": [],
        "session_file_lifecycle": {},
        "decisions": [],
        "errors_and_issues": [],
        "dependencies_and_config": [],
        "next_steps": [],
        "git": {
            "available": False,
            "has_git_dir": False,
            "provenance": PROVENANCE_UNKNOWN,
            "reason": "Not probed yet.",
        },
        "interrupted_operations": [],
        "agent_session": {
            "adapter": "antigravity",
            "current_model": "unknown",
            "conversation_id": "",
            "session_started_at": now,
            "last_sync_at": now,
            "last_activity_summary": "Tracking initialized.",
            "last_activity_provenance": PROVENANCE_VERIFIED,
            "last_termination_reason": "",
            "last_user_prompt": "",
            "last_user_prompt_ephemeral": False,
            "last_substantive_prompt": "",
            "operations_completed": 0,
            "files_accessed": [],
            "last_handoff_from": None,
            "previous_sessions": [],
        },
        "latest_checkpoint": None,
        "recent_activities": [],
        "known_limitations": [
            "Unsaved in-memory IDE editor buffers cannot be observed until saved to disk.",
            "Internal model chain-of-thought reasoning is private and cannot be read directly.",
        ],
    }


def default_structure(project_root: Path) -> dict[str, Any]:
    """Create initial STRUCTURE.json dictionary."""
    return {
        "schema_version": "2.0.0",
        "root_path": str(project_root.resolve()),
        "files": {},
        "directories": {},
        "components": {
            "groups": {},
            "edges": [],
        },
        "stats": {
            "total_files": 0,
            "total_dirs": 0,
            "total_lines": 0,
            "by_language": {},
            "last_incremental_scan_at": None,
            "scan_duration_ms": 0,
            "incremental_updates": 0,
        },
    }


QUOTA_ERROR_RE = re.compile(
    r"(?:RESOURCE_EXHAUSTED|code\s*429|\b429\b|quota\s+reached|rate[\s_-]*limit|insufficient\s+credits?|credit\s+limit)",
    re.IGNORECASE,
)
UNAVAILABLE_ERROR_RE = re.compile(
    r"(?:model\s+unavailable|model\s+not\s+found|unknown\s+model(?:\s+key)?|MODEL_PLACEHOLDER_|"
    r"service\s+unavailable|server\s+(?:error|unavailable|restart)|overloaded|capacity|\b50[234]\b|"
    r"connection\s+(?:refused|reset|closed)|timed?\s*out)",
    re.IGNORECASE,
)
EXTERNAL_STOP_REASONS = frozenset(
    {
        "MAX_TOKEN_BUDGET_EXCEEDED",
        "MAX_INVOCATIONS",
        "MAX_FORCED_INVOCATIONS",
        "QUOTA_EXHAUSTED",
        "SERVER_OR_MODEL_UNAVAILABLE",
    }
)


def classify_stop_error(reason: str, err_msg: str) -> tuple[str, bool]:
    """Classify stop reason and whether an error is an external quota, model-host, or server failure."""
    raw_reason = (reason or "STOPPED").strip() or "STOPPED"
    if err_msg:
        if QUOTA_ERROR_RE.search(err_msg):
            eff = "QUOTA_EXHAUSTED" if raw_reason in ("NO_TOOL_CALL", "STOPPED", "ERROR") else raw_reason
            return eff, True
        if UNAVAILABLE_ERROR_RE.search(err_msg):
            eff = "SERVER_OR_MODEL_UNAVAILABLE" if raw_reason in ("NO_TOOL_CALL", "STOPPED", "ERROR") else raw_reason
            return eff, True
        if raw_reason in ("NO_TOOL_CALL", "STOPPED"):
            return "ERROR", False
    return raw_reason, raw_reason in EXTERNAL_STOP_REASONS


PLUGIN_MCP_INFRA_RE = re.compile(
    r"(?:^|/)\.gemini(?:/|$)|(?:^|/)(?:antigravity/+mcp|plugin_data|config/plugins)/|/mcp/[^/]+/instructions\.md$",
    re.IGNORECASE,
)


def is_plugin_or_mcp_infra_path(path_or_text: str) -> bool:
    """Return True if a path or title references external plugin/MCP host infrastructure."""
    norm = str(path_or_text or "").replace("\\", "/")
    return bool(PLUGIN_MCP_INFRA_RE.search(norm))


def is_external_integration_issue(
    issue: dict[str, Any],
    project_root: str | Path | None = None,
) -> bool:
    """Return True if an issue originates from plugin/MCP infrastructure outside the workspace."""
    if not isinstance(issue, dict):
        return False
    cat = str(issue.get("category") or "").strip().lower()
    if cat in ("external_integration", "plugin_integration"):
        return True
    if cat == "external_limit":
        return False
    file_path = str(issue.get("file_path") or "").strip()
    title = str(issue.get("title") or "")
    if is_plugin_or_mcp_infra_path(file_path) or is_plugin_or_mcp_infra_path(title):
        return True
    src = str(issue.get("source") or "").strip().lower()
    if project_root and file_path and src in (
        "hook:read_file",
        "hook:view_file",
        "hook:grep_search",
        "hook:find_by_name",
        "hook:list_dir",
    ):
        try:
            cand = Path(file_path)
            if cand.is_absolute():
                root_resolved = Path(project_root).resolve()
                return not cand.resolve().is_relative_to(root_resolved)
        except Exception:
            pass
    return False


def is_non_project_blocker_issue(
    issue: dict[str, Any],
    project_root: str | Path | None = None,
) -> bool:
    """Return True if an issue is an external host limit or plugin/MCP integration error, not a code blocker."""
    return is_external_limit_issue(issue) or is_external_integration_issue(issue, project_root)


def is_external_limit_issue(issue: dict[str, Any]) -> bool:
    """Return True if an issue is an external quota, host/model-unavailable, or server limit."""
    cat = issue.get("category")
    if cat == "external_limit":
        return True
    src = str(issue.get("source") or "")
    # Re-evaluate legacy uncategorized issues and hook:Stop issues read-only without rewriting disk records
    if cat not in (None, "") and src != "hook:Stop":
        return False
    title = str(issue.get("title") or "")
    details = str(issue.get("details") or "")
    combined = f"{title}\n{details}"
    if QUOTA_ERROR_RE.search(combined) or UNAVAILABLE_ERROR_RE.search(combined):
        return True
    if src == "hook:Stop":
        return any(ext_reason in title for ext_reason in EXTERNAL_STOP_REASONS)
    return False


TASK_CATEGORIES = ("development", "testing", "maintenance")
TASK_CATEGORY_UNCLASSIFIED = "unclassified"

VALIDATION_TASK_RE = re.compile(
    r"\b(continuity|test[_\s-]?plugin|testing[_\s-]?plugin|patch[_\s-]?\d+[_\s-]?test|smoke[_\s-]?test|test file)\b",
    re.IGNORECASE,
)


def collect_transient_paths(state: dict[str, Any]) -> set[str]:
    """Collect relative paths of transient create-then-delete session artifacts."""
    transient_paths: set[str] = set()
    for rf in state.get("recent_files", []):
        if rf.get("transient_in_session") and rf.get("path"):
            transient_paths.add(str(rf["path"]))
    for fname, meta in (state.get("session_file_lifecycle") or {}).items():
        if isinstance(meta, dict) and meta.get("transient_in_session"):
            transient_paths.add(str(fname))
    return transient_paths


def is_validation_or_test_task(task: dict[str, Any] | None, transient_paths: set[str]) -> bool:
    """Heuristically identify validation/testing tasks read-only without rewriting persisted categories."""
    if not isinstance(task, dict):
        return False
    if get_task_category_label(task) == "testing":
        return True
    task_files = [str(f) for f in (task.get("files") or task.get("files_touched") or []) if f]
    if any(f in transient_paths for f in task_files):
        return True
    return bool(VALIDATION_TASK_RE.search(str(task.get("title") or "")))


def assess_development_stage(
    state: dict[str, Any],
    project_root: str | Path | None = None,
) -> tuple[str, str, str | None]:
    """Assess development stage honestly; return UNKNOWN if no substantive dev/blocker evidence exists."""
    stage_obj = state.get("development_stage")
    if isinstance(stage_obj, dict) and stage_obj.get("provenance") == PROVENANCE_VERIFIED:
        return str(stage_obj.get("value", "UNKNOWN")), PROVENANCE_VERIFIED, None

    eff_root = project_root or (state.get("project") or {}).get("root_path")
    open_blockers = [
        i
        for i in state.get("errors_and_issues", [])
        if i.get("status", "open") != "resolved" and not is_non_project_blocker_issue(i, eff_root)
    ]
    if open_blockers:
        return "debugging", PROVENANCE_INFERRED, None

    substantive_files = [rf for rf in state.get("recent_files", []) if not rf.get("transient_in_session")]
    if any(
        rf.get("path", "").startswith("tests/")
        or "test_" in rf.get("path", "")
        or ".test." in rf.get("path", "")
        or ".spec." in rf.get("path", "")
        for rf in substantive_files[:5]
    ):
        return "testing", PROVENANCE_INFERRED, None

    app_substantive = [
        rf for rf in substantive_files if not VALIDATION_TASK_RE.search(str(rf.get("path") or ""))
    ]
    tasks = state.get("tasks", {})
    all_tasks = [
        *(tasks.get("completed") or []),
        *([tasks["current"]] if tasks.get("current") else []),
    ]
    has_explicit_dev_task = any(get_task_category_label(t) == "development" for t in all_tasks)
    if app_substantive or has_explicit_dev_task:
        return "implementation", PROVENANCE_INFERRED, None

    return (
        "UNKNOWN",
        PROVENANCE_UNKNOWN,
        "No substantive application development or source file changes observed in tracked sessions.",
    )


def normalize_task_category(category: str | None) -> str | None:
    """Validate optional explicit task category; preserve omitted/empty as unclassified (None)."""
    if category is None:
        return None
    clean = str(category).strip().lower()
    if not clean or clean == TASK_CATEGORY_UNCLASSIFIED:
        return None
    if clean not in TASK_CATEGORIES:
        raise ValueError(
            f"Unsupported task category {category!r}; expected one of: {', '.join(TASK_CATEGORIES)}"
        )
    return clean


def get_task_category_label(task: dict[str, Any] | None) -> str:
    """Return a task's explicit category or 'unclassified' without mutating legacy task dicts."""
    if not isinstance(task, dict):
        return TASK_CATEGORY_UNCLASSIFIED
    raw = task.get("category")
    if isinstance(raw, str):
        clean = raw.strip().lower()
        if clean in TASK_CATEGORIES:
            return clean
    return TASK_CATEGORY_UNCLASSIFIED


def resolve_attribution(conversation_id: str | None = None) -> tuple[str, str]:
    """Return (conversation_id, attribution_provenance) without fabricating or guessing identity."""
    raw = str(conversation_id or "").strip()
    if raw and raw.lower() not in ("unknown", "_default", "none", "null"):
        return raw, PROVENANCE_VERIFIED
    return PROVENANCE_UNKNOWN, PROVENANCE_UNKNOWN
