# Mnemik (TR) — Mimari (v2.1.0)

## Tasarım İlkeleri
1. **Sıfır Boşta Tüketim (Olay Güdümlü Çalışma):** Arka plan servisi, polling döngüsü veya zamanlanmış LLM işi yoktur. Yalnızca MCP çağrısı, `PreInvocation` (`invocationNum == 0`) ve `Stop` (`fullyIdle == true`) anlarında çalışıp sonlanır.
2. **Sıfır Bağlam Şişmesi:** Yalnızca 5 odaklı MCP aracı sunar; otomatik hatırlama `max_inject_chars = 1200` karakter bütçesi, kısa mesaj filtresi ve sohbet bazlı tekrar engelleme (dedup) ile korunur.
3. **Çift Yönlü Obsidian Kasası:** SQLite FTS5 kayıtları `~/.mnemik/vault/` klasörüne YAML frontmatter, `[[wikilink]]`, `00-Dashboard.md` Kontrol Paneli, proje düğümleri ve `.obsidian/` grafik ayarlarıyla yansıtılır. Obsidian'da yapılan ekleme, düzenleme ve silmeler SHA-1 hash kontrolüyle 0 token harcayarak SQLite'a geri aktarılır.
4. **Sıfır Harici Bağımlılık:** Saf Python 3.11+ standart kütüphanesi (`sqlite3` FTS5, `json`, `urllib`, `pathlib`).
5. **Katı Veri İzolasyonu:** Kaynak kod git reposunda; kişisel veritabanı ve kasa (`memory.sqlite3`, `vault/`, `notes/`, `config.json`) yalnızca `~/.mnemik/` (`MNEMIK_HOME`) dizininde saklanır.
6. **Bayat Veri Koruması:** `status` (`active`/`superseded`/`archived`), `supersedes`, `forget` ve silinen Obsidian notlarını otomatik arşivleme desteği.

## Modül Yapısı
- `mnemik/config.py`: Özel veri dizini (`~/.mnemik`), otomatik hatırlama bütçesi ve yerel istemci keşfi.
- `mnemik/textnorm.py`: Türkçe/İngilizce karakter katlama, güvenli ek temizleme ve enjeksiyon korumalı FTS5 sorgu üreticisi.
- `mnemik/store.py`: SQLite WAL + FTS5 deposu, sorgu odaklı FTS5 `snippet()`, arşivleme ve kasa yansıtması.
- `mnemik/vault.py`: Çift yönlü Obsidian Kasa motoru (klasör kurulumu, `.obsidian/` grafik ayarları, `[[wikilink]]`, `00-Dashboard.md`, `obsidian.json` kaydı, ters senkronizasyon + silinen not arşivleme).
- `mnemik/hooks.py`: Sıfır boşta tüketimli Antigravity yaşam döngüsü kancaları (`PreInvocation` akıllı hatırlama + dedup; `Stop` tek sohbet artımlı indeksleme + `#hatirla`/`#kural` yakalama).
- `mnemik/hook_entry.py`: `~/.gemini/config/hooks.json` tarafından çağrılan çapraz platform giriş noktası.
- `mnemik/indexer.py`: Antigravity, Codex, tek sohbet artımlı güncelleme, proje dokümanları ve Obsidian Kasası için salt-okunur 0-token indeksleyiciler.
- `mnemik/bg_agent.py`: Arka plan sohbeti başlatma ve izleme için yerel HTTP+JSON istemcisi.
- `mnemik/mcp_server.py`: Saf standart kütüphane JSON-RPC 2.0 MCP stdio sunucusu.
- `mnemik/installer.py`: MCP, Antigravity `hooks.json`, Obsidian kaydı ve çoklu istemci kuralları (`GEMINI.md`, `AGENTS.md`, `CLAUDE.md`) için kurucu/kaldırıcı ve durum denetleyicisi.
- `mnemik/cli.py`: Komut satırı arayüzü (`python -m mnemik ...` veya `mnemik ...`).
- `tests/test_mnemik.py`: Otomatik birim ve entegrasyon testleri.
