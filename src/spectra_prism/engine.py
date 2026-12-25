"""Prism motoru: probe olaylarını toplar → sınırlı kuyruktan ayrı thread'de analiz eder → anomali üretir.

Yakalama yolu (sink) YALNIZ halka tampona ekler ve sınırlı kuyruğa atar; kural değerlendirmesi, biçimleme, diske yazma
ve ağ gönderimi analiz thread'inde yapılır. Kuyruk dolarsa olay ATILIR ve sayılır (`dropped`) — uygulama asla beklemez."""
from __future__ import annotations

import asyncio
import itertools
import json
import linecache
import os
import queue
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Optional

from spectra.core import probe
from . import diagnostics
from .metrics import CpuMeter, rss_bytes, rss_kind
from .ring import Ring
from .rules import Rule, load_rules, save_rules

SCHEMA_VERSION = 1
PROFILES: dict[str, Optional[set[str]]] = {
    "minimal": {"error", "lifecycle"},
    "balanced": {"error", "lifecycle", "ipc", "vfs", "metrics"},
    "performance": {"error", "lifecycle", "ipc", "vfs", "loop", "metrics"},
    "deep": None,                                    # tüm kategoriler (sürücüler/üçüncü taraflar dahil)
}
DEFAULT_SETTINGS: dict[str, Any] = {"schema_version": SCHEMA_VERSION, "profile": "balanced", "categories": None, "buffer_seconds": 60,
                                    "retention": 20, "noise_floor_ms": 10.0, "auto_snapshot": True}
_SENSITIVE = ("token", "password", "passwd", "secret", "apikey", "api_key", "authorization", "cookie")


def migrate_settings(d: Any) -> dict:
    """Eski/eksik/bozuk ayarları geçerli şemaya taşır. Bilinmeyen anahtarlar atılır (ileri uyum), eksikler varsayılanla dolar."""
    d = d if isinstance(d, dict) else {}
    out = {**DEFAULT_SETTINGS, **{k: v for k, v in d.items() if k in DEFAULT_SETTINGS}}
    out["schema_version"] = SCHEMA_VERSION
    if out["profile"] not in PROFILES and out["profile"] != "custom": out["profile"] = DEFAULT_SETTINGS["profile"]
    return out


def load_settings(d: Path) -> dict:
    try: return migrate_settings(json.loads((d / "settings.json").read_text(encoding="utf-8")))
    except (OSError, ValueError): return migrate_settings({})


def save_settings(d: Path, s: dict) -> None:
    d.mkdir(parents=True, exist_ok=True)
    (d / "settings.json").write_text(json.dumps(s, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def capture_stack(tid: int, limit: int = 8) -> list[dict]:
    """`tid` thread'inin ŞU ANKİ yığını, en içteki çerçeve önce (probe/prism kendi çerçeveleri atlanır)."""
    fr = sys._current_frames().get(tid); out: list[dict] = []
    while fr is not None and len(out) < limit:
        fn = fr.f_code.co_filename
        if not (fn.endswith(os.sep + "probe.py") or (os.sep + "prism" + os.sep) in fn):
            out.append({"file": fn, "line": fr.f_lineno, "func": fr.f_code.co_name, "code": linecache.getline(fn, fr.f_lineno).strip()[:140]})
        fr = fr.f_back
    return out


def resolve_def_line(file: str, line: int, scan: int = 30) -> int:
    """Dekoratörlü fonksiyonda `co_firstlineno` İLK DEKORATÖRÜ gösterir; tanının `def` satırına düşmesi için ileri tarar.
    Yalnız anomali anında çalışır (sıcak yolda değil)."""
    for i in range(line, line + scan):
        t = linecache.getline(file, i).lstrip()
        if t.startswith(("def ", "async def ")): return i
        if not t.startswith(("@", "#", ")", "\n")) and t and not t.startswith(("*", "\"", "'")) and i > line + 8: break
    return line


class _SpanHook:
    """probe.Span'ın başlangıç/bitişini watchdog'a bildirir (yalnız Prism açıkken takılır)."""
    def __init__(self): self.active: dict[int, Any] = {}
    def start(self, sp): self.active[id(sp)] = sp
    def end(self, sp): self.active.pop(id(sp), None)


class Prism:
    def __init__(self, root: Path, app_info: Optional[dict] = None, profile: Optional[str] = None, loop: Optional[asyncio.AbstractEventLoop] = None):
        self.root = Path(root).resolve(); self.dir = self.root / ".prism"
        self.app_info = app_info or {}; self.loop = loop
        self.settings = load_settings(self.dir)
        if profile:
            self.settings["profile"] = profile if profile in PROFILES else self.settings["profile"]
        self.rules: list[Rule] = load_rules(self.dir / "rules.json")
        self.session_id = time.strftime("%Y%m%d-%H%M%S") + f"-{os.getpid()}"
        self.started = time.time()
        self.ring = Ring(self.settings["buffer_seconds"])
        self.anomalies: deque[dict] = deque(maxlen=500); self._aid = itertools.count(1)
        self._q: queue.Queue = queue.Queue(maxsize=10000); self.dropped = 0
        self._anomaly_subs: list[Callable[[dict, str], None]] = []
        self._event_subs: list[Callable[[list], None]] = []
        self.config_changes: list[dict] = []
        self._hook = _SpanHook(); self._stop = threading.Event(); self._threads: list[threading.Thread] = []
        self._lag_future = None; self._last_snap = 0.0; self._snap_n = 0; self.server = None
        self._index: dict[tuple[str, str], list[Rule]] = {}; self._stall: dict[tuple[str, str], float] = {}
        self._reindex()

    # ------------------------------------------------------------ yaşam döngüsü
    def start(self) -> "Prism":
        self._apply_categories()
        probe.set_span_hook(self._hook); probe.register_sink(self._sink)
        for name, fn in (("analysis", self._analysis_loop), ("watchdog", self._watchdog_loop), ("metrics", self._metrics_loop)):
            t = threading.Thread(target=fn, name=f"prism-{name}", daemon=True); t.start(); self._threads.append(t)
        if self.loop is not None:
            try: self._lag_future = asyncio.run_coroutine_threadsafe(self._lag_task(), self.loop)
            except Exception: self._lag_future = None
        probe.emit("lifecycle", "prism-attached", profile=self.settings["profile"], session=self.session_id)
        return self

    def stop(self) -> None:
        probe.unregister_sink(self._sink); probe.set_span_hook(None); probe.set_categories(None)
        self._stop.set()
        if self._lag_future is not None: self._lag_future.cancel()
        if self.server is not None: self.server.stop()
        if self.anomalies and self.settings["auto_snapshot"]:
            try: self.export(reason="exit")
            except OSError: pass

    # ------------------------------------------------------------ yakalama yolu (sıcak yol: bloke etmez)
    def _sink(self, ev: dict) -> None:
        f = ev.get("f")
        if f:
            for k in f:
                if any(s in k.lower() for s in _SENSITIVE): f[k] = "***"        # üçüncü taraf emit'leri de gizli alan sızdıramasın
        self.ring.append(ev)
        try: self._q.put_nowait(ev)
        except queue.Full: self.dropped += 1

    # ------------------------------------------------------------ yapılandırma
    def _categories(self) -> Optional[set[str]]:
        if self.settings["profile"] == "custom": return set(self.settings["categories"] or [])
        return PROFILES.get(self.settings["profile"], PROFILES["balanced"])

    def _apply_categories(self) -> None:
        probe.set_categories(self._categories())

    def _note_change(self, what: str, value: Any) -> None:
        self.config_changes.append({"ts": time.time(), "what": what, "value": value})      # değişikliğin hangi oturumda geçerli olduğu kayıtlı

    def set_profile(self, profile: str, persist: bool = False) -> None:
        if profile not in PROFILES: raise ValueError(f"bilinmeyen profil: {profile!r} ({', '.join(PROFILES)})")
        self.settings["profile"] = profile; self._apply_categories(); self._note_change("profile", profile)
        if persist: save_settings(self.dir, self.settings)

    def set_categories(self, cats: list[str], persist: bool = False) -> None:
        cats = [str(c) for c in cats]
        self.settings["profile"] = "custom"; self.settings["categories"] = cats; self._apply_categories(); self._note_change("categories", cats)
        if persist: save_settings(self.dir, self.settings)

    def set_rule(self, code: str, warn: Any = ..., error: Any = ..., enabled: Any = ..., persist: bool = False) -> Rule:
        r = next((x for x in self.rules if x.code == code), None)
        if r is None: raise KeyError(f"kural yok: {code}")
        if warn is not ...: r.warn = None if warn is None else float(warn)
        if error is not ...: r.error = None if error is None else float(error)
        if enabled is not ...: r.enabled = bool(enabled)
        self._reindex(); self._note_change("rule", {"code": code, "warn": r.warn, "error": r.error, "enabled": r.enabled})
        if persist: save_rules(self.dir / "rules.json", self.rules)
        return r

    def _reindex(self) -> None:
        self._index = {}; self._stall = {}
        for r in self.rules:
            if not r.enabled: continue
            self._index.setdefault((r.cat, r.event), []).append(r)
            if r.stall and r.metric == "dur_ms":
                thr = r.warn if r.warn is not None else r.error
                if thr is not None: self._stall[(r.cat, r.event)] = min(thr, self._stall.get((r.cat, r.event), thr))

    # ------------------------------------------------------------ abonelik
    def subscribe_anomalies(self, cb: Callable[[dict, str], None]) -> Callable[[], None]:
        self._anomaly_subs.append(cb); return lambda: self._anomaly_subs.remove(cb) if cb in self._anomaly_subs else None

    def subscribe_events(self, cb: Callable[[list], None]) -> Callable[[], None]:
        self._event_subs.append(cb); return lambda: self._event_subs.remove(cb) if cb in self._event_subs else None

    # ------------------------------------------------------------ analiz thread'i
    def _analysis_loop(self) -> None:
        batch: list[dict] = []; last = time.perf_counter()
        while not self._stop.is_set():
            try: ev = self._q.get(timeout=0.1)
            except queue.Empty: ev = None
            try:
                if ev is not None:
                    self._analyze(ev)
                    if self._event_subs: batch.append(ev)
                if batch and (len(batch) >= 50 or time.perf_counter() - last >= 0.1):
                    for cb in tuple(self._event_subs):
                        try: cb(batch)
                        except Exception: pass
                    batch = []; last = time.perf_counter()
            except Exception: pass                                  # analiz hatası uygulamayı ve döngüyü öldürmez

    def _rules_for(self, ev: dict) -> list[Rule]:
        return [*self._index.get((ev.get("cat"), ev.get("name")), ()), *self._index.get((ev.get("cat"), "*"), ())]

    def _analyze(self, ev: dict) -> None:
        for rule in self._rules_for(ev):
            if not rule.applies(ev): continue
            sev = rule.severity(ev)
            if sev is None: continue
            level, v = sev; f = ev.get("f") or {}
            site = ev.get("site"); src = f.get("src")
            if isinstance(src, dict) and "file" in src:
                site = {"file": src["file"], "line": resolve_def_line(src["file"], int(src.get("line", 0))), "func": str(f.get("method") or "")}
            metrics = {"unit": rule.unit}
            if v is not None: metrics.update(value=v, warn=rule.warn, error=rule.error)
            context = {k: val for k, val in list(f.items())[:12] if k != "src" and isinstance(val, (str, int, float, bool))}
            context["thread"] = ev.get("thread")
            notes = [rule.note] if rule.note else []
            if ev.get("cat") == "vfs" and v: notes.append(f"≈{int(v // 16.67)} kare süresi (TAHMİN: süre / 16,67 ms; ölçülmüş kare düşmesi değil)")
            now = time.time(); key = (rule.code, site["file"] if site else None, site["line"] if site else None)
            prev = next((a for a in reversed(self.anomalies) if (a["code"], a["site"]["file"] if a["site"] else None, a["site"]["line"] if a["site"] else None) == key
                         and now - a["ts"] < 2.0), None)
            if prev is not None:                                    # aynı yerde tekrar: yeni kayıt yerine say (gürültü/taşma önlenir)
                prev["count"] += 1; prev["ts"] = now
                if v is not None and v > prev.get("max", 0): prev["max"] = v; prev["metrics"].update(value=v)
                a = prev
            else:
                a = {"id": next(self._aid), "ts": now, "session": self.session_id, "code": rule.code, "name": rule.name, "severity": level, "cat": rule.cat,
                     "event": ev.get("name"), "site": site, "metrics": metrics, "context": context, "stack": ev.get("stack"), "notes": notes,
                     "count": 1, "max": v or 0.0, "snapshot": None}
                self.anomalies.append(a)
                if rule.snapshot and self.settings["auto_snapshot"] and time.time() - self._last_snap > 10:
                    try: a["snapshot"] = str(self.export(reason=rule.code))
                    except OSError: pass
            text = diagnostics.format_anomaly(a, self.root)
            for cb in tuple(self._anomaly_subs):
                try: cb(a, text)
                except Exception: pass

    # ------------------------------------------------------------ watchdog / örnekleyiciler
    def _watchdog_loop(self) -> None:
        while not self._stop.wait(0.005):
            if not self._hook.active: continue
            now = time.perf_counter()
            for sp in list(self._hook.active.values()):
                thr = self._stall.get((sp.cat, sp.name))
                if thr is not None and sp.stack is None and sp.t0 and (now - sp.t0) * 1000.0 > thr:
                    sp.stack = capture_stack(sp.tid)                # ŞU AN bloke olduğu gerçek satır

    def _metrics_loop(self) -> None:
        cpu = CpuMeter()
        while not self._stop.wait(1.0):
            if not probe.wants("metrics"): cpu.percent(); continue
            rss = rss_bytes()
            probe.emit("metrics", "process", rss_mb=round(rss / 2**20, 2) if rss else None, rss_kind=rss_kind(),
                       cpu_pct=round(cpu.percent(), 1), threads=threading.active_count())

    async def _lag_task(self) -> None:
        interval = 0.05
        while True:
            if not probe.wants("loop"): await asyncio.sleep(0.5); continue
            t = time.perf_counter(); await asyncio.sleep(interval)
            lag = (time.perf_counter() - t - interval) * 1000.0
            if lag >= self.settings["noise_floor_ms"]: probe.emit("loop", "lag", lag_ms=lag)

    # ------------------------------------------------------------ anlık görüntü / döküm
    def snapshot(self, seconds: Optional[float] = None, limit: Optional[int] = 2000) -> dict:
        return {"schema_version": SCHEMA_VERSION, "protocol": probe.PROTOCOL_VERSION,
                "session": {"id": self.session_id, "started": self.started, "pid": os.getpid(), "app": self.app_info,
                            "profile": self.settings["profile"], "categories": sorted(self._categories()) if self._categories() is not None else "all",
                            "config_changes": list(self.config_changes)},
                "events": self.ring.window(seconds, limit), "anomalies": list(self.anomalies), "dropped": self.dropped}

    def export(self, path: Optional[str] = None, reason: str = "manual") -> Path:
        self._last_snap = time.time(); self._snap_n += 1
        out = Path(path) if path else self.dir / "sessions" / f"{self.session_id}-{self._snap_n:02d}-{reason}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(self.snapshot(limit=None), ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        if not path: self._prune()
        return out

    def _prune(self) -> None:
        d = self.dir / "sessions"
        files = sorted(d.glob("*.json"), key=lambda p: p.stat().st_mtime)
        for p in files[:max(0, len(files) - int(self.settings["retention"]))]:
            try: p.unlink()
            except OSError: pass

    def describe(self) -> dict:
        cats = self._categories()
        return {"profile": self.settings["profile"], "categories": "all" if cats is None else sorted(cats), "buffer_seconds": self.settings["buffer_seconds"],
                "events_buffered": len(self.ring), "anomalies": len(self.anomalies), "dropped": self.dropped,
                "rules": [{"code": r.code, "name": r.name, "cat": r.cat, "warn": r.warn, "error": r.error, "enabled": r.enabled, "unit": r.unit} for r in self.rules],
                "session": self.session_id}
