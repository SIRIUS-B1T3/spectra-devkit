import * as fs from "fs";
import * as net from "net";
import * as path from "path";
import * as vscode from "vscode";

const PROTOCOL = { min: 1, max: 1 };

interface Frame { file: string; line: number; func: string; code?: string }
interface Anomaly {
  id: number; code: string; name: string; severity: "error" | "warning"; count: number;
  site: { file: string; line: number; func?: string } | null;
  metrics?: { value?: number; warn?: number; error?: number; unit?: string };
  stack?: Frame[] | null; notes?: string[]; context?: Record<string, unknown>;
}

/**
 * Prism köprüsü: `<proje>/.prism/session.json` (port + token) belirdiğinde 127.0.0.1'e bağlanır, anomalileri
 * VS Code "Problems" paneline GERÇEK dosya/satırıyla düşürür. Uygulama yeniden başlarsa (dev hot-reload) oturum dosyası
 * değişir ve köprü yeniden bağlanır. Protokol sürümü pazarlıkla seçilir: framework güncellenip uyumsuz hâle gelirse
 * sessizce bozulmak yerine durum çubuğunda net bir uyarı gösterilir.
 */
export class PrismBridge implements vscode.Disposable {
  private readonly diagnostics = vscode.languages.createDiagnosticCollection("prism");
  private readonly output = vscode.window.createOutputChannel("Spectra Prism");
  private readonly status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 97);
  private readonly watcher: vscode.FileSystemWatcher;
  private readonly byId = new Map<number, { anomaly: Anomaly; text: string }>();
  private sock: net.Socket | null = null;
  private buf = "";
  private nextId = 1;
  private pending = new Map<number, (m: any) => void>();
  private sessionId: string | null = null;
  private lastHello: any = null;
  private lastRules: any[] = [];
  private readonly panelListeners = new Set<(msg: any) => void>();
  private readonly onInlayChanged = new vscode.EventEmitter<void>();
  private disposed = false;

  constructor(private readonly root: string) {
    this.status.command = "spectra.prismOpenPanel";
    this.setStatus("kapalı", "Prism bağlı değil — `spectra dev --inspect` ile başlatın");
    if (vscode.workspace.getConfiguration("spectra").get<boolean>("showStatusBar", false)) {
      this.status.show();
    }
    const sessionFile = path.join(root, ".prism", "session.json");
    this.watcher = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(root, ".prism/session.json"));
    this.watcher.onDidCreate(() => this.connect());
    this.watcher.onDidChange(() => this.connect());
    this.watcher.onDidDelete(() => this.disconnect("oturum bitti"));
    if (fs.existsSync(sessionFile)) this.connect();
  }

  private setStatus(text: string, tooltip: string): void {
    this.status.text = `$(pulse) Prism: ${text}`;
    this.status.tooltip = tooltip;
  }

  private connect(): void {
    let info: any;
    try { info = JSON.parse(fs.readFileSync(path.join(this.root, ".prism", "session.json"), "utf-8")); } catch { return; }
    this.disconnect(null);
    const s = net.createConnection({ host: info.host, port: info.port });
    this.sock = s; this.buf = "";
    s.setEncoding("utf-8");
    s.on("data", (d: string) => this.onData(d));
    s.on("error", () => this.disconnect("bağlantı hatası"));
    s.on("close", () => { if (this.sock === s) this.disconnect("bağlantı koptu"); });
    s.on("connect", async () => {
      try {
        const hello = await this.call("prism.hello", { token: info.token, client: { name: "vscode-spectra" }, protocol: PROTOCOL });
        if (this.sessionId !== hello.session.id) { this.clear(); this.sessionId = hello.session.id; }
        this.lastHello = hello;
        this.setStatus(`${this.byId.size}`, `Bağlı: ${hello.app?.name ?? "?"} · profil ${hello.profile}`);
        this.emitPanel({ type: "status", data: hello });
        try {
          this.lastRules = await this.call("prism.rules", {});
          this.emitPanel({ type: "rules", data: this.lastRules });
        } catch {}
        await this.call("prism.subscribe", { topics: ["anomaly", "event"], replay: true });
      } catch (e: any) {
        const proto = e?.data?.server;
        this.setStatus("uyumsuz", proto ? `Protokol uyumsuz: sunucu ${proto.min}-${proto.max}, eklenti ${PROTOCOL.min}-${PROTOCOL.max}. Eklentiyi veya spectra'yı güncelleyin.` : `Bağlanılamadı: ${e?.message ?? e}`);
        this.disconnect(null);
      }
    });
  }

  private disconnect(reason: string | null): void {
    const s = this.sock; this.sock = null;
    if (s) { s.removeAllListeners(); s.destroy(); }
    this.pending.forEach((cb) => cb({ error: { message: "bağlantı kapandı" } })); this.pending.clear();
    if (reason && !this.disposed) {
      this.setStatus("kapalı", reason);
      this.emitPanel({ type: "disconnected", reason });
    }
  }

  private call(method: string, params: object): Promise<any> {
    return new Promise((resolve, reject) => {
      if (!this.sock) return reject(new Error("bağlı değil"));
      const id = this.nextId++;
      this.pending.set(id, (m) => (m.error ? reject(Object.assign(new Error(m.error.message), m.error)) : resolve(m.result)));
      this.sock.write(JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n");
    });
  }

  private onData(chunk: string): void {
    this.buf += chunk;
    let i: number;
    while ((i = this.buf.indexOf("\n")) >= 0) {
      const line = this.buf.slice(0, i); this.buf = this.buf.slice(i + 1);
      if (!line.trim()) continue;
      let m: any; try { m = JSON.parse(line); } catch { continue; }
      if (m.id !== undefined && this.pending.has(m.id)) { const cb = this.pending.get(m.id)!; this.pending.delete(m.id); cb(m); }
      else if (m.method === "prism.anomaly") {
        this.upsert(m.params.anomaly, m.params.text);
        this.emitPanel({ type: "anomaly", data: m.params });
      } else if (m.method === "prism.event") {
        this.emitPanel({ type: "events", data: m.params?.events ?? [] });
      }
    }
  }

  private upsert(a: Anomaly, text: string): void {
    this.byId.set(a.id, { anomaly: a, text });
    this.render();
    this.setStatus(`${this.byId.size}`, `${this.byId.size} anomali — tıklayın`);
  }

  private render(): void {
    const perFile = new Map<string, vscode.Diagnostic[]>();
    for (const { anomaly: a } of this.byId.values()) {
      if (!a.site || !path.isAbsolute(a.site.file)) continue;                  // yeri bilinmeyen anomali Problems'e konmaz (çıktı panelinde görünür)
      const line = Math.max(0, a.site.line - 1);
      const m = a.metrics ?? {};
      const val = m.value !== undefined ? ` (${m.value.toFixed(1)}${m.unit ?? "ms"})` : "";
      const d = new vscode.Diagnostic(new vscode.Range(line, 0, line, Number.MAX_SAFE_INTEGER),
        `${a.name}${val}${a.count > 1 ? ` ×${a.count}` : ""}${a.notes?.length ? " — " + a.notes[0] : ""}`,
        a.severity === "error" ? vscode.DiagnosticSeverity.Error : vscode.DiagnosticSeverity.Warning);
      d.code = a.code; d.source = "Prism";
      d.relatedInformation = (a.stack ?? []).filter((f) => path.isAbsolute(f.file)).map((f) =>
        new vscode.DiagnosticRelatedInformation(new vscode.Location(vscode.Uri.file(f.file), new vscode.Position(Math.max(0, f.line - 1), 0)), `bloke: ${f.func}${f.code ? "  " + f.code : ""}`));
      const list = perFile.get(a.site.file) ?? []; list.push(d); perFile.set(a.site.file, list);
    }
    this.diagnostics.clear();
    perFile.forEach((ds, file) => this.diagnostics.set(vscode.Uri.file(file), ds));
    this.onInlayChanged.fire();
  }

  private emitPanel(msg: any): void {
    this.panelListeners.forEach((fn) => fn(msg));
  }

  onPanelMessage(fn: (msg: any) => void): vscode.Disposable {
    this.panelListeners.add(fn);
    return new vscode.Disposable(() => this.panelListeners.delete(fn));
  }

  initialPanelMessages(): any[] {
    const out: any[] = [];
    if (this.lastHello) out.push({ type: "status", data: this.lastHello });
    if (this.lastRules.length) out.push({ type: "rules", data: this.lastRules });
    for (const item of this.byId.values()) out.push({ type: "anomaly", data: item });
    return out;
  }

  rpc(method: string, params: object): Promise<any> {
    return this.call(method, params);
  }

  createInlayHintsProvider(): vscode.InlayHintsProvider {
    return {
      onDidChangeInlayHints: this.onInlayChanged.event,
      provideInlayHints: (doc, range) => {
        const hints: vscode.InlayHint[] = [];
        for (const { anomaly: a } of this.byId.values()) {
          if (!a.site || a.site.file !== doc.uri.fsPath) continue;
          const line = Math.max(0, a.site.line - 1);
          if (line < range.start.line || line > range.end.line || line >= doc.lineCount) continue;
          const m = a.metrics ?? {};
          const val = m.value !== undefined ? ` ${m.value.toFixed(1)}${m.unit ?? "ms"}` : "";
          const pos = doc.lineAt(line).range.end;
          const h = new vscode.InlayHint(pos, `  [! ${a.code}:${val}${a.count > 1 ? ` ×${a.count}` : ""}]`, vscode.InlayHintKind.Type);
          h.tooltip = `${a.name} (${a.severity})`;
          hints.push(h);
        }
        return hints;
      },
    };
  }

  clear(): void { this.byId.clear(); this.diagnostics.clear(); }

  show(): void {
    this.output.clear();
    const items = [...this.byId.values()];
    this.output.appendLine(items.length ? items.map((x) => x.text).join("\n\n") : "Anomali yok.");
    this.output.show(true);
  }

  async setProfile(): Promise<void> {
    const pick = await vscode.window.showQuickPick(
      [{ label: "minimal", description: "hata + yaşam döngüsü" }, { label: "balanced", description: "+ IPC, VFS" },
       { label: "performance", description: "+ döngü gecikmesi, süreç metrikleri" }, { label: "deep", description: "tüm kategoriler" }], { placeHolder: "Prism profili" });
    if (!pick) return;
    try { await this.call("prism.setProfile", { profile: pick.label }); vscode.window.showInformationMessage(`Prism profili: ${pick.label}`); }
    catch (e: any) { vscode.window.showWarningMessage(`Prism: ${e?.message ?? e}`); }
  }

  async export(): Promise<void> {
    try { const r = await this.call("prism.export", {}); vscode.window.showInformationMessage(`Prism oturumu dökümü: ${r.path}`); }
    catch (e: any) { vscode.window.showWarningMessage(`Prism bağlı değil: ${e?.message ?? e}`); }
  }

  dispose(): void {
    this.disposed = true; this.disconnect(null);
    this.watcher.dispose(); this.diagnostics.dispose(); this.output.dispose(); this.status.dispose();
  }
}
