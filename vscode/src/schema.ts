import * as fs from "fs";
import * as path from "path";
import * as vscode from "vscode";
import { SpectraCli } from "./cli";
import { configPath, readConfig, writeConfig } from "./project";

/**
 * IntelliSense'in dayandığı iki şey: (1) `spectra.schema.json`'ın PROJEDEKİ spectra sürümüyle güncel olması,
 * (2) `spectra.config.json`'ın başında `"$schema": "./spectra.schema.json"` bulunması — VS Code'un YERLEŞİK JSON
 * dil desteği bunu görünce otomatik tamamlama + hover açıklamalarını kendisi sağlar, ek bir eklenti mekanizması
 * gerekmez. Bu yüzden burada "şema kaydı" değil, bu iki koşulu taze tutmak yeterli ve en sağlam yoldur (bir
 * `jsonValidation` katkısındaki paket-içi kopya, kullanıcının spectra sürümüyle her zaman eşleşmeyebilir).
 */
export async function ensureSchema(root: string, cli: SpectraCli, silent = true): Promise<void> {
  const code = await cli.run(["schema"], "schema");
  if (code !== 0) {
    if (!silent) vscode.window.showWarningMessage("spectra schema çalıştırılamadı; IntelliSense güncel olmayabilir.");
    return;
  }
  const cfg = readConfig(root);
  if (!cfg.$schema) {
    const ordered: any = { $schema: "./spectra.schema.json", ...cfg };
    writeConfig(root, ordered);
  }
}

export function schemaFileExists(root: string): boolean {
  return fs.existsSync(path.join(root, "spectra.schema.json"));
}
