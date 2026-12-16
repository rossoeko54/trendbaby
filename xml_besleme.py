#!/usr/bin/env python3
"""
TrendBaby Anlaşmalı Mağaza XML Feed Okuyucu

Yönetim panelinden (yonetim.html) Firestore'a (ayarlar/xml_kaynaklar) eklenen
anlaşmalı firmaların XML ürün linklerini okur, Türk e-ticaret XML biçimlerini
(Google Merchant, Ticimax, IdeaSoft, T-Soft, Cimri/Akakçe) otomatik tanır,
stokta olan giyim dışı bebek ürünlerini TrendBaby kategorilerine eşler.
"""
import datetime as dt
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import requests

import katalog
from fiyat_bot import UA, fiyat_cevir

KLASOR = Path(__file__).resolve().parent
YEREL_XML = KLASOR / "xml_kaynaklar.json"
FS_XML_URL = "https://firestore.googleapis.com/v1/projects/trendbaby-4999a/databases/(default)/documents/ayarlar/xml_kaynaklar"
MIN_FIYAT = 10

# Giyim ürünlerini kesin olarak dışla
GIYIM_RE = re.compile(
    r"\b(tulum|zibin|zıbın|body|badi|pijama|elbise|pantolon|tayt|sort|şort|tisort|tişört|"
    r"kazak|hirka|hırka|yelek|mont|kaban|ceket|patik|corap|çorap|sapka|şapka|bere|eldiven|"
    r"ayakkabi|ayakkabı|sandalet|bot|terlik|hastane cikis|hastane çıkış|takim|takım elbise)\b",
    re.I,
)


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


def xml_ayristir(xml_metin, magaza, sponsorlu=False):
    """Herhangi bir standart e-ticaret XML'inden ürün ilanları çıkarır."""
    temiz = xml_metin.lstrip("\ufeff \t\r\n")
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

        # Stok kontrolü
        stok_txt = _metin_bul(el, ("availability", "stok", "stock", "stokadedi", "quantity", "stockamount")).lower()
        if stok_txt:
            if any(x in stok_txt for x in ("out of stock", "out_of_stock", "outofstock", "yok", "tukendi", "tükendi", "false")):
                continue
            if re.fullmatch(r"0+(?:[.,]0+)?", stok_txt):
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

        if GIYIM_RE.search(f"{ad} {kat_ham}"):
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
        if sponsorlu:
            il["sponsorlu"] = True
        if resim and resim.startswith("https://"):
            il["resim"] = resim
        if kargo_txt in ("0", "0 try", "0.00 try", "true", "evet", "bedava", "ücretsiz", "ucretsiz"):
            il["kargo_bedava"] = True
        ilanlar.append(il)

    return ilanlar


def kategori_esle(il, kategoriler, sabit_kat=""):
    """İlanı sabit kategoriye veya kategoriler.json kurallarına göre en uygun kategoriye eşler."""
    if sabit_kat and sabit_kat != "otomatik":
        return sabit_kat
    metin = " " + katalog.katla(f"{il.get('baslik', '')} {il.get('_kat_ham', '')}") + " "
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
        # Kategori adı ve anahtar kelimelere göre skor
        ad_kelime = [w for w in katalog.katla(kat.get("ad") or "").split() if len(w) >= 3 and w not in ("bebek", "ve", "ile")]
        skor = 0
        kat_tam = katalog.katla(kat.get("ad") or "")
        if kat_tam and kat_tam in metin:
            skor += 10
        for w in ad_kelime:
            if w in metin:
                skor += 3
        for w in gerekli:
            if katalog.katla(w) in metin:
                skor += 4
        if skor > en_skor:
            en_skor = skor
            en_iyi = kid
    return en_iyi if en_skor >= 6 else None


def tum_xml_tara(kategoriler):
    """Tüm aktif anlaşmalı XML feed'lerini tarar, kategori bazlı ilan haritası ve rapor döndürür."""
    kaynaklar = kaynaklari_getir()
    kat_ilan = {}
    rapor = []
    if not kaynaklar:
        return kat_ilan, rapor

    oturum = requests.Session()
    oturum.headers.update({"User-Agent": UA, "Accept": "application/xml, text/xml, */*"})

    for k in kaynaklar:
        magaza = str(k["magaza"]).strip()
        url = str(k["url"]).strip()
        sabit_kat = str(k.get("kategori") or "otomatik").strip()
        sponsorlu = bool(k.get("sponsorlu"))
        print(f"XML okunuyor: {magaza} ({url})")
        try:
            r = oturum.get(url, timeout=45)
            if r.status_code != 200:
                rapor.append({"magaza": magaza, "url": url, "durum": f"HTTP {r.status_code}", "urun": 0})
                print(f"  ✗ {magaza}: HTTP {r.status_code}")
                continue
            r.encoding = r.encoding or "utf-8"
            ilanlar = xml_ayristir(r.text, magaza, sponsorlu=sponsorlu)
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
