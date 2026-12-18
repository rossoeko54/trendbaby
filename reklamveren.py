#!/usr/bin/env python3
"""
TrendBaby reklamveren botu

xml-takip iş akışında, XML taramasından hemen önce (30 dakikada bir) çalışır:
- Firestore reklamverenler/{uid} belgelerini okur (yalnızca yönetici anahtarıyla erişilir).
- GoatCounter'daki "rv/<alan adı>" olaylarından her reklamverenin günlük TEKİL tıklamasını alır.
  (Sitede "Mağazaya git" ile Trendyol dışı bir mağazaya gidildiğinde index.html bu olayı sayar: bot ve
  otomatik tıklamalar gönderilmez, aynı tarayıcıdan aynı mağazaya 24 saatte bir kez gönderilir; GoatCounter da
  bilinen botları ve aynı ziyaretçinin oturum içindeki tekrarlarını ayrıca süzer.)
- Ani artış koruması: bir günün tıklaması olağan günün 3 katını geçerse fazlası ücretlendirilmez ("supheli").
- Tekil tıklama x tıklama ücreti kadar tutarı harcamaya yazar; bakiye hiçbir zaman eksiye düşmez.
- Bakiyesi olan onaylı reklamverenlerin XML linklerini herkese açık ayarlar/rv_kaynaklar belgesine yazar;
  xml_besleme.py bu listeyi de tarar. Bakiyesi biten reklamverenin ürünleri bir sonraki taramada kalkar.

Gerekenler (depo gizli değişkenleri): FIREBASE_SA, GOATCOUNTER_TOKEN.
"""
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

GC = "trendbaby"
TZ = dt.timezone(dt.timedelta(hours=3))
KLASOR = Path(__file__).resolve().parent
RAPOR_YOL = KLASOR / "sistem_raporu.json"
VARSAYILAN_UCRET = 1.0
DONDUR_GUN = 2      # bundan eski günlerin tutarı bir kez hesaplanır, sonra değişmez
GECMIS_GUN = 35     # sayaçtan geriye doğru okunan gün sayısı
SAKLA_GUN = 400     # belgede saklanan günlük kayıt sayısı
SUPHE_KAT = 3       # bir gün, olağan günün (14 gün ortancası) bu katından fazla tıklanırsa fazlası şüpheli sayılır
SUPHE_MIN = 50      # geçmişi az olan mağazalarda bile günde bu kadar tekil tıklama her zaman ücretlendirilir


def alan_adi(url):
    try:
        h = urllib.parse.urlparse(str(url or "").strip()).hostname or ""
    except ValueError:
        return ""
    h = h.lower().strip(".")
    return h[4:] if h.startswith("www.") else h


def alan_eslesir(host, alan):
    return bool(alan) and (host == alan or host.endswith("." + alan))


def gc_api(yol, anahtar, **q):
    url = f"https://{GC}.goatcounter.com/api/v0{yol}?" + urllib.parse.urlencode(q, doseq=True)
    for deneme in range(4):
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {anahtar}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429 and deneme < 3:
                time.sleep(3 * (deneme + 1))
                continue
            raise
    return {}


def gc_olaylar(anahtar, filtre, bas, son):
    """Yolu `filtre` içeren sayaç kayıtları: [(yol, başlık, {gün: tekil})]."""
    sonuc, gorulen, haric = [], set(), []
    for _ in range(30):
        q = {"start": bas, "end": son, "limit": 100, "filter": filtre, "daily": "true"}
        if haric:
            q["exclude_paths"] = ",".join(map(str, haric))
        r = gc_api("/stats/hits", anahtar, **q)
        yeni = [h for h in r.get("hits") or [] if h.get("path_id") not in gorulen]
        if not yeni:
            break
        for h in yeni:
            gorulen.add(h.get("path_id"))
            haric.append(h.get("path_id"))
            yol = str(h.get("path") or "")
            if filtre not in yol:
                continue
            gunler = {}
            for st in h.get("stats") or []:
                n = int(st.get("daily") or 0)
                if n:
                    gunler[str(st.get("day"))[:10]] = n
            sonuc.append((yol, str(h.get("title") or ""), gunler))
        if not r.get("more"):
            break
        time.sleep(0.4)
    return sonuc


def gunluk_tavan(g, temiz):
    """Ani artış koruması: bir günün ücretlendirilecek tekil tıklaması, önceki 14 günün ortancasının
    SUPHE_KAT katını (en az SUPHE_MIN) geçemez. Fazlası tıklama botu şüphesiyle ücretlendirilmez."""
    onceki = [temiz[d] for d in sorted(temiz) if d < g][-14:]
    if len(onceki) < 3:
        return SUPHE_MIN
    s = sorted(onceki)
    orta = s[len(s) // 2] if len(s) % 2 else (s[len(s) // 2 - 1] + s[len(s) // 2]) / 2
    return max(SUPHE_MIN, int(SUPHE_KAT * orta))


def faturalandir(gunluk, sayimlar, ucret, yuklenen, onay, bugun):
    """Günlük kayıtları günceller ve toplam harcamayı döndürür (bakiyeyi aşmaz)."""
    sinir = (bugun - dt.timedelta(days=DONDUR_GUN)).isoformat()
    gunluk = {g: dict(v) for g, v in (gunluk or {}).items() if isinstance(v, dict)}
    donmus = sum(float(v.get("tutar") or 0) for g, v in gunluk.items() if g < sinir)
    kalan = max(0.0, float(yuklenen) - donmus)
    temiz = {g: int(v.get("tekil") or 0) - int(v.get("supheli") or 0) for g, v in gunluk.items()}
    for g in sorted(set(sayimlar) | {g for g in gunluk if g >= sinir}):
        if g < sinir and g in gunluk:
            continue
        if onay and g < onay:
            continue
        n = int(sayimlar.get(g) or 0)
        eski = gunluk.get(g) or {}
        u = float(eski.get("ucret") or ucret)
        supheli = max(0, n - gunluk_tavan(g, temiz))
        temiz[g] = n - supheli
        tutar = round(min((n - supheli) * u, kalan), 2)
        kalan = round(kalan - tutar, 2)
        if n or g in gunluk:
            gunluk[g] = {"tekil": n, "ucret": u, "tutar": tutar}
            if supheli:
                gunluk[g]["supheli"] = supheli
    for g in sorted(gunluk)[:-SAKLA_GUN]:
        gunluk.pop(g, None)
    harcanan = round(sum(float(v.get("tutar") or 0) for v in gunluk.values()), 2)
    return gunluk, min(harcanan, round(float(yuklenen), 2))


def xml_raporu(rv):
    """Önceki XML taramasının bu reklamverene ait satırları."""
    try:
        rapor = json.loads(RAPOR_YOL.read_text(encoding="utf-8")).get("xml_kaynaklar") or []
    except Exception:
        return []
    linkler = set(rv.get("xmller") or [])
    return [{k: r.get(k) for k in ("url", "durum", "okunan", "urun")}
            for r in rapor if isinstance(r, dict) and r.get("url") in linkler][:5]


def main():
    sa = os.environ.get("FIREBASE_SA", "")
    anahtar = os.environ.get("GOATCOUNTER_TOKEN", "")
    if not sa:
        print("FIREBASE_SA tanımlı değil; reklamveren hesapları işlenmedi.")
        return 0
    import firebase_admin
    from firebase_admin import credentials, firestore

    if not firebase_admin._apps:
        firebase_admin.initialize_app(credentials.Certificate(json.loads(sa)))
    db = firestore.client()

    ayar = (db.collection("ayarlar").document("reklam").get().to_dict() or {})
    vars_ucret = float(ayar.get("tik_ucret") or VARSAYILAN_UCRET)
    bugun = dt.datetime.now(TZ).date()
    bas, son = (bugun - dt.timedelta(days=GECMIS_GUN)).isoformat(), (bugun + dt.timedelta(days=1)).isoformat()

    rvler = [(d.id, d.to_dict() or {}) for d in db.collection("reklamverenler").stream()]
    print(f"{len(rvler)} reklamveren hesabı bulundu.")

    tiklar = []
    if anahtar and any(r.get("durum") in ("onayli", "durduruldu") for _, r in rvler):
        try:
            tiklar = gc_olaylar(anahtar, "rv/", bas, son)
        except Exception as e:
            print(f"Sayaç okunamadı ({type(e).__name__}); bu turda harcama güncellenmedi.")
            tiklar = None

    simdi = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    yayinda = []
    for uid, rv in rvler:
        durum = rv.get("durum") or "bekliyor"
        alan = alan_adi(rv.get("site"))
        guncelle = {"xml_rapor": xml_raporu(rv), "istat_guncelleme": simdi}
        yuklenen = float(rv.get("yuklenen") or 0)
        harcanan = float(rv.get("harcanan") or 0)
        if durum in ("onayli", "durduruldu") and tiklar is not None and alan:
            sayim = {}
            for yol, _, gunler in tiklar:
                if alan_eslesir(yol[3:].strip("/").lower(), alan):
                    for g, n in gunler.items():
                        sayim[g] = sayim.get(g, 0) + n
            ucret = float(rv.get("tik_ucret") or vars_ucret)
            gunluk, harcanan = faturalandir(rv.get("gunluk"), sayim, ucret, yuklenen, rv.get("onay_tarihi") or "", bugun)
            guncelle.update({"gunluk": gunluk, "harcanan": harcanan})
            if anahtar:
                try:
                    urunler = []
                    for yol, baslik, gunler in gc_olaylar(anahtar, alan, (bugun - dt.timedelta(days=29)).isoformat(), son):
                        p = yol.split("/")
                        if len(p) >= 3 and p[0] == "tikla" and alan_eslesir(p[-1].lower(), alan):
                            urunler.append({"pid": p[1], "ad": baslik.split(" → ")[0][:120], "tekil": sum(gunler.values())})
                    urunler.sort(key=lambda x: -x["tekil"])
                    guncelle["urunler_top"] = urunler[:15]
                except Exception as e:
                    print(f"  {rv.get('magaza')}: ürün tıklamaları alınamadı ({type(e).__name__})")
        bakiye = round(yuklenen - harcanan, 2)
        aktif = durum == "onayli" and bakiye > 0 and bool(rv.get("xmller"))
        guncelle["yayinda"] = aktif
        if aktif:
            for url in (rv.get("xmller") or [])[:5]:
                if str(url).startswith(("https://", "http://")):
                    yayinda.append({"magaza": str(rv.get("magaza") or alan)[:80], "url": str(url)[:500],
                                    "kategori": "otomatik", "sponsorlu": True, "aktif": True, "rv": uid})
        db.collection("reklamverenler").document(uid).set(guncelle, merge=True)
        print(f"  {rv.get('magaza')}: durum={durum} bakiye={bakiye:.2f} TL yayında={'evet' if aktif else 'hayır'}")

    db.collection("ayarlar").document("rv_kaynaklar").set({"kaynaklar": yayinda, "guncelleme": simdi})
    print(f"Yayındaki reklamveren XML linki: {len(yayinda)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
