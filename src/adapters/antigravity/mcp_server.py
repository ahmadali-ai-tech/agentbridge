"""Antigravity MCP stdio server with background FS watcher and MCP App Dashboard."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import threading
from typing import Any

from continuity_core.renderer import (
    compute_overall_progress,
    render_handoff_markdown,
    render_progress_markdown,
)
from continuity_core.store import ContinuityStore, ProjectRegistry
from continuity_core.watcher import WorkspaceWatcher

from .dashboard_html import DASHBOARD_HTML


APP_URI = "ui://continuity/dashboard.html"
APP_MIME = "text/html;profile=mcp-app"
SUPPORTED_PROTOCOL_VERSION = "2025-03-26"


def _resolve_store(
    workspace_path: str | None = None, *, data_root: str | Path | None = None
) -> tuple[ContinuityStore | None, str]:
    """Resolve target workspace strictly from explicit arg, env, or explicit user selection.

    Never silently falls back to an unrelated previously registered project or CWD (PLUGIN_ROOT).
    """
    if workspace_path:
        p = Path(workspace_path).expanduser().resolve()
        if p.exists() and p.is_dir():
            return ContinuityStore(p, data_root=data_root), "explicit_argument"
        return None, f"invalid_path:{workspace_path}"

    env_ws = os.environ.get("CONTINUITY_WORKSPACE")
    if env_ws:
        p = Path(env_ws).expanduser().resolve()
        if p.exists() and p.is_dir():
            return ContinuityStore(p, data_root=data_root), "explicit_env"

    selected = ProjectRegistry(data_root).get_selected_project_root()
    if selected:
        return ContinuityStore(selected, data_root=data_root), "selected_project"

    return None, "unselected"


def _unselected_dashboard_payload(data_root: str | Path | None = None, error: str = "") -> dict[str, Any]:
    """Build a safe fallback payload when no workspace is selected or exposed."""
    reg = ProjectRegistry(data_root)
    return {
        "needs_workspace_selection": True,
        "workspace_source": "unselected",
        "selection_error": error,
        "project": None,
        "projects_registry": reg.list_projects(),
        "selected_project_id": reg.get_selected_project_id(),
        "known_limitations": [
            "Antigravity global UI entrypoints invoke tools without the currently focused window's workspace path. "
            "Select a tracked project or register a workspace folder manually below."
        ],
    }


def _tool_definitions() -> list[dict[str, Any]]:
    ws_prop = {
        "type": "string",
        "description": "Workspace root path. Required unless a project is already selected.",
    }
    return [
        {
            "name": "continuity_open_dashboard",
            "description": (
                "Open the interactive Project State Dashboard showing project name, tracked workspace path, "
                "current activity, current task, overall progress, verified vs. inferred status, "
                "recently modified files, Git status, completed/pending tasks, and handoff document."
            ),
            "inputSchema": {"type": "object", "properties": {"workspace_path": ws_prop}},
            "_meta": {
                "ui": {"resourceUri": APP_URI},
                "com.google.antigravity/ui": {
                    "entrypoints": [
                        {"type": "aux_pane", "title": "AgentBridge"},
                        {"type": "global", "title": "AgentBridge"},
                    ]
                },
            },
        },
        {
            "name": "continuity_select_project",
            "description": "Intentionally select or register a project workspace as the active dashboard project.",
            "inputSchema": {
                "type": "object",
                "required": ["workspace_path"],
                "properties": {
                    "workspace_path": {"type": "string", "description": "Absolute path to project directory."},
                    "project_name": {"type": "string", "description": "Optional display name."},
                },
            },
        },
        {
            "name": "continuity_get_handoff",
            "description": (
                "Retrieve the complete external Agent Handoff Document (HANDOFF.md) and provenance-tagged "
                "progress state without scanning the repository."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace_path": ws_prop,
                    "include_progress": {
                        "type": "boolean",
                        "description": "Also include full 12-section PROGRESS.md output.",
                    },
                },
            },
        },
        {
            "name": "continuity_export_handoff",
            "description": (
                "Explicitly export HANDOFF.md to a chosen file path when requested by the user "
                "(default tracking stays outside the source repository)."
            ),
            "inputSchema": {
                "type": "object",
                "required": ["destination_path"],
                "properties": {
                    "workspace_path": ws_prop,
                    "destination_path": {"type": "string"},
                },
            },
        },
        {
            "name": "continuity_list_projects",
            "description": "List all projects tracked independently in external Continuity storage.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "continuity_sync",
            "description": (
                "Run an incremental project structure and Git sync (detects created, modified, deleted files "
                "without scanning unchanged files)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace_path": ws_prop,
                    "target_paths": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        {
            "name": "continuity_set_project_info",
            "description": "Set or update project name, overview, objectives, or verified development stage.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace_path": ws_prop,
                    "name": {"type": "string"},
                    "overview": {"type": "string"},
                    "development_stage": {"type": "string"},
                    "objectives": {
                        "type": "array",
                        "items": {
                            "anyOf": [
                                {"type": "string"},
                                {
                                    "type": "object",
                                    "properties": {
                                        "id": {"type": "string"},
                                        "title": {"type": "string"},
                                        "description": {"type": "string"},
                                        "status": {"type": "string", "enum": ["active", "completed"]},
                                        "evidence": {"type": "string"},
                                    },
                                },
                            ]
                        },
                    },
                },
            },
        },
        {
            "name": "continuity_manage_task",
            "description": "Start, update, complete, pause, or queue development tasks in external persistent memory.",
            "inputSchema": {
                "type": "object",
                "required": ["action"],
                "properties": {
                    "workspace_path": ws_prop,
                    "action": {
                        "type": "string",
                        "enum": ["start", "update", "complete", "add_pending", "move_to_pending"],
                    },
                    "title": {"type": "string"},
                    "objective": {"type": "string"},
                    "stage": {"type": "string"},
                    "summary": {"type": "string"},
                    "notes": {"type": "string"},
                    "priority": {"type": "string", "enum": ["low", "medium", "high", "critical"]},
                    "category": {
                        "type": "string",
                        "enum": ["development", "testing", "maintenance"],
                        "description": "Optional task category; omit to keep task unclassified.",
                    },
                    "files": {"type": "array", "items": {"type": "string"}},
                    "subtasks": {"type": "array", "items": {"type": "string"}},
                    "conversation_id": {"type": "string", "description": "Optional conversation ID for attribution."},
                },
            },
        },
        {
            "name": "continuity_record_decision",
            "description": "Record a verified architectural or technical decision for future agents.",
            "inputSchema": {
                "type": "object",
                "required": ["title", "rationale"],
                "properties": {
                    "workspace_path": ws_prop,
                    "title": {"type": "string"},
                    "rationale": {"type": "string"},
                    "impact": {"type": "string"},
                    "files": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        {
            "name": "continuity_record_issue",
            "description": "Record an open error/blocker or mark an existing issue resolved.",
            "inputSchema": {
                "type": "object",
                "required": ["action"],
                "properties": {
                    "workspace_path": ws_prop,
                    "action": {"type": "string", "enum": ["open", "resolve"]},
                    "issue_id": {"type": "string"},
                    "title": {"type": "string"},
                    "details": {"type": "string"},
                    "file_path": {"type": "string"},
                    "resolution": {"type": "string"},
                },
            },
        },
        {
            "name": "continuity_record_next_steps",
            "description": "Update prioritized next steps for seamless agent handoff.",
            "inputSchema": {
                "type": "object",
                "required": ["next_steps"],
                "properties": {
                    "workspace_path": ws_prop,
                    "next_steps": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        {
            "name": "continuity_create_checkpoint",
            "description": "Create a verified external checkpoint snapshot and regenerate HANDOFF.md & PROGRESS.md.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace_path": ws_prop,
                    "label": {"type": "string"},
                    "conversation_id": {"type": "string", "description": "Optional conversation ID for attribution."},
                },
            },
        },
        {
            "name": "app_get_dashboard_data",
            "description": "App-only: fetch current dashboard payload (read-only).",
            "inputSchema": {"type": "object", "properties": {"workspace_path": ws_prop}},
            "_meta": {"ui": {"visibility": ["app"]}},
        },
        {
            "name": "app_select_project",
            "description": "App-only: intentionally select an existing registered project.",
            "inputSchema": {
                "type": "object",
                "required": ["workspace_path"],
                "properties": {"workspace_path": {"type": "string"}},
            },
            "_meta": {"ui": {"visibility": ["app"]}},
        },
        {
            "name": "app_register_project",
            "description": "App-only: register and select a new workspace directory path.",
            "inputSchema": {
                "type": "object",
                "required": ["workspace_path"],
                "properties": {
                    "workspace_path": {"type": "string"},
                    "project_name": {"type": "string"},
                },
            },
            "_meta": {"ui": {"visibility": ["app"]}},
        },
        {
            "name": "app_trigger_sync",
            "description": "App-only: trigger incremental sync on selected workspace and return payload.",
            "inputSchema": {"type": "object", "properties": {"workspace_path": ws_prop}},
            "_meta": {"ui": {"visibility": ["app"]}},
        },
        {
            "name": "app_create_checkpoint",
            "description": "App-only: create checkpoint on selected workspace and return payload.",
            "inputSchema": {
                "type": "object",
                "properties": {"workspace_path": ws_prop, "label": {"type": "string"}},
            },
            "_meta": {"ui": {"visibility": ["app"]}},
        },
    ]


def _maybe_auto_sync(store: ContinuityStore, *, max_age_seconds: float = 3.0) -> None:
    """Keep dashboard reads fresh automatically when background sync is stale."""
    try:
        if not store.is_initialized():
            store.initialize_or_sync(source="mcp_auto_init", set_selected=False)
            return
        if store.has_active_tool_in_flight():
            return
        state = store.load_state()
        last_sync = str(state.get("agent_session", {}).get("last_sync_at") or "")
        stale = True
        if last_sync:
            try:
                from datetime import datetime, timezone

                dt = datetime.fromisoformat(last_sync.replace("Z", "+00:00"))
                age = (datetime.now(timezone.utc) - dt).total_seconds()
                stale = age >= max_age_seconds
            except ValueError:
                stale = True
        if stale:
            store.initialize_or_sync(
                source="dashboard_auto_sync",
                probe_git_repo=True,
                set_selected=False,
                skip_save_if_unchanged=True,
            )
    except (TimeoutError, OSError):
        pass


def handle_tool_call(
    name: str, args: dict[str, Any], *, data_root: str | Path | None = None
) -> dict[str, Any]:
    if name == "continuity_list_projects":
        projects = ProjectRegistry(data_root).list_projects()
        return {"content": [{"type": "text", "text": json.dumps(projects, indent=2)}]}

    if name in ("continuity_select_project", "app_select_project", "app_register_project"):
        raw_ws = str(args.get("workspace_path") or "").strip()
        if not raw_ws:
            payload = _unselected_dashboard_payload(data_root, error="Workspace path is required.")
            return {
                "isError": True,
                "content": [{"type": "text", "text": "Workspace path is required."}],
                "structuredContent": payload,
            }
        ws_path = Path(raw_ws).expanduser().resolve()
        if not ws_path.exists() or not ws_path.is_dir():
            payload = _unselected_dashboard_payload(data_root, error=f"Directory not found: {raw_ws}")
            return {
                "isError": True,
                "content": [{"type": "text", "text": f"Directory not found: {raw_ws}"}],
                "structuredContent": payload,
            }
        store = ContinuityStore(ws_path, data_root=data_root)
        if not store.is_initialized() or name == "app_register_project":
            store.initialize_or_sync(
                source="user_register",
                project_name=args.get("project_name"),
                set_selected=True,
            )
        else:
            store.registry.select_project(store.project_id)
        payload = store.get_dashboard_payload(workspace_source="selected_project")
        return {
            "content": [{"type": "text", "text": f"Selected project `{payload['project']['name']}` ({ws_path})."}],
            "structuredContent": payload,
        }

    store, ws_source = _resolve_store(args.get("workspace_path"), data_root=data_root)

    if store is None:
        if name in ("continuity_open_dashboard", "app_get_dashboard_data", "app_trigger_sync", "app_create_checkpoint"):
            err = ws_source.split(":", 1)[1] if ws_source.startswith("invalid_path:") else ""
            payload = _unselected_dashboard_payload(
                data_root, error=(f"Workspace path not found: {err}" if err else "")
            )
            msg = (
                "No project is currently selected and Antigravity did not pass an active workspace path. "
                "Select a tracked project from the dashboard or pass `workspace_path` explicitly."
            )
            return {"content": [{"type": "text", "text": msg}], "structuredContent": payload}

        projects = ProjectRegistry(data_root).list_projects()
        return {
            "isError": True,
            "content": [
                {
                    "type": "text",
                    "text": (
                        "No active workspace selected. Pass `workspace_path` explicitly or call "
                        "`continuity_select_project`. Registered projects: "
                        + (", ".join(p["root_path"] for p in projects) if projects else "none")
                    ),
                }
            ],
        }

    if name in ("continuity_open_dashboard", "app_get_dashboard_data"):
        # Auto-sync if stale while preserving selected_project_id isolation
        _maybe_auto_sync(store)
        payload = store.get_dashboard_payload(workspace_source=ws_source)
        prog = payload["progress"]
        cp = payload.get("latest_checkpoint")
        task_prog_text = (
            f"{prog['percent']}% ({prog['completed']}/{prog['total']} tasks)"
            if prog.get("has_tasks")
            else "No tasks recorded"
        )
        overall_text = (
            f"{prog['overall_project_percent']}% ({prog['overall_project_provenance']})"
            if prog.get("overall_project_percent") is not None
            else "UNKNOWN"
        )
        summary = (
            f"Project: {payload['project'].get('name')} ({payload['project'].get('root_path')}) | "
            f"Source: {ws_source} | Stage: {payload['development_stage']} "
            f"({payload['development_stage_provenance']}) | Task Queue: {task_prog_text} | "
            f"Overall Project Completion: {overall_text} | Files: {payload['structure_stats'].get('total_files', 0)} | "
            f"Latest Checkpoint: {cp['id'] if cp else 'None'}"
        )
        return {"content": [{"type": "text", "text": summary}], "structuredContent": payload}

    if not store.is_initialized():
        store.initialize_or_sync(source="mcp_auto_init", set_selected=False)

    if name == "app_trigger_sync":
        store.initialize_or_sync(source="dashboard_sync", set_selected=False)
        payload = store.get_dashboard_payload(workspace_source=ws_source)
        return {"content": [{"type": "text", "text": "Incremental sync completed."}], "structuredContent": payload}

    if name == "app_create_checkpoint":
        store.create_checkpoint(label=args.get("label") or "Dashboard Checkpoint")
        payload = store.get_dashboard_payload(workspace_source=ws_source)
        return {"content": [{"type": "text", "text": "Checkpoint created."}], "structuredContent": payload}

    if name == "continuity_get_handoff":
        with store.transaction(timeout_seconds=3.0):
            state = store.load_state()
            structure = store.load_structure()
            in_flight = store.load_in_flight()
            handoff_md = render_handoff_markdown(state, structure, in_flight=in_flight)
            text = handoff_md
            if args.get("include_progress"):
                prog_md = render_progress_markdown(state, structure)
                text = handoff_md + "\n\n---\n\n" + prog_md
        return {"content": [{"type": "text", "text": text}]}

    if name == "continuity_export_handoff":
        dest = store.export_handoff(args["destination_path"])
        return {"content": [{"type": "text", "text": f"Exported handoff document to `{dest}`."}]}

    if name == "continuity_sync":
        res = store.initialize_or_sync(
            target_paths=args.get("target_paths"),
            source="mcp_sync",
            set_selected=False,
            conversation_id=args.get("conversation_id"),
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2)}]}

    if name == "continuity_set_project_info":
        state = store.set_project_info(
            name=args.get("name"),
            overview=args.get("overview"),
            objectives=args.get("objectives"),
            development_stage=args.get("development_stage"),
        )
        return {
            "content": [
                {
                    "type": "text",
                    "text": f"Updated project `{state['project']['name']}` (stage: `{state['development_stage']['value']}`).",
                }
            ]
        }

    if name == "continuity_manage_task":
        state = store.manage_task(
            action=args["action"],
            title=args.get("title"),
            objective=args.get("objective"),
            stage=args.get("stage"),
            summary=args.get("summary"),
            notes=args.get("notes"),
            files=args.get("files"),
            priority=args.get("priority", "medium"),
            category=args.get("category"),
            subtasks=args.get("subtasks"),
            conversation_id=args.get("conversation_id"),
        )
        return {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(
                        {
                            "action": args["action"],
                            "current_task": state["tasks"]["current"],
                            "completed_count": len(state["tasks"]["completed"]),
                            "pending_count": len(state["tasks"]["pending"]),
                            "progress": compute_overall_progress(state),
                        },
                        indent=2,
                    ),
                }
            ]
        }

    if name == "continuity_record_decision":
        entry = store.record_decision(
            title=args["title"],
            rationale=args["rationale"],
            impact=args.get("impact", ""),
            files=args.get("files"),
            conversation_id=args.get("conversation_id"),
        )
        return {"content": [{"type": "text", "text": json.dumps(entry, indent=2)}]}

    if name == "continuity_record_issue":
        entry = store.record_issue(
            action=args["action"],
            issue_id=args.get("issue_id"),
            title=args.get("title"),
            details=args.get("details", ""),
            file_path=args.get("file_path", ""),
            resolution=args.get("resolution", ""),
            conversation_id=args.get("conversation_id"),
        )
        return {"content": [{"type": "text", "text": json.dumps(entry, indent=2)}]}

    if name == "continuity_record_next_steps":
        state = store.record_next_steps(args.get("next_steps", []))
        return {
            "content": [
                {"type": "text", "text": f"Saved {len(state['next_steps'])} prioritized next steps externally."}
            ]
        }

    if name == "continuity_create_checkpoint":
        cp = store.create_checkpoint(
            label=args.get("label") or "Verified Checkpoint",
            conversation_id=args.get("conversation_id"),
        )
        return {"content": [{"type": "text", "text": json.dumps(cp, indent=2)}]}

    return {"isError": True, "content": [{"type": "text", "text": f"Unknown tool: {name}"}]}


def dispatch_jsonrpc(msg: dict[str, Any], *, data_root: str | Path | None = None) -> dict[str, Any] | None:
    method = msg.get("method", "")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if msg_id is None:
        return None

    try:
        if method == "initialize":
            client_ver = params.get("protocolVersion") or SUPPORTED_PROTOCOL_VERSION
            result = {
                "protocolVersion": client_ver,
                "capabilities": {
                    "tools": {"listChanged": True},
                    "resources": {"subscribe": False, "listChanged": False},
                },
                "serverInfo": {"name": "agent-continuity", "title": "AgentBridge", "version": "2.2.0"},
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": _tool_definitions()}
        elif method == "tools/call":
            result = handle_tool_call(params.get("name", ""), params.get("arguments") or {}, data_root=data_root)
        elif method == "resources/list":
            result = {
                "resources": [
                    {
                        "uri": APP_URI,
                        "name": "AgentBridge Dashboard",
                        "description": "Interactive Project State & Handoff Dashboard",
                        "mimeType": APP_MIME,
                    }
                ]
            }
        elif method == "resources/read":
            uri = params.get("uri", "")
            if uri == APP_URI:
                result = {
                    "contents": [
                        {
                            "uri": APP_URI,
                            "mimeType": APP_MIME,
                            "text": DASHBOARD_HTML,
                            "_meta": {"ui": {"prefersBorder": False}},
                        }
                    ]
                }
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32602, "message": f"Unknown resource URI: {uri}"},
                }
        elif method == "prompts/list":
            result = {"prompts": []}
        else:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }

        return {"jsonrpc": "2.0", "id": msg_id, "result": result}
    except Exception as exc:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32000, "message": str(exc)}}


def _write_jsonrpc_frame(
    stdout: Any,
    payload: dict[str, Any],
    *,
    use_content_length: bool,
    write_lock: threading.Lock,
) -> None:
    """Serialize and flush one JSON-RPC message atomically to stdout."""
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    with write_lock:
        if use_content_length:
            header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
            stdout.write(header + encoded)
        else:
            stdout.write(encoded + b"\n")
        stdout.flush()


def serve_stdio(
    *,
    enable_watcher: bool = True,
    watcher_interval: float = 3.0,
    list_changed_delay: float | None = None,
) -> None:
    """Run MCP server over stdin/stdout with deferred watcher and one-shot list_changed mitigation."""
    if list_changed_delay is None:
        raw_delay = os.environ.get("CONTINUITY_LIST_CHANGED_DELAY", "3.5")
        try:
            list_changed_delay = max(0.0, float(raw_delay))
        except ValueError:
            list_changed_delay = 3.5

    watcher = WorkspaceWatcher(interval_seconds=watcher_interval) if enable_watcher else None
    watcher_started = False
    write_lock = threading.Lock()
    state_lock = threading.Lock()
    list_changed_timer: threading.Timer | None = None
    list_changed_scheduled = False
    client_uses_content_length = False
    closed = False

    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer

    def emit_once_list_changed() -> None:
        with state_lock:
            if closed:
                return
            cl_mode = client_uses_content_length
        try:
            _write_jsonrpc_frame(
                stdout,
                {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"},
                use_content_length=cl_mode,
                write_lock=write_lock,
            )
        except (BrokenPipeError, OSError, ValueError):
            pass

    try:
        while True:
            line = stdin.readline()
            if not line:
                break
            stripped = line.strip()
            if not stripped:
                continue

            use_content_length = False
            if stripped.lower().startswith(b"content-length:"):
                use_content_length = True
                length = int(stripped.split(b":", 1)[1].strip())
                while True:
                    hdr = stdin.readline()
                    if not hdr or hdr in (b"\r\n", b"\n"):
                        break
                body = stdin.read(length)
            else:
                body = stripped

            with state_lock:
                client_uses_content_length = use_content_length

            try:
                msg = json.loads(body.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue

            resp = dispatch_jsonrpc(msg)
            if resp is not None:
                _write_jsonrpc_frame(
                    stdout,
                    resp,
                    use_content_length=use_content_length,
                    write_lock=write_lock,
                )

            method = msg.get("method")
            # Start background watcher only after MCP handshake begins/completes so tools/list is instant
            if watcher and not watcher_started and method in {
                "initialize",
                "notifications/initialized",
                "tools/list",
            }:
                watcher_started = True
                watcher.start()

            # Send at most ONE delayed notifications/tools/list_changed after initialization completes
            # to mitigate Antigravity's startup race where tools/list runs before SetMcpAppsEnabled(true).
            if (
                list_changed_delay > 0
                and method in {"notifications/initialized", "tools/list"}
            ):
                with state_lock:
                    if not list_changed_scheduled and not closed:
                        list_changed_scheduled = True
                        list_changed_timer = threading.Timer(list_changed_delay, emit_once_list_changed)
                        list_changed_timer.daemon = True
                        list_changed_timer.start()
    except BrokenPipeError:
        pass
    finally:
        with state_lock:
            closed = True
            if list_changed_timer is not None:
                list_changed_timer.cancel()
        if watcher and watcher_started:
            watcher.stop()
