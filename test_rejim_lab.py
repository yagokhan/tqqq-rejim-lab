"""🧭 Rejim-5 testleri.

Üç grup:
  1. GÖSTERGE  — haftalık RSI ve rejim skorunun doğruluğu + look-ahead kanıtı
  2. KURAL     — şartnamedeki her maddenin ayrı ayrı tetiklendiği/tetiklenmediği
  3. SÖZLEŞME  — API doğrulaması, histerezis koruması, KATI JSON

Kural testleri gerçek veriye DEĞİL, kontrollü sentetik seriye bakar: rejim
skoru ve haftalık RSI monkeypatch'lenir, böylece "bu şart sağlandığında ne
olur" tek tek izole edilir.
"""
import json
import math
import os
import sys
import unittest

import numpy as np
import pandas as pd

sys.path.insert(0, "/home/gokhan")
import rejim_lab as rl


def bdays(n, start="2015-01-01"):
    return pd.bdate_range(start, periods=n)


def mkdata(qclose, tclose=None):
    """Sahte veri sözlüğü — yalnız QQQ/TQQQ; faktörler patch'lenecek."""
    idx = qclose.index
    if tclose is None:
        tclose = qclose.copy()
    def ohlc(c):
        return pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c,
                             "Volume": pd.Series(1e6, index=c.index)})
    return {"QQQ": ohlc(qclose), "TQQQ": ohlc(tclose)}


class Patched:
    """Rejim skorunu ve haftalık RSI'ı sabitleyen bağlam yöneticisi."""
    def __init__(self, score, wrsi, index):
        self.score = pd.Series(score, index=index, dtype=float)
        self.wrsi = pd.Series(wrsi, index=index, dtype=float)

    def __enter__(self):
        self._rf, self._wr = rl.regime_frame, rl.weekly_rsi_daily
        sc, wr = self.score, self.wrsi
        rl.regime_frame = lambda data, smooth=5, factors=None: pd.DataFrame(
            {"raw": sc, "score": sc}, index=sc.index)
        rl.weekly_rsi_daily = lambda close, n=14, mode="developing", rule="W-FRI": wr
        return self

    def __exit__(self, *a):
        rl.regime_frame, rl.weekly_rsi_daily = self._rf, self._wr
        return False


# =========================================================================
# 1. GÖSTERGELER
# =========================================================================
class TestWeeklyRSI(unittest.TestCase):
    def setUp(self):
        idx = bdays(600, "2015-01-01")
        rng = np.random.default_rng(7)
        self.q = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, .01, len(idx)))), index=idx)

    def test_developing_equals_closed_weekly_on_week_end(self):
        """Haftanın SON işlem gününde gelişen RSI = o haftanın kapanmış RSI'ı."""
        wk = self.q.resample("W-FRI").last().dropna()
        ref = rl.rsi_tv(wk, 14)
        dev = rl.weekly_rsi_daily(self.q, 14, "developing")
        per = pd.PeriodIndex(self.q.index, freq="W-FRI")
        last_days = pd.Series(self.q.index, index=per).groupby(level=0).last()
        wper = pd.PeriodIndex(wk.index, freq="W-FRI")
        n, skipped = 0, 0
        for p, day in last_days.items():
            hit = wk.index[wper == p]
            if len(hit) != 1 or not np.isfinite(ref.loc[hit[0]]):
                continue
            if not np.isfinite(dev.loc[day]):
                # gelişen seri bir hafta GEÇ ısınır: kapanmış RSI ilk kez
                # wk[n]'de doğar, gelişen değer ise wk[n]'i "önceki hafta"
                # olarak kullanabildiği hafta n+1'de. Tek haftalık bu fark
                # beklenendir; daha fazlası hata olurdu.
                skipped += 1
                continue
            self.assertAlmostEqual(float(ref.loc[hit[0]]), float(dev.loc[day]), places=9)
            n += 1
        self.assertLessEqual(skipped, 1, "gelişen seri 1 haftadan fazla geç ısınıyor")
        self.assertGreater(n, 50)

    def test_closed_mode_constant_within_week(self):
        cl = rl.weekly_rsi_daily(self.q, 14, "closed")
        g = cl.groupby(pd.PeriodIndex(cl.index, freq="W-FRI")).nunique()
        self.assertLessEqual(int(g.max()), 1)

    def test_no_lookahead(self):
        """Seriyi T'de kesmek, T'ye kadarki değerleri DEĞİŞTİRMEMELİ."""
        full = rl.weekly_rsi_daily(self.q, 14, "developing")
        cut = self.q.index[400]
        part = rl.weekly_rsi_daily(self.q.loc[:cut], 14, "developing")
        a, b = full.loc[:cut].dropna(), part.dropna()
        common = a.index.intersection(b.index)
        self.assertGreater(len(common), 300)
        self.assertTrue(np.allclose(a.loc[common], b.loc[common], atol=1e-12))

    def test_bounds(self):
        v = rl.weekly_rsi_daily(self.q, 14, "developing").dropna()
        self.assertGreaterEqual(v.min(), 0.0)
        self.assertLessEqual(v.max(), 100.0)


class TestRegimeScore(unittest.TestCase):
    def setUp(self):
        idx = bdays(900, "2012-01-01")
        rng = np.random.default_rng(3)
        self.data = {}
        for s in rl.FACTOR_SYMS:
            c = pd.Series(50 * np.exp(np.cumsum(rng.normal(0, .012, len(idx)))), index=idx)
            self.data[s] = pd.DataFrame({"Close": c, "Open": c, "High": c,
                                         "Low": c, "Volume": 1e6})

    def test_raw_is_multiple_of_20_and_score_is_5day_mean(self):
        reg = rl.regime_frame(self.data, smooth=5)
        raw = reg["raw"].dropna()
        self.assertTrue(set(np.round(raw.unique(), 6)) <= {0., 20., 40., 60., 80., 100.})
        man = reg["raw"].rolling(5, min_periods=5).mean()
        self.assertTrue(np.allclose(reg["score"].dropna(), man.dropna(), atol=1e-12))

    def test_missing_factor_makes_score_nan_not_zero(self):
        """Eksik faktör 0 SAYILMAZ — veri yokluğu 'rejim kötü' demek değildir."""
        reg = rl.regime_frame(self.data, smooth=5)
        # ilk günlerde SMA200 tanımsız → skor NaN olmalı, 0 değil
        self.assertTrue(np.isnan(reg["raw"].iloc[0]))
        self.assertTrue(np.isnan(reg["score"].iloc[0]))

    def test_no_lookahead(self):
        reg = rl.regime_frame(self.data, smooth=5)
        cut = list(self.data.values())[0].index[700]
        part_data = {k: v.loc[:cut] for k, v in self.data.items()}
        part = rl.regime_frame(part_data, smooth=5)
        a, b = reg["score"].loc[:cut].dropna(), part["score"].dropna()
        common = a.index.intersection(b.index)
        self.assertGreater(len(common), 400)
        self.assertTrue(np.allclose(a.loc[common], b.loc[common], atol=1e-12))

    def test_factor_count_drives_scale(self):
        sub = rl.FACTORS[:3]
        reg = rl.regime_frame(self.data, smooth=1, factors=sub)
        raw = reg["raw"].dropna()
        self.assertTrue(set(np.round(raw.unique(), 4)) <= {0., 33.3333, 66.6667, 100.})


# =========================================================================
# 2. KURALLAR
# =========================================================================
class TestRules(unittest.TestCase):
    def _run(self, q, score, wrsi, tq=None, **kw):
        data = mkdata(q, tq)
        with Patched(score, wrsi, q.index):
            return rl.backtest(data, ema_len=5, **kw)

    def test_normal_buy_needs_all_three(self):
        """Skor ≥50 · QQQ > EMA200 · hRSI > 50 — üçü birden."""
        idx = bdays(120)
        q = pd.Series(np.linspace(100, 200, len(idx)), index=idx)   # yükseliş → EMA üstü
        n = len(idx)
        # skor yeterli ama RSI düşük → alım YOK
        r = self._run(q, np.full(n, 60.0), np.full(n, 48.0))
        self.assertEqual(len(r["buys"]), 0)
        # RSI yeterli ama skor düşük → alım YOK
        r = self._run(q, np.full(n, 45.0), np.full(n, 60.0))
        self.assertEqual(len(r["buys"]), 0)
        # ikisi de yeterli → alım VAR
        r = self._run(q, np.full(n, 60.0), np.full(n, 60.0))
        self.assertGreaterEqual(len(r["buys"]), 1)

    def test_normal_buy_blocked_below_ema(self):
        idx = bdays(120)
        q = pd.Series(np.linspace(200, 100, len(idx)), index=idx)   # düşüş → EMA altı
        n = len(idx)
        r = self._run(q, np.full(n, 90.0), np.full(n, 60.0), allow_dip=False)
        self.assertEqual(len(r["buys"]), 0)

    def test_dip_buy_ignores_ema(self):
        """Dip alımında EMA200 şartı ARANMAZ (şartname md.2)."""
        idx = bdays(120)
        q = pd.Series(np.linspace(200, 100, len(idx)), index=idx)   # EMA altı
        n = len(idx)
        r = self._run(q, np.full(n, 25.0), np.full(n, 35.0))
        self.assertGreaterEqual(len(r["buys"]), 1)
        self.assertEqual(r["kinds"][str(r["buys"][0].date())], "dip")

    def test_dip_buy_needs_score_20(self):
        idx = bdays(120)
        q = pd.Series(np.linspace(200, 100, len(idx)), index=idx)
        n = len(idx)
        r = self._run(q, np.full(n, 15.0), np.full(n, 35.0))
        self.assertEqual(len(r["buys"]), 0)

    def test_normal_exit_each_condition_alone(self):
        """Üç çıkış şartının HER BİRİ tek başına yeter (md.3)."""
        idx = bdays(160)
        q = pd.Series(np.linspace(100, 260, len(idx)), index=idx)
        n = len(idx)
        for name, sc, rs in (("skor", 20.0, 60.0), ("rsi", 60.0, 40.0)):
            score = np.full(n, 60.0); wr = np.full(n, 60.0)
            if name == "skor":
                score[100:] = sc
            else:
                wr[100:] = rs
            r = self._run(q, score, wr)
            self.assertTrue(any(t["why"].startswith(("skor", "hRSI")) for t in r["trades"]),
                            f"{name} çıkışı tetiklenmedi")
        # EMA200 altı: fiyat 100. bardan sonra çöksün
        qq = q.copy(); qq.iloc[100:] = np.linspace(260, 60, n - 100)
        r = self._run(qq, np.full(n, 60.0), np.full(n, 60.0))
        self.assertTrue(any("EMA" in t["why"] for t in r["trades"]))

    def test_dip_ignores_ema_exit_until_reclaim(self):
        """Dip pozisyonunda EMA200 altı tek başına çıkış DEĞİLDİR (md.4)."""
        idx = bdays(200)
        # sürekli EMA altında, hafif düşüş: zarar %30'a inmesin
        q = pd.Series(np.linspace(100, 92, len(idx)), index=idx)
        n = len(idx)
        r = self._run(q, np.full(n, 30.0), np.full(n, 35.0), recovery_days=10_000)
        self.assertGreaterEqual(len(r["buys"]), 1)
        self.assertEqual(len(r["sells"]), 0, "EMA altı dip pozisyonu satmamalı")

    def test_dip_ema_exit_reactivates_after_reclaim(self):
        idx = bdays(200)
        n = len(idx)
        v = np.concatenate([np.linspace(100, 90, 60),      # düşüş (EMA altı)
                            np.linspace(90, 140, 70),      # toparlanma (EMA üstü)
                            np.linspace(140, 80, n - 130)])  # tekrar çöküş
        q = pd.Series(v, index=idx)
        r = self._run(q, np.full(n, 30.0), np.full(n, 35.0),
                      recovery_days=10_000, dip_loss_stop=99)
        self.assertTrue(any("yeniden aktif" in t["why"] for t in r["trades"]))

    def test_dip_loss_stop(self):
        idx = bdays(160)
        n = len(idx)
        q = pd.Series(np.linspace(100, 40, n), index=idx)
        r = self._run(q, np.full(n, 30.0), np.full(n, 35.0),
                      recovery_days=10_000, dip_loss_stop=30)
        self.assertTrue(any("zarar" in t["why"] for t in r["trades"]))
        bad = [t for t in r["trades"] if "zarar" in t["why"]][0]
        self.assertLessEqual(bad["pct"], -29.9)

    def test_dip_recovery_window(self):
        """60 gün içinde girişin üstüne dönmediyse çık (md.4)."""
        idx = bdays(200)
        n = len(idx)
        q = pd.Series(np.linspace(100, 90, n), index=idx)   # hep zararda, ama -%30 değil
        r = self._run(q, np.full(n, 30.0), np.full(n, 35.0),
                      recovery_days=60, dip_loss_stop=99)
        hit = [t for t in r["trades"] if "toparlanma" in t["why"]]
        self.assertTrue(hit)
        self.assertEqual(hit[0]["bars"], 60)

    def test_dip_recovery_not_triggered_when_profitable(self):
        idx = bdays(200)
        n = len(idx)
        q = pd.Series(np.linspace(100, 108, n), index=idx)
        r = self._run(q, np.full(n, 30.0), np.full(n, 35.0),
                      recovery_days=60, dip_loss_stop=99)
        self.assertFalse(any("toparlanma" in t["why"] for t in r["trades"]))

    def test_half_sale_once_and_only_once(self):
        """%100 kârda yarım satış — pozisyon başına YALNIZ BİR KEZ (md.5)."""
        idx = bdays(300)
        n = len(idx)
        q = pd.Series(np.linspace(100, 500, n), index=idx)   # 5 kat → 2× iki kez geçilir
        r = self._run(q, np.full(n, 60.0), np.full(n, 60.0))
        halves = [t for t in r["trades"] if t["frac"] < 1.0]
        self.assertEqual(len(halves), 1)
        self.assertGreaterEqual(halves[0]["pct"], 99.9)

    def test_half_sale_disabled_with_zero(self):
        idx = bdays(300)
        n = len(idx)
        q = pd.Series(np.linspace(100, 500, n), index=idx)
        r = self._run(q, np.full(n, 60.0), np.full(n, 60.0), half_gain=0)
        self.assertFalse([t for t in r["trades"] if t["frac"] < 1.0])

    def test_nan_score_blocks_entry(self):
        """Skor bilinmiyorken YENİ GİRİŞ yok (fail-closed)."""
        idx = bdays(120)
        n = len(idx)
        q = pd.Series(np.linspace(100, 200, n), index=idx)
        r = self._run(q, np.full(n, np.nan), np.full(n, 60.0))
        self.assertEqual(len(r["buys"]), 0)

    def test_no_same_bar_entry_and_exit(self):
        idx = bdays(300)
        n = len(idx)
        rng = np.random.default_rng(11)
        q = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, .02, n))), index=idx)
        sc = rng.uniform(0, 100, n)
        wr = rng.uniform(20, 80, n)
        r = self._run(q, sc, wr)
        b = {str(d.date()) for d in r["buys"]}
        s = {str(d.date()) for d in r["sells"]}
        self.assertEqual(b & s, set())

    def test_exposure_and_equity_consistency(self):
        idx = bdays(300)
        n = len(idx)
        q = pd.Series(np.linspace(100, 300, n), index=idx)
        r = self._run(q, np.full(n, 60.0), np.full(n, 60.0))
        self.assertTrue(0.0 <= r["exposure"] <= 1.0)
        self.assertEqual(len(r["equity"]), n)
        self.assertTrue(np.isfinite(r["equity"]).all())


# =========================================================================
# 3. SÖZLEŞME
# =========================================================================
class TestBacktestCausality(unittest.TestCase):
    """Pencere sonrası veri, pencere içi sonucu DEĞİŞTİRMEMELİ."""
    @unittest.skipUnless(os.path.exists(rl.CACHE), "veri cache'i yok")
    def test_future_data_does_not_change_past(self):
        d = rl.load_data()
        a, b = "2016-01-01", "2019-12-31"
        r1 = rl.backtest(d, start=a, end=b)
        d2 = {k: v.loc[:pd.Timestamp(b)] for k, v in d.items()}
        r2 = rl.backtest(d2, start=a, end=b)
        self.assertEqual(len(r1["trades"]), len(r2["trades"]))
        self.assertAlmostEqual(float(r1["equity"].iloc[-1]),
                               float(r2["equity"].iloc[-1]), places=6)


class TestAPI(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(rl.CACHE), "veri cache'i yok")
    def test_strict_json(self):
        """KATI JSON: Infinity/NaN JSON standardında YOKTUR (Sarkaç'ta canlı
        hata çıkarmıştı) — allow_nan=False ile doğrula."""
        out = rl.run_api({"period": "5y"})
        s = json.dumps(out, ensure_ascii=False, allow_nan=False)
        back = json.loads(s)
        self.assertEqual(back["config"]["method"], "rejim")
        self.assertIn("chart", back)

    @unittest.skipUnless(os.path.exists(rl.CACHE), "veri cache'i yok")
    def test_chart_arrays_aligned(self):
        out = rl.run_api({"period": "2y"})
        c = out["chart"]
        n = len(c["dates"])
        for k in ("qqq", "ema", "score", "wrsi", "buy_normal", "buy_dip",
                  "sell_px", "half_px"):
            self.assertEqual(len(c[k]), n, f"{k} hizasız")
        self.assertEqual(len(c["factors"]), len(rl.FACTORS))

    @unittest.skipUnless(os.path.exists(rl.CACHE), "veri cache'i yok")
    def test_trade_count_matches_markers(self):
        out = rl.run_api({"period": "10y"})
        c = out["chart"]
        n_full = len([t for t in out["trades"] if "yarım" not in str(t["outcome"])])
        # her AL bir pozisyon açar; kapanan tam satış + açık pozisyon = AL sayısı
        self.assertEqual(c["n_buy"], n_full)

    def test_hysteresis_guard(self):
        for bad in ({"rsi_exit": 60, "rsi_buy": 50},
                    {"score_exit": 60, "score_buy": 50},
                    {"score_dip_exit": 30, "score_dip": 20}):
            with self.assertRaises(ValueError):
                rl.run_api(bad)

    def test_range_guards(self):
        with self.assertRaises(ValueError):
            rl.run_api({"ema_len": 1})
        with self.assertRaises(ValueError):
            rl.run_api({"wrsi_len": 999})
        with self.assertRaises(ValueError):
            rl.run_api({"weekly_mode": "yok"})

    @unittest.skipUnless(os.path.exists(rl.CACHE), "veri cache'i yok")
    def test_metrics_profit_factor_never_inf(self):
        out = rl.run_api({"period": "1y"})
        pf = out["metrics"]["profit_factor"]
        self.assertTrue(pf is None or math.isfinite(pf))


if __name__ == "__main__":
    unittest.main(verbosity=2)
