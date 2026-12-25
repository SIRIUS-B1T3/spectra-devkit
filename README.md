# Spectra DevKit

Spectra masaüstü framework'ü için geliştirici araçları:
- **Prism (`src/spectra_prism/`)**: Çalışan Spectra uygulamasını `spectra.core.probe` sözleşmesi üzerinden izleyen, derleyici biçimli anomali tanıları üreten çalışma zamanı gözlemcisi.
- **VS Code Eklentisi (`vscode/`)**: Başlat/Durdur, Debug/Release derleme, görsel ayarlar ve Prism **Problems** entegrasyonu.

Çekirdeğe yalnızca kararlı `probe` ve `tool.json` sözleşmesi üzerinden bağlıdır; derlenen uygulamalara girmez.

## Kurulum ve Yerel Geliştirme

```bash
# Son kullanıcı (yayınlanmış uyumlu sürümü kurar):
spectra devkit install
spectra devkit status

# Workspace / yerel geliştirme (kaynak dizinini doğrudan bağlar):
spectra devkit link ../spectra-devkit/src
spectra dev --inspect
```

- Belgeler: [docs/prism.md](docs/prism.md)
- Testler: `SPECTRA_CORE=../spectra python3 -m unittest discover -s tests -t .`
- Lisans: [GPL-3.0](LICENSE)
