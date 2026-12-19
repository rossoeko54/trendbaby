#!/usr/bin/env python3
"""
TrendBaby satıcı tarayıcı: her ürünün en ucuz ilanının Trendyol ürün sayfasını açar,
o ürünü satan tüm satıcıları (ad, satıcı puanı, fiyat, kargo bedava) saticilar.json dosyasına yazar.

Ürün sayfaları robots.txt'ye göre açıktır. Her istek arasında BEKLEME kadar beklenir,
bu yüzden bir taramada ürünlerin bir kısmı yenilenir. Sıra önceliğe göredir: ziyaretçilerin baktığı\nürünler, öncelikli kategorilerin ilk sayfaları, sonra hiç bakılmamış ve en eski bilgiler.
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
ESKIME_GUN = 21
SATICI_BEKLEME = (4, 7)
ONCELIKLI = ["bebek-bezi", "bebek-sutu", "islak-mendil", "puset", "oto-koltugu",
             "ana-kucagi", "biberon", "emzik", "sampuan-banyo", "gogus-pompasi"]
# Öncelikli tarama: her ürün için hedef tazelik (saat). Süre yetmezse en önemliler yine yenilenir.
HEDEF_SAAT = {"ilgi": 6, "oncelikli": 24, "diger": 96}
ONCELIKLI_ILK = 60      # öncelikli kategorilerde sitenin ilk sayfalarında görünen en ucuz N ürün
ILGI_GUN = 7            # ziyaretçi ilgisi için bakılan gün sayısı


def ilgi_puanlari():
    """Son ILGI_GUN günde sayfası açılan ya da mağazaya tıklanan ürünler: {ürün kimliği: puan}.
    GoatCounter'dan okunur (GOATCOUNTER_TOKEN yoksa ya da alınamazsa boş döner, tarama yine çalışır)."""
    anahtar = os.environ.get("GOATCOUNTER_TOKEN", "")
    if not anahtar:
        return {}
    try:
        import istatistik
        ham = istatistik.ham_veri(anahtar)
    except Exception as e:
        print("Ziyaretçi ilgisi alınamadı, öncelik yalnızca kategoriye göre:", type(e).__name__)
        return {}
    bas = (datetime.now(timezone(timedelta(hours=3))).date() - timedelta(days=ILGI_GUN - 1)).isoformat()
    puan = {}
    for h in ham.get("hits") or []:
        m = re.match(r"^(?:urun/|p-|tikla/p-)([a-z0-9-]+)", str(h.get("path") or "").strip("/"))
        if not m:
            continue
        n = sum(int(s.get("daily") or 0) for s in h.get("stats") or [] if str(s.get("day"))[:10] >= bas)
        if n:
            puan[m[1]] = puan.get(m[1], 0) + n * (3 if h.get("event") else 1)   # mağazaya tıklama, görüntülemeden değerli
    return puan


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


def sayfa_urun_puani(html):
    """Ürün sayfasındaki gömülü JSON'dan ürün puanı ve yorum sayısını çıkarır."""
    i = html.find(ANAHTAR)
    if i < 0:
        return None, 0
    try:
        veri, _ = json.JSONDecoder().raw_decode(html, i + len(ANAHTAR))
    except ValueError:
        return None, 0
    rs = ((veri or {}).get("product") or {}).get("ratingScore") or {}
    if not isinstance(rs, dict):
        return None, 0
    ort = rs.get("averageRating")
    say = rs.get("totalRatingCount") or rs.get("totalCount") or rs.get("ratingCount") or 0
    if isinstance(ort, (int, float)) and 0 < ort <= 5 and int(say) > 0:
        return round(float(ort), 1), int(say)
    return None, 0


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
    hedef_set, kat_url, url_pid, url_fiyat = set(), {}, {}, {}
    for u in urunler:
        if not u.get("teklifler"):
            continue
        t = min(u["teklifler"], key=lambda x: x["fiyat"])
        url = (t.get("url") or "").split("?")[0]
        if re.match(r"^https://www\.trendyol\.com/.+-p-\d+$", url):
            kat = u.get("kategori") or "diger"
            hedef_set.add(url)
            kat_url.setdefault(kat, []).append((t["fiyat"], url))
            url_pid.setdefault(url, []).append(u.get("id") or "")
            url_fiyat[url] = min(float(t["fiyat"]), url_fiyat.get(url, 1e12))
    sinir = datetime.now(timezone.utc) - timedelta(days=ESKIME_GUN)
    ilanlar = {u: e for u, e in eski.items() if u in hedef_set and datetime.fromisoformat(e["zaman"]) > sinir}

    # ---- Öncelikli sıralama ----
    # 1) Son 7 günde ziyaretçilerin baktığı/tıkladığı ürünler (hedef 6 saat), en ilgi görenden başlayarak
    # 2) Öncelikli kategorilerde sitenin ilk sayfalarındaki en ucuz ürünler (hedef 24 saat), en eskiden
    # 3) Hiç taranmamış diğer ürünler, kategorilere adil dağıtılarak (round-robin, ucuzdan pahalıya)
    # 4) Süresi dolmuş diğer ürünler (hedef 4 gün), en eskiden
    # 5) Süre kalırsa geri kalanlar, hedefine en çok yaklaşmış olandan
    puan = ilgi_puanlari()
    an = datetime.now(timezone.utc)

    def yas(url):
        e = ilanlar.get(url)
        return (an - datetime.fromisoformat(e["zaman"])).total_seconds() / 3600 if e else None

    oncelikli = set()
    for k in ONCELIKLI:
        oncelikli.update(url for _, url in sorted(kat_url.get(k, []))[:ONCELIKLI_ILK])

    def katman(url):
        if any(puan.get(pid) for pid in url_pid.get(url, [])):
            return "ilgi"
        return "oncelikli" if url in oncelikli else "diger"

    gruplar = {1: [], 2: [], 4: [], 5: []}
    for url in hedef_set:
        k, y = katman(url), yas(url)
        vadesi = y is None or y >= HEDEF_SAAT[k]
        if k == "ilgi" and vadesi:
            gruplar[1].append((-max(puan.get(pid, 0) for pid in url_pid[url]), url))
        elif k == "oncelikli" and vadesi:
            gruplar[2].append((-(y if y is not None else 1e9), url))
        elif k == "diger" and y is None:
            continue  # 3. grup aşağıda kategorilere adil dağıtılır
        elif vadesi:
            gruplar[4].append((-y, url))
        else:
            gruplar[5].append((-(y / HEDEF_SAAT[k]), url))

    # 2b) Satıcı listesi 3 günden eski ve ilanın güncel fiyatını tutan satıcı yok: sitede satıcı adı
    #     görünmez (satıcı değişmiş). Fiyatı en çok değişenden başlayarak yenilenir.
    degisen = []
    for url in hedef_set:
        y, e = yas(url), ilanlar.get(url)
        if y is None or y < 72 or not e:
            continue
        fy = url_fiyat.get(url)
        fl = [float(x["fiyat"]) for x in e.get("saticilar") or [] if isinstance(x.get("fiyat"), (int, float))]
        if fy and fl and not any(abs(f - fy) <= 0.5 for f in fl):
            degisen.append((-abs(min(fl) - fy) / max(fy, 1), url))

    taranmamis_kuyruk = []
    for k in sorted(kat_url.keys()):
        gor, q = set(), []
        for fiyat, url in sorted(kat_url[k]):
            if url not in gor and url not in ilanlar and katman(url) == "diger":
                gor.add(url)
                q.append(url)
        if q:
            taranmamis_kuyruk.append(q)

    def _round_robin(kuyruklar):
        sonuc, gor = [], set()
        idx = 0
        while True:
            eklendi = False
            for q in kuyruklar:
                if idx < len(q):
                    eklendi = True
                    u = q[idx]
                    if u not in gor:
                        gor.add(u)
                        sonuc.append(u)
            if not eklendi:
                break
            idx += 1
        return sonuc

    grup3 = _round_robin(taranmamis_kuyruk)
    sira, gor = [], set()
    for liste in ([u for _, u in sorted(gruplar[1])], [u for _, u in sorted(gruplar[2])],
                  [u for _, u in sorted(degisen)], grup3,
                  [u for _, u in sorted(gruplar[4])], [u for _, u in sorted(gruplar[5])]):
        for u in liste:
            if u not in gor:
                gor.add(u)
                sira.append(u)
    print(f"Öncelik: ilgi gören {len(gruplar[1])}, öncelikli kategori {len(gruplar[2])}, hiç taranmamış {len(grup3)}, "
          f"satıcısı değişmiş {len(degisen)}, süresi dolmuş {len(gruplar[4])}, diğer {len(gruplar[5])} (ziyaretçi ilgisi: {len(puan)} ürün)")
    hedef = list(hedef_set)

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
            time.sleep(random.uniform(*SATICI_BEKLEME))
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
            up, uy = sayfa_urun_puani(r.text)
            kayit = {"zaman": simdi(), "saticilar": sat, **({"tukendi": True} if not sat else {})}
            if up:
                kayit["urun_puan"] = up
                kayit["urun_yorum"] = uy
            ilanlar[url] = kayit
            sayi += 1
            if sayi % 50 == 0:
                _kaydet(ilanlar)
                print(f"  {sayi} ürün sayfası okundu (ara kayıt alındı)")
    _kaydet(ilanlar)
    print(f"{sayi} ürün sayfası okundu, toplam {len(ilanlar)} ürünün satıcı bilgisi var.")


if __name__ == "__main__":
    main()
