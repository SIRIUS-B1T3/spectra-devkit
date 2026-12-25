"""Süreç metrikleri: bellek (platforma özgü) + CPU (taşınabilir `time.process_time`)."""
from __future__ import annotations

import sys
import time

from ._platform import linux as _linux, macos as _macos, windows as _windows

_BY_PLATFORM = {"win32": _windows, "darwin": _macos}


def _impl():
    return _BY_PLATFORM.get(sys.platform, _linux)             # eşleşmeyen her şey (linux, *bsd) → /proc varsayımı, yoksa None döner


def rss_bytes():
    return _impl().rss_bytes()


def rss_kind() -> str:
    return _impl().KIND


class CpuMeter:
    def __init__(self): self._w, self._c = time.perf_counter(), time.process_time()

    def percent(self) -> float:
        w, c = time.perf_counter(), time.process_time(); dw = max(w - self._w, 1e-9)
        pct = (c - self._c) / dw * 100.0; self._w, self._c = w, c
        return pct
