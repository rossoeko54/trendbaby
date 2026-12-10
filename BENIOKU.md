# TrendBaby

Bu klasörde sitenin ve fiyat botunun tamamı var. GitHub'a bir kez yüklediğinde:

- Site **trendbaby.com.tr** adresinde ücretsiz yayında olur.
- Bot her gece 00:00'da Trendyol'daki bebek sütü ve bebek bezi kategorilerini tarar, ürünleri marka, numara, gramaj ve adede ayırır, en ucuzdan pahalıya sıralar ve siteyi günceller.
- Fiyatı henüz çekilmeyen kategoriler (ıslak mendil, göğüs pompası vb.) şimdilik örnek veriyle görünür ve sitede bu belirtilir.

## Kurulum (bir kez, bilgisayardan)

### 1. GitHub'a yükle
1. github.com'da ücretsiz hesap aç.
2. Sağ üstteki **+** > **New repository**. Adı: `trendbaby`. **Public** seç. **Create repository**.
3. Açılan sayfada **uploading an existing file** bağlantısına tıkla. Bu klasördeki her şeyi (`.github` klasörü dahil) sürükle bırak. **Commit changes**.
   - `.github` klasörü görünmüyorsa: Mac'te Finder'da Cmd+Shift+. tuşlarıyla, Windows'ta Görünüm > Gizli öğeler ile gizli dosyaları göster.

### 2. Siteyi aç
1. Depoda **Settings** > **Pages**.
2. **Source** kısmında **GitHub Actions** seç.
3. **Custom domain** kutusuna `trendbaby.com.tr` yaz, **Save**.

### 3. Alan adını bağla (alan adını aldığın firmanın panelinde)
DNS ayarlarına girip mevcut A ve CNAME kayıtlarını sil, şunları ekle:

| Tür | Ad / Host | Değer |
|---|---|---|
| A | @ | 185.199.108.153 |
| A | @ | 185.199.109.153 |
| A | @ | 185.199.110.153 |
| A | @ | 185.199.111.153 |
| CNAME | www | KULLANICIADIN.github.io |

`KULLANICIADIN` yerine GitHub kullanıcı adını yaz. DNS değişikliğinin yayılması birkaç dakika ile 24 saat sürebilir.

### 4. Botu ilk kez çalıştır
**Actions** sekmesi > "Fiyatlari guncelle ve siteyi yayinla" > **Run workflow**. Birkaç dakika sonra site gerçek fiyatlarla açılır. Sonrasında her gece kendiliğinden çalışır.

### 5. HTTPS'i aç
DNS yayıldıktan sonra **Settings** > **Pages** > **Enforce HTTPS** kutusunu işaretle. Bu seçenek 24 saate kadar gri kalabilir.

## Bir şey ters giderse
- **Actions** sekmesinde kırmızı çarpılı çalışmaya tıkla, "Fiyatlari tara" adımındaki yazıları Claude'a gönder.
- Bot Trendyol sayfasını okuyamazsa depoya `okunamayan_sayfa.html` dosyası eklenir. Bu dosyayı da Claude'a gönder.
- Bot hata verse bile site yayında kalır ve son çekilen fiyatları göstermeye devam eder.

## Dosyalar
- `index.html`: Site.
- `tara.py`, `katalog.py`, `markalar.json`, `kategoriler.json`: Fiyat botu. Yeni marka için `markalar.json`, yeni kategori için `kategoriler.json` düzenlenir.
- `fiyat_bot.py`: Tek tek ürün linklerinden fiyat okuyan yardımcı bot (ileride Amazon, n11, Hepsiburada için).
- `fiyatlar.json`: Botun ürettiği fiyatlar (ilk çalışmadan sonra oluşur).
- `CNAME`: Alan adı.
- `.github/workflows/site.yml`: Her gece tarama ve yayınlama.
