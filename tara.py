#!/usr/bin/env python3
"""
TrendBaby kategori tarayıcı

kategoriler.json'daki her kategorinin Trendyol liste sayfalarını sırayla gezer,
her ilanın adını ve fiyatını okur, katalog.py ile ürünlere ayırır ve aynı ürünün
ilanlarını birleştirerek fiyatlar.json dosyasına en ucuzdan pahalıya yazar.

Kurallar: robots.txt'e uyar (Trendyol arama sayfalarını yasaklıyor, kategori
sayfalarına izin veriyor), sayfaları 8-15 saniye arayla açar.

Kullanım:
  python tara.py              # tüm kategorileri tarar
  python tara.py --dene 1     # sadece ilk kategorinin ilk sayfasını dener
"""
import argparse
import json
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup

import katalog
import magazalar
import xml_besleme
from fiyat_bot import BEKLEME, oturum, robots_izin, simdi, fiyat_cevir

KLASOR = Path(__file__).resolve().parent
KATEGORILER = KLASOR / "kategoriler.json"
FIYATLAR = KLASOR / "fiyatlar.json"
GECMIS = KLASOR / "gecmis.json"
RAPOR = KLASOR / "sistem_raporu.json"
HATA_SAYFASI = KLASOR / "okunamayan_sayfa.html"
SATICILAR = KLASOR / "saticilar.json"
SATICI_ADLARI = KLASOR / "satici_adlari.json"   # Trendyol satıcı numarası (merchantId) -> mağaza adı
_SATICI_AD = None


def satici_haritasi():
    """Liste sayfaları yalnızca satıcı numarasını verir. Adı, ürün sayfalarından toplanan satıcı
    listesinden (saticilar.json) ve önceki taramalarda biriken kalıcı dosyadan bulunur."""
    global _SATICI_AD
    if _SATICI_AD is not None:
        return _SATICI_AD
    mp = {}
    try:
        eski = json.loads(SATICI_ADLARI.read_text(encoding="utf-8"))
        if isinstance(eski, dict):
            mp.update({str(k): str(v)[:60] for k, v in eski.items() if str(k).isdigit() and str(v).strip()})
    except (OSError, ValueError):
        pass
    try:
        ilanlar = json.loads(SATICILAR.read_text(encoding="utf-8")).get("ilanlar") or {}
    except (OSError, ValueError, AttributeError):
        ilanlar = {}
    for e in ilanlar.values():
        for x in (e or {}).get("saticilar") or []:
            m = re.search(r"merchantId=(\d+)", str((x or {}).get("url") or ""))
            ad = (x or {}).get("ad")
            if m and isinstance(ad, str) and ad.strip():
                mp[m[1]] = re.sub(r"\s+", " ", ad).strip()[:60]
    _SATICI_AD = mp
    return mp
GECMIS_GUN = 45

FIYAT_RE = re.compile(r"(\d{1,3}(?:\.\d{3})*(?:,\d{1,2})?|\d+(?:,\d{1,2})?)\s*TL(?!\s*/)")
KES = ["Kargo Bedava", "Hızlı Teslimat", "Bugün Kargoda", "Başarılı Satıcı", "Yetkili Satıcı",
       "Değerlendirme", "Sepette", "Kupon", "Trendyol Plus", "Son 10 Gün", "Kategori:"]


def _baslik(a, metin):
    for aday in (a.get("title"), (a.find("img") or {}).get("alt") if a.find("img") else None):
        if aday and len(aday) > 8:
            return aday.strip()
    for k in KES:
        metin = metin.split(k)[0]
    metin = re.split(r"\s\d\.\d\s*\(\d", metin)[0]          # "4.6 (1403)" puan kısmını at
    return re.sub(r"\s+", " ", metin).strip()


SONRA_DEGIL = re.compile(r"\s*(?:kupon|'\s*ye|’\s*ye|ye\b|indirim|i̇ndirim|üzeri|uzeri)", re.I)
ONCE_DEGIL = re.compile(r"(?:plus ile|ile)\s*$", re.I)


MIN_FIYAT = 10


def fiyatlari_bul(metin):
    """Karttaki gerçek satış fiyatlarını bulur. Kupon tutarlarını ("50 TL Kupon"), indirim eşiklerini
    ("100 TL'ye %1 İndirim"), Trendyol Plus üyelik fiyatını ve /kg, /adet birim fiyatlarını atlar."""
    sonuc = []
    for m in FIYAT_RE.finditer(metin):
        if SONRA_DEGIL.match(metin, m.end()):
            continue
        if ONCE_DEGIL.search(metin[max(0, m.start() - 12):m.start()]):
            continue
        d = fiyat_cevir(m[1])
        if d and d >= MIN_FIYAT:
            sonuc.append(d)
    return sonuc


def _fiyat(dugum):
    """Kartın içindeki fiyatlardan en düşüğünü alır (indirimli / sepette fiyat)."""
    for _ in range(5):
        degerler = fiyatlari_bul(dugum.get_text(" ", strip=True))
        if degerler:
            return min(degerler)
        if not dugum.parent:
            break
        dugum = dugum.parent
    return None


def _json_ilanlar(soup, temel):
    """Sayfa ürünleri HTML yerine gömülü JSON ile gönderiyorsa oradan okur."""
    ilanlar = []

    def gez(x):
        if isinstance(x, dict):
            ad = x.get("name") or x.get("title")
            fy = x.get("price")
            if isinstance(fy, dict):
                fy = fy.get("sellingPrice") or fy.get("discountedPrice") or fy.get("originalPrice")
                if isinstance(fy, dict):
                    fy = fy.get("value")
            url = x.get("url")
            if isinstance(ad, str) and isinstance(url, str) and "-p-" in url and fy:
                f = fiyat_cevir(fy)
                if f:
                    marka = x.get("brand", {}).get("name") if isinstance(x.get("brand"), dict) else x.get("brand")
                    res = x.get("images") or x.get("image") or None
                    if isinstance(res, list):
                        res = res[0] if res else None
                    if isinstance(res, dict):
                        res = res.get("url")
                    if isinstance(res, str) and res.startswith("/"):
                        res = "https://cdn.dsmcdn.com" + res
                    ilanlar.append({"baslik": f"{marka or ''} {ad}".strip(), "fiyat": f, "url": urljoin(temel, url),
                                    "resim": res if isinstance(res, str) and res.startswith("https://") else None})
            for v in x.values():
                gez(v)
        elif isinstance(x, list):
            for v in x:
                gez(v)

    for s in soup.find_all("script"):
        metin = s.string or ""
        if "-p-" not in metin:
            continue
        for aday in re.findall(r"=\s*(\{.*\})\s*;?\s*$", metin, re.S) or [metin]:
            try:
                gez(json.loads(aday))
            except (json.JSONDecodeError, TypeError):
                continue
    return ilanlar


def _resim(a):
    """Ürün kartındaki küçük resmin adresini bulur."""
    dugum = a
    for _ in range(4):
        for img in dugum.find_all("img"):
            for k in ("src", "data-src", "data-original", "srcset"):
                v = (img.get(k) or "").strip().split(" ")[0]
                if v.startswith("//"):
                    v = "https:" + v
                if v.startswith("https://") and not v.endswith(".svg") and "placeholder" not in v:
                    return v
        if not dugum.parent:
            break
        dugum = dugum.parent
    return None


def _kart_bilgileri(html):
    """Sayfaya gömülü ürün listesinden ilan başına ek bilgi: kargo bedava, hızlı teslimat, puan.
    Anahtar: ürün numarası (adresteki -p-123 kısmı)."""
    bilgi, coz = {}, json.JSONDecoder()
    for m in re.finditer(r'"products"\s*:\s*\[', html):
        try:
            liste, _ = coz.raw_decode(html, m.end() - 1)
        except ValueError:
            continue
        for x in liste if isinstance(liste, list) else []:
            if not isinstance(x, dict):
                continue
            no = re.search(r"-p-(\d+)", str(x.get("url") or ""))
            if not no:
                continue
            ek = {}
            if x.get("freeCargo") is True:
                ek["kargo_bedava"] = True
            if x.get("nextDayDelivery") is True or x.get("rushDelivery") is True:
                ek["hizli"] = True
            puan = x.get("ratingScore") or x.get("rating") or {}
            if isinstance(puan, dict):
                ort = puan.get("averageRating") or puan.get("average")
                say = puan.get("totalCount") or puan.get("totalRatingCount") or puan.get("ratingCount") or puan.get("count") or 0
                if isinstance(ort, (int, float)) and 0 < ort <= 5 and int(say) > 0:
                    ek["puan"] = round(float(ort), 1)
                    ek["yorum"] = int(say)
            sat_ad = x.get("merchantName") or (x.get("merchant") or {}).get("name") or (x.get("seller") or {}).get("name")
            if isinstance(sat_ad, str):
                sat_ad = re.sub(r"\s+", " ", sat_ad).strip()[:60]
                if sat_ad:
                    ek["satici"] = sat_ad
            mid = x.get("merchantId")
            if not ek.get("satici") and isinstance(mid, (int, str)) and str(mid).isdigit():
                ad = satici_haritasi().get(str(mid))
                if ad:
                    ek["satici"] = ad
            ad_json = x.get("name") or x.get("title")
            if isinstance(ad_json, str) and len(ad_json.strip()) > 4:
                mk = x.get("brand")
                mk_ad = (mk.get("name") if isinstance(mk, dict) else mk) or ""
                ad_temiz = re.sub(r"\s+", " ", ad_json).strip()
                mk_temiz = re.sub(r"\s+", " ", str(mk_ad)).strip()
                if mk_temiz and not ad_temiz.lower().startswith(mk_temiz.lower()):
                    ad_temiz = f"{mk_temiz} {ad_temiz}"
                ek["_tam_baslik"] = ad_temiz
            bilgi[no[1]] = ek
    return bilgi


def sayfa_ilanlari(html, temel):
    soup = BeautifulSoup(html, "html.parser")
    ilanlar, gorulen = [], set()
    for a in soup.find_all("a", href=re.compile(r"-p-\d+")):
        url = urljoin(temel, a["href"].split("?")[0])
        if url in gorulen:
            continue
        metin = a.get_text(" ", strip=True)
        baslik, fiyat = _baslik(a, metin), _fiyat(a)
        if baslik and fiyat:
            gorulen.add(url)
            il = {"baslik": baslik, "fiyat": round(fiyat, 2), "url": url, "resim": _resim(a)}
            mp = re.search(r"(?<!\d)([1-5][.,]\d)\s*\(\s*([\d.,]+)\s*\)", metin)
            if mp:
                try:
                    pv = round(float(mp.group(1).replace(",", ".")), 1)
                    yv = int(re.sub(r"[^\d]", "", mp.group(2)))
                    if 0 < pv <= 5 and yv > 0:
                        il["puan"] = pv
                        il["yorum"] = yv
                except ValueError:
                    pass
            ilanlar.append(il)
    if not ilanlar:
        ilanlar = _json_ilanlar(soup, temel)
    ek = _kart_bilgileri(html)
    for il in ilanlar:
        no = re.search(r"-p-(\d+)", il["url"])
        if no and no[1] in ek:
            bil = dict(ek[no[1]])
            tam = bil.pop("_tam_baslik", None)
            if tam and (il["baslik"].endswith("...") or il["baslik"].endswith("…") or len(tam) > len(il["baslik"])):
                il["baslik"] = tam
            il.update(bil)
    return ilanlar


def baslik_uygun(baslik, kat):
    """Başlık kategorinin anahtar kelimelerinden (gerekli) birini içeriyor ve dışlanan kelime içermiyor mu?
    Trendyol ve tedarikçiler bazen ürünü yanlış kategoriye koyuyor; kategoriye girmek için başlık belirleyicidir."""
    b = " " + katalog.katla(baslik or "") + " "
    if any(katalog.katla(k) in b for k in kat.get("dislanan", [])):
        return False
    gerekli = kat.get("gerekli")
    return not gerekli or any(katalog.katla(k) in b for k in gerekli)


def uygun(il, kat):
    """Kategoriye ait olmayan aksesuarları ve çok ucuz ilanları ayıklar."""
    if il["fiyat"] < max(MIN_FIYAT, kat.get("min_fiyat", 0)):
        return False
    return baslik_uygun(il["baslik"], kat)


# Trendyol kategori listelerine, o kategoriyle ilgisi olmayan ürünler karışıyor: reklamlı ilanlar (ör. bir markanın
# biberon, mont, bebek arabası ilanları ana kucağı, diş fırçası, deterjan listelerinin hepsinde çıkıyor) ve
# yanlış kategoriye konmuş ürünler. Başlığı kategorinin anahtar kelimelerine (gerekli) uymayan ilan ve
# REKLAM_ESIK veya daha fazla kategoride görünen ilan, başlığına göre ait olduğu tek kategoriye taşınır;
# hiçbir kategoriye uymuyorsa (giyim, ayakkabı, ev aleti gibi) listeden çıkarılır.
REKLAM_ESIK = 3
YONLENDIRME = [  # (kategori, başlıkta aranan ifadeler) - sıra önemlidir, özelden genele
    ("oto-koltugu-yukseltici", ["oto koltugu yukseltici", "booster"]),
    ("mama-sandalyesi-yukseltici", ["yukseltici"]),
    ("mama-sandalyesi", ["mama sandalye"]),
    ("mama-isitici", ["mama isitici", "biberon isitici", "sut isitici", "mama hazirlayici"]),
    ("sterilizator", ["sterilizator"]),
    ("buharli-pisirici", ["buharli pisirici", "mama robotu"]),
    ("gogus-pompasi", ["gogus pompa", "sut sagma"]),
    ("gogus-kremi", ["gogus ucu krem", "meme ucu krem", "gogus ucu catlak", "nipple"]),
    ("gogus-pedi", ["gogus pedi", "emzirme pedi"]),
    ("emzirme-onlugu", ["emzirme onlu", "emzirme ortu"]),
    ("emzirme-minderi", ["emzirme yastig", "emzirme minder"]),
    ("sut-arttirici", ["sut arttir", "anne icecegi"]),
    ("mama-onlugu", ["mama onlu", "onlug"]),
    ("oto-koltugu", ["oto koltug", "oto koltuk"]),
    ("nevresim", ["nevresim"]),
    ("koruyucu-tekstil", ["kenar koruma", "yatak bariyer"]),
    ("bebek-yatagi", ["babynest", "bebek yatag"]),
    ("ana-kucagi", ["ana kucag", "anakucag"]),
    ("besik", ["besik", "besig", "co sleep", "cosleep", "hamak", "hamag"]),
    ("salincak", ["salincak", "salincag", "hoppala", "jumperoo"]),
    ("yurutec", ["yurutec"]),
    ("park-yatak", ["oyun parki", "park yatak"]),
    ("portbebe-kanguru", ["kanguru", "portbebe", "sling"]),
    ("puset", ["bebek arabasi", "seyahat seti", "travel sistem", "puset"]),
    ("cibinlik", ["cibinlik"]),
    ("telsiz-kamera", ["bebek telsiz", "bebek kamera", "bebek monitor"]),
    ("ates-olcer", ["ates olcer", "termometre"]),
    ("burun-aspiratoru", ["aspirator"]),
    ("buhar-makinesi", ["buhar makine", "soguk buhar", "hava nemlendirici"]),
    ("termal-canta", ["termal canta", "termos canta"]),
    ("biberon-temizleyici", ["biberon ve emzik temizleyici", "biberon temizleyici", "emzik temizleyici",
                             "biberon kurutu", "biberon firca"]),
    ("beslenme-aksesuari", ["meyve emzig", "mama kasig", "saklama kab"]),
    ("biberon", ["biberon"]),
    ("alistirma-bardagi", ["bardak", "bardag", "suluk"]),
    ("emzik-askisi", ["emzik aski", "emzik zincir"]),
    ("emzik", ["emzik"]),
    ("dis-macunu", ["dis macun"]),
    ("dis-fircasi", ["dis firca"]),
    ("camasir-yumusatici", ["yumusatici"]),
    ("leke-cikarici", ["leke cikar"]),
    ("bebek-deterjani", ["deterjan", "granul sabun", "toz sabun"]),
    ("islak-mendil", ["islak mendil", "islak havlu"]),
    ("temizleme-pamugu", ["temizleme pamu", "kulak cubu", "kulak temizleme"]),
    ("gunes-kremi", ["gunes krem", "spf", "gkf"]),
    ("sampuan-banyo", ["sampuan", "banyo kopug", "dus jel", "banyo jel", "sac sprey"]),
    ("bebek-sabunu", ["sabun"]),
    ("bebek-krem-yag", ["pisik", "krem", "losyon", "bebek yag"]),
    ("pudra-kolonya", ["parfum", "kolonya", "pudra"]),
    ("damla-serum-sprey", ["burun sprey", "deniz suyu", "okyanus suyu"]),
    ("bebek-taragi", ["tarak", "tarag"]),
    ("bakim-ortusu", ["alt acma", "alt degistirme"]),
    ("bebek-cantasi", ["bakim canta", "anne bebek canta"]),
    ("yemek-seti", ["yemek kiti", "yemek seti", "mama tabag", "mama seti"]),
    ("bebek-sutu", ["bebek sutu"]),
    ("devam-sutu", ["devam sutu"]),
    ("bebek-biskuvisi", ["biskuvi"]),
    ("bebek-corbasi", ["corba", "tarhana"]),
    ("kasik-mama", ["kasik mama", "irmik", "muhallebi", "sutlac"]),
    ("kavanoz-mama", ["kavanoz", "pure"]),
    ("ek-gida", ["ek gida"]),
    ("koruyucu-kilit", ["kilit", "priz kapag", "kose koruyucu", "kose koruma"]),
    ("oyun-mati", ["oyun mati", "oyun hali", "aktivite hali", "jimnastik merkez"]),
    ("oyuncak-sepeti", ["oyuncak sepet"]),
    ("oyuncak-dolabi", ["oyuncak dolab"]),
    ("bebek-odasi-mobilya", ["sifonyer", "gardirop", "bebek odasi takim"]),
    ("bakim-seti", ["bakim seti"]),
]


def ait_kategori(baslik, kat_ayar, haric=None):
    """Başlığa göre ilanın ait olduğu kategori: ifadesi eşleşen ve anahtar kelimelerine de uyan ilk kategori."""
    b = " " + katalog.katla(baslik or "") + " "
    for kid, ifadeler in YONLENDIRME:
        if kid != haric and kid in kat_ayar and any(i in b for i in ifadeler) and baslik_uygun(baslik, kat_ayar[kid]):
            return kid
    return None


def kategorilere_dagit(kat_ilan, kat_red, kat_ayar):
    """Reklam ilanlarını ve başlığı kategorisine uymayan ilanları ait oldukları kategoriye taşır.
    kat_ilan: kategoriye kabul edilen ilanlar, kat_red: fiyatı uygun ama başlığı kategoriye uymayan ilanlar."""
    def anahtar(il):
        return (il.get("url") or "").split("?")[0]
    gorulen = {}
    for kaynak in (kat_ilan, kat_red):
        for kid, ilanlar in kaynak.items():
            for il in ilanlar:
                if anahtar(il):
                    gorulen.setdefault(anahtar(il), set()).add(kid)
    reklam = {u for u, k in gorulen.items() if len(k) >= REKLAM_ESIK}
    tasinacak = []  # (geldiği kategori, ilan)
    for kid in list(kat_ilan):
        kalan = []
        for il in kat_ilan[kid]:
            if anahtar(il) in reklam:
                tasinacak.append((kid, il))
            else:
                kalan.append(il)
        kat_ilan[kid] = kalan
    for kid, ilanlar in kat_red.items():
        tasinacak += [(kid, il) for il in ilanlar]
    mevcut = {kid: {anahtar(il) for il in ilanlar} for kid, ilanlar in kat_ilan.items()}
    tasinan, atilan, islenen = 0, 0, set()
    for geldigi, il in tasinacak:
        u = anahtar(il)
        if u in islenen:
            continue
        islenen.add(u)
        hedef = ait_kategori(il.get("baslik"), kat_ayar, haric=None if u in reklam else geldigi)
        if hedef and hedef in kat_ilan and u not in mevcut[hedef] and uygun(il, kat_ayar[hedef]):
            kat_ilan[hedef].append(il)
            mevcut[hedef].add(u)
            tasinan += 1
        else:
            atilan += 1
    return tasinan, atilan


def kategori_tara(kat, sinir=None):
    """Kategori listesini tarar; (kabul edilen ilanlar, fiyatı uygun ama başlığı kategoriye uymayan ilanlar) döner."""
    ilanlar, red, ilk = [], [], True
    diger_kaynak = []  # Sadece Trendyol taranır
    havuz = ThreadPoolExecutor(max_workers=1) if diger_kaynak else None
    diger_fut = havuz.submit(magazalar.kaynaklari_tara, diger_kaynak) if havuz else None
    try:
        for sayfa in range(1, (sinir or kat.get("en_fazla_sayfa", 10)) + 1):
            url = kat["trendyol"] + (f"?pi={sayfa}" if sayfa > 1 else "")
            if not robots_izin(url):
                print(f"  robots.txt izin vermiyor: {url}")
                break
            if not ilk:
                time.sleep(random.uniform(*BEKLEME))
            ilk = False
            try:
                r = oturum.get(url, timeout=25)
            except Exception as hata:
                print(f"  ✗ {url}: {hata}")
                break
            if r.status_code != 200:
                print(f"  ✗ {url}: HTTP {r.status_code} (site botu engellemiş olabilir)")
                break
            yeni = sayfa_ilanlari(r.text, url)
            print(f"  sayfa {sayfa}: {len(yeni)} ilan")
            if not yeni:
                if sayfa == 1:
                    HATA_SAYFASI.write_text(r.text, encoding="utf-8")
                    print(f"  İlk sayfada ilan bulunamadı. Sayfa {HATA_SAYFASI.name} dosyasına kaydedildi, bu dosyayı incelemeye gönder.")
                break
            for il in yeni:
                il["magaza"] = "Trendyol"
            for il in yeni:
                if uygun(il, kat):
                    ilanlar.append(il)
                elif il["fiyat"] >= MIN_FIYAT:
                    red.append(il)
        if diger_fut:
            try:
                diger = diger_fut.result()
                uyan = [il for il in diger if uygun(il, kat)]
                if uyan:
                    print(f"  diğer mağazalar: {len(uyan)} ilan")
                ilanlar += uyan
            except Exception as hata:
                print(f"  ✗ diğer mağazalar: {hata}")
    finally:
        if havuz:
            havuz.shutdown(wait=False)
    return ilanlar, red


def gecmis_guncelle(urunler):
    """Her ürünün günlük en ucuz fiyatını son GECMIS_GUN gün için gecmis.json'a kaydeder."""
    bugun = simdi()[:10]
    try:
        g = json.loads(GECMIS.read_text(encoding="utf-8")) if GECMIS.exists() else {}
    except (OSError, ValueError):
        g = {}
    gunler = list(g.get("gunler") or [])
    fiyat = dict(g.get("fiyat") or {})
    if gunler and gunler[-1] == bugun:
        idx = len(gunler) - 1
    else:
        gunler.append(bugun)
        idx = len(gunler) - 1
    if len(gunler) > GECMIS_GUN:
        kay = len(gunler) - GECMIS_GUN
        gunler = gunler[kay:]
        idx -= kay
        yeni_f = {}
        for pid, l in fiyat.items():
            k = [[max(0, d - kay), p] for d, p in l if d >= kay]
            if not k and l:
                k = [[0, l[-1][1]]]
            if k:
                yeni_f[pid] = k
        fiyat = yeni_f
    aktif = set()
    for u in urunler:
        p = round(float(u.get("en_ucuz") or 0))
        if p < MIN_FIYAT:
            continue
        pid = "p-" + re.sub(r"[^a-z0-9-]+", "-", str(u.get("id") or "").lower())
        aktif.add(pid)
        l = fiyat.get(pid) or []
        if l and l[-1][0] == idx:
            l[-1][1] = p
        elif not l or l[-1][1] != p:
            l.append([idx, p])
        fiyat[pid] = l
    fiyat = {pid: l for pid, l in fiyat.items() if pid in aktif}
    GECMIS.write_text(json.dumps({"gunler": gunler, "fiyat": fiyat}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Fiyat geçmişi güncellendi: {len(fiyat)} ürün, {len(gunler)} gün.")


def main():
    ap = argparse.ArgumentParser(description="TrendBaby kategori tarayıcı")
    ap.add_argument("--dene", type=int, metavar="N", help="sadece N. kategorinin ilk sayfasını dene")
    a = ap.parse_args()
    kategoriler = json.loads(KATEGORILER.read_text(encoding="utf-8"))
    if a.dene:
        kat = kategoriler[a.dene - 1]
        print(f"{kat['ad']} deneniyor...")
        ilanlar, _ = kategori_tara(kat, sinir=1)
        urunler, ayrilamayan = katalog.birlestir(ilanlar, kat["grup"], kat["kategori"])
        for u in urunler[:15]:
            print(f"  {u['ad']}: {u['en_ucuz']:,.2f} ₺ ({len(u['teklifler'])} ilan)")
        print(f"{len(ilanlar)} ilan -> {len(urunler)} ürün, ayrılamayan {len(ayrilamayan)}")
        return

    baslangic = time.time()
    eski_kat, eski_puan = {}, {}
    if FIYATLAR.exists():
        try:
            for u in json.loads(FIYATLAR.read_text(encoding="utf-8")).get("urunler") or []:
                eski_kat.setdefault(u.get("kategori"), []).append(u)
                for t in u.get("teklifler") or []:
                    u0 = (t.get("url") or "").split("?")[0]
                    if u0 and isinstance(t.get("puan"), (int, float)) and t["puan"] > 0:
                        eski_puan[u0] = (round(float(t["puan"]), 1), int(t.get("yorum") or 0))
        except (OSError, ValueError):
            eski_kat, eski_puan = {}, {}

    xml_kat, xml_rapor = {}, []
    try:
        xml_kat, xml_rapor = xml_besleme.tum_xml_tara(kategoriler)
    except Exception as hata:
        print(f"XML besleme hatası: {hata}")

    tum, ozet, korunan = [], [], []
    kat_ilan, kat_red = {}, {}
    for kat in kategoriler:
        print(f"\n{kat['ad']}")
        kat_ilan[kat["kategori"]], kat_red[kat["kategori"]] = kategori_tara(kat)
    tasinan, atilan = kategorilere_dagit(kat_ilan, kat_red, {k["kategori"]: k for k in kategoriler})
    print(f"\nYanlış kategorideki ilanlar: {tasinan} ilan ait olduğu kategoriye taşındı, {atilan} ilgisiz ilan çıkarıldı.")
    for kat in kategoriler:
        kid = kat["kategori"]
        ilanlar = kat_ilan[kid]
        for il in ilanlar:
            if not il.get("puan"):
                ep = eski_puan.get((il.get("url") or "").split("?")[0])
                if ep:
                    il["puan"], il["yorum"] = ep
        if kid in xml_kat:
            ilanlar += xml_kat[kid]
            print(f"  anlaşmalı XML: +{len(xml_kat[kid])} ilan")
        urunler, ayrilamayan = katalog.birlestir(ilanlar, kat["grup"], kid)
        eski = [u for u in eski_kat.get(kid) or [] if baslik_uygun(u.get("ad"), kat)]
        if len(eski) >= 10 and (len(urunler) < 5 or len(urunler) < len(eski) * 0.25):
            print(f"  ⚠ {kid}: yeni tarama çok düşük ({len(urunler)} < {len(eski)}), önceki veri korundu.")
            urunler = eski
            korunan.append({"kategori": kid, "eski": len(eski), "yeni": len(ilanlar)})
        tum += urunler
        ozet.append({"kategori": kid, "ilan": len(ilanlar), "urun": len(urunler),
                     "ayrilamayan": ayrilamayan[:50]})
        print(f"  {len(ilanlar)} ilan -> {len(urunler)} ürün ({len(ayrilamayan)} ilan ayrılamadı)")

    if not tum and FIYATLAR.exists():
        print("\nHiç ürün okunamadı, önceki fiyatlar.json korunuyor.")
        return
    meta = [{"kategori": k["kategori"], "ad": k.get("site_ad", k["ad"]), "grup": k.get("site_grup", "b")} for k in kategoriler]
    FIYATLAR.write_text(json.dumps({"guncelleme": simdi(), "kategoriler": meta, "ozet": ozet, "urunler": tum},
                                   ensure_ascii=False, indent=2), encoding="utf-8")
    gecmis_guncelle(tum)
    harita = satici_haritasi()
    if harita:
        SATICI_ADLARI.write_text(json.dumps(dict(sorted(harita.items())), ensure_ascii=False, indent=0), encoding="utf-8")
    adli = sum(1 for u in tum for t in (u.get("teklifler") or [])[:1] if t.get("satici"))
    print(f"Satıcı adı bilinen ürün: {adli}/{len(tum)} ({len(harita)} satıcı adı biliniyor)")
    magaza_say = {}
    capraz = 0
    for u in tum:
        ms = {t.get("magaza") for t in u.get("teklifler") or [] if t.get("magaza")}
        if len(ms) > 1:
            capraz += 1
        for m in ms:
            magaza_say[m] = magaza_say.get(m, 0) + 1
    rapor = {
        "guncelleme": simdi(),
        "sure_sn": round(time.time() - baslangic),
        "toplam_urun": len(tum),
        "capraz_eslesen": capraz,
        "magazalar": magaza_say,
        "xml_kaynaklar": xml_rapor,
        "korunan_kategoriler": korunan,
        "hatalar": dict(magazalar.HATA_SAYAC),
    }
    RAPOR.write_text(json.dumps(rapor, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nToplam {len(tum)} ürün {FIYATLAR.name} dosyasına yazıldı ({capraz} çapraz eşleşme, {rapor['sure_sn']} sn).")


if __name__ == "__main__":
    main()
