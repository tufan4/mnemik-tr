# Mnemik 3 · Ajanlar arasında yerel hafıza

[English](https://github.com/tufan4/mnemik) · [Çalışma mantığı](ARCHITECTURE.md) · [Yedek, kaldırma ve sorun giderme](STATE.md) · [MIT](LICENSE)

Antigravity’de bir projenin kararını kaydedip ertesi gün Codex’te o kararı bulabilirsiniz. Mnemik seçtiğiniz istemcileri aynı yerel SQLite dizinine ve Markdown kasasına bağlar. Her oturumda geçmişinizi yeniden yapıştırmanız gerekmez.

**Mnemik geliştiricisine veri göndermez.** Telemetri, reklam, hesap girişi ve uzak model çağrısı yoktur. Yerel dosyaları okur ve arama sonuçlarını isteyen ajana verir. Bulut tabanlı bir ajan bu metni kendi sağlayıcısına iletebilir. [Hangi veri nereye gider?](#gizlilik)

## 1. Ajanla kurun

Dosya ve terminal erişimi olan bir ajana aşağıdaki tek mesajı gönderin.

> https://github.com/tufan4/mnemik-tr adresindeki Mnemik’i bana kur. README’deki ajan kurulum adımlarını izle. Bulduğun tüm destekli ajanları bağla, her birini doğrula. Mevcut ayarlarımı koru. Ek arşiv aktarma. Sonunda çalışanları, doğrulanamayanları ve yeniden açılması gerekenleri bildir.

Yalnızca bir ajana istiyorsanız “tüm destekli ajanları” yerine “yalnızca Codex’i” yazın. İki ajana kurmak için “yalnızca Codex ve Antigravity’yi” yeterlidir. Kurulumu hangi ajandan başlattığınız önemli değildir. Diğerine aynı kurulumu yaptırmayın.

### Ajan kurulum adımları

1. Python 3.11 veya daha yeni bir sürüm, SQLite FTS5 ve Git’i denetle. Hedefleri kullanıcı belirttiyse yalnız onları seç. Belirtmediyse aşağıdaki destekli profil yollarını denetle. Klasörler eski bir kurulumdan kalmış olabilir.
2. Repoyu kullanıcıya ait kalıcı bir konuma indir. Zaten varsa aynı kaynağı doğrula, yerel değişiklikleri koru. İki dildeki repodan yalnız birini kullan. Kişisel verileri repo dışında tut.
3. Aşağıdaki komutları repo kökünde çalıştır. Kapsam sınırlıysa `install` ve `verify` komutlarına aynı `--clients` listesini ekle. Standart konumlar ve varsayılanlar için tekrar soru sorma. İstemcinin gerekli güven ve erişim onaylarını atlama.
4. Her istemcide `stdio: true` sonucunu, sürümü ve varsa kural ve hook alanlarını kontrol et. İstemci içinden MCP araması yapılabiliyorsa bilinen bir notla doğrula. Bu erişim yoksa doğrulamanın kapsamını açıkça bildir.
5. `doctor` özetiyle bitir. Kullanıcı istemedikçe ek dışa aktarımları tarama, sohbet başlatma veya verileri başka bir yere yükleme.

## 2. Elle kurulum ve doğrulama

```sh
git clone https://github.com/tufan4/mnemik-tr.git
cd mnemik-tr
python -c "import sys,sqlite3; assert sys.version_info >= (3,11); sqlite3.connect(':memory:').execute('CREATE VIRTUAL TABLE t USING fts5(x)')"
python -m mnemik install
python -m mnemik verify
python -m mnemik doctor
```

Windows’ta gerekirse `python` yerine `py -3.11`, macOS/Linux’ta `python3` kullanın. Standart kütüphane yeterlidir. Komutları repo içinden çalıştırın. Her klasörden `mnemik` komutuna erişmek için isteğe bağlı olarak `python -m pip install -e .` çalıştırabilirsiniz. Kaynak klasörü ve seçtiğiniz Python ortamı yerinde kalmalıdır.

**Sınırlı kurulum** için yukarıdaki genel `install` ve `verify` satırlarının yerine aşağıdakileri kullanın.

```sh
python -m mnemik install --clients codex antigravity
python -m mnemik verify --clients codex antigravity
```

| İstemci adı | Kullanıcı profili | Bağlandığında |
|---|---|---|
| `codex` | `~/.codex/config.toml` | MCP, AGENTS.md, yerel oturum dizini |
| `antigravity` | `~/.gemini/config/mcp_config.json` | MCP, GEMINI.md, yerel geçmiş, PreInvocation ve Stop |
| `claude` | `~/.claude.json` | Claude Code MCP ve CLAUDE.md |
| `cursor` | `~/.cursor/mcp.json` | MCP |
| `windsurf` | `~/.codeium/windsurf/mcp_config.json` | Bu klasik yolu kullanan sürümler için MCP |

İstemci belgeleri için [Codex](https://developers.openai.com/codex/mcp/), [Claude Code](https://code.claude.com/docs/en/mcp) ve [Cursor](https://cursor.com/docs/context/mcp) kılavuzlarına bakın. Farklı bir profil yolu kullanan sürümler elle yapılandırma gerektirebilir.

- `--no-rules` genel ajan talimatı eklemeyi, `--no-hooks` Antigravity olaylarını, `--no-obsidian` Obsidian uygulamasına kasa kaydını atlar. Yerel Markdown klasörü yine kullanılır. Bu seçenekler eski kayıtları kaldırmaz.
- Kurulum ayarları denetler, yedekler, Mnemik bölümünü ekler, kaynakları dizinler ve sunucuyu sınar. Aynı komutla ek bir istemci bağlayabilirsiniz. Bağlanmış diğer istemciler korunur.
- `verify` tanımlı Python sürecinde MCP açılışını, araç listesini ve ping yanıtını sınar. Açık uygulamanın yapılandırmayı yeniden yüklediğini kanıtlamaz. Eski araçlar görünüyorsa MCP bağlantısını yenileyin veya uygulamayı bir kez yeniden açın. Gerekirse istemci içinde Mnemik’i etkinleştirin.

## 3. İlk kullanım

1. `python -m mnemik vault path` ile kasa konumunu bulun. Obsidian isteğe bağlıdır. Kasa listede yoksa klasörü elle açabilirsiniz.
2. Bir ajana “Atlas projesi için dışa aktarım biçimi CSV kararını kalıcı kaydet” deyin. Alternatif olarak aşağıdaki `save` komutunu kullanın.
3. Diğer ajana “Atlas’ta hangi dışa aktarım biçimini seçmiştik?” diye sorun. Bu deneme için gerçek müşteri verisi kullanmayın.
4. `06-Inbox` klasöründe bir Markdown notu oluşturun. Dosyayı kaydedin. Bağlı bir Mnemik sunucusu varken izleyici yaklaşık saniyede bir değişiklik arar. Ajanın bir sonraki araması güncel sonuçları alabilir.

```sh
python -m mnemik save --kind decision --project Atlas --title "Dışa aktarım" --body "CSV kullanılacak"
python -m mnemik search CSV --project Atlas
python -m mnemik history --source antigravity --limit 2
python -m mnemik usage
```

“Antigravity’de kaldığımız yerden devam et” gibi bir istekte ajan kısa notları ve gerekirse son sohbet kesitlerini arayabilir. Çok sayıda proje varsa adını da yazın. Mnemik, açık oturumların önceki mesajlarını değiştirmez. Bir ajanın her seferinde doğru aracı çağırması veya henüz diske yazılmamış bir konuşmayı görmesi garanti edilemez.

## 4. Geçmişi isteğe bağlı genişletin

Mevcut kurulum için ilave veri gerekmez. Kendi dışa aktarımlarınızı eklemek istediğinizde ajana dosyanın **yerel yolunu** verin. Örneğin “Bu klasörü Mnemik’e yerel olarak aktar, ham veriyi sohbete getirme. Yalnızca sayıları bildir.” Aşağıdaki örneklerde yolları kendi klasörlerinizle değiştirin.

```sh
python -m mnemik import-takeout "/data/Takeout" --watch
python -m mnemik import-text "/data/transkriptler"
python -m mnemik add-project "/data/Atlas"
python -m mnemik history "eski fikir" --deep
python -m mnemik history "düzenleme" --source google_search
```

| Kaynak | Destek ve sınır |
|---|---|
| Google Takeout | Gemini Uygulamaları, AI Modu, Arama. Türkçe ve İngilizce etkinlik JSON/HTML dosyaları, klasörler ve ZIP. Hesaba bağlanmaz. `--watch` verilen konumu değişiklikler için hatırlar. |
| Sohbet ve medya arşivi | `import-text` UTF-8 TXT, MD, SRT ve VTT dosyalarını bir kez dizinler. Değişince yeniden çalıştırın. Ses, görüntü ve video işlenmez. Metin dökümü gerekir. |
| Proje | `add-project` klasör kökündeki README, STATE, ARCHITECTURE, AGENTS ve GEMINI Markdown belgelerini kaydeder. |
| Obsidian | Ayrılmış kasada `06-Inbox` içindeki notlar aranabilir hâle gelir. `00-Dashboard.md` sistem tarafından üretilir, kişisel notlarınızı oraya yazmayın. |

Takeout konuşmaları altı saatlik boşluklarda ayrılır. Google aramalarında tekrarlayan veya araştırma niteliğindeki gruplar seçilir. Dizin dışında kalan aramalar da kaynakta durur. Normal geçmiş araması bu dışa aktarımları taramaz. `--deep` veya ilgili `--source` ile arayın. Büyük arşivlerin tamamını sohbet penceresine yapıştırmak bağlam tüketir.

**Dizin tam yedek değildir.** Metinler kısalabilir ve filtrelenebilir. Özgün medya, indirdiğiniz arşivler ve tüm konuşmalar için ayrı bir yedek tutun. Aynı dosyayı tekrar aktarmak sabit kimlikleri günceller. Kaynaktan kaldırılan içerik dizinden kendiliğinden temizlenmez.

## Otomatik hatırlatma kapısı ve prompt bazlı anahtar

`PreInvocation` kancası yalnızca istatistiksel olarak ilgili notları enjekte eder: not, prompttaki kavramların (IDF ağırlıklı) en az %35'ini ve en az 2 farklı kavramı kapsamalı; ayrıca tüm canlı hafıza havuzunun ortalamasından en az bir standart sapma yukarıda puan almalıdır. Tesadüfi tek kelime çakışması hiçbir şey enjekte etmez.

Geçmiş bağlam olmadan tamamen özgün çalışmak için promptu `beyni kullanma` (veya `no brain`) ile başlatın. Hatırlatma yalnızca **o çalışma klasörü ve konuşma** için sessizleşir, klasör belgeleri indekslenmez; `beyni kullan` (veya `brain on`) gönderene kadar sürer. Diğer klasörler ve konuşmalar etkilenmez.

## Gizlilik

- Mnemik kendiliğinden Google’a, sosyal ağlara, geliştiriciye veya bir analiz servisine veri göndermez. Kurulum için Git kullandığınızda depo sağlayıcısıyla bağlantı kurulur.
- Seçilen Codex ve Antigravity geçmişleri, Antigravity’nin bulunan eski profil dizinleri, kasa, etkin çalışma alanının desteklenen belgeleri ve isteğinizle eklenen kaynaklar yerelde okunabilir. Aynı Mnemik’e bağlanan ajanlar ortak kayıtları sorgulayabilir. Katmanlar erişim izni sağlamaz.
- `~/.mnemik` içinde okunabilir metin, SQLite verisi, kaynak yolları ve ayar dosyalarının yedekleri bulunur. Yedekler başka servislerin sırlarını da içerebilir. Klasörü paylaşmayın, Git’e eklemeyin ve erişimini sınırlayın. Hassas veri maskelemesi eksik kalabilir.
- Ajanın gördüğü sonuçlar, otomatik eklenen metin, doğrudan yüklediğiniz dosyalar ve Obsidian eşitlemesi kendi hizmetlerinin kurallarına tabidir. Yerel indeksleme model çağırmaz. Modele ulaşan metin bağlam ve kota tüketebilir.

[Arama, katmanlar ve kullanım ölçümü](ARCHITECTURE.md) · [Güncelleme, kaldırma ve kurtarma](STATE.md)
