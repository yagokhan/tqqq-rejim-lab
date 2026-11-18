"""belge_lab.py — 🧾 BELGE-5: belgedeki TQQQ rejim stratejisinin BİREBİR uygulaması.

Bu dosya, kullanıcının yapıştırdığı "TQQQ Rejim Stratejisi" belgesindeki
yöntemin aynısıdır. Kurallar 🌐 Makro-5 (`tqqq_rejim.py`) ile AYNI; fark
belgenin motor/veri tarafında yazdıklarıdır. Belgeden alınan farklar:

  1) DOLUM      : "Sinyal kapanışta üretilir, emir ERTESİ GÜN AÇILIŞTA
                  uygulanır."  (Makro-5: aynı barın kapanışı)
  2) MALİYET    : "5 bps işlem maliyeti."          (Makro-5: sıfır)
  3) NAKİT      : "nakitteyken 3 aylık hazine bonosu getirisi işler."
                  (Makro-5: nakit faiz işlemez)
  4) SKOR PAYDASI: "skor(t) = (yeşil faktör sayısı / HESAPLANABİLİR faktör
                  sayısı)". Verisi başlamamış faktör 'olumsuz' değil
                  'hesaplanamaz' sayılır ve paydadan düşülür.
                  (Makro-5: bir faktör bile NaN ise skor NaN → işlem yok)
  5) YUMUŞATMA  : skor "→ son 5 günün ortalaması".   (Makro-5: yumuşatma yok)
  6) FAKTÖRLER  : kredi · genislik · dolar · reel · likidite — piyasa+FRED
                  karışık; "FRED serilerine yayın gecikmesi uygulanır".

KURALLAR (belgeyle birebir, Makro-5 ile de aynı)
------------------------------------------------
    NORMAL GİRİŞ : skor >= %50  VE  QQQ > EMA200  VE  haftalık RSI > 50
    DİP GİRİŞİ   : haftalık RSI < 40  VE  skor >= %20      (EMA200 aranmaz)
    YARIM SATIŞ  : %100 kârda pozisyonun %50'si, pozisyon başına BİR KEZ
    ÇIKIŞ        : skor < %30  VEYA  QQQ < EMA200  VEYA  haftalık RSI < 45
    DİP MODU     : dip alımından sonra EMA200 çıkışı ASKIDA; fiyat ortalamanın
                   üstüne dönünce yeniden kurulur. Askıdayken yalnız üç koruma:
                   skor < %10 · zarar > %30 · 60 günde toparlanmama.
    HİSTEREZİS   : RSI 45/50 · skor %30/%50 (ayrı bekleme süresi YOK)
    DENGELEME    : YOK. Yarım satıştan sonra kalan yarı olduğu gibi taşınır.

BELGEDE YAZMAYAN, BURADA SEÇİLMEK ZORUNDA KALINAN ÜÇ AYRINTI
-------------------------------------------------------------
Belge bunları söylemiyor; sessiz kalınamayacağı için standart karşılıkları
alındı ve HEPSİ tek yerde, ayarlanabilir bırakıldı (`BELGE_BOSLUK`):
  a) Maliyet hem alışa hem satışa uygulanır (tek yön 5 bps).
  b) Nakit faizi ACT/360 (hazine bonosu piyasa konvansiyonu), bir önceki
     kapanışta bilinen DTB3 oranıyla, takvim günü sayısına göre işler.
  c) 5 günlük yumuşatmada `min_periods=5` (ilk 4 gün NaN) — Rejim-5'teki
     mevcut ev konvansiyonu.
Bunlar dışında hiçbir yerde inisiyatif alınmadı.

DOĞRULAMA
---------
Belge kendi sonuçlarını yazıyor; `dogrula()` uygulamayı onlara karşı sınar:
  CAGR %58,8 · MaxDD −%55,4 · 37 giriş (14 dip) · 9 yarım satış · 36 çıkış ·
  piyasada %85 · ortalama pozisyon %70 · medyan düşüş −%6,3 ·
  %20'den derin düşüşte geçen gün %15 ·
  2010–17 CAGR %47,9 / Calmar 0,87 · 2018–26 CAGR %68,9 / Calmar 1,52 ·
  sinyal +1 gün ileri kaydırılınca CAGR %60,4 · 1 gün geciktirilince %47,6.

CANLI SİSTEME DOKUNMAZ. Kendi verisini çeker, kendi cache'ini kullanır.
"""
from __future__ import annotations

import io
import os
import sys
import time
from collections import namedtuple

import numpy as np
import pandas as pd

# Ortak matematik ve HTTP: Makro-5 ile AYNI olması gereken parçalar oradan
# alınır ki iki motor sessizce ayrışmasın (bkz. dd_lab dersi).
from tqqq_rejim import (
    FMP_BASE, FRED_CSV, _api_key, _http_get, _monthly_table, _num,
    ema, weekly_rsi_daily,
)

# ---- şartname eşikleri (belgede de aynı, değiştirilemez) ----------------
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

# ---- belgenin motor farkları -------------------------------------------
MALIYET_BPS = 5.0          # "5 bps işlem maliyeti"
SMOOTH_DAYS = 5            # "son 5 günün ortalaması"
NAKIT_SERI = "DTB3"        # "3 aylık hazine bonosu"

YAHOO_DENEME = 4        # IP başına hız sınırı: 429 geçici, tekrar dene
YAHOO_BEKLE = 15.0      # saniye; her denemede katlanır (15/30/60)
KAYNAKLAR = ("oto", "fmp", "yahoo")
KAYNAK = "yahoo"           # canlı kaynak (2026-10-15: FMP kotası kalıcı dolu); "oto" = FMP, gelmezse Yahoo
_KULLANILAN: set = set()   # load() sırasında fiilen kullanılan kaynaklar

SIGNAL_SYM = "QQQ"
TRADE_SYM = "TQQQ"
INITIAL_CAPITAL = 10_000.0
CACHE_FILE = os.path.expanduser("~/swing2_cache/belge5_{ek}.pkl")

# Belgenin sessiz kaldığı üç yer — tek noktada, ayarlanabilir.
BELGE_BOSLUK = {
    "maliyet_iki_yon": True,   # (a) alış ve satışın ikisine de uygulanır
    "gun_sayimi": 360.0,       # (b) ACT/360
    "yumusatma_min": 5,        # (c) rolling(5, min_periods=5)
    "ema_isinma": True,        # (d) EMA'nın ilk n gözlemi ısınma → NaN
    "reel_gecikme_gun": 1,     # (e) belgede REE satırının gecikmesi YAZMIYOR;
                               #     tablodaki tek diğer günlük FRED serisi
                               #     (DTWEXBGS) 1g olduğu için 1g alındı
}

# Belgedeki sonuçlar — `dogrula()` bunlara karşı sınar.
BELGE_HEDEF = {
    "cagr": 58.8, "maxdd": -55.4, "giris": 37, "dip_giris": 14,
    "yarim": 9, "cikis": 36, "piyasada": 85.0, "ort_pozisyon": 70.0,
    "medyan_dd": -6.3, "dd20_gun_pct": 15.0,
    "d1_cagr": 47.9, "d1_calmar": 0.87,
    "d2_cagr": 68.9, "d2_calmar": 1.52,
    "ileri1_cagr": 60.4, "geri1_cagr": 47.6,
    "islem_gunu": 4157, "bas": "2010-02-11", "son": "2026-08-21",
}


# =========================================================================
# FAKTÖRLER — belgedeki beş satır
# =========================================================================
# kaynak: "fiyat" → FMP günlük kapanış (o günün kapanışında bilinir, gecikme YOK)
#         "fred"  → FRED serisi (yayın gecikmesi kadar ötelenir)
# kural : callable(dict[str, pd.Series]) -> bool Series
Faktor = namedtuple("Faktor", "ad kaynak seriler gecikme kural aciklama")

# Beş faktörün tanımı aşağıda `BELGE_FAKTORLERI`'nde; dosyanın sonunda
# `faktorleri_kur()` ile yüklenir. Tanım gelmeden motor koşmaz (fail-closed).
FAKTORLER: dict[str, Faktor] = {}

FAKTOR_ADLARI = ("kredi", "genislik", "dolar", "reel", "likidite")

EKSIK_MESAJ = "Faktörler yüklenmedi — `faktorleri_kur(BELGE_FAKTORLERI)` çağrılmalı."


def faktorleri_kur(tanimlar: dict[str, Faktor]) -> None:
    """Belgedeki beş faktörü yükler. Beşi de verilmeden motor koşmaz."""
    eksik = [k for k in FAKTOR_ADLARI if k not in tanimlar]
    fazla = [k for k in tanimlar if k not in FAKTOR_ADLARI]
    if eksik or fazla:
        raise ValueError(
            f"Belgede beş faktör var: {', '.join(FAKTOR_ADLARI)}. "
            f"Eksik: {eksik or '—'} · tanınmayan: {fazla or '—'}")
    for k, f in tanimlar.items():
        if not isinstance(f, Faktor):
            raise TypeError(f"'{k}' bir Faktor değil")
        if f.kaynak not in ("fiyat", "fred"):
            raise ValueError(f"'{k}': kaynak 'fiyat' veya 'fred' olmalı")
        if f.kaynak == "fred" and f.gecikme is None:
            raise ValueError(
                f"'{k}': FRED serisi → belgeye göre yayın gecikmesi ZORUNLU")
        if f.kaynak == "fiyat" and f.gecikme is not None:
            raise ValueError(
                f"'{k}': fiyat serisi o günün kapanışında bilinir, gecikme olmaz")
    FAKTORLER.clear()
    FAKTORLER.update({k: tanimlar[k] for k in FAKTOR_ADLARI})


def _faktor_kontrol() -> None:
    if len(FAKTORLER) != 5:
        raise RuntimeError(EKSIK_MESAJ)


# =========================================================================
# VERİ
# =========================================================================
def _fmp_liste(raw: bytes, symbol: str, ne: str) -> list:
    """FMP yanıtını listeye çevir. Kota/anahtar hatası bir SÖZLÜK olarak gelir;
    onu "veri boş" diye yutmak kök nedeni log'dan siler — 2026-09-16 kesintisi
    tam olarak bu yüzden teşhis edilemedi."""
    import json as _json
    veri = _json.loads(raw)
    if isinstance(veri, dict):
        mesaj = veri.get("Error Message") or veri.get("error") or str(veri)[:200]
        raise RuntimeError(f"{symbol}: FMP reddetti → {mesaj}")
    if not isinstance(veri, list) or not veri:
        raise RuntimeError(f"{symbol}: {ne}")
    return veri


def fetch_ohlc_fmp(symbol: str, start: str, end: str, apikey=None) -> pd.DataFrame:
    """FMP günlük AÇILIŞ + KAPANIŞ. Belge ertesi gün AÇILIŞTAN dolduruyor.

    FMP `historical-price-eod/full` bölünme-ayarlı seri verir (TQQQ'nun
    2021-01-21 2:1 bölünmesinde açılış/kapanış sürekli — doğrulandı), yani
    açılış ve kapanış AYNI ölçekte."""
    import urllib.parse as _up
    q = _up.urlencode({"symbol": symbol, "from": start, "to": end,
                       "apikey": _api_key(apikey)})
    raw = _fmp_liste(_http_get(f"{FMP_BASE}/historical-price-eod/full?{q}", 60),
                     symbol, "fiyat verisi boş")
    df = pd.DataFrame([{"date": pd.Timestamp(b["date"]),
                        "open": float(b["open"]), "close": float(b["close"])}
                       for b in raw]).set_index("date").sort_index()
    if not (df > 0).all().all():
        raise RuntimeError(f"{symbol}: sıfır/negatif fiyat var")
    return df


def fetch_tr_fmp(symbol: str, start: str, end: str, apikey=None) -> pd.Series:
    """FMP temettü-AYARLI kapanış = TOPLAM GETİRİ serisi.

    Belge "HYG + temettü" / "QQQE + temettü" diyor. HYG yüksek temettü ödüyor:
    2012-03-27'de ham kapanış 91,21 · temettü-ayarlı 42,46 — ham seriyle EMA200
    kıyaslamak farklı bir faktör olurdu."""
    import urllib.parse as _up
    q = _up.urlencode({"symbol": symbol, "from": start, "to": end,
                       "apikey": _api_key(apikey)})
    raw = _fmp_liste(_http_get(
        f"{FMP_BASE}/historical-price-eod/dividend-adjusted?{q}", 90),
        symbol, "temettü-ayarlı seri boş")
    s = pd.Series({pd.Timestamp(b["date"]): float(b["adjClose"]) for b in raw})
    s = s.sort_index()
    if not (s > 0).all():
        raise RuntimeError(f"{symbol}: sıfır/negatif toplam getiri var")
    return s


# ---- YAHOO YEDEĞİ -------------------------------------------------------
# Ölçülen parite (2026-09-16, aynı pencere → 2026-08-21, weekly_mode="closed"):
#   işlem günü 4157/4157 · giriş 34/34 · çıkış 33/33 · yarım satış 8/8
#   ort. pozisyon 68,61 vs 68,6 · MaxDD −54,97 vs −55,0 · CAGR 45,79 vs 46,80
# Durum makinesinde tek bir kayma yok; CAGR'daki 1 puan AÇILIŞ baskısı
# konvansiyonundan geliyor (Yahoo açılışı, en kötü 8 günün hepsinde FMP'nin
# KENDİ [Düşük,Yüksek] aralığının içinde kaldı — yani veri hatası değil).
#
# Yahoo'nun ham OHLC'si bölünme-ayarlı, `adjclose` ise temettü dahil: FMP'nin
# kullandığı iki ucun tam karşılığı. KRE/GEN kuralları "fiyat > kendi EMA200'ü"
# olduğu için temettü ayarlamasının SEVİYE farkı (2012-03-27'de 41,44 vs 42,46)
# sinyali değiştirmez — ölçek-bağımsız; giriş/çıkış sayılarının birebir tutması
# bunun kanıtı.

def _yahoo_indir(symbol: str, start: str, end: str) -> tuple:
    """Tek indirme denemesi → (yfinance DataFrame, seans meta sözlüğü).

    NEDEN yfinance: Yahoo'nun v8 chart ucu çerez + crumb oturumu istiyor.
    2026-09-16'da ölçüldü — AYNI IP'den yfinance 200 dönerken tarayıcı
    User-Agent'lı ama cookie'siz çıplak istek 60 dakika boyunca kesintisiz
    429 ("Too Many Requests") döndürdü. Yani bu bir hız sınırı değil, oturum
    şartı; ve o oturumun kuralları değiştiğinde bakımını yapan yfinance.
    """
    import yfinance as yf
    t = yf.Ticker(symbol)
    h = t.history(start=start, end=end, auto_adjust=False, actions=False)
    return h, (t.history_metadata or {})


def _yahoo_kapanmis(meta: dict, son_gun) -> bool:
    """Son bar KAPANMIŞ bir seansa mı ait? (`son_gun`: barın tz'siz TARİHİ)

    Yahoo seans içinde bugünün YARIM barını da döndürür, FMP'nin EOD ucu
    döndürmez. Yarım bar sinyale girerse karar hiç gerçekleşmemiş bir
    kapanışla verilir. Sabit 16:00 varsayımı yerine Yahoo'nun KENDİ seans
    sonu kullanılıyor; yoksa yarım gün kapanışlarında (Şükran ertesi, Noel
    arifesi, 3 Temmuz) o günün geçerli barı yanlışlıkla atılır.
    """
    cp = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    bas, bit, rmt = cp.get("start"), cp.get("end"), meta.get("regularMarketTime")
    if bas is None or bit is None or rmt is None:
        return True                      # bilgi yoksa dokunma
    off = int(meta.get("gmtoffset") or 0)
    guncel_gun = pd.Timestamp(bas + off, unit="s").normalize()
    if pd.Timestamp(son_gun).normalize() < guncel_gun:
        return True                      # geçmiş seans — kapanmış
    return rmt >= bit                    # güncel seans: kapanış geçti mi


def _yahoo_cerceve(symbol: str, start: str, end: str) -> pd.DataFrame:
    """Yahoo'dan tz'siz, kapanmamış son barı atılmış çerçeve.

    Geçici hatada katlanan beklemeyle tekrar dener: cron 00:30'da tek
    denemede pes ederse o gün kaybedilir (`swing2-bar-gecikme-uyari`).
    """
    son_hata = None
    for i in range(YAHOO_DENEME):
        try:
            h, meta = _yahoo_indir(symbol, start, end)
            if h is None or h.empty:
                raise RuntimeError(f"{symbol}: Yahoo boş çerçeve döndürdü")
            idx = pd.DatetimeIndex(h.index)
            idx = (idx.tz_localize(None) if idx.tz is None
                   else idx.tz_localize(None)).normalize()
            h = h.copy()
            h.index = idx
            h.index.name = "date"
            if not _yahoo_kapanmis(meta, idx[-1]):
                h = h.iloc[:-1]
            if h.empty:
                raise RuntimeError(
                    f"{symbol}: Yahoo yalnız kapanmamış bar döndürdü")
            return h.sort_index()
        except Exception as e:                       # geçici olabilir
            son_hata = e
            if i < YAHOO_DENEME - 1:
                bekle = YAHOO_BEKLE * 2 ** i
                print(f"UYARI: {symbol} Yahoo'dan gelmedi ({e}), "
                      f"{bekle:.0f} sn sonra {i + 2}. deneme", file=sys.stderr)
                time.sleep(bekle)
    raise RuntimeError(f"{symbol}: Yahoo {YAHOO_DENEME} denemede de "
                       f"veri vermedi → {son_hata}")


def fetch_ohlc_yahoo(symbol: str, start: str, end: str) -> pd.DataFrame:
    """Yahoo günlük AÇILIŞ + KAPANIŞ (bölünme-ayarlı) — fetch_ohlc_fmp eşi."""
    h = _yahoo_cerceve(symbol, start, end)
    df = pd.DataFrame({"open": h["Open"], "close": h["Close"]}).astype("float64")
    df = df.dropna()
    if df.empty:
        raise RuntimeError(f"{symbol}: Yahoo fiyat verisi boş")
    if not (df > 0).all().all():
        raise RuntimeError(f"{symbol}: sıfır/negatif fiyat var")
    return df


def fetch_tr_yahoo(symbol: str, start: str, end: str) -> pd.Series:
    """Yahoo `Adj Close` = temettü DAHİL toplam getiri — fetch_tr_fmp eşi.

    Seviye FMP'ninkiyle birebir değil (2012-03-27'de 41,44 vs 42,46; iki
    kaynak geri-ayarlamayı farklı güne demirliyor) ama KRE/GEN kuralları
    "fiyat > kendi EMA200'ü" olduğu için ÖLÇEK-BAĞIMSIZ: giriş/çıkış
    sayılarının birebir tutması bunun kanıtı."""
    h = _yahoo_cerceve(symbol, start, end)
    s = h["Adj Close"].astype("float64").dropna()
    if s.empty:
        raise RuntimeError(f"{symbol}: Yahoo temettü-ayarlı seri boş")
    if not (s > 0).all():
        raise RuntimeError(f"{symbol}: sıfır/negatif toplam getiri var")
    return s


# ---- KAYNAK SEÇİCİ ------------------------------------------------------
def _cek(fmp_ad: str, yahoo_ad: str, symbol: str, start: str, end: str):
    """KAYNAK'a göre FMP ya da Yahoo. "oto" = FMP, veri gelmezse Yahoo.

    Uçlar globals() üzerinden isimle çağrılıyor ki hem testler hem çağıranlar
    tek tek uçları yamalayabilsin."""
    if KAYNAK not in KAYNAKLAR:
        raise ValueError(f"kaynak '{KAYNAK}' geçersiz; seçenekler: {KAYNAKLAR}")
    g = globals()
    if KAYNAK == "yahoo":
        _KULLANILAN.add("yahoo")
        return g[yahoo_ad](symbol, start, end)
    try:
        d = g[fmp_ad](symbol, start, end)
        _KULLANILAN.add("fmp")
        return d
    except Exception as e:
        if KAYNAK == "fmp":
            raise
        print(f"UYARI: {symbol} FMP'den gelmedi ({e}) → Yahoo yedeğine düşülüyor",
              file=sys.stderr)
        d = g[yahoo_ad](symbol, start, end)
        _KULLANILAN.add("yahoo")
        return d


def fetch_ohlc(symbol: str, start: str, end: str, apikey=None) -> pd.DataFrame:
    """Günlük açılış+kapanış. Kaynak: KAYNAK ("oto" | "fmp" | "yahoo")."""
    return _cek("fetch_ohlc_fmp", "fetch_ohlc_yahoo", symbol, start, end)


def fetch_tr(symbol: str, start: str, end: str, apikey=None) -> pd.Series:
    """Temettü dahil toplam getiri. Kaynak: KAYNAK."""
    return _cek("fetch_tr_fmp", "fetch_tr_yahoo", symbol, start, end)


def fetch_fred(series_id: str) -> pd.Series:
    """FRED CSV → tarih indeksli seri."""
    raw = _http_get(FRED_CSV + series_id, 30).decode()
    df = pd.read_csv(io.StringIO(raw))
    df.columns = ["date", "value"]
    v = pd.to_numeric(df["value"], errors="coerce")
    return pd.Series(v.values, index=pd.to_datetime(df["date"])).dropna()


def fetch_nakit_faiz() -> pd.Series:
    """3 aylık hazine bonosu getirisi (DTB3, yıllık %). Günlük piyasa oranı —
    yayın gecikmesi uygulanmaz: bu oranla TAHMİN yapılmıyor, nakde işletiliyor."""
    s = fetch_fred(NAKIT_SERI)
    if len(s) < 2000:
        raise RuntimeError(f"{NAKIT_SERI} yalnız {len(s)} gözlem döndü")
    return s


def _faktor_serileri_gerekli() -> tuple[set, set]:
    """Faktörlerin istediği fiyat sembolleri ve FRED seri kodları."""
    _faktor_kontrol()
    fiyat, fred = set(), set()
    for f in FAKTORLER.values():
        (fiyat if f.kaynak == "fiyat" else fred).update(f.seriler)
    return fiyat, fred


def load(start="2005-01-01", end=None, cache=None) -> dict:
    """QQQ/TQQQ OHLC + nakit faizi + faktör serileri."""
    _faktor_kontrol()
    end = end or str(pd.Timestamp.today().date())
    if cache and os.path.exists(cache):
        return pd.read_pickle(cache)
    fiyat_sym, fred_id = _faktor_serileri_gerekli()
    _KULLANILAN.clear()
    d = {
        "qqq": fetch_ohlc(SIGNAL_SYM, start, end),
        "tqqq": fetch_ohlc(TRADE_SYM, start, end),
        "nakit": fetch_nakit_faiz(),
        "fiyat": {s: fetch_tr(s, start, end) for s in sorted(fiyat_sym)},
        "fred": {s: fetch_fred(s) for s in sorted(fred_id)},
    }
    # Hangi kaynaktan geldiği pickle'a YAZILIR: yedeğe düşülmüş bir gün
    # aksi halde önbellekte sessizce kalıcı olur ve kimse fark etmez.
    d["kaynak"] = ("karma" if len(_KULLANILAN) > 1
                   else (next(iter(_KULLANILAN)) if _KULLANILAN else KAYNAK))
    if cache:
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        pd.to_pickle(d, cache)
    return d


# =========================================================================
# BELGEDEKİ BEŞ FAKTÖR
# =========================================================================
# Kullanıcının verdiği tablo (rozet · koşul · kaynak):
#   KRE  HYG toplam getirisi > kendi EMA200'ü          HYG + temettü
#   GEN  QQQE (eşit ağırlıklı NDX) > kendi EMA200'ü    QQQE + temettü
#   DOL  Dolar endeksi < kendi EMA100'ü                FRED DTWEXBGS (1g gecikme)
#   REE  10Y reel faizin 20 günlük değişimi <= 0       FRED DFII10
#   LİK  (Fed bilançosu − TGA − ters repo) 20 günde artıyor
#                                       FRED WALCL/WTREGEN/RRPONTSYD (5g gecikme)
#
# BİRİM UYARISI (ölçüldü, uydurma değil): WALCL ve WTREGEN MİLYON dolar
# (zirveler 8.965.487 ve 1.816.687), RRPONTSYD ise MİLYAR dolar (zirve 2.553,7).
# Çevrilmezse 2,55 trilyonluk ters repo 2,5 milyon gibi okunur ve faktör
# neredeyse sabit yeşil çıkardı.
RRP_MILYON = 1000.0


def _ema_seri(s: pd.Series, n: int) -> pd.Series:
    """EMA; ilk n geçerli gözlem ISINMA sayılır ve NaN bırakılır.

    Isınma maskesi olmasaydı QQQE'nin ilk gününde EMA200 = o günün fiyatı
    olurdu ve faktör anlamsız bir değer üretirdi. Belge ısınmadan söz etmiyor;
    bu, `BELGE_BOSLUK['ema_isinma']` ile kapatılabilir."""
    v = s.astype(float)
    e = v.ewm(span=int(n), adjust=False, ignore_na=False).mean()
    if not BELGE_BOSLUK["ema_isinma"]:
        return e
    return e.where(v.notna().cumsum() >= int(n))


def _ustunde(s: pd.Series, n: int) -> pd.Series:
    e = _ema_seri(s, n)
    return (s > e).where(s.notna() & e.notna())


def _altinda(s: pd.Series, n: int) -> pd.Series:
    e = _ema_seri(s, n)
    return (s < e).where(s.notna() & e.notna())


def _kural_kredi(d):
    """KRE — HYG toplam getirisi kendi EMA200'ünün üstünde mi."""
    return _ustunde(d["HYG"], 200)


def _kural_genislik(d):
    """GEN — QQQE (eşit ağırlıklı NDX) kendi EMA200'ünün üstünde mi."""
    return _ustunde(d["QQQE"], 200)


def _kural_dolar(d):
    """DOL — geniş dolar endeksi kendi EMA100'ünün ALTINDA mı (zayıf dolar)."""
    return _altinda(d["DTWEXBGS"], 100)


def _kural_reel(d):
    """REE — 10 yıllık reel faizin 20 günlük değişimi <= 0 (yükselmiyor)."""
    x = d["DFII10"]
    ch = x - x.shift(20)
    return (ch <= 0).where(ch.notna())


def _kural_likidite(d):
    """LİK — net likidite (bilanço − TGA − ters repo) 20 günde artıyor mu."""
    net = d["WALCL"] - d["WTREGEN"] - d["RRPONTSYD"] * RRP_MILYON
    ch = net - net.shift(20)
    return (ch > 0).where(ch.notna())


def _gun(n):
    return pd.Timedelta(days=int(n))


BELGE_FAKTORLERI = {
    "kredi": Faktor(
        "KRE · kredi", "fiyat", ("HYG",), None, _kural_kredi,
        "HYG toplam getirisi > kendi EMA200'ü"),
    "genislik": Faktor(
        "GEN · genişlik", "fiyat", ("QQQE",), None, _kural_genislik,
        "QQQE (eşit ağırlıklı NDX) > kendi EMA200'ü"),
    "dolar": Faktor(
        "DOL · dolar", "fred", ("DTWEXBGS",), _gun(1), _kural_dolar,
        "Dolar endeksi < kendi EMA100'ü"),
    "reel": Faktor(
        "REE · reel faiz", "fred", ("DFII10",),
        _gun(BELGE_BOSLUK["reel_gecikme_gun"]), _kural_reel,
        "10Y reel faizin 20 günlük değişimi <= 0"),
    "likidite": Faktor(
        "LİK · likidite", "fred", ("WALCL", "WTREGEN", "RRPONTSYD"), _gun(5),
        _kural_likidite,
        "(Fed bilançosu − TGA − ters repo) 20 günde artıyor"),
}

# Rozet açıklamaları (arayüzde gösterilir)
NEDEN = {
    "kredi": "Kredi piyasası hisseden önce bozulur",
    "genislik": "Yükselişi birkaç dev hisse mi taşıyor",
    "dolar": "Güçlenen dolar küresel likiditeyi sıkar",
    "reel": "Yükselen reel faiz büyüme hisselerini ıskontolar",
    "likidite": "Sisteme para giriyor mu, çekiliyor mu",
}

faktorleri_kur(BELGE_FAKTORLERI)


# =========================================================================
# REJİM SKORU — belgenin payda kuralı
# =========================================================================
def faktor_serileri(data: dict, f: Faktor, calendar: pd.DatetimeIndex) -> dict:
    """Faktörün kuralına giren seriler: yayın gecikmesi + takvime ffill.

    Skor da panodaki ölçüm de buradan okur; ayrı hesaplansa ayrışırlardı."""
    ser = {}
    for s in f.seriler:
        if f.kaynak == "fiyat":
            pub = data["fiyat"][s].dropna()     # o günün kapanışında bilinir
        else:
            ham = data["fred"][s].dropna()
            pub = pd.Series(ham.values, index=ham.index + f.gecikme)
            pub = pub[~pub.index.duplicated(keep="last")].sort_index()
        ser[s] = pub.reindex(pub.index.union(calendar)).ffill().reindex(calendar)
    return ser


def regime_score(data: dict, calendar: pd.DatetimeIndex,
                 smooth=SMOOTH_DAYS) -> pd.DataFrame:
    """Günlük faktör tablosu + skor.

    BELGE: "skor(t) = (yeşil faktör sayısı / hesaplanabilir faktör sayısı)
    → son 5 günün ortalaması". Verisi henüz başlamamış faktör OLUMSUZ değil
    HESAPLANAMAZ sayılır ve PAYDADAN DÜŞÜLÜR. (Makro-5 bunun tersini yapar:
    tek NaN → skor NaN → hiç işlem yok.) QQQE 2012-03-21'de başladığı için
    2010-2012 arası skor DÖRT faktörle hesaplanır.

    SIRA ÖNEMLİ: FRED serileri (1) yayın gecikmesi kadar ötelenir, (2) günlük
    işlem takvimine ffill ile taşınır, (3) kural ANCAK BUNDAN SONRA uygulanır.
    Kural ham seri üzerinde uygulansaydı "20 günlük değişim" haftalık WALCL'de
    20 HAFTA olurdu — tqqq_rejim'deki `_aylik` dersinin aynısı."""
    _faktor_kontrol()
    cols = {key: f.kural(faktor_serileri(data, f, calendar)).astype(float)
            for key, f in FAKTORLER.items()}

    df = pd.DataFrame(cols, index=calendar).astype(float)
    keys = list(FAKTORLER)
    hesaplanabilir = df[keys].notna().sum(axis=1)
    yesil = df[keys].sum(axis=1, skipna=True)
    ham_skor = np.where(hesaplanabilir > 0, 100.0 * yesil / hesaplanabilir, np.nan)
    df["ham"] = ham_skor
    df["hesaplanabilir"] = hesaplanabilir
    df["score"] = pd.Series(ham_skor, index=calendar).rolling(
        int(smooth), min_periods=int(BELGE_BOSLUK["yumusatma_min"])).mean()
    return df


# =========================================================================
# BACKTEST — ertesi gün açılış dolumu · 5 bps · nakde bono faizi
# =========================================================================
def backtest(qqq_df: pd.DataFrame, tqqq_df: pd.DataFrame, score: pd.Series,
             nakit: pd.Series, start=None, end=None, capital=INITIAL_CAPITAL,
             ema_len=EMA_LEN, wrsi_len=WRSI_LEN, weekly_mode="developing",
             maliyet_bps=MALIYET_BPS, nakit_faiz=True, sinyal_kaydir=0,
             dolum="acilis", half_gain=HALF_GAIN,
             half_frac=HALF_FRAC, tp_bekle=TP_BEKLE, gercek_dolum=None) -> dict:
    """Belgedeki durum makinesi.

    ZAMANLAMA (belgenin 1. farkı): karar bar t'nin KAPANIŞINDA verilir, emir
    bar t+1'in AÇILIŞINDAN doldurulur. Son barda verilen karar uygulanmaz —
    emri alacak bir sonraki açılış yoktur.

    MALİYET (2. fark): her dolumda tek yön `maliyet_bps` baz puan.
    NAKİT (3. fark): elde nakit varken 3 aylık bono getirisi işler; oran BİR
    ÖNCEKİ kapanışta bilinen değerdir, geçen TAKVİM günü kadar, ACT/360.

    `sinyal_kaydir`: sağlamlık sınavı. +1 = kararlar bir gün GECİKMELİ veriyle
    (kötüleşmeli), −1 = bir gün SONRANIN verisiyle (look-ahead; iyileşmeli).
    Sıralamanın doğru çıkması motorun geleceği görmediğinin kanıtıdır.

    `gercek_dolum`: {"YYYY-AA-GG": fiyat} — gerçek hesapta o gün alınan/satılan
    ORTALAMA fiyat. O günün emri açılış yerine bu fiyattan ve MALİYETSİZ dolar
    (ortalama fiyat masrafı zaten içerir). Yalnız canlı takip kullanır; sinyal
    ve kurallar değişmez.

    `dolum`: "acilis" = BELGENİN kuralı (ertesi gün açılış). "kapanis" =
    Makro-5/Rejim-5 konvansiyonu (aynı barın kapanışı) — yalnız TEŞHİS için,
    belgenin dolum modelinin kaça mal olduğunu ölçmeye yarar."""
    if dolum not in ("acilis", "kapanis"):
        raise ValueError("dolum: 'acilis' veya 'kapanis'")
    qc_full = qqq_df["close"]
    qema = ema(qc_full, ema_len)
    wrsi = weekly_rsi_daily(qc_full, wrsi_len, weekly_mode)

    cal = qqq_df.index.intersection(tqqq_df.index)
    if start:
        cal = cal[cal >= pd.Timestamp(start)]
    if end:
        cal = cal[cal <= pd.Timestamp(end)]
    if len(cal) < 2:
        raise ValueError("pencere çok kısa")

    op = tqqq_df["open"].reindex(cal)      # dolum fiyatı
    px = tqqq_df["close"].reindex(cal)     # değerleme fiyatı
    k = int(sinyal_kaydir)
    qc = qc_full.reindex(cal).shift(k)
    qe = qema.reindex(cal).shift(k)
    rw = wrsi.reindex(cal).shift(k)
    sw = score.reindex(cal).shift(k)
    # nakit=None → faiz serisi yok (testler ve faizsiz koşular için)
    fz = (nakit.reindex(nakit.index.union(cal)).ffill().reindex(cal)
          if nakit is not None else pd.Series(np.nan, index=cal))
    at = {d: i for i, d in enumerate(cal)}
    mal = maliyet_bps / 10_000.0

    cash, shares = float(capital), 0.0
    pos = None                    # {px, dt, kind, half, rearmed, basis}
    bekleyen: list[tuple[str, float, str]] = []   # (tur, oran, neden)
    trades, eq, marks, agirlik = [], [], [], []
    tp_kilit = False              # TP tam çıkıştan sonra normal alım kilidi
    days_in = 0
    faiz_kazanc = 0.0
    maliyet_top = 0.0

    def al(d, o, kind):
        nonlocal cash, shares, pos, maliyet_top
        yatirim = cash
        birim = o * (1 + mal)
        shares = yatirim / birim
        maliyet_top += yatirim * mal / (1 + mal)
        cash = 0.0
        pos = {"px": o, "dt": d, "kind": kind, "half": False,
               "rearmed": False, "basis": birim}

    def sat(d, o, frac, why):
        nonlocal cash, shares, maliyet_top
        qty = shares if frac >= 1.0 else shares * frac
        net = o * (1 - mal)
        cash += qty * net
        maliyet_top += qty * o * mal
        shares -= qty
        trades.append({"giris": str(pos["dt"].date()), "cikis": str(d.date()),
                       "tur": pos["kind"], "pay": frac,
                       "giris_fiyat": round(pos["px"], 4),
                       "cikis_fiyat": round(o, 4),
                       "bar": at[d] - at[pos["dt"]],
                       "getiri_pct": round((o / pos["px"] - 1) * 100, 2),
                       "kar": round(qty * (net - pos["basis"]), 2), "neden": why})

    for i, d in enumerate(cal):
        o = float(op.loc[d]); p = float(px.loc[d])

        # ---- 1) NAKİT FAİZİ: önceki kapanışta bilinen oran, geçen takvim günü
        if i > 0 and nakit_faiz and cash > 0.0:
            oran = float(fz.iloc[i - 1])
            if np.isfinite(oran) and oran > 0:
                gun = (cal[i] - cal[i - 1]).days
                ek = cash * (oran / 100.0) * (gun / BELGE_BOSLUK["gun_sayimi"])
                cash += ek
                faiz_kazanc += ek

        # ---- 2) BEKLEYEN EMİRLER: BUGÜNKÜ AÇILIŞTAN
        if bekleyen and np.isfinite(o) and o > 0:
            mal_model = mal
            gf = (gercek_dolum or {}).get(str(d.date()))
            if gf:                                     # gerçek hesaptaki dolum
                o, mal = float(gf), 0.0
            for tur, frac, why in bekleyen:
                if tur == "al":
                    al(d, o, why); marks.append((d, why))
                    continue
                # Aynı barda hem kâr satışı hem tam çıkış emri sıralanabilir.
                # Kâr satışı oranı %100 ise pozisyon ilk emirde kapanır; kalan
                # emir POZİSYONSUZ çalışıp patlardı.
                if shares <= 0.0:
                    continue
                if tur == "yarim":
                    sat(d, o, frac, why)
                    if frac >= 1.0:
                        marks.append((d, "sat"))
                        pos, shares = None, 0.0
                    else:
                        marks.append((d, "yarim"))
                else:                                  # tam çıkış
                    sat(d, o, 1.0, why); marks.append((d, "sat"))
                    pos, shares = None, 0.0
            bekleyen = []
            mal = mal_model

        # ---- 3) KAPANIŞTA KARAR (emir yarın açılışta)
        s = float(sw.loc[d]); r = float(rw.loc[d])
        c = float(qc.loc[d]); e = float(qe.loc[d])
        above = np.isfinite(c) and np.isfinite(e) and c > e
        below = np.isfinite(c) and np.isfinite(e) and c < e

        if shares > 0.0 and not bekleyen:
            if above and pos["kind"] == "dip":
                pos["rearmed"] = True

            if (half_gain > 0 and (not pos["half"])
                    and p > pos["px"] * (1 + half_gain / 100.0)):
                oran = min(float(half_frac), 1.0)
                bekleyen.append(("yarim", oran,
                                 f"+%{half_gain:.0f} kâr satışı (%{oran * 100:.0f})"))
                pos["half"] = True                     # karar anında işaretlenir
                if oran >= 1.0 and tp_bekle != "kapali":
                    # Ölçüldü: tam çıkışlı TP'lerin HEPSİ 1 bar sonra geri
                    # giriliyordu (11/11) — saf gidiş-dönüş. Kilit, şartlar
                    # bozulana kadar normal alımı bekletir. Karar anında kurulur,
                    # çünkü emir de burada sıraya giriyor.
                    tp_kilit = True

            why = None
            held = at[d] - at[pos["dt"]]
            if pos["kind"] == "normal":
                if np.isfinite(s) and s < SCORE_EXIT:
                    why = f"skor<%{SCORE_EXIT:.0f}"
                elif below:
                    why = f"QQQ<EMA{ema_len}"
                elif np.isfinite(r) and r < RSI_EXIT:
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
                bekleyen.append(("cikis", 1.0, why))

        elif shares == 0.0 and not bekleyen and np.isfinite(p) and p > 0:
            # KİLİT AÇILIŞI — "satis": normal çıkış şartı fiilen tetiklensin;
            # "alim": alım şartı bir kez yanlış olsun (daha gevşek). İkisi de
            # yalnız NORMAL alımı bekletir; dip alımı serbest kalır (panikte
            # alım yöntemin en büyük tek katkısı).
            if tp_kilit:
                if tp_bekle == "satis":
                    if ((np.isfinite(s) and s < SCORE_EXIT) or below
                            or (np.isfinite(r) and r < RSI_EXIT)):
                        tp_kilit = False
                elif not (np.isfinite(s) and np.isfinite(r)
                          and s >= SCORE_BUY and above and r > RSI_BUY):
                    tp_kilit = False
            kind = None
            if np.isfinite(r) and np.isfinite(s) and r < RSI_DIP and s >= SCORE_DIP:
                kind = "dip"
            elif (np.isfinite(s) and np.isfinite(r)
                  and s >= SCORE_BUY and above and r > RSI_BUY
                  and not tp_kilit):          # kilitliyken normal alım yok
                kind = "normal"
            if kind:
                bekleyen.append(("al", 1.0, kind))

        # ---- 3b) TEŞHİS MODU: emri aynı kapanıştan uygula
        if dolum == "kapanis" and bekleyen and np.isfinite(p) and p > 0:
            for tur, frac, why in bekleyen:
                if tur == "al":
                    al(d, p, why); marks.append((d, why))
                    continue
                # Aynı barda hem kâr satışı hem tam çıkış emri sıralanabilir.
                # Kâr satışı oranı %100 ise pozisyon ilk emirde kapanır; kalan
                # emir POZİSYONSUZ çalışıp patlardı.
                if shares <= 0.0:
                    continue
                if tur == "yarim":
                    sat(d, p, frac, why)
                    if frac >= 1.0:
                        marks.append((d, "sat"))
                        pos, shares = None, 0.0
                    else:
                        marks.append((d, "yarim"))
                else:                                  # tam çıkış
                    sat(d, p, 1.0, why); marks.append((d, "sat"))
                    pos, shares = None, 0.0
            bekleyen = []

        # ---- 4) KAPANIŞTA DEĞERLEME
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

    # SON DURUM: nakit/hisse dağılımı. `piyasada` gün oranıdır, `ort_pozisyon`
    # ortalamadır — ikisi de "şu an ne kadarım piyasada" sorusunu YANITLAMAZ.
    # Yarım satıştan sonra ağırlık düşer ama eski alanların hiçbiri bunu göstermez.
    _sp = float(px.loc[cal[-1]]) if np.isfinite(px.loc[cal[-1]]) else 0.0
    _varlik = cash + shares * _sp
    son_durum = {"nakit": float(cash), "hisse": float(shares), "fiyat": _sp,
                 "hisse_degeri": float(shares * _sp), "varlik": float(_varlik),
                 "agirlik": (float(shares * _sp / _varlik) if _varlik > 0 else 0.0)}

    return {"equity": pd.Series(dict(eq)).sort_index(), "trades": trades,
            "son_durum": son_durum,
            # Son kapanışta verilip henüz dolmamış emirler (sonraki açılışta dolar).
            "bekleyen": [{"tur": t, "oran": o, "neden": n} for t, o, n in bekleyen],
            "acik": acik, "exposure": days_in / len(cal), "calendar": cal,
            "marks": marks, "score": sw, "wrsi": rw, "ema": qe,
            "tqqq": px, "faiz": faiz_kazanc, "maliyet": maliyet_top,
            "ort_agirlik_piyasada": float(np.mean(agirlik)) if agirlik else 0.0,
            "ort_agirlik_tum": float(np.sum(agirlik) / len(cal)) if len(cal) else 0.0}


# =========================================================================
# ÖLÇÜTLER
# =========================================================================
def stats(equity: pd.Series, trades, acik=None, exposure=None,
          capital=INITIAL_CAPITAL, r=None) -> dict:
    """Belgenin raporladığı ölçütler + ev standardı (CAGR/DD, Sharpe)."""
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
           "calmar": cagr / abs(dd) if dd else 0.0,
           "sharpe": float(rr.mean() / rr.std(ddof=1) * np.sqrt(252)) if rr.std(ddof=1) > 0 else 0.0,
           "islem": len(allt),
           "isabet": 100 * len(kaz) / len(allt) if allt else 0.0,
           "piyasada": 100 * exposure if exposure is not None else 100.0,
           "son": son,
           "medyan_dd": float(dds.median()),
           "dd20_gun_pct": float((dds < -20).mean() * 100),
           "dd_dip_tarih": str(dds.idxmin().date())}
    if r is not None:
        out["ort_pozisyon"] = 100 * r["ort_agirlik_piyasada"]
        out["ort_pozisyon_tum"] = 100 * r["ort_agirlik_tum"]
        out["faiz"] = r["faiz"]
        out["maliyet"] = r["maliyet"]
    return out


def buy_hold(price: pd.Series, cal, capital=INITIAL_CAPITAL) -> pd.Series:
    p = price.reindex(cal).ffill()
    return capital * p / float(p.dropna().iloc[0])


_DATA = {}


def _cache_yolu(ek: str = "") -> str:
    """Önbellek yolu. Canlı kaynak Yahoo → `belge5_v1.pkl`; elle bir `fmp`/`oto`
    koşusu AYRI dosyaya yazar: canlı cron ve pano `belge5_v1.pkl`i okuyor, bir
    parite koşusu onu ezerse takip edilen defter sessizce kaynak değiştirir."""
    ad = ek or "v1"
    return CACHE_FILE.format(ek=ad if KAYNAK == "yahoo" else f"{ad}_{KAYNAK}")


def _data(ek=""):
    """Süreç içinde bir kez yükle, diske de yaz.

    Bellek anahtarı dosyanın MTIME'ıdır, yalnız varlığı değil: cron gece
    yeni pickle yazınca uzun ömürlü süreç (pano sunucusu) bir sonraki
    istekte diski yeniden okur. Yoksa sunucu ayakta kaldığı sürece açılışta
    yüklediği barla kalır ve pano günlük K/Z'yi bayat gösterir.
    """
    yol = _cache_yolu(ek)

    def _damga():
        try:
            return os.path.getmtime(yol)
        except OSError:
            return None

    damga = _damga()
    tutulan = _DATA.get(ek)
    if tutulan is None or tutulan[0] != damga:
        veri = load(cache=yol)
        _DATA[ek] = (_damga(), veri)    # load() dosyayı yeni yazmış olabilir
    return _DATA[ek][1]


def kos(start=None, end=None, capital=INITIAL_CAPITAL, **kw):
    """Tek koşu: veri + skor + backtest + ölçüt."""
    d = _data()
    qqq, tqqq = d["qqq"], d["tqqq"]
    # Faktörler TAM QQQ geçmişinde hesaplanır, backtest penceresine SONRA
    # kırpılır. TQQQ takviminde (2010-02-11 başlangıçlı) hesaplansaydı REE'nin
    # 20 günlük değişimi ve DOL'un EMA100'ü pencerenin ilk 20/100 gününü yerdi
    # ve skor tam da o günlerde eksik faktörle koşardı.
    reg = regime_score(d, qqq.index)
    r = backtest(qqq, tqqq, reg["score"], d["nakit"], start=start, end=end,
                 capital=capital, **kw)
    m = stats(r["equity"], r["trades"], r["acik"], r["exposure"], capital, r)
    return r, m, reg


# =========================================================================
# API — dashboard sözleşmesi (🧭 Rejim-5 / 🌐 Makro-5 ile aynı)
# =========================================================================
def _period_start(period, end_ts):
    m = {"1y": 365, "2y": 730, "5y": 1826, "10y": 3652, "max": 36500}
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

    return {"dates": dates, "qqq": qv, "tqqq": tv, "ema": ev,
            "score": sv, "wrsi": rv,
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


# =========================================================================
# "GENÇ DÜŞÜŞ" UYARISI — yalnız BİLGİ, motor bunu UYGULAMAZ
# =========================================================================
# 2026-11-10 deneyi: dip alımı %30 stopla kapanınca motor ertesi gün yeniden
# alıyor. 2020'de dip tam o gündü (+%488); sentetik 2008'de ve dot-com'da aynı
# davranış art arda stop yedirdi. İkisini ayıran tek ölçü stop anında düşüşün
# YAŞI çıktı: 2020'de QQQ zirvesinden 22 işlem günü, 2008/2000'in 16 stopunda
# 88-251 gün. Aday kural: "bu düşüşte dip stopu yendiyse yeni dip alımı ancak
# zirveden <= 60 işlem günü geçmişse". Gerçek TQQQ'da (2010-26) tek olay 2020
# olduğu için faydası KANITLANAMAZ; o yüzden motora girmedi, yalnız uyarı.
GENC_DUSUS_GUN = 60      # zirve yaşı sınırı (işlem günü); 30-120 arası aynı sonucu verdi
ZIRVE_PENCERE = 252      # zirve = son bu kadar barın en yüksek QQQ kapanışı


def genc_dusus_durumu(r, qqq_close, esik=GENC_DUSUS_GUN, pencere=ZIRVE_PENCERE):
    """Aday "genç düşüş" kuralı bugün ne derdi? Motorun kararını DEĞİŞTİRMEZ.

    "Bölüm" = QQQ'nun EMA200 üstündeki son kapanışından bugüne. Bölümdeki dip
    %30 stopları sayılır; son kapanışta verilmiş, henüz dolmamış stop emri de
    sayılır (uyarının en çok işe yarayacağı an tam o gündür).

    seviye:
      "uyari"    bölümde stop var VE zirve yaşı > eşik → kural dip alımını kilitlerdi
      "on_uyari" stop yok, dip pozisyonu açık, zirve yaşı > eşik → stop olursa kilitlenir
      "serbest"  bölümde stop var ama düşüş genç → kural yeniden alıma izin verir
      "yok"      söylenecek bir şey yok
    """
    cal = r["calendar"]
    qc = qqq_close[qqq_close.index <= cal[-1]].dropna()

    def yas(gun):
        s = qc[qc.index <= gun].iloc[-pencere:]
        i = int(np.argmax(s.to_numpy()))
        return len(s) - 1 - i, s.index[i], float(s.iloc[i])

    zy, zt, zf = yas(cal[-1])
    ust = (qqq_close.reindex(cal) > r["ema"].reindex(cal)).to_numpy()
    son_ust = int(np.flatnonzero(ust)[-1]) if ust.any() else -1
    at = {d: i for i, d in enumerate(cal)}

    # Stopun KARAR barı dolumdan bir önceki bardır; karar son EMA-üstü
    # kapanışla aynı güne denk gelirse de sayılır (motor deneyindeki sıra).
    stoplar = []
    for t in r["trades"]:
        if t["tur"] == "dip" and t["pay"] >= 1.0 and str(t["neden"]).startswith("zarar>"):
            i = at.get(pd.Timestamp(t["cikis"]))
            if i is not None and i - 1 >= son_ust:
                stoplar.append(t["cikis"])
    bekleyen = r.get("bekleyen") or []
    stop_bekliyor = any(b["tur"] == "cikis" and str(b["neden"]).startswith("zarar>")
                        for b in bekleyen)
    alim_bekliyor = any(b["tur"] == "al" and b["neden"] == "dip" for b in bekleyen)
    stop_sayisi = len(stoplar) + (1 if stop_bekliyor else 0)

    acik = r.get("acik")
    acik_dip = bool(acik and acik["tur"] == "dip")
    # Açık dip pozisyonu, kuralın kilitleyeceği bir anda mı açılmış?
    acik_kural_disi = False
    if acik_dip and stoplar:
        gi = at.get(pd.Timestamp(acik["giris"]))
        if gi is not None and any(s <= acik["giris"] for s in stoplar):
            acik_kural_disi = yas(cal[max(gi - 1, 0)])[0] > esik

    kilit = stop_sayisi > 0 and zy > esik
    if kilit or acik_kural_disi:
        seviye = "uyari"
    elif acik_dip and not stop_bekliyor and stop_sayisi == 0 and zy > esik:
        seviye = "on_uyari"
    elif stop_sayisi > 0:
        seviye = "serbest"
    else:
        seviye = "yok"
    return {"seviye": seviye, "kilit": bool(kilit), "esik": int(esik),
            "zirve_yasi": int(zy), "zirve_tarih": str(zt.date()), "zirve_fiyat": round(zf, 2),
            "stop_sayisi": int(stop_sayisi), "stop_bekliyor": bool(stop_bekliyor),
            "alim_bekliyor": bool(alim_bekliyor), "acik_dip": acik_dip,
            "acik_kural_disi": bool(acik_kural_disi)}


def pozisyon_tablosu(r, reg, qqq_close, dolum="acilis", maliyet_bps=MALIYET_BPS):
    """Pozisyon başına bir satır: giriş/çıkış koşulları, süre, kâr/zarar.

    Koşullar KARAR barından okunur (açılış dolumunda dolumdan bir önceki
    işlem günü), motorun gördüğü serilerle (`r["score"]`, `r["wrsi"]`,
    `r["ema"]`). Yarım satış ayrı bacak olarak satırın içinde durur."""
    cal = r["calendar"]
    at = {d: i for i, d in enumerate(cal)}
    px = r["tqqq"]
    anahtarlar = [k for k in FAKTORLER if k in reg.columns]
    mal = maliyet_bps / 10_000.0

    def sayi(x, n=1):
        x = float(x)
        return round(x, n) if np.isfinite(x) else None

    def kosul(dolum_gunu):
        d = pd.Timestamp(dolum_gunu)
        i = at[d] - (1 if dolum == "acilis" else 0)
        g = cal[max(i, 0)]
        q = float(qqq_close.loc[g]); e = float(r["ema"].loc[g])
        return {"tarih": str(g.date()), "skor": sayi(r["score"].loc[g]),
                "wrsi": sayi(r["wrsi"].loc[g]), "qqq": sayi(q, 2), "ema": sayi(e, 2),
                "qqq_ema_pct": sayi(100 * (q / e - 1)) if e else None,
                "yesil": [FAKTORLER[k].ad.split(" ")[0] for k in anahtarlar
                          if reg[k].loc[g] == 1.0],
                "kirmizi": [FAKTORLER[k].ad.split(" ")[0] for k in anahtarlar
                            if reg[k].loc[g] == 0.0]}

    gruplar = {}
    for t in r["trades"] + ([r["acik"]] if r["acik"] else []):
        gruplar.setdefault(t["giris"], []).append(t)
    satirlar = []
    for n, (giris, bacak) in enumerate(gruplar.items(), 1):
        acik = bacak[-1]["neden"] == "AÇIK"
        kalan, getiri, net, cikislar = 1.0, 0.0, 0.0, []
        for t in bacak:
            pay = kalan * t["pay"] if t["pay"] < 1 else kalan
            getiri += pay * t["getiri_pct"]
            # sabit tutar: her pozisyona aynı para, iki yön maliyet dahil
            net += pay * (t["cikis_fiyat"] * (1 - mal) / (t["giris_fiyat"] * (1 + mal)) - 1)
            kalan -= pay
            kapali = not (acik and t is bacak[-1])
            cikislar.append({
                "tarih": t["cikis"] if kapali else None,
                "fiyat": t["cikis_fiyat"], "pay_pct": round(100 * pay, 1),
                "getiri_pct": t["getiri_pct"], "kar": t["kar"], "neden": t["neden"],
                "kosul": kosul(t["cikis"]) if kapali else None})
        son = cal[-1] if acik else pd.Timestamp(bacak[-1]["cikis"])
        g0 = pd.Timestamp(giris)
        seg = px.loc[g0:son]
        gf = bacak[0]["giris_fiyat"]
        satirlar.append({
            "no": n, "tur": bacak[0]["tur"], "acik": acik,
            "giris": {"tarih": giris, "fiyat": gf, "kosul": kosul(giris)},
            "cikislar": cikislar,
            "gun": int((son - g0).days), "bar": int(at[son] - at[g0]),
            "kar": round(sum(t["kar"] for t in bacak), 2),
            "getiri_pct": round(getiri, 2),
            "sabit_10k": round(10_000 * net, 0),
            "en_dip_pct": round(100 * (float(seg.min()) / gf - 1), 1),
            "en_tepe_pct": round(100 * (float(seg.max()) / gf - 1), 1)})
    return satirlar


def run_api(params: dict) -> dict:
    p = params or {}
    wmode = p.get("weekly_mode", "closed")     # belgenin ima ettiği okuma
    if wmode not in ("developing", "closed"):
        raise ValueError("weekly_mode: 'developing' veya 'closed'")
    dolum = p.get("dolum", "acilis")
    if dolum not in ("acilis", "kapanis"):
        raise ValueError("dolum: 'acilis' veya 'kapanis'")
    bps = float(p.get("maliyet_bps", MALIYET_BPS))
    if not (0 <= bps <= 100):
        raise ValueError("İşlem maliyeti 0-100 bps arası olmalı")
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
    cap = float(p.get("initial_capital", INITIAL_CAPITAL))
    import sigorta_lab as SG
    sigorta_ayar = SG.ayar_dogrula(p.get("sigorta"))   # None = kapalı

    d = _data()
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
                 weekly_mode=wmode, maliyet_bps=bps, nakit_faiz=faiz, dolum=dolum,
                 half_gain=hg, half_frac=hs / 100.0, tp_bekle=tpb)
    cal = r["calendar"]
    allt = r["trades"] + ([r["acik"]] if r["acik"] else [])
    m = stats(r["equity"], r["trades"], r["acik"], r["exposure"], cap, r)

    qc = qqq_df["close"]; tc = tqqq_df["close"]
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
               "partial": bool(t["pay"] < 1.0),      # yarım satış bacağı mı
               "score": 0} for t in allt]

    return {
        "config": {
            "method": "belge", "universe_n": 1,
            "start": str(cal[0].date()), "end": str(cal[-1].date()),
            "period": p.get("period", "2y"), "date_range": date_range,
            "signal_sym": SIGNAL_SYM, "trade_sym": TRADE_SYM,
            "ema_len": EMA_LEN, "wrsi_len": WRSI_LEN, "n_factors": len(FAKTORLER),
            "score_buy": SCORE_BUY, "score_exit": SCORE_EXIT,
            "score_dip": SCORE_DIP, "score_dip_exit": SCORE_DIP_EXIT,
            "rsi_buy": RSI_BUY, "rsi_exit": RSI_EXIT, "rsi_dip": RSI_DIP,
            "half_gain": hg, "half_sell": hs, "tp_bekle": tpb,
            "dip_loss_stop": DIP_LOSS_STOP,
            "recovery_days": RECOVERY_DAYS,
            "allow_dip": True, "dip_promote": False, "smooth": SMOOTH_DAYS,
            "weekly_mode": wmode, "zero_cost": (bps == 0),
            "dolum": dolum, "maliyet_bps": bps, "nakit_faiz": faiz,
            "nakit_seri": NAKIT_SERI,
            "faiz_kazanc": round(float(m.get("faiz", 0.0)), 0),
            "maliyet_top": round(float(m.get("maliyet", 0.0)), 0),
            "ort_pozisyon": round(float(m.get("ort_pozisyon_tum", 0.0)), 1),
            "vol_hedef": 0, "vol_bant": 0.2, "vol_dip_tam": False,
            "bilesik": True, "n_dengeleme": 0,
        },
        "bench_label": f"{SIGNAL_SYM} al-tut",
        "metrics": {
            "roi": round(m["roi"], 1), "spy_roi": round(bm["roi"], 1),
            "alpha": round(m["roi"] - bm["roi"], 1),
            "max_dd": round(m["maxdd"], 1), "win_rate": round(m["isabet"], 1),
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
        "equity": equity,
        "monthly": _monthly_table(eq, bench),
        "trades": trades,
        "pozisyonlar": pozisyon_tablosu(r, reg, qc, dolum, bps),
        "grid": [],
        "chart": _chart(r, reg, qc, tc, cal),
        # 🛡️ Ayrı katman: Belge-5'in yukarıdaki ölçütlerine DOKUNMAZ.
        "sigorta": (SG.rapor(r, d, reg, sigorta_ayar, ema(qc, EMA_LEN))
                    if sigorta_ayar else None),
    }


# =========================================================================
# DOĞRULAMA — belgenin kendi yazdığı rakamlara karşı
# =========================================================================
def dogrula(weekly_mode="closed", **kw) -> dict:
    """Uygulamayı belgenin raporladığı sonuçlara karşı sınar ve tabloyu basar.

    Belgede yazan her sayı burada bir hedeftir. Tolerans: oranlarda mutlak
    1,5 puan, sayımlarda ±2 işlem. Geçemeyen satır GİZLENMEZ."""
    d = _data()
    reg = regime_score(d, d["qqq"].index)

    def kos_(start=None, end=None):
        r = backtest(d["qqq"], d["tqqq"], reg["score"], d["nakit"],
                     start=start, end=end, weekly_mode=weekly_mode, **kw)
        return r, stats(r["equity"], r["trades"], r["acik"], r["exposure"], r=r)

    r, m = kos_()
    _, a = kos_(end="2017-12-31")
    _, z = kos_(start="2018-01-01")
    cal = r["calendar"]
    H = BELGE_HEDEF
    g = sum(1 for _d, k in r["marks"] if k in ("normal", "dip"))
    dp = sum(1 for _d, k in r["marks"] if k == "dip")
    ya = sum(1 for _d, k in r["marks"] if k == "yarim")
    ck = sum(1 for _d, k in r["marks"] if k == "sat")

    # look-ahead yön sınavı: ileri kaydırınca İYİLEŞMELİ, geciktirince KÖTÜLEŞMELİ
    _, ileri = kos_() if False else (None, None)
    ri = backtest(d["qqq"], d["tqqq"], reg["score"], d["nakit"],
                  weekly_mode=weekly_mode, sinyal_kaydir=-1, **kw)
    rg = backtest(d["qqq"], d["tqqq"], reg["score"], d["nakit"],
                  weekly_mode=weekly_mode, sinyal_kaydir=+1, **kw)
    mi = stats(ri["equity"], ri["trades"], ri["acik"], ri["exposure"])
    mg = stats(rg["equity"], rg["trades"], rg["acik"], rg["exposure"])

    satirlar = [
        ("işlem günü", len(cal), H["islem_gunu"], 0, 0),
        ("CAGR %", m["cagr"], H["cagr"], 1.5, 1),
        ("MaxDD %", m["maxdd"], H["maxdd"], 1.5, 1),
        ("giriş", g, H["giris"], 2, 0),
        ("  bunun dip'i", dp, H["dip_giris"], 2, 0),
        ("yarım satış", ya, H["yarim"], 2, 0),
        ("çıkış", ck, H["cikis"], 2, 0),
        ("piyasada %", m["piyasada"], H["piyasada"], 1.5, 1),
        ("ort. pozisyon %", m["ort_pozisyon_tum"], H["ort_pozisyon"], 1.5, 1),
        ("medyan düşüş %", m["medyan_dd"], H["medyan_dd"], 1.5, 1),
        ("%20+ düşüşte gün %", m["dd20_gun_pct"], H["dd20_gun_pct"], 1.5, 1),
        ("2010-17 CAGR %", a["cagr"], H["d1_cagr"], 1.5, 1),
        ("2010-17 Calmar", a["calmar"], H["d1_calmar"], 0.10, 2),
        ("2018-26 CAGR %", z["cagr"], H["d2_cagr"], 1.5, 1),
        ("2018-26 Calmar", z["calmar"], H["d2_calmar"], 0.10, 2),
        ("+1g ileri CAGR %", mi["cagr"], H["ileri1_cagr"], 1.5, 1),
        ("+1g gecikme CAGR %", mg["cagr"], H["geri1_cagr"], 1.5, 1),
    ]
    gecen = 0
    print("=" * 74)
    print(f"BELGE DOĞRULAMASI · haftalık RSI={weekly_mode}"
          + (f" · {kw}" if kw else ""))
    print("=" * 74)
    print(f"{'ÖLÇÜT':22s} {'bulunan':>10s} {'belge':>10s}   ")
    print("-" * 74)
    for ad, bul, hed, tol, nd in satirlar:
        ok = abs(float(bul) - float(hed)) <= tol
        gecen += ok
        print(f"{ad:22s} {bul:>10.{nd}f} {hed:>10.{nd}f}   {'✅' if ok else '❌'}")
    print("-" * 74)
    print(f"{gecen}/{len(satirlar)} ölçüt belgeyle uyuştu")
    yon = mi["cagr"] > m["cagr"] > mg["cagr"]
    print(f"look-ahead yön sınavı: ileri {mi['cagr']:.1f} > gerçek {m['cagr']:.1f} "
          f"> gecikmeli {mg['cagr']:.1f}  {'✅ motor geleceği görmüyor' if yon else '❌ SIRA BOZUK'}")
    return {"gecen": gecen, "toplam": len(satirlar), "yon": yon, "metrics": m}


def _cli_parser():
    import argparse
    ap = argparse.ArgumentParser(description="🧾 Belge-5")
    ap.add_argument("--wmode", default="closed", choices=["closed", "developing"])
    ap.add_argument("--dolum", default="acilis", choices=["acilis", "kapanis"])
    ap.add_argument("--bps", type=float, default=MALIYET_BPS)
    ap.add_argument("--kaynak", default="yahoo", choices=list(KAYNAKLAR),
                    help="veri kaynağı: yahoo (varsayılan) · fmp · oto = FMP, gelmezse Yahoo")
    return ap


if __name__ == "__main__":
    a = _cli_parser().parse_args()
    KAYNAK = a.kaynak
    dogrula(weekly_mode=a.wmode, dolum=a.dolum, maliyet_bps=a.bps)
