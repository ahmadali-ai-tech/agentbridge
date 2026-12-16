"""Lightweight background filesystem polling watcher for independent change capture."""

from __future__ import annotations

from pathlib import Path
import threading

from .store import ContinuityStore, ProjectRegistry


class WorkspaceWatcher:
    """Periodically triggers incremental sync on the selected or fixed project workspace."""

    def __init__(
        self,
        *,
        interval_seconds: float = 3.0,
        data_root: str | Path | None = None,
        fixed_workspace: str | Path | None = None,
    ) -> None:
        self.interval_seconds = interval_seconds
        self.data_root = data_root
        self.fixed_workspace = Path(fixed_workspace).resolve() if fixed_workspace else None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def run_once(self) -> bool:
        """Perform incremental sync on the fixed workspace or recently active workspaces without changing selection."""
        if self.fixed_workspace is not None:
            targets = [self.fixed_workspace]
        else:
            targets = ProjectRegistry(self.data_root).get_recent_project_roots(limit=4)

        synced_any = False
        for target in targets:
            if not target.exists():
                continue
            try:
                store = ContinuityStore(target, data_root=self.data_root)
                store.initialize_or_sync(
                    source="filesystem_watcher",
                    probe_git_repo=True,
                    set_selected=False,
                    skip_save_if_unchanged=True,
                )
                synced_any = True
            except Exception:
                # One busy or inaccessible workspace must not block watching others
                continue
        return synced_any

    def _loop(self) -> None:
        while not self._stop_event.wait(self.interval_seconds):
            try:
                self.run_once()
            except Exception:
                # Background watcher must never crash host server process
                pass

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="continuity-fs-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
