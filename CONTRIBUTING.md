# Contributing to AgentBridge

Thank you for helping improve **AgentBridge**. Please follow these practical guidelines to keep tracked user repositories clean and existing continuity data safe.

---

## Development Setup

1. **Python 3.10+** on `PATH`.
2. *(Optional)* **Node.js** on `PATH` so runtime JavaScript tests for `dashboard_html.py` (clipboard fallback and task category badges) execute instead of skipping JS checks.
3. No external paid services or third-party pip packages are required; the plugin uses the Python standard library.

---

## Running Tests Safely

Always run the test suite from the repository root:

```powershell
python -m unittest discover -s tests -v
```

### Mandatory Test Isolation Rules
- **Never** touch `%USERPROFILE%\.gemini\antigravity\plugin_data\agent-continuity` (`~/.gemini/antigravity/plugin_data/agent-continuity`) or `~/.gemini/config/plugins/agent-continuity` from unit tests.
- Every test must create isolated `tempfile.TemporaryDirectory()` folders for both workspace fixtures and `data_root`.
- When testing installers (`scripts/install.ps1` / `scripts/install.sh`), always override `CONTINUITY_INSTALL_DIR` and `CONTINUITY_DATA_DIR` to temporary directories.
- Clean up subprocess pipes (`stdout`, `stderr`) in `finally:` blocks so Windows hosts do not leak open file handles during `TemporaryDirectory` cleanup.

---

## Architecture & Change Guidelines

1. **Zero Pollution of User Workspaces:** Never write continuity files (such as `.continuity/`) inside tracked project directories unless the user explicitly runs `export-handoff`.
2. **Preserve Historical Data Compatibility:** Existing `STATE.json`, `STRUCTURE.json`, and `ACTIVITY.jsonl` files from earlier versions must continue loading cleanly without destructive migrations.
3. **Respect Provenance Rules:** Keep `[VERIFIED]`, `[INFERRED]`, and `[UNKNOWN]` strictly accurate. Never fabricate task progress, overall project completion, test pass status, or conversation attribution.
4. **Security & Redaction:** Route user/tool/command/git inputs through `continuity_core.security` (`redact_secrets`, `is_secret_file`) before persisting or rendering.
5. **Maintain Lock Safety:** Multi-step state mutations must run inside `ContinuityStore.transaction()` (`store.py`). Never reintroduce age-based lockfile deletion or steal OS locks.
6. **Hooks Safety:** Keep `"PreToolUse"` omitted from `hooks.json` so tool execution permissions in Google Antigravity are never blocked or bypassed.

---

## Pre-PR Verification Checklist

- [ ] Code changes maintain backward compatibility with existing `STATE.json` data.
- [ ] New behavior includes regression tests using `TemporaryDirectory()`.
- [ ] `python -m unittest discover -s tests -v` passes with zero failures/errors.
- [ ] `CHANGELOG.md` and `README.md` are updated if user-facing behavior changed.
- [ ] If touching `scripts/install.sh` or POSIX code (`fcntl.flock`), note clearly whether live Linux/macOS runtime verification has been performed.
