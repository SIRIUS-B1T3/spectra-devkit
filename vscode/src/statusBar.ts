import * as vscode from "vscode";

export type Profile = "debug" | "release";

/** Alt durum çubuğu: [ ⚙ Debug ▾ ] [ ▶ Başlat ] [ 📦 Derle ] — klasik MSBuild/dotnet şerit düzenine benzer. */
export class SpectraStatusBar {
  private readonly profileItem: vscode.StatusBarItem;
  private readonly runItem: vscode.StatusBarItem;
  private readonly buildItem: vscode.StatusBarItem;
  private _profile: Profile;

  constructor(defaultProfile: Profile) {
    this._profile = defaultProfile;
    this.profileItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 100);
    this.profileItem.command = "spectra.setProfile";
    this.profileItem.tooltip = "Derleme profilini değiştir (Debug/Release)";

    this.runItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 99);
    this.runItem.command = "spectra.start";

    this.buildItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 98);
    this.buildItem.text = "$(package) Derle";
    this.buildItem.tooltip = "spectra build (seçili profille)";
    this.buildItem.command = "spectra.buildCurrentProfile";

    this.setDevRunning(false);
    this.render();
  }

  get profile(): Profile { return this._profile; }
  setProfile(p: Profile): void { this._profile = p; this.render(); }

  setDevRunning(running: boolean): void {
    this.runItem.text = running ? "$(debug-stop) Durdur" : "$(play) Başlat";
    this.runItem.command = running ? "spectra.stop" : "spectra.start";
    this.runItem.tooltip = running ? "spectra dev sürecini durdur" : "spectra dev başlat";
  }

  private render(): void {
    this.profileItem.text = `$(gear) Spectra: ${this._profile === "debug" ? "Debug" : "Release"} ▾`;
  }

  show(): void {
    this.profileItem.show();
    this.runItem.show();
    this.buildItem.show();
  }

  dispose(): void {
    this.profileItem.dispose();
    this.runItem.dispose();
    this.buildItem.dispose();
  }
}
