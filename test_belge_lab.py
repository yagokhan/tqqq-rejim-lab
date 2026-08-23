"""🧾 Belge-5 testleri.

Belge-5'in varlık sebebi dış bir belgeye BİREBİR sadakat. Bu yüzden testler
"iyi sonuç veriyor mu"yu değil, "belgenin dediğini mi yapıyor"u sınar:
ertesi gün açılış dolumu · maliyet · nakit faizi · HESAPLANABİLİR payda ·
5 gün yumuşatma · birim çevrimi.
"""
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


def test_run_api_sozlesmesi():
    r = B.run_api({"period": "2y"})
    for k in ("config", "metrics", "equity", "monthly", "trades", "chart"):
        assert k in r
    assert r["config"]["method"] == "belge"
    assert len(r["chart"]["factors"]) == 5
    import json
    json.dumps(r, allow_nan=False)


def test_run_api_gecersiz_girdi():
    for kotu in ({"dolum": "saçma"}, {"maliyet_bps": 999}, {"weekly_mode": "x"}):
        with pytest.raises(ValueError):
            B.run_api(kotu)
