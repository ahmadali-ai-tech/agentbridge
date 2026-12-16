"""Incremental project structure, diff, tech-stack, and dependency tracker."""

from __future__ import annotations

import ast
from collections import Counter
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import time
from typing import Any

from .models import (
    IGNORED_DIRS,
    IGNORED_EXTENSIONS,
    MAX_TRACKED_FILE_BYTES,
    PROVENANCE_VERIFIED,
    classify_component_role,
    detect_language,
    is_dependency_or_config,
    is_ignored_dir_name,
    normalize_rel_path,
    utc_now_iso,
)
from .security import is_secret_file, redact_lines


JS_IMPORT_RE = re.compile(
    r"""(?:import\s+(?:[\w*{}\s,]+\s+from\s+)?|export\s+[\w*{}\s,]+\s+from\s+|require\s*\(\s*)['"]([^'"]+)['"]"""
)
DEF_SYMBOL_RE = re.compile(
    r"^\s*(?:async\s+)?(?:def|class|function|const|let|export\s+(?:default\s+)?(?:function|class|const|interface|type))\s+([A-Za-z_][A-Za-z0-9_]*)",
    re.MULTILINE,
)

MAX_CACHED_LINES = 600


def _should_ignore_path(rel_path: str) -> bool:
    """Return True if a relative path falls inside ignored directories or binary extensions."""
    parts = Path(rel_path).parts
    if any(is_ignored_dir_name(part) for part in parts[:-1]):
        return True
    name = parts[-1] if parts else ""
    if name in IGNORED_DIRS or is_ignored_dir_name(name):
        return True
    if Path(name).suffix.lower() in IGNORED_EXTENSIONS:
        return True
    return False


def _read_text_safe(file_path: Path, max_bytes: int = MAX_TRACKED_FILE_BYTES) -> str | None:
    """Read UTF-8 text safely up to max_bytes; return None for binary/oversized files."""
    try:
        if file_path.stat().st_size > max_bytes:
            return None
        raw = file_path.read_bytes()
        if b"\x00" in raw[:4096]:
            return None
        return raw.decode("utf-8", errors="replace")
    except OSError:
        return None


def _sha256_bytes(file_path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    try:
        with file_path.open("rb") as f:
            while chunk := f.read(65536):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def _extract_symbols(text: str, rel_path: str) -> list[str]:
    """Extract top-level functions/classes/symbols for structural context."""
    ext = Path(rel_path).suffix.lower()
    symbols: list[str] = []
    if ext == ".py":
        try:
            tree = ast.parse(text)
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    symbols.append(node.name)
            return symbols[:25]
        except SyntaxError:
            pass
    for match in DEF_SYMBOL_RE.finditer(text):
        sym = match.group(1)
        if sym not in symbols:
            symbols.append(sym)
        if len(symbols) >= 25:
            break
    if ext in {".c", ".cc", ".cpp"} and "main" not in symbols and re.search(r"\bint\s+main\s*\(", text):
        symbols.append("main")
    return symbols


def _extract_imports(text: str, rel_path: str) -> list[str]:
    """Extract raw import targets from Python or JS/TS source files."""
    ext = Path(rel_path).suffix.lower()
    imports: list[str] = []
    if ext == ".py":
        try:
            tree = ast.parse(text)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        imports.append(alias.name)
                elif isinstance(node, ast.ImportFrom):
                    prefix = "." * node.level
                    mod = node.module or ""
                    imports.append(f"{prefix}{mod}")
        except SyntaxError:
            pass
    elif ext in {".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".tsx"}:
        for match in JS_IMPORT_RE.finditer(text):
            imports.append(match.group(1))
    seen: set[str] = set()
    unique: list[str] = []
    for imp in imports:
        if imp and imp not in seen:
            seen.add(imp)
            unique.append(imp)
    return unique[:30]


def _resolve_import_edge(source_rel: str, raw_import: str, active_files: set[str]) -> str | None:
    """Resolve an import string to a project-relative file path if internal."""
    source_dir = Path(source_rel).parent
    ext = Path(source_rel).suffix.lower()

    if ext == ".py":
        if raw_import.startswith("."):
            dots = len(raw_import) - len(raw_import.lstrip("."))
            mod = raw_import[dots:]
            base = source_dir
            for _ in range(max(0, dots - 1)):
                base = base.parent
            mod_parts = mod.split(".") if mod else []
            candidate_base = (base / "/".join(mod_parts)).as_posix() if mod_parts else base.as_posix()
        else:
            candidate_base = raw_import.replace(".", "/")
        for suffix in (".py", "/__init__.py"):
            cand = f"{candidate_base}{suffix}".lstrip("./")
            if cand in active_files and cand != source_rel:
                return cand
            src_cand = f"src/{cand}"
            if src_cand in active_files and src_cand != source_rel:
                return src_cand
        return None

    if raw_import.startswith("."):
        joined = source_dir / raw_import
        norm = Path(os.path.normpath(joined.as_posix())).as_posix()
        for suffix in ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", "/index.ts", "/index.js"):
            cand = f"{norm}{suffix}"
            if cand in active_files and cand != source_rel:
                return cand
    return None


def _compute_diff_summary(
    old_lines: list[str] | None, new_text: str | None, old_line_count: int, new_line_count: int
) -> dict[str, Any]:
    """Compute concise, secret-redacted diff stats and changed lines between revisions."""
    if new_text is None:
        delta = new_line_count - old_line_count
        return {
            "lines_added": max(0, delta),
            "lines_removed": max(0, -delta),
            "summary": f"Line count changed ({old_line_count} -> {new_line_count}).",
            "preview_hunks": [],
        }

    new_lines = redact_lines(new_text.splitlines())
    if not old_lines:
        return {
            "lines_added": len(new_lines),
            "lines_removed": 0,
            "summary": f"File populated with {len(new_lines)} lines.",
            "preview_hunks": [],
        }

    safe_old = redact_lines(old_lines)
    diff_iter = list(
        difflib.unified_diff(safe_old, new_lines, fromfile="before", tofile="after", n=1, lineterm="")
    )
    added = sum(1 for line in diff_iter if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in diff_iter if line.startswith("-") and not line.startswith("---"))

    hunk_snippets: list[str] = []
    for line in diff_iter:
        if line.startswith("@@") or (
            (line.startswith("+") or line.startswith("-"))
            and not line.startswith("+++")
            and not line.startswith("---")
        ):
            hunk_snippets.append(line[:120])
        if len(hunk_snippets) >= 8:
            break

    summary = (
        "Metadata or whitespace updated."
        if (added == 0 and removed == 0)
        else f"+{added} / -{removed} lines (total {len(new_lines)} lines)"
    )

    return {
        "lines_added": added,
        "lines_removed": removed,
        "summary": summary,
        "preview_hunks": hunk_snippets,
    }


NON_CODE_LANGUAGES = frozenset(
    {"Text", "TXT", "SPEC", "LOG", "INI", "CFG", "CSV", "CONF", "RST", "EXAMPLE", "SAMPLE", "TEMPLATE", "DIST"}
)


def detect_tech_stack(project_root: Path, structure: dict[str, Any]) -> dict[str, Any]:
    """Detect languages, frameworks, tools, and package managers from project files."""
    files = structure.get("files", {})
    active = {p: info for p, info in files.items() if not info.get("deleted")}

    lang_counts: Counter[str] = Counter()
    detected_configs: list[str] = []
    frameworks: set[str] = set()
    tools: set[str] = set()
    package_managers: set[str] = set()

    ignored_langs = NON_CODE_LANGUAGES | {"Markdown", "MDX", "JSON", "JSONC", "SVG", "Redacted", "YAML", "TOML", "XML"}
    doc_fallback_langs: Counter[str] = Counter()
    for rel_path, info in active.items():
        lang = info.get("language")
        if lang and lang not in ignored_langs:
            lang_counts[lang] += 1
        elif lang in {"Markdown", "MDX"}:
            doc_fallback_langs[lang] += 1
        name = Path(rel_path).name.lower()
        if is_dependency_or_config(rel_path):
            detected_configs.append(rel_path)

        if name == "package.json":
            package_managers.add("npm/node")
            pkg_text = _read_text_safe(project_root / rel_path, max_bytes=128 * 1024)
            if pkg_text:
                try:
                    pkg = json.loads(pkg_text)
                    deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
                    for fw_key, fw_label in [
                        ("react", "React"),
                        ("next", "Next.js"),
                        ("vue", "Vue"),
                        ("svelte", "Svelte"),
                        ("@angular/core", "Angular"),
                        ("express", "Express"),
                        ("fastify", "Fastify"),
                        ("@nestjs/core", "NestJS"),
                        ("tailwindcss", "Tailwind CSS"),
                        ("vite", "Vite"),
                        ("vitest", "Vitest"),
                        ("jest", "Jest"),
                        ("@modelcontextprotocol/sdk", "MCP SDK"),
                    ]:
                        if fw_key in deps:
                            frameworks.add(fw_label)
                    if "typescript" in deps:
                        tools.add("TypeScript Compiler")
                except json.JSONDecodeError:
                    pass
        elif name in {"requirements.txt", "pyproject.toml", "pipfile"}:
            package_managers.add("pip/python")
            req_text = (_read_text_safe(project_root / rel_path, max_bytes=64 * 1024) or "").lower()
            for fw_key, fw_label in [
                ("fastapi", "FastAPI"),
                ("django", "Django"),
                ("flask", "Flask"),
                ("sqlalchemy", "SQLAlchemy"),
                ("alembic", "Alembic"),
                ("mcp", "MCP"),
                ("pydantic", "Pydantic"),
            ]:
                if fw_key in req_text:
                    frameworks.add(fw_label)
            if "pytest" in req_text:
                tools.add("pytest")
        elif name == "cargo.toml":
            package_managers.add("cargo")
            cargo_text = (_read_text_safe(project_root / rel_path, max_bytes=64 * 1024) or "").lower()
            for fw_key, fw_label in [
                ("tokio", "Tokio"),
                ("axum", "Axum"),
                ("actix-web", "Actix Web"),
                ("serde", "Serde"),
                ("clap", "Clap"),
            ]:
                if fw_key in cargo_text:
                    frameworks.add(fw_label)
        elif name == "go.mod":
            package_managers.add("go modules")
            go_text = (_read_text_safe(project_root / rel_path, max_bytes=64 * 1024) or "").lower()
            for fw_key, fw_label in [
                ("gin-gonic/gin", "Gin"),
                ("labstack/echo", "Echo"),
                ("gofiber/fiber", "Fiber"),
                ("spf13/cobra", "Cobra"),
            ]:
                if fw_key in go_text:
                    frameworks.add(fw_label)
        elif name == "pom.xml":
            package_managers.add("maven")
            pom_text = (_read_text_safe(project_root / rel_path, max_bytes=128 * 1024) or "").lower()
            if "spring-boot" in pom_text:
                frameworks.add("Spring Boot")
            if "junit" in pom_text:
                frameworks.add("JUnit")
        elif name in {"build.gradle", "build.gradle.kts"}:
            package_managers.add("gradle")
            gradle_text = (_read_text_safe(project_root / rel_path, max_bytes=128 * 1024) or "").lower()
            if "spring-boot" in gradle_text or "org.springframework.boot" in gradle_text:
                frameworks.add("Spring Boot")
            if "junit" in gradle_text:
                frameworks.add("JUnit")
        elif name == "cmakelists.txt":
            tools.add("CMake")
            cm_text = (_read_text_safe(project_root / rel_path, max_bytes=128 * 1024) or "").lower()
            if "gtest" in cm_text or "googletest" in cm_text:
                frameworks.add("GoogleTest")
        elif name == "gemfile":
            package_managers.add("bundler")
        elif name == "composer.json":
            package_managers.add("composer")
        elif name == "plugin.json":
            frameworks.add("Google Antigravity Plugin")
        elif name == "hooks.json":
            tools.add("Antigravity Lifecycle Hooks")
        elif name == "mcp_config.json":
            tools.add("Model Context Protocol (MCP)")
        elif name in {"dockerfile", "docker-compose.yml", "docker-compose.yaml"}:
            tools.add("Docker")
        elif name == "tsconfig.json":
            tools.add("TypeScript Compiler")
        elif name == "makefile":
            tools.add("Make")

    languages = [lang for lang, _ in lang_counts.most_common(8)]
    if not languages and doc_fallback_langs:
        languages = [lang for lang, _ in doc_fallback_langs.most_common(3)]
    return {
        "languages": languages,
        "frameworks": sorted(frameworks),
        "tools": sorted(tools),
        "package_managers": sorted(package_managers),
        "detected_configs": sorted(detected_configs)[:20],
        "provenance": PROVENANCE_VERIFIED,
    }


def _inspect_single_file(
    project_root: Path,
    rel_path: str,
    existing_entry: dict[str, Any] | None,
    task_id: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Incrementally inspect one file; secret files never have content or diffs stored."""
    abs_path = project_root / rel_path
    now = utc_now_iso()

    if not abs_path.exists() or not abs_path.is_file():
        if existing_entry and not existing_entry.get("deleted"):
            updated = {
                **existing_entry,
                "deleted": True,
                "last_action": "deleted",
                "last_modified": now,
            }
            event = {
                "path": rel_path,
                "action": "deleted",
                "timestamp": now,
                "lines_added": 0,
                "lines_removed": existing_entry.get("line_count", 0),
                "summary": f"Deleted ({existing_entry.get('line_count', 0)} lines removed).",
                "preview_hunks": [],
                "sha256": "",
                "provenance": PROVENANCE_VERIFIED,
            }
            return updated, event
        return existing_entry or {}, None

    try:
        st = abs_path.stat()
    except OSError:
        return existing_entry or {}, None

    mtime_ns = st.st_mtime_ns
    size = st.st_size

    if (
        existing_entry
        and not existing_entry.get("deleted")
        and existing_entry.get("mtime_ns") == mtime_ns
        and existing_entry.get("size") == size
    ):
        return existing_entry, None

    secret = is_secret_file(rel_path)
    if secret:
        # Never read, hash, or cache contents of secret files (.env, *.key, credentials, etc.)
        is_new = existing_entry is None or existing_entry.get("deleted", False)
        action = "created" if is_new else "modified"
        task_ids = list(existing_entry.get("task_ids", [])) if existing_entry else []
        if task_id and task_id not in task_ids:
            task_ids.append(task_id)
        updated = {
            "path": rel_path,
            "size": size,
            "mtime_ns": mtime_ns,
            "sha256": "[REDACTED_SECRET_FILE]",
            "line_count": 0,
            "language": "Redacted",
            "role": "config",
            "symbols": [],
            "imports": [],
            "task_ids": task_ids,
            "last_modified": now,
            "last_action": action,
            "deleted": False,
            "secret_redacted": True,
            "_cached_lines": [],
        }
        change_event = {
            "path": rel_path,
            "action": action,
            "timestamp": now,
            "lines_added": 0,
            "lines_removed": 0,
            "summary": "Secret/credential file modified (content & diff redacted for security).",
            "preview_hunks": [],
            "sha256": "[REDACTED]",
            "provenance": PROVENANCE_VERIFIED,
        }
        return updated, change_event

    new_hash = _sha256_bytes(abs_path)
    if existing_entry and not existing_entry.get("deleted") and existing_entry.get("sha256") == new_hash:
        updated = {**existing_entry, "mtime_ns": mtime_ns, "size": size}
        return updated, None

    text = _read_text_safe(abs_path)
    raw_lines = text.splitlines() if text is not None else []
    line_count = len(raw_lines) if text is not None else 0
    language = detect_language(rel_path)
    role = classify_component_role(rel_path)
    symbols = _extract_symbols(text, rel_path) if text is not None else []
    imports = _extract_imports(text, rel_path) if text is not None else []
    cached_preview = redact_lines(raw_lines[:MAX_CACHED_LINES]) if text is not None else []

    is_new = existing_entry is None or existing_entry.get("deleted", False)
    action = "created" if is_new else "modified"

    old_lines = existing_entry.get("_cached_lines") if existing_entry else None
    old_count = existing_entry.get("line_count", 0) if existing_entry else 0
    diff_info = _compute_diff_summary(old_lines, text, old_count, line_count)
    if (diff_info["lines_added"] + diff_info["lines_removed"]) > 50 and symbols:
        diff_info["summary"] = f"{diff_info['summary']}; symbols: {', '.join(symbols[:4])}"

    task_ids = list(existing_entry.get("task_ids", [])) if existing_entry else []
    if task_id and task_id not in task_ids:
        task_ids.append(task_id)

    updated = {
        "path": rel_path,
        "size": size,
        "mtime_ns": mtime_ns,
        "sha256": new_hash,
        "line_count": line_count,
        "language": language,
        "role": role,
        "symbols": symbols,
        "imports": imports,
        "task_ids": task_ids,
        "last_modified": now,
        "last_action": action,
        "deleted": False,
        "secret_redacted": False,
        "_cached_lines": cached_preview,
    }

    change_event = {
        "path": rel_path,
        "action": action,
        "timestamp": now,
        "lines_added": diff_info["lines_added"],
        "lines_removed": diff_info["lines_removed"],
        "summary": diff_info["summary"],
        "preview_hunks": diff_info["preview_hunks"],
        "sha256": new_hash,
        "provenance": PROVENANCE_VERIFIED,
    }
    return updated, change_event


def _rebuild_structure_indexes(structure: dict[str, Any]) -> None:
    """Recompute directory tree, component dependency edges, and aggregate stats."""
    files = structure.get("files", {})
    active = {p: info for p, info in files.items() if not info.get("deleted")}
    active_set = set(active.keys())

    dirs: dict[str, dict[str, Any]] = {}
    by_lang: Counter[str] = Counter()
    groups: dict[str, list[str]] = {}
    edges: list[dict[str, str]] = []
    total_lines = 0

    for rel_path, info in sorted(active.items()):
        parent = Path(rel_path).parent.as_posix()
        dir_key = "." if parent in ("", ".") else parent
        dir_entry = dirs.setdefault(dir_key, {"file_count": 0, "roles": [], "sample_files": []})
        dir_entry["file_count"] += 1
        role = info.get("role", "core")
        if role not in dir_entry["roles"]:
            dir_entry["roles"].append(role)
        if len(dir_entry["sample_files"]) < 5 and not is_secret_file(rel_path):
            dir_entry["sample_files"].append(Path(rel_path).name)

        lang = info.get("language", "Text")
        by_lang[lang] += 1
        total_lines += int(info.get("line_count", 0))
        groups.setdefault(role, []).append(rel_path)

        for imp in info.get("imports", []):
            target = _resolve_import_edge(rel_path, imp, active_set)
            if target:
                edges.append({"from": rel_path, "to": target, "type": "imports"})

    structure["directories"] = dirs
    structure["components"] = {"groups": groups, "edges": edges[:200]}
    stats = structure.setdefault("stats", {})
    stats["total_files"] = len(active)
    stats["total_dirs"] = len(dirs)
    stats["total_lines"] = total_lines
    stats["by_language"] = dict(by_lang.most_common())


def sync_structure(
    project_root: Path,
    structure: dict[str, Any],
    target_paths: list[str] | None = None,
    task_id: str | None = None,
) -> dict[str, Any]:
    """Incrementally synchronize structure for target_paths or entire project."""
    t0 = time.perf_counter()
    files_map: dict[str, dict[str, Any]] = structure.setdefault("files", {})
    changes: list[dict[str, Any]] = []

    if target_paths:
        for raw_path in target_paths:
            rel_path = normalize_rel_path(raw_path, project_root)
            if _should_ignore_path(rel_path):
                continue
            existing = files_map.get(rel_path)
            updated, event = _inspect_single_file(project_root, rel_path, existing, task_id=task_id)
            if updated:
                files_map[rel_path] = updated
            if event:
                changes.append(event)
    else:
        seen_rel_paths: set[str] = set()
        for dirpath, dirnames, filenames in os.walk(project_root):
            dirnames[:] = sorted(d for d in dirnames if not is_ignored_dir_name(d))
            for fname in sorted(filenames):
                abs_file = Path(dirpath) / fname
                rel_path = normalize_rel_path(abs_file, project_root)
                if _should_ignore_path(rel_path):
                    continue
                seen_rel_paths.add(rel_path)
                existing = files_map.get(rel_path)
                updated, event = _inspect_single_file(
                    project_root, rel_path, existing, task_id=task_id
                )
                if updated:
                    files_map[rel_path] = updated
                if event:
                    changes.append(event)

        for rel_path, existing in list(files_map.items()):
            if rel_path not in seen_rel_paths and not existing.get("deleted"):
                updated, event = _inspect_single_file(
                    project_root, rel_path, existing, task_id=task_id
                )
                if updated:
                    files_map[rel_path] = updated
                if event:
                    changes.append(event)

    _rebuild_structure_indexes(structure)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    stats = structure.setdefault("stats", {})
    stats["last_incremental_scan_at"] = utc_now_iso()
    stats["scan_duration_ms"] = elapsed_ms
    stats["incremental_updates"] = int(stats.get("incremental_updates", 0)) + 1

    return {
        "changes": changes,
        "created": [c for c in changes if c["action"] == "created"],
        "modified": [c for c in changes if c["action"] == "modified"],
        "deleted": [c for c in changes if c["action"] == "deleted"],
        "scan_duration_ms": elapsed_ms,
        "mode": "targeted" if target_paths else "incremental_walk",
    }
