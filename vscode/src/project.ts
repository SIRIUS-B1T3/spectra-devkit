import * as fs from "fs";
import * as path from "path";
import * as vscode from "vscode";

export const CONFIG_FILENAME = "spectra.config.json";

/** Çalışma alanındaki ilk `spectra.config.json`'ı taşıyan klasörü döner (yoksa null). */
export function findProjectRoot(): string | null {
  const folders = vscode.workspace.workspaceFolders;
  if (!folders) return null;
  for (const f of folders) {
    const p = path.join(f.uri.fsPath, CONFIG_FILENAME);
    if (fs.existsSync(p)) return f.uri.fsPath;
  }
  return null;
}

export function configPath(root: string): string {
  return path.join(root, CONFIG_FILENAME);
}

/** config'i okur; yoksa boş nesne döner (çağıran taraf eksik anahtarları varsayılanla doldurur). */
export function readConfig(root: string): any {
  try {
    const raw = fs.readFileSync(configPath(root), "utf-8");
    return JSON.parse(raw);
  } catch {
    return {};
  }
}

/** config'i 2 boşluk girintiyle, UTF-8 ve sonda yeni satırla yazar — `spectra new`'in ürettiği biçimle aynı. */
export function writeConfig(root: string, data: any): void {
  const text = JSON.stringify(data, null, 2) + "\n";
  fs.writeFileSync(configPath(root), text, "utf-8");
}

/** İç içe "a.b.c" yolundan değer okur. */
export function getPath(obj: any, dotted: string): any {
  return dotted.split(".").reduce((o, k) => (o == null ? undefined : o[k]), obj);
}

/** İç içe "a.b.c" yoluna değer yazar; ara nesneler yoksa oluşturur. `undefined`/`""` verilirse anahtarı SİLER
 * (schema varsayılanı devreye girsin, dosyada gereksiz boş alan birikmesin). */
export function setPath(obj: any, dotted: string, value: any): void {
  const keys = dotted.split(".");
  const last = keys.pop()!;
  let cur = obj;
  for (const k of keys) {
    if (typeof cur[k] !== "object" || cur[k] === null) cur[k] = {};
    cur = cur[k];
  }
  if (value === undefined || value === "") delete cur[last];
  else cur[last] = value;
}
