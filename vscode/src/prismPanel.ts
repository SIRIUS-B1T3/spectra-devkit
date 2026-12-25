import * as fs from "fs";
import * as path from "path";
import * as vscode from "vscode";
import { PrismBridge } from "./prism";

export class PrismPanel {
  private static current: PrismPanel | undefined;
  private readonly disposables: vscode.Disposable[] = [];

  static show(extensionUri: vscode.Uri, bridge: PrismBridge): void {
    if (PrismPanel.current) {
      PrismPanel.current.panel.reveal(vscode.ViewColumn.Beside);
      return;
    }
    const panel = vscode.window.createWebviewPanel(
      "spectraPrismPanel",
      "Spectra Prism — Canlı Panel",
      vscode.ViewColumn.Beside,
      { enableScripts: true, retainContextWhenHidden: true }
    );
    PrismPanel.current = new PrismPanel(panel, extensionUri, bridge);
  }

  private constructor(
    private readonly panel: vscode.WebviewPanel,
    extensionUri: vscode.Uri,
    private readonly bridge: PrismBridge
  ) {
    const htmlPath = path.join(extensionUri.fsPath, "media", "prismPanel.html");
    this.panel.webview.html = fs.readFileSync(htmlPath, "utf-8");

    this.disposables.push(
      this.bridge.onPanelMessage((msg) => {
        this.panel.webview.postMessage(msg);
      }),
      this.panel.webview.onDidReceiveMessage(async (m) => {
        if (m.type === "ready") {
          for (const initMsg of this.bridge.initialPanelMessages()) {
            this.panel.webview.postMessage(initMsg);
          }
        } else if (m.type === "rpc") {
          try {
            const result = await this.bridge.rpc(m.method, m.params ?? {});
            this.panel.webview.postMessage({ type: "rpcResult", id: m.id, result });
          } catch (err: any) {
            this.panel.webview.postMessage({ type: "rpcResult", id: m.id, error: String(err?.message ?? err) });
          }
        } else if (m.type === "openFile" && typeof m.file === "string") {
          const uri = vscode.Uri.file(m.file);
          const doc = await vscode.workspace.openTextDocument(uri);
          const editor = await vscode.window.showTextDocument(doc, vscode.ViewColumn.One);
          const line = Math.max(0, (Number(m.line) || 1) - 1);
          const pos = new vscode.Position(line, 0);
          editor.selection = new vscode.Selection(pos, pos);
          editor.revealRange(new vscode.Range(pos, pos), vscode.TextEditorRevealType.InCenter);
        }
      }),
      this.panel.onDidDispose(() => this.dispose())
    );
  }

  private dispose(): void {
    PrismPanel.current = undefined;
    while (this.disposables.length) this.disposables.pop()!.dispose();
  }
}
