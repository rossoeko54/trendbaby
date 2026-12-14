"""Favori ürünlerin fiyatı düşünce kullanıcılara e-posta gönderir.

Gece taramasından sonra çalışır. Gerekenler (depo gizli değişkenleri):
  FIREBASE_SA         Firebase hizmet hesabı anahtarı (JSON metni)
  GMAIL_APP_PASSWORD  trendbabycomtr@gmail.com için uygulama şifresi
Biri yoksa hiçbir şey yapmadan çıkar.
"""
import html
import json
import os
import re
import smtplib
import ssl
import sys
import time
from email.message import EmailMessage
from pathlib import Path

GONDEREN = "trendbabycomtr@gmail.com"
SITE = "https://trendbaby.com.tr/"
ESIK_ORAN = 0.02   # en az %2 ...
ESIK_TL = 1.0      # ... ve en az 1 TL düşüş


def pid_yap(u):
    return "p-" + re.sub(r"[^a-z0-9-]+", "-", str(u or "").lower())


def guncel_fiyatlar():
    d = json.loads(Path("fiyatlar.json").read_text(encoding="utf-8"))
    try:
        sat = json.loads(Path("saticilar.json").read_text(encoding="utf-8")).get("ilanlar", {})
    except (OSError, ValueError):
        sat = {}
    fiyat = {}
    for u in d.get("urunler", []):
        l = []
        for t in u.get("teklifler") or []:
            u0 = (t.get("url") or "").split("?")[0]
            if (sat.get(u0) or {}).get("tukendi"):
                continue
            if isinstance(t.get("fiyat"), (int, float)) and t["fiyat"] >= 10:
                l.append(float(t["fiyat"]))
            for s in (sat.get(u0) or {}).get("saticilar", []):
                if isinstance(s.get("fiyat"), (int, float)) and s["fiyat"] >= 10:
                    l.append(float(s["fiyat"]))
        if l:
            fiyat[pid_yap(u.get("id"))] = min(l)
    return fiyat


def tl(v):
    return f"{v:,.0f}".replace(",", ".") + " ₺"


def eposta(alici, ad, dusenler):
    m = EmailMessage()
    m["From"] = f"TrendBaby <{GONDEREN}>"
    m["To"] = alici
    m["Subject"] = (f"Favorindeki {dusenler[0][1]} ucuzladı" if len(dusenler) == 1
                    else f"Favorilerinde {len(dusenler)} ürünün fiyatı düştü")
    selam = f"Merhaba {ad.split()[0]}," if ad else "Merhaba,"
    urun_url = lambda p: f"{SITE}urun/{p[2:]}/" if p.startswith("p-") else f"{SITE}#{p}"
    satir = [f"- {u}: {tl(e)} → {tl(y)}  {urun_url(p)}" for p, u, e, y in dusenler]
    alt = ("Bu e-postayı TrendBaby hesabında fiyat bildirimini açtığın için aldın. "
           f"Kapatmak için: {SITE}favoriler/\nBaştürk E-Ticaret · trendbaby.com.tr")
    m.set_content(f"{selam}\n\nFavorilerindeki şu ürünlerin en ucuz fiyatı düştü:\n\n"
                  + "\n".join(satir) + "\n\nFiyatlar mağazalarda anlık değişebilir, satın almadan önce kontrol et.\n\n" + alt)
    kal = "".join(
        f'<tr><td style="padding:10px 0;border-bottom:1px solid #eee"><a href="{html.escape(urun_url(p))}" '
        f'style="color:#1d3a8a;font-weight:700;text-decoration:none">{html.escape(u)}</a><br>'
        f'<span style="color:#888;text-decoration:line-through">{tl(e)}</span> '
        f'<b style="color:#0b8a3e;font-size:18px">{tl(y)}</b></td></tr>' for p, u, e, y in dusenler)
    m.add_alternative(
        f'<div style="font-family:Arial,sans-serif;max-width:560px;margin:auto;color:#1b1b1b">'
        f'<div style="background:#1d3a8a;color:#fff;padding:14px 18px;border-radius:12px;font-size:22px;font-weight:800">'
        f'trend<span style="color:#ffc928">baby</span></div>'
        f'<p>{html.escape(selam)}</p><p>Favorilerindeki şu ürünlerin en ucuz fiyatı düştü:</p>'
        f'<table style="width:100%;border-collapse:collapse">{kal}</table>'
        f'<p style="color:#666;font-size:13px">Fiyatlar mağazalarda anlık değişebilir, satın almadan önce kontrol et.</p>'
        f'<p style="color:#888;font-size:12px">Bu e-postayı TrendBaby hesabında fiyat bildirimini açtığın için aldın. '
        f'<a href="{SITE}favoriler/">Bildirimi kapat</a><br>Baştürk E-Ticaret · trendbaby.com.tr</p></div>',
        subtype="html")
    return m


def main():
    sa, sifre = os.environ.get("FIREBASE_SA"), os.environ.get("GMAIL_APP_PASSWORD")
    if not sa or not sifre:
        print("Fiyat bildirimi atlandı (FIREBASE_SA veya GMAIL_APP_PASSWORD tanımlı değil).")
        return
    import firebase_admin
    from firebase_admin import credentials, firestore

    firebase_admin.initialize_app(credentials.Certificate(json.loads(sa)))
    db = firestore.client()
    fiyat = guncel_fiyatlar()
    gonderilecek = []
    for doc in db.collection("kullanicilar").where("izin", "==", True).stream():
        v = doc.to_dict() or {}
        alici = v.get("eposta")
        if not alici:
            continue
        dusenler, guncelle = [], {}
        for pid, f in (v.get("favoriler") or {}).items():
            yeni, eski = fiyat.get(pid), f.get("fiyat")
            hedef = f.get("hedef")
            if not yeni or not isinstance(eski, (int, float)):
                continue
            hedef_tuttu = isinstance(hedef, (int, float)) and hedef >= 10 and yeni <= hedef and yeni < eski
            if hedef_tuttu or yeni <= eski - max(ESIK_TL, eski * ESIK_ORAN):
                dusenler.append((pid, str(f.get("ad") or "Ürün"), float(eski), yeni))
                guncelle[f"favoriler.`{pid}`.fiyat"] = yeni
                guncelle[f"favoriler.`{pid}`.bildirim"] = int(time.time() * 1000)
        if dusenler:
            gonderilecek.append((doc.reference, guncelle, eposta(alici, str(v.get("ad") or ""), dusenler)))
    print(f"{len(gonderilecek)} kullanıcıya fiyat bildirimi gönderilecek.")
    if not gonderilecek:
        return
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context()) as s:
        s.login(GONDEREN, sifre)
        for ref, guncelle, m in gonderilecek[:450]:
            try:
                s.send_message(m)
                ref.update(guncelle)
            except Exception as e:  # tek bir adres yüzünden hepsi durmasın
                print("Gönderilemedi:", type(e).__name__, file=sys.stderr)
            time.sleep(1)


if __name__ == "__main__":
    main()
