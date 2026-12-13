#!/usr/bin/env python3
"""Yayın sonrası arama motorlarına (Bing, Yandex, DuckDuckGo) IndexNow bildirimi gönderir."""
import json
import re
import urllib.request
from pathlib import Path

HOST = "trendbaby.com.tr"
KEY = "7b4e9a2c1f8d63e0a5c2b94e1d7f3a8c"
SITEMAP = Path("_site/sitemap.xml")


def main():
    if not SITEMAP.exists():
        print("IndexNow atlandı (_site/sitemap.xml yok).")
        return
    urller = re.findall(r"<loc>(https://[^<]+)</loc>", SITEMAP.read_text(encoding="utf-8"))
    if not urller:
        return
    # Öncelik: ana sayfa, kategoriler, markalar ve ilk ürünler (en fazla 10.000 URL/istek)
    hedef = urller[:10000]
    veri = json.dumps({
        "host": HOST,
        "key": KEY,
        "keyLocation": f"https://{HOST}/{KEY}.txt",
        "urlList": hedef,
    }).encode("utf-8")
    istek = urllib.request.Request(
        "https://api.indexnow.org/indexnow",
        data=veri,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(istek, timeout=20) as r:
            print(f"IndexNow bildirimi gönderildi: {len(hedef)} URL (HTTP {r.status})")
    except Exception as hata:
        print(f"IndexNow bildirimi gönderilemedi: {hata}")


if __name__ == "__main__":
    main()
