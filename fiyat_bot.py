#!/usr/bin/env python3
"""
TrendBaby fiyat botu

urunler.json dosyasındaki her ürünün Trendyol, Amazon, n11 ve Hepsiburada
sayfalarını açar, sadece fiyatı okur ve sonuçları fiyatlar.json dosyasına
en ucuzdan pahalıya sıralı olarak yazar. Site bu dosyayı okuyarak fiyatları gösterir.

Kullanım:
  python fiyat_bot.py                 # tüm ürünleri günceller
  python fiyat_bot.py --dene LINK     # tek bir ürün linkini dener, fiyatı yazar

Kurallar:
  - Her sitenin robots.txt kuralına uyar; izin verilmeyen sayfayı açmaz.
  - Mağazaları sırayla dolaşır; aynı mağazanın sayfalarını 8-15 saniye arayla açar.
  - Bir sayfa okunamazsa son bilinen fiyatı "eski" olarak işaretleyip saklar.
"""
import argparse
import datetime as dt
import json
import random
import re
import sys
import time
from pathlib import Path
from urllib import robotparser
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

KLASOR = Path(__file__).resolve().parent
URUNLER = KLASOR / "urunler.json"
FIYATLAR = KLASOR / "fiyatlar.json"

UA = "Mozilla/5.0 (compatible; TrendBabyFiyatBot/1.0; +https://trendbaby.com.tr/bot)"
BEKLEME = (8, 15)          # aynı mağazaya iki istek arasında beklenecek saniye
MIN_FIYAT, MAX_FIYAT = 1, 500_000

MAGAZALAR = {
    "trendyol.com": "Trendyol",
    "amazon.com.tr": "Amazon",
    "n11.com": "n11",
    "hepsiburada.com": "Hepsiburada",
}

# JSON-LD ve meta etiketlerinde fiyat yoksa denenecek sayfa seçicileri.
# Siteler tasarımlarını değiştirdikçe bunların güncellenmesi gerekebilir.
SECICILER = {
    "Amazon": ["#corePrice_feature_div .a-offscreen", "#corePriceDisplay_desktop_feature_div .a-offscreen",
               ".a-price .a-offscreen", "#priceblock_ourprice", "#priceblock_dealprice"],
    "Trendyol": ["[data-testid='price-current-price']", ".prc-dsc", ".product-price-container .prc-dsc"],
    "Hepsiburada": ["[data-test-id='price-current-price']", "[data-test-id='default-price']", "#offering-price"],
    "n11": [".newPrice ins", ".unf-p-summary-price", ".priceContainer ins"],
}

oturum = requests.Session()
oturum.headers.update({"User-Agent": UA, "Accept-Language": "tr-TR,tr;q=0.9"})
_robots = {}


def simdi():
    return dt.datetime.now(ZoneInfo("Europe/Istanbul")).isoformat(timespec="seconds")


def magaza_bul(url):
    host = urlparse(url).netloc.lower()
    for alan, ad in MAGAZALAR.items():
        if host == alan or host.endswith("." + alan):
            return ad
    return None


def robots_izin(url):
    p = urlparse(url)
    anahtar = f"{p.scheme}://{p.netloc}"
    if anahtar not in _robots:
        rp = robotparser.RobotFileParser()
        try:
            r = oturum.get(anahtar + "/robots.txt", timeout=15)
            if r.status_code in (401, 403):
                rp.disallow_all = True
            elif r.status_code >= 400:
                rp.allow_all = True
            else:
                rp.parse(r.text.splitlines())
        except requests.RequestException:
            rp.disallow_all = True      # robots.txt okunamazsa temkinli davran
        _robots[anahtar] = rp
    return _robots[anahtar].can_fetch(UA, url)


def fiyat_cevir(metin):
    """'1.249,90 TL', '₺1.249', '1249.90' gibi yazımları sayıya çevirir."""
    if metin is None:
        return None
    if isinstance(metin, (int, float)):
        return float(metin)
    s = re.sub(r"[^\d.,]", "", str(metin))
    if not s:
        return None
    if re.fullmatch(r"\d+(\.\d{1,2})?", s):           # makine biçimi: 1249.9
        return float(s)
    if "," in s and "." in s:                           # 1.249,90 veya 1,249.90
        ondalik = "," if s.rfind(",") > s.rfind(".") else "."
        binlik = "." if ondalik == "," else ","
        s = s.replace(binlik, "").replace(ondalik, ".")
    elif "," in s:                                      # 1249,90 veya 1,249
        bas, son = s.rsplit(",", 1)
        s = bas.replace(",", "") + ("." + son if len(son) <= 2 else son)
    else:                                               # 1.249 (Türkçe binlik)
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def _jsonld_gez(veri):
    if isinstance(veri, list):
        for x in veri:
            yield from _jsonld_gez(x)
    elif isinstance(veri, dict):
        if "offers" in veri:
            yield veri["offers"]
        for k in ("@graph", "mainEntity", "itemListElement"):
            if k in veri:
                yield from _jsonld_gez(veri[k])


def jsonld_fiyat(soup):
    for etiket in soup.find_all("script", type="application/ld+json"):
        try:
            veri = json.loads(etiket.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        for teklif in _jsonld_gez(veri):
            for t in (teklif if isinstance(teklif, list) else [teklif]):
                if isinstance(t, dict):
                    f = fiyat_cevir(t.get("price") or t.get("lowPrice"))
                    if f:
                        return f
    return None


def meta_fiyat(soup):
    for secici in ("meta[itemprop='price']", "meta[property='product:price:amount']",
                   "meta[property='og:price:amount']"):
        e = soup.select_one(secici)
        if e and e.get("content"):
            f = fiyat_cevir(e["content"])
            if f:
                return f
    return None


def secici_fiyat(soup, magaza):
    for secici in SECICILER.get(magaza, []):
        e = soup.select_one(secici)
        if e:
            f = fiyat_cevir(e.get_text(" ", strip=True))
            if f:
                return f
    return None


def fiyat_oku(url):
    magaza = magaza_bul(url)
    if not magaza:
        raise ValueError("Desteklenmeyen mağaza (sadece Trendyol, Amazon, n11, Hepsiburada)")
    if not robots_izin(url):
        raise PermissionError("robots.txt bu sayfanın okunmasına izin vermiyor")
    r = oturum.get(url, timeout=25)
    if r.status_code != 200:
        raise ConnectionError(f"Sayfa açılamadı (HTTP {r.status_code}), site botu engellemiş olabilir")
    soup = BeautifulSoup(r.text, "html.parser")
    fiyat = jsonld_fiyat(soup) or meta_fiyat(soup) or secici_fiyat(soup, magaza)
    if not fiyat or not (MIN_FIYAT <= fiyat <= MAX_FIYAT):
        raise ValueError("Sayfada fiyat bulunamadı (ürün stokta olmayabilir ya da sayfa yapısı değişmiş olabilir)")
    return magaza, round(fiyat, 2)


def yukle(yol, varsayilan):
    try:
        return json.loads(yol.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return varsayilan


def sirala_dagit(isler):
    """Linkleri mağazalara göre sırayla dağıtır: Trendyol, Amazon, n11, Hepsiburada, Trendyol..."""
    gruplar = {}
    for is_ in isler:
        gruplar.setdefault(magaza_bul(is_[1]) or "?", []).append(is_)
    sonuc = []
    while any(gruplar.values()):
        for g in gruplar.values():
            if g:
                sonuc.append(g.pop(0))
    return sonuc


def guncelle():
    urunler = yukle(URUNLER, [])
    onceki = {u["id"]: u for u in yukle(FIYATLAR, {}).get("urunler", [])}
    isler = sirala_dagit([(u, url) for u in urunler for url in u.get("linkler", [])])
    teklifler = {u["id"]: [] for u in urunler}
    son_istek = {}                                   # mağaza -> son istek zamanı
    for urun, url in isler:
        magaza = magaza_bul(url) or "?"
        bekle = random.uniform(*BEKLEME) - (time.monotonic() - son_istek.get(magaza, -1e9))
        if bekle > 0:
            time.sleep(bekle)                        # aynı mağazaya en az 8-15 sn arayla git
        son_istek[magaza] = time.monotonic()
        eski = {t["url"]: t for t in onceki.get(urun["id"], {}).get("teklifler", [])}
        try:
            magaza, fiyat = fiyat_oku(url)
            teklifler[urun["id"]].append({"magaza": magaza, "fiyat": fiyat, "url": url,
                                          "kontrol": simdi(), "durum": "guncel"})
            print(f"  ✓ {urun['ad']} · {magaza}: {fiyat:,.2f} ₺")
        except Exception as hata:
            print(f"  ✗ {urun['ad']} · {url}: {hata}")
            if url in eski:                          # son bilinen fiyatı koru
                teklifler[urun["id"]].append(dict(eski[url], durum="eski", hata=str(hata)))
    sonuc = []
    for urun in urunler:
        t = sorted(teklifler[urun["id"]], key=lambda x: x["fiyat"])
        sonuc.append({**{k: v for k, v in urun.items() if k != "linkler"},
                      "teklifler": t, "en_ucuz": t[0]["fiyat"] if t else None})
    FIYATLAR.write_text(json.dumps({"guncelleme": simdi(), "urunler": sonuc},
                                   ensure_ascii=False, indent=2), encoding="utf-8")
    guncel = sum(x["durum"] == "guncel" for u in sonuc for x in u["teklifler"])
    print(f"\n{guncel}/{len(isler)} link güncellendi. Sonuç: {FIYATLAR.name}")


def main():
    ap = argparse.ArgumentParser(description="TrendBaby fiyat botu")
    ap.add_argument("--dene", metavar="LINK", help="tek bir ürün linkini dene")
    a = ap.parse_args()
    if a.dene:
        try:
            magaza, fiyat = fiyat_oku(a.dene)
            print(f"{magaza}: {fiyat:,.2f} ₺")
        except Exception as hata:
            print(f"Okunamadı: {hata}")
            sys.exit(1)
    else:
        guncelle()


if __name__ == "__main__":
    main()
