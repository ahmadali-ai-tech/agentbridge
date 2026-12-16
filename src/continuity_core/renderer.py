"""Provenance-aware Markdown & briefing renderers (Verified / Inferred / Unknown)."""

from __future__ import annotations

import os
import re
from typing import Any

from .models import (
    PROVENANCE_INFERRED,
    PROVENANCE_UNKNOWN,
    PROVENANCE_VERIFIED,
    TASK_CATEGORIES,
    TASK_CATEGORY_UNCLASSIFIED,
    assess_development_stage,
    collect_transient_paths,
    get_task_category_label,
    is_external_integration_issue,
    is_external_limit_issue,
    is_non_project_blocker_issue,
    is_validation_or_test_task,
)


_HISTORICAL_COUNTDOWN_RE = re.compile(
    r"\b(?:resets?|resetting|retry|available)\s+(?:in|after)\s+(?:\d+\s*[dhms]\s*)+",
    re.IGNORECASE,
)


def _sanitize_historical_countdown(text: str, timestamp: str = "") -> str:
    """Annotate old relative quota reset durations so they are never read as live countdowns."""
    ts_ref = f"`{timestamp}`" if timestamp else "event time"
    return _HISTORICAL_COUNTDOWN_RE.sub(
        lambda m: f"[historical countdown recorded at {ts_ref}: \"{m.group(0).strip()}\" — not a current remaining-time estimate]",
        str(text or ""),
    )


def _format_external_limit_line(iss: dict[str, Any]) -> str:
    ts = str(iss.get("timestamp") or "").strip()
    ts_note = f" *(historical event at `{ts}`)*" if ts else " *(historical event)*"
    title = _sanitize_historical_countdown(str(iss.get("title") or ""), ts)
    details = _sanitize_historical_countdown(str(iss.get("details") or ""), ts)
    return (
        f"- **[EXTERNAL LIMIT]** {title}{ts_note}: {details} "
        f"{_tag(iss.get('provenance', PROVENANCE_VERIFIED))}"
    )


def _format_external_integration_line(iss: dict[str, Any]) -> str:
    ts = str(iss.get("timestamp") or "").strip()
    ts_note = f" *(recorded `{ts}`)*" if ts else ""
    fp = str(iss.get("file_path") or "").strip()
    fp_note = f" (`{fp}`)" if fp and fp not in str(iss.get("title") or "") else ""
    return (
        f"- **[EXTERNAL / PLUGIN INTEGRATION]** {iss.get('title', 'External integration error')}"
        f"{fp_note}{ts_note}: {iss.get('details', '')} "
        f"{_tag(iss.get('provenance', PROVENANCE_VERIFIED))}"
    )


def _tag(provenance: str | None) -> str:
    """Format a compact provenance badge."""
    p = (provenance or PROVENANCE_UNKNOWN).lower()
    if p == PROVENANCE_VERIFIED:
        return "[VERIFIED]"
    if p == PROVENANCE_INFERRED:
        return "[INFERRED]"
    return "[UNKNOWN]"


def _task_category_tag(task: dict[str, Any] | None) -> str:
    """Format a task's category tag cleanly (never auto-classifies legacy tasks)."""
    label = get_task_category_label(task)
    return f"`[{label}]`"


def compute_overall_progress(state: dict[str, Any]) -> dict[str, Any]:
    """Compute separated task-queue and project-completion metrics without fabricating progress."""
    tasks = state.get("tasks", {})
    completed_list = tasks.get("completed", [])
    cur_task = tasks.get("current")
    pending_list = tasks.get("pending", [])
    completed = len(completed_list)
    current = 1 if cur_task else 0
    pending = len(pending_list)
    total = completed + current + pending
    has_tasks = total > 0
    percent = round((completed / total) * 100) if has_tasks else None
    task_queue_label = f"{percent}% ({completed}/{total} tasks)" if has_tasks else "No tasks recorded"

    category_counts = {cat: 0 for cat in (*TASK_CATEGORIES, TASK_CATEGORY_UNCLASSIFIED)}
    transient_paths = collect_transient_paths(state)
    validation_or_testing_count = 0
    inferred_validation_from_unclassified = 0
    for t in [*completed_list, *([cur_task] if cur_task else []), *pending_list]:
        stored_cat = get_task_category_label(t)
        category_counts[stored_cat] += 1
        if is_validation_or_test_task(t, transient_paths):
            validation_or_testing_count += 1
            if stored_cat == TASK_CATEGORY_UNCLASSIFIED:
                inferred_validation_from_unclassified += 1

    objectives = state.get("objectives", [])
    completed_objs = [o for o in objectives if o.get("status") == "completed"]
    has_obj_evidence = any(bool(o.get("evidence")) for o in objectives)
    has_state_evidence = bool(
        completed_list
        or state.get("latest_checkpoint")
        or state.get("recent_files")
        or state.get("git", {}).get("head_commit")
    )
    if objectives and (has_obj_evidence or (completed_objs and has_state_evidence)):
        overall_pct = round((len(completed_objs) / len(objectives)) * 100)
        all_completed_have_evidence = bool(completed_objs) and all(bool(o.get("evidence")) for o in completed_objs)
        overall_prov = PROVENANCE_VERIFIED if all_completed_have_evidence else PROVENANCE_INFERRED
        overall_label = f"`{overall_pct}%` ({len(completed_objs)}/{len(objectives)} explicit objectives supported by evidence)"
    else:
        overall_pct = None
        overall_prov = PROVENANCE_UNKNOWN
        overall_label = (
            f"`UNKNOWN` ({len(objectives)} objective(s) recorded; awaiting completion evidence)"
            if objectives
            else "`UNKNOWN` (overall project scope is not derived from task queue)"
        )

    return {
        "has_tasks": has_tasks,
        "completed": completed,
        "in_progress": current,
        "pending": pending,
        "total": total,
        "percent": percent,
        "task_queue_label": task_queue_label,
        "provenance": PROVENANCE_VERIFIED if has_tasks else PROVENANCE_UNKNOWN,
        "session_task_summary": (
            f"{completed} completed · {current} active · {pending} pending"
            if has_tasks
            else "No tasks recorded"
        ),
        "category_counts": category_counts,
        "development_tasks": category_counts["development"],
        "validation_or_testing_tasks": validation_or_testing_count,
        "inferred_validation_from_unclassified": inferred_validation_from_unclassified,
        "completed_objectives": len(completed_objs),
        "total_objectives": len(objectives),
        "overall_project_percent": overall_pct,
        "overall_project_label": overall_label,
        "overall_project_provenance": overall_prov,
    }


def _progress_label(progress: dict[str, Any]) -> str:
    if progress.get("has_tasks"):
        cc = progress.get("category_counts", {})
        dev_n = cc.get("development", 0)
        val_n = progress.get("validation_or_testing_tasks", 0)
        if dev_n == 0 and val_n > 0:
            return (
                f"`{progress['percent']}%` ({progress['completed']}/{progress['total']} recorded queue tasks — "
                f"**task queue only, not application completion**; stored categories: "
                f"Development `{cc.get('development', 0)}`, Testing `{cc.get('testing', 0)}`, "
                f"Maintenance `{cc.get('maintenance', 0)}`, Unclassified `{cc.get('unclassified', 0)}`) "
                f"{_tag(progress['provenance'])}"
            )
        return f"`{progress['percent']}%` ({progress['completed']}/{progress['total']} tasks) {_tag(progress['provenance'])}"
    return f"No tasks recorded {_tag(PROVENANCE_UNKNOWN)}"


def _render_git_lines(git_info: dict[str, Any]) -> list[str]:
    """Format verified/unknown Git repository state consistently for PROGRESS.md and HANDOFF.md."""
    if not git_info.get("available"):
        return [f"- **Git State:** {git_info.get('reason', 'No Git repository detected.')} {_tag(PROVENANCE_UNKNOWN)}"]

    lines: list[str] = []
    repo_root = git_info.get("repo_root", "")
    rel_path = git_info.get("project_rel_path", ".")
    is_nested = bool(git_info.get("is_nested"))
    branch = git_info.get("branch", "unknown")
    commit = git_info.get("head_commit") or "N/A"
    cli_avail = bool(git_info.get("cli_available"))

    nest_note = f" (nested project subpath: `{rel_path}`)" if is_nested else ""
    lines.append(f"- **Git Repository Root:** `{repo_root}`{nest_note} {_tag(PROVENANCE_VERIFIED)}")
    lines.append(
        f"- **Git Branch & Commit:** `{branch}` @ `{commit}` | "
        f"Git CLI: `{'available' if cli_avail else 'unavailable on PATH'}` {_tag(PROVENANCE_VERIFIED)}"
    )

    if cli_avail:
        wt_status = git_info.get("working_tree_status", "clean")
        scope_label = f"scoped to `{rel_path}`" if is_nested else "repository-wide"
        lines.append(
            f"- **Working-Tree Status ({scope_label}):** `{wt_status}` "
            f"(staged: {len(git_info.get('staged_files', []))}, "
            f"modified: {len(git_info.get('modified_files', []))}, "
            f"untracked: {len(git_info.get('untracked_files', []))}) "
            f"{_tag(git_info.get('working_tree_provenance', PROVENANCE_VERIFIED))}"
        )
    else:
        lines.append(
            f"- **Working-Tree Status:** {git_info.get('working_tree_reason', 'Unknown without Git CLI.')} "
            f"{_tag(PROVENANCE_UNKNOWN)}"
        )

    commits = git_info.get("recent_commits") or []
    if commits:
        latest = commits[0]
        c_scope = git_info.get("commits_scope", "repository")
        if is_nested and not cli_avail:
            c_scope = "parent repository — unverified for subpath"
        date_note = f" ({latest['date']})" if latest.get("date") else ""
        lines.append(
            f"- **Latest Commit ({c_scope}):** `{latest['hash']}`{date_note} {latest.get('subject', '')} "
            f"{_tag(PROVENANCE_VERIFIED)}"
        )

    remotes = git_info.get("remotes") or []
    if remotes:
        remote_str = ", ".join(f"`{r['name']}` ({r['url']})" for r in remotes[:3])
        lines.append(f"- **Remotes:** {remote_str} {_tag(PROVENANCE_VERIFIED)}")

    return lines


def _stage_value(state: dict[str, Any]) -> tuple[str, str]:
    val, prov, _ = assess_development_stage(state)
    return val, prov


def _split_recent_files(recent_files: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Separate substantive file changes from transient create-then-delete session artifacts."""
    substantive: list[dict[str, Any]] = []
    transient: list[dict[str, Any]] = []
    for rf in recent_files:
        if rf.get("transient_in_session"):
            transient.append(rf)
        else:
            substantive.append(rf)
    return substantive, transient


def _build_grounded_next_steps(
    state: dict[str, Any],
    substantive_files: list[dict[str, Any]],
    transient_files: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Derive evidence-backed continuation steps without inventing unconfirmed tasks."""
    explicit = state.get("next_steps", [])
    if explicit:
        return explicit

    tasks = state.get("tasks", {})
    cur = tasks.get("current")
    if cur:
        return [
            {
                "step": f"Continue active task `{cur.get('title')}` from its associated files.",
                "target_files": cur.get("files_touched", [])[:4],
                "rationale": cur.get("notes") or cur.get("objective") or "Explicitly active task.",
                "provenance": PROVENANCE_INFERRED,
            }
        ]

    pending = tasks.get("pending", [])
    if pending:
        return [
            {
                "step": f"Start next queued pending task: `{pending[0].get('title')}`.",
                "target_files": [],
                "rationale": pending[0].get("details") or "Highest item in pending queue.",
                "provenance": PROVENANCE_INFERRED,
            }
        ]

    derived: list[dict[str, Any]] = []
    proj_root = (state.get("project") or {}).get("root_path")
    all_open = [i for i in state.get("errors_and_issues", []) if i.get("status", "open") != "resolved"]
    issues = [i for i in all_open if not is_non_project_blocker_issue(i, proj_root)]
    interrupted = state.get("interrupted_operations", [])
    cmds = state.get("discovered_commands", [])
    entry_points = state.get("entry_points", [])

    if interrupted:
        last_int = interrupted[-1]
        st = last_int.get("status", "")
        if st == "command_still_running":
            derived.append(
                {
                    "step": f"Check completion status of background command after abrupt session exit (`{last_int.get('command') or last_int.get('tool_name')}`).",
                    "target_files": [],
                    "rationale": last_int.get("recovery_note", ""),
                    "provenance": PROVENANCE_INFERRED,
                }
            )
        elif st == "session_ended_command_unverified":
            derived.append(
                {
                    "step": f"Verify outcome of prior session turn / command after abrupt Antigravity exit (`{last_int.get('command') or last_int.get('tool_name')}`).",
                    "target_files": [],
                    "rationale": last_int.get("recovery_note", ""),
                    "provenance": PROVENANCE_INFERRED,
                }
            )
        elif st != "command_completed_after_session_end":
            derived.append(
                {
                    "step": f"Verify disk state after interrupted `{last_int.get('tool_name')}` operation.",
                    "target_files": [last_int["target_file"]] if last_int.get("target_file") else [],
                    "rationale": last_int.get("recovery_note", ""),
                    "provenance": PROVENANCE_INFERRED,
                }
            )

    if issues:
        top_err = issues[0]
        derived.append(
            {
                "step": f"Investigate and resolve open issue: {top_err.get('title')}.",
                "target_files": [top_err["file_path"]] if top_err.get("file_path") else [],
                "rationale": (top_err.get("details") or "")[:160],
                "provenance": PROVENANCE_INFERRED,
            }
        )

    test_or_check_cmds = [c for c in cmds if c.get("category") in ("test", "lint", "build")]
    active_changed_paths = [rf["path"] for rf in substantive_files if rf.get("action") != "deleted"][:4]
    if substantive_files and active_changed_paths:
        cmds_str = ", ".join(
            f"`{c['command']}` (in `{c['cwd']}`)" for c in test_or_check_cmds[:3]
        )
        cmd_hint = f" Documented check commands: {cmds_str}." if test_or_check_cmds else ""
        derived.append(
            {
                "step": "Review and verify recent substantive file changes.",
                "target_files": active_changed_paths,
                "rationale": f"Modified in recent activity.{cmd_hint}".strip(),
                "provenance": PROVENANCE_INFERRED,
            }
        )
        derived.append(
            {
                "step": "Confirm the next goal with the user before starting new feature work.",
                "target_files": [],
                "rationale": "No explicit active task or pending task queue is assigned.",
                "provenance": PROVENANCE_INFERRED,
            }
        )
    else:
        trans_str = ", ".join(f"`{f['path']}`" for f in transient_files[:3])
        transient_note = (
            f" (Only transient scratch files were created and deleted: {trans_str}.)"
            if transient_files
            else ""
        )
        cmd_hint = (
            " Documented commands available: "
            + ", ".join(f"`{c['command']}` (in `{c['cwd']}`, from `{c['source_file']}`)" for c in cmds[:4])
            + "."
            if cmds
            else ""
        )
        derived.append(
            {
                "step": "Confirm the next development objective with the user before making changes.",
                "target_files": entry_points[:4],
                "rationale": (
                    f"No application source files were modified in the last session.{transient_note}{cmd_hint}"
                ).strip(),
                "provenance": PROVENANCE_INFERRED,
            }
        )

    return derived


def render_progress_markdown(state: dict[str, Any], structure: dict[str, Any]) -> str:
    """Render PROGRESS.md containing all 12 persistent project state sections with provenance."""
    proj = state.get("project", {})
    tech = state.get("tech_stack", {})
    tasks = state.get("tasks", {})
    session = state.get("agent_session", {})
    checkpoint = state.get("latest_checkpoint")
    progress = compute_overall_progress(state)
    stats = structure.get("stats", {})
    stage_val, stage_prov, stage_obs = assess_development_stage(state)
    git_info = state.get("git", {})
    cmds = state.get("discovered_commands", [])
    discovered_deps = state.get("discovered_dependencies", [])
    entry_points = state.get("entry_points", [])
    key_files = state.get("key_files", [])
    substantive_files, transient_files = _split_recent_files(state.get("recent_files", []))

    ov_src = proj.get("overview_source") or "none"
    ov_src_note = f" *(source: `{ov_src}`)*" if ov_src not in ("none", "") else ""

    lines: list[str] = [
        f"# Project Progress: {proj.get('name', 'Untitled Project')}",
        "",
        f"> **Last Synchronized (metadata sync):** `{session.get('last_sync_at', 'N/A')}` | "
        f"**Active Model:** `{session.get('current_model', 'unknown')}` | "
        f"**Stage:** `{stage_val}` {_tag(stage_prov)} | "
        f"**Session Tasks:** `{progress['session_task_summary']}` | "
        f"**Explicit Task Backlog:** {_progress_label(progress)} | "
        f"**Overall Project Completion:** {progress['overall_project_label']} {_tag(progress['overall_project_provenance'])} | "
        f"**Codebase Footprint:** `{stats.get('total_files', 0)} files` {_tag(PROVENANCE_VERIFIED)}"
        + (f" | **Latest Checkpoint (snapshot):** `{checkpoint['id']}` (`{checkpoint.get('timestamp', '')}`)" if checkpoint else ""),
        "",
        "> **Provenance Legend:** `[VERIFIED]` = confirmed via disk/Git/hook/explicit tool call · "
        "`[INFERRED]` = estimated from observed activity · `[UNKNOWN]` = cannot be reliably captured.",
        "",
        "---",
        "",
        "## 1. Project Name and Overview",
        "",
        f"- **Name:** {proj.get('name', 'Untitled Project')} {_tag(PROVENANCE_VERIFIED)}",
        f"- **Project Root:** `{proj.get('root_path', '')}`",
        f"- **External Tracking Store:** `{proj.get('storage_path', '')}`",
        f"- **Overview:** {proj.get('overview', 'Unknown')}{ov_src_note} {_tag(proj.get('overview_provenance', PROVENANCE_UNKNOWN))}",
        "",
        "## 2. Project Objectives",
        "",
    ]

    objectives = state.get("objectives", [])
    if objectives:
        for obj in objectives:
            icon = "[x]" if obj.get("status") == "completed" else "[ ]"
            desc = f" — {obj.get('description')}" if obj.get("description") else ""
            lines.append(
                f"- {icon} **{obj.get('title', 'Objective')}**{desc} {_tag(obj.get('provenance', PROVENANCE_VERIFIED))}"
            )
    else:
        lines.append(f"- _No explicit objectives recorded._ {_tag(PROVENANCE_UNKNOWN)}")

    lines.extend(
        [
            "",
            "## 3. Technology Stack",
            "",
            f"- **Languages:** {', '.join(tech.get('languages') or []) or 'None detected'} {_tag(tech.get('provenance', PROVENANCE_VERIFIED))}",
            f"- **Frameworks:** {', '.join(tech.get('frameworks') or []) or 'None detected'}",
            f"- **Tools & Package Managers:** {', '.join([*(tech.get('tools') or []), *(tech.get('package_managers') or [])]) or 'None detected'}",
            f"- **Tracked Files / Lines:** {stats.get('total_files', 0)} files across "
            f"{stats.get('total_dirs', 0)} folders ({stats.get('total_lines', 0)} lines) {_tag(PROVENANCE_VERIFIED)}",
        ]
    )
    if entry_points:
        lines.append(f"- **Detected Entry Points:** {', '.join(f'`{ep}`' for ep in entry_points[:8])} {_tag(PROVENANCE_VERIFIED)}")
    if key_files:
        lines.append(
            "- **Key Source & Config Files:** "
            + ", ".join(f"`{kf['path']}` ({kf.get('role', 'core')})" for kf in key_files[:8])
            + f" {_tag(PROVENANCE_VERIFIED)}"
        )
    if discovered_deps:
        lines.append(
            "- **Detected Dependencies:** "
            + ", ".join(f"`{d['name']}` ({d['ecosystem']})" for d in discovered_deps[:12])
            + f" {_tag(PROVENANCE_VERIFIED)}"
        )
    if cmds:
        lines.append(
            "- **Documented Commands:** "
            + ", ".join(f"`{c['command']}` (in `{c['cwd']}`, from `{c['source_file']}`)" for c in cmds[:6])
            + f" {_tag(PROVENANCE_VERIFIED)}"
        )
    else:
        lines.append(f"- **Documented Commands:** _None documented in manifests or README._ {_tag(PROVENANCE_UNKNOWN)}")
    lines.extend(_render_git_lines(git_info))

    lines.extend(
        [
            "",
            "## 4. Current Development Stage",
            "",
            f"- **Stage:** `{stage_val}` {_tag(stage_prov)}",
            f"- **Current Agent Activity:** {session.get('last_activity_summary', 'Idle')} "
            f"{_tag(session.get('last_activity_provenance', PROVENANCE_VERIFIED))}",
            "",
            "## 5. Completed Tasks",
            "",
        ]
    )

    completed_tasks = tasks.get("completed", [])
    if progress.get("has_tasks"):
        cc = progress["category_counts"]
        lines.append(
            f"_Task Categories:_ Development: `{cc['development']}` · Testing: `{cc['testing']}` · "
            f"Maintenance: `{cc['maintenance']}` · Unclassified: `{cc['unclassified']}`"
        )
        lines.append("")
    if completed_tasks:
        for t in reversed(completed_tasks[-20:]):
            files_str = ", ".join(f"`{f}`" for f in t.get("files", [])[:5])
            files_note = f" (Files: {files_str})" if files_str else ""
            summary_note = f": {t.get('summary')}" if t.get("summary") else ""
            lines.append(
                f"- [x] {_task_category_tag(t)} **{t.get('title')}**{summary_note}{files_note} "
                f"_({t.get('completed_at', '')})_ {_tag(t.get('provenance', PROVENANCE_VERIFIED))}"
            )
    else:
        lines.append(f"- _No tasks recorded via `continuity_manage_task`._ {_tag(PROVENANCE_UNKNOWN)}")

    lines.extend(["", "## 6. Current Task in Progress", ""])
    cur = tasks.get("current")
    if cur:
        lines.append(
            f"- **Title:** {_task_category_tag(cur)} {cur.get('title')} {_tag(cur.get('provenance', PROVENANCE_VERIFIED))}"
        )
        lines.append(f"- **Category:** `{get_task_category_label(cur)}`")
        if cur.get("objective"):
            lines.append(f"- **Objective:** {cur.get('objective')}")
        lines.append(f"- **Started:** `{cur.get('started_at', '')}` | **Updated:** `{cur.get('updated_at', '')}`")
        if cur.get("notes"):
            lines.append(f"- **Notes:** {cur.get('notes')}")
        if cur.get("files_touched"):
            lines.append(f"- **Associated Files:** {', '.join(f'`{f}`' for f in cur['files_touched'])}")
        for sub in cur.get("subtasks", []):
            if isinstance(sub, dict):
                lines.append(f"  - {'[x]' if sub.get('done') else '[ ]'} {sub.get('title', '')}")
            else:
                lines.append(f"  - [ ] {sub}")
    else:
        lines.append(f"- _No explicit active task assigned._ {_tag(PROVENANCE_UNKNOWN)}")

    lines.extend(["", "## 7. Pending Tasks", ""])
    pending = tasks.get("pending", [])
    if pending:
        for t in pending:
            prio = f"[{t.get('priority', 'medium').upper()}] " if t.get("priority") else ""
            det = f" — {t.get('details')}" if t.get("details") else ""
            lines.append(f"- [ ] {prio}{_task_category_tag(t)} **{t.get('title')}**{det} {_tag(t.get('provenance', PROVENANCE_VERIFIED))}")
    else:
        lines.append(f"- _No pending tasks queued._ {_tag(PROVENANCE_UNKNOWN)}")

    lines.extend(["", "## 8. Recently Modified Files", ""])
    if substantive_files:
        lines.append("| File | Action | Delta / Summary | Source | Timestamp |")
        lines.append("| :--- | :--- | :--- | :--- | :--- |")
        for rf in substantive_files[:15]:
            lines.append(
                f"| `{rf.get('path')}` | `{rf.get('action')}` | {rf.get('summary', '')} | "
                f"`{rf.get('source', 'sync')}` {_tag(rf.get('provenance', PROVENANCE_VERIFIED))} | `{rf.get('timestamp', '')}` |"
            )
    else:
        lines.append("- _No substantive source file modifications recorded in this session._")
    if transient_files:
        lines.append("")
        lines.append(
            "- **Transient Session Files (created & deleted within session):** "
            + ", ".join(f"`{rf['path']}`" for rf in transient_files[:8])
            + f" {_tag(PROVENANCE_VERIFIED)}"
        )

    lines.extend(["", "## 9. Important Technical Decisions", ""])
    decisions = state.get("decisions", [])
    if decisions:
        for d in reversed(decisions[-15:]):
            lines.append(f"- **{d.get('title')}** (`{d.get('timestamp', '')}`) {_tag(PROVENANCE_VERIFIED)}")
            if d.get("rationale"):
                lines.append(f"  - Rationale: {d.get('rationale')}")
            if d.get("impact"):
                lines.append(f"  - Impact: {d.get('impact')}")
    else:
        lines.append(f"- _No explicit technical decisions recorded yet._ {_tag(PROVENANCE_UNKNOWN)}")

    lines.extend(["", "## 10. Errors and Unresolved Issues", ""])
    proj_root = proj.get("root_path")
    issues = state.get("errors_and_issues", [])
    open_issues = [i for i in issues if i.get("status", "open") != "resolved"]
    code_open = [i for i in open_issues if not is_non_project_blocker_issue(i, proj_root)]
    ext_integ_open = [i for i in open_issues if is_external_integration_issue(i, proj_root)]
    ext_open = [i for i in open_issues if is_external_limit_issue(i)]
    resolved_issues = [i for i in issues if i.get("status") == "resolved"]
    if code_open:
        for iss in code_open:
            file_note = f" (`{iss['file_path']}`)" if iss.get("file_path") else ""
            lines.append(
                f"- **[OPEN]** {iss.get('title')}{file_note}: {iss.get('details', '')} "
                f"{_tag(iss.get('provenance', PROVENANCE_VERIFIED))}"
            )
    else:
        lines.append("- _No unresolved project source-code errors or blockers._")
    if ext_integ_open:
        lines.extend(["", f"### External / Plugin Integration Issues *(Non-Project)* {_tag(PROVENANCE_VERIFIED)}"])
        for iss in ext_integ_open:
            lines.append(_format_external_integration_line(iss))
    if ext_open:
        lines.extend(["", f"### External / Host Limits *(Historical Non-Code Events)* {_tag(PROVENANCE_VERIFIED)}"])
        for iss in ext_open:
            lines.append(_format_external_limit_line(iss))
    if resolved_issues:
        lines.append("")
        lines.append("### Recently Resolved")
        for iss in resolved_issues[-5:]:
            lines.append(f"- ~~{iss.get('title')}~~ — Resolved: {iss.get('resolution', 'Fixed')}")

    lines.extend(["", "## 11. Dependencies and Configuration Changes", ""])
    deps = state.get("dependencies_and_config", [])
    if deps:
        for dep in reversed(deps[-15:]):
            lines.append(
                f"- `{dep.get('file')}` ({dep.get('change_type', 'updated')}): "
                f"{dep.get('summary', '')} _({dep.get('timestamp', '')})_ {_tag(PROVENANCE_VERIFIED)}"
            )
    else:
        lines.append("- _No dependency or configuration changes recorded yet._")

    lines.extend(["", "## 12. Recommended Next Steps", ""])
    grounded_steps = _build_grounded_next_steps(state, substantive_files, transient_files)
    for idx, ns in enumerate(grounded_steps, 1):
        prio = f" ({ns.get('priority', 'normal')})" if ns.get("priority") else ""
        rat = f" — {ns.get('rationale')}" if ns.get("rationale") else ""
        targets = (
            f" | Files: {', '.join(f'`{f}`' for f in ns.get('target_files', []))}"
            if ns.get("target_files")
            else ""
        )
        lines.append(
            f"{idx}. **{ns.get('step')}**{prio}{rat}{targets} "
            f"{_tag(ns.get('provenance', PROVENANCE_VERIFIED))}"
        )

    lines.append("")
    return "\n".join(lines)


def render_handoff_markdown(
    state: dict[str, Any],
    structure: dict[str, Any],
    *,
    in_flight: dict[str, Any] | None = None,
) -> str:
    """Render HANDOFF.md with strict separation between Verified, Inferred, and Unknown data."""
    proj = state.get("project", {})
    tasks = state.get("tasks", {})
    session = state.get("agent_session", {})
    checkpoint = state.get("latest_checkpoint")
    tech = state.get("tech_stack", {})
    progress = compute_overall_progress(state)
    stats = structure.get("stats", {})
    stage_val, stage_prov, stage_obs = assess_development_stage(state)
    git_info = state.get("git", {})
    cmds = state.get("discovered_commands", [])
    discovered_deps = state.get("discovered_dependencies", [])
    entry_points = state.get("entry_points", [])
    key_files = state.get("key_files", [])

    handoff_from = session.get("last_handoff_from") or {}
    prev_model = handoff_from.get("model") or session.get("current_model", "unknown")
    prev_conv = handoff_from.get("conversation_id") or session.get("conversation_id") or "N/A"
    explicit_stop_reason = session.get("last_termination_reason") or handoff_from.get("termination_reason") or ""
    stop_reason = explicit_stop_reason or "ACTIVE / MANUAL_HANDOFF"
    stop_reason_prov = PROVENANCE_VERIFIED if explicit_stop_reason else PROVENANCE_INFERRED

    cur = tasks.get("current")
    completed = tasks.get("completed", [])
    pending = tasks.get("pending", [])
    transient_paths = collect_transient_paths(state)
    substantive_files, transient_files = _split_recent_files(state.get("recent_files", []))
    proj_root = proj.get("root_path")
    all_issues = state.get("errors_and_issues", [])
    open_issues = [i for i in all_issues if i.get("status", "open") != "resolved"]
    issues = [i for i in open_issues if not is_non_project_blocker_issue(i, proj_root)]
    external_integrations = [i for i in open_issues if is_external_integration_issue(i, proj_root)]
    external_limits = [i for i in open_issues if is_external_limit_issue(i)]
    resolved_issues = [i for i in all_issues if i.get("status") == "resolved"]
    interrupted = state.get("interrupted_operations", [])
    decisions = state.get("decisions", [])
    objectives = state.get("objectives", [])
    components = structure.get("components", {})
    dirs = structure.get("directories", {})
    deps_cfg = state.get("dependencies_and_config", [])

    priority_rank = {"critical": 0, "high": 1, "medium": 2, "normal": 2, "low": 3}
    sorted_pending = [
        t
        for _, t in sorted(
            enumerate(pending),
            key=lambda pair: (priority_rank.get(str(pair[1].get("priority", "medium")).lower(), 2), pair[0]),
        )
    ]

    ov_src = proj.get("overview_source") or "none"
    ov_src_note = f" *(from `{ov_src}`)*" if ov_src not in ("none", "") else ""

    lines: list[str] = [
        f"# Agent Handoff Document — {proj.get('name', 'Untitled Project')}",
        "",
        "## Quick Resume Instructions (Read First)",
        "",
        "- Trust `[VERIFIED]` facts first and inspect only files listed under **Key Source Files**, **Modified Files**, or **Next Steps** instead of re-scanning the entire repository.",
        "- Never treat **Pending Work** or **Next Steps** as completed; never claim tests/builds passed unless exit status is `[VERIFIED]` and newer than the latest file edit.",
        "- If **Interrupted Operations** or **Known Issues & Blockers** exist below, verify disk state and address code blockers before starting new changes.",
        "- Keep all continuity tracking external under `PLUGIN_DATA`; never create `.continuity/` inside the tracked repository unless explicitly asked to export.",
        "- If **Current Task** and **Pending Work** are both empty, confirm the user's immediate goal before writing code.",
        "",
        "> **Provenance Legend:** `[VERIFIED]` = observed directly from files on disk, Git metadata, tool hooks, or explicit `continuity_*` records · "
        "`[INFERRED]` = derived/estimated from observed patterns · `[UNKNOWN]` = absent or cannot be reliably determined.",
        "",
        "## Handoff Metadata",
        "",
        f"- **Project Name & Root:** {proj.get('name', 'Untitled Project')} (`{proj.get('root_path', '')}`) {_tag(PROVENANCE_VERIFIED)}",
        f"- **External Tracking Store:** `{proj.get('storage_path', '')}` {_tag(PROVENANCE_VERIFIED)}",
        f"- **Previous Agent / Model:** `{prev_model}` (`{prev_conv}`) {_tag(PROVENANCE_VERIFIED if prev_model != 'unknown' else PROVENANCE_UNKNOWN)}",
        f"- **Stop / Handoff Reason:** `{stop_reason}` {_tag(stop_reason_prov)}",
        f"- **Development Stage:** `{stage_val}` {_tag(stage_prov)}",
    ]
    if stage_obs:
        lines.append(f"- **Development Stage Observation:** {stage_obs} {_tag(PROVENANCE_INFERRED)}")
    if progress.get("has_tasks") and progress.get("inferred_validation_from_unclassified", 0) > 0:
        cc = progress["category_counts"]
        inferred_val_line = (
            f"- **Inferred Display Task Classification:** `{progress['inferred_validation_from_unclassified']}` of "
            f"`{cc['unclassified']}` stored `unclassified` task(s) (plus `{cc['testing']}` stored `testing` task(s)) "
            f"match validation/testing patterns; historical records remain `unclassified` on disk {_tag(PROVENANCE_INFERRED)}"
        )
    else:
        inferred_val_line = None

    cp_line = (
        f"- **Latest Checkpoint (Explicit Snapshot Timestamp):** `{checkpoint['id']}` (`{checkpoint.get('label', 'Checkpoint')}`, "
        f"created `{checkpoint['timestamp']}` — discrete snapshot, independent of sync) "
        f"{_tag(checkpoint.get('provenance', PROVENANCE_VERIFIED))}"
        if checkpoint
        else f"- **Latest Checkpoint (Explicit Snapshot Timestamp):** `None` *(no explicit checkpoint recorded)* {_tag(PROVENANCE_UNKNOWN)}"
    )
    lines.extend(
        [
            f"- **Session Task Completion:** `{progress['session_task_summary']}` {_tag(progress['provenance'])}",
            f"- **Explicit Task Queue Progress:** {_progress_label(progress)}",
            *([inferred_val_line] if inferred_val_line else []),
            f"- **Overall Project Completion:** {progress['overall_project_label']} {_tag(progress['overall_project_provenance'])}",
            f"- **Codebase Footprint:** `{stats.get('total_files', 0)} files` across `{stats.get('total_dirs', 0)} folders` (`{stats.get('total_lines', 0)} lines`) {_tag(PROVENANCE_VERIFIED)}",
            f"- **Last Synchronized (Metadata Sync Timestamp):** `{session.get('last_sync_at', 'N/A')}` *(metadata/disk sync only — does not create or verify a checkpoint)* {_tag(PROVENANCE_VERIFIED if session.get('last_sync_at') else PROVENANCE_UNKNOWN)}",
            cp_line,
            "",
            "---",
            "",
            "## 1. Project Overview, Tech Stack & Commands",
            "",
            f"{proj.get('overview', 'Unknown')}{ov_src_note} {_tag(proj.get('overview_provenance', PROVENANCE_UNKNOWN))}",
            "",
            f"**Environment:** OS `{os.name}` | Workspace `{proj.get('root_path', '')}` | Store `{proj.get('storage_path', '')}` {_tag(PROVENANCE_VERIFIED)}",
            "",
        ]
    )

    if objectives:
        lines.append(f"**Project Objectives {_tag(PROVENANCE_VERIFIED)}:**")
        for obj in objectives[:12]:
            icon = "[x]" if obj.get("status") == "completed" else "[ ]"
            desc = f" — {obj.get('description')}" if obj.get("description") else ""
            lines.append(f"- {icon} **{obj.get('title', 'Objective')}**{desc}")
        lines.append("")
    else:
        lines.append(f"**Project Objectives:** _No explicit project objectives recorded via `continuity_set_project_info`._ {_tag(PROVENANCE_UNKNOWN)}")
        lines.append("")

    lines.extend(
        [
            f"**Tech Stack {_tag(tech.get('provenance', PROVENANCE_VERIFIED))}:** "
            f"Languages: {', '.join(tech.get('languages') or ['None detected'])} | "
            f"Frameworks: {', '.join(tech.get('frameworks') or ['None detected'])} | "
            f"Tools & Package Managers: {', '.join([*(tech.get('tools') or []), *(tech.get('package_managers') or [])]) or 'None detected'}",
            "",
        ]
    )

    if discovered_deps:
        lines.append(
            f"**Key Dependencies {_tag(PROVENANCE_VERIFIED)}:** "
            + ", ".join(f"`{d['name']}` (*{d['source_file']}*)" for d in discovered_deps[:15])
        )
        lines.append("")

    if entry_points:
        lines.append(f"**Detected Entry Points {_tag(PROVENANCE_VERIFIED)}:** {', '.join(f'`{ep}`' for ep in entry_points[:8])}")
        lines.append("")

    if key_files:
        lines.append(f"**Key Source & Config Files {_tag(PROVENANCE_VERIFIED)}:**")
        for kf in key_files[:12]:
            sym_note = f" — symbols: `{', '.join(kf['symbols'][:3])}`" if kf.get("symbols") else ""
            lines.append(
                f"- `{kf['path']}` (`{kf.get('role', 'core')}`, {kf.get('language', 'Text')}, "
                f"{kf.get('line_count', 0)} lines){sym_note}"
            )
        lines.append("")

    if cmds:
        lines.append(f"**Documented Commands {_tag(PROVENANCE_VERIFIED)}:**")
        for cmd in cmds[:8]:
            cwd_note = f" (in `{cmd['cwd']}`)" if cmd.get("cwd") not in (".", "") else ""
            lines.append(f"- `{cmd['command']}`{cwd_note} — `{cmd['category']}` *(from `{cmd['source_file']}`)*")
        lines.append("")
    else:
        lines.append(f"**Documented Commands:** _No build, test, or run commands documented in manifests or README._ {_tag(PROVENANCE_UNKNOWN)}")
        lines.append("")

    lines.extend(_render_git_lines(git_info))
    lines.append("")

    if interrupted:
        lines.extend(["## ⚠️ Session Recovery & Background Command Status", ""])
        for op in interrupted[-5:]:
            cmd_note = f" | Command: `{op['command']}`" if op.get("command") else ""
            attr_id = op.get("conversation_id")
            attr_note = (
                f" *(session: `{attr_id}` {_tag(op.get('attribution_provenance', PROVENANCE_UNKNOWN))})*"
                if attr_id
                else ""
            )
            op_status = op.get("status", "")
            if op_status == "command_still_running":
                badge = "[SESSION ENDED — COMMAND STILL RUNNING]"
                prov_str = f"{_tag(PROVENANCE_VERIFIED)} *(completion/exit: {_tag(PROVENANCE_UNKNOWN)})*"
            elif op_status == "session_ended_command_unverified":
                badge = "[SESSION INTERRUPTED — COMMAND STATUS UNVERIFIED]"
                prov_str = f"{_tag(PROVENANCE_VERIFIED)} *(command outcome: {_tag(op.get('command_provenance') or PROVENANCE_UNKNOWN)})*"
            elif op_status == "command_completed_after_session_end":
                badge = "[COMPLETED AFTER SESSION EXIT]"
                done_at = f", completed `{op['completed_at']}`" if op.get("completed_at") else ""
                prov_str = f"{_tag(op.get('command_provenance', PROVENANCE_VERIFIED))} *(exit code: {_tag(PROVENANCE_UNKNOWN)})*{done_at}"
            elif op_status == "command_failed":
                badge = "[COMMAND FAILED AFTER SESSION EXIT]"
                prov_str = _tag(op.get("command_provenance", PROVENANCE_VERIFIED))
            else:
                badge = "[INTERRUPTED — UNFINISHED]"
                prov_str = _tag(op.get("provenance", PROVENANCE_VERIFIED))
            lines.append(
                f"- **{badge}** Tool `{op.get('tool_name')}` on `{op.get('target_file') or 'N/A'}` "
                f"(started `{op.get('started_at')}`): {op.get('recovery_note', '')}{cmd_note}{attr_note} "
                f"{prov_str}"
            )
        lines.append("")

    active_in_flight_items: list[dict[str, Any]] = []
    if isinstance(in_flight, dict):
        if in_flight.get("tool_name"):
            active_in_flight_items.append(in_flight)
        turns_map = in_flight.get("turns")
        if isinstance(turns_map, dict):
            active_in_flight_items.extend(v for v in turns_map.values() if isinstance(v, dict))
    if active_in_flight_items:
        lines.extend(["## ⚠️ Active / Unclosed In-Flight Work (Not Complete)", ""])
        for item in active_in_flight_items[:8]:
            op_name = item.get("last_tool") or item.get("tool_name") or "agent_turn"
            tgt = item.get("target_file") or "N/A"
            cmd_note = f" | Command: `{item['command']}`" if item.get("command") else ""
            conv_note = (
                f" *(session: `{item['conversation_id']}` {_tag(item.get('attribution_provenance', PROVENANCE_UNKNOWN))})*"
                if item.get("conversation_id")
                else ""
            )
            cmd_warn = (
                " *(background command status unverified — may still be running)*"
                if op_name in ("run_command", "execute_command", "bash", "agent_turn")
                else ""
            )
            lines.append(
                f"- **[IN-FLIGHT — DO NOT TREAT AS COMPLETE]** `{op_name}` on `{tgt}` "
                f"(started `{item.get('started_at', '')}`){cmd_note}{conv_note}{cmd_warn} {_tag(PROVENANCE_VERIFIED)}"
            )
        lines.append("")

    lines.extend(["## 2. Completed Work", ""])
    if progress.get("has_tasks"):
        cc = progress["category_counts"]
        lines.append(
            f"- **Stored Task Categories {_tag(PROVENANCE_VERIFIED)}:** Development: `{cc['development']}` · "
            f"Testing: `{cc['testing']}` · Maintenance: `{cc['maintenance']}` · Unclassified: `{cc['unclassified']}`"
        )
        val_n = progress.get("validation_or_testing_tasks", 0)
        inferred_from_uncl = progress.get("inferred_validation_from_unclassified", 0)
        if cc["development"] == 0 and val_n > 0:
            lines.append(
                f"- **Inferred Display Classification & Scope {_tag(PROVENANCE_INFERRED)}:** "
                f"`{val_n}/{progress['total']}` recorded queue task(s) represent testing or plugin-validation workflows "
                f"(`{cc['testing']}` stored as `testing` + `{inferred_from_uncl}` inferred from stored `unclassified` records without modifying history; "
                f"`{cc['development']}` explicit `development` tasks recorded). `{progress['percent']}%` queue completion does **not** mean "
                f"`{proj.get('name', 'this project')}` application development is complete."
            )
        lines.append("")
    if completed:
        for t in completed[-15:]:
            files_str = ", ".join(f"`{f}`" for f in t.get("files", [])[:6])
            val_note = (
                f" *(inferred display classification: validation/test task {_tag(PROVENANCE_INFERRED)})*"
                if get_task_category_label(t) == TASK_CATEGORY_UNCLASSIFIED
                and is_validation_or_test_task(t, transient_paths)
                else ""
            )
            lines.append(
                f"- **[DONE]** {_task_category_tag(t)} {t.get('title')}"
                + (f" — {t.get('summary')}" if t.get("summary") else "")
                + (f" *(Files: {files_str})*" if files_str else "")
                + val_note
                + f" {_tag(t.get('provenance', PROVENANCE_VERIFIED))}"
            )
    else:
        lines.append(f"- _No tasks recorded via `continuity_manage_task`._ {_tag(PROVENANCE_UNKNOWN)}")

    lines.extend(["", "## 3. Current Progress & Observed Session Activity", ""])
    if cur:
        lines.append(f"- **Current Active Task:** {_task_category_tag(cur)} {cur.get('title')} {_tag(cur.get('provenance', PROVENANCE_VERIFIED))}")
        if cur.get("objective"):
            lines.append(f"- **Objective:** {cur.get('objective')}")
        if cur.get("notes"):
            lines.append(f"- **Notes:** {cur.get('notes')}")
        if cur.get("files_touched"):
            lines.append(f"- **Files Involved:** {', '.join(f'`{f}`' for f in cur['files_touched'])}")
        for sub in cur.get("subtasks", []):
            if isinstance(sub, dict):
                lines.append(f"  - {'[x]' if sub.get('done') else '[ ]'} {sub.get('title', '')}")
            else:
                lines.append(f"  - [ ] {sub}")
    else:
        lines.append(f"- **Current Active Task (Explicit Active Task):** _None recorded via `continuity_manage_task` (not inferred from historical commands)._ {_tag(PROVENANCE_UNKNOWN)}")

    lines.append(
        f"- **Observed Session Activity {_tag(PROVENANCE_VERIFIED)}:** "
        f"{len(substantive_files)} substantive file change(s), "
        f"{len(transient_files)} transient file(s), "
        f"{session.get('operations_completed', 0)} recorded operations."
    )
    if handoff_from and handoff_from.get("last_substantive_prompt"):
        same_conv = handoff_from.get("conversation_id") == session.get("conversation_id")
        same_note = " *(same conversation prior turn)*" if same_conv else ""
        ended_note = f" @ `{handoff_from['ended_at']}`" if handoff_from.get("ended_at") else ""
        lines.append(
            f"- **Previous Session Request{same_note} {_tag(PROVENANCE_VERIFIED)}:** "
            f"\"{handoff_from['last_substantive_prompt'][:300]}\"{ended_note}"
        )
    if handoff_from and handoff_from.get("last_activity"):
        lines.append(f"- **Previous Session Last Activity {_tag(PROVENANCE_VERIFIED)}:** {handoff_from['last_activity']}")
    if session.get("last_substantive_prompt") and session.get("last_substantive_prompt") != (handoff_from or {}).get("last_substantive_prompt"):
        lines.append(f"- **Current / Last Substantive Request {_tag(PROVENANCE_VERIFIED)}:** \"{session['last_substantive_prompt'][:300]}\"")
    if session.get("last_user_prompt"):
        ephemeral_tag = " *(classified as ephemeral/cleanup [INFERRED])*" if session.get("last_user_prompt_ephemeral") else ""
        if session["last_user_prompt"] != session.get("last_substantive_prompt"):
            lines.append(f"- **Latest Immediate Prompt {_tag(PROVENANCE_VERIFIED)}:** \"{session['last_user_prompt'][:300]}\"{ephemeral_tag}")
    if session.get("last_activity_summary"):
        recent_acts_list = state.get("recent_activities", [])
        act_ts = ""
        if recent_acts_list and isinstance(recent_acts_list[0], dict) and recent_acts_list[0].get("summary") == session["last_activity_summary"]:
            act_ts = str(recent_acts_list[0].get("timestamp") or "")
        act_ts_note = f" (event recorded @ `{act_ts}`)" if act_ts else ""
        lines.append(
            f"- **Last Observed Activity {_tag(session.get('last_activity_provenance', PROVENANCE_VERIFIED))}:** "
            f"{session['last_activity_summary']}{act_ts_note}"
        )
    if session.get("last_sync_at"):
        lines.append(
            f"- **Last State Synchronization {_tag(PROVENANCE_VERIFIED)}:** `{session['last_sync_at']}` "
            f"*(metadata/disk sync timestamp only; does not create or verify a checkpoint)*"
        )
    if checkpoint:
        lines.append(
            f"- **Last Verified Checkpoint {_tag(checkpoint.get('provenance', PROVENANCE_VERIFIED))}:** "
            f"`{checkpoint.get('id')}` — {checkpoint.get('label', 'Checkpoint')} (checkpoint created @ `{checkpoint.get('timestamp', '')}`, "
            f"active task recorded: `{checkpoint.get('active_task') or 'None'}`)"
        )
    else:
        lines.append(f"- **Last Verified Checkpoint:** _No verified checkpoint recorded yet._ {_tag(PROVENANCE_UNKNOWN)}")

    sessions_by_id = state.get("sessions_by_id", {})
    if isinstance(sessions_by_id, dict) and len(sessions_by_id) > 1:
        sess_bits = []
        for sid, srec in list(sessions_by_id.items())[-5:]:
            if isinstance(srec, dict):
                s_model = srec.get("model") or "unknown"
                s_term = srec.get("last_termination_reason") or "active"
                sess_bits.append(f"`{sid}` ({s_model}, {s_term})")
        if sess_bits:
            lines.append(f"- **Concurrent / Recent Sessions {_tag(PROVENANCE_VERIFIED)}:** " + "; ".join(sess_bits))

    recent_acts = state.get("recent_activities", [])
    if recent_acts:
        lines.append(f"- **Recent Recorded Events {_tag(PROVENANCE_VERIFIED)}:**")
        for act in recent_acts[:6]:
            a_conv = act.get("conversation_id")
            a_note = f" (`{a_conv}`)" if a_conv else ""
            lines.append(
                f"  - `{act.get('timestamp', '')}` [`{act.get('event_type', 'event')}`]{a_note}: {act.get('summary', '')}"
            )

    last_cmd = state.get("last_command_run")
    if isinstance(last_cmd, dict) and last_cmd.get("command"):
        latest_edit_ts = substantive_files[0].get("timestamp", "") if substantive_files else ""
        stale_note = " (STALE — files changed after run)" if latest_edit_ts and latest_edit_ts > str(last_cmd.get("timestamp", "")) else ""
        status_label = (
            "failed (hook error)"
            if last_cmd.get("status") == "failed"
            else "ran without hook error (exit code unverified)"
        )
        lines.append(
            f"- **Historical Command / Verification Status {_tag(last_cmd.get('provenance', PROVENANCE_INFERRED))}:** "
            f"`{last_cmd['command']}` — {status_label}{stale_note} at `{last_cmd.get('timestamp', '')}` *(historical execution only — not an active task)*"
        )
    else:
        lines.append(f"- **Verification Status:** _No test or build command execution observed in session._ {_tag(PROVENANCE_UNKNOWN)}")

    lines.extend(["", "## 4. Modified Files & Change Summaries (Secret-Scrubbed)", ""])
    if substantive_files:
        for rf in substantive_files[:15]:
            lines.append(
                f"### `{rf.get('path')}` (`{rf.get('action')}` via `{rf.get('source', 'sync')}` @ `{rf.get('timestamp')}`) "
                f"{_tag(rf.get('provenance', PROVENANCE_VERIFIED))}"
            )
            lines.append(f"- **Summary:** {rf.get('summary', 'Updated')}")
            if rf.get("conversation_id"):
                lines.append(
                    f"- **Session Attribution:** `{rf['conversation_id']}` "
                    f"{_tag(rf.get('attribution_provenance', PROVENANCE_UNKNOWN))}"
                )
            if rf.get("task_id"):
                lines.append(f"- **Task ID:** `{rf['task_id']}`")
            hunks = rf.get("preview_hunks") or []
            if hunks:
                lines.append("```diff")
                lines.extend(hunks[:8])
                lines.append("```")
            lines.append("")
    else:
        lines.append("- _No substantive source file modifications observed in this session._\n")

    if transient_files:
        lines.append(
            f"**Transient Session Artifacts {_tag(PROVENANCE_VERIFIED)}:** "
            + ", ".join(f"`{rf['path']}` (created & deleted within session)" for rf in transient_files[:8])
        )
        lines.append("")

    lines.extend(["## 5. Pending Work (Priority Order)", ""])
    if sorted_pending:
        for t in sorted_pending:
            lines.append(
                f"- [ ] **[{t.get('priority', 'medium').upper()}] {t.get('title')}** {_task_category_tag(t)}"
                + (f" — {t.get('details')}" if t.get("details") else "")
                + f" {_tag(t.get('provenance', PROVENANCE_VERIFIED))}"
            )
    else:
        lines.append(f"- _No explicit pending tasks queued._ {_tag(PROVENANCE_UNKNOWN)}")

    lines.extend(["", "## 6. Known Issues, Blockers & Attempted Solutions", ""])
    if issues:
        for iss in issues:
            fl = f" in `{iss['file_path']}`" if iss.get("file_path") else ""
            lines.append(
                f"- **[BLOCKER]** {iss.get('title')}{fl}: {iss.get('details', '')} "
                f"{_tag(iss.get('provenance', PROVENANCE_VERIFIED))}"
            )
    else:
        lines.append("- _No unresolved project source-code errors or blockers._")
    if external_integrations:
        lines.extend(["", f"**External / Plugin Integration Issues *(Non-Project)* {_tag(PROVENANCE_VERIFIED)}:**"])
        for iss in external_integrations[-5:]:
            lines.append(_format_external_integration_line(iss))
    if external_limits:
        lines.extend(["", f"**External / Host Limits *(Historical Non-Code Events)* {_tag(PROVENANCE_VERIFIED)}:**"])
        for iss in external_limits[-5:]:
            lines.append(_format_external_limit_line(iss))
    if resolved_issues:
        lines.append("")
        lines.append(f"**Resolved Issues / Attempted Solutions {_tag(PROVENANCE_VERIFIED)}:**")
        for iss in resolved_issues[-5:]:
            lines.append(f"- ~~{iss.get('title')}~~ — Resolution: {iss.get('resolution') or 'Marked resolved'}")

    lines.extend(["", "## 7. Technical Decisions & Constraints", ""])
    if decisions:
        for d in decisions[-10:]:
            files_note = (
                f" *(Files: {', '.join(f'`{f}`' for f in d.get('files', [])[:5])})*"
                if d.get("files")
                else ""
            )
            impact_note = f" Impact: {d.get('impact')}" if d.get("impact") else ""
            lines.append(f"- **{d.get('title')}**: {d.get('rationale', '')}{impact_note}{files_note} {_tag(PROVENANCE_VERIFIED)}")
    else:
        lines.append(f"- _No explicit technical decisions recorded yet._ {_tag(PROVENANCE_UNKNOWN)}")
    if deps_cfg:
        lines.append("")
        lines.append(f"**Recent Config / Dependency Changes {_tag(PROVENANCE_VERIFIED)}:**")
        for dc in deps_cfg[-6:]:
            lines.append(f"- `{dc.get('file')}` ({dc.get('change_type', 'updated')}): {dc.get('summary', '')}")

    lines.extend(["", "## 8. Relevant Folder Structure & Component Links (Skip Full Scan)", ""])
    if dirs:
        for dname, dinfo in sorted(dirs.items())[:25]:
            samples = dinfo.get("sample_files") or []
            sample_note = f" — files: {', '.join(f'`{s}`' for s in samples[:4])}" if samples else ""
            lines.append(
                f"- `{dname}/` — {dinfo.get('file_count', 0)} files "
                f"(roles: {', '.join(dinfo.get('roles', []))}){sample_note} {_tag(PROVENANCE_VERIFIED)}"
            )
    else:
        lines.append(f"- _No folders indexed yet._ {_tag(PROVENANCE_UNKNOWN)}")
    edges = components.get("edges", [])
    if edges:
        lines.append("")
        lines.append("**Key Component Dependencies:**")
        for edge in edges[:15]:
            lines.append(f"- `{edge['from']}` -> `{edge['to']}`")

    lines.extend(["", "## 9. Next Steps", ""])
    grounded_steps = _build_grounded_next_steps(state, substantive_files, transient_files)
    for idx, ns in enumerate(grounded_steps, 1):
        targets = (
            f" (Start at: {', '.join(f'`{f}`' for f in ns.get('target_files', []))})"
            if ns.get("target_files")
            else ""
        )
        rat = f" — {ns.get('rationale')}" if ns.get("rationale") else ""
        lines.append(
            f"{idx}. **{ns.get('step')}**{targets}{rat} {_tag(ns.get('provenance', PROVENANCE_VERIFIED))}"
        )

    lines.extend(["", "## 10. Known Tracking Limitations", ""])
    for lim in state.get("known_limitations", []):
        lines.append(f"- {lim} {_tag(PROVENANCE_UNKNOWN)}")
    lines.append("")
    return "\n".join(lines)


def render_session_briefing(state: dict[str, Any], structure: dict[str, Any]) -> str:
    """Render a compact (<900 tokens) SessionStart briefing injected into new agent sessions."""
    proj = state.get("project", {})
    tasks = state.get("tasks", {})
    session = state.get("agent_session", {})
    progress = compute_overall_progress(state)
    stats = structure.get("stats", {})
    stage_val, stage_prov, stage_obs = assess_development_stage(state)

    handoff_from = session.get("last_handoff_from") or {}
    prev_model = handoff_from.get("model") or session.get("current_model", "unknown")
    stop_reason = (
        session.get("last_termination_reason")
        or handoff_from.get("termination_reason")
        or "N/A"
    )

    cur = tasks.get("current")
    completed = tasks.get("completed", [])
    pending = tasks.get("pending", [])
    substantive_files, transient_files = _split_recent_files(state.get("recent_files", []))
    open_issues = [i for i in state.get("errors_and_issues", []) if i.get("status", "open") != "resolved"]
    interrupted = state.get("interrupted_operations", [])
    next_steps = _build_grounded_next_steps(state, substantive_files, transient_files)[:4]

    prog_str = (
        f"{progress['percent']}% ({progress['completed']}/{progress['total']} tasks)"
        if progress.get("has_tasks")
        else "No tasks recorded"
    )
    overall_str = (
        f"{progress['overall_project_percent']}% ({progress['completed_objectives']}/{progress['total_objectives']} objectives)"
        if progress.get("overall_project_percent") is not None
        else "UNKNOWN"
    )

    parts: list[str] = [
        f"[AGENTBRIDGE BRIEFING — {proj.get('name', 'Project')}]",
        f"Stage: {stage_val} {_tag(stage_prov)} | "
        f"Task Queue: {prog_str} | "
        f"Overall Project Completion: {overall_str} {_tag(progress['overall_project_provenance'])} | "
        f"Codebase: {stats.get('total_files', 0)} files",
        f"Previous Model: {prev_model} | Stop Reason: {stop_reason} | Last Sync: {session.get('last_sync_at', 'N/A')}",
    ]
    if stage_obs:
        parts.append(f"Stage Observation [INFERRED]: {stage_obs}")

    if proj.get("overview_provenance") != PROVENANCE_UNKNOWN:
        parts.append(f"Overview {_tag(proj.get('overview_provenance'))}: {proj['overview'][:220]}")

    if interrupted:
        last_int = interrupted[-1]
        st = last_int.get("status", "")
        if st == "command_still_running":
            parts.append(
                f"BACKGROUND COMMAND ACTIVE [VERIFIED]: `{last_int.get('command') or last_int.get('tool_name')}` "
                f"continued running after session exit ({last_int.get('recovery_note', '')})"
            )
        elif st == "session_ended_command_unverified":
            parts.append(
                f"SESSION INTERRUPTED (COMMAND UNVERIFIED) [VERIFIED/UNKNOWN]: `{last_int.get('tool_name')}` "
                f"({last_int.get('recovery_note', '')})"
            )
        elif st == "command_completed_after_session_end":
            parts.append(
                f"POST-SESSION COMMAND COMPLETED [VERIFIED]: `{last_int.get('command') or last_int.get('tool_name')}` "
                f"completed at {last_int.get('completed_at', '')} (exit code UNVERIFIED)"
            )
        elif st == "command_failed":
            parts.append(
                f"POST-SESSION COMMAND FAILED [VERIFIED]: `{last_int.get('command') or last_int.get('tool_name')}` "
                f"({last_int.get('error') or last_int.get('recovery_note', '')})"
            )
        else:
            parts.append(
                f"INTERRUPTED OPERATION [VERIFIED]: `{last_int.get('tool_name')}` on `{last_int.get('target_file') or 'N/A'}` "
                f"({last_int.get('recovery_note', '')})"
            )

    if cur:
        parts.append(
            f"Current Task IN PROGRESS [{get_task_category_label(cur)}] {_tag(cur.get('provenance'))}: {cur.get('title')}"
            + (f" ({cur.get('notes')})" if cur.get("notes") else "")
        )
    elif pending:
        parts.append(f"Next Pending Task: {pending[0].get('title')}")

    if completed:
        parts.append("Recently Completed [VERIFIED]: " + "; ".join(t.get("title", "") for t in completed[-3:]))

    if substantive_files:
        parts.append(
            "Recently Modified Files [VERIFIED]: "
            + ", ".join(f"{rf['path']} ({rf['action']}: {rf.get('summary', '')})" for rf in substantive_files[:5])
        )

    if open_issues:
        proj_root = proj.get("root_path")
        code_open = [i for i in open_issues if not is_non_project_blocker_issue(i, proj_root)]
        ext_integ_open = [i for i in open_issues if is_external_integration_issue(i, proj_root)]
        ext_open = [i for i in open_issues if is_external_limit_issue(i)]
        if code_open:
            parts.append(
                "OPEN BLOCKERS [VERIFIED]: "
                + "; ".join(f"{i.get('title')}: {i.get('details', '')[:100]}" for i in code_open[:3])
            )
        if ext_integ_open:
            parts.append(
                "EXTERNAL PLUGIN/MCP ISSUES (NON-CODE) [VERIFIED]: "
                + "; ".join(f"{i.get('title')}: {i.get('details', '')[:100]}" for i in ext_integ_open[:2])
            )
        if ext_open:
            parts.append(
                "EXTERNAL LIMIT / SERVER NOTE (HISTORICAL) [VERIFIED]: "
                + "; ".join(
                    _sanitize_historical_countdown(
                        f"{i.get('title')}: {i.get('details', '')[:140]}",
                        str(i.get("timestamp") or ""),
                    )
                    for i in ext_open[:2]
                )
            )

    if next_steps:
        parts.append(
            "Next Steps: "
            + " | ".join(
                f"{idx}. {ns.get('step')} {_tag(ns.get('provenance'))}" for idx, ns in enumerate(next_steps, 1)
            )
        )

    parts.append(
        "NOTE: Tracking data is stored externally (repo files untouched). Call `continuity_get_handoff` "
        "for full diffs/architecture instead of scanning the entire workspace."
    )
    return "\n".join(parts)
