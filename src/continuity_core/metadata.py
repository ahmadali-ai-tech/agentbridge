"""Project-agnostic metadata, overview, entry-point, and command discovery."""

from __future__ import annotations

import json
from pathlib import Path
import re
import tomllib
from typing import Any
import xml.etree.ElementTree as ET

from .models import PROVENANCE_UNKNOWN, PROVENANCE_VERIFIED
from .security import is_secret_file, redact_secrets


README_CANDIDATES = ("README.md", "readme.md", "README.rst", "README.txt", "README")
ENTRY_FILENAMES = frozenset(
    {
        "main.py",
        "app.py",
        "server.py",
        "cli.py",
        "main.ts",
        "main.tsx",
        "index.ts",
        "index.tsx",
        "index.js",
        "app.tsx",
        "app.jsx",
        "main.rs",
        "lib.rs",
        "main.go",
        "main.java",
        "program.cs",
        "main.cpp",
        "main.cc",
        "main.c",
    }
)
SCRIPT_CATEGORY_MAP = {
    "test": "test",
    "test:unit": "test",
    "test:e2e": "test",
    "check": "test",
    "build": "build",
    "compile": "build",
    "lint": "lint",
    "typecheck": "lint",
    "dev": "run",
    "start": "run",
    "serve": "run",
}
BADGE_OR_LINK_LINE_RE = re.compile(r"^\s*(?:\[!\[|!\[|<img\b|<a\b|<div\b|<p\b|\[!)", re.IGNORECASE)
CMAKE_EXEC_RE = re.compile(r"add_executable\s*\(\s*([^\s\)]+)\s+([^)]+)\)", re.IGNORECASE)
CMAKE_PKG_RE = re.compile(r"find_package\s*\(\s*([A-Za-z0-9_+-]+)", re.IGNORECASE)
MAKEFILE_TARGET_RE = re.compile(r"^([A-Za-z0-9_.-]+)\s*:(?!=)")
ENTRY_SIGNATURE_PATTERNS = {
    ".py": re.compile(r"""if\s+__name__\s*==\s*['"]__main__['"]\s*:"""),
    ".c": re.compile(r"\bint\s+main\s*\("),
    ".cc": re.compile(r"\bint\s+main\s*\("),
    ".cpp": re.compile(r"\bint\s+main\s*\("),
    ".go": re.compile(r"(?s)\bpackage\s+main\b.*\bfunc\s+main\s*\("),
    ".rs": re.compile(r"\bfn\s+main\s*\("),
    ".java": re.compile(r"\bpublic\s+static\s+void\s+main\s*\("),
}
README_CMD_RE = re.compile(
    r"^(?:python(?:\d+(?:\.\d+)?)?\s+(?:-m\s+\S+|\S+\.py\b).*|pytest\b.*|(?:npm|pnpm|yarn)\s+(?:run\s+\S+|test|build|dev|start)|cargo\s+(?:build|test|run)\b.*|go\s+(?:build|test|run)\b.*|cmake\s+.*|ctest\s+.*|make\s+\S+.*|mvn\s+\S+.*|(?:\./)?gradlew\s+\S+.*|(?:\.\\|\./)scripts[/\\]\S+.*|docker\s+compose\s+.*)$",
    re.IGNORECASE,
)


def _read_safe(path: Path, max_bytes: int = 128 * 1024) -> str | None:
    try:
        if not path.exists() or not path.is_file() or path.stat().st_size > max_bytes:
            return None
        raw = path.read_bytes()
        if b"\x00" in raw[:2048]:
            return None
        return raw.decode("utf-8", errors="replace")
    except OSError:
        return None


def _extract_readme_summary(text: str) -> str:
    """Extract the first substantive prose paragraph from README text."""
    lines = text.splitlines()
    in_code = False
    para: list[str] = []

    for raw_line in lines:
        stripped = raw_line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_code = not in_code
            if para:
                break
            continue
        if in_code:
            continue
        if not stripped:
            if para:
                break
            continue
        if stripped.startswith(("#", ">", "---", "===", "***", "|", "- ", "* ")):
            if para:
                break
            continue
        if BADGE_OR_LINK_LINE_RE.match(stripped):
            continue
        # Strip inline markdown links [label](url) -> label and bold/code markers lightly
        clean = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", stripped)
        clean = clean.replace("**", "").replace("__", "").strip()
        if len(clean) >= 12:
            para.append(clean)
            if sum(len(p) for p in para) >= 280:
                break

    summary = redact_secrets(" ".join(para).strip())
    if len(summary) > 360:
        summary = summary[:357].rstrip() + "..."
    return summary


def _extract_manifest_overview(
    project_root: Path, active_files: dict[str, dict[str, Any]]
) -> tuple[str, str]:
    """Try extracting a verified description from common manifest files (shallowest first)."""
    manifests = sorted(
        (p for p in active_files if Path(p).name.lower() in {"pyproject.toml", "package.json", "cargo.toml", "pom.xml", "composer.json", "plugin.json"}),
        key=lambda p: (len(Path(p).parts), p),
    )
    for rel_path in manifests:
        if is_secret_file(rel_path):
            continue
        name = Path(rel_path).name.lower()
        text = _read_safe(project_root / rel_path)
        if not text:
            continue

        desc = ""
        if name in {"pyproject.toml", "cargo.toml"}:
            try:
                data = tomllib.loads(text)
                if name == "pyproject.toml":
                    desc = str(
                        data.get("project", {}).get("description")
                        or data.get("tool", {}).get("poetry", {}).get("description")
                        or ""
                    ).strip()
                else:
                    desc = str(data.get("package", {}).get("description") or "").strip()
            except tomllib.TOMLDecodeError:
                pass
        elif name in {"package.json", "composer.json", "plugin.json"}:
            try:
                data = json.loads(text)
                desc = str(data.get("description") or "").strip()
            except json.JSONDecodeError:
                pass
        elif name == "pom.xml":
            try:
                root_el = ET.fromstring(text)
                for child in root_el:
                    if child.tag.endswith("description") and child.text:
                        desc = child.text.strip()
                        break
            except ET.ParseError:
                pass

        if desc and len(desc) >= 6:
            return redact_secrets(desc[:360]), rel_path
    return "", ""


def discover_project_overview(
    project_root: Path, active_files: dict[str, dict[str, Any]]
) -> tuple[str, str, str]:
    """Return (overview_text, provenance, source_label) from README or manifests."""
    # Prefer root README prose when substantive, otherwise manifest description
    for cand in README_CANDIDATES:
        for rel_path in active_files:
            if Path(rel_path).parent == Path(".") and rel_path.lower() == cand.lower():
                text = _read_safe(project_root / rel_path)
                if text:
                    summary = _extract_readme_summary(text)
                    if summary:
                        return summary, PROVENANCE_VERIFIED, rel_path

    manifest_desc, manifest_src = _extract_manifest_overview(project_root, active_files)
    if manifest_desc:
        return manifest_desc, PROVENANCE_VERIFIED, manifest_src

    return (
        "No README or manifest description found; project overview is unknown.",
        PROVENANCE_UNKNOWN,
        "none",
    )


def _node_runner_for_dir(parent_dir: str, active_files: dict[str, dict[str, Any]]) -> str:
    prefix = "" if parent_dir == "." else f"{parent_dir}/"
    if f"{prefix}pnpm-lock.yaml" in active_files or "pnpm-lock.yaml" in active_files:
        return "pnpm"
    if f"{prefix}yarn.lock" in active_files or "yarn.lock" in active_files:
        return "yarn"
    return "npm"


def discover_commands_and_entry_points(
    project_root: Path, active_files: dict[str, dict[str, Any]]
) -> tuple[list[dict[str, str]], list[str]]:
    """Dynamically discover documented build/test/run commands and entry points."""
    commands: list[dict[str, str]] = []
    entry_points: list[str] = []
    seen_cmds: set[tuple[str, str]] = set()

    def add_cmd(command: str, cwd: str, source_file: str, category: str) -> None:
        key = (command, cwd)
        if key not in seen_cmds:
            seen_cmds.add(key)
            commands.append(
                {
                    "command": command,
                    "cwd": cwd,
                    "source_file": source_file,
                    "category": category,
                    "provenance": PROVENANCE_VERIFIED,
                }
            )

    sorted_paths = sorted(active_files.keys(), key=lambda p: (len(Path(p).parts), p))
    has_python_tests = any(
        info.get("role") == "test" and info.get("language") == "Python"
        for info in active_files.values()
    )

    for rel_path in sorted_paths:
        if is_secret_file(rel_path):
            continue
        p = Path(rel_path)
        name = p.name.lower()
        parent = p.parent.as_posix() or "."
        if parent == "":
            parent = "."

        # Standard entry-point filename detection
        if name in ENTRY_FILENAMES or (name.startswith("run_") and p.suffix.lower() == ".py"):
            if rel_path not in entry_points:
                entry_points.append(rel_path)

        if name == "package.json":
            text = _read_safe(project_root / rel_path)
            if not text:
                continue
            try:
                pkg = json.loads(text)
            except json.JSONDecodeError:
                continue
            runner = _node_runner_for_dir(parent, active_files)
            scripts = pkg.get("scripts") or {}
            if isinstance(scripts, dict):
                for script_name in ("test", "build", "lint", "typecheck", "dev", "start", "check"):
                    if script_name in scripts:
                        cat = SCRIPT_CATEGORY_MAP.get(script_name, "run")
                        cmd_str = f"{runner} test" if script_name == "test" and runner == "npm" else f"{runner} run {script_name}"
                        add_cmd(cmd_str, parent, rel_path, cat)
            main_entry = pkg.get("main")
            if isinstance(main_entry, str) and main_entry.strip():
                cand = (Path(parent) / main_entry).as_posix() if parent != "." else main_entry
                if cand in active_files and cand not in entry_points:
                    entry_points.append(cand)

        elif name == "pyproject.toml":
            text = _read_safe(project_root / rel_path)
            if not text:
                continue
            try:
                data = tomllib.loads(text)
            except tomllib.TOMLDecodeError:
                continue
            deps_blob = json.dumps(data).lower()
            if "pytest" in deps_blob or has_python_tests:
                add_cmd("pytest", parent, rel_path, "test")
            if "ruff" in deps_blob:
                add_cmd("ruff check .", parent, rel_path, "lint")
            scripts = data.get("project", {}).get("scripts") or {}
            if isinstance(scripts, dict):
                for script_cmd, target in scripts.items():
                    mod = str(target).split(":", 1)[0].replace(".", "/") + ".py"
                    for prefix in ("", "src/", "backend/"):
                        cand = f"{prefix}{mod}"
                        if cand in active_files and cand not in entry_points:
                            entry_points.append(cand)
                    add_cmd(str(script_cmd), parent, rel_path, "run")

        elif name in {"requirements.txt", "pytest.ini", "tox.ini"}:
            text = (_read_safe(project_root / rel_path) or "").lower()
            if "pytest" in text or name == "pytest.ini":
                add_cmd("pytest", parent, rel_path, "test")

        elif name == "cargo.toml":
            add_cmd("cargo test", parent, rel_path, "test")
            add_cmd("cargo build", parent, rel_path, "build")

        elif name == "go.mod":
            add_cmd("go test ./...", parent, rel_path, "test")
            add_cmd("go build ./...", parent, rel_path, "build")

        elif name == "pom.xml":
            add_cmd("mvn test", parent, rel_path, "test")
            add_cmd("mvn package", parent, rel_path, "build")

        elif name in {"build.gradle", "build.gradle.kts"}:
            prefix = "" if parent == "." else f"{parent}/"
            gradle_bin = "./gradlew" if f"{prefix}gradlew" in active_files or "gradlew" in active_files else "gradle"
            add_cmd(f"{gradle_bin} test", parent, rel_path, "test")
            add_cmd(f"{gradle_bin} build", parent, rel_path, "build")

        elif name == "cmakelists.txt":
            text = _read_safe(project_root / rel_path) or ""
            add_cmd("cmake -B build && cmake --build build", parent, rel_path, "build")
            if "enable_testing" in text.lower() or "gtest" in text.lower() or "add_test" in text.lower():
                add_cmd("ctest --test-dir build --output-on-failure", parent, rel_path, "test")
            for match in CMAKE_EXEC_RE.finditer(text):
                src_tokens = match.group(2).split()
                for tok in src_tokens:
                    cand = (Path(parent) / tok).as_posix() if parent != "." else tok
                    if cand in active_files and cand not in entry_points:
                        entry_points.append(cand)

        elif name == "makefile":
            text = _read_safe(project_root / rel_path) or ""
            for line in text.splitlines():
                m = MAKEFILE_TARGET_RE.match(line)
                if m:
                    tgt = m.group(1)
                    if tgt in SCRIPT_CATEGORY_MAP:
                        add_cmd(f"make {tgt}", parent, rel_path, SCRIPT_CATEGORY_MAP[tgt])

        elif name in {"docker-compose.yml", "docker-compose.yaml"}:
            add_cmd("docker compose up --build", parent, rel_path, "run")

        # Generic source signature check for entry points not named main.*
        elif p.suffix.lower() in ENTRY_SIGNATURE_PATTERNS and rel_path not in entry_points:
            role = str(active_files.get(rel_path, {}).get("role") or "")
            if role != "test":
                src_text = _read_safe(project_root / rel_path, max_bytes=64 * 1024)
                if src_text and ENTRY_SIGNATURE_PATTERNS[p.suffix.lower()].search(src_text):
                    entry_points.append(rel_path)

    # Stdlib Python unittest fallback when tests exist and pytest is not declared
    if has_python_tests and not any("pytest" in c["command"] for c in commands):
        test_dirs = [
            Path(p).parts[0]
            for p, info in active_files.items()
            if info.get("role") == "test" and info.get("language") == "Python" and len(Path(p).parts) > 1
        ]
        test_dir = test_dirs[0] if test_dirs else "."
        add_cmd(f"python -m unittest discover -s {test_dir} -v", ".", test_dirs[0] if test_dirs else "tests", "test")

    # Fallback/supplement: documented shell commands inside root README fenced blocks
    for cand in README_CANDIDATES:
        for rel_path in sorted_paths:
            if Path(rel_path).parent == Path(".") and rel_path.lower() == cand.lower():
                readme_text = _read_safe(project_root / rel_path)
                if readme_text:
                    in_fence = False
                    for line in readme_text.splitlines():
                        st = line.strip()
                        if st.startswith("```") or st.startswith("~~~"):
                            in_fence = not in_fence
                            continue
                        if not in_fence:
                            continue
                        clean_cmd = st.lstrip("$> ").strip()
                        if README_CMD_RE.match(clean_cmd) and len(clean_cmd) <= 120:
                            low = clean_cmd.lower()
                            cat = (
                                "test"
                                if any(k in low for k in ("test", "unittest", "pytest", "ctest"))
                                else ("build" if any(k in low for k in ("build", "cmake", "mvn")) else "run")
                            )
                            add_cmd(redact_secrets(clean_cmd), ".", rel_path, cat)
                break

    return commands[:20], entry_points[:15]


def discover_dependencies(
    project_root: Path, active_files: dict[str, dict[str, Any]]
) -> list[dict[str, str]]:
    """Extract verified dependency names across package manifests (never reading secret files)."""
    deps: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add_dep(name: str, ecosystem: str, source_file: str) -> None:
        clean = name.strip()
        if not clean:
            return
        key = (clean.lower(), source_file)
        if key not in seen:
            seen.add(key)
            deps.append(
                {
                    "name": redact_secrets(clean),
                    "ecosystem": ecosystem,
                    "source_file": source_file,
                    "provenance": PROVENANCE_VERIFIED,
                }
            )

    sorted_paths = sorted(active_files.keys(), key=lambda p: (len(Path(p).parts), p))
    for rel_path in sorted_paths:
        if is_secret_file(rel_path):
            continue
        name = Path(rel_path).name.lower()
        if name == "package.json":
            text = _read_safe(project_root / rel_path)
            if not text:
                continue
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                continue
            for section in ("dependencies", "devDependencies"):
                block = data.get(section)
                if isinstance(block, dict):
                    for pkg_name in list(block.keys())[:25]:
                        add_dep(str(pkg_name), "npm", rel_path)
        elif name == "requirements.txt":
            text = _read_safe(project_root / rel_path)
            if not text:
                continue
            for line in text.splitlines():
                st = line.split("#", 1)[0].strip()
                if not st or st.startswith(("-", "--")):
                    continue
                pkg = re.split(r"[=<>!~;\s\[]", st, maxsplit=1)[0].strip()
                if pkg:
                    add_dep(pkg, "python", rel_path)
        elif name == "pyproject.toml":
            text = _read_safe(project_root / rel_path)
            if not text:
                continue
            try:
                data = tomllib.loads(text)
            except tomllib.TOMLDecodeError:
                continue
            raw_deps = data.get("project", {}).get("dependencies") or []
            if isinstance(raw_deps, list):
                for item in raw_deps[:25]:
                    pkg = re.split(r"[=<>!~;\s\[]", str(item), maxsplit=1)[0].strip()
                    if pkg:
                        add_dep(pkg, "python", rel_path)
        elif name == "cargo.toml":
            text = _read_safe(project_root / rel_path)
            if not text:
                continue
            try:
                data = tomllib.loads(text)
            except tomllib.TOMLDecodeError:
                continue
            block = data.get("dependencies") or {}
            if isinstance(block, dict):
                for pkg in list(block.keys())[:25]:
                    add_dep(str(pkg), "cargo", rel_path)
        elif name == "go.mod":
            text = _read_safe(project_root / rel_path)
            if not text:
                continue
            for line in text.splitlines():
                st = line.strip()
                if st.startswith("require "):
                    tok = st[8:].strip().split()[0]
                    if tok and tok != "(":
                        add_dep(tok, "go", rel_path)
                elif "/" in st and not st.startswith(("module ", "go ", "//", ")")) and " v" in st:
                    add_dep(st.split()[0], "go", rel_path)
        elif name == "cmakelists.txt":
            text = _read_safe(project_root / rel_path)
            if text:
                for m in CMAKE_PKG_RE.finditer(text):
                    add_dep(m.group(1), "cmake", rel_path)
        elif name == "pom.xml":
            text = _read_safe(project_root / rel_path)
            if text:
                try:
                    root_el = ET.fromstring(text)
                    for el in root_el.iter():
                        if el.tag.endswith("artifactId") and el.text and el.text.strip():
                            add_dep(el.text.strip(), "maven", rel_path)
                except ET.ParseError:
                    pass

    return deps[:30]


def discover_key_files(
    active_files: dict[str, dict[str, Any]], entry_points: list[str]
) -> list[dict[str, Any]]:
    """Select verified notable source, entry, config, and test files for concise orientation."""
    entry_set = set(entry_points)
    scored: list[tuple[tuple[int, int, int, str], dict[str, Any]]] = []
    role_priority = {
        "core": 1,
        "api": 1,
        "data": 2,
        "ui": 2,
        "config": 3,
        "script": 4,
        "test": 5,
        "docs": 6,
    }

    for rel_path, info in active_files.items():
        if info.get("deleted") or is_secret_file(rel_path):
            continue
        is_entry = 0 if rel_path in entry_set else 1
        role = str(info.get("role") or "core")
        prio = role_priority.get(role, 4)
        symbols = list(info.get("symbols") or [])
        line_count = int(info.get("line_count") or 0)
        # Prefer entry points, then core/api/ui source files with symbols/substance, then config/docs
        score_key = (is_entry, prio, -(line_count + len(symbols) * 20), rel_path)
        scored.append(
            (
                score_key,
                {
                    "path": rel_path,
                    "role": "entry_point" if rel_path in entry_set else role,
                    "language": info.get("language", "Text"),
                    "line_count": line_count,
                    "symbols": symbols[:4],
                    "provenance": PROVENANCE_VERIFIED,
                },
            )
        )

    scored.sort(key=lambda item: item[0])
    return [item[1] for item in scored[:16]]
