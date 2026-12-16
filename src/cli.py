"""Command-line interface for AgentBridge."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

SRC_DIR = Path(__file__).resolve().parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from continuity_core.models import (
    is_external_integration_issue,
    is_external_limit_issue,
    is_non_project_blocker_issue,
)
from continuity_core.renderer import (
    compute_overall_progress,
    render_handoff_markdown,
    render_progress_markdown,
)
from continuity_core.store import ContinuityStore, ProjectRegistry
from web import serve_dashboard


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="continuity",
        description="AgentBridge CLI — Persistent Context & Handoff for AI Coding Agents.",
    )
    parser.add_argument("--workspace", "-w", default=".", help="Target project workspace path")
    parser.add_argument("--data-dir", default=None, help="External tracking storage directory")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialize external continuity tracking for workspace")
    p_init.add_argument("--name", default=None)
    p_init.add_argument("--overview", default=None)

    sub.add_parser("sync", help="Run incremental structure & Git sync")
    sub.add_parser("status", help="Print JSON summary of current state")
    sub.add_parser("projects", help="List all externally tracked projects")
    sub.add_parser("handoff", help="Print HANDOFF.md from external storage")
    sub.add_parser("progress", help="Print PROGRESS.md from external storage")

    p_export = sub.add_parser("export-handoff", help="Explicitly write HANDOFF.md to a chosen path")
    p_export.add_argument("destination")

    p_cp = sub.add_parser("checkpoint", help="Create a verified external checkpoint snapshot")
    p_cp.add_argument("--label", default="CLI Verified Checkpoint")

    p_dash = sub.add_parser("dashboard", help="Start the local Project State Dashboard web server")
    p_dash.add_argument("--host", default="127.0.0.1")
    p_dash.add_argument("--port", type=int, default=8765)
    p_dash.add_argument("--open", action="store_true")

    p_task = sub.add_parser("task", help="Manage current/completed/pending tasks")
    p_task.add_argument("action", choices=["start", "update", "complete", "add_pending", "move_to_pending"])
    p_task.add_argument("--title", default=None)
    p_task.add_argument("--objective", default=None)
    p_task.add_argument("--summary", default=None)
    p_task.add_argument("--notes", default=None)
    p_task.add_argument("--priority", default="medium")
    p_task.add_argument("--category", choices=["development", "testing", "maintenance"], default=None)
    p_task.add_argument("--files", nargs="*", default=None)

    args = parser.parse_args(argv)
    if args.command == "projects":
        print(json.dumps(ProjectRegistry(args.data_dir).list_projects(), indent=2))
        return 0

    root = Path(args.workspace).resolve()
    store = ContinuityStore(root, data_root=args.data_dir)

    if args.command == "init":
        print(json.dumps(store.initialize_or_sync(project_name=args.name, overview=args.overview), indent=2))
        return 0

    if args.command == "sync":
        print(json.dumps(store.initialize_or_sync(), indent=2))
        return 0

    if not store.is_initialized():
        store.initialize_or_sync()

    if args.command == "status":
        state = store.load_state()
        structure = store.load_structure()
        open_issues = [i for i in state.get("errors_and_issues", []) if i.get("status", "open") != "resolved"]
        open_blockers = [i for i in open_issues if not is_non_project_blocker_issue(i, root)]
        ext_limits = [i for i in open_issues if is_external_limit_issue(i)]
        ext_integrations = [i for i in open_issues if is_external_integration_issue(i, root)]
        out = {
            "project": state["project"]["name"],
            "project_id": state["project"]["id"],
            "storage_path": state["project"]["storage_path"],
            "overview_provenance": state["project"].get("overview_provenance", "unknown"),
            "stage": state["development_stage"],
            "progress": compute_overall_progress(state),
            "current_task": state["tasks"]["current"],
            "open_blockers": len(open_blockers),
            "external_limits": len(ext_limits),
            "external_integration_issues": len(ext_integrations),
            "latest_checkpoint": state["latest_checkpoint"],
            "last_sync_at": state["agent_session"]["last_sync_at"],
            "tracked_files": structure["stats"]["total_files"],
            "git": state.get("git"),
        }
        print(json.dumps(out, indent=2))
        return 0

    if args.command == "handoff":
        with store.transaction(timeout_seconds=3.0):
            print(render_handoff_markdown(store.load_state(), store.load_structure(), in_flight=store.load_in_flight()))
        return 0

    if args.command == "progress":
        with store.transaction(timeout_seconds=3.0):
            print(render_progress_markdown(store.load_state(), store.load_structure()))
        return 0

    if args.command == "export-handoff":
        dest = store.export_handoff(args.destination)
        print(f"Exported handoff to {dest}")
        return 0

    if args.command == "checkpoint":
        print(json.dumps(store.create_checkpoint(label=args.label), indent=2))
        return 0

    if args.command == "task":
        store.manage_task(
            args.action,
            title=args.title,
            objective=args.objective,
            summary=args.summary,
            notes=args.notes,
            priority=args.priority,
            category=args.category,
            files=args.files,
        )
        print(f"Task action `{args.action}` applied.")
        return 0

    if args.command == "dashboard":
        serve_dashboard(root, host=args.host, port=args.port, open_browser=args.open, data_root=args.data_dir)
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
