"""makro_grid18.py — 18 serilik FRED havuzunda makro alt-küme araması.

`makro_grid.py`'nin (10 seri) yerini alır. Üç yenilik:

  1. HAVUZ 18 seriye çıktı.
  2. Skor kuralı k faktör için genelleştirildi: skor = 100 × (olumlu / k).
     Böylece "faktörlerin en az %50'si olumluysa skor >= %50" HER k için
     kendiliğinden sağlanır.
  3. C(18,5) = 8568 kombinasyon koşabilmek için KANITLI-EŞDEĞER hızlı motor.

STRATEJİ KURALLARINA DOKUNULMADI
--------------------------------
`tqqq_rejim.py` referans olarak DURUYOR ve değiştirilmedi. Bu dosyadaki hızlı
motor (`hizli_backtest`) onun birebir ikizidir; aradaki tek fark pandas `.loc`
yerine numpy dizileri kullanmasıdır. Fark olmadığı VARSAYILMAZ, her koşunun
başında rastgele kombinasyonlarda ÖLÇÜLÜR (`esdegerlik_kapisi`) ve tek kuruşluk
sapmada arama başlamadan durur (fail-closed).

  ölçüm: referans 267 ms/koşu → hızlı ~15 ms/koşu (8568 kombinasyon 38 dk yerine
  ~2 dk). Hızlanmanın kaynağı: fiyat/EMA/RSI dizileri kombinasyondan BAĞIMSIZ,
  bir kez numpy'a çevriliyor; döngüde yalnız skor değişiyor.

"%50 KURALI" HAKKINDA DÜRÜST NOT
--------------------------------
k = 5 için yeni kural ESKİSİYLE AYNIDIR: 5'in yarısı 2,5 → en az 3 olumlu →
skor %60 >= %50. Yani 5'li aramada hiçbir şey değişmez. Kural ancak k ÇİFT
olduğunda ısırır (k=4'te 2/4 = tam %50 → skor %50, eşik sağlanır). Bu yüzden
`--k 4,5,6` ile birden çok boyut taranabilir; kuralın etkisi orada görülür.

AŞIRI UYDURMA
-------------
8568 adaydan en iyisini seçmek 252'den çok daha tehlikelidir. Kod kazananı tek
başına raporlamaz: dağılım, makro-KAPALI tabanı, kafa kafaya kıyas ve
YÜRÜ-İLERİ sınavı her koşuda basılır, sonunda HÜKÜM satırı gelir.
"""
from __future__ import annotations

import argparse
import io
import itertools
import json
import os
import random
import time

import numpy as np
import pandas as pd

import tqqq_rejim as tr

CACHE = "/home/gokhan/swing2_cache/makro_pool18_fred.pkl"
OUT_JSON = "/home/gokhan/swing2_out/makro_grid18_{k}.json"
OUT_CSV = "/home/gokhan/swing2_out/makro_grid18_{k}.csv"


# =========================================================================
# FAKTÖR ŞEKİLLERİ
# =========================================================================
def f_artis(x):
    """Bir önceki gözleme göre arttı mı (çeyreklik seriler)."""
    return x > x.shift(1)


def f_ust_ort(x, n=12):
    """Kendi 12 aylık ortalamasının ÜSTÜNDE mi (artış trendi)."""
    return x > x.rolling(n, min_periods=n).mean()


def f_alt_ort(x, n=12):
    """Kendi 12 aylık ortalamasının üstünde DEĞİL mi (baskı/stres yok).

    `<=` bilinçli: sıfır-faiz gibi sabit kalan dönemlerde `<` olsaydı o yılların
    tamamı 'baskı var' okunurdu."""
    return x <= x.rolling(n, min_periods=n).mean()


def f_yukselmiyor(x, k=3):
    """3 ay öncesine göre yükselmemiş mi (düşüşte veya stabil). 'Stabil'
    eşitliği kapsadığı için `<=`."""
    return x <= x.shift(k)


def f_sakin_yoy(x):
    """Yıllık değişim kendi 12 aylık ortalamasının altında mı (sakin)."""
    yoy = x.pct_change(12) * 100.0
    return yoy < yoy.rolling(12, min_periods=12).mean()


def f_yoy_ust(x):
    """Yıllık büyüme kendi 12 aylık ortalamasının üstünde mi (hızlanıyor)."""
    yoy = x.pct_change(12) * 100.0
    return yoy > yoy.rolling(12, min_periods=12).mean()


def f_pozitif(x):
    """Sıfırın üstünde mi (verim eğrisi ters değil)."""
    return x > 0


def f_negatif(x):
    """Sıfırın altında mı (NFCI'de: finansal koşullar ortalamadan GEVŞEK)."""
    return x < 0


# =========================================================================
# HAVUZ — 18 FRED serisi
# =========================================================================
# FRED kodu: (kısa ad, yayın gecikmesi, faktör fonksiyonu, faktörün anlamı)
#
# GECİKME: seri GÖZLEM tarihiyle etiketlenir, haftalar sonra yayımlanır.
# Aylık seriler ayın 1'ine etiketlenir; gecikme o ayın verisinin gerçekte
# bilinebildiği güne kadar olan süredir.
POOL = {
    # ---- büyüme / üretim ----
    "GDPC1":    ("Reel GSYH",         pd.DateOffset(months=4),          f_artis,       "çeyreklik artış"),
    "INDPRO":   ("Sanayi üretimi",    pd.DateOffset(months=1, days=17), f_ust_ort,     "12 ay ort. üstünde"),
    "TOTALSA":  ("Araç satışı",       pd.DateOffset(months=1, days=3),  f_ust_ort,     "12 ay ort. üstünde"),
    # ---- istihdam ----
    "UNRATE":   ("İşsizlik oranı",    pd.DateOffset(months=1, days=10), f_yukselmiyor, "3 aya göre yükselmiyor"),
    "PAYEMS":   ("Tarım dışı istih.", pd.DateOffset(months=1, days=10), f_ust_ort,     "12 ay ort. üstünde"),
    "ICSA":     ("İlk başvurular",    pd.DateOffset(months=1, days=5),  f_alt_ort,     "12 ay ort. üstünde değil"),
    # ---- enflasyon ----
    "CPIAUCSL": ("TÜFE",              pd.DateOffset(months=1, days=15), f_sakin_yoy,   "yıllık enf. eğiliminin altında"),
    "PCEPILFE": ("Çekirdek PCE",      pd.DateOffset(months=1, days=27), f_sakin_yoy,   "yıllık enf. eğiliminin altında"),
    # ---- talep / güven ----
    "RSXFS":    ("Perakende satış",   pd.DateOffset(months=1, days=16), f_ust_ort,     "12 ay ort. üstünde"),
    "UMCSENT":  ("Tüketici güveni",   pd.DateOffset(months=1),          f_ust_ort,     "12 ay ort. üstünde"),
    # ---- konut ----
    "HOUST":    ("Konut başlangıcı",  pd.DateOffset(months=1, days=18), f_ust_ort,     "12 ay ort. üstünde"),
    "PERMIT":   ("İnşaat izni",       pd.DateOffset(months=1, days=18), f_ust_ort,     "12 ay ort. üstünde"),
    # ---- para politikası / faiz ----
    "FEDFUNDS": ("Politika faizi",    pd.DateOffset(months=1, days=3),  f_alt_ort,     "12 ay ort. üstünde değil"),
    "DGS10":    ("10Y tahvil faizi",  pd.DateOffset(months=1, days=1),  f_alt_ort,     "12 ay ort. üstünde değil"),
    "M2SL":     ("M2 para arzı",      pd.DateOffset(months=1, days=25), f_yoy_ust,     "yıllık büyüme hızlanıyor"),
    # ---- finansal koşullar / risk ----
    "T10Y2Y":   ("10Y-2Y farkı",      pd.DateOffset(months=1, days=1),  f_pozitif,     "verim eğrisi ters değil"),
    "BAA10Y":   ("Baa kredi farkı",   pd.DateOffset(months=1, days=1),  f_alt_ort,     "kredi stresi 12 ay ort. altında"),
    "NFCI":     ("Finansal koşullar", pd.DateOffset(months=1, days=5),  f_negatif,     "ortalamadan gevşek"),
}

# Canlı yöntemin mevcut beşlisi (tqqq_rejim.MACRO ile aynı seriler) — kıyas
CEKIRDEK = tuple(sorted(("GDPC1", "CPIAUCSL", "UNRATE", "PAYEMS", "FEDFUNDS")))


# =========================================================================
# VERİ
# =========================================================================
def fetch_pool(force=False) -> dict:
    """18 FRED serisini indir. Kısa/eksik seri → HATA (fail-closed)."""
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
        # 2010 backtest'i için 12 aylık ısınma + gecikme payıyla en geç 2007'de
        # başlamalı; sonrasında başlayan seri sessizce NaN üretip skoru bozar.
        if s.index[0] > pd.Timestamp("2007-01-01"):
            raise RuntimeError(f"{sid}: {s.index[0].date()}'te başlıyor, 2010 için çok geç")
        out[sid] = s
        print(f"   {sid:10s} {len(s):>6} gözlem  {s.index[0].date()} .. {s.index[-1].date()}")
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    pd.to_pickle(out, CACHE)
    return out


def _aylik(s: pd.Series) -> pd.Series:
    """Günlük/haftalık seriyi aya indir.

    ZORUNLU: `rolling(12)` ham günlük seride '12 GÜN' demek olurdu, '12 ay'
    değil — sessiz ve ölümcül bir hata. Ayın SON gözlemi ayın başına
    etiketlenir, bu yüzden bu serilerin gecikmesi en az 1 ay olmak zorundadır."""
    aralik = s.index.to_series().diff().median()
    if aralik is not None and aralik < pd.Timedelta("25D"):
        return s.resample("MS").last().dropna()
    return s


def daily_flags(pool: dict, calendar: pd.DatetimeIndex) -> pd.DataFrame:
    """Her seri için günlük 0/1 bayrak: aya indir → faktör → gecikme → ffill."""
    cols = {}
    for sid, (_ad, lag, fn, _anlam) in POOL.items():
        s = _aylik(pool[sid].astype(float).sort_index())
        flag = fn(s)
        flag = flag.where(fn(s).notna() & s.notna()).astype(float)
        pub = pd.Series(flag.values, index=s.index + lag)
        pub = pub[~pub.index.duplicated(keep="last")].sort_index()
        cols[sid] = pub.reindex(pub.index.union(calendar)).ffill().reindex(calendar)
    return pd.DataFrame(cols, index=calendar)


def score_of(flags: pd.DataFrame, combo) -> pd.Series:
    """Skor = 100 × (olumlu faktör / k).

    Bu tanım gereği "faktörlerin en az %50'si olumlu → skor >= %50" HER k için
    sağlanır. Bir faktör bile bilinmiyorsa skor NaN (eksik veri 0 sayılmaz)."""
    return flags[list(combo)].sum(axis=1, skipna=False) * (100.0 / len(combo))


# =========================================================================
# HIZLI MOTOR — tqqq_rejim.backtest'in birebir ikizi
# =========================================================================
# Kural kural aynıdır; tek fark pandas `.loc` yerine numpy dizisi kullanmasıdır.
# Fiyat/EMA/haftalık RSI kombinasyondan BAĞIMSIZ olduğu için bir kez hazırlanır
# (`Sabitler`), döngüde yalnız skor değişir.
class Sabitler:
    """Kombinasyondan bağımsız her şey — bir kez hesaplanır."""

    def __init__(self, qqq, tqqq, start=None, end=None):
        qema = tr.ema(qqq, tr.EMA_LEN)
        wrsi = tr.weekly_rsi_daily(qqq, tr.WRSI_LEN, "developing")
        cal = qqq.index.intersection(tqqq.index)
        if start:
            cal = cal[cal >= pd.Timestamp(start)]
        if end:
            cal = cal[cal <= pd.Timestamp(end)]
        if len(cal) < 2:
            raise ValueError("pencere çok kısa")
        self.cal = cal
        self.px = tqqq.reindex(cal).to_numpy(float)
        c = qqq.reindex(cal).to_numpy(float)
        e = qema.reindex(cal).to_numpy(float)
        r = wrsi.reindex(cal).to_numpy(float)
        fin = np.isfinite(c) & np.isfinite(e)
        self.above = fin & (c > e)                    # KESİN karşılaştırma
        self.below = fin & (c < e)
        self.p_fin = np.isfinite(self.px)
        r_ok = np.isfinite(r)
        self.r_dip = r_ok & (r < tr.RSI_DIP)          # hRSI < 40
        self.r_buy = r_ok & (r > tr.RSI_BUY)          # hRSI > 50
        self.r_exit = r_ok & (r < tr.RSI_EXIT)        # hRSI < 45
        self.n = len(cal)


def skor_bayraklari(score: np.ndarray):
    """Backtest'in skordan gördüğü TEK ŞEY bu dört eşiktir."""
    ok = np.isfinite(score)
    return (ok & (score >= tr.SCORE_BUY),        # normal giriş
            ok & (score < tr.SCORE_EXIT),        # normal çıkış
            ok & (score >= tr.SCORE_DIP),        # dip giriş
            ok & (score < tr.SCORE_DIP_EXIT))    # dip çıkış


def hizli_backtest(S: Sabitler, score: np.ndarray, capital=tr.INITIAL_CAPITAL):
    """tqqq_rejim.backtest ile birebir aynı durum makinesi, numpy üzerinde."""
    s_buy, s_exit, s_dip, s_dipexit = skor_bayraklari(score)
    px, above, below, p_fin = S.px, S.above, S.below, S.p_fin
    r_dip, r_buy, r_exit = S.r_dip, S.r_buy, S.r_exit
    half_mult = 1 + tr.HALF_GAIN / 100.0
    loss_mult = 1 - tr.DIP_LOSS_STOP / 100.0

    cash, shares = float(capital), 0.0
    e_px = 0.0; e_i = -1; kind_dip = False; half = False; rearm = False
    eq = np.empty(S.n)
    kar = []                                   # kapanan her kayıt için kâr/zarar
    n_dip = n_half = 0
    days_in = 0

    for i in range(S.n):
        p = px[i]
        was_flat = shares == 0.0

        if shares > 0.0 and p_fin[i]:
            if kind_dip and above[i]:
                rearm = True
            # %100 kârda yarım satış — pozisyon başına bir kez
            if (not half) and p > e_px * half_mult:
                qty = shares * 0.5
                cash += qty * p
                shares -= qty
                kar.append(qty * (p - e_px))
                half = True
                n_half += 1
            cik = False
            if not kind_dip:
                cik = s_exit[i] or below[i] or r_exit[i]
            else:
                cik = (s_dipexit[i] or p < e_px * loss_mult
                       or ((i - e_i) >= tr.RECOVERY_DAYS and p < e_px)
                       or (rearm and below[i]))
            if cik:
                cash += shares * p
                kar.append(shares * (p - e_px))
                shares = 0.0
                e_i = -1; half = False; rearm = False; kind_dip = False

        # ALIM: yalnız bar BAŞINDA nakitte olunan barlarda (aynı barda al-sat yok)
        if was_flat and shares == 0.0 and p_fin[i] and p > 0:
            gir = 0
            if r_dip[i] and s_dip[i]:
                gir = 2
            elif s_buy[i] and above[i] and r_buy[i]:
                gir = 1
            if gir:
                shares = cash / p
                cash = 0.0
                e_px = p; e_i = i
                kind_dip = (gir == 2); half = False; rearm = bool(above[i])
                n_dip += kind_dip

        if shares > 0.0:
            days_in += 1
        eq[i] = cash + shares * (p if p_fin[i] else 0.0)

    if shares > 0.0:                            # pencere sonunda açık pozisyon
        kar.append(shares * (px[S.n - 1] - e_px))
    return eq, np.array(kar), days_in / S.n, n_dip, n_half


def olcut(eq: np.ndarray, kar: np.ndarray, exposure: float, index,
          capital=tr.INITIAL_CAPITAL) -> dict:
    """tqqq_rejim.stats ile aynı formüller."""
    son = float(eq[-1])
    dd = float(((eq / np.maximum.accumulate(eq) - 1) * 100).min())
    yil = max((index[-1] - index[0]).days / 365.25, 1e-9)
    cagr = ((son / capital) ** (1 / yil) - 1) * 100
    r = np.diff(eq) / eq[:-1]
    # ddof=1 ZORUNLU: referans pandas `.std()` kullanıyor (örneklem std, ddof=1),
    # numpy varsayılanı ddof=0'dır. 4156 gözlemde fark 1,2e-4 — eşdeğerlik
    # kapısının yakaladığı sapma tam olarak buydu.
    sd = r.std(ddof=1)
    sh = float(r.mean() / sd * np.sqrt(252)) if sd > 0 else 0.0
    return {"roi": (son / capital - 1) * 100, "cagr": cagr, "maxdd": dd,
            "cagr_dd": cagr / abs(dd) if dd else 0.0, "sharpe": sh,
            "islem": int(len(kar)),
            "isabet": 100 * float((kar > 0).mean()) if len(kar) else 0.0,
            "piyasada": 100 * exposure, "son": son}


# =========================================================================
# EŞDEĞERLİK KAPISI — hızlı motor referansla aynı mı (fail-closed)
# =========================================================================
def esdegerlik_kapisi(qqq, tqqq, flags, k=5, ornek=25, tohum=7, tol=1e-6):
    """Rastgele kombinasyonlarda hızlı motoru referansla karşılaştır.

    Tek kuruşluk sapma bile aramayı BAŞLATMADAN durdurur. 'Aynıdır' varsayımı
    kabul edilmez — her koşuda ölçülür."""
    S = Sabitler(qqq, tqqq)
    kombinasyonlar = list(itertools.combinations(sorted(POOL), k))
    rnd = random.Random(tohum)
    sec = rnd.sample(kombinasyonlar, min(ornek, len(kombinasyonlar)))
    en_kotu = 0.0
    for c in sec:
        sc = score_of(flags, c)
        eq, kar, exp_, _nd, _nh = hizli_backtest(S, sc.to_numpy(float))
        m_hizli = olcut(eq, kar, exp_, S.cal)
        r = tr.backtest(qqq, tqqq, sc)
        m_ref = tr.stats(r["equity"], r["trades"], r["acik"], r["exposure"])
        for alan in ("son", "roi", "cagr", "maxdd", "sharpe"):
            d = abs(m_hizli[alan] - m_ref[alan]) / max(1.0, abs(m_ref[alan]))
            en_kotu = max(en_kotu, d)
            if d > tol:
                raise RuntimeError(
                    f"EŞDEĞERLİK BOZUK — {'+'.join(c)} · {alan}: "
                    f"hızlı {m_hizli[alan]:.6f} vs referans {m_ref[alan]:.6f}")
        if m_hizli["islem"] != m_ref["islem"]:
            raise RuntimeError(f"EŞDEĞERLİK BOZUK — {'+'.join(c)} işlem sayısı: "
                               f"{m_hizli['islem']} vs {m_ref['islem']}")
    return len(sec), en_kotu


# =========================================================================
# ARAMA
# =========================================================================
def _anahtar(score: np.ndarray) -> bytes:
    """Aynı sonucu verecek kombinasyonları tek koşuda birleştirmek için anahtar.

    Backtest skordan yalnız DÖRT eşiği görür; iki farklı skor serisi bu dört
    bayrakta aynıysa işlem dizisi de birebir aynı olur. Bu tam (yaklaşık değil)
    bir eşdeğerlik sınıfıdır."""
    a, b, c, d = skor_bayraklari(score)
    return (a.tobytes() + b.tobytes() + c.tobytes() + d.tobytes())


def grid(qqq, tqqq, flags, k=5, start=None, end=None, verbose=True):
    """Tüm k'lı kombinasyonları koştur (eşdeğerleri tek kez)."""
    S = Sabitler(qqq, tqqq, start, end)
    combos = list(itertools.combinations(sorted(POOL), k))
    onbellek, rows = {}, []
    t0 = time.time()
    for i, c in enumerate(combos, 1):
        sc = score_of(flags, c).reindex(S.cal).to_numpy(float)
        key = _anahtar(sc)
        m = onbellek.get(key)
        if m is None:
            eq, kar, exp_, nd, nh = hizli_backtest(S, sc)
            m = olcut(eq, kar, exp_, S.cal)
            m["dip"] = nd; m["yarim"] = nh
            onbellek[key] = m
        rows.append({"combo": c, "ad": "+".join(c), **m,
                     "skor_ort": float(np.nanmean(sc)),
                     "skor_50_ustu": float(np.nanmean(sc >= 50) * 100)})
        if verbose and (i % 1000 == 0 or i == len(combos)):
            print(f"   {i:>5}/{len(combos)}  ({time.time()-t0:.0f} sn · "
                  f"{len(onbellek)} benzersiz koşu)")
    return pd.DataFrame(rows), len(onbellek)


WINS = [("2010-2015", "2010-02-11", "2015-12-31"),
        ("2016-2019", "2016-01-01", "2019-12-31"),
        ("2020-2022", "2020-01-01", "2022-12-31"),
        ("2023-bugün", "2023-01-01", None)]
JITTER = ["2010-02-11", "2010-05-03", "2010-09-01", "2011-01-03", "2011-06-01"]


def _tek(qqq, tqqq, flags, combo, a=None, b=None):
    S = Sabitler(qqq, tqqq, a, b)
    sc = score_of(flags, combo).reindex(S.cal).to_numpy(float)
    eq, kar, exp_, _nd, _nh = hizli_backtest(S, sc)
    return olcut(eq, kar, exp_, S.cal), S


def dayaniklilik(qqq, tqqq, flags, combo):
    pen, jit = [], []
    for nm, a, b in WINS:
        m, S = _tek(qqq, tqqq, flags, combo, a, b)
        bq = tr.stats(tr.buy_hold(qqq, S.cal), [], exposure=1.0)
        bt = tr.stats(tr.buy_hold(tqqq, S.cal), [], exposure=1.0)
        pen.append({"pencere": nm, "sharpe": m["sharpe"], "cagr_dd": m["cagr_dd"],
                    "qqq_gecti": m["cagr_dd"] > bq["cagr_dd"],
                    "tqqq_gecti": m["cagr_dd"] > bt["cagr_dd"]})
    for st in JITTER:
        m, S = _tek(qqq, tqqq, flags, combo, st, None)
        bq = tr.stats(tr.buy_hold(qqq, S.cal), [], exposure=1.0)
        bt = tr.stats(tr.buy_hold(tqqq, S.cal), [], exposure=1.0)
        jit.append({"baslangic": st, "sharpe": m["sharpe"], "cagr_dd": m["cagr_dd"],
                    "qqq_gecti": m["cagr_dd"] > bq["cagr_dd"],
                    "tqqq_gecti": m["cagr_dd"] > bt["cagr_dd"]})
    return pen, jit


def kafa_kafaya(qqq, tqqq, flags, a, b):
    """İki seti TÜM dilimlerde yan yana koştur."""
    out = []
    dilimler = ([("tüm geçmiş", None, None)] + list(WINS)
                + [(f"jitter {st}", st, None) for st in JITTER[1:]])
    for nm, x, y in dilimler:
        m1, _ = _tek(qqq, tqqq, flags, a, x, y)
        m2, _ = _tek(qqq, tqqq, flags, b, x, y)
        out.append({"dilim": nm, "a": m1["sharpe"], "b": m2["sharpe"],
                    "fark": m1["sharpe"] - m2["sharpe"]})
    return out


def yuru_ileri(qqq, tqqq, flags, k=5, bol="2018-06-30"):
    """Aramanın gerçek kenar mı gürültü mü bulduğunun sınavı.

    İç örneklemde iyi olan dış örneklemde de iyiyse sıralama devrediyordur.
    Korelasyon sıfıra yakınsa 'en iyi set' seçmek anlamsızdır."""
    Si = Sabitler(qqq, tqqq, None, bol)
    Sd = Sabitler(qqq, tqqq, bol, None)
    ci, cd, adlar, ic, dis = {}, {}, [], [], []
    for c in itertools.combinations(sorted(POOL), k):
        s = score_of(flags, c)
        a = s.reindex(Si.cal).to_numpy(float); b = s.reindex(Sd.cal).to_numpy(float)
        ka, kb = _anahtar(a), _anahtar(b)
        if ka not in ci:
            eq, kar, ex, _1, _2 = hizli_backtest(Si, a)
            ci[ka] = olcut(eq, kar, ex, Si.cal)["sharpe"]
        if kb not in cd:
            eq, kar, ex, _1, _2 = hizli_backtest(Sd, b)
            cd[kb] = olcut(eq, kar, ex, Sd.cal)["sharpe"]
        adlar.append("+".join(c)); ic.append(ci[ka]); dis.append(cd[kb])
    R = pd.DataFrame({"combo": adlar, "ic": ic, "dis": dis})
    s = R.sort_values("ic", ascending=False).iloc[0]
    return {"pearson": float(R["ic"].corr(R["dis"])),
            "spearman": float(R["ic"].corr(R["dis"], method="spearman")),
            "sampiyon": s["combo"], "sampiyon_ic": float(s["ic"]),
            "sampiyon_dis": float(s["dis"]),
            "sampiyon_dis_sira": int((R["dis"] > s["dis"]).sum()) + 1,
            "dis_medyan": float(R["dis"].median()),
            "dis_en_iyi": float(R["dis"].max()), "n": len(R), "tablo": R}


def sans_testi(R: pd.DataFrame, dilimler=(0.01, 0.02, 0.05)):
    """Kaç aday HER İKİ yarıda da üst dilimde? Şansla beklenen n·p² ile kıyasla.

    İki yarı bağımsızsa (yani sıralama gürültüyse) üst %p dilimine iki yarıda
    birden düşen aday sayısı ≈ n·p² olur. Gerçek sayı buna yakınsa 'iki yarıda
    da iyi' olmak kanıt DEĞİLDİR — o kadarı zaten şanstan çıkar."""
    n = len(R)
    ic_s = R["ic"].rank(ascending=False)
    dis_s = R["dis"].rank(ascending=False)
    out = []
    for p in dilimler:
        esik = n * p
        gercek = int(((ic_s <= esik) & (dis_s <= esik)).sum())
        beklenen = n * p * p
        out.append({"dilim": p, "beklenen": beklenen, "gercek": gercek,
                    "sanstan_fazla": gercek > max(3, 2.5 * beklenen)})
    return out


def komsu_kararliligi(qqq, tqqq, flags, combo):
    """Tek seri değiştirilerek elde edilen TÜM komşuları koştur.

    Gerçek bir kenar PLATO oluşturur: komşular tepenin yakınında kümelenir.
    Komşuların hiçbiri tepeye yaklaşamıyorsa (yalıtılmış tepe), bulunan şey
    bu tarihe uydurulmuş belirli bir bileşimdir. Qulla-21 kanonundaki
    'komşu-parametre kararlılığı' ölçütünün makro karşılığı."""
    S = Sabitler(qqq, tqqq)
    def _sh(c):
        eq, kar, ex, _a, _b = hizli_backtest(S, score_of(flags, c).reindex(S.cal).to_numpy(float))
        return olcut(eq, kar, ex, S.cal)["sharpe"]
    tepe = _sh(combo)
    base = list(combo)
    komsular = []
    for i, cikan in enumerate(combo):
        for giren in sorted(POOL):
            if giren in combo:
                continue
            alt = tuple(sorted(base[:i] + base[i + 1:] + [giren]))
            komsular.append({"cikan": cikan, "giren": giren, "sharpe": _sh(alt)})
    sh = [x["sharpe"] for x in komsular]
    return {"tepe": tepe, "n": len(komsular), "medyan": float(np.median(sh)),
            "en_iyi": float(max(sh)), "en_kotu": float(min(sh)),
            "gecen": int(sum(1 for x in sh if x > tepe)),
            "fark_medyan": tepe - float(np.median(sh)),
            "en_kotu_3": sorted(komsular, key=lambda x: x["sharpe"])[:3]}


# =========================================================================
# RAPOR
# =========================================================================
def _sat(ad, m, w=56):
    return (f"{ad:<{w}s} {m['roi']:>11.1f}% {m['cagr']:>7.1f}% {m['maxdd']:>8.1f}% "
            f"{m['sharpe']:>7.2f} {m['cagr_dd']:>8.2f} {m['islem']:>6.0f}")


def rapor(k=5, rank="sharpe", top=15, derin=5, bol="2018-06-30", force=False,
          kapi=25):
    print("=" * 116)
    print(f"TQQQ REJİM STRATEJİSİ — {len(POOL)} SERİLİK HAVUZDA {k}'Lİ MAKRO ARAMASI")
    print("=" * 116)
    print("FRED havuzu…")
    pool = fetch_pool(force=force)

    d = tr._data("fred")
    qqq, tqqq = d["qqq"], d["tqqq"]
    cal = qqq.index.intersection(tqqq.index)
    flags = daily_flags(pool, cal)

    print(f"\nHAVUZ — günlük bayrakların açık gün oranı")
    for sid, (ad, lag, _fn, anlam) in POOL.items():
        v = flags[sid].dropna()
        print(f"   {sid:10s} {ad:18s} {anlam:32s} açık %{100*v.mean():>3.0f}")

    print(f"\nEŞDEĞERLİK KAPISI — hızlı motor referansla aynı mı ({kapi} rastgele set)…")
    n_kapi, sapma = esdegerlik_kapisi(qqq, tqqq, flags, k=k, ornek=kapi)
    print(f"   ✅ {n_kapi} kombinasyonda maksimum bağıl sapma {sapma:.2e} — geçti")

    n = len(list(itertools.combinations(POOL, k)))
    print(f"\n{n} kombinasyon koşuluyor (C({len(POOL)},{k}))…")
    df, benzersiz = grid(qqq, tqqq, flags, k=k)
    df["ad"] = df["combo"].map(lambda c: "+".join(c))
    print(f"   {n} kombinasyon → {benzersiz} benzersiz koşu "
          f"(%{100*(1-benzersiz/n):.0f} eşdeğer, tekrar koşulmadı)")

    # ---- kıyas tabanları ----
    S = Sabitler(qqq, tqqq)
    eq0, kar0, ex0, _a, _b = hizli_backtest(S, np.full(S.n, 100.0))
    m_sabit = olcut(eq0, kar0, ex0, S.cal)
    bq = tr.stats(tr.buy_hold(qqq, S.cal), [], exposure=1.0)
    bt = tr.stats(tr.buy_hold(tqqq, S.cal), [], exposure=1.0)

    anahtar = {"sharpe": "sharpe", "return": "roi", "cagr_dd": "cagr_dd",
               "cagr": "cagr"}[rank]
    df = df.sort_values(anahtar, ascending=False).reset_index(drop=True)
    df["sira"] = df.index + 1
    cek_var = (df["combo"].map(lambda c: tuple(sorted(c)) == CEKIRDEK)).any()

    bas = (f"{'#':>5} {'kombinasyon':<56s} {'ROI':>11s} {'CAGR':>7s} {'MaxDD':>8s} "
           f"{'Sharpe':>7s} {'CAGR/DD':>8s} {'islem':>6s}")
    print(f"\nEN İYİ {top} — ölçüt: {rank}")
    print(bas); print("-" * 116)
    for _i, r in df.head(top).iterrows():
        yildiz = " ←canlı set" if tuple(sorted(r["combo"])) == CEKIRDEK else ""
        print(f"{r['sira']:>5} " + _sat(r["ad"], r) + yildiz)

    print("\nEN KÖTÜ 3")
    for _i, r in df.tail(3).iterrows():
        print(f"{r['sira']:>5} " + _sat(r["ad"], r))

    print("\nKIYAS TABANLARI")
    print(f"{'':>5} {bas[6:]}")
    if cek_var:
        cek = df[df["combo"].map(lambda c: tuple(sorted(c)) == CEKIRDEK)].iloc[0]
        print(f"{'':>5} " + _sat("canlı 5'li (tqqq_rejim.MACRO)", cek)
              + f"   ← sıra {int(cek['sira'])}/{len(df)}")
    print(f"{'':>5} " + _sat("skor SABİT %100 (makro KAPALI)", m_sabit))
    print(f"{'':>5} " + _sat("QQQ al-tut", bq))
    print(f"{'':>5} " + _sat("TQQQ al-tut", bt))

    print(f"\nDAĞILIM ({len(df)} kombinasyon)")
    for kol, ad in (("sharpe", "Sharpe"), ("roi", "ROI %"), ("cagr_dd", "CAGR/DD"),
                    ("maxdd", "MaxDD %")):
        q = df[kol].describe(percentiles=[.25, .5, .75])
        print(f"   {ad:9s} min {q['min']:>10.2f} · %25 {q['25%']:>10.2f} · medyan "
              f"{q['50%']:>10.2f} · %75 {q['75%']:>10.2f} · maks {q['max']:>10.2f}")
    ust = float((df["sharpe"] > m_sabit["sharpe"]).mean() * 100)
    print(f"   Makro KAPALI tabanının (Sharpe {m_sabit['sharpe']:.2f}) üstünde: %{ust:.0f}")

    print(f"\nDAYANIKLILIK — ilk {derin} aday (4 pencere + 5 jitter)")
    print(f"{'#':>5} {'kombinasyon':<56s} {'pencere':>9s} {'jitter':>9s}   (QQQ / TQQQ geçilen)")
    print("-" * 116)
    derin_sonuc = []
    for _i, r in df.head(derin).iterrows():
        pen, jit = dayaniklilik(qqq, tqqq, flags, tuple(r["combo"]))
        pq = sum(x["qqq_gecti"] for x in pen); pt = sum(x["tqqq_gecti"] for x in pen)
        jq = sum(x["qqq_gecti"] for x in jit); jt = sum(x["tqqq_gecti"] for x in jit)
        print(f"{r['sira']:>5} {r['ad']:<56s} {pq}/{len(pen)}·{pt}/{len(pen):<3d} "
              f"{jq}/{len(jit)}·{jt}/{len(jit)}")
        derin_sonuc.append({"combo": list(r["combo"]), "pencere": pen, "jitter": jit})

    kaz = tuple(df.iloc[0]["combo"])
    kk = kafa_kafaya(qqq, tqqq, flags, kaz, CEKIRDEK) if cek_var else []
    if kk:
        onde = sum(1 for x in kk if x["fark"] > 0)
        print(f"\nKAFA KAFAYA — 1. sıradaki vs canlı 5'li (Sharpe)")
        print(f"   {'dilim':18s} {'kazanan':>8s} {'canlı':>8s} {'fark':>8s}")
        for x in kk:
            print(f"   {x['dilim']:18s} {x['a']:>8.2f} {x['b']:>8.2f} {x['fark']:>+8.3f}")
        print(f"   → 1. sıradaki, {onde}/{len(kk)} dilimde önde")
    else:
        onde = 0

    print(f"\nYÜRÜ-İLERİ SINAVI (bölünme {bol}) — {n} kombinasyon iki kez…")
    wf = yuru_ileri(qqq, tqqq, flags, k=k, bol=bol)
    print(f"   iç ↔ dış örneklem Sharpe korelasyonu: Pearson {wf['pearson']:+.3f} · "
          f"Spearman {wf['spearman']:+.3f}")
    print(f"   iç örneklemin şampiyonu : {wf['sampiyon']}")
    print(f"      dış örneklem sırası  : {wf['sampiyon_dis_sira']}/{wf['n']} "
          f"(Sharpe {wf['sampiyon_dis']:.2f})")
    print(f"   dış örneklem medyanı    : {wf['dis_medyan']:.2f} · en iyi {wf['dis_en_iyi']:.2f}")

    st = sans_testi(wf["tablo"])
    print(f"\nŞANS TESTİ — kaç aday HER İKİ yarıda da üst dilimde")
    for x in st:
        print(f"   üst %{x['dilim']*100:>4.0f}: şansla beklenen {x['beklenen']:>7.1f} · "
              f"gerçek {x['gercek']:>5d}   "
              f"{'ŞANSTAN FAZLA' if x['sanstan_fazla'] else 'şansla uyumlu'}")

    kom = komsu_kararliligi(qqq, tqqq, flags, kaz)
    print(f"\nKOMŞU KARARLILIĞI — kazananın tek seri değiştirilmiş {kom['n']} komşusu")
    print(f"   tepe {kom['tepe']:.2f} · komşu medyanı {kom['medyan']:.2f} "
          f"(fark {kom['fark_medyan']:+.2f}) · en iyi komşu {kom['en_iyi']:.2f} · "
          f"en kötü {kom['en_kotu']:.2f}")
    print(f"   tepeyi geçen komşu: {kom['gecen']}/{kom['n']}")
    for x in kom["en_kotu_3"]:
        print(f"      {x['cikan']} → {x['giren']:10s} Sharpe {x['sharpe']:.2f} "
              f"({x['sharpe']-kom['tepe']:+.2f})")

    # HÜKÜM: yalnız TETİKLENEN gerekçeler yazılır (eskiden hepsi basılıyordu ve
    # 'yalnız 8/9 dilimde geçiyor' gibi kendi kendini çürüten satırlar çıkıyordu)
    gerekce = []
    if abs(wf["spearman"]) < 0.25:
        gerekce.append(f"iç/dış sıralama devretmiyor (Spearman {wf['spearman']:+.3f})")
    if wf["sampiyon_dis_sira"] > wf["n"] * 0.33:
        gerekce.append(f"iç örneklemin şampiyonu dışta {wf['sampiyon_dis_sira']}/{wf['n']}. sırada")
    if kk and onde <= len(kk) / 2:
        gerekce.append(f"1. sıradaki, canlı seti yalnız {onde}/{len(kk)} dilimde geçiyor")
    if not any(x["sanstan_fazla"] for x in st):
        gerekce.append(f"iki yarıda da güçlü aday sayısı şansla uyumlu "
                       f"(üst %1: beklenen {st[0]['beklenen']:.1f}, gerçek {st[0]['gercek']})")
    if kom["fark_medyan"] > 0.10 and kom["gecen"] == 0:
        gerekce.append(f"YALITILMIŞ TEPE: {kom['n']} komşunun hiçbiri tepeye ulaşamıyor "
                       f"(medyan {kom['medyan']:.2f} vs tepe {kom['tepe']:.2f})")
    gurultu = len(gerekce) > 0
    print("\n" + "=" * 116)
    print(f"KAZANAN {k}'Lİ SET: {df.iloc[0]['ad']}")
    print(f"   ROI {df.iloc[0]['roi']:.1f}% · CAGR {df.iloc[0]['cagr']:.1f}% · "
          f"MaxDD {df.iloc[0]['maxdd']:.1f}% · Sharpe {df.iloc[0]['sharpe']:.2f} · "
          f"CAGR/DD {df.iloc[0]['cagr_dd']:.2f} · {int(df.iloc[0]['islem'])} işlem")
    print("-" * 116)
    if gurultu:
        print(f"HÜKÜM: KABUL EDİLMEZ — {len(gerekce)} gerekçe:")
        for x in gerekce:
            print(f"  · {x}")
        print(f"  (bağlam: {n} adaydan en iyisini seçmek {n} kez zar atıp en yükseğini almaktır)")
        print("  → canlı set korunmalı; sonuç kayıt olarak saklanır.")
    else:
        print("HÜKÜM: aday BÜTÜN sınavları geçti — sıralama devrediyor, komşuları")
        print("  destekliyor, iki yarıda da güçlü ve bu şansla açıklanamıyor.")
        print("  Canlıya almadan önce yeni veriyle bir kez daha sınanmalı.")
    print("=" * 116)

    oj, oc = OUT_JSON.format(k=k), OUT_CSV.format(k=k)
    os.makedirs(os.path.dirname(oj), exist_ok=True)
    df.drop(columns=["combo"]).to_csv(oc, index=False)
    with open(oj, "w") as fh:
        json.dump({"k": k, "rank": rank, "n": int(n), "benzersiz": int(benzersiz),
                   "kazanan": df.iloc[0]["ad"],
                   "sonuclar": df.drop(columns=["combo"]).head(200).to_dict("records"),
                   "taban": {"sabit_skor": m_sabit, "qqq": bq, "tqqq": bt},
                   "dayaniklilik": derin_sonuc, "kafa_kafaya": kk,
                   "yuru_ileri": {x: y for x, y in wf.items() if x != "tablo"},
                   "hukum": "gurultu" if gurultu else "dayanikli",
                   "gerekceler": gerekce, "sans_testi": st,
                   "komsu": {x: y for x, y in kom.items() if x != "en_kotu_3"}},
                  fh, ensure_ascii=False, indent=1, default=str)
    print(f"\n→ {oc}\n→ {oj}")
    return df


def main():
    ap = argparse.ArgumentParser(description="18 serilik havuzda makro alt-küme araması")
    ap.add_argument("--k", default="5",
                    help="alt küme boyutu; virgülle birden çok olabilir (örn. 4,5,6)")
    ap.add_argument("--rank", default="sharpe",
                    choices=["sharpe", "return", "cagr_dd", "cagr"])
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--derin", type=int, default=5)
    ap.add_argument("--bol", default="2018-06-30")
    ap.add_argument("--kapi", type=int, default=25,
                    help="eşdeğerlik kapısında kaç rastgele kombinasyon sınansın")
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args()
    for k in [int(x) for x in str(a.k).split(",")]:
        rapor(k=k, rank=a.rank, top=a.top, derin=a.derin, bol=a.bol,
              force=a.refresh, kapi=a.kapi)


if __name__ == "__main__":
    main()
