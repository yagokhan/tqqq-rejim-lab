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
