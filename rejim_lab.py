"""rejim_lab.py — 🧭 REJİM-5: QQQ rejim skoruyla TQQQ al-sat.

YÖNTEM (kullanıcı şartnamesi birebir)
------------------------------------
Sinyaller **QQQ** üzerinden üretilir, işlemler **TQQQ**'da yapılır.

GÖSTERGELER
  · QQQ kapanışı
  · QQQ EMA200
  · QQQ **haftalık** RSI(14)
  · **Rejim skoru** — 5 ekonomik/piyasa faktörü, EŞİT ağırlık, son 5 günün
    ortalamasıyla yumuşatılır.

KURALLAR
  1) NORMAL ALIM   : skor ≥ %50 VE QQQ > EMA200 VE haftalık RSI > 50
  2) DİP ALIMI     : haftalık RSI < 40 VE skor ≥ %20   (EMA200 şartı ARANMAZ)
  3) NORMAL ÇIKIŞ  : skor < %30  VEYA  QQQ < EMA200  VEYA  RSI < 45  → TAMAMI
  4) DİP ÇIKIŞI    : skor < %10  VEYA  zarar > %30  VEYA  60 günde toparlanma yok
                     EMA200 altı tek başına çıkış DEĞİL; QQQ EMA200'ü geri
                     aldığında EMA200 çıkış kuralı yeniden devreye girer.
  5) %100 KÂRDA    : pozisyon giriş fiyatının 2 katına ulaşınca %50 satılır,
                     pozisyon başına YALNIZ BİR KEZ; kalan yarı normal
                     kurallarla taşınır, yeniden dengeleme yok.
  7) HİSTEREZİS    : RSI giriş 50 / çıkış 45 · skor giriş %50 / çıkış %30.
                     Aradaki bantta sistem sürekli al-sat yapmaz.

ŞARTNAMEDE BOŞ BIRAKILAN İKİ YER (burada tanımlandı, ayarlanabilir)
-------------------------------------------------------------------
A) **5 faktörün kendisi.** Şartname "5 ekonomik/piyasa faktörü, eşit ağırlık"
   diyor ama faktörleri saymıyor. Seçim aşağıda (FACTORS); hepsi GÜNLÜK,
   yeniden-yayınlanmayan (restatement yok) ve fiyat-temelli:

     1. trend     : SPY > SMA200(SPY)                 — geniş piyasa trendi
     2. genişlik  : RSP/SPY > SMA50                   — katılım (eşit ağırlık
                                                        endeksin öndeliği)
     3. kredi     : HYG/IEF > SMA50                   — kredi iştahı
     4. oynaklık  : VIX < SMA50(VIX)                  — sakinlik rejimi
     5. iştah     : XLY/XLP > SMA50                   — döngüsel/savunmacı liderlik

   NEDEN MAKRO SERİ YOK: FMP planında `stable/treasury-rates` ve
   `stable/economic-indicators` uçları YALNIZ son ~3 ayı veriyor (ölçüldü:
   2008-2026 istendi, 62 satır döndü; economic-indicators boş liste). 2010'dan
   başlayan bir backtest bunlarla kurulamaz. Ayrıca işsizlik/enflasyon gibi
   seriler GECİKMELİ yayınlanır ve geriye dönük düzeltilir — tarihi seriyi
   olduğu gibi kullanmak look-ahead sokar. Fiyat serileri o günün kapanışında
   kesindir.

B) **"60 günde toparlanma olmaması".** Toparlanma = pozisyonun giriş fiyatının
   üstüne dönmesi. Yani: dip alımından `recovery_days` (60) işlem günü geçti VE
   fiyat hâlâ girişin altında → sat.

ZAMANLAMA / LOOK-AHEAD
----------------------
Her karar o barın KAPANIŞINDA bilinen veriyle verilir ve AYNI kapanıştan
doldurulur (Qulla-21 ve Sarkaç-14 ile aynı konvansiyon). Gelecek bar hiç
kullanılmaz. Haftalık RSI **gelişen haftalık bar** ile hesaplanır: içinde
bulunulan haftanın kapanışı = O GÜNKÜ kapanış. Bu look-ahead DEĞİLDİR (yalnız
bugüne kadarki veri), canlıda ekranda görülen değerin aynısıdır. Katı
karşılaştırma için `weekly_mode="closed"` (yalnız kapanmış hafta) da var.

CANLI SİSTEME DOKUNMAZ. Kendi verisini çeker, kendi cache'ini kullanır.
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, "/home/gokhan")
import veri as pu          # bu depoda indirme katmanı veri.py
from sarkac_lab import rma, rsi_tv, ema          # TradingView-birebir, testli

CACHE = "/home/gokhan/swing2_cache/rejim_data.pkl"
OUT_JSON = "/home/gokhan/swing2_out/rejim_results.json"

SIGNAL_SYM = "QQQ"
TRADE_SYM = "TQQQ"
DATA_START = "2005-01-01"
DATA_END = "2026-08-20"

# rejim faktörlerinin beslendiği semboller
FACTOR_SYMS = ["SPY", "RSP", "HYG", "IEF", "XLY", "XLP", "^VIX"]
ALL_SYMS = [SIGNAL_SYM, TRADE_SYM] + FACTOR_SYMS

COMMISSION = 1.0
ENTRY_SLIP_BPS = 8.0
EXIT_SLIP_BPS = 8.0
INITIAL_CAPITAL = 10_000.0

# ---- şartname varsayılanları -------------------------------------------
EMA_LEN = 200            # QQQ EMA200
WRSI_LEN = 14            # haftalık RSI(14)
RSI_BUY = 50.0           # normal giriş: RSI >
RSI_EXIT = 45.0          # normal çıkış: RSI <
RSI_DIP = 40.0           # dip giriş:    RSI <
SCORE_BUY = 50.0         # normal giriş: skor >=
SCORE_EXIT = 30.0        # normal çıkış: skor <
SCORE_DIP = 20.0         # dip giriş:    skor >=
SCORE_DIP_EXIT = 10.0    # dip çıkış:    skor <
DIP_LOSS_STOP = 30.0     # dip pozisyonunda zarar > %30 → çık
RECOVERY_DAYS = 60       # dip alımından sonra toparlanma penceresi (işlem günü)
HALF_GAIN = 100.0        # %100 kârda yarım satış
SMOOTH_DAYS = 5          # rejim skoru yumuşatma penceresi


# =========================================================================
# REJİM SKORU
# =========================================================================
def sma(x: pd.Series, n: int) -> pd.Series:
    return x.astype(float).rolling(n, min_periods=n).mean()


def _above_sma(x: pd.Series, n: int) -> pd.Series:
    """x > SMA_n(x) → 1.0/0.0; SMA tanımsızken NaN (fail-closed: bilinmiyor)."""
    m = sma(x, n)
    out = (x > m).astype(float)
    return out.where(m.notna() & x.notna())


def _below_sma(x: pd.Series, n: int) -> pd.Series:
    m = sma(x, n)
    out = (x < m).astype(float)
    return out.where(m.notna() & x.notna())


# Faktör tanımları: (anahtar, başlık, hesaplayıcı)
# Hepsi eşit ağırlıklı ve İKİLİ (0/1) — beşi de sağlanırsa ham skor %100.
FACTORS = [
    ("trend",    "SPY > SMA200",   lambda P: _above_sma(P["SPY"], 200)),
    ("genislik", "RSP/SPY > SMA50", lambda P: _above_sma(P["RSP"] / P["SPY"], 50)),
    ("kredi",    "HYG/IEF > SMA50", lambda P: _above_sma(P["HYG"] / P["IEF"], 50)),
    ("oynaklik", "VIX < SMA50",    lambda P: _below_sma(P["^VIX"], 50)),
    ("istah",    "XLY/XLP > SMA50", lambda P: _above_sma(P["XLY"] / P["XLP"], 50)),
]


def regime_frame(data: dict, smooth=SMOOTH_DAYS, factors=None) -> pd.DataFrame:
    """Günlük rejim tablosu: her faktör + ham skor + yumuşatılmış skor.

    Faktörler TAM geçmiş üzerinde hesaplanır (pencereye kırpılmadan) → test
    penceresinin ilk gününde SMA200 ısınmış gelir. Fiyatlar birleşik takvime
    ffill ile hizalanır; ffill GEÇMİŞİ taşır, gelecek sızdırmaz."""
    facs = FACTORS if factors is None else factors
    idx = None
    for s in FACTOR_SYMS:
        i = data[s].index
        idx = i if idx is None else idx.union(i)
    P = {s: data[s]["Close"].astype(float).reindex(idx).ffill() for s in FACTOR_SYMS}

    cols = {}
    for key, _title, fn in facs:
        cols[key] = fn(P)
    df = pd.DataFrame(cols, index=idx)

    # Bir faktör bile bilinmiyorsa skor BİLİNMİYOR (NaN). Eksik faktörü 0
    # saymak "rejim kötü" demek olurdu — veri yokluğu sinyal değildir.
    raw = df.sum(axis=1, skipna=False) * (100.0 / max(1, len(facs)))
    df["raw"] = raw
    df["score"] = raw.rolling(int(smooth), min_periods=int(smooth)).mean()
    return df


# =========================================================================
# HAFTALIK RSI (günlük seriye yayılmış)
# =========================================================================
def weekly_rsi_daily(close_d: pd.Series, n=WRSI_LEN, mode="developing",
                     rule="W-FRI") -> pd.Series:
    """QQQ haftalık RSI(n), her GÜNLÜK bar için değeri verilmiş hâlde.

    mode="developing" (varsayılan): içinde bulunulan haftanın kapanışı = O GÜNKÜ
        kapanış. Wilder özyinelemesi kapanmış son haftadan devam ettirilir:
            up_t = a·max(Δ,0) + (1−a)·up[son kapanmış hafta]
        Δ = bugünkü kapanış − son kapanmış haftanın kapanışı.
        Hafta içinde değer değişir (TradingView'de canlı görülen davranış) ama
        HER AN yalnız o ana kadarki veriyi kullanır → look-ahead yok.
        Haftanın son işlem gününde değer, o haftanın kapanmış RSI'ıyla eşittir.

    mode="closed": yalnız SON KAPANMIŞ haftanın RSI'ı (hafta içinde sabit).
        Daha yavaş ama hiç "repaint" etmez; kıyas için."""
    close_d = close_d.astype(float).dropna()
    wk = close_d.resample(rule).last().dropna()
    if len(wk) < n + 2:
        return pd.Series(np.nan, index=close_d.index)

    d = wk.diff()
    up = rma(d.clip(lower=0.0), n)
    dn = rma((-d).clip(lower=0.0), n)

    # her günlük bar için "kendi haftasından ÖNCE kapanmış son hafta"nın konumu
    dp = pd.PeriodIndex(close_d.index, freq=rule).asi8
    wp = pd.PeriodIndex(wk.index, freq=rule).asi8
    k = np.searchsorted(wp, dp, side="left") - 1        # wp[k] < dp  (kesin önce)

    pu_ = up.to_numpy(); pd_ = dn.to_numpy(); pc_ = wk.to_numpy()
    ok = k >= 0
    prev_up = np.where(ok, pu_[np.clip(k, 0, None)], np.nan)
    prev_dn = np.where(ok, pd_[np.clip(k, 0, None)], np.nan)
    prev_cl = np.where(ok, pc_[np.clip(k, 0, None)], np.nan)

    if mode == "closed":
        rs = prev_up / np.where(prev_dn == 0, np.nan, prev_dn)
        out = 100.0 - 100.0 / (1.0 + rs)
        out = np.where((prev_dn == 0) & (prev_up > 0), 100.0, out)
        return pd.Series(out, index=close_d.index)

    a = 1.0 / n
    chg = close_d.to_numpy() - prev_cl
    up_t = a * np.clip(chg, 0, None) + (1 - a) * prev_up
    dn_t = a * np.clip(-chg, 0, None) + (1 - a) * prev_dn
    rs = up_t / np.where(dn_t == 0, np.nan, dn_t)
    out = 100.0 - 100.0 / (1.0 + rs)
    out = np.where((dn_t == 0) & (up_t > 0), 100.0, out)
    return pd.Series(out, index=close_d.index)


# =========================================================================
# VERİ
# =========================================================================
def load_data(force=False):
    """QQQ + TQQQ + 5 faktör sembolü. Kendi cache'i; canlı depoya dokunmaz."""
    if os.path.exists(CACHE) and not force:
        with open(CACHE, "rb") as fh:
            d = pickle.load(fh)
        if all(s in d for s in ALL_SYMS):
            return d
    key = pu._key()
    lim = pu.RateLimiter(rpm=120)
    out = {}
    for sym in ALL_SYMS:
        tag, df = pu._download_one(sym, key, DATA_START, DATA_END,
                                   keep_floor=0.0, limiter=lim)
        # FAIL-CLOSED: eksik faktör sessizce atlanmaz — rejim skoru yanlış
        # hesaplanacağından koşu durur.
        if df is None or len(df) < 500:
            raise SystemExit(f"{sym} indirilemedi ({tag}) — rejim skoru eksik kalırdı")
        out[sym] = df.astype(float)
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    with open(CACHE, "wb") as fh:
        pickle.dump(out, fh, protocol=4)
    return out


# =========================================================================
# BACKTEST
# =========================================================================
def backtest(data, start=None, end=None,
             ema_len=EMA_LEN, wrsi_len=WRSI_LEN, weekly_mode="developing",
             rsi_buy=RSI_BUY, rsi_exit=RSI_EXIT, rsi_dip=RSI_DIP,
             score_buy=SCORE_BUY, score_exit=SCORE_EXIT,
             score_dip=SCORE_DIP, score_dip_exit=SCORE_DIP_EXIT,
             dip_loss_stop=DIP_LOSS_STOP, recovery_days=RECOVERY_DAYS,
             half_gain=HALF_GAIN, smooth=SMOOTH_DAYS, dip_promote=False,
             allow_dip=True, factors=None,
             capital=INITIAL_CAPITAL, commission=COMMISSION,
             entry_bps=ENTRY_SLIP_BPS, exit_bps=EXIT_SLIP_BPS):
    """Şartnamedeki durum makinesini yürütür. Karar ve dolum aynı kapanışta."""
    q = data[SIGNAL_SYM]["Close"].astype(float)
    t = data[TRADE_SYM]

    reg = regime_frame(data, smooth=smooth, factors=factors)
    qema = ema(q, int(ema_len))
    wrsi = weekly_rsi_daily(q, int(wrsi_len), mode=weekly_mode)

    cal = q.index.intersection(t.index)
    if start:
        cal = cal[cal >= pd.Timestamp(start)]
    if end:
        cal = cal[cal <= pd.Timestamp(end)]
    if len(cal) < 30:
        raise SystemExit("pencere çok kısa")

    px = t["Close"].reindex(cal)
    qw = q.reindex(cal)
    ew = qema.reindex(cal)
    rw = wrsi.reindex(cal)
    sw = reg["score"].reindex(cal)

    cash = float(capital)
    shares = 0.0
    trades, eq = [], []
    pos = None                      # açık pozisyonun durumu
    days_in = 0
    loc = {d: i for i, d in enumerate(cal)}

    def _sell(d, p, frac, why):
        """Pozisyonun `frac` kadarını sat, deftere yaz."""
        nonlocal cash, shares
        qty = shares if frac >= 1.0 else shares * frac
        fill = p * (1 - exit_bps / 1e4)
        proceeds = qty * fill - commission
        cash += proceeds
        shares -= qty
        trades.append({
            "in": str(pos["dt"].date()), "out": str(d.date()),
            "entry": round(pos["px"], 4), "exit": round(fill, 4),
            "bars": int(loc[d] - loc[pos["dt"]]),
            "pnl": round(proceeds - qty * pos["px"], 2),
            "pct": round((fill / pos["px"] - 1) * 100, 2),
            "kind": pos["kind"], "why": why,
            "score_in": pos["score_in"], "rsi_in": pos["rsi_in"],
            "score_out": (round(float(sw.loc[d]), 1)
                          if np.isfinite(sw.loc[d]) else None),
            "rsi_out": (round(float(rw.loc[d]), 1)
                        if np.isfinite(rw.loc[d]) else None),
            "frac": round(frac, 3),
        })

    buys, sells, halves = [], [], []       # grafik işaretleri (tarih listesi)
    kinds = {}

    for d in cal:
        p = float(px.loc[d])
        if not np.isfinite(p) or p <= 0:
            eq.append((d, cash + shares * (pos["last"] if pos else 0.0)))
            continue

        s = float(sw.loc[d]) if np.isfinite(sw.loc[d]) else np.nan
        r = float(rw.loc[d]) if np.isfinite(rw.loc[d]) else np.nan
        qc = float(qw.loc[d]) if np.isfinite(qw.loc[d]) else np.nan
        qe = float(ew.loc[d]) if np.isfinite(ew.loc[d]) else np.nan
        above = np.isfinite(qc) and np.isfinite(qe) and qc > qe
        below = np.isfinite(qc) and np.isfinite(qe) and qc < qe

        if shares > 0.0:
            pos["last"] = p
            # ---- dip pozisyonunda EMA200 kuralının yeniden kurulması --------
            if pos["kind"] == "dip" and above:
                pos["ema_rearmed"] = True
                if dip_promote:
                    pos["kind"] = "normal"

            # ---- 5) %100 kârda yarım satış (pozisyon başına bir kez) --------
            if (not pos["half"]) and half_gain > 0 and p >= pos["px"] * (1 + half_gain / 100.0):
                _sell(d, p, 0.5, f"+%{int(half_gain)} yarım")
                pos["half"] = True
                halves.append(d)

            # ---- çıkış şartları --------------------------------------------
            why = None
            held = loc[d] - loc[pos["dt"]]
            if pos["kind"] == "normal":
                if np.isfinite(s) and s < score_exit:
                    why = f"skor<%{int(score_exit)}"
                elif below:
                    why = f"QQQ<EMA{int(ema_len)}"
                elif np.isfinite(r) and r < rsi_exit:
                    why = f"hRSI<{int(rsi_exit)}"
            else:  # dip
                if np.isfinite(s) and s < score_dip_exit:
                    why = f"skor<%{int(score_dip_exit)}"
                elif p <= pos["px"] * (1 - dip_loss_stop / 100.0):
                    why = f"zarar>%{int(dip_loss_stop)}"
                elif held >= recovery_days and p < pos["px"]:
                    why = f"{int(recovery_days)}g toparlanma yok"
                elif pos["ema_rearmed"] and below:
                    why = f"QQQ<EMA{int(ema_len)} (yeniden aktif)"

            if why and shares > 0.0:
                _sell(d, p, 1.0, why)
                sells.append(d)
                pos = None
                shares = 0.0

        elif shares == 0.0:
            # ---- giriş: önce DİP, sonra NORMAL (şartnamedeki sıra) ----------
            kind = None
            if allow_dip and np.isfinite(r) and np.isfinite(s) \
                    and r < rsi_dip and s >= score_dip:
                kind = "dip"
            elif np.isfinite(s) and np.isfinite(r) and s >= score_buy \
                    and above and r > rsi_buy:
                kind = "normal"
            if kind:
                fill = p * (1 + entry_bps / 1e4)
                shares = max(0.0, (cash - commission) / fill)
                cash -= shares * fill + commission
                pos = {"px": fill, "dt": d, "kind": kind, "half": False,
                       "ema_rearmed": bool(above), "last": p,
                       "score_in": round(s, 1), "rsi_in": round(r, 1)}
                buys.append(d)
                kinds[str(d.date())] = kind

        if shares > 0.0:
            days_in += 1
        eq.append((d, cash + shares * p))

    open_trade = None
    if shares > 0.0:
        d = cal[-1]
        p = float(px.loc[d])
        open_trade = {"in": str(pos["dt"].date()), "out": f"AÇIK ({d.date()})",
                      "entry": round(pos["px"], 4), "exit": round(p, 4),
                      "bars": int(loc[d] - loc[pos["dt"]]),
                      "pnl": round(shares * p - shares * pos["px"], 2),
                      "pct": round((p / pos["px"] - 1) * 100, 2),
                      "kind": pos["kind"], "why": "AÇIK",
                      "score_in": pos["score_in"], "rsi_in": pos["rsi_in"],
                      "score_out": (round(float(sw.loc[d]), 1)
                                    if np.isfinite(sw.loc[d]) else None),
                      "rsi_out": (round(float(rw.loc[d]), 1)
                                  if np.isfinite(rw.loc[d]) else None),
                      "frac": 1.0}

    equity = pd.Series(dict(eq)).sort_index()
    return {"equity": equity, "trades": trades, "open": open_trade,
            "exposure": days_in / max(1, len(cal)), "calendar": cal,
            "score": sw, "wrsi": rw, "qqq": qw, "ema": ew, "regime": reg,
            "tqqq": px,
            "buys": buys, "sells": sells, "halves": halves, "kinds": kinds}


# =========================================================================
# METRİKLER (Sarkaç ile aynı sözleşme)
# =========================================================================
def buy_hold(price: pd.Series, cal, capital=INITIAL_CAPITAL,
             commission=COMMISSION, slip_bps=ENTRY_SLIP_BPS):
    p = price.reindex(cal).dropna()
    if len(p) < 2:
        return None
    fill = float(p.iloc[0]) * (1 + slip_bps / 1e4)
    sh = (capital - commission) / fill
    return (sh * p).reindex(cal).ffill()


def metrics(equity: pd.Series, trades, exposure, capital=INITIAL_CAPITAL, open_trade=None):
    eq = equity.dropna()
    if len(eq) < 2:
        return {}
    roi = (float(eq.iloc[-1]) / capital - 1) * 100
    dd = float(((eq / eq.cummax() - 1) * 100).min())
    yrs = max((eq.index[-1] - eq.index[0]).days / 365.25, 1e-9)
    cagr = ((float(eq.iloc[-1]) / capital) ** (1 / yrs) - 1) * 100
    allt = list(trades) + ([open_trade] if open_trade else [])
    wins = [x for x in allt if x["pnl"] > 0]
    loss = [x for x in allt if x["pnl"] <= 0]
    gp = sum(x["pnl"] for x in wins)
    gl = abs(sum(x["pnl"] for x in loss))
    r = eq.pct_change().dropna()
    sharpe = float(r.mean() / r.std() * np.sqrt(252)) if r.std() > 0 else 0.0
    return {
        "roi": round(roi, 1), "cagr": round(cagr, 1), "max_dd": round(dd, 1),
        "calmar": round(roi / abs(dd), 2) if dd else 0.0,
        "cagr_dd": round(cagr / abs(dd), 2) if dd else 0.0,
        "sharpe": round(sharpe, 2),
        "trades": len(allt), "kapali": len(trades),
        "win_rate": round(100 * len(wins) / max(1, len(allt)), 1),
        # zarar yoksa PF sonsuzdur; JSON'da Infinity YOKTUR → None
        "profit_factor": round(gp / gl, 2) if gl else None,
        "exposure": round(100 * exposure, 1),
        "avg_bars": round(float(np.mean([x["bars"] for x in allt])), 0) if allt else 0,
        "best": round(max((x["pct"] for x in allt), default=0.0), 1),
        "worst": round(min((x["pct"] for x in allt), default=0.0), 1),
        "son_equity": round(float(eq.iloc[-1]), 0),
        "n_dip": len([x for x in allt if x.get("kind") == "dip"]),
        "n_half": len([x for x in allt if (x.get("frac") or 1.0) < 1.0]),
    }


def bh_metrics(curve: pd.Series, capital=INITIAL_CAPITAL):
    if curve is None:
        return {}
    eq = curve.dropna()
    roi = (float(eq.iloc[-1]) / capital - 1) * 100
    dd = float(((eq / eq.cummax() - 1) * 100).min())
    yrs = max((eq.index[-1] - eq.index[0]).days / 365.25, 1e-9)
    cagr = ((float(eq.iloc[-1]) / capital) ** (1 / yrs) - 1) * 100
    r = eq.pct_change().dropna()
    return {"roi": round(roi, 1), "cagr": round(cagr, 1), "max_dd": round(dd, 1),
            "calmar": round(roi / abs(dd), 2) if dd else 0.0,
            "cagr_dd": round(cagr / abs(dd), 2) if dd else 0.0,
            "sharpe": round(float(r.mean() / r.std() * np.sqrt(252)), 2) if r.std() > 0 else 0.0,
            "exposure": 100.0, "trades": 1, "son_equity": round(float(eq.iloc[-1]), 0)}


# =========================================================================
# RAPOR (CLI)
# =========================================================================
WINS = [
    ("tüm geçmiş", None, None),
    ("2010-2015", "2010-02-11", "2015-12-31"),
    ("2016-2019", "2016-01-01", "2019-12-31"),
    ("2020-2022", "2020-01-01", "2022-12-31"),
    ("2023-bugün", "2023-01-01", None),
]


def run_one(data, **kw):
    r = backtest(data, **kw)
    m = metrics(r["equity"], r["trades"], r["exposure"],
                capital=kw.get("capital", INITIAL_CAPITAL), open_trade=r["open"])
    return r, m


def line(w=112):
    print("-" * w)


def report(data, out_json=OUT_JSON):
    q = data[SIGNAL_SYM]["Close"]
    res = {"meta": {"signal": SIGNAL_SYM, "trade": TRADE_SYM,
                    "factors": [(k, t) for k, t, _ in FACTORS],
                    "commission": COMMISSION, "entry_bps": ENTRY_SLIP_BPS,
                    "exit_bps": EXIT_SLIP_BPS, "capital": INITIAL_CAPITAL}}

    print("=" * 112)
    print("🧭 REJİM-5 — QQQ rejim skoruyla TQQQ al-sat")
    print("=" * 112)
    print("Faktörler (eşit ağırlık, %d gün yumuşatma):" % SMOOTH_DAYS)
    for k, t, _ in FACTORS:
        print(f"   · {k:9s} {t}")
    print()

    r, m = run_one(data)
    cal = r["calendar"]
    bench = buy_hold(q, cal)
    bm = bh_metrics(bench)
    tq = buy_hold(data[TRADE_SYM]["Close"], cal)
    tm = bh_metrics(tq)

    hdr = f"{'':22s} {'ROI':>10s} {'CAGR':>7s} {'MaxDD':>8s} {'CAGR/DD':>8s} {'Sharpe':>7s} {'islem':>6s} {'isabet':>7s} {'piyasada':>9s}"
    print(hdr); line()
    def row(nm, x):
        print(f"{nm:22s} {x.get('roi',0):>9.1f}% {x.get('cagr',0):>6.1f}% "
              f"{x.get('max_dd',0):>7.1f}% {x.get('cagr_dd',0):>8.2f} {x.get('sharpe',0):>7.2f} "
              f"{x.get('trades',0):>6d} {x.get('win_rate','—') if 'win_rate' in x else '—':>7} "
              f"{x.get('exposure',0):>8.0f}%")
    row("🧭 Rejim-5", m)
    row("QQQ al-tut (KIYAS)", bm)
    row("TQQQ al-tut (ref)", tm)
    print(f"\n   dip alımı: {m['n_dip']} · %100 yarım satış: {m['n_half']} · "
          f"ort. tutuş: {m['avg_bars']:.0f} bar · en iyi {m['best']:.1f}% · en kötü {m['worst']:.1f}%")
    res["ana"] = {"rejim": m, "qqq": bm, "tqqq": tm}

    # ---- pencereler ------------------------------------------------------
    print("\nPENCERELER"); line()
    print(f"{'pencere':14s} {'Rejim CAGR':>11s} {'MaxDD':>8s} {'CAGR/DD':>8s} | "
          f"{'QQQ CAGR':>9s} {'MaxDD':>8s} {'CAGR/DD':>8s}  {'':4s}")
    wres = []
    for nm, a, b in WINS:
        try:
            rr, mm = run_one(data, start=a, end=b)
            cc = rr["calendar"]
            bb = bh_metrics(buy_hold(q, cc))
        except SystemExit:
            continue
        win = "✅" if mm["cagr_dd"] >= bb["cagr_dd"] else "❌"
        print(f"{nm:14s} {mm['cagr']:>10.1f}% {mm['max_dd']:>7.1f}% {mm['cagr_dd']:>8.2f} | "
              f"{bb['cagr']:>8.1f}% {bb['max_dd']:>7.1f}% {bb['cagr_dd']:>8.2f}  {win}")
        wres.append({"win": nm, "rejim": mm, "qqq": bb})
    res["pencereler"] = wres

    # ---- faktör ablasyonu ------------------------------------------------
    print("\nFAKTÖR ABLASYONU (her seferinde bir faktör ÇIKARILIR)"); line()
    print(f"{'çıkarılan':14s} {'CAGR':>7s} {'MaxDD':>8s} {'CAGR/DD':>8s} {'islem':>6s}  fark")
    abl = []
    for i, (k, _t, _f) in enumerate(FACTORS):
        sub = [f for j, f in enumerate(FACTORS) if j != i]
        try:
            _rr, mm = run_one(data, factors=sub)
        except SystemExit:
            continue
        print(f"{k:14s} {mm['cagr']:>6.1f}% {mm['max_dd']:>7.1f}% {mm['cagr_dd']:>8.2f} "
              f"{mm['trades']:>6d}  {mm['cagr_dd']-m['cagr_dd']:+.2f}")
        abl.append({"drop": k, "m": mm})
    res["ablasyon"] = abl

    # ---- işlem defteri ---------------------------------------------------
    print("\nİŞLEM DEFTERİ"); line()
    print(f"{'giris':11s} {'cikis':11s} {'tur':7s} {'pay':5s} {'bar':>5s} {'%':>8s} "
          f"{'skor':>5s} {'hRSI':>5s}  neden")
    allt = r["trades"] + ([r["open"]] if r["open"] else [])
    for x in allt:
        print(f"{x['in']:11s} {str(x['out'])[:11]:11s} {x['kind']:7s} "
              f"{x['frac']:>5.2f} {x['bars']:>5d} {x['pct']:>7.1f}% "
              f"{(x['score_in'] if x['score_in'] is not None else 0):>5.0f} "
              f"{(x['rsi_in'] if x['rsi_in'] is not None else 0):>5.0f}  {x['why']}")
    res["islemler"] = allt

    os.makedirs(os.path.dirname(out_json), exist_ok=True)
    with open(out_json, "w") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1, default=str)
    print(f"\n→ {out_json}")
    return res


def main():
    ap = argparse.ArgumentParser(description="🧭 Rejim-5 laboratuvarı")
    ap.add_argument("--refresh", action="store_true", help="veriyi yeniden indir")
    ap.add_argument("--report", action="store_true", help="tam raporu bas")
    a = ap.parse_args()
    data = load_data(force=a.refresh)
    if a.report or True:
        report(data)


# =========================================================================
# DASHBOARD API
# =========================================================================
def _period_start(period, end_ts):
    m = {"1y": 365, "2y": 730, "5y": 1826, "10y": 3652, "max": 20000}
    return end_ts - pd.Timedelta(days=m.get(str(period), 730))


def _monthly_table(eq: pd.Series, bench: pd.Series):
    me = eq.resample("ME").last()
    r = me.pct_change().dropna() * 100
    mb = bench.resample("ME").last() if bench is not None else None
    rb = (mb.pct_change().dropna() * 100) if mb is not None else None
    rows = []
    for y in sorted({d.year for d in r.index}):
        months = [None] * 12
        for d, v in r[r.index.year == y].items():
            months[d.month - 1] = round(float(v), 2)
        ys = r[r.index.year == y]
        yp = (np.prod([1 + v / 100 for v in ys]) - 1) * 100 if len(ys) else None
        bp = None
        if rb is not None:
            bs = rb[rb.index.year == y]
            bp = (np.prod([1 + v / 100 for v in bs]) - 1) * 100 if len(bs) else None
        rows.append({"year": int(y), "months": months,
                     "year_pct": round(float(yp), 2) if yp is not None else None,
                     "spy_pct": round(float(bp), 2) if bp is not None else None,
                     "alpha_pct": (round(float(yp - bp), 2)
                                   if (yp is not None and bp is not None) else None)})
    return rows


def _f(v, nd=2):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return round(x, nd) if np.isfinite(x) else None


def _chart_block(r, cal, cfg):
    """Rejim grafiği için hizalı diziler.

    Üst panel : QQQ + EMA200 + AL/SAT/yarım işaretleri
    Alt panel : rejim skoru + haftalık RSI + eşik çizgileri
    Diziler tarih dizisiyle AYNI uzunlukta; işaret olmayan günde None."""
    qq = r["qqq"].reindex(cal)
    ee = r["ema"].reindex(cal)
    tt = r["regime"].reindex(cal)
    sc = r["score"].reindex(cal)
    rr = r["wrsi"].reindex(cal)
    dates = [str(d.date()) for d in cal]
    qv = [_f(v) for v in qq]
    tv_ = [_f(v) for v in r["tqqq"].reindex(cal)]
    ev = [_f(v) for v in ee]
    sv = [_f(v, 1) for v in sc]
    rv = [_f(v, 1) for v in rr]

    bset = {str(d.date()) for d in r["buys"]}
    sset = {str(d.date()) for d in r["sells"]}
    hset = {str(d.date()) for d in r["halves"]}
    kinds = r["kinds"]
    bn = [qv[i] if (dates[i] in bset and kinds.get(dates[i]) == "normal") else None
          for i in range(len(cal))]
    bd = [qv[i] if (dates[i] in bset and kinds.get(dates[i]) == "dip") else None
          for i in range(len(cal))]
    sx = [qv[i] if dates[i] in sset else None for i in range(len(cal))]
    hx = [qv[i] if dates[i] in hset else None for i in range(len(cal))]

    # faktörlerin son gün fotoğrafı — "skor neden bu?" sorusunun cevabı
    last = cal[-1]
    snap = []
    for k, title, _fn in (cfg.get("_factors") or FACTORS):
        v = tt[k].get(last, np.nan) if k in tt.columns else np.nan
        snap.append({"key": k, "title": title,
                     "on": (None if not np.isfinite(v) else bool(v >= 0.5))})

    return {"dates": dates, "qqq": qv, "tqqq": tv_, "ema": ev, "score": sv, "wrsi": rv,
            "buy_normal": bn, "buy_dip": bd, "sell_px": sx, "half_px": hx,
            "ema_len": int(cfg["ema_len"]), "wrsi_len": int(cfg["wrsi_len"]),
            "th": {"score_buy": cfg["score_buy"], "score_exit": cfg["score_exit"],
                   "score_dip": cfg["score_dip"], "score_dip_exit": cfg["score_dip_exit"],
                   "rsi_buy": cfg["rsi_buy"], "rsi_exit": cfg["rsi_exit"],
                   "rsi_dip": cfg["rsi_dip"]},
            "factors": snap, "last_score": _f(sc.iloc[-1], 1),
            "n_buy": len(bset), "n_sell": len(sset), "n_half": len(hset)}


def _num(p, key, default, lo, hi, name):
    v = p.get(key, default)
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: sayı olmalı")
    if not (lo <= v <= hi):
        raise ValueError(f"{name}: {lo}-{hi} aralığında olmalı")
    return v


def run_api(params: dict) -> dict:
    """backtest.html'in beklediği yanıt şekli — Qulla/Sarkaç ile AYNI sözleşme."""
    p = params or {}
    cfg = {
        "ema_len":        int(_num(p, "ema_len", EMA_LEN, 5, 400, "EMA uzunluğu")),
        "wrsi_len":       int(_num(p, "wrsi_len", WRSI_LEN, 2, 52, "Haftalık RSI uzunluğu")),
        "rsi_buy":        _num(p, "rsi_buy", RSI_BUY, 1, 99, "RSI normal giriş"),
        "rsi_exit":       _num(p, "rsi_exit", RSI_EXIT, 1, 99, "RSI çıkış"),
        "rsi_dip":        _num(p, "rsi_dip", RSI_DIP, 1, 99, "RSI dip girişi"),
        "score_buy":      _num(p, "score_buy", SCORE_BUY, 0, 100, "Skor normal giriş"),
        "score_exit":     _num(p, "score_exit", SCORE_EXIT, 0, 100, "Skor çıkış"),
        "score_dip":      _num(p, "score_dip", SCORE_DIP, 0, 100, "Skor dip girişi"),
        "score_dip_exit": _num(p, "score_dip_exit", SCORE_DIP_EXIT, 0, 100, "Skor dip çıkışı"),
        "dip_loss_stop":  _num(p, "dip_loss_stop", DIP_LOSS_STOP, 1, 99, "Dip zarar stopu"),
        "recovery_days":  int(_num(p, "recovery_days", RECOVERY_DAYS, 5, 500, "Toparlanma günü")),
        "half_gain":      _num(p, "half_gain", HALF_GAIN, 0, 1000, "Yarım satış kâr eşiği"),
        "smooth":         int(_num(p, "smooth", SMOOTH_DAYS, 1, 60, "Yumuşatma penceresi")),
    }
    # HİSTEREZİS KORUMASI: çıkış eşiği giriş eşiğinin ÜSTÜNDE olursa sistem
    # aynı barda alıp satar. Şartnamenin 7. maddesi bunu yasaklıyor.
    if cfg["rsi_exit"] >= cfg["rsi_buy"]:
        raise ValueError("Histerezis bozuk: RSI çıkış eşiği giriş eşiğinden KÜÇÜK olmalı")
    if cfg["score_exit"] >= cfg["score_buy"]:
        raise ValueError("Histerezis bozuk: skor çıkış eşiği giriş eşiğinden KÜÇÜK olmalı")
    if cfg["score_dip_exit"] >= cfg["score_dip"]:
        raise ValueError("Histerezis bozuk: dip çıkış eşiği dip giriş eşiğinden KÜÇÜK olmalı")

    wmode = p.get("weekly_mode", "developing")
    if wmode not in ("developing", "closed"):
        raise ValueError("weekly_mode: 'developing' veya 'closed'")
    dip_promote = bool(p.get("dip_promote", False))
    allow_dip = bool(p.get("allow_dip", True))
    cap = float(p.get("initial_capital", INITIAL_CAPITAL))

    d = load_data()
    q, t = d[SIGNAL_SYM]["Close"], d[TRADE_SYM]
    full = q.index.intersection(t.index)
    end_ts = pd.Timestamp(p["end_date"]) if p.get("end_date") else full[-1]
    if p.get("start_date") and p.get("end_date"):
        start_ts, date_range = pd.Timestamp(p["start_date"]), True
    else:
        start_ts, date_range = max(_period_start(p.get("period", "2y"), end_ts), full[0]), False

    r = backtest(d, start=str(start_ts.date()), end=str(end_ts.date()),
                 weekly_mode=wmode, dip_promote=dip_promote, allow_dip=allow_dip,
                 capital=cap, **cfg)
    cal = r["calendar"]
    m = metrics(r["equity"], r["trades"], r["exposure"], capital=cap, open_trade=r["open"])

    # KIYAS = QQQ al-tut (piyasanın kendisi) — Sarkaç ile aynı gerekçe.
    bench = buy_hold(q, cal, capital=cap)
    bm = bh_metrics(bench, capital=cap)

    eq = r["equity"]
    equity = [{"date": str(dt.date()), "equity": round(float(v), 2),
               "spy": (round(float(bench.loc[dt]), 2)
                       if bench is not None and dt in bench.index
                       and np.isfinite(bench.loc[dt]) else None)}
              for dt, v in eq.items()]

    allt = r["trades"] + ([r["open"]] if r["open"] else [])
    trades = [{"symbol": TRADE_SYM, "entry_date": x["in"], "exit_date": x["out"],
               "entry": x["entry"], "exit": x["exit"], "pnl": x["pnl"],
               "pnl_pct": x["pct"],
               "outcome": ("AÇIK" if str(x["out"]).startswith("AÇIK") else x["why"]),
               "sector": ("🕳️ dip" if x["kind"] == "dip" else "📈 normal"),
               "partial": bool(float(x.get("frac", 1.0)) < 1.0),
               "score": (int(round(x["score_in"])) if x["score_in"] is not None else 0)}
              for x in allt]

    return {
        "config": dict(cfg, method="rejim", universe_n=1,
                       start=str(cal[0].date()), end=str(cal[-1].date()),
                       period=p.get("period", "2y"), date_range=date_range,
                       signal_sym=SIGNAL_SYM, trade_sym=TRADE_SYM,
                       weekly_mode=wmode, dip_promote=dip_promote,
                       allow_dip=allow_dip, n_factors=len(FACTORS)),
        "bench_label": f"{SIGNAL_SYM} al-tut",
        "metrics": {
            "roi": m["roi"], "spy_roi": bm.get("roi"),
            "alpha": round(m["roi"] - bm.get("roi", 0.0), 1),
            "max_dd": m["max_dd"], "win_rate": m["win_rate"],
            "profit_factor": m["profit_factor"], "trades": m["trades"],
            "final": m["son_equity"], "initial": cap,
            "peak": round(float(eq.cummax().iloc[-1]), 0),
            "cagr": m["cagr"], "cagr_dd": m["cagr_dd"], "sharpe": m["sharpe"],
            "exposure": m["exposure"], "avg_bars": m["avg_bars"],
            "best": m["best"], "worst": m["worst"],
            "n_dip": m["n_dip"], "n_half": m["n_half"],
            "bench_cagr": bm.get("cagr"), "bench_dd": bm.get("max_dd"),
            "bench_cagr_dd": bm.get("cagr_dd"), "bench_sharpe": bm.get("sharpe"),
            "tp": 0, "partial": m["n_half"], "trail": 0, "stop": 0,
            "eod": 1 if r["open"] else 0,
        },
        "equity": equity,
        "monthly": _monthly_table(eq, bench),
        "trades": trades,
        "grid": [],
        "chart": _chart_block(r, cal, cfg),
    }


if __name__ == "__main__":
    main()
