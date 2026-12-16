#!/usr/bin/env python3
"""
TrendBaby Hızlı XML Stok & Fiyat Takipçisi

30 dakikada bir (veya elle tetiklendiğinde) çalışır:
- Firestore ayarlar/xml_kaynaklar'daki aktif anlaşmalı firma XML'lerini okur.
- Yalnızca stokta olan giyim dışı ANNE & BEBEK ürünlerini çeker.
- Ürünleri TrendBaby'nin 70 kategorisine otomatik yerleştirir.
- mevcut fiyatlar.json içindeki Trendyol tekliflerine dokunmadan yalnızca XML tekliflerini
  günceller (yeni ürün ekler, fiyat/kargo/stok günceller, stoğu biteni veya süresi dolanı kaldırır).
- Değişiklik yoksa hiçbir dosyaya dokunmaz.
"""
import datetime as dt
import json
from pathlib import Path

import katalog
import xml_besleme

KLASOR = Path(__file__).resolve().parent
FIYATLAR_YOL = KLASOR / "fiyatlar.json"
KAT_YOL = KLASOR / "kategoriler.json"
RAPOR_YOL = KLASOR / "sistem_raporu.json"
SPON_YOL = KLASOR / "sponsorlu_veri.json"


def _xml_imza(urunler):
    """Yalnızca XML tekliflerinin (kategori, url, fiyat, kargo, stok, sponsorlu) deterministik özetini çıkarır."""
    ozet = []
    for u in urunler:
        kid = u.get("kategori") or ""
        for t in u.get("teklifler") or []:
            if t.get("xml"):
                ozet.append((
                    kid,
                    t.get("magaza") or "",
                    t.get("url") or "",
                    round(float(t.get("fiyat") or 0), 2),
                    bool(t.get("kargo_bedava")),
                    t.get("stok"),
                    bool(t.get("sponsorlu")),
                ))
    ozet.sort()
    return ozet


def _spon_guncelle(kategoriler):
    """Tekil Sponsorlu Ürün linklerinden güncel başlık, fiyat, görsel, mağaza, kategori ve stok çeker."""
    yeni = xml_besleme.sponsorlu_urunleri_tara(kategoriler)
    eski = {}
    if SPON_YOL.exists():
        try:
            eski = json.loads(SPON_YOL.read_text(encoding="utf-8"))
        except Exception:
            eski = {}
    def _ozet(d):
        return sorted(
            (k, v.get("ad"), v.get("fiyat"), v.get("resim"), v.get("magaza"), v.get("kategori"), v.get("kb"), v.get("stok_var"))
            for k, v in (d or {}).items() if isinstance(v, dict)
        )
    if _ozet(yeni) == _ozet(eski):
        return False
    SPON_YOL.write_text(json.dumps(yeni, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"✓ sponsorlu_veri.json güncellendi ({len(yeni)} sponsorlu ürün).")
    return True


def calistir():
    if not FIYATLAR_YOL.exists() or not KAT_YOL.exists():
        print("fiyatlar.json veya kategoriler.json bulunamadı, çıkılıyor.")
        return False

    veri = json.loads(FIYATLAR_YOL.read_text(encoding="utf-8"))
    kategoriler = json.loads(KAT_YOL.read_text(encoding="utf-8"))
    spon_degisti = _spon_guncelle(kategoriler)
    kat_harita = {k["kategori"]: k for k in kategoriler if k.get("kategori")}
    eski_urunler = veri.get("urunler") or []

    eski_imza = _xml_imza(eski_urunler)
    kaynaklar = xml_besleme.kaynaklari_getir()
    if not kaynaklar and not eski_imza:
        print("Aktif XML kaynağı yok ve sitede eski XML ürünü yok.")
        return spon_degisti

    xml_ilanlar, xml_rapor = xml_besleme.tum_xml_tara(kategoriler)

    # Etkilenen kategoriler: eskiden XML teklifi olanlar + yeni XML ilanı gelenler
    etkilenen = set(xml_ilanlar.keys())
    for u in eski_urunler:
        if any(t.get("xml") for t in (u.get("teklifler") or [])):
            etkilenen.add(u.get("kategori"))

    yeni_urunler = []
    kat_korunan_ilan = {kid: [] for kid in etkilenen}

    for u in eski_urunler:
        kid = u.get("kategori")
        if kid not in etkilenen:
            yeni_urunler.append(u)
            continue
        # Etkilenen kategorideki Trendyol (XML dışı) teklifleri olduğu gibi koru
        for t in u.get("teklifler") or []:
            if not t.get("xml"):
                il = dict(t)
                if not il.get("baslik"):
                    il["baslik"] = u.get("ad") or ""
                if not il.get("resim") and u.get("resim"):
                    il["resim"] = u["resim"]
                kat_korunan_ilan[kid].append(il)

    for kid in sorted(etkilenen):
        kat = kat_harita.get(kid)
        if not kat:
            continue
        birlesik_ilan = kat_korunan_ilan.get(kid, []) + xml_ilanlar.get(kid, [])
        if not birlesik_ilan:
            continue
        grup = kat.get("grup") or "genel"
        urun_list, _ = katalog.birlestir(birlesik_ilan, grup, kid)
        yeni_urunler.extend(urun_list)

    yeni_imza = _xml_imza(yeni_urunler)
    if yeni_imza == eski_imza:
        print(f"XML fiyat/stok verisinde değişiklik yok ({len(yeni_imza)} XML teklifi güncel).")
        # Yine de son kontrol zamanını sistem_raporu.json'a işle (sadece rapor değiştiyse)
        _rapor_guncelle(xml_rapor, degisti=False)
        return False

    simdi = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    veri["guncelleme"] = simdi
    veri["urunler"] = yeni_urunler
    FIYATLAR_YOL.write_text(json.dumps(veri, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    _rapor_guncelle(xml_rapor, degisti=True)
    print(f"✓ XML güncellendi: {len(eski_imza)} -> {len(yeni_imza)} XML teklifi ({len(etkilenen)} kategori).")
    return True


def _rapor_guncelle(xml_rapor, degisti):
    if not RAPOR_YOL.exists():
        return
    try:
        rapor = json.loads(RAPOR_YOL.read_text(encoding="utf-8"))
    except Exception:
        rapor = {}
    rapor["xml_kaynaklar"] = xml_rapor
    rapor["xml_guncelleme"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    if degisti:
        rapor["xml_degisim"] = rapor["xml_guncelleme"]
    RAPOR_YOL.write_text(json.dumps(rapor, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    calistir()
