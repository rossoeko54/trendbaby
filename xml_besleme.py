#!/usr/bin/env python3
"""
TrendBaby Anlaşmalı Mağaza XML Feed Okuyucu

Yönetim panelinden (yonetim.html) Firestore'a (ayarlar/xml_kaynaklar) eklenen
anlaşmalı firmaların XML ürün linklerini okur, Türk e-ticaret XML biçimlerini
(Google Merchant, Ticimax, IdeaSoft, T-Soft, Cimri/Akakçe) otomatik tanır,
stokta olan giyim dışı bebek ürünlerini TrendBaby kategorilerine eşler.
"""
import datetime as dt
import ipaddress
import json
import re
import socket
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

import requests

import katalog
from fiyat_bot import UA, fiyat_cevir

KLASOR = Path(__file__).resolve().parent
YEREL_XML = KLASOR / "xml_kaynaklar.json"
FS_XML_URL = "https://firestore.googleapis.com/v1/projects/trendbaby-4999a/databases/(default)/documents/ayarlar/xml_kaynaklar"
FS_RV_URL = "https://firestore.googleapis.com/v1/projects/trendbaby-4999a/databases/(default)/documents/ayarlar/rv_kaynaklar"
FS_GELIR_URL ="https://firestore.googleapis.com/v1/projects/trendbaby-4999a/databases/(default)/documents/ayarlar/gelir"
MIN_FIYAT = 10
MAX_XML_BAYT = 25 * 1024 * 1024  # 25 MB üst sınır (DoS koruması)


def _guvenli_url_mi(url):
    """SSRF koruması: yalnızca kamuya açık https:// (veya http://) adreslere izin verir; iç ağ ve yerel IP'leri engeller."""
    try:
        p = urllib.parse.urlparse(str(url or "").strip())
    except Exception:
        return False
    if p.scheme not in ("https", "http") or not p.hostname:
        return False
    host = p.hostname.lower().strip(".")
    if host in ("localhost", "ip6-localhost") or host.endswith((".local", ".internal", ".localhost")):
        return False
    try:
        ip = ipaddress.ip_address(host)
        return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified)
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, p.port or (443 if p.scheme == "https" else 80), type=socket.SOCK_STREAM)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
                return False
    except Exception:
        return False
    return True


def _guvenli_get(oturum, url, timeout=45):
    """SSRF ve boyut sınırı kontrollü HTTP GET."""
    if not _guvenli_url_mi(url):
        raise ValueError("Güvensiz veya yerel ağ adresi engellendi")
    r = oturum.get(url, timeout=timeout, stream=True, allow_redirects=True)
    if r.url and r.url != url and not _guvenli_url_mi(r.url):
        r.close()
        raise ValueError("Yönlendirilen adres yerel ağ olduğu için engellendi")
    cl = r.headers.get("Content-Length")
    if cl and cl.isdigit() and int(cl) > MAX_XML_BAYT:
        r.close()
        raise ValueError(f"Dosya boyutu sınırı aşıldı (> {MAX_XML_BAYT // (1024*1024)} MB)")
    parcalar, toplam = [], 0
    for chunk in r.iter_content(chunk_size=65536):
        if not chunk:
            continue
        toplam += len(chunk)
        if toplam > MAX_XML_BAYT:
            r.close()
            raise ValueError(f"Dosya boyutu sınırı aşıldı (> {MAX_XML_BAYT // (1024*1024)} MB)")
        parcalar.append(chunk)
    r.close()
    ham = b"".join(parcalar)
    enc = r.encoding or "utf-8"
    return r.status_code, r.url or url, r.headers, ham.decode(enc, errors="replace")

# Giyim ürünlerini kesin olarak dışla
GIYIM_RE = re.compile(
    r"\b(tulum|zibin|zıbın|body|badi|pijama|elbise|pantolon|tayt|sort|şort|tisort|tişört|"
    r"kazak|hirka|hırka|yelek|mont|kaban|ceket|patik|corap|çorap|sapka|şapka|bere|eldiven|"
    r"ayakkabi|ayakkabı|sandalet|bot|terlik|hastane cikis|hastane çıkış|takim|takım elbise)\b",
    re.I,
)

# Anne & bebek dışı (evcil hayvan, yetişkin kozmetik, elektronik, oto aksesuar vb.) ürünleri kesin dışla
DISLA_GENEL_RE = re.compile(
    r"\b(kedi|kopek|köpek|evcil|petshop|kus yemi|kuş yemi|akvaryum|kedi kumu|"
    r"parfum|parfüm|deodorant|ruj|fondoten|fondöten|maskara|rimel|far paleti|oje|sac boyasi|saç boyası|"
    r"tiras|tıraş|epilasyon|agda|ağda|prezervatif|yetiskin hasta bezi|yetişkin hasta bezi|mesane pedi|"
    r"cep telefonu|akilli saat|akıllı saat|laptop|notebook|televizyon|buzdolabi|buzdolabı|"
    r"camasir makinesi|çamaşır makinesi|bulasik makinesi|bulaşık makinesi|supurge|süpürge|"
    r"oto kilif|oto kılıf|arac lastik|araç lastik|motor yagi|motor yağı|sigara|tütün|tutun|alkol)\b",
    re.I,
)

# Anne & bebek sinyali (genel kelimeli kategorilerde zorunlu doğrulama)
ANNE_BEBEK_RE = re.compile(
    r"\b(bebek|baby|anne|emzirme|hamile|lohusa|yenidogan|yenidoğan|cocuk|çocuk|kids|junior|"
    r"biberon|emzik|puset|besik|beşik|kanguru|ana kucagi|ana kucağı|mama sandalyesi|bebek bezi|"
    r"kulot bez|külot bez|devam sutu|devam sütü|kavanoz mama|sut pompasi|süt pompası|"
    r"gogus pedi|göğüs pedi|gogus ucu|göğüs ucu|lanolin|pisik|pişik|alt acma|alt açma|"
    r"sterilizator|sterilizatör|burun aspiratoru|burun aspiratörü|dis kasiyici|diş kaşıyıcı|"
    r"alistirma bardagi|alıştırma bardağı|oyun halisi|oyun halısı|yurutec|yürüteç|park yatak|"
    r"oto koltugu|oto koltuğu|yukseltici|yükseltici|lazimlik|lazımlık|"
    r"prima|pampers|molfix|sleepy|baby turco|goon|huggies|canbebe|minies|"
    r"aptamil|sma|bebelac|hipp|evolvia|hero baby|humana|golden goat|similac|milupa|"
    r"philips avent|avent|chicco|wee baby|lansinoh|mustela|sebamed baby|dalin|unibaby|uni baby|"
    r"bubchen|bübchen|sudocrem|bepanthol baby|joie|cybex|maxi cosi|kraft|elele|prego|kikkaboo|"
    r"besafe|britax|nuk|mamajoo|tommee tippee|dr brown|medela|kiwy|babyjem|sevi bebe|mordesign|oioi)\b",
    re.I,
)

# Kendi anahtar kelimeleri doğası gereği zaten anne-bebek olan kategoriler
SADECE_BEBEK_KAT = {
    "bebek-bezi", "bebek-sutu", "devam-sutu", "kavanoz-mama", "ek-gidalar",
    "biberon", "emzik", "emzirme-pompasi", "gogus-pedi", "gogus-kremi",
    "emzirme-yastigi", "emzirme-onlugu", "sut-saklama", "sterilizator",
    "alistirma-bardagi", "dis-kasiyici", "burun-aspiratoru", "pisik-kremi",
    "puset", "oto-koltugu", "oto-koltugu-yukseltici", "mama-sandalyesi",
    "mama-sandalyesi-yukseltici", "besik", "park-yatak", "ana-kucagi",
    "kanguru", "yurutec", "oyun-halisi", "alt-acma", "bebek-telsizi",
    "bebek-arabasi-aksesuar", "lazimlik", "tuvalet-egitimi",
}


def _fs_coz(v):
    if not isinstance(v, dict):
        return None
    if "stringValue" in v:
        return v["stringValue"]
    if "booleanValue" in v:
        return v["booleanValue"]
    if "integerValue" in v:
        return int(v["integerValue"])
    if "doubleValue" in v:
        return float(v["doubleValue"])
    if "arrayValue" in v:
        return [_fs_coz(x) for x in (v["arrayValue"].get("values") or [])]
    if "mapValue" in v:
        return {k: _fs_coz(x) for k, x in (v["mapValue"].get("fields") or {}).items()}
    return None


def kaynaklari_getir():
    """Firestore ayarlar/xml_kaynaklar belgesinden (yoksa yerel xml_kaynaklar.json'dan) aktif XML listesini döndürür."""
    liste = []
    try:
        r = requests.get(FS_XML_URL, timeout=15)
        if r.status_code == 200:
            fields = (r.json() or {}).get("fields") or {}
            liste = _fs_coz(fields.get("kaynaklar")) or []
    except Exception as hata:
        print(f"  XML kaynak listesi Firestore'dan alınamadı: {hata}")
    if not liste and YEREL_XML.exists():
        try:
            veri = json.loads(YEREL_XML.read_text(encoding="utf-8"))
            liste = veri.get("kaynaklar") if isinstance(veri, dict) else veri
        except Exception:
            liste = []
    # Reklamveren panelinden gelen, onaylı ve bakiyesi olan mağazalar (reklamveren.py yazar)
    try:
        r = requests.get(FS_RV_URL, timeout=15)
        if r.status_code == 200:
            rv = _fs_coz(((r.json() or {}).get("fields") or {}).get("kaynaklar")) or []
            mevcut = {str(k.get("url") or "").strip() for k in liste or [] if isinstance(k, dict)}
            liste = list(liste or []) + [k for k in rv if isinstance(k, dict) and str(k.get("url") or "").strip() not in mevcut]
    except Exception as hata:
        print(f"  Reklamveren XML listesi alınamadı: {hata}")
    bugun = dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).strftime("%Y-%m-%d")
    aktif = []
    for k in liste or []:
        if not isinstance(k, dict) or k.get("aktif") is False:
            continue
        url = str(k.get("url") or "").strip()
        ad = str(k.get("magaza") or "").strip()
        if not (ad and url.startswith(("http://", "https://"))):
            continue
        bitis = str(k.get("bitis") or "").strip()
        if bitis and bitis < bugun:
            print(f"  XML süresi doldu, atlandı: {ad} (bitiş: {bitis})")
            continue
        aktif.append(k)
    return aktif


def _tag(el):
    return el.tag.split("}", 1)[-1].lower() if isinstance(el.tag, str) else ""


def _metin_bul(el, adlar):
    """Alt etiketler arasında verilen isimlerden ilk dolu metni döndürür."""
    hedef = set(adlar)
    for child in el:
        if _tag(child) in hedef:
            t = (child.text or "").strip()
            if t:
                return t
    # 1 seviye daha derine bak (ör. <Images><Image>...</Image></Images>)
    for child in el:
        for sub in child:
            if _tag(sub) in hedef:
                t = (sub.text or "").strip()
                if t:
                    return t
    return ""


def xml_ayristir(xml_metin, magaza, sponsorlu=True):
    """Herhangi bir standart e-ticaret XML'inden ürün ilanları çıkarır."""
    temiz = xml_metin.lstrip("\ufeff \t\r\n")
    # XXE / Billion Laughs entity genişletme saldırılarını reddet
    if re.search(r"<!\s*ENTITY\b", temiz[:8192], re.I):
        print(f"  ✗ {magaza} XML reddedildi (güvensiz ENTITY tanımı)")
        return []
    try:
        kok = ET.fromstring(temiz)
    except ET.ParseError as hata:
        print(f"  ✗ {magaza} XML ayrıştırma hatası: {hata}")
        return []

    URUN_ETIKET = {"item", "product", "urun", "merchantitem", "entry", "record"}
    dugumler = [el for el in kok.iter() if _tag(el) in URUN_ETIKET]
    ilanlar, gorulen = [], set()

    for el in dugumler:
        ad = _metin_bul(el, ("title", "name", "urunadi", "productname", "itemtitle", "baslik", "ad"))
        url = _metin_bul(el, ("link", "url", "urunurl", "producturl", "itemurl", "detayurl"))
        if not ad or not url or not url.startswith(("http://", "https://")):
            continue
        if url in gorulen:
            continue

        # Stok kontrolü (stokta olmayan veya 0 adet olanları anında çıkar)
        stok_txt = _metin_bul(el, ("availability", "stok", "stock", "stokadedi", "quantity", "stockamount")).lower()
        stok_sayi = None
        if stok_txt:
            if any(x in stok_txt for x in ("out of stock", "out_of_stock", "outofstock", "yok", "tukendi", "tükendi", "false", "pasif")):
                continue
            m_st = re.fullmatch(r"(-?\d+)(?:[.,]\d+)?", stok_txt.strip())
            if m_st:
                stok_sayi = int(m_st.group(1))
                if stok_sayi <= 0:
                    continue

        # İndirimli fiyat öncelikli
        fiyat_ham = (
            _metin_bul(el, ("sale_price", "indirimlifiyat", "discountedprice", "priceeft", "kampanyafiyat"))
            or _metin_bul(el, ("price", "satisfiyati", "fiyat", "priceplustax", "sellingprice"))
        )
        fiyat = fiyat_cevir(fiyat_ham)
        if not fiyat or fiyat < MIN_FIYAT:
            continue

        marka = _metin_bul(el, ("brand", "marka", "manufacturer", "vendor"))
        if marka and marka.lower() not in ("genel", "diğer", "diger", magaza.lower()) and not ad.lower().startswith(marka.lower()):
            ad = f"{marka} {ad}".strip()

        resim = _metin_bul(el, ("image_link", "image", "image1", "resim", "resim1", "itemimageurl", "picture", "img", "mainimage"))
        kat_ham = _metin_bul(el, ("product_type", "google_product_category", "category", "kategori", "categoryname", "breadcrumb"))
        kargo_txt = _metin_bul(el, ("shipping", "kargo", "freecargo", "kargobedava")).lower()
        if not kargo_txt:
            for ch in el:
                if _tag(ch) in ("shipping", "kargo"):
                    kargo_txt = " ".join("".join(ch.itertext()).split()).lower()
                    if kargo_txt:
                        break

        tam_metin = f"{ad} {kat_ham}"
        if GIYIM_RE.search(tam_metin) or DISLA_GENEL_RE.search(tam_metin):
            continue

        gorulen.add(url)
        il = {
            "magaza": magaza,
            "baslik": re.sub(r"\s+", " ", ad).strip()[:160],
            "fiyat": round(fiyat, 2),
            "url": url,
            "xml": True,
            "_kat_ham": kat_ham,
        }
        if stok_sayi is not None:
            il["stok"] = stok_sayi
        if sponsorlu:
            il["sponsorlu"] = True
        if resim and resim.startswith("https://"):
            il["resim"] = resim
        if kargo_txt in ("0", "0 try", "0.00 try", "true", "evet", "bedava", "ücretsiz", "ucretsiz"):
            il["kargo_bedava"] = True
        ilanlar.append(il)

    return ilanlar


def anne_bebek_mi(metin):
    """Metnin anne & bebek ürünü olup olmadığını doğrular."""
    return bool(ANNE_BEBEK_RE.search(metin))


_GENEL_KELIME = {"bebek", "baby", "cocuk", "anne", "ve", "ile", "icin", "urun", "urunleri"}


def _kok_kelimeler(metin):
    """Kategori adından ayırt edici ürün tipi kelimelerini ve temel köklerini çıkarır."""
    ham = [w for w in re.split(r"[^a-z0-9]+", katalog.katla(metin)) if len(w) >= 3 and w not in _GENEL_KELIME]
    sonuc = []
    for w in ham:
        sonuc.append(w)
        # Türkçe iyelik/çoğul eklerini sadeleştir (deterjani -> deterjan, sampuani -> sampuan, bezleri -> bez)
        for ek in ("lari", "leri", "lar", "ler", "si", "su", "yi", "yu", "ni", "nu", "i", "u"):
            if len(w) > len(ek) + 3 and w.endswith(ek):
                sonuc.append(w[:-len(ek)])
                break
    return list(dict.fromkeys(sonuc))


def kategori_esle(il, kategoriler, sabit_kat=""):
    """İlanı yalnızca anne & bebek ürünü ise en uygun kategoriye otomatik yerleştirir."""
    ham = f"{il.get('baslik', '')} {il.get('_kat_ham', '')}"
    if GIYIM_RE.search(ham) or DISLA_GENEL_RE.search(ham):
        return None
    if not anne_bebek_mi(ham):
        return None
    if sabit_kat and sabit_kat != "otomatik":
        return sabit_kat
    metin = " " + katalog.katla(ham) + " "
    en_iyi, en_skor = None, 0
    for kat in kategoriler:
        kid = kat.get("kategori") or ""
        if not kid:
            continue
        if il["fiyat"] < max(MIN_FIYAT, kat.get("min_fiyat", 0)):
            continue
        if any(katalog.katla(w) in metin for w in kat.get("dislanan", [])):
            continue
        gerekli = kat.get("gerekli") or []
        if gerekli and not any(katalog.katla(w) in metin for w in gerekli):
            continue

        # Kategori adından ayırt edici ürün tipi kelimeleri (en az 1 tanesi mutlaka geçmeli)
        kat_ad = f"{kat.get('ad') or ''} {kat.get('site_ad') or ''}"
        tip_kelimeler = _kok_kelimeler(kat_ad)
        tip_eslesen = [w for w in tip_kelimeler if w in metin]
        ozgun_gerekli = [w for w in gerekli if katalog.katla(w) not in _GENEL_KELIME and katalog.katla(w) in metin]
        if not tip_eslesen and not ozgun_gerekli:
            continue

        skor = 0
        kat_tam = katalog.katla(kat.get("ad") or "")
        if kat_tam and kat_tam in metin:
            skor += 12
        skor += len(set(tip_eslesen)) * 6
        skor += len(set(ozgun_gerekli)) * 4
        if skor > en_skor:
            en_skor = skor
            en_iyi = kid
    return en_iyi if en_skor >= 6 else None


def _domain_magaza(url):
    """URL'den temiz mağaza adı çıkarır (ör. https://www.ebebek.com/... -> Ebebek)."""
    m = re.search(r"https?://(?:www\.)?([^/]+)", url or "", re.I)
    if not m:
        return "Mağaza"
    kok = m.group(1).split(".")[0]
    return kok[:1].upper() + kok[1:] if kok else "Mağaza"


def sayfa_ayristir(html_metin, url, magaza="", sponsorlu=True, filtrele=True):
    """Herhangi bir firmanın (Trendyol veya dış site) ürün HTML sayfasından başlık, fiyat, görsel, mağaza ve stok çıkarır."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html_metin, "html.parser")
    ad, fiyat, resim, marka, satici, stok_var, kb = "", None, "", "", "", True, False

    # 1) JSON-LD Product / Offer tara
    for sc in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        try:
            veri = json.loads(sc.string or "")
        except Exception:
            continue
        kuyruk = veri if isinstance(veri, list) else [veri]
        while kuyruk:
            cur = kuyruk.pop(0)
            if not isinstance(cur, dict):
                continue
            if "@graph" in cur and isinstance(cur["@graph"], list):
                kuyruk.extend(cur["@graph"])
            tip = str(cur.get("@type") or "").lower()
            if "product" not in tip:
                continue
            if not ad and cur.get("name"):
                ad = str(cur["name"]).strip()
            if not marka and cur.get("brand"):
                b = cur["brand"]
                marka = str(b.get("name") if isinstance(b, dict) else b).strip()
            if not resim and cur.get("image"):
                im = cur["image"]
                if isinstance(im, list) and im:
                    im = im[0]
                if isinstance(im, dict):
                    im = im.get("url") or im.get("contentUrl") or ""
                resim = str(im or "").strip()
            offs = cur.get("offers")
            if isinstance(offs, dict):
                offs = [offs]
            if isinstance(offs, list):
                for o in offs:
                    if not isinstance(o, dict):
                        continue
                    av = str(o.get("availability") or "").lower()
                    if any(x in av for x in ("outofstock", "out_of_stock", "discontinued", "soldout")):
                        stok_var = False
                    sel = o.get("seller")
                    if not satici and sel:
                        satici = str(sel.get("name") if isinstance(sel, dict) else sel).strip()
                    f = fiyat_cevir(str(o.get("price") or o.get("lowPrice") or ""))
                    if f and f >= MIN_FIYAT and (fiyat is None or f < fiyat):
                        fiyat = f
            break

    # 2) OpenGraph / Meta yedekleri
    def _meta(prop):
        el = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
        return str((el.get("content") if el else "") or "").strip()

    if not ad:
        ad = _meta("og:title") or (soup.title.string.strip() if soup.title and soup.title.string else "")
    if not resim:
        resim = _meta("og:image")
    if not fiyat:
        fiyat = fiyat_cevir(_meta("product:price:amount") or _meta("og:price:amount"))
    if not satici:
        satici = _meta("og:site_name")
    av_meta = (_meta("product:availability") or _meta("og:availability")).lower()
    if any(x in av_meta for x in ("out of stock", "out_of_stock", "outofstock", "yok", "tükendi")):
        stok_var = False

    if "kargo bedava" in html_metin.lower() or "ücretsiz kargo" in html_metin.lower():
        kb = True

    if filtrele and not stok_var:
        return []
    if not ad or not fiyat or fiyat < MIN_FIYAT:
        return []
    magaza_son = (magaza or satici or _domain_magaza(url)).strip()
    if marka and marka.lower() not in ("genel", "diğer", "diger", magaza_son.lower()) and not ad.lower().startswith(marka.lower()):
        ad = f"{marka} {ad}".strip()
    if filtrele and (GIYIM_RE.search(ad) or DISLA_GENEL_RE.search(ad)):
        return []

    il = {
        "magaza": magaza_son,
        "baslik": re.sub(r"\s+", " ", ad).strip()[:160],
        "fiyat": round(fiyat, 2),
        "url": url,
        "xml": True,
        "stok_var": stok_var,
        "_kat_ham": "",
    }
    if kb:
        il["kargo_bedava"] = True
    if sponsorlu:
        il["sponsorlu"] = True
    if resim and resim.startswith(("https://", "http://")):
        il["resim"] = resim.replace("http://", "https://", 1) if resim.startswith("http://") else resim
    return [il]


def sponsorlu_urunleri_tara(kategoriler):
    """Firestore ayarlar/gelir'deki tekil Sponsorlu Ürün linklerinden başlık, fiyat, görsel, mağaza, kategori ve stok çeker."""
    try:
        r = requests.get(FS_GELIR_URL, timeout=15)
        if r.status_code != 200:
            return {}
        fields = (r.json() or {}).get("fields") or {}
        urunler = _fs_coz(fields.get("urunler")) or []
    except Exception as hata:
        print(f"  Sponsorlu ürün listesi alınamadı: {hata}")
        return {}

    bugun = dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).strftime("%Y-%m-%d")
    oturum = requests.Session()
    oturum.headers.update({"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8", "Accept-Language": "tr-TR,tr;q=0.9"})
    sonuc = {}

    for u in urunler:
        if not isinstance(u, dict) or u.get("aktif") is False:
            continue
        url = str(u.get("url") or "").strip()
        uid = str(u.get("id") or url).strip()
        if not url.startswith(("http://", "https://")):
            continue
        bitis = str(u.get("bitis") or "").strip()
        if bitis and bitis < bugun:
            continue
        try:
            durum, son_url, _hdr, govde = _guvenli_get(oturum, url, timeout=25)
            if durum != 200:
                print(f"  ✗ Sponsorlu ürün okunamadı ({durum}): {url}")
                continue
            ilanlar = sayfa_ayristir(govde, son_url, magaza=str(u.get("magaza") or "").strip(), sponsorlu=True, filtrele=False)
            if not ilanlar:
                print(f"  ✗ Sponsorlu ürün bilgisi çıkarılamadı: {url}")
                continue
            il = ilanlar[0]
            sabit_kat = str(u.get("kategori") or "otomatik").strip()
            kid = sabit_kat if (sabit_kat and sabit_kat != "otomatik") else (kategori_esle(il, kategoriler) or "hepsi")
            sonuc[uid] = {
                "id": uid,
                "url": url,
                "ad": il["baslik"],
                "fiyat": il["fiyat"],
                "resim": il.get("resim") or "",
                "magaza": il["magaza"],
                "kategori": kid,
                "kb": bool(il.get("kargo_bedava")),
                "stok_var": bool(il.get("stok_var", True)),
                "guncelleme": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            }
            print(f"  ✓ Sponsorlu ürün güncellendi: {il['baslik'][:50]} -> {il['fiyat']} TL ({il['magaza']} / {kid})")
        except Exception as hata:
            print(f"  ✗ Sponsorlu ürün hatası ({url}): {hata}")
    return sonuc


def tum_xml_tara(kategoriler):
    """Tüm aktif anlaşmalı XML feed'lerini ve dış firma ürün linklerini tarar."""
    kaynaklar = kaynaklari_getir()
    kat_ilan = {}
    rapor = []
    if not kaynaklar:
        return kat_ilan, rapor

    oturum = requests.Session()
    oturum.headers.update({"User-Agent": UA, "Accept": "application/xml, text/xml, text/html, */*"})

    for k in kaynaklar:
        magaza = str(k["magaza"]).strip()
        url = str(k["url"]).strip()
        sabit_kat = str(k.get("kategori") or "otomatik").strip()
        sponsorlu = k.get("sponsorlu") is not False
        print(f"Kaynak okunuyor: {magaza} ({url})")
        try:
            durum, son_url, hdr, govde = _guvenli_get(oturum, url, timeout=45)
            if durum != 200:
                rapor.append({"magaza": magaza, "url": url, "durum": f"HTTP {durum}", "urun": 0})
                print(f"  ✗ {magaza}: HTTP {durum}")
                continue
            ct = (hdr.get("Content-Type") or "").lower()
            bas = govde.lstrip("\ufeff \t\r\n")[:200].lower()
            if "text/html" in ct or bas.startswith(("<!doctype html", "<html")):
                ilanlar = sayfa_ayristir(govde, son_url, magaza, sponsorlu=sponsorlu)
            else:
                ilanlar = xml_ayristir(govde, magaza, sponsorlu=sponsorlu)
            eklenen = 0
            for il in ilanlar:
                kid = kategori_esle(il, kategoriler, sabit_kat)
                il.pop("_kat_ham", None)
                if kid:
                    kat_ilan.setdefault(kid, []).append(il)
                    eklenen += 1
            rapor.append({"magaza": magaza, "url": url, "durum": "ok", "okunan": len(ilanlar), "urun": eklenen})
            print(f"  ✓ {magaza}: {len(ilanlar)} ürün okundu, {eklenen} kategoriye eşlendi")
        except Exception as hata:
            rapor.append({"magaza": magaza, "url": url, "durum": str(hata)[:120], "urun": 0})
            print(f"  ✗ {magaza}: {hata}")

    return kat_ilan, rapor


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:
        kats = json.loads((KLASOR / "kategoriler.json").read_text(encoding="utf-8"))
        xml_txt = Path(sys.argv[1]).read_text(encoding="utf-8")
        ilanlar = xml_ayristir(xml_txt, "TestMagaza")
        print(f"Okunan: {len(ilanlar)}")
        for il in ilanlar[:10]:
            kid = kategori_esle(il, kats)
            print(f"  [{kid}] {il['baslik']} -> {il['fiyat']} TL")
