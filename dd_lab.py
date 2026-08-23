"""dd_lab.py — TQQQ rejim stratejisinde MAKS DRAWDOWN'a çözüm arayışı.

TEŞHİS (ölçüldü, varsayılmadı)
------------------------------
Çukur tek bir olay değil, YAPISAL. Canlı sette %40'ı aşan BEŞ çukur var:

    −56,7%  2021-11 → 2022-06  (144 bar)  QQQ −32,8%  · skor ≥%50 gün %77
    −53,8%  2024-12 → 2025-04  ( 85 bar)  QQQ −19,5%  · skor ≥%50 gün %100
    −52,8%  2018-08 → 2018-12  ( 81 bar)  QQQ −23,2%  · skor ≥%50 gün %100
    −45,7%  2010-04 → 2010-09  ( 95 bar)  QQQ  −9,5%  · skor ≥%50 gün %64
    −40,6%  2020-02 → 2020-03  ( 23 bar)  QQQ −28,0%  · skor ≥%50 gün %100

Kök neden: QQQ'daki her %18-20 düzeltme 3× kaldıraçta ~%50 çukur demek. Üç
olayda rejim skoru çukur boyunca günlerin **%100'ünde** ≥%50 kaldı — çünkü makro
seriler AYLIK ve üstüne 1 ay yayın gecikmesi var. Aylık veri 2-4 aylık bir
düzeltmeye yetişemez. **Makro filtre bu sorunu yapısal olarak çözemez;
gereken şey fiyat-temelli, günler içinde tepki veren bir katman.**

DENENEN KORUMALAR
-----------------
  ema_tqqq_N : TQQQ, kendi EMA(N)'inin altına KAPANIRSA çık
  ema_qqq_N  : QQQ,  kendi EMA(N)'inin altına KAPANIRSA çık
  trail_P    : pozisyon zirvesinden %P geri çekilirse çık
  vol_P      : 20 günlük gerçekleşen oynaklık %P'yi aşarsa çık

KURULMA ŞARTI (Sarkaç-14'ten devralınan ders): dip alımında fiyat zaten
EMA'ların ALTINDADIR. Kurulma şartı olmasa stop ertesi bar tetiklenir ve yöntem
hiç pozisyon taşıyamaz. Bu yüzden EMA stopu, fiyat EMA'nın ÜSTÜNE kapanana
kadar PASİFTİR.

YENİDEN GİRİŞ: koruma tetiklendikten sonra, fiyat ilgili EMA'nın üstüne
kapanana kadar yeni giriş YOK. Yoksa sistem stop'un ertesi günü geri girer.

KONTROL KOLU — EN ÖNEMLİ KISIM
------------------------------
Her drawdown azaltma iddiası "daha az tut" ile kıyaslanmalıdır. Sermayenin
%X'iyle girmek de çukuru düşürür ve HİÇBİR ZEKÂ İÇERMEZ. Bir koruma ancak
aynı çukuru veren sabit-oran kolundan DAHA İYİ getiri veriyorsa bir şey
katmıştır. Kod bu kolu (`sabit_X`) her koşuda basar ve karşılaştırır.

Strateji kurallarına dokunulmaz: koruma katmanı OPSİYONELDİR, kapalıyken
sonuç `tqqq_rejim.backtest` ile birebir aynıdır (koşuda doğrulanır).
"""
from __future__ import annotations

import argparse
import itertools
import json
import os

import numpy as np
import pandas as pd

import tqqq_rejim as tr
import makro_grid18 as g

OUT_JSON = "/home/gokhan/swing2_out/dd_lab.json"


class Sabitler(g.Sabitler):
    """g.Sabitler + koruma katmanının ihtiyaç duyduğu diziler."""

    def __init__(self, qqq, tqqq, start=None, end=None, ema_lens=(), vol_win=20):
        super().__init__(qqq, tqqq, start, end)
        self.tq = tqqq.reindex(self.cal).to_numpy(float)
        self.qq = qqq.reindex(self.cal).to_numpy(float)
        # EMA'lar TAM seride hesaplanıp pencereye kırpılır → pencere başında ısınmış
        self.ema_tq = {n: tr.ema(tqqq, n).reindex(self.cal).to_numpy(float) for n in ema_lens}
        self.ema_qq = {n: tr.ema(qqq, n).reindex(self.cal).to_numpy(float) for n in ema_lens}
        rt = np.diff(np.log(tqqq.reindex(self.cal).to_numpy(float)), prepend=np.nan)
        self.vol = (pd.Series(rt).rolling(vol_win).std().to_numpy() * np.sqrt(252) * 100)


def kosu(S: Sabitler, score: np.ndarray, koruma="yok", param=0.0, boyut=1.0,
         vol_hedef=0.0, gunluk_dengele=False, bant=0.20,
         taban=0.0, dip_tam=False,
         capital=tr.INITIAL_CAPITAL):
    """Rejim kuralları + opsiyonel koruma katmanı.

    koruma="yok" ve boyut=1.0 iken davranış tqqq_rejim.backtest ile BİREBİR aynıdır.

    boyut < 1.0: sermayenin yalnız o oranı pozisyona girer, kalanı nakitte durur
    (KONTROL KOLU — 'daha az tut' zekâ içermeyen çukur azaltma yoludur).

    vol_hedef > 0: OYNAKLIK HEDEFLEME. Pozisyon oranı = min(1, hedef/gerçekleşen).
    Oynaklık yükseldikçe pozisyon kendiliğinden küçülür. Eşik uydurmaz, sürekli
    bir fonksiyondur. `gunluk_dengele=True` ise her bar yeniden boyutlandırılır
    (oran `bant` kadar saparsa) — bu ŞARTNAMEYE EK BİR KURALDIR, açıkça
    işaretlenmiştir; False ise yalnız GİRİŞTE boyutlandırır (mevcut yapıya
    dokunmaz, yeniden dengeleme yoktur)."""
    # taban: oranın inebileceği en düşük seviye. Oynaklık hedeflemenin bilinen
    # kusuru, DİP alımlarını tam da en kârlı oldukları anda küçültmesidir —
    # dip girişleri tanımı gereği oynaklığın tepede olduğu günlerde olur.
    # `taban` bu ezilmeyi sınırlar, `dip_tam` ise dip girişlerini hiç küçültmez.
    def _oran(i, dip=False):
        if vol_hedef <= 0:
            return boyut
        if dip and dip_tam:
            return boyut
        v = S.vol[i]
        if not np.isfinite(v) or v <= 0:
            return boyut
        return boyut * max(taban, min(1.0, vol_hedef / v))
    s_buy, s_exit, s_dip, s_dipexit = g.skor_bayraklari(score)
    px, above, below, p_fin = S.px, S.above, S.below, S.p_fin
    r_dip, r_buy, r_exit = S.r_dip, S.r_buy, S.r_exit
    half_mult = 1 + tr.HALF_GAIN / 100.0
    loss_mult = 1 - tr.DIP_LOSS_STOP / 100.0

    # koruma dizileri
    if koruma.startswith("ema_tqqq"):
        ref, ema_ = S.tq, S.ema_tq[int(param)]
    elif koruma.startswith("ema_qqq"):
        ref, ema_ = S.qq, S.ema_qq[int(param)]
    else:
        ref = ema_ = None

    cash, shares = float(capital), 0.0
    e_px = 0.0; e_i = -1; kind_dip = False; half = False; rearm = False
    armed = False                 # EMA stopu kuruldu mu (fiyat EMA üstüne kapandı)
    kilit = False                 # koruma tetikledi → yeni giriş kilitli
    zirve = 0.0
    eq = np.empty(S.n); kar = []
    n_dip = n_half = n_stop = days_in = 0

    for i in range(S.n):
        p = px[i]
        was_flat = shares == 0.0

        # --- giriş kilidi: fiyat EMA üstüne kapanınca açılır ---
        if kilit and ema_ is not None:
            if np.isfinite(ema_[i]) and np.isfinite(ref[i]) and ref[i] > ema_[i]:
                kilit = False
        elif kilit:
            kilit = False          # EMA'sız korumalarda kilit tek bar sürer

        if shares > 0.0 and p_fin[i]:
            if kind_dip and above[i]:
                rearm = True
            if p > zirve:
                zirve = p
            if (not half) and p > e_px * half_mult:
                qty = shares * 0.5
                cash += qty * p; shares -= qty
                kar.append(qty * (p - e_px)); half = True; n_half += 1

            # --- KORUMA katmanı (rejim kurallarından ÖNCE bakılır) ---
            koru = False
            if ema_ is not None:
                if (not armed) and np.isfinite(ema_[i]) and np.isfinite(ref[i]) \
                        and ref[i] > ema_[i]:
                    armed = True                    # kurulma şartı
                if armed and np.isfinite(ema_[i]) and np.isfinite(ref[i]) \
                        and ref[i] < ema_[i]:
                    koru = True
            elif koruma == "trail" and zirve > 0 and p < zirve * (1 - param / 100.0):
                koru = True
            elif koruma == "vol" and np.isfinite(S.vol[i]) and S.vol[i] > param:
                koru = True

            cik = koru
            if not cik:
                if not kind_dip:
                    cik = s_exit[i] or below[i] or r_exit[i]
                else:
                    cik = (s_dipexit[i] or p < e_px * loss_mult
                           or ((i - e_i) >= tr.RECOVERY_DAYS and p < e_px)
                           or (rearm and below[i]))
            if cik:
                cash += shares * p
                kar.append(shares * (p - e_px))
                shares = 0.0; e_i = -1; half = False; rearm = False
                kind_dip = False; armed = False; zirve = 0.0
                if koru:
                    n_stop += 1; kilit = True

        if was_flat and shares == 0.0 and p_fin[i] and p > 0 and not kilit:
            gir = 0
            if r_dip[i] and s_dip[i]:
                gir = 2
            elif s_buy[i] and above[i] and r_buy[i]:
                gir = 1
            if gir:
                yatirim = cash * _oran(i, gir == 2)
                shares = yatirim / p; cash -= yatirim
                e_px = p; e_i = i; zirve = p
                kind_dip = (gir == 2); half = False
                rearm = bool(above[i]); armed = False
                n_dip += kind_dip

        # --- opsiyonel günlük oynaklık dengelemesi (ŞARTNAMEYE EK) ---
        if gunluk_dengele and shares > 0.0 and p_fin[i] and vol_hedef > 0:
            varlik = cash + shares * p
            hedef_pay = varlik * _oran(i, kind_dip) / p
            if hedef_pay > 0 and abs(hedef_pay - shares) / shares > bant:
                cash += (shares - hedef_pay) * p
                shares = hedef_pay

        if shares > 0.0:
            days_in += 1
        eq[i] = cash + shares * (p if p_fin[i] else 0.0)

    if shares > 0.0:
        kar.append(shares * (px[S.n - 1] - e_px))
    m = g.olcut(eq, np.array(kar), days_in / S.n, S.cal, capital)
    m.update({"dip": n_dip, "yarim": n_half, "koruma_cikis": n_stop})
    return m, eq


# =========================================================================
# VARYANTLAR
# =========================================================================
EMA_LENS = (5, 8, 10, 13, 21, 34, 50)
TRAIL = (15, 20, 25, 30, 40)
VOL = (55, 65, 75, 90)
BOYUT = (0.35, 0.5, 0.65, 0.8)          # KONTROL KOLU: sadece daha az tut


def varyantlar():
    v = [("yok", 0.0, 1.0, "KORUMA YOK (temel)")]
    for x in BOYUT:
        v.append(("yok", 0.0, x, f"KONTROL: sermayenin %{x*100:.0f}'i"))
    for n in EMA_LENS:
        v.append((f"ema_tqqq", n, 1.0, f"TQQQ EMA{n} altı kapanış"))
    for n in EMA_LENS:
        v.append((f"ema_qqq", n, 1.0, f"QQQ EMA{n} altı kapanış"))
    for p in TRAIL:
        v.append(("trail", p, 1.0, f"zirveden %{p} geri çekilme"))
    for p in VOL:
        v.append(("vol", p, 1.0, f"20g oynaklık > %{p}"))
    return v


def skor_serisi(setad):
    d = tr._data("fred", setad)
    q, tq = d["qqq"], d["tqqq"]
    cal = q.index.intersection(tq.index)
    reg = tr.regime_score(d["macro"], cal, table=tr.MACRO_SETS[setad])
    return q, tq, reg["score"]


WINS = g.WINS
JITTER = g.JITTER


def tara(setad="canli", top=10):
    q, tq, sc = skor_serisi(setad)
    S = Sabitler(q, tq, ema_lens=EMA_LENS)
    scn = sc.reindex(S.cal).to_numpy(float)

    # koruma kapalıyken referansla birebir mi
    m0, _ = kosu(S, scn)
    r = tr.backtest(q, tq, sc)
    mref = tr.stats(r["equity"], r["trades"], r["acik"], r["exposure"])
    for alan in ("son", "roi", "cagr", "maxdd", "sharpe"):
        d = abs(m0[alan] - mref[alan]) / max(1.0, abs(mref[alan]))
        if d > 1e-9:
            raise RuntimeError(f"KORUMA KAPALIYKEN SAPMA — {alan}: {m0[alan]} vs {mref[alan]}")
    print(f"   ✅ koruma kapalıyken referansla birebir (maks sapma < 1e-9)")

    rows = []
    for koruma, param, boyut, ad in varyantlar():
        m, _eq = kosu(S, scn, koruma, param, boyut)
        rows.append({"ad": ad, "koruma": koruma, "param": param, "boyut": boyut, **m})
    df = pd.DataFrame(rows)

    bq = tr.stats(tr.buy_hold(q, S.cal), [], exposure=1.0)
    bt = tr.stats(tr.buy_hold(tq, S.cal), [], exposure=1.0)
    return df, m0, bq, bt, (q, tq, sc, S, scn)


def _sat(ad, m, w=32):
    return (f"{ad:<{w}s} {m['roi']:>10.0f}% {m['cagr']:>7.1f}% {m['maxdd']:>8.1f}% "
            f"{m['sharpe']:>7.2f} {m['cagr_dd']:>8.2f} {m.get('piyasada',100):>7.0f}% "
            f"{m.get('islem',0):>6.0f}")


def rapor(setad="canli", top=12, derin=3):
    ad_set = {"canli": "🌐 Makro-5 (canlı)", "deney": "🔬 Deney-5"}[setad]
    print("=" * 112)
    print(f"MAKS DRAWDOWN ÇÖZÜM ARAYIŞI — {ad_set}")
    print("=" * 112)
    df, m0, bq, bt, ctx = tara(setad)
    q, tq, sc, S, scn = ctx

    bas = (f"{'varyant':<32s} {'ROI':>11s} {'CAGR':>7s} {'MaxDD':>8s} {'Sharpe':>7s} "
           f"{'CAGR/DD':>8s} {'piyasada':>8s} {'islem':>6s}")
    print("\nTEMEL VE KIYASLAR")
    print(bas); print("-" * 112)
    print(_sat("koruma yok (mevcut)", m0))
    print(_sat("QQQ al-tut", bq))
    print(_sat("TQQQ al-tut", bt))

    d2 = df.sort_values("cagr_dd", ascending=False)
    print(f"\nEN İYİ {top} — risk-ayarlı (CAGR/DD)")
    print(bas); print("-" * 112)
    for _i, r in d2.head(top).iterrows():
        print(_sat(r["ad"], r))

    print("\nKONTROL KOLU — 'sadece daha az tut' (zekâ içermez)")
    print(bas); print("-" * 112)
    for _i, r in df[df["ad"].str.startswith("KONTROL")].iterrows():
        print(_sat(r["ad"], r))

    # her koruma için: aynı çukuru veren kontrol kolundan iyi mi
    kont = df[df["ad"].str.startswith("KONTROL")].sort_values("maxdd")
    print("\nKONTROL SINAVI — her aday, KENDİ çukuruna denk 'daha az tut' kolundan iyi mi")
    print(f"   {'aday':<32s} {'MaxDD':>8s} {'CAGR':>7s}   {'denk kontrol':<24s} {'MaxDD':>8s} {'CAGR':>7s}   sonuc")
    print("-" * 112)
    gecen = []
    for _i, r in d2.head(top).iterrows():
        if r["ad"].startswith("KONTROL") or r["koruma"] == "yok":
            continue
        # çukuru en yakın olan kontrol kolu
        k = kont.iloc[(kont["maxdd"] - r["maxdd"]).abs().argsort().iloc[0]]
        ok = r["cagr"] > k["cagr"]
        gecen.append((r["ad"], bool(ok)))
        print(f"   {r['ad']:<32s} {r['maxdd']:>7.1f}% {r['cagr']:>6.1f}%   "
              f"{k['ad']:<24s} {k['maxdd']:>7.1f}% {k['cagr']:>6.1f}%   "
              f"{'✅ katkı var' if ok else '❌ katkı yok'}")

    # en iyi gerçek aday: kontrolü geçenler arasından
    adaylar = [a for a, ok in gecen if ok]
    if not adaylar:
        print("\n   → HİÇBİR koruma kendi çukuruna denk 'daha az tut' kolunu geçemedi.")
        return df
    en_iyi = d2[d2["ad"] == adaylar[0]].iloc[0]
    combo = (en_iyi["koruma"], en_iyi["param"])
    print(f"\nDAYANIKLILIK — {en_iyi['ad']}")
    print(f"   {'dilim':16s} {'CAGR':>7s} {'MaxDD':>8s} {'CAGR/DD':>8s} | "
          f"{'temel CAGR/DD':>13s} {'temel MaxDD':>11s}")
    for nm, a, b in [("tüm geçmiş", None, None)] + list(WINS):
        Sx = Sabitler(q, tq, a, b, ema_lens=EMA_LENS)
        scx = sc.reindex(Sx.cal).to_numpy(float)
        m, _ = kosu(Sx, scx, combo[0], combo[1])
        mb, _ = kosu(Sx, scx)
        print(f"   {nm:16s} {m['cagr']:>6.1f}% {m['maxdd']:>7.1f}% {m['cagr_dd']:>8.2f} | "
              f"{mb['cagr_dd']:>13.2f} {mb['maxdd']:>10.1f}%")
    print(f"   {'jitter':16s}")
    for st in JITTER:
        Sx = Sabitler(q, tq, st, None, ema_lens=EMA_LENS)
        scx = sc.reindex(Sx.cal).to_numpy(float)
        m, _ = kosu(Sx, scx, combo[0], combo[1])
        mb, _ = kosu(Sx, scx)
        print(f"   {'  '+st:16s} {m['cagr']:>6.1f}% {m['maxdd']:>7.1f}% {m['cagr_dd']:>8.2f} | "
              f"{mb['cagr_dd']:>13.2f} {mb['maxdd']:>10.1f}%")

    # komşu kararlılığı (EMA uzunluğu için)
    if combo[0].startswith("ema"):
        print(f"\n   KOMŞU KARARLILIĞI ({combo[0]} uzunlukları):")
        for n in EMA_LENS:
            m, _ = kosu(S, scn, combo[0], n)
            im = " ←seçilen" if n == combo[1] else ""
            print(f"      EMA{n:<3d} CAGR {m['cagr']:>6.1f}% · MaxDD {m['maxdd']:>7.1f}% · "
                  f"CAGR/DD {m['cagr_dd']:>5.2f}{im}")
    return df


def main():
    ap = argparse.ArgumentParser(description="MaxDD çözüm arayışı")
    ap.add_argument("--set", default="canli", choices=["canli", "deney", "ikisi"])
    ap.add_argument("--top", type=int, default=12)
    a = ap.parse_args()
    setler = ["canli", "deney"] if a.set == "ikisi" else [a.set]
    for s in setler:
        rapor(s, top=a.top)
        print()


if __name__ == "__main__":
    main()
