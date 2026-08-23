"""tqqq_rejim.py — TQQQ REJİM STRATEJİSİ.

Şartnameye harfiyen sadık, sıfır maliyetli backtest.
Sinyaller QQQ üzerinden üretilir, işlemler TQQQ'da yapılır.

    NORMAL ALIM   : skor >= %50  VE  QQQ > EMA200  VE  haftalık RSI > 50
    DİP ALIMI     : haftalık RSI < 40  VE  skor >= %20      (EMA200 aranmaz)
    NORMAL ÇIKIŞ  : skor < %30  VEYA  QQQ < EMA200  VEYA  haftalık RSI < 45
    DİP ÇIKIŞI    : skor < %10  VEYA  zarar > %30  VEYA  60 günde toparlanma yok
                    EMA200 altı dipte çıkış sebebi DEĞİL; QQQ EMA200'ü geri
                    aldığında (ema_rearmed) EMA200 kuralı yeniden aktif olur.
    YARIM SATIŞ   : %100 kârda pozisyonun %50'si, pozisyon başına BİR KEZ
    HİSTEREZİS    : RSI 45/50 · skor %30/%50

MALİYET YOK. Komisyon 0, kayma 0; tüm dolumlar ham kapanış fiyatından.
AYNI BARDA HEM ÇIKIŞ HEM GİRİŞ YOK. Döngü sırası: önce çıkış, sonra alım;
alım yalnız bar BAŞINDA zaten nakitte olunan barlarda değerlendirilir.
KESİN KARŞILAŞTIRMA. `>` ve `<` kullanılır; eşitlik hiçbir işlem tetiklemez.

REJİM SKORU — 5 FMP MAKRO SERİSİ, EŞİT AĞIRLIK
----------------------------------------------
Her faktör 20 puan → skor ∈ {0, 20, 40, 60, 80, 100}.
Şartnamedeki "en az 3 faktör olumluysa skor >= %50" kuralı eşit ağırlıktan
KENDİLİĞİNDEN çıkar: 3 olumlu = %60 >= %50 · 2 olumlu = %40 < %50.

  1. Real GDP           : reel GSYH bir önceki çeyreğe göre arttı mı
  2. CPI                : yıllık enflasyon kendi 12 aylık ortalamasının altında mı
  3. Unemployment Rate  : işsizlik 3 ay öncesine göre yükselmemiş mi (düşüş/stabil)
  4. Nonfarm Payrolls   : tarım dışı istihdam kendi 12 aylık ortalamasının üstünde mi
  5. Federal Funds Rate : politika faizi kendi 12 aylık ortalamasının üstünde değil mi

VERİ KAYNAĞI
------------
`source="fmp"` (varsayılan, şartnamenin istediği) — FMP `economic-indicators`.
DİKKAT, ÖLÇÜLDÜ (2026-08-22): bu FMP planında makro uçları GEÇMİŞ VERMİYOR.
`realGDP` 1 satır, `CPI` 2, `unemploymentRate` 2, `federalFunds` 3 satır döndü;
tarih aralığı verilince boş liste geldi. `v4/economic` 403. Yani FMP ile
2010-2026 backtest'i kurulamaz — kod değil, plan kapsamı engeli. Bu yüzden
yükleyici sessizce eksik seriyle devam ETMEZ, açık hatayla durur (fail-closed).

`source="fred"` — aynı beş seri, tam geçmişiyle (GDPC1 · CPIAUCSL · UNRATE ·
PAYEMS · FEDFUNDS). FMP verisi gelene kadar stratejinin ölçülebilmesi için.

YAYIN GECİKMESİ (look-ahead'in asıl kaynağı)
--------------------------------------------
Makro seriler GÖZLEM tarihiyle etiketlenir ama haftalar sonra yayımlanır.
2010-03-01 gözlemli CPI ~2010-04-15'te açıklanır; onu 1 Mart'ta bilmek
look-ahead'dir. Bu yüzden her seri ÖNCE kendi yayın gecikmesi kadar ötelenir,
SONRA günlük takvime `ffill` ile taşınır. Gecikmeler MACRO tablosunda açık ve
ayarlanabilir.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import urllib.parse
import urllib.request

import numpy as np
import pandas as pd

# ---- şartname eşikleri (değiştirilemez kurallar) ------------------------
SCORE_BUY = 50.0          # normal giriş:  skor >=
SCORE_EXIT = 30.0         # normal çıkış:  skor <
SCORE_DIP = 20.0          # dip giriş:     skor >=
SCORE_DIP_EXIT = 10.0     # dip çıkış:     skor <
RSI_BUY = 50.0            # normal giriş:  hRSI >
RSI_EXIT = 45.0           # normal çıkış:  hRSI <
RSI_DIP = 40.0            # dip giriş:     hRSI <
DIP_LOSS_STOP = 30.0      # dip çıkış:     zarar > %30
RECOVERY_DAYS = 60        # dip çıkış:     60 günde toparlanma yok
HALF_GAIN = 100.0         # yarım satış:   %100 kâr
EMA_LEN = 200
WRSI_LEN = 14

SIGNAL_SYM = "QQQ"
TRADE_SYM = "TQQQ"
INITIAL_CAPITAL = 10_000.0

FMP_BASE = "https://financialmodelingprep.com/stable"
FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv?id="


# =========================================================================
# HTTP
# =========================================================================
_URLLIB_OK = True          # bir kez başarısız olursa doğrudan curl'e geçilir


def _http_get(url: str, timeout: int = 30) -> bytes:
    """urllib; olmazsa curl. (Bazı ortamlarda urllib'in soketi kapalı olabiliyor;
    ilk başarısızlıktan sonra her istekte 30 sn beklememek için bayrak düşer.)"""
    global _URLLIB_OK
    if _URLLIB_OK:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "tqqq-rejim/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception:
            _URLLIB_OK = False
    if True:
        out = subprocess.run(["curl", "-sS", "--max-time", str(timeout), url],
                             capture_output=True, check=False)
        if out.returncode != 0 or not out.stdout:
            raise RuntimeError(f"indirilemedi: {url.split('?')[0]} "
                               f"({out.stderr.decode()[:120]})")
        return out.stdout


def _api_key(explicit=None):
    k = explicit or os.environ.get("FMP_API_KEY")
    if k:
        return k
    p = os.path.expanduser("~/.portfolio_keys.json")
    if os.path.exists(p):
        with open(p) as fh:
            return json.load(fh).get("FMP_API_KEY")
    return None


# =========================================================================
# FİYAT
# =========================================================================
def fetch_prices(symbol: str, start: str, end: str, apikey=None) -> pd.Series:
    """FMP günlük kapanış serisi."""
    q = urllib.parse.urlencode({"symbol": symbol, "from": start, "to": end,
                                "apikey": _api_key(apikey)})
    raw = json.loads(_http_get(f"{FMP_BASE}/historical-price-eod/full?{q}", 60))
    if not isinstance(raw, list) or not raw:
        raise RuntimeError(f"{symbol}: fiyat verisi boş")
    s = pd.Series({pd.Timestamp(b["date"]): float(b["close"]) for b in raw})
    return s.sort_index()


# =========================================================================
# MAKRO — 5 FAKTÖR
# =========================================================================
def _f_gdp(x):
    """1. Reel GSYH bir önceki çeyreğe göre arttı mı."""
    return x > x.shift(1)


def _f_cpi(x):
    """2. Yıllık enflasyon kendi 12 aylık ortalamasının altında mı (sakin mi)."""
    yoy = x.pct_change(12) * 100.0
    return yoy < yoy.rolling(12, min_periods=12).mean()


def _f_unemp(x):
    """3. İşsizlik 3 ay öncesine göre YÜKSELMEMİŞ mi (düşüşte veya stabil).

    'Stabil' eşitliği KAPSAR, o yüzden burada `<=` doğru okuma. Şartnamenin
    'kesin karşılaştırma' kuralı işlem tetikleyicileri içindir (QQQ/EMA200,
    RSI, skor); bu bir faktör tanımı."""
    return x <= x.shift(3)


def _f_ust_ort(x):
    """4. Seri kendi 12 aylık ortalamasının üstünde mi (artış trendi).

    Tarım dışı istihdam neredeyse tekdüze artar; 12 aylık ortalamanın ALTINA
    inmesi resesyon işaretidir. Bu yüzden ölçüt 'artıyor mu' değil, 'kendi
    trendinin üstünde mi'."""
    return x > x.rolling(12, min_periods=12).mean()


def _f_alt_ort(x):
    """Seri kendi 12 aylık ortalamasının ÜSTÜNDE DEĞİL mi (baskı/stres yok).

    Politika faizinde 'para politikası gevşek', kredi farkında 'kredi stresi
    yok', tahvil faizinde 'faiz baskısı yok' anlamına gelir — aynı şekil.

    `<=` bilinçli: 2009-2015 sıfır-faiz döneminde seri sabit kalır ve `<` olsaydı
    o yılların tamamı 'baskı var' diye okunurdu — oysa politika o dönemde en
    gevşek hâlindeydi."""
    return x <= x.rolling(12, min_periods=12).mean()


# ad: (FMP adı, FRED kodu, yayın gecikmesi, faktör fonksiyonu, açıklama)
MACRO = {
    "realGDP": ("realGDP", "GDPC1",
                pd.DateOffset(months=4), _f_gdp,
                "reel GSYH çeyreklik artış"),
    "CPI": ("CPI", "CPIAUCSL",
            pd.DateOffset(months=1, days=15), _f_cpi,
            "enflasyon kendi eğiliminin altında"),
    "unemploymentRate": ("unemploymentRate", "UNRATE",
                         pd.DateOffset(months=1, days=10), _f_unemp,
                         "işsizlik düşüşte veya stabil"),
    # 4. sıra 2026-08-22'de INDPRO → PAYEMS olarak değiştirildi (makro_grid.py
    # araması, C(10,5)=252 kombinasyon). Arama-dışı veride ikisi EŞİT çıktı
    # (2018-06-30 sonrası her ikisi de 25/252, Sharpe 1,08); tam geçmişte PAYEMS
    # önde (Sharpe 1,03 vs 1,01). Yayın gecikmesi UNRATE ile aynı, çünkü ikisi de
    # BLS'in aynı 'Employment Situation' bülteninde çıkar.
    "nonfarmPayrolls": ("totalNonfarmPayroll", "PAYEMS",
                        pd.DateOffset(months=1, days=10), _f_ust_ort,
                        "tarım dışı istihdam artış trendinde"),
    "federalFunds": ("federalFunds", "FEDFUNDS",
                     pd.DateOffset(months=1, days=3), _f_alt_ort,
                     "politika faizi baskı yapmıyor"),
}


# ---- ikinci faktör seti: 18 serilik aramanın kazananı (makro_grid18.py) ------
# Kurallar AYNI, yalnız rejim skorunu besleyen 5 seri farklı. FMP karşılığı
# olmadığı için bu set YALNIZ FRED ile çalışır.
DENEY = {
    "kredifarki":  (None, "BAA10Y",   pd.DateOffset(months=1, days=1),  _f_alt_ort,
                    "Baa kredi farkı 12 ay ort. altında"),
    "CPI":         ("CPI", "CPIAUCSL", pd.DateOffset(months=1, days=15), _f_cpi,
                    "enflasyon kendi eğiliminin altında"),
    "tahvil10y":   (None, "DGS10",    pd.DateOffset(months=1, days=1),  _f_alt_ort,
                    "10Y faiz 12 ay ort. üstünde değil"),
    "cekirdekPCE": (None, "PCEPILFE", pd.DateOffset(months=1, days=27), _f_cpi,
                    "çekirdek enflasyon eğiliminin altında"),
    "tuketiciguveni": (None, "UMCSENT", pd.DateOffset(months=1),        _f_ust_ort,
                       "tüketici güveni 12 ay ort. üstünde"),
}

# Arayüzde gösterilecek SADE Türkçe adlar ve kuralın günlük dille karşılığı.
# (Faktör tablolarının tuple şeklini bozmamak için ayrı tutuldu.)
ETIKET = {
    "realGDP":        ("Reel GSYH",            "GDPC1",    "ekonomi geçen çeyreğe göre büyüdü mü"),
    "CPI":            ("Enflasyon (TÜFE)",     "CPIAUCSL", "yıllık enflasyon kendi son 1 yıllık ortalamasının altında mı"),
    "unemploymentRate": ("İşsizlik oranı",     "UNRATE",   "işsizlik 3 ay öncesine göre yükselmemiş mi"),
    "nonfarmPayrolls": ("İstihdam",            "PAYEMS",   "tarım dışı istihdam son 1 yıllık ortalamasının üstünde mi"),
    "federalFunds":   ("Politika faizi",       "FEDFUNDS", "faiz son 1 yıllık ortalamasının üstünde DEĞİL mi"),
    # deney seti
    "kredifarki":     ("Kredi farkı",          "BAA10Y",   "şirket tahvili risk primi son 1 yıllık ortalamasının altında mı"),
    "tahvil10y":      ("10 yıllık faiz",       "DGS10",    "10 yıllık tahvil faizi son 1 yıllık ortalamasının üstünde DEĞİL mi"),
    "cekirdekPCE":    ("Çekirdek enflasyon",   "PCEPILFE", "gıda/enerji hariç enflasyon kendi eğiliminin altında mı"),
    "tuketiciguveni": ("Tüketici güveni",      "UMCSENT",  "güven endeksi son 1 yıllık ortalamasının üstünde mi"),
}

MACRO_SETS = {"canli": MACRO, "deney": DENEY}


def _aylik(s: pd.Series) -> pd.Series:
    """Günlük/haftalık seriyi aya indir.

    ZORUNLU: `rolling(12)` ham günlük seride '12 GÜN' demektir, '12 ay' değil.
    Ayın SON gözlemi ayın başına etiketlenir; bu yüzden bu serilerin yayın
    gecikmesi en az 1 ay olmak zorundadır. Aylık/çeyreklik serilerde bu adım
    hiç çalışmaz (gözlem aralığı 25 günden büyük)."""
    aralik = s.index.to_series().diff().median()
    if aralik is not None and aralik < pd.Timedelta("25D"):
        return s.resample("MS").last().dropna()
    return s


def fetch_macro(source="fmp", apikey=None, table=None) -> dict:
    """Beş makro seriyi indirir. Eksik/kısa seri → HATA (fail-closed).

    Sessizce eksik seriyle devam etmek rejim skorunu yanlış hesaplardı."""
    table = table or MACRO
    out = {}
    for key, (fmp_name, fred_id, _lag, _fn, _desc) in table.items():
        if source == "fred":
            raw = _http_get(FRED_CSV + fred_id, 30).decode()
            df = pd.read_csv(io.StringIO(raw))
            df.columns = ["date", "value"]
            v = pd.to_numeric(df["value"], errors="coerce")
            s = pd.Series(v.values, index=pd.to_datetime(df["date"])).dropna()
        elif source == "fmp":
            if fmp_name is None:
                raise RuntimeError(
                    f"'{key}' serisinin FMP karşılığı yok (yalnız FRED). "
                    f"Bu faktör seti source='fred' ile koşulur.")
            q = urllib.parse.urlencode({"name": fmp_name, "apikey": _api_key(apikey)})
            raw = json.loads(_http_get(f"{FMP_BASE}/economic-indicators?{q}", 30))
            if not isinstance(raw, list) or not raw:
                raise RuntimeError(
                    f"FMP '{fmp_name}' boş döndü. Bu plan makro geçmişi vermiyor "
                    f"(ölçüldü: realGDP 1 satır, CPI 2, unemploymentRate 2). "
                    f"source='fred' ile aynı seriyi tam geçmişiyle koşabilirsin.")
            s = pd.Series({pd.Timestamp(b["date"]): float(b["value"]) for b in raw})
            s = s.sort_index()
        else:
            raise ValueError("source: 'fmp' veya 'fred'")

        if len(s) < 24:
            raise RuntimeError(
                f"'{key}' yalnız {len(s)} gözlem içeriyor; faktörler 12 aylık "
                f"pencere istiyor. Kaynak: {source}. Eksik seriyle devam edilmez.")
        out[key] = s
    return out


def regime_score(macro: dict, calendar: pd.DatetimeIndex, table=None) -> pd.DataFrame:
    """Günlük rejim skoru + faktör tablosu.

    Her seri ÖNCE yayın gecikmesi kadar ötelenir (gözlem tarihi → gerçekte
    bilinebildiği tarih), SONRA günlük takvime ffill ile taşınır. ffill geçmişi
    ileri taşır, geleceği geri taşımaz.

    Skor = 20 × (olumlu faktör sayısı). Bir faktör bile bilinmiyorsa skor NaN —
    eksik veri '0' sayılmaz, çünkü veri yokluğu 'rejim kötü' demek değildir."""
    table = table or MACRO
    cols = {}
    for key, (_fmp, _fred, lag, fn, _desc) in table.items():
        s = _aylik(macro[key].astype(float).sort_index())
        flag = fn(s)                                   # gözlem tarihinde 0/1
        flag = flag.where(fn(s).notna() & s.notna())
        pub = pd.Series(flag.astype(float).values, index=s.index + lag)  # yayın tarihine ötele
        pub = pub[~pub.index.duplicated(keep="last")].sort_index()
        cols[key] = pub.reindex(pub.index.union(calendar)).ffill().reindex(calendar)
    df = pd.DataFrame(cols, index=calendar).astype(float)
    df["score"] = df[list(table)].sum(axis=1, skipna=False) * (100.0 / len(table))
    return df


# =========================================================================
# GÖSTERGELER
# =========================================================================
def ema(x: pd.Series, n: int) -> pd.Series:
    return x.astype(float).ewm(span=n, adjust=False).mean()


def wilder_rma(x: pd.Series, n: int) -> pd.Series:
    """Wilder yumuşatması: ilk n geçerli değerin SMA'sıyla tohumlanır."""
    v = x.astype(float).to_numpy()
    out = np.full(len(v), np.nan)
    ok = np.flatnonzero(~np.isnan(v))
    if len(ok) < n:
        return pd.Series(out, index=x.index)
    s = ok[0]
    out[s + n - 1] = v[s:s + n].mean()
    a = 1.0 / n
    for i in range(s + n, len(v)):
        out[i] = out[i - 1] if np.isnan(v[i]) else a * v[i] + (1 - a) * out[i - 1]
    return pd.Series(out, index=x.index)


def rsi(close: pd.Series, n: int) -> pd.Series:
    d = close.astype(float).diff()
    up = wilder_rma(d.clip(lower=0.0), n)
    dn = wilder_rma((-d).clip(lower=0.0), n)
    r = 100.0 - 100.0 / (1.0 + up / dn.replace(0.0, np.nan))
    r[(dn == 0) & (up > 0)] = 100.0
    return r


def weekly_rsi_daily(close: pd.Series, n=WRSI_LEN, mode="developing") -> pd.Series:
    """Haftalık RSI(n)'yi her GÜNLÜK bara yayar (hafta sonu Cuma).

    mode="developing" (varsayılan): içinde bulunulan haftanın kapanışı = O GÜNKÜ
        kapanış. Wilder özyinelemesi son KAPANMIŞ haftadan tek adım sürdürülür.
        Hafta içinde değer değişir ama her an yalnız o ana kadarki veriyi
        kullanır → look-ahead yok. Haftanın son işlem gününde değer, o haftanın
        kapanmış RSI'ına birebir eşittir (doğrulandı).
    mode="closed": yalnız son kapanmış haftanın RSI'ı — hafta içinde sabit."""
    close = close.astype(float).dropna()
    wk = close.resample("W-FRI").last().dropna()
    if len(wk) < n + 2:
        return pd.Series(np.nan, index=close.index)
    d = wk.diff()
    up = wilder_rma(d.clip(lower=0.0), n)
    dn = wilder_rma((-d).clip(lower=0.0), n)

    dp = pd.PeriodIndex(close.index, freq="W-FRI").asi8
    wp = pd.PeriodIndex(wk.index, freq="W-FRI").asi8
    k = np.searchsorted(wp, dp, side="left") - 1      # kendi haftasından ÖNCEKİ hafta
    ok = k >= 0
    ki = np.clip(k, 0, None)
    p_up = np.where(ok, up.to_numpy()[ki], np.nan)
    p_dn = np.where(ok, dn.to_numpy()[ki], np.nan)
    p_cl = np.where(ok, wk.to_numpy()[ki], np.nan)

    if mode == "closed":
        u, l = p_up, p_dn
    else:
        a = 1.0 / n
        chg = close.to_numpy() - p_cl
        u = a * np.clip(chg, 0, None) + (1 - a) * p_up
        l = a * np.clip(-chg, 0, None) + (1 - a) * p_dn
    r = 100.0 - 100.0 / (1.0 + u / np.where(l == 0, np.nan, l))
    r = np.where((l == 0) & (u > 0), 100.0, r)
    return pd.Series(r, index=close.index)


# =========================================================================
# BACKTEST — sıfır maliyet, tam pozisyon
# =========================================================================
def backtest(qqq: pd.Series, tqqq: pd.Series, score: pd.Series,
             start=None, end=None, capital=INITIAL_CAPITAL,
             ema_len=EMA_LEN, wrsi_len=WRSI_LEN, weekly_mode="developing",
             vol_hedef=0.0, vol_bant=0.20, vol_dip_tam=True, vol_win=20,
             bilesik=True) -> dict:
    """Şartnamedeki durum makinesi.

    Karar o barın kapanışında verilir, dolum AYNI kapanıştan yapılır (ham fiyat,
    komisyon ve kayma YOK). Göstergeler tam geçmiş üzerinde hesaplanıp pencereye
    kırpılır, böylece pencerenin ilk günü ısınmış gelir.

    OYNAKLIK HEDEFLEME (vol_hedef > 0 ile açılır) — ŞARTNAMEYE EK KURAL
    ------------------------------------------------------------------
    Giriş ve çıkış kurallarının HİÇBİRİ değişmez; yalnız pozisyonun BÜYÜKLÜĞÜ
    oynaklığa bağlanır:

        oran = min(1, vol_hedef / TQQQ'nun 20 günlük yıllık oynaklığı)

    Oran `vol_bant` kadar saparsa pozisyon yeniden boyutlandırılır. Orijinal
    şartnamede yeniden dengeleme YOKTUR, o yüzden bu bir EKTİR ve varsayılan
    olarak KAPALIDIR (vol_hedef=0 → davranış birebir eskisi).

    vol_dip_tam=True: DİP girişleri küçültülmez. Ölçüldü — dip alımları tanımı
    gereği oynaklığın tepede olduğu günlerde olur; küçültülürse en kârlı işlemler
    en küçük boyutla açılır ve 2020-2022 penceresi çöker (CAGR/DD 0,45 → 0,00).

    BİLEŞİK (bilesik=True, varsayılan)
    ----------------------------------
    Pozisyon O ANKİ sermayeden boyutlanır → kâr yeniden yatırılır.
    bilesik=False (KONTROL KOLU): pozisyon her zaman BAŞLANGIÇ sermayesinden
    boyutlanır; kâr/zarar kenarda birikir, yeniden yatırılmaz. Böylece manşet
    getiri bileşik büyümeden değil, yalnız stratejinin kendisinden gelir.
    Nakit başlangıç sermayesinin altına düşmüşse elde ne varsa o kadarı girer
    (olmayan parayla işlem yapılmaz).

    MUHASEBE NOTU: yeniden dengeleme açıkken defterdeki `pct` GİRİŞ FİYATINDAN
    ölçülen fiyat hareketidir (kurallar da onu kullanır), `pnl` ise elde tutulan
    payların AĞIRLIKLI MALİYETİNE göre gerçek para sonucudur. Kapalıyken ikisi
    aynı tabana oturur."""
    qema = ema(qqq, ema_len)
    wrsi = weekly_rsi_daily(qqq, wrsi_len, weekly_mode)

    cal = qqq.index.intersection(tqqq.index)
    if start:
        cal = cal[cal >= pd.Timestamp(start)]
    if end:
        cal = cal[cal <= pd.Timestamp(end)]
    if len(cal) < 2:
        raise ValueError("pencere çok kısa")

    # gerçekleşen oynaklık: TAM seride hesaplanıp pencereye kırpılır (ısınma için)
    if vol_hedef and vol_hedef > 0:
        lr = np.log(tqqq.astype(float)).diff()
        vol_s = (lr.rolling(int(vol_win)).std() * np.sqrt(252) * 100).reindex(cal)
    else:
        vol_s = None

    px = tqqq.reindex(cal)
    qc = qqq.reindex(cal)
    qe = qema.reindex(cal)
    rw = wrsi.reindex(cal)
    sw = score.reindex(cal)
    at = {d: i for i, d in enumerate(cal)}

    cash, shares = float(capital), 0.0
    pos = None                      # {px, dt, kind, half, rearmed, basis}
    trades, eq, marks = [], [], []
    days_in = 0
    n_dengeleme = 0

    def taban(varlik):
        """Pozisyonun boyutlanacağı sermaye tabanı."""
        return varlik if bilesik else min(float(capital), varlik)

    def oran(d, dip):
        """Pozisyon oranı. Oynaklık hedefleme kapalıysa her zaman 1.0."""
        if not vol_hedef or vol_hedef <= 0:
            return 1.0
        if dip and vol_dip_tam:
            return 1.0
        v = float(vol_s.loc[d]) if vol_s is not None else np.nan
        if not np.isfinite(v) or v <= 0:
            return 1.0
        return min(1.0, vol_hedef / v)

    def sell(d, price, frac, why):
        nonlocal cash, shares
        qty = shares if frac >= 1.0 else shares * frac
        cash += qty * price                       # maliyet yok
        shares -= qty
        trades.append({"giris": str(pos["dt"].date()), "cikis": str(d.date()),
                       "tur": pos["kind"], "pay": frac,
                       "giris_fiyat": round(pos["px"], 4),
                       "cikis_fiyat": round(price, 4),
                       "bar": at[d] - at[pos["dt"]],
                       "getiri_pct": round((price / pos["px"] - 1) * 100, 2),
                       "kar": round(qty * (price - pos["basis"]), 2), "neden": why})

    for d in cal:
        p = float(px.loc[d])
        s = float(sw.loc[d]); r = float(rw.loc[d])
        c = float(qc.loc[d]); e = float(qe.loc[d])
        # KESİN karşılaştırma; eşitlik hiçbir şey tetiklemez
        above = np.isfinite(c) and np.isfinite(e) and c > e
        below = np.isfinite(c) and np.isfinite(e) and c < e
        was_flat = shares == 0.0                  # bar BAŞINDAKİ durum

        # ---------------- 1) ÇIKIŞ / SATIŞ ----------------
        if shares > 0.0 and np.isfinite(p):
            if above and pos["kind"] == "dip":
                pos["rearmed"] = True             # EMA200 kuralı yeniden aktif

            # %100 kârda yarım satış — pozisyon başına bir kez
            if (not pos["half"]) and p > pos["px"] * (1 + HALF_GAIN / 100.0):
                sell(d, p, 0.5, f"+%{HALF_GAIN:.0f} yarım satış")
                pos["half"] = True
                marks.append((d, "yarim"))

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
                sell(d, p, 1.0, why)
                marks.append((d, "sat"))
                pos, shares = None, 0.0

        # ---------------- 2) ALIM ----------------
        # Yalnız bar BAŞINDA nakitte olunan barlarda; aynı barda çıkış+giriş yok.
        if was_flat and shares == 0.0 and np.isfinite(p) and p > 0:
            kind = None
            if np.isfinite(r) and np.isfinite(s) and r < RSI_DIP and s >= SCORE_DIP:
                kind = "dip"
            elif (np.isfinite(s) and np.isfinite(r)
                  and s >= SCORE_BUY and above and r > RSI_BUY):
                kind = "normal"
            if kind:
                yatirim = min(cash, taban(cash) * oran(d, kind == "dip"))
                shares = yatirim / p              # maliyet yok
                cash -= yatirim
                pos = {"px": p, "dt": d, "kind": kind, "half": False,
                       "rearmed": bool(above), "basis": p}
                marks.append((d, kind))

        # ---------------- 3) OYNAKLIK DENGELEMESİ (opsiyonel) ----------------
        # Kurallardan SONRA çalışır: bu bir alım-satım kararı değil, taşınan
        # pozisyonun büyüklüğünün ayarlanmasıdır.
        if vol_hedef and vol_hedef > 0 and shares > 0.0 and np.isfinite(p) and p > 0:
            varlik = cash + shares * p
            hedef_pay = taban(varlik) * oran(d, pos["kind"] == "dip") / p
            if hedef_pay > 0 and abs(hedef_pay - shares) / shares > vol_bant:
                if hedef_pay < shares:            # küçült: nakde çevir
                    cash += (shares - hedef_pay) * p
                else:                             # büyüt: ağırlıklı maliyet güncellenir
                    ek = hedef_pay - shares
                    pos["basis"] = (shares * pos["basis"] + ek * p) / hedef_pay
                    cash -= ek * p
                shares = hedef_pay
                n_dengeleme += 1

        if shares > 0.0:
            days_in += 1
        eq.append((d, cash + shares * (p if np.isfinite(p) else 0.0)))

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
            "marks": marks, "score": sw, "wrsi": rw, "ema": qe,
            "tqqq": px, "n_dengeleme": n_dengeleme}


def stats(equity: pd.Series, trades, acik=None, exposure=None,
          capital=INITIAL_CAPITAL) -> dict:
    eq = equity.dropna()
    yil = max((eq.index[-1] - eq.index[0]).days / 365.25, 1e-9)
    son = float(eq.iloc[-1])
    dd = float(((eq / eq.cummax() - 1) * 100).min())
    allt = list(trades) + ([acik] if acik else [])
    kaz = [t for t in allt if t["kar"] > 0]
    r = eq.pct_change().dropna()
    return {"roi": (son / capital - 1) * 100,
            "cagr": ((son / capital) ** (1 / yil) - 1) * 100,
            "maxdd": dd,
            "cagr_dd": ((son / capital) ** (1 / yil) - 1) * 100 / abs(dd) if dd else 0.0,
            "sharpe": float(r.mean() / r.std() * np.sqrt(252)) if r.std() > 0 else 0.0,
            "islem": len(allt),
            "isabet": 100 * len(kaz) / len(allt) if allt else 0.0,
            "piyasada": 100 * exposure if exposure is not None else 100.0,
            "son": son}


def buy_hold(price: pd.Series, cal, capital=INITIAL_CAPITAL) -> pd.Series:
    p = price.reindex(cal).ffill()
    return capital * p / float(p.dropna().iloc[0])


# =========================================================================
# ÇALIŞTIR
# =========================================================================
def load(source="fmp", start="2005-01-01", end=None, cache=None, table=None):
    end = end or str(pd.Timestamp.today().date())
    if cache and os.path.exists(cache):
        with open(cache, "rb") as fh:
            return pd.read_pickle(fh)
    d = {"qqq": fetch_prices(SIGNAL_SYM, start, end),
         "tqqq": fetch_prices(TRADE_SYM, start, end),
         "macro": fetch_macro(source, table=table)}
    if cache:
        pd.to_pickle(d, cache)
    return d


def report(source="fmp", start=None, end=None, cache=None, weekly_mode="developing"):
    d = load(source=source, cache=cache)
    qqq, tqqq = d["qqq"], d["tqqq"]
    cal = qqq.index.intersection(tqqq.index)
    reg = regime_score(d["macro"], cal)
    r = backtest(qqq, tqqq, reg["score"], start=start, end=end,
                 weekly_mode=weekly_mode)
    cal = r["calendar"]
    m = stats(r["equity"], r["trades"], r["acik"], r["exposure"])
    bq = stats(buy_hold(qqq, cal), [], exposure=1.0)
    bt = stats(buy_hold(tqqq, cal), [], exposure=1.0)

    print("=" * 96)
    print(f"TQQQ REJİM STRATEJİSİ · sinyal {SIGNAL_SYM} → işlem {TRADE_SYM} · "
          f"makro kaynağı: {source.upper()} · maliyet YOK")
    print("=" * 96)
    print(f"{cal[0].date()} → {cal[-1].date()}   ({len(cal)} işlem günü)\n")

    print("REJİM FAKTÖRLERİ (eşit ağırlık, her biri 20 puan)")
    for k, (_f, fred, lag, _fn, desc) in MACRO.items():
        on = reg[k].mean() * 100
        print(f"   {k:22s} {desc:42s} açık gün %{on:.0f}")
    sc = reg["score"].dropna()
    print(f"   skor: ilk geçerli gün {sc.index[0].date()} · ortalama %{sc.mean():.1f} · "
          f"≥%50 olan gün oranı %{100 * (sc >= 50).mean():.0f}\n")

    hdr = f"{'':26s} {'ROI':>10s} {'CAGR':>7s} {'MaxDD':>8s} {'CAGR/DD':>8s} {'Sharpe':>7s} {'islem':>6s} {'piyasada':>9s}"
    print(hdr); print("-" * 96)
    for nm, x in (("REJİM STRATEJİSİ", m), (f"{SIGNAL_SYM} al-tut", bq),
                  (f"{TRADE_SYM} al-tut", bt)):
        print(f"{nm:26s} {x['roi']:>9.1f}% {x['cagr']:>6.1f}% {x['maxdd']:>7.1f}% "
              f"{x['cagr_dd']:>8.2f} {x['sharpe']:>7.2f} {x['islem']:>6d} {x['piyasada']:>8.0f}%")

    print("\nİŞLEM DEFTERİ")
    print("-" * 96)
    print(f"{'giris':11s} {'cikis':13s} {'tur':7s} {'pay':>5s} {'bar':>5s} {'getiri':>8s}  neden")
    for t in list(r["trades"]) + ([r["acik"]] if r["acik"] else []):
        print(f"{t['giris']:11s} {str(t['cikis'])[:13]:13s} {t['tur']:7s} "
              f"{t['pay']:>5.2f} {t['bar']:>5d} {t['getiri_pct']:>7.1f}%  {t['neden']}")
    return r, reg, m


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="TQQQ Rejim Stratejisi backtest")
    ap.add_argument("--source", default="fmp", choices=["fmp", "fred"],
                    help="makro veri kaynağı (varsayılan fmp)")
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--cache", default=None, help="indirilen veriyi bu dosyada sakla")
    ap.add_argument("--weekly", default="developing", choices=["developing", "closed"])
    a = ap.parse_args()
    report(source=a.source, start=a.start, end=a.end, cache=a.cache,
           weekly_mode=a.weekly)


# =========================================================================
# DASHBOARD API
# =========================================================================
# backtest.html'in yanıt sözleşmesi (config/metrics/equity/monthly/trades/chart).
# Kurallar KİLİTLİ: bu yöntemin varlık sebebi şartnameye harfiyen sadık olması,
# o yüzden eşikler arayüzden değiştirilemez. Eşiklerle oynamak için 🧭 Rejim-5
# (rejim_lab) var. Buradan yalnız veri kaynağı, haftalık RSI okuması ve dönem
# seçilir.
CACHE_FILE = "/home/gokhan/swing2_cache/tqqq_rejim_{source}{ek}.pkl"
_DATA = {}


def _data(source="fred", macro_set="canli"):
    """Veriyi süreç içinde bir kez yükle, diske de yaz (dashboard her istekte
    yeniden indirmesin). Faktör setleri AYRI önbellek dosyaları kullanır."""
    anahtar = (source, macro_set)
    if anahtar not in _DATA:
        ek = "" if macro_set == "canli" else "_" + macro_set
        _DATA[anahtar] = load(source=source,
                              cache=CACHE_FILE.format(source=source, ek=ek),
                              table=MACRO_SETS[macro_set])
    return _DATA[anahtar]


def _period_start(period, end_ts):
    m = {"1y": 365, "2y": 730, "5y": 1826, "10y": 3652}
    return end_ts - pd.Timedelta(days=m.get(str(period), 730))


def _monthly_table(eq: pd.Series, bench: pd.Series):
    r = eq.resample("ME").last().pct_change().dropna() * 100
    rb = bench.resample("ME").last().pct_change().dropna() * 100 if bench is not None else None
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


def _num(v, nd=2):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return round(x, nd) if np.isfinite(x) else None


def _chart(r, reg, qqq, tqqq, cal, table=None):
    """🧭 Rejim-5 ile AYNI grafik sözleşmesi → arayüzde ortak çizim kodu."""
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
    for key, (_f, fred, _lag, _fn, desc) in (table or MACRO).items():
        v = reg[key].get(last, np.nan)
        ad, kod, kural = ETIKET.get(key, (key, fred, desc))
        snap.append({"key": key, "title": desc, "ad": ad, "kod": kod, "kural": kural,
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


def run_api(params: dict) -> dict:
    p = params or {}
    source = p.get("macro_source", "fred")
    if source not in ("fred", "fmp"):
        raise ValueError("macro_source: 'fred' veya 'fmp'")
    wmode = p.get("weekly_mode", "developing")
    if wmode not in ("developing", "closed"):
        raise ValueError("weekly_mode: 'developing' veya 'closed'")
    vh = float(p.get("vol_hedef", 0) or 0)
    if vh and not (10 <= vh <= 200):
        raise ValueError("Hedef oynaklık %10-%200 arası olmalı (0 = kapalı)")
    vb = float(p.get("vol_bant", 0.20) or 0.20)
    if not (0.02 <= vb <= 1.0):
        raise ValueError("Dengeleme bandı %2-%100 arası olmalı")
    vdt = bool(p.get("vol_dip_tam", False))
    bilesik = bool(p.get("bilesik", True))
    mset = p.get("macro_set", "canli")
    if mset not in MACRO_SETS:
        raise ValueError("macro_set: " + " veya ".join(MACRO_SETS))
    if mset != "canli" and source != "fred":
        raise ValueError(f"'{mset}' faktör setinin FMP karşılığı yok — kaynak FRED olmalı")
    table = MACRO_SETS[mset]
    cap = float(p.get("initial_capital", INITIAL_CAPITAL))

    d = _data(source, mset)
    qqq, tqqq = d["qqq"], d["tqqq"]
    full = qqq.index.intersection(tqqq.index)
    reg = regime_score(d["macro"], full, table=table)

    end_ts = pd.Timestamp(p["end_date"]) if p.get("end_date") else full[-1]
    if p.get("start_date") and p.get("end_date"):
        start_ts, date_range = pd.Timestamp(p["start_date"]), True
    else:
        start_ts, date_range = max(_period_start(p.get("period", "2y"), end_ts), full[0]), False

    r = backtest(qqq, tqqq, reg["score"], start=str(start_ts.date()),
                 end=str(end_ts.date()), capital=cap, weekly_mode=wmode,
                 vol_hedef=vh, vol_bant=vb, vol_dip_tam=vdt, bilesik=bilesik)
    cal = r["calendar"]
    allt = r["trades"] + ([r["acik"]] if r["acik"] else [])
    m = stats(r["equity"], r["trades"], r["acik"], r["exposure"], capital=cap)

    bench = buy_hold(qqq, cal, capital=cap)
    bm = stats(bench, [], exposure=1.0, capital=cap)

    eq = r["equity"]
    equity = [{"date": str(dt.date()), "equity": round(float(v), 2),
               "spy": (round(float(bench.loc[dt]), 2)
                       if dt in bench.index and np.isfinite(bench.loc[dt]) else None)}
              for dt, v in eq.items()]

    kaz = [t for t in allt if t["kar"] > 0]
    zar = [t for t in allt if t["kar"] <= 0]
    gp = sum(t["kar"] for t in kaz)
    gl = abs(sum(t["kar"] for t in zar))

    trades = [{"symbol": TRADE_SYM, "entry_date": t["giris"], "exit_date": t["cikis"],
               "entry": t["giris_fiyat"], "exit": t["cikis_fiyat"],
               "pnl": t["kar"], "pnl_pct": t["getiri_pct"],
               "outcome": t["neden"],
               "sector": ("🕳️ dip" if t["tur"] == "dip" else "📈 normal"),
               "partial": bool(t["pay"] < 1.0),      # yarım satış bacağı mı
               "score": 0} for t in allt]

    return {
        "config": {
            "method": ("makro" if mset == "canli" else "deney"),
            "macro_set": mset, "universe_n": 1,
            "start": str(cal[0].date()), "end": str(cal[-1].date()),
            "period": p.get("period", "2y"), "date_range": date_range,
            "signal_sym": SIGNAL_SYM, "trade_sym": TRADE_SYM,
            "ema_len": EMA_LEN, "wrsi_len": WRSI_LEN, "n_factors": len(table),
            "score_buy": SCORE_BUY, "score_exit": SCORE_EXIT,
            "score_dip": SCORE_DIP, "score_dip_exit": SCORE_DIP_EXIT,
            "rsi_buy": RSI_BUY, "rsi_exit": RSI_EXIT, "rsi_dip": RSI_DIP,
            "half_gain": HALF_GAIN, "dip_loss_stop": DIP_LOSS_STOP,
            "recovery_days": RECOVERY_DAYS,
            "allow_dip": True, "dip_promote": False, "smooth": 0,
            "weekly_mode": wmode, "macro_source": source, "zero_cost": True,
            "vol_hedef": vh, "vol_bant": vb, "vol_dip_tam": vdt,
            "bilesik": bilesik,
            "n_dengeleme": int(r["n_dengeleme"]),
        },
        "bench_label": f"{SIGNAL_SYM} al-tut",
        "metrics": {
            "roi": round(m["roi"], 1), "spy_roi": round(bm["roi"], 1),
            "alpha": round(m["roi"] - bm["roi"], 1),
            "max_dd": round(m["maxdd"], 1),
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
        "equity": equity,
        "monthly": _monthly_table(eq, bench),
        "trades": trades,
        "grid": [],
        "chart": _chart(r, reg, qqq, tqqq, cal, table),
    }
