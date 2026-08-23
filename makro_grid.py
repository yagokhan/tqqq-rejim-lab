"""makro_grid.py — TQQQ rejim stratejisi için 5'li makro kombinasyon araması.

NE YAPAR
--------
10 adaylık FRED havuzundan tüm 5'li kombinasyonları (C(10,5) = 252) tek tek
backtest eder, her biri için toplam getiri · MaxDD · Sharpe · CAGR · CAGR/DD
hesaplar ve sıralar.

NE DEĞİŞMEZ
-----------
Strateji kuralları `tqqq_rejim.backtest`'ten AYNEN kullanılır — bu dosya tek
bir kuralı bile yeniden yazmaz, yalnız `score` serisini değiştirir:

    normal alım  : skor >= %50 VE QQQ > EMA200 VE haftalık RSI > 50
    dip alımı    : haftalık RSI < 40 VE skor >= %20
    normal çıkış : skor < %30 VEYA QQQ < EMA200 VEYA haftalık RSI < 45
    dip çıkışı   : skor < %10 VEYA zarar > %30 VEYA 60g toparlanma yok
    %100 kârda yarım satış · histerezis 45/50 ve %30/%50
    komisyon 0 · kayma 0 · ham kapanış

Skor kuralı da sabit: 5 faktör × 20 puan → "en az 3 olumlu" otomatik olarak
%60 >= %50 demektir. Kod bunu koşuda doğrular (bkz. `_dogrula_60_kurali`).

LOOK-AHEAD
----------
Her makro seri ÖNCE kendi yayın gecikmesi kadar ötelenir, SONRA günlük takvime
`ffill` ile taşınır. Günlük seriler (T10Y2Y) önce aya indirilir ki 12'lik
pencereler "12 ay" anlamına gelsin — ham günlük seride `.rolling(12)` "12 gün"
olurdu, sessiz ve ölümcül bir hata.

FAKTÖRLER BİR KEZ HESAPLANIR
----------------------------
Pahalı kısım seri başına faktör bayrağıdır, kombinasyon başına değil: 10 seri
bir kez günlük bayrağa çevrilir, her kombinasyon yalnız 5 sütunun toplamıdır.

AŞIRI UYDURMA UYARISI
---------------------
252 kombinasyondan en iyisini seçmek, tanımı gereği seçim yanlılığıdır. Bu
yüzden kod "kazananı" tek başına raporlamaz; her koşuda (a) tüm dağılımı,
(b) makro tamamen kapalıyken (skor sabit %100) alınan sonucu, (c) ilk N adayın
pencere ve jitter dayanıklılığını da basar. Kazanan, dağılımın içindeyse ve
sabit-skor tabanını geçmiyorsa bulunan şey kenar değil gürültüdür.
"""
from __future__ import annotations

import argparse
import io
import itertools
import json
import os
import time

import numpy as np
import pandas as pd

import tqqq_rejim as tr

CACHE = "/home/gokhan/swing2_cache/makro_pool_fred.pkl"
OUT_JSON = "/home/gokhan/swing2_out/makro_grid.json"
OUT_CSV = "/home/gokhan/swing2_out/makro_grid.csv"
K = 5                      # kombinasyon boyutu (skor kuralı 5 faktöre bağlı)


# =========================================================================
# FAKTÖR ŞEKİLLERİ
# =========================================================================
def f_artis(x):
    """Bir önceki gözleme göre arttı mı (çeyreklik seriler için)."""
    return x > x.shift(1)


def f_ust_ort(x, n=12):
    """Kendi 12 aylık ortalamasının ÜSTÜNDE mi (artış trendi)."""
    return x > x.rolling(n, min_periods=n).mean()


def f_alt_ort(x, n=12):
    """Kendi 12 aylık ortalamasının üstünde DEĞİL mi (baskı yok).

    `<=` bilinçli: 2009-2015 sıfır-faiz döneminde seri sabit kalır; `<` olsaydı
    o yılların tamamı 'baskı var' diye okunurdu."""
    return x <= x.rolling(n, min_periods=n).mean()


def f_yukselmiyor(x, k=3):
    """3 ay öncesine göre yükselmemiş mi (düşüşte veya stabil).

    'Stabil' eşitliği kapsar → `<=`."""
    return x <= x.shift(k)


def f_sakin_yoy(x):
    """Yıllık değişim kendi 12 aylık ortalamasının altında mı (sakin)."""
    yoy = x.pct_change(12) * 100.0
    return yoy < yoy.rolling(12, min_periods=12).mean()


def f_pozitif(x):
    """Sıfırın üstünde mi (verim eğrisi ters değil)."""
    return x > 0


# =========================================================================
# HAVUZ — 10 aday FRED serisi
# =========================================================================
# (FRED kodu): (kısa ad, yayın gecikmesi, faktör fonksiyonu, faktörün anlamı)
#
# GECİKMELER: seri GÖZLEM tarihiyle etiketlenir ama haftalar sonra yayımlanır.
# 2010-03 CPI'ı ~15 Nisan'da açıklanır; 1 Mart'ta bilmek look-ahead'dir.
POOL = {
    "GDPC1":    ("Reel GSYH",        pd.DateOffset(months=4),          f_artis,
                 "çeyreklik artış"),
    "CPIAUCSL": ("TÜFE",             pd.DateOffset(months=1, days=15), f_sakin_yoy,
                 "enflasyon kendi eğiliminin altında"),
    "UNRATE":   ("İşsizlik",         pd.DateOffset(months=1, days=10), f_yukselmiyor,
                 "3 aya göre yükselmiyor"),
    "INDPRO":   ("Sanayi üretimi",   pd.DateOffset(months=1, days=17), f_ust_ort,
                 "12 ay ortalaması üstünde"),
    "FEDFUNDS": ("Politika faizi",   pd.DateOffset(months=1, days=3),  f_alt_ort,
                 "12 ay ortalamasının üstünde değil"),
    "PAYEMS":   ("Tarım dışı istih.", pd.DateOffset(months=1, days=10), f_ust_ort,
                 "12 ay ortalaması üstünde"),
    "RSXFS":    ("Perakende satış",  pd.DateOffset(months=1, days=16), f_ust_ort,
                 "12 ay ortalaması üstünde"),
    "UMCSENT":  ("Tüketici güveni",  pd.DateOffset(months=1),          f_ust_ort,
                 "12 ay ortalaması üstünde"),
    "HOUST":    ("Konut başlangıcı", pd.DateOffset(months=1, days=18), f_ust_ort,
                 "12 ay ortalaması üstünde"),
    # 10. sıra: 10Y-2Y getiri farkı. Düz 10 yıllık faiz istenirse tek satır:
    #   "DGS10": ("10Y faiz", pd.DateOffset(months=1, days=1), f_alt_ort, "..."),
    "T10Y2Y":   ("10Y-2Y farkı",     pd.DateOffset(months=1, days=1),  f_pozitif,
                 "verim eğrisi ters değil"),
}

# Çekirdek set = tqqq_rejim.py'deki mevcut beşli (kıyas için).
# itertools.combinations SIRALI tuple üretir; kıyas da sıralı yapılmalı.
CEKIRDEK = tuple(sorted(("GDPC1", "CPIAUCSL", "UNRATE", "INDPRO", "FEDFUNDS")))


# =========================================================================
# VERİ
# =========================================================================
def fetch_pool(force=False) -> dict:
    """10 FRED serisini indir. Eksik seri → HATA (fail-closed)."""
    if os.path.exists(CACHE) and not force:
        d = pd.read_pickle(CACHE)
        if all(k in d for k in POOL):
            return d
    out = {}
    for sid in POOL:
        raw = tr._http_get(tr.FRED_CSV + sid, 30).decode()
        df = pd.read_csv(io.StringIO(raw))
        df.columns = ["date", "value"]
        v = pd.to_numeric(df["value"], errors="coerce")
        s = pd.Series(v.values, index=pd.to_datetime(df["date"])).dropna()
        if len(s) < 240:
            raise RuntimeError(f"{sid}: yalnız {len(s)} gözlem — eksik seriyle devam edilmez")
        out[sid] = s
        print(f"   {sid:9s} {len(s):>5} gözlem  {s.index[0].date()} .. {s.index[-1].date()}")
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    pd.to_pickle(out, CACHE)
    return out


def daily_flags(pool: dict, calendar: pd.DatetimeIndex) -> pd.DataFrame:
    """Her seri için günlük 0/1 bayrak: aya indir → faktör → gecikme → ffill.

    Günlük seriler (T10Y2Y) önce `resample("MS").last()` ile aya indirilir; o ayın
    SON gözlemi ayın başına etiketlenir, bu yüzden gecikmesi en az 1 ay olmak
    ZORUNDADIR — yoksa ayın başında ay sonunu bilmiş oluruz."""
    cols = {}
    for sid, (_ad, lag, fn, _anlam) in POOL.items():
        s = pool[sid].astype(float).sort_index()
        if len(s) > 2000:                      # günlük seri → aylık
            s = s.resample("MS").last().dropna()
        flag = fn(s)
        flag = flag.where(fn(s).notna() & s.notna()).astype(float)
        pub = pd.Series(flag.values, index=s.index + lag)
        pub = pub[~pub.index.duplicated(keep="last")].sort_index()
        cols[sid] = pub.reindex(pub.index.union(calendar)).ffill().reindex(calendar)
    return pd.DataFrame(cols, index=calendar)


def score_of(flags: pd.DataFrame, combo) -> pd.Series:
    """Seçili 5 faktörden skor. Eşit ağırlık → her biri 20 puan.

    Bir faktör bile bilinmiyorsa skor NaN (eksik veri '0' sayılmaz)."""
    return flags[list(combo)].sum(axis=1, skipna=False) * (100.0 / len(combo))


def _dogrula_60_kurali(flags, combo):
    """'En az 3 faktör olumlu → skor >= %50' kuralı gerçekten sağlanıyor mu."""
    say = flags[list(combo)].sum(axis=1, skipna=False)
    sc = score_of(flags, combo)
    ok = ((say >= 3) == (sc >= 50.0)).dropna()
    assert ok.all(), "skor ölçeği bozuk: 3 olumlu faktör %50 vermiyor"


# =========================================================================
# ARAMA
# =========================================================================
def _olc(qqq, tqqq, score, start=None, end=None):
    r = tr.backtest(qqq, tqqq, score, start=start, end=end)
    m = tr.stats(r["equity"], r["trades"], r["acik"], r["exposure"])
    return r, m


def grid(qqq, tqqq, flags, k=K, start=None, end=None, verbose=True):
    """Tüm k'lı kombinasyonları koştur."""
    combos = list(itertools.combinations(sorted(POOL), k))
    rows = []
    t0 = time.time()
    for i, c in enumerate(combos, 1):
        sc = score_of(flags, c)
        if i == 1:
            _dogrula_60_kurali(flags, c)
        try:
            _r, m = _olc(qqq, tqqq, sc, start, end)
        except Exception as e:                 # tek kombinasyon patlarsa arama durmasın
            rows.append({"combo": c, "hata": str(e)[:80]})
            continue
        rows.append({"combo": c, **m,
                     "skor_ort": float(sc.mean()),
                     "skor_50_ustu": float((sc >= 50).mean() * 100)})
        if verbose and (i % 25 == 0 or i == len(combos)):
            print(f"   {i:>4}/{len(combos)}  ({time.time()-t0:.0f} sn)")
    return pd.DataFrame(rows)


# =========================================================================
# DAYANIKLILIK — kazananı tek koşuya inandırmamak için
# =========================================================================
WINS = [("2010-2015", "2010-02-11", "2015-12-31"),
        ("2016-2019", "2016-01-01", "2019-12-31"),
        ("2020-2022", "2020-01-01", "2022-12-31"),
        ("2023-bugün", "2023-01-01", None)]
JITTER = ["2010-02-11", "2010-05-03", "2010-09-01", "2011-01-03", "2011-06-01"]


def dayaniklilik(qqq, tqqq, flags, combo):
    """Pencere ve jitter testi: kaç dilimde QQQ ve TQQQ al-tut'u geçiyor."""
    sc = score_of(flags, combo)
    pen, jit = [], []
    for nm, a, b in WINS:
        _r, m = _olc(qqq, tqqq, sc, a, b)
        cal = _r["calendar"]
        bq = tr.stats(tr.buy_hold(qqq, cal), [], exposure=1.0)
        bt = tr.stats(tr.buy_hold(tqqq, cal), [], exposure=1.0)
        pen.append({"pencere": nm, "sharpe": m["sharpe"], "cagr_dd": m["cagr_dd"],
                    "qqq_gecti": m["cagr_dd"] > bq["cagr_dd"],
                    "tqqq_gecti": m["cagr_dd"] > bt["cagr_dd"]})
    for st in JITTER:
        _r, m = _olc(qqq, tqqq, sc, st, None)
        cal = _r["calendar"]
        bq = tr.stats(tr.buy_hold(qqq, cal), [], exposure=1.0)
        bt = tr.stats(tr.buy_hold(tqqq, cal), [], exposure=1.0)
        jit.append({"baslangic": st, "sharpe": m["sharpe"], "cagr_dd": m["cagr_dd"],
                    "qqq_gecti": m["cagr_dd"] > bq["cagr_dd"],
                    "tqqq_gecti": m["cagr_dd"] > bt["cagr_dd"]})
    return pen, jit


def kafa_kafaya(qqq, tqqq, flags, a, b, dilimler=None):
    """İki 5'liyi TÜM dilimlerde yan yana koştur.

    Kazananın üstünlüğü tek bir tam-geçmiş koşusundan mı geliyor, yoksa her
    dilimde mi var? Tek koşuda öndelik kanıt değildir."""
    sa, sb = score_of(flags, a), score_of(flags, b)
    sonuc = []
    dilimler = dilimler or ([("tüm geçmiş", None, None)] + list(WINS)
                            + [(f"jitter {st}", st, None) for st in JITTER[1:]])
    for nm, x, y in dilimler:
        _r1, m1 = _olc(qqq, tqqq, sa, x, y)
        _r2, m2 = _olc(qqq, tqqq, sb, x, y)
        sonuc.append({"dilim": nm, "a": m1["sharpe"], "b": m2["sharpe"],
                      "fark": m1["sharpe"] - m2["sharpe"]})
    return sonuc


def yuru_ileri(qqq, tqqq, flags, bol="2018-06-30", k=K):
    """YÜRÜ-İLERİ SINAVI — aramanın gerçekten bir şey bulup bulmadığının testi.

    Her kombinasyon iki kez koşulur: bölünme tarihine kadar (iç örneklem) ve
    ondan sonra (dış örneklem). Arama gerçek bir kenar buluyorsa iç örneklemde
    iyi olan dışta da iyi olmalıdır → korelasyon yüksek çıkar. Korelasyon
    sıfıra yakınsa sıralama gürültüdür ve 'en iyi 5'li' seçmek anlamsızdır."""
    ic, dis = [], []
    for c in itertools.combinations(sorted(POOL), k):
        sc = score_of(flags, c)
        _r1, m1 = _olc(qqq, tqqq, sc, None, bol)
        _r2, m2 = _olc(qqq, tqqq, sc, bol, None)
        ic.append(m1["sharpe"]); dis.append(m2["sharpe"])
    R = pd.DataFrame({"combo": ["+".join(c) for c in
                                itertools.combinations(sorted(POOL), k)],
                      "ic": ic, "dis": dis})
    sampiyon = R.sort_values("ic", ascending=False).iloc[0]
    return {"tablo": R,
            "pearson": float(R["ic"].corr(R["dis"])),
            "spearman": float(R["ic"].corr(R["dis"], method="spearman")),
            "sampiyon": sampiyon["combo"],
            "sampiyon_ic": float(sampiyon["ic"]),
            "sampiyon_dis": float(sampiyon["dis"]),
            "sampiyon_dis_sira": int((R["dis"] > sampiyon["dis"]).sum()) + 1,
            "dis_medyan": float(R["dis"].median()),
            "dis_en_iyi": float(R["dis"].max()), "n": len(R)}


# =========================================================================
# RAPOR
# =========================================================================
def _satir(ad, m, w=34):
    return (f"{ad:<{w}s} {m['roi']:>11.1f}% {m['cagr']:>7.1f}% {m['maxdd']:>8.1f}% "
            f"{m['sharpe']:>7.2f} {m['cagr_dd']:>8.2f} {m['islem']:>6.0f}")


def rapor(rank="sharpe", top=15, derin=5, start=None, end=None, force=False,
          bol="2018-06-30"):
    print("=" * 108)
    print("TQQQ REJİM STRATEJİSİ — 5'Lİ MAKRO KOMBİNASYON ARAMASI")
    print("=" * 108)
    print("FRED havuzu indiriliyor…")
    pool = fetch_pool(force=force)

    d = tr._data("fred")
    qqq, tqqq = d["qqq"], d["tqqq"]
    cal = qqq.index.intersection(tqqq.index)
    flags = daily_flags(pool, cal)

    print(f"\nHAVUZ ({len(POOL)} seri) — günlük bayrakların açık gün oranı")
    for sid, (ad, lag, _fn, anlam) in POOL.items():
        v = flags[sid].dropna()
        print(f"   {sid:9s} {ad:18s} {anlam:36s} açık %{100*v.mean():>3.0f}  "
              f"(gecikme {lag})")

    n = len(list(itertools.combinations(POOL, K)))
    print(f"\n{n} kombinasyon koşuluyor (C({len(POOL)},{K}))…")
    df = grid(qqq, tqqq, flags, start=start, end=end)
    df = df[~df.get("hata", pd.Series(index=df.index, dtype=object)).notna()] \
        if "hata" in df.columns else df
    df["ad"] = df["combo"].map(lambda c: "+".join(c))

    # ---- kıyas tabanları ----
    _r, m_sabit = _olc(qqq, tqqq, pd.Series(100.0, index=cal), start, end)
    cal2 = _r["calendar"]
    bq = tr.stats(tr.buy_hold(qqq, cal2), [], exposure=1.0)
    bt = tr.stats(tr.buy_hold(tqqq, cal2), [], exposure=1.0)
    esle = df["combo"].map(lambda c: tuple(sorted(c)) == CEKIRDEK)
    if not esle.any():
        raise RuntimeError("çekirdek 5'li ızgarada bulunamadı — havuz/kombinasyon uyumsuz")
    cek = df[esle].iloc[0]

    anahtar = {"sharpe": "sharpe", "return": "roi", "cagr_dd": "cagr_dd",
               "cagr": "cagr"}[rank]
    df = df.sort_values(anahtar, ascending=False).reset_index(drop=True)
    df["sira"] = df.index + 1

    bas = (f"{'#':>3} {'kombinasyon':<58s} {'ROI':>11s} {'CAGR':>7s} {'MaxDD':>8s} "
           f"{'Sharpe':>7s} {'CAGR/DD':>8s} {'islem':>6s}")
    print(f"\nEN İYİ {top} — sıralama ölçütü: {rank}")
    print(bas); print("-" * 108)
    for _i, r in df.head(top).iterrows():
        yildiz = " ←mevcut" if tuple(sorted(r["combo"])) == CEKIRDEK else ""
        print(f"{r['sira']:>3} {r['ad']:<58s} {r['roi']:>10.1f}% {r['cagr']:>6.1f}% "
              f"{r['maxdd']:>7.1f}% {r['sharpe']:>7.2f} {r['cagr_dd']:>8.2f} "
              f"{r['islem']:>6.0f}{yildiz}")

    print("\nEN KÖTÜ 3")
    for _i, r in df.tail(3).iterrows():
        print(f"{r['sira']:>3} {r['ad']:<58s} {r['roi']:>10.1f}% {r['cagr']:>6.1f}% "
              f"{r['maxdd']:>7.1f}% {r['sharpe']:>7.2f} {r['cagr_dd']:>8.2f} "
              f"{r['islem']:>6.0f}")

    print("\nKIYAS TABANLARI")
    print(f"{'':>3} {'':<58s} {'ROI':>11s} {'CAGR':>7s} {'MaxDD':>8s} {'Sharpe':>7s} {'CAGR/DD':>8s} {'islem':>6s}")
    cek_sira = int(df[df["combo"].map(lambda c: tuple(sorted(c)) == CEKIRDEK)]["sira"].iloc[0])
    print(f"{'':>3} " + _satir("mevcut 5'li (çekirdek)", cek, 58)
          + f"   ← sıra {cek_sira}/{len(df)}")
    print(f"{'':>3} " + _satir("skor SABİT %100 (makro KAPALI)", m_sabit, 58))
    print(f"{'':>3} " + _satir("QQQ al-tut", bq, 58))
    print(f"{'':>3} " + _satir("TQQQ al-tut", bt, 58))

    # ---- dağılım: aramanın gerçekten bir şey bulup bulmadığı ----
    print("\nDAĞILIM (252 kombinasyon)")
    for kol, ad in (("sharpe", "Sharpe"), ("roi", "ROI %"), ("cagr_dd", "CAGR/DD"),
                    ("maxdd", "MaxDD %")):
        q = df[kol].describe(percentiles=[.25, .5, .75])
        print(f"   {ad:9s} min {q['min']:>9.2f} · %25 {q['25%']:>9.2f} · medyan "
              f"{q['50%']:>9.2f} · %75 {q['75%']:>9.2f} · maks {q['max']:>9.2f}")
    ust = (df["sharpe"] > m_sabit["sharpe"]).mean() * 100
    print(f"   Makro KAPALI tabanının (Sharpe {m_sabit['sharpe']:.2f}) üstünde kalan "
          f"kombinasyon oranı: %{ust:.0f}")
    print(f"   En iyi ile medyan arası Sharpe farkı: "
          f"{df['sharpe'].max()-df['sharpe'].median():.2f}")

    # ---- ilk N adayın dayanıklılığı ----
    print(f"\nDAYANIKLILIK — ilk {derin} aday (4 pencere + 5 jitter başlangıcı)")
    print(f"{'#':>3} {'kombinasyon':<58s} {'pencere':>9s} {'jitter':>9s}  (QQQ'yu geçen / TQQQ'yu geçen)")
    print("-" * 108)
    derin_sonuc = []
    for _i, r in df.head(derin).iterrows():
        pen, jit = dayaniklilik(qqq, tqqq, flags, tuple(r["combo"]))
        pq = sum(x["qqq_gecti"] for x in pen); pt = sum(x["tqqq_gecti"] for x in pen)
        jq = sum(x["qqq_gecti"] for x in jit); jt = sum(x["tqqq_gecti"] for x in jit)
        print(f"{r['sira']:>3} {r['ad']:<58s} {pq}/{len(pen)}·{pt}/{len(pen):<3d} "
              f"{jq}/{len(jit)}·{jt}/{len(jit)}")
        derin_sonuc.append({"combo": list(r["combo"]), "pencere": pen, "jitter": jit})

    # ---- kazanan gerçekten çekirdekten iyi mi ----
    kaz = tuple(df.iloc[0]["combo"])
    kk = kafa_kafaya(qqq, tqqq, flags, kaz, CEKIRDEK)
    onde = sum(1 for x in kk if x["fark"] > 0)
    print(f"\nKAFA KAFAYA — 1. sıradaki 5'li vs mevcut çekirdek (Sharpe)")
    print(f"   {'dilim':18s} {'kazanan':>8s} {'çekirdek':>9s} {'fark':>8s}")
    for x in kk:
        print(f"   {x['dilim']:18s} {x['a']:>8.2f} {x['b']:>9.2f} {x['fark']:>+8.3f}")
    print(f"   → 1. sıradaki, {onde}/{len(kk)} dilimde önde")

    # ---- yürü-ileri sınavı: sıralama devrediyor mu ----
    print(f"\nYÜRÜ-İLERİ SINAVI (bölünme {bol}) — {n} kombinasyon iki kez koşuluyor…")
    wf = yuru_ileri(qqq, tqqq, flags, bol=bol)
    print(f"   iç örneklem ↔ dış örneklem Sharpe korelasyonu: "
          f"Pearson {wf['pearson']:+.3f} · Spearman {wf['spearman']:+.3f}")
    print(f"   iç örneklemin şampiyonu : {wf['sampiyon']}")
    print(f"      dış örneklem sırası  : {wf['sampiyon_dis_sira']}/{wf['n']} "
          f"(Sharpe {wf['sampiyon_dis']:.2f})")
    print(f"   dış örneklem medyanı    : {wf['dis_medyan']:.2f} · en iyi {wf['dis_en_iyi']:.2f}")

    # ---- hüküm ----
    gurultu = (abs(wf["spearman"]) < 0.25
               or wf["sampiyon_dis_sira"] > wf["n"] * 0.33
               or onde <= len(kk) / 2)
    print("\n" + "=" * 108)
    if gurultu:
        print("HÜKÜM: 'en iyi 5'li' KABUL EDİLMEZ — bulunan şey kenar değil, seçim gürültüsü.")
        print(f"  · iç/dış örneklem sıralaması devretmiyor (Spearman {wf['spearman']:+.3f})")
        print(f"  · iç örneklemin şampiyonu dışta {wf['sampiyon_dis_sira']}/{wf['n']}. sırada")
        print(f"  · 1. sıradaki, çekirdeği yalnız {onde}/{len(kk)} dilimde geçiyor")
        print(f"  · kombinasyonların yalnız %{ust:.0f}'i makro-KAPALI tabanını aşıyor")
        print("  → mevcut çekirdek 5'li korunmalı; arama sonucu kayıt olarak saklanır.")
    else:
        print("HÜKÜM: aday dayanıklı görünüyor — yine de canlıya almadan önce")
        print("  komşu parametrelerde ve yeni veriyle tekrar sınanmalı.")
    print("=" * 108)

    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    df.drop(columns=["combo"]).to_csv(OUT_CSV, index=False)
    with open(OUT_JSON, "w") as fh:
        json.dump({"rank": rank,
                   "sonuclar": df.drop(columns=["combo"]).to_dict("records"),
                   "taban": {"sabit_skor": m_sabit, "qqq": bq, "tqqq": bt,
                             "cekirdek": {k: v for k, v in cek.items() if k != "combo"}},
                   "dayaniklilik": derin_sonuc,
                   "kafa_kafaya": kk,
                   "yuru_ileri": {k: v for k, v in wf.items() if k != "tablo"}},
                  fh, ensure_ascii=False, indent=1, default=str)
    print(f"\n→ {OUT_CSV}\n→ {OUT_JSON}")
    return df


def main():
    ap = argparse.ArgumentParser(description="5'li makro kombinasyon araması")
    ap.add_argument("--rank", default="sharpe",
                    choices=["sharpe", "return", "cagr_dd", "cagr"])
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--derin", type=int, default=5, help="dayanıklılık testi yapılacak aday sayısı")
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--bol", default="2018-06-30",
                    help="yürü-ileri sınavının iç/dış örneklem bölünme tarihi")
    ap.add_argument("--refresh", action="store_true", help="FRED havuzunu yeniden indir")
    a = ap.parse_args()
    rapor(rank=a.rank, top=a.top, derin=a.derin, start=a.start, end=a.end,
          force=a.refresh, bol=a.bol)


if __name__ == "__main__":
    main()
