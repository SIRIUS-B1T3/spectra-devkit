"""Prism (DevKit): probe sözleşmesi, kurallar, tanı biçimi, motor, sunucu protokolü, router entegrasyonu."""
import argparse
import asyncio
import contextlib
import io
import json
import os
import queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

DEVKIT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = DEVKIT_ROOT / "src"
CORE_ROOT = Path(os.environ.get("SPECTRA_CORE") or (DEVKIT_ROOT.parent / "spectra")).resolve()
for _p in (str(SRC_ROOT), str(CORE_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
os.environ.setdefault("FW_DRIVER", "headless")

from spectra.core import probe                                              # noqa: E402
from spectra.core.router import Router                                      # noqa: E402
from spectra_prism import Prism, PrismServer                                # noqa: E402
from spectra_prism.client import PrismClient, PrismError                    # noqa: E402
from spectra_prism.diagnostics import format_anomaly                        # noqa: E402
from spectra_prism.engine import migrate_settings, resolve_def_line         # noqa: E402
from spectra_prism.ring import Ring                                         # noqa: E402
from spectra_prism.rules import DEFAULT_RULES, Rule, load_rules, save_rules # noqa: E402


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = cond()
        if v: return v
        time.sleep(0.01)
    return cond()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()); self._started: list[Prism] = []

    def tearDown(self):
        for p in self._started: p.stop()
        probe._sinks.clear(); probe.ENABLED = False; probe.set_categories(None); probe.set_span_hook(None)

    def prism(self, profile="balanced", server=False) -> Prism:
        p = Prism(self.tmp, {"name": "t"}, profile).start(); self._started.append(p)
        if server: p.server = PrismServer(p).start()
        return p


class ProbeContractTests(Base):
    def test_disabled_is_inert(self):
        self.assertFalse(probe.ENABLED); self.assertFalse(probe.wants("ipc"))
        sp = probe.span("ipc", "x")
        with sp as s: s.set(a=1)                                           # no-op ama aynı arayüz
        probe.emit("ipc", "x", a=1)                                         # hata vermez

    def test_disabled_category_never_builds_events(self):
        seen = []; probe.register_sink(seen.append); probe.set_categories({"error"})
        probe.emit("ipc", "x"); self.assertIs(probe.span("vfs", "y"), probe._NOOP)
        probe.emit("error", "e"); self.assertEqual([e["cat"] for e in seen], ["error"])

    def test_sink_exception_cannot_break_app(self):
        def bad(ev): raise RuntimeError("boom")
        ok = []; probe.register_sink(bad); probe.register_sink(ok.append)
        probe.emit("x", "y"); self.assertEqual(len(ok), 1)

    def test_span_records_duration_site_and_error(self):
        seen = []; probe.register_sink(seen.append)
        with probe.span("c", "n", a=1) as sp: sp.set(b=2); time.sleep(0.02)
        ev = seen[0]
        self.assertGreaterEqual(ev["dur_ms"], 15); self.assertEqual(ev["f"], {"a": 1, "b": 2}); self.assertEqual(ev["site"]["func"], "test_span_records_duration_site_and_error")
        with self.assertRaises(ValueError):
            with probe.span("c", "n"): raise ValueError("x")
        self.assertEqual(seen[1]["f"]["error"], "ValueError")
        self.assertEqual(ev["v"], probe.PROTOCOL_VERSION)


class RulesRingSettingsTests(Base):
    def test_severity_levels_and_missing_fields(self):
        r = next(x for x in DEFAULT_RULES if x.code == "P0101")
        mk = lambda d: {"cat": "vfs", "name": "resource", "dur_ms": d, "f": {}}
        self.assertIsNone(r.severity(mk(10))); self.assertEqual(r.severity(mk(20))[0], "warning"); self.assertEqual(r.severity(mk(60))[0], "error")
        ipc = next(x for x in DEFAULT_RULES if x.code == "P0201")
        self.assertIsNone(ipc.severity({"cat": "ipc", "name": "call", "f": {}}))          # alan yok (sürüm farkı) → atla, çökme

    def test_match_makes_conditional_rule(self):
        r = Rule("U1", "SLOW_RENDER", "ipc", "call", metric="f.run_ms", warn=1, match={"method": "render"})
        self.assertTrue(r.applies({"cat": "ipc", "name": "call", "f": {"method": "render"}})); self.assertFalse(r.applies({"cat": "ipc", "name": "call", "f": {"method": "x"}}))

    def test_rules_file_overrides_ignores_unknown_and_survives_corruption(self):
        p = self.tmp / "rules.json"
        p.write_text(json.dumps({"schema_version": 9, "future": 1, "rules": [{"code": "P0101", "warn": 5, "yeni_alan": True}, {"code": "U9", "cat": "ipc", "event": "call", "metric": "f.run_ms", "warn": 1}, {"nocode": 1}]}))
        rules = {r.code: r for r in load_rules(p)}
        self.assertEqual(rules["P0101"].warn, 5); self.assertEqual(rules["P0101"].error, 50.0); self.assertIn("U9", rules)
        p.write_text("{ bozuk"); self.assertEqual(len(load_rules(p)), len(DEFAULT_RULES))
        self.assertEqual(len(load_rules(self.tmp / "yok.json")), len(DEFAULT_RULES))

    def test_save_rules_writes_only_differences(self):
        rules = load_rules(self.tmp / "x"); rules[0].warn = 3.0; p = self.tmp / "r.json"; save_rules(p, rules)
        self.assertEqual(json.loads(p.read_text())["rules"], [{"code": "P0101", "warn": 3.0}])

    def test_ring_is_bounded_by_count_and_time(self):
        r = Ring(seconds=0.05, maxlen=3)
        for i in range(10): r.append({"mono": time.perf_counter(), "i": i})
        self.assertEqual(len(r), 3); time.sleep(0.08); r.append({"mono": time.perf_counter()}); self.assertEqual(len(r), 1)

    def test_settings_migration(self):
        self.assertEqual(migrate_settings(None)["profile"], "balanced")
        m = migrate_settings({"profile": "nope", "zzz": 1, "retention": 5}); self.assertEqual((m["profile"], m["retention"], "zzz" in m), ("balanced", 5, False))
        self.assertEqual(migrate_settings({"schema_version": 0})["schema_version"], 1)


class EngineTests(Base):
    def test_decorated_handler_points_at_def_line_not_decorator(self):
        f = self.tmp / "h.py"
        f.write_text("import functools\n\n@functools.cache\n@functools.cache\ndef handler():\n    pass\n\ndef plain():\n    pass\n")
        self.assertEqual(resolve_def_line(str(f), 3), 5); self.assertEqual(resolve_def_line(str(f), 8), 8); self.assertEqual(resolve_def_line(str(f), 99), 99)

    def test_capture_queue_is_bounded_and_counts_drops(self):
        p = Prism(self.tmp, {}); p._q = queue.Queue(maxsize=2)                     # tüketici yok
        for i in range(10): p._sink({"cat": "x", "name": "y", "mono": time.perf_counter(), "f": {}})
        self.assertEqual(p.dropped, 8); self.assertEqual(len(p.ring), 10)

    def test_sensitive_fields_are_masked(self):
        p = Prism(self.tmp, {}); ev = {"cat": "x", "name": "y", "mono": time.perf_counter(), "f": {"api_key": "ABC", "Authorization": "Bearer z", "ok": 1}}
        p._sink(ev); self.assertEqual(ev["f"], {"api_key": "***", "Authorization": "***", "ok": 1})

    def test_watchdog_finds_the_real_blocking_line_and_report_is_honest(self):
        p = self.prism()
        def _slow_read():
            time.sleep(0.12)
        def worker():
            with probe.span("vfs", "resource", url="res://app/x.bin", method="GET") as sp:
                _slow_read(); sp.set(status=200, bytes=614400)
        t = threading.Thread(target=worker); t.start(); t.join()
        a = wait_for(lambda: next((x for x in p.anomalies if x["code"] == "P0101"), None))
        self.assertIsNotNone(a); self.assertEqual(a["severity"], "error")
        self.assertEqual(a["stack"][0]["func"], "_slow_read")                       # gerçekten bloke olduğu fonksiyon
        txt = format_anomaly(a, DEVKIT_ROOT)
        self.assertIn("error[P0101]: VFS_SLOW_RESOURCE", txt); self.assertIn("blocked-at", txt); self.assertIn("time.sleep(0.12)", txt)
        self.assertIn("url=res://app/x.bin", txt); self.assertIn("bytes=614400", txt); self.assertIn("TAHMİN", txt)
        for fabricated in ("disk sleep", "dropped on compositor", "PID"): self.assertNotIn(fabricated, txt)

    def test_repeated_anomaly_is_merged_not_flooded(self):
        p = self.prism(); p.set_rule("P0101", warn=1, error=1000)
        def fire():
            with probe.span("vfs", "resource", url="u"): time.sleep(0.01)
        for _ in range(5): fire.__call__()
        wait_for(lambda: len(p.ring) >= 5 and p._q.empty())
        a = wait_for(lambda: [x for x in p.anomalies if x["code"] == "P0101"])
        self.assertTrue(a); self.assertLessEqual(len(a), 5); self.assertEqual(sum(x["count"] for x in a), 5)

    def test_unknown_categories_and_fields_are_tolerated(self):
        p = self.prism("deep")
        probe.emit("gelecek-kategori", "x", yeni=1); probe._dispatch({"v": 99, "cat": "ipc", "name": "call", "mono": time.perf_counter(), "f": {"run_ms": "bozuk"}})
        time.sleep(0.2); self.assertEqual(len(p.anomalies), 0)

    def test_profiles_control_collection_at_source(self):
        p = self.prism("minimal"); self.assertFalse(probe.wants("ipc")); self.assertTrue(probe.wants("error"))
        p.set_profile("performance"); self.assertTrue(probe.wants("ipc") and probe.wants("loop"))
        p.set_categories(["ipc"]); self.assertFalse(probe.wants("vfs")); self.assertEqual(p.config_changes[-1]["what"], "categories")
        with self.assertRaises(ValueError): p.set_profile("yok")

    def test_export_writes_file_and_prunes(self):
        p = self.prism(); p.settings["retention"] = 2
        for _ in range(4): p.export(reason="t")
        files = list((self.tmp / ".prism" / "sessions").glob("*.json")); self.assertEqual(len(files), 2)
        d = json.loads(files[0].read_text()); self.assertEqual(d["schema_version"], 1); self.assertIn("session", d)

    def test_stop_restores_zero_cost_state(self):
        p = self.prism(); p.stop(); self.assertFalse(probe.ENABLED); self.assertIsNone(probe._span_hook); self.assertIsNone(probe._categories)


class RouterIntegrationTests(Base):
    def test_ipc_events_split_queue_and_run_time_and_point_at_handler(self):
        p = self.prism(); p.set_rule("P0201", warn=50, error=10000)
        r = Router()
        def slow(): time.sleep(0.12); return 1
        def bad(): raise ValueError("kırık")
        r.add("slow", slow); r.add("bad", bad)
        call = lambda m: json.loads(asyncio.run(r.handle(json.dumps({"jsonrpc": "2.0", "id": 1, "method": m}))))
        self.assertEqual(call("slow")["result"], 1); self.assertIn("error", call("bad"))
        ev = wait_for(lambda: next((e for e in p.ring.window() if e["cat"] == "ipc" and e["f"].get("method") == "slow"), None))
        self.assertGreaterEqual(ev["f"]["run_ms"], 100); self.assertLess(ev["f"]["queue_ms"], 50)
        a = wait_for(lambda: next((x for x in p.anomalies if x["code"] == "P0201"), None))
        self.assertEqual(Path(a["site"]["file"]).name, "test_prism.py"); self.assertEqual(a["site"]["func"], "slow")        # kullanıcı kodunun gerçek konumu
        e = wait_for(lambda: next((x for x in p.anomalies if x["code"] == "P0301"), None))
        self.assertEqual(e["context"]["type"], "ValueError"); self.assertEqual(Path(e["site"]["file"]).name, "test_prism.py")

    def test_router_without_prism_is_unchanged(self):
        r = Router(); r.add("ok", lambda: 7)
        self.assertEqual(json.loads(asyncio.run(r.handle(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ok"}))))["result"], 7)


class ServerProtocolTests(Base):
    def client(self, p, **kw):
        c = PrismClient("127.0.0.1", p.server.port, kw.pop("token", p.server.token), **kw); self.addCleanup(c.close); return c

    def test_session_file_lifecycle_and_loopback_only(self):
        p = self.prism(server=True); sf = self.tmp / ".prism" / "session.json"; info = json.loads(sf.read_text())
        self.assertEqual((info["host"], info["port"], info["token"]), ("127.0.0.1", p.server.port, p.server.token))
        self.assertEqual(p.server._sock.getsockname()[0], "127.0.0.1")
        p.stop(); self.assertFalse(sf.exists())

    def test_auth_required_and_bad_token_rejected(self):
        p = self.prism(server=True)
        with self.assertRaises(PrismError) as cm: self.client(p, token="yanlis")
        self.assertEqual(cm.exception.code, -32002)
        import socket
        s = socket.create_connection(("127.0.0.1", p.server.port)); s.sendall(b'{"jsonrpc":"2.0","id":1,"method":"prism.status"}\n')
        self.assertEqual(json.loads(s.makefile().readline())["error"]["code"], -32001); s.close()

    def test_protocol_negotiation_fails_clearly(self):
        p = self.prism(server=True)
        with self.assertRaises(PrismError) as cm: self.client(p, protocol=(probe.PROTOCOL_VERSION + 1, probe.PROTOCOL_VERSION + 5))
        self.assertEqual(cm.exception.code, -32010); self.assertEqual(cm.exception.data["server"]["max"], probe.PROTOCOL_VERSION)
        self.assertEqual(self.client(p, protocol=(1, 99)).hello["server"]["protocol"], probe.PROTOCOL_VERSION)      # yeni istemci eski sunucuyla uzlaşır

    def test_hooks_rules_snapshot_export_over_rpc(self):
        p = self.prism(server=True); c = self.client(p)
        self.assertIn("snapshot", c.hello["capabilities"])
        self.assertEqual(c.call("prism.setProfile", {"profile": "minimal"})["profile"], "minimal")
        self.assertEqual(c.call("prism.setCategories", {"categories": ["ipc", "vfs"]})["categories"], ["ipc", "vfs"])
        rules = c.call("prism.setRule", {"code": "P0101", "warn": 99}); self.assertEqual(next(r for r in rules if r["code"] == "P0101")["warn"], 99)
        with self.assertRaises(PrismError): c.call("prism.setProfile", {"profile": "yok"})
        with self.assertRaises(PrismError): c.call("prism.setRule", {"code": "ZZZ"})
        with self.assertRaises(PrismError) as cm: c.call("prism.yok")
        self.assertEqual(cm.exception.code, -32601)
        self.assertIn("events", c.call("prism.snapshot")); out = c.call("prism.export")["path"]; self.assertTrue(Path(out).exists())

    def test_anomaly_push_with_replay_and_text(self):
        p = self.prism(server=True); p.set_rule("P0101", warn=1, error=5000)
        with probe.span("vfs", "resource", url="u"): time.sleep(0.02)
        wait_for(lambda: p.anomalies)
        c = self.client(p); c.call("prism.subscribe", {"topics": ["anomaly"], "replay": True})
        m = c.next_notification(2.0); self.assertEqual(m["method"], "prism.anomaly"); self.assertIn("warning[P0101]", m["params"]["text"])
        with probe.span("vfs", "resource", url="u2"): time.sleep(0.02)
        self.assertEqual(c.next_notification(2.0)["method"], "prism.anomaly")                   # canlı bildirim

    def test_slow_client_cannot_block_app_and_loses_only_own_messages(self):
        p = self.prism(server=True); c = self.client(p); c.call("prism.subscribe", {"topics": ["anomaly"]})
        cl = p.server._clients[0]; cl.out = queue.Queue(maxsize=1)                              # istemci hiç okumuyor
        t0 = time.perf_counter()
        for _ in range(50): cl.push("prism.anomaly", {})
        self.assertLess(time.perf_counter() - t0, 0.5); self.assertGreater(cl.dropped, 0)

    def test_cli_status_rules_hooks(self):
        from spectra_prism.cli import run
        p = self.prism(server=True)
        def cli(**kw):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf): rc = run(argparse.Namespace(**kw), self.tmp)
            return rc, buf.getvalue()
        rc, out = cli(action="status"); self.assertEqual(rc, 0); self.assertIn('"profile": "balanced"', out)
        rc, out = cli(action="hooks", profile="deep", set=None, persist=False); self.assertIn("profil: deep", out)
        rc, out = cli(action="rules", code="P0101", warn=7.0, error=None, enable=False, disable=False, persist=False); self.assertIn("warn=7.0", out)
        p.stop(); rc, _ = cli(action="status"); self.assertEqual(rc, 1)                          # oturum yok → temiz hata kodu

    def test_stale_session_connection_refused(self):
        import socket
        # Ölü porta işaret eden session.json → net "oturum dosyası eski" mesajı
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        sf = self.tmp / ".prism" / "session.json"
        sf.parent.mkdir(parents=True, exist_ok=True)
        sf.write_text(json.dumps({"host": "127.0.0.1", "port": port, "token": "dead"}), encoding="utf-8")
        with self.assertRaises(ConnectionRefusedError) as cm:
            PrismClient.from_session(self.tmp)
        self.assertIn("oturum dosyası eski", str(cm.exception))


class EndToEndProcessTests(Base):
    """Gerçek uygulama sürecinde `FW_INSPECT` → App._attach_prism → sunucu → istemci (headless sürücü)."""
    def test_real_app_process_attaches_and_reports_slow_command(self):
        import subprocess
        from spectra.cli.main import scaffold
        proj = self.tmp / "proj"; scaffold(proj, "vanilla", "proj")
        (proj / "backend" / "main.py").write_text('''import asyncio, json, os, threading, time
from spectra import App
app = App()

@app.bind
def slow() -> int:
    time.sleep(0.15)
    return 1

def drive():
    while app.loop is None or app.prism is None: time.sleep(0.05)
    asyncio.run_coroutine_threadsafe(app.router.handle(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "slow"})), app.loop).result(10)
    time.sleep(30); os._exit(0)

threading.Thread(target=drive, daemon=True).start()
if __name__ == "__main__":
    raise SystemExit(app.run())
''')
        env = {
            **os.environ,
            "FW_MODE": "dev",
            "FW_INSPECT": "balanced",
            "FW_DRIVER": "headless",
            "FW_PROJECT_ROOT": str(proj),
            "SPECTRA_TOOL_PRISM": str(SRC_ROOT),
            "PYTHONPATH": os.pathsep.join([str(CORE_ROOT), str(SRC_ROOT)]),
        }
        proc = subprocess.Popen([sys.executable, str(proj / "backend" / "main.py")], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (proc.kill(), proc.wait()))
        sf = proj / ".prism" / "session.json"
        self.assertTrue(wait_for(sf.exists, 15), "oturum dosyası oluşmadı")
        c = PrismClient.from_session(proj); self.addCleanup(c.close)
        self.assertEqual((c.hello["app"]["name"], c.hello["profile"]), ("proj", "balanced"))
        res = wait_for(lambda: [a for a in c.call("prism.anomalies") if a["anomaly"]["code"] == "P0201"], 10)
        self.assertTrue(res); a = res[0]["anomaly"]
        self.assertEqual((Path(a["site"]["file"]).name, a["site"]["func"]), ("main.py", "slow"))
        self.assertIn("def slow()", res[0]["text"])                              # dekoratör değil, def satırı

    def test_ui_error_triggers_p0302(self):
        p = self.prism(server=False)
        probe.emit(
            "error", "ui-exception",
            site={"file": "app.js", "line": 42, "func": "onClick"},
            kind="error", message="ReferenceError: x is not defined", source="app.js", line=42, col=5,
        )
        self.assertTrue(wait_for(lambda: any(a["code"] == "P0302" for a in list(p.anomalies)), 3))


if __name__ == "__main__":
    unittest.main()
