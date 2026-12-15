# Güncelleme, geri alma ve kurtarma

[Kurulum](README.md) · [Veri akışı ve sınırlar](ARCHITECTURE.md)

## Güncelleme

1. `python -m mnemik doctor` ile veri klasörünü ve bağlı istemcileri görün. `python -m mnemik backup` ile bugünkü SQLite kopyasını yenileyin. Özel notları, ayarları ve kaynak dosyaları ayrıca yedekleyin.
2. Repo kökünde `git status --short` çalıştırın. Kendi değişikliklerinizi koruyun. Temiz bir kopyada `git pull --ff-only` kullanın.
3. Daha önce düzenlenebilir Python paketi kurduysanız aynı ortamda `python -m pip install -e .` çalıştırın. Önceki istemci listenizle `install` ve `verify` adımlarını tekrarlayın.
4. Açık uygulamaları yeniden bağlayın. 3.0 sunucusu `memory_save`, `memory_search`, `history_search` ve `brain_sync` sunar. `bg_chat` kaldırıldı. Önceki sürümden kalan araç listesi yeniden bağlanana kadar görünebilir.

## Beyni silmek istediğinizde

“Beyni sil” denince ajan önce kaldırma nedenini sorar, dosyaları ve sonuçları açıklar, ayrı onay bekler. Vazgeçmek için onay vermeyin. Sadece performans sorunu yaşıyorsanız `watch` veya `auto_recall` ayarını kapatmak yeterli olabilir.

| Önizleme komutu | Onaydan sonra |
|---|---|
| `python -m mnemik uninstall --clients codex` | Sadece Codex’in yönetilen ayarlarını geri alır. Ortak dizin kalır. |
| `python -m mnemik uninstall` | Yönetilen bağlantıları kaldırır. Veritabanı, notlar ve yedekler yerinde kalır. |
| `python -m mnemik uninstall --retire` | Tüm yönetilen bağlantıları kaldırır. Standart `~/.mnemik` klasörünü önizlemede yazan kurtarma konumuna taşır. |

**Önizleme silme işlemi yapmaz.** `change` etkilenen ayar dosyalarını, `disconnect` bağlantıları, `home_contents` taşınacak klasör içeriğini, `recoverable_at` kurtarma yolunu gösterir. Bir dosyayı başta Mnemik oluşturduysa ve içeriği sonradan değişmediyse kaldırma bu dosyayı kaldırabilir. Ayrı bir kullanıcı onayı aldıktan sonra aynı komuta `--reason "kısa gerekçe" --confirm KOD` ekleyin. KOD yerine güncel önizlemedeki `confirmation` değerini kullanın. Komut geçmişi için hassas bir gerekçe yazmayın.

Tam kaldırmayı ayrı bir terminalden yapın. Önce bağlı ajanları ve izleyiciyi kapatın. Geçici `--bridge` izleyicisi açıksa `config.json` içinde `"watch": false` yapıp izleyicinin çıkmasını bekleyin. Önizlemeyi tekrar alın. Kayıt açıkken taşımaya, değişmiş ayarlara veya bozuk yedeğe karşı korumalar işlemi durdurabilir.

### Neler korunur?

- `installation.json` ve `restore/` yönetilen ayarların geçmişini tutar. Dosya değişmediyse ilk kopyası geri yüklenir. Başka ayarlar değiştiyse yalnızca tanınan bölüm ayrılır. Mnemik bölümü elle değiştirildiyse dosyayı inceleyin. Bozuk JSON veya TOML dosyasını boş dosyayla değiştirmeyin.
- 2.x’ten geçişte tanınan eski bloklar ayrılır. Uyumlu bir `.mnemik.bak` varsa kullanılabilir. Eksik eski yedekler, platformun iç durumu ve daha önce modele gitmiş içerik birebir geri alınamaz.
- Tam kaldırma geri alınabilir. Kurtarma dizinini otomatik olarak yok etmez. Harici kasalar, özgün sohbetler, Takeout arşivleri, repo ve Python kurulumu yerinde kalır. Özel `MNEMIK_HOME` için yalnızca bağlantıları ayırın. Paketi ayrıca kurduysanız bağlantıları kaldırdıktan sonra `python -m pip uninstall mnemik` ile kaldırabilirsiniz.
- Bir bağlantıyı kaldırmak daha önce ortak dizine eklenmiş içeriği silmez. Diğer ajanlar kullanmaya devam ediyorsa ilgili `codex_roots` veya `antigravity_roots` yolunu da yapılandırmadan çıkarın.

## Yedekten dönüş

`backups/` üç günlük döner SQLite kopyası için üç yuva kullanır. Yedekleme `PRAGMA quick_check` ile doğrulanır. Çalışılmayan günlerde yedek oluşmayabilir. Aynı diskteki kopyalar, disk kaybına karşı yeterli değildir.

1. Tüm ajanları ve izleyicileri kapatın. Mevcut veri klasörünün ayrı bir kopyasını alın.
2. Tam kaldırmayı geri almak için kurtarma klasörünü yalnızca hedef boşsa eski adına döndürün. Mevcut bir kasanın üzerine yazmayın.
3. Sadece veritabanını kurtaracaksanız mevcut `memory.sqlite3` ve varsa `-wal` ve `-shm` eşlerini bir arada ayrı bir yere taşıyın. Doğrulanmış kopyayı `memory.sqlite3` olarak yerine kopyalayın. Eşitlemeden önce kasayı aynı tarihteki notlarla karşılaştırın.
4. Gerekirse `install` ile yeniden bağlayın. `doctor`, `verify` ve bilinen bir aramayla doğrulayın.

## Sorun giderme

- **Son sohbet görünmüyor.** İstemcinin diske kaydetmesini bekleyin. `python -m mnemik sync` çalıştırın ve doğru kaynağı seçin. Arşiv için `--deep` kullanın.
- **İzleyici güncellenmiyor.** `doctor` içindeki `watch_heartbeat_utc` ve `last_watch_error` alanlarına bakın. `healthy` tek başına açık uygulamanın durumunu kanıtlamaz.
- **Sunucu açılamıyor.** Aynı Python ile `python -m mnemik --version` çalıştırın. Taşınan klasör veya ortam için yeniden kurun. `verify --clients codex` gibi kapsamlı olmayan bir kontrol deneyin.
- **Geliştirici testi.** `python -m unittest discover -s tests -v` geçici profillerde kurulum, geri alma, çevrimdışı kullanım, arama ve eşitlemeyi sınar.
