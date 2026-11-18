"""🛡️ Belge-5 opsiyon sigortası — sentetik QQQ opsiyonu katmanı.

Belge-5'in kendi backtest sonucunun (`belge_lab.backtest`) ÜSTÜNE biner;
sinyallere, işlemlere, Belge-5 ölçütlerine DOKUNMAZ. Sigorta yalnız TQQQ
taşınırken açık durur.

FİYAT: geçmiş opsiyon verisi yok → Black-Scholes. IV = VXN(t) × skew oranı
(moneyness, kalan gün). Oranlar iki GERÇEK zincirden ölçüldü (2026-11-18):
  stres = QQQ 17.11.2026 kapanışı (VXN 34,4)
  sakin = SPY 11.06.2026 (VIX 19,4) — daha dik skew
  karma = VXN 22 → 34 arası ikisinin doğrusal karışımı (varsayılan)
Model, gerçek QQQ put mid'lerini %1-4 içinde tuttu (30g %5/10/15/20 OTM).

MUHASEBE: opsiyon değeri Belge-5 payından ayrılır (prim TQQQ'dan satılarak ödenir):
  E_h(t) = (E_h(t-1) − O(t-1)) · (1 + r_belge(t)) + O(t)
Alışta ve satışta yarım spread (bacak primi × spread/2) ödenir. Opsiyon kapanışta
işlenir. KONTRAT: QQQ nominali = h × 3 × TQQQ pozisyon değeri (TQQQ ≈ 3×QQQ).

ÖLÇÜLEN (2010-02 → 2026-11, canlı ayarlar, karma skew):
  sigortasız                       CAGR 49,7 · MaxDD −63,0 · 0,79
  90g %5 OTM put, 42 günde yenile  CAGR 42,6 · MaxDD −38,5 · 1,11 (faz jitter 6/6)
    bedel: final servet sigortasızın %45'i; boğa yıllarında −20…−37 puan
  30g put'lar / collar / call satımı: CAGR/DD iyileşmiyor
  koşullu tetikler (skor, uzama, hRSI, VXN…): hiçbiri sağlamlık sınavını geçmedi
"""
from __future__ import annotations

import io
import os
import sys
import time
import urllib.request

import numpy as np
import pandas as pd
from scipy.stats import norm

MNY = np.array([0.80, 0.85, 0.90, 0.95, 1.00, 1.05, 1.10])
DTE = np.array([30, 60, 90])
KALIB = {
    "stres": np.array([[1.42, 1.27, 1.13, 1.00, 0.90, 0.78, 0.70],
                       [1.21, 1.09, 1.00, 0.90, 0.81, 0.74, 0.67],
                       [1.09, 1.01, 0.92, 0.84, 0.78, 0.72, 0.67]]),
    "sakin": np.array([[1.97, 1.63, 1.30, 1.05, 0.84, 0.68, 0.72],
                       [1.73, 1.46, 1.22, 1.02, 0.84, 0.71, 0.70],
                       [1.58, 1.37, 1.17, 0.99, 0.85, 0.73, 0.69]]),
}
KARMA_ALT, KARMA_UST = 22.0, 34.0      # VXN: altında sakin, üstünde stres
TEMETTU = 0.006                        # QQQ temettü verimi
KALDIRAC = 3.0                         # TQQQ ≈ 3 × QQQ

VXN_URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices/VXN_History.csv"
VXN_CACHE = os.path.expanduser("~/swing2_cache/vxn_cboe.pkl")
VXN_TAZE_SN = 12 * 3600

# Arayüz hazır ayarları. ⭐ = ölçülen en sağlam.
HAZIR = {
    "put95_90": {"tur": "put", "otm": 5, "dte": 90, "tut": 42, "h": 1.0},
    "put90_30": {"tur": "put", "otm": 10, "dte": 30, "tut": 21, "h": 1.0},
    "spread95_80": {"tur": "spread", "otm": 5, "alt_otm": 20, "dte": 30, "tut": 21, "h": 1.0},
    "collar90_110": {"tur": "collar", "otm": 10, "call_otm": 10, "dte": 30, "tut": 21, "h": 1.0},
}
VARSAYILAN = {"tur": "put", "otm": 5, "alt_otm": 20, "call_otm": 10, "dte": 90, "tut": 42,
              "h": 1.0, "tetik": "hep", "tetik_esik": 50.0, "skew": "karma",
              "iv_carpan": 1.0, "spread": 4.0}


# ------------------------------------------------------------------ fiyat
def bs(S, K, T, r, s, q=TEMETTU, tip="p"):
    T = max(T, 1e-6); s = max(s, 1e-4)
    d1 = (np.log(S / K) + (r - q + 0.5 * s * s) * T) / (s * np.sqrt(T))
    d2 = d1 - s * np.sqrt(T)
    if tip == "c":
        return S * np.exp(-q * T) * norm.cdf(d1) - K * np.exp(-r * T) * norm.cdf(d2)
    return K * np.exp(-r * T) * norm.cdf(-d2) - S * np.exp(-q * T) * norm.cdf(-d1)


def oran(tablo, m, gun):
    m = float(np.clip(m, MNY[0], MNY[-1])); gun = float(np.clip(gun, DTE[0], DTE[-1]))
    satir = np.array([np.interp(m, MNY, tablo[i]) for i in range(len(DTE))])
    return float(np.interp(gun, DTE, satir))


def skew_tablosu(skew: str, vxn: float) -> np.ndarray:
    if skew in KALIB:
        return KALIB[skew]
    w = float(np.clip((vxn - KARMA_ALT) / (KARMA_UST - KARMA_ALT), 0.0, 1.0))
    return (1 - w) * KALIB["sakin"] + w * KALIB["stres"]


# ------------------------------------------------------------------ veri
def _vxn_indir() -> pd.Series:
    raw = urllib.request.urlopen(urllib.request.Request(
        VXN_URL, headers={"User-Agent": "Mozilla/5.0"}), timeout=60).read()
    df = pd.read_csv(io.BytesIO(raw))
    df.columns = [c.strip().upper() for c in df.columns]
    s = pd.Series(df["CLOSE"].values, index=pd.to_datetime(df["DATE"])).astype(float)
    s = s[~s.index.duplicated()].sort_index()
    if len(s) < 1000 or not s.between(5, 200).all():
        raise ValueError(f"VXN verisi beklenmedik ({len(s)} satır, aralık {s.min()}-{s.max()})")
    return s


def vxn(cache: str = VXN_CACHE) -> tuple[pd.Series, str | None]:
    """(VXN serisi, uyarı). Önbellek 12 saatten eskiyse tazelenir; indirme
    patlarsa BAYAT önbellek kullanılır ve uyarı döner — sessiz geçilmez."""
    var = os.path.exists(cache)
    if var and time.time() - os.path.getmtime(cache) < VXN_TAZE_SN:
        return pd.read_pickle(cache), None
    try:
        s = _vxn_indir()
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        pd.to_pickle(s, cache)
        return s, None
    except Exception as e:                                   # noqa: BLE001
        print(f"[sigorta] VXN indirilemedi: {e}", file=sys.stderr)
        if var:
            s = pd.read_pickle(cache)
            return s, f"VXN tazelenemedi ({e}); {s.index[-1].date()} tarihli önbellek kullanıldı"
        raise RuntimeError(f"VXN verisi yok ve indirilemedi: {e}") from e


# ------------------------------------------------------------------ pozisyon
def pozisyon_degeri(r: dict, tqqq_close: pd.Series) -> pd.Series:
    """TQQQ pozisyon değeri V(t), Belge-5 işlem listesinden.

    Giriş günü kapanışında nakit 0'dır (al() tüm nakdi yatırır) → adet =
    E(giriş)/kapanış(giriş). Yarım satışta adet `pay` kadar azalır; tam
    çıkış gününün kapanışında pozisyon yoktur."""
    E = r["equity"]; cal = E.index
    tq = tqqq_close.reindex(cal)
    V = pd.Series(0.0, index=cal)
    isl = list(r["trades"]) + ([r["acik"]] if r.get("acik") else [])
    gruplar: dict[str, list] = {}
    for t in isl:
        gruplar.setdefault(t["giris"], []).append(t)
    for g, bacak in gruplar.items():
        g = pd.Timestamp(g)
        if g not in E.index:
            continue
        adet = float(E.loc[g]) / float(tq.loc[g])
        sat = {pd.Timestamp(b["cikis"]): float(b["pay"]) for b in bacak
               if not str(b["cikis"]).startswith("AÇIK")}
        for t in cal[cal >= g]:
            if t in sat:
                adet = 0.0 if sat[t] >= 1.0 else adet * (1 - sat[t])
            if adet <= 1e-12:
                break
            V.loc[t] = adet * float(tq.loc[t])
    return V


def ayar_dogrula(p: dict | None) -> dict | None:
    """Arayüz parametresi → doğrulanmış ayar. None/kapali → None."""
    if not p:
        return None
    hazir = str(p.get("hazir", "") or "")
    if hazir in ("", "kapali"):
        return None
    a = dict(VARSAYILAN)
    if hazir != "ozel":
        if hazir not in HAZIR:
            raise ValueError(f"sigorta: bilinmeyen hazır ayar '{hazir}'")
        a.update(HAZIR[hazir])
    for k in VARSAYILAN:
        if k in p and p[k] not in (None, "") and (hazir == "ozel" or k in
                                                   ("tetik", "tetik_esik", "skew", "iv_carpan", "spread")):
            a[k] = p[k]
    for k in ("otm", "alt_otm", "call_otm", "dte", "tut", "h", "tetik_esik", "iv_carpan", "spread"):
        a[k] = float(a[k])
    a["dte"] = int(a["dte"]); a["tut"] = int(a["tut"])
    if a["tur"] not in ("put", "spread", "collar"):
        raise ValueError("sigorta türü: put, spread veya collar")
    if not (0 <= a["otm"] <= 30):
        raise ValueError("put OTM %0-30 arası olmalı")
    if a["tur"] == "spread" and not (a["otm"] < a["alt_otm"] <= 50):
        raise ValueError("spread'de alt bacak, üst bacaktan daha OTM olmalı (≤%50)")
    if a["tur"] == "collar" and not (0 < a["call_otm"] <= 50):
        raise ValueError("collar call OTM %0-50 arası olmalı")
    if not (14 <= a["dte"] <= 365):
        raise ValueError("vade 14-365 takvim günü olmalı")
    if not (5 <= a["tut"] <= 250):
        raise ValueError("yenileme 5-250 işlem günü olmalı")
    if a["tut"] * 7 / 5 > a["dte"] + 3:
        raise ValueError("yenileme süresi vadeyi aşıyor — opsiyon önce dolar")
    if not (0.1 <= a["h"] <= 2.0):
        raise ValueError("kapsam (h) 0,1-2 arası olmalı")
    if a["tetik"] not in ("hep", "skor", "uzama"):
        raise ValueError("tetik: hep, skor veya uzama")
    if a["skew"] not in ("karma", "sakin", "stres"):
        raise ValueError("skew: karma, sakin veya stres")
    if not (0.5 <= a["iv_carpan"] <= 2.0):
        raise ValueError("IV çarpanı 0,5-2 arası olmalı")
    if not (0 <= a["spread"] <= 30):
        raise ValueError("spread %0-30 arası olmalı")
    return a


def bacaklar(a: dict) -> list[tuple[str, float, int]]:
    m = 1 - a["otm"] / 100
    if a["tur"] == "put":
        return [("p", m, 1)]
    if a["tur"] == "spread":
        return [("p", m, 1), ("p", 1 - a["alt_otm"] / 100, -1)]
    return [("p", m, 1), ("c", 1 + a["call_otm"] / 100, -1)]


def ad(a: dict) -> str:
    v = f"{a['dte']}g vade, {a['tut']} işlem gününde yenile"
    if a["tur"] == "put":
        s = f"%{a['otm']:.0f} OTM put"
    elif a["tur"] == "spread":
        s = f"put spread %{a['otm']:.0f}/%{a['alt_otm']:.0f} OTM"
    else:
        s = f"collar: %{a['otm']:.0f} OTM put al + %{a['call_otm']:.0f} OTM call sat"
    t = {"hep": "her pozisyonda",
         "skor": f"yalnız skor<%{a['tetik_esik']:.0f} iken aç",
         "uzama": f"yalnız QQQ EMA200'den >%{a['tetik_esik']:.0f} uzakken aç"}[a["tetik"]]
    return f"{s} · {v} · kapsam {a['h']:.1f}× · {t}"


# ------------------------------------------------------------------ motor
def uygula(r: dict, qqq_close: pd.Series, tqqq_close: pd.Series, score: pd.Series,
           nakit: pd.Series | None, a: dict, vxn_seri: pd.Series, ema200: pd.Series) -> dict:
    E = r["equity"]; cal = E.index
    S = qqq_close.reindex(cal)
    V = pozisyon_degeri(r, tqqq_close)
    iv = vxn_seri.reindex(vxn_seri.index.union(cal)).ffill(limit=5).reindex(cal) / 100.0
    rf = ((nakit.reindex(nakit.index.union(cal)).ffill().reindex(cal) / 100.0).fillna(0.0)
          if nakit is not None else pd.Series(0.0, index=cal))
    sk = score.reindex(cal); uz = S / ema200.reindex(cal) - 1
    if a["tetik"] == "hep":
        izin = pd.Series(True, index=cal)
    elif a["tetik"] == "skor":
        izin = (sk < a["tetik_esik"]).fillna(False)
    else:
        izin = (uz > a["tetik_esik"] / 100).fillna(False)
    bac = bacaklar(a)
    sp = a["spread"] / 100.0

    def bacak_degeri(tip, K, vade, t):
        kal = (vade - t).days
        if kal <= 0:
            return max(K - S[t], 0.0) if tip == "p" else max(S[t] - K, 0.0)
        v = iv[t] * 100
        s = iv[t] * a["iv_carpan"] * oran(skew_tablosu(a["skew"], v), K / S[t], kal)
        return float(bs(S[t], K, kal / 365, rf[t], s, TEMETTU, tip))

    def deger(acik, t):
        return sum(n * bacak_degeri(tp, K, acik["vade"], t) for tp, K, n in acik["bacak"])

    def surtunme(acik, t):
        return sum(abs(n) * bacak_degeri(tp, K, acik["vade"], t) for tp, K, n in acik["bacak"]) * sp / 2

    Eh = float(E.iloc[0]); O = 0.0; acik = None
    seri, olaylar = [], []
    poz_gun = kapsam_gun = 0
    spread_top = prim_top = net_top = 0.0
    vxn_yok = 0
    for k, t in enumerate(cal):
        if k > 0:
            rb = float(E.iloc[k] / E.iloc[k - 1] - 1)
            Eh = (Eh - O) * (1 + rb)
            if acik:
                O = deger(acik, t)
            Eh += O
        pozda = V[t] > 0
        if pozda:
            poz_gun += 1; kapsam_gun += 1 if acik else 0
        yenile = acik and (k - acik["k"] >= a["tut"] or (acik["vade"] - t).days <= 1)
        if acik and ((not pozda) or yenile):
            c = surtunme(acik, t)
            Eh -= c; spread_top += c; net_top += O - acik["O0"]
            olaylar.append({"acilis": str(acik["t"].date()), "kapanis": str(t.date()),
                            "prim": round(acik["O0"], 2), "kapanis_deger": round(O, 2),
                            "kar": round(O - acik["O0"], 2),
                            "neden": "pozisyon kapandı" if not pozda else "yenileme"})
            O = 0.0; acik = None
        if pozda and not acik and bool(izin[t]):
            if not np.isfinite(iv[t]):
                vxn_yok += 1
            else:
                nominal = a["h"] * KALDIRAC * (V[t] / E[t]) * Eh
                adet = nominal / S[t]
                yeni = {"t": t, "k": k, "vade": t + pd.Timedelta(days=a["dte"]),
                        "bacak": [(tp, S[t] * m, yon * adet) for tp, m, yon in bac]}
                O = deger(yeni, t); yeni["O0"] = O
                c = surtunme(yeni, t)
                Eh -= c; spread_top += c; prim_top += max(O, 0.0)
                acik = yeni
        seri.append(Eh)
    if acik:
        olaylar.append({"acilis": str(acik["t"].date()), "kapanis": f"AÇIK ({cal[-1].date()})",
                        "prim": round(acik["O0"], 2), "kapanis_deger": round(O, 2),
                        "kar": round(O - acik["O0"], 2), "neden": "açık"})
        net_top += O - acik["O0"]
    eh = pd.Series(seri, index=cal)
    return {"equity": eh, "olaylar": olaylar, "kapsam": kapsam_gun / max(poz_gun, 1),
            "spread_top": spread_top, "prim_top": prim_top, "net_opsiyon": net_top,
            "vxn_yok_gun": vxn_yok}


def _olcu(e: pd.Series) -> dict:
    e = e.dropna()
    yil = max((e.index[-1] - e.index[0]).days / 365.25, 1e-9)
    cagr = (e.iloc[-1] / e.iloc[0]) ** (1 / yil) - 1
    dds = e / e.cummax() - 1
    dd = float(dds.min())
    return {"cagr": round(cagr * 100, 1), "max_dd": round(dd * 100, 1),
            "cagr_dd": round(cagr / -dd, 2) if dd < 0 else None,
            "final": round(float(e.iloc[-1]), 0), "dd_tarih": str(dds.idxmin().date())}


OLAY_PENCERE = [("2010 testere", "2010-04-01", "2010-12-31"), ("2011 yaz", "2011-07-01", "2011-12-31"),
                ("2018 Q4", "2018-09-01", "2019-01-31"), ("2020 Covid", "2020-02-01", "2020-05-31"),
                ("2022", "2022-01-01", "2022-12-31"), ("2025 Nisan", "2025-02-01", "2025-06-30")]


def rapor(r: dict, d: dict, reg: pd.DataFrame, a: dict, ema200: pd.Series) -> dict:
    """API bloğu: ayar, ölçüt kıyası, sigortalı eğri, olay ve yıl tabloları."""
    s, uyari = vxn()
    sonuc = uygula(r, d["qqq"]["close"], d["tqqq"]["close"], reg["score"], d.get("nakit"),
                   a, s, ema200)
    E, Eh = r["equity"], sonuc["equity"]
    yil = lambda x: x.resample("YE").last()
    yb, yh = yil(E), yil(Eh)
    ilk = E.iloc[0]
    yillar = []
    for i, t in enumerate(yb.index):
        on_b = yb.iloc[i - 1] if i else ilk
        on_h = yh.iloc[i - 1] if i else ilk
        rb = (yb.iloc[i] / on_b - 1) * 100; rh = (yh.iloc[i] / on_h - 1) * 100
        yillar.append({"yil": int(t.year), "belge": round(rb, 1), "sigortali": round(rh, 1),
                       "fark": round(rh - rb, 1)})
    olay = []
    for ad_, a_, b_ in OLAY_PENCERE:
        x, y = E.loc[a_:b_], Eh.loc[a_:b_]
        if len(x) > 5:
            olay.append({"olay": ad_, "belge": round(float((x / x.cummax() - 1).min() * 100), 1),
                         "sigortali": round(float((y / y.cummax() - 1).min() * 100), 1)})
    uyarilar = [u for u in [uyari] if u]
    if sonuc["vxn_yok_gun"]:
        uyarilar.append(f"{sonuc['vxn_yok_gun']} gün VXN yok (VXN 2009-09'da başlar) — o günlerde sigorta açılamadı")
    return {
        "ayar": a, "ad": ad(a),
        "belge": _olcu(E), "sigortali": _olcu(Eh),
        "servet_orani": round(float(Eh.iloc[-1] / E.iloc[-1]), 3),
        "kapsam_pct": round(sonuc["kapsam"] * 100, 1),
        "spread_top": round(sonuc["spread_top"], 0), "prim_top": round(sonuc["prim_top"], 0),
        "net_opsiyon": round(sonuc["net_opsiyon"], 0),
        "n_sigorta": len(sonuc["olaylar"]),
        "equity": [round(float(v), 2) for v in Eh.values],
        "yillar": yillar, "olaylar": olay,
        "son_alimlar": sonuc["olaylar"][-8:],
        "vxn_son": str(s.index[-1].date()),
        "uyarilar": uyarilar,
    }
