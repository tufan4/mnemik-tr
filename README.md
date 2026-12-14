# Mnemik (Türkçe Sürüm)

[![CI](https://github.com/tufan4/mnemik-tr/actions/workflows/ci.yml/badge.svg)](https://github.com/tufan4/mnemik-tr/actions/workflows/ci.yml)

**Yapay zeka kodlama ajanları için sıfır boşta tüketimli, kota dostu yerel kalıcı hafıza, çift yönlü Obsidian Kasası ve çoklu ajan bağlam motoru.**

**Google Antigravity**, **OpenAI Codex** ve **Claude Code** ile klasörden bağımsız (global) çalışır. Arka planda sürekli çalışan ağır servis yok, boşta CPU/RAM tüketimi yok, indeksleme sırasında **0 LLM token** harcar. Saf Python 3.11+ standart kütüphanesi ve SQLite FTS5 ile geliştirilmiştir (sıfır `pip` bağımlılığı).

> 🌍 **English edition / İngilizce sürüm:** [tufan4/mnemik](https://github.com/tufan4/mnemik)

## Neden Mnemik?

1. **Sıfır Boşta Tüketim (Olay Güdümlü Mimari):**
   - Arka planda sürekli dönen döngü, zamanlayıcı (cron) veya gizli yapay zeka çağrısı **yoktur**.
   - Sadece siz bir yapay zekaya mesaj yazdığınızda (`PreInvocation`, tur başına yalnızca 1 kez) ve yanıt tamamlandığında (`Stop`) ~140 ms çalışıp kapanır.
   - Yapay zekaya yazmadığınız sürece **%0 CPU, 0 MB RAM ve 0 kota/limit** tüketir.
2. **Siz Demeden Otomatik & Akıllı Hatırlama (Limit Yemeden):**
   - Yerel SQLite FTS5 + BM25 araması ve sorgu odaklı `snippet()` kesitleriyle yalnızca o anki mesajınızla gerçekten ilgili kural, karar ve geçmiş bilgisini çeker.
   - En fazla `1.200` karakter (~250–300 token) sınırıyla çalışır; `"tamam"`, `"evet"`, `"devam"` gibi kısa mesajları atlar, aynı sohbette aynı hafızayı asla ikinci kez enjekte etmez.
   - Alakalı kayıt yoksa **0 token** enjekte eder.
3. **Çift Yönlü Obsidian Kasası (`~/.mnemik/vault`):**
   - Tüm kalıcı kurallar, mimari kararlar, hata çözümleri ve projeler otomatik olarak Obsidian uyumlu Markdown notlarına (`[[wikilink]]`, YAML üstbilgi, `00-Dashboard.md` Kontrol Paneli, renk kodlu Graph View) yansıtılır.
   - **Obsidian içinde not ekleyin, düzenleyin veya silin:** Mnemik bir sonraki sorunuzda değişikliği SHA-1 hash kontrolüyle (<5 ms, 0 token) algılayıp SQLite hafızasına aktarır; sildiğiniz notları otomatik arşivler.
4. **Sıfır Token ile Anlık `#hatirla` / `#kural` Yakalama:**
   - Sohbette mesajınızın içine `#hatirla: ...`, `#kural: ...`, `#remember: ...` veya `#rule: ...` yazmanız yeterli — yanıt bitiminde LLM çağrısı yapmadan otomatik olarak SQLite + Obsidian Kasasına kaydedilir.
5. **Çoklu Ajan Geçmişi ve Bayat Veri Koruması:**
   - Aktif/arşivlenmiş Antigravity sohbetlerini, artifact'ları, GPT Codex oturumlarını ve proje dokümanlarını (`STATE.md`, `ARCHITECTURE.md`, `README.md`) **0 LLM token** ile tarar.
   - `supersedes` ve `forget` komutlarıyla eski kararları hem SQLite'dan hem Obsidian'dan temizce emekliye ayırır.
6. **Tamamen Yerel ve Özel:**
   - Kod bu repoda, kişisel verileriniz (`memory.sqlite3`, `vault/`, `notes/`, `config.json`) ise tamamen ayrı olarak `~/.mnemik/` (`MNEMIK_HOME`) klasöründe tutulur.

## Hızlı Kurulum

**Gereksinim:** Python 3.11+ (ek paket gerekmez). İsteğe bağlı: Görsel bilgi grafiği (Graph View) ve Kontrol Paneli için [Obsidian](https://obsidian.md/).

```bash
git clone https://github.com/tufan4/mnemik-tr.git
cd mnemik-tr

# İsteğe bağlı: `mnemik` komutunu doğrudan terminale ekle (0 harici paket)
pip install -e . --no-deps

# 1. Yerel sohbet geçmişini ve Obsidian Kasasını indeksle (salt-okunur, 0 LLM token)
python -m mnemik sync

# 2. Global MCP + sıfır boşta tüketimli Antigravity hook'ları + Obsidian Kasası + istemci kuralları kur
python -m mnemik install --clients antigravity codex --rules
# Claude Code eklemek için: --clients antigravity codex claude --rules

# 3. Kurulum, kasa, hook, kural ve indeks sağlığını doğrula
python -m mnemik doctor
```

Yapay zeka istemcinizi bir kez yeniden başlattığınızda `mnemik` MCP araçları ve otomatik hafıza kancaları devreye girer.

## Sıfır Boşta Tüketimli Akış Nasıl Çalışır?

```text
Siz yapay zekaya mesaj gönderirsiniz
   └──▶ PreInvocation hook (sadece invocationNum == 0, ~140ms, 0 LLM token)
          ├── Obsidian Kasasını SHA-1 ile kontrol eder (<5ms; yeni/düzenlenenleri alır, silinenleri arşivler)
          ├── SQLite FTS5 ile ilgili kural/karar ve sorgu odaklı geçmiş kesitlerini bulur
          ├── Aynı sohbette tekrar enjeksiyonu engeller + 1.200 karakter sınırı uygular
          └── Yalnızca gerekliyse kısa özet enjekte eder (yoksa 0 token)

Yapay zeka yanıtını bitirir
   └──▶ Stop hook (sadece fullyIdle == true, ~130ms, 0 LLM token)
          ├── Mesajdaki #hatirla / #kural / #remember etiketlerini 0 token ile kaydeder
          ├── YALNIZCA biten sohbeti ve artifact'larını artımlı indeksler
          ├── Aktif çalışma klasöründeki STATE.md / ARCHITECTURE.md dosyalarını günceller
          └── {"decision": "allow"} dönerek kapanır — arka planda hiçbir işlem kalmaz
```

## CLI Komutları

```bash
# Tüm kaynakları ve Obsidian Kasasını 0 token ile artımlı senkronize et
python -m mnemik sync

# Kayıtlı kural, karar ve hata çözümlerinde Türkçe/İngilizce arama yap
python -m mnemik search "deploy" --kind decision

# Kayıtları listele veya arşivle
python -m mnemik list --kind rule
python -m mnemik forget rule-a1b2c3d4e5

# Geçmiş Antigravity/Codex sohbetlerinde sorgu odaklı kesitlerle ara
python -m mnemik history "otomasyon"

# Kalıcı karar/not kaydet (anında Obsidian Kasasına ve Kontrol Paneline yansır)
python -m mnemik save --kind decision --title "Hosting kararı" --body "Statik projelerde Cloudflare Pages kullan." --project ajans

# Çift yönlü Obsidian Kasasını yönet
python -m mnemik vault path
python -m mnemik vault sync
python -m mnemik vault export
python -m mnemik vault register

# Harici bir proje klasörünü doküman indeksine ekle
python -m mnemik add-project "/proje/yolu"

# Sistem sağlığını (MCP, hook, Obsidian, kurallar, DB istatistikleri) kontrol et
python -m mnemik doctor

# Global MCP, hook ve kural kayıtlarını temizce kaldır
python -m mnemik uninstall --clients antigravity codex claude
```

## MCP Araçları

| Araç | Görevi |
| :--- | :--- |
| `memory_search` | Aktif hafıza kayıtları ve Obsidian notları üzerinde Türkçe/İngilizce normalize BM25 araması |
| `memory_save` | Kural, karar, çözüm veya notu SQLite + Obsidian Kasasına anında kaydet (`supersedes` destekli) |
| `history_search` | Aktif/arşivlenmiş geçmiş sohbetler, artifact'lar ve proje dokümanlarında sorgu odaklı FTS5 araması |
| `bg_chat` | Ağır işler için arka planda Antigravity sohbeti başlat (`create`), listele (`list`), kontrol et (`status`) |
| `brain_sync` | Hızlı 0-token artımlı indeksleme (Obsidian dahil) çalıştır ve sağlık istatistiklerini döndür |

## Sık Sorulanlar

- **Yapay zeka limitimi (kotamı) yer mi?** Hayır. İndeksleme, arama, `#hatirla` yakalama ve Obsidian senkronizasyonu tamamen yerel SQLite FTS5 ile yapılır (**0 LLM API çağrısı**). Otomatik hatırlama ise tur başına en fazla 1.200 karakterle sınırlıdır ve alakasız sorularda hiç devreye girmez.
- **Bilgisayarımı yavaşlatır mı?** Hayır. Arka planda çalışan servis (daemon) yoktur. Obsidian kapalıyken 0 MB RAM harcar; sadece notlarınıza/grafiğinize görsel olarak bakmak istediğinizde açabilirsiniz.

## Testler

```bash
python -m unittest discover -s tests -v
```

## Lisans

MIT — ayrıntılar için [LICENSE](LICENSE).
