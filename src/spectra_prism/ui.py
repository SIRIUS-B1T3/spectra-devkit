"""Bağımsız Prism Görsel Paneli (`spectra prism ui`) — 127.0.0.1 HTTP+SSE köprüsü + native pencere/tarayıcı."""
from __future__ import annotations

import http.server
import json
import os
import queue
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Optional

from .client import PrismClient, PrismError

ALLOWED_RPC_METHODS = frozenset({
    "prism.status",
    "prism.rules",
    "prism.setRule",
    "prism.setProfile",
    "prism.setCategories",
    "prism.snapshot",
    "prism.export",
    "prism.anomalies",
})

PANEL_HTML_PATH = Path(__file__).resolve().parent / "ui_assets" / "panel.html"


class PrismUIServer:
    """`127.0.0.1` üzerinde çalışan hafif HTTP + SSE köprüsü.

    `panel.html` arayüzünü sunar ve tarayıcı/webview ile çalışan `PrismServer` arasında
    güvenli (yalnız izinli okuma/ayar RPC'leri) köprü kurar.
    """

    def __init__(self, root: Path, host: str = "127.0.0.1", port: int = 0):
        self.root = Path(root)
        self.host = host
        self._stop = threading.Event()
        self._subs: list[queue.Queue] = []
        self._sub_lock = threading.Lock()
        self._panel_bytes = PANEL_HTML_PATH.read_bytes()
        srv_ref = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path in ("/", "/index.html"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(srv_ref._panel_bytes)))
                    self.end_headers()
                    self.wfile.write(srv_ref._panel_bytes)
                    return

                if self.path == "/api/stream":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "keep-alive")
                    self.end_headers()
                    q: queue.Queue = queue.Queue(maxsize=500)
                    with srv_ref._sub_lock:
                        srv_ref._subs.append(q)
                    try:
                        # İlk bağlantı anında mevcut durum + kurallar
                        srv_ref._push_initial(q)
                        while not srv_ref._stop.is_set():
                            try:
                                item = q.get(timeout=0.5)
                            except queue.Empty:
                                self.wfile.write(b": ping\n\n")
                                self.wfile.flush()
                                continue
                            payload = f"data: {json.dumps(item, ensure_ascii=False, default=str)}\n\n".encode("utf-8")
                            self.wfile.write(payload)
                            self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass
                    finally:
                        with srv_ref._sub_lock:
                            if q in srv_ref._subs:
                                srv_ref._subs.remove(q)
                    return

                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                if self.path != "/api/rpc":
                    self.send_response(404)
                    self.end_headers()
                    return
                length = int(self.headers.get("Content-Length") or "0")
                if length > 1024 * 1024:
                    self._json(413, {"error": "istek çok büyük"})
                    return
                try:
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                    method = body.get("method")
                    params = body.get("params") or {}
                except Exception as exc:
                    self._json(400, {"error": f"geçersiz JSON: {exc}"})
                    return
                if method not in ALLOWED_RPC_METHODS:
                    self._json(403, {"error": f"izin verilmeyen RPC metodu: {method!r}"})
                    return
                try:
                    c = PrismClient.from_session(srv_ref.root, "prism-ui-rpc")
                    try:
                        res = c.call(method, params)
                    finally:
                        c.close()
                    self._json(200, {"result": res})
                except (FileNotFoundError, OSError, PrismError, TimeoutError) as exc:
                    self._json(502, {"error": str(exc)})

            def _json(self, code: int, obj: dict[str, Any]) -> None:
                raw = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer((host, port), Handler)
        self.port = self.httpd.server_address[1]
        self.url = f"http://{self.host}:{self.port}/"

    def _broadcast(self, obj: dict[str, Any]) -> None:
        with self._sub_lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(obj)
            except queue.Full:
                pass

    def _push_initial(self, q: queue.Queue) -> None:
        try:
            c = PrismClient.from_session(self.root, "prism-ui-init")
            try:
                q.put_nowait({"type": "status", "data": c.call("prism.status")})
                q.put_nowait({"type": "rules", "data": c.call("prism.rules")})
                snap = c.call("prism.snapshot", {"seconds": 60}) or {}
                if snap.get("events"):
                    q.put_nowait({"type": "events", "data": snap["events"]})
                for item in c.call("prism.anomalies") or []:
                    q.put_nowait({"type": "anomaly", "data": item})
            finally:
                c.close()
        except Exception as exc:
            try:
                q.put_nowait({"type": "disconnected", "reason": str(exc)})
            except queue.Full:
                pass

    def _bridge_loop(self) -> None:
        while not self._stop.is_set():
            try:
                c = PrismClient.from_session(self.root, "prism-ui-stream")
                try:
                    c.call("prism.subscribe", {"topics": ["anomaly", "event"], "replay": True})
                    self._broadcast({"type": "status", "data": c.call("prism.status")})
                    self._broadcast({"type": "rules", "data": c.call("prism.rules")})
                    while not self._stop.is_set():
                        m = c.next_notification(0.5)
                        if m is None:
                            continue
                        meth = m.get("method")
                        p = m.get("params") or {}
                        if meth == "prism.anomaly":
                            self._broadcast({"type": "anomaly", "data": p})
                        elif meth == "prism.event":
                            self._broadcast({"type": "events", "data": p.get("events") or []})
                finally:
                    c.close()
            except Exception:
                self._broadcast({"type": "disconnected", "reason": "Oturum bekleniyor…"})
                self._stop.wait(1.0)

    def start(self) -> "PrismUIServer":
        threading.Thread(target=self.httpd.serve_forever, name="prism-ui-http", daemon=True).start()
        threading.Thread(target=self._bridge_loop, name="prism-ui-bridge", daemon=True).start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self.httpd.shutdown()
        self.httpd.server_close()


_ui_proc: Optional[subprocess.Popen] = None
_ui_lock = threading.Lock()


def spawn_ui_process(root: Path) -> dict[str, Any]:
    """Prism görsel panelini ayrı bir Spectra uygulaması sürecinde açar (zaten açıksa tekrar açmaz)."""
    global _ui_proc
    with _ui_lock:
        if _ui_proc is not None and _ui_proc.poll() is None:
            return {"opened": False, "already_running": True, "pid": _ui_proc.pid}
        env = dict(os.environ)
        env.pop("FW_INSPECT", None)
        env["FW_MODE"] = "dev"
        _ui_proc = subprocess.Popen(
            [sys.executable, "-m", "spectra.cli", "prism", "--path", str(Path(root).resolve()), "ui"],
            env=env,
        )
        return {"opened": True, "already_running": False, "pid": _ui_proc.pid}


def launch_ui(root: Path, *, browser: bool = False, port: int = 0) -> int:
    """Prism görsel panelini gerçek bir Spectra uygulaması olarak başlatır (`--browser` ile tarayıcı)."""
    srv = PrismUIServer(root, port=port).start()
    print(f"[prism-ui] {srv.url}  (çıkış: Ctrl+C)", flush=True)
    try:
        if not browser:
            try:
                from spectra import App
                from spectra.core.config import Config

                prev_inspect = os.environ.pop("FW_INSPECT", None)
                prev_dev_url = os.environ.get("FW_DEV_URL")
                os.environ["FW_MODE"] = "dev"
                os.environ["FW_DEV_URL"] = srv.url
                try:
                    cfg = Config({
                        "app": {"id": "com.sirius.spectra.prism", "name": "Spectra Prism", "version": "0.1.0"},
                        "window": {
                            "title": "Spectra Prism — Canlı Teşhis Paneli",
                            "width": 1140,
                            "height": 740,
                            "min_width": 760,
                            "min_height": 480,
                            "center": True,
                        },
                        "frontend": {
                            "dir": "ui_assets",
                            "dev_url": srv.url,
                            "types_out": None,
                            "resources_ts_out": None,
                        },
                        "security": {"allow_origins": [srv.url.rstrip("/")]},
                    })
                    app = App(name="Spectra Prism", root=PANEL_HTML_PATH.parent.parent)
                    app.config = cfg
                    return int(app.run() or 0)
                finally:
                    if prev_inspect is not None:
                        os.environ["FW_INSPECT"] = prev_inspect
                    if prev_dev_url is None:
                        os.environ.pop("FW_DEV_URL", None)
                    else:
                        os.environ["FW_DEV_URL"] = prev_dev_url
            except Exception as exc:
                print(f"[prism-ui] native Spectra penceresi açılamadı ({exc}); tarayıcıya düşülüyor…", flush=True)

        webbrowser.open(srv.url)
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        return 0
    finally:
        srv.stop()


__all__ = ["ALLOWED_RPC_METHODS", "PANEL_HTML_PATH", "PrismUIServer", "launch_ui", "spawn_ui_process"]
