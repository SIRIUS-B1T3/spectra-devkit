# Prism — çalışan uygulamanın içini gösteren DevKit

> Prizma ışığı spektrumuna ayırır; Prism de çalışan Spectra uygulamasını katmanlarına ayırıp neyin neden yavaşladığını
> **ölçülmüş gerçeklerle** gösterir. Yalnız **geliştirmede** çalışır; derlemelerden otomatik dışlanır.

```bash
spectra dev --inspect            # balanced profil (config: prism.profile)
spectra dev --inspect=deep       # profil seçerek
spectra prism tail               # anomaliler canlı, derleyici biçiminde (--events: ham olaylar da)
spectra prism status | snapshot | export | hooks | rules
```
VS Code eklentisi: durum çubuğunda `Prism: N`, anomaliler **Problems** paneline gerçek dosya/satırıyla düşer
(`Spectra: Başlat` varsayılan olarak `--inspect` açar; `spectra.prism.inspectOnStart`).

## Ne ölçer

| Kategori | Kaynak | Ölçülen | Varsayılan kural (eşik: ayarlanır) |
|---|---|---|---|
| `vfs` | `res://`/`app://` isteği (`App` kaynak işleyicisi, **GUI thread'i**) | süre, durum, bayt | **P0101** `VFS_SLOW_RESOURCE` uyarı 16,6 ms · hata 50 ms |
| `ipc` | JS→Python komut çağrısı | **sıra bekleme** ve **çalışma** süresi ayrı | **P0201** yavaş gövde (100/500 ms) · **P0202** havuz doygun (20/100 ms) |
| `error` | yakalanmamış istisna / geçersiz parametre | tür, mesaj, **istisnanın gerçek satırı** | **P0301** |
| `loop` | asyncio olay döngüsü gecikmesi | gecikme | **P0401** (35/100 ms) |
| `metrics` | 1 Hz süreç örneği | RSS, CPU %, thread sayısı | **P0501** bellek (varsayılan KAPALI) |
| `lifecycle` | hazır/kapanış | — | — |

Sürücüler ve üçüncü taraflar `probe.emit("window", "resize", …)` ile kendi kategorilerini ekleyebilir; Prism bilmediği
kategoriyi **yok sayar** (hata vermez).

**Profiller:** `minimal` (hata + yaşam döngüsü) · `balanced` (+ipc, vfs) · `performance` (+döngü, metrikler) · `deep` (hepsi) ·
`custom` (`prism.setCategories`). Kapalı kategori **toplama anında** elenir (olay hiç oluşturulmaz).

## Anomali çıktısı (derleyici biçimi)

_Aşağıdaki çıktı **biçimi** gösterir; dosya adları, satır numaraları ve değerler örnektir. Gerçek çıktıdaki konumlar çalışma anında ölçülür._

```
error[P0101]: VFS_SLOW_RESOURCE
  --> spectra/core/app.py:105 (on_resource)
     |
105  | with probe.span("vfs", "resource", url=url.split("?", 1)[0], method=method) as sp:
     | ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
   = blocked-at spectra/core/vfs.py:84 in handle   data = f.read()
   = metrics: value=142.38ms | warn=16.60ms | error=50.00ms | over=+92.38ms
   = context: url=res://app/stream/frame.bin | method=GET | status=200 | bytes=614400 | thread=MainThread
   = note: ≈8 kare süresi (TAHMİN: süre / 16,67 ms; ölçülmüş kare düşmesi değil)
```
`blocked-at`, **watchdog'un** eşik aşılırken thread yığınını örneklemesiyle bulunan **gerçek** satırdır; IPC anomalileri
kullanıcı komutunun `def` satırına (dekoratör değil) işaret eder. Aynı yerdeki tekrarlar 2 sn içinde **birleştirilir** (`×N`).

## Mimari

```
çekirdek (spectra.core.probe)  ──olay──▶  Prism (spectra.prism)  ──JSON-RPC 127.0.0.1──▶  CLI · VS Code · (panel)
  emit / span / register_sink              halka tampon (60 sn)                           
  Prism'i BİLMEZ                           sınırlı kuyruk → analiz thread'i → kurallar
                                           watchdog · döngü gecikmesi · metrikler
```
* **Sıfır yük (kapalıyken):** çağrı noktaları `if probe.ENABLED` / `probe.wants(cat)` ile korunur — tek bool okuması. `span()` kapalıyken paylaşılan no-op döner.
* **Açıkken bile ana akışı bloke etmez:** yakalama yolu yalnız halka tampona ekler ve **sınırlı** kuyruğa atar; dolarsa olay atılır ve `dropped` sayılır. Kural değerlendirme, biçimleme, diske yazma, ağ: ayrı thread. Her istemcinin bildirim kuyruğu da sınırlı: yavaş istemci yalnız kendi mesajlarını kaybeder.
* **Platform bağımsız:** kancalar platformdan bağımsız katmanlarda (`App`, `Router`). Bellek ölçümü `spectra/prism/_platform/{linux,windows,macos}.py` (Windows/macOS yolları **gerçek makinede doğrulanmadı**; macOS tepe değeri verir, `rss_kind` alanı bunu söyler).
* **Güvenlik:** yalnız `127.0.0.1`; oturum başına rastgele **token** (`.prism/session.json`, 0600, `.gitignore`'da); IPC **parametre değerleri hiç toplanmaz**; `token/password/secret/api_key/authorization/cookie` adlı alanlar `***` olur. Prism **gözlem** odaklıdır: süreci durdurma/değiştirme komutu yoktur.
* **Framework güncellenince bozulmaması:** (1) çekirdek ile Prism arasındaki tek sözleşme `probe` (olay şeması **yalnız eklemeli** evrilir, `v` alanı taşır); (2) `attach()` uygulamadan yalnız isteğe bağlı birkaç alan okur; (3) eksik/bilinmeyen alan ve kategori sessizce atlanır; (4) istemci–sunucu **protokol sürümü pazarlığı** yapılır, ortak sürüm yoksa `-32010` ile **net hata** döner (editörde "uyumsuz" görünür); (5) ayar dosyaları `schema_version` taşır ve otomatik taşınır, bozuk/yeni dosya varsayılana düşer. Yöntemi değiştiren büyük güncellemelerde `PROTOCOL_VERSION` artar.

## Proje verisi (`.prism/`)
`settings.json` (profil, tampon süresi, saklama), `rules.json` (yalnız varsayılandan **farklı** alanlar), `sessions/` (anomali/elle dökümler; en yeni `retention`=20 tutulur), `session.json` (canlı bağlantı bilgisi — commit edilmez).
Çalışma zamanındaki değişiklikler (profil/kural) **oturuma özgüdür** ve oturum dökümüne `config_changes` olarak yazılır; kalıcı yapmak için `--persist`.

Şartlı takip noktası = kural: `{"code":"U1","cat":"ipc","event":"call","metric":"f.run_ms","warn":50,"match":{"method":"render"},"snapshot":true}` — tetiklenince oturumu otomatik diske döker (10 sn'de en çok bir).

## Raporlardan neyi neden değiştirdik

| Rapor önerisi | Karar |
|---|---|
| Anomali metninde "süreç `D` (disk sleep) durumuna girdi", "8 kare düştü" | **Çıkarıldı.** İşletim sistemi süreç durumu ve gerçek kare düşmesi ölçülmüyor; uydurma tanı güveni zedeler. Yalnız ölçülenler yazılır; kare sayısı "TAHMİN" etiketlidir. |
| `core/vfs.py:84` gibi sabit satırlı örnek | **Gerçek mekanizma:** watchdog, yavaş span sürerken thread yığınını örnekler → gerçek bloke satırı. |
| GTK'ya özgü bağımsız pencere, `linux_webkit.py`/Cairo/`_apply_gpu_policy` kancaları | **Platformdan bağımsız:** kancalar `App`/`Router` katmanında; panel için GTK yerine eklenti/CLI. Sürücüye özgü kancalar sürücünün `probe.emit` çağırmasıyla eklenir (henüz yok). |
| "Sıfır genel gider" | **"Kapalıyken tek bool okuması"** olarak düzeltildi (dürüst iddia). |
| Sabit 16,6 / 35 / 150 MB eşikleri | **Varsayılan**, projeye göre ayarlanır; 150 MB kuralı varsayılan **kapalı**. |
| Unix soketi / localhost TCP | **Yalnız loopback TCP + token** (Windows'ta Unix soketi yok; tek yol = tek davranış). |
| Python fonksiyon çağrı zincirleri, dosya sistemi, subprocess izleme (devkit raporu) | **Ertelendi.** Her çağrıyı izlemek (`sys.setprofile`) kapalı bile olsa ağır ve "düşük yük" ilkesiyle çelişir. Hakimiyet alanı: VFS, IPC, hata, döngü, metrik. |
| Correlation Engine, Execution Graph, Code/Behavior Volatility, Dependency Impact, SQLite deposu | **Ertelendi** (Faz sonrası). Temel olmadan karmaşıklık: önce ölçüm + kural + sunum. Şimdilik IPC çağrıları ve hatalar `method` alanıyla ilişkilenir; zorla birleştirme yok. |
| 8 ayrı Inspector + üçüncü taraf Inspector API | Çekirdek **`probe` kategorileri** olarak sadeleştirildi; üçüncü taraf = `probe.emit`/`register_sink` (kararlı yüzey). |

## Durum

**Var ve test edilmiş:** probe sözleşmesi · motor (halka tampon, sınırlı kuyruk, kurallar, watchdog, döngü gecikmesi, metrikler, döküm/saklama) · JSON-RPC sunucusu (token, sürüm pazarlığı, abonelik/replay) · `spectra prism` CLI · gerçek uygulama sürecinde uçtan uca doğrulama · derlemeden dışlama.
**Var ama gerçek ortamda denenmedi:** VS Code köprüsü (derleniyor, protokolü Python istemcisiyle aynı; VS Code içinde çalıştırılmadı) · Windows/macOS bellek ölçümü.
**Henüz yok (sıradaki):** Watch/zaman çizelgesi **paneli** (eklenti webview'ı), satır içi ipuçları (inlay hints), sürücü kancaları (pencere/çizim), kalıcı SQLite geçmişi + oturum karşılaştırma, korelasyon/analiz katmanı.
