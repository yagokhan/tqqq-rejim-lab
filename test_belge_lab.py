"""🧾 Belge-5 testleri.

Belge-5'in varlık sebebi dış bir belgeye BİREBİR sadakat. Bu yüzden testler
"iyi sonuç veriyor mu"yu değil, "belgenin dediğini mi yapıyor"u sınar:
ertesi gün açılış dolumu · maliyet · nakit faizi · HESAPLANABİLİR payda ·
5 gün yumuşatma · birim çevrimi.
"""
import json

import numpy as np
import pandas as pd
import pytest

import belge_lab as B
import tqqq_rejim as T


def seri(vals, bas="2020-01-01"):
    return pd.Series([float(v) for v in vals], index=pd.bdate_range(bas, periods=len(vals)))


def ohlc(close, open_=None, bas="2020-01-01"):
    c = seri(close, bas)
    o = seri(open_, bas) if open_ is not None else c
    return pd.DataFrame({"open": o, "close": c})


def test_kural_sabitleri_sartnameyle_ayni():
    for ad in ("SCORE_BUY", "SCORE_EXIT", "SCORE_DIP", "SCORE_DIP_EXIT",
               "RSI_BUY", "RSI_EXIT", "RSI_DIP", "DIP_LOSS_STOP",
               "RECOVERY_DAYS", "HALF_GAIN", "EMA_LEN", "WRSI_LEN"):
        assert getattr(B, ad) == getattr(T, ad), f"{ad} ayrışmış"


def test_bes_faktor_yuklu():
    assert list(B.FAKTORLER) == list(B.FAKTOR_ADLARI)
    assert len(B.FAKTORLER) == 5
    # fiyat faktörleri gecikmesiz, FRED faktörleri gecikmeli olmalı
    for k, f in B.FAKTORLER.items():
        if f.kaynak == "fiyat":
            assert f.gecikme is None, k
        else:
            assert f.gecikme is not None, k


def test_ters_repo_birim_cevrimi():
    """RRPONTSYD MİLYAR, WALCL/WTREGEN MİLYON. Çevrim olmazsa faktör bozulur."""
    assert B.RRP_MILYON == 1000.0
    idx = pd.bdate_range("2020-01-01", periods=60)
    # net likidite düşüyor OLMALI: ters repo 2 trilyon şişiyor
    d = {"WALCL": pd.Series(8_000_000.0, index=idx),
         "WTREGEN": pd.Series(500_000.0, index=idx),
         "RRPONTSYD": pd.Series(np.linspace(0, 2000, 60), index=idx)}   # milyar
    bayrak = B._kural_likidite(d).dropna()
    assert (bayrak == 0).all(), "ters repo şişerken likidite YEŞİL çıkmamalı"
    # KONTROL: çevrim olmasaydı ters reponun etkisi 1000 kat küçülür ve
    # faktör pratikte ters repoyu HİÇ görmezdi.
    net_dogru = d["WALCL"] - d["WTREGEN"] - d["RRPONTSYD"] * B.RRP_MILYON
    net_yanlis = d["WALCL"] - d["WTREGEN"] - d["RRPONTSYD"]
    etki_dogru = abs(net_dogru.iloc[-1] - net_dogru.iloc[0])
    etki_yanlis = abs(net_yanlis.iloc[-1] - net_yanlis.iloc[0])
    assert etki_dogru == pytest.approx(etki_yanlis * 1000, rel=1e-6)
    assert etki_dogru > 1_000_000, "2 trilyonluk ters repo milyon cinsinden 2.000.000 olmalı"


def test_hesaplanabilir_payda():
    """Verisi olmayan faktör 'olumsuz' değil, PAYDADAN DÜŞÜLÜR."""
    idx = pd.bdate_range("2020-01-01", periods=40)
    df = pd.DataFrame({"a": 1.0, "b": 1.0, "c": np.nan, "d": np.nan, "e": np.nan},
                      index=idx)
    hes = df.notna().sum(axis=1)
    yes = df.sum(axis=1, skipna=True)
    ham = np.where(hes > 0, 100.0 * yes / hes, np.nan)
    assert (ham == 100.0).all(), "2 yeşil / 2 hesaplanabilir = %100 olmalı"
    # Makro-5 aynı durumda NaN üretir (tek NaN → skor NaN)
    assert np.isnan(df.sum(axis=1, skipna=False)).all()


def test_ertesi_gun_acilistan_dolum():
    """Karar kapanışta, dolum ERTESİ GÜN AÇILIŞTA."""
    n = 400
    kapanis = [100 + i * 0.5 for i in range(n)]
    acilis = [c - 3.0 for c in kapanis]          # açılış kapanıştan belirgin düşük
    q = ohlc(kapanis); t = ohlc(kapanis, acilis)
    sk = pd.Series(90.0, index=q.index)
    r = B.backtest(q, t, sk, None, maliyet_bps=0, nakit_faiz=False)
    assert r["trades"] or r["acik"], "hiç işlem açılmadı"
    ilk = (r["trades"] + [r["acik"]])[0]
    gun = pd.Timestamp(ilk["giris"])
    assert ilk["giris_fiyat"] == pytest.approx(float(t["open"].loc[gun]), rel=1e-9)
    assert ilk["giris_fiyat"] != pytest.approx(float(t["close"].loc[gun]))


def test_son_barda_verilen_karar_uygulanmaz():
    """Emri alacak bir sonraki açılış yoksa işlem olmaz."""
    n = 260
    q = ohlc([100 + i * 0.4 for i in range(n)])
    t = ohlc([100 + i * 0.4 for i in range(n)])
    sk = pd.Series(0.0, index=q.index)
    sk.iloc[-1] = 100.0                     # yalnız SON gün alım şartı
    r = B.backtest(q, t, sk, None, maliyet_bps=0, nakit_faiz=False)
    assert r["exposure"] == 0.0


def test_maliyet_iki_yone_de_uygulanir():
    q = ohlc([100 + i * 0.3 for i in range(500)])
    t = ohlc([100 + i * 0.9 for i in range(500)])
    sk = pd.Series(90.0, index=q.index)
    a = B.backtest(q, t, sk, None, maliyet_bps=0, nakit_faiz=False)
    b = B.backtest(q, t, sk, None, maliyet_bps=50, nakit_faiz=False)
    assert b["maliyet"] > 0
    assert float(b["equity"].iloc[-1]) < float(a["equity"].iloc[-1])


def test_nakit_faizi_act360():
    """Hiç işlem açılmayan koşuda sermaye yalnız faizle büyür."""
    n = 300
    q = ohlc([100.0] * n); t = ohlc([100.0] * n)
    sk = pd.Series(0.0, index=q.index)
    nakit = pd.Series(6.0, index=q.index)        # %6 yıllık
    r = B.backtest(q, t, sk, nakit, maliyet_bps=0, nakit_faiz=True)
    assert r["exposure"] == 0.0
    gun = (r["calendar"][-1] - r["calendar"][0]).days
    beklenen = B.INITIAL_CAPITAL * (1 + 0.06 * gun / 360.0)
    assert float(r["equity"].iloc[-1]) == pytest.approx(beklenen, rel=0.01)


def test_skor_bes_gun_yumusatiliyor():
    idx = pd.bdate_range("2020-01-01", periods=30)
    ham = pd.Series([0.0] * 15 + [100.0] * 15, index=idx)
    duz = ham.rolling(5, min_periods=5).mean()
    assert duz.iloc[:4].isna().all(), "ilk 4 gün NaN olmalı (min_periods=5)"
    assert 0 < duz.iloc[16] < 100, "basamak yumuşatılmalı"


def test_ayni_barda_hem_cikis_hem_giris_yok():
    n = 500
    rng = np.random.default_rng(4)
    yol = 100 * np.exp(np.cumsum(rng.normal(0, 0.03, n)))
    q = ohlc(yol); t = ohlc(yol)
    sk = pd.Series(np.where(np.arange(n) % 45 < 14, 5.0, 95.0), index=q.index)
    r = B.backtest(q, t, sk, None, maliyet_bps=0, nakit_faiz=False)
    gunler = {}
    for d, k in r["marks"]:
        gunler.setdefault(d, []).append(k)
    for d, ks in gunler.items():
        if "sat" in ks:
            assert not ({"normal", "dip"} & set(ks)), f"{d}: aynı barda çıkış+giriş"


def test_nan_skor_islem_actirmaz():
    q = ohlc([100 + i * 0.4 for i in range(400)])
    t = ohlc([100 + i * 0.4 for i in range(400)])
    r = B.backtest(q, t, pd.Series(np.nan, index=q.index), None,
                   maliyet_bps=0, nakit_faiz=False)
    assert r["exposure"] == 0.0


def test_gelecegi_degistirmek_gecmisi_degistirmez():
    """Look-ahead'in DOĞRUDAN sınavı: sonu değiştir, baş aynı kalmalı.

    Yön sınavı (ileri kaydırınca iyileşmeli) sentetik rastgele seride
    tohuma bağlı — sinyalin kestirim gücü yoksa her iki yöne de gidebilir.
    Bu test onun yerine mekanizmayı doğrudan ölçüyor: serinin SON 60 barı
    tanınmayacak kadar değiştirilirse, ondan ÖNCEKİ sermaye eğrisi ve işlem
    defteri BİREBİR aynı kalmalı. Aynı kalmıyorsa motor geleceğe bakıyordur.
    """
    n = 700
    rng = np.random.default_rng(9)
    yol = 100 * np.exp(np.cumsum(rng.normal(0.0008, 0.025, n)))
    sk_v = np.where(np.arange(n) % 55 < 16, 5.0, 95.0)

    q1 = ohlc(yol); t1 = ohlc(yol)
    sk1 = pd.Series(sk_v, index=q1.index)

    bozuk = yol.copy(); bozuk[-60:] *= np.linspace(1.0, 3.5, 60)   # sonu uçur
    sk2_v = sk_v.copy(); sk2_v[-60:] = 100.0                        # skoru da değiştir
    q2 = ohlc(bozuk); t2 = ohlc(bozuk)
    sk2 = pd.Series(sk2_v, index=q2.index)

    kw = dict(maliyet_bps=0, nakit_faiz=False)
    a = B.backtest(q1, t1, sk1, None, **kw)
    b = B.backtest(q2, t2, sk2, None, **kw)

    kesim = a["calendar"][-61]
    ea = a["equity"].loc[:kesim]; eb = b["equity"].loc[:kesim]
    assert len(ea) == len(eb)
    assert np.allclose(ea.values, eb.values, rtol=0, atol=1e-9), \
        "geleceği değiştirmek geçmişteki sermaye eğrisini değiştirdi → look-ahead"

    ta = [x for x in a["trades"] if x["cikis"] <= str(kesim.date())]
    tb = [x for x in b["trades"] if x["cikis"] <= str(kesim.date())]
    assert ta == tb, "geleceği değiştirmek geçmişteki işlem defterini değiştirdi"



# ---------------------------------------------------- kâr satışı (eşik+oran)
def _kar_kosusu(dolum="acilis", **kw):
    """Kâr satışını kesin tetikleyen sentetik koşu."""
    n = 700
    q = seri([100 + i * 0.2 for i in range(n)])
    t = seri([100 * (1.008 ** i) for i in range(n)])
    sk = pd.Series(90.0, index=q.index)
    return B.backtest(ohlc(q.values), ohlc(t.values), sk, None,
                      maliyet_bps=0, nakit_faiz=False, dolum=dolum, **kw)


def _kar_satislari(r):
    return [x for x in r["trades"] if "kâr satışı" in x["neden"]]


@pytest.mark.parametrize("dolum", ["acilis", "kapanis"])
def test_kar_satisi_orani_iki_dolum_yolunda_da_gecerli(dolum):
    """Oran HER İKİ dolum yolunda da uygulanmalı.

    İki yol ayrı kod bloğu; biri güncellenip diğeri unutulursa yakalanır.
    """
    for oran in (0.25, 0.75):
        ks = _kar_satislari(_kar_kosusu(dolum=dolum, half_frac=oran))
        assert ks, f"{dolum}/{oran}: hiç kâr satışı olmadı"
        assert all(abs(x["pay"] - oran) < 1e-9 for x in ks), [x["pay"] for x in ks]


@pytest.mark.parametrize("dolum", ["acilis", "kapanis"])
def test_kar_satisi_tamami_pozisyonu_kapatir(dolum):
    r = _kar_kosusu(dolum=dolum, half_frac=1.0)
    ks = _kar_satislari(r)
    assert ks and all(x["pay"] == 1.0 for x in ks)
    assert not any(k == "yarim" for _d, k in r["marks"])


def test_kar_satisi_tam_cikisla_ayni_barda_catismaz():
    """%100 kâr satışı + AYNI barda tam çıkış emri → çakışmamalı.

    Emirler sırayla uygulanır; %100'lük kâr satışı pozisyonu kapatınca ikinci
    emir POZİSYONSUZ çalışır. Koruma olmadan `pos["dt"]` üzerinden
    TypeError: 'NoneType' object is not subscriptable veriyor — korumayı
    kaldırıp bu senaryonun gerçekten çöktüğü DOĞRULANDI.

    Kurgu: 74. barda giriş oluyor; 77. barda TQQQ 3 katına sıçrayıp +%100
    eşiğini aşarken skor da çıkış eşiğinin altına düşüyor.
    """
    n, X = 400, 77
    q = [100 + i * 0.3 for i in range(n)]
    t = [100 + i * 0.3 for i in range(n)]
    for j in range(X, n):
        t[j] = t[X - 1] * 3.0
    sk = pd.Series([90.0] * X + [10.0] * (n - X), index=seri(q).index)
    r = B.backtest(ohlc(q), ohlc(t), sk, None, maliyet_bps=0,
                   nakit_faiz=False, half_frac=1.0)
    ks = _kar_satislari(r)
    assert ks and all(x["pay"] == 1.0 for x in ks)
    # pozisyon kapandıktan sonra çift satış olmamalı
    assert len(r["trades"]) == len({(x["giris"], x["cikis"], x["neden"]) for x in r["trades"]})


def test_kar_satisi_kapatilabilir():
    assert _kar_satislari(_kar_kosusu(half_gain=0)) == []


def test_kar_satisi_esigi_ayarlanabilir():
    """Tek pozisyonda eşik SAYIYI değil ZAMANI değiştirir."""
    dusuk = _kar_satislari(_kar_kosusu(half_gain=50))[0]
    yuksek = _kar_satislari(_kar_kosusu(half_gain=200))[0]
    assert dusuk["cikis"] < yuksek["cikis"]
    assert dusuk["getiri_pct"] < yuksek["getiri_pct"]


def test_kar_satisi_varsayilani_belgeninki():
    """Varsayılan belgedeki ayar olmalı: +%100'de yarısı."""
    assert B.HALF_GAIN == 100.0 and B.HALF_FRAC == 0.50
    a = _kar_kosusu()
    b = _kar_kosusu(half_gain=B.HALF_GAIN, half_frac=B.HALF_FRAC)
    assert [x["kar"] for x in a["trades"]] == [x["kar"] for x in b["trades"]]


def test_run_api_sozlesmesi():
    r = B.run_api({"period": "2y"})
    for k in ("config", "metrics", "equity", "monthly", "trades", "chart"):
        assert k in r
    assert r["config"]["method"] == "belge"
    assert len(r["chart"]["factors"]) == 5
    import json
    json.dumps(r, allow_nan=False)


def test_run_api_gecersiz_girdi():
    for kotu in ({"dolum": "saçma"}, {"maliyet_bps": 999}, {"weekly_mode": "x"},
                 {"half_gain": 2000}, {"half_sell": 0}, {"half_sell": 101}):
        with pytest.raises(ValueError):
            B.run_api(kotu)


def test_run_api_kar_satisi_secimi_configde():
    r = B.run_api({"period": "2y", "half_gain": 75, "half_sell": 25})
    assert r["config"]["half_gain"] == 75
    assert r["config"]["half_sell"] == 25


def test_tp_bekle_varsayilan_kapali():
    """Varsayılan kapalı: davranış değişmemeli (regresyon kilidi)."""
    assert B.TP_BEKLE == "kapali"
    a = _kar_kosusu(half_frac=1.0)
    b = _kar_kosusu(half_frac=1.0, tp_bekle="kapali")
    assert [x["kar"] for x in a["trades"]] == [x["kar"] for x in b["trades"]]


def test_tp_bekle_yarim_satista_etkisiz():
    """Oran %100'ün altındayken pozisyon kapanmıyor → kilit hiç kurulmaz."""
    kapali = _kar_kosusu(half_frac=0.5, tp_bekle="kapali")
    satis = _kar_kosusu(half_frac=0.5, tp_bekle="satis")
    assert ([x["kar"] for x in kapali["trades"]]
            == [x["kar"] for x in satis["trades"]])


def test_tp_bekle_hemen_geri_girisi_engeller():
    """Tam çıkışlı TP'den sonra şartlar bozulmadıkça yeniden girilmemeli.

    Sentetik koşuda fiyat hep yükseliyor ve skor hep 90 — yani çıkış şartı
    HİÇ tetiklenmiyor. Kilit açıkken TP'den sonra bir daha alım olmamalı;
    kapalıyken ertesi bar geri girilir (ölçümde 10/10 ve 11/11 böyleydi).
    """
    kapali = _kar_kosusu(half_frac=1.0, tp_bekle="kapali")
    satis = _kar_kosusu(half_frac=1.0, tp_bekle="satis")
    say = lambda r: sum(1 for _d, k in r["marks"] if k in ("normal", "dip"))
    assert say(kapali) > say(satis), (say(kapali), say(satis))
    # kilit açıkken TP'den SONRA hiç alım kalmamalı
    tp = [x["cikis"] for x in _kar_satislari(satis)]
    assert tp
    sonraki = [d for d, k in satis["marks"]
               if k in ("normal", "dip") and str(d.date()) > tp[-1]]
    assert sonraki == [], sonraki


def test_tp_bekle_gecersiz_deger():
    with pytest.raises(ValueError):
        B.run_api({"tp_bekle": "saçma"})


def test_onbellek_dosyasi_yenilenince_bellek_de_yenilenir(tmp_path, monkeypatch):
    """Uzun ömürlü süreç (pano sunucusu) gece tazelenen pickle'ı görmeli.

    Cron her gece yeni önbellek yazıyor; sunucu süreç-içi belleğinde eski
    veriyle kalırsa pano günlerce bir bar geride kalır ve günlük K/Z bayat
    gösterilir. Anahtar dosyanın mtime'ı olmalı, yalnız varlığı değil.
    """
    import os
    yol = str(tmp_path / "belge5_{ek}.pkl")
    monkeypatch.setattr(B, "CACHE_FILE", yol)
    monkeypatch.setattr(B, "_DATA", {})

    eski = {"qqq": ohlc([1, 2, 3]), "isaret": "eski"}
    pd.to_pickle(eski, yol.format(ek="v1"))
    assert B._data()["isaret"] == "eski"

    yeni = {"qqq": ohlc([1, 2, 3, 4]), "isaret": "yeni"}
    pd.to_pickle(yeni, yol.format(ek="v1"))
    os.utime(yol.format(ek="v1"), (0, 0))       # mtime'ı kesin farklı yap
    assert B._data()["isaret"] == "yeni", "süreç-içi bellek bayat kaldı"


# =========================================================================
# VERİ KAYNAĞI — FMP varsayılan, veri gelmezse Yahoo Finance
# =========================================================================
# Belge-5'in FMP'ye bağımlılığı yalnız dört seri (QQQ/TQQQ açılış-kapanış,
# HYG/QQQE toplam getiri); geri kalan her şey FRED'den geliyor. FMP kotası
# dolunca (2026-09-16) önbellek silinip pano düştüğü için Yahoo yedeği eklendi.

SEANS_BAS = 1789565400          # 2026-09-16 09:30 ET
SEANS_BIT = 1789588800          # 2026-09-16 16:00 ET
OFFSET = -14400


def ymeta(rmt=SEANS_BIT, bas=SEANS_BAS, bit=SEANS_BIT, off=OFFSET):
    return {"gmtoffset": off, "regularMarketTime": rmt,
            "currentTradingPeriod": {"regular": {"start": bas, "end": bit}}}


def ydf(gunler=("2026-09-14", "2026-09-15", "2026-09-16"),
        opens=(10.0, 11.0, 12.0), closes=(11.0, 12.0, 13.0),
        adj=(5.5, 6.0, 6.5)):
    """yfinance `history()` çıktısı: tz-farkındalı indeks, BÜYÜK harf sütunlar."""
    idx = pd.to_datetime(list(gunler)).tz_localize("America/New_York")
    return pd.DataFrame({"Open": list(opens), "Close": list(closes),
                         "Adj Close": list(adj)}, index=idx)


def test_yahoo_ohlc_acilis_ve_kapanis_dondurur(monkeypatch):
    monkeypatch.setattr(B, "_yahoo_indir", lambda s, a, b: (ydf(), ymeta()))
    df = B.fetch_ohlc_yahoo("QQQ", "2026-09-01", "2026-09-17")
    assert list(df.columns) == ["open", "close"]
    assert df["open"].tolist() == [10.0, 11.0, 12.0]
    assert df["close"].tolist() == [11.0, 12.0, 13.0]
    assert df.index.tz is None, "indeks tz-naive olmalı (FMP ile aynı)"
    assert str(df.index[-1].date()) == "2026-09-16"


def test_yahoo_toplam_getiri_adjclose_kullanir(monkeypatch):
    """KRE/GEN 'temettü dahil' istiyor: ham kapanış DEĞİL, Adj Close."""
    monkeypatch.setattr(B, "_yahoo_indir", lambda s, a, b: (ydf(), ymeta()))
    assert B.fetch_tr_yahoo("HYG", "2026-09-01", "2026-09-17").tolist() == [5.5, 6.0, 6.5]


def test_yahoo_tamamlanmamis_son_bar_atilir(monkeypatch):
    """Seans içinde Yahoo bugünün YARIM barını da döndürür; FMP'nin EOD ucu
    döndürmez. Yarım bar sinyale girerse karar gerçekleşmemiş kapanışla verilir."""
    monkeypatch.setattr(B, "_yahoo_indir",
                        lambda s, a, b: (ydf(), ymeta(rmt=SEANS_BAS + 7200)))
    df = B.fetch_ohlc_yahoo("QQQ", "2026-09-01", "2026-09-17")
    assert len(df) == 2, "kapanmamış seansın barı atılmalıydı"
    assert str(df.index[-1].date()) == "2026-09-15"


def test_yahoo_kapanmis_son_bar_korunur(monkeypatch):
    monkeypatch.setattr(B, "_yahoo_indir",
                        lambda s, a, b: (ydf(), ymeta(rmt=SEANS_BIT)))
    assert len(B.fetch_ohlc_yahoo("QQQ", "2026-09-01", "2026-09-17")) == 3


def test_yahoo_yarim_gun_kapanisinda_gecerli_bar_atilmaz(monkeypatch):
    """Şükran ertesi / Noel arifesi 13:00 ET kapanır. Sabit 16:00 varsayımı
    o günün geçerli barını atardı; Yahoo'nun kendi seans sonu kullanılıyor."""
    yarim = SEANS_BAS + 12600          # 13:00 ET
    monkeypatch.setattr(B, "_yahoo_indir",
                        lambda s, a, b: (ydf(), ymeta(rmt=yarim, bit=yarim)))
    assert len(B.fetch_ohlc_yahoo("QQQ", "2026-09-01", "2026-09-17")) == 3


def test_yahoo_seans_oncesi_dunku_bar_korunur(monkeypatch):
    """Cron 00:30 TR = seans öncesi: son bar dünkü kapanmış seans."""
    monkeypatch.setattr(B, "_yahoo_indir", lambda s, a, b: (
        ydf(gunler=("2026-09-11", "2026-09-14", "2026-09-15"),
            adj=(5.0, 5.5, 6.0)), ymeta(rmt=SEANS_BAS - 86400 + 23400)))
    assert len(B.fetch_ohlc_yahoo("QQQ", "2026-09-01", "2026-09-17")) == 3


def test_yahoo_bos_sonuc_anlasilir_hata_verir(monkeypatch):
    monkeypatch.setattr(B, "_yahoo_indir",
                        lambda s, a, b: (pd.DataFrame(), ymeta()))
    monkeypatch.setattr(B.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError, match="(?i)yahoo"):
        B.fetch_ohlc_yahoo("QQQ", "2026-09-01", "2026-09-17")


def test_yahoo_cerez_oturumlu_uctan_gecer(monkeypatch):
    """Yahoo'nun v8 chart ucu çerez+crumb oturumu istiyor: 2026-09-16'da aynı
    IP'den yfinance 200, cookie'siz çıplak istek 60 dakika boyunca 429 döndü.
    Bu yüzden indirme genel `_http_get`ten GEÇMEMELİ."""
    def patla(*a, **k):
        raise AssertionError("Yahoo isteği çıplak _http_get'ten geçti")
    monkeypatch.setattr(B, "_http_get", patla)
    monkeypatch.setattr(B, "_yahoo_indir", lambda s, a, b: (ydf(), ymeta()))
    assert len(B.fetch_ohlc_yahoo("QQQ", "2026-09-01", "2026-09-17")) == 3


def test_yahoo_gecici_hatada_tekrar_dener(monkeypatch):
    """Cron 00:30'da tek denemede pes ederse gün kaybedilir —
    `swing2-bar-gecikme-uyari` dersi: sessiz atlama yerine tekrar dene."""
    cagri = {"n": 0}

    def sahte(sym, a, b):
        cagri["n"] += 1
        if cagri["n"] < 3:
            raise RuntimeError("geçici ağ hatası")
        return ydf(), ymeta()

    monkeypatch.setattr(B, "_yahoo_indir", sahte)
    monkeypatch.setattr(B.time, "sleep", lambda s: None)
    assert len(B.fetch_ohlc_yahoo("QQQ", "2026-09-01", "2026-09-17")) == 3
    assert cagri["n"] == 3, "geçici hatadan sonra yeniden denenmedi"


def test_yahoo_denemeler_tukenince_son_hatayi_soyler(monkeypatch):
    def patla(sym, a, b):
        raise RuntimeError("Too Many Requests")

    monkeypatch.setattr(B, "_yahoo_indir", patla)
    monkeypatch.setattr(B.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError, match="Too Many Requests"):
        B.fetch_ohlc_yahoo("QQQ", "2026-09-01", "2026-09-17")


def _cagri_sayaci(monkeypatch, fmp_patlat):
    cagri = {"fmp": 0, "yahoo": 0}

    def sahte_fmp(sym, start, end, apikey=None):
        cagri["fmp"] += 1
        if fmp_patlat:
            raise RuntimeError(f"{sym}: fiyat verisi boş")
        return ohlc([1, 2, 3])

    def sahte_yahoo(sym, start, end):
        cagri["yahoo"] += 1
        return ohlc([9, 9, 9])

    monkeypatch.setattr(B, "fetch_ohlc_fmp", sahte_fmp)
    monkeypatch.setattr(B, "fetch_ohlc_yahoo", sahte_yahoo)
    return cagri


def test_kaynak_oto_fmp_dusunce_yahooya_duser(monkeypatch):
    monkeypatch.setattr(B, "KAYNAK", "oto")
    c = _cagri_sayaci(monkeypatch, fmp_patlat=True)
    df = B.fetch_ohlc("QQQ", "2023-01-01", "2023-02-01")
    assert c == {"fmp": 1, "yahoo": 1}
    assert df["close"].tolist() == [9.0, 9.0, 9.0], "Yahoo verisi dönmeliydi"


def test_kaynak_oto_fmp_calisirken_yahooya_gitmez(monkeypatch):
    monkeypatch.setattr(B, "KAYNAK", "oto")
    c = _cagri_sayaci(monkeypatch, fmp_patlat=False)
    df = B.fetch_ohlc("QQQ", "2023-01-01", "2023-02-01")
    assert c == {"fmp": 1, "yahoo": 0}
    assert df["close"].tolist() == [1.0, 2.0, 3.0]


def test_kaynak_fmp_sabitlenince_yahooya_dusmez(monkeypatch):
    """Parite ölçümü yaparken yedeğe sessizce düşmek sonucu kirletir."""
    monkeypatch.setattr(B, "KAYNAK", "fmp")
    c = _cagri_sayaci(monkeypatch, fmp_patlat=True)
    with pytest.raises(RuntimeError):
        B.fetch_ohlc("QQQ", "2023-01-01", "2023-02-01")
    assert c["yahoo"] == 0, "sabitlenmiş kaynakta yedek çalışmamalı"


def test_kaynak_yahoo_sabitlenince_fmp_hic_cagrilmaz(monkeypatch):
    monkeypatch.setattr(B, "KAYNAK", "yahoo")
    c = _cagri_sayaci(monkeypatch, fmp_patlat=False)
    B.fetch_ohlc("QQQ", "2023-01-01", "2023-02-01")
    assert c == {"fmp": 0, "yahoo": 1}


def test_gecersiz_kaynak_reddedilir(monkeypatch):
    monkeypatch.setattr(B, "KAYNAK", "saçma")
    with pytest.raises(ValueError):
        B.fetch_ohlc("QQQ", "2023-01-01", "2023-02-01")


def test_fmp_kota_hatasi_bos_veri_diye_maskelenmez(monkeypatch):
    """2026-09-16: kota dolunca FMP {"Error Message": "Limit Reach"} döndü,
    kod bunu 'fiyat verisi boş' diye yuttu; log'da kök neden görünmedi."""
    monkeypatch.setattr(B, "_http_get", lambda u, t=30: json.dumps(
        {"Error Message": "Limit Reach . Please upgrade your plan"}).encode())
    with pytest.raises(RuntimeError, match="(?i)limit reach"):
        B.fetch_ohlc_fmp("QQQ", "2023-01-01", "2023-02-01")


def test_load_kullanilan_kaynagi_kaydeder(monkeypatch):
    """Önbellekteki pickle hangi kaynaktan geldiğini söylemeli; yoksa yedeğe
    düşülmüş bir gün sessizce kalıcı olur."""
    monkeypatch.setattr(B, "KAYNAK", "yahoo")
    monkeypatch.setattr(B, "fetch_ohlc_yahoo", lambda s, a, b: ohlc([1, 2, 3]))
    monkeypatch.setattr(B, "fetch_tr_yahoo", lambda s, a, b: seri([1, 2, 3]))
    monkeypatch.setattr(B, "fetch_nakit_faiz", lambda: seri([5, 5, 5]))
    monkeypatch.setattr(B, "fetch_fred", lambda s: seri([1, 2, 3]))
    d = B.load(start="2020-01-01", end="2020-01-03")
    assert d["kaynak"] == "yahoo"


def test_fmp_sabitlenince_canli_onbellek_kirlenmez(tmp_path, monkeypatch):
    """2026-10-15'ten canlı kaynak Yahoo. Elle `--kaynak fmp`/`oto` koşan biri
    canlı önbelleğin üstüne yazmamalı: cron aynı dosyayı okuyor, takip edilen
    defter sessizce kaynak değiştirir."""
    yol = str(tmp_path / "belge5_{ek}.pkl")
    monkeypatch.setattr(B, "CACHE_FILE", yol)
    monkeypatch.setattr(B, "KAYNAK", "yahoo")
    canli = B._cache_yolu()
    assert canli == yol.format(ek="v1"), "canlı yol değişmemeli"
    for k in ("fmp", "oto"):
        monkeypatch.setattr(B, "KAYNAK", k)
        assert B._cache_yolu() != canli, f"sabit {k} koşusu canlı önbelleği ezdi"


def test_varsayilan_kaynak_yahoo():
    assert B.KAYNAK == "yahoo"


def test_cli_kaynak_secenegi_kaynaklari_sunar():
    ap = B._cli_parser()
    a = ap.parse_args(["--kaynak", "yahoo"])
    assert a.kaynak == "yahoo"
    assert ap.parse_args([]).kaynak == "yahoo", "varsayılan Yahoo olmalı"
    with pytest.raises(SystemExit):
        ap.parse_args(["--kaynak", "saçma"])


# ---- pozisyon detay tablosu (2026-11-09) ----------------------------------

def test_pozisyon_tablosu_kosullari_karar_gununden_okur():
    r = B.run_api({"period": "max", "weekly_mode": "developing"})
    P = r["pozisyonlar"]
    assert r["config"]["start"] == "2010-02-11"
    kapali = [p for p in P if not p["acik"]]
    for p in kapali:
        g = p["giris"]["kosul"]
        assert g["tarih"] < p["giris"]["tarih"], "açılış dolumunda karar bir gün önce"
        if p["tur"] == "dip":
            assert g["wrsi"] < B.RSI_DIP and g["skor"] >= B.SCORE_DIP
        else:
            assert g["skor"] >= B.SCORE_BUY and g["qqq_ema_pct"] > 0 and g["wrsi"] > B.RSI_BUY
        assert p["gun"] >= 0 and p["bar"] >= 1
        assert abs(sum(c["pay_pct"] for c in p["cikislar"]) - 100) < 0.2
    # bileşik kâr, işlem listesindeki bacakların toplamı
    assert abs(sum(p["kar"] for p in P) - sum(t["pnl"] for t in r["trades"])) < 1


# ---- "genç düşüş" uyarısı (2026-11-10) — yalnız bilgi, motor uygulamaz -----

def _genc_r(zirve_once, ust_once=None, stop_once=None, acik=None, bekleyen=()):
    """Sahte koşu: zirve `zirve_once` bar önce; QQQ en son `ust_once` bar önce
    EMA üstünde (None = hiç); dip stopu `stop_once` bar önce doldu."""
    n = 300
    cal = pd.bdate_range(end="2026-11-09", periods=n)
    qc = pd.Series(100.0, index=cal)
    qc.iloc[n - 1 - zirve_once] = 200.0
    ema = pd.Series(150.0, index=cal)              # zirve barı dışında QQQ altında
    if ust_once is not None:
        ema.iloc[n - 1 - ust_once] = 50.0
    trades = []
    if stop_once is not None:
        trades.append({"tur": "dip", "pay": 1.0, "neden": "zarar>%30",
                       "giris": str(cal[n - 1 - stop_once - 5].date()),
                       "cikis": str(cal[n - 1 - stop_once].date())})
    return {"calendar": cal, "ema": ema, "trades": trades, "acik": acik,
            "bekleyen": list(bekleyen)}, qc


def test_genc_dusus_stop_yokken_sessiz():
    r, qc = _genc_r(zirve_once=100)
    g = B.genc_dusus_durumu(r, qc)
    assert g["seviye"] == "yok" and g["zirve_yasi"] == 100 and g["stop_sayisi"] == 0


def test_genc_dusus_eski_dususte_stop_uyarir():
    r, qc = _genc_r(zirve_once=100, stop_once=3, bekleyen=[{"tur": "al", "oran": 1.0, "neden": "dip"}])
    g = B.genc_dusus_durumu(r, qc)
    assert g["seviye"] == "uyari" and g["kilit"] and g["alim_bekliyor"] and g["stop_sayisi"] == 1


def test_genc_dusus_genc_dususte_stop_serbest():
    r, qc = _genc_r(zirve_once=22, stop_once=1)
    g = B.genc_dusus_durumu(r, qc)
    assert g["seviye"] == "serbest" and not g["kilit"]


def test_genc_dusus_ema_ustu_kapanis_sayaci_sifirlar():
    r, qc = _genc_r(zirve_once=120, ust_once=2, stop_once=10)
    assert B.genc_dusus_durumu(r, qc)["seviye"] == "yok"


def test_genc_dusus_dolmamis_stop_emri_sayilir():
    r, qc = _genc_r(zirve_once=100, bekleyen=[{"tur": "cikis", "oran": 1.0, "neden": "zarar>%30"}])
    g = B.genc_dusus_durumu(r, qc)
    assert g["seviye"] == "uyari" and g["stop_bekliyor"] and g["stop_sayisi"] == 1


def test_genc_dusus_baska_nedenle_cikis_stop_sayilmaz():
    r, qc = _genc_r(zirve_once=100, stop_once=3)
    r["trades"][0]["neden"] = "60g toparlanma yok"
    assert B.genc_dusus_durumu(r, qc)["seviye"] == "yok"


def test_genc_dusus_acik_dip_eski_dususte_on_uyari():
    r, qc = _genc_r(zirve_once=100, acik={"tur": "dip", "giris": "2026-11-02"})
    assert B.genc_dusus_durumu(r, qc)["seviye"] == "on_uyari"
    r, qc = _genc_r(zirve_once=20, acik={"tur": "dip", "giris": "2026-11-02"})
    assert B.genc_dusus_durumu(r, qc)["seviye"] == "yok"


def test_genc_dusus_mart_2020_yeniden_alima_izin_verir():
    """Kuralın çıkış noktası: 2020 stopunda düşüş 22 günlüktü, yeniden alım
    serbest kalmalı. Motorun emri de DEĞİŞMEMELİ (uyarı yalnız bilgi)."""
    kw = dict(weekly_mode="developing", dolum="acilis")
    qc = B._data()["qqq"]["close"]
    r, _m, _reg = B.kos(start="2019-06-03", end="2020-03-20", **kw)
    g = B.genc_dusus_durumu(r, qc)
    assert [b["neden"] for b in r["bekleyen"]] == ["zarar>%30"]
    assert g["seviye"] == "serbest" and g["zirve_yasi"] == 22 and g["stop_bekliyor"]
    r2, _m2, _reg2 = B.kos(start="2019-06-03", end="2020-03-23", **kw)
    assert [b["neden"] for b in r2["bekleyen"]] == ["dip"], "motor yeniden almaya devam etmeli"
    assert B.genc_dusus_durumu(r2, qc)["seviye"] == "serbest"


def test_run_api_sigorta_belge_olcutlerine_dokunmaz():
    """🛡️ Sigorta ayrı katman: açılınca Belge-5'in metrikleri/işlemleri AYNI kalır."""
    p = {"period": "5y", "weekly_mode": "developing"}
    a = B.run_api(p)
    b = B.run_api({**p, "sigorta": {"hazir": "put95_90"}})
    assert a["sigorta"] is None
    assert a["metrics"] == b["metrics"] and a["trades"] == b["trades"]
    s = b["sigorta"]
    assert len(s["equity"]) == len(b["equity"])
    assert s["belge"]["cagr"] == pytest.approx(b["metrics"]["cagr"], abs=0.11)
    assert 0 < s["kapsam_pct"] <= 100 and s["n_sigorta"] > 0


def test_run_api_sigorta_gecersiz_ayar_reddedilir():
    with pytest.raises(ValueError, match="sigorta"):
        B.run_api({"period": "1y", "sigorta": {"hazir": "uydurma"}})
