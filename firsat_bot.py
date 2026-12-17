#!/usr/bin/env python3
"""Her tarama sonunda en çok ucuzlayan bebek ürünlerini fotoğraflı kartlarla Telegram kanalına gönderir.

Gereken GitHub Secrets:
  TELEGRAM_BOT_TOKEN  BotFather'dan alınan bot anahtarı
  TELEGRAM_CHAT_ID    Kanal kullanıcı adı (@trendbabycomtr) veya sayısal chat ID
Biri yoksa hiçbir şey yapmadan çıkar.
"""
import html
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

SITE = "https://trendbaby.com.tr"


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
    with urllib.request.urlopen(istek, timeout=20) as r:
        return r.status


def en_iyi_firsatlar(adet=5):
    if not Path("fiyatlar.json").exists() or not Path("gecmis.json").exists():
        return []
    f = json.loads(Path("fiyatlar.json").read_text(encoding="utf-8"))
    g = json.loads(Path("gecmis.json").read_text(encoding="utf-8")).get("fiyat") or {}
    sat = {}
    if Path("saticilar.json").exists():
        try:
            sat = json.loads(Path("saticilar.json").read_text(encoding="utf-8")).get("ilanlar") or {}
        except (OSError, ValueError):
            sat = {}
    kat_ad = {k["kategori"]: k.get("ad") or k["kategori"] for k in f.get("kategoriler") or [] if k.get("kategori")}
    aday = []
    for u in f.get("urunler") or []:
        yeni = float(u.get("en_ucuz") or 0)
        if yeni < 10:
            continue
        teklif = (u.get("teklifler") or [{}])[0]
        ilk_url = (teklif.get("url") or "").split("?")[0]
        if (sat.get(ilk_url) or {}).get("tukendi"):
            continue
        pid = "p-" + re.sub(r"[^a-z0-9-]+", "-", str(u.get("id") or "").lower())
        l = g.get(pid)
        if not isinstance(l, list) or len(l) < 2:
            continue
        # Eski fiyat = geçmişteki EN DÜŞÜK fiyat: 925 → 8600 → 925 gibi gidip gelmeler indirim sayılmaz
        onceki = l[:-1] if l[-1][1] == round(yeni) else l
        eski = min(p for _, p in onceki)
        if eski <= yeni + 14:
            continue
        oran = round((eski - yeni) / eski * 100)
        if 10 <= oran <= 65:  # %65 üstü şüpheli sapmaları atla
            resim = u.get("resim") or teklif.get("resim") or ""
            aday.append({
                "id": u["id"],
                "ad": u["ad"],
                "kat": kat_ad.get(u.get("kategori"), ""),
                "magaza": teklif.get("magaza") or "",
                "resim": resim if str(resim).startswith("https://") else "",
                "eski": eski,
                "yeni": yeni,
                "oran": oran,
            })
    aday.sort(key=lambda x: x["oran"], reverse=True)
    sec, gor_kat = [], set()
    for x in aday:
        if x["kat"] in gor_kat:
            continue
        gor_kat.add(x["kat"])
        sec.append(x)
        if len(sec) >= adet:
            break
    return sec


def main():
    token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = chat_id_duzelt(os.environ.get("TELEGRAM_CHAT_ID"))
    if not token or not chat_id:
        print("Telegram fırsat botu kapalı (TELEGRAM_BOT_TOKEN veya TELEGRAM_CHAT_ID tanımlı değil).")
        return
    liste = en_iyi_firsatlar(3)
    if not liste:
        print("Paylaşılacak %10+ fiyat düşüşü bulunamadı.")
        return
    gonderilen = 0
    for x in liste:
        link = f"{SITE}/urun/{x['id']}/"
        alt = f"{x['kat']} · {x['magaza']}" if x["magaza"] else x["kat"]
        metin = (
            f"🔥 <b>{html.escape(x['ad'])}</b>\n"
            f"🏷 {html.escape(alt)}\n\n"
            f"<s>{tl(x['eski'])}</s> → <b>{tl(x['yeni'])}</b>  (<b>-%{x['oran']}</b>)"
        )
        klavye = {
            "inline_keyboard": [
                [{"text": "Fiyatları Karşılaştır →", "url": link}],
                [{"text": "Tüm Günün Fırsatları", "url": f"{SITE}/firsatlar/"}],
            ]
        }
        try:
            if x["resim"]:
                try:
                    tg_istek(token, "sendPhoto", {
                        "chat_id": chat_id,
                        "photo": x["resim"],
                        "caption": metin,
                        "parse_mode": "HTML",
                        "reply_markup": klavye,
                    })
                    gonderilen += 1
                    time.sleep(1.2)
                    continue
                except urllib.error.HTTPError:
                    pass  # fotoğraf URL'si erişilemezse düz mesaja düş
            tg_istek(token, "sendMessage", {
                "chat_id": chat_id,
                "text": metin,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "reply_markup": klavye,
            })
            gonderilen += 1
            time.sleep(1.0)
        except urllib.error.HTTPError as e:
            detay = e.read().decode("utf-8", errors="replace")
            print(f"Telegram API hatası (HTTP {e.code}, chat_id={chat_id}): {detay}")
            raise SystemExit(1)
    print(f"Telegram'a {gonderilen} fotoğraflı fırsat kartı gönderildi ({chat_id}).")


if __name__ == "__main__":
    main()
