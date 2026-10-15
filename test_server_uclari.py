"""İşlem uçları (MFE/MAE) — 2026-10-15'te Yahoo'ya bağlandı.

FMP kotası dolunca `_islem_uclari` FMP'den bar alamıyor ve pano işlem
tablosundaki Maks kâr / Maks zarar sütunları sessizce '—' gösteriyordu.
"""
import pandas as pd

import belge_lab as B
import server as S


def _sahte_yahoo(monkeypatch, cagrilar):
    def cerceve(sym, bas, bit):
        cagrilar.append((sym, bas, bit))
        g = pd.bdate_range("2026-03-27", "2026-04-02")
        return pd.DataFrame({"High": [42, 50, 44, 45, 46], "Low": [39, 41, 36, 40, 41],
                             "Open": 1.0, "Close": 1.0}, index=g)
    monkeypatch.setattr(B, "_yahoo_cerceve", cerceve)
    monkeypatch.setattr(S, "_UC_CACHE", {})


def test_uclar_yahoodan_gelir_ve_cikis_gunu_dahil(monkeypatch):
    cagrilar = []
    _sahte_yahoo(monkeypatch, cagrilar)
    bars = S._uc_barlar("TQQQ", "2026-03-27", "2026-04-02")
    assert cagrilar == [("TQQQ", "2026-03-27", "2026-04-03")], \
        "Yahoo `end` HARİÇ: çıkış günü düşmesin diye +1 gün istenmeli"
    assert bars["2026-03-30"] == (50.0, 41.0)


def test_islem_uclari_fmp_anahtari_istemez(monkeypatch):
    _sahte_yahoo(monkeypatch, [])
    t = [{"symbol": "TQQQ", "entry_date": "2026-03-27",
          "exit_date": "AÇIK (2026-04-01)", "entry": 40.0}]
    S._islem_uclari(t)
    # 03-27..04-01 aralığı: maks yüksek 50, min düşük 36
    assert t[0]["mfe_pct"] == 25.0
    assert t[0]["mae_pct"] == -10.0
