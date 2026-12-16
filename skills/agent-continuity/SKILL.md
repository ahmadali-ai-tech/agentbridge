---
name: agent-continuity
description: >-
  Manage persistent external project memory, incremental structure & Git tracking,
  provenance-tagged checkpoints, agent handoff documents, and the Project State
  Dashboard. Use when resuming work from a previous agent, preparing to switch
  agents or hit a credit limit, reviewing project progress, or opening the
  Continuity Dashboard.
---

# AgentBridge Runbook

All continuity tracking data is stored **outside** the target project repository (under `PLUGIN_DATA`) so your project's source files and Git working tree remain completely clean.

## 1. Resuming Work From a Previous Agent

1. Read the injected `[AGENTBRIDGE BRIEFING]` or call `continuity_get_handoff` first instead of scanning the entire codebase.
2. Pay attention to provenance tags (`[VERIFIED]`, `[INFERRED]`, `[UNKNOWN]`) and any **Interrupted Operations** or **Known Tracking Limitations** (such as unsaved IDE buffers).
3. Call `continuity_sync` only if you want an immediate manual refresh of disk and Git state.
4. Continue from the highest-priority next step and update the active task via `continuity_manage_task`.

## 2. Preparing a Clean Handoff / Switching Agents

1. Ensure the current task's notes and subtasks are updated via `continuity_manage_task`.
2. Update exact follow-up steps using `continuity_record_next_steps`.
3. Call `continuity_create_checkpoint` with a descriptive label.
4. Optionally call `continuity_export_handoff` only if the user explicitly asks to write a `HANDOFF.md` file inside a directory.

## 3. Opening the Project State Dashboard

- Call `continuity_open_dashboard` to render the interactive **Continuity** dashboard inline, in the side pane (`aux_pane`), or full-page in the sidebar (`global`). It supports switching across multiple tracked projects.
- For standalone browser viewing outside Antigravity, run:
  `python src/cli.py --workspace "<path>" dashboard --open`
