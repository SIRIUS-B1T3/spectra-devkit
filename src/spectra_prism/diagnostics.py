"""Anomali → derleyici biçimli metin. YALNIZ ÖLÇÜLEN gerçekler yazılır: süre, eşik, aşım, gerçek kaynak satırı ve (varsa)
watchdog'un örneklediği yığın. İşletim sistemi süreç durumu ('D' uykusu), 'düşen kare sayısı' gibi ölçülemeyen şeyler
UYDURULMAZ; kare tahmini yalnız süre/kare-bütçesi hesabıdır ve 'tahmin' diye etiketlenir."""
from __future__ import annotations

import linecache
from pathlib import Path
from typing import Optional

SEV = {"error": "error", "warning": "warning"}


def short_path(file: str, root: Optional[Path]) -> str:
    p = Path(file)
    try:
        if root is not None: return p.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError): pass
    parts = p.parts
    for marker in ("spectra", "backend", "plugins"):
        if marker in parts: return "/".join(parts[parts.index(marker):])
    return "/".join(parts[-3:])


def _src(file: str, line: int) -> str:
    return linecache.getline(file, line).rstrip("\n").rstrip()


def _fmt(v) -> str:
    return f"{v:.2f}" if isinstance(v, float) else str(v)


def format_anomaly(a: dict, root: Optional[Path] = None) -> str:
    out = [f"{SEV.get(a['severity'], a['severity'])}[{a['code']}]: {a['name']}"]
    site = a.get("site")
    if site:
        loc = short_path(site["file"], root)
        out.append(f"  --> {loc}:{site['line']}" + (f" ({site['func']})" if site.get("func") else ""))
        text = _src(site["file"], site["line"])
        if text.strip():
            ln = str(site["line"]); pad = " " * len(ln)
            lead = len(text) - len(text.lstrip())
            out += [f"{pad} |", f"{ln} | {text}", f"{pad} | {' ' * lead}{'^' * max(1, len(text.strip()))}"]
    for fr in (a.get("stack") or [])[:4]:
        mark = "blocked-at" if fr is a["stack"][0] else "           "
        out.append(f"   = {mark} {short_path(fr['file'], root)}:{fr['line']} in {fr['func']}" + (f"   {fr['code']}" if fr.get("code") else ""))
    m = a.get("metrics") or {}
    if "value" in m:
        unit = m.get("unit", "ms"); parts = [f"value={_fmt(m['value'])}{unit}"]
        if m.get("warn") is not None: parts.append(f"warn={_fmt(m['warn'])}{unit}")
        if m.get("error") is not None: parts.append(f"error={_fmt(m['error'])}{unit}")
        lim = m.get("error") if a["severity"] == "error" and m.get("error") is not None else m.get("warn")
        if lim is not None: parts.append(f"over=+{_fmt(m['value'] - lim)}{unit}")
        out.append("   = metrics: " + " | ".join(parts))
    ctx = a.get("context") or {}
    if ctx: out.append("   = context: " + " | ".join(f"{k}={_fmt(v)}" for k, v in ctx.items() if v is not None))
    for n in a.get("notes") or []: out.append(f"   = note: {n}")
    if a.get("count", 1) > 1: out.append(f"   = repeated: {a['count']}x (max {_fmt(a.get('max', 0))}{(m or {}).get('unit', 'ms')})")
    if a.get("snapshot"): out.append(f"   = snapshot: {a['snapshot']}")
    return "\n".join(out)
