#!/usr/bin/env python3
"""
Keşif: Hepsiburada, n11 ve Amazon'un robots.txt kurallarını ve site haritalarını okuyup
anne-bebek kategori adreslerini bulur. İstenirse verilen adreslerin örnek sayfasını indirir.

  python kesif.py                    # robots + site haritası taraması -> kesif_raporu.txt
  python kesif.py --indir URL [URL]  # verilen sayfaları ornekler/ klasörüne indirir (robots'a uyarak)
"""
import argparse
import gzip
import io
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from fiyat_bot import oturum, robots_izin

SITELER = ["https://www.hepsiburada.com", "https://www.n11.com", "https://www.amazon.com.tr"]
KELIMELER = ["bebek-bezi", "bebek-bez", "bebek-sutu", "devam-sutu", "bebek-mamasi", "bebek-arabasi", "puset",
             "oto-koltugu", "ana-kucagi", "gogus-pompasi", "islak-mendil", "biberon", "emzik", "bebek-sampuan",
             "pisik", "gogus-pedi", "sut-saklama", "kavanoz-mama", "ek-besin", "ek-gida"]
RAPOR = Path(__file__).resolve().parent / "kesif_raporu.txt"
ORNEK = Path(__file__).resolve().parent / "ornekler"
satirlar = []


def yaz(*a):
    s = " ".join(str(x) for x in a)
    print(s)
    satirlar.append(s)


def getir(url, limit=8_000_000):
    time.sleep(3)
    r = oturum.get(url, timeout=30, stream=True)
    veri = r.raw.read(limit, decode_content=True)
    if url.endswith(".gz") or veri[:2] == b"\x1f\x8b":
        try:
            veri = gzip.GzipFile(fileobj=io.BytesIO(veri)).read()
        except OSError:
            pass
    return r.status_code, veri.decode("utf-8", "replace")


def site_tara(kok):
    yaz(f"\n===== {kok} =====")
    try:
        kod, robots = getir(kok + "/robots.txt", 500_000)
    except Exception as h:
        yaz("robots.txt okunamadı:", h)
        return
    yaz("robots.txt HTTP", kod)
    if robots_izin(kok + "/"):
        try:
            ak, ah = getir(kok + "/", 3_000_000)
            yaz("Ana sayfa HTTP", ak, f"{len(ah)} karakter", "(bot engeli olabilir)" if ak in (403, 429) or len(ah) < 5000 else "")
        except Exception as h:
            yaz("Ana sayfa açılamadı:", h)
    grup, ilgili, sitemaps = False, [], []
    for satir in robots.splitlines():
        s = satir.strip()
        if s.lower().startswith("user-agent:"):
            grup = s.split(":", 1)[1].strip() == "*"
        elif s.lower().startswith("sitemap:"):
            sitemaps.append(s.split(":", 1)[1].strip())
        elif grup and s and not s.startswith("#"):
            ilgili.append(s)
    yaz(f"User-agent * kural sayısı: {len(ilgili)}")
    for s in ilgili[:120]:
        yaz("  ", s)
    yaz("Site haritaları:", *sitemaps[:20])

    bulunan, bakilan = set(), 0
    kuyruk = list(sitemaps)
    while kuyruk and bakilan < 8:
        sm = kuyruk.pop(0)
        if not robots_izin(sm):
            continue
        try:
            kod, xml = getir(sm)
        except Exception as h:
            yaz("  okunamadı", sm, h)
            continue
        bakilan += 1
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml)
        alt = [l for l in locs if re.search(r"\.xml(\.gz)?$", l)]
        yaz(f"  {sm} HTTP {kod}: {len(locs)} adres, {len(alt)} alt harita")
        if alt:
            oncelik = [l for l in alt if re.search(r"categor|kategori|listing|browse|cat", l, re.I)]
            kuyruk = oncelik[:15] + kuyruk
            continue
        for l in locs:
            yol = urlparse(l).path.lower()
            if any(k in yol for k in KELIMELER) and not re.search(r"-p-|/urun/|/dp/|-pm-", yol):
                bulunan.add(l)
    yaz(f"Anne-bebek kategori adayları ({len(bulunan)}):")
    for l in sorted(bulunan)[:300]:
        yaz("  ", l, "" if robots_izin(l) else "(robots izin vermiyor)")


def indir(urller):
    ORNEK.mkdir(exist_ok=True)
    for u in urller:
        if not robots_izin(u):
            yaz("robots izin vermiyor:", u)
            continue
        try:
            kod, html = getir(u)
        except Exception as h:
            yaz("indirilemedi:", u, h)
            continue
        ad = re.sub(r"[^a-z0-9]+", "-", u.lower())[8:90] + ".html"
        (ORNEK / ad).write_text(html, encoding="utf-8")
        yaz(f"{u} HTTP {kod}, {len(html)} karakter -> ornekler/{ad}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--indir", nargs="*")
    ap.add_argument("--siteler", nargs="*")
    a = ap.parse_args()
    if a.siteler:
        SITELER = a.siteler
    if a.indir:
        indir(a.indir)
    else:
        for s in SITELER:
            try:
                site_tara(s)
            except Exception as h:
                yaz("hata:", s, h)
    RAPOR.write_text("\n".join(satirlar), encoding="utf-8")
