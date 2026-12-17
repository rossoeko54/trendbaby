#!/usr/bin/env python3
"""
TrendBaby katalog: ürün adlarını marka, seri, numara, gramaj ve paket adedine ayırır,
aynı ürünü satan ilanları tek üründe birleştirir.

Örnek:
  "Aptamil 1 Bebek Sütü 800 Gr"               -> Aptamil 1 Numara 800 g
  "Aptamil Prosyneo 1 Bebek Sütü 800 Gr X3 Adet" -> Aptamil Prosyneo 1 Numara 800 g × 3
  "Bebelac 4 800gr 4 Adet"                     -> Bebelac 4 Numara 800 g × 4
"""
import json
import re
from pathlib import Path

MARKALAR = json.loads((Path(__file__).resolve().parent / "markalar.json").read_text(encoding="utf-8"))


def kucuk(s):
    s = re.sub(r"[`´’‘ʼ′]", "'", s)                                 # 3`lü, 2’li -> 3'lü
    return s.replace("I", "ı").replace("İ", "i").lower()


def katla(s):
    """Filtreler için: küçük harf ve Türkçe harfler sadeleşmiş (yağmurluğu -> yagmurlugu)."""
    return re.sub(r"\s+", " ", kucuk(s).replace("i̇", "i").translate(str.maketrans("çğıöşü", "cgiosu")))


def duz(s):
    """Karşılaştırma için: küçük harf, ı/i farkı yok (OPTIPRO = optıpro = optipro)."""
    return kucuk(s).replace("ı", "i").replace("i̇", "i")


def _sayi(s):
    return float(s.replace(".", "").replace(",", ".")) if s else None


COK_KELIMELI = ["philips avent", "dr.brown's", "dr. brown's", "uni baby", "maxi-cosi", "maxi cosi", "britax römer",
                "baby plus", "baby me", "baby turco", "baby home", "baby icon", "baby i̇con", "baby boroosh",
                "baby hope", "baby mom", "baby time", "baby dove", "baby lock", "baby darling", "baby vera",
                "baby & me", "baby goat", "pure baby", "evy baby", "johnson's baby", "johnsons baby",
                "wee baby", "4 baby", "mamma force", "kiwi baby", "baby care", "baby's green", "genel markalar"]


def genel(baslik):
    """Bebek arabası, oto koltuğu gibi numarası/gramajı olmayan ürünler: her farklı ilan adı ayrı ürün,
    aynı adla satılan ilanlar tek üründe birleşir."""
    t = re.sub(r"\s+", " ", baslik).strip(" -|")
    if len(t) < 6:
        return None
    w = t.split(" ")
    if len(w) > 1 and kucuk(w[0]) == kucuk(w[1]):          # "MAXİ-COSİ Maxi-Cosi ..." tekrarını at
        t = " ".join(w[1:])
    k = kucuk(t)
    cok = next((m for m in COK_KELIMELI if k.startswith(m)), None)
    marka = t[:len(cok)] if cok else t.split(" ")[0]
    if kucuk(marka) == "genel markalar":
        marka, t = "Diğer", t[len("genel markalar"):].strip()
    marka = marka.strip(" ,.-")
    ad = t if len(t) <= 100 else t[:97].rstrip() + "…"
    # Çapraz mağaza eşleştirme için dolgu kelimeleri ve tekrarları temizle
    DOLGU = {"avantaj", "avantajli", "ekonomik", "firsat", "hediyeli", "kampanya", "paket", "paketi", "set", "seti", "ozel", "orijinal", "yeni"}
    kelimeler = [x for x in re.split(r"[^a-z0-9]+", katla(t)) if x and x not in DOLGU]
    temiz = []
    for x in kelimeler:
        if not temiz or temiz[-1] != x:
            temiz.append(x)
    anahtar = "genel|" + "-".join(temiz)
    return {"anahtar": anahtar, "ad": ad, "marka": marka, "seri": "", "numara": None,
            "miktar": None, "birim": "", "adet": 1}


def ayir(baslik, grup):
    """Ürün adını parçalara ayırır. Ayrılamazsa None döner."""
    if grup == "genel":
        return genel(baslik)
    t = kucuk(baslik)
    td = duz(baslik)
    marka = next((m for m, b in MARKALAR[grup].items() if any(re.search(rf"(?<![a-zçğöşü]){re.escape(duz(a))}(?![a-zçğöşü])", td) for a in b["adlar"])), None)
    if not marka:
        return None
    seri = next((s for s, ad in MARKALAR[grup][marka]["seriler"].items() if any(duz(a) in td for a in ad)), "")

    # Parantez içindeki paket adedi silinmeden önce okunur: "( 10 Paket )", "( 4 Lü )", "(5 Li Set)"
    paket_ic = None
    for ic in re.findall(r"\(([^)]*)\)", t):
        m = re.search(r"(\d+)\s*(?:adet|'?\s*l[ıiuü]\b|li\b|lı\b|lu\b|lü\b|kutu|paket)", ic)
        if m and 2 <= int(m[1]) <= 24:
            paket_ic = int(m[1])
            break
    t = re.sub(r"\(.*?\)|skt\s*:?\s*[\d/.]+", " ", t)            # parantez içi ve SKT bilgisi
    t = re.sub(r"\d+\s*-\s*\d+\s*(ay|yaş|yas)", " ", t)          # 0-6 ay, 1-3 yaş
    if re.search(r"\d\s*(gr|g)?\s*\+\s*\d", t):                    # 1200+800 g gibi karma paketler
        return None

    birim = "ml" if grup == "mama" and re.search(r"\d\s*ml\b", t) else "g"
    adet, miktar = 1, None
    olcu = r"(?:gr|g|gram)\b" if birim == "g" else r"(?:ml)\b"
    kalip = [
        (rf"(\d+)\s*[x×*]\s*(\d{{2,4}})\s*{olcu}", lambda m: (int(m[1]), int(m[2]))),          # 2x400 gr
        (rf"(\d{{2,4}})\s*(?:{olcu})?\s*[x×*]\s*(\d+)", lambda m: (int(m[2]), int(m[1]))),     # 800 gr x 6
        (rf"(\d{{2,4}})\s*{olcu}", lambda m: (None, int(m[1]))),                                   # 800 gr
    ]
    for k, f in kalip:
        m = re.search(k, t)
        if m:
            a, miktar = f(m)
            adet = a or adet
            t = t[:m.start()] + " " + t[m.end():]
            break
    if grup == "mama" and not miktar:
        return None
    m = re.search(r"(\d+)\s*(adet|'?\s*l[ıiuü]\b|li\b|lı\b|lu\b|lü\b|kutu|paket)", t)
    if m and int(m[1]) <= 24:
        adet = int(m[1])
        t = t[:m.start()] + " " + t[m.end():]
    if adet == 1 and paket_ic:
        adet = paket_ic
    if grup == "bez":
        numara, miktar = bez_beden(kucuk(baslik)), bez_adet(kucuk(baslik))
        adet = 1
        if numara is None or not miktar:
            return None
    else:
        m = re.search(r"(?:no\s*:?\s*|numara\s*:?\s*)([1-7])(?!\d)|(?<![\d.,'])([1-7])(?![\d.,'])", t)
        numara = int(m[1] or m[2]) if m else None
        if numara is None or not miktar:
            return None

    if grup == "bez":
        birim = "adet"
    anahtar = f"{grup}|{marka}|{seri}|{numara}|{miktar}{birim}|{adet}"
    if grup == "bez":
        ad = f"{marka}{' ' + seri if seri else ''} Bebek Bezi {numara} Numara {miktar} Adet"
        birim = "adet"
    else:
        ad = f"{marka}{' ' + seri if seri else ''} {numara} Numara {miktar} {birim}" + (f" × {adet}" if adet > 1 else "")
    return {"anahtar": anahtar, "ad": ad, "marka": marka, "seri": seri, "numara": numara,
            "miktar": miktar, "birim": birim, "adet": adet}


BEDEN_ADLARI = [("maxi plus", "4+"), ("junior", "5"), ("xxl", "7"), ("xxx", "7"), ("xl", "6"),
                ("maxi", "4"), ("midi", "3"), ("mini", "2"), ("yenidoğan", "1"), ("newborn", "1")]


def bez_beden(t):
    t = re.sub(r"\(.*?\)|\d+\s*-\s*\d+\s*kg|\d+\+?\s*kg", " ", t)
    m = (re.search(r"(?:beden|numara|no|bdn)\s*:?\s*([1-7])(\s*\+|\s*plus)?(?!\d)", t)
         or re.search(r"(?<![\d'])([1-7])(\s*\+|\s*plus)?\s*(?:numara|no\b|beden|bdn)", t))
    if m:
        return m[1] + ("+" if m[2] or (m[1] == "4" and "maxi plus" in t) else "")
    return next((n for ad, n in BEDEN_ADLARI if ad in t), None)


def bez_adet(t):
    """Paketteki toplam bez sayısı. '100'lü 3 Adet' -> 300, '4'lü ... 208 Adet' -> 208."""
    sayilar = [(int(m[1]), m.start()) for m in re.finditer(r"(?<![\d.,])(\d{1,3})\s*(?:'?\s*(?:lı|li|lu|lü|lık|lik|luk|lük)\b|adet)", t)]
    buyuk = [(n, i) for n, i in sayilar if n >= 10]
    kucuk_ = [(n, i) for n, i in sayilar if 1 < n < 10]
    if not buyuk:
        return None
    n, i = max(buyuk)
    carpan = next((k for k, j in kucuk_ if j > i), 1)    # büyük sayıdan SONRA gelen paket sayısı
    return n * carpan


_DOLGU = {"avantaj", "avantajli", "ekonomik", "firsat", "hediyeli", "kampanya", "paket", "paketi",
          "set", "seti", "ozel", "orijinal", "yeni", "ve", "ile", "icin", "bebek", "cocuk", "anne",
          "siyah", "beyaz", "gri", "antrasit", "pembe", "mavi", "yesil", "kirmizi", "sari", "mor",
          "bej", "krem", "lacivert", "kahverengi", "turuncu", "lila", "ekru", "vizon", "pudra",
          "mint", "haki", "gold", "altin", "gumus", "rose", "black", "white", "grey", "gray",
          "pink", "blue", "green", "beige"}


def _olcu_imza(baslik):
    """Başlıktaki gramaj/hacim/adet/boyut imzasını çıkarır (200 ml ile 500 ml birleşmesin diye)."""
    t = katla(baslik)
    parca = []
    for m in re.finditer(r"(\d+(?:[.,]\d+)?)\s*(ml|lt|l|gr|g|gram|kg|adet|yaprak|cm)\b", t):
        s, u = m[1].replace(",", "."), m[2]
        if u in ("gr", "gram"):
            u = "g"
        elif u == "lt":
            u = "l"
        parca.append(f"{s}{u}")
    for m in re.finditer(r"(\d{1,3})\s*[x×]\s*(\d{1,3})", t):
        parca.append(f"{m[1]}x{m[2]}")
    return "|".join(sorted(set(parca)))


def _tok(baslik, marka):
    mk = set(re.split(r"[^a-z0-9]+", katla(marka)))
    t = re.sub(r"\b([a-z]{2,4})\s+(\d{2,5})\b", r"\1\2", katla(baslik))
    return {w for w in re.split(r"[^a-z0-9]+", t) if len(w) >= 2 and w not in _DOLGU and w not in mk}


def _capraz_birlestir(urunler):
    """Farklı mağazalardaki aynı marka + aynı ölçü + yüksek kelime benzerlikli (Jaccard >= 0.68) ürünleri birleştirir."""
    gruplar = {}
    for u in urunler:
        mk = katla(u.get("marka") or "")
        if not mk or mk in ("diger", "genel"):
            continue
        gruplar.setdefault((mk, _olcu_imza(u["ad"])), []).append(u)
    birlesik = set()
    for liste in gruplar.values():
        if len(liste) < 2:
            continue
        toklar = [_tok(u["ad"], u["marka"]) for u in liste]
        magazalar = [{t.get("magaza") for t in u["teklifler"]} for u in liste]
        for i in range(len(liste)):
            if id(liste[i]) in birlesik or len(toklar[i]) < 2:
                continue
            for j in range(i + 1, len(liste)):
                if id(liste[j]) in birlesik or len(toklar[j]) < 2:
                    continue
                if not (magazalar[j] - magazalar[i]):
                    continue  # sadece farklı mağazadan gelen ilanları birleştir
                ortak = len(toklar[i] & toklar[j])
                birlesim = len(toklar[i] | toklar[j])
                if ortak >= 2 and (ortak / birlesim) >= 0.68:
                    mevcut_url = {t.get("url") for t in liste[i]["teklifler"] if t.get("url")}
                    for t in liste[j]["teklifler"]:
                        if not t.get("url") or t["url"] not in mevcut_url:
                            liste[i]["teklifler"].append(t)
                            if t.get("url"):
                                mevcut_url.add(t["url"])
                    magazalar[i] |= magazalar[j]
                    birlesik.add(id(liste[j]))
    return [u for u in urunler if id(u) not in birlesik]


def birlestir(ilanlar, grup, kategori):
    """ilanlar: [{"baslik", "fiyat", "url", "magaza"}] -> ürün listesi, her üründe teklifler en ucuzdan pahalıya"""
    urunler, ayrilamayan = {}, []
    for il in ilanlar:
        p = ayir(il["baslik"], grup)
        if not p:
            ayrilamayan.append(il["baslik"])
            continue
        u = urunler.setdefault(p["anahtar"], {**p, "kategori": kategori, "teklifler": []})
        if il.get("url") and any(t.get("url") == il["url"] for t in u["teklifler"]):
            continue  # aynı ilan birden fazla sayfada çıktıysa bir kez say
        u["teklifler"].append({k: il[k] for k in ("magaza", "fiyat", "url", "baslik", "resim", "kargo_bedava", "hizli", "puan", "yorum", "satici", "xml", "sponsorlu", "stok") if il.get(k)})
    liste = list(urunler.values())
    if grup == "genel":
        liste = _capraz_birlestir(liste)
    sonuc = []
    for u in liste:
        u["teklifler"].sort(key=lambda x: x["fiyat"])
        u["en_ucuz"] = u["teklifler"][0]["fiyat"]
        u["resim"] = next((t["resim"] for t in u["teklifler"] if t.get("resim")), None)
        if not u["resim"]:
            continue  # resmi olmayan ürün siteye konmaz
        # "+" silinirse 4 ve 4+ beden aynı kimliği alır (sayfa ve fiyat geçmişi karışır): "4+" -> "4plus"
        u["id"] = re.sub(r"[^a-z0-9]+", "-", kucuk(u["anahtar"]).replace("+", "plus").translate(str.maketrans("çğıöşü", "cgiosu"))).strip("-")
        sonuc.append(u)
    sonuc.sort(key=lambda u: u["en_ucuz"])
    return sonuc, ayrilamayan
