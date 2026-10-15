"""Kâğıt takip motorunun dayanıklılık testleri.

2026-09-16: FMP kotası dolunca cron önbelleği SİLDİ, sonra indirme patladı ve
geriye hiçbir şey kalmadı — pano `{"error": "QQQ: fiyat verisi boş"}` döndü.
Veri kaynağı ne olursa olsun, tazeleme başarısız olduğunda elde dünkü veri
KALMALI: bir bar bayat olmak, hiç veri olmamasından iyidir.
"""
import os
import re
import sys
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


# ---- geç rapor (2026-10-15) ---------------------------------------------
# Eylül'de cron iki gece çöktü, o günlerin raporu gitmedi. Geçmiş bir günün
# raporu, o GÜN BİLİNENLE üretilmeli: gunluk_mesaj fiyatı d'nin SON satırından
# okuyor, kesilmemiş d ile 9 Eylül raporu bugünün fiyatını yazardı.

def _gunler(bas, n):
    return pd.bdate_range(bas, periods=n)


def test_kesit_tum_serileri_tarihte_keser():
    g = _gunler("2026-09-01", 10)
    df = pd.DataFrame({"open": range(10), "close": range(10)}, index=g)
    s = pd.Series(range(10), index=g)
    d = {"qqq": df, "tqqq": df, "nakit": s, "fiyat": {"HYG": s},
         "fred": {"WALCL": s}, "kaynak": "yahoo"}
    k = P.kesit(d, "2026-09-09")
    son = pd.Timestamp("2026-09-09")
    for x in (k["qqq"], k["tqqq"], k["nakit"], k["fiyat"]["HYG"], k["fred"]["WALCL"]):
        assert x.index[-1] == son
    assert k["kaynak"] == "yahoo"
    assert d["qqq"].index[-1] > son, "kesit orijinali bozmamalı"


def test_gec_rapor_deftere_yazmaz(tmp_path, monkeypatch):
    """Eski bir günün raporu canlı defteri o günün anlık görüntüsüyle ezmemeli."""
    defter = tmp_path / "defter.json"
    defter.write_text('{"son_bar": "2026-10-14"}')
    monkeypatch.setattr(P, "DEFTER", lambda: str(defter))
    monkeypatch.setattr(P, "tg_gonder", lambda m: None)
    monkeypatch.setattr(sys, "argv", ["paper_takip.py", "--tarih", "2026-09-09",
                                      "--no-refresh", "--dry-run"])
    P.main()
    assert defter.read_text() == '{"son_bar": "2026-10-14"}'


def test_log_satiri_tarihli(capsys):
    P._log("gönderildi (10 karakter)", bar="2026-10-14")
    out = capsys.readouterr().out
    assert re.match(r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] gönderildi \(10 karakter\) · bar 2026-10-14$",
                    out.strip())


# ---- pano: veri sağlığı + rapor durumu (2026-10-15) -----------------------

def test_nyse_gunleri_2026_tatillerini_atlar():
    g = P.nyse_gunleri("2026-03-26", "2026-10-14")
    assert len(g) == 140
    for t in ("2026-04-03", "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07"):
        assert pd.Timestamp(t) not in g, t
    assert pd.Timestamp("2026-10-12") in g, "Columbus Günü NYSE'de açık"


def test_rapor_durumu_tarihli_logdan_kacani_bulur():
    log = ("gönderildi (900 karakter)\n"                      # tarihsiz eski satır
           "[2026-10-14 00:30:01] başladı: --yontem belge\n"
           "[2026-10-14 00:30:09] gönderildi (1200 karakter) · bar 2026-10-12\n"
           "[2026-10-16 00:30:02] başladı: --yontem belge\n"
           "Traceback (most recent call last):\n"
           "[2026-10-17 00:30:08] gönderildi (1200 karakter) · bar 2026-10-15\n")
    gunler = pd.to_datetime(["2026-10-12", "2026-10-13", "2026-10-14", "2026-10-15"])
    rd = P.rapor_durumu(log, gunler)
    assert rd["izleme_baslangic"] == "2026-10-12"
    assert rd["gonderilen"] == ["2026-10-12", "2026-10-15"]
    assert rd["kacan"] == ["2026-10-13", "2026-10-14"]
    assert rd["olaylar"][-1]["zaman"] == "2026-10-17 00:30:08"
    assert any("Traceback" in o["satir"] for o in rd["olaylar"]), "hata satırı görünmeli"


def test_saglik_eksik_gunu_yakalar():
    g = P.nyse_gunleri("2026-10-05", "2026-10-09")
    s = pd.Series(1.0, index=g.delete(2))                 # 10-07 eksik
    sg = P.veri_sagligi({"equity": s}, {"qqq": pd.DataFrame(index=g),
                         "tqqq": pd.DataFrame(index=g), "fiyat": {}, "fred": {},
                         "kaynak": "yahoo"}, None, "2026-10-05")
    assert sg["eksik"] == ["2026-10-07"]
    assert sg["beklenen"] == 5 and sg["defterde"] == 4


def test_rapor_durumu_gec_rapor_izlemeyi_baslatmaz():
    """Geç rapor (--tarih) eski bir barı gönderir; izleme onunla başlarsa
    araya giren tüm (tarihsiz log dönemindeki) günler 'kaçan' sayılırdı."""
    log = ("[2026-10-15 09:12:34] başladı: --tarih 2026-09-09\n"
           "[2026-10-15 09:12:34] gönderildi (1327 karakter) · bar 2026-09-09\n")
    gunler = pd.to_datetime(["2026-09-09", "2026-09-10", "2026-10-14"])
    rd = P.rapor_durumu(log, gunler)
    assert rd["izleme_baslangic"] is None
    assert rd["kacan"] == []
    assert rd["gec"] == ["2026-09-09"]
    assert rd["bekleyen"] is None, "izleme yokken son günün raporu bilinemez"


def test_rapor_durumu_son_gun_bekliyor():
    log = "[2026-10-14 00:30:09] gönderildi (1200 karakter) · bar 2026-10-13\n"
    rd = P.rapor_durumu(log, pd.to_datetime(["2026-10-13", "2026-10-14"]))
    assert rd["kacan"] == [] and rd["bekleyen"] == "2026-10-14"
