"""Prism — Spectra'nın çalışma zamanı gözlem aracı (DevKit). Yalnız geliştirmede; derlemelerde dışlanır.

Çekirdek Prism'i bilmez: yalnız `spectra.core.probe` kancalarını yayar. Prism bunları dinler, kurallarla anomaliye çevirir
ve JSON-RPC (127.0.0.1, token'lı) üzerinden CLI/editör eklentisine sunar. Bkz. docs/prism.md."""
from __future__ import annotations

import atexit
import os
from pathlib import Path
from typing import Optional

from spectra.core.probe import PROTOCOL_VERSION
from .engine import Prism
from .server import PrismServer

__all__ = ["attach", "open_ui", "Prism", "PrismServer", "PROTOCOL_VERSION"]


def open_ui(root: Path) -> dict:
    from .ui import spawn_ui_process
    return spawn_ui_process(root)


def attach(app, profile: Optional[str] = None) -> Prism:
    """`app`'e Prism'i bağlar. `app`'ten yalnız `root`, `loop`, `name`, `config`, `mode`, `log` OKUNUR ve hepsi isteğe bağlıdır —
    framework'ün iç yapısı değişse bile Prism çalışmaya devam eder (eksik bilgi yalnız meta veriyi azaltır)."""
    cfg = getattr(app, "config", None)
    get = (lambda k, d=None: cfg.get(k)) if cfg is not None else (lambda k, d=None: d)
    def safe(fn, default=None):
        try: return fn()
        except Exception: return default
    info = {"name": getattr(app, "name", None), "id": safe(lambda: get("app.id")), "version": safe(lambda: get("app.version")),
            "mode": getattr(app, "mode", None), "pid": os.getpid(), "root": str(getattr(app, "root", "."))}
    prof = profile or safe(lambda: get("prism.profile"))
    p = Prism(Path(getattr(app, "root", ".")), info, prof if prof in ("minimal", "balanced", "performance", "deep") else None, getattr(app, "loop", None)).start()
    p.server = PrismServer(p).start()
    atexit.register(p.stop)
    log = getattr(app, "log", print)
    log(f"Prism etkin · profil={p.settings['profile']} · 127.0.0.1:{p.server.port} · izlemek için: spectra prism tail")
    return p
