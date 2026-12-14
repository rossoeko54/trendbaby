#!/usr/bin/env python3
"""
Trendyol dışındaki mağazalar: Gratis, Joker, Civil, WelcomeBaby, BebekHouse, KraftBaby, EleleBaby ve Happy.

Hepsi robots.txt'de bu sayfalara izin veriyor ve kullanım koşullarında
otomatik okumayı yasaklayan bir madde yok.
İstekler arasında BEKLEME kadar beklenir. Üye kartı fiyatları (Gratis Kart) alınmaz;
herkesin ödediği fiyat alınır. Stokta olmayan ürünler atlanır.

  python magazalar.py gratis https://www.gratis.com/anne-bebek/bebek-bezi-c-50706   # dener
  python magazalar.py happy https://www.happy.com.tr/anne-bebek/bebek-bezi         # dener
"""
import html as html_mod
import json
import random
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from fiyat_bot import BEKLEME, UA, fiyat_cevir, robots_izin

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


# ---------- Ticimax mağazaları (KraftBaby, EleleBaby) ----------

def ticimax(magaza, url, marka_onek="", en_fazla=3):
    ilanlar, gorulen = [], set()
    for sayfa in range(1, en_fazla + 1):
        sayfa_url = url if sayfa == 1 else f"{url}?sayfa={sayfa}"
        html = _getir(sayfa_url, aralik=(4, 7))
        if not html:
            break
        soup = BeautifulSoup(html, "html.parser")
        yeni = 0
        for kart in soup.select(".productItem"):
            if kart.select_one(".tukendi, .outOfStock, .soldOut"):
                continue
            a = kart.select_one("a.detailLink[href]")
            if not a:
                continue
            link = urljoin(url, a["href"].split("?")[0])
            if link in gorulen:
                continue
            ad = (a.get("title") or a.get_text(" ", strip=True) or "").strip()
            if not ad or len(ad) < 4:
                continue
            if marka_onek and not ad.lower().startswith(marka_onek.lower()):
                ad = f"{marka_onek} {ad}"
            f_el = kart.select_one(".discountPriceSpan, .currentPrice, .regularPriceSpan")
            fiyat = fiyat_cevir(f_el.get_text(" ", strip=True)) if f_el else None
            if not fiyat or fiyat < 10:
                continue
            img = kart.select_one("img")
            resim = None
            if img:
                for attr in ("data-original", "data-src", "src"):
                    v = (img.get(attr) or "").strip()
                    if v.startswith("//"):
                        v = "https:" + v
                    if v.startswith("https://") and "placeholder" not in v:
                        resim = v
                        break
            gorulen.add(link)
            il = {"magaza": magaza, "baslik": ad, "fiyat": round(fiyat, 2), "url": link}
            if resim:
                il["resim"] = resim
            ilanlar.append(il)
            yeni += 1
        print(f"  {magaza} sayfa {sayfa}: {yeni} ilan")
        if yeni < 12:
            break
    return ilanlar


# ---------- Happy (happy.com.tr — sayfa içi JSON-LD ürün kartları) ----------

_happy_onbellek = {}
_happy_kilit = threading.Lock()
LD_JSON_RE = re.compile(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.I | re.S)


def happy_sayfa(html):
    ilanlar = []
    dec = json.JSONDecoder()
    for m in LD_JSON_RE.finditer(html):
        metin = m.group(1).lstrip()
        if not metin or '"Product"' not in metin:
            continue
        try:
            veri, _ = dec.raw_decode(metin)
        except ValueError:
            continue
        if not isinstance(veri, dict) or veri.get("@type") != "Product":
            continue
        teklif = veri.get("offers")
        if isinstance(teklif, list):
            teklif = teklif[0] if teklif else {}
        if not isinstance(teklif, dict):
            continue
        stok = str(teklif.get("availability") or "").lower()
        if stok and "outofstock" in stok:
            continue
        fiyat = fiyat_cevir(teklif.get("price"))
        ad = html_mod.unescape(str(veri.get("name") or "")).strip()
        url = str(veri.get("url") or "").strip()
        if not (fiyat and fiyat >= 10 and ad and url.startswith("https://www.happy.com.tr/")):
            continue
        il = {"magaza": "Happy", "baslik": ad, "fiyat": round(fiyat, 2), "url": url}
        resim = str(veri.get("image") or "").strip()
        if resim.startswith("https://"):
            il["resim"] = resim
        ilanlar.append(il)
    return ilanlar


def happy(url, en_fazla=6, gerekli=None):
    anahtar = (url, en_fazla)
    with _happy_kilit:
        if anahtar in _happy_onbellek:
            ham = _happy_onbellek[anahtar]
        else:
            ham = None
    if ham is None:
        ham, gorulen = [], set()
        for sayfa in range(1, en_fazla + 1):
            sayfa_url = url if sayfa == 1 else f"{url}?page={sayfa}"
            html = _getir(sayfa_url, aralik=(3, 6))
            if not html:
                break
            sayfa_ilan = happy_sayfa(html)
            yeni = [il for il in sayfa_ilan if il["url"] not in gorulen]
            print(f"  Happy sayfa {sayfa}: {len(yeni)} ilan")
            if not yeni:
                break
            gorulen.update(il["url"] for il in yeni)
            ham += yeni
            if len(sayfa_ilan) < 24:
                break
        with _happy_kilit:
            _happy_onbellek[anahtar] = ham
    if not gerekli:
        return list(ham)
    terimler = [t.lower() for t in gerekli]
    return [il for il in ham if any(t in il["baslik"].lower() for t in terimler)]


def kaynak_tara(k):
    """kategoriler.json'daki bir 'diger' kaydını okur."""
    tip = (k.get("tip") or k.get("magaza") or "").lower()
    if tip == "gratis":
        return gratis(k["url"])
    if tip == "happy":
        return happy(k["url"], k.get("en_fazla", 6), k.get("gerekli"))
    if tip == "ticimax":
        return ticimax(k.get("magaza") or "Mağaza", k["url"], k.get("marka_onek") or "")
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
    elif len(sys.argv) > 2 and sys.argv[1] == "happy":
        for il in happy(sys.argv[2], 1)[:10]:
            print(il)
