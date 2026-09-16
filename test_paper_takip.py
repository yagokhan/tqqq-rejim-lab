"""Kâğıt takip motorunun dayanıklılık testleri.

2026-09-16: FMP kotası dolunca cron önbelleği SİLDİ, sonra indirme patladı ve
geriye hiçbir şey kalmadı — pano `{"error": "QQQ: fiyat verisi boş"}` döndü.
Veri kaynağı ne olursa olsun, tazeleme başarısız olduğunda elde dünkü veri
KALMALI: bir bar bayat olmak, hiç veri olmamasından iyidir.
"""
import os
from datetime import date

import pandas as pd
import pytest

import belge_lab as B
import paper_takip as P


def _bayat_onbellek(tmp_path, monkeypatch, icerik):
    yol = str(tmp_path / "belge5_{ek}.pkl")
    monkeypatch.setattr(B, "CACHE_FILE", yol)
    monkeypatch.setattr(B, "_DATA", {})
    dosya = yol.format(ek="v1")
    pd.to_pickle(icerik, dosya)
    os.utime(dosya, (0, 0))          # dünden eski → tazeleme tetiklenir
    return dosya


def test_tazeleme_patlarsa_bayat_onbellek_korunur(tmp_path, monkeypatch):
    dosya = _bayat_onbellek(tmp_path, monkeypatch, {"isaret": "dunku"})

    def patla(**kw):
        raise RuntimeError("QQQ: FMP reddetti → Limit Reach")

    monkeypatch.setattr(B, "load", patla)
    with pytest.raises(RuntimeError):
        P.veri_yukle(yenile=True)
    assert os.path.exists(dosya), "indirme patladı ve önbellek yok edildi"
    assert pd.read_pickle(dosya)["isaret"] == "dunku"


def test_tazeleme_basarilisa_yeni_veri_yazilir(tmp_path, monkeypatch):
    dosya = _bayat_onbellek(tmp_path, monkeypatch, {"isaret": "dunku"})

    def sahte_load(**kw):
        yeni = {"isaret": "bugunku"}
        if kw.get("cache"):
            pd.to_pickle(yeni, kw["cache"])
        return yeni

    monkeypatch.setattr(B, "load", sahte_load)
    assert P.veri_yukle(yenile=True)["isaret"] == "bugunku"
    assert pd.read_pickle(dosya)["isaret"] == "bugunku"
