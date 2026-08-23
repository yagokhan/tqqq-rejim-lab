# 🏆 Usta-5 — ölçümle seçilmiş bileşenlerin birleşimi

**Tarih:** 2026-08-23
**Dosyalar:** `master_lab.py` · `test_master_lab.py` · `POST /api/usta` · dashboard 7. yöntem
**Kardeşler:** Sarkaç-14 · Rejim-5 · Makro-5 · Deney-5 · Belge-5

## Amaç

Beş mevcut TQQQ yönteminin parçalarını **aynı motorda** tek tek açıp kapatarak
ölçmek ve kazanan bileşenleri tek bir yöntemde birleştirmek. Yeni bir fikir
değil; mevcut fikirlerin ölçülmüş en iyi kombinasyonu.

Kullanıcının kararları: **risk-ayarlı optimize et** (ham getiri değil) ·
**Belge'nin 5 piyasa faktörü kalsın** · **şimdilik yalnız dashboard**.

## Ölçüm tabanı

Tam dönem 2010-02-11 → 2026-08-21 (4157 işlem günü, TQQQ'nun tüm ömrü),
$10.000, ölçüt **CAGR/DD** (çok yıllı bileşikte ROI/MaxDD yanıltır).

### Mevcut yöntemler, ortak zeminde

| yöntem | CAGR | MaxDD | CAGR/DD | Sharpe |
|---|---|---|---|---|
| Sarkaç-14 | %23,6 | −%74,9 | 0,31 | 0,70 |
| Rejim-5 | %26,8 | −%61,7 | 0,43 | 0,76 |
| Makro-5 | %47,8 | −%56,7 | 0,84 | 1,03 |
| Belge-5 | %46,8 | −%55,0 | 0,85 | 1,13 |
| Deney-5 | %54,4 | −%42,1 | 1,29 | 1,24 |
| QQQ al-tut | %18,4 | −%35,6 | 0,52 | 0,92 |

### Faktör setleri — AYNI motorda (fark yalnız skordan)

Skorsuz taban **0,74**.

| set | CAGR/DD | net katkı |
|---|---|---|
| deney (8568'li aramanın kazananı) | 1,29 | +0,56 |
| **belge (piyasa 5)** | **0,91** | **+0,17** |
| makro (FRED 5) | 0,84 | +0,11 |
| rejim (fiyat 5) | 0,45 | **−0,29** |

### Bileşen ablasyonu (taban: belge skoru, 0,91)

| bileşen | kapatınca | katkı |
|---|---|---|
| **dip alımı** | 0,58 | **+0,33** ← en büyük tek bileşen |
| rejim skoru | 0,74 | +0,17 |
| yarım satış | 0,89 | +0,02 (Sharpe 1,09→1,19) |
| gelişen hafta okuması | 0,89 | +0,02 |

### Oynaklık hedefleme

`oran = min(1, hedef / TQQQ'nun 20 günlük yıllıklaştırılmış oynaklığı)`,
sapma bandı %20. Giriş/çıkış kuralları **değişmez**, yalnız pozisyon büyüklüğü.

Izgara (belge skoru): %25→0,89 · %30→0,97 · **%35→0,98** · %40→0,96 ·
%50→0,86 · %65→0,89 → **plato, uçurum değil.**

**Kontrol sınavı** (aynı çukurda "sadece daha az tut" ne verir): her seviyede
+1,5…+7,7 CAGR puanı önde. Kaldıraç kısmakla açıklanamıyor → zekâ içeriyor.

MaxDD −%60,9 → −%38,6.

## Karar: alınanlar

1. **Omurga** — Makro-5/Belge-5 ile birebir aynı yedi kural. Değiştirilmedi.
2. **Skor** — Belge'nin 5 piyasa faktörü (`belge_lab`'den içe aktarılır):
   KRE `HYG toplam getirisi > EMA200` · GEN `QQQE > EMA200` ·
   DOL `DTWEXBGS < EMA100` · REE `DFII10 20g değişim ≤ 0` ·
   LİK `(WALCL − WTREGEN − RRPONTSYD) 20g artıyor`.
   Skor = yeşil ÷ hesaplanabilir, 5 gün ortalama.
3. **Dolum** — aynı barın kapanışı.
4. **Haftalık RSI** — her günün kapanışıyla (gelişen).
5. **Oynaklık hedefleme %35**, bant %20, pencere 20 gün. *Şartnameye EK.*
6. **Nakit faizi** — FRED DTB3, ACT/360. Katkı +0,8 CAGR puanı.
7. **İşlem maliyeti** — 5 bps varsayılan.

## Karar: alınmayanlar ve sebepleri

**Deney-5 faktör seti (1,29).** Ham sayı en iyi. Reddedildi: tek serisi
değiştirilmiş 65 komşunun **hiçbiri** tepeye ulaşamıyor (komşu medyanı 1,00) ve
oynaklık hedeflemesiyle **kötüleşiyor** (1,29 → 1,03). Sağlam bir kenar
birleşir; bu birleşmiyor.

**min(belge, makro) "iki skor da onaylasın" (1,22).** En iyi görünen adaydı.
Reddedildi, iki ayrı testle:
- **Operatör genelleşmiyor:** min(belge,deney) 1,04 · min(makro,deney) 1,05 ·
  min(belge,rejim) 0,58 · min(makro,rejim) 0,51. Yalnız bu eşleşme iyi.
- **Sadece eşik yükseltmesi:** belge tek başına, giriş eşiği %60 → **1,18**
  (piyasada %85,9 vs min'in %87,0). Yani "ikisi de onaylasın" bilgisi değil,
  kılık değiştirmiş bir eşik değişikliği.

**Ertesi-gün-açılış dolumu.** 4,5-6,7 CAGR puanı yiyor. Konvansiyon, kenar değil.

**Rejim-5'in fiyat faktörleri.** Skorsuz tabanın 0,29 altında.

## Sonuç

| | CAGR | MaxDD | CAGR/DD | Sharpe |
|---|---|---|---|---|
| **Usta-5** (5 bps, faiz açık) | **%38,2** | **−%38,7** | **0,99** | **1,13** |
| Makro-5 | %47,8 | −%56,7 | 0,84 | 1,03 |
| Belge-5 | %46,8 | −%55,0 | 0,85 | 1,13 |
| QQQ al-tut | %18,4 | −%35,6 | 0,52 | 0,92 |

Piyasada %87 · ortalama pozisyon %66 · 195 dengeleme · faiz $74.469 ·
maliyet $12.868 · son sermaye $2.102.661.

**Jitter 5/5** (0,98 · 1,17 · 1,27 · 1,28 · 1,22 — beş başlangıçta da QQQ üstü).
**Pencereler:** 0,82 · 1,19 · 1,46 · 1,45.
**Maliyet duyarlılığı:** 0 bps → 0,98 · 5 → 0,98 · 10 → 0,96.

## Mimari

`master_lab.py` **bağımsız** bir motordur ama kopyalamaz:
- `tqqq_rejim`'den: `ema`, `weekly_rsi_daily`, `_monthly_table`, `_num`
- `belge_lab`'den: `FAKTORLER`, `NEDEN`, `regime_score`, `_data`

Belge-5 ve Makro-5 **değiştirilmedi** — o iki yöntemin tek değeri sırasıyla
belgeye ve şartnameye sadakatleri; içlerine yeni kural koymak onları bozardı.

Eşikler `master_lab`'de yerel olarak tanımlı ama `test_kural_sabitleri_ayrismasin`
bunların `tqqq_rejim`'inkilerle aynı kaldığını doğruluyor → sessiz ayrışma
imkânsız.

## Test

`test_master_lab.py`, 13 test. En kritik ikisi:
- **`test_referansla_birebir`** — oynaklık katmanı kapalı + maliyet 0 + faiz
  kapalıyken Usta-5, `tqqq_rejim.backtest` ile **sent sent** aynı sonucu verir
  (son sermaye farkı < 1e-6, işlem defterleri birebir). Döngü sıfırdan
  yazıldığı için tüm kural mantığını tek testle referansa bağlar.
- **`test_look_ahead_yonu`** — sinyal ileri kaydırılınca iyileşmeli,
  geciktirilince kötüleşmeli.

Ayrıca: maliyet getiriyi düşürür · faiz yalnız nakde işler · oynaklık hedefi
pozisyonu küçültür ve çukuru derinleştirmez · aynı barda çıkış+giriş yok ·
yarım satış pozisyon başına bir kez · eşitlik işlem tetiklemez · NaN skor
işlem açtırmaz · bileşiksiz kontrol kolu · API sözleşmesi + katı JSON ·
geçersiz girdi ValueError.

## Bilinen zayıflıklar — gizlenmiyor

1. **2010-2015 penceresinde 0,82; QQQ aynı pencerede 1,08.** Sebep: QQQE
   2012-03-21'de başlıyor, skor o dönemde **dört** faktörle koşuyor. Yöntem o
   pencerede kıyası kaybediyor.
2. **Faktör seti dış kaynaklı.** Kaynak belge kendi içinde 24 alternatif
   denediğini yazıyor → **seçim yanlılığı devralınmıştır.**
3. **Oynaklık hedefleme şartnameye EKTİR** (orijinalde yeniden dengeleme yoktu).
4. **Tek yol.** Her şey tek bir 16,5 yıllık gerçekleşme üzerinde ölçüldü;
   gerçek beklenti bu rakamların **altındadır**.
5. **Birini-çıkar:** likidite −0,12 · dolar −0,08 · reel −0,08 · genislik −0,05 ·
   **kredi +0,04** (çıkarmak İYİLEŞTİRİYOR). Hiçbir faktör tek başına baskın
   değil (sağlıklı), ama kredi faktörü sorgulanabilir — kaynak belge onu en
   değerli faktör sayıyor, bizim ölçümümüz tersini söylüyor. Değiştirilmedi.

## Kapsam dışı

Canlı sinyal üretimi, Telegram uyarısı, FRED vintage (ALFRED) verisi,
gerçek zamanlı veri gecikmesi kontrolü. Kullanıcı "şimdilik dashboard" dedi.
