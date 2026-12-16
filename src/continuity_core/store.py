"""External multi-project persistent store, crash recovery, and checkpoint manager."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from typing import Any, Iterator

from .git_probe import probe_git
from .metadata import (
    discover_commands_and_entry_points,
    discover_dependencies,
    discover_key_files,
    discover_project_overview,
)
from .models import (
    ACTIVITY_FILE_NAME,
    CHECKPOINTS_DIR_NAME,
    HANDOFF_FILE_NAME,
    IN_FLIGHT_FILE_NAME,
    MAX_ACTIVITY_IN_STATE,
    MAX_RECENT_FILES,
    PROGRESS_FILE_NAME,
    PROVENANCE_INFERRED,
    PROVENANCE_UNKNOWN,
    PROVENANCE_VERIFIED,
    REGISTRY_FILE_NAME,
    STATE_FILE_NAME,
    STRUCTURE_FILE_NAME,
    TASK_CATEGORIES,
    assess_development_stage,
    compute_project_id,
    default_state,
    default_structure,
    get_data_root,
    is_dependency_or_config,
    is_external_integration_issue,
    is_external_limit_issue,
    is_non_project_blocker_issue,
    new_id,
    normalize_rel_path,
    normalize_task_category,
    resolve_attribution,
    utc_now_iso,
)
from .renderer import compute_overall_progress, render_handoff_markdown, render_progress_markdown
from .security import is_secret_file, redact_secrets
from .tracker import detect_tech_stack, sync_structure


_LOCK = threading.RLock()
_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: dict[str, threading.RLock] = {}
_THREAD_LOCKS = threading.local()


def _get_path_lock(lock_path: Path) -> threading.RLock:
    """Return a re-entrant per-lock-path lock so unrelated projects never contend in-process."""
    key = str(lock_path.resolve())
    with _LOCKS_GUARD:
        lk = _PATH_LOCKS.get(key)
        if lk is None:
            lk = threading.RLock()
            _PATH_LOCKS[key] = lk
        return lk


def _try_lock_fd(fd: int) -> None:
    """Acquire an exclusive non-blocking OS-level lock on an open file descriptor."""
    if os.name == "nt":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_fd(fd: int) -> None:
    """Release an exclusive OS-level lock held by the current process."""
    if os.name == "nt":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)


@contextmanager
def _interprocess_lock(lock_path: Path, timeout_seconds: float = 5.0) -> Iterator[None]:
    """Re-entrant thread + OS kernel interprocess lock (never steals locks by age)."""
    path_lock = _get_path_lock(lock_path)
    deadline = time.monotonic() + max(0.0, float(timeout_seconds))
    remaining = max(0.0, deadline - time.monotonic())
    if not path_lock.acquire(timeout=remaining):
        raise TimeoutError(f"Timed out waiting for store lock: {lock_path}")

    try:
        held: dict[str, int] = getattr(_THREAD_LOCKS, "held", None)
        if held is None:
            held = {}
            _THREAD_LOCKS.held = held
        key = str(lock_path.resolve())
        if held.get(key, 0) > 0:
            held[key] += 1
            try:
                yield
            finally:
                held[key] -= 1
            return

        lock_path.parent.mkdir(parents=True, exist_ok=True)
        # Keep the persistent lock anchor file in place; never unlink a file another process may open/lock.
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR)
        acquired = False
        try:
            while True:
                try:
                    _try_lock_fd(fd)
                    acquired = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(0.02)

            if not acquired:
                raise TimeoutError(f"Timed out waiting for store lock: {lock_path}")

            held[key] = 1
            try:
                yield
            finally:
                held[key] = 0
                try:
                    _unlock_fd(fd)
                except OSError:
                    pass
        finally:
            os.close(fd)
    finally:
        path_lock.release()


def _atomic_write_text(path: Path, content: str) -> None:
    """Atomically write UTF-8 text to disk using temp file + os.replace with Windows retry."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        last_err: OSError | None = None
        for attempt in range(10):
            try:
                os.replace(tmp_path, path)
                last_err = None
                break
            except PermissionError as exc:
                last_err = exc
                time.sleep(0.02 * (attempt + 1))
        if last_err is not None:
            raise last_err
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _atomic_write_json(path: Path, data: Any) -> None:
    """Atomically serialize JSON with clean formatting."""
    _atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _load_json_or_default(path: Path, factory: Any) -> Any:
    """Load JSON file with brief retry on transient sharing locks before returning default."""
    if not path.exists():
        return factory()
    for attempt in range(5):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except PermissionError:
            time.sleep(0.02 * (attempt + 1))
        except (OSError, json.JSONDecodeError):
            if attempt < 2:
                time.sleep(0.015)
                continue
            return factory()
    return factory()


class ProjectRegistry:
    """Maintains an index of tracked projects and explicit user selection in registry.json."""

    def __init__(self, data_root: str | Path | None = None) -> None:
        self.data_root = get_data_root(data_root)
        self.registry_path = self.data_root / REGISTRY_FILE_NAME
        self._lock_path = self.data_root / ".registry.lock"

    def load(self) -> dict[str, Any]:
        return _load_json_or_default(
            self.registry_path,
            lambda: {"schema_version": "2.1.0", "selected_project_id": "", "projects": {}},
        )

    def register_project(
        self,
        project_id: str,
        project_name: str,
        root_path: Path,
        storage_dir: Path,
        *,
        set_selected: bool = False,
    ) -> None:
        """Register or update project metadata without altering selected_project_id unless requested."""
        with _LOCK, _interprocess_lock(self._lock_path):
            reg = self.load()
            reg.setdefault("schema_version", "2.1.0")
            # Drop legacy implicit active_project_id key on write so stale auto-selection does not persist
            reg.pop("active_project_id", None)
            projects = reg.setdefault("projects", {})
            existing = projects.get(project_id, {})
            projects[project_id] = {
                "id": project_id,
                "name": project_name,
                "root_path": str(root_path.resolve()),
                "storage_path": str(storage_dir.resolve()),
                "created_at": existing.get("created_at") or utc_now_iso(),
                "last_active_at": utc_now_iso(),
            }
            if set_selected:
                reg["selected_project_id"] = project_id
            _atomic_write_json(self.registry_path, reg)

    def select_project(self, project_id_or_path: str) -> dict[str, Any] | None:
        """Intentionally select an existing registered project by ID or root_path."""
        with _LOCK, _interprocess_lock(self._lock_path):
            reg = self.load()
            projects = reg.get("projects", {})
            target_entry = projects.get(project_id_or_path)
            if target_entry is None:
                try:
                    norm = str(Path(project_id_or_path).resolve())
                except OSError:
                    norm = project_id_or_path
                for entry in projects.values():
                    if entry.get("root_path", "").lower() == norm.lower() if os.name == "nt" else entry.get("root_path") == norm:
                        target_entry = entry
                        break
            if target_entry is None:
                return None
            reg["selected_project_id"] = target_entry["id"]
            reg.pop("active_project_id", None)
            _atomic_write_json(self.registry_path, reg)
            return target_entry

    def clear_selection(self) -> None:
        """Clear explicit project selection."""
        with _LOCK, _interprocess_lock(self._lock_path):
            reg = self.load()
            reg["selected_project_id"] = ""
            reg.pop("active_project_id", None)
            _atomic_write_json(self.registry_path, reg)

    def get_selected_project_id(self) -> str:
        reg = self.load()
        return str(reg.get("selected_project_id") or "")

    def get_selected_project_root(self) -> Path | None:
        """Return the explicitly selected project root, or None if none was selected."""
        reg = self.load()
        selected_id = reg.get("selected_project_id")
        if not selected_id:
            return None
        entry = reg.get("projects", {}).get(selected_id)
        if entry:
            p = Path(entry["root_path"])
            if p.exists():
                return p.resolve()
        return None

    def list_projects(self) -> list[dict[str, Any]]:
        reg = self.load()
        selected_id = str(reg.get("selected_project_id") or "")
        items = []
        for entry in reg.get("projects", {}).values():
            items.append({**entry, "selected": entry.get("id") == selected_id})
        items.sort(key=lambda x: x.get("last_active_at", ""), reverse=True)
        return items

    def get_recent_project_roots(
        self, *, max_age_seconds: float = 1800.0, limit: int = 4
    ) -> list[Path]:
        """Return existing roots for the selected project plus recently active projects."""
        roots: list[Path] = []
        seen: set[str] = set()

        selected = self.get_selected_project_root()
        if selected is not None:
            key = str(selected).lower() if os.name == "nt" else str(selected)
            seen.add(key)
            roots.append(selected)

        now_ts = time.time()
        for entry in self.list_projects():
            if len(roots) >= limit:
                break
            raw_root = entry.get("root_path")
            if not raw_root:
                continue
            last_active = str(entry.get("last_active_at") or "")
            if last_active:
                try:
                    from datetime import datetime

                    dt = datetime.fromisoformat(last_active.replace("Z", "+00:00"))
                    if (now_ts - dt.timestamp()) > max_age_seconds:
                        continue
                except ValueError:
                    pass
            p = Path(raw_root)
            if not p.exists() or not p.is_dir():
                continue
            resolved = p.resolve()
            key = str(resolved).lower() if os.name == "nt" else str(resolved)
            if key not in seen:
                seen.add(key)
                roots.append(resolved)
        return roots


class ContinuityStore:
    """Manages external persistent project memory for a workspace without touching repo files."""

    def __init__(self, project_root: str | Path, *, data_root: str | Path | None = None) -> None:
        self.project_root = Path(project_root).resolve()
        self.data_root = get_data_root(data_root)
        self.project_id = compute_project_id(self.project_root)
        self.storage_dir = self.data_root / "projects" / self.project_id

        self.state_path = self.storage_dir / STATE_FILE_NAME
        self.structure_path = self.storage_dir / STRUCTURE_FILE_NAME
        self.activity_path = self.storage_dir / ACTIVITY_FILE_NAME
        self.in_flight_path = self.storage_dir / IN_FLIGHT_FILE_NAME
        self.progress_path = self.storage_dir / PROGRESS_FILE_NAME
        self.handoff_path = self.storage_dir / HANDOFF_FILE_NAME
        self.checkpoints_dir = self.storage_dir / CHECKPOINTS_DIR_NAME
        self.registry = ProjectRegistry(self.data_root)

    def is_initialized(self) -> bool:
        return self.state_path.exists()

    @contextmanager
    def transaction(self, timeout_seconds: float = 10.0) -> Iterator[None]:
        """Serialize multi-step read-modify-write transactions for this project across threads & processes."""
        with _interprocess_lock(self.storage_dir / ".store.lock", timeout_seconds=timeout_seconds):
            yield

    def load_state(self) -> dict[str, Any]:
        return _load_json_or_default(
            self.state_path, lambda: default_state(self.project_root, self.project_id, self.storage_dir)
        )

    def load_structure(self) -> dict[str, Any]:
        return _load_json_or_default(
            self.structure_path, lambda: default_structure(self.project_root)
        )

    def load_in_flight(self) -> dict[str, Any] | None:
        if not self.in_flight_path.exists():
            return None
        data = _load_json_or_default(self.in_flight_path, lambda: None)
        if not isinstance(data, dict):
            return None
        has_turns = isinstance(data.get("turns"), dict) and bool(data["turns"])
        if data.get("tool_name") or has_turns:
            return data
        return None

    def has_active_tool_in_flight(self) -> bool:
        """Return True only when an explicit mid-tool snapshot is active in IN_FLIGHT.json."""
        data = self.load_in_flight()
        return bool(isinstance(data, dict) and data.get("tool_name"))

    def _write_or_unlink_in_flight(self, data: dict[str, Any]) -> None:
        turns = data.get("turns") if isinstance(data.get("turns"), dict) else {}
        has_tool = bool(data.get("tool_name"))
        if not has_tool and not turns:
            self.in_flight_path.unlink(missing_ok=True)
            return
        payload: dict[str, Any] = {}
        if has_tool:
            for k in (
                "tool_call_id",
                "tool_name",
                "target_file",
                "command",
                "started_at",
                "pre_mtime_ns",
                "pre_size",
                "conversation_id",
                "attribution_provenance",
            ):
                if k in data:
                    payload[k] = data[k]
        if turns:
            payload["turns"] = turns
        _atomic_write_json(self.in_flight_path, payload)

    def _snapshot_target(self, target_file: str) -> tuple[str, int, int]:
        rel_file = normalize_rel_path(target_file, self.project_root) if target_file else ""
        pre_mtime_ns = 0
        pre_size = -1
        if rel_file:
            abs_p = self.project_root / rel_file
            if abs_p.exists() and abs_p.is_file():
                st = abs_p.stat()
                pre_mtime_ns = st.st_mtime_ns
                pre_size = st.st_size
        return rel_file, pre_mtime_ns, pre_size

    def set_in_flight(
        self,
        *,
        tool_call_id: str,
        tool_name: str,
        target_file: str = "",
        command: str = "",
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        """Record an in-flight tool operation before execution for mid-tool crash recovery."""
        attr_conv_id, attr_prov = resolve_attribution(conversation_id)
        with self.transaction():
            rel_file, pre_mtime_ns, pre_size = self._snapshot_target(target_file)
            existing = self.load_in_flight() or {}
            record = {
                "tool_call_id": tool_call_id,
                "tool_name": tool_name,
                "target_file": rel_file,
                "command": redact_secrets(command[:240]) if command else "",
                "started_at": utc_now_iso(),
                "pre_mtime_ns": pre_mtime_ns,
                "pre_size": pre_size,
                "conversation_id": attr_conv_id,
                "attribution_provenance": attr_prov,
            }
            if isinstance(existing.get("turns"), dict) and existing["turns"]:
                record["turns"] = existing["turns"]
            self._write_or_unlink_in_flight(record)
            return record

    def begin_in_flight_turn(
        self,
        rec_key: str,
        *,
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        """Record or refresh an active agent invocation turn in IN_FLIGHT.json."""
        attr_conv_id, attr_prov = resolve_attribution(conversation_id)
        now = utc_now_iso()
        with self.transaction():
            existing = self.load_in_flight() or {}
            turns = dict(existing.get("turns") or {}) if isinstance(existing.get("turns"), dict) else {}
            prev = turns.get(rec_key) or {}
            turn_rec = {
                "tool_call_id": prev.get("tool_call_id") or f"turn:{rec_key}",
                "tool_name": "agent_turn",
                "target_file": prev.get("target_file", ""),
                "command": prev.get("command", ""),
                "started_at": prev.get("started_at") or now,
                "updated_at": now,
                "pre_mtime_ns": prev.get("pre_mtime_ns", 0),
                "pre_size": prev.get("pre_size", -1),
                "conversation_id": attr_conv_id,
                "attribution_provenance": attr_prov,
                "last_tool": prev.get("last_tool", ""),
            }
            turns[rec_key] = turn_rec
            existing["turns"] = turns
            self._write_or_unlink_in_flight(existing)
            return turn_rec

    def update_in_flight_turn_tool(
        self,
        rec_key: str,
        *,
        tool_name: str,
        target_file: str = "",
        command: str = "",
        conversation_id: str | None = None,
    ) -> None:
        """Update the active turn's last observed tool and target snapshot in IN_FLIGHT.json."""
        attr_conv_id, attr_prov = resolve_attribution(conversation_id)
        now = utc_now_iso()
        with self.transaction():
            existing = self.load_in_flight() or {}
            turns = dict(existing.get("turns") or {}) if isinstance(existing.get("turns"), dict) else {}
            prev = turns.get(rec_key) or {}
            rel_file, pre_mtime_ns, pre_size = self._snapshot_target(target_file)
            turns[rec_key] = {
                "tool_call_id": prev.get("tool_call_id") or f"turn:{rec_key}",
                "tool_name": prev.get("tool_name") or "agent_turn",
                "last_tool": tool_name,
                "target_file": rel_file or prev.get("target_file", ""),
                "command": redact_secrets(command[:240]) if command else prev.get("command", ""),
                "started_at": prev.get("started_at") or now,
                "updated_at": now,
                "pre_mtime_ns": pre_mtime_ns if rel_file else prev.get("pre_mtime_ns", 0),
                "pre_size": pre_size if rel_file else prev.get("pre_size", -1),
                "conversation_id": attr_conv_id,
                "attribution_provenance": attr_prov,
            }
            existing["turns"] = turns
            self._write_or_unlink_in_flight(existing)

    def complete_in_flight_turn(self, rec_key: str) -> None:
        """Cleanly remove a finished invocation turn from IN_FLIGHT.json on Stop."""
        with self.transaction():
            existing = self.load_in_flight()
            if not existing:
                return
            turns = dict(existing.get("turns") or {}) if isinstance(existing.get("turns"), dict) else {}
            if rec_key in turns:
                turns.pop(rec_key, None)
                existing["turns"] = turns
                self._write_or_unlink_in_flight(existing)

    def clear_in_flight(self, tool_call_id: str | None = None) -> None:
        """Clear matching tool-level in-flight operation after tool finishes cleanly."""
        with self.transaction():
            if not self.in_flight_path.exists():
                return
            cur = self.load_in_flight()
            if not cur:
                self.in_flight_path.unlink(missing_ok=True)
                return
            if tool_call_id:
                if cur.get("tool_call_id") and cur["tool_call_id"] != tool_call_id:
                    return
                if not cur.get("tool_name"):
                    return
            for k in (
                "tool_call_id",
                "tool_name",
                "target_file",
                "command",
                "started_at",
                "pre_mtime_ns",
                "pre_size",
                "conversation_id",
                "attribution_provenance",
            ):
                cur.pop(k, None)
            self._write_or_unlink_in_flight(cur)

    def reconcile_interrupted_operation(
        self,
        reason: str = "unexpected_interruption",
        *,
        rec_key: str | None = None,
        include_turns: bool = True,
        stale_after_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        """Detect unclosed in-flight operations/turns and verify disk state without clobbering newer state."""
        with self.transaction():
            in_flight = self.load_in_flight()
            if not in_flight:
                return None

            turns = dict(in_flight.get("turns") or {}) if isinstance(in_flight.get("turns"), dict) else {}
            targets_to_reconcile: list[dict[str, Any]] = []

            if in_flight.get("tool_name"):
                targets_to_reconcile.append(dict(in_flight))
                for k in (
                    "tool_call_id",
                    "tool_name",
                    "target_file",
                    "command",
                    "started_at",
                    "pre_mtime_ns",
                    "pre_size",
                    "conversation_id",
                    "attribution_provenance",
                ):
                    in_flight.pop(k, None)

            if include_turns and turns:
                if rec_key is not None:
                    if rec_key in turns:
                        targets_to_reconcile.append(turns.pop(rec_key))
                    if stale_after_seconds is not None:
                        now_dt = datetime.now(timezone.utc)
                        for other_key in list(turns.keys()):
                            turn_obj = turns.get(other_key)
                            if not isinstance(turn_obj, dict):
                                continue
                            raw_ts = str(turn_obj.get("updated_at") or turn_obj.get("started_at") or "").strip()
                            if not raw_ts:
                                continue
                            try:
                                parsed_ts = datetime.fromisoformat(
                                    raw_ts[:-1] + "+00:00" if raw_ts.endswith("Z") else raw_ts
                                )
                                if parsed_ts.tzinfo is None:
                                    parsed_ts = parsed_ts.replace(tzinfo=timezone.utc)
                                if (now_dt - parsed_ts).total_seconds() >= stale_after_seconds:
                                    targets_to_reconcile.append(turns.pop(other_key))
                            except ValueError:
                                continue
                else:
                    for k in list(turns.keys()):
                        targets_to_reconcile.append(turns.pop(k))
            in_flight["turns"] = turns

            if not targets_to_reconcile:
                return None

            state = self.load_state()
            structure = self.load_structure()
            last_rec: dict[str, Any] | None = None

            for item in targets_to_reconcile:
                raw_conv = item.get("conversation_id")
                op_conv = None if raw_conv in (None, "", "unknown", "_default") else str(raw_conv)
                attr_conv_id, attr_prov = resolve_attribution(op_conv)
                rel_file = item.get("target_file", "")
                disk_status = "no target file"
                if rel_file:
                    abs_p = self.project_root / rel_file
                    if not abs_p.exists():
                        disk_status = "file does not exist on disk (creation may have been aborted before save)"
                    else:
                        st = abs_p.stat()
                        if st.st_mtime_ns != item.get("pre_mtime_ns") or st.st_size != item.get("pre_size"):
                            disk_status = "saved file changes detected on disk; unsaved editor buffers (if any) are unknown"
                            rec_sync = sync_structure(self.project_root, structure, target_paths=[rel_file])
                            self._record_file_changes(
                                state,
                                rec_sync["changes"],
                                source="crash_recovery",
                                conversation_id=op_conv,
                            )
                        else:
                            disk_status = "on-disk file unchanged since operation snapshot; edits may have been unsaved/aborted"

                op_label = item.get("last_tool") or item.get("tool_name", "unknown")
                is_cmd_or_turn = (
                    op_label in ("run_command", "execute_command", "bash", "agent_turn")
                    or bool(item.get("command"))
                )
                item_status = str(item.get("status") or "").strip().lower()
                if is_cmd_or_turn:
                    if item_status == "command_still_running":
                        rec_status = "command_still_running"
                        cmd_status = "running_after_session_exit"
                        cmd_prov = PROVENANCE_VERIFIED
                        disk_status = (
                            "agent session ended while child background command remained active; "
                            "completion status unknown"
                        )
                        act_type = "background_command_active"
                        act_summary = (
                            f"Agent session ended while `{op_label}` command remained active in background"
                            + (f" (`{item.get('command')}`)" if item.get("command") else "")
                        )
                    else:
                        rec_status = "session_ended_command_unverified"
                        cmd_status = "unverified"
                        cmd_prov = PROVENANCE_UNKNOWN
                        disk_status = (
                            "agent session closed before Stop; command outcome is UNVERIFIED "
                            "(background command may still be running or have completed independently)"
                        )
                        act_type = "session_interrupted"
                        act_summary = (
                            f"Agent session interrupted during `{op_label}`; command outcome UNVERIFIED"
                        )
                    note = f"{reason}: {disk_status}"
                else:
                    rec_status = "interrupted_file_op"
                    cmd_status = None
                    cmd_prov = None
                    note = f"{reason}: {disk_status}"
                    act_type = "interrupted_operation"
                    act_summary = (
                        f"Detected interrupted `{op_label}`"
                        + (f" on `{rel_file}`" if rel_file else "")
                        + f" ({disk_status})"
                    )

                rec = {
                    "id": new_id("int"),
                    "tool_call_id": item.get("tool_call_id", ""),
                    "tool_name": op_label,
                    "target_file": rel_file,
                    "command": item.get("command", ""),
                    "started_at": item.get("started_at", ""),
                    "detected_at": utc_now_iso(),
                    "completed_at": "",
                    "status": rec_status,
                    "command_status": cmd_status,
                    "command_provenance": cmd_prov,
                    "error": "",
                    "recovery_note": note,
                    "conversation_id": attr_conv_id,
                    "attribution_provenance": attr_prov,
                    "provenance": PROVENANCE_VERIFIED,
                }
                interrupted = state.setdefault("interrupted_operations", [])
                interrupted.append(rec)
                del interrupted[:-20]

                self.append_activity(
                    state,
                    act_type,
                    act_summary,
                    file_path=rel_file,
                    action="interrupted",
                    conversation_id=op_conv,
                )
                last_rec = rec

            self._infer_stage_if_unpinned(state, structure)
            self._write_or_unlink_in_flight(in_flight)
            self.save_all(state, structure)
            return last_rec

    def reconcile_post_session_command(
        self,
        *,
        command: str = "",
        conversation_id: str | None = None,
        failed: bool = False,
        error_message: str = "",
        still_running: bool = False,
    ) -> dict[str, Any] | None:
        """Update an unverified post-session command/turn record when an actual command event arrives."""
        clean_cmd = redact_secrets(command[:240]) if command else ""
        attr_conv_id, attr_prov = resolve_attribution(conversation_id)
        now = utc_now_iso()
        with self.transaction():
            state = self.load_state()
            structure = self.load_structure()
            interrupted = state.get("interrupted_operations", [])
            matched: dict[str, Any] | None = None
            for op in reversed(interrupted):
                if op.get("status") not in ("session_ended_command_unverified", "command_still_running"):
                    continue
                op_conv = op.get("conversation_id")
                op_cmd = str(op.get("command") or "")
                conv_match = (
                    (attr_prov == PROVENANCE_VERIFIED and op_conv == attr_conv_id)
                    or (attr_prov == PROVENANCE_UNKNOWN)
                    or (op_conv in (None, "", PROVENANCE_UNKNOWN))
                )
                cmd_match = (
                    (bool(clean_cmd) and bool(op_cmd) and op_cmd == clean_cmd)
                    or not op_cmd
                    or not clean_cmd
                )
                exact_cmd_across_conv = bool(clean_cmd and op_cmd and op_cmd == clean_cmd)
                if (conv_match and cmd_match) or exact_cmd_across_conv:
                    matched = op
                    break

            if matched is None:
                return None

            if clean_cmd and not matched.get("command"):
                matched["command"] = clean_cmd
            if still_running and not failed:
                matched["status"] = "command_still_running"
                matched["command_status"] = "running_after_session_exit"
                matched["command_provenance"] = PROVENANCE_VERIFIED
                matched["recovery_note"] = (
                    "Agent session ended while background command was observed still running; completion pending"
                )
            elif failed:
                clean_err = redact_secrets(error_message[:300]) if error_message else "hook reported error"
                matched["status"] = "command_failed"
                matched["command_status"] = "failed"
                matched["command_provenance"] = PROVENANCE_VERIFIED
                matched["error"] = clean_err
                matched["completed_at"] = now
                matched["recovery_note"] = f"Command failed/terminated after session exit: {clean_err}"
            else:
                matched["status"] = "command_completed_after_session_end"
                matched["command_status"] = "completed_without_hook_error"
                matched["command_provenance"] = PROVENANCE_VERIFIED
                matched["exit_verified"] = False
                matched["completed_at"] = now
                matched["recovery_note"] = (
                    "Background command completed (no hook error reported) after agent session ended; exit code unverified"
                )
            self.save_all(state, structure)
            return matched

    def append_activity(
        self,
        state: dict[str, Any],
        event_type: str,
        summary: str,
        *,
        file_path: str = "",
        action: str = "",
        provenance: str = PROVENANCE_VERIFIED,
        conversation_id: str | None = None,
        agent_model: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Append a secret-scrubbed activity entry to ACTIVITY.jsonl and STATE.json."""
        session = state.get("agent_session", {})
        cur_task = state.get("tasks", {}).get("current")
        clean_summary = redact_secrets(summary)
        attr_conv_id, attr_prov = resolve_attribution(conversation_id)
        cur_task_conv = (cur_task or {}).get("conversation_id") if cur_task else None
        task_compatible = (
            cur_task is not None
            and (
                not cur_task_conv
                or cur_task_conv == PROVENANCE_UNKNOWN
                or (attr_prov == PROVENANCE_VERIFIED and attr_conv_id == cur_task_conv)
            )
        )
        if agent_model:
            resolved_model = agent_model
        elif attr_prov == PROVENANCE_VERIFIED:
            resolved_model = (
                state.get("sessions_by_id", {}).get(attr_conv_id, {}).get("model")
                or (session.get("current_model") if session.get("conversation_id") == attr_conv_id else None)
                or "unknown"
            )
        else:
            resolved_model = "unknown"

        entry = {
            "id": new_id("act"),
            "timestamp": utc_now_iso(),
            "event_type": event_type,
            "summary": clean_summary,
            "file_path": file_path,
            "action": action,
            "provenance": provenance,
            "task_id": cur_task.get("id") if task_compatible else None,
            "agent_model": resolved_model,
            "conversation_id": attr_conv_id,
            "attribution_provenance": attr_prov,
            "details": details or {},
        }

        self.storage_dir.mkdir(parents=True, exist_ok=True)
        with self.activity_path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

        recent = state.setdefault("recent_activities", [])
        recent.insert(0, entry)
        del recent[MAX_ACTIVITY_IN_STATE:]

        session["last_sync_at"] = entry["timestamp"]
        session["last_activity_summary"] = clean_summary
        session["last_activity_provenance"] = provenance
        session["operations_completed"] = int(session.get("operations_completed", 0)) + 1
        if attr_prov == PROVENANCE_VERIFIED:
            rec = state.setdefault("sessions_by_id", {}).setdefault(attr_conv_id, {})
            rec["last_activity_summary"] = clean_summary
        return entry

    def save_all(
        self,
        state: dict[str, Any],
        structure: dict[str, Any],
        *,
        set_selected: bool = False,
        update_registry: bool = True,
    ) -> None:
        """Persist STATE.json, STRUCTURE.json, PROGRESS.md, HANDOFF.md atomically.

        Does NOT alter registry.json['selected_project_id'] unless set_selected=True.
        """
        with self.transaction():
            self.storage_dir.mkdir(parents=True, exist_ok=True)
            state.setdefault("agent_session", {})["last_sync_at"] = utc_now_iso()
            _atomic_write_json(self.state_path, state)
            _atomic_write_json(self.structure_path, structure)
            _atomic_write_text(self.progress_path, render_progress_markdown(state, structure))
            _atomic_write_text(self.handoff_path, render_handoff_markdown(state, structure))
            if update_registry:
                self.registry.register_project(
                    self.project_id,
                    state.get("project", {}).get("name", self.project_root.name),
                    self.project_root,
                    self.storage_dir,
                    set_selected=set_selected,
                )

    def _record_file_changes(
        self,
        state: dict[str, Any],
        changes: list[dict[str, Any]],
        source: str = "sync",
        *,
        conversation_id: str | None = None,
        agent_model: str | None = None,
    ) -> None:
        """Merge incremental file changes into recent_files, current task, and config logs."""
        if not changes:
            return
        attr_conv_id, attr_prov = resolve_attribution(conversation_id)
        cur_task = state.get("tasks", {}).get("current")
        cur_task_conv = (cur_task or {}).get("conversation_id") if cur_task else None
        task_compatible = (
            cur_task is not None
            and (
                not cur_task_conv
                or cur_task_conv == PROVENANCE_UNKNOWN
                or (attr_prov == PROVENANCE_VERIFIED and attr_conv_id == cur_task_conv)
            )
        )
        task_id = cur_task.get("id") if task_compatible else None
        recent_files = state.setdefault("recent_files", [])
        deps_log = state.setdefault("dependencies_and_config", [])
        lifecycle_by_conv = state.setdefault("session_file_lifecycle_by_conv", {})
        lifecycle = lifecycle_by_conv.setdefault(attr_conv_id, {})
        if attr_prov == PROVENANCE_VERIFIED:
            state["session_file_lifecycle"] = dict(lifecycle)

        for ch in changes:
            rel_path = ch["path"]
            action = ch["action"]
            lc = lifecycle.setdefault(
                rel_path,
                {"created_in_session": False, "modified_in_session": False, "deleted_in_session": False, "transient_in_session": False},
            )
            if action == "created":
                lc["created_in_session"] = True
                lc["deleted_in_session"] = False
                lc["transient_in_session"] = False
            elif action == "modified":
                lc["modified_in_session"] = True
            elif action == "deleted":
                lc["deleted_in_session"] = True
                prior_rf = next((rf for rf in recent_files if rf.get("path") == rel_path), None)
                if lc.get("created_in_session") or (prior_rf and prior_rf.get("action") == "created"):
                    lc["transient_in_session"] = True

            is_transient = bool(lc.get("transient_in_session"))
            recent_files[:] = [rf for rf in recent_files if rf.get("path") != rel_path]
            recent_files.insert(
                0,
                {
                    "path": rel_path,
                    "action": action,
                    "timestamp": ch["timestamp"],
                    "task_id": task_id,
                    "source": source,
                    "conversation_id": attr_conv_id,
                    "attribution_provenance": attr_prov,
                    "provenance": ch.get("provenance", PROVENANCE_VERIFIED),
                    "transient_in_session": is_transient,
                    "lines_added": ch.get("lines_added", 0),
                    "lines_removed": ch.get("lines_removed", 0),
                    "summary": ch.get("summary", ""),
                    "preview_hunks": ch.get("preview_hunks", []),
                    "sha256": ch.get("sha256", ""),
                },
            )
            del recent_files[MAX_RECENT_FILES:]

            if task_compatible and cur_task is not None and not is_transient:
                touched = cur_task.setdefault("files_touched", [])
                if rel_path not in touched:
                    touched.append(rel_path)
                cur_task["updated_at"] = ch["timestamp"]

            if is_dependency_or_config(rel_path) or is_secret_file(rel_path):
                deps_log.append(
                    {
                        "file": rel_path,
                        "change_type": action,
                        "summary": ch.get("summary", "Updated configuration"),
                        "timestamp": ch["timestamp"],
                        "provenance": PROVENANCE_VERIFIED,
                    }
                )
                del deps_log[:-30]

            self.append_activity(
                state,
                event_type="file_change",
                summary=f"{action.capitalize()} `{rel_path}` ({ch.get('summary', '')})",
                file_path=rel_path,
                action=action,
                provenance=PROVENANCE_VERIFIED,
                conversation_id=conversation_id,
                agent_model=agent_model,
                details={
                    "source": source,
                    "lines_added": ch.get("lines_added", 0),
                    "transient_in_session": is_transient,
                },
            )

        if attr_prov == PROVENANCE_VERIFIED:
            state["session_file_lifecycle"] = dict(lifecycle)

    def _infer_stage_if_unpinned(self, state: dict[str, Any], structure: dict[str, Any]) -> None:
        """Infer development stage from observed workspace activity when not explicitly pinned."""
        stage_val, stage_prov, _ = assess_development_stage(state, self.project_root)
        if isinstance(state.get("development_stage"), dict) and state["development_stage"].get("provenance") == PROVENANCE_VERIFIED:
            return
        state["development_stage"] = {
            "value": stage_val,
            "provenance": stage_prov,
            "source": "heuristic" if stage_prov == PROVENANCE_INFERRED else "insufficient_evidence",
        }

    def initialize_or_sync(
        self,
        *,
        target_paths: list[str] | None = None,
        source: str = "incremental_sync",
        project_name: str | None = None,
        overview: str | None = None,
        probe_git_repo: bool = True,
        set_selected: bool = False,
        skip_save_if_unchanged: bool = False,
        conversation_id: str | None = None,
        agent_model: str | None = None,
    ) -> dict[str, Any]:
        """Initialize external storage if needed and run an incremental sync."""
        with self.transaction():
            existed = self.is_initialized()
            state = self.load_state()
            structure = self.load_structure()
            meta_changed = False

            if project_name and project_name != state["project"].get("name"):
                state["project"]["name"] = project_name
                meta_changed = True
            if overview:
                clean_ov = redact_secrets(overview)
                if clean_ov != state["project"].get("overview") or state["project"].get("overview_source") != "explicit":
                    state["project"]["overview"] = clean_ov
                    state["project"]["overview_provenance"] = PROVENANCE_VERIFIED
                    state["project"]["overview_source"] = "explicit"
                    meta_changed = True

            cur_task = state.get("tasks", {}).get("current")
            attr_conv_id, attr_prov = resolve_attribution(conversation_id)
            cur_task_conv = (cur_task or {}).get("conversation_id") if cur_task else None
            task_compatible = (
                cur_task is not None
                and (
                    not cur_task_conv
                    or cur_task_conv == PROVENANCE_UNKNOWN
                    or (attr_prov == PROVENANCE_VERIFIED and attr_conv_id == cur_task_conv)
                )
            )
            task_id = cur_task.get("id") if task_compatible else None
            sync_res = sync_structure(
                self.project_root, structure, target_paths=target_paths, task_id=task_id
            )

            active_files = {
                p: info for p, info in structure.get("files", {}).items() if not info.get("deleted")
            }
            manual_refresh = source in {"manual_sync", "dashboard_sync", "mcp_sync", "cli_sync"}

            if not existed or sync_res["changes"] or manual_refresh or not state.get("tech_stack", {}).get("languages"):
                detected = detect_tech_stack(self.project_root, structure)
                existing_tech = state.setdefault("tech_stack", {})
                if detected != existing_tech:
                    for key in ("languages", "frameworks", "tools", "package_managers", "detected_configs"):
                        existing_tech[key] = list(detected.get(key) or [])
                    existing_tech["provenance"] = PROVENANCE_VERIFIED
                    meta_changed = True

            # Auto-discover overview from README/manifests only when not explicitly set by user/agent
            if state["project"].get("overview_source") != "explicit":
                if not existed or sync_res["changes"] or manual_refresh or state["project"].get("overview_provenance") == PROVENANCE_UNKNOWN:
                    ov_text, ov_prov, ov_src = discover_project_overview(self.project_root, active_files)
                    if (
                        ov_text != state["project"].get("overview")
                        or ov_prov != state["project"].get("overview_provenance")
                        or ov_src != state["project"].get("overview_source")
                    ):
                        state["project"]["overview"] = ov_text
                        state["project"]["overview_provenance"] = ov_prov
                        state["project"]["overview_source"] = ov_src
                        meta_changed = True

            if (
                not existed
                or sync_res["changes"]
                or manual_refresh
                or "discovered_commands" not in state
                or "entry_points" not in state
            ):
                cmds, entries = discover_commands_and_entry_points(self.project_root, active_files)
                if cmds != state.get("discovered_commands") or entries != state.get("entry_points"):
                    state["discovered_commands"] = cmds
                    state["entry_points"] = entries
                    meta_changed = True

            if not existed or sync_res["changes"] or manual_refresh or "discovered_dependencies" not in state:
                deps = discover_dependencies(self.project_root, active_files)
                if deps != state.get("discovered_dependencies"):
                    state["discovered_dependencies"] = deps
                    meta_changed = True

            if not existed or sync_res["changes"] or manual_refresh or "key_files" not in state:
                key_files = discover_key_files(active_files, state.get("entry_points", []))
                if key_files != state.get("key_files"):
                    state["key_files"] = key_files
                    meta_changed = True

            git_changed = False
            if probe_git_repo and (not existed or not target_paths or sync_res["changes"]):
                new_git = probe_git(self.project_root)
                old_git = state.get("git", {})
                if (
                    new_git.get("available") != old_git.get("available")
                    or new_git.get("cli_available") != old_git.get("cli_available")
                    or new_git.get("repo_root") != old_git.get("repo_root")
                    or new_git.get("project_rel_path") != old_git.get("project_rel_path")
                    or new_git.get("branch") != old_git.get("branch")
                    or new_git.get("head_commit") != old_git.get("head_commit")
                    or new_git.get("working_tree_status") != old_git.get("working_tree_status")
                    or new_git.get("modified_files") != old_git.get("modified_files")
                    or new_git.get("untracked_files") != old_git.get("untracked_files")
                    or new_git.get("remotes") != old_git.get("remotes")
                ):
                    git_changed = True
                state["git"] = new_git

            if not existed:
                self.append_activity(
                    state,
                    event_type="init",
                    summary=(
                        f"Initialized external continuity tracking "
                        f"({structure['stats']['total_files']} files indexed in {sync_res['scan_duration_ms']}ms)."
                    ),
                    provenance=PROVENANCE_VERIFIED,
                    conversation_id=conversation_id,
                    agent_model=agent_model,
                )
            elif sync_res["changes"]:
                self._record_file_changes(
                    state,
                    sync_res["changes"],
                    source=source,
                    conversation_id=conversation_id,
                    agent_model=agent_model,
                )

            self._infer_stage_if_unpinned(state, structure)

            should_persist = (
                not skip_save_if_unchanged
                or not existed
                or bool(sync_res["changes"])
                or meta_changed
                or git_changed
                or set_selected
            )
            if should_persist:
                self.save_all(state, structure, set_selected=set_selected)

            return {
                "initialized_new": not existed,
                "project_id": self.project_id,
                "storage_path": str(self.storage_dir),
                "sync": sync_res,
                "stats": structure.get("stats", {}),
                "progress": compute_overall_progress(state),
                "git": state.get("git", {}),
            }

    def set_project_info(
        self,
        *,
        name: str | None = None,
        overview: str | None = None,
        objectives: list[dict[str, str] | str] | None = None,
        development_stage: str | None = None,
        tech_stack: dict[str, list[str]] | None = None,
    ) -> dict[str, Any]:
        with self.transaction():
            state = self.load_state()
            structure = self.load_structure()
            now = utc_now_iso()

            if name:
                state["project"]["name"] = name
            if overview:
                state["project"]["overview"] = redact_secrets(overview)
                state["project"]["overview_provenance"] = PROVENANCE_VERIFIED
                state["project"]["overview_source"] = "explicit"
            if objectives is not None:
                normalized_objs = []
                for obj in objectives:
                    if isinstance(obj, str):
                        normalized_objs.append(
                            {"id": new_id("obj"), "title": redact_secrets(obj), "description": "", "status": "active", "provenance": PROVENANCE_VERIFIED}
                        )
                    else:
                        entry = {
                            "id": obj.get("id") or new_id("obj"),
                            "title": redact_secrets(obj.get("title", "Objective")),
                            "description": redact_secrets(obj.get("description", "")),
                            "status": obj.get("status", "active"),
                            "provenance": PROVENANCE_VERIFIED,
                        }
                        if obj.get("evidence"):
                            entry["evidence"] = redact_secrets(str(obj.get("evidence")))
                        normalized_objs.append(entry)
                state["objectives"] = normalized_objs

            if development_stage:
                state["development_stage"] = {
                    "value": development_stage,
                    "provenance": PROVENANCE_VERIFIED,
                    "source": "explicit",
                }
                state.setdefault("stage_history", []).append(
                    {"stage": development_stage, "timestamp": now, "provenance": PROVENANCE_VERIFIED, "note": "Stage updated."}
                )

            if tech_stack:
                ts = state.setdefault("tech_stack", {})
                for k, vals in tech_stack.items():
                    if isinstance(vals, list):
                        ts[k] = list(dict.fromkeys([*(ts.get(k) or []), *vals]))

            self.append_activity(
                state,
                event_type="project_update",
                summary=f"Updated project metadata (stage: {state['development_stage']['value']}).",
            )
            self.save_all(state, structure)
            return state

    def manage_task(
        self,
        action: str,
        *,
        title: str | None = None,
        objective: str | None = None,
        stage: str | None = None,
        summary: str | None = None,
        notes: str | None = None,
        files: list[str] | None = None,
        priority: str = "medium",
        category: str | None = None,
        subtasks: list[dict[str, Any] | str] | None = None,
        task_id: str | None = None,
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        norm_category = normalize_task_category(category)
        attr_conv_id, attr_prov = resolve_attribution(conversation_id)
        with self.transaction():
            state = self.load_state()
            structure = self.load_structure()
            now = utc_now_iso()
            tasks = state.setdefault("tasks", {"completed": [], "current": None, "pending": []})
            norm_files = [normalize_rel_path(f, self.project_root) for f in (files or [])]

            if stage:
                state["development_stage"] = {
                    "value": stage,
                    "provenance": PROVENANCE_VERIFIED,
                    "source": "task_update",
                }

            if action == "start":
                if tasks.get("current") and tasks["current"].get("title") != title:
                    prev = tasks["current"]
                    paused_entry = {
                        "id": prev["id"],
                        "title": prev["title"],
                        "priority": "high",
                        "details": prev.get("notes") or prev.get("objective") or "Paused when switching tasks.",
                        "created_at": prev.get("started_at", now),
                        "provenance": PROVENANCE_VERIFIED,
                    }
                    if prev.get("category") in TASK_CATEGORIES:
                        paused_entry["category"] = prev["category"]
                    tasks.setdefault("pending", []).insert(0, paused_entry)
                matched_pending = (
                    next((p for p in tasks.get("pending", []) if p.get("title") == title), None)
                    if title
                    else None
                )
                effective_cat = norm_category
                if effective_cat is None and matched_pending and matched_pending.get("category") in TASK_CATEGORIES:
                    effective_cat = matched_pending["category"]
                if title:
                    tasks["pending"] = [p for p in tasks.get("pending", []) if p.get("title") != title]
                new_task = {
                    "id": task_id or new_id("task"),
                    "title": redact_secrets(title or "Untitled Task"),
                    "objective": redact_secrets(objective or ""),
                    "stage": stage or (
                        state["development_stage"]["value"]
                        if isinstance(state.get("development_stage"), dict)
                        else str(state.get("development_stage", "implementation"))
                    ),
                    "started_at": now,
                    "updated_at": now,
                    "files_touched": norm_files,
                    "notes": redact_secrets(notes or ""),
                    "subtasks": subtasks or [],
                    "provenance": PROVENANCE_VERIFIED,
                }
                if effective_cat is not None:
                    new_task["category"] = effective_cat
                if attr_prov == PROVENANCE_VERIFIED:
                    new_task["conversation_id"] = attr_conv_id
                    new_task["attribution_provenance"] = PROVENANCE_VERIFIED
                tasks["current"] = new_task
                self.append_activity(
                    state,
                    "task_started",
                    f"Started task: {new_task['title']}",
                    conversation_id=conversation_id,
                )

            elif action == "update":
                cur = tasks.get("current")
                if not cur:
                    return self.manage_task(
                        "start",
                        title=title,
                        objective=objective,
                        stage=stage,
                        notes=notes,
                        files=files,
                        priority=priority,
                        category=category,
                        subtasks=subtasks,
                        conversation_id=conversation_id,
                    )
                if title:
                    cur["title"] = redact_secrets(title)
                if objective is not None:
                    cur["objective"] = redact_secrets(objective)
                if notes is not None:
                    cur["notes"] = redact_secrets(notes)
                if subtasks is not None:
                    cur["subtasks"] = subtasks
                if category is not None:
                    if norm_category is not None:
                        cur["category"] = norm_category
                    else:
                        cur.pop("category", None)
                for f in norm_files:
                    if f not in cur.setdefault("files_touched", []):
                        cur["files_touched"].append(f)
                cur["updated_at"] = now
                self.append_activity(
                    state,
                    "task_updated",
                    f"Updated task: {cur['title']}",
                    conversation_id=conversation_id,
                )

            elif action == "complete":
                cur = tasks.get("current")
                if cur and (not title or cur.get("title") == title):
                    completed_conv = conversation_id or cur.get("conversation_id")
                    comp_attr_id, comp_attr_prov = resolve_attribution(completed_conv)
                    comp_model = (
                        state.get("sessions_by_id", {}).get(comp_attr_id, {}).get("model", "unknown")
                        if comp_attr_prov == PROVENANCE_VERIFIED
                        else "unknown"
                    )
                    completed_entry = {
                        "id": cur["id"],
                        "title": cur["title"],
                        "summary": redact_secrets(summary or cur.get("notes") or "Completed."),
                        "completed_at": now,
                        "files": list(dict.fromkeys([*cur.get("files_touched", []), *norm_files])),
                        "agent_model": comp_model,
                        "conversation_id": comp_attr_id,
                        "attribution_provenance": comp_attr_prov,
                        "provenance": PROVENANCE_VERIFIED,
                    }
                    eff_cat = norm_category or (cur.get("category") if cur.get("category") in TASK_CATEGORIES else None)
                    if eff_cat is not None:
                        completed_entry["category"] = eff_cat
                    tasks["current"] = None
                else:
                    matched_pending = (
                        next((p for p in tasks.get("pending", []) if p.get("title") == title), None)
                        if title
                        else None
                    )
                    tasks["pending"] = [p for p in tasks.get("pending", []) if p.get("title") != title]
                    completed_entry = {
                        "id": task_id or new_id("task"),
                        "title": redact_secrets(title or "Completed Task"),
                        "summary": redact_secrets(summary or "Completed."),
                        "completed_at": now,
                        "files": norm_files,
                        "agent_model": state.get("agent_session", {}).get("current_model", "unknown"),
                        "provenance": PROVENANCE_VERIFIED,
                    }
                    eff_cat = norm_category or (
                        matched_pending.get("category")
                        if matched_pending and matched_pending.get("category") in TASK_CATEGORIES
                        else None
                    )
                    if eff_cat is not None:
                        completed_entry["category"] = eff_cat
                tasks.setdefault("completed", []).append(completed_entry)
                self.append_activity(
                    state,
                    "task_completed",
                    f"Completed task: {completed_entry['title']}",
                    conversation_id=conversation_id,
                )

            elif action == "add_pending":
                pending_entry = {
                    "id": task_id or new_id("task"),
                    "title": redact_secrets(title or "Pending Task"),
                    "priority": priority,
                    "details": redact_secrets(summary or notes or objective or ""),
                    "created_at": now,
                    "provenance": PROVENANCE_VERIFIED,
                }
                if norm_category is not None:
                    pending_entry["category"] = norm_category
                tasks.setdefault("pending", []).append(pending_entry)
                self.append_activity(state, "task_queued", f"Queued pending task: {pending_entry['title']}")

            elif action == "move_to_pending":
                cur = tasks.get("current")
                if cur:
                    paused_entry = {
                        "id": cur["id"],
                        "title": cur["title"],
                        "priority": priority,
                        "details": redact_secrets(notes or cur.get("notes") or ""),
                        "created_at": cur.get("started_at", now),
                        "provenance": PROVENANCE_VERIFIED,
                    }
                    eff_cat = norm_category or (cur.get("category") if cur.get("category") in TASK_CATEGORIES else None)
                    if eff_cat is not None:
                        paused_entry["category"] = eff_cat
                    tasks.setdefault("pending", []).insert(0, paused_entry)
                    tasks["current"] = None
                    self.append_activity(state, "task_paused", f"Paused task to pending: {cur['title']}")
            else:
                raise ValueError(f"Unsupported task action: {action}")

            self.save_all(state, structure)
            return state

    def record_decision(
        self,
        title: str,
        rationale: str,
        *,
        impact: str = "",
        files: list[str] | None = None,
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        attr_conv_id, attr_prov = resolve_attribution(conversation_id)
        with self.transaction():
            state = self.load_state()
            structure = self.load_structure()
            dec_model = (
                state.get("sessions_by_id", {}).get(attr_conv_id, {}).get("model", "unknown")
                if attr_prov == PROVENANCE_VERIFIED
                else "unknown"
            )
            entry = {
                "id": new_id("dec"),
                "title": redact_secrets(title),
                "rationale": redact_secrets(rationale),
                "impact": redact_secrets(impact),
                "files": [normalize_rel_path(f, self.project_root) for f in (files or [])],
                "timestamp": utc_now_iso(),
                "agent_model": dec_model,
                "conversation_id": attr_conv_id,
                "attribution_provenance": attr_prov,
                "provenance": PROVENANCE_VERIFIED,
            }
            state.setdefault("decisions", []).append(entry)
            self.append_activity(
                state,
                "decision",
                f"Technical decision: {entry['title']}",
                conversation_id=conversation_id,
            )
            self.save_all(state, structure)
            return entry

    def record_issue(
        self,
        action: str,
        *,
        issue_id: str | None = None,
        title: str | None = None,
        details: str = "",
        file_path: str = "",
        source: str = "agent",
        resolution: str = "",
        category: str = "code",
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        attr_conv_id, attr_prov = resolve_attribution(conversation_id)
        with self.transaction():
            state = self.load_state()
            structure = self.load_structure()
            now = utc_now_iso()
            issues = state.setdefault("errors_and_issues", [])

            if action == "resolve":
                target = None
                for iss in issues:
                    if (issue_id and iss.get("id") == issue_id) or (title and iss.get("title") == title):
                        target = iss
                        break
                if target is None and issues:
                    open_list = [i for i in issues if i.get("status", "open") != "resolved"]
                    if open_list:
                        target = open_list[-1]
                if target is not None:
                    target["status"] = "resolved"
                    target["resolution"] = redact_secrets(resolution or "Resolved.")
                    target["resolved_at"] = now
                    self.append_activity(
                        state,
                        "issue_resolved",
                        f"Resolved issue: {target.get('title')}",
                        conversation_id=conversation_id,
                    )
                    self.save_all(state, structure)
                    return target
                return {"status": "not_found"}

            norm_file = normalize_rel_path(file_path, self.project_root) if file_path else ""
            clean_title = redact_secrets(title or "Unresolved Error")
            clean_details = redact_secrets(details)
            for existing in issues:
                if (
                    existing.get("status", "open") != "resolved"
                    and existing.get("title") == clean_title
                    and existing.get("details", "")[:160] == clean_details[:160]
                    and existing.get("file_path", "") == norm_file
                ):
                    existing["timestamp"] = now
                    existing["occurrences"] = int(existing.get("occurrences", 1)) + 1
                    self.save_all(state, structure)
                    return existing

            entry = {
                "id": issue_id or new_id("err"),
                "title": clean_title,
                "details": clean_details,
                "source": source,
                "category": category,
                "conversation_id": attr_conv_id,
                "attribution_provenance": attr_prov,
                "file_path": norm_file,
                "status": "open",
                "resolution": "",
                "timestamp": now,
                "resolved_at": "",
                "provenance": PROVENANCE_VERIFIED,
            }
            issues.append(entry)
            del issues[:-40]
            self.append_activity(
                state,
                "issue_opened",
                f"Recorded issue: {entry['title']}",
                file_path=norm_file,
                conversation_id=conversation_id,
            )
            self.save_all(state, structure)
            return entry

    def record_next_steps(self, next_steps: list[dict[str, Any] | str]) -> dict[str, Any]:
        with self.transaction():
            state = self.load_state()
            structure = self.load_structure()
            normalized: list[dict[str, Any]] = []
            for item in next_steps:
                if isinstance(item, str):
                    normalized.append(
                        {
                            "step": redact_secrets(item),
                            "priority": "normal",
                            "rationale": "",
                            "target_files": [],
                            "provenance": PROVENANCE_VERIFIED,
                        }
                    )
                else:
                    normalized.append(
                        {
                            "step": redact_secrets(item.get("step", "")),
                            "priority": item.get("priority", "normal"),
                            "rationale": redact_secrets(item.get("rationale", "")),
                            "target_files": [
                                normalize_rel_path(f, self.project_root)
                                for f in (item.get("target_files") or [])
                            ],
                            "provenance": item.get("provenance", PROVENANCE_VERIFIED),
                        }
                    )
            state["next_steps"] = [n for n in normalized if n["step"]]
            self.append_activity(state, "next_steps", f"Updated {len(state['next_steps'])} recommended next steps.")
            self.save_all(state, structure)
            return state

    def create_checkpoint(
        self,
        label: str = "Verified Checkpoint",
        *,
        termination_reason: str = "",
        sync_first: bool = True,
        conversation_id: str | None = None,
        agent_model: str | None = None,
    ) -> dict[str, Any]:
        attr_conv_id, attr_prov = resolve_attribution(conversation_id)
        with self.transaction():
            if sync_first:
                self.initialize_or_sync(
                    source="checkpoint_sync",
                    conversation_id=conversation_id,
                    agent_model=agent_model,
                )
            state = self.load_state()
            structure = self.load_structure()
            now = utc_now_iso()
            cp_id = new_id("cp")

            if termination_reason:
                state.setdefault("agent_session", {})["last_termination_reason"] = termination_reason
                if attr_prov == PROVENANCE_VERIFIED:
                    state.setdefault("sessions_by_id", {}).setdefault(attr_conv_id, {})[
                        "last_termination_reason"
                    ] = termination_reason

            cur = state.get("tasks", {}).get("current")
            stage_val = (
                state["development_stage"]["value"]
                if isinstance(state.get("development_stage"), dict)
                else str(state.get("development_stage", "initialization"))
            )
            cp_model = (
                agent_model
                or (
                    state.get("sessions_by_id", {}).get(attr_conv_id, {}).get("model")
                    if attr_prov == PROVENANCE_VERIFIED
                    else None
                )
                or "unknown"
            )
            checkpoint = {
                "id": cp_id,
                "label": redact_secrets(label),
                "timestamp": now,
                "development_stage": stage_val,
                "active_task": cur.get("title") if cur else None,
                "completed_count": len(state.get("tasks", {}).get("completed", [])),
                "pending_count": len(state.get("tasks", {}).get("pending", [])),
                "files_tracked": structure.get("stats", {}).get("total_files", 0),
                "recent_files_count": len(state.get("recent_files", [])),
                "agent_model": cp_model,
                "conversation_id": attr_conv_id,
                "attribution_provenance": attr_prov,
                "termination_reason": termination_reason,
                "verified": True,
                "provenance": PROVENANCE_VERIFIED,
            }
            state["latest_checkpoint"] = checkpoint
            self.append_activity(
                state,
                "checkpoint",
                f"Checkpoint `{cp_id}`: {checkpoint['label']}",
                conversation_id=conversation_id,
                agent_model=cp_model,
            )
            self.save_all(state, structure)

            self.checkpoints_dir.mkdir(parents=True, exist_ok=True)
            snapshot = {
                "checkpoint": checkpoint,
                "state": state,
                "handoff_markdown": self.handoff_path.read_text(encoding="utf-8"),
            }
            _atomic_write_json(self.checkpoints_dir / f"{cp_id}.json", snapshot)
            cp_files = sorted(self.checkpoints_dir.glob("cp_*.json"), key=lambda p: p.stat().st_mtime)
            for old_cp in cp_files[:-25]:
                old_cp.unlink(missing_ok=True)
            return checkpoint

    def export_handoff(self, destination_path: str | Path) -> Path:
        """Explicitly export fresh HANDOFF.md rendered from current verified state."""
        with self.transaction(timeout_seconds=3.0):
            state = self.load_state()
            structure = self.load_structure()
            content = render_handoff_markdown(state, structure, in_flight=self.load_in_flight())
        dest = Path(destination_path)
        if not dest.is_absolute():
            dest = (self.project_root / dest).resolve()
        _atomic_write_text(dest, content)
        return dest

    def get_dashboard_payload(self, *, workspace_source: str = "unknown") -> dict[str, Any]:
        """Build read-only structured payload for the Dashboard UI and MCP tools."""
        with self.transaction(timeout_seconds=3.0):
            state = self.load_state()
            structure = self.load_structure()
            in_flight = self.load_in_flight()
            progress = compute_overall_progress(state)
            handoff_md = render_handoff_markdown(state, structure, in_flight=in_flight)
        stage_val, stage_prov, _ = assess_development_stage(state, self.project_root)

        return {
            "needs_workspace_selection": False,
            "workspace_source": workspace_source,
            "project": state.get("project", {}),
            "projects_registry": self.registry.list_projects(),
            "selected_project_id": self.registry.get_selected_project_id(),
            "objectives": state.get("objectives", []),
            "tech_stack": state.get("tech_stack", {}),
            "discovered_commands": state.get("discovered_commands", []),
            "discovered_dependencies": state.get("discovered_dependencies", []),
            "entry_points": state.get("entry_points", []),
            "key_files": state.get("key_files", []),
            "development_stage": stage_val,
            "development_stage_provenance": stage_prov,
            "progress": progress,
            "tasks": state.get("tasks", {}),
            "recent_files": state.get("recent_files", [])[:20],
            "decisions": state.get("decisions", [])[-12:],
            "errors_and_issues": [
                {
                    **iss,
                    "category": (
                        "external_limit"
                        if is_external_limit_issue(iss)
                        else (
                            "external_integration"
                            if is_external_integration_issue(iss, self.project_root)
                            else (iss.get("category") or "code")
                        )
                    ),
                }
                for iss in state.get("errors_and_issues", [])[-15:]
            ],
            "dependencies_and_config": state.get("dependencies_and_config", [])[-12:],
            "next_steps": state.get("next_steps", []),
            "git": state.get("git", {}),
            "interrupted_operations": state.get("interrupted_operations", [])[-5:],
            "agent_session": state.get("agent_session", {}),
            "latest_checkpoint": state.get("latest_checkpoint"),
            "recent_activities": state.get("recent_activities", [])[:20],
            "structure_stats": structure.get("stats", {}),
            "directories": structure.get("directories", {}),
            "components": structure.get("components", {}),
            "known_limitations": state.get("known_limitations", []),
            "handoff_markdown": handoff_md,
        }
