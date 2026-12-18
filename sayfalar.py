"""Arama motorları için her kategori, seri ve ürüne ayrı, önceden çizilmiş sayfa üretir.

index.html'i yerel bir sunucuda tarayıcıyla açar (?yap=1), her sayfanın içeriğini ve
başlık/açıklama/yapısal verisini alır, _site/ klasörüne temiz adreslerle yazar:
  /bebek-bezi/            kategori
  /seri/<id>/             aynı ürünün boyut/numara seçenekleri
  /urun/<id>/             ürün
Ortak CSS ve JS /assets/ altına tek dosya olarak konur.
"""
import functools
import hashlib
import html
import http.server
import json
import re
import shutil
import threading
from datetime import date, datetime, timezone
from email.utils import format_datetime
from pathlib import Path

KOK = "https://trendbaby.com.tr"
CIKTI = Path("_site")
KOPYALA = ["fiyatlar.json", "saticilar.json", "kategoriler.json", "gecmis.json", "sistem_raporu.json", "sponsorlu_veri.json", "manifest.json", "sw.js", "7b4e9a2c1f8d63e0a5c2b94e1d7f3a8c.txt", "CNAME", "yonetim.html", "reklamveren.html"]


def kaynak_ayir(src):
    """index.html'den CSS ve ana JS'i ayırır, sayfa kalıbını döndürür."""
    stiller = re.findall(r"<style>(.*?)</style>", src, re.S)
    css = "\n".join(stiller)
    m = re.search(r"<script>\n\{\n(.*?)\n\}\n</script>", src, re.S)
    if not m:
        raise SystemExit("Ana betik bulunamadı")
    js = "{\n" + m.group(1) + "\n}"
    v_css = hashlib.sha1(css.encode()).hexdigest()[:10]
    v_js = hashlib.sha1(js.encode()).hexdigest()[:10]
    kalip = src.replace(m.group(0), f'<script src="/assets/site.js?v={v_js}"></script>')
    ilk = True

    def stil(_):
        nonlocal ilk
        if ilk:
            ilk = False
            return f'<link rel="stylesheet" href="/assets/site.css?v={v_css}">'
        return ""

    kalip = re.sub(r"<style>.*?</style>\n?", stil, kalip, flags=re.S)
    kalip = kalip.replace('href="fonts/fonts.css"', 'href="/fonts/fonts.css"')
    kalip = kalip.replace('href="medya/apple-touch-icon.png"', 'href="/medya/apple-touch-icon.png"')
    kalip = kalip.replace('href="manifest.json"', 'href="/manifest.json"')
    kalip = kalip.replace('<meta charset="utf-8">', '<meta charset="utf-8">\n<meta name="tb-yol" content="1">', 1)
    return kalip, css, js


def id_yol(i):
    if not i:
        return "/"
    if i.startswith("p-"):
        return f"/urun/{i[2:]}/"
    if i.startswith("a-"):
        return f"/seri/{i[2:]}/"
    if i.startswith("m-"):
        return f"/marka/{i[2:]}/"
    if i.startswith("r-"):
        return f"/rehber/{i[2:]}/"
    if i.startswith("g-") or i in ("anne-bebek", "kategoriler"):
        return f"/#{i}"
    return f"/{i}/"


def sabit_linkler(h):
    return re.sub(r'href="#([a-z0-9-]*)"', lambda m: f'href="{id_yol(m.group(1))}"', h)


def bas_yaz(kalip, s):
    e = lambda t: html.escape(t or "", quote=True)
    t, d, u = s["t"], s["d"], KOK + s["u"]
    bas = kalip
    bas = re.sub(r"<title>.*?</title>", f"<title>{e(t)}</title>", bas, count=1, flags=re.S)
    bas = re.sub(r'<meta name="description" content="[^"]*">', f'<meta name="description" content="{e(d)}">', bas, count=1)
    bas = re.sub(r'<link rel="canonical" href="[^"]*">', f'<link rel="canonical" href="{e(u)}">', bas, count=1)
    bas = re.sub(r'<meta property="og:title" content="[^"]*">', f'<meta property="og:title" content="{e(t)}">', bas, count=1)
    bas = re.sub(r'<meta property="og:description" content="[^"]*">', f'<meta property="og:description" content="{e(d)}">', bas, count=1)
    ek = [f'<meta property="og:url" content="{e(u)}">', '<meta property="og:type" content="website">',
          '<meta property="og:site_name" content="TrendBaby">', '<meta property="og:locale" content="tr_TR">',
          '<meta name="twitter:card" content="summary_large_image">']
    if s.get("img"):
        ek.append(f'<meta property="og:image" content="{e(s["img"])}">')
        ek.append(f'<meta name="twitter:image" content="{e(s["img"])}">')
    if s.get("ni"):
        ek.append('<meta name="robots" content="noindex,follow">')
    if s.get("kat"):
        ek.append(f'<meta name="tb-kat" content="{e(s["kat"])}">')
    for j in s.get("ld") or []:
        ek.append('<script type="application/ld+json">' + json.dumps(j, ensure_ascii=False).replace("<", "\\u003c") + "</script>")
    ek.append('<link rel="preconnect" href="https://cdn.dsmcdn.com">')
    return bas.replace("</head>", "\n".join(ek) + "\n</head>", 1)


def sayfa(kalip, r):
    h = bas_yaz(kalip, r["seo"])
    h = re.sub(r'<main id="app">.*?</main>', lambda _: f'<main id="app">{r["html"]}</main>', h, count=1, flags=re.S)
    h = h.replace('<div id="dlinks"></div>', f'<div id="dlinks">{r["drawer"]}</div>', 1)
    return sabit_linkler(h)


def main():
    src = Path("index.html").read_text(encoding="utf-8")
    kalip, css, js = kaynak_ayir(src)
    if CIKTI.exists():
        shutil.rmtree(CIKTI)
    (CIKTI / "assets").mkdir(parents=True)
    (CIKTI / "assets" / "site.css").write_text(css, encoding="utf-8")
    (CIKTI / "assets" / "site.js").write_text(js, encoding="utf-8")
    for f in KOPYALA:
        if Path(f).exists():
            shutil.copy(f, CIKTI / f)
    # Kategori bazlı küçük JSON dosyaları (mobil hızlı açılış için)
    if Path("fiyatlar.json").exists():
        (CIKTI / "veri" / "k").mkdir(parents=True, exist_ok=True)
        fveri = json.loads(Path("fiyatlar.json").read_text(encoding="utf-8"))
        sveri = json.loads(Path("saticilar.json").read_text(encoding="utf-8")).get("ilanlar", {}) if Path("saticilar.json").exists() else {}
        kurun = {}
        for u in fveri.get("urunler") or []:
            kurun.setdefault(u.get("kategori"), []).append(u)
        for kid, ul in kurun.items():
            if not kid:
                continue
            ksat = {}
            for u in ul:
                for t in u.get("teklifler") or []:
                    u0 = (t.get("url") or "").split("?")[0]
                    if u0 in sveri:
                        ksat[u0] = sveri[u0]
            (CIKTI / "veri" / "k" / f"{kid}.json").write_text(
                json.dumps({"guncelleme": fveri.get("guncelleme"), "kategoriler": fveri.get("kategoriler"),
                            "urunler": ul, "saticilar": ksat}, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8")
    shutil.copytree("fonts", CIKTI / "fonts")
    if Path("medya").exists():
        shutil.copytree("medya", CIKTI / "medya")

    class Sessiz(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Sessiz, directory="."))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    from playwright.sync_api import sync_playwright

    sonuc = []
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 390, "height": 844})
        pg.route("**/*", lambda rt: rt.abort() if not rt.request.url.startswith(f"http://127.0.0.1:{port}/") else rt.continue_())
        pg.goto(f"http://127.0.0.1:{port}/index.html?yap=1")
        if not pg.evaluate("window.__TB.hazir"):
            raise SystemExit("Fiyat verisi yüklenemedi")
        rotalar = pg.evaluate("window.__TB.rotalar()")
        print(f"{len(rotalar)} sayfa üretilecek")
        for i in range(0, len(rotalar), 150):
            sonuc += pg.evaluate("ids=>ids.map(id=>window.__TB.ciz(id))", rotalar[i:i + 150])
        b.close()
    srv.shutdown()

    bugun = date.today().isoformat()
    harita = []
    gor = set()
    for r in sonuc:
        yol = r["yol"]
        if yol in gor:
            continue
        gor.add(yol)
        hedef = CIKTI / yol.strip("/") / "index.html" if yol != "/" else CIKTI / "index.html"
        hedef.parent.mkdir(parents=True, exist_ok=True)
        hedef.write_text(sayfa(kalip, r), encoding="utf-8")
        if not r["seo"].get("ni"):
            harita.append(yol)
    # Bilinmeyen adresler (henüz üretilmemiş yeni ürünler) için uygulama kabuğu
    ana = next(r for r in sonuc if r["id"] == "")
    kabuk = bas_yaz(kalip, {**ana["seo"], "ni": 1, "ld": []})
    kabuk = re.sub(r'<main id="app">.*?</main>',
                   '<main id="app"><section class="band hero"><div class="in"><h1>Yükleniyor…</h1></div></section></main>',
                   kabuk, count=1, flags=re.S)
    (CIKTI / "404.html").write_text(sabit_linkler(kabuk), encoding="utf-8")

    def _oncelik(y):
        if y == "/":
            return ("1.0", "daily")
        if y in ("/firsatlar/",) or y.startswith("/rehber/"):
            return ("0.9", "daily" if y == "/firsatlar/" else "weekly")
        if y.startswith("/marka/") or y.startswith("/seri/"):
            return ("0.8", "daily")
        if y.startswith("/urun/"):
            return ("0.6", "daily")
        if y in ("/kosullar/", "/kvkk/", "/cerez/", "/iletisim/"):
            return ("0.3", "monthly")
        return ("0.9", "daily")

    (CIKTI / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "".join(
            f"  <url><loc>{KOK}{html.escape(y)}</loc><lastmod>{bugun}</lastmod><changefreq>{_oncelik(y)[1]}</changefreq><priority>{_oncelik(y)[0]}</priority></url>\n"
            for y in harita
        )
        + "</urlset>\n", encoding="utf-8")
    # Google Ads dinamik arama reklamları için sayfa listesi (her taramada yenilenir; Google Ads günlük çeker).
    # Etiketler: kategori (kat_...) ve fiyat aralığı (fiyat_...), kampanyada teklif ayırmak için.
    if Path("fiyatlar.json").exists():
        hset = set(harita)
        satir = ["Page URL,Custom label"]
        for u in json.loads(Path("fiyatlar.json").read_text(encoding="utf-8")).get("urunler") or []:
            yol = f"/urun/{u.get('id')}/"
            f = float(u.get("en_ucuz") or 0)
            if yol not in hset or f <= 0:
                continue
            bant = "0_300" if f < 300 else "300_1000" if f < 1000 else "1000_3000" if f < 3000 else "3000_ustu"
            kat = re.sub(r"[^a-z0-9]+", "_", str(u.get("kategori") or "diger").lower())
            satir.append(f"{KOK}{yol},kat_{kat};fiyat_{bant}")
        (CIKTI / "reklam-sayfalari.csv").write_text("\n".join(satir) + "\n", encoding="utf-8")
        print(f"reklam-sayfalari.csv: {len(satir) - 1} ürün sayfası")
    (CIKTI / "robots.txt").write_text(
        "User-agent: *\nAllow: /\nDisallow: /yonetim.html\nDisallow: /favoriler/\nDisallow: /medya/\n\n"
        f"Sitemap: {KOK}/sitemap.xml\n", encoding="utf-8")
    # Otomatik RSS Fırsat Akışı (firsatlar.xml)
    if Path("fiyatlar.json").exists() and Path("gecmis.json").exists():
        fveri2 = json.loads(Path("fiyatlar.json").read_text(encoding="utf-8"))
        gveri = (json.loads(Path("gecmis.json").read_text(encoding="utf-8")).get("fiyat")) or {}
        kat_ad = {k["kategori"]: k.get("ad") or k["kategori"] for k in fveri2.get("kategoriler") or [] if k.get("kategori")}
        rss_aday = []
        for u in fveri2.get("urunler") or []:
            yeni = float(u.get("en_ucuz") or 0)
            if yeni < 10:
                continue
            pid = "p-" + re.sub(r"[^a-z0-9-]+", "-", str(u.get("id") or "").lower())
            l = gveri.get(pid)
            if not isinstance(l, list) or len(l) < 2:
                continue
            # Eski fiyat = geçmişteki en düşük fiyat (gidip gelen fiyatlar sahte indirim sayılmasın)
            eski = min(p for _, p in (l[:-1] if l[-1][1] == round(yeni) else l))
            if eski <= yeni + 4:
                continue
            oran = round((eski - yeni) / eski * 100)
            if 5 <= oran <= 65:
                rss_aday.append((oran, eski, yeni, u))
        rss_aday.sort(key=lambda x: x[0], reverse=True)
        simdi_rfc = format_datetime(datetime.now(timezone.utc))
        rss_items = []
        for oran, eski, yeni, u in rss_aday[:30]:
            link = f"{KOK}/urun/{u['id']}/"
            kat = kat_ad.get(u.get("kategori"), "")
            acik = f"{kat}: {round(eski):,} TL yerine {round(yeni):,} TL (-%{oran})".replace(",", ".")
            enc = f'\n      <enclosure url="{html.escape(u["resim"])}" type="image/jpeg"/>' if str(u.get("resim") or "").startswith("https://") else ""
            rss_items.append(
                f"    <item>\n"
                f"      <title>{html.escape(u['ad'])} (-%{oran})</title>\n"
                f"      <link>{html.escape(link)}</link>\n"
                f"      <guid>{html.escape(link)}#{round(yeni)}</guid>\n"
                f"      <description>{html.escape(acik)}</description>\n"
                f"      <pubDate>{simdi_rfc}</pubDate>{enc}\n"
                f"    </item>"
            )
        (CIKTI / "firsatlar.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<rss version="2.0">\n  <channel>\n'
            f'    <title>TrendBaby – Günün Bebek Ürünleri Fırsatları</title>\n'
            f'    <link>{KOK}/firsatlar/</link>\n'
            f'    <description>Anne ve bebek ürünlerinde gerçek fiyat düşüşleri.</description>\n'
            f'    <language>tr</language>\n'
            f'    <lastBuildDate>{simdi_rfc}</lastBuildDate>\n'
            + "\n".join(rss_items) + "\n  </channel>\n</rss>\n",
            encoding="utf-8",
        )
    boyut = sum(f.stat().st_size for f in CIKTI.rglob("*") if f.is_file())
    print(f"{len(gor)} sayfa yazıldı, site haritasında {len(harita)} adres, toplam {boyut / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
