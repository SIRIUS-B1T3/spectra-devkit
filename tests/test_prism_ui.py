"""Prism Görsel Paneli (`spectra prism ui`) HTTP+SSE köprüsü ve güvenlik testleri."""
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"

DEVKIT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = DEVKIT_ROOT / "src"
CORE_ROOT = Path(os.environ.get("SPECTRA_CORE") or (DEVKIT_ROOT.parent / "spectra")).resolve()
for _p in (str(SRC_ROOT), str(CORE_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from spectra.core import probe
from spectra_prism import Prism, PrismServer
from spectra_prism.ui import PANEL_HTML_PATH, PrismUIServer


class PrismUIServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.prism = Prism(self.tmp, {"name": "ui-demo"}, "balanced").start()
        self.prism.server = PrismServer(self.prism).start()
        self.ui = PrismUIServer(self.tmp).start()

    def tearDown(self):
        self.ui.stop()
        self.prism.stop()
        probe._sinks.clear()
        probe.ENABLED = False
        probe.set_categories(None)
        probe.set_span_hook(None)

    def _rpc(self, method: str, params: dict | None = None):
        data = json.dumps({"method": method, "params": params or {}}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.ui.url}api/rpc",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read().decode("utf-8"))

    def test_serves_panel_html_and_vscode_copy_is_in_sync(self):
        with urllib.request.urlopen(self.ui.url, timeout=5) as r:
            self.assertEqual(r.status, 200)
            html = r.read().decode("utf-8")
        self.assertIn("Spectra Prism", html)
        self.assertIn("timeline", html)
        self.assertIn("watchList", html)
        self.assertIn("hooksGrid", html)
        self.assertIn("rulesBody", html)

        vscode_copy = DEVKIT_ROOT / "vscode" / "media" / "prismPanel.html"
        self.assertEqual(vscode_copy.read_bytes(), PANEL_HTML_PATH.read_bytes())

    def test_rpc_proxy_status_profile_hooks_rules(self):
        code, body = self._rpc("prism.status")
        self.assertEqual(code, 200)
        self.assertEqual(body["result"]["profile"], "balanced")

        code, body = self._rpc("prism.setProfile", {"profile": "deep"})
        self.assertEqual(code, 200)
        self.assertEqual(body["result"]["profile"], "deep")

        code, body = self._rpc("prism.setCategories", {"categories": ["vfs", "ipc"]})
        self.assertEqual(code, 200)
        self.assertEqual(sorted(body["result"]["categories"]), ["ipc", "vfs"])

        code, body = self._rpc("prism.setRule", {"code": "P0101", "warn": 12.5})
        self.assertEqual(code, 200)
        p0101 = next(r for r in body["result"] if r["code"] == "P0101")
        self.assertEqual(p0101["warn"], 12.5)

    def test_rpc_proxy_rejects_disallowed_method(self):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self._rpc("prism.evilMethod")
        self.assertEqual(cm.exception.code, 403)

    def test_sse_stream_delivers_initial_and_live_anomaly(self):
        self.prism.set_rule("P0101", warn=1.0, error=5000.0)
        got_types: list[str] = []
        with urllib.request.urlopen(f"{self.ui.url}api/stream", timeout=5) as resp:
            # İlk status + rules gelsin
            for _ in range(10):
                line = resp.readline().decode("utf-8").strip()
                if line.startswith("data: "):
                    msg = json.loads(line[6:])
                    got_types.append(msg["type"])
                    if "status" in got_types and "rules" in got_types:
                        break
            # Canlı yavaş VFS span tetikle
            with probe.span("vfs", "resource", url="app://localhost/slow.bin"):
                time.sleep(0.01)
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and "anomaly" not in got_types:
                line = resp.readline().decode("utf-8").strip()
                if line.startswith("data: "):
                    msg = json.loads(line[6:])
                    got_types.append(msg["type"])
        self.assertIn("status", got_types)
        self.assertIn("rules", got_types)
        self.assertIn("anomaly", got_types)

    def test_p0201_excludes_interactive_system_dialogs(self):
        from spectra_prism.rules import DEFAULT_RULES
        p0201 = next(r for r in DEFAULT_RULES if r.code == "P0201")
        ev_dialog = {"cat": "ipc", "name": "call", "f": {"method": "system.pick_file", "run_ms": 2500.0}}
        ev_slow = {"cat": "ipc", "name": "call", "f": {"method": "slow_task", "run_ms": 250.0}}
        self.assertFalse(p0201.applies(ev_dialog))
        self.assertTrue(p0201.applies(ev_slow))

    def test_balanced_profile_streams_metrics_over_sse(self):
        # balanced profili artık metrics içerir; 1 Hz CPU/RAM örneği SSE'ye düşmeli
        got_metrics = False
        with urllib.request.urlopen(f"{self.ui.url}api/stream", timeout=5) as resp:
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not got_metrics:
                line = resp.readline().decode("utf-8").strip()
                if line.startswith("data: "):
                    msg = json.loads(line[6:])
                    if msg.get("type") == "events":
                        for ev in msg.get("data") or []:
                            if ev.get("cat") == "metrics" and "cpu_pct" in (ev.get("f") or {}):
                                got_metrics = True
                                break
        self.assertTrue(got_metrics, "balanced profilinde metrics (CPU/RAM) SSE akışına düşmedi")


if __name__ == "__main__":
    unittest.main()
