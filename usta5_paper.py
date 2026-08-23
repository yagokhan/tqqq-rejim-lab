#!/usr/bin/env python3
"""usta5_paper.py — 🏆 Usta-5 kâğıt takibi + günlük Telegram raporu.

BAŞLANGIÇ 2026-06-01, $10.000. Her koşuda defter 1 Haziran'dan BAŞTAN
hesaplanır; sonuç `~/.usta5_paper.json`'a yazılır.

NEDEN BAŞTAN HESAP: motor deterministik ve veriye bağlı. Artımlı durum
tutmak veri düzeltmelerinde sessiz kayma üretirdi. Bunun yerine geçmiş
KİLİTLİ: kapanmış bir işlem sonradan değişirse üzerine yazılmaz, rapora
UYARI olarak düşer ve `~/.usta5_paper_conflict.json`'a kaydedilir.

QULLA-21'E DOKUNMAZ. Ayrı defter, ayrı dosya, ayrı mesaj saati.
`~/.swing_paper*.json` bu dosyadan hiç okunmaz ve hiç yazılmaz.

Kullanım:
    python3 usta5_paper.py                # hesapla + Telegram gönder
    python3 usta5_paper.py --dry-run      # yalnız ekrana bas
    python3 usta5_paper.py --announce     # tanıtım mesajı (bir kez)
    python3 usta5_paper.py --no-refresh   # veriyi yeniden indirme
"""
from __future__ import annotations

import argparse
import html
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import belge_lab as B
import master_lab as M

BASLANGIC = "2026-06-01"
SERMAYE = 10_000.0
DEFTER = os.path.expanduser("~/.usta5_paper.json")
CAKISMA = os.path.expanduser("~/.usta5_paper_conflict.json")
TG = "https://api.telegram.org/bot{tok}/{method}"


# ---------------------------------------------------------------- gizli
def _gizli(ad):
    v = os.environ.get(ad)
    if v:
        return v
    p = os.path.expanduser("~/.portfolio_keys.json")
    if os.path.exists(p):
        try:
            return json.load(open(p)).get(ad)
        except Exception:
            return None
    return None


def tg_gonder(metin):
    """Telegram'a HTML modunda gönder. ÇIPLAK '<' PARSE HATASI VERİR —
    tüm dinamik metin html.escape'ten geçmeli (bu tuzağa bir kez düşüldü)."""
    tok, chat = _gizli("TELEGRAM_BOT_TOKEN"), _gizli("TELEGRAM_CHAT_ID")
    if not (tok and chat):
        raise RuntimeError("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID yok")
    veri = urllib.parse.urlencode({
        "chat_id": chat, "text": metin, "parse_mode": "HTML",
        "disable_web_page_preview": "true"}).encode()
    req = urllib.request.Request(TG.format(tok=tok, method="sendMessage"), data=veri)
    with urllib.request.urlopen(req, timeout=30) as r:
        out = json.load(r)
    if not out.get("ok"):
        raise RuntimeError(f"Telegram reddetti: {out}")
    return out


# ---------------------------------------------------------------- veri
def veri_yukle(yenile=True):
    """Günlük tazelik: önbellek dosyası bugünden eskiyse silinir."""
    cache = B.CACHE_FILE.format(ek="v1")
    if yenile and os.path.exists(cache):
        yas = date.fromtimestamp(os.path.getmtime(cache))
        if yas < date.today():
            os.remove(cache)
            B._DATA.clear()
    return B._data()


def kos(bitis=None, yenile=True):
    d = veri_yukle(yenile)
    reg = B.regime_score(d, d["qqq"].index)
    son = bitis or str(d["tqqq"].index[-1].date())
    r = M.backtest(d["qqq"], d["tqqq"], reg["score"], d["nakit"],
                   start=BASLANGIC, end=son, capital=SERMAYE)
    m = M.stats(r["equity"], r["trades"], r["acik"], r["exposure"], SERMAYE, r)
    return d, reg, r, m


# ------------------------------------------------------- defter kilidi
def defter_oku():
    if os.path.exists(DEFTER):
        try:
            return json.load(open(DEFTER, encoding="utf-8"))
        except Exception:
            return None
    return None


def kilit_kontrol(eski, yeni_trades):
    """Kapanmış işlemler değişmiş mi? Değiştiyse ÜZERİNE YAZMA, uyar."""
    if not eski or "trades" not in eski:
        return []
    a = {(t["giris"], t["cikis"], t["pay"]): t for t in eski["trades"]}
    b = {(t["giris"], t["cikis"], t["pay"]): t for t in yeni_trades}
    sorun = []
    for k, t in a.items():
        if k not in b:
            sorun.append({"tip": "kayboldu", "islem": t})
        else:
            for alan in ("giris_fiyat", "cikis_fiyat", "kar", "getiri_pct"):
                if abs(float(t[alan]) - float(b[k][alan])) > 0.011:
                    sorun.append({"tip": "değişti", "alan": alan,
                                  "eski": t[alan], "yeni": b[k][alan], "islem": k})
    return sorun


# ---------------------------------------------------------------- mesaj
def _e(x):
    return html.escape(str(x), quote=False)


def _p(x, d=1):
    """İşaretli yüzde. Eksi için U+2212 (gerçek eksi işareti)."""
    if x is None:
        return "—"
    return ("+" if x >= 0 else "−") + f"{abs(x):.{d}f}"


def gunluk_mesaj(d, reg, r, m):
    cal = r["calendar"]
    bugun = cal[-1]
    acik = r["acik"]
    tq = d["tqqq"]["close"]
    qc = d["qqq"]["close"]
    skor = float(r["score"].iloc[-1])
    rsi = float(r["wrsi"].iloc[-1])
    ema = float(r["ema"].iloc[-1])
    qq = float(qc.iloc[-1])
    px = float(tq.iloc[-1])

    # bugün bir şey oldu mu
    bugun_s = str(bugun.date())
    olaylar = [t for t in r["trades"] if t["cikis"] == bugun_s]
    girisler = [k for dd, k in r["marks"] if str(dd.date()) == bugun_s and k in ("normal", "dip")]

    L = []
    L.append("🏆 <b>USTA-5 · günlük kâğıt takibi</b>")
    L.append(f"<i>{_e(bugun.date())} kapanışı</i>")
    L.append("")

    if acik:
        gun = (bugun - pd.Timestamp(acik["giris"])).days
        L.append(f"📈 <b>POZİSYONDA</b> — {_e(acik['tur'])} alım")
        L.append(f"   giriş {_e(acik['giris'])} @ ${acik['giris_fiyat']:.2f} · {gun} gün")
        L.append(f"   TQQQ ${px:.2f} → <b>{_p(acik['getiri_pct'])}%</b> (fiyat)")
        L.append(f"   pozisyon ağırlığı %{m['ort_pozisyon']:.0f} ort. — çukur koruması açık")
    else:
        L.append("💵 <b>NAKİTTE</b> — açık pozisyon yok")

    L.append("")
    L.append(f"💰 <b>PORTFÖY ${m['son']:,.0f}</b>".replace(",", "."))
    L.append(f"   1 Haz'dan beri <b>{_p(m['roi'])}%</b> · en derin çukur {_p(m['maxdd'])}%")
    t0 = float(tq[tq.index >= pd.Timestamp(BASLANGIC)].iloc[0])
    q0 = float(qc[qc.index >= pd.Timestamp(BASLANGIC)].iloc[0])
    L.append(f"   kıyas: TQQQ al-tut {_p(100*(px/t0-1))}% · QQQ {_p(100*(qq/q0-1))}%")

    L.append("")
    if olaylar or girisler:
        L.append("⚡ <b>BUGÜN İŞLEM</b>")
        for t in olaylar:
            tur = "yarım satış" if t["pay"] < 1 else "ÇIKIŞ"
            L.append(f"   {tur}: ${t['cikis_fiyat']:.2f} · {_p(t['getiri_pct'])}% · {_e(t['neden'])}")
        for k in girisler:
            L.append(f"   GİRİŞ ({_e(k)}): ${px:.2f}")
    else:
        L.append("😴 <b>BUGÜN İŞLEM YOK</b>")

    L.append("")
    L.append("🔎 <b>SİNYALLER</b>")
    L.append(f"   rejim skoru <b>%{skor:.0f}</b> — giriş ≥%50 · çıkış &lt;%30")
    L.append(f"   haftalık RSI <b>{rsi:.1f}</b> — giriş &gt;50 · çıkış &lt;45 · dip &lt;40")
    yon = "üstünde ✅" if qq > ema else "ALTINDA ⚠️"
    L.append(f"   QQQ {qq:.2f} · EMA200 {ema:.2f} → {yon}")

    fak = [f for f in (reg.reindex(cal).iloc[-1:].to_dict("records") or [{}])]
    if fak:
        satir = []
        for k, f in B.FAKTORLER.items():
            v = fak[0].get(k)
            satir.append(("🟢" if v == 1 else ("🔴" if v == 0 else "⚪")) + " " + _e(f.ad.split("·")[0].strip()))
        L.append("   " + " · ".join(satir))

    L.append("")
    L.append(f"<i>{len(r['trades'])} kapanmış işlem · {m['dengeleme']} dengeleme · "
             f"faiz ${m['faiz']:,.0f} · maliyet ${m['maliyet']:,.0f}</i>".replace(",", "."))
    L.append("<i>Bu Qulla-21 taramasından AYRI bir yöntemdir. Yatırım tavsiyesi değildir.</i>")
    return "\n".join(L)


def tanitim_mesaji(d, reg, r, m):
    """Yöntemi tanıtan tek seferlik mesaj (--announce)."""
    cal = r["calendar"]
    px = float(d["tqqq"]["close"].iloc[-1])
    acik = r["acik"]
    L = []
    L.append("🏆 <b>YENİ YÖNTEM: USTA-5</b>")
    L.append("")
    L.append("⚠️ <b>Bu, her akşam 22:45'te gelen Qulla-21 taraması DEĞİLDİR.</b>")
    L.append("Qulla-21 çok hisseli momentum sistemi; olduğu gibi devam ediyor, "
             "hiçbir şeyi değişmedi. Usta-5 <b>yeni ve ayrı</b> bir yöntem: "
             "tek enstrüman, farklı kurallar, farklı defter, farklı mesaj saati.")
    L.append("")
    L.append("━━━━━━━━━━━━━━━")
    L.append("📌 <b>NE YAPAR</b>")
    L.append("Sinyalleri <b>QQQ</b> üzerinden üretir, işlemi <b>TQQQ</b>'da (3× NASDAQ-100) yapar. "
             "Amacı yüksek getiri değil, <b>kötü dönemde içeride olmamak</b> — kaldıraçlı üründe "
             "hesabı silen şey budur.")
    L.append("")
    L.append("📌 <b>NASIL SEÇİLDİ</b>")
    L.append("Usta-5 yeni bir fikir değil. Daha önce kurulan beş yöntemin "
             "(Sarkaç-14 · Rejim-5 · Makro-5 · Deney-5 · Belge-5) parçaları <b>aynı motorda "
             "tek tek açılıp kapatılarak ölçüldü</b>, kazananlar birleştirildi.")
    L.append("Ölçüm (16,5 yıl, risk-ayarlı CAGR/DD ile):")
    L.append("• <b>dip alımı</b> → +0,33  (kapatınca 0,91'den 0,58'e düşüyor — en değerli parça)")
    L.append("• <b>rejim skoru</b> → +0,17  (beklenenden az; skorsuz taban zaten 0,74)")
    L.append("• <b>oynaklık hedefleme</b> → en derin çukuru −%61'den −%39'a indiriyor")
    L.append("• yarım satış ve haftalık RSI okuması → +0,02'şer")
    L.append("")
    L.append("📌 <b>KURALLARI</b>")
    L.append("• <b>Normal alım:</b> rejim skoru ≥%50 <b>VE</b> QQQ &gt; EMA200 <b>VE</b> haftalık RSI &gt;50")
    L.append("• <b>Dip alımı:</b> haftalık RSI &lt;40 <b>VE</b> skor ≥%20 (EMA200 şartı aranmaz)")
    L.append("• <b>Çıkış:</b> skor &lt;%30 <b>VEYA</b> QQQ &lt; EMA200 <b>VEYA</b> haftalık RSI &lt;45")
    L.append("• <b>Yarım satış:</b> %100 kâra ulaşınca yarısı satılır (pozisyon başına bir kez)")
    L.append("• <b>Çukur koruması:</b> pozisyon büyüklüğü TQQQ'nun oynaklığına bağlanır. "
             "Piyasa çalkantılıysa daha küçük, sakinse daha büyük girilir. "
             "<b>Alım-satım kuralları değişmez, yalnız miktar değişir.</b>")
    L.append("")
    L.append("📌 <b>REJİM SKORU — 5 gösterge</b>")
    for k, f in B.FAKTORLER.items():
        L.append(f"• {_e(f.ad)}: {_e(f.aciklama)}")
    L.append("Skor = yeşil gösterge ÷ hesaplanabilir gösterge, sonra 5 günün ortalaması.")
    L.append("")
    L.append("━━━━━━━━━━━━━━━")
    L.append("📊 <b>GEÇMİŞ TEST (2010-02-11 → 2026-08-21)</b>")
    L.append("Usta-5: yıllık <b>%38,2</b> · en derin çukur <b>−%38,7</b> · CAGR/DD <b>0,99</b>")
    L.append("QQQ al-tut: yıllık %18,4 · çukur −%35,6 · CAGR/DD 0,52")
    L.append("Yani QQQ'nun çukuruna yakın bir riskle onun iki katı yıllık getiri.")
    L.append("")
    L.append("🧾 <b>KÂĞIT TAKİBİ — 1 Haziran 2026'da başlatıldı</b>")
    L.append(f"Başlangıç $10.000 → bugün <b>${m['son']:,.0f}</b>  (<b>{_p(m['roi'])}%</b>)".replace(",", "."))
    t0 = float(d["tqqq"]["close"][d["tqqq"].index >= pd.Timestamp(BASLANGIC)].iloc[0])
    q0 = float(d["qqq"]["close"][d["qqq"].index >= pd.Timestamp(BASLANGIC)].iloc[0])
    qq = float(d["qqq"]["close"].iloc[-1])
    L.append(f"Aynı dönemde TQQQ al-tut <b>{_p(100*(px/t0-1))}%</b> · QQQ {_p(100*(qq/q0-1))}%")
    L.append("")
    L.append("<b>Dürüst olalım: başlangıç iyi değil, yöntem ekside.</b> Ama düşüşün "
             f"{_p(100*(px/t0-1))}% olduğu bir dönemde portföy {_p(m['roi'])}% ile kapandı — "
             "çukur koruması pozisyonu küçük tuttuğu için zarar yarıya indi. "
             "Zaten yöntemin iddiası da bu: kazandırmak değil, kötü dönemde az kaybetmek.")
    if acik:
        L.append(f"Şu an <b>pozisyonda</b> ({_e(acik['tur'])} alım, {_e(acik['giris'])} girişli).")
    else:
        L.append("Şu an <b>nakitte</b>.")
    L.append("")
    L.append("━━━━━━━━━━━━━━━")
    L.append("⏰ <b>BUNDAN SONRA</b>")
    L.append("Usta-5 için <b>her işlem günü 00:30</b>'da (ABD kapanışından 1,5 saat sonra, "
             "veri oturduktan sonra) ayrı bir günlük takip mesajı gelecek: pozisyon durumu, "
             "portföy, günün işlemi ve sinyal tablosu.")
    L.append("<b>22:45 Qulla-21 mesajı yerinde duruyor</b> — o ayrı sistem, ona dokunulmadı. "
             "İki mesajı karıştırma: 22:45 = Qulla-21 (çok hisse), 00:30 = Usta-5 (TQQQ).")
    L.append("")
    L.append("⚠️ <b>SINIRLAR</b> — gizlemiyoruz:")
    L.append("• Test 2010'da başlıyor (TQQQ daha eski değil); 2000 ve 2008 çöküşleri veride yok.")
    L.append("• Çok sayıda varyant denendi; gerçek beklenti test rakamlarının <b>altındadır</b>.")
    L.append("• 2010-2015 penceresinde yöntem QQQ al-tut'un altında kalıyor.")
    L.append("• Kaldıraçlı ETF'ler sermayenin tamamının kaybına yol açabilir.")
    L.append("")
    L.append("<i>Bu bir strateji tasarım ve test notudur, yatırım tavsiyesi değildir.</i>")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="🏆 Usta-5 kâğıt takibi")
    ap.add_argument("--dry-run", action="store_true", help="gönderme, ekrana bas")
    ap.add_argument("--announce", action="store_true", help="tanıtım mesajı")
    ap.add_argument("--no-refresh", action="store_true", help="veriyi yeniden indirme")
    a = ap.parse_args()

    d, reg, r, m = kos(yenile=not a.no_refresh)
    eski = defter_oku()
    sorun = kilit_kontrol(eski, r["trades"])

    metin = tanitim_mesaji(d, reg, r, m) if a.announce else gunluk_mesaj(d, reg, r, m)
    if sorun and not a.announce:
        metin += ("\n\n⚠️ <b>DEFTER UYARISI</b>: kapanmış "
                  f"{len(sorun)} işlem kaydı değişti (veri düzeltmesi olabilir). "
                  "Ayrıntı: ~/.usta5_paper_conflict.json")
        json.dump({"zaman": datetime.now().isoformat(), "sorun": sorun},
                  open(CAKISMA, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    if a.dry_run:
        print(metin)
    else:
        tg_gonder(metin)
        print(f"gönderildi ({len(metin)} karakter)")

    if not sorun:                       # yalnız çakışma yokken deftere yaz
        json.dump({"guncelleme": datetime.now().isoformat(),
                   "baslangic": BASLANGIC, "sermaye": SERMAYE,
                   "son_bar": str(r["calendar"][-1].date()),
                   "metrics": {k: (None if m.get(k) is None else float(m[k]))
                               for k in ("roi", "cagr", "maxdd", "son", "piyasada",
                                         "ort_pozisyon", "faiz", "maliyet", "dengeleme")},
                   "trades": r["trades"], "acik": r["acik"]},
                  open(DEFTER, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
