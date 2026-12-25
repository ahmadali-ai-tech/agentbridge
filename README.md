# AgentBridge (`agentbridge`) for Google Antigravity (v2.2.0)

**Persistent Context & Handoff for AI Coding Agents.**

AgentBridge provides external-first project memory, automatic activity and incremental structure tracking, provenance-tagged handoff documents (`[VERIFIED]` / `[INFERRED]` / `[UNKNOWN]`), session recovery tracking, and a presentation-ready **Project State Dashboard** — built for **Google Antigravity**.

AgentBridge exists so switching AI models, exhausting conversation quota, or restarting Antigravity never forces a fresh agent to blindly re-scan your codebase or guess what changed.

> **Compatibility Note:** Formerly named *Agent Continuity*. Existing internal identifiers (`name: "agent-continuity"`, `continuity_*` MCP tools, and the external storage directory `~/.gemini/antigravity/plugin_data/agent-continuity/`) are intentionally retained so existing user data and upgrades remain seamless.

---

## Key Features & Supported Workflows

- **External-First Storage (No Repository Pollution):** All tracking state is written outside tracked repositories under `PLUGIN_DATA` (`~/.gemini/antigravity/plugin_data/agent-continuity/`). Source repositories remain untouched unless you explicitly run `export-handoff`.

- **Automatic Lifecycle Tracking:** Captures session starts, prompts, file writes/deletes, terminal command activity, and turn endings via `hooks.json` (`SessionStart`, `PreInvocation`, `PostToolUse`, `Stop`), complemented by a lightweight background file watcher (`watcher.py`).

- **Explicit Workspace Selection & Multi-Project Isolation:** Tracks each workspace under a deterministic ID (`<slug>-<hash>`). Dashboard reads and background watcher runs never hijack `registry.json["selected_project_id"]`.

- **Generic Project Discovery & Nested Git Support:** Dynamically extracts overview, entry points, commands, dependencies, and language/role metrics across Python, JS/TS/React, Java, C++, Rust, Go, and bare folders. Discovers nested parent `.git` directories and worktree `.git` pointer files using read-only Git checks.

- **Honest Progress & Task Categories:** Tracks explicit tasks (`development`, `testing`, `maintenance`, or legacy `unclassified` preserved untouched on disk) separately from **Overall Project Completion**, which stays `UNKNOWN` unless backed by explicit objectives and supporting evidence.

- **Multi-Conversation Concurrency & Recovery:** Serializes state mutations with per-project re-entrant `threading.RLock` and OS kernel locks (`msvcrt.locking` on Windows; `fcntl.flock` on POSIX), isolates per-conversation session records (`sessions_by_id`), and distinguishes session exit from background command status in `IN_FLIGHT.json`.

- **Secret Protection:** Implements exclusions for `.env*` files, private keys, and credential files, alongside redaction of API keys, tokens, and credentials from diffs, logs, commands, and Git remote URLs. These safeguards reduce accidental exposure but should not replace careful review before sharing a repository or its data.

---

## Using the Dashboard

### Opening the Dashboard

- **Inside Google Antigravity:** Open **AgentBridge** from the **Plugins** sidebar (`continuity_open_dashboard` UI entrypoint), or ask your agent: `"Show the AgentBridge dashboard and current project progress"`.

- **Standalone Local Browser Mode:**

```powershell
python src/cli.py --workspace "path/to/project" dashboard --open
```

### Dashboard Controls

- **Project Switcher & `+ Open Workspace`:** Switch between registered projects cleanly or register a workspace directory manually when the global sidebar pane does not supply an active workspace path.

- **Sync:** Runs an incremental workspace scan (`mtime_ns`, file size, SHA-256), metadata refresh, and read-only Git status check for the currently selected project.

- **Checkpoint:** Saves a timestamped snapshot under `CHECKPOINTS/cp_*.json` and renders updated `HANDOFF.md` / `PROGRESS.md`.

- **Copy Handoff:** Copies the complete, non-truncated `HANDOFF.md` document via a three-stage browser path (`navigator.clipboard.writeText` → hidden `<textarea>` `document.execCommand("copy")` → automatic switch to the **Handoff Document** tab with full text selected for manual `Ctrl+C`).

- **Navigation Tabs:**
  - **Overview:** Project overview, Current & Pending Tasks, Completed Tasks, Recently Modified Files, Next Steps & Blockers, Recent Decisions & Issues, and Project Statistics.
  - **Handoff Document:** Full freshly rendered Markdown handoff with line/character count and dedicated copy control.
  - **Structure, Git & Stack:** Detected Git repository/worktree state, languages, frameworks, tools, dependencies, documented commands, key source files, and folder role breakdown.
  - **Activity & Decisions:** Recent chronological event feed plus recorded technical decisions and known tracking limitations.

---

## Handoff, Recovery & Progress Semantics

### Task Queue Progress vs. Overall Project Completion

- **Task Queue Progress** measures only recorded tasks in `STATE.json["tasks"]` and displays `"No tasks recorded"` when empty (never `0% (0/0 tasks)`).

- When all recorded tasks are testing/validation tasks (or legacy `unclassified` validation entries), `HANDOFF.md` explicitly separates stored task counts (`[VERIFIED]`) from any heuristic validation display note (`[INFERRED]`) and clarifies that `100%` queue completion does **not** mean application development is complete.

- **Overall Project Completion** remains **`UNKNOWN`** unless explicit project objectives are recorded via `continuity_set_project_info` with supporting completion evidence.

- **Development Stage** reports **`UNKNOWN`** when a repository has no observed substantive application code changes, explicit `development` tasks, or genuine codebase blockers—never inferring `"implementation"` merely from pre-existing files or validation test files.

- **Last Synchronized vs. Latest Checkpoint:** `Last Synchronized` reflects only disk/metadata synchronization time; it does not create or verify a checkpoint snapshot (`Latest Checkpoint` preserves the checkpoint's own creation timestamp).

### Session Recovery & Background Command Behavior

- Abrupt Antigravity termination (e.g., `taskkill`) prevents the `Stop` hook from running cleanly and leaves the active conversation turn in `IN_FLIGHT.json`.

- When Antigravity reopens and `SessionStart` runs, AgentBridge reconciles the active conversation's entry plus stale turns older than 300 seconds (while keeping active non-stale sibling tabs untouched).

- Because Google Antigravity-managed background PowerShell/shell processes can continue running independently after Antigravity exits:
  - Abrupt session exit never assumes a running background command was interrupted or completed. It records `session_ended_command_unverified` (`command_status: "unverified"` `[UNKNOWN]`).
  - If a subsequent `PostToolUse` command event arrives after reopen, matching post-session records transition cleanly to `command_completed_after_session_end` (`exit_verified: False` `[UNKNOWN]` since `PostToolUse` provides no shell exit code) or `command_failed` (`[VERIFIED]`).
  - AgentBridge never terminates, kills, or directly controls Antigravity-managed background OS processes.

### Provenance & Status Meanings

| Badge / Status | Meaning |
| :--- | :--- |
| **`VERIFIED`** | Directly observed from files on disk, Git metadata, hook events, or explicit `continuity_*` tool calls. |
| **`INFERRED`** | Heuristic or unverified inference (e.g., inferred stage from edits, validation task classification, `command` exit cleanliness without exit code). |
| **`UNKNOWN`** | Absent or unverifiable evidence (no README overview, no explicit active task, unverified command status after crash, Git working-tree state without `git` CLI). |
| **`EXTERNAL`** (`EXT INFRA` / `LIMIT`) | Non-workspace/host events stored separately from project source blockers: external `PLUGIN_DATA` storage, host quota (`429`) / model-unavailable stops (with old countdowns annotated as historical), and plugin/MCP infrastructure read errors (such as missing `.gemini/.../instructions.md`). |

---

## Architecture

- **`src/continuity_core/`** *(Environment-agnostic core engine)*:
  - `models.py` — Schemas, provenance constants, external limit and plugin/MCP integration issue classifiers, stage assessment, task categories, and conversation attribution helpers.
  - `security.py` — Secret file exclusions and regex redaction for keys, tokens, URLs, and credentials.
  - `metadata.py` — Project-agnostic overview, entry-point, dependency, and command discovery from READMEs and manifests.
  - `git_probe.py` — Read-only Git discovery (including nested parent repositories and `.git` worktree pointer files).
  - `tracker.py` — Incremental `mtime_ns` / `size` / SHA-256 tree scanner, redacted diffs, symbol extraction, and component graph.
  - `store.py` — Atomic external store (`ContinuityStore`, `ProjectRegistry`) with OS-level `.store.lock` transactions, `IN_FLIGHT.json` reconciliation, checkpoints, and project isolation.
  - `renderer.py` — Provenance-aware `PROGRESS.md`, fresh `HANDOFF.md`, and compact `SessionStart` / `PreInvocation` briefings.
  - `watcher.py` — Background filesystem polling watcher for external edits.
  - `web.py` — Local standalone HTTP server for browser inspection (`cli.py dashboard`).

- **`src/adapters/antigravity/`** *(Antigravity adapter)*:
  - `hooks.py` — Lifecycle handlers (`SessionStart`, `PreInvocation`, `PostToolUse`, `Stop`, plus optional `pre_tool_use` entry point in `hook_runner.py`). `hooks.json` intentionally omits `PreToolUse` so tool execution permissions are never intercepted.
  - `mcp_server.py` — Stdio JSON-RPC MCP server + background watcher + `ui://continuity/dashboard.html` MCP App (`aux_pane` & `global` sidebar entrypoints).
  - `dashboard_html.py` — Self-contained Project State Dashboard UI.

- **`src/hook_runner.py` & `src/cli.py`** — UTF-8 BOM-safe hook dispatcher and CLI utility (`init`, `sync`, `status`, `projects`, `handoff`, `progress`, `export-handoff`, `checkpoint`, `task`, `dashboard`).

---

## External `PLUGIN_DATA` Storage & Backup / Restore

All continuity artifacts are persisted externally under:

- **Windows:** `%USERPROFILE%\.gemini\antigravity\plugin_data\agent-continuity\`
- **macOS / Linux:** `~/.gemini/antigravity/plugin_data/agent-continuity/`

### Directory Layout

- `registry.json` — Registered workspace paths, project IDs, and explicit `selected_project_id`.
- `projects/<project-id>/`
  - `STATE.json` — Overview, objectives, tasks, decisions, issues, next steps, sessions, and latest checkpoint metadata.
  - `STRUCTURE.json` — Incremental file index (`mtime_ns`, size, SHA-256, lines, symbols) and directory/component map.
  - `ACTIVITY.jsonl` — Append-only secret-scrubbed event stream with conversation attribution.
  - `HANDOFF.md` & `PROGRESS.md` — Rendered Markdown snapshots (dashboard/MCP/CLI handoff getters always render fresh from `STATE.json` + `STRUCTURE.json` + `IN_FLIGHT.json`).
  - `IN_FLIGHT.json` — Transient active-turn / in-flight tracker (automatically cleaned on normal `Stop` or reconciled on `SessionStart`).
  - `CHECKPOINTS/cp_*.json` — Discrete state snapshots (retains the latest 25).
  - `.store.lock` — Persistent zero-byte OS-lock anchor file.

### Backup & Restore

- Upgrading or reinstalling via `install.ps1` / `install.sh` **never deletes or overwrites** `PLUGIN_DATA`.
- Back up tracking history by copying the `agent-continuity` `PLUGIN_DATA` directory; restore with Antigravity closed. If project folder paths changed on another machine, update `root_path` in `registry.json` or re-register folders in the Dashboard.

---

## Prerequisites, Installation & Updates

### Prerequisites

- **Python 3.10+** available on `PATH` (`python`, `python3`, or Windows `py -3`).
- **Optional:** Node.js on `PATH` (for JavaScript syntax and Copy Handoff runtime tests).

### Windows (Verified)

Run from the repository root in PowerShell to install or update cleanly while preserving all tracked project data:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\install.ps1
```

This copies `plugin.json`, `hooks.json`, `mcp_config.json`, `README.md`, `assets/`, `rules/`, `skills/`, and `src/` to `%USERPROFILE%\.gemini\config\plugins\agent-continuity`, pins your Python executable path, validates JSON configs, runs a stdio MCP smoke check, and preserves `PLUGIN_DATA`.

### macOS / Linux (`scripts/install.sh` — Parity Implemented; Untested Live)

```bash
chmod +x scripts/install.sh
./scripts/install.sh
```

> **Platform Verification Note:** `scripts/install.ps1` and Windows locking (`msvcrt.locking`) have been tested on Windows 11. `scripts/install.sh` implements equivalent Python 3.10+ detection, interpreter pinning, JSON validation, and MCP smoke checks, and `store.py` uses `fcntl.flock` on POSIX, **but neither `install.sh` nor live `fcntl.flock` runtime behavior has been tested on Linux or macOS.**

Both installers support `CONTINUITY_INSTALL_DIR` and `CONTINUITY_DATA_DIR` environment overrides for isolated testing.

### CLI & Test Commands

```powershell
# Run the complete isolated test suite
python -m unittest discover -s tests -v

# Check tracked project status JSON
python src/cli.py --workspace "path/to/project" status

# Print freshly rendered handoff document
python src/cli.py --workspace "path/to/project" handoff

# Start standalone local dashboard in browser
python src/cli.py --workspace "path/to/project" dashboard --open
```

---

## Troubleshooting

### Plugin or Dashboard Not Appearing in Antigravity

Sometimes **AgentBridge** appears automatically on startup, and sometimes the plugin or its dashboard does not appear due to an Antigravity host UI/startup initialization issue (an Antigravity MCP App initialization race can prevent sidebar entrypoints from registering on initial load).

If AgentBridge or its dashboard does not appear, try these observed workarounds in order *(note: this is an observed workaround, not a guaranteed fix, and does not indicate the underlying Antigravity host issue has been resolved)*:

1. Open the Antigravity **Plugins** section.
2. Find **AgentBridge** (or **Agent Continuity** on pre-rename installs).
3. **Disable** the plugin.
4. **Enable** it again.
5. Check whether the plugin/dashboard appears.

If it still does not appear:

1. Open **Antigravity Settings**.
2. Navigate to **Conversations**.
3. **Disable** the Conversations setting/toggle.
4. **Enable** it again.
5. Check whether **AgentBridge** appears.

Tracked project data under `PLUGIN_DATA` is preserved throughout these steps.

### Other Troubleshooting Items

- **Dashboard shows "Select a Project Workspace to Track":** Antigravity's global MCP App pane may not supply an active `workspace_path`. Select your workspace from the project list or register its folder path manually.
- **External MCP / Plugin errors (e.g., missing `instructions.md`):** Plugin/MCP read errors outside your workspace are classified under `External / Plugin Integration Issues` (`EXT INFRA`) rather than codebase blockers.

---

## Known Limitations

- **Background commands after abrupt exit:** Commands started by an agent may keep running after Antigravity exits; when no subsequent hook observation occurs, command completion status remains reported as `unverified` (`[UNKNOWN]`). Exit codes for `PostToolUse` command completions without error are also unverified (`[UNKNOWN]`).

- **Platform verification scope:** Windows 11 installation and locking behavior are verified; Linux and macOS runtime execution remain unverified.

- **Dashboard theme support:** There is no user-selectable dark-theme toggle in the dashboard UI. Appearance adapts from host CSS variables / OS `prefers-color-scheme`; standalone browser visual verification was inspected under light mode, while live dark-mode visual rendering in screenshots remains uninspected.

- **IDE buffer & private reasoning visibility:** Unsaved in-memory IDE editor buffers and internal model reasoning are not observable until files are written to disk or explicitly logged.

---

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and isolated test guidelines, and [CHANGELOG.md](CHANGELOG.md) for release notes.

---

## License

AgentBridge is proprietary software. No license or right is granted to use, copy, modify, distribute, sublicense, or redistribute this software or its source code without prior written permission from the copyright holder.

---

## Copyright

Copyright (c) 2026 Ahmad Ali. All rights reserved.

AgentBridge and its source code are the original work of Ahmad Ali. No license is granted to copy, modify, distribute, sublicense, or use this software without prior written permission from the copyright holder.
