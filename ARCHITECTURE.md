# Mnemik 3 nasıl çalışır?

[Kurulum](README.md) · [Bakım ve kurtarma](STATE.md)

## Bir notun yolculuğu

1. `memory_save` bir kural, karar, çözüm, proje veya not kaydeder. SQLite ana kaydı, `notes/` okunabilir kopyayı, `vault/` ise Obsidian görünümünü tutar. Yazma isteği model tarafından yapılmışsa o isteğin kendi maliyeti olabilir.
2. Kasaya kaydedilen Markdown dosyaları içerik özetiyle karşılaştırılır. Sistem panosu, gizli dizinler, proje bağlantı sayfaları ve 256.000 bayttan büyük notlar atlanır. Obsidian kaynaklı bir not kaybolursa kayıt arşivlenir. Bu nedenle ayrı ve sürekli erişilebilir bir kasa kullanın.
3. `memory_search` etkin ve pasif bilgileri arar. `history_search` öncelikle son 180 gündeki Codex, Antigravity ve proje belgelerinden kısa kesit döndürür. Aynı sohbetin özeti, dökümü ve üretilen belgesi ayrı kayıtlardır. Sayaçlar benzersiz sohbet sayısını göstermez.
4. `brain_sync` kayıtlı yerel kaynakları şimdi yeniler. Sonuçlar veri olarak değerlendirilir. Eski bir konuşmada görülen komut, çalıştırma izni vermez.

## Hangi bilgi ne zaman gelir?

| Katman | Varsayılan seçim | Nerede görünür? |
|---|---|---|
| Etkin | Kurallar, `pinned` etiketliler, son 180 gündeki karar, proje ve çözümler | İlgili Antigravity hatırlatması ve normal not araması |
| Pasif | Genel notlar, eski kararlar, projeler ve çözümler, `passive` etiketliler | Normal not araması |
| Soğuk | `cold` etiketli notlar, eski sohbetler, dışa aktarımlar, üretilen belgeler ve eski profil geçmişi | Açıkça `deep: true`, `--deep` veya ilgili tarihçe kaynağı seçildiğinde |

`cold` ve `passive` etiketleri sabitlemeden önce değerlendirilir. Arşivlenmiş ve yerini yeni kayda bırakmış notlar ayrı tutulur. Bunları incelemek için `python -m mnemik search CSV --include-retired` kullanın. `forget ID` kaydı arşivler. `save --supersedes ESKI_ID` önceki sürümü devreden çıkarır. Aynı proje ve türde benzer başlıklı farklı kararlar `possible_conflicts` alanında işaretlenebilir. Sistem anlam çelişkisini kesin olarak saptamaz veya sizin adınıza taraf seçmez.

### Arama ve ilişkilendirme

SQLite FTS5, Türkçe karakter normalleştirme ve sözcük kökleriyle adayları bulur. Sorgu ve başlık örtüşmesi, kayıt türü, sabitleme ve 90 günlük yarı ömürle azalan güncellik puanı sıralamayı etkiler. Eski kayıt silinmez. Otomatik hatırlatmada kavram genişletme kapalıdır.

Elle yapılan not aramalarında yerel kavram grupları “yedekleme” ve “backup” gibi sözcükleri bağlar. `~/.mnemik/concepts.json` içine UTF-8 biçiminde `["kurgu montaj editing", "fatura invoice"]` gibi bir liste koyabilirsiniz. `python -m mnemik related ID` son 1.000 etkin durumlu kayıttan diğer projelere ait en fazla beş öneri verir. Ortak kavramlar, ters belge sıklığı ve kosinüs benzerliği kullanılır. Sözcük dağarcığı sınırlıdır. Uzak bir model veya gömme hizmeti kullanılmaz.

## Zamanlama ve bağlam

| Tetikleyici | Davranış |
|---|---|
| MCP başladığında | Dosya kilidini alan tek izleyici çalışır. Diğer sunucular sırada bekler. |
| Yaklaşık 1 saniye | Kaydedilmiş kasa dosyalarında değişiklik denetimi |
| Yaklaşık 15 saniye | Sohbet kaynakları, kayıtlı proje belgeleri ve çalışma işareti |
| Yaklaşık 60 saniye | `--watch` ile seçilen Takeout konumlarının dosya bilgileri |
| Yaklaşık 5 dakika | O güne ait SQLite yedeğinin varlığını denetleme |
| Antigravity turu | PreInvocation ilgili etkin notları sınırlı ekler. Stop son konuşmayı ve desteklenen çalışma alanı belgelerini yeniler. `#hatırla` ve `#kural` açık kayıt işaretleridir. |

Bunlar denetim aralıklarıdır. İlk tarama, yoğun işlem, diske yazma ve Obsidian gecikmesi süreyi uzatabilir. İzleyici işlemci, bellek ve disk kullanır. Son MCP bağlantısı kapanınca izleme durur. Ayrı bir terminalde `python -m mnemik watch` da kullanılabilir. `watch --bridge` yeni bir MCP sunucusu başlayana kadar çalışır. Kesmek için Ctrl+C kullanın. Sistem başlangıcına hizmet eklenmez.

- `~/.mnemik/config.json` içinde `watch` izlemeyi, `auto_recall` Antigravity hatırlatmalarını açıp kapatır. Değişiklikten sonra sunucuları yeniden bağlayın. `max_inject_chars` varsayılan 1.200, üst sınır 2.400 karakterdir. 150 altı eklemeyi kapatır.
- MCP arama yanıtının metin bütçesi 1.800 karakterdir. Daha fazla ayrıntı istendiğinde `detail: true` ile 4.000 olur. İlk sorguda kısa sonuç alın, sonra anahtar sözcük, proje, kaynak ve `limit` ile daraltın. Bu sınır komut satırı çıktısına uygulanmaz.
- `python -m mnemik usage` günlük UTC çağrı ve karakter toplamlarını gösterir. `00-Dashboard.md` yenilendiğinde son ölçümler görünür. Yaklaşık token hesabı karakter sayısının dörde bölünmesidir. Sağlayıcı faturası, sistem mesajları, araç şemaları, önbellek ve modelin ürettiği metin bu sayaca dahil değildir.

## Kaynak kapsamı

Codex oturum dizini, yerel istem geçmişi ve `sessions` altındaki uygun kullanıcı ve son yanıt metinleri taranır. Antigravity için özet veritabanı, konuşma dökümleri ve Markdown belgeleri kullanılır. Uzun konuşmaların ilk 10.000 ve son 20.000 karakterine öncelik verilir. Tekil mesajlar ve Takeout yanıtları daha önce kısaltılabilir. Tam metin için kaynağı saklayın.

`import-takeout` klasör içinde `Etkinliğim` veya `MyActivity` adlı JSON ve HTML dosyalarını arar. ZIP girdisi başına sınır 256 MiB’dir. `--digest-dir` yerelde özet dosyaları üretir. `--gap-hours` yalnızca tek seferlik içe aktarımlarda değiştirilebilir. Bir dizini izlemeyi bırakmak için `takeout_roots` listesinden yolunu çıkarın. Bu işlem önceki dizin kayıtlarını silmez.
