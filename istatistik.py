"""Yönetim paneli için ziyaret ve tıklama istatistiklerini toplar ve şifreler.

GoatCounter API'sinden son 30 günün ham verisini alır , ADMIN_SIFRE ile AES-GCM
(PBKDF2-SHA256 anahtar) olarak şifreler ve cikti/yonetim-veri.json'a yazar.
Şifre olmadan dosyadan hiçbir bilgi okunamaz.
Gerekenler (depo gizli değişkenleri): ADMIN_SIFRE, GOATCOUNTER_TOKEN (isteğe bağlı).
"""
import base64
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

GC = "trendbaby"
TUR = 310000
CIKTI = Path(sys.argv[1] if len(sys.argv) > 1 else "cikti")


def api(yol, anahtar, **q):
    url = f"https://{GC}.goatcounter.com/api/v0{yol}?" + urllib.parse.urlencode(q, doseq=True)
    for deneme in range(4):
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {anahtar}",
                                                   "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429 and deneme < 3:
                time.sleep(3 * (deneme + 1))
                continue
            try:
                govde = e.read().decode("utf-8", "replace")[:300]
            except Exception:
                govde = ""
            print(f"API hatası {e.code} ({yol}): {govde}")
            raise
    return {}


def ham_veri(anahtar):
    """Son 30 günün ham verisi (panel kendisi işler). Bugün dışındaki saatlik dizileri atar."""
    bugun = datetime.now(timezone(timedelta(hours=3))).date()
    bas, son = (bugun - timedelta(days=29)).isoformat(), (bugun + timedelta(days=1)).isoformat()
    hits, gorulen, haric = [], set(), []
    for _ in range(10):
        q = {"start": bas, "end": son, "limit": 100}
        if haric:
            q["exclude_paths"] = ",".join(map(str, haric))
        r = api("/stats/hits", anahtar, **q)
        yeni = [h for h in r.get("hits") or [] if h.get("path_id") not in gorulen]
        if not yeni:
            break
        for h in yeni:
            gorulen.add(h.get("path_id"))
            haric.append(h.get("path_id"))
            for st in h.get("stats") or []:
                if str(st.get("day"))[:10] != bugun.isoformat():
                    st.pop("hourly", None)
            hits.append(h)
        if not r.get("more"):
            break
        time.sleep(0.5)
    listeler = {}
    for sayfa in ("toprefs", "browsers", "systems", "sizes", "locations"):
        try:
            listeler[sayfa] = api(f"/stats/{sayfa}", anahtar, start=bas, end=son, limit=15).get("stats") or []
        except Exception as e:  # bir bölüm alınamazsa diğerleri yine gösterilsin
            print("Alınamadı:", sayfa, type(e).__name__)
            listeler[sayfa] = []
    return {"hits": hits, "listeler": listeler}


def sifrele(veri, sifre):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    tuz, iv = os.urandom(16), os.urandom(12)
    anahtar = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=tuz, iterations=TUR).derive(sifre.encode())
    ct = AESGCM(anahtar).encrypt(iv, json.dumps(veri, ensure_ascii=False).encode(), None)
    b = lambda x: base64.b64encode(x).decode()
    return {"v": 1, "tur": TUR, "tuz": b(tuz), "iv": b(iv), "veri": b(ct)}


def main():
    sifre = os.environ.get("ADMIN_SIFRE", "")
    if not sifre:
        print("ADMIN_SIFRE tanımlı değil; panel verisi üretilmedi.")
        return
    anahtar = os.environ.get("GOATCOUNTER_TOKEN", "")
    # "gct": sayaç okuma anahtarı da şifreli pakete girer; panel giriş yapılınca istatistikleri
    # GitHub zamanlayıcısını beklemeden doğrudan sayaçtan canlı çeker (zamanlayıcı saatlerce gecikebiliyor).
    veri = {"zaman": datetime.now(timezone.utc).isoformat(timespec="seconds"), "gc": GC,
            "bagli": bool(anahtar), "gct": anahtar, "ham": None, "hata": ""}
    if anahtar:
        try:
            veri["ham"] = ham_veri(anahtar)
        except Exception as e:
            kod = getattr(e, "code", "")
            veri["hata"] = (f"Ziyaret istatistikleri alınamadı ({type(e).__name__} {kod}). "
                            + ("Sayaç anahtarı geçersiz ya da 'Read statistics' izni yok." if kod in (401, 403) else "Birazdan tekrar denenecek."))
            print(veri["hata"])
    CIKTI.mkdir(parents=True, exist_ok=True)
    (CIKTI / "yonetim-veri.json").write_text(json.dumps(sifrele(veri, sifre)), encoding="utf-8")
    h = veri["ham"]
    print("Panel verisi yazıldı." + (f" {len(h['hits'])} sayfa/olay kaydı." if h else ""))


if __name__ == "__main__":
    main()
