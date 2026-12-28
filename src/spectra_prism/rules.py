"""Anomali kuralları. Eşikler VARSAYILANDIR ve projeye göre değiştirilir (`.prism/rules.json`, `prism.setRule`) —
60 FPS kare bütçesi (16,6 ms) her uygulama için doğru bir SLA değildir, bu yüzden hiçbir eşik koda gömülü değildir."""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Optional

SCHEMA_VERSION = 1


@dataclass
class Rule:
    code: str                      # kararlı kimlik (P0101 …); kullanıcı kuralları U ile başlar
    name: str
    cat: str
    event: str                     # olay adı veya "*"
    metric: str = "dur_ms"         # "dur_ms" | "f.<alan>"
    warn: Optional[float] = None
    error: Optional[float] = None
    always: Optional[str] = None   # eşiksiz: olay oluştuğunda bu önemle bildir ("error"/"warning")
    unit: str = "ms"
    enabled: bool = True
    match: dict = field(default_factory=dict)     # f alanlarının eşitlik koşulu (şartlı takip noktası)
    exclude: dict = field(default_factory=dict)   # f alanları bu değerlerden biriyse kural atlanır (ör. etkileşimli diyaloglar)
    snapshot: bool = False         # tetiklenince oturumu otomatik diske dök
    stall: bool = False            # eşik aşılırken watchdog yığını örneklesin (gerçek bloke satırını bulur)
    note: str = ""

    def applies(self, ev: dict) -> bool:
        if self.cat != ev.get("cat") or (self.event != "*" and self.event != ev.get("name")): return False
        f = ev.get("f") or {}
        if any(f.get(k) in vals for k, vals in self.exclude.items()): return False
        return all(f.get(k) == v for k, v in self.match.items())

    def value(self, ev: dict) -> Optional[float]:
        v = ev.get("dur_ms") if self.metric == "dur_ms" else (ev.get("f") or {}).get(self.metric[2:]) if self.metric.startswith("f.") else None
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    def severity(self, ev: dict) -> Optional[tuple[str, Optional[float]]]:
        if not self.enabled: return None
        if self.always: return (self.always, None)
        v = self.value(ev)
        if v is None: return None                                   # alan yok (framework sürümü farkı) → sessizce atla
        if self.error is not None and v > self.error: return ("error", v)
        if self.warn is not None and v > self.warn: return ("warning", v)
        return None


DEFAULT_RULES = [
    Rule("P0101", "VFS_SLOW_RESOURCE", "vfs", "resource", warn=16.6, error=50.0, stall=True,
         note="res:// isteği GUI thread'inde işlenir; bu süre boyunca arayüz donar."),
    Rule("P0201", "IPC_SLOW_HANDLER", "ipc", "call", metric="f.run_ms", warn=100.0, error=500.0,
         exclude={"method": ["system.pick_file", "system.pick_files", "system.pick_folder", "system.save_file", "system.alert", "system.confirm"]},
         note="Komut gövdesi yavaş. Senkron komutlar thread havuzunda çalışır (arayüzü bloke etmez); async komutlarda olay döngüsünü bloke eder."),
    Rule("P0202", "IPC_QUEUE_WAIT", "ipc", "call", metric="f.queue_ms", warn=20.0, error=100.0,
         note="Komut thread havuzunda sıra bekledi: havuz doygun (yavaş komutlar yeni çağrıları tıkıyor)."),
    Rule("P0301", "UNHANDLED_ERROR", "error", "exception", always="error", note="Komutta yakalanmamış istisna / geçersiz parametre."),
    Rule("P0302", "UI_EXCEPTION", "error", "ui-exception", always="error",
         note="Arayüzde (JavaScript/WebView) yakalanmamış hata veya reddedilen Promise."),
    Rule("P0401", "LOOP_LAG", "loop", "lag", metric="f.lag_ms", warn=35.0, error=100.0,
         note="asyncio olay döngüsü geciktirildi: async bir komut/arka plan görevi döngüyü bloke ediyor."),
    Rule("P0501", "MEMORY_HIGH", "metrics", "process", metric="f.rss_mb", unit="MB", enabled=False,
         note="Varsayılan KAPALI: uygulamanıza uygun bir sınır belirleyip etkinleştirin (warn/error)."),
]


def load_rules(path: Path) -> list[Rule]:
    """Varsayılanlar + `rules.json`: aynı `code` varsa alan bazında EZER, yeni `code` kullanıcı kuralı olur. Bozuk dosya → varsayılanlar."""
    rules = [Rule(**asdict(r)) for r in DEFAULT_RULES]
    try: data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError): return rules
    if not isinstance(data, dict): return rules
    by = {r.code: r for r in rules}
    for o in data.get("rules", []):
        if not isinstance(o, dict) or "code" not in o: continue
        known = {k: v for k, v in o.items() if k in Rule.__dataclass_fields__}       # bilinmeyen alanlar yok sayılır (ileri uyum)
        if o["code"] in by:
            for k, v in known.items(): setattr(by[o["code"]], k, v)
        else:
            try: rules.append(Rule(**{"name": str(o["code"]), "cat": "", "event": "*", **known}))      # cat verilmezse hiçbir olayla eşleşmez
            except TypeError: continue
    return rules


def save_rules(path: Path, rules: list[Rule]) -> None:
    """Yalnız varsayılandan FARKLI olan alanlar yazılır (varsayılanlar framework güncellenince iyileşebilsin)."""
    base = {r.code: asdict(r) for r in DEFAULT_RULES}; out = []
    for r in rules:
        d = asdict(r)
        if r.code in base: diff = {k: v for k, v in d.items() if v != base[r.code][k]}; (out.append({"code": r.code, **diff}) if diff else None)
        else: out.append(d)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema_version": SCHEMA_VERSION, "rules": out}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
