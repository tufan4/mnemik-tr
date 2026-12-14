# OmniBrain (TR) — Mimari (v2.0.0)

## Tasarım İlkeleri
1. **Sıfır Boşta Tüketim (Olay Güdümlü Çalışma):** Arka plan servisi, polling döngüsü veya zamanlanmış LLM işi yoktur. Yalnızca MCP çağrısı, `PreInvocation` (`invocationNum == 0`) ve `Stop` (`fullyIdle == true`) anlarında çalışıp sonlanır.
2. **Sıfır Bağlam Şişmesi:** Yalnızca 5 odaklı MCP aracı sunar; otomatik hatırlama `max_inject_chars = 1200` karakter bütçesi, kısa mesaj filtresi ve sohbet bazlı tekrar engelleme (dedup) ile korunur.
3. **Çift Yönlü Obsidian Kasası:** SQLite FTS5 kayıtları `~/.omni-brain/vault/` klasörüne YAML frontmatter, `[[wikilink]]`, `00-Dashboard.md` Kontrol Paneli, proje düğümleri ve `.obsidian/` grafik ayarlarıyla yansıtılır. Obsidian içinden yapılan elle düzenlemeler SHA-1 hash kontrolüyle 0 token harcayarak SQLite'a geri aktarılır.
4. **Sıfır Harici Bağımlılık:** Saf Python 3.11+ standart kütüphanesi (`sqlite3` FTS5, `json`, `urllib`, `pathlib`).
5. **Katı Veri İzolasyonu:** Kaynak kod git reposunda; kişisel veritabanı ve kasa (`memory.sqlite3`, `vault/`, `notes/`, `config.json`) yalnızca `~/.omni-brain/` (`OMNIBRAIN_HOME`) dizininde saklanır.
6. **Bayat Veri Koruması:** Kayıtlar `status` (`active`/`superseded`/`archived`) ve `supersedes` alanlarıyla eski kararları otomatik emekliye ayırır.

## Modül Yapısı
- `omnibrain/config.py`: Özel veri dizini yönetimi, otomatik hatırlama bütçe ayarları ve yerel yapay zeka istemci geçmişlerinin otomatik keşfi.
- `omnibrain/textnorm.py`: Türkçe/İngilizce karakter katlama, güvenli ek temizleme (stemming) ve enjeksiyon korumalı SQLite FTS5 sorgu üreticisi.
- `omnibrain/store.py`: `memories` ve `history_items` tabloları için SQLite WAL + FTS5 deposu, kasa hash takibi ve otomatik Obsidian yansıtması.
- `omnibrain/vault.py`: Çift yönlü Obsidian Kasa motoru (klasör kurulumu, `.obsidian/` grafik ayarları, `[[wikilink]]`, `00-Dashboard.md`, `obsidian.json` kaydı, ters senkronizasyon).
- `omnibrain/hooks.py`: Sıfır boşta tüketimli Antigravity yaşam döngüsü kancaları (`PreInvocation` akıllı hatırlama + dedup; `Stop` tek sohbet & kasa artımlı indeksleme).
- `omnibrain/hook_entry.py`: `~/.gemini/config/hooks.json` tarafından çağrılan çapraz platform giriş noktası.
- `omnibrain/indexer.py`: Antigravity, Codex, tek sohbet artımlı güncelleme, proje dokümanları ve Obsidian kasası için salt-okunur 0-token indeksleyiciler.
- `omnibrain/bg_agent.py`: Arka plan sohbeti başlatma ve izleme için yerel HTTP+JSON istemcisi.
- `omnibrain/mcp_server.py`: Saf standart kütüphane JSON-RPC 2.0 MCP stdio sunucusu.
- `omnibrain/installer.py`: MCP ayarları, Antigravity `hooks.json`, Obsidian kasa kaydı ve kısa global kural için yedeklemeli, tekrarlanabilir (idempotent) kurucu/kaldırıcı.
- `omnibrain/cli.py`: Komut satırı arayüzü (`python -m omnibrain ...`).
- `tests/test_omnibrain.py`: Otomatik birim ve entegrasyon testleri (7 test paketi).
