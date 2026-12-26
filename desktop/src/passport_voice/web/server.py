"""纯标准库本地 HTTP + SSE 服务（优先托管新版 web/dist，支持跨端 CORS）。"""

from __future__ import annotations

import json
import mimetypes
import queue
import re
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from ..app import PassportVoiceApp

FALLBACK_STATIC_DIR = Path(__file__).resolve().parent / "static"
# 优先定位 Monorepo 根目录的 web/dist（兼容 editable 安装与 C:\Users\...\passport-voice\web\dist）
WEB_DIST_DIR = Path(__file__).resolve().parents[4] / "web" / "dist"

ALLOWED_ORIGIN_RE = re.compile(
    r"^https?://(?:127\.0\.0\.1|localhost)(?::\d+)?$|^https://homer1267\.github\.io$"
)


def _resolve_static_root() -> Path:
    if (WEB_DIST_DIR / "index.html").is_file():
        return WEB_DIST_DIR
    return FALLBACK_STATIC_DIR


def _make_handler(app: PassportVoiceApp) -> type[BaseHTTPRequestHandler]:
    class RequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            del format, args

        def _write_cors_headers(self) -> None:
            origin = self.headers.get("Origin", "")
            if origin and ALLOWED_ORIGIN_RE.match(origin):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._write_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_error_json(self, message: str, status: int = HTTPStatus.BAD_REQUEST) -> None:
            self._send_json({"ok": False, "error": message}, status=status)

        def _read_json_body(self) -> dict[str, Any]:
            length_hdr = self.headers.get("Content-Length", "0")
            try:
                length = int(length_hdr)
            except ValueError as exc:
                raise ValueError("Invalid Content-Length") from exc
            if length < 0 or length > 2 * 1024 * 1024:
                raise ValueError("请求体过大")
            if length == 0:
                return {}
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("无效的 JSON 请求体") from exc
            if not isinstance(data, dict):
                raise ValueError("JSON 顶层必须是对象")
            return data

        def _serve_static(self, rel_path: str) -> None:
            root = _resolve_static_root().resolve()
            safe_rel = rel_path.lstrip("/") or "index.html"
            target = (root / safe_rel).resolve()
            if not str(target).startswith(str(root)) or not target.is_file():
                # 兜底：检查旧版 static/
                fallback_target = (FALLBACK_STATIC_DIR.resolve() / safe_rel).resolve()
                if str(fallback_target).startswith(str(FALLBACK_STATIC_DIR.resolve())) and fallback_target.is_file():
                    target = fallback_target
                else:
                    self._send_error_json("Not Found", HTTPStatus.NOT_FOUND)
                    return

            mime, _ = mimetypes.guess_type(str(target))
            if target.suffix == ".js":
                mime = "application/javascript; charset=utf-8"
            elif target.suffix == ".css":
                mime = "text/css; charset=utf-8"
            elif target.suffix == ".html":
                mime = "text/html; charset=utf-8"
            elif target.suffix == ".svg":
                mime = "image/svg+xml"
            body = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self._write_cors_headers()
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _handle_sse(self) -> None:
            self.send_response(HTTPStatus.OK)
            self._write_cors_headers()
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()

            sub = app.events.subscribe()
            try:
                init_msg = json.dumps({"type": "state", "data": app.get_state()}, ensure_ascii=False)
                self.wfile.write(f"data: {init_msg}\n\n".encode("utf-8"))
                self.wfile.flush()
                while True:
                    try:
                        event = sub.get(timeout=15.0)
                        line = json.dumps(event, ensure_ascii=False)
                        self.wfile.write(f"data: {line}\n\n".encode("utf-8"))
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                app.events.unsubscribe(sub)

        def do_OPTIONS(self) -> None:
            self.send_response(HTTPStatus.NO_CONTENT)
            self._write_cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)

            if path == "/api/state":
                self._send_json(app.get_state())
                return
            if path == "/api/events":
                self._handle_sse()
                return
            if path == "/api/config":
                self._send_json(app.config_store.get().to_public_dict())
                return
            if path == "/api/hotwords":
                self._send_json({"hotwords": app.get_hotwords()})
                return
            if path == "/api/history":
                try:
                    limit = int(query.get("limit", ["50"])[0])
                except ValueError:
                    limit = 50
                q = query.get("q", [""])[0]
                records = [r.to_dict() for r in app.history_store.list_recent(limit=limit, query=q)]
                self._send_json({"records": records})
                return
            if path == "/" or path == "/index.html":
                self._serve_static("index.html")
                return
            if path.startswith("/static/"):
                self._serve_static(path[len("/static/") :])
                return
            # 托管 Vite 构建产物（/assets/*, /icon.svg 等）
            self._serve_static(path)

        def do_PUT(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json_body()
                if path == "/api/config":
                    updated = app.update_config(body)
                    self._send_json({"ok": True, "config": updated})
                    return
                if path == "/api/hotwords":
                    updated_hw = app.set_hotwords(body.get("hotwords", []))
                    self._send_json({"ok": True, "hotwords": updated_hw})
                    return
            except Exception as exc:
                self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
                return
            self._send_error_json("Not Found", HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json_body()
                if path == "/api/ble/scan":
                    timeout = float(body.get("timeout", 4.0))
                    devices = app.scan_devices(timeout=max(0.5, min(15.0, timeout)))
                    self._send_json({"ok": True, "devices": devices})
                    return
                if path == "/api/ble/connect":
                    state = app.connect_device(
                        str(body.get("deviceId", "")),
                        body.get("deviceName"),
                    )
                    self._send_json({"ok": True, "state": state})
                    return
                if path == "/api/ble/forget":
                    state = app.forget_device()
                    self._send_json({"ok": True, "state": state})
                    return
                if path == "/api/simulator/toggle":
                    enabled = bool(body.get("enabled", True))
                    state = app.set_simulator_mode(enabled)
                    self._send_json({"ok": True, "state": state})
                    return
                if path == "/api/simulator/ptt":
                    sid = app.simulator_send_ptt(
                        duration_frames=int(body.get("frames", 20)),
                        drop_frames=body.get("dropFrames"),
                    )
                    self._send_json({"ok": True, "sessionId": sid})
                    return
                if path == "/api/simulator/button":
                    app.simulator_send_button(
                        str(body.get("button", "down")),
                        str(body.get("event", "click")),
                    )
                    self._send_json({"ok": True})
                    return
                if path == "/api/mic/start":
                    app.start_local_mic()
                    self._send_json({"ok": True})
                    return
                if path == "/api/mic/stop":
                    result = app.stop_local_mic()
                    self._send_json(result)
                    return
                if path == "/api/optimizer/preview":
                    result = app.preview_optimize(
                        str(body.get("text", "")),
                        preset=body.get("preset"),
                        use_llm=body.get("useLlm"),
                        save_history=bool(body.get("saveHistory", False)),
                    )
                    self._send_json({"ok": True, "result": result})
                    return
                if path == "/api/optimizer/test-llm":
                    result = app.test_llm(body)
                    self._send_json(result)
                    return
                if path == "/api/history/clear":
                    deleted = app.history_store.clear()
                    self._send_json({"ok": True, "deleted": deleted})
                    return
                if path == "/api/capsule/preview":
                    app.preview_capsule()
                    self._send_json({"ok": True})
                    return
                m = re.fullmatch(r"/api/history/(\d+)/inject", path)
                if m:
                    ok = app.inject_history_record(int(m.group(1)))
                    self._send_json({"ok": ok})
                    return
            except Exception as exc:
                self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
                return
            self._send_error_json("Not Found", HTTPStatus.NOT_FOUND)

        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)
            m = re.fullmatch(r"/api/history/(\d+)", parsed.path)
            if m:
                deleted = app.history_store.delete(int(m.group(1)))
                self._send_json({"ok": deleted})
                return
            self._send_error_json("Not Found", HTTPStatus.NOT_FOUND)

    return RequestHandler


class LocalServer:
    """后台线程运行的本地 HTTP 服务封装（默认 127.0.0.1，可选 --host 0.0.0.0 开启局域网跨端访问）。"""

    def __init__(self, app: PassportVoiceApp, port: int = 18923, host: str = "127.0.0.1") -> None:
        self.app = app
        self.host = host
        self.requested_port = int(port)
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = self.requested_port

    @property
    def url(self) -> str:
        shown_host = "127.0.0.1" if self.host == "0.0.0.0" else self.host
        return f"http://{shown_host}:{self.port}"

    def start(self) -> str:
        handler_cls = _make_handler(self.app)
        httpd = ThreadingHTTPServer((self.host, self.requested_port), handler_cls)
        httpd.daemon_threads = True
        self._httpd = httpd
        self.port = int(httpd.server_address[1])
        self._thread = threading.Thread(target=httpd.serve_forever, name="local-http", daemon=True)
        self._thread.start()
        return self.url

    def stop(self) -> None:
        httpd = self._httpd
        self._httpd = None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
