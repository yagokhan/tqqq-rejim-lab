"""🏆 Usta-5 testleri.

En değerli iki test:
  · `test_referansla_birebir` — oynaklık katmanı KAPALI + maliyet 0 + faiz
    kapalıyken Usta-5, savaşta denenmiş `tqqq_rejim.backtest` ile SENT SENT
    aynı olmalı. Döngüyü sıfırdan yazdığım için bu tek test tüm kural
    mantığını referansa karşı doğruluyor.
  · `test_kural_sabitleri_ayrismasin` — eşikler Makro-5 ile aynı kalmalı;
    orada biri değişirse Usta-5 sessizce farklı bir yöntem olurdu.
"""
import re

import numpy as np
import pandas as pd
import pytest

import master_lab as M
import tqqq_rejim as T


# ---------------------------------------------------------------- yardımcı
def seri(vals, bas="2020-01-01"):
    idx = pd.bdate_range(bas, periods=len(vals))
    return pd.Series([float(v) for v in vals], index=idx)


def cerceve(vals, bas="2020-01-01"):
    s = seri(vals, bas)
    return pd.DataFrame({"open": s, "close": s})


def duz_yukselen(n=600, bas=100.0, adim=0.4):
    return [bas + i * adim for i in range(n)]


def _neden_norm(neden):
    """Kâr satışı etiketini yöntemler arası kıyas için ortak biçime indirger."""
    return re.sub(r"kâr satışı \(%\d+\)|yarım satış", "KÂR-SATIŞI", neden)


# ------------------------------------------------------------------ testler
def test_kural_sabitleri_ayrismasin():
    """Usta-5'in eşikleri Makro-5 ile BİREBİR aynı olmalı."""
    for ad in ("SCORE_BUY", "SCORE_EXIT", "SCORE_DIP", "SCORE_DIP_EXIT",
               "RSI_BUY", "RSI_EXIT", "RSI_DIP", "DIP_LOSS_STOP",
               "RECOVERY_DAYS", "HALF_GAIN", "EMA_LEN", "WRSI_LEN"):
        assert getattr(M, ad) == getattr(T, ad), f"{ad} ayrışmış"


def test_referansla_birebir():
    """Oynaklık kapalı + maliyetsiz + faizsiz → tqqq_rejim ile aynı sonuç."""
    n = 900
    rng = np.random.default_rng(7)
    yol = 100 * np.exp(np.cumsum(rng.normal(0.0006, 0.02, n)))
    q = seri(yol)
    t = seri(100 * np.exp(np.cumsum(np.log(q / q.shift(1)).fillna(0) * 3)))
    sk = pd.Series(np.where(np.arange(n) % 97 < 20, 20.0, 80.0), index=q.index)

    a = M.backtest(pd.DataFrame({"open": q, "close": q}),
                   pd.DataFrame({"open": t, "close": t}), sk, None,
                   vol_hedef=0, maliyet_bps=0, nakit_faiz=False)
    b = T.backtest(q, t, sk, vol_hedef=0)
    assert abs(float(a["equity"].iloc[-1]) - float(b["equity"].iloc[-1])) < 1e-6
    assert len(a["trades"]) == len(b["trades"])
    assert a["exposure"] == b["exposure"]
    for x, y in zip(a["trades"], b["trades"]):
        assert x["giris"] == y["giris"] and x["cikis"] == y["cikis"]
        # Satılan oran SAYI olarak birebir aynı olmalı — asıl güvence bu.
        assert x["pay"] == y["pay"]
        # Etiket metni bilerek ayrışır: Usta-5'te satılacak oran seçilebildiği
        # için etiket oranı da yazar ("+%100 kâr satışı (%50)"), Makro-5'te ise
        # sabittir ("+%100 yarım satış"). Davranış aynı; kıyas için metni ortak
        # biçime indirgiyoruz.
        assert _neden_norm(x["neden"]) == _neden_norm(y["neden"])


def test_maliyet_getiriyi_dusurur():
    q = seri(duz_yukselen()); t = seri(duz_yukselen(adim=1.2))
    sk = pd.Series(80.0, index=q.index)
    kw = dict(vol_hedef=0, nakit_faiz=False)
    a = M.backtest(cerceve(q.values), cerceve(t.values), sk, None, maliyet_bps=0, **kw)
    b = M.backtest(cerceve(q.values), cerceve(t.values), sk, None, maliyet_bps=50, **kw)
    assert float(b["equity"].iloc[-1]) < float(a["equity"].iloc[-1])
    assert b["maliyet"] > 0


def test_nakit_faizi_yalniz_nakde_isler():
    """Hiç işlem açılmayan koşuda sermaye SADECE faizle büyür."""
    q = seri(duz_yukselen()); t = seri(duz_yukselen())
    sk = pd.Series(0.0, index=q.index)          # skor hep düşük → giriş yok
    nakit = pd.Series(5.0, index=q.index)       # %5 yıllık
    r = M.backtest(cerceve(q.values), cerceve(t.values), sk, nakit,
                   vol_hedef=0, maliyet_bps=0, nakit_faiz=True)
    assert r["exposure"] == 0.0
    assert float(r["equity"].iloc[-1]) > M.INITIAL_CAPITAL
    r0 = M.backtest(cerceve(q.values), cerceve(t.values), sk, nakit,
                    vol_hedef=0, maliyet_bps=0, nakit_faiz=False)
    assert float(r0["equity"].iloc[-1]) == pytest.approx(M.INITIAL_CAPITAL)


def test_oynaklik_hedefi_pozisyonu_kucultur():
    """Oynaklık hedefi açıkken ortalama pozisyon %100'den küçük olmalı."""
    n = 700
    rng = np.random.default_rng(3)
    yol = 100 * np.exp(np.cumsum(rng.normal(0.001, 0.035, n)))   # yüksek oynaklık
    q = seri(yol); t = seri(yol)
    sk = pd.Series(80.0, index=q.index)
    kapali = M.backtest(cerceve(q.values), cerceve(t.values), sk, None,
                        vol_hedef=0, maliyet_bps=0, nakit_faiz=False)
    acik = M.backtest(cerceve(q.values), cerceve(t.values), sk, None,
                      vol_hedef=25, maliyet_bps=0, nakit_faiz=False)
    assert acik["ort_agirlik_tum"] < kapali["ort_agirlik_tum"]
    assert acik["n_dengeleme"] > 0
    dk = float((kapali["equity"] / kapali["equity"].cummax() - 1).min())
    da = float((acik["equity"] / acik["equity"].cummax() - 1).min())
    assert da > dk, "oynaklık hedefi çukuru derinleştirmemeli"


def test_ayni_barda_hem_cikis_hem_giris_yok():
    n = 500
    rng = np.random.default_rng(11)
    yol = 100 * np.exp(np.cumsum(rng.normal(0, 0.03, n)))
    q = seri(yol); t = seri(yol)
    sk = pd.Series(np.where(np.arange(n) % 40 < 12, 10.0, 90.0), index=q.index)
    r = M.backtest(cerceve(q.values), cerceve(t.values), sk, None,
                   vol_hedef=0, maliyet_bps=0, nakit_faiz=False)
    gunler = {}
    for d, k in r["marks"]:
        gunler.setdefault(d, []).append(k)
    for d, ks in gunler.items():
        if "sat" in ks:
            assert not ({"normal", "dip"} & set(ks)), f"{d}: aynı barda çıkış+giriş"


def test_yarim_satis_pozisyon_basina_bir_kez():
    q = seri(duz_yukselen(700, 100, 0.2))
    t = seri([100 * (1.008 ** i) for i in range(700)])     # 700 barda ~250×
    sk = pd.Series(90.0, index=q.index)
    r = M.backtest(cerceve(q.values), cerceve(t.values), sk, None,
                   vol_hedef=0, maliyet_bps=0, nakit_faiz=False)
    per_pos = {}
    for x in r["trades"]:
        if x["pay"] < 1.0:
            per_pos[x["giris"]] = per_pos.get(x["giris"], 0) + 1
    assert all(v == 1 for v in per_pos.values()), per_pos



def _kar_kosusu(**kw):
    """Kâr satışını kesin tetikleyen sentetik koşu (700 barda ~250×)."""
    q = seri(duz_yukselen(700, 100, 0.2))
    t = seri([100 * (1.008 ** i) for i in range(700)])
    sk = pd.Series(90.0, index=q.index)
    return M.backtest(cerceve(q.values), cerceve(t.values), sk, None,
                      vol_hedef=0, maliyet_bps=0, nakit_faiz=False, **kw)


def _kar_satislari(r):
    return [x for x in r["trades"] if "kâr satışı" in x["neden"]]


def test_kar_satisi_orani_ayarlanabilir():
    """Seçilen oran gerçekten o oranda satmalı — %50'ye sabit değil."""
    for oran in (0.25, 0.33, 0.75):
        r = _kar_kosusu(half_frac=oran)
        ks = _kar_satislari(r)
        assert ks, f"oran {oran}: hiç kâr satışı olmadı"
        assert all(abs(x["pay"] - oran) < 1e-9 for x in ks), [x["pay"] for x in ks]


def test_kar_satisi_tamami_pozisyonu_kapatir():
    """%100 satış pozisyonu KAPATIR; yarım-satış işareti bırakmaz.

    Kapatmasaydı çıkış mantığı pozisyonsuz kalıp pos[...] üzerinden patlardı.
    """
    r = _kar_kosusu(half_frac=1.0)
    ks = _kar_satislari(r)
    assert ks
    assert all(x["pay"] == 1.0 for x in ks), [x["pay"] for x in ks]
    assert not any(k == "yarim" for _d, k in r["marks"])


def test_kar_satisi_kapatilabilir():
    assert _kar_satislari(_kar_kosusu(half_gain=0)) == []


def test_kar_satisi_esigi_ayarlanabilir():
    """Eşik düştükçe satış ERKEN ve DÜŞÜK fiyattan olmalı.

    Sentetik koşuda tek pozisyon açık kalıyor; kâr satışı pozisyon başına BİR
    KEZ olduğu için eşik satış SAYISINI değil ZAMANINI değiştirir.
    """
    dusuk = _kar_satislari(_kar_kosusu(half_gain=50))[0]
    yuksek = _kar_satislari(_kar_kosusu(half_gain=200))[0]
    assert dusuk["cikis"] < yuksek["cikis"], (dusuk["cikis"], yuksek["cikis"])
    assert dusuk["cikis_fiyat"] < yuksek["cikis_fiyat"]
    assert dusuk["getiri_pct"] < yuksek["getiri_pct"]


def test_kar_satisi_varsayilani_degismedi():
    """Varsayılan +%100 / %50 — sabit koda eşdeğer kalmalı (regresyon kilidi)."""
    a = _kar_kosusu()
    b = _kar_kosusu(half_gain=M.HALF_GAIN, half_frac=M.HALF_FRAC)
    assert M.HALF_FRAC == 0.50 and M.HALF_GAIN == 100.0
    assert [x["kar"] for x in a["trades"]] == [x["kar"] for x in b["trades"]]


def test_esitlik_islem_tetiklemez():
    """skor tam eşikte, RSI tam eşikte → hiçbir şey olmamalı."""
    n = 400
    q = seri([100.0] * n); t = seri([100.0] * n)
    sk = pd.Series(float(M.SCORE_BUY), index=q.index)   # tam %50
    r = M.backtest(cerceve(q.values), cerceve(t.values), sk, None,
                   vol_hedef=0, maliyet_bps=0, nakit_faiz=False)
    # düz fiyatta QQQ > EMA200 sağlanamaz (eşit) → giriş yok
    assert r["exposure"] == 0.0


def test_nan_skor_islem_actirmaz():
    q = seri(duz_yukselen()); t = seri(duz_yukselen())
    sk = pd.Series(np.nan, index=q.index)
    r = M.backtest(cerceve(q.values), cerceve(t.values), sk, None,
                   vol_hedef=0, maliyet_bps=0, nakit_faiz=False)
    assert r["exposure"] == 0.0


def test_bilesiksiz_kontrol_kolu():
    """Bileşiksizde kâr yeniden yatırılmaz → ÇOK girişli koşuda geride kalır.

    (Tek girişli koşuda ikisi eşittir: ilk alımda taban zaten başlangıç
    sermayesidir. Fark ancak kâr biriktikten SONRAKİ alımlarda doğar.)"""
    n = 900
    q = seri(duz_yukselen(n, 100, 0.3))
    t = seri([100 * (1.004 ** i) for i in range(n)])
    # skoru salındır → defalarca çık-gir, araya kâr biriksin
    sk = pd.Series(np.where(np.arange(n) % 80 < 12, 10.0, 90.0), index=q.index)
    kw = dict(vol_hedef=0, maliyet_bps=0, nakit_faiz=False)
    a = M.backtest(cerceve(q.values), cerceve(t.values), sk, None, bilesik=True, **kw)
    b = M.backtest(cerceve(q.values), cerceve(t.values), sk, None, bilesik=False, **kw)
    assert len(a["trades"]) >= 3, "test senaryosu çok girişli olmalı"
    assert float(b["equity"].iloc[-1]) < float(a["equity"].iloc[-1])


def test_look_ahead_yonu():
    """Sinyali ileri kaydırmak İYİLEŞTİRMELİ, geciktirmek KÖTÜLEŞTİRMELİ."""
    n = 800
    rng = np.random.default_rng(5)
    yol = 100 * np.exp(np.cumsum(rng.normal(0.0008, 0.025, n)))
    q = seri(yol); t = seri(yol)
    sk = pd.Series(np.where(np.arange(n) % 60 < 18, 10.0, 90.0), index=q.index)
    kw = dict(vol_hedef=0, maliyet_bps=0, nakit_faiz=False)
    ger = M.backtest(cerceve(q.values), cerceve(t.values), sk, None, **kw)
    ile = M.backtest(cerceve(q.values), cerceve(t.values), sk, None, sinyal_kaydir=-1, **kw)
    gec = M.backtest(cerceve(q.values), cerceve(t.values), sk, None, sinyal_kaydir=+1, **kw)
    a, b, c = (float(x["equity"].iloc[-1]) for x in (ile, ger, gec))
    assert a > c, f"sıralama bozuk: ileri {a:.0f} · gerçek {b:.0f} · gecikmeli {c:.0f}"


def test_run_api_sozlesmesi():
    r = M.run_api({"period": "2y"})
    for k in ("config", "metrics", "equity", "monthly", "trades", "chart"):
        assert k in r
    assert r["config"]["method"] == "usta"
    assert r["config"]["half_gain"] == M.HALF_GAIN
    assert r["config"]["half_sell"] == M.HALF_FRAC * 100
    assert len(r["chart"]["factors"]) == 5
    import json
    json.dumps(r, allow_nan=False)      # katı JSON: Infinity/NaN olamaz


def test_run_api_gecersiz_girdi():
    for kotu in ({"vol_hedef": 500}, {"maliyet_bps": 999},
                 {"weekly_mode": "saçma"}, {"vol_bant": 5},
                 {"half_gain": 2000}, {"half_sell": 0}, {"half_sell": 101}):
        with pytest.raises(ValueError):
            M.run_api(kotu)


def test_run_api_kar_satisi_secimi_configde():
    r = M.run_api({"period": "2y", "half_gain": 150, "half_sell": 33})
    assert r["config"]["half_gain"] == 150
    assert r["config"]["half_sell"] == 33


def test_tp_bekle_varsayilan_kapali():
    """Varsayılan kapalı: davranış değişmemeli (regresyon kilidi)."""
    assert M.TP_BEKLE == "kapali"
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
        M.run_api({"tp_bekle": "saçma"})
