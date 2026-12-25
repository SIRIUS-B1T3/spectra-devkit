"""`spectra prism …` — çalışan bir `spectra dev --inspect` oturumuna bağlanır."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from .client import PrismClient, PrismError


def _fmt_event(ev: dict) -> str:
    t = time.strftime("%H:%M:%S", time.localtime(ev.get("ts", 0))) + f".{int((ev.get('ts', 0) % 1) * 1000):03d}"
    f = " ".join(f"{k}={round(v, 2) if isinstance(v, float) else v}" for k, v in (ev.get("f") or {}).items() if k != "src" and isinstance(v, (str, int, float, bool)))
    d = f" dur={ev['dur_ms']:.2f}ms" if "dur_ms" in ev else ""
    return f"[{t}] {ev.get('cat')}.{ev.get('name')}{d} {f}".rstrip()


def run(a, root: Path) -> int:
    act = a.action
    if act == "tail":
        return _tail(root, a.events, not a.no_replay)
    if act == "ui":
        from .ui import launch_ui
        return launch_ui(root, browser=bool(getattr(a, "browser", False)), port=int(getattr(a, "port", 0) or 0))
    try: c = PrismClient.from_session(root, "cli")
    except (FileNotFoundError, OSError) as e: print(f"[prism] {e}", file=sys.stderr); return 1
    try:
        if act == "status":
            print(json.dumps({k: v for k, v in c.hello.items() if k != "rules"}, indent=2, ensure_ascii=False))
        elif act == "snapshot":
            print(json.dumps(c.call("prism.snapshot", {"seconds": a.seconds}), ensure_ascii=False, indent=2))
        elif act == "export":
            print(c.call("prism.export", {"path": a.path})["path"])
        elif act == "hooks":
            if a.profile: r = c.call("prism.setProfile", {"profile": a.profile, "persist": a.persist})
            elif a.set is not None: r = c.call("prism.setCategories", {"categories": [x for x in a.set.split(",") if x], "persist": a.persist})
            else: r = c.call("prism.status")
            print(f"profil: {r['profile']}\nkategoriler: {r['categories'] if r['categories'] == 'all' else ', '.join(r['categories'])}")
        elif act == "rules":
            if a.code:
                kw = {k: v for k, v in (("warn", a.warn), ("error", a.error)) if v is not None}
                if a.enable: kw["enabled"] = True
                if a.disable: kw["enabled"] = False
                rules = c.call("prism.setRule", {"code": a.code, "persist": a.persist, **kw})
            else: rules = c.call("prism.rules")
            for r in rules: print(f"{r['code']}  {r['name']:<20} {r['cat']:<8} warn={r['warn']} error={r['error']} {r['unit']} {'' if r['enabled'] else '(kapalı)'}")
    except PrismError as e:
        print(f"[prism] hata {e.code}: {e}", file=sys.stderr); return 1
    finally: c.close()
    return 0


def _tail(root: Path, events: bool, replay: bool) -> int:
    """Canlı akış. Uygulama yeniden başlarsa (dev hot-reload) oturum dosyasını tekrar okuyup yeniden bağlanır."""
    shown = False
    while True:
        try:
            c = PrismClient.from_session(root, "cli-tail")
            c.call("prism.subscribe", {"topics": ["anomaly"] + (["event"] if events else []), "replay": replay and not shown})
            print(f"[prism] bağlandı: {c.hello.get('app', {}).get('name') or '?'} · profil={c.hello['profile']}", flush=True); shown = True
            while True:
                m = c.next_notification(1.0)
                if m is None: continue
                p = m.get("params", {})
                if m.get("method") == "prism.anomaly": print(p["text"] + "\n", flush=True)
                elif m.get("method") == "prism.event":
                    for ev in p["events"]: print(_fmt_event(ev), flush=True)
        except KeyboardInterrupt: return 0
        except (FileNotFoundError, ConnectionError, OSError, TimeoutError, PrismError):
            print("[prism] bağlantı yok/koptu, yeniden deneniyor…", flush=True)
            try: time.sleep(1.0)
            except KeyboardInterrupt: return 0
