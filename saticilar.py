#!/usr/bin/env python3
"""
TrendBaby satıcı tarayıcı: her ürünün en ucuz ilanının Trendyol ürün sayfasını açar,
o ürünü satan tüm satıcıları (ad, satıcı puanı, fiyat, kargo bedava) saticilar.json dosyasına yazar.

Ürün sayfaları robots.txt'ye göre açıktır. Her istek arasında BEKLEME kadar beklenir,
bu yüzden bir gecede ürünlerin bir kısmı yenilenir: önce hiç bakılmamış, sonra en eski bilgiler.
Satıcıların vergi no, adres gibi bilgileri alınmaz; yalnızca mağaza adı ve puanı saklanır.

  python saticilar.py                 # süre sınırı SATICI_SURE saniye (varsayılan 150 dk)
  python saticilar.py --dosya X.html  # indirilmiş bir sayfayı dener
"""
import argparse
import json
import os
import random
import re
import signal
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fiyat_bot import BEKLEME, oturum, robots_izin, simdi

KOK = Path(__file__).resolve().parent
FIYATLAR = KOK / "fiyatlar.json"
SATICILAR = KOK / "saticilar.json"
ANAHTAR = 'window["__envoy__SHARED_PROPS"]='
EN_FAZLA_SATICI = 8
ESKIME_GUN = 10
ONCELIKLI = ["bebek-bezi", "bebek-sutu", "islak-mendil", "puset", "oto-koltugu",
             "ana-kucagi", "biberon", "emzik", "sampuan-banyo", "gogus-pompasi"]


def _fiyat(v):
    p = (v or {}).get("price") or {}
    for k in ("discountedPrice", "sellingPrice"):
        x = (p.get(k) or {}).get("value")
        if isinstance(x, (int, float)) and x >= 10:
            return round(float(x), 2)
    return None


def _puan(m):
    s = (m or {}).get("sellerScore") or {}
    v = s.get("value")
    return round(float(v), 1) if isinstance(v, (int, float)) and 0 < v <= 10 else None


def _satici(m, v, temel):
    fiyat = _fiyat(v)
    if not m or not m.get("name") or not fiyat:
        return None
    if v.get("sellable") is False or v.get("inStock") is False:
        return None
    s = {"ad": re.sub(r"\s+", " ", str(m["name"])).strip()[:60], "fiyat": fiyat}
    if _puan(m):
        s["puan"] = _puan(m)
    if v.get("freeCargo") is True or m.get("freeCargo") is True:
        s["kargo_bedava"] = True
    if isinstance(m.get("id"), int):
        s["url"] = f"{temel}?merchantId={m['id']}"
    return s


def sayfa_saticilari(html, temel):
    i = html.find(ANAHTAR)
    if i < 0:
        return None
    try:
        veri, _ = json.JSONDecoder().raw_decode(html, i + len(ANAHTAR))
    except ValueError:
        return None
    ml = ((veri or {}).get("product") or {}).get("merchantListing") or {}
    if not ml:
        return None
    liste = []
    ilk = _satici(ml.get("merchant"), ml.get("winnerVariant") or {}, temel)
    if ilk:
        liste.append(ilk)
    for o in ml.get("otherMerchants") or []:
        for v in o.get("variants") or []:
            s = _satici(o, v, temel)
            if s:
                liste.append(s)
                break
    gorulen, sonuc = set(), []
    for s in sorted(liste, key=lambda x: x["fiyat"]):
        if s["ad"].lower() in gorulen:
            continue
        gorulen.add(s["ad"].lower())
        sonuc.append(s)
    return sonuc[:EN_FAZLA_SATICI]


def _kaydet(ilanlar):
    gecici = SATICILAR.with_suffix(".json.tmp")
    gecici.write_text(json.dumps({"guncelleme": simdi(), "ilanlar": ilanlar}, ensure_ascii=False), encoding="utf-8")
    os.replace(gecici, SATICILAR)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dosya")
    a = ap.parse_args()
    if a.dosya:
        for s in sayfa_saticilari(Path(a.dosya).read_text(encoding="utf-8"), "https://www.trendyol.com/ornek-p-1") or []:
            print(s)
        return

    urunler = json.loads(FIYATLAR.read_text(encoding="utf-8"))["urunler"]
    eski = json.loads(SATICILAR.read_text(encoding="utf-8")).get("ilanlar", {}) if SATICILAR.exists() else {}
    hedef, oncelik = [], {}
    for u in urunler:
        t = min(u["teklifler"], key=lambda x: x["fiyat"])
        url = (t.get("url") or "").split("?")[0]
        if re.match(r"^https://www\.trendyol\.com/.+-p-\d+$", url):
            hedef.append(url)
            kat = u.get("kategori") or ""
            p = ONCELIKLI.index(kat) if kat in ONCELIKLI else 99
            if p < oncelik.get(url, 99):
                oncelik[url] = p
    hedef = list(dict.fromkeys(hedef))
    sinir = datetime.now(timezone.utc) - timedelta(days=ESKIME_GUN)
    ilanlar = {u: e for u, e in eski.items() if u in hedef and datetime.fromisoformat(e["zaman"]) > sinir}
    sira = sorted(hedef, key=lambda u: (oncelik.get(u, 99), ilanlar.get(u, {}).get("zaman", "")))

    dur = {"evet": False}

    def _kapat(sig, _frame):
        dur["evet"] = True
        print(f"  Sinyal alındı ({sig}), mevcut veriler kaydedilip çıkılıyor...")

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _kapat)
        except (OSError, ValueError):
            pass

    sure = int(os.environ.get("SATICI_SURE", "7200"))
    bitis, sayi, ilk = time.time() + sure, 0, True
    print(f"{len(hedef)} ürün sayfası, {len(ilanlar)} tanesinin bilgisi güncel. Süre sınırı {sure // 60} dk.")
    for url in sira:
        if dur["evet"] or time.time() > bitis:
            break
        if not robots_izin(url):
            continue
        if not ilk:
            time.sleep(random.uniform(*BEKLEME))
        ilk = False
        try:
            r = oturum.get(url, timeout=25)
        except Exception as hata:
            print(f"  ✗ {url}: {hata}")
            continue
        if r.status_code in (403, 429):
            print(f"  ✗ HTTP {r.status_code}: site istekleri sınırladı, tarama durduruldu.")
            break
        if r.status_code == 404:
            ilanlar[url] = {"zaman": simdi(), "saticilar": [], "tukendi": True}
            sayi += 1
            continue
        if r.status_code != 200:
            continue
        sat = sayfa_saticilari(r.text, url)
        if sat is not None:
            ilanlar[url] = {"zaman": simdi(), "saticilar": sat, **({"tukendi": True} if not sat else {})}
            sayi += 1
            if sayi % 50 == 0:
                _kaydet(ilanlar)
                print(f"  {sayi} ürün sayfası okundu (ara kayıt alındı)")
    _kaydet(ilanlar)
    print(f"{sayi} ürün sayfası okundu, toplam {len(ilanlar)} ürünün satıcı bilgisi var.")


if __name__ == "__main__":
    main()
