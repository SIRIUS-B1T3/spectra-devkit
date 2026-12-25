"""Prism istemcisi (CLI ve testler için). Editör eklentisi aynı protokolü kendi dilinde konuşur."""
from __future__ import annotations

import json
import socket
import time
from collections import deque
from pathlib import Path
from typing import Any, Optional

from spectra.core.probe import PROTOCOL_VERSION


class PrismError(Exception):
    def __init__(self, code: int, message: str, data: Any = None): super().__init__(message); self.code, self.data = code, data


def load_session(root: Path) -> dict:
    p = Path(root) / ".prism" / "session.json"
    try: return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError): raise FileNotFoundError(f"{p} yok — uygulama `spectra dev --inspect` ile çalışıyor mu?")


class PrismClient:
    def __init__(self, host: str, port: int, token: str, name: str = "client", protocol=(1, PROTOCOL_VERSION), timeout: float = 5.0):
        self.sock = socket.create_connection((host, port), timeout=timeout); self.sock.settimeout(timeout)
        self._buf = b""; self._id = 0; self.pending: deque = deque()
        self.hello = self.call("prism.hello", {"token": token, "client": {"name": name}, "protocol": {"min": protocol[0], "max": protocol[1]}})

    @classmethod
    def from_session(cls, root: Path, name: str = "cli", **kw) -> "PrismClient":
        s = load_session(root)
        try:
            return cls(s["host"], s["port"], s["token"], name, **kw)
        except ConnectionRefusedError as exc:
            raise ConnectionRefusedError(
                f"oturum dosyası eski ({Path(root) / '.prism' / 'session.json'}) — "
                "uygulama artık çalışmıyor olabilir; yeniden başlatın: spectra dev --inspect"
            ) from exc

    def _read(self, timeout: Optional[float]) -> Optional[dict]:
        self.sock.settimeout(timeout)
        while b"\n" not in self._buf:
            try: chunk = self.sock.recv(65536)
            except socket.timeout: return None
            if not chunk: raise ConnectionError("bağlantı kapandı")
            self._buf += chunk
        line, self._buf = self._buf.split(b"\n", 1)
        return json.loads(line)

    def call(self, method: str, params: Optional[dict] = None, timeout: float = 5.0) -> Any:
        self._id += 1; rid = self._id
        self.sock.sendall((json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}) + "\n").encode("utf-8"))
        end = time.monotonic() + timeout
        while True:
            msg = self._read(max(0.05, end - time.monotonic()))
            if msg is None: raise TimeoutError(f"{method} yanıtı gelmedi")
            if msg.get("id") == rid:
                if "error" in msg: raise PrismError(msg["error"]["code"], msg["error"]["message"], msg["error"].get("data"))
                return msg.get("result")
            self.pending.append(msg)                      # arada gelen bildirim: kaybolmasın

    def next_notification(self, timeout: float = 1.0) -> Optional[dict]:
        if self.pending: return self.pending.popleft()
        return self._read(timeout)

    def close(self) -> None:
        try: self.sock.close()
        except OSError: pass
