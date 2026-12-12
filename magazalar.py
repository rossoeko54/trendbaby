#!/usr/bin/env python3
"""
Trendyol dışındaki mağazalar: Gratis ve Joker.

Her ikisi de robots.txt'de bu sayfalara izin veriyor ve kullanım koşullarında
otomatik okumayı yasaklayan bir madde yok (11 Aralık 2026'da kontrol edildi).
İstekler arasında BEKLEME kadar beklenir. Üye kartı fiyatları (Gratis Kart) alınmaz;
herkesin ödediği fiyat alınır. Stokta olmayan ürünler atlanır.

  python magazalar.py gratis https://www.gratis.com/anne-bebek/bebek-bezi-c-50706   # dener
"""
import json
import random
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import requests

from fiyat_bot import BEKLEME, UA, robots_izin

NEXT_RE = re.compile(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)')
_kilit = threading.Lock()
_son_istek = {}
_yerel = threading.local()
HATA_SAYAC = {}


def _oturum():
    s = getattr(_yerel, "s", None)
    if s is None:
        s = requests.Session()
        s.headers.update({"User-Agent": UA, "Accept-Language": "tr-TR,tr;q=0.9"})
        _yerel.s = s
    return s


def _bekle(host, aralik):
    with _kilit:
        simdi = time.monotonic()
        hedef = _son_istek.get(host, 0.0) + random.uniform(*aralik)
        bekleme = max(0.0, hedef - simdi)
        _son_istek[host] = simdi + bekleme
    if bekleme > 0:
        time.sleep(bekleme)


def _getir(url, aralik=BEKLEME):
    if not robots_izin(url):
        print(f"  robots.txt izin vermiyor: {url}")
        return None
    host = urlparse(url).netloc.lower()
    _bekle(host, aralik)
    try:
        r = _oturum().get(url, timeout=30)
    except Exception as hata:
        with _kilit:
            HATA_SAYAC[host] = HATA_SAYAC.get(host, 0) + 1
        print(f"  ✗ {url}: {hata}")
        return None
    if r.status_code != 200:
        with _kilit:
            HATA_SAYAC[host] = HATA_SAYAC.get(host, 0) + 1
        print(f"  ✗ {url}: HTTP {r.status_code}")
        return None
    return r.text


# ---------- Gratis (Next.js sayfası, ürün listesi sayfaya gömülü) ----------

def gratis_sayfa(html):
    parca = []
    for m in NEXT_RE.finditer(html):
        try:
            parca.append(json.loads('"' + m.group(1) + '"'))
        except ValueError:
            pass
    s = "".join(parca)
    i = s.find('"products":[')
    if i < 0:
        return []
    try:
        urunler, _ = json.JSONDecoder().raw_decode(s, i + len('"products":'))
    except ValueError:
        return []
    ilanlar = []
    for p in urunler:
        if not isinstance(p, dict) or p.get("stockStatus") == "NONE" or p.get("isActive") is False:
            continue
        fiyat = ((p.get("prices") or {}).get("discountedPrice") or (p.get("prices") or {}).get("normalPrice"))
        ad = ((p.get("attributes") or {}).get("displayName") or "").strip()
        url = p.get("shareLink") or ""
        if not (isinstance(fiyat, (int, float)) and fiyat > 0 and ad and url.startswith("https://www.gratis.com/")):
            continue
        resim = next((x.get("fileUrl") for x in (p.get("imageUrls") or []) if isinstance(x, dict) and x.get("fileUrl")), None)
        il = {"magaza": "Gratis", "baslik": ad, "fiyat": round(fiyat / 100, 2), "url": url}
        if resim and resim.startswith("https://"):
            il["resim"] = resim
        if isinstance(p.get("reviewAverage"), (int, float)) and (p.get("reviewCount") or 0) > 0:
            il["puan"] = round(float(p["reviewAverage"]), 1)
            il["yorum"] = int(p["reviewCount"])
        ilanlar.append(il)
    return ilanlar


def gratis(url, en_fazla=10):
    ilanlar, gorulen = [], set()
    for sayfa in range(1, en_fazla + 1):
        html = _getir(url + (f"?page={sayfa}" if sayfa > 1 else ""), aralik=(5, 9))
        if not html:
            break
        yeni = [il for il in gratis_sayfa(html) if il["url"] not in gorulen]
        print(f"  Gratis sayfa {sayfa}: {len(yeni)} ilan")
        if not yeni:
            break
        gorulen.update(il["url"] for il in yeni)
        ilanlar += yeni
    return ilanlar


# ---------- Shopify mağazaları (Joker, Civil, WelcomeBaby, BebekHouse) ----------

SHOPIFY_MAGAZALAR = {
    "joker": ("Joker", "https://www.joker.com.tr"),
    "civil": ("Civil", "https://www.civilim.com"),
    "welcomebaby": ("WelcomeBaby", "https://www.welcomebaby.com.tr"),
    "bebekhouse": ("BebekHouse", "https://www.bebekhouse.com"),
}


def shopify(magaza, kok, koleksiyon, turler=None, en_fazla=6):
    ilanlar = []
    for sayfa in range(1, en_fazla + 1):
        html = _getir(f"{kok}/collections/{koleksiyon}/products.json?limit=250&page={sayfa}", aralik=(2, 4))
        if not html:
            break
        try:
            urunler = json.loads(html).get("products") or []
        except ValueError:
            break
        print(f"  {magaza} {koleksiyon} sayfa {sayfa}: {len(urunler)} ürün")
        for p in urunler:
            if turler and p.get("product_type") not in turler:
                continue
            fiyatlar = [float(v["price"]) for v in p.get("variants") or [] if v.get("available") and v.get("price") and float(v["price"]) >= 10]
            if not fiyatlar or not p.get("handle") or not p.get("title"):
                continue
            baslik = p["title"].strip()
            vendor = (p.get("vendor") or "").strip()
            if vendor and vendor.lower() not in ("genel", "diğer", "diger", magaza.lower()) and not baslik.lower().startswith(vendor.lower()):
                baslik = f"{vendor} {baslik}"
            il = {"magaza": magaza, "baslik": baslik, "fiyat": round(min(fiyatlar), 2),
                  "url": f"{kok}/products/{p['handle']}"}
            resim = next((x.get("src") for x in p.get("images") or [] if x.get("src")), None)
            if resim and resim.startswith("https://"):
                il["resim"] = resim
            ilanlar.append(il)
        if len(urunler) < 250:
            break
    return ilanlar


def joker(koleksiyon, turler, en_fazla=6):
    return shopify("Joker", "https://www.joker.com.tr", koleksiyon, turler, en_fazla)


def kaynak_tara(k):
    """kategoriler.json'daki bir 'diger' kaydını okur."""
    tip = (k.get("tip") or k.get("magaza") or "").lower()
    if tip == "gratis":
        return gratis(k["url"])
    if tip in SHOPIFY_MAGAZALAR:
        magaza, kok = SHOPIFY_MAGAZALAR[tip]
        return shopify(magaza, kok, k["koleksiyon"], set(k.get("turler") or []))
    return []


def kaynaklari_tara(kaynaklar):
    """Farklı mağaza kaynaklarını domain bazlı hız sınırını koruyarak paralel tarar."""
    if not kaynaklar:
        return []
    if len(kaynaklar) == 1:
        try:
            return kaynak_tara(kaynaklar[0])
        except Exception as hata:
            print(f"  ✗ {kaynaklar[0].get('magaza')}: {hata}")
            return []
    sonuc = []
    with ThreadPoolExecutor(max_workers=min(4, len(kaynaklar))) as havuz:
        futlar = [(k, havuz.submit(kaynak_tara, k)) for k in kaynaklar]
        for k, f in futlar:
            try:
                sonuc += f.result()
            except Exception as hata:
                print(f"  ✗ {k.get('magaza')}: {hata}")
    return sonuc


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "gratis":
        for il in gratis(sys.argv[2], 1)[:10]:
            print(il)
