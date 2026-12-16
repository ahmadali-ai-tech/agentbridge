"""Standalone HTTP dashboard server supporting multiple externally tracked projects."""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
from typing import Any
from urllib.parse import parse_qs, urlparse

SRC_DIR = Path(__file__).resolve().parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from adapters.antigravity.dashboard_html import DASHBOARD_HTML
from adapters.antigravity.mcp_server import handle_tool_call
from continuity_core.store import ContinuityStore
from continuity_core.watcher import WorkspaceWatcher


def create_handler(default_project_root: Path | None, data_root: str | Path | None = None):
    """Create a request handler bound to an optional default workspace and external store."""

    class DashboardHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path in ("/", "/index.html"):
                body = DASHBOARD_HTML.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if parsed.path == "/api/state":
                qs = parse_qs(parsed.query)
                ws = qs.get("workspace", [None])[0]
                if not ws and default_project_root is not None:
                    ws = str(default_project_root)
                res = handle_tool_call(
                    "app_get_dashboard_data",
                    {"workspace_path": ws} if ws else {},
                    data_root=data_root,
                )
                self._send_json(res.get("structuredContent") or {})
                return

            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                self._send_json({"error": "Invalid JSON"}, status=HTTPStatus.BAD_REQUEST)
                return

            if self.path == "/api/action":
                tool = body.get("tool", "")
                args = dict(body.get("arguments") or {})
                if not args.get("workspace_path") and default_project_root is not None and tool not in (
                    "app_select_project",
                    "app_register_project",
                ):
                    args["workspace_path"] = str(default_project_root)
                res = handle_tool_call(tool, args, data_root=data_root)
                payload = res.get("structuredContent") or {}
                status = HTTPStatus.BAD_REQUEST if res.get("isError") else HTTPStatus.OK
                self._send_json(payload, status=status)
                return

            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    return DashboardHandler


def make_dashboard_server(
    project_root: str | Path | None,
    host: str = "127.0.0.1",
    port: int = 8765,
    data_root: str | Path | None = None,
) -> ThreadingHTTPServer:
    root = Path(project_root).resolve() if project_root else None
    handler = create_handler(root, data_root=data_root)
    return ThreadingHTTPServer((host, port), handler)


def serve_dashboard(
    project_root: str | Path | None,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = False,
    data_root: str | Path | None = None,
) -> None:
    if project_root:
        store = ContinuityStore(project_root, data_root=data_root)
        if not store.is_initialized():
            store.initialize_or_sync(source="web_init", set_selected=True)
        else:
            store.registry.select_project(store.project_id)
    watcher = WorkspaceWatcher(interval_seconds=3.0, data_root=data_root, fixed_workspace=project_root)
    watcher.start()
    server = make_dashboard_server(project_root, host=host, port=port, data_root=data_root)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/"
    print(f"AgentBridge Dashboard running at {url}")
    if open_browser:
        import webbrowser

        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        watcher.stop()
        server.server_close()
