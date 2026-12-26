import * as cp from "child_process";
import * as vscode from "vscode";
import { SpectraCli } from "./cli";
import { findProjectRoot, readConfig, setPath, writeConfig } from "./project";
import { ModulesPanel } from "./modulesPanel";
import { PrismBridge } from "./prism";
import { PrismPanel } from "./prismPanel";
import { ensureSchema } from "./schema";
import { SpectraSettingsPanel } from "./settingsPanel";
import { Profile, SpectraStatusBar } from "./statusBar";

let cli: SpectraCli | undefined;
let statusBar: SpectraStatusBar | undefined;

export function activate(context: vscode.ExtensionContext): void {
  const root = findProjectRoot();
  vscode.commands.executeCommand("setContext", "spectra.hasProject", root !== null);

  if (root) setupProject(context, root);

  // Çalışma alanı sonradan açılan/kapanan bir spectra.config.json içerebilir (ör. klonlama sonrası) — izlemeye devam et.
  const watcher = vscode.workspace.createFileSystemWatcher("**/spectra.config.json");
  context.subscriptions.push(watcher);
  watcher.onDidCreate(() => { if (!cli) { const r = findProjectRoot(); if (r) { vscode.commands.executeCommand("setContext", "spectra.hasProject", true); setupProject(context, r); } } });

  context.subscriptions.push(vscode.commands.registerCommand("spectra.newProject", () => newProject(context)));
}

function setupProject(context: vscode.ExtensionContext, root: string): void {
  cli = new SpectraCli(root);
  context.subscriptions.push(cli);

  const defaultProfile = vscode.workspace.getConfiguration("spectra").get<Profile>("defaultProfile", "debug");
  statusBar = new SpectraStatusBar(defaultProfile);
  context.subscriptions.push(statusBar);
  vscode.commands.executeCommand("setContext", "spectra.profile", defaultProfile);
  if (vscode.workspace.getConfiguration("spectra").get<boolean>("showStatusBar", false)) {
    statusBar.show();
  }
  cli.onDevRunningChanged((running) => {
    statusBar!.setDevRunning(running);
    vscode.commands.executeCommand("setContext", "spectra.devRunning", running);
  });

  const prism = new PrismBridge(root);
  context.subscriptions.push(
    prism,
    vscode.languages.registerInlayHintsProvider({ scheme: "file" }, prism.createInlayHintsProvider())
  );

  // İlk açılışta şemayı tazele ki IDE otomatik tamamlaması proje kurulur kurulmaz çalışsın.
  ensureSchema(root, cli).catch(() => void 0);

  context.subscriptions.push(
    vscode.commands.registerCommand("spectra.start", () => cli!.start()),
    vscode.commands.registerCommand("spectra.stop", () => cli!.stop()),
    vscode.commands.registerCommand("spectra.openSettings", () => SpectraSettingsPanel.show(context.extensionUri, root, cli!)),
    vscode.commands.registerCommand("spectra.openModules", () => ModulesPanel.show(context.extensionUri, root, cli!)),
    vscode.commands.registerCommand("spectra.setProfile", async () => {
      const cur = statusBar!.profile;
      const pick = await vscode.window.showQuickPick(
        [{ label: "Debug", description: cur === "debug" ? "(aktif) window.devtools_in_prod = true" : "window.devtools_in_prod = true", value: "debug" as Profile },
         { label: "Release", description: cur === "release" ? "(aktif) window.devtools_in_prod = false" : "window.devtools_in_prod = false", value: "release" as Profile }],
        { placeHolder: `Derleme profili seçin (aktif: ${cur === "debug" ? "Debug" : "Release"})` }
      );
      if (!pick) return;
      statusBar!.setProfile(pick.value);
      vscode.commands.executeCommand("setContext", "spectra.profile", pick.value);
      applyProfile(root, pick.value);
      vscode.window.showInformationMessage(`Spectra derleme profili: ${pick.label}`);
    }),
    vscode.commands.registerCommand("spectra.setProfileDebug", () => vscode.commands.executeCommand("spectra.setProfile")),
    vscode.commands.registerCommand("spectra.setProfileRelease", () => vscode.commands.executeCommand("spectra.setProfile")),
    vscode.commands.registerCommand("spectra.buildDebug", () => { statusBar!.setProfile("debug"); vscode.commands.executeCommand("setContext", "spectra.profile", "debug"); applyProfile(root, "debug"); build(); }),
    vscode.commands.registerCommand("spectra.buildRelease", () => { statusBar!.setProfile("release"); vscode.commands.executeCommand("setContext", "spectra.profile", "release"); applyProfile(root, "release"); build(); }),
    vscode.commands.registerCommand("spectra.buildCurrentProfile", () => { applyProfile(root, statusBar!.profile); build(); }),
    vscode.commands.registerCommand("spectra.packageApp", () => { applyProfile(root, statusBar!.profile); cli!.run(["build", "--archive"], "package"); }),
    vscode.commands.registerCommand("spectra.runCi", () => cli!.run(["ci", "github"], "ci")),
    vscode.commands.registerCommand("spectra.runTypegen", () => cli!.run(["typegen"], "typegen")),
    vscode.commands.registerCommand("spectra.runDoctor", () => cli!.run(["doctor"], "doctor")),
    vscode.commands.registerCommand("spectra.prismOpenPanel", () => PrismPanel.show(context.extensionUri, prism)),
    vscode.commands.registerCommand("spectra.prismShow", () => prism.show()),
    vscode.commands.registerCommand("spectra.prismClear", () => prism.clear()),
    vscode.commands.registerCommand("spectra.prismSetProfile", () => prism.setProfile()),
    vscode.commands.registerCommand("spectra.prismExport", () => prism.export())
  );

  function build(): void { cli!.run(["build"], "build"); }
}

/** Debug/Release seçimini, hâlihazırda var olan `window.devtools_in_prod` alanına yazarak KALICI hâle getirir —
 * ayrı bir "profil" kavramı icat etmek yerine; dotnet/MSBuild'de yapılandırma seçiminin .csproj'a yazılması gibi. */
function applyProfile(root: string, profile: Profile): void {
  const cfg = readConfig(root);
  setPath(cfg, "window.devtools_in_prod", profile === "debug");
  writeConfig(root, cfg);
}

async function newProject(context: vscode.ExtensionContext): Promise<void> {
  const name = await vscode.window.showInputBox({ prompt: "Yeni Spectra projesinin adı", placeHolder: "uygulamam" });
  if (!name) return;
  const parent = await vscode.window.showOpenDialog({ canSelectFolders: true, canSelectFiles: false, openLabel: "Burada oluştur" });
  if (!parent || !parent[0]) return;
  const cliPath = vscode.workspace.getConfiguration("spectra").get<string>("cliPath", "spectra");
  const term = vscode.window.createTerminal({ name: "Spectra: new", cwd: parent[0].fsPath });
  term.show();
  term.sendText(`${cliPath} new ${JSON.stringify(name)}`);
  vscode.window.showInformationMessage("Proje oluşturulduktan sonra klasörü açın (Dosya → Klasör Aç…).");
}

export function deactivate(): void {
  cli?.dispose();
  statusBar?.dispose();
}
