"""Sürüm ve bağımlılık tutarlılığını doğrular:
pyproject.toml == src/spectra_prism/tool.json == vscode/package.json (ve varsa etiket),
ayrıca pyproject.toml içindeki `spectra` bağımlılık aralığı == tool.json::requires_spectra.
"""
from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _extract_spectra_dep(deps: list[str]) -> str:
    # "spectra-devkit" gibi önekleri "spectra" bağımlılığı sanmamak için tam ad eşleştirir
    pat = re.compile(r"^spectra\s*([<>=!~^].+)$")
    for d in deps:
        m = pat.match(d.strip())
        if m:
            return m.group(1).strip()
    raise SystemExit("pyproject.toml dependencies içinde 'spectra' sürüm aralığı bulunamadı")


def main(argv: list[str]) -> int:
    py = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    py_ver = py["project"]["version"]
    py_req = _extract_spectra_dep(py["project"].get("dependencies", []))

    tool = json.loads((ROOT / "src" / "spectra_prism" / "tool.json").read_text(encoding="utf-8"))
    tool_ver = tool["version"]
    tool_req = tool["requires_spectra"]

    vs = json.loads((ROOT / "vscode" / "package.json").read_text(encoding="utf-8"))
    vs_ver = vs["version"]

    errors: list[str] = []
    if not (py_ver == tool_ver == vs_ver):
        errors.append(f"sürüm uyuşmazlığı: pyproject={py_ver}, tool.json={tool_ver}, vscode={vs_ver}")
    if py_req != tool_req:
        errors.append(f"requires_spectra uyuşmazlığı: pyproject={py_req!r}, tool.json={tool_req!r}")
    if argv:
        tag = argv[0].lstrip("v")
        if tag != py_ver:
            errors.append(f"etiket uyuşmazlığı: tag={argv[0]!r}, sürüm={py_ver!r}")

    if errors:
        for e in errors:
            print("HATA:", e, file=sys.stderr)
        return 1
    print(f"OK: spectra-devkit {py_ver} (requires_spectra={tool_req})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
