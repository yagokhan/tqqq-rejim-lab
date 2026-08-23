"""tqqq_rejim.py testleri — kurallar, look-ahead, yayın gecikmesi, maliyetsizlik."""
import numpy as np
import pandas as pd
import pytest

import tqqq_rejim as tr


def bd(n, start="2015-01-01"):
    return pd.bdate_range(start, periods=n)


def run(qc, tp=None, score=None, wrsi=None, monkeypatch=None, **kw):
    """Kontrollü koşu: haftalık RSI patch'lenir, skor doğrudan verilir."""
    idx = qc.index
    if tp is None:
        tp = qc.copy()
    if score is None:
        score = pd.Series(60.0, index=idx)
    if wrsi is not None:
        monkeypatch.setattr(tr, "weekly_rsi_daily",
                            lambda c, n=14, mode="developing": pd.Series(wrsi, index=idx))
    return tr.backtest(qc, tp, score, ema_len=5, **kw)


# ---------------------------------------------------------------- maliyet
def test_sifir_maliyet(monkeypatch):
    """Alış ve satış HAM kapanıştan; komisyon/kayma yok."""
    idx = bd(60)
    q = pd.Series(np.linspace(100, 200, 60), index=idx)
    r = run(q, score=pd.Series(60.0, index=idx),
            wrsi=np.full(60, 60.0), monkeypatch=monkeypatch)
    t = (r["trades"] + [r["acik"]])[0]
    d0 = pd.Timestamp(t["giris"])
    # defterde fiyat 4 haneye yuvarlanır; sıfır maliyet iddiası o hassasiyette
    assert t["giris_fiyat"] == pytest.approx(float(q.loc[d0]), abs=1e-4)


# ---------------------------------------------------------------- girişler
def test_normal_alim_ucu_birden_ister(monkeypatch):
    idx = bd(80)
    q = pd.Series(np.linspace(100, 200, 80), index=idx)      # EMA üstü
    n = 80
    assert not run(q, score=pd.Series(60.0, index=idx),
                   wrsi=np.full(n, 48.0), monkeypatch=monkeypatch)["trades"]
    assert not run(q, score=pd.Series(45.0, index=idx),
                   wrsi=np.full(n, 60.0), monkeypatch=monkeypatch)["marks"]
    assert run(q, score=pd.Series(60.0, index=idx),
               wrsi=np.full(n, 60.0), monkeypatch=monkeypatch)["marks"]


def test_dip_alimi_ema_sarti_aramaz(monkeypatch):
    idx = bd(80)
    q = pd.Series(np.linspace(200, 100, 80), index=idx)      # EMA ALTI
    r = run(q, score=pd.Series(25.0, index=idx), wrsi=np.full(80, 35.0),
            monkeypatch=monkeypatch)
    assert any(k == "dip" for _, k in r["marks"])


def test_dip_alimi_skor_20_ister(monkeypatch):
    idx = bd(80)
    q = pd.Series(np.linspace(200, 100, 80), index=idx)
    r = run(q, score=pd.Series(15.0, index=idx), wrsi=np.full(80, 35.0),
            monkeypatch=monkeypatch)
    assert not r["marks"]


def test_esitlik_tetiklemez(monkeypatch):
    """QQQ == EMA200 ve skor == eşik: kesin karşılaştırma → işlem YOK."""
    idx = bd(80)
    q = pd.Series(100.0, index=idx)          # sabit fiyat → QQQ == EMA
    r = run(q, score=pd.Series(60.0, index=idx), wrsi=np.full(80, 60.0),
            monkeypatch=monkeypatch)
    assert not r["marks"], "EMA'ya eşitken normal alım tetiklenmemeli"


# ---------------------------------------------------------------- çıkışlar
@pytest.mark.parametrize("kur,beklenen", [("skor", "skor<%30"), ("rsi", "hRSI<45")])
def test_normal_cikis_her_sart_tek_basina(monkeypatch, kur, beklenen):
    idx = bd(120)
    q = pd.Series(np.linspace(100, 300, 120), index=idx)
    sc = np.full(120, 60.0); wr = np.full(120, 60.0)
    if kur == "skor":
        sc[80:] = 20.0
    else:
        wr[80:] = 40.0
    r = run(q, score=pd.Series(sc, index=idx), wrsi=wr, monkeypatch=monkeypatch)
    assert any(t["neden"] == beklenen for t in r["trades"])


def test_normal_cikis_ema_alti(monkeypatch):
    idx = bd(140)
    v = np.concatenate([np.linspace(100, 260, 80), np.linspace(260, 60, 60)])
    q = pd.Series(v, index=idx)
    r = run(q, score=pd.Series(60.0, index=idx), wrsi=np.full(140, 60.0),
            monkeypatch=monkeypatch)
    assert any("EMA" in t["neden"] for t in r["trades"])


def test_dip_ema_alti_cikis_degil(monkeypatch):
    """Dip pozisyonunda EMA altı tek başına çıkış sebebi DEĞİL.

    60 günlük toparlanma kuralı bu testte devre dışı bırakılır ki geriye YALNIZ
    EMA200 kuralı kalsın — test tek bir şeyi ölçmeli."""
    monkeypatch.setattr(tr, "RECOVERY_DAYS", 10_000)
    idx = bd(150)
    q = pd.Series(np.linspace(100, 93, 150), index=idx)      # hep EMA altı, zarar <%30
    r = run(q, score=pd.Series(30.0, index=idx), wrsi=np.full(150, 35.0),
            monkeypatch=monkeypatch)
    assert r["marks"] and not any(k == "sat" for _, k in r["marks"])


def test_dip_ema_rearm(monkeypatch):
    """QQQ EMA200'ü geri alınca EMA200 çıkış kuralı yeniden aktif olur."""
    idx = bd(200)
    v = np.concatenate([np.linspace(100, 92, 60), np.linspace(92, 150, 70),
                        np.linspace(150, 100, 70)])
    q = pd.Series(v, index=idx)
    r = run(q, score=pd.Series(30.0, index=idx), wrsi=np.full(200, 35.0),
            monkeypatch=monkeypatch)
    assert any("yeniden aktif" in t["neden"] for t in r["trades"])


def test_dip_zarar_stopu(monkeypatch):
    idx = bd(150)
    q = pd.Series(np.linspace(100, 40, 150), index=idx)
    r = run(q, score=pd.Series(30.0, index=idx), wrsi=np.full(150, 35.0),
            monkeypatch=monkeypatch)
    hit = [t for t in r["trades"] if "zarar" in t["neden"]]
    assert hit and hit[0]["getiri_pct"] < -30.0


def test_dip_toparlanma_penceresi(monkeypatch):
    idx = bd(200)
    q = pd.Series(np.linspace(100, 95, 200), index=idx)      # hep zararda, -%30 değil
    r = run(q, score=pd.Series(30.0, index=idx), wrsi=np.full(200, 35.0),
            monkeypatch=monkeypatch)
    hit = [t for t in r["trades"] if "toparlanma" in t["neden"]]
    assert hit and hit[0]["bar"] == tr.RECOVERY_DAYS


def test_toparlanmisken_60g_kurali_calismaz(monkeypatch):
    idx = bd(200)
    q = pd.Series(np.linspace(100, 112, 200), index=idx)
    r = run(q, score=pd.Series(30.0, index=idx), wrsi=np.full(200, 35.0),
            monkeypatch=monkeypatch)
    assert not any("toparlanma" in t["neden"] for t in r["trades"])


# ---------------------------------------------------------------- yarım satış
def test_yarim_satis_bir_kez(monkeypatch):
    idx = bd(300)
    q = pd.Series(np.linspace(100, 600, 300), index=idx)     # 6 kat → 2× iki kez aşılır
    r = run(q, score=pd.Series(60.0, index=idx), wrsi=np.full(300, 60.0),
            monkeypatch=monkeypatch)
    yarim = [t for t in r["trades"] if t["pay"] == 0.5]
    assert len(yarim) == 1 and yarim[0]["getiri_pct"] > 100.0


# ---------------------------------------------------------------- döngü sırası
def test_ayni_barda_cikis_ve_giris_yok(monkeypatch):
    idx = bd(400)
    rng = np.random.default_rng(5)
    q = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, .02, 400))), index=idx)
    r = run(q, score=pd.Series(rng.uniform(0, 100, 400), index=idx),
            wrsi=rng.uniform(20, 80, 400), monkeypatch=monkeypatch)
    gun = {}
    for d, k in r["marks"]:
        gun.setdefault(d, []).append(k)
    for d, ks in gun.items():
        assert not ("sat" in ks and ({"normal", "dip"} & set(ks))), f"{d}: aynı barda al-sat"


def test_bilinmeyen_skor_giris_engeller(monkeypatch):
    idx = bd(80)
    q = pd.Series(np.linspace(100, 200, 80), index=idx)
    r = run(q, score=pd.Series(np.nan, index=idx), wrsi=np.full(80, 60.0),
            monkeypatch=monkeypatch)
    assert not r["marks"]


# ---------------------------------------------------------------- makro
def _sahte_makro(n=300, start="1995-01-01"):
    idx = pd.date_range(start, periods=n, freq="MS")
    rng = np.random.default_rng(2)
    out = {}
    for k in tr.MACRO:
        f = "QS" if k == "realGDP" else "MS"
        i = pd.date_range(start, periods=n if f == "MS" else n // 3, freq=f)
        out[k] = pd.Series(100 + np.cumsum(rng.normal(0, 1, len(i))), index=i)
    return out


def test_yayin_gecikmesi_uygulaniyor(monkeypatch):
    """Faktör, gözlem tarihinde DEĞİL yayın tarihinde görünmeli.

    Bayrağın tam olarak bilinen bir günde 1→0 döndüğü yapay seri kurulur; sonra
    dönüşün takvimde NEREDE göründüğü kontrol edilir. (Rastgele seriyle test
    edilseydi ardışık bayraklar çoğu zaman aynı çıkar ve test gecikme
    kaldırılsa bile geçerdi — ölçüldü, o yüzden böyle kuruldu.)"""
    lag = pd.DateOffset(months=1, days=15)
    obs = pd.date_range("2000-01-01", periods=60, freq="MS")
    seri = pd.Series([1.0] * 59 + [-1.0], index=obs)      # son gözlemde işaret döner
    monkeypatch.setattr(tr, "MACRO", {
        "test": ("test", "TEST", lag, lambda x: x > 0, "yapay")})
    cal = pd.bdate_range("2000-01-01", "2006-01-01")
    reg = tr.regime_score({"test": seri}, cal)

    t_son = obs[-1]
    yayin = t_son + lag
    onceki = cal[(cal >= t_son) & (cal < yayin)]
    sonraki = cal[cal >= yayin]
    assert len(onceki) > 20 and len(sonraki) > 20
    assert (reg["test"].loc[onceki] == 1.0).all(), \
        "son gözlem YAYIN tarihinden önce sızıyor (gecikme uygulanmamış)"
    assert (reg["test"].loc[sonraki] == 0.0).all(), \
        "gözlem yayın tarihinde skora girmemiş"


def test_yayin_gecikmesi_gercek_serilerde_uygulaniyor():
    """Gerçek MACRO tablosunda her seri için gecikme sıfırdan büyük olmalı."""
    for k, (_f, _fr, lag, _fn, _d) in tr.MACRO.items():
        t = pd.Timestamp("2015-01-01")
        assert (t + lag) > t, f"{k}: yayın gecikmesi tanımlanmamış"


def test_makro_look_ahead_yok():
    m = _sahte_makro()
    cal = pd.bdate_range("2000-01-01", "2020-01-01")
    tam = tr.regime_score(m, cal)["score"]
    kes = pd.Timestamp("2012-06-30")
    kismi = tr.regime_score({k: v.loc[:kes] for k, v in m.items()},
                            cal[cal <= kes])["score"]
    ix = tam.reindex(kismi.index).dropna().index.intersection(kismi.dropna().index)
    assert len(ix) > 1000
    assert np.allclose(tam.loc[ix], kismi.loc[ix])


def test_skor_esit_agirlik_ve_60_kurali():
    """5 faktör × 20 puan → 3 olumlu = %60 >= %50 · 2 olumlu = %40 < %50."""
    m = _sahte_makro()
    cal = pd.bdate_range("2000-01-01", "2020-01-01")
    reg = tr.regime_score(m, cal)
    sc = reg["score"].dropna()
    assert set(np.round(sc.unique(), 6)) <= {0., 20., 40., 60., 80., 100.}
    say = reg[list(tr.MACRO)].sum(axis=1)
    assert ((say >= 3) == (reg["score"] >= 50)).dropna().all()


def test_eksik_faktor_sifir_sayilmaz():
    m = _sahte_makro()
    cal = pd.bdate_range("1990-01-01", "2020-01-01")
    reg = tr.regime_score(m, cal)
    assert np.isnan(reg["score"].iloc[0])


# ---------------------------------------------------------------- haftalık RSI
def test_haftalik_rsi_hafta_sonunda_kapanmisa_esit():
    idx = bd(500, "2015-01-01")
    rng = np.random.default_rng(9)
    q = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, .01, 500))), index=idx)
    wk = q.resample("W-FRI").last().dropna()
    ref = tr.rsi(wk, 14)
    dev = tr.weekly_rsi_daily(q, 14, "developing")
    son = pd.Series(q.index, index=pd.PeriodIndex(q.index, freq="W-FRI")).groupby(level=0).last()
    wper = pd.PeriodIndex(wk.index, freq="W-FRI")
    n = 0
    for p, gun in son.items():
        h = wk.index[wper == p]
        if len(h) == 1 and np.isfinite(ref.loc[h[0]]) and np.isfinite(dev.loc[gun]):
            assert ref.loc[h[0]] == pytest.approx(dev.loc[gun], abs=1e-9)
            n += 1
    assert n > 50


def test_haftalik_rsi_look_ahead_yok():
    idx = bd(500, "2015-01-01")
    rng = np.random.default_rng(4)
    q = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, .01, 500))), index=idx)
    tam = tr.weekly_rsi_daily(q, 14)
    kes = idx[350]
    kismi = tr.weekly_rsi_daily(q.loc[:kes], 14)
    ix = tam.loc[:kes].dropna().index.intersection(kismi.dropna().index)
    assert len(ix) > 250 and np.allclose(tam.loc[ix], kismi.loc[ix])
