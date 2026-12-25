import * as path from "path";
import * as vscode from "vscode";
import { SpectraCli } from "./cli";
import { readConfig, setPath, writeConfig } from "./project";

/**
 * Ana ayarlar penceresi: `spectra.config.json`'ı tek bir webview'da, kendi başlık bölümleri olan kartlar hâlinde
 * sunar (Uygulama · Pencere · Derleme · İmzalama · Git/CI). Her alan değiştiğinde (350ms gecikmeyle) doğrudan
 * config dosyasına yazılır — ayrı bir "Kaydet" adımı yok, tıpkı çoğu IDE ayarlar sayfası gibi.
 */
export class SpectraSettingsPanel {
  private static current: SpectraSettingsPanel | undefined;
  private readonly panel: vscode.WebviewPanel;
  private readonly disposables: vscode.Disposable[] = [];

  static show(extensionUri: vscode.Uri, root: string, cli: SpectraCli): void {
    if (SpectraSettingsPanel.current) { SpectraSettingsPanel.current.panel.reveal(); return; }
    const panel = vscode.window.createWebviewPanel(
      "spectraSettings", "Spectra Ayarları", vscode.ViewColumn.One,
      { enableScripts: true, localResourceRoots: [vscode.Uri.joinPath(extensionUri, "media")], retainContextWhenHidden: true }
    );
    SpectraSettingsPanel.current = new SpectraSettingsPanel(panel, extensionUri, root, cli);
  }

  private constructor(panel: vscode.WebviewPanel, extensionUri: vscode.Uri, private readonly root: string, private readonly cli: SpectraCli) {
    this.panel = panel;
    this.panel.webview.html = this.html(extensionUri);
    this.panel.onDidDispose(() => this.dispose(), null, this.disposables);
    this.panel.webview.onDidReceiveMessage((msg) => this.onMessage(msg), null, this.disposables);
  }

  private async onMessage(msg: any): Promise<void> {
    switch (msg.type) {
      case "ready":
        this.panel.webview.postMessage({ type: "init", config: readConfig(this.root) });
        break;
      case "set": {
        try {
          const cfg = readConfig(this.root);
          setPath(cfg, msg.path, msg.value);
          writeConfig(this.root, cfg);
          this.panel.webview.postMessage({ type: "saved" });
        } catch (e: any) {
          this.panel.webview.postMessage({ type: "saveError", message: e?.message ?? String(e) });
        }
        break;
      }
      case "browse": {
        const filters = msg.filters === "icon" ? { "Simge": ["png", "ico"] } : undefined;
        const picked = await vscode.window.showOpenDialog({ canSelectMany: false, filters, defaultUri: vscode.Uri.file(this.root) });
        if (picked && picked[0]) {
          const rel = path.relative(this.root, picked[0].fsPath).split(path.sep).join("/");
          this.panel.webview.postMessage({ type: "browsed", targetPath: msg.targetPath, value: rel });
        }
        break;
      }
      case "runCi": {
        const code = await this.cli.run(["ci", "github"], "ci");
        this.panel.webview.postMessage({
          type: "ciResult",
          message: code === 0 ? "✔ .github/workflows/spectra-build.yml üretildi/güncellendi." : `⚠ Başarısız (kod ${code}). Ayrıntı için çıktı paneline bakın.`,
        });
        break;
      }
      case "start":
        vscode.commands.executeCommand("spectra.start");
        break;
      case "build":
        vscode.commands.executeCommand("spectra.buildCurrentProfile");
        break;
    }
  }

  private webviewUri(extensionUri: vscode.Uri, ...segments: string[]): vscode.Uri {
    return this.panel.webview.asWebviewUri(vscode.Uri.joinPath(extensionUri, ...segments));
  }

  private html(extensionUri: vscode.Uri): string {
    const css = this.webviewUri(extensionUri, "media", "settings.css");
    const js = this.webviewUri(extensionUri, "media", "settings.js");
    const nonce = String(Date.now());
    return /* html */ `<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${this.panel.webview.cspSource}; script-src 'nonce-${nonce}';">
<link rel="stylesheet" href="${css}">
<title>Spectra Ayarları</title>
</head>
<body>
<h1>Spectra Ayarları</h1>
<div class="status" id="status">Yükleniyor…</div>

<section class="group">
  <h2>📦 Uygulama</h2>
  <p class="desc">Kimlik, görünen ad, sürüm, yayıncı bilgisi — manifest ve derleme çıktılarına yansır.</p>
  <div class="row"><label>Kimlik (app.id)</label><input type="text" data-path="app.id" placeholder="com.example.app"></div>
  <div class="row"><span class="hint">Ters alan adı biçimi. Veri dizini ve tek-örnek kilidi için kullanılır.</span></div>
  <div class="row"><label>Görünen ad</label><input type="text" data-path="app.name" placeholder="App"></div>
  <div class="row"><label>Sürüm</label><input type="text" data-path="app.version" placeholder="0.1.0"></div>
  <div class="row"><label>Şirket / Yayıncı</label><input type="text" data-path="app.company" placeholder="Acme Inc."></div>
  <div class="row"><label>Telif</label><input type="text" data-path="app.copyright" placeholder="© 2026 Acme Inc."></div>
  <div class="row"><label>Simge</label>
    <div class="browse-row"><input type="text" data-path="window.icon" placeholder="resources/icons/logo.png" readonly>
      <button class="secondary" data-browse="window.icon" data-filters="icon">Gözat…</button></div></div>
  <div class="row"><span class="hint">Boşsa resources içinde icon/logo.png otomatik aranır (pencere + görev çubuğu).</span></div>
</section>

<section class="group">
  <h2>🪟 Pencere</h2>
  <p class="desc">Başlangıç boyutu ve davranışı.</p>
  <div class="row"><label>Başlık</label><input type="text" data-path="window.title" placeholder="(app.name)"></div>
  <div class="two-col">
    <div class="row"><label>Genişlik</label><input type="number" data-type="number" data-path="window.width" data-default="1000"></div>
    <div class="row"><label>Yükseklik</label><input type="number" data-type="number" data-path="window.height" data-default="700"></div>
  </div>
  <div class="row checkrow"><input type="checkbox" data-path="window.resizable" id="resizable"><label for="resizable">Yeniden boyutlandırılabilir</label></div>
  <div class="row checkrow"><input type="checkbox" data-path="window.decorations" id="decorations"><label for="decorations">Pencere çerçevesi (kapat/küçült düğmeleri)</label></div>
  <div class="row checkrow"><input type="checkbox" data-path="window.transparent" id="transparent"><label for="transparent">Saydam arka plan (yalnız Linux)</label></div>
</section>

<section class="group">
  <h2>🔧 Derleme</h2>
  <p class="desc"><code>spectra build</code> için derleyici ve profil ayarları. Profil, durum çubuğundan da değiştirilebilir.</p>
  <div class="row"><label>Derleyici</label>
    <select data-path="build.compiler">
      <option value="nuitka">Nuitka (C'ye çevirir, hızlı çalışır)</option>
      <option value="pyinstaller">PyInstaller (hızlı derler, düşük bellek)</option>
    </select></div>
  <div class="row"><label>Mod</label>
    <select data-path="build.mode">
      <option value="standalone">standalone (klasör)</option>
      <option value="onefile">onefile (tek dosya)</option>
    </select></div>
  <div class="row checkrow"><input type="checkbox" data-path="window.devtools_in_prod" id="dtprod"><label for="dtprod">Üretim paketinde web denetçisini aç (Debug profili için önerilir)</label></div>
  <div class="row"><span class="hint">Durum çubuğundaki Debug/Release seçimi bu anahtarı otomatik ayarlar.</span></div>
  <div class="row"><label>Çıktı dizini</label><input type="text" data-path="build.output" placeholder="dist-app"></div>
</section>

<section class="group">
  <h2>🔑 İmzalama</h2>
  <p class="desc">Yalnız derlediğiniz platformun bölümü okunur; boşsa imzalama atlanır (derleme çökmez).</p>
  <div class="subhead">Windows (signtool)</div>
  <div class="row"><label>.pfx sertifikası</label>
    <div class="browse-row"><input type="text" data-path="build.signing.windows.pfx" placeholder="cert/signing.pfx">
      <button class="secondary" data-browse="build.signing.windows.pfx">Gözat…</button></div></div>
  <div class="row"><label>Parola ortam değişkeni</label><input type="text" data-path="build.signing.windows.pfx_password_env" placeholder="SPECTRA_SIGN_PASSWORD"></div>
  <div class="row"><span class="hint">Parolanın kendisi asla buraya/config'e yazılmaz — yalnız hangi ortam değişkeninden okunacağı.</span></div>
  <div class="row"><label>Zaman damgası URL'i</label><input type="text" data-path="build.signing.windows.timestamp_url" placeholder="http://timestamp.digicert.com"></div>
  <div class="subhead">macOS (codesign)</div>
  <div class="row"><label>İmzalama kimliği</label><input type="text" data-path="build.signing.macos.identity" placeholder="Developer ID Application: Ad (TAKIMID)"></div>
  <div class="row"><label>Entitlements dosyası</label>
    <div class="browse-row"><input type="text" data-path="build.signing.macos.entitlements" placeholder="macos/app.entitlements">
      <button class="secondary" data-browse="build.signing.macos.entitlements">Gözat…</button></div></div>
</section>

<section class="group">
  <h2>🐙 Git / CI</h2>
  <p class="desc">Her platformu KENDİ runner'ında derleyen bir GitHub Actions iş akışı üretir (Nuitka/PyInstaller çapraz derleme yapmaz).</p>
  <button id="runCi">.github/workflows/spectra-build.yml üret</button>
  <div id="ciResult"></div>
</section>

<section class="group">
  <h2>🚀 Hızlı erişim</h2>
  <button id="quickStart">▶ Başlat (dev)</button>
  <button class="secondary" id="quickBuild">📦 Şimdi derle</button>
</section>

<script nonce="${nonce}" src="${js}"></script>
</body>
</html>`;
  }

  private dispose(): void {
    SpectraSettingsPanel.current = undefined;
    this.panel.dispose();
    while (this.disposables.length) this.disposables.pop()?.dispose();
  }
}
