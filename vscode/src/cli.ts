import * as cp from "child_process";
import * as vscode from "vscode";
import { readConfig } from "./project";

/** `spectra` komutunu, kalıcı bir `dev` alt süreci ve tek seferlik (build/typegen/doctor/ci) komutlar için yönetir. */
export class SpectraCli {
  private devProc: cp.ChildProcess | null = null;
  readonly output: vscode.OutputChannel;
  private readonly onDevStateChanged = new vscode.EventEmitter<boolean>();
  readonly onDevRunningChanged = this.onDevStateChanged.event;

  constructor(private readonly root: string) {
    this.output = vscode.window.createOutputChannel("Spectra");
  }

  private cliPath(): string {
    return vscode.workspace.getConfiguration("spectra").get<string>("cliPath", "spectra");
  }

  /** VS Code (Electron) kendi süreç ortamına GDK_BACKEND/GTK_* gibi değişkenler enjekte eder.
   * Bunları temizleyerek `spectra dev`'in normal terminaldekiyle birebir aynı pencere davranışıyla çalışmasını sağlarız. */
  private cleanEnv(): NodeJS.ProcessEnv {
    const env: NodeJS.ProcessEnv = { ...process.env };
    for (const k of [
      "GDK_BACKEND", "ELECTRON_RUN_AS_NODE", "CHROME_DESKTOP",
      "GTK_CSD", "GTK_MODULES", "GTK_PATH", "GTK_EXE_PREFIX",
      "GTK_DATA_PREFIX", "GIO_MODULE_DIR", "GDK_PIXBUF_MODULE_FILE", "LD_PRELOAD",
    ]) {
      delete env[k];
    }
    if (env.ORIGINAL_XDG_CURRENT_DESKTOP) {
      env.XDG_CURRENT_DESKTOP = env.ORIGINAL_XDG_CURRENT_DESKTOP;
    }
    // Linux'ta çerçevesiz pencere (decorations: false) için XWayland (x11) garantile
    if (process.platform === "linux" && env.DISPLAY) {
      try {
        const cfg = readConfig(this.root) as any;
        const win = cfg?.window || {};
        if (win.decorations === false && (!win.linux_backend || win.linux_backend === "auto")) {
          env.GDK_BACKEND = "x11";
        }
      } catch {
        // config okunamazsa varsayılana bırak
      }
    }
    return env;
  }

  private spawnOpts(): cp.SpawnOptions {
    return { cwd: this.root, shell: process.platform === "win32", env: this.cleanEnv() };
  }

  get devRunning(): boolean {
    return this.devProc !== null;
  }

  /** `spectra dev` başlatır; çıktı Output panelinde akar. Zaten çalışıyorsa önce durdurur. */
  start(): void {
    if (this.devProc) this.stop();
    this.output.show(true);
    const inspect = vscode.workspace.getConfiguration("spectra").get<boolean>("prism.inspectOnStart", true);
    const args = inspect ? ["dev", "--inspect"] : ["dev"];
    this.output.appendLine(`$ ${this.cliPath()} ${args.join(" ")}`);
    const proc = cp.spawn(this.cliPath(), args, this.spawnOpts());
    this.devProc = proc;
    this.onDevStateChanged.fire(true);
    proc.stdout?.on("data", (d) => this.output.append(d.toString()));
    proc.stderr?.on("data", (d) => this.output.append(d.toString()));
    proc.on("exit", (code) => {
      this.output.appendLine(`\n[spectra dev] çıktı (kod ${code})`);
      this.devProc = null;
      this.onDevStateChanged.fire(false);
    });
    proc.on("error", (err) => {
      vscode.window.showErrorMessage(`Spectra başlatılamadı: ${err.message}. "spectra.cliPath" ayarını kontrol edin.`);
      this.devProc = null;
      this.onDevStateChanged.fire(false);
    });
  }

  /** Çalışan `dev` sürecini durdurur (önce SIGTERM, 2 sn sonra hâlâ açıksa SIGKILL). */
  stop(): void {
    const proc = this.devProc;
    if (!proc) return;
    proc.kill();
    setTimeout(() => { if (this.devProc === proc) proc.kill("SIGKILL"); }, 2000);
  }

  /** Tek seferlik bir alt komutu çalıştırır (`build`, `typegen`, `doctor`, `ci`…); Output'a yazar ve exit kodunu döner. */
  async run(args: string[], label?: string): Promise<number> {
    this.output.show(true);
    this.output.appendLine(`$ ${this.cliPath()} ${args.join(" ")}`);
    return new Promise((resolve) => {
      const proc = cp.spawn(this.cliPath(), args, this.spawnOpts());
      proc.stdout?.on("data", (d) => this.output.append(d.toString()));
      proc.stderr?.on("data", (d) => this.output.append(d.toString()));
      proc.on("exit", (code) => {
        this.output.appendLine(`\n[${label ?? args[0]}] bitti (kod ${code ?? "?"})`);
        resolve(code ?? 1);
      });
      proc.on("error", (err) => {
        this.output.appendLine(`\n[${label ?? args[0]}] başlatılamadı: ${err.message}`);
        vscode.window.showErrorMessage(`Spectra çalıştırılamadı: ${err.message}. "spectra.cliPath" ayarını kontrol edin.`);
        resolve(1);
      });
    });
  }

  /** Tek seferlik bir alt komutu sessizce çalıştırıp stdout/stderr yakalar (UI panelleri için). */
  async execCapture(args: string[]): Promise<{ code: number; stdout: string; stderr: string }> {
    return new Promise((resolve) => {
      const proc = cp.spawn(this.cliPath(), args, this.spawnOpts());
      let stdout = "";
      let stderr = "";
      proc.stdout?.on("data", (d) => { stdout += d.toString(); });
      proc.stderr?.on("data", (d) => { stderr += d.toString(); });
      proc.on("exit", (code) => resolve({ code: code ?? 1, stdout, stderr }));
      proc.on("error", (err) => resolve({ code: 1, stdout, stderr: err.message }));
    });
  }

  dispose(): void {
    this.stop();
    this.output.dispose();
  }
}
