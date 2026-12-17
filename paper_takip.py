#!/usr/bin/env python3
"""paper_takip.py — kâğıt takibi + günlük Telegram raporu.

TEK YÖNTEM: **Belge-5** (haftalık RSI günlük okunur, emir ertesi gün açılıştan,
+%100 kârda yarısı). Usta-5 ve belgeye-sadık sürüm takipten çıkarıldı.

BAŞLANGIÇ 2026-03-26, $10.000. Bu tarih keyfî değil: yöntemin backtestte
YAPTIĞI SON ALIM 2026-03-27 (dip) ve emir kuralı gereği kararı bir önceki
kapanışta verilir. Bu tarihten koşmak, yöntemi hiç durdurmadan koşturmakla
BİREBİR aynı işlemleri üretir. Her koşuda defter başlangıçtan BAŞTAN
hesaplanır; sonuç `~/.paper_belge5.json`'a yazılır.

NEDEN BAŞTAN HESAP: motor deterministik ve veriye bağlı. Artımlı durum
tutmak veri düzeltmelerinde sessiz kayma üretirdi. Bunun yerine geçmiş
KİLİTLİ: kapanmış bir işlem sonradan değişirse üzerine yazılmaz, rapora
UYARI olarak düşer ve `~/.paper_belge5_conflict.json`'a kaydedilir.

QULLA-21'E DOKUNMAZ. Ayrı defter, ayrı dosya, ayrı mesaj saati.
`~/.swing_paper*.json` bu dosyadan hiç okunmaz ve hiç yazılmaz.

Kullanım:
    python3 paper_takip.py                      # belge-5 · hesapla + gönder
    python3 paper_takip.py --dry-run            # yalnız ekrana bas
    python3 paper_takip.py --announce           # tanıtım mesajı (bir kez)
    python3 paper_takip.py --karne              # 1/2/5/10 yıllık grafikli karne
    python3 paper_takip.py --no-refresh         # veriyi yeniden indirme
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime

import pandas as pd
from pandas.tseries.holiday import (AbstractHolidayCalendar, GoodFriday, Holiday,
    USLaborDay, USMartinLutherKingJr, USMemorialDay, USPresidentsDay,
    USThanksgivingDay, nearest_workday, sunday_to_monday)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import belge_lab as B

# Kâğıt takibi, yöntemin EN SON AÇTIĞI pozisyonun karar gününden başlar.
# 2026-06-01'den başlatılmıştı; o tarihte yöntem ZATEN 2026-03-27'den beri
# $40,56 maliyetli bir dip pozisyonu taşıyordu. Nakitle 1 Haziran'da başlamak
# yöntemin hiç ödemediği $85,94'lük bir giriş uyduruyor ve aynı kuralların
# +%75 taşıdığı yerde −%17 gösteriyordu.
# 26 Mart = KARAR günü; emir kural gereği ertesi açılışta (27 Mart) dolar.
# Bu tarihten başlatmak kesintisiz koşuyla BİREBİR aynı işlemleri veriyor.
#
# 2026-11-16: kullanıcı 6 Kasım dip alımıyla GERÇEK işleme başladı; kâğıt takip
# o pozisyondan yeniden başlatıldı. 5 Kasım = karar günü, alım 6 Kasım açılışı.
# Sermaye gerçek hesaptaki ilk alım tutarı: $3.822,67.
# Eski defter (26 Mart başlangıçlı, $10.000) ~/.paper_belge5.json.bak.* içinde.
BASLANGIC = "2026-11-05"
SERMAYE = 3_822.67
# GERÇEK işlemler motordan AYRI tutulur (2026-11-16): kullanıcı farklı tutarlarla,
# farklı fiyattan alıp satabilir. Kâğıt defter saf "otomatik" kalır (açılış fiyatı
# + 5 bps); gerçek alış/satışlar panodan elle girilir ve ayrı eğri olarak çizilir.
# Gerçek işlemler Telegram raporuna GİRMEZ (rapor abonelere de gidiyor).
MANUEL_ILK = [{"tarih": "2026-11-06", "tur": "al", "fiyat": 52.61,
               "adet": 3822.67 / 52.61}]


def MANUEL_DOSYA():
    return os.path.expanduser("~/.paper_belge5_manuel.json")


def manuel_oku():
    """Elle girilmiş gerçek işlemler: [{tarih, tur: al|sat, fiyat, adet}], tarih sıralı."""
    try:
        with open(MANUEL_DOSYA(), encoding="utf-8") as fh:
            L = json.load(fh)
    except FileNotFoundError:
        L = [dict(x) for x in MANUEL_ILK]
    return sorted(L, key=lambda x: x["tarih"])       # kararlı: aynı günde giriş sırası


def _manuel_yaz(L):
    gecici = MANUEL_DOSYA() + ".tmp"
    with open(gecici, "w", encoding="utf-8") as fh:
        json.dump(L, fh, indent=1)
    os.replace(gecici, MANUEL_DOSYA())


def _manuel_dogrula(L):
    """Sıra boyunca eldeki adet eksiye düşmemeli."""
    adet = 0.0
    for x in L:
        adet += x["adet"] if x["tur"] == "al" else -x["adet"]
        if adet < -1e-6:
            raise ValueError(f"{x['tarih']} satışı eldeki adetten fazla")


def manuel_ekle(tarih, tur, fiyat, tutar=None, ref=None):
    """Gerçek bir alış/satış ekle. `tutar` dolar; satışta boşsa eldekinin TAMAMI.

    `ref`: o günün bilinen fiyatı (açılış ya da son kapanış) — yazım hatasına
    karşı ±%20 kaba kontrol. Bozuk girdi ValueError, dosyaya dokunulmaz."""
    try:
        gun = str(pd.Timestamp(str(tarih)).date())
    except Exception:
        raise ValueError("tarih YYYY-AA-GG olmalı")
    if gun != str(tarih) or gun <= BASLANGIC:
        raise ValueError(f"tarih YYYY-AA-GG biçiminde ve {BASLANGIC} sonrası olmalı")
    if tur not in ("al", "sat"):
        raise ValueError("işlem 'al' ya da 'sat' olmalı")
    try:
        f = float(fiyat)
        t = None if tutar in (None, "") else float(tutar)
    except (TypeError, ValueError):
        raise ValueError("fiyat ve tutar sayı olmalı")
    if not 0 < f < 1e5:
        raise ValueError("fiyat pozitif olmalı")
    if ref and abs(f / float(ref) - 1) > 0.20:
        raise ValueError(f"fiyat beklenen düzeyden (${float(ref):.2f}) %20'den "
                         f"fazla uzak — yazım hatası olabilir")
    L = manuel_oku()
    if t is None:
        if tur == "al":
            raise ValueError("alışta tutar ($) gerekli")
        adet = sum(x["adet"] if x["tur"] == "al" else -x["adet"]
                   for x in L if x["tarih"] <= gun)
        if adet <= 1e-6:
            raise ValueError("o tarihte satılacak pozisyon yok")
    else:
        if t <= 0:
            raise ValueError("tutar pozitif olmalı")
        adet = t / f
    L = sorted(L + [{"tarih": gun, "tur": tur, "fiyat": round(f, 4), "adet": adet}],
               key=lambda x: x["tarih"])
    _manuel_dogrula(L)
    _manuel_yaz(L)
    return L


def manuel_sil(i):
    """`manuel_oku()` sırasındaki i. işlemi sil."""
    L = manuel_oku()
    if not (isinstance(i, int) and 0 <= i < len(L)):
        raise ValueError("silinecek işlem bulunamadı")
    L = L[:i] + L[i + 1:]
    _manuel_dogrula(L)
    _manuel_yaz(L)
    return L


def manuel_hesap(islemler, kapanis, cal):
    """Gerçek işlemlerin eğrisi ve kâr/zararı.

    `seri`: cal'ın her günü için {date, pct, deger, adet}. pct = zaman ağırlıklı
    getiri: tutarlar farklı olsa da otomatik ve al-tut ile kıyaslanabilir
    (pozisyon yokken %0 işler, nakde faiz sayılmaz). `islemler`: her satışın
    ortalama maliyete göre kârı. Barı henüz gelmemiş günün işlemi tabloda ve
    özette görünür, eğriye barı gelince girer."""
    gunluk = {}
    for x in islemler:
        gunluk.setdefault(x["tarih"], []).append(x)
    # Zaman ağırlıklı getiri = pozisyon taşınırken fiyat oranlarının zinciri.
    # Değerleme noktaları: her işlemin kendi fiyatı ve her günün kapanışı; böylece
    # gün içinde eklenen para o günün önceki hareketini sulandırmaz.
    adet, cum, ref, seri = 0.0, 1.0, None, []
    for d in cal:
        k = float(kapanis.loc[d])
        for x in gunluk.get(str(d.date()), []):
            if adet > 1e-9 and ref:
                cum *= x["fiyat"] / ref
            adet += x["adet"] if x["tur"] == "al" else -x["adet"]
            adet = max(adet, 0.0)
            ref = x["fiyat"]
        if adet > 1e-9 and ref:
            cum *= k / ref
        ref = k
        seri.append({"date": str(d.date()), "pct": round((cum - 1) * 100, 4),
                     "deger": round(adet * k, 2), "adet": round(adet, 6)})

    adet = ort = gercek = 0.0
    tablo = []
    for i, x in enumerate(islemler):
        s = {"i": i, "tarih": x["tarih"], "tur": x["tur"], "fiyat": x["fiyat"],
             "adet": round(x["adet"], 6), "tutar": round(x["adet"] * x["fiyat"], 2),
             "kar": None, "kar_pct": None,
             "bekliyor": pd.Timestamp(x["tarih"]) > cal[-1]}
        if x["tur"] == "al":
            ort = (adet * ort + x["adet"] * x["fiyat"]) / (adet + x["adet"])
            adet += x["adet"]
        else:
            s["kar"] = round(x["adet"] * (x["fiyat"] - ort), 2)
            s["kar_pct"] = round((x["fiyat"] / ort - 1) * 100, 2) if ort else None
            gercek += s["kar"]
            adet = max(adet - x["adet"], 0.0)
        s["ort_maliyet"] = round(ort, 4)
        tablo.append(s)
    son_k = float(kapanis.loc[cal[-1]])
    acik = adet * (son_k - ort) if adet > 1e-6 else 0.0
    return {"seri": seri, "islemler": tablo,
            "ozet": {"adet": round(adet, 6), "ort_maliyet": round(ort, 4) if adet > 1e-6 else None,
                     "fiyat": round(son_k, 2), "deger": round(adet * son_k, 2),
                     "acik_kar": round(acik, 2),
                     "acik_pct": round((son_k / ort - 1) * 100, 2) if adet > 1e-6 else None,
                     "gercek_kar": round(gercek, 2), "toplam_kar": round(gercek + acik, 2),
                     "pct": seri[-1]["pct"] if seri else 0.0}}


def defter_yaz(r, m):
    """Canlı defteri motor çıktısıyla yaz (günlük koşu ve pano aynı biçim)."""
    json.dump({"guncelleme": datetime.now().isoformat(),
               "baslangic": BASLANGIC, "sermaye": SERMAYE,
               "son_bar": str(r["calendar"][-1].date()),
               "metrics": {k: (None if m.get(k) is None else float(m[k]))
                           for k in ("roi", "cagr", "maxdd", "son", "piyasada",
                                     "ort_pozisyon", "faiz", "maliyet", "dengeleme")},
               "trades": r["trades"], "acik": r["acik"]},
              open(DEFTER(), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
TG = "https://api.telegram.org/bot{tok}/{method}"

# Takip edilebilir yöntemler. `kw` motorun backtest çağrısına geçer.
YONTEMLER = {
    # TAKİP EDİLEN: Belge-5, haftalık RSI GÜNLÜK okumayla.
    # Belgenin kendi hâli Cuma kapanışını kullanır; kullanıcı günlük okuma
    # istedi. Ölçüm (2010-2026): 2/5/10 yılda belirgin daha iyi
    # (CAGR/DD 0,82→1,73 · 0,76→1,58 · 1,16→1,56) ama TAM dönemde biraz kötü
    # (0,85→0,81) ve çukur derinleşiyor (−%55,0 → −%63,0).
    # Bu sürüm ARTIK BELGEYE BİREBİR SADIK DEĞİLDİR; adı da öyle yazıyor.
    "belge": {
        "ad": "BELGE-5 · günlük RSI", "emoji": "🧾",
        "alt": "belgedeki yöntem, haftalık RSI her günün kapanışıyla",
        # Ayarlar AÇIK yazılır: motorun varsayılanına güvenmek, varsayılan
        # değişince takibi sessizce kaydırırdı.
        "kw": {"weekly_mode": "developing",   # haftalık RSI her günün kapanışıyla
               "dolum": "acilis",             # emir ERTESİ GÜN AÇILIŞTAN (belge)
               "half_gain": 100.0,            # kâr satışı eşiği — belgenin orijinali
               "half_frac": 0.50},            # yarısı satılır — belgenin orijinali
        "motor": "belge",
        "defter": "~/.paper_belge5.json",
        "koruma": False,                       # oynaklık hedeflemesi YOK
    },
}
SECILI = "belge"          # tek yöntem; --yontem uyumluluk için duruyor


def _y():
    return YONTEMLER[SECILI]


def _motor():
    """Tek yöntem var: Belge-5. Motor da tek."""
    return B


def DEFTER():
    return os.path.expanduser(_y()["defter"])


def CAKISMA():
    return os.path.expanduser(_y()["defter"].replace(".json", "_conflict.json"))


# ---------------------------------------------------------------- gizli
def _gizli(ad):
    v = os.environ.get(ad)
    if v:
        return v
    p = os.path.expanduser("~/.portfolio_keys.json")
    if os.path.exists(p):
        try:
            return json.load(open(p)).get(ad)
        except Exception:
            return None
    return None


def _tg_tek(tok, chat, metin):
    """Tek sohbete HTML mesaj. Hata olursa istisna atar (HTTPError dahil)."""
    veri = urllib.parse.urlencode({
        "chat_id": chat, "text": metin, "parse_mode": "HTML",
        "disable_web_page_preview": "true"}).encode()
    req = urllib.request.Request(TG.format(tok=tok, method="sendMessage"), data=veri)
    with urllib.request.urlopen(req, timeout=30) as r:
        out = json.load(r)
    if not out.get("ok"):
        raise RuntimeError(f"Telegram reddetti: {out}")
    return out


def tg_gonder(metin):
    """Telegram'a HTML modunda gönder (YALNIZ sahip sohbeti). ÇIPLAK '<' PARSE
    HATASI VERİR — tüm dinamik metin html.escape'ten geçmeli (bu tuzağa bir kez düşüldü)."""
    tok, chat = _gizli("TELEGRAM_BOT_TOKEN"), _gizli("TELEGRAM_CHAT_ID")
    if not (tok and chat):
        raise RuntimeError("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID yok")
    return _tg_tek(tok, chat, metin)


# ------------------------------------------------------------- aboneler
# Liste Qulla-21 döneminden kalan dosya (/abone ile dolar). 2026-11-05'te Qulla
# kapanınca yayın da durmuş, Belge-5 mesajı yalnız sahibe gidiyordu; 2026-11-11'de
# günlük mesaj bu listeye de yayılır oldu.
ABONE_DOSYA = lambda: os.path.expanduser("~/.swing_subscribers.json")


def aboneler():
    """Sahip dışındaki abone sohbet kimlikleri (sıra korunur)."""
    try:
        d = json.load(open(ABONE_DOSYA(), encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(d, dict):
        return []
    sahip = str(_gizli("TELEGRAM_CHAT_ID") or "")
    return [str(c) for c in d if str(c) != sahip]


def _abone_dusur(chat):
    try:
        d = json.load(open(ABONE_DOSYA(), encoding="utf-8"))
        if d.pop(str(chat), None) is not None:
            tmp = ABONE_DOSYA() + ".tmp"
            json.dump(d, open(tmp, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
            os.replace(tmp, ABONE_DOSYA())
    except Exception:
        pass


def tg_yayin(metin):
    """Sahibe + abonelere gönder. Sahip gönderimi başarısızsa istisna atar
    (eski davranış); abone hatası koşuyu DÜŞÜRMEZ, log'a yazılır. Botu
    engelleyen (403) abone listeden çıkarılır. Dönen: (giden, hata) abone sayıları."""
    tg_gonder(metin)
    tok = _gizli("TELEGRAM_BOT_TOKEN")
    giden = hata = 0
    for c in aboneler():
        try:
            _tg_tek(tok, c, metin)
            giden += 1
        except Exception as e:
            hata += 1
            kod = getattr(e, "code", None)
            _log(f"abone gönderimi BAŞARISIZ · chat {c} · {kod or type(e).__name__}")
            if kod == 403:
                _abone_dusur(c)
                _log(f"abone listeden çıkarıldı (botu engellemiş) · chat {c}")
    return giden, hata


# ---------------------------------------------------------------- veri
def veri_yukle(yenile=True):
    """Günlük tazelik: önbellek bugünden eskiyse yeniden indirilir.

    ÖNCE SİLME — YANA AL. 2026-09-16'da FMP kotası dolunca burası önbelleği
    silip indirmeye gitti, indirme patladı ve geriye hiçbir şey kalmadı;
    pano `{"error": "QQQ: fiyat verisi boş"}` döndü. Bayat bir bar, veri
    yokluğundan iyidir: indirme başarısızsa dünkü önbellek geri konur.
    """
    cache = B._cache_yolu()
    if not (yenile and os.path.exists(cache)):
        return B._data()
    if date.fromtimestamp(os.path.getmtime(cache)) >= date.today():
        return B._data()

    yedek = cache + ".yedek"
    os.replace(cache, yedek)
    B._DATA.clear()
    try:
        d = B._data()
    except Exception:
        os.replace(yedek, cache)          # tazeleme patladı → dünküyle devam
        B._DATA.clear()
        raise
    if os.path.exists(yedek):
        os.remove(yedek)
    return d


def kesit(d, tarih):
    """Veriyi `tarih` kapanışında kes: o gün bilinenden fazlası görünmesin.

    Geç rapor için. gunluk_mesaj/cikis_kriterleri fiyatı d'nin SON satırından
    okuyor; kesilmemiş d ile 9 Eylül raporu bugünün fiyatını yazardı.
    """
    t = pd.Timestamp(tarih)
    kes = lambda x: x[x.index <= t]
    return {k: ({a: kes(b) for a, b in v.items()} if isinstance(v, dict)
                else kes(v) if isinstance(v, (pd.Series, pd.DataFrame)) else v)
            for k, v in d.items()}


def _log(mesaj, bar=None):
    """Tarihli log satırı. 2026-10-15'e kadar log'da tarih yoktu; Eylül'de
    çöken iki gecenin hangi günler olduğu yalnız sıralamadan tahmin edilebildi."""
    ek = f" · bar {bar}" if bar else ""
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {mesaj}{ek}", flush=True)


# ------------------------------------------------- pano: veri sağlığı
class _NYSE(AbstractHolidayCalendar):
    """NYSE tam gün tatilleri (Columbus/Veterans açık, Good Friday kapalı)."""
    # Yılbaşı Cumartesiye düşerse NYSE 31 Aralık'ta KAPANMAZ (nearest_workday
    # 2027-12-31'i yanlışlıkla tatil sayıyordu) → yalnız Pazar→Pazartesi kayar.
    rules = [Holiday("Yılbaşı", month=1, day=1, observance=sunday_to_monday),
             USMartinLutherKingJr, USPresidentsDay, GoodFriday, USMemorialDay,
             Holiday("Juneteenth", month=6, day=19, start_date="2022-01-01",
                     observance=nearest_workday),
             Holiday("Bağımsızlık", month=7, day=4, observance=nearest_workday),
             USLaborDay, USThanksgivingDay,
             Holiday("Noel", month=12, day=25, observance=nearest_workday)]


def nyse_gunleri(bas, son):
    """[bas, son] aralığındaki NYSE işlem günleri — veriden BAĞIMSIZ takvim;
    eksik gün kontrolü verinin kendi takvimine bakarsa boşluğu göremez."""
    gunler = pd.bdate_range(bas, son)
    return gunler[~gunler.isin(_NYSE().holidays(bas, son))]


# ------------------------------------------------- borsa takvimi (tatil/yarım gün)
# Tek kaynak: cron koruması, Telegram mesajları ve pano BURADAN okur.
_TATIL_TR = {"Birthday of Martin Luther King, Jr.": "Martin Luther King Günü",
             "Washington's Birthday": "Başkanlar Günü", "Good Friday": "Kutsal Cuma",
             "Memorial Day": "Anma Günü", "Juneteenth": "Juneteenth",
             "Bağımsızlık": "Bağımsızlık Günü", "Labor Day": "İşçi Bayramı",
             "Thanksgiving Day": "Şükran Günü", "Noel": "Noel", "Yılbaşı": "Yılbaşı"}
_GUN_TR = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"]
_AY_TR = ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]
YARIM_KAPANIS = "13:00"           # NYSE erken kapanış saati (ET)


def _ts(g):
    return pd.Timestamp(g).normalize()


def tarih_tr(g, yil=False):
    """'Cum 27 Kas' (yil=True → 'Cum 27 Kas 2026')."""
    g = _ts(g)
    return f"{_GUN_TR[g.weekday()]} {g.day} {_AY_TR[g.month - 1]}" + (f" {g.year}" if yil else "")


def tatiller(bas, son):
    """{gün: Türkçe ad} — NYSE TAM GÜN kapalı günler."""
    h = _NYSE().holidays(_ts(bas), _ts(son), return_name=True)
    return {_ts(k): _TATIL_TR.get(v, v) for k, v in h.items() if _ts(k).weekday() < 5}


def yarim_gunler(bas, son):
    """{gün: neden} — NYSE 13:00 ET erken kapanış günleri.
    Kural: Şükran Günü ertesi Cuma · 3 Temmuz · 24 Aralık (hafta içi ve tatil değilse)."""
    bas, son = _ts(bas), _ts(son)
    tat = tatiller(bas - pd.Timedelta(days=7), son + pd.Timedelta(days=7))
    out = {}
    for y in range(bas.year, son.year + 1):
        aday = [(pd.Timestamp(y, 7, 3), "Bağımsızlık Günü arifesi"),
                (pd.Timestamp(y, 12, 24), "Noel arifesi")]
        sukran = [g for g, ad in tat.items() if g.year == y and ad == "Şükran Günü"]
        if sukran:
            aday.append((sukran[0] + pd.Timedelta(days=1), "Şükran Günü ertesi"))
        for g, ad in aday:
            if bas <= g <= son and g.weekday() < 5 and g not in tat:
                out[g] = ad
    return out


def islem_gunu_mu(g):
    g = _ts(g)
    return g.weekday() < 5 and g not in tatiller(g, g)


def sonraki_islem_gunu(g):
    """g'den SONRAKİ ilk işlem günü (g dahil değil)."""
    g = _ts(g) + pd.Timedelta(days=1)
    while not islem_gunu_mu(g):
        g += pd.Timedelta(days=1)
    return g


def onceki_islem_gunu(g):
    """g'den ÖNCEKİ son işlem günü (g dahil değil)."""
    g = _ts(g) - pd.Timedelta(days=1)
    while not islem_gunu_mu(g):
        g -= pd.Timedelta(days=1)
    return g


def simdi_et():
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("America/New_York"))


def gun_durumu(g):
    """{'tur': acik|yarim|tatil|haftasonu, 'ad': str|None, 'kapanis': 'HH:MM'|None}."""
    g = _ts(g)
    if g.weekday() >= 5:
        return {"tur": "haftasonu", "ad": None, "kapanis": None}
    t = tatiller(g, g)
    if g in t:
        return {"tur": "tatil", "ad": t[g], "kapanis": None}
    y = yarim_gunler(g, g)
    if g in y:
        return {"tur": "yarim", "ad": y[g], "kapanis": YARIM_KAPANIS}
    return {"tur": "acik", "ad": None, "kapanis": "16:00"}


def beklenen_bar(simdi=None):
    """Şu an itibarıyla kapanışı GELMİŞ olması gereken son işlem günü (ET).
    Kapanıştan sonra 15 dk pay bırakılır (veri kaynağı geç yazar)."""
    simdi = simdi or simdi_et()
    g = _ts(simdi.date())
    du = gun_durumu(g)
    if du["tur"] in ("acik", "yarim"):
        sa, dk = map(int, du["kapanis"].split(":"))
        if (simdi.hour, simdi.minute) >= (sa, dk + 15):
            return g
    return onceki_islem_gunu(g)


def piyasa_takvimi(son_bar, simdi=None, ufuk=45):
    """Pano + Telegram için takvim özeti.

    son_bar: defterin son kapanışı. Dönen: bugünün (ET) durumu, son bardan
    sonraki işlem günü (emrin dolacağı açılış), aradaki kapalı günler ve
    önümüzdeki `ufuk` gündeki tatil / yarım günler."""
    simdi = simdi or simdi_et()
    sb = _ts(son_bar)
    bugun = _ts(simdi.date())
    sonraki = sonraki_islem_gunu(sb)
    tat = tatiller(sb, max(sonraki, bugun) + pd.Timedelta(days=ufuk))
    yar = yarim_gunler(sb, max(sonraki, bugun) + pd.Timedelta(days=ufuk))
    arada = [{"tarih": str(g.date()), "etiket": tarih_tr(g), "ad": ad}
             for g, ad in sorted(tat.items()) if sb < g < sonraki]
    yaklasan = sorted(
        [{"tarih": str(g.date()), "etiket": tarih_tr(g), "ad": ad, "tur": "tatil"}
         for g, ad in tat.items() if g >= min(bugun, sb + pd.Timedelta(days=1))]
        + [{"tarih": str(g.date()), "etiket": tarih_tr(g), "ad": ad, "tur": "yarim",
            "kapanis": YARIM_KAPANIS}
           for g, ad in yar.items() if g >= min(bugun, sb + pd.Timedelta(days=1))],
        key=lambda x: x["tarih"])
    sd = gun_durumu(sonraki)
    return {"bugun": {"tarih": str(bugun.date()), "etiket": tarih_tr(bugun),
                      "saat_et": simdi.strftime("%H:%M"), **gun_durumu(bugun)},
            "son_bar": str(sb.date()),
            "sonraki_islem": {"tarih": str(sonraki.date()), "etiket": tarih_tr(sonraki),
                              "yarim": sd["tur"] == "yarim", "ad": sd["ad"]},
            "rapor": {"tarih": str((sonraki + pd.Timedelta(days=1)).date()),
                      "etiket": tarih_tr(sonraki + pd.Timedelta(days=1))},
            "arada_kapali": arada, "yaklasan": yaklasan,
            "beklenen_bar": str(beklenen_bar(simdi).date())}


def takvim_satirlari(tk, gun=7):
    """Telegram: önümüzdeki `gun` gündeki tatil / yarım günler (yoksa boş liste)."""
    sb = _ts(tk["son_bar"])
    sinir = sb + pd.Timedelta(days=gun)
    L = []
    for x in tk["yaklasan"]:
        if _ts(x["tarih"]) <= sb:          # raporlanan gün "yaklaşan" değil (başlıkta yazar)
            continue
        if _ts(x["tarih"]) > sinir:
            break
        if x["tur"] == "tatil":
            L.append(f"   🏖️ {_e(x['etiket'])} — NYSE <b>KAPALI</b> ({_e(x['ad'])})")
        else:
            L.append(f"   ⏰ {_e(x['etiket'])} — <b>yarım gün</b>, {x['kapanis']} ET kapanış ({_e(x['ad'])})")
    if L:
        si = tk["sonraki_islem"]
        L.insert(0, "📅 <b>PİYASA TAKVİMİ</b>")
        L.append(f"   sonraki işlem günü: <b>{_e(si['etiket'])}</b>"
                 + (" · yarım gün" if si["yarim"] else "")
                 + f" · rapor {_e(tk['rapor']['etiket'])} 00:30")
    return L


def veri_sagligi(r, d, reg, bas):
    """Defterin günleri borsa takvimiyle tam mı + serilerin son gözlemleri."""
    eq = r["equity"].dropna()
    eq = eq[eq.index >= pd.Timestamp(bas)]
    bek = nyse_gunleri(bas, eq.index[-1] if len(eq) else bas)
    seriler = []
    for ad in ("qqq", "tqqq"):
        seriler.append({"ad": ad.upper(), "tur": "fiyat", "son": str(d[ad].index[-1].date())})
    for grup, tur in (("fiyat", "fiyat"), ("fred", "FRED")):
        for ad, v in d.get(grup, {}).items():
            v = v.dropna()
            seriler.append({"ad": ad, "tur": tur,
                            "son": str(v.index[-1].date()) if len(v) else None})
    hesap = None
    if reg is not None:
        w = reg[reg.index >= pd.Timestamp(bas)]["hesaplanabilir"]
        hesap = {str(int(k)): int(n) for k, n in w.value_counts().items()}
    return {"kaynak": d.get("kaynak"), "beklenen": len(bek), "defterde": len(eq),
            "eksik": [str(x.date()) for x in bek.difference(eq.index)],
            "fazla": [str(x.date()) for x in eq.index.difference(bek)],
            "seriler": seriler, "hesaplanabilir": hesap}


_LOG_SATIR = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\] (.*)$")


def rapor_durumu(log, gunler):
    """Tarihli log'dan hangi günün raporu gitti, hangisi kaçtı.

    İzleme, tarihli log'daki İLK CRON raporuyla başlar: öncesi tarihsizdi,
    hakkında bir şey söylenemez. Geç rapor (--tarih) izlemeyi başlatmaz ama
    gönderilmiş sayılır. Son işlem günü henüz raporlanmadıysa 'bekleyen'dir
    (rapor ertesi gece 00:30'da gider) — kaçan değil.
    """
    olaylar, gonderilen, gec, izleme = [], set(), set(), None
    son_args, son_zaman = "", None
    for satir in log.splitlines():
        m = _LOG_SATIR.match(satir)
        if m:
            son_zaman, metin = m.group(1), m.group(2)
            olaylar.append({"zaman": son_zaman, "satir": metin})
            if metin.startswith("başladı:"):
                son_args = metin
            b = re.search(r"· bar (\d{4}-\d{2}-\d{2})$", metin)
            if metin.startswith("gönderildi") and b:
                gonderilen.add(b.group(1))
                if "--tarih" in son_args:
                    gec.add(b.group(1))
                elif izleme is None:
                    izleme = b.group(1)
        elif son_zaman and (satir.startswith("Traceback") or "Error" in satir
                            or satir.startswith("UYARI")):
            olaylar.append({"zaman": son_zaman, "satir": satir.strip()})
    tum = [str(x.date()) for x in gunler]
    bekleyen = (tum[-1] if izleme and tum and tum[-1] not in gonderilen else None)
    kacan = ([g for g in tum if g >= izleme and g not in gonderilen and g != bekleyen]
             if izleme else [])
    return {"izleme_baslangic": izleme, "gonderilen": sorted(gonderilen),
            "gec": sorted(gec), "kacan": kacan, "bekleyen": bekleyen,
            "olaylar": olaylar[-20:]}


def kos(bitis=None, yenile=True, bas=None):
    """Seçili yöntemi BASLANGIC'tan bugüne (ya da `bitis`e) koştur."""
    d = veri_yukle(yenile)
    if bitis:
        d = kesit(d, bitis)
    reg = B.regime_score(d, d["qqq"].index)     # skor her iki yöntemde de aynı
    son = bitis or str(d["tqqq"].index[-1].date())
    mot = _motor()
    nakit = d["nakit"]
    if not bas and nakit is not None:
        # Para gerçek hesaba ALIM günü girdi: karar gününden alım açılışına
        # kadarki bir gecelik bono faizi uydurma olurdu (sermaye sent sent tutsun).
        nakit = nakit.copy()
        nakit[nakit.index <= pd.Timestamp(BASLANGIC)] = 0.0
    r = mot.backtest(d["qqq"], d["tqqq"], reg["score"], nakit,
                     start=bas or BASLANGIC, end=son, capital=SERMAYE, **_y()["kw"])
    m = mot.stats(r["equity"], r["trades"], r["acik"], r["exposure"], SERMAYE, r)
    return d, reg, r, m


# ------------------------------------------------------- defter kilidi
def defter_oku():
    if os.path.exists(DEFTER()):
        try:
            return json.load(open(DEFTER(), encoding="utf-8"))
        except Exception:
            return None
    return None


def kilit_kontrol(eski, yeni_trades):
    """Kapanmış işlemler değişmiş mi? Değiştiyse ÜZERİNE YAZMA, uyar."""
    if not eski or "trades" not in eski:
        return []
    a = {(t["giris"], t["cikis"], t["pay"]): t for t in eski["trades"]}
    b = {(t["giris"], t["cikis"], t["pay"]): t for t in yeni_trades}
    sorun = []
    for k, t in a.items():
        if k not in b:
            sorun.append({"tip": "kayboldu", "islem": t})
        else:
            for alan in ("giris_fiyat", "cikis_fiyat", "kar", "getiri_pct"):
                if abs(float(t[alan]) - float(b[k][alan])) > 0.011:
                    sorun.append({"tip": "değişti", "alan": alan,
                                  "eski": t[alan], "yeni": b[k][alan], "islem": k})
    return sorun


# Kuruş düzeltmesi toleransı. Yahoo kapanmış işlemlerin fiyatlarını sonradan
# kuruş düzeyinde düzeltebiliyor (2026-11-05: 60,275→60,28 · 2026-12-17:
# 55,382→55,39, kâr 189,00→189,58); kilit bunlarda defteri bir ay sessizce
# dondurdu. Bu sınırın altı otomatik düzeltilir, üstü (ve kaybolan işlem)
# yine dondurur. İkisinde de YALNIZ sahibe Telegram gider.
KILIT_FIYAT_TOL = 0.001     # fiyatta göreli %0,1
KILIT_GETIRI_TOL = 0.1      # getiride 0,1 puan
KILIT_KAR_TOL = 0.001       # kârda sermayenin %0,1'i (en az $1)


def kilit_ayir(sorun):
    """kilit_kontrol çıktısını (küçük=kuruş düzeltmesi, büyük=gerçek değişiklik) ayırır."""
    kucuk, buyuk = [], []
    for s in sorun or []:
        if s["tip"] != "değişti":
            buyuk.append(s)
            continue
        e, y = float(s["eski"]), float(s["yeni"])
        if s["alan"] in ("giris_fiyat", "cikis_fiyat"):
            ok = abs(y - e) <= KILIT_FIYAT_TOL * abs(e)
        elif s["alan"] == "getiri_pct":
            ok = abs(y - e) <= KILIT_GETIRI_TOL
        else:                                   # kar
            ok = abs(y - e) <= max(1.0, KILIT_KAR_TOL * SERMAYE)
        (kucuk if ok else buyuk).append(s)
    return kucuk, buyuk


def kilit_mesaji(kucuk, buyuk, bar):
    """Sahibe giden defter bildirimi (abonelere GİTMEZ)."""
    def satir(s):
        if s["tip"] == "kayboldu":
            t = s["islem"]
            return f"• {_e(t['giris'])} → {_e(t['cikis'])}: işlem KAYBOLDU"
        g, c, _ = s["islem"]
        return f"• {_e(g)} → {_e(c)} · {_e(s['alan'])}: {s['eski']} → {s['yeni']}"
    if buyuk:
        return ("⚠️ <b>DEFTER DONDURULDU</b> (bar " + _e(bar) + ")\n"
                "Kapanmış işlemler toleransın üstünde değişti; defter yazılmadı. "
                "Pano ve rapor motordan hesaplandığı için doğru, yalnız kayıtlı "
                "defter bayat kalır. Elle kontrol gerekli.\n"
                + "\n".join(satir(s) for s in buyuk + kucuk)
                + f"\nAyrıntı: {_e(CAKISMA())}")
    return ("🔧 <b>DEFTER OTOMATİK DÜZELTİLDİ</b> (bar " + _e(bar) + ")\n"
            "Veri kaynağı kapanmış işlemde kuruş düzeltmesi yaptı; defter yeni "
            "değerlerle yazıldı.\n" + "\n".join(satir(s) for s in kucuk))


# ---------------------------------------------------------------- mesaj
AYLAR = ("Oca", "Şub", "Mar", "Nis", "May", "Haz",
         "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara")


def _bas_kisa():
    """BASLANGIC'ı mesajda göstermek için: '26 Mar 2026'.

    Elle yazılan tarih metni başlangıç değişince yalan söylerdi.
    """
    t = pd.Timestamp(BASLANGIC)
    return f"{t.day} {AYLAR[t.month - 1]} {t.year}"


def _e(x):
    return html.escape(str(x), quote=False)


def _p(x, d=1):
    """İşaretli yüzde. Eksi için U+2212 (gerçek eksi işareti)."""
    if x is None:
        return "—"
    return ("+" if x >= 0 else "−") + f"{abs(x):.{d}f}"


# Gösterim aralıkları. Karar eşiği DEĞİLDİR, yalnız eksenin nereden nereye
# çizileceğini söyler; dışına taşan değer okla gösterilir.
EMA_EKSEN = 5.0                # QQQ'nun EMA200'e göre ±%
RSI_EKSEN = (30.0, 60.0)       # 40 dip, 45 çıkış, 50 giriş eşiği sığsın diye
KAR_EKSEN = (-40.0, 100.0)     # pozisyonun giriş fiyatına göre %


def cubuk(yuzde, n=10):
    """Telegram çubuğu. Taban alınır: dolu çubuk = sayaç gerçekten doldu."""
    dolu = int(max(0, min(100, yuzde)) * n // 100)
    return "█" * dolu + "░" * (n - dolu)


# Her kriter kendi doğasına uyan görselle gösterilir:
#   eksen    → eşiği olan ölçek (RSI, skor, EMA'ya uzaklık, kâr/zarar). Bar
#              kullanılmaz: farklı ölçekleri tek yüzdeye çevirmek uzaklığı
#              yanlış söyler, "%96" ile "%72" karşılaştırılamaz.
#   noktalar → sayılabilir faktörler (kaç yeşil var, kaç gerekir).
#   sayac    → gerçekten dolan şey (tutulan bar / 60). Bar yalnız burada.
def _eksen(deger, alt, ust, esikler, alt_etiket=None, ust_etiket=None):
    return {"tip": "eksen", "deger": round(float(deger), 2), "alt": alt, "ust": ust,
            "esikler": list(esikler),
            "alt_etiket": f"{alt:g}" if alt_etiket is None else alt_etiket,
            "ust_etiket": f"{ust:g}" if ust_etiket is None else ust_etiket}


def _ema_ekseni(qq, ema):
    return _eksen(100 * (qq / ema - 1), -EMA_EKSEN, EMA_EKSEN, [0.0],
                  f"−%{EMA_EKSEN:g}", f"+%{EMA_EKSEN:g}")


def gorsel_metni(g, n=15):
    """Görseli Telegram satırına çevirir. ┃ eşik · ● bugün · ◀▶ ölçek dışında."""
    if g["tip"] == "noktalar":
        return "".join("🟢" if v == 1 else ("🔴" if v == 0 else "⚪")
                       for v in g["durumlar"])
    if g["tip"] == "sayac":
        return (f"<code>{cubuk(100 * g['deger'] / g['toplam'])} "
                f"{g['deger']}/{g['toplam']} {_e(g['birim'])}</code>")
    alt, ust = g["alt"], g["ust"]

    def yer(v):
        return max(0, min(n - 1, round((v - alt) / (ust - alt) * (n - 1))))

    cizgi = ["─"] * n
    for e in g["esikler"]:
        cizgi[yer(e)] = "┃"
    v = g["deger"]
    cizgi[yer(v)] = "◀" if v < alt else ("▶" if v > ust else "●")
    return f"<code>{_e(g['alt_etiket'])} {''.join(cizgi)} {_e(g['ust_etiket'])}</code>"


def _cikis_uzakligi(k, giris, tutulan):
    """Çıkış kuralının kalan uzaklığı ve görseli."""
    if not k["aktif"]:
        g = None
        if "bar" in k["ad"]:
            g = {"tip": "sayac", "deger": int(tutulan), "toplam": B.RECOVERY_DAYS,
                 "birim": "bar"}
        return {"kalan": "uyuyor", "gorsel": g}
    simdi, esik = float(k["simdi"]), float(k["esik"])
    if k["tur"] == "skor":
        g, kalan = _eksen(simdi, 0, 100, [esik], "0", "100"), f"{simdi - esik:.0f} puan"
    elif k["tur"] == "rsi":
        g, kalan = _eksen(simdi, *RSI_EKSEN, [esik]), f"{simdi - esik:.1f} puan"
    elif k["tur"] == "qqq":
        g, kalan = _ema_ekseni(simdi, esik), f"−%{float(k['mesafe']):.1f}"
    else:
        g = _eksen(100 * (simdi / giris - 1), *KAR_EKSEN, [100 * (esik / giris - 1)],
                   f"−%{-KAR_EKSEN[0]:g}", f"+%{KAR_EKSEN[1]:g}")
        kalan = f"−%{float(k['mesafe']):.1f}"
    return {"kalan": "tetiklendi" if simdi < esik else kalan, "gorsel": g}


def rsi_qqq_esigi(qc, hedef, n_iter=40):
    """Sonraki kapanışta haftalık RSI'ı `hedef`e getiren QQQ seviyesi.

    Gelişen hafta okumasında RSI o günkü kapanışla değiştiği için eşik fiyata
    çevrilebilir. Sonraki işlem günü varsayımsal bar olarak eklenip ikiye
    bölme ile aranır (RSI fiyatla tekdüze artar). Ulaşılamıyorsa None."""
    qc = qc.dropna()
    t = qc.index[-1] + pd.offsets.BDay(1)

    def rsi(x):
        s = pd.concat([qc, pd.Series([x], index=[t])])
        return float(B.weekly_rsi_daily(s, B.WRSI_LEN, "developing").iloc[-1])

    son = float(qc.iloc[-1])
    alt, ust = son * 0.5, son * 1.5
    if not rsi(alt) <= hedef <= rsi(ust):
        return None
    for _ in range(n_iter):
        orta = (alt + ust) / 2
        if rsi(orta) < hedef:
            alt = orta
        else:
            ust = orta
    return (alt + ust) / 2


def _gereken_yesil(reg, cal, hedef):
    """Skorun SONRAKİ kapanışta `hedef`e ulaşması için kaç yeşil faktör lazım.

    Skor son 5 günün ortalaması: pencereden düşen gün bilindiği için gereken
    ham değer hesaplanır. Yeşil sayısı faktör sayısını aşıyorsa None."""
    g = reg.reindex(cal)
    n = int(g["hesaplanabilir"].iloc[-1])
    kalan_gun = g["ham"].iloc[-(B.SMOOTH_DAYS - 1):].sum()
    gereken_ham = hedef * B.SMOOTH_DAYS - float(kalan_gun)
    yesil = max(0, -(-gereken_ham * n // 100))
    return int(yesil) if yesil <= n else None


def _bugun_faktorler(reg, cal):
    """Son kapanışın faktörleri, yeşiller başta: 1 yeşil · 0 kırmızı · None yok."""
    satir = reg.reindex(cal).iloc[-1]
    v = [None if pd.isna(satir[k]) else int(satir[k]) for k in B.FAKTORLER]
    return sorted(v, key=lambda x: {1: 0, 0: 1, None: 2}[x])


def giris_kriterleri(d, reg, r):
    """Nakitteyken iki giriş yolunun şartları + bugünkü uzaklıkları.

    Şartlar belge_lab.backtest'in alım bloğunun BİREBİR karşılığıdır, eşikler
    modülden okunur. Alım için bir gruptaki bütün şartlar aynı kapanışta
    sağlanmalı; bu yüzden grup tek yüzdeye indirgenmez, tek tek işaretlenir."""
    # Pozisyon açıkken gizli; ama çıkış emri bekliyorsa "kapanınca yeniden alım
    # için ne lazım" sorusu o gün sorulur — önizleme olarak verilir.
    cikis_bekliyor = any(e["tur"] == "cikis" for e in (r.get("bekleyen") or []))
    if r["acik"] and not cikis_bekliyor:
        return None
    cal = r["calendar"]
    son = cal[-1]
    qc = d["qqq"]["close"].loc[:son]
    qq = float(qc.iloc[-1])
    ema = float(r["ema"].loc[son])
    skor = float(r["score"].loc[son])
    rsi = float(r["wrsi"].loc[son])
    gelisen = _y()["kw"].get("weekly_mode") == "developing"
    bugun = _bugun_faktorler(reg, cal)

    def fiyat_notu(hedef, isaret):
        seviye = rsi_qqq_esigi(qc, hedef) if gelisen else None
        if seviye is None:
            return None, ""
        fark = 100 * (seviye / qq - 1)
        return round(seviye, 2), (f" · QQQ {isaret} {seviye:.2f} "
                                  f"({'+' if fark >= 0 else '−'}%{abs(fark):.1f})")

    def skor_sarti(esik):
        ok = skor >= esik
        y = None if ok else _gereken_yesil(reg, cal, esik)
        k = {"ad": f"rejim skoru ≥ %{esik:.0f}", "tur": "skor", "ok": ok,
             "simdi": round(skor, 1), "esik": esik, "gereken_yesil": y,
             "gorsel": None if ok else {"tip": "noktalar", "durumlar": bugun,
                                        "gereken": y},
             "kalan": "sağlandı"}
        k["gereken"] = f"en az {esik:.0f}"
        k["cumle"] = "Sağlandı."
        if not ok:
            k["kalan"] = f"{esik - skor:.0f} puan · " + (
                f"bugün {bugun.count(1)} yeşil, sonraki kapanışta {y} gerekir"
                if y is not None else "sonraki kapanışa yetmez")
            n = len([b for b in bugun if b is not None])
            k["cumle"] = (
                f"Skor {esik - skor:.0f} puan eksik. Bugün {n} faktörden "
                f"{bugun.count(1)}'i yeşil; sonraki kapanışta en az {y}'i yeşil olursa "
                f"sağlanır." if y is not None else
                f"Skor {esik - skor:.0f} puan eksik. Skor 5 günün ortalaması olduğu "
                f"için sonraki kapanışta yetişemez; en erken birkaç gün sonra.")
        return k

    ust = qq > ema
    fark = 100 * (ema / qq - 1)
    ema_k = {"ad": f"QQQ > EMA{B.EMA_LEN}", "tur": "qqq", "ok": ust,
             "simdi": round(qq, 2), "esik": round(ema, 2),
             "gorsel": _ema_ekseni(qq, ema),
             "kalan": "sağlandı" if ust else f"+%{fark:.1f} ({ema:.2f})",
             "gereken": f"{ema:.2f} üstü",
             "cumle": "Sağlandı." if ust else
                      f"QQQ {ema:.2f} üstünde kapanmalı (şimdiki fiyattan +%{fark:.1f})."}


    def rsi_cumle(ok, sev, esik, yon):
        if ok:
            return "Sağlandı."
        if sev is None:
            return f"Haftalık RSI {esik:.0f} {yon} geçmeli."
        f = 100 * (sev / qq - 1)
        return (f"Bunun için QQQ sonraki kapanışta yaklaşık {sev:.2f} {yon} olmalı "
                f"(şimdiki fiyattan {'+' if f >= 0 else '−'}%{abs(f):.1f}).")

    # RSI ekseni iki eşiği birden gösterir: değer hangisine yakın, tek bakışta.
    rsi_g = _eksen(rsi, *RSI_EKSEN, [B.RSI_DIP, B.RSI_BUY])
    rsi_ok = rsi > B.RSI_BUY
    sev, notu = (None, "") if rsi_ok else fiyat_notu(B.RSI_BUY, "≥")
    rsi_k = {"ad": f"haftalık RSI > {B.RSI_BUY:.0f}", "tur": "rsi", "ok": rsi_ok,
             "simdi": round(rsi, 1), "esik": B.RSI_BUY, "qqq_esik": sev,
             "gorsel": rsi_g,
             "kalan": "sağlandı" if rsi_ok else f"{B.RSI_BUY - rsi:.1f} puan{notu}",
             "gereken": f"{B.RSI_BUY:.0f} üstü",
             "cumle": rsi_cumle(rsi_ok, sev, B.RSI_BUY, "üstünde")}

    dip_ok = rsi < B.RSI_DIP
    sev, notu = (None, "") if dip_ok else fiyat_notu(B.RSI_DIP, "≤")
    dip_k = {"ad": f"haftalık RSI < {B.RSI_DIP:.0f}", "tur": "rsi", "ok": dip_ok,
             "simdi": round(rsi, 1), "esik": B.RSI_DIP, "qqq_esik": sev,
             "gorsel": rsi_g,
             "kalan": "sağlandı" if dip_ok else f"{rsi - B.RSI_DIP:.1f} puan{notu}",
             "gereken": f"{B.RSI_DIP:.0f} altı",
             "cumle": rsi_cumle(dip_ok, sev, B.RSI_DIP, "altında")}

    def grup(kod, ad, kosullar):
        return {"kod": kod, "ad": ad, "kosullar": kosullar,
                "saglanan": sum(k["ok"] for k in kosullar), "toplam": len(kosullar),
                "sinyal": all(k["ok"] for k in kosullar)}

    return {"onizleme": bool(r["acik"]), "gruplar": [
        grup("normal", "Normal giriş", [skor_sarti(B.SCORE_BUY), ema_k, rsi_k]),
        grup("dip", "Dip girişi", [dip_k, skor_sarti(B.SCORE_DIP)]),
    ]}


def giris_bolumu(g):
    """Telegram: nakitteyken giriş şartlarına uzaklık."""
    baslik = ("🎯 <b>KAPANINCA YENİDEN ALIM İÇİN</b>" if g.get("onizleme")
              else "🎯 <b>YENİDEN ALIM İÇİN NE LAZIM</b>")
    L = [baslik, "<i>iki yoldan biri yeter; yolun bütün şartları aynı kapanışta "
                 "sağlanmalı · ┃ eşik · ● bugün</i>"]
    for x in g["gruplar"]:
        L.append("")
        isaret = "".join("✅" if k["ok"] else "❌" for k in x["kosullar"])
        L.append(f"<b>{_e(x['ad'])}</b> {isaret} {x['saglanan']}/{x['toplam']} şart")
        if x["sinyal"]:
            L.append("   ✅ <b>SİNYAL OLUŞTU</b> — sonraki açılışta alım")
        for k in x["kosullar"]:
            L.append(f"   {'✅' if k['ok'] else '❌'} {_e(k['ad'])} · şimdi {k['simdi']}")
            if k["gorsel"]:
                L.append("   " + gorsel_metni(k["gorsel"]))
            if not k["ok"]:
                L.append(f"   → {_e(k['cumle'])}")
    return "\n".join(L)


def tatil_mesaji(r, m, tk):
    """Tatil gecesi: aynı raporu ikinci kez göndermek yerine kısa bildirim."""
    y = _y()
    b, si = tk["bugun"], tk["sonraki_islem"]
    L = [f"🏖️ <b>{y['ad']} · PİYASA KAPALI</b>",
         f"<i>{_e(tarih_tr(b['tarih'], yil=True))} — NYSE tatil: {_e(b['ad'])}</i>", "",
         "Bugün işlem yok, yeni kapanış yok; <b>kâğıt defter değişmedi</b>.",
         f"Son kapanış: {_e(tarih_tr(tk['son_bar']))} · portföy "
         + f"<b>${m['son']:,.0f}</b>".replace(",", "."), ""]
    emir = emir_bolumu(r)
    L.append(emir if emir else "🔕 bekleyen emir yok")
    L.append("")
    L.append(f"📅 sonraki işlem günü: <b>{_e(si['etiket'])}</b>"
             + (f" · <b>yarım gün</b> ({YARIM_KAPANIS} ET kapanış)" if si["yarim"] else ""))
    L.append(f"   o günün raporu {_e(tk['rapor']['etiket'])} 00:30'da gelir")
    return "\n".join(L)


def emir_bolumu(r):
    """Telegram: son kapanışta verilen, sonraki açılışta dolacak emir.

    Motorun bekleyen emir listesinden okunur; şartlardan yeniden türetilmez,
    yoksa kâr kilidi gibi durumlarda motorla ayrışırdı. Emir yoksa boş döner."""
    emirler = r.get("bekleyen") or []
    if any(e["tur"] == "cikis" for e in emirler):   # tam çıkış yarım satışı kapsar
        emirler = [e for e in emirler if e["tur"] == "cikis"]
    L = []
    for e in emirler:
        if e["tur"] == "al":
            nakit = (r.get("son_durum") or {}).get("nakit", 0.0)
            L.append(f"🔔 <b>SONRAKİ AÇILIŞTA ALIM</b> — {_e(e['neden'])} sinyali")
            L.append(f"   TQQQ · nakdin tamamı (${nakit:,.0f})".replace(",", "."))
        elif e["tur"] == "cikis":
            L.append("🔔 <b>SONRAKİ AÇILIŞTA SATIŞ</b> — pozisyonun tamamı")
            L.append(f"   neden: {_e(e['neden'])}")
        else:
            L.append(f"🔔 <b>SONRAKİ AÇILIŞTA KISMİ SATIŞ</b> — pozisyonun %{e['oran'] * 100:.0f}'i")
            L.append(f"   neden: {_e(e['neden'])}")
    if L and r.get("calendar") is None:
        L.append("   <i>dolum sonraki işlem günü açılış fiyatından</i>")
    elif L:
        tk = piyasa_takvimi(r["calendar"][-1])
        si = tk["sonraki_islem"]
        L.append(f"   <i>dolum {_e(si['etiket'])} açılış fiyatından</i>"
                 + (" <i>(yarım gün)</i>" if si["yarim"] else ""))
        for x in tk["arada_kapali"]:
            L.append(f"   <i>{_e(x['etiket'])} NYSE kapalı ({_e(x['ad'])}) — emir o güne kadar bekler</i>")
    return "\n".join(L)


def genc_dusus_metni(g):
    """"Genç düşüş" uyarısının düz metni: {simge, baslik, satirlar}; yoksa None.

    Pano ile Telegram AYNI metni buradan okur. Uyarı yalnız bilgidir —
    motor bu kuralı uygulamaz, emirler değişmez."""
    if not g or g["seviye"] == "yok":
        return None
    yas = (f"QQQ zirvesinden {g['zirve_yasi']} işlem günü geçti "
           f"(zirve {g['zirve_tarih']} · sınır {g['esik']} gün)")
    if g["seviye"] == "uyari":
        L = [f"bu düşüşte dip %30 stopu: {g['stop_sayisi']} kez · {yas}",
             "uzun süren düşüşlerde stop sonrası yeniden dip alımı geçmişte "
             "art arda stop yedirdi (2000-02, 2008)"]
        if g["stop_bekliyor"]:
            L.append("➜ stop sonraki açılışta dolacak; aday kural ardından yeni dip alımı YAPMAZDI")
        if g["alim_bekliyor"]:
            L.append("➜ sıradaki dip ALIMINI aday kural YAPMAZDI")
        if g["acik_kural_disi"]:
            L.append("➜ açık dip pozisyonunu aday kural AÇMAZDI")
        L.append("aday kural: QQQ EMA200 üstünde kapanana dek dip alımı yok (normal alım serbest)")
        return {"simge": "⚠️", "baslik": "GENÇ DÜŞÜŞ UYARISI", "satirlar": L}
    if g["seviye"] == "on_uyari":
        return {"simge": "ℹ️", "baslik": "Genç düşüş notu",
                "satirlar": [yas, "açık dip pozisyonu %30 stop olursa aday kural "
                                  "yeniden dip alımı önermez"]}
    return {"simge": "ℹ️", "baslik": "Genç düşüş notu",
            "satirlar": [f"bu düşüşte dip %30 stopu: {g['stop_sayisi']} kez · {yas}",
                         "düşüş genç: aday kural yeniden dip alımına izin verir (2020 tipi)"]}


def genc_dusus_bolumu(g):
    """Telegram: "genç düşüş" uyarısı. Söylenecek bir şey yoksa boş döner."""
    m = genc_dusus_metni(g)
    if not m:
        return ""
    L = [f"{m['simge']} <b>{_e(m['baslik'])}</b> <i>(yalnız bilgi · motor uygulamaz)</i>"]
    L += [f"   {_e(s)}" for s in m["satirlar"]]
    return "\n".join(L)


def genc_dusus_satiri(g):
    """Telegram: uyarı YOKKEN de görünen tek satırlık durum (kural unutulmasın)."""
    if not g:
        return ""
    return (f"🧭 <b>Genç düşüş uyarısı</b>: yok · QQQ zirvesinden {g['zirve_yasi']} "
            f"işlem günü (sınır {g['esik']}) <i>· yalnız bilgi</i>")


def genc_duyuru_mesaji(d, reg, r, m):
    """Tek seferlik duyuru: abonelik yayını geri geldi + genç düşüş uyarısı eklendi."""
    g = B.genc_dusus_durumu(r, d["qqq"]["close"])
    L = ["📣 <b>BELGE-5 · DUYURU</b>", "",
         "<b>1) Günlük mesaj artık abonelere de geliyor</b>",
         "Qulla-21 kapanınca abonelik yayını da durmuştu; 00:30 raporu yalnız tek "
         "sohbete gidiyordu. Düzeltildi: aboneler her işlem günü <b>00:30</b> "
         "raporunu alır. Çıkmak için /iptal, yeniden girmek için /abone.", "",
         "<b>2) Yeni bölüm: ⚠️ Genç düşüş uyarısı</b> <i>(yalnız bilgi)</i>",
         f"Dip alımı %30 zararla stop olduysa, yeni dip alımı geçmişte yalnız düşüş "
         f"<b>gençken</b> işe yaradı: QQQ son bir yılın zirvesinden en fazla "
         f"{g['esik']} işlem günü uzaktaysa (Mart 2020 tipi). Düşüş yaşlandıysa "
         "(2000-02 ve 2008 tipi) yeniden alım art arda stop yedirdi.",
         "Bu bir <b>uyarıdır</b>: motor bu kuralı uygulamaz, emirler değişmez. "
         "Gerçek TQQQ döneminde (2010-26) sonucu değiştirmedi; 2008 ve 2000-02 "
         "sonuçları sentetik veriyle hesaplandı.", "",
         "<b>Bugün</b>"]
    bolum = genc_dusus_bolumu(g) or genc_dusus_satiri(g)
    L.append(bolum)
    L += ["", "Anlık durum: /belge · kurallar: /kriter"]
    return "\n".join(L)


def cikis_bolumu(ck):
    """Telegram: açık pozisyonun çıkış kurallarına uzaklık."""
    L = [f"🚪 <b>ÇIKIŞ KRİTERLERİ</b> <i>({_e(ck['tur'])} pozisyonu)</i>",
         "<i>┃ eşik · ● bugün</i>"]
    en = ck["en_yakin"]
    if en:
        varlik = en.get("varlik", "fiyat")
        L.append(f"   en yakın çıkış kuralı: <b>{_e(en['ad'])}</b> → " + (
            "<b>TETİKLENDİ</b> — sonraki açılışta satış" if en["mesafe"] <= 0
            else f"henüz tetiklenmedi; {varlik} <b>%{en['mesafe']:.1f}</b> daha "
                 f"düşerse tetiklenir"))
    for k in ck["kurallar"]:
        L.append(f"   {'' if k['aktif'] else '💤 '}{_e(k['ad'])} · kalan {_e(k['kalan'])}")
        if k.get("gorsel"):
            L.append("   " + gorsel_metni(k["gorsel"]))
    if ck["tp_kullanildi"]:
        L.append(f"   <i>+%{ck['tp_esik']:.0f} kâr satışı kullanıldı — kalan pay için "
                 f"İKİNCİ TP yok; çıkış yalnız yukarıdaki kurallarla.</i>")
    return "\n".join(L)


def _faktor_olcum(kod, ser):
    """Faktörün bugünkü ham ölçümü. Kuralın aynı serisinden okunur."""
    def ema_kiyas(ad, s, n):
        x, e = float(s.iloc[-1]), float(B._ema_seri(s, n).iloc[-1])
        f = 100 * (x / e - 1)
        return f"{ad} {x:.2f} · EMA{n} {e:.2f} ({'+' if f >= 0 else '−'}%{abs(f):.2f})"

    if kod == "kredi":
        return ema_kiyas("HYG", ser["HYG"], 200)
    if kod == "genislik":
        return ema_kiyas("QQQE", ser["QQQE"], 200)
    if kod == "dolar":
        return ema_kiyas("dolar", ser["DTWEXBGS"], 100)
    if kod == "reel":
        x = ser["DFII10"]
        ch = float(x.iloc[-1] - x.iloc[-21])
        return (f"reel faiz %{float(x.iloc[-1]):.2f} · 20 günde "
                f"{'+' if ch >= 0 else '−'}{abs(ch):.2f} puan")
    if kod == "likidite":
        net = ser["WALCL"] - ser["WTREGEN"] - ser["RRPONTSYD"] * B.RRP_MILYON
        ch = float(net.iloc[-1] - net.iloc[-21]) / 1000.0   # milyon → milyar $
        return (f"net likidite ${float(net.iloc[-1]) / 1e6:.2f} trilyon · 20 günde "
                f"{'+' if ch >= 0 else '−'}${abs(ch):.0f} milyar")
    return ""


def fred_yayin(kod, son_veri):
    """FRED faktörünün son gözlemi + yayın takvimi.

    Panoda "veri 11.11" eski veri sanılıyordu; oysa haftalık seriler doğası
    gereği geride. Sonraki yayın yaklaşık (tatilde kayar):
      likidite (WALCL/WTREGEN, H.4.1): çarşamba seviyesi perşembe çıkar → +8 gün
      dolar (DTWEXBGS, H.10): cumaya kadarki hafta pazartesi çıkar → sonraki pazartesi
      diğerleri günlük."""
    t = pd.Timestamp(son_veri)
    gg = lambda x: f"{x.day:02d}.{x.month:02d}"
    if kod == "likidite":
        sonraki = t + pd.Timedelta(days=8)
    elif kod == "dolar":
        a = t + pd.Timedelta(days=7)
        sonraki = a + pd.Timedelta(days=(7 - a.weekday()) % 7 or 7)
    else:
        return {"siklik": "günlük", "sonraki": None,
                "metin": f"FRED son yayın {gg(t)} · günlük"}
    return {"siklik": "haftalık", "sonraki": str(sonraki.date()),
            "metin": f"FRED son yayın {gg(t)} · haftalık, sonraki ~{gg(sonraki)}"}


def skor_detayi(d, reg, r):
    """Rejim skorunun açılımı: faktörler × son 5 gün + sonraki kapanış senaryosu.

    Skor = her gün (yeşil / hesaplanabilir) → son 5 günün ortalaması. Tablo bu
    pencereyi olduğu gibi gösterir; hangi günün düşeceği de görünür olsun diye
    gün gün verilir."""
    cal = r["calendar"]
    g = reg.reindex(cal)
    n = B.SMOOTH_DAYS
    p = g.tail(n)
    takvim = d["qqq"].index
    faktorler = []
    for k, f in B.FAKTORLER.items():
        ser = {a: s.loc[:cal[-1]] for a, s in B.faktor_serileri(d, f, takvim).items()}
        son_veri = None
        if f.kaynak == "fred":
            son_veri = str(min(d["fred"][a].dropna().index[-1] for a in f.seriler).date())
        faktorler.append({
            "kod": k, "ad": f.ad.split("·")[0].strip(),
            "uzun": f.ad.split("·")[-1].strip(), "neden": B.NEDEN.get(k, ""),
            "kural": f.aciklama, "olcum": _faktor_olcum(k, ser), "son_veri": son_veri,
            "yayin": fred_yayin(k, son_veri) if son_veri else None,
            "gecmis": [None if pd.isna(v) else int(v) for v in p[k]]})
    toplam = int(g["hesaplanabilir"].iloc[-1])
    kalan = float(g["ham"].iloc[-(n - 1):].sum())
    return {"skor": round(float(r["score"].iloc[-1]), 1),
            "gunler": [str(t.date()) for t in p.index],
            "gunluk": [round(float(v), 0) for v in p["ham"]],
            "faktorler": faktorler, "toplam": toplam,
            "dusen": {"tarih": str(p.index[0].date()), "ham": round(float(p["ham"].iloc[0]), 0)},
            "senaryo": [{"yesil": y, "skor": round((kalan + 100.0 * y / toplam) / n, 1)}
                        for y in range(toplam + 1)],
            "esik_giris": B.SCORE_BUY}


def skor_bolumu(s):
    """Telegram: rejim skoru neyden oluşuyor."""
    a, b = s["gunler"][0], s["gunler"][-1]
    L = [f"🧮 <b>REJİM SKORU %{s['skor']:.0f}</b>",
         f"<i>Her gün yeşil faktör oranı, son {len(s['gunler'])} günün ortalaması. "
         f"Kutular soldan sağa {a[8:]}.{a[5:7]} → {b[8:]}.{b[5:7]}.</i>"]
    for f in s["faktorler"]:
        kutu = gorsel_metni({"tip": "noktalar", "durumlar": f["gecmis"]})
        L.append(f"{kutu} <b>{_e(f['ad'])}</b> {_e(f['uzun'])}")
        ek = f" <i>({f['yayin']['metin']})</i>" if f.get("yayin") else ""
        L.append(f"   {_e(f['olcum'])}{ek}")
    L.append("   günlük: " + " · ".join(f"%{v:.0f}" for v in s["gunluk"]))
    secili = [x for x in s["senaryo"] if x["yesil"] > 0]
    L.append("   sonraki kapanış: " + " · ".join(
        f"{x['yesil']} yeşil→%{x['skor']:.0f}" for x in secili))
    return "\n".join(L)


def cikis_kriterleri(d, r):
    """Açık pozisyonun çıkış kuralları + bugünkü mesafeleri.

    Kurallar belge_lab.backtest'teki çıkış bloğunun BİREBİR karşılığıdır;
    eşikler modülden okunur ki ekran ile motor ayrışmasın. Dip ve normal
    pozisyonun kuralları FARKLIDIR.

    Not: kâr satışı (+%100) pozisyon başına BİR KEZ'dir. Kullanıldıysa kalan
    pay için ikinci bir TP yoktur — çıkış yalnız bu kurallarla olur.
    """
    a = r["acik"]
    if not a:
        return None
    cal = r["calendar"]
    son = cal[-1]
    at = {t: i for i, t in enumerate(cal)}
    g = pd.Timestamp(a["giris"])
    if g not in at:
        return None
    tutulan = at[son] - at[g]
    giris = float(a["giris_fiyat"])
    px = float(d["tqqq"]["close"].loc[son])
    qq = float(d["qqq"]["close"].loc[son])
    ema = float(r["ema"].loc[son])
    skor = float(r["score"].loc[son])
    rsi = float(r["wrsi"].loc[son])

    def dus(hedef, simdi):
        """Bugünkü seviyeden eşiğe inmek için gereken düşüş (%)."""
        return None if not simdi else round(100 * (1 - hedef / simdi), 1)

    K = []
    if a["tur"] == "dip":
        # dip pozisyonu: QQQ bir kez EMA200 üstüne çıktıysa 4. kural uyanır
        qc, qe = d["qqq"]["close"], r["ema"]
        rearmed = any(float(qc.loc[t]) > float(qe.loc[t])
                      for t in cal[at[g]:]
                      if pd.notna(qe.loc[t]) and pd.notna(qc.loc[t]))
        K.append({"ad": f"rejim skoru < %{B.SCORE_DIP_EXIT:.0f}", "tur": "skor",
                  "esik": B.SCORE_DIP_EXIT, "simdi": round(skor, 1), "aktif": True,
                  "mesafe": None, "not_": f"{skor - B.SCORE_DIP_EXIT:.0f} puan düşmeli"})
        stop = giris * (1 - B.DIP_LOSS_STOP / 100.0)
        K.append({"ad": f"zarar > %{B.DIP_LOSS_STOP:.0f}", "tur": "tqqq",
                  "esik": round(stop, 2), "simdi": round(px, 2), "aktif": True,
                  "mesafe": dus(stop, px), "not_": "giriş fiyatının %30 altı"})
        aktif3 = tutulan >= B.RECOVERY_DAYS
        K.append({"ad": f"{B.RECOVERY_DAYS} bar toparlanma yok", "tur": "tqqq",
                  "esik": round(giris, 2), "simdi": round(px, 2), "aktif": aktif3,
                  "mesafe": dus(giris, px) if aktif3 else None,
                  "not_": (f"{tutulan} bar tutuldu — AKTİF: giriş fiyatının altına "
                          "kapanırsa çıkar") if aktif3
                         else f"{tutulan}/{B.RECOVERY_DAYS} bar — henüz uyanmadı"})
        K.append({"ad": f"QQQ < EMA{B.EMA_LEN}", "tur": "qqq",
                  "esik": round(ema, 2), "simdi": round(qq, 2), "aktif": bool(rearmed),
                  "mesafe": dus(ema, qq) if rearmed else None,
                  "not_": ("QQQ ortalamanın üstüne çıktı, kural uyandı"
                          if rearmed else "QQQ henüz ortalamanın üstüne çıkmadı — uyuyor")})
    else:
        K.append({"ad": f"rejim skoru < %{B.SCORE_EXIT:.0f}", "tur": "skor",
                  "esik": B.SCORE_EXIT, "simdi": round(skor, 1), "aktif": True,
                  "mesafe": None, "not_": f"{skor - B.SCORE_EXIT:.0f} puan düşmeli"})
        K.append({"ad": f"QQQ < EMA{B.EMA_LEN}", "tur": "qqq",
                  "esik": round(ema, 2), "simdi": round(qq, 2), "aktif": True,
                  "mesafe": dus(ema, qq), "not_": ""})
        K.append({"ad": f"haftalık RSI < {B.RSI_EXIT:.0f}", "tur": "rsi",
                  "esik": B.RSI_EXIT, "simdi": round(rsi, 1), "aktif": True,
                  "mesafe": None, "not_": f"{rsi - B.RSI_EXIT:.1f} puan düşmeli"})

    for k in K:
        k.update(_cikis_uzakligi(k, giris, tutulan))
    fiyatli = [k for k in K if k["aktif"] and k["mesafe"] is not None]
    en_yakin = min(fiyatli, key=lambda k: k["mesafe"]) if fiyatli else None
    tp_kullanildi = any(t["pay"] < 1.0 and t["giris"] == a["giris"] for t in r["trades"])
    return {"tur": a["tur"], "giris": a["giris"], "giris_fiyat": giris,
            "tutulan_bar": tutulan, "kurallar": K,
            "en_yakin": ({"ad": en_yakin["ad"], "mesafe": en_yakin["mesafe"],
                          "varlik": "QQQ" if en_yakin["tur"] == "qqq" else "TQQQ"}
                         if en_yakin else None),
            "tp_kullanildi": tp_kullanildi,
            "tp_esik": B.HALF_GAIN, "tp_oran": B.HALF_FRAC * 100}


def gunluk_kz(r):
    """Son işlem gününün kâr/zararı: son kapanış − bir önceki kapanış.

    TEK KAYNAK: Telegram mesajı da pano da bunu kullanır, ayrışamazlar.
    Tarih AÇIKÇA döner — son bar hafta sonuna denk gelirse "bugün" demek
    yanlış olurdu (ör. Pazartesi bakıldığında son bar Cuma'dır).
    """
    eq = r["equity"].dropna()
    if len(eq) < 2:
        return None
    son, onceki = float(eq.iloc[-1]), float(eq.iloc[-2])
    return {"tarih": str(eq.index[-1].date()),
            "onceki_tarih": str(eq.index[-2].date()),
            "tutar": son - onceki,
            "yuzde": ((son / onceki - 1) * 100) if onceki else None,
            "son": son, "onceki": onceki}


def gunluk_mesaj(d, reg, r, m):
    cal = r["calendar"]
    bugun = cal[-1]
    acik = r["acik"]
    tq = d["tqqq"]["close"]
    qc = d["qqq"]["close"]
    skor = float(r["score"].iloc[-1])
    rsi = float(r["wrsi"].iloc[-1])
    ema = float(r["ema"].iloc[-1])
    qq = float(qc.iloc[-1])
    px = float(tq.iloc[-1])

    # bugün bir şey oldu mu
    bugun_s = str(bugun.date())
    olaylar = [t for t in r["trades"] if t["cikis"] == bugun_s]
    girisler = [k for dd, k in r["marks"] if str(dd.date()) == bugun_s and k in ("normal", "dip")]

    L = []
    y = _y()
    L.append(f"{y['emoji']} <b>{y['ad']}</b>")
    L.append("<i>günlük kâğıt takibi</i>")
    _du = gun_durumu(bugun)
    L.append(f"<i>{_e(bugun.date())} kapanışı</i>"
             + (f" · ⏰ <b>yarım gün</b> ({YARIM_KAPANIS} ET, {_e(_du['ad'])})"
                if _du["tur"] == "yarim" else ""))
    L.append("")

    emir = emir_bolumu(r)
    if emir:
        L.append(emir)
        L.append("")

    tk_l = takvim_satirlari(piyasa_takvimi(bugun))
    if tk_l:
        L.extend(tk_l)
        L.append("")

    _g = B.genc_dusus_durumu(r, qc)
    genc = genc_dusus_bolumu(_g) or genc_dusus_satiri(_g)
    if genc:
        L.append(genc)
        L.append("")

    if acik:
        gun = (bugun - pd.Timestamp(acik["giris"])).days
        L.append(f"📈 <b>POZİSYONDA</b> — {_e(acik['tur'])} alım")
        L.append(f"   giriş {_e(acik['giris'])} @ ${acik['giris_fiyat']:.2f} · {gun} gün")
        L.append(f"   TQQQ ${px:.2f} → <b>{_p(acik['getiri_pct'])}%</b> (fiyat)")
        # ŞU ANKİ dağılım. Önce ort_pozisyon yazıyordu: o bir ORTALAMA'dır ve
        # yarım satıştan sonra "şu an ne kadarım piyasada" sorusunu yanıtlamaz.
        sd = r.get("son_durum")
        if sd:
            L.append(f"   şu an <b>%{sd['agirlik']*100:.0f} TQQQ</b> "
                     f"(${sd['hisse_degeri']:,.0f}) · "
                     f"%{(1-sd['agirlik'])*100:.0f} nakit (${sd['nakit']:,.0f})"
                     .replace(",", "."))
            _ac = r.get("acik") or {}
            if any(t["pay"] < 1.0 and t["giris"] == _ac.get("giris") for t in r["trades"]):
                L.append("   <i>yarısı +%100 kârda satıldı; kalan yarı taşınıyor</i>")
    else:
        L.append("💵 <b>NAKİTTE</b> — açık pozisyon yok")

    L.append("")
    L.append(f"💰 <b>PORTFÖY ${m['son']:,.0f}</b>".replace(",", "."))
    g = gunluk_kz(r)
    if g:
        ok = "🟢" if g["tutar"] >= 0 else "🔴"
        L.append(f"   {ok} <b>{_e(g['tarih'])} günü: "
                 f"{_p(g['yuzde'], 2)}%  ({'+' if g['tutar'] >= 0 else '−'}"
                 f"${abs(g['tutar']):,.0f})</b>".replace(",", "."))
    L.append(f"   {_bas_kisa()}'dan beri <b>{_p(m['roi'])}%</b> · "
             f"en derin çukur {_p(m['maxdd'])}%")
    t0 = float(tq[tq.index >= pd.Timestamp(BASLANGIC)].iloc[0])
    q0 = float(qc[qc.index >= pd.Timestamp(BASLANGIC)].iloc[0])
    L.append(f"   kıyas: TQQQ al-tut {_p(100*(px/t0-1))}% · QQQ {_p(100*(qq/q0-1))}%")

    L.append("")
    if olaylar or girisler:
        L.append("⚡ <b>BUGÜN İŞLEM</b>")
        for t in olaylar:
            tur = "yarım satış" if t["pay"] < 1 else "ÇIKIŞ"
            L.append(f"   {tur}: ${t['cikis_fiyat']:.2f} · {_p(t['getiri_pct'])}% · {_e(t['neden'])}")
        for k in girisler:
            L.append(f"   GİRİŞ ({_e(k)}): ${acik['giris_fiyat'] if acik else px:.2f}")
    else:
        L.append("😴 <b>BUGÜN İŞLEM YOK</b>")

    ck = cikis_kriterleri(d, r)
    gk = giris_kriterleri(d, reg, r)
    if ck or gk:
        L.append("")
        L.append(cikis_bolumu(ck) if ck else giris_bolumu(gk))
        if ck and gk:                        # çıkış emri bekliyor: sonrası da yazılır
            L.append("")
            L.append(giris_bolumu(gk))

    L.append("")
    L.append("🔎 <b>SİNYALLER</b>")
    okuma = ("her günün kapanışı" if _y()["kw"].get("weekly_mode") == "developing"
             else "Cuma kapanışı")
    L.append(f"   rejim skoru <b>%{skor:.0f}</b> — giriş ≥%50 · çıkış &lt;%30")
    L.append(f"   haftalık RSI <b>{rsi:.1f}</b> ({okuma}) — giriş &gt;50 · çıkış &lt;45 · dip &lt;40")
    yon = "üstünde ✅" if qq > ema else "ALTINDA ⚠️"
    L.append(f"   QQQ {qq:.2f} · EMA200 {ema:.2f} → {yon}")

    L.append("")
    L.append(skor_bolumu(skor_detayi(d, reg, r)))

    L.append("")
    # `dengeleme` yalnız oynaklık hedeflemesi olan motorda var
    dng = f" · {m['dengeleme']} dengeleme" if m.get("dengeleme") is not None else ""
    L.append(f"<i>{len(r['trades'])} kapanmış işlem{dng} · "
             f"faiz ${m.get('faiz', 0):,.0f} · maliyet ${m.get('maliyet', 0):,.0f}</i>".replace(",", "."))
    L.append("<i>Yatırım tavsiyesi değildir.</i>")
    return "\n".join(L)


def tanitim_mesaji(d, reg, r, m):
    """Yöntemi tanıtan tek seferlik mesaj (--announce)."""
    cal = r["calendar"]
    px = float(d["tqqq"]["close"].iloc[-1])
    acik = r["acik"]
    L = []
    L.append("🏆 <b>YENİ YÖNTEM: USTA-5</b>")
    L.append("")
    L.append("⚠️ <b>Bu, her akşam 22:45'te gelen Qulla-21 taraması DEĞİLDİR.</b>")
    L.append("Qulla-21 çok hisseli momentum sistemi; olduğu gibi devam ediyor, "
             "hiçbir şeyi değişmedi. Usta-5 <b>yeni ve ayrı</b> bir yöntem: "
             "tek enstrüman, farklı kurallar, farklı defter, farklı mesaj saati.")
    L.append("")
    L.append("━━━━━━━━━━━━━━━")
    L.append("📌 <b>NE YAPAR</b>")
    L.append("Sinyalleri <b>QQQ</b> üzerinden üretir, işlemi <b>TQQQ</b>'da (3× NASDAQ-100) yapar. "
             "Amacı yüksek getiri değil, <b>kötü dönemde içeride olmamak</b> — kaldıraçlı üründe "
             "hesabı silen şey budur.")
    L.append("")
    L.append("📌 <b>NASIL SEÇİLDİ</b>")
    L.append("Usta-5 yeni bir fikir değil. Daha önce kurulan beş yöntemin "
             "(Sarkaç-14 · Rejim-5 · Makro-5 · Deney-5 · Belge-5) parçaları <b>aynı motorda "
             "tek tek açılıp kapatılarak ölçüldü</b>, kazananlar birleştirildi.")
    L.append("Ölçüm (16,5 yıl, risk-ayarlı CAGR/DD ile):")
    L.append("• <b>dip alımı</b> → +0,33  (kapatınca 0,91'den 0,58'e düşüyor — en değerli parça)")
    L.append("• <b>rejim skoru</b> → +0,17  (beklenenden az; skorsuz taban zaten 0,74)")
    L.append("• <b>oynaklık hedefleme</b> → en derin çukuru −%61'den −%39'a indiriyor")
    L.append("• yarım satış ve haftalık RSI okuması → +0,02'şer")
    L.append("")
    L.append("📌 <b>KURALLARI</b>")
    L.append("• <b>Normal alım:</b> rejim skoru ≥%50 <b>VE</b> QQQ &gt; EMA200 <b>VE</b> haftalık RSI &gt;50")
    L.append("• <b>Dip alımı:</b> haftalık RSI &lt;40 <b>VE</b> skor ≥%20 (EMA200 şartı aranmaz)")
    L.append("• <b>Çıkış:</b> skor &lt;%30 <b>VEYA</b> QQQ &lt; EMA200 <b>VEYA</b> haftalık RSI &lt;45")
    L.append("• <b>Yarım satış:</b> %100 kâra ulaşınca yarısı satılır (pozisyon başına bir kez)")
    L.append("• <b>Çukur koruması:</b> pozisyon büyüklüğü TQQQ'nun oynaklığına bağlanır. "
             "Piyasa çalkantılıysa daha küçük, sakinse daha büyük girilir. "
             "<b>Alım-satım kuralları değişmez, yalnız miktar değişir.</b>")
    L.append("")
    L.append("📌 <b>REJİM SKORU — 5 gösterge</b>")
    for k, f in B.FAKTORLER.items():
        L.append(f"• {_e(f.ad)}: {_e(f.aciklama)}")
    L.append("Skor = yeşil gösterge ÷ hesaplanabilir gösterge, sonra 5 günün ortalaması.")
    L.append("")
    L.append("━━━━━━━━━━━━━━━")
    L.append("📊 <b>GEÇMİŞ TEST (2010-02-11 → 2026-08-21)</b>")
    L.append("Usta-5: yıllık <b>%38,2</b> · en derin çukur <b>−%38,7</b> · CAGR/DD <b>0,99</b>")
    L.append("QQQ al-tut: yıllık %18,4 · çukur −%35,6 · CAGR/DD 0,52")
    L.append("Yani QQQ'nun çukuruna yakın bir riskle onun iki katı yıllık getiri.")
    L.append("")
    L.append("🧾 <b>KÂĞIT TAKİBİ — 1 Haziran 2026'da başlatıldı</b>")
    L.append(f"Başlangıç $10.000 → bugün <b>${m['son']:,.0f}</b>  (<b>{_p(m['roi'])}%</b>)".replace(",", "."))
    t0 = float(d["tqqq"]["close"][d["tqqq"].index >= pd.Timestamp(BASLANGIC)].iloc[0])
    q0 = float(d["qqq"]["close"][d["qqq"].index >= pd.Timestamp(BASLANGIC)].iloc[0])
    qq = float(d["qqq"]["close"].iloc[-1])
    L.append(f"Aynı dönemde TQQQ al-tut <b>{_p(100*(px/t0-1))}%</b> · QQQ {_p(100*(qq/q0-1))}%")
    L.append("")
    L.append("<b>Dürüst olalım: başlangıç iyi değil, yöntem ekside.</b> Ama düşüşün "
             f"{_p(100*(px/t0-1))}% olduğu bir dönemde portföy {_p(m['roi'])}% ile kapandı — "
             "çukur koruması pozisyonu küçük tuttuğu için zarar yarıya indi. "
             "Zaten yöntemin iddiası da bu: kazandırmak değil, kötü dönemde az kaybetmek.")
    if acik:
        L.append(f"Şu an <b>pozisyonda</b> ({_e(acik['tur'])} alım, {_e(acik['giris'])} girişli).")
    else:
        L.append("Şu an <b>nakitte</b>.")
    L.append("")
    L.append("━━━━━━━━━━━━━━━")
    L.append("⏰ <b>BUNDAN SONRA</b>")
    L.append("Usta-5 için <b>her işlem günü 00:30</b>'da (ABD kapanışından 1,5 saat sonra, "
             "veri oturduktan sonra) ayrı bir günlük takip mesajı gelecek: pozisyon durumu, "
             "portföy, günün işlemi ve sinyal tablosu.")
    L.append("<b>22:45 Qulla-21 mesajı yerinde duruyor</b> — o ayrı sistem, ona dokunulmadı. "
             "İki mesajı karıştırma: 22:45 = Qulla-21 (çok hisse), 00:30 = Usta-5 (TQQQ).")
    L.append("")
    L.append("⚠️ <b>SINIRLAR</b> — gizlemiyoruz:")
    L.append("• Test 2010'da başlıyor (TQQQ daha eski değil); 2000 ve 2008 çöküşleri veride yok.")
    L.append("• Çok sayıda varyant denendi; gerçek beklenti test rakamlarının <b>altındadır</b>.")
    L.append("• 2010-2015 penceresinde yöntem QQQ al-tut'un altında kalıyor.")
    L.append("• Kaldıraçlı ETF'ler sermayenin tamamının kaybına yol açabilir.")
    L.append("")
    L.append("<i>Bu bir strateji tasarım ve test notudur, yatırım tavsiyesi değildir.</i>")
    return "\n".join(L)


def karne_mesaji(karne, d, reg, r_canli, m_canli):
    """Grafikle birlikte giden yorum. Yorum GRAFİĞE dayanır: her panelde
    hangi çizgi nerede, çukurlar ne — hepsi tablodan okunur."""
    k1, k2, k5, k10 = karne
    L = []
    L.append(f"{_y()['emoji']} <b>{_y()['ad']} · KARNE</b>")
    L.append("<i>$10.000 ne olurdu? — grafikteki dört panel</i>")
    L.append("")
    L.append("<code>vade    yöntem     QQQ     TQQQ</code>")
    for k in karne:
        L.append(f"<code>{k['ad']:6s} {k['m']['roi']:+7.0f}% {k['mq']['roi']:+7.0f}% {k['mt']['roi']:+7.0f}%</code>")
    L.append("")
    L.append("<b>EN DERİN ÇUKUR</b>")
    for k in karne:
        L.append(f"<code>{k['ad']:6s} {k['m']['maxdd']:7.1f}% {k['mq']['maxdd']:7.1f}% {k['mt']['maxdd']:7.1f}%</code>")
    L.append("")
    L.append("━━━━━━━━━━━━━━━")
    L.append("📖 <b>GRAFİK NE SÖYLÜYOR</b>")
    L.append("")
    L.append("<b>1) QQQ'yu her vadede geçiyor.</b> Sarı çizgi dört panelde de mavinin "
             f"üstünde bitiyor: 1 yılda {k1['m']['roi']:.0f}%'e karşı {k1['mq']['roi']:.0f}%, "
             f"10 yılda {k10['m']['roi']:.0f}%'e karşı {k10['mq']['roi']:.0f}% — "
             f"yaklaşık <b>{k10['m']['roi']/k10['mq']['roi']:.0f} katı</b>.")
    L.append("")
    L.append("<b>2) TQQQ'ya karşı vade belirleyici.</b> Kırmızı çizgi 1 ve 2 yılda "
             f"önde ({k1['mt']['roi']:.0f}% ve {k2['mt']['roi']:.0f}%), çünkü Usta-5 "
             "oynaklık yükseldiğinde pozisyonu küçültüyor ve yükselişin bir kısmını almıyor. "
             f"Ama 5 yılda {k5['m']['roi']:.0f}%'e karşı {k5['mt']['roi']:.0f}%, 10 yılda "
             f"{k10['m']['roi']:.0f}%'e karşı {k10['mt']['roi']:.0f}%. "
             "Sebebi 5 yıllık panelde açıkça görünüyor: TQQQ 2022'de çöküyor ve bir daha "
             "toparlanamıyor. Kaldıraçlı üründe bir kez %80 kaybettiğinde eski yerine "
             "dönmek için %400 gerekir.")
    L.append("")
    L.append("<b>3) Asıl fark çukurlarda.</b> 5 ve 10 yıllık panellerde Usta-5'in en derin "
             f"çukuru <b>{k10['m']['maxdd']:.0f}%</b>, QQQ'nunki {k10['mq']['maxdd']:.0f}% — "
             "yani <b>daha çok getiri, daha az acı</b>. TQQQ ise aynı dönemde "
             f"{k10['mt']['maxdd']:.0f}% düşüyor.")
    L.append("")
    L.append(f"<b>4) Ama 1-2 yılda çukur QQQ'dan derin</b> ({k1['m']['maxdd']:.0f}% vs "
             f"{k1['mq']['maxdd']:.0f}%). Kısa vadede bu yöntem QQQ'dan daha sarsıcı. "
             "Uzun vadede tersine dönüyor.")
    L.append("")
    L.append("━━━━━━━━━━━━━━━")
    L.append("🧾 <b>CANLI KÂĞIT TAKİBİ (1 Haz 2026'dan)</b>")
    tq = d["tqqq"]["close"]; qc = d["qqq"]["close"]
    t0 = float(tq[tq.index >= pd.Timestamp(BASLANGIC)].iloc[0]); t1 = float(tq.iloc[-1])
    q0 = float(qc[qc.index >= pd.Timestamp(BASLANGIC)].iloc[0]); q1 = float(qc.iloc[-1])
    L.append(f"Usta-5 <b>{_p(m_canli['roi'])}%</b> · QQQ {_p(100*(q1/q0-1))}% · "
             f"TQQQ {_p(100*(t1/t0-1))}%")
    L.append("Bu <b>58 günlük</b> pencerede yöntem QQQ'nun altında. Bunu ölçtük: "
             "backtest'teki 4.099 tane 58 günlük pencerenin <b>%36'sında</b> Usta-5 "
             "QQQ'nun altında kalıyor. QQQ'nun 0 ile −%6 arası düştüğü pencerelerde "
             "(tam şu anki durum) bu oran <b>%75</b> ve ortalama sonuç −%7,0 — "
             f"canlı rakam {_p(m_canli['roi'])}%. Yani <b>beklenenin tam üstünde.</b>")
    L.append("")
    L.append("Kısa pencerede kaybetmek bu yöntemin arızası değil, tarifi. "
             "Grafikte üstünlüğün nerede doğduğu görülüyor: <b>1 ayda değil, yıllarda.</b>")
    L.append("")
    L.append("<i>Geçmiş performans gelecek getiriyi garanti etmez. "
             "Kaldıraçlı ETF'ler sermayenin tamamının kaybına yol açabilir. "
             "Yatırım tavsiyesi değildir.</i>")
    return "\n".join(L)


def gecis_mesaji(d, reg, r, m):
    """Takip edilen yöntemin DEĞİŞTİĞİNİ duyuran mesaj."""
    y = _y()
    tq = d["tqqq"]["close"]; qc = d["qqq"]["close"]
    t0 = float(tq[tq.index >= pd.Timestamp(BASLANGIC)].iloc[0]); t1 = float(tq.iloc[-1])
    q0 = float(qc[qc.index >= pd.Timestamp(BASLANGIC)].iloc[0]); q1 = float(qc.iloc[-1])
    acik = r["acik"]
    L = []
    L.append(f"🔄 <b>TAKİP EDİLEN YÖNTEM DEĞİŞTİ: {y['ad']}</b>")
    L.append("")
    L.append("Bugüne kadar günlük mesajlar 🏆 <b>Usta-5</b> içindi. "
             f"Bundan sonra {y['emoji']} <b>{y['ad']}</b> takip edilecek.")
    L.append("<b>22:45'teki Qulla-21 taraması değişmedi</b> — o ayrı sistem, aynen devam.")
    L.append("")
    L.append("━━━━━━━━━━━━━━━")
    L.append("📌 <b>BELGE-5 NEDİR</b>")
    L.append("Dışarıdan gelen bir strateji belgesinin <b>birebir</b> uygulaması. "
             "Sinyal QQQ'dan, işlem TQQQ'da. Kuralları Usta-5'le aynı:")
    L.append("• <b>Normal alım:</b> rejim skoru ≥%50 <b>VE</b> QQQ &gt; EMA200 <b>VE</b> haftalık RSI &gt;50")
    L.append("• <b>Dip alımı:</b> haftalık RSI &lt;40 <b>VE</b> skor ≥%20")
    L.append("• <b>Çıkış:</b> skor &lt;%30 <b>VEYA</b> QQQ &lt; EMA200 <b>VEYA</b> haftalık RSI &lt;45")
    L.append("• <b>Yarım satış:</b> %100 kârda yarısı, pozisyon başına bir kez")
    L.append("Rejim skoru da aynı beş gösterge: kredi · genişlik · dolar · reel faiz · likidite.")
    L.append("")
    L.append("📌 <b>USTA-5'TEN FARKI — üç şey</b>")
    L.append("• Emir <b>ertesi gün açılıştan</b> giriliyor (Usta-5 aynı kapanıştan)")
    L.append("• Haftalık RSI <b>Cuma kapanışıyla</b> okunuyor (Usta-5 her günün kapanışıyla)")
    L.append("• <b>Çukur koruması YOK</b> — pozisyon her zaman tam boy. Usta-5 oynaklık "
             "yükselince pozisyonu küçültüyordu; Belge-5 küçültmüyor.")
    L.append("Üçüncüsü en önemlisi: <b>daha çok kazandırıyor, daha derin düşüyor.</b>")
    L.append("")
    L.append("━━━━━━━━━━━━━━━")
    L.append("📊 <b>GEÇMİŞ TEST (2010-2026, 16,5 yıl)</b>")
    L.append("<code>            Belge-5   Usta-5     QQQ</code>")
    L.append("<code>yıllık        %46,8    %38,2   %18,4</code>")
    L.append("<code>en derin ç.  −%55,0   −%38,7  −%35,6</code>")
    L.append("<code>CAGR/DD        0,85     0,99    0,52</code>")
    L.append("$10.000 → Belge-5 <b>$5,68M</b> · Usta-5 $2,10M · QQQ $163.400")
    L.append("")
    L.append("<b>Yani Belge-5 iki buçuk katı para kazandırıyor</b>, ama çukuru 16 puan "
             "daha derin ve risk-ayarlı ölçüt (CAGR/DD) Usta-5'in altında. "
             "16,5 yılda −%40'ın altında geçirdiği gün oranı: Belge-5 %2,7, Usta-5 %0,0. "
             "En uzun su altı kalma: Belge-5 479 gün, Usta-5 358 gün.")
    L.append("")
    L.append("🧾 <b>KÂĞIT TAKİBİ — 1 Haziran 2026'dan, aynı şekilde devam</b>")
    L.append(f"$10.000 → <b>${m['son']:,.0f}</b>  (<b>{_p(m['roi'])}%</b>)".replace(",", "."))
    L.append(f"Aynı dönemde TQQQ al-tut {_p(100*(t1/t0-1))}% · QQQ {_p(100*(q1/q0-1))}% · "
             "Usta-5 −7,9%")
    L.append("")
    L.append("<b>Dürüst olalım: bu geçiş, defteri kötüleştiriyor.</b> Usta-5 aynı dönemde "
             f"−%7,9'daydı, Belge-5 {_p(m['roi'])}%. Sebebi tam olarak yukarıdaki üçüncü fark: "
             "Belge-5 tam pozisyon taşıdığı için TQQQ'nun −%17,3'ünü olduğu gibi yedi. "
             "Usta-5 pozisyonu küçülttüğü için zararı yarıya indirmişti.")
    if acik:
        L.append(f"Şu an <b>pozisyonda</b> ({_e(acik['tur'])} alım, {_e(acik['giris'])} girişli).")
    else:
        L.append("Şu an <b>nakitte</b>.")
    L.append("")
    L.append("⏰ Günlük mesaj saati aynı: <b>her işlem günü 00:30</b>.")
    L.append("")
    L.append("⚠️ Test 2010'da başlıyor (TQQQ daha eski değil). Çok sayıda varyant denendi; "
             "gerçek beklenti test rakamlarının altındadır. Kaldıraçlı ETF'ler sermayenin "
             "tamamının kaybına yol açabilir.")
    L.append("<i>Yatırım tavsiyesi değildir.</i>")
    return "\n".join(L)


def guncelleme_mesaji(d, reg, r, m):
    """Takip edilen yöntemin AYARI değişti (yöntemin kendisi değil)."""
    y = _y()
    acik = r["acik"]
    L = []
    L.append("🔧 <b>AYAR DEĞİŞİKLİĞİ: HAFTALIK RSI ARTIK GÜNLÜK OKUNUYOR</b>")
    L.append("")
    L.append("Takip edilen yöntem yine <b>Belge-5</b>. Değişen tek şey haftalık "
             "RSI'ın nasıl okunduğu.")
    L.append("")
    L.append("📌 <b>NE DEĞİŞTİ</b>")
    L.append("<b>Önce:</b> haftalık RSI yalnız <b>Cuma kapanışında</b> güncelleniyordu. "
             "Hafta ortasında ne olursa olsun değer sabit kalıyordu — belgenin kendi "
             "tarifi böyleydi.")
    L.append("<b>Şimdi:</b> <b>her günün kapanışıyla</b> güncelleniyor. TradingView'de "
             "haftalık grafiğe canlı baktığında gördüğün değerin aynısı. "
             "Yalnız bugüne kadarki veriyi kullanır, geleceği görmez.")
    L.append("")
    L.append("📌 <b>NEDEN ÖNEMLİ</b>")
    L.append("Dip alımı <b>haftalık RSI &lt;40</b> şartına bağlı. Panik günleri çoğu zaman "
             "hafta ortasında olur ve Cuma'ya kadar toparlanır — Cuma okumasıyla o dipler "
             "hiç görünmüyordu. 2022'de bu yüzden <b>üç dip alımı kaçırılmıştı</b> "
             "(+%24,8 · +%14,2 · +%30,9).")
    L.append("")
    L.append("📊 <b>ÖLÇÜM (2010-2026)</b>")
    L.append("<code>vade     Cuma    günlük</code>")
    L.append("<code>1 yıl    3,35     3,24</code>")
    L.append("<code>2 yıl    0,82     1,73</code>")
    L.append("<code>5 yıl    0,76     1,58</code>")
    L.append("<code>10 yıl   1,16     1,56</code>")
    L.append("<code>tam      0,85     0,81</code>")
    L.append("<i>(risk-ayarlı ölçüt CAGR/DD — yüksek olan iyi)</i>")
    L.append("")
    L.append("2, 5 ve 10 yılda <b>belirgin daha iyi</b>. $10.000, 10 yılda $12.648'e "
             "karşı <b>$24.927</b> oluyor — yaklaşık iki katı.")
    L.append("")
    L.append("⚠️ <b>Ama iki bedeli var, gizlemiyorum:</b>")
    L.append("• Tam 16,5 yıllık dönemde <b>biraz daha kötü</b> (0,85 → 0,81).")
    L.append("• En derin çukur <b>−%55'ten −%63'e</b> iniyor. −%40'ın altında geçirdiği "
             "gün oranı %2,7'den %5,9'a çıkıyor.")
    L.append("• 2010-2015 penceresinde ölçüt 0,47'den <b>0,39</b>'a düşüyor — üstünlük "
             "son 10 yıla dayanıyor, en eski dönemde tersine dönüyor.")
    L.append("")
    L.append("Ayrıca bu sürüm artık belgeye <b>birebir sadık değil</b>; mesaj başlığında "
             "\"günlük RSI\" diye ayrıca yazıyor ki karışmasın.")
    L.append("")
    L.append("━━━━━━━━━━━━━━━")
    L.append("🧾 <b>KÂĞIT TAKİBİ — DEFTERDE SIÇRAMA YOK</b>")
    L.append(f"$10.000 → <b>${m['son']:,.0f}</b>  (<b>{_p(m['roi'])}%</b>) · "
             f"en derin çukur {_p(m['maxdd'])}%".replace(",", "."))
    L.append("Bu pencerede iki okuma da <b>aynı sonucu</b> veriyor (aynı giriş, aynı "
             "fiyat), yani ayar değişikliği geçmiş defteri bozmadı. 1 Haziran 2026 "
             "başlangıcı ve $10.000 sermaye aynen devam.")
    if acik:
        L.append(f"Şu an <b>pozisyonda</b> ({_e(acik['tur'])} alım, {_e(acik['giris'])} girişli).")
    else:
        L.append("Şu an <b>nakitte</b>.")
    L.append("")
    L.append("⏰ Günlük mesaj yine <b>her işlem günü 00:30</b>. "
             "22:45'teki Qulla-21 taraması değişmedi.")
    L.append("<i>Geçmiş performans gelecek getiriyi garanti etmez. Yatırım tavsiyesi değildir.</i>")
    return "\n".join(L)



def canli_mesaji(d, reg, r, m):
    """CANLIYA ALINDI duyurusu: kısa mantık + güncel defter.

    Kasten kısa. Ayrıntılı gerekçe zaten --announce / --guncelleme
    mesajlarında gitti; burada amaç 'yayında, her gün mesaj gelecek'.
    """
    y = _y()
    acik = r["acik"]
    tq, qc = d["tqqq"]["close"], d["qqq"]["close"]
    px, qq = float(tq.iloc[-1]), float(qc.iloc[-1])
    t0 = float(tq[tq.index >= pd.Timestamp(BASLANGIC)].iloc[0])
    q0 = float(qc[qc.index >= pd.Timestamp(BASLANGIC)].iloc[0])
    skor = float(r["score"].iloc[-1])
    L = []
    L.append("🚀 <b>CANLIDA: BELGE-5 — ikinci kâğıt takibi</b>")
    L.append("")
    L.append("Qulla-21'in yanına <b>ikinci bir yöntem</b> koyuyorum. Bu bir hisse "
             "taraması değil: tek enstrümanda (<b>TQQQ</b>) piyasa rejimine göre "
             "<b>tam pozisyon ↔ nakit</b> arasında geçiş yapar.")
    L.append("")
    L.append("📌 <b>MANTIK — kısaca</b>")
    L.append("Beş piyasa faktörü (kredi · genişlik · dolar · reel faiz · likidite) "
             "bir <b>rejim skoru</b> üretir.")
    L.append("• <b>AL:</b> skor ≥%50 + QQQ 200 günlük ortalamanın üstünde + "
             "haftalık RSI &gt;50")
    L.append("• <b>DİP AL:</b> haftalık RSI &lt;40 ama skor hâlâ ayakta → korkuya alım")
    L.append("• <b>SAT:</b> skor &lt;%30 · ya da QQQ ortalamanın altına düşer · "
             "ya da haftalık RSI &lt;45")
    L.append("• <b>+%100 kârda pozisyonun YARISI</b> satılır (pozisyon başına bir kez)")
    L.append("")
    L.append("Karar <b>kapanışta</b> verilir, emir <b>ertesi gün AÇILIŞTAN</b> "
             "uygulanır. Nakitteyken 3 aylık bono faizi işler. Haftalık RSI "
             "<b>her günün kapanışıyla</b> okunur.")
    L.append("")
    L.append("━━━━━━━━━━━━━━━")
    L.append("📊 <b>KÂĞIT DEFTERİ — 1 Haziran 2026'dan bugüne</b>")
    L.append(f"$10.000 → <b>${m['son']:,.0f}</b>  (<b>{_p(m['roi'])}%</b>)".replace(",", "."))
    L.append(f"en derin çukur {_p(m['maxdd'])}%")
    L.append(f"kıyas: TQQQ al-tut {_p(100 * (px / t0 - 1))}% · QQQ {_p(100 * (qq / q0 - 1))}%")
    if acik:
        L.append(f"Şu an <b>POZİSYONDA</b> — {_e(acik['giris'])} girişli, "
                 f"TQQQ ${acik['giris_fiyat']:.2f}")
    else:
        L.append("Şu an <b>NAKİTTE</b>.")
    L.append("")
    L.append("<b>Dürüst olayım: açılış dönemi kötü.</b> Yöntem 2 Haziran'da girdi; "
             f"o günden bugüne QQQ yalnız {_p(100 * (qq / q0 - 1))}% inerken "
             f"3× kaldıraçlı TQQQ {_p(100 * (px / t0 - 1))}% etti — kaldıraç "
             "düşüşü böyle büyütür. Hiçbir çıkış kuralı tetiklenmedi, çünkü rejim "
             f"ayakta: skor %{skor:.0f}, QQQ 200 günlük ortalamanın üstünde. "
             "Bu, yöntemin bozulması değil; kuralların aynen çalışması.")
    L.append("")
    L.append("⏰ Bundan sonra <b>her işlem günü</b>, ABD kapanışından sonra "
             "<b>00:30</b>'da bildirim: pozisyon, portföy, sinyaller ve o gün "
             "işlem olduysa gerekçesi.")
    L.append("Bu, <b>22:45</b>'teki Qulla-21 taramasından <b>tamamen ayrı</b> bir "
             "yöntemdir; ikisini karıştırma.")
    L.append("")
    L.append("<i>Geçmiş performans gelecek getiriyi garanti etmez. "
             "Yatırım tavsiyesi değildir.</i>")
    return "\n".join(L)



def kriter_mesaji(d, reg, r, m):
    """Belge-5'in TAM kural listesi + açık pozisyonun kurallara göre denetimi.

    Eşikler modülden okunur; mesaj ile motor asla ayrışmasın.
    """
    B_ = B
    acik = r["acik"]
    cal = r["calendar"]
    L = []
    L.append("📋 <b>BELGE-5 — KURALLARIN TAMAMI</b>")
    L.append("<i>ve açık pozisyonun bu kurallara göre denetimi</i>")
    L.append("")
    L.append("<b>REJİM SKORU</b>")
    L.append("Beş faktör her gün ayrı ayrı yeşil/kırmızı olur: <b>kredi · genişlik · "
             "dolar · reel faiz · likidite</b>. Skor = yeşil sayısı ÷ o gün "
             "hesaplanabilen faktör sayısı, sonra son 5 günün ortalaması.")
    L.append("")
    L.append("<b>ALIM — iki yol var</b>")
    L.append(f"• <b>Normal:</b> skor ≥%{B_.SCORE_BUY:.0f} <b>VE</b> "
             f"QQQ &gt; EMA{B_.EMA_LEN} <b>VE</b> haftalık RSI({B_.WRSI_LEN}) "
             f"&gt;{B_.RSI_BUY:.0f} — üçü birden.")
    L.append(f"• <b>Dip:</b> haftalık RSI &lt;{B_.RSI_DIP:.0f} <b>VE</b> "
             f"skor ≥%{B_.SCORE_DIP:.0f} — panikte alım; QQQ ortalamanın altında olsa bile.")
    L.append("")
    L.append("<b>SATIŞ</b>")
    L.append(f"• Normal pozisyon: skor &lt;%{B_.SCORE_EXIT:.0f} · <b>ya da</b> "
             f"QQQ &lt; EMA{B_.EMA_LEN} · <b>ya da</b> haftalık RSI &lt;{B_.RSI_EXIT:.0f}")
    L.append(f"• Dip pozisyonu: skor &lt;%{B_.SCORE_DIP_EXIT:.0f} · zarar "
             f"&gt;%{B_.DIP_LOSS_STOP:.0f} · {B_.RECOVERY_DAYS} günde toparlanmazsa · "
             f"QQQ ortalamanın üstüne çıkıp tekrar altına düşerse")
    L.append(f"• <b>Kâr satışı:</b> +%{B_.HALF_GAIN:.0f} kârda pozisyonun "
             f"%{B_.HALF_FRAC * 100:.0f}'si — pozisyon başına <b>bir kez</b>")
    L.append("")
    L.append("<b>UYGULAMA</b>")
    L.append(f"Karar <b>kapanışta</b> verilir, emir <b>ertesi gün AÇILIŞTAN</b> "
             f"uygulanır. İşlem maliyeti {B_.MALIYET_BPS:.0f} bps. Nakitteyken "
             "3 aylık hazine bonosu faizi işler. Stop yok, hedef fiyat yok — "
             "çıkış yalnız yukarıdaki kurallarla.")
    L.append("")
    L.append("━━━━━━━━━━━━━━━")
    L.append("🔍 <b>AÇIK POZİSYONUN DENETİMİ</b>")
    if not acik:
        L.append("Şu an açık pozisyon yok.")
    else:
        giris = pd.Timestamp(acik["giris"])
        i = list(cal).index(giris)
        karar = cal[i - 1]
        sk = float(r["score"].loc[karar]); rs = float(r["wrsi"].loc[karar])
        qq = float(d["qqq"]["close"].loc[karar]); em = float(r["ema"].loc[karar])
        ac = float(d["tqqq"]["open"].loc[giris])
        L.append(f"<b>Karar günü {_e(karar.date())} kapanışı:</b>")
        L.append(f"• rejim skoru <b>%{sk:.1f}</b> ≥ %{B_.SCORE_BUY:.0f}  "
                 f"{'✅' if sk >= B_.SCORE_BUY else '❌'}")
        L.append(f"• QQQ <b>{qq:.2f}</b> &gt; EMA{B_.EMA_LEN} {em:.2f}  "
                 f"{'✅' if qq > em else '❌'}")
        L.append(f"• haftalık RSI <b>{rs:.1f}</b> &gt; {B_.RSI_BUY:.0f}  "
                 f"{'✅' if rs > B_.RSI_BUY else '❌'}")
        L.append(f"<b>Dolum {_e(giris.date())} açılışı ${ac:.2f}</b> — deftere yazılan "
                 f"giriş ${acik['giris_fiyat']:.2f} "
                 f"{'✅ birebir' if abs(ac - acik['giris_fiyat']) < 0.01 else '❌'}")
        L.append("")
        L.append("Üç şart da <b>ilk işlem gününde</b> sağlanıyordu, yani yöntem "
                 "mümkün olan <b>en erken bara</b> girdi. Kaçırılmış daha uygun bir "
                 "giriş yok — geciktirilmiş ya da seçilmiş bir başlangıç değil.")
    L.append("")
    L.append("<b>Neden defter 1 Haziran, pozisyon 2 Haziran?</b> Karar 1 Haziran "
             "kapanışında oluştu, emir kuralı gereği ertesi gün açılışta doldu. "
             "Başlangıcı 2 Haziran'a çekmek girişi <b>3 Haziran $87,68</b>'e "
             "kaydırırdı — yani gerçekte alınmayan, daha kötü bir pozisyon olurdu. "
             "O yüzden defter olduğu gibi duruyor.")
    L.append("")
    L.append(f"💰 <b>Şu an:</b> $10.000 → <b>${m['son']:,.0f}</b> "
             f"(<b>{_p(m['roi'])}%</b>) · en derin çukur {_p(m['maxdd'])}%".replace(",", "."))
    L.append("")
    L.append("<i>Yatırım tavsiyesi değildir.</i>")
    return "\n".join(L)



def duzeltme_mesaji(d, reg, r, m):
    """Kâğıt defterinin BAŞLANGIÇ TARİHİ yanlıştı — düzeltme duyurusu.

    Sayı −%17'den +%91'e çıkıyor. Bu yüzden mesaj bir performans duyurusu
    gibi değil, hata düzeltmesi gibi yazılır ve seçilmiş başlangıç uyarısı
    AÇIKÇA konur.
    """
    acik = r["acik"]
    tq, qc = d["tqqq"]["close"], d["qqq"]["close"]
    px, qq = float(tq.iloc[-1]), float(qc.iloc[-1])
    t0 = float(tq[tq.index >= pd.Timestamp(BASLANGIC)].iloc[0])
    q0 = float(qc[qc.index >= pd.Timestamp(BASLANGIC)].iloc[0])
    yarim = [t for t in r["trades"] if "kâr satışı" in t["neden"]]
    L = []
    L.append("🛠 <b>DÜZELTME: KÂĞIT DEFTERİNİ YANLIŞ TARİHTEN BAŞLATMIŞIM</b>")
    L.append("")
    L.append("Kural değişmedi, yöntem değişmedi. Değişen tek şey <b>defterin nereden "
             "başladığı</b> — ve o yanlıştı. Açıklıyorum.")
    L.append("")
    L.append("❌ <b>HATA</b>")
    L.append("Takibi <b>1 Haziran'da nakitle</b> başlattım. Oysa yöntem o tarihte "
             "<b>zaten pozisyondaydı</b>: 27 Mart'ta TQQQ <b>$40,56</b>'dan bir dip "
             "alımı yapmıştı ve hâlâ taşıyordu.")
    L.append("Nakitle başlatmak, yöntemi 2 Haziran'da <b>$85,94</b>'ten almış gibi "
             "gösterdi — <b>hiç ödemediği bir fiyat</b>, gerçek maliyetinin iki katı.")
    L.append("Sonuç: aynı kurallar <b>+%75 kârda pozisyon taşırken</b> size "
             "<b>−%17,2</b> diye rapor edildi. Rapor ettiğim rakam yöntemin değil, "
             "benim seçtiğim başlangıç tarihinin sonucuydu.")
    L.append("")
    L.append("✅ <b>DÜZELTME</b>")
    L.append("Defter artık yöntemin <b>kendi karar gününden</b> başlıyor: "
             "<b>26 Mart 2026</b> kapanışı (emir kural gereği 27 Mart açılışında dolar). "
             "Bu tarihten koşmak, yöntemi hiç durdurmadan koşturmakla "
             "<b>birebir aynı</b> işlemleri veriyor.")
    L.append("")
    L.append("📒 <b>GERÇEK İŞLEM DEFTERİ</b>")
    L.append(f"• <b>27 Mar 2026</b> — DİP alımı, TQQQ ${acik['giris_fiyat']:.2f}")
    for t in yarim:
        L.append(f"• <b>{_e(t['cikis'])}</b> — +%100 kâra ulaştı, yarısı satıldı "
                 f"(<b>{_p(t['getiri_pct'])}%</b>)")
    L.append(f"• Kalan yarısı <b>hâlâ açık</b> — bugün {_p(acik['getiri_pct'])}%")
    L.append("")
    L.append(f"💰 $10.000 → <b>${m['son']:,.0f}</b>  (<b>{_p(m['roi'])}%</b>)".replace(",", "."))
    L.append(f"en derin çukur {_p(m['maxdd'])}%")
    L.append(f"kıyas: TQQQ al-tut {_p(100 * (px / t0 - 1))}% · QQQ {_p(100 * (qq / q0 - 1))}%")
    L.append("")
    L.append("⚠️ <b>BU SAYIYI OLDUĞUNDAN BÜYÜK GÖRMEYİN</b>")
    L.append("Başlangıç, <b>karşılığını çoktan vermiş bir dibin</b> üstüne oturuyor. "
             "Herhangi bir yöntem, saati dip alımının olduğu güne kurarsanız iyi görünür. "
             "Bu <b>5 aylık bir sicil değil</b>; yalnız <b>şu an taşınan pozisyonun "
             "geçmişi</b>. Sicil olarak sayılacak kısım <b>bugünden sonrası</b>.")
    L.append("")
    L.append("Önceki iki mesajdaki −%17,2 rakamı <b>geçersizdir</b>; onu ben yanlış "
             "kurdum. Kurallarda ya da eşiklerde hiçbir değişiklik yok.")
    L.append("")
    L.append("⏰ Günlük bildirim yine <b>her işlem günü 00:30</b>. "
             "22:45'teki Qulla-21 taraması ayrı ve değişmedi.")
    L.append("<i>Geçmiş performans gelecek getiriyi garanti etmez. "
             "Yatırım tavsiyesi değildir.</i>")
    return "\n".join(L)



def komut_mesaji(d, reg, r, m):
    """Bot komutları duyurusu — Belge-5 komutları eklendi."""
    acik = r["acik"]
    L = []
    L.append("🤖 <b>BOT KOMUTLARI GÜNCELLENDİ</b>")
    L.append("")
    L.append("Bota yazıp <b>istediğin an</b> durum sorabiliyordun — ama komutlar "
             "yalnız Qulla-21 içindi. Belge-5 için de ekledim.")
    L.append("")
    L.append("<b>👑 Qulla-21</b> <i>— çok hisseli momentum, mesaj 22:45</i>")
    L.append("/portfolio — anlık K/Z + açık pozisyon detayı")
    L.append("/lastscan — son 22:45 taraması")
    L.append("")
    L.append("<b>🧾 Belge-5</b> <i>— tek enstrüman (TQQQ), mesaj 00:30</i>")
    L.append("/belge — <b>anlık durum</b>: pozisyon, portföy, sinyaller. "
             "00:30 mesajının aynısı, ama beklemeden.")
    L.append("/kriter — <b>kuralların tamamı</b> + açık pozisyonun o kurallara göre "
             "denetimi (hangi şart hangi sayıyla sağlanmış).")
    L.append("")
    L.append("<b>Genel</b> — /abone · /iptal · /help")
    L.append("")
    L.append("Komutlar artık Telegram'ın <b>“/” menüsünde</b> de listeleniyor; "
             "ezberlemene gerek yok.")
    L.append("")
    L.append("⚠️ <b>İki yöntem AYRI</b>: ayrı defter, ayrı kural, ayrı mesaj saati. "
             "Komutları da bilerek ayırdım ki hangisine baktığın karışmasın.")
    L.append("")
    L.append("━━━━━━━━━━━━━━━")
    L.append(f"🧾 <b>Belge-5 şu an:</b> $10.000 → <b>${m['son']:,.0f}</b> "
             f"(<b>{_p(m['roi'])}%</b>)".replace(",", "."))
    if acik:
        L.append(f"{_e(acik['tur'])} alım {_e(acik['giris'])} girişli, "
                 f"bugün {_p(acik['getiri_pct'])}% — /belge yazarsan ayrıntısı gelir.")
    else:
        L.append("Şu an nakitte — /belge yazarsan ayrıntısı gelir.")
    L.append("")
    L.append("<i>Yatırım tavsiyesi değildir.</i>")
    return "\n".join(L)


def main():
    global SECILI
    ap = argparse.ArgumentParser(description="🏆 Usta-5 kâğıt takibi")
    ap.add_argument("--dry-run", action="store_true", help="gönderme, ekrana bas")
    ap.add_argument("--yontem", default=SECILI, choices=sorted(YONTEMLER),
                    help="takip edilecek yöntem (varsayılan: belge)")
    ap.add_argument("--announce", action="store_true", help="tanıtım mesajı")
    ap.add_argument("--gecis", action="store_true", help="yöntem değişikliği duyurusu")
    ap.add_argument("--guncelleme", action="store_true", help="ayar değişikliği duyurusu")
    ap.add_argument("--canli", action="store_true", help="canlıya alındı duyurusu")
    ap.add_argument("--kriter", action="store_true", help="kural listesi + giriş denetimi")
    ap.add_argument("--komutlar", action="store_true", help="bot komutları duyurusu")
    ap.add_argument("--duzeltme", action="store_true", help="başlangıç tarihi düzeltmesi")
    ap.add_argument("--karne", action="store_true", help="1/2/5/10 yıllık grafikli karne")
    ap.add_argument("--genc-duyuru", action="store_true",
                    help="duyuru: abone yayını + genç düşüş uyarısı (abonelere de gider)")
    ap.add_argument("--yayin", action="store_true",
                    help="tek seferlik mesajı abonelere de gönder (günlük rapor zaten gider)")
    ap.add_argument("--no-refresh", action="store_true", help="veriyi yeniden indirme")
    ap.add_argument("--tarih", help="GEÇ RAPOR: o günün kapanışıyla günlük raporu "
                                    "üret (YYYY-AA-GG); deftere yazmaz")
    a = ap.parse_args()
    SECILI = a.yontem
    _log("başladı: " + " ".join(sys.argv[1:]))

    d, reg, r, m = kos(bitis=a.tarih, yenile=not a.no_refresh)
    bar = str(r["calendar"][-1].date())
    if a.tarih and bar != a.tarih:
        raise SystemExit(f"{a.tarih} işlem günü değil (son bar {bar})")
    eski = defter_oku()
    sorun = kilit_kontrol(eski, r["trades"])

    if a.karne:
        karne = karne_hesapla(d, reg)
        png = os.path.expanduser("~/swing2_out/belge5_karne.png")
        os.makedirs(os.path.dirname(png), exist_ok=True)
        karne_grafik(karne, png)
        metin = karne_mesaji(karne, d, reg, r, m)
        if a.dry_run:
            print(f"[grafik: {png}]\n" + metin)
        else:
            tg_foto(png, "🧾 <b>BELGE-5 · 1 / 2 / 5 / 10 yıllık karne</b>\n"
                         "<i>$10.000 ne olurdu — Belge-5 · QQQ · TQQQ</i>")
            tg_gonder(metin)
            print(f"karne gönderildi (grafik + {len(metin)} karakter)")
        return

    gunluk = False
    if a.genc_duyuru:
        metin = genc_duyuru_mesaji(d, reg, r, m)
    elif a.komutlar:
        metin = komut_mesaji(d, reg, r, m)
    elif a.duzeltme:
        metin = duzeltme_mesaji(d, reg, r, m)
    elif a.kriter:
        metin = kriter_mesaji(d, reg, r, m)
    elif a.canli:
        metin = canli_mesaji(d, reg, r, m)
    elif a.guncelleme:
        metin = guncelleme_mesaji(d, reg, r, m)
    elif a.gecis:
        metin = gecis_mesaji(d, reg, r, m)
    elif a.announce:
        metin = tanitim_mesaji(d, reg, r, m)
    else:
        metin = gunluk_mesaj(d, reg, r, m)
        gunluk = True

    # Borsa takvimi koruması (yalnız gece raporu): tatil gecesi aynı raporu
    # tekrar göndermek yerine kısa bildirim; yeni bar gelmesi gerekirken
    # gelmediyse rapor UYARIYLA gider (sessiz atlama yok).
    tatil = False
    if gunluk and not a.tarih:
        tk = piyasa_takvimi(bar)
        if tk["bugun"]["tur"] == "tatil" and bar == tk["beklenen_bar"]:
            tatil = True
            metin = tatil_mesaji(r, m, tk)
        elif bar < tk["beklenen_bar"]:
            _log(f"UYARI: {tk['beklenen_bar']} kapanışı gelmedi, rapor {bar} ile gidiyor")
            metin = (f"⚠️ <b>VERİ GECİKMESİ</b> — {_e(tarih_tr(tk['beklenen_bar']))} kapanışı "
                     f"henüz gelmedi; bu rapor {_e(tarih_tr(bar))} kapanışıyla.\n\n" + metin)
    if a.tarih:
        metin = (f"⏰ <b>GEÇ RAPOR</b> — {_e(a.tarih)} raporu o gece gönderilemedi "
                 f"(cron çöktü); o günün kapanışıyla şimdi üretildi.\n\n" + metin)
        sorun = None                    # geçmiş kesit defterle kıyaslanmaz

    if a.dry_run:
        print(metin)
    else:
        if gunluk or a.yayin or a.genc_duyuru:      # günlük rapor + duyurular abonelere de
            giden, hata = tg_yayin(metin)
            # tatil satırı "gönderildi" ile BAŞLAMAZ: rapor_durumu onu o barın
            # raporu saymasın (bar zaten bir gece önce raporlandı).
            _log(("tatil bildirimi " if tatil else "")
                 + f"gönderildi ({len(metin)} karakter) · abone {giden} gitti"
                 + (f", {hata} HATA" if hata else ""), bar=bar)
        else:
            tg_gonder(metin)
            _log(f"gönderildi ({len(metin)} karakter)", bar=bar)

    if a.tarih or a.genc_duyuru or tatil:   # geç rapor / duyuru / tatil defteri ezmez
        return
    # Defter kilidi: kuruş düzeltmesi → yaz + sahibe haber; gerçek değişiklik
    # → dondur + sahibe uyarı. Abone raporuna defter notu GİRMEZ (2026-12-17).
    kucuk, buyuk = kilit_ayir(sorun)
    if buyuk:
        json.dump({"zaman": datetime.now().isoformat(), "sorun": sorun},
                  open(CAKISMA(), "w", encoding="utf-8"), ensure_ascii=False, indent=1,
                  default=str)
    else:
        defter_yaz(r, m)
    if kucuk or buyuk:
        not_ = kilit_mesaji(kucuk, buyuk, bar)
        _log(("DEFTER DONDURULDU" if buyuk else "defter otomatik düzeltildi")
             + f" · {len(kucuk)} küçük, {len(buyuk)} büyük fark", bar=bar)
        if a.dry_run:
            print("\n[yalnız sahibe]\n" + not_)
        else:
            try:
                tg_gonder(not_)
            except Exception as e:
                _log(f"defter bildirimi GÖNDERİLEMEDİ · {type(e).__name__}: {e}")



# ---------------------------------------------------------------- karne
DONEMLER = [("1 yıl", 1), ("2 yıl", 2), ("5 yıl", 5), ("10 yıl", 10)]


def karne_hesapla(d, reg):
    """1/2/5/10 yıllık Usta-5 · QQQ · TQQQ karşılaştırması."""
    qc, tc = d["qqq"]["close"], d["tqqq"]["close"]
    son = str(tc.index[-1].date())
    out = []
    for ad, yil in DONEMLER:
        bas = pd.Timestamp(son) - pd.DateOffset(years=yil)
        mot = _motor()
        r = mot.backtest(d["qqq"], d["tqqq"], reg["score"], d["nakit"],
                         start=str(bas.date()), end=son, capital=SERMAYE, **_y()["kw"])
        m = mot.stats(r["equity"], r["trades"], r["acik"], r["exposure"], SERMAYE, r)
        cal = r["calendar"]
        bq = B.buy_hold(qc, cal, SERMAYE)
        bt = B.buy_hold(tc, cal, SERMAYE)
        out.append({"ad": ad, "yil": yil, "cal": cal, "eq": r["equity"], "bq": bq, "bt": bt,
                    "m": m,
                    "mq": B.stats(bq, [], exposure=1.0, capital=SERMAYE),
                    "mt": B.stats(bt, [], exposure=1.0, capital=SERMAYE)})
    return out


def karne_grafik(karne, yol):
    """2×2 panel: her vadede $10.000'in gidişi. Log eksen — 45 kata çıkan
    bir seriyle %27'lik bir seri doğrusal eksende aynı grafiğe sığmaz."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter, NullFormatter

    ZEMIN, YUZEY, IZGARA = "#0c1116", "#141c24", "#26333d"
    METIN, SOLUK = "#e6edf2", "#9dafbb"
    USTA, QQQ, TQQQ = "#e8b761", "#7fa2bd", "#e0656e"

    fig, axes = plt.subplots(2, 2, figsize=(11, 8.2), facecolor=ZEMIN)
    for ax, k in zip(axes.ravel(), karne):
        ax.set_facecolor(YUZEY)
        x = k["cal"]
        ax.plot(x, k["bt"].values, color=TQQQ, lw=1.1, alpha=.75, label="TQQQ al-tut")
        ax.plot(x, k["bq"].values, color=QQQ, lw=1.4, label="QQQ al-tut")
        ax.plot(x, k["eq"].values, color=USTA, lw=2.2, label=_y()["ad"].title())
        ax.set_yscale("log")
        def _para(v, _p):
            # Türkçe binlik ayracı. "B" (bin) İngilizce "billion" gibi okunuyordu.
            if v >= 1e6:
                return f"${v/1e6:.1f}M".replace(".", ",")
            return "$" + f"{v:,.0f}".replace(",", ".")
        ax.yaxis.set_major_formatter(FuncFormatter(_para))
        # log eksende ara etiketler (2×10⁴ gibi) sızıyordu
        ax.yaxis.set_minor_formatter(NullFormatter())
        ax.grid(True, which="major", color=IZGARA, lw=.6, alpha=.8)
        ax.grid(False, which="minor")
        for s in ax.spines.values():
            s.set_color(IZGARA)
        ax.tick_params(colors=SOLUK, labelsize=8.5)
        m, mq, mt = k["m"], k["mq"], k["mt"]
        ax.set_title(f"{k['ad']}   {_y()['ad'].title()} {m['roi']:+.0f}%   ·   QQQ {mq['roi']:+.0f}%   ·   TQQQ {mt['roi']:+.0f}%",
                     color=METIN, fontsize=10.5, fontweight="bold", pad=9)
        ax.text(.015, .965, f"en derin çukur:  Usta-5 {m['maxdd']:.0f}%   QQQ {mq['maxdd']:.0f}%   TQQQ {mt['maxdd']:.0f}%",
                transform=ax.transAxes, va="top", color=SOLUK, fontsize=8)
    axes[0][0].legend(facecolor=YUZEY, edgecolor=IZGARA, labelcolor=METIN,
                      fontsize=8.5, loc="lower right")
    fig.suptitle(f"{_y()['ad']}   ·   $10.000 ne olurdu?   (log eksen)",
                 color=METIN, fontsize=13.5, fontweight="bold", y=.985)
    fig.text(.5, .012, f"sinyal QQQ → işlem TQQQ · son bar {karne[0]['cal'][-1].date()} · "
             "geçmiş performans gelecek getiriyi garanti etmez",
             ha="center", color=SOLUK, fontsize=8)
    fig.tight_layout(rect=[0, .028, 1, .965])
    fig.savefig(yol, dpi=135, facecolor=ZEMIN)
    plt.close(fig)
    return yol


def tg_foto(yol, altyazi):
    tok, chat = _gizli("TELEGRAM_BOT_TOKEN"), _gizli("TELEGRAM_CHAT_ID")
    if not (tok and chat):
        raise RuntimeError("Telegram gizli anahtarları yok")
    sinir = "----------usta5" + os.urandom(8).hex()
    gövde = []
    for ad, deg in (("chat_id", str(chat)), ("caption", altyazi), ("parse_mode", "HTML")):
        gövde.append(f"--{sinir}\r\nContent-Disposition: form-data; name=\"{ad}\"\r\n\r\n{deg}\r\n".encode())
    gövde.append(f"--{sinir}\r\nContent-Disposition: form-data; name=\"photo\"; "
                 f"filename=\"usta5.png\"\r\nContent-Type: image/png\r\n\r\n".encode())
    gövde.append(open(yol, "rb").read())
    gövde.append(f"\r\n--{sinir}--\r\n".encode())
    veri = b"".join(gövde)
    req = urllib.request.Request(TG.format(tok=tok, method="sendPhoto"), data=veri)
    req.add_header("Content-Type", f"multipart/form-data; boundary={sinir}")
    with urllib.request.urlopen(req, timeout=90) as r:
        out = json.load(r)
    if not out.get("ok"):
        raise RuntimeError(f"Telegram foto reddetti: {out}")
    return out

if __name__ == "__main__":
    main()
