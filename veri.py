"""veri.py — FMP veri katmanı (bu deponun tek indirme noktası).

Bu dosya `swing-backtest-lab` deposundaki `pit_universe.py` ve
`swing2_backtest.py`'den YALNIZ indirme yardımcıları çıkarılarak kuruldu.
Oradaki Qulla-21'e özel mantık (survivorship evreni, çok hisseli backtest,
kağıt-portföy) buraya TAŞINMADI — bu depo tek enstrümanla (TQQQ) çalışır.

API anahtarı: FMP_API_KEY ortam değişkeni veya ~/.portfolio_keys.json.
"""
from __future__ import annotations

import json
import os
import time
import urllib.parse as _up
import urllib.request as _ur

import numpy as np
import pandas as pd

OHLCV = ["Open", "High", "Low", "Close", "Volume"]
_EOD = "https://financialmodelingprep.com/stable/historical-price-eod/full"
_FMP_EOD = _EOD      # swing2 tarafındaki adı
_COLS = OHLCV        # pit_universe tarafındaki adı


def _key(explicit=None):
    k = explicit or os.environ.get("FMP_API_KEY")
    if k:
        return k
    p = os.path.expanduser("~/.portfolio_keys.json")
    if os.path.exists(p):
        try:
            return json.load(open(p)).get("FMP_API_KEY")
        except Exception:
            return None
    return None


class FMPError(RuntimeError):
    """FMP kopması. Sessizce yutulmaz — çağıran ya yakalar ya durur."""

class RateLimiter:
    """Token-bucket + AIMD. Thread-safe."""

    def __init__(self, rpm=240.0, rpm_min=120.0, rpm_max=290.0):
        import threading
        self.rpm = float(rpm); self.rpm_min = float(rpm_min); self.rpm_max = float(rpm_max)
        self._lock = threading.Lock()
        self._next = time.time()
        self.hits_429 = 0
        self._ok_streak = 0

    def acquire(self):
        """Bir sonraki isteğe izin verilen ana kadar bekle."""
        with self._lock:
            now = time.time()
            gap = 60.0 / self.rpm
            start = max(now, self._next)
            self._next = start + gap
        d = start - time.time()
        if d > 0:
            time.sleep(d)

    def penalize(self):
        """429 → çarpımsal azaltma + kısa fren."""
        with self._lock:
            self.hits_429 += 1
            self._ok_streak = 0
            self.rpm = max(self.rpm_min, self.rpm * 0.85)
            self._next = max(self._next, time.time() + 2.0)

    def reward(self):
        """Uzun temiz seri → toplamsal artış."""
        with self._lock:
            self._ok_streak += 1
            if self._ok_streak >= 60:
                self._ok_streak = 0
                self.rpm = min(self.rpm_max, self.rpm + 20.0)

def _download_one(sym, key, start, end, timeout=40, tries=4, keep_floor=0.0, limiter=None):
    """Tek sembol → OHLCV DataFrame | None.

    keep_floor > 0 ise: hiçbir zaman bu dolar-hacmine ulaşmamış sembol ANINDA
    atılır (None döner) — çağıran onu hiç biriktirmez. Bu bir look-ahead
    değildir: atılan sembol hiçbir günün maskesini zaten geçemezdi."""
    q = {"symbol": sym, "from": start, "to": end, "apikey": key}
    url = _EOD + "?" + _up.urlencode(q)
    for i in range(tries):
        if limiter is not None:
            limiter.acquire()
        try:
            req = _ur.Request(url, headers={"User-Agent": "swing2/1.0"})
            with _ur.urlopen(req, timeout=timeout) as r:
                raw = json.loads(r.read().decode("utf-8"))
            if limiter is not None:
                limiter.reward()
            break
        except Exception as e:
            code = getattr(e, "code", None)
            if code in (401, 402, 403):
                return ("PAYWALL", None)
            if code == 429:
                if limiter is not None:
                    limiter.penalize()
                time.sleep(1.5 * (i + 1))          # 429: sabırlı bekle, pes etme
                continue
            if i == tries - 1:
                return ("ERR", None)
            time.sleep(0.6 * (i + 1))
    else:
        return ("ERR", None)

    if not isinstance(raw, list) or not raw:
        return ("EMPTY", None)

    # TOPLU ayrıştırma. Satır-satır numpy ataması Python seviyesinde çok yavaştır ve
    # GIL'i uzun süre tutar → 8 thread'de kardeş isteklerin soketleri zaman aşımına
    # düşer (ölçüldü: %17,8 sahte "hata"). Sütun listesi + tek seferde dönüşüm bunu bitirir.
    try:
        dates = pd.to_datetime([b["date"] for b in raw]).values
        arr = np.array([[b.get("open"), b.get("high"), b.get("low"),
                         b.get("close"), b.get("volume")] for b in raw], dtype=np.float64)
    except Exception:
        return ("BADROW", None)
    arr[:, 4] = np.nan_to_num(arr[:, 4], nan=0.0)          # hacim eksikse 0
    order = np.argsort(dates, kind="stable")
    dates, arr = dates[order], arr[order].astype(np.float32)

    if keep_floor > 0.0:
        if _peak_adv(arr[:, 3].astype(np.float64), arr[:, 4].astype(np.float64)) < keep_floor:
            return ("THIN", None)          # anında at — RAM'e girmez

    df = pd.DataFrame(arr, index=pd.DatetimeIndex(dates), columns=_COLS)
    return ("OK", df)

def _period_to_start(period, buffer_days):
    """'2y'/'1y'/'5y'/'10y'/'6mo' → bugünden geriye başlangıç tarihi (YYYY-MM-DD)."""
    import re as _re
    m = _re.match(r"\s*(\d+)\s*(y|mo|d)", str(period or "2y"))
    if m:
        n = int(m.group(1)); u = m.group(2)
        days = n * 365 if u == "y" else (n * 30 if u == "mo" else n)
    else:
        days = 730
    start = pd.Timestamp.now().normalize() - pd.Timedelta(days=days + int(buffer_days))
    return start.strftime("%Y-%m-%d")

def _fmp_daily_one(ticker, key, dl_start, dl_end, timeout=15, tries=2):
    """Tek sembol FMP /stable EOD → düz OHLCV DataFrame (artan tarih) veya None."""
    import urllib.request as _u, urllib.parse as _up, json as _json, time as _t
    q = {"symbol": ticker, "apikey": key}
    if dl_start:
        q["from"] = dl_start
    if dl_end:
        q["to"] = dl_end
    url = _FMP_EOD + "?" + _up.urlencode(q)
    for _ in range(tries):
        try:
            req = _u.Request(url, headers={"User-Agent": "swing2/1.0"})
            with _u.urlopen(req, timeout=timeout) as r:
                raw = _json.loads(r.read().decode("utf-8"))
            if isinstance(raw, list) and raw:
                rows = [(b["date"], b.get("open"), b.get("high"), b.get("low"),
                         b.get("close"), b.get("volume") or 0) for b in raw]
                df = pd.DataFrame(rows, columns=["date"] + OHLCV)
                df["date"] = pd.to_datetime(df["date"]).dt.normalize()
                df = df.set_index("date").sort_index()
                return df[OHLCV].astype(float)
            return None
        except Exception:
            _t.sleep(0.4)
    return None


_fmp_key = _key      # swing2 tarafındaki adla da çağrılabilsin
