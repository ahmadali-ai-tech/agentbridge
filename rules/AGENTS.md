# AgentBridge Rules

This workspace uses **AgentBridge** (`agent-continuity` plugin) to maintain persistent project memory outside the project's source repository (`PLUGIN_DATA`) so original source files remain untouched.

1. **Trust the AgentBridge Briefing first (avoid wasteful full scans)**:
   - On session start, read the injected `[AGENTBRIDGE BRIEFING]` and call `continuity_get_handoff` (passing `workspace_path` for your current workspace) **before** scanning the repository.
   - Always pass `workspace_path` explicitly when calling `agent-continuity` MCP tools so the global MCP server targets your active workspace accurately.
   - Distinguish clearly between `[VERIFIED]` facts, `[INFERRED]` estimates, and `[UNKNOWN]` items—never present inferred or unknown information as confirmed facts.

2. **Keep task and architectural memory accurate**:
   - When starting a meaningful unit of work, call `continuity_manage_task` (`action: "start"` or `"update"`) with the task title, objective, and target files.
   - When finishing a task, call `continuity_manage_task` (`action: "complete"`) with a concise summary.
   - Record important architectural choices with `continuity_record_decision`, unresolved bugs/blockers with `continuity_record_issue`, and prioritized follow-ups with `continuity_record_next_steps`.
   - Set or refine project overview, objectives, and verified development stage with `continuity_set_project_info`.

3. **Leave a clean handoff state**:
   - File reads, edits, creations, deletions, command runs, Git status, and tool errors are captured automatically by lifecycle hooks and background filesystem watching; `HANDOFF.md` and `PROGRESS.md` are maintained in external storage.
   - Before major milestones or switching agents, call `continuity_create_checkpoint` so the next agent inherits a verified external checkpoint.
