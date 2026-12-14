# OmniBrain (Türkçe Sürüm)

**Yapay zeka kodlama ajanları için sıfır boşta tüketimli, kota dostu yerel kalıcı hafıza, çift yönlü Obsidian Kasası ve çoklu ajan bağlam motoru.**

**Google Antigravity**, **OpenAI Codex** ve **Claude Code** ile klasörden bağımsız (global) çalışır. Arka planda sürekli çalışan ağır servis yok, boşta CPU/RAM tüketimi yok, indeksleme sırasında **0 LLM token** harcar. Saf Python 3.11+ standart kütüphanesi ve SQLite FTS5 ile geliştirilmiştir (sıfır `pip` bağımlılığı).

> 🌍 **English edition / İngilizce sürüm:** [tufan4/omni-brain](https://github.com/tufan4/omni-brain)

## Neden OmniBrain v2.0?

1. **Sıfır Boşta Tüketim (Olay Güdümlü Mimari):**
   - Arka planda sürekli dönen döngü, zamanlayıcı (cron) veya gizli yapay zeka çağrısı **yoktur**.
   - Sadece siz bir yapay zekaya mesaj yazdığınızda (`PreInvocation`, tur başına yalnızca 1 kez) ve yanıt tamamlandığında (`Stop`) ~130ms çalışıp kapanır.
   - Yapay zekaya yazmadığınız sürece **%0 CPU, 0 MB RAM ve 0 kota/limit** tüketir.
2. **Siz Demeden Otomatik & Akıllı Hatırlama (Limit Yemeden):**
   - Yerel SQLite FTS5 + BM25 aramasıyla yalnızca o anki mesajınızla gerçekten ilgili kural, karar ve geçmiş bilgisini çeker.
   - En fazla `1.200` karakter (~250–300 token) sınırıyla çalışır; `"tamam"`, `"evet"`, `"devam"` gibi kısa mesajları atlar, aynı sohbette aynı hafızayı asla ikinci kez enjekte etmez.
   - Alakalı kayıt yoksa **0 token** enjekte eder.
3. **Çift Yönlü Obsidian Kasası (`~/.omni-brain/vault`):**
   - Tüm kalıcı kurallar, mimari kararlar, hata çözümleri ve projeler otomatik olarak Obsidian uyumlu Markdown notlarına (`[[wikilink]]`, YAML üstbilgi, `00-Dashboard.md` Kontrol Paneli, renk kodlu Graph View) yansıtılır.
   - **Obsidian içinde `06-Inbox/` klasörüne kendiniz not yazın veya mevcut notları düzenleyin:** Bir sonraki sorunuzda OmniBrain değişikliği SHA-1 hash kontrolüyle (<5ms, 0 token) algılayıp SQLite hafızasına otomatik aktarır.
4. **Çoklu Ajan Geçmişini Otomatik İndeksleme:**
   - Aktif ve arşivlenmiş Antigravity sohbetlerini, artifact dosyalarını, GPT Codex oturumlarını ve ekli proje dokümanlarını (`STATE.md`, `ARCHITECTURE.md`, `README.md`) **0 LLM token** ile salt-okunur tarar.
5. **Eski Kararları Otomatik Emekliye Ayırma (`supersedes`):**
   - Bir mimari karar veya kural değiştiğinde `supersedes` parametresi eski kaydı otomatik pasife alır; hem SQLite aramasından düşer hem Obsidian notu güncellenir.
6. **Tamamen Yerel ve Özel:**
   - Kod bu repoda, kişisel verileriniz (`memory.sqlite3`, `vault/`, `notes/`, `config.json`) ise tamamen ayrı olarak `~/.omni-brain/` (`OMNIBRAIN_HOME`) klasöründe tutulur.

## Hızlı Kurulum

**Gereksinim:** Python 3.11+ (ek paket gerekmez). İsteğe bağlı: Görsel bilgi grafiği (Graph View) ve Kontrol Paneli için [Obsidian](https://obsidian.md/).

```bash
git clone https://github.com/tufan4/omni-brain-tr.git
cd omni-brain-tr

# 1. Yerel sohbet geçmişini ve Obsidian kasasını indeksle (salt-okunur, 0 LLM token)
python -m omnibrain sync

# 2. Global MCP sunucusu + sıfır boşta tüketimli Antigravity hook'ları + Obsidian kasası + kısa hafıza kuralı kur
python -m omnibrain install --clients antigravity codex --rules
# İsteğe bağlı Claude Code eklemek için: --clients antigravity codex claude

# 3. Kurulum, kasa, hook ve indeks sağlığını doğrula
python -m omnibrain doctor
```

Yapay zeka istemcinizi bir kez yeniden başlattığınızda `omnibrain` MCP araçları ve otomatik hafıza kancaları devreye girer.

## Sıfır Boşta Tüketimli Akış Nasıl Çalışır?

```text
Siz yapay zekaya mesaj gönderirsiniz
   └──▶ PreInvocation hook (sadece invocationNum == 0, ~140ms, 0 LLM token)
          ├── Obsidian kasasında elle düzenleme var mı kontrol eder (<5ms)
          ├── SQLite FTS5 ile ilgili kural/karar/geçmişi arar
          ├── Aynı sohbette tekrar enjeksiyonu engeller + 1.200 karakter sınırı uygular
          └── Yalnızca gerekliyse kısa özet enjekte eder (yoksa 0 token)

Yapay zeka yanıtını bitirir
   └──▶ Stop hook (sadece fullyIdle == true, ~130ms, 0 LLM token)
          ├── YALNIZCA biten sohbeti ve artifact'larını hızlıca indeksler
          ├── Aktif çalışma klasöründeki STATE.md / ARCHITECTURE.md dosyalarını günceller
          └── {"decision": "allow"} dönerek kapanır — arka planda hiçbir işlem kalmaz
```

## CLI Komutları

```bash
# Tüm kaynakları ve Obsidian kasasını 0 token ile artımlı senkronize et
python -m omnibrain sync

# Kayıtlı kural, karar ve hata çözümlerinde Türkçe/İngilizce arama yap
python -m omnibrain search "deploy" --kind decision

# Geçmiş Antigravity/Codex sohbetlerinde ve artifact'larda ara
python -m omnibrain history "otomasyon"

# Kalıcı karar/not kaydet (anında Obsidian Kasasına ve Kontrol Paneline yansır)
python -m omnibrain save --kind decision --title "Hosting kararı" --body "Statik projelerde Cloudflare Pages kullan." --project ajans

# Çift yönlü Obsidian Kasasını yönet
python -m omnibrain vault path
python -m omnibrain vault sync
python -m omnibrain vault export
python -m omnibrain vault register

# Harici bir proje klasörünü doküman indeksine ekle
python -m omnibrain add-project "/proje/yolu"

# Sistem sağlığını, kurulu yolları ve kural bütçesini kontrol et
python -m omnibrain doctor

# Global MCP ve hook kayıtlarını temizce kaldır
python -m omnibrain uninstall --clients antigravity codex
```

## MCP Araçları

| Araç | Görevi |
| :--- | :--- |
| `memory_search` | Aktif hafıza kayıtları ve Obsidian notları üzerinde Türkçe/İngilizce normalize BM25 araması |
| `memory_save` | Kural, karar, çözüm veya notu SQLite + Obsidian Kasasına anında kaydet (`supersedes` destekli) |
| `history_search` | Aktif ve arşivlenmiş geçmiş sohbetler, artifact'lar ve proje dokümanlarında isteğe bağlı arama |
| `bg_chat` | Ağır işler için arka planda Antigravity sohbeti başlat (`create`), listele (`list`), kontrol et (`status`) |
| `brain_sync` | Hızlı 0-token artımlı indeksleme (Obsidian dahil) çalıştır ve sağlık istatistiklerini döndür |

## Sık Sorulanlar

- **Yapay zeka limitimi (kotamı) yer mi?** Hayır. İndeksleme, arama ve Obsidian senkronizasyonu tamamen yerel SQLite FTS5 ile yapılır (**0 LLM API çağrısı**). Otomatik hatırlama ise tur başına en fazla 1.200 karakterle sınırlıdır ve alakasız sorularda hiç devreye girmez.
- **Bilgisayarımı yavaşlatır mı?** Hayır. Arka planda çalışan servis (daemon) yoktur. Obsidian kapalıyken 0 MB RAM harcar; Obsidian'ı sadece notlarınıza/grafiğinize görsel olarak bakmak istediğinizde açabilirsiniz.

## Testler

```bash
python -m unittest discover -s tests -v
```

## Lisans

MIT — ayrıntılar için [LICENSE](LICENSE).
