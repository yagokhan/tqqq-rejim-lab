"""Kâğıt takip motorunun dayanıklılık testleri.

2026-09-16: FMP kotası dolunca cron önbelleği SİLDİ, sonra indirme patladı ve
geriye hiçbir şey kalmadı — pano `{"error": "QQQ: fiyat verisi boş"}` döndü.
Veri kaynağı ne olursa olsun, tazeleme başarısız olduğunda elde dünkü veri
KALMALI: bir bar bayat olmak, hiç veri olmamasından iyidir.
"""
import json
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
    defter.write_text('{"son_bar": "2026-11-13"}')
    monkeypatch.setattr(P, "DEFTER", lambda: str(defter))
    monkeypatch.setattr(P, "tg_gonder", lambda m: None)
    monkeypatch.setattr(sys, "argv", ["paper_takip.py", "--tarih", "2026-11-10",
                                      "--no-refresh", "--dry-run"])
    P.main()
    assert defter.read_text() == '{"son_bar": "2026-11-13"}'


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


# ---------------------------------------------------------------- kriter uzaklığı
# 2026-11-05: "kriterlere uzaklığı bar/yüzde/kalan olarak göster". Pano ile
# Telegram aynı fonksiyondan okur; şartlar motorun alım satırının birebir eşi.
def _nakit_durum(skor=48.0, rsi=47.2, qq=692.0, ema=685.0,
                 ham=(60, 60, 40, 40, 40), n=200):
    cal = pd.bdate_range(end="2026-11-04", periods=n)
    fiyat = pd.Series(600.0, index=cal)
    fiyat = fiyat + pd.Series(range(n), index=cal) * 0.45
    fiyat.iloc[-1] = qq
    r = {"acik": None, "calendar": cal, "trades": [], "marks": [],
         "score": pd.Series(skor, index=cal), "wrsi": pd.Series(rsi, index=cal),
         "ema": pd.Series(ema, index=cal)}
    h = pd.Series(40.0, index=cal)
    h.iloc[-5:] = list(ham)
    reg = pd.DataFrame({"ham": h, "hesaplanabilir": 5}, index=cal)
    for k, v in zip(B.FAKTORLER, (0, 1, 0, 1, 0)):
        reg[k] = float(v)
    return {"qqq": pd.DataFrame({"close": fiyat})}, reg, r


def _grup(g, kod):
    return next(x for x in g["gruplar"] if x["kod"] == kod)


def test_cubuk_sart_saglanmadan_dolmaz():
    assert P.cubuk(100) == "█" * 10
    assert P.cubuk(0) == "░" * 10
    assert P.cubuk(99).count("█") == 9


def test_acik_pozisyonda_giris_kriteri_yok():
    d, reg, r = _nakit_durum()
    r["acik"] = {"giris": "2026-03-27"}
    assert P.giris_kriterleri(d, reg, r) is None


def test_giris_sartlari_motorla_ayni_esiklerde():
    d, reg, r = _nakit_durum(skor=48.0, rsi=47.2, qq=692.0, ema=685.0)
    g = P.giris_kriterleri(d, reg, r)
    n, dp = _grup(g, "normal"), _grup(g, "dip")
    assert [k["ok"] for k in n["kosullar"]] == [False, True, False]
    assert n["saglanan"] == 1 and n["toplam"] == 3 and not n["sinyal"]
    assert [k["ok"] for k in dp["kosullar"]] == [False, True]
    assert not dp["sinyal"]


def test_butun_sartlar_saglaninca_sinyal_doner():
    d, reg, r = _nakit_durum(skor=60.0, rsi=55.0, qq=700.0, ema=685.0)
    n = _grup(P.giris_kriterleri(d, reg, r), "normal")
    assert n["sinyal"] and n["saglanan"] == 3


def test_skor_icin_gereken_yesil_sayisi_pencereden_hesaplanir():
    # son 4 gün 60+40+40+40=180 → %50 için bugün ≥70 → 5 faktörde 4 yeşil
    d, reg, r = _nakit_durum()
    k = _grup(P.giris_kriterleri(d, reg, r), "normal")["kosullar"][0]
    assert k["gereken_yesil"] == 4


def test_skor_bir_gunde_yetisemiyorsa_gereken_yesil_bos():
    d, reg, r = _nakit_durum(skor=20.0, ham=(0, 0, 0, 0, 0))
    k = _grup(P.giris_kriterleri(d, reg, r), "normal")["kosullar"][0]
    assert k["gereken_yesil"] is None and "yetmez" in k["kalan"]


def test_rsi_esigine_denk_gelen_qqq_seviyesi_hedefi_tutar():
    d, reg, r = _nakit_durum()
    qc = d["qqq"]["close"]
    seviye = P.rsi_qqq_esigi(qc, 50.0)
    t = qc.index[-1] + pd.offsets.BDay(1)
    s = pd.concat([qc, pd.Series([seviye], index=[t])])
    assert abs(float(B.weekly_rsi_daily(s, B.WRSI_LEN, "developing").iloc[-1]) - 50.0) < 0.01


def test_mesaj_nakitteyken_giris_gorsellerini_gosterir():
    d, reg, r = _nakit_durum()
    metin = P.giris_bolumu(P.giris_kriterleri(d, reg, r))
    assert "YENİDEN ALIM İÇİN" in metin and "→" in metin and "<code>" in metin and "┃" in metin and "●" in metin
    assert not re.search(r"<(?!/?(b|i|code)>)", metin), "çıplak < Telegram'ı düşürür"


def test_tetiklenen_cikis_kurali_eksi_mesafe_yazmaz():
    ck = {"tur": "dip", "en_yakin": {"ad": "QQQ < EMA200", "mesafe": -0.6},
          "tp_kullanildi": False, "tp_esik": 100.0,
          "kurallar": [{"ad": "QQQ < EMA200", "aktif": True, "mesafe": -0.6,
                        "kalan": "tetiklendi",
                        "gorsel": P._ema_ekseni(681.0, 685.0)}]}
    metin = P.cikis_bolumu(ck)
    assert "%-" not in metin and "tetiklendi" in metin and "&lt;" in metin


def test_eksen_esigi_ve_bugunu_ayri_isaretler():
    t = P.gorsel_metni(P._eksen(47.2, 30, 60, [40, 50]))
    assert t.count("┃") == 2 and t.count("●") == 1 and t.startswith("<code>30 ")


def test_eksen_olcek_disina_tasinca_ok_gosterir():
    assert "▶" in P.gorsel_metni(P._eksen(70, 30, 60, [50]))
    assert "◀" in P.gorsel_metni(P._eksen(10, 30, 60, [50]))


def test_skor_sarti_sayilabilir_oldugu_icin_nokta_gosterir():
    d, reg, r = _nakit_durum()
    k = _grup(P.giris_kriterleri(d, reg, r), "normal")["kosullar"][0]
    assert k["gorsel"]["tip"] == "noktalar"
    assert k["gorsel"]["durumlar"] == [1, 1, 0, 0, 0]
    assert P.gorsel_metni(k["gorsel"]) == "🟢🟢🔴🔴🔴"


def test_uyuyan_bar_kurali_sayac_gosterir_fiyat_kurali_eksen():
    k = {"ad": "60 bar toparlanma yok", "aktif": False, "tur": "tqqq"}
    g = P._cikis_uzakligi(k, 40.0, 45)["gorsel"]
    assert g["tip"] == "sayac" and g["deger"] == 45 and g["toplam"] == B.RECOVERY_DAYS
    k = {"ad": "zarar > %30", "aktif": True, "tur": "tqqq", "simdi": 62.0,
         "esik": 28.0, "mesafe": 54.8}
    assert P._cikis_uzakligi(k, 40.0, 45)["gorsel"]["tip"] == "eksen"


def _skor_verisi():
    g = pd.bdate_range(end="2026-11-04", periods=320)
    art = pd.Series(range(320), index=g, dtype=float)
    fiyat = {"HYG": 70 + art * 0.01, "QQQE": 90 - art * 0.01}
    fred = {"DTWEXBGS": 120 - art * 0.01, "DFII10": 2 + art * 0.001,
            "WALCL": 6_000_000 + art * 100, "WTREGEN": 800_000 + art * 0,
            "RRPONTSYD": 10 + art * 0}
    d = {"qqq": pd.DataFrame({"close": 500 + art}, index=g), "fiyat": fiyat, "fred": fred}
    reg = B.regime_score(d, g)
    r = {"calendar": g, "score": reg["score"]}
    return d, reg, r


def test_skor_detayi_motorun_skoruyla_ayni_pencereyi_gosterir():
    d, reg, r = _skor_verisi()
    s = P.skor_detayi(d, reg, r)
    assert s["skor"] == round(float(reg["score"].iloc[-1]), 1)
    assert sum(s["gunluk"]) / len(s["gunluk"]) == s["skor"]
    for f in s["faktorler"]:
        assert f["gecmis"] == [int(v) for v in reg[f["kod"]].tail(B.SMOOTH_DAYS)]


def test_skor_senaryosu_dusen_gunu_cikarir():
    d, reg, r = _skor_verisi()
    s = P.skor_detayi(d, reg, r)
    kalan = sum(s["gunluk"][1:])
    assert s["senaryo"][2]["skor"] == round((kalan + 40) / B.SMOOTH_DAYS, 1)


def test_likidite_olcumu_ters_repoyu_milyona_cevirir():
    d, reg, r = _skor_verisi()
    o = next(f for f in P.skor_detayi(d, reg, r)["faktorler"] if f["kod"] == "likidite")
    assert "$5.2" in o["olcum"] or "$5.3" in o["olcum"]       # 6,03T − 0,8T − 0,01T
    assert "+$2 milyar" in o["olcum"]


def test_skor_bolumu_telegram_html_kurallarina_uyar():
    d, reg, r = _skor_verisi()
    m = P.skor_bolumu(P.skor_detayi(d, reg, r))
    assert "REJİM SKORU" in m and "KRE" in m and "sonraki kapanış" in m
    assert not re.search(r"<(?!/?(b|i|code)>)", m)


# ---- sonraki açılış emri (2026-11-05) -------------------------------------

def test_emir_yoksa_bolum_bos():
    assert P.emir_bolumu({"bekleyen": []}) == ""
    assert P.emir_bolumu({}) == ""


def test_alim_emri_turu_ve_nakdi_yazar():
    metin = P.emir_bolumu({"bekleyen": [{"tur": "al", "oran": 1.0, "neden": "dip"}],
                           "son_durum": {"nakit": 17807.32}})
    assert "SONRAKİ AÇILIŞTA ALIM" in metin and "dip" in metin and "$17.807" in metin


def test_satis_emri_nedeni_kacirir():
    """Çıplak `<` Telegram HTML ayrıştırmasını bozar, mesaj hiç gitmez."""
    metin = P.emir_bolumu({"bekleyen": [{"tur": "cikis", "oran": 1.0, "neden": "skor<%30"}]})
    assert "SONRAKİ AÇILIŞTA SATIŞ" in metin and "skor&lt;%30" in metin


def test_tam_cikis_yarim_satisi_kapsar():
    metin = P.emir_bolumu({"bekleyen": [{"tur": "yarim", "oran": 0.5, "neden": "+%100"},
                                        {"tur": "cikis", "oran": 1.0, "neden": "QQQ<EMA200"}]})
    assert "KISMİ" not in metin and metin.count("🔔") == 1


def test_kismi_satis_oranini_yazar():
    metin = P.emir_bolumu({"bekleyen": [{"tur": "yarim", "oran": 0.5, "neden": "+%100"}]})
    assert "KISMİ SATIŞ" in metin and "%50" in metin


def test_motor_son_kapanis_emrini_bekleyen_verir():
    """Sinyal son barda oluşursa emir dolmamış olmalı, bir gün sonra dolmuş."""
    r, _m, _reg = B.kos(start="2026-01-02", end="2026-03-26", **P._y()["kw"])
    r2, _m2, _reg2 = B.kos(start="2026-01-02", end="2026-03-27", **P._y()["kw"])
    assert [e["tur"] for e in r["bekleyen"]] == ["al"] and r["bekleyen"][0]["neden"] == "dip"
    assert r["acik"] is None
    assert r2["bekleyen"] == [] and r2["acik"]["tur"] == "dip"


# ---- "genç düşüş" uyarısı (2026-11-10) — yalnız bilgi ----------------------

def _genc(seviye, **kw):
    g = {"seviye": seviye, "kilit": seviye == "uyari", "esik": 60, "zirve_yasi": 230,
         "zirve_tarih": "2007-10-31", "zirve_fiyat": 55.0, "stop_sayisi": 1,
         "stop_bekliyor": False, "alim_bekliyor": False, "acik_dip": False,
         "acik_kural_disi": False}
    g.update(kw)
    return g


def test_genc_dusus_yokken_bolum_bos():
    assert P.genc_dusus_bolumu(_genc("yok")) == ""
    assert P.genc_dusus_metni(None) is None


def test_genc_dusus_uyarisi_bilgi_oldugunu_soyler():
    metin = P.genc_dusus_bolumu(_genc("uyari", alim_bekliyor=True))
    assert "GENÇ DÜŞÜŞ UYARISI" in metin and "motor uygulamaz" in metin
    assert "230 işlem günü" in metin and "YAPMAZDI" in metin
    assert not re.search(r"<(?!/?[bi]>)", metin), "çıplak < Telegram HTML'ini bozar"


def test_genc_dusus_serbest_ve_on_uyari_notu():
    assert "izin verir" in P.genc_dusus_bolumu(_genc("serbest", zirve_yasi=22))
    assert "stop olursa" in P.genc_dusus_bolumu(_genc("on_uyari", stop_sayisi=0, acik_dip=True))


# ---- abone yayını (2026-11-11) --------------------------------------------

def _abone_ortam(tmp_path, monkeypatch, liste):
    f = tmp_path / "abone.json"
    f.write_text(json.dumps({c: {"name": "x"} for c in liste}))
    monkeypatch.setattr(P, "ABONE_DOSYA", lambda: str(f))
    monkeypatch.setattr(P, "_gizli", lambda ad: {"TELEGRAM_BOT_TOKEN": "T", "TELEGRAM_CHAT_ID": "1"}[ad])
    return f


def test_yayin_sahibe_ve_abonelere_bir_kez(tmp_path, monkeypatch):
    _abone_ortam(tmp_path, monkeypatch, ["1", "2", "3"])       # "1" sahibin kendisi
    giden = []
    monkeypatch.setattr(P, "_tg_tek", lambda tok, chat, metin: giden.append(str(chat)))
    assert P.tg_yayin("m") == (2, 0)
    assert giden == ["1", "2", "3"], "sahip listede olsa da tek mesaj almalı"


def test_yayin_abone_hatasi_kosuyu_dusurmez_403_listeden_cikar(tmp_path, monkeypatch):
    import urllib.error
    f = _abone_ortam(tmp_path, monkeypatch, ["2", "3", "4"])

    def tek(tok, chat, metin):
        if chat == "2":
            raise urllib.error.HTTPError("u", 403, "Forbidden", None, None)
        if chat == "3":
            raise TimeoutError()
    monkeypatch.setattr(P, "_tg_tek", tek)
    assert P.tg_yayin("m") == (1, 2)
    assert sorted(json.loads(f.read_text())) == ["3", "4"], "yalnız 403 düşer; geçici hata düşürmez"


def test_yayin_sahip_hatasi_gizlenmez(tmp_path, monkeypatch):
    _abone_ortam(tmp_path, monkeypatch, ["2"])
    def tek(tok, chat, metin):
        raise RuntimeError("yok")
    monkeypatch.setattr(P, "_tg_tek", tek)
    with pytest.raises(RuntimeError):
        P.tg_yayin("m")


def test_genc_dusus_satiri_uyari_yokken_de_gorunur():
    s = P.genc_dusus_satiri(_genc("yok", zirve_yasi=24))
    assert "24" in s and "yalnız bilgi" in s


# ---- gerçek (manuel) işlemler: motordan ayrı (2026-11-16) -----------------

def _manuel_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "MANUEL_DOSYA", lambda: str(tmp_path / "manuel.json"))


def test_manuel_ekle_sil(tmp_path, monkeypatch):
    _manuel_tmp(tmp_path, monkeypatch)
    assert len(P.manuel_oku()) == 1                        # dosya yokken tohum
    L = P.manuel_ekle("2026-11-10", "al", "56", "1120", ref=56.0)
    assert abs(L[-1]["adet"] - 20.0) < 1e-9
    L = P.manuel_ekle("2026-11-16", "sat", 57.4, None, ref=57.68)   # tamamı
    assert abs(L[-1]["adet"] - (3822.67 / 52.61 + 20.0)) < 1e-9
    assert len(P.manuel_sil(2)) == 2 and len(P.manuel_oku()) == 2


@pytest.mark.parametrize("tarih,tur,fiyat,tutar,ref", [
    ("16.11.2026", "sat", 57.4, None, None),     # biçim
    ("2026-11-01", "al", 57.4, 100, None),       # başlangıçtan önce
    ("2026-11-16", "al", "abc", 100, None),      # sayı değil
    ("2026-11-16", "al", 57.4, None, None),      # alışta tutar yok
    ("2026-11-16", "sat", 5.74, None, 57.0),     # virgül kayması
    ("2026-11-16", "sat", 57.4, 99999, None),    # eldekinden fazla
    ("2026-11-05", "tut", 57.4, 100, None),      # tür
])
def test_manuel_bozuk_girdiyi_reddeder(tmp_path, monkeypatch, tarih, tur, fiyat, tutar, ref):
    _manuel_tmp(tmp_path, monkeypatch)
    with pytest.raises(ValueError):
        P.manuel_ekle(tarih, tur, fiyat, tutar, ref=ref)
    assert not (tmp_path / "manuel.json").exists()


def test_manuel_hesap_getiri_tutardan_bagimsiz():
    """Farklı tutarlarla alınsa da yüzde eğrisi fiyat hareketini izler."""
    cal = pd.to_datetime(["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08"])
    k = pd.Series([100.0, 100.0, 110.0, 121.0], index=cal)
    isl = [{"tarih": "2026-01-06", "tur": "al", "fiyat": 100.0, "adet": 10.0},
           {"tarih": "2026-01-07", "tur": "al", "fiyat": 110.0, "adet": 90.0},
           {"tarih": "2026-01-08", "tur": "sat", "fiyat": 121.0, "adet": 100.0}]
    h = P.manuel_hesap(isl, k, cal)
    assert [x["pct"] for x in h["seri"]] == [0.0, 0.0, 10.0, 21.0]
    sat = h["islemler"][-1]                       # ort. maliyet (1000+9900)/100 = 109
    assert sat["kar"] == 1200.0 and sat["kar_pct"] == round((121 / 109 - 1) * 100, 2)
    assert h["ozet"]["adet"] == 0 and h["ozet"]["toplam_kar"] == 1200.0


def test_kagit_defter_saf_otomatik_kalir():
    """Gerçek işlemler motoru etkilemez: kâğıt alım açılış fiyatından."""
    d, reg, r, m = P.kos(yenile=False, bitis="2026-11-13")
    assert r["acik"]["giris_fiyat"] == round(float(d["tqqq"]["open"].loc["2026-11-06"]), 4)


# ── FRED yayın notu: "veri 11.11" eski veri sanılmasın ──
def test_haftalik_fred_sonraki_yayini_verir():
    # WALCL çarşamba seviyesi, perşembe yayınlanır → sonraki = +8 gün
    n = P.fred_yayin("likidite", "2026-11-11")
    assert n["siklik"] == "haftalık" and n["sonraki"] == "2026-11-19"
    # dolar endeksi cuma'ya kadar, pazartesi yayınlanır → sonraki pazartesi
    n = P.fred_yayin("dolar", "2026-11-13")
    assert n["siklik"] == "haftalık" and n["sonraki"] == "2026-11-23"


def test_gunluk_fred_sonraki_yok_metin_acik():
    n = P.fred_yayin("reel", "2026-11-16")
    assert n["siklik"] == "günlük" and n["sonraki"] is None
    assert "FRED son yayın 16.11" in n["metin"]


def test_haftalik_metin_sonraki_tarihi_soyler():
    assert P.fred_yayin("likidite", "2026-11-11")["metin"] == \
        "FRED son yayın 11.11 · haftalık, sonraki ~19.11"


# ------------------------------------------------- borsa takvimi (2026-11-26)
# Şükran Günü gecesi cron eski barla AYNI raporu ikinci kez gönderecekti.
from datetime import datetime as _dt
from zoneinfo import ZoneInfo as _ZI


def _et(s):
    return _dt.fromisoformat(s).replace(tzinfo=_ZI("America/New_York"))


def test_nyse_tatil_ve_yarim_gunler():
    t = P.tatiller("2026-01-01", "2027-12-31")
    assert t[pd.Timestamp("2026-11-26")] == "Şükran Günü"
    assert t[pd.Timestamp("2026-07-03")] == "Bağımsızlık Günü"     # 4 Temmuz Cumartesi
    # Yılbaşı Cumartesi → NYSE 31 Aralık'ta AÇIK
    assert pd.Timestamp("2027-12-31") not in t
    y = P.yarim_gunler("2025-01-01", "2026-12-31")
    assert pd.Timestamp("2026-11-27") in y and pd.Timestamp("2026-12-24") in y
    assert pd.Timestamp("2025-07-03") in y
    assert pd.Timestamp("2026-07-02") not in y and pd.Timestamp("2026-07-03") not in y


def test_beklenen_bar_tatilde_onceki_gun():
    assert str(P.beklenen_bar(_et("2026-11-26 16:30")).date()) == "2026-11-25"   # tatil
    assert str(P.beklenen_bar(_et("2026-11-27 12:00")).date()) == "2026-11-25"   # yarım gün, kapanmadı
    assert str(P.beklenen_bar(_et("2026-11-27 13:20")).date()) == "2026-11-27"   # 13:00 kapandı
    assert str(P.beklenen_bar(_et("2026-11-30 10:00")).date()) == "2026-11-27"


def test_takvim_sonraki_islem_ve_satirlar():
    tk = P.piyasa_takvimi("2026-11-25", simdi=_et("2026-11-25 16:40"))
    assert tk["sonraki_islem"]["tarih"] == "2026-11-27" and tk["sonraki_islem"]["yarim"]
    assert [x["tarih"] for x in tk["arada_kapali"]] == ["2026-11-26"]
    assert tk["rapor"]["tarih"] == "2026-11-28"
    metin = "\n".join(P.takvim_satirlari(tk))
    assert "KAPALI" in metin and "yarım gün" in metin and "Cum 27 Kas" in metin
    # sakin hafta: takvim bölümü hiç çıkmaz
    assert P.takvim_satirlari(P.piyasa_takvimi("2026-11-10", simdi=_et("2026-11-10 16:40"))) == []


def test_emir_dolum_gunu_tatili_atlar():
    r = {"calendar": pd.DatetimeIndex(["2026-11-25"]),
         "bekleyen": [{"tur": "cikis", "neden": "test"}], "son_durum": {"nakit": 0}}
    m = P.emir_bolumu(r)
    assert "dolum Cum 27 Kas açılış" in m and "Per 26 Kas NYSE kapalı" in m


def test_yarim_gun_raporu_kendini_yaklasan_saymaz():
    tk = P.piyasa_takvimi("2026-11-27", simdi=_et("2026-11-27 17:30"))
    assert P.takvim_satirlari(tk) == []          # 30 Kas haftası sakin
    tk = P.piyasa_takvimi("2026-12-23", simdi=_et("2026-12-23 17:30"))
    metin = "\n".join(P.takvim_satirlari(tk))
    assert "Per 24 Ara" in metin and "Cum 25 Ara" in metin


# ------------------------------------------------ defter kilidi: kuruş düzeltmesi
_ISLEM = {"giris": "2026-11-06", "cikis": "2026-11-16", "tur": "dip", "pay": 1.0,
          "giris_fiyat": 52.72, "cikis_fiyat": 55.382, "bar": 6,
          "getiri_pct": 5.05, "kar": 189.0, "neden": "x"}


def test_kurus_duzeltmesi_kucuk_sayilir():
    """2026-12-17 olayı: Yahoo çıkışı 55,382→55,39 düzeltti, kâr 189,00→189,58."""
    yeni = dict(_ISLEM, cikis_fiyat=55.39, kar=189.58, getiri_pct=5.06)
    sorun = P.kilit_kontrol({"trades": [_ISLEM]}, [yeni])
    kucuk, buyuk = P.kilit_ayir(sorun)
    assert kucuk and not buyuk


def test_gercek_degisiklik_buyuk_sayilir():
    yeni = dict(_ISLEM, cikis_fiyat=57.0, kar=303.0, getiri_pct=8.1)
    kucuk, buyuk = P.kilit_ayir(P.kilit_kontrol({"trades": [_ISLEM]}, [yeni]))
    assert buyuk


def test_kaybolan_islem_hep_buyuk():
    kucuk, buyuk = P.kilit_ayir(P.kilit_kontrol({"trades": [_ISLEM]}, []))
    assert buyuk and buyuk[0]["tip"] == "kayboldu"


def _kilit_kosusu(tmp_path, monkeypatch, oynat):
    """Gerçek önbellekle günlük koşu; defterdeki ilk kapanmış işlemi `oynat` bozar."""
    d, reg, r, m = P.kos(yenile=False)
    eski = [dict(t) for t in r["trades"]]
    oynat(eski[0])
    defter = tmp_path / "defter.json"
    defter.write_text(json.dumps({"son_bar": "2000-01-01", "trades": eski, "acik": None}))
    cakisma = tmp_path / "cakisma.json"
    monkeypatch.setattr(P, "DEFTER", lambda: str(defter))
    monkeypatch.setattr(P, "CAKISMA", lambda: str(cakisma))
    monkeypatch.setattr(P, "_log", lambda *a, **k: None)
    gercek = P.piyasa_takvimi

    def takvim(b):                      # bugün tatil olsa da koşu defteri yazsın
        tk = gercek(b)
        bar = str(r["calendar"][-1].date())
        return {**tk, "bugun": {**tk["bugun"], "tur": "işlem"}, "beklenen_bar": bar}
    monkeypatch.setattr(P, "piyasa_takvimi", takvim)
    sahip, yayin = [], []
    monkeypatch.setattr(P, "tg_gonder", lambda msg: sahip.append(msg))
    monkeypatch.setattr(P, "tg_yayin", lambda msg: yayin.append(msg) or (0, 0))
    monkeypatch.setattr(sys, "argv", ["paper_takip.py", "--no-refresh"])
    P.main()
    return json.loads(defter.read_text()), cakisma, sahip, yayin, r


def test_kucuk_duzeltme_defteri_yazar_yalniz_sahibe_haber(tmp_path, monkeypatch):
    def oynat(t):
        t["kar"] = round(t["kar"] - 0.58, 2)
    yeni, cakisma, sahip, yayin, r = _kilit_kosusu(tmp_path, monkeypatch, oynat)
    assert yeni["son_bar"] == str(r["calendar"][-1].date()), "defter güncellenmeli"
    assert not cakisma.exists()
    assert len(sahip) == 1 and "düzelt" in sahip[0].lower()
    assert len(yayin) == 1 and "DEFTER" not in yayin[0], "abone raporuna defter notu girmez"


def test_buyuk_degisiklik_defteri_dondurur_yalniz_sahibe_uyari(tmp_path, monkeypatch):
    def oynat(t):
        t["cikis_fiyat"] = round(t["cikis_fiyat"] * 1.05, 2)
    yeni, cakisma, sahip, yayin, r = _kilit_kosusu(tmp_path, monkeypatch, oynat)
    assert yeni["son_bar"] == "2000-01-01", "defter donmalı"
    assert cakisma.exists()
    assert len(sahip) == 1 and "DEFTER" in sahip[0]
    assert len(yayin) == 1 and "DEFTER" not in yayin[0]
