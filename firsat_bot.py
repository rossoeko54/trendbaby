#!/usr/bin/env python3
"""Her tarama sonunda en çok ucuzlayan 5 bebek ürününü Telegram kanalına gönderir.

Gereken GitHub Secrets:
  TELEGRAM_BOT_TOKEN  BotFather'dan alınan bot anahtarı
  TELEGRAM_CHAT_ID    Kanal kullanıcı adı (@trendbabyfirsat) veya sayısal chat ID
Biri yoksa hiçbir şey yapmadan çıkar.
"""
import html
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

SITE = "https://trendbaby.com.tr"


def tl(v):
    return f"{round(float(v)):,}".replace(",", ".") + " ₺"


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
        ilk_url = ((u.get("teklifler") or [{}])[0].get("url") or "").split("?")[0]
        if (sat.get(ilk_url) or {}).get("tukendi"):
            continue
        pid = "p-" + re.sub(r"[^a-z0-9-]+", "-", str(u.get("id") or "").lower())
        l = g.get(pid)
        if not isinstance(l, list) or len(l) < 2:
            continue
        eski = l[-2][1] if l[-1][1] == round(yeni) else l[-1][1]
        if eski <= yeni + 14:
            continue
        oran = round((eski - yeni) / eski * 100)
        if 10 <= oran <= 65:  # %65 üstü şüpheli sapmaları atla
            aday.append({
                "id": u["id"],
                "ad": u["ad"],
                "kat": kat_ad.get(u.get("kategori"), ""),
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


def chat_id_duzelt(raw):
    c = str(raw or "").strip()
    c = re.sub(r"^https?://(?:t\.me|telegram\.me)/", "", c, flags=re.I).strip("/")
    if c and not c.startswith("@") and not re.fullmatch(r"-?\d+", c):
        c = "@" + c
    return c


def main():
    token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = chat_id_duzelt(os.environ.get("TELEGRAM_CHAT_ID"))
    if not token or not chat_id:
        print("Telegram fırsat botu kapalı (TELEGRAM_BOT_TOKEN veya TELEGRAM_CHAT_ID tanımlı değil).")
        return
    liste = en_iyi_firsatlar(5)
    if not liste:
        print("Paylaşılacak %10+ fiyat düşüşü bulunamadı.")
        return
    satirlar = ["<b>TrendBaby · Günün Gerçek Fiyat Düşüşleri</b>\n"]
    for i, x in enumerate(liste, 1):
        link = f"{SITE}/urun/{x['id']}/"
        satirlar.append(
            f"{i}. <b>{html.escape(x['ad'])}</b>\n"
            f"   <s>{tl(x['eski'])}</s> → <b>{tl(x['yeni'])}</b> (-%{x['oran']})\n"
            f"   <a href=\"{html.escape(link)}\">Fiyatları karşılaştır →</a>"
        )
    satirlar.append(f"\nTüm ürünler: {SITE}")
    veri = json.dumps({
        "chat_id": chat_id,
        "text": "\n".join(satirlar),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode("utf-8")
    istek = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=veri,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(istek, timeout=20) as r:
            print(f"Telegram'a {len(liste)} fırsat gönderildi ({chat_id}, HTTP {r.status}).")
    except urllib.error.HTTPError as e:
        detay = e.read().decode("utf-8", errors="replace")
        print(f"Telegram API hatası (HTTP {e.code}, chat_id={chat_id}): {detay}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
