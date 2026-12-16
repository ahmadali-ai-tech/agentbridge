# Changelog

All notable implemented changes to **AgentBridge** *(formerly Agent Continuity)* are documented here.

## [2.2.0] — Stable Release Candidate Freeze

### Added
- **Product Rename (`AgentBridge`):**
  - Updated user-facing branding from Agent Continuity to **AgentBridge** (repository: `agentbridge`, tagline: *"Persistent Context & Handoff for AI Coding Agents."*), while retaining internal `agent-continuity` package/storage/MCP tool identifiers for full backward compatibility with existing `PLUGIN_DATA`.
- **Dashboard Redesign (`dashboard_html.py`):**
  - Restrained neutral palette with a single blue accent, two-tier project header (`Active` indicator, source tag, stage, completion status, agent, Git branch, checkpoint, path, and activity), five uniform summary metric cards, hairline-divided list panels, intentional empty states, and responsive tablet/narrow-screen wrapping (including single-line `<select>` ellipsis truncation and wrapped navigation tabs at narrow widths).
- **Session Recovery & Background Command Lifecycle (`store.py`, `hooks.py`, `renderer.py`):**
  - Separated abrupt agent-session exit from background command outcomes (`session_ended_command_unverified`, `command_still_running`, `command_completed_after_session_end`, `command_failed`) so still-running background commands are never falsely marked interrupted or completed without hook evidence.
  - Reconciles stale `IN_FLIGHT.json` `agent_turn` records across conversations on `SessionStart` (`stale_after_seconds=300`) while keeping active non-stale sibling turns and exact conversation attribution intact.
  - Added post-session `PostToolUse` command reconciliation (`reconcile_post_session_command`) and ensured failed `PostToolUse` commands persist `last_command_run` state.
- **Optional Task Categories (`development`, `testing`, `maintenance`) & `unclassified` Preservation:**
  - Supported optional `category` across `models.py`, `ContinuityStore.manage_task`, MCP tool schemas (`continuity_manage_task`), CLI (`task --category`), `HANDOFF.md`, `PROGRESS.md`, and Dashboard badges (`Development`, `Testing`, `Maintenance`, `Unclassified`).
  - Historical and omitted tasks remain `unclassified` on disk without migration or silent rewriting.
- **Separated Progress Metrics:**
  - Empty task queues display `"No tasks recorded"` across Dashboard, MCP responses, CLI status, briefings, `HANDOFF.md`, and `PROGRESS.md` (never `0% (0/0 tasks)`).
  - Overall Project Completion remains `UNKNOWN` unless backed by explicit project objectives and supporting evidence, independent of task queue completion.
- **OS-Level Cross-Process Transaction Locking (`ContinuityStore.transaction()`):**
  - Per-lock-path `threading.RLock` paired with OS kernel locking (`msvcrt.locking` on Windows; `fcntl.flock` branch on POSIX) replacing stale-age `.store.lock` takeover.
- **Fresh Handoff Delivery & Multi-Stage Copy Fallback:**
  - `export_handoff()`, `get_dashboard_payload()`, `continuity_get_handoff`, and CLI `handoff`/`progress` always render fresh Markdown from current `STATE.json`, `STRUCTURE.json`, and `IN_FLIGHT.json`.
  - Three-stage **Copy Handoff** pipeline (`navigator.clipboard.writeText` -> hidden `<textarea>` `execCommand("copy")` -> **Handoff Document** tab reveal + full text selection for `Ctrl+C`) with `computeStateSig` polling updates across task/decision/interruption/handoff changes.
- **Documentation & Installer Parity (`README.md`, `CHANGELOG.md`, `CONTRIBUTING.md`, `install.ps1`, `install.sh`):**
  - Added full architecture, external `PLUGIN_DATA` storage & backup/restore guidance, provenance badge reference, troubleshooting steps (including the observed Antigravity Plugins disable/enable and Settings -> Conversations toggle workarounds), and honest platform/theme limitations.

### Fixed
- **External Limit & Plugin/MCP Integration Issue Classification:** Separated external quota (`429`) / model-lookup host failures (`EXTERNAL LIMIT`, annotating old countdown durations as historical non-live estimates) and out-of-workspace plugin/MCP infrastructure read errors such as missing `instructions.md` (`external_integration` / `EXT INFRA`) from project source-code blockers and stage inference.
- **Stage & Timestamp Accuracy (`models.py`, `store.py`, `renderer.py`):** Reports `UNKNOWN` `[UNKNOWN]` development stage when no substantive application code changes, explicit `development` tasks, or genuine blockers are observed (paired with an `[INFERRED]` observation), cleanly separates stored vs. inferred task classification counts, and keeps `Last Synchronized` distinct from `Latest Checkpoint` timestamps.
- **Stale File Tool Error & Recovery Fixes:** Auto-resolves prior open `hook:` file errors when subsequent operations succeed on the same file; preserves prior turn termination updates accurately on crash reconciliation; normalizes UTF-8 BOM hook stdin (`hook_runner.py`) and dict-wrapped `workspaceFolders` payloads (`hooks.py`).
- **Concurrent Session Isolation:** Scoped `sessions_by_id`, `files_accessed`, `last_command_run`, `pending_recovery`, `last_recovery_marker`, and `session_file_lifecycle_by_conv` per `conversationId`, while attributing unattributed background/watcher syncs to `"unknown"` (`[UNKNOWN]`).

## [2.2.0] — Initial v2.2 Base
- Added MCP `tools.listChanged: true` + one-shot `notifications/tools/list_changed` startup mitigation, generic multi-stack metadata discovery, and parent/worktree Git repository detection.
