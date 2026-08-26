"""master_lab.py — 🏆 USTA-5: ölçümle seçilmiş bileşenlerden kurulmuş yöntem.

Bu dosya yeni bir FİKİR değil; beş mevcut yöntemin (Sarkaç-14 · Rejim-5 ·
Makro-5 · Deney-5 · Belge-5) parçaları aynı motorda tek tek açılıp kapatılarak
ölçüldü ve KAZANAN bileşenler burada birleştirildi. Her seçimin arkasındaki
rakam aşağıda yazıyor — hiçbiri zevk meselesi değil.

ÖLÇÜM ÖZETİ (2010-02-11 → 2026-08-21, hepsi AYNI motorda, CAGR/DD ile)
----------------------------------------------------------------------
  · dip alımı            : 0,91 → 0,58 (kapalıyken)   → EN BÜYÜK tek bileşen
  · belge/piyasa skoru   : 0,74 (skorsuz) → 0,91      → +0,17
  · makro (FRED) skoru   : 0,74 → 0,84                → +0,11
  · rejim (fiyat) skoru  : 0,74 → 0,45                → ZARARLI, alınmadı
  · deney (arama) skoru  : 0,74 → 1,29 AMA aşırı-uyum → alınmadı (bkz. aşağı)
  · yarım satış          : 0,89 → 0,91                → +0,02, Sharpe 1,09→1,19
  · gelişen hafta okuma  : 0,89 (kapanmış) → 0,91     → +0,02
  · oynaklık hedefleme   : 0,91 → 0,98, MaxDD −60,9 → −38,6

ALINMAYANLAR VE SEBEPLERİ (hepsi ölçüldü, hepsi elendi)
--------------------------------------------------------
  · 🔬 Deney-5 faktör seti: ham sayısı en iyi (1,29) ama tek serisi
    değiştirilmiş 65 komşunun HİÇBİRİ tepeye ulaşamıyor ve oynaklık
    hedeflemesiyle KÖTÜLEŞİYOR (1,29 → 1,03). Sağlam kenar birleşir.
  · min(belge, makro) "iki skor da onaylasın": 1,22 ile en iyi görünüyordu.
    ELENDİ — operatör genelleşmiyor (min(belge,deney) 1,04 · min(makro,deney)
    1,05 · min(belge,rejim) 0,58) ve belge'nin giriş eşiğini %60 yapmak 1,18
    veriyor. Yani bilgi değil, kılık değiştirmiş eşik yükseltmesi.
  · Ertesi-gün-açılış dolumu (Belge-5'in konvansiyonu): 4,5-6,7 CAGR puanı
    yiyor. Konvansiyon, kenar değil.
  · Rejim-5'in fiyat faktörleri: skorsuz tabanın 0,29 ALTINDA.

KURALLAR — Makro-5/Belge-5 ile BİREBİR AYNI (kanıtlanmış omurga korundu)
------------------------------------------------------------------------
    NORMAL GİRİŞ : skor >= %50  VE  QQQ > EMA200  VE  haftalık RSI > 50
    DİP GİRİŞİ   : haftalık RSI < 40  VE  skor >= %20      (EMA200 aranmaz)
    YARIM SATIŞ  : %100 kârda pozisyonun %50'si, pozisyon başına BİR KEZ
    ÇIKIŞ        : skor < %30  VEYA  QQQ < EMA200  VEYA  haftalık RSI < 45
    DİP MODU     : dip alımından sonra EMA200 çıkışı ASKIDA; fiyat ortalamanın
                   üstüne dönünce yeniden kurulur. Askıdayken üç koruma:
                   skor < %10 · zarar > %30 · 60 günde toparlanmama.
    HİSTEREZİS   : RSI 45/50 · skor %30/%50

TEK YENİ KURAL: OYNAKLIK HEDEFLEME (şartnameye EK)
---------------------------------------------------
    oran = min(1, VOL_HEDEF / TQQQ'nun 20 günlük yıllıklaştırılmış oynaklığı)
    oran VOL_BANT kadar saparsa pozisyon yeniden boyutlanır.
Giriş/çıkış kurallarının HİÇBİRİ değişmez; yalnız pozisyon BÜYÜKLÜĞÜ.
Orijinal şartnamede yeniden dengeleme YOKTU → bu bir EKTİR, arayüzde de öyle
yazar. Gerekçe ölçülmüş: ızgara 20-40 arası PLATO (uçurum değil) ve
KONTROL SINAVINI geçiyor — aynı çukurda "sadece daha az tut" kolundan
+1,5…+7,7 CAGR puanı önde. Yani kaldıraç kısmakla açıklanamıyor.

SKOR: Belge-5'in beş PİYASA faktörü (belge_lab'den içe aktarılır, kopyalanmaz)
  KRE  HYG toplam getirisi > kendi EMA200'ü
  GEN  QQQE (eşit ağırlıklı NDX) > kendi EMA200'ü
  DOL  Dolar endeksi (DTWEXBGS) < kendi EMA100'ü
  REE  10Y reel faizin (DFII10) 20 günlük değişimi <= 0
  LİK  (WALCL − WTREGEN − RRPONTSYD) 20 günde artıyor
Skor = yeşil / HESAPLANABİLİR faktör, sonra 5 gün ortalama.

BİLİNEN ZAYIFLIKLAR — gizlenmiyor
----------------------------------
  1. 2010-2015 penceresinde CAGR/DD 0,82; QQQ al-tut aynı pencerede 1,08.
     Sebep: QQQE 2012-03-21'de başlıyor, skor o dönemde DÖRT faktörle koşuyor.
  2. Faktör seti DIŞ KAYNAKLI ve kaynak belge kendi içinde 24 alternatif
     denediğini yazıyor → seçim yanlılığını devralıyoruz.
  3. Oynaklık hedefleme şartnameye EKTİR.
  4. Her şey tek bir 16,5 yıllık yol üzerinde ölçüldü; gerçek beklenti
     bu rakamların ALTINDADIR.

CANLI SİSTEME DOKUNMAZ. Veriyi belge_lab'in önbelleğinden alır.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# Gösterge matematiği ve HTTP: tek kaynaktan. Kopyalamak iki motorun sessizce
# ayrışmasına yol açardı (dd_lab dersi).
from tqqq_rejim import _monthly_table, _num, ema, weekly_rsi_daily
# Faktör tanımları ve skor: Belge-5'ten AYNEN. Değiştirilmedi.
from belge_lab import FAKTORLER, NEDEN, regime_score, _data as _belge_data

# ---- kurallar (Makro-5/Belge-5 ile aynı; test bunu DOĞRULUYOR) ----------
SCORE_BUY = 50.0
SCORE_EXIT = 30.0
SCORE_DIP = 20.0
SCORE_DIP_EXIT = 10.0
RSI_BUY = 50.0
RSI_EXIT = 45.0
RSI_DIP = 40.0
DIP_LOSS_STOP = 30.0
RECOVERY_DAYS = 60
HALF_GAIN = 100.0     # kâr satışı eşiği (%); 0 = kapalı
HALF_FRAC = 0.50      # eşiğe gelince pozisyonun ne kadarı satılır (1,0 = tamamı)
TP_BEKLE = "kapali"   # TP tam çıkıştan sonra yeniden girişi bekletme kipi
EMA_LEN = 200
WRSI_LEN = 14

# ---- Usta-5'in kendi ayarları (hepsi ölçümle seçildi) ------------------
VOL_HEDEF = 35.0      # ızgara: 25→0,89 · 30→0,97 · 35→0,98 · 40→0,96 · 50→0,86
VOL_BANT = 0.20       # ızgara: %10→0,88 · %20→0,94 · %30→0,89 · %50→0,85
VOL_WIN = 20          # gerçekleşen oynaklık penceresi (işlem günü)
MALIYET_BPS = 5.0     # 0 bps → 0,98 · 5 → 0,98 · 10 → 0,96 (dayanıklı)
GUN_SAYIMI = 360.0    # nakit faizi ACT/360 (hazine bonosu konvansiyonu)

SIGNAL_SYM = "QQQ"
TRADE_SYM = "TQQQ"
INITIAL_CAPITAL = 10_000.0


def _oran(vol_deger, vol_hedef):
    """Pozisyon oranı. Hedef 0 ise (kapalı) her zaman 1.0."""
    if not vol_hedef or vol_hedef <= 0:
        return 1.0
    if not np.isfinite(vol_deger) or vol_deger <= 0:
        return 1.0
    return min(1.0, float(vol_hedef) / float(vol_deger))


# =========================================================================
# BACKTEST
# =========================================================================
def backtest(qqq_df, tqqq_df, score, nakit, start=None, end=None,
             capital=INITIAL_CAPITAL, ema_len=EMA_LEN, wrsi_len=WRSI_LEN,
             weekly_mode="developing", vol_hedef=VOL_HEDEF, vol_bant=VOL_BANT,
             vol_win=VOL_WIN, maliyet_bps=MALIYET_BPS, nakit_faiz=True,
             bilesik=True, sinyal_kaydir=0,
             half_gain=HALF_GAIN, half_frac=HALF_FRAC,
             tp_bekle=TP_BEKLE) -> dict:
    """Usta-5'in durum makinesi.

    ZAMANLAMA: karar barın KAPANIŞINDA verilir, dolum AYNI kapanıştan yapılır
    (Makro-5/Rejim-5 konvansiyonu). Ertesi-gün-açılış ölçüldü ve 4,5-6,7 CAGR
    puanı yediği için ALINMADI.

    AYNI BARDA HEM ÇIKIŞ HEM GİRİŞ YOK: alım yalnız bar BAŞINDA nakitte
    olunan barlarda değerlendirilir.

    KESİN KARŞILAŞTIRMA: `>` ve `<`; eşitlik hiçbir işlem tetiklemez.

    `vol_hedef=0` → oynaklık katmanı tamamen kapanır ve motor Makro-5'in
    davranışına birebir döner (test bunu doğruluyor).

    `bilesik=False` → KONTROL KOLU: pozisyon hep BAŞLANGIÇ sermayesinden
    boyutlanır, kâr yeniden yatırılmaz.

    `sinyal_kaydir`: sağlamlık sınavı. −1 = bir gün SONRANIN verisi
    (look-ahead, iyileşmeli), +1 = bir gün gecikmeli (kötüleşmeli).
    """
    qc_full = qqq_df["close"] if isinstance(qqq_df, pd.DataFrame) else qqq_df
    tc_full = tqqq_df["close"] if isinstance(tqqq_df, pd.DataFrame) else tqqq_df
    qema = ema(qc_full, ema_len)
    wrsi = weekly_rsi_daily(qc_full, wrsi_len, weekly_mode)

    cal = qc_full.index.intersection(tc_full.index)
    if start:
        cal = cal[cal >= pd.Timestamp(start)]
    if end:
        cal = cal[cal <= pd.Timestamp(end)]
    if len(cal) < 2:
        raise ValueError("pencere çok kısa")

    # Gerçekleşen oynaklık TAM seride hesaplanıp pencereye kırpılır (ısınma).
    lr = np.log(tc_full.astype(float)).diff()
    vol_s = (lr.rolling(int(vol_win)).std() * np.sqrt(252) * 100).reindex(cal)

    k = int(sinyal_kaydir)
    px = tc_full.reindex(cal)
    qc = qc_full.reindex(cal).shift(k)
    qe = qema.reindex(cal).shift(k)
    rw = wrsi.reindex(cal).shift(k)
    sw = score.reindex(cal).shift(k)
    fz = (nakit.reindex(nakit.index.union(cal)).ffill().reindex(cal)
          if nakit is not None else pd.Series(np.nan, index=cal))
    at = {d: i for i, d in enumerate(cal)}
    mal = float(maliyet_bps) / 10_000.0

    cash, shares = float(capital), 0.0
    pos = None
    trades, eq, marks, agirlik = [], [], [], []
    tp_kilit = False              # TP tam çıkıştan sonra normal alım kilidi
    days_in = n_dengeleme = 0
    faiz_kazanc = maliyet_top = 0.0

    def taban(varlik):
        return varlik if bilesik else min(float(capital), varlik)

    def sat(d, p, frac, why):
        nonlocal cash, shares, maliyet_top
        qty = shares if frac >= 1.0 else shares * frac
        net = p * (1 - mal)
        cash += qty * net
        maliyet_top += qty * p * mal
        shares -= qty
        trades.append({"giris": str(pos["dt"].date()), "cikis": str(d.date()),
                       "tur": pos["kind"], "pay": frac,
                       "giris_fiyat": round(pos["px"], 4),
                       "cikis_fiyat": round(p, 4),
                       "bar": at[d] - at[pos["dt"]],
                       "getiri_pct": round((p / pos["px"] - 1) * 100, 2),
                       "kar": round(qty * (net - pos["basis"]), 2), "neden": why})

    for i, d in enumerate(cal):
        p = float(px.loc[d])

        # ---- 1) NAKİT FAİZİ: önceki kapanışta bilinen oran, geçen takvim günü
        if i > 0 and nakit_faiz and cash > 0.0:
            r = float(fz.iloc[i - 1])
            if np.isfinite(r) and r > 0:
                ek = cash * (r / 100.0) * ((cal[i] - cal[i - 1]).days / GUN_SAYIMI)
                cash += ek
                faiz_kazanc += ek

        s = float(sw.loc[d]); rr = float(rw.loc[d])
        c = float(qc.loc[d]); e = float(qe.loc[d])
        above = np.isfinite(c) and np.isfinite(e) and c > e
        below = np.isfinite(c) and np.isfinite(e) and c < e
        was_flat = shares == 0.0

        # ---- 2) ÇIKIŞ / YARIM SATIŞ
        if shares > 0.0 and np.isfinite(p):
            if above and pos["kind"] == "dip":
                pos["rearmed"] = True

            # KÂR SATIŞI: eşiğe gelince pozisyonun bir kısmı (ya da tamamı).
            # Pozisyon başına BİR KEZ. half_frac 1,0 ise pozisyon tamamen
            # kapanır — o durumda aşağıdaki çıkış mantığı ARTIK POZİSYONSUZ
            # kalır, bu yüzden shares>0 koşuluna alındı.
            if (half_gain > 0 and (not pos["half"])
                    and p > pos["px"] * (1 + half_gain / 100.0)):
                oran = min(float(half_frac), 1.0)
                sat(d, p, oran, f"+%{half_gain:.0f} kâr satışı (%{oran * 100:.0f})")
                pos["half"] = True
                if oran >= 1.0:
                    marks.append((d, "sat"))
                    pos, shares = None, 0.0
                    # Ölçüldü: tam çıkışlı TP'lerin HEPSİ 1 bar sonra geri
                    # giriliyordu (10/10) — yani saf gidiş-dönüş. Kilit açıkken
                    # normal alım, şartlar önce bozulana kadar beklet.
                    tp_kilit = tp_bekle != "kapali"
                else:
                    marks.append((d, "yarim"))

            why = None
            if shares > 0.0:
                held = at[d] - at[pos["dt"]]
                if pos["kind"] == "normal":
                    if np.isfinite(s) and s < SCORE_EXIT:
                        why = f"skor<%{SCORE_EXIT:.0f}"
                    elif below:
                        why = f"QQQ<EMA{ema_len}"
                    elif np.isfinite(rr) and rr < RSI_EXIT:
                        why = f"hRSI<{RSI_EXIT:.0f}"
                else:
                    if np.isfinite(s) and s < SCORE_DIP_EXIT:
                        why = f"skor<%{SCORE_DIP_EXIT:.0f}"
                    elif p < pos["px"] * (1 - DIP_LOSS_STOP / 100.0):
                        why = f"zarar>%{DIP_LOSS_STOP:.0f}"
                    elif held >= RECOVERY_DAYS and p < pos["px"]:
                        why = f"{RECOVERY_DAYS}g toparlanma yok"
                    elif pos["rearmed"] and below:
                        why = f"QQQ<EMA{ema_len} (yeniden aktif)"
            if why:
                sat(d, p, 1.0, why)
                marks.append((d, "sat"))
                pos, shares = None, 0.0

        # ---- 3) ALIM (yalnız bar başında nakitteysek)
        if was_flat and shares == 0.0 and np.isfinite(p) and p > 0:
            # KİLİT AÇILIŞI: şartlar önce bozulmalı. İki ölçüt seçilebilir —
            # "satis": normal çıkış şartı fiilen tetiklensin (skor<%30 · QQQ
            #          EMA200 altına · haftalık RSI<45)
            # "alim" : alım şartı bir kez YANLIŞ olsun (daha gevşek)
            # Alım ve satış şartları birbirini dışladığı için kilit açıldığı
            # barda zaten alım olamaz; en erken sonraki bar.
            if tp_kilit:
                if tp_bekle == "satis":
                    if ((np.isfinite(s) and s < SCORE_EXIT) or below
                            or (np.isfinite(rr) and rr < RSI_EXIT)):
                        tp_kilit = False
                elif not (np.isfinite(s) and np.isfinite(rr)
                          and s >= SCORE_BUY and above and rr > RSI_BUY):
                    tp_kilit = False
            kind = None
            if np.isfinite(rr) and np.isfinite(s) and rr < RSI_DIP and s >= SCORE_DIP:
                kind = "dip"
            elif (np.isfinite(s) and np.isfinite(rr)
                  and s >= SCORE_BUY and above and rr > RSI_BUY
                  and not tp_kilit):          # kilitliyken normal alım yok
                kind = "normal"
            if kind:
                o = _oran(vol_s.loc[d] if d in vol_s.index else np.nan, vol_hedef)
                yatirim = min(cash, taban(cash) * o)
                birim = p * (1 + mal)
                shares = yatirim / birim
                maliyet_top += yatirim * mal / (1 + mal)
                cash -= yatirim
                pos = {"px": p, "dt": d, "kind": kind, "half": False,
                       "rearmed": bool(above), "basis": birim}
                marks.append((d, kind))

        # ---- 4) OYNAKLIK DENGELEMESİ (kurallardan SONRA; alım-satım kararı değil)
        if vol_hedef and vol_hedef > 0 and shares > 0.0 and np.isfinite(p) and p > 0:
            varlik = cash + shares * p
            o = _oran(vol_s.loc[d] if d in vol_s.index else np.nan, vol_hedef)
            hedef_pay = taban(varlik) * o / p
            if hedef_pay > 0 and abs(hedef_pay - shares) / shares > vol_bant:
                if hedef_pay < shares:
                    q = shares - hedef_pay
                    cash += q * p * (1 - mal)
                    maliyet_top += q * p * mal
                else:
                    q = hedef_pay - shares
                    yeni = q * p * (1 + mal)
                    if yeni > cash:                     # olmayan parayla alınmaz
                        q = cash / (p * (1 + mal)); yeni = cash
                    pos["basis"] = ((shares * pos["basis"] + q * p * (1 + mal))
                                    / (shares + q)) if (shares + q) > 0 else pos["basis"]
                    cash -= yeni
                    maliyet_top += q * p * mal
                    hedef_pay = shares + q
                shares = hedef_pay
                n_dengeleme += 1

        varlik = cash + shares * (p if np.isfinite(p) else 0.0)
        if shares > 0.0:
            days_in += 1
            agirlik.append(shares * p / varlik if varlik > 0 else 0.0)
        eq.append((d, varlik))

    acik = None
    if shares > 0.0:
        d = cal[-1]; p = float(px.loc[d])
        acik = {"giris": str(pos["dt"].date()), "cikis": f"AÇIK ({d.date()})",
                "tur": pos["kind"], "pay": 1.0,
                "giris_fiyat": round(pos["px"], 4), "cikis_fiyat": round(p, 4),
                "bar": at[d] - at[pos["dt"]],
                "getiri_pct": round((p / pos["px"] - 1) * 100, 2),
                "kar": round(shares * (p - pos["basis"]), 2), "neden": "AÇIK"}

    return {"equity": pd.Series(dict(eq)).sort_index(), "trades": trades,
            "acik": acik, "exposure": days_in / len(cal), "calendar": cal,
            "marks": marks, "score": sw, "wrsi": rw, "ema": qe, "tqqq": px,
            "n_dengeleme": n_dengeleme, "faiz": faiz_kazanc,
            "maliyet": maliyet_top,
            "ort_agirlik_tum": float(np.sum(agirlik) / len(cal)) if len(cal) else 0.0}


def stats(equity, trades, acik=None, exposure=None, capital=INITIAL_CAPITAL, r=None):
    eq = equity.dropna()
    yil = max((eq.index[-1] - eq.index[0]).days / 365.25, 1e-9)
    son = float(eq.iloc[-1])
    dds = (eq / eq.cummax() - 1) * 100
    dd = float(dds.min())
    allt = list(trades) + ([acik] if acik else [])
    kaz = [t for t in allt if t["kar"] > 0]
    rr = eq.pct_change().dropna()
    cagr = ((son / capital) ** (1 / yil) - 1) * 100
    out = {"roi": (son / capital - 1) * 100, "cagr": cagr, "maxdd": dd,
           "cagr_dd": cagr / abs(dd) if dd else 0.0,
           "sharpe": (float(rr.mean() / rr.std(ddof=1) * np.sqrt(252))
                      if rr.std(ddof=1) > 0 else 0.0),
           "islem": len(allt),
           "isabet": 100 * len(kaz) / len(allt) if allt else 0.0,
           "piyasada": 100 * exposure if exposure is not None else 100.0,
           "son": son, "medyan_dd": float(dds.median()),
           "dd20_gun_pct": float((dds < -20).mean() * 100)}
    if r is not None:
        out.update({"ort_pozisyon": 100 * r["ort_agirlik_tum"],
                    "faiz": r["faiz"], "maliyet": r["maliyet"],
                    "dengeleme": r["n_dengeleme"]})
    return out


def buy_hold(price, cal, capital=INITIAL_CAPITAL):
    p = price.reindex(cal).ffill()
    return capital * p / float(p.dropna().iloc[0])


# =========================================================================
# API — dashboard sözleşmesi (Rejim-5/Makro-5/Belge-5 ile aynı)
# =========================================================================
def _period_start(period, end_ts):
    m = {"1y": 365, "2y": 730, "5y": 1826, "10y": 3652}
    return end_ts - pd.Timedelta(days=m.get(str(period), 730))


def _chart(r, reg, qqq, tqqq, cal):
    qv = [_num(v) for v in qqq.reindex(cal)]
    tv = [_num(v) for v in tqqq.reindex(cal)]
    ev = [_num(v) for v in r["ema"].reindex(cal)]
    sv = [_num(v, 1) for v in r["score"].reindex(cal)]
    rv = [_num(v, 1) for v in r["wrsi"].reindex(cal)]
    dates = [str(d.date()) for d in cal]
    mk = {}
    for d, kind in r["marks"]:
        mk.setdefault(str(d.date()), set()).add(kind)
    pick = lambda k: [qv[i] if k in mk.get(dates[i], ()) else None for i in range(len(cal))]
    last = cal[-1]
    snap = []
    for key, f in FAKTORLER.items():
        v = reg[key].get(last, np.nan)
        snap.append({"key": key, "title": f.aciklama, "ad": f.ad,
                     "kod": " · ".join(f.seriler), "kural": f.aciklama,
                     "neden": NEDEN.get(key, ""),
                     "on": (None if not np.isfinite(v) else bool(v >= 0.5))})
    return {"dates": dates, "qqq": qv, "tqqq": tv, "ema": ev, "score": sv, "wrsi": rv,
            "buy_normal": pick("normal"), "buy_dip": pick("dip"),
            "sell_px": pick("sat"), "half_px": pick("yarim"),
            "ema_len": EMA_LEN, "wrsi_len": WRSI_LEN,
            "th": {"score_buy": SCORE_BUY, "score_exit": SCORE_EXIT,
                   "score_dip": SCORE_DIP, "score_dip_exit": SCORE_DIP_EXIT,
                   "rsi_buy": RSI_BUY, "rsi_exit": RSI_EXIT, "rsi_dip": RSI_DIP},
            "factors": snap, "last_score": _num(r["score"].iloc[-1], 1),
            "n_buy": sum(1 for _d, k in r["marks"] if k in ("normal", "dip")),
            "n_sell": sum(1 for _d, k in r["marks"] if k == "sat"),
            "n_half": sum(1 for _d, k in r["marks"] if k == "yarim")}


def run_api(params: dict) -> dict:
    p = params or {}
    vh = float(p.get("vol_hedef", VOL_HEDEF) or 0)
    if vh and not (10 <= vh <= 200):
        raise ValueError("Hedef oynaklık %10-%200 arası olmalı (0 = kapalı)")
    vb = float(p.get("vol_bant", VOL_BANT) or VOL_BANT)
    if not (0.02 <= vb <= 1.0):
        raise ValueError("Dengeleme bandı %2-%100 arası olmalı")
    bps = float(p.get("maliyet_bps", MALIYET_BPS))
    if not (0 <= bps <= 100):
        raise ValueError("İşlem maliyeti 0-100 bps arası olmalı")
    wmode = p.get("weekly_mode", "developing")
    if wmode not in ("developing", "closed"):
        raise ValueError("weekly_mode: 'developing' veya 'closed'")
    hg = float(p.get("half_gain", HALF_GAIN) or 0)
    if hg and not (5 <= hg <= 1000):
        raise ValueError("Kâr satışı eşiği %5-%1000 arası olmalı (0 = kapalı)")
    hs = float(p.get("half_sell", HALF_FRAC * 100))
    if not (1 <= hs <= 100):
        raise ValueError("Satılacak oran %1-%100 arası olmalı")
    tpb = str(p.get("tp_bekle", TP_BEKLE) or "kapali")
    if tpb not in ("kapali", "satis", "alim"):
        raise ValueError("tp_bekle: 'kapali', 'satis' veya 'alim'")
    faiz = bool(p.get("nakit_faiz", True))
    bilesik = bool(p.get("bilesik", True))
    cap = float(p.get("initial_capital", INITIAL_CAPITAL))

    d = _belge_data()
    qqq_df, tqqq_df = d["qqq"], d["tqqq"]
    reg = regime_score(d, qqq_df.index)
    full = qqq_df.index.intersection(tqqq_df.index)

    end_ts = pd.Timestamp(p["end_date"]) if p.get("end_date") else full[-1]
    if p.get("start_date") and p.get("end_date"):
        start_ts, date_range = pd.Timestamp(p["start_date"]), True
    else:
        start_ts, date_range = max(_period_start(p.get("period", "2y"), end_ts), full[0]), False

    r = backtest(qqq_df, tqqq_df, reg["score"], d["nakit"],
                 start=str(start_ts.date()), end=str(end_ts.date()), capital=cap,
                 weekly_mode=wmode, vol_hedef=vh, vol_bant=vb,
                 maliyet_bps=bps, nakit_faiz=faiz, bilesik=bilesik,
                 half_gain=hg, half_frac=hs / 100.0, tp_bekle=tpb)
    cal = r["calendar"]
    allt = r["trades"] + ([r["acik"]] if r["acik"] else [])
    m = stats(r["equity"], r["trades"], r["acik"], r["exposure"], cap, r)

    qc, tc = qqq_df["close"], tqqq_df["close"]
    bench = buy_hold(qc, cal, capital=cap)
    bm = stats(bench, [], exposure=1.0, capital=cap)
    eq = r["equity"]
    equity = [{"date": str(dt.date()), "equity": round(float(v), 2),
               "spy": (round(float(bench.loc[dt]), 2)
                       if dt in bench.index and np.isfinite(bench.loc[dt]) else None)}
              for dt, v in eq.items()]
    kaz = [t for t in allt if t["kar"] > 0]
    zar = [t for t in allt if t["kar"] <= 0]
    gp = sum(t["kar"] for t in kaz); gl = abs(sum(t["kar"] for t in zar))
    trades = [{"symbol": TRADE_SYM, "entry_date": t["giris"], "exit_date": t["cikis"],
               "entry": t["giris_fiyat"], "exit": t["cikis_fiyat"],
               "pnl": t["kar"], "pnl_pct": t["getiri_pct"], "outcome": t["neden"],
               "sector": ("🕳️ dip" if t["tur"] == "dip" else "📈 normal"),
               "partial": bool(t["pay"] < 1.0), "score": 0} for t in allt]

    return {
        "config": {
            "method": "usta", "universe_n": 1,
            "start": str(cal[0].date()), "end": str(cal[-1].date()),
            "period": p.get("period", "2y"), "date_range": date_range,
            "signal_sym": SIGNAL_SYM, "trade_sym": TRADE_SYM,
            "ema_len": EMA_LEN, "wrsi_len": WRSI_LEN, "n_factors": len(FAKTORLER),
            "score_buy": SCORE_BUY, "score_exit": SCORE_EXIT,
            "score_dip": SCORE_DIP, "score_dip_exit": SCORE_DIP_EXIT,
            "rsi_buy": RSI_BUY, "rsi_exit": RSI_EXIT, "rsi_dip": RSI_DIP,
            "half_gain": hg, "half_sell": hs, "tp_bekle": tpb,
            "dip_loss_stop": DIP_LOSS_STOP,
            "recovery_days": RECOVERY_DAYS, "allow_dip": True, "dip_promote": False,
            "smooth": 5, "weekly_mode": wmode, "zero_cost": (bps == 0),
            "vol_hedef": vh, "vol_bant": vb, "vol_dip_tam": False,
            "maliyet_bps": bps, "nakit_faiz": faiz, "bilesik": bilesik,
            "n_dengeleme": int(r["n_dengeleme"]),
            "faiz_kazanc": round(float(r["faiz"]), 0),
            "maliyet_top": round(float(r["maliyet"]), 0),
            "ort_pozisyon": round(float(m["ort_pozisyon"]), 1),
        },
        "bench_label": f"{SIGNAL_SYM} al-tut",
        "metrics": {
            "roi": round(m["roi"], 1), "spy_roi": round(bm["roi"], 1),
            "alpha": round(m["roi"] - bm["roi"], 1), "max_dd": round(m["maxdd"], 1),
            "win_rate": round(m["isabet"], 1),
            "profit_factor": (round(gp / gl, 2) if gl else None),
            "trades": m["islem"], "final": round(m["son"], 0), "initial": cap,
            "peak": round(float(eq.cummax().iloc[-1]), 0),
            "cagr": round(m["cagr"], 1), "cagr_dd": round(m["cagr_dd"], 2),
            "sharpe": round(m["sharpe"], 2), "exposure": round(m["piyasada"], 1),
            "avg_bars": round(float(np.mean([t["bar"] for t in allt])), 0) if allt else 0,
            "best": round(max((t["getiri_pct"] for t in allt), default=0.0), 1),
            "worst": round(min((t["getiri_pct"] for t in allt), default=0.0), 1),
            "n_dip": len([t for t in allt if t["tur"] == "dip"]),
            "n_half": len([t for t in allt if t["pay"] < 1.0]),
            "bench_cagr": round(bm["cagr"], 1), "bench_dd": round(bm["maxdd"], 1),
            "bench_cagr_dd": round(bm["cagr_dd"], 2),
            "bench_sharpe": round(bm["sharpe"], 2),
            "tp": 0, "partial": len([t for t in allt if t["pay"] < 1.0]),
            "trail": 0, "stop": 0, "eod": 1 if r["acik"] else 0,
        },
        "equity": equity, "monthly": _monthly_table(eq, bench),
        "trades": trades, "grid": [],
        "chart": _chart(r, reg, qc, tc, cal),
    }


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="🏆 Usta-5")
    ap.add_argument("--start", default="2010-02-11")
    ap.add_argument("--end", default=None)
    ap.add_argument("--vol", type=float, default=VOL_HEDEF)
    ap.add_argument("--bps", type=float, default=MALIYET_BPS)
    a = ap.parse_args()
    d = _belge_data(); reg = regime_score(d, d["qqq"].index)
    r = backtest(d["qqq"], d["tqqq"], reg["score"], d["nakit"],
                 start=a.start, end=a.end, vol_hedef=a.vol, maliyet_bps=a.bps)
    m = stats(r["equity"], r["trades"], r["acik"], r["exposure"], r=r)
    cal = r["calendar"]
    bm = stats(buy_hold(d["qqq"]["close"], cal), [], exposure=1.0)
    print(f"🏆 USTA-5  {cal[0].date()} → {cal[-1].date()}  ({len(cal)} işlem günü)")
    print(f"  CAGR {m['cagr']:.1f}%  MaxDD {m['maxdd']:.1f}%  CAGR/DD {m['cagr_dd']:.2f}  "
          f"Sharpe {m['sharpe']:.2f}  piyasada {m['piyasada']:.0f}%")
    print(f"  QQQ al-tut: CAGR {bm['cagr']:.1f}%  MaxDD {bm['maxdd']:.1f}%  CAGR/DD {bm['cagr_dd']:.2f}")
    print(f"  ort. pozisyon %{m['ort_pozisyon']:.0f} · dengeleme {m['dengeleme']} · "
          f"faiz ${m['faiz']:,.0f} · maliyet ${m['maliyet']:,.0f} · son ${m['son']:,.0f}")
