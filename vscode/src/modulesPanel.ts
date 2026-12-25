import * as fs from "fs";
import * as path from "path";
import * as vscode from "vscode";
import { SpectraCli } from "./cli";

export class ModulesPanel {
  private static current: ModulesPanel | undefined;
  private readonly panel: vscode.WebviewPanel;

  static show(extensionUri: vscode.Uri, root: string, cli: SpectraCli): void {
    if (ModulesPanel.current) {
      ModulesPanel.current.panel.reveal();
      ModulesPanel.current.refresh("");
      return;
    }
    ModulesPanel.current = new ModulesPanel(extensionUri, root, cli);
  }

  private constructor(
    private readonly extensionUri: vscode.Uri,
    private readonly root: string,
    private readonly cli: SpectraCli
  ) {
    this.panel = vscode.window.createWebviewPanel(
      "spectra.modules",
      "Spectra: Modül Yöneticisi",
      vscode.ViewColumn.One,
      { enableScripts: true, retainContextWhenHidden: true }
    );
    const htmlPath = path.join(extensionUri.fsPath, "media", "modulesPanel.html");
    this.panel.webview.html = fs.readFileSync(htmlPath, "utf-8");

    this.panel.webview.onDidReceiveMessage(async (msg) => {
      if (msg.type === "refresh") {
        await this.refresh(String(msg.query ?? ""));
      } else if (msg.type === "add" && msg.id) {
        const spec = msg.version ? `${msg.id}@^${msg.version}` : String(msg.id);
        this.post({ type: "busy", text: `Kuruluyor: ${spec}...` });
        const r = await this.cli.execCapture(["add", spec]);
        if (r.code !== 0) {
          this.post({ type: "error", text: (r.stderr || r.stdout || "Kurulum başarısız").trim() });
        } else {
          this.post({ type: "notice", text: (r.stdout || `✔ ${spec} kuruldu`).trim() });
        }
        await this.refresh(String(msg.query ?? ""));
      } else if (msg.type === "remove" && msg.id) {
        this.post({ type: "busy", text: `Kaldırılıyor: ${msg.id}...` });
        const r = await this.cli.execCapture(["remove", String(msg.id)]);
        if (r.code !== 0) {
          this.post({ type: "error", text: (r.stderr || r.stdout || "Kaldırma başarısız").trim() });
        } else {
          this.post({ type: "notice", text: (r.stdout || `✔ ${msg.id} kaldırıldı`).trim() });
        }
        await this.refresh(String(msg.query ?? ""));
      } else if (msg.type === "restore") {
        this.post({ type: "busy", text: "Modüller geri yükleniyor..." });
        const r = await this.cli.execCapture(["restore"]);
        this.post({ type: r.code === 0 ? "notice" : "error", text: (r.stdout || r.stderr).trim() });
        await this.refresh(String(msg.query ?? ""));
      } else if (msg.type === "verify") {
        this.post({ type: "busy", text: "Önbellek doğrulanıyor..." });
        const r = await this.cli.execCapture(["modules", "verify"]);
        this.post({ type: r.code === 0 ? "notice" : "error", text: (r.stdout || r.stderr || "Doğrulandı").trim() });
      }
    });

    this.panel.onDidDispose(() => { ModulesPanel.current = undefined; });
    this.refresh("");
  }

  private post(msg: unknown): void {
    this.panel.webview.postMessage(msg);
  }

  private parseJson<T>(raw: string, fallback: T): T {
    try { return JSON.parse(raw) as T; } catch { return fallback; }
  }

  private async refresh(query: string): Promise<void> {
    this.post({ type: "busy", text: "Kayıt defteri sorgulanıyor..." });
    const searchArgs = query ? ["modules", "search", query, "--json"] : ["modules", "search", "--json"];
    const [sRes, lRes, oRes] = await Promise.all([
      this.cli.execCapture(searchArgs),
      this.cli.execCapture(["modules", "list", "--json"]),
      this.cli.execCapture(["modules", "outdated", "--json"]),
    ]);

    const available = sRes.code === 0 ? this.parseJson<Array<{ id: string; latest: string; description: string }>>(sRes.stdout, []) : [];
    const installed = lRes.code === 0 ? this.parseJson<Array<{ id: string; version: string; source?: string }>>(lRes.stdout, []) : [];
    const outdated = oRes.code === 0 ? this.parseJson<Array<{ id: string; current: string; latest: string }>>(oRes.stdout, []) : [];

    this.post({
      type: "data",
      available,
      installed,
      outdated,
      error: sRes.code !== 0 ? (sRes.stderr || sRes.stdout).trim() : "",
    });
  }
}
