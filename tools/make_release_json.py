"""DevKit sürüm yayını için release.json üretir."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main(argv: list[str]) -> int:
    out = Path(argv[0]) if argv else ROOT / "dist" / "release.json"
    tool = json.loads((ROOT / "src" / "spectra_prism" / "tool.json").read_text(encoding="utf-8"))
    data = {
        "schema_version": 1,
        "name": "spectra-devkit",
        "version": tool["version"],
        "tools": [tool],
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
