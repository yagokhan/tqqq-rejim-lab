# 🧭 Rejim-5 — QQQ rejim skoruyla TQQQ al-sat (2026-08-22)

Kullanıcı şartnamesi ("TQQQ REJİM STRATEJİSİ") birebir kuruldu. Sinyaller
**QQQ**'dan, işlemler **TQQQ**'da. Dosyalar: `rejim_lab.py` ·
`test_rejim_lab.py` (30 test) · `server.py` `/api/rejim` · `backtest.html`
3. yöntem.

## Şartnamenin karşılıkları

| madde | kural | kod |
|---|---|---|
| 1 | normal alım: skor ≥%50 **ve** QQQ>EMA200 **ve** hRSI>50 | `backtest()` giriş bloğu |
| 2 | dip alımı: hRSI<40 **ve** skor ≥%20 (EMA200 aranmaz) | aynı blok, dip ÖNCE denenir |
| 3 | normal çıkış: skor<%30 **veya** QQQ<EMA200 **veya** hRSI<45 — biri yeter, kısmi yok | `why` zinciri |
| 4 | dip çıkışı: skor<%10 **veya** zarar>%30 **veya** 60g toparlanma yok; EMA200 altı tek başına çıkış değil, QQQ EMA200'ü geri alınca kural yeniden aktif | `ema_rearmed` bayrağı |
| 5 | %100 kârda yarısı satılır, pozisyon başına **bir kez**, kalan normal taşınır | `half` bayrağı + `_sell(frac=0.5)` |
| 6 | skor bantları (%50/%30/%20/%10) | eşikler parametre |
| 7 | histerezis: RSI 45/50 · skor %30/%50 | `run_api` **doğrulaması** — çıkış eşiği girişten büyükse 400 |

## Şartnamede boş bırakılan iki yer

**A) 5 faktör.** Şartname "5 ekonomik/piyasa faktörü, eşit ağırlık" diyor ama
faktörleri saymıyor. Seçim (hepsi günlük, fiyat-temelli, yeniden-yayınlanmayan):

| # | faktör | kural | açık gün oranı |
|---|---|---|---|
| 1 | trend | SPY > SMA200(SPY) | %76 |
| 2 | genişlik | RSP/SPY > SMA50 | %49 |
| 3 | kredi | HYG/IEF > SMA50 | %56 |
| 4 | oynaklık | VIX < SMA50(VIX) | %60 |
| 5 | iştah | XLY/XLP > SMA50 | %58 |

Ham skor ∈ {0,20,40,60,80,100}, 5 günlük ortalamayla yumuşatılır.

**Neden makro seri yok (ölçüldü):** FMP planında `stable/treasury-rates`
2008-2026 istendiğinde **62 satır** (son ~3 ay) döndü;
`stable/economic-indicators?name=unemploymentRate` **boş liste**;
`v4/treasury` **403**. 2010'dan başlayan backtest bunlarla kurulamaz. Ayrıca
işsizlik/enflasyon serileri gecikmeli yayınlanıp geriye dönük düzeltilir —
tarihi seriyi olduğu gibi kullanmak look-ahead sokar. Fiyat serileri o günün
kapanışında kesindir. ([[swing2-pit-survivorship]]'teki "plan gerçeği" deseninin
tekrarı.)

**B) "60 günde toparlanma".** Toparlanma = fiyatın giriş fiyatının üstüne
dönmesi. 60 işlem günü doldu ve hâlâ zarardaysa → çık.

## Haftalık RSI — gelişen hafta

`weekly_rsi_daily(mode="developing")`: içinde bulunulan haftanın kapanışı = o
günkü kapanış. Wilder özyinelemesi son kapanmış haftadan devam ettirilir:

    Δ = bugünkü kapanış − son kapanmış haftanın kapanışı
    up_t = a·max(Δ,0) + (1−a)·up[son kapanmış hafta]

Hafta içinde değer değişir (TradingView'de canlı görülen davranış) ama **her an
yalnız o ana kadarki veriyi** kullanır → look-ahead yok. **Doğrulandı:** haftanın
son işlem gününde gelişen değer, o haftanın kapanmış RSI'ına eşit (1023 haftada
maks fark 0,0). `mode="closed"` katı alternatif olarak duruyor.

## Sonuç (2010-02-11 → 2026-08-20, $10k, komisyon+8bps kayma)

| | ROI | CAGR | MaxDD | **CAGR/DD** | Sharpe | işlem | piyasada |
|---|---|---|---|---|---|---|---|
| 🧭 Rejim-5 | +4.922% | 26,8% | −61,7% | **0,43** | 0,76 | 60 | %81 |
| QQQ al-tut (KIYAS) | +1.526% | 18,4% | −35,6% | **0,52** | 0,92 | 1 | %100 |
| TQQQ al-tut (ref) | +32.458% | 41,9% | −81,8% | 0,51 | 0,88 | 1 | %100 |

**Ham getiride QQQ'yu 3'e katlıyor, risk-ayarlı geçemiyor.** Pencereler: 2/5
(2016-2019 ✅ · 2020-2022 ✅). **Jitter 0/5** — 5 farklı başlangıçta da QQQ'nun
altında, ortalama −0,08. Sonuç kararlı ve tekrarlanabilir; sorun gürültü değil.

## Teşhis — çukur nereden geliyor

Tüm başlangıçlarda MaxDD **aynı olay**: 2021-11-19 → 2022-06-16, −%61,7
(toparlanma 727 gün). Aynı pencerede QQQ −%32,8, TQQQ −%75,3 → sistem kaldıraçlı
enstrümanı bir miktar koruyor ama yeterince değil.

**Dip kuralı suçlu DEĞİL:** dip kapalıyken MaxDD −%60,2 (yalnız 1,5 puan sığ) ama
çukur 2023-05'e kadar UZUYOR. Dip kapalı defterde 2022-2023'te EMA200 çevresinde
**testere zinciri** var: −%9,9 · −%7,0 · −%6,2 · −%8,5 · −%5,2 · −%3,5 · −%5,5.
Yani çukur = tek −%27,8'lik normal işlem + EMA200 sınırında ardışık küçük kesikler.

## Varyantlar (hiçbiri canon geçmiyor, kayıt için)

| | CAGR | MaxDD | CAGR/DD |
|---|---|---|---|
| şartname (varsayılan) | 26,8% | −61,7% | 0,43 |
| dip alımı KAPALI | 22,3% | −60,2% | 0,37 |
| dip → terfi | 27,8% | −61,7% | 0,45 |
| haftalık RSI kapanmış hafta | 28,1% | −65,8% | 0,43 |
| yarım satış KAPALI | 26,7% | −61,7% | 0,43 |
| yumuşatma 1 gün | 30,8% | −62,7% | 0,49 |
| yumuşatma 10 gün | 30,5% | −64,1% | 0,48 |

**Dip kuralı kazandırıyor** (0,43 vs 0,37) — şartnamenin en değerli parçası.
Yarım satış risk-ayarlı **nötr**. Yumuşatma 5 optimum değil ama 1/10'a kaymak
parametre uydurmaktır; şartname 5 diyor, 5 kaldı.

**Faktör ablasyonu** (biri çıkarılınca CAGR/DD farkı): oynaklık **−0,15** (en
değerli) · genişlik −0,05 · trend +0,07 · kredi +0,06 · iştah **+0,12**.
XLY/XLP'yi atmak 0,55 veriyor (QQQ'nun 0,52'sini geçer) — ama bu 5 denemeden en
iyisini seçmektir, canon değil. Kayda geçti, değiştirilmedi.

## Arayüz

`backtest.html` yöntem seçicisine 3. seçenek. 16 parametre alanı (eşikler,
EMA/RSI uzunlukları, dip zarar stopu, toparlanma penceresi, yarım satış eşiği,
yumuşatma, dip aç/kapa, dip terfi, haftalık RSI okuması). Grafik iki panel:
üstte QQQ + EMA200 + **yeşil ▲ normal alım / mavi ▲ dip alımı / kırmızı ▼ satış /
turuncu ◆ yarım satış**; altta rejim skoru + haftalık RSI + eşik çizgileri.
`sig-note`'ta son günün **faktör fotoğrafı** (✅/❌ beşli).

## Doğrulama

- `test_rejim_lab.py` **30 test**: gösterge doğruluğu + 3 ayrı look-ahead kanıtı
  (haftalık RSI · rejim skoru · backtest), şartnamenin her maddesi için ayrı kural
  testi (kontrollü sentetik seri, gösterge monkeypatch'li), histerezis koruması,
  **katı JSON** (`allow_nan=False`).
- Tarayıcısız arayüz testi (`render_test.js` deseni): sahte DOM + sahte Chart.js
  ile GERÇEK payload üzerinde `renderBacktest()`. İşaret sayıları API ile tutuyor
  (32 AL = 20 normal + 12 dip · 31 SAT · 3 yarım). Sarkaç yolu regresyon testinden
  geçti.
- Canlı HTTP: `/api/rejim` 200 · tarayıcı-katı `JSON.parse` OK · histerezis
  ihlali 400 döndürüyor · `/api/sarkac` bozulmadı.

**Canlı Qulla-21 etkilenmedi** — ayrı dosya, ayrı veri, ayrı cache.
