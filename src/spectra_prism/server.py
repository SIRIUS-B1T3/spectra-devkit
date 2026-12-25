"""Prism sunucusu: satır-ayrımlı JSON-RPC 2.0, YALNIZ 127.0.0.1, token'lı. Oturum bilgisi `.prism/session.json` içindedir
(port + token); editör eklentisi ve CLI oradan bağlanır. Her istemcinin bildirim kuyruğu SINIRLIDIR: yavaş istemci
uygulamayı da diğer istemcileri de yavaşlatamaz, yalnız kendi bildirimlerini kaybeder (sayılır)."""
from __future__ import annotations

import hmac
import json
import os
import queue
import secrets
import socket
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from spectra.core import probe

SERVER_MIN_PROTOCOL = 1
SERVER_NAME = "prism"
CAPABILITIES = ["anomalies", "events", "snapshot", "export", "rules", "hooks", "format"]
E_UNAUTH, E_BADTOKEN, E_PROTOCOL = -32001, -32002, -32010


class RpcFail(Exception):
    def __init__(self, code: int, message: str, data: Any = None): super().__init__(message); self.code, self.message, self.data = code, message, data


class _Client:
    def __init__(self, sock: socket.socket):
        self.sock = sock; self.authed = False; self.protocol = 0; self.unsubs: list[Callable[[], None]] = []
        self.out: queue.Queue = queue.Queue(maxsize=2000); self.dropped = 0; self.closed = False; self._wlock = threading.Lock()

    def send_now(self, obj: dict) -> None:
        data = (json.dumps(obj, ensure_ascii=False, default=str) + "\n").encode("utf-8")
        with self._wlock: self.sock.sendall(data)

    def push(self, method: str, params: dict) -> None:
        try: self.out.put_nowait({"jsonrpc": "2.0", "method": method, "params": params})
        except queue.Full: self.dropped += 1

    def close(self) -> None:
        self.closed = True
        for u in self.unsubs:
            try: u()
            except Exception: pass
        try: self.sock.close()
        except OSError: pass


class PrismServer:
    def __init__(self, prism, host: str = "127.0.0.1", port: int = 0):
        self.prism = prism; self.host = host; self.token = secrets.token_urlsafe(18)
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM); self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((host, port)); self._sock.listen(8); self.port = self._sock.getsockname()[1]
        self._clients: list[_Client] = []; self._stop = threading.Event()
        self.session_file = prism.dir / "session.json"
        self._methods: dict[str, Callable[[_Client, dict], Any]] = {
            "prism.status": self._status, "prism.setProfile": self._set_profile, "prism.setCategories": self._set_categories,
            "prism.rules": self._rules, "prism.setRule": self._set_rule, "prism.snapshot": self._snapshot, "prism.export": self._export,
            "prism.anomalies": self._anomalies, "prism.subscribe": self._subscribe, "prism.unsubscribe": self._unsubscribe, "prism.format": self._format}

    # ------------------------------------------------------------ yaşam döngüsü
    def start(self) -> "PrismServer":
        threading.Thread(target=self._accept_loop, name="prism-server", daemon=True).start()
        self.session_file.parent.mkdir(parents=True, exist_ok=True)
        info = {"protocol": probe.PROTOCOL_VERSION, "host": self.host, "port": self.port, "token": self.token, "pid": os.getpid(),
                "started": self.prism.started, "session": self.prism.session_id, "app": self.prism.app_info}
        tmp = self.session_file.with_suffix(".tmp"); tmp.write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
        try: os.chmod(tmp, 0o600)                                    # token'ı yalnız kullanıcı okusun (Windows'ta etkisiz olabilir)
        except OSError: pass
        os.replace(tmp, self.session_file)
        return self

    def stop(self) -> None:
        self._stop.set()
        try: self._sock.close()
        except OSError: pass
        for c in list(self._clients): c.close()
        try: self.session_file.unlink()
        except OSError: pass

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try: conn, _ = self._sock.accept()
            except OSError: return
            c = _Client(conn); self._clients.append(c)
            threading.Thread(target=self._reader, args=(c,), name="prism-client", daemon=True).start()
            threading.Thread(target=self._writer, args=(c,), name="prism-writer", daemon=True).start()

    def _writer(self, c: _Client) -> None:
        while not c.closed:
            try: msg = c.out.get(timeout=0.2)
            except queue.Empty: continue
            try: c.send_now(msg)
            except OSError: c.close(); return

    def _reader(self, c: _Client) -> None:
        buf = b""
        try:
            while not c.closed:
                chunk = c.sock.recv(65536)
                if not chunk: break
                buf += chunk
                if len(buf) > 4 * 1024 * 1024: break                 # tek satır 4 MiB'ı aşamaz
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if line.strip(): self._handle(c, line)
        except OSError: pass
        finally:
            c.close()
            if c in self._clients: self._clients.remove(c)

    # ------------------------------------------------------------ RPC
    def _handle(self, c: _Client, line: bytes) -> None:
        try: msg = json.loads(line)
        except ValueError: c.send_now({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}); return
        if not isinstance(msg, dict) or not isinstance(msg.get("method"), str):
            c.send_now({"jsonrpc": "2.0", "id": msg.get("id") if isinstance(msg, dict) else None, "error": {"code": -32600, "message": "Invalid Request"}}); return
        rid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
        notify = "id" not in msg
        try:
            result = self._hello(c, params) if method == "prism.hello" else self._dispatch(c, method, params)
            if not notify: c.send_now({"jsonrpc": "2.0", "id": rid, "result": result})
        except RpcFail as e:
            if not notify:
                err = {"code": e.code, "message": e.message}
                if e.data is not None: err["data"] = e.data
                c.send_now({"jsonrpc": "2.0", "id": rid, "error": err})
        except Exception as e:
            if not notify: c.send_now({"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": f"{type(e).__name__}: {e}"}})

    def _dispatch(self, c: _Client, method: str, params: dict) -> Any:
        if not c.authed: raise RpcFail(E_UNAUTH, "önce prism.hello çağrılmalı")
        fn = self._methods.get(method)
        if fn is None: raise RpcFail(-32601, f"Method not found: {method}", {"available": sorted(self._methods)})
        if not isinstance(params, dict): raise RpcFail(-32602, "params nesne olmalı")
        return fn(c, params)

    def _hello(self, c: _Client, p: dict) -> dict:
        if not hmac.compare_digest(str(p.get("token", "")), self.token): raise RpcFail(E_BADTOKEN, "geçersiz token")
        want = p.get("protocol") or {}
        cmin, cmax = int(want.get("min", 1)), int(want.get("max", probe.PROTOCOL_VERSION))
        chosen = min(cmax, probe.PROTOCOL_VERSION)
        if chosen < max(cmin, SERVER_MIN_PROTOCOL):               # ortak sürüm yok → net hata, sessiz bozulma yok
            raise RpcFail(E_PROTOCOL, "protokol sürümü uyuşmuyor", {"server": {"min": SERVER_MIN_PROTOCOL, "max": probe.PROTOCOL_VERSION}, "client": {"min": cmin, "max": cmax}})
        c.authed = True; c.protocol = chosen
        return {"server": {"name": SERVER_NAME, "protocol": chosen}, "capabilities": CAPABILITIES, "app": self.prism.app_info,
                "session": {"id": self.prism.session_id, "started": self.prism.started}, **self.prism.describe()}

    # ------------------------------------------------------------ yöntemler
    def _status(self, c, p): return self.prism.describe()

    def _set_profile(self, c, p):
        try: self.prism.set_profile(str(p.get("profile")), bool(p.get("persist")))
        except ValueError as e: raise RpcFail(-32602, str(e))
        return self.prism.describe()

    def _set_categories(self, c, p):
        cats = p.get("categories")
        if not isinstance(cats, list): raise RpcFail(-32602, "categories liste olmalı")
        self.prism.set_categories(cats, bool(p.get("persist"))); return self.prism.describe()

    def _rules(self, c, p): return self.prism.describe()["rules"]

    def _set_rule(self, c, p):
        kw = {k: p[k] for k in ("warn", "error", "enabled") if k in p}
        try: self.prism.set_rule(str(p.get("code")), persist=bool(p.get("persist")), **kw)
        except KeyError as e: raise RpcFail(-32602, str(e).strip("'\""))
        return self.prism.describe()["rules"]

    def _snapshot(self, c, p): return self.prism.snapshot(p.get("seconds"), p.get("limit", 2000))

    def _export(self, c, p): return {"path": str(self.prism.export(p.get("path"), reason="manual"))}

    def _anomalies(self, c, p):
        since = int(p.get("since_id", 0))
        return [{"anomaly": a, "text": self._text(a)} for a in list(self.prism.anomalies) if a["id"] > since]

    def _text(self, a: dict) -> str:
        from .diagnostics import format_anomaly
        return format_anomaly(a, self.prism.root)

    def _format(self, c, p):
        a = next((x for x in self.prism.anomalies if x["id"] == p.get("id")), None)
        if a is None: raise RpcFail(-32602, "anomali yok")
        return {"text": self._text(a)}

    def _subscribe(self, c: _Client, p: dict):
        topics = set(p.get("topics") or ["anomaly"])
        if "anomaly" in topics:
            c.unsubs.append(self.prism.subscribe_anomalies(lambda a, text: c.push("prism.anomaly", {"anomaly": a, "text": text})))
            if p.get("replay"):
                for a in list(self.prism.anomalies): c.push("prism.anomaly", {"anomaly": a, "text": self._text(a)})
        if "event" in topics:
            c.unsubs.append(self.prism.subscribe_events(lambda evs: c.push("prism.event", {"events": evs})))
        return {"subscribed": sorted(topics & {"anomaly", "event"})}

    def _unsubscribe(self, c: _Client, p: dict):
        for u in c.unsubs: u()
        c.unsubs.clear(); return {"subscribed": []}
