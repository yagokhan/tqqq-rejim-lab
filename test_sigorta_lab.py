"""🛡️ sigorta_lab — Belge-5'e dokunmayan opsiyon sigortası katmanı."""
import numpy as np
import pandas as pd
import pytest

import sigorta_lab as SG


def _r(fiyat, giris, cikis, pay=1.0, acik=False):
    """Sahte Belge-5 sonucu: tek pozisyon, giriş kapanışında nakit 0."""
    cal = fiyat.index
    E = pd.Series(1000.0, index=cal)
    g, c = pd.Timestamp(giris), pd.Timestamp(cikis)
    adet = 1000.0 / fiyat[g]
    E[(cal >= g) & (cal < c)] = adet * fiyat[(cal >= g) & (cal < c)]
    E[cal >= c] = adet * fiyat[c]
    t = {"giris": giris, "cikis": (f"AÇIK ({cal[-1].date()})" if acik else cikis), "pay": pay,
         "tur": "normal", "kar": 0.0}
    return {"equity": E, "trades": [] if acik else [t], "acik": t if acik else None}


def _fiyat(n=120, adim=0.001):
    cal = pd.bdate_range("2020-01-02", periods=n)
    return pd.Series(100 * np.cumprod(np.full(n, 1 + adim)), index=cal)


def test_bs_put_call_paritesi():
    S, K, T, r, s, q = 100.0, 95.0, 0.25, 0.04, 0.3, 0.006
    c = SG.bs(S, K, T, r, s, q, "c"); p = SG.bs(S, K, T, r, s, q, "p")
    assert c - p == pytest.approx(S * np.exp(-q * T) - K * np.exp(-r * T), abs=1e-9)


def test_karma_skew_uclarda_kalibrasyona_esit():
    assert np.allclose(SG.skew_tablosu("karma", 15), SG.KALIB["sakin"])
    assert np.allclose(SG.skew_tablosu("karma", 40), SG.KALIB["stres"])
    orta = SG.skew_tablosu("karma", 28)
    assert np.allclose(orta, (SG.KALIB["sakin"] + SG.KALIB["stres"]) / 2)


def test_pozisyon_degeri_yalniz_pozisyon_gunlerinde_dolu():
    f = _fiyat()
    r = _r(f, str(f.index[10].date()), str(f.index[50].date()))
    V = SG.pozisyon_degeri(r, f)
    assert (V[f.index[10]:f.index[49]] > 0).all()
    assert (V[: f.index[9]] == 0).all() and (V[f.index[50]:] == 0).all()
    # giriş kapanışında tüm sermaye TQQQ'da
    assert V[f.index[10]] == pytest.approx(r["equity"][f.index[10]])


def test_yarim_satis_pozisyonu_yariya_indirir():
    f = _fiyat()
    g, h, c = f.index[10], f.index[30], f.index[60]
    r = _r(f, str(g.date()), str(c.date()))
    r["trades"] = [{"giris": str(g.date()), "cikis": str(h.date()), "pay": 0.5, "tur": "normal", "kar": 0},
                   {"giris": str(g.date()), "cikis": str(c.date()), "pay": 1.0, "tur": "normal", "kar": 0}]
    V = SG.pozisyon_degeri(r, f)
    adet = r["equity"][g] / f[g]
    assert V[h] == pytest.approx(adet * 0.5 * f[h])
    assert V[c] == 0


def _uygula(a, f, r, vxn=25.0):
    v = pd.Series(vxn, index=f.index)
    sk = pd.Series(80.0, index=f.index); ema = f * 0.9
    return SG.uygula(r, f, f, sk, None, a, v, ema)


def test_sifira_yakin_kapsam_belgeyi_degistirmez():
    f = _fiyat(); r = _r(f, str(f.index[5].date()), str(f.index[100].date()))
    a = SG.ayar_dogrula({"hazir": "ozel", "h": 0.1, "spread": 0})
    a["h"] = 1e-9                         # doğrulama tabanının altına elle in
    e = _uygula(a, f, r)["equity"]
    assert np.allclose(e.values, r["equity"].values, rtol=1e-6)


def test_yukselen_piyasada_sigorta_maliyet_cikarir():
    f = _fiyat(adim=0.003); r = _r(f, str(f.index[5].date()), str(f.index[110].date()))
    s = _uygula(SG.ayar_dogrula({"hazir": "put95_90"}), f, r)
    assert s["equity"].iloc[-1] < r["equity"].iloc[-1]
    assert s["net_opsiyon"] < 0 and s["spread_top"] > 0


def test_cokuste_put_dususu_azaltir():
    cal = pd.bdate_range("2020-01-02", periods=120)
    adim = np.r_[np.full(60, 1.002), np.full(20, 0.985), np.full(40, 1.0)]
    f = pd.Series(100 * np.cumprod(adim), index=cal)
    t = f ** 3 / f.iloc[0] ** 2                     # 3× kaldıraçlı benzetim
    r = _r(t, str(cal[5].date()), str(cal[115].date()))
    v = pd.Series(25.0, index=cal); sk = pd.Series(80.0, index=cal)
    s = SG.uygula(r, f, t, sk, None, SG.ayar_dogrula({"hazir": "put95_90"}), v, f * 0.9)
    dd = lambda e: (e / e.cummax() - 1).min()
    assert dd(s["equity"]) > dd(r["equity"]) + 0.05


def test_tetik_kosulu_saglanmazsa_sigorta_acilmaz():
    f = _fiyat(); r = _r(f, str(f.index[5].date()), str(f.index[100].date()))
    a = SG.ayar_dogrula({"hazir": "put95_90", "tetik": "skor", "tetik_esik": 50})
    s = _uygula(a, f, r)                            # skor hep 80 → hiç açılmaz
    assert s["kapsam"] == 0 and np.allclose(s["equity"].values, r["equity"].values)


def test_pozisyon_kapaninca_sigorta_da_kapanir():
    f = _fiyat(); r = _r(f, str(f.index[5].date()), str(f.index[40].date()))
    s = _uygula(SG.ayar_dogrula({"hazir": "put95_90"}), f, r)
    assert s["olaylar"][-1]["neden"] == "pozisyon kapandı"
    assert s["olaylar"][-1]["kapanis"] == str(f.index[40].date())


@pytest.mark.parametrize("p,mesaj", [
    ({"hazir": "yok"}, "bilinmeyen"),
    ({"hazir": "ozel", "otm": 40}, "OTM"),
    ({"hazir": "ozel", "tur": "spread", "otm": 10, "alt_otm": 5}, "alt bacak"),
    ({"hazir": "ozel", "dte": 30, "tut": 42}, "vadeyi aşıyor"),
    ({"hazir": "put95_90", "skew": "x"}, "skew"),
])
def test_gecersiz_ayar_reddedilir(p, mesaj):
    with pytest.raises(ValueError, match=mesaj):
        SG.ayar_dogrula(p)


def test_kapali_ayar_none_doner():
    assert SG.ayar_dogrula(None) is None
    assert SG.ayar_dogrula({"hazir": "kapali"}) is None


def test_vxn_indirme_patlarsa_bayat_onbellek_uyariyla(tmp_path, monkeypatch):
    yol = tmp_path / "vxn.pkl"
    pd.to_pickle(pd.Series([20.0], index=[pd.Timestamp("2026-01-02")]), yol)
    import os, time
    os.utime(yol, (time.time() - 2 * 86400,) * 2)
    monkeypatch.setattr(SG, "_vxn_indir", lambda: (_ for _ in ()).throw(OSError("ağ yok")))
    s, uyari = SG.vxn(str(yol))
    assert len(s) == 1 and "tazelenemedi" in uyari


def test_vxn_yoksa_ve_indirilemezse_acik_hata(tmp_path, monkeypatch):
    monkeypatch.setattr(SG, "_vxn_indir", lambda: (_ for _ in ()).throw(OSError("ağ yok")))
    with pytest.raises(RuntimeError, match="VXN"):
        SG.vxn(str(tmp_path / "yok.pkl"))
