#!/usr/bin/env python3
"""Telegram kanalına iki tür paylaşım yapar:

1. Günün Ürünleri: günde bir kez (Türkiye saatiyle 09:00'dan sonraki ilk taramada, yani öğlen) farklı
   kategorilerden 6 ürün, tek bir fotoğraf albümü olarak. Son 14 günde paylaşılan ürün seçilmez,
   bu yüzden her gün başka ürünler çıkar.
2. Fiyat düşüşü uyarısı: diğer taramalarda (yalnızca 08:00–23:00 arası) en fazla 3 kart. Yalnızca son 30 günde paylaşılmamış ya da
   paylaşıldığından beri %5'ten fazla daha ucuzlamış ürünler gönderilir.

Paylaşılan ürünler telegram_gecmis.json dosyasında tutulur (iş akışı bu dosyayı depoya kaydeder);
böylece aynı ürünler her taramada yeniden gönderilmez.

Gereken GitHub Secrets:
  TELEGRAM_BOT_TOKEN  BotFather'dan alınan bot anahtarı
  TELEGRAM_CHAT_ID    Kanal kullanıcı adı (@trendbabycomtr) veya sayısal chat ID
Biri yoksa hiçbir şey yapmadan çıkar.

  python firsat_bot.py --dene   # hiçbir şey göndermeden bugünkü seçimleri yazdırır
"""
import argparse
import html
import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

SITE = "https://trendbaby.com.tr"
GECMIS_DOSYA = Path("telegram_gecmis.json")
TR = timezone(timedelta(hours=3))
GUNLUK_SAAT = 9          # Günün Ürünleri bu saatten sonraki ilk taramada paylaşılır
UYARI_SAAT = (8, 23)     # fiyat düşüşü uyarıları gece gönderilmez
GUNLUK_ADET = 6
GUNLUK_TEKRAR_GUN = 14   # bir ürün Günün Ürünleri'nde en erken bu kadar gün sonra yeniden çıkar
UYARI_ADET = 3
UYARI_TEKRAR_GUN = 30    # aynı ürün en erken bu kadar gün sonra yeniden uyarılır
YENI_DUSUS = 0.95        # ...meğer fiyat paylaşıldığından beri %5'ten fazla daha düştüyse
SAKLA_GUN = 30
AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]


def tl(v):
    return f"{round(float(v)):,}".replace(",", ".") + " ₺"


def chat_id_duzelt(raw):
    c = str(raw or "").strip()
    c = re.sub(r"^https?://(?:t\.me|telegram\.me)/", "", c, flags=re.I).strip("/")
    if c and not c.startswith("@") and not re.fullmatch(r"-?\d+", c):
        c = "@" + c
    return c


def tg_istek(token, metod, veri):
    govde = json.dumps(veri).encode("utf-8")
    istek = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{metod}",
        data=govde,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(istek, timeout=30) as r:
        return r.status


# ---------------------------------------------------------------- veri

def pid(u):
    return "p-" + re.sub(r"[^a-z0-9-]+", "-", str(u.get("id") or "").lower())


def veri_yukle():
    if not Path("fiyatlar.json").exists():
        return None
    f = json.loads(Path("fiyatlar.json").read_text(encoding="utf-8"))
    g = {}
    if Path("gecmis.json").exists():
        g = json.loads(Path("gecmis.json").read_text(encoding="utf-8")).get("fiyat") or {}
    sat = {}
    if Path("saticilar.json").exists():
        try:
            sat = json.loads(Path("saticilar.json").read_text(encoding="utf-8")).get("ilanlar") or {}
        except (OSError, ValueError):
            sat = {}
    kat_ad = {k["kategori"]: k.get("ad") or k["kategori"] for k in f.get("kategoriler") or [] if k.get("kategori")}
    return f, g, sat, kat_ad


def _kart(u, kat_ad, sat, **ek):
    """Paylaşılabilir ürün bilgisi; resmi yoksa ya da tükendiyse None."""
    yeni = float(u.get("en_ucuz") or 0)
    if yeni < 10:
        return None
    teklif = (u.get("teklifler") or [{}])[0]
    if (sat.get((teklif.get("url") or "").split("?")[0]) or {}).get("tukendi"):
        return None
    resim = u.get("resim") or teklif.get("resim") or ""
    return {"id": u["id"], "ad": u["ad"], "kategori": u.get("kategori") or "", "kat": kat_ad.get(u.get("kategori"), ""),
            "magaza": teklif.get("magaza") or "", "resim": resim if str(resim).startswith("https://") else "",
            "yeni": yeni, **ek}


def firsat_adaylari(f, g, sat, kat_ad):
    """%10–65 arası gerçek fiyat düşüşleri, büyükten küçüğe."""
    aday = []
    for u in f.get("urunler") or []:
        l = g.get(pid(u))
        yeni = float(u.get("en_ucuz") or 0)
        if not isinstance(l, list) or len(l) < 2 or yeni < 10:
            continue
        # Eski fiyat = geçmişteki EN DÜŞÜK fiyat: 925 → 8600 → 925 gibi gidip gelmeler indirim sayılmaz
        onceki = l[:-1] if l[-1][1] == round(yeni) else l
        eski = min(p for _, p in onceki)
        if eski <= yeni + 14:
            continue
        oran = round((eski - yeni) / eski * 100)
        if 10 <= oran <= 65:  # %65 üstü şüpheli sapmaları atla
            k = _kart(u, kat_ad, sat, eski=eski, oran=oran)
            if k:
                aday.append(k)
    aday.sort(key=lambda x: x["oran"], reverse=True)
    return aday


def populer_adaylar(f, sat, kat_ad):
    """Çok yorum almış, yüksek puanlı ürünler (sitedeki Günün Ürünleri ile aynı ölçüt)."""
    aday = []
    for u in f.get("urunler") or []:
        yo = max((t.get("yorum") or 0) for t in u.get("teklifler") or [{}])
        pu = max((t.get("puan") or 0) for t in u.get("teklifler") or [{}])
        if yo >= 150 and pu >= 4.4:
            k = _kart(u, kat_ad, sat, yo=yo, pu=pu)
            if k and k["resim"]:
                aday.append(k)
    aday.sort(key=lambda x: -x["yo"])
    return aday


def en_iyi_firsatlar(adet=5):
    """Geriye dönük uyumluluk: kategori başına bir tane olmak üzere en büyük fiyat düşüşleri."""
    v = veri_yukle()
    if not v:
        return []
    sec, gor = [], set()
    for x in firsat_adaylari(*v):
        if x["kat"] not in gor:
            gor.add(x["kat"])
            sec.append(x)
        if len(sec) >= adet:
            break
    return sec


# ---------------------------------------------------------------- hafıza

def gecmis_oku():
    try:
        d = json.loads(GECMIS_DOSYA.read_text(encoding="utf-8"))
        return {"gunluk": d.get("gunluk") or "", "urunler": d.get("urunler") or {}}
    except (OSError, ValueError):
        return {"gunluk": "", "urunler": {}}


def gecmis_yaz(gec, simdi):
    sinir = (simdi - timedelta(days=SAKLA_GUN)).isoformat()
    gec["urunler"] = {k: v for k, v in gec["urunler"].items() if v.get("t", "") >= sinir}
    GECMIS_DOSYA.write_text(json.dumps(gec, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


def son_paylasim(gec, uid):
    v = gec["urunler"].get(uid)
    return (datetime.fromisoformat(v["t"]), float(v.get("fiyat") or 0)) if v else (None, 0.0)


def isaretle(gec, x, simdi):
    gec["urunler"][x["id"]] = {"t": simdi.isoformat(timespec="seconds"), "fiyat": x["yeni"]}


# ---------------------------------------------------------------- seçim

def gunun_urunleri(firsatlar, populer, gec, simdi):
    """En fazla 2 yeni fiyat düşüşü + her gün farklı kategorilerden çok beğenilen ürünler."""
    sinir = simdi - timedelta(days=GUNLUK_TEKRAR_GUN)

    def taze(x):
        t, _ = son_paylasim(gec, x["id"])
        return t is None or t < sinir

    sec, katlar, adlar = [], set(), set()

    def ekle(x):
        if x["id"] in adlar or x["ad"] in adlar or x["kategori"] in katlar or not taze(x):
            return False
        sec.append(x)
        katlar.add(x["kategori"])
        adlar.update((x["id"], x["ad"]))
        return True

    for x in firsatlar:
        if len(sec) >= 2:
            break
        if x["resim"]:
            ekle(x)
    kat_sira = sorted({x["kategori"] for x in populer})
    if kat_sira:
        gun_no = simdi.date().toordinal()
        bas = (gun_no * 5) % len(kat_sira)          # her gün başka kategorilerden başla
        kat_sira = kat_sira[bas:] + kat_sira[:bas]
        for k in kat_sira:
            if len(sec) >= GUNLUK_ADET:
                break
            for x in (p for p in populer if p["kategori"] == k):
                if ekle(x):
                    break
    return sec


def uyari_secimi(firsatlar, gec, simdi):
    sinir = simdi - timedelta(days=UYARI_TEKRAR_GUN)
    sec, katlar = [], set()
    for x in firsatlar:
        t, fiyat = son_paylasim(gec, x["id"])
        if t is not None and t >= sinir and not (fiyat and x["yeni"] <= fiyat * YENI_DUSUS):
            continue
        if x["kat"] in katlar:
            continue
        katlar.add(x["kat"])
        sec.append(x)
        if len(sec) >= UYARI_ADET:
            break
    return sec


# ---------------------------------------------------------------- gönderim

def gunluk_metin(liste, simdi):
    satirlar = [f"🗓 <b>Günün Ürünleri · {simdi.day} {AYLAR[simdi.month - 1]}</b>", ""]
    for i, x in enumerate(liste, 1):
        ad = x["ad"] if len(x["ad"]) <= 48 else x["ad"][:47].rstrip() + "…"
        fiyat = f"<b>{tl(x['yeni'])}</b>"
        if x.get("oran"):
            fiyat += f" <s>{tl(x['eski'])}</s> 🔻%{x['oran']}"
        satirlar.append(f"{i}. <a href=\"{SITE}/urun/{x['id']}/\">{html.escape(ad)}</a> — {fiyat}")
    satirlar += ["", f"👉 Tüm fiyatlar: <a href=\"{SITE}/\">trendbaby.com.tr</a>"]
    return "\n".join(satirlar)


def gunluk_gonder(token, chat_id, liste, simdi):
    metin = gunluk_metin(liste, simdi)
    foto = [x["resim"] for x in liste if x["resim"]][:10]
    if len(foto) >= 2:
        try:
            medya = [{"type": "photo", "media": u} for u in foto]
            medya[0].update({"caption": metin, "parse_mode": "HTML"})
            tg_istek(token, "sendMediaGroup", {"chat_id": chat_id, "media": medya})
            return
        except urllib.error.HTTPError as e:
            print(f"Albüm gönderilemedi (HTTP {e.code}), yazı olarak gönderiliyor.")
    tg_istek(token, "sendMessage", {"chat_id": chat_id, "text": metin, "parse_mode": "HTML",
                                    "disable_web_page_preview": False})


def kart_gonder(token, chat_id, x):
    link = f"{SITE}/urun/{x['id']}/"
    alt = f"{x['kat']} · {x['magaza']}" if x["magaza"] else x["kat"]
    metin = (
        f"🔥 <b>{html.escape(x['ad'])}</b>\n"
        f"🏷 {html.escape(alt)}\n\n"
        f"<s>{tl(x['eski'])}</s> → <b>{tl(x['yeni'])}</b>  (<b>-%{x['oran']}</b>)"
    )
    klavye = {"inline_keyboard": [[{"text": "Fiyatları Karşılaştır →", "url": link}],
                                  [{"text": "Tüm Günün Fırsatları", "url": f"{SITE}/firsatlar/"}]]}
    if x["resim"]:
        try:
            tg_istek(token, "sendPhoto", {"chat_id": chat_id, "photo": x["resim"], "caption": metin,
                                          "parse_mode": "HTML", "reply_markup": klavye})
            return
        except urllib.error.HTTPError:
            pass  # fotoğraf URL'si erişilemezse düz mesaja düş
    tg_istek(token, "sendMessage", {"chat_id": chat_id, "text": metin, "parse_mode": "HTML",
                                    "disable_web_page_preview": True, "reply_markup": klavye})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dene", action="store_true", help="göndermeden seçimleri yazdır")
    a = ap.parse_args()

    token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = chat_id_duzelt(os.environ.get("TELEGRAM_CHAT_ID"))
    if not a.dene and (not token or not chat_id):
        print("Telegram fırsat botu kapalı (TELEGRAM_BOT_TOKEN veya TELEGRAM_CHAT_ID tanımlı değil).")
        return
    v = veri_yukle()
    if not v:
        print("fiyatlar.json yok.")
        return
    f, g, sat, kat_ad = v
    simdi = datetime.now(TR)
    gec = gecmis_oku()
    firsatlar = firsat_adaylari(f, g, sat, kat_ad)
    bugun = simdi.date().isoformat()
    gunluk_vakti = gec["gunluk"] != bugun and simdi.hour >= GUNLUK_SAAT

    if a.dene:
        print("Günün Ürünleri" + ("" if gunluk_vakti else " (bugün zaten paylaşıldı ya da saat erken; yine de gösteriliyor)") + ":")
        for x in gunun_urunleri(firsatlar, populer_adaylar(f, sat, kat_ad), gec, simdi):
            print(f"  {x['kat']:<22} {tl(x['yeni']):>9}  {('-%' + str(x['oran'])) if x.get('oran') else '':<5} {x['ad'][:60]}")
        print("Fiyat düşüşü uyarıları:")
        for x in uyari_secimi(firsatlar, gec, simdi):
            print(f"  -%{x['oran']:<3} {tl(x['eski'])} → {tl(x['yeni'])}  {x['ad'][:60]}")
        return

    try:
        if gunluk_vakti:
            liste = gunun_urunleri(firsatlar, populer_adaylar(f, sat, kat_ad), gec, simdi)
            if liste:
                gunluk_gonder(token, chat_id, liste, simdi)
                for x in liste:
                    isaretle(gec, x, simdi)
                print(f"Günün Ürünleri gönderildi: {len(liste)} ürün ({chat_id}).")
            gec["gunluk"] = bugun
        elif not (UYARI_SAAT[0] <= simdi.hour < UYARI_SAAT[1]):
            print("Gece saati: fiyat düşüşü uyarısı gönderilmedi.")
        else:
            liste = uyari_secimi(firsatlar, gec, simdi)
            for x in liste:
                kart_gonder(token, chat_id, x)
                isaretle(gec, x, simdi)
                time.sleep(1.2)
            print(f"Telegram'a {len(liste)} yeni fiyat düşüşü gönderildi ({chat_id})." if liste
                  else "Yeni (daha önce paylaşılmamış) fiyat düşüşü yok; bir şey gönderilmedi.")
    except urllib.error.HTTPError as e:
        detay = e.read().decode("utf-8", errors="replace")
        print(f"Telegram API hatası (HTTP {e.code}, chat_id={chat_id}): {detay}")
        gecmis_yaz(gec, simdi)  # o ana kadar gönderilenler unutulmasın
        raise SystemExit(1)
    gecmis_yaz(gec, simdi)


if __name__ == "__main__":
    main()
