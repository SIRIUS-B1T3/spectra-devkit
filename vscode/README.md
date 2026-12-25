# Spectra — VS Code eklentisi

`spectra` komutunu editöre gömer: dotnet/MSBuild'in Visual Studio'ya yerleşik olması gibi, projenin
`spectra.config.json`'ını görsel bir arayüzden yönetin; ayrı bir terminale gerek kalmadan başlatın, durdurun,
derleyin.

## Özellikler

- **Durum çubuğu**: `⚙ Spectra: Debug ▾` (profil seçimi) · `▶ Başlat` / `⏹ Durdur` (`spectra dev`) · `📦 Derle`.
- **Ayarlar penceresi** (`Spectra: Ayarlar…`): `spectra.config.json`'ı tek bir webview'da, kendi başlıkları olan
  kartlar hâlinde düzenleyin — **Uygulama** (kimlik, ad, sürüm, şirket, telif, simge), **Pencere** (boyut,
  çerçeve, saydamlık), **Derleme** (derleyici, mod, çıktı), **İmzalama** (Windows signtool / macOS codesign),
  **Git/CI** (GitHub Actions iş akışı üretimi). Her değişiklik anında dosyaya yazılır.
- **IntelliSense**: etkinleştirildiğinde `spectra schema` çalıştırılıp projenin kendi `spectra.schema.json`'ı
  tazelenir ve `spectra.config.json`'a `$schema` eklenir — VS Code'un yerleşik JSON desteği otomatik tamamlama ve
  hover açıklamalarını bundan itibaren kendisi sağlar.
- **Komut Paleti**: `Spectra: Başlat/Durdur/Derle (Debug|Release)/Ayarlar/Yeni proje/CI üret/typegen/doctor`.

- **Prism (DevKit)**: `Başlat` varsayılan olarak `spectra dev --inspect` çalıştırır; yavaş VFS/IPC, olay döngüsü gecikmesi ve hatalar
  **Problems** paneline gerçek dosya/satırıyla düşer (durum çubuğu `Prism: N`). Komutlar: *Anomalileri göster/temizle*, *İzleme profili seç*, *Oturumu dışa aktar*.
  Ayrıntı: `docs/prism.md`. ⚠ Bu köprü derleniyor ancak VS Code içinde henüz çalıştırılarak denenmedi.

## Debug/Release nasıl çalışır?

Ayrı bir "build profili" alanı icat edilmedi: seçim, var olan `window.devtools_in_prod` anahtarına yazılır
(Debug → `true`, Release → `false`) — dotnet/MSBuild'de yapılandırma seçiminin `.csproj`'a yazılması gibi, seçim
her zaman `spectra.config.json`'da görünür ve şeffaftır.

## Gereksinimler

- `spectra` komutu PATH'te olmalı (veya `spectra.cliPath` ayarıyla tam yol verilmeli).
- Çalışma alanında bir `spectra.config.json` bulunmalı (yoksa `Spectra: Yeni proje…`).

## Geliştirme

```bash
cd editor/vscode-spectra
npm install
npm run compile      # ya da: npm run watch
```
VS Code'da `F5` ile "Extension Development Host" açıp test edin.
