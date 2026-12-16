"""Antigravity lifecycle hook handlers (SessionStart, PostToolUse, Stop)."""

from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Any
from urllib.parse import unquote, urlparse

from continuity_core.models import (
    MAX_SESSIONS_HISTORY,
    PROVENANCE_VERIFIED,
    QUOTA_ERROR_RE,
    UNAVAILABLE_ERROR_RE,
    classify_stop_error,
    is_plugin_or_mcp_infra_path,
    normalize_rel_path,
    utc_now_iso,
)
from continuity_core.renderer import render_session_briefing
from continuity_core.security import redact_secrets
from continuity_core.store import ContinuityStore


READ_TOOLS = frozenset({"read_file", "view_file", "view_file_outline", "view_code_item"})
WRITE_TOOLS = frozenset(
    {
        "write_file",
        "edit_file",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "create_file",
        "multi_edit",
        "apply_patch",
        "notebook_edit",
    }
)
DELETE_TOOLS = frozenset({"delete_file", "remove_file"})
COMMAND_TOOLS = frozenset({"run_command", "execute_command", "bash"})


def _uri_or_path_to_path(raw: str) -> Path | None:
    if not raw:
        return None
    if raw.startswith("file://"):
        parsed = urlparse(raw)
        path_str = unquote(parsed.path)
        if os.name == "nt" and len(path_str) >= 3 and path_str[0] == "/" and path_str[2] == ":":
            path_str = path_str[1:]
        return Path(path_str)
    return Path(raw)


def resolve_workspace_root(payload: dict[str, Any]) -> Path | None:
    candidates: list[Any] = []
    for list_key in ("workspacePaths", "workspaceFolders"):
        vals = payload.get(list_key)
        if isinstance(vals, list):
            candidates.extend(vals)
    for single_key in ("workspacePath", "workspace_path", "projectRoot", "workspaceFolder", "cwd"):
        val = payload.get(single_key)
        if val:
            candidates.append(val)
    for candidate in candidates:
        if isinstance(candidate, dict):
            candidate = candidate.get("uri") or candidate.get("path") or candidate.get("fsPath") or ""
        p = _uri_or_path_to_path(str(candidate))
        if p and p.exists():
            return p.resolve()
    return None


def _extract_file_arg(args: dict[str, Any]) -> str:
    for key in ("Path", "AbsolutePath", "TargetFile", "path", "file_path", "filePath", "target_file"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


TRIVIAL_ACK_PROMPTS = frozenset(
    {
        "ok",
        "okay",
        "yes",
        "no",
        "y",
        "n",
        "proceed",
        "continue",
        "go ahead",
        "done",
        "retry",
        "thanks",
        "thank you",
        "hi",
        "hello",
    }
)
EPHEMERAL_CLEANUP_RE = re.compile(
    r"^(?:(?:create|make|write|edit|delete|remove|rm|erase|clean\s*up)\s+(?:a\s+|this\s+|the\s+|that\s+)?(?:temp|temporary|scratch|test)\s+file|(?:delete|remove|rm|erase|clean\s*up)\s+(?:this|the|that)\s+(?:temp|temporary|scratch|test\s+)?file)(?:\s+\S+)?$",
    re.IGNORECASE,
)


ABNORMAL_STOP_REASONS = frozenset(
    {
        "ERROR",
        "QUOTA_EXHAUSTED",
        "SERVER_OR_MODEL_UNAVAILABLE",
        "MAX_TOKEN_BUDGET_EXCEEDED",
        "MAX_INVOCATIONS",
        "MAX_FORCED_INVOCATIONS",
        "USER_CANCELED",
        "INTERRUPTED_OPERATION",
    }
)
EDIT_MATCH_ERR_RE = re.compile(
    r"(?:target\s+content\s+not\s+found|not\s+found\s+in\s+(?:the\s+)?file|no\s+match|exact\s+match)",
    re.IGNORECASE,
)


def _classify_stop_error(reason: str, err_msg: str) -> tuple[str, bool]:
    """Classify stop reason and whether an error is an external quota/server/model failure."""
    return classify_stop_error(reason, err_msg)


def _explicit_conv_id(payload: dict[str, Any]) -> str | None:
    """Return authoritative conversationId from hook payload, or None if missing/empty."""
    raw = str(payload.get("conversationId") or "").strip()
    return raw or None


def _resolve_recovery_conv_id(payload: dict[str, Any], state: dict[str, Any] | None = None) -> str:
    """Normalize conversation ID strictly per payload so missing IDs stay isolated in '_default'."""
    return _explicit_conv_id(payload) or "_default"


def _is_within_workspace(raw_path: str, root: Path) -> bool:
    if not raw_path:
        return False
    p = Path(raw_path)
    try:
        resolved = p.resolve() if p.is_absolute() else (root / p).resolve()
        return resolved.is_relative_to(root.resolve())
    except (OSError, ValueError):
        return False


def _is_ephemeral_prompt(prompt: str, state: dict[str, Any]) -> bool:
    """Classify short control/ack, pasted handoffs, or transient scratch cleanup prompts generically."""
    stripped = prompt.strip()
    if stripped.startswith("# Agent Handoff Document"):
        return True
    norm = re.sub(r"[.!?\s]+$", "", stripped.lower())
    if not norm:
        return True
    if norm in TRIVIAL_ACK_PROMPTS:
        return True
    if EPHEMERAL_CLEANUP_RE.match(norm):
        return True
    # Also treat short prompts whose only touched files in session were transient (created & deleted)
    lifecycle = state.get("session_file_lifecycle") or {}
    if len(norm) <= 40 and lifecycle and all(v.get("transient_in_session") for v in lifecycle.values()):
        return True
    return False


def _sync_session_metadata(state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """Update isolated per-conversation metadata and active session view without cross-session leakage."""
    session = state.setdefault("agent_session", {})
    sessions_by_id = state.setdefault("sessions_by_id", {})
    lifecycle_by_conv = state.setdefault("session_file_lifecycle_by_conv", {})

    conv_id = _explicit_conv_id(payload) or ""
    rec_key = conv_id or "_default"
    model_name = str(payload.get("modelName") or "").strip()
    last_input = redact_secrets(str(payload.get("lastUserInput") or ""))
    now = utc_now_iso()

    prev_conv = str(session.get("conversation_id") or "")
    existing_target = sessions_by_id.get(conv_id) or {} if conv_id else {}
    was_new_conv = bool(conv_id and not existing_target.get("started_at"))
    prev_rec = sessions_by_id.get(prev_conv) or {} if prev_conv else {}
    prev_term = str(prev_rec.get("last_termination_reason") or "")
    switched = bool(conv_id and prev_conv and conv_id != prev_conv)

    if prev_conv:
        lifecycle_by_conv[prev_conv] = dict(state.get("session_file_lifecycle") or {})

    if switched:
        # Record a handoff snapshot only on genuine new session entry or after previous session stopped,
        # never spamming spurious handoff entries when concurrent tabs interleave active turns.
        if was_new_conv or prev_term:
            prev_snapshot = {
                "conversation_id": prev_conv,
                "model": prev_rec.get("model") or "unknown",
                "started_at": prev_rec.get("started_at") or session.get("session_started_at", ""),
                "ended_at": prev_rec.get("last_seen_at") or session.get("last_sync_at", now),
                "termination_reason": prev_term,
                "last_activity": prev_rec.get("last_activity_summary") or "",
                "last_substantive_prompt": prev_rec.get("last_substantive_prompt") or "",
            }
            history = session.setdefault("previous_sessions", [])
            history.insert(0, prev_snapshot)
            del history[MAX_SESSIONS_HISTORY:]
            session["last_handoff_from"] = prev_snapshot

        target_rec = sessions_by_id.get(conv_id) or {}
        session["conversation_id"] = conv_id
        session["session_started_at"] = target_rec.get("started_at") or now
        session["last_termination_reason"] = target_rec.get("last_termination_reason", "")
        session["current_model"] = target_rec.get("model") or "unknown"
        session["last_user_prompt"] = target_rec.get("last_user_prompt", "")
        session["last_user_prompt_ephemeral"] = bool(target_rec.get("last_user_prompt_ephemeral", False))
        if target_rec.get("last_substantive_prompt"):
            session["last_substantive_prompt"] = target_rec["last_substantive_prompt"]
        elif not was_new_conv:
            session["last_substantive_prompt"] = ""
        session["last_activity_summary"] = target_rec.get("last_activity_summary", "")
        session["files_accessed"] = list(target_rec.get("files_accessed") or [])
        state["session_file_lifecycle"] = dict(lifecycle_by_conv.get(conv_id) or {})

    rec = sessions_by_id.setdefault(rec_key, {})
    rec.setdefault("started_at", now)
    rec["last_seen_at"] = now
    if model_name and model_name != "auto":
        rec["model"] = model_name
    elif model_name and not rec.get("model"):
        rec["model"] = model_name

    if last_input:
        ephemeral = _is_ephemeral_prompt(last_input, state)
        rec["last_user_prompt"] = last_input[:500]
        rec["last_user_prompt_ephemeral"] = ephemeral
        if not ephemeral:
            rec["last_substantive_prompt"] = last_input[:500]

    if conv_id:
        session["conversation_id"] = conv_id
    if not session.get("session_started_at"):
        session["session_started_at"] = rec["started_at"]
    if rec.get("model"):
        session["current_model"] = rec["model"]
    if last_input:
        session["last_user_prompt"] = rec.get("last_user_prompt", "")
        session["last_user_prompt_ephemeral"] = bool(rec.get("last_user_prompt_ephemeral", False))
        if not session["last_user_prompt_ephemeral"] and rec.get("last_substantive_prompt"):
            session["last_substantive_prompt"] = rec["last_substantive_prompt"]
    elif not switched and rec.get("last_substantive_prompt"):
        session["last_substantive_prompt"] = rec["last_substantive_prompt"]

    if len(sessions_by_id) > MAX_SESSIONS_HISTORY:
        oldest = sorted(sessions_by_id.items(), key=lambda kv: kv[1].get("last_seen_at", ""))
        for old_id, _ in oldest[:-MAX_SESSIONS_HISTORY]:
            sessions_by_id.pop(old_id, None)
            lifecycle_by_conv.pop(old_id, None)

    return {
        "switched": switched,
        "was_new_conv": was_new_conv,
        "prev_stopped": bool(prev_term),
        "conv_id": conv_id,
        "rec_key": rec_key,
        "model": rec.get("model") or "unknown",
    }


def handle_session_start(payload: dict[str, Any], *, data_root: str | Path | None = None) -> dict[str, Any]:
    """Handle SessionStart: reconcile interruptions, sync incrementally, inject briefing."""
    root = resolve_workspace_root(payload)
    if not root:
        return {}

    store = ContinuityStore(root, data_root=data_root)
    explicit_conv_id = _explicit_conv_id(payload)
    raw_model = str(payload.get("modelName") or "").strip()
    explicit_model = raw_model if raw_model and raw_model != "auto" else None

    with store.transaction():
        had_existing_state = store.is_initialized()
        reconciled = None
        rec_conv_id = _resolve_recovery_conv_id(payload)

        if had_existing_state:
            reconciled = store.reconcile_interrupted_operation(
                "previous session ended before operation completion",
                rec_key=rec_conv_id,
                stale_after_seconds=300,
            )

        sync_info = store.initialize_or_sync(
            source="session_start",
            conversation_id=explicit_conv_id,
            agent_model=explicit_model,
        )
        state = store.load_state()
        structure = store.load_structure()

        meta = _sync_session_metadata(state, payload)
        rec_conv_id = meta["rec_key"]
        cur_rec = state.setdefault("sessions_by_id", {}).setdefault(rec_conv_id, {})
        if reconciled is not None:
            term_reason = (
                "SESSION_INTERRUPTED_COMMAND_PENDING"
                if reconciled.get("status") in ("session_ended_command_unverified", "command_still_running")
                else "INTERRUPTED_OPERATION"
            )
            reconciled_conv = reconciled.get("conversation_id")
            if reconciled_conv and reconciled_conv != "unknown":
                target_rec = state.setdefault("sessions_by_id", {}).setdefault(reconciled_conv, {})
                target_rec["last_termination_reason"] = term_reason
            else:
                cur_rec["last_termination_reason"] = term_reason
            state.setdefault("agent_session", {})["last_termination_reason"] = term_reason

        cur_rec.pop("pending_recovery", None)
        if had_existing_state:
            cur_rec["last_recovery_marker"] = f"session_start:{rec_conv_id}"

        if meta["switched"] and (meta["was_new_conv"] or meta["prev_stopped"]):
            store.append_activity(
                state,
                "agent_handoff",
                f"New agent session started (model: {meta['model']}).",
                provenance=PROVENANCE_VERIFIED,
                conversation_id=explicit_conv_id,
                agent_model=meta["model"] if explicit_conv_id else None,
            )
        elif not had_existing_state:
            store.append_activity(
                state,
                "session_start",
                f"Session started (model: {meta['model']}).",
                provenance=PROVENANCE_VERIFIED,
                conversation_id=explicit_conv_id,
                agent_model=meta["model"] if explicit_conv_id else None,
            )
        store.save_all(state, structure)

        if had_existing_state:
            briefing = render_session_briefing(state, structure)
        else:
            briefing = (
                f"[AGENTBRIDGE ACTIVE — {state['project']['name']}]\n"
                f"Tracked {sync_info['stats'].get('total_files', 0)} project files externally under PLUGIN_DATA "
                "(repository files remain untouched). "
                "Use `continuity_manage_task`, `continuity_record_decision`, and `continuity_record_next_steps` "
                "to keep verified project objectives and handoff state synchronized."
            )

    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": briefing,
                }
            }
        ]
    }


def handle_pre_invocation(payload: dict[str, Any], *, data_root: str | Path | None = None) -> dict[str, Any]:
    """Handle PreInvocation: persist turn input early and inject one-shot recovery when needed."""
    root = resolve_workspace_root(payload)
    if not root:
        return {}

    store = ContinuityStore(root, data_root=data_root)
    explicit_conv_id = _explicit_conv_id(payload)
    raw_model = str(payload.get("modelName") or "").strip()
    explicit_model = raw_model if raw_model and raw_model != "auto" else None

    with store.transaction():
        had_existing_state = store.is_initialized()
        reconciled = None

        if had_existing_state:
            reconciled = store.reconcile_interrupted_operation(
                "previous tool execution interrupted before completion",
                include_turns=False,
            )
        else:
            store.initialize_or_sync(
                source="pre_invocation_init",
                conversation_id=explicit_conv_id,
                agent_model=explicit_model,
            )

        state = store.load_state()
        structure = store.load_structure()

        rec_conv_id = _resolve_recovery_conv_id(payload, state)
        existing_rec = state.get("sessions_by_id", {}).get(rec_conv_id, {})
        prev_prompt = existing_rec.get("last_user_prompt", "")
        prev_sub = existing_rec.get("last_substantive_prompt", "")

        if reconciled is not None and not state.get("agent_session", {}).get("last_termination_reason"):
            state.setdefault("agent_session", {})["last_termination_reason"] = "INTERRUPTED_OPERATION"

        meta = _sync_session_metadata(state, payload)
        cur_rec = state.setdefault("sessions_by_id", {}).setdefault(rec_conv_id, {})
        pending_rec = cur_rec.get("pending_recovery")

        recovery_marker = ""
        recovery_reason = ""
        if reconciled is not None:
            recovery_marker = f"int:{reconciled.get('id', '')}"
            recovery_reason = "INTERRUPTED_OPERATION"
        elif isinstance(pending_rec, dict) and pending_rec.get("reason"):
            recovery_marker = f"stop:{pending_rec.get('timestamp', '')}:{pending_rec.get('reason', '')}"
            recovery_reason = str(pending_rec.get("reason"))
        elif meta["switched"] and had_existing_state and (meta["was_new_conv"] or meta["prev_stopped"]):
            recovery_marker = f"switch:{rec_conv_id}"
            recovery_reason = (
                (state.get("agent_session", {}).get("last_handoff_from") or {}).get("termination_reason")
                or "CONVERSATION_SWITCH"
            )

        should_inject = bool(recovery_marker and cur_rec.get("last_recovery_marker") != recovery_marker)
        prompt_changed = (
            cur_rec.get("last_user_prompt", "") != prev_prompt
            or cur_rec.get("last_substantive_prompt", "") != prev_sub
        )

        if should_inject:
            cur_rec.pop("pending_recovery", None)
            cur_rec["last_recovery_marker"] = recovery_marker
            # Persist recovery & session updates inside transaction first so initialize_or_sync merges cleanly
            store.save_all(state, structure)
            store.initialize_or_sync(
                source="pre_invocation_recovery",
                skip_save_if_unchanged=True,
                conversation_id=explicit_conv_id,
                agent_model=meta["model"] if explicit_conv_id else None,
            )
            state = store.load_state()
            structure = store.load_structure()
            store.begin_in_flight_turn(rec_conv_id, conversation_id=explicit_conv_id)
            briefing = render_session_briefing(state, structure)
            return {
                "injectSteps": [
                    {
                        "systemMessage": {
                            "systemMessage": f"[AUTOMATIC RECOVERY — Resuming after {recovery_reason}]\n{briefing}",
                        }
                    }
                ]
            }

        if prompt_changed or (meta["switched"] and (meta["was_new_conv"] or meta["prev_stopped"])):
            store.save_all(state, structure)
        store.begin_in_flight_turn(rec_conv_id, conversation_id=explicit_conv_id)

    return {}


def handle_pre_tool_use(payload: dict[str, Any], *, data_root: str | Path | None = None) -> dict[str, Any]:
    """Optional PreToolUse handler creating tool-level IN_FLIGHT.json snapshot safely."""
    root = resolve_workspace_root(payload)
    if not root:
        return {}
    tool_call = payload.get("toolCall") or {}
    raw_name = str(tool_call.get("name") or "")
    tool_name = raw_name.lower()
    if not raw_name or "continuity_" in tool_name or tool_name.startswith("app_"):
        return {}
    args = tool_call.get("args") or {}
    if not isinstance(args, dict):
        args = {}
    short_name = tool_name.split("__")[-1]
    file_arg = _extract_file_arg(args)
    cmd = str(args.get("CommandLine") or args.get("command") or "")
    call_id = str(tool_call.get("id") or f"call-{short_name}")
    explicit_conv_id = _explicit_conv_id(payload)
    store = ContinuityStore(root, data_root=data_root)
    if not store.is_initialized():
        store.initialize_or_sync(source="pre_tool_init", conversation_id=explicit_conv_id)
    store.set_in_flight(
        tool_call_id=call_id,
        tool_name=short_name,
        target_file=file_arg,
        command=cmd,
        conversation_id=explicit_conv_id,
    )
    return {}


def handle_post_tool_use(payload: dict[str, Any], *, data_root: str | Path | None = None) -> dict[str, Any]:
    """Handle PostToolUse: capture file reads/edits, commands, and errors cleanly."""
    root = resolve_workspace_root(payload)
    if not root:
        return {}

    tool_call = payload.get("toolCall") or {}
    raw_name = str(tool_call.get("name") or "")
    tool_name = raw_name.lower()
    if "continuity_" in tool_name or tool_name.startswith("app_"):
        return {}

    args = tool_call.get("args") or {}
    if not isinstance(args, dict):
        args = {}
    err_msg = redact_secrets(str(payload.get("error") or "").strip())

    store = ContinuityStore(root, data_root=data_root)
    explicit_conv_id = _explicit_conv_id(payload)
    raw_model = str(payload.get("modelName") or "").strip()
    explicit_model = raw_model if raw_model and raw_model != "auto" else None

    with store.transaction():
        if not store.is_initialized():
            store.initialize_or_sync(
                source="post_tool_init",
                conversation_id=explicit_conv_id,
                agent_model=explicit_model,
            )

        store.clear_in_flight(str(tool_call.get("id") or ""))

        state = store.load_state()
        structure = store.load_structure()

        call_id = str(tool_call.get("id") or "")
        step_idx = payload.get("stepIdx")
        dedup_key = f"{payload.get('conversationId', '')}:{step_idx if step_idx is not None else ''}:{call_id}" if call_id else ""
        if dedup_key:
            seen_calls = state.setdefault("recent_tool_call_keys", [])
            if dedup_key in seen_calls:
                return {}

        meta = _sync_session_metadata(state, payload)
        rec_key = meta["rec_key"]
        active_model = meta["model"] if explicit_conv_id else explicit_model
        if meta["switched"] and (meta["was_new_conv"] or meta["prev_stopped"]):
            store.save_all(state, structure)

        short_name = tool_name.split("__")[-1]
        file_arg = _extract_file_arg(args)
        rel_file = normalize_rel_path(file_arg, root) if file_arg else ""

        changed = False

        if short_name in WRITE_TOOLS or short_name in DELETE_TOOLS:
            if file_arg:
                sync_info = store.initialize_or_sync(
                    target_paths=[file_arg],
                    source=f"hook:{short_name}",
                    probe_git_repo=True,
                    conversation_id=explicit_conv_id,
                    agent_model=active_model,
                )
                state = store.load_state()
                structure = store.load_structure()
                if not sync_info["sync"]["changes"]:
                    store.append_activity(
                        state,
                        "file_access",
                        f"Tool `{short_name}` touched `{rel_file}`.",
                        file_path=rel_file,
                        action="touched",
                        provenance=PROVENANCE_VERIFIED,
                        conversation_id=explicit_conv_id,
                        agent_model=active_model,
                    )
                if not err_msg and (short_name in WRITE_TOOLS or short_name in DELETE_TOOLS) and rel_file:
                    now = utc_now_iso()
                    file_hook_sources = {f"hook:{t}" for t in (READ_TOOLS | WRITE_TOOLS | DELETE_TOOLS)}
                    for iss in state.get("errors_and_issues", []):
                        if (
                            iss.get("status", "open") != "resolved"
                            and iss.get("file_path") == rel_file
                            and str(iss.get("source", "")) in file_hook_sources
                        ):
                            iss["status"] = "resolved"
                            iss["resolution"] = f"Superseded by successful `{short_name}` on `{rel_file}`."
                            iss["resolved_at"] = now
                _sync_session_metadata(state, payload)
                changed = True

        elif short_name in READ_TOOLS:
            if rel_file and _is_within_workspace(file_arg, root):
                conv_rec = state.setdefault("sessions_by_id", {}).setdefault(rec_key, {})
                accessed = conv_rec.setdefault("files_accessed", [])
                if rel_file in accessed:
                    accessed.remove(rel_file)
                accessed.insert(0, rel_file)
                del accessed[30:]
                state.setdefault("agent_session", {})["files_accessed"] = list(accessed)
                if not err_msg:
                    now = utc_now_iso()
                    read_hook_sources = {f"hook:{t}" for t in READ_TOOLS}
                    for iss in state.get("errors_and_issues", []):
                        if (
                            iss.get("status", "open") != "resolved"
                            and iss.get("file_path") == rel_file
                            and str(iss.get("source", "")) in read_hook_sources
                        ):
                            iss["status"] = "resolved"
                            iss["resolution"] = f"Superseded by successful `{short_name}` read on `{rel_file}`."
                            iss["resolved_at"] = now
                store.append_activity(
                    state,
                    "file_read",
                    f"Inspected `{rel_file}` via `{short_name}`.",
                    file_path=rel_file,
                    action="read",
                    provenance=PROVENANCE_VERIFIED,
                    conversation_id=explicit_conv_id,
                    agent_model=active_model,
                )
                changed = True

        elif short_name in COMMAND_TOOLS:
            cmd = redact_secrets(str(args.get("CommandLine") or args.get("command") or "").strip())
            summary = f"Ran command: `{cmd[:120]}`" if cmd else "Ran terminal command."
            store.initialize_or_sync(
                source=f"hook:{short_name}",
                probe_git_repo=True,
                skip_save_if_unchanged=True,
                conversation_id=explicit_conv_id,
                agent_model=active_model,
            )
            state = store.load_state()
            structure = store.load_structure()
            _sync_session_metadata(state, payload)
            store.append_activity(
                state,
                "command",
                summary,
                provenance=PROVENANCE_VERIFIED,
                conversation_id=explicit_conv_id,
                agent_model=active_model,
                details={"command": cmd[:300]},
            )
            if cmd:
                cmd_rec = {
                    "command": cmd[:120],
                    "timestamp": utc_now_iso(),
                    "status": "failed" if err_msg else "completed_without_hook_error",
                    "exit_verified": bool(err_msg),
                    "provenance": PROVENANCE_VERIFIED if err_msg else "inferred",
                    "conversation_id": explicit_conv_id or "unknown",
                }
                state["last_command_run"] = cmd_rec
                state.setdefault("sessions_by_id", {}).setdefault(rec_key, {})["last_command_run"] = cmd_rec
            changed = True

        if err_msg:
            if dedup_key:
                seen = state.setdefault("recent_tool_call_keys", [])
                if dedup_key not in seen:
                    seen.append(dedup_key)
                    del seen[:-50]
                if not changed:
                    st_cur = store.load_state()
                    cur_seen = st_cur.setdefault("recent_tool_call_keys", [])
                    if dedup_key not in cur_seen:
                        cur_seen.append(dedup_key)
                        del cur_seen[:-50]
                        store.save_all(st_cur, store.load_structure())
            if changed:
                store.save_all(state, structure)
            if short_name in COMMAND_TOOLS:
                store.reconcile_post_session_command(
                    command=str(args.get("CommandLine") or args.get("command") or ""),
                    conversation_id=explicit_conv_id,
                    failed=True,
                    error_message=err_msg,
                )
            if short_name in READ_TOOLS and file_arg and not _is_within_workspace(file_arg, root):
                if is_plugin_or_mcp_infra_path(file_arg):
                    store.record_issue(
                        "open",
                        title=f"Tool error in `{short_name}`" + (f" ({rel_file})" if rel_file else ""),
                        details=err_msg[:500],
                        file_path=rel_file,
                        source=f"hook:{short_name}",
                        category="external_integration",
                        conversation_id=explicit_conv_id,
                    )
            else:
                store.record_issue(
                    "open",
                    title=f"Tool error in `{short_name}`" + (f" ({rel_file})" if rel_file else ""),
                    details=err_msg[:500],
                    file_path=rel_file,
                    source=f"hook:{short_name}",
                    conversation_id=explicit_conv_id,
                )
            if short_name in (WRITE_TOOLS | DELETE_TOOLS | COMMAND_TOOLS) or (
                short_name in READ_TOOLS and _is_within_workspace(file_arg, root)
            ):
                store.update_in_flight_turn_tool(
                    rec_key,
                    tool_name=short_name,
                    target_file=file_arg,
                    command=str(args.get("CommandLine") or args.get("command") or ""),
                    conversation_id=explicit_conv_id,
                )
            return {}

        if changed:
            if dedup_key:
                seen = state.setdefault("recent_tool_call_keys", [])
                if dedup_key not in seen:
                    seen.append(dedup_key)
                    del seen[:-50]
            store.save_all(state, structure)
            if short_name in COMMAND_TOOLS:
                store.reconcile_post_session_command(
                    command=str(args.get("CommandLine") or args.get("command") or ""),
                    conversation_id=explicit_conv_id,
                    failed=False,
                )

        if short_name in (WRITE_TOOLS | DELETE_TOOLS | COMMAND_TOOLS) or (
            short_name in READ_TOOLS and _is_within_workspace(file_arg, root)
        ):
            store.update_in_flight_turn_tool(
                rec_key,
                tool_name=short_name,
                target_file=file_arg,
                command=str(args.get("CommandLine") or args.get("command") or ""),
                conversation_id=explicit_conv_id,
            )

    return {}


def handle_stop(payload: dict[str, Any], *, data_root: str | Path | None = None) -> dict[str, Any]:
    """Handle Stop hook: capture stop reason, reconcile in-flight ops, checkpoint."""
    root = resolve_workspace_root(payload)
    if not root:
        return {}

    store = ContinuityStore(root, data_root=data_root)
    explicit_conv_id = _explicit_conv_id(payload)
    raw_model = str(payload.get("modelName") or "").strip()
    explicit_model = raw_model if raw_model and raw_model != "auto" else None

    with store.transaction():
        if not store.is_initialized():
            store.initialize_or_sync(
                source="stop_init",
                conversation_id=explicit_conv_id,
                agent_model=explicit_model,
            )

        store.reconcile_interrupted_operation("agent stopped while operation was in flight", include_turns=False)

        state = store.load_state()
        structure = store.load_structure()
        meta = _sync_session_metadata(state, payload)
        rec_conv_id = meta["rec_key"]
        store.complete_in_flight_turn(rec_conv_id)
        if meta["switched"] and (meta["was_new_conv"] or meta["prev_stopped"]):
            store.save_all(state, structure)

        raw_reason = str(payload.get("terminationReason") or "STOPPED")
        err_msg = redact_secrets(str(payload.get("error") or "").strip())
        reason, is_external = _classify_stop_error(raw_reason, err_msg)

        stopping_rec = state.setdefault("sessions_by_id", {}).setdefault(rec_conv_id, {})
        ended_at = utc_now_iso()
        stop_model = stopping_rec.get("model") or explicit_model or "unknown"
        stopping_prompt = stopping_rec.get("last_substantive_prompt", "")
        rec_snapshot = {
            "conversation_id": explicit_conv_id or "",
            "model": stop_model,
            "ended_at": ended_at,
            "termination_reason": reason,
            "last_activity": stopping_rec.get("last_activity_summary", ""),
            "last_substantive_prompt": stopping_prompt,
        }
        prev_handoff_prompt = (
            (state.get("agent_session", {}).get("last_handoff_from") or {}).get("last_substantive_prompt", "")
        )
        state["agent_session"]["last_termination_reason"] = reason
        state["agent_session"]["last_handoff_from"] = {
            **rec_snapshot,
            "last_substantive_prompt": stopping_prompt or prev_handoff_prompt,
        }

        stopping_rec["last_termination_reason"] = reason
        stopping_rec["last_seen_at"] = ended_at
        stopping_rec["last_handoff_from"] = rec_snapshot
        if reason in ABNORMAL_STOP_REASONS or err_msg:
            stopping_rec["pending_recovery"] = {
                "reason": reason,
                "timestamp": ended_at,
                "external_limit": is_external,
            }

        if err_msg:
            store.save_all(state, structure)
            store.record_issue(
                "open",
                title=f"Session stopped with {'limit/server error' if is_external else 'error'} ({reason})",
                details=err_msg[:500],
                source="hook:Stop",
                category=("external_limit" if is_external else "code"),
                conversation_id=explicit_conv_id,
            )
            state = store.load_state()
            structure = store.load_structure()
        else:
            store.save_all(state, structure)

        has_changes = bool(state.get("recent_files") or state.get("tasks", {}).get("current"))
        if reason != "NO_TOOL_CALL" or has_changes or not state.get("latest_checkpoint"):
            label = (
                f"Auto-checkpoint ({reason})"
                if reason != "NO_TOOL_CALL"
                else "Turn-end verified state"
            )
            store.create_checkpoint(
                label=label,
                termination_reason=reason,
                sync_first=True,
                conversation_id=explicit_conv_id,
                agent_model=stop_model if explicit_conv_id else None,
            )

    return {}
