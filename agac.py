#!/usr/bin/env python3
"""
Trendyol kategori ağacını çıkarır: verilen kategori sayfalarından başlayıp sayfadaki
"Kategori" filtresinde görünen alt kategorileri sırayla açar (robots.txt'ye uyar, istekler arası bekler).
Çıktı: kategori_agaci.json  [{id, ad, url, ust, derinlik}]

  python agac.py https://www.trendyol.com/anne-bebek-bakim-x-c101414 ...
"""
import html
import json
import random
import re
import sys
import time
import unicodedata

from fiyat_bot import BEKLEME, oturum, robots_izin

FACET = re.compile(r'id="web-aggregations-checkbox-WebCategory-(\d+)" aria-label="([^"]+)"')
EN_FAZLA = 70


def slug(ad):
    s = ad.replace("ı", "i").replace("İ", "i").lower()
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-") or "kategori"


def alt_kategoriler(html_metin):
    i = html_metin.find('data-aggregationtype="WebCategory"')
    if i < 0:
        return []
    j = html_metin.find("data-aggregationtype=", i + 40)
    blok = html_metin[i: j if j > 0 else i + 200000]
    return [(int(m.group(1)), html.unescape(m.group(2))) for m in FACET.finditer(blok)]


def main(kokler):
    kuyruk, gorulen, sonuc, ilk = [], set(), [], True
    for url in kokler:
        m = re.search(r"-c(\d+)", url)
        if m:
            kuyruk.append((int(m.group(1)), None, url, None, 0))
    while kuyruk and len(gorulen) < EN_FAZLA:
        kid, ad, url, ust, der = kuyruk.pop(0)
        if kid in gorulen:
            continue
        gorulen.add(kid)
        if not robots_izin(url):
            print("robots izin vermiyor:", url)
            continue
        if not ilk:
            time.sleep(random.uniform(*BEKLEME))
        ilk = False
        try:
            r = oturum.get(url, timeout=30)
        except Exception as h:
            print("hata", url, h)
            continue
        if r.status_code != 200:
            print("HTTP", r.status_code, url)
            continue
        cocuklar = [(i, a) for i, a in alt_kategoriler(r.text) if i != kid]
        if ad is None:
            t = re.search(r"<h1[^>]*>(.*?)</h1>", r.text, re.S)
            ad = html.unescape(re.sub("<[^>]+>", "", t.group(1))).strip() if t else str(kid)
        sonuc.append({"id": kid, "ad": ad, "url": r.url.split("?")[0], "ust": ust, "derinlik": der,
                      "cocuk": [i for i, _ in cocuklar]})
        print(f"{'  ' * der}{ad} (c{kid}) -> {len(cocuklar)} alt")
        for i, a in cocuklar:
            if i not in gorulen and der < 3:
                kuyruk.append((i, a, f"https://www.trendyol.com/{slug(a)}-x-c{i}", kid, der + 1))
    json.dump(sonuc, open("kategori_agaci.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(len(sonuc), "kategori yazıldı")


if __name__ == "__main__":
    main(sys.argv[1:])
