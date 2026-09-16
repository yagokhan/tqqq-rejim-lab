# TQQQ Rejim Lab

Kaldıraçlı bir ürün (**TQQQ**, 3× NASDAQ-100) üzerinde rejim-tabanlı al-sat
yöntemlerinin tasarım ve test laboratuvarı. Sinyaller **QQQ** üzerinden
üretilir, işlemler **TQQQ**'da yapılır.

Amaç yüksek getiri değil, **kötü dönemde içeride olmamak** — kaldıraçlı üründe
hesabı silen şey budur.

> Bu bir strateji tasarım ve test aracıdır, **yatırım tavsiyesi değildir**.
> Bütün rakamlar geçmiş veriye dayanır ve geleceği garanti etmez.
> Kaldıraçlı ETF'ler sermayenin tamamının kaybına yol açabilir.

## Altı yöntem

Hepsi aynı kıyasa (QQQ al-tut) ve aynı risk ölçütüne (**CAGR/DD** = yıllık
bileşik getiri ÷ en derin çukur) göre raporlanır. Çok yıllı bileşikte
ROI/MaxDD yanıltır, o yüzden karşılaştırma CAGR/DD ile yapılır.

Tam dönem 2010-02-11 → 2026-08-21 (4157 işlem günü, TQQQ'nun tüm ömrü):

| yöntem | CAGR | MaxDD | **CAGR/DD** | Sharpe |
|---|---|---|---|---|
| 🏆 **Usta-5** | %38,2 | **−%38,7** | **0,99** | 1,13 |
| 🌐 Makro-5 | %47,8 | −%56,7 | 0,84 | 1,03 |
| 🧾 Belge-5 | %46,8 | −%55,0 | 0,85 | 1,13 |
| 🔬 Deney-5 | %54,4 | −%42,1 | 1,29 ⚠️ | 1,24 |
| 🧭 Rejim-5 | %26,8 | −%61,7 | 0,43 | 0,76 |
| 🔔 Sarkaç-14 | %23,6 | −%74,9 | 0,31 | 0,70 |
| QQQ al-tut *(kıyas)* | %18,4 | −%35,6 | 0,52 | 0,92 |

**🏆 Usta-5** (`master_lab.py`) — diğerlerinin parçaları aynı motorda tek tek
ölçülüp kazananlar birleştirildi. Önerilen yöntem budur.

**🌐 Makro-5** (`tqqq_rejim.py`) — kullanıcı şartnamesine harfiyen sadık,
**sıfır maliyetli** sürüm; rejim skoru 5 FRED makro serisinden.

**🔬 Deney-5** (aynı motor, `macro_set="deney"`) — 18 serilik havuzda
C(18,5)=8568 kombinasyon aranarak bulunan set. **Deneyseldir**: tek serisi
değiştirilmiş 65 komşunun hiçbiri tepeye ulaşamıyor (yalıtılmış tepe) ve
oynaklık hedeflemesiyle kötüleşiyor. Karar vermek için değil, kayıt için.

**🧾 Belge-5** (`belge_lab.py`) — dışarıdan gelen bir strateji belgesinin
birebir uygulaması: ertesi gün açılış dolumu, 5 bps maliyet, nakde bono faizi,
"hesaplanabilir payda" skoru, 5 piyasa faktörü.

**🧭 Rejim-5** (`rejim_lab.py`) — aynı kurallar, fiyat-temelli 5 faktör, tüm
eşikler ayarlanabilir. Ölçüm sonucu: bu faktör seti skorsuz tabandan **kötü**.

**🔔 Sarkaç-14** (`sarkac_lab.py`) — QQQ'nun RSI salınımıyla al-sat; en basit
yöntem, kıyas tabanı olarak duruyor.

## Kurallar (Usta-5 / Makro-5 / Belge-5 / Deney-5 ortak)

```
NORMAL GİRİŞ  rejim skoru ≥ %50  VE  QQQ > EMA200  VE  haftalık RSI > 50
DİP GİRİŞİ    haftalık RSI < 40  VE  rejim skoru ≥ %20     ← EMA200 aranmaz
YARIM SATIŞ   %100 kârda pozisyonun yarısı (pozisyon başına bir kez)
ÇIKIŞ         skor < %30  VEYA  QQQ < EMA200  VEYA  haftalık RSI < 45
DİP MODU      dip alımından sonra EMA200 çıkışı askıda; fiyat ortalamayı geri
              alınca yeniden kurulur. Askıdayken üç koruma: skor < %10 ·
              zarar > %30 · 60 günde toparlanmama.
HİSTEREZİS    RSI 45/50 · skor %30/%50 (ayrı bekleme süresi yok)
```

Karar barın kapanışında verilir, dolum aynı kapanıştan yapılır (Belge-5 hariç:
o belgeye uyarak ertesi gün açılıştan doldurur). Aynı barda hem çıkış hem giriş
olmaz. Karşılaştırmalar kesindir (`>` / `<`); eşitlik işlem tetiklemez.

## Ölçümden çıkan üç sonuç

**1. Asıl iş dip alımında.** Usta-5'te dip kuralını kapatmak CAGR/DD'yi
0,91'den **0,58**'e düşürüyor — tek bir bileşen olarak en büyük katkı.

**2. Rejim skoru marjinal.** Skorsuz taban 0,74. En iyi meşru faktör seti
(belge) 0,91, makro 0,84, fiyat-temelli 0,45. Sofistike faktör aramaları
(252 ve 8568 kombinasyon) sağlam bir aday üretmedi.

**3. Çukuru kapatan şey filtre değil, boyutlandırma.** Günlük oynaklık
hedefleme MaxDD'yi −%60,9'dan −%38,6'ya indiriyor, ızgarası plato, ve "sadece
daha az tut" kontrol kolunu her seviyede +1,5…+7,7 CAGR puanı geçiyor.

## Kurulum ve çalıştırma

```bash
pip install numpy pandas pytest
export FMP_API_KEY=...          # veya ~/.portfolio_keys.json içine {"FMP_API_KEY": "..."}
PORT=8060 python3 server.py     # → http://127.0.0.1:8060
```

`HOST` ile bağlanılacak arayüz seçilir: varsayılan `0.0.0.0` (aynı ağdaki
telefondan da açılır), `HOST=127.0.0.1` yalnız bu makineye kapatır.

**Kalıcı yerel servis** (systemd kullanıcı servisi — oturum kapansa da yaşar):

```bash
cp deploy/tqqq-pano.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now tqqq-pano
loginctl enable-linger $USER        # yeniden başlatmadan sonra da açılsın
```

Sonra `http://localhost:8071`. Aynı ağdaki telefondan/tabletten de açılır:
`http://<makine-adı>.local:8071` (mDNS — IP değişse de çalışır) veya doğrudan LAN IP'si.
Yalnız bu makineye kapatmak için servis dosyasına `Environment=HOST=127.0.0.1` ekle.

Yönetim: `systemctl --user {status,restart,stop} tqqq-pano`,
günlük: `journalctl --user -u tqqq-pano -f`.

Komut satırından tek yöntem:

```bash
python3 master_lab.py                      # 🏆 Usta-5
python3 tqqq_rejim.py --source fred        # 🌐 Makro-5
python3 belge_lab.py --wmode closed        # 🧾 Belge-5 + belge doğrulaması
```

Veri: fiyatlar **FMP**, makro/faiz serileri **FRED** (anahtar gerekmez).

### Belge-5'te veri kaynağı yedeği

Belge-5'in FMP'ye bağımlılığı yalnız dört seri: QQQ/TQQQ açılış-kapanış ve
HYG/QQQE temettü dahil kapanış. FMP kotası dolduğunda (16 Eylül 2026) cron
düştüğü için **Yahoo Finance yedeği** eklendi:

```bash
python3 belge_lab.py                       # oto: FMP, gelmezse Yahoo (varsayılan)
python3 belge_lab.py --kaynak fmp          # yalnız FMP (yedeğe düşmez)
python3 belge_lab.py --kaynak yahoo        # yalnız Yahoo (AYRI önbelleğe yazar)
```

Ölçülen parite — aynı pencere (→ 2026-08-21), `--wmode closed`:

| ölçüt | FMP | Yahoo |
|---|---:|---:|
| işlem günü | 4157 | 4157 |
| giriş · çıkış | 34 · 33 | 34 · 33 |
| yarım satış | 8 | 8 |
| ort. pozisyon | %68,6 | %68,61 |
| MaxDD | −%55,0 | −%54,97 |
| CAGR | %46,8 | %45,79 |

Durum makinesinde tek kayma yok; CAGR'daki 1 puan **açılış baskısı
konvansiyonundan** (Yahoo'nun açılışı, en kötü 8 günün hepsinde FMP'nin kendi
[Düşük, Yüksek] aralığının içinde kaldı — veri hatası değil). Canlı takip
penceresinde (26 Mart → 14 Eylül 2026) iki kaynağın equity'si **$18.858,7628 vs
$18.858,7621** — pratikte ayırt edilemez.

Yahoo yedeğine düşülen koşu `stderr`'e uyarı yazar ve kullanılan kaynak
önbelleğe `kaynak` alanı olarak işlenir.

**Bağımlılık: `yfinance`.** Yahoo'nun v8 chart ucu çerez + crumb oturumu
istiyor; 16 Eylül 2026'da ölçüldü — aynı IP'den yfinance 200 dönerken tarayıcı
User-Agent'lı ama cookie'siz çıplak istek 60 dakika boyunca kesintisiz 429
döndürdü. Yani bu bir hız sınırı değil, oturum şartı. O oturumun kurallarını
bakımlı tutan yfinance olduğu için indirme oradan geçiyor
(`belge_lab._yahoo_indir`). Geçici hatada 4 deneme, katlanan beklemeyle.

Yahoo seans içinde bugünün **yarım barını** da döndürür (FMP'nin EOD ucu
döndürmez); kapanmamış son bar atılıyor. Sabit 16:00 varsayımı yerine Yahoo'nun
kendi seans sonu okunuyor, yoksa yarım gün kapanışlarında (Şükran ertesi, Noel
arifesi, 3 Temmuz) geçerli bar atılırdı.

## Günlük kâğıt takibi (Telegram)

`paper_takip.py` seçili yöntemi 1 Haziran 2026'dan bugüne koşturur, defteri
`~/.paper_<yöntem>.json`'a yazar ve Telegram'a günlük rapor gönderir.

```bash
python3 paper_takip.py                    # takip edilen yöntem (belge · günlük RSI)
python3 paper_takip.py --yontem usta      # Usta-5
python3 paper_takip.py --yontem belgeresmi # Belge-5'in belgeye birebir hâli
python3 paper_takip.py --karne            # 1/2/5/10 yıllık grafikli karne
python3 paper_takip.py --dry-run          # göndermeden ekrana bas
```

Her yöntemin **ayrı defteri** var; takip edilen yöntemi değiştirmek eskisinin
geçmişini silmez. Geçmiş **kilitli**: kapanmış bir işlem sonradan değişirse
üzerine yazılmaz, rapora uyarı düşer.

Cron: `30 0 * * 2-6` (00:30 TR = 17:30 ET, Pzt-Cum kapanışları).

## Test

```bash
python3 -m pytest -q                       # 112 test
PORT=8060 python3 server.py & node test_arayuz.js   # başsız arayüz testi
```

Motor testlerinin en değerlisi `test_master_lab.py::test_referansla_birebir`:
Usta-5'in oynaklık katmanı kapalı + maliyetsiz + faizsizken savaşta denenmiş
`tqqq_rejim.backtest` ile **sent sent** aynı sonucu vermesini şart koşar.
`test_belge_lab.py::test_gelecegi_degistirmek_gecmisi_degistirmez` ise
look-ahead'i doğrudan ölçer: serinin son 60 barı değiştirilince öncesindeki
sermaye eğrisi ve işlem defteri birebir aynı kalmalı.

## Dosyalar

| dosya | ne |
|---|---|
| `master_lab.py` | 🏆 Usta-5 motoru |
| `tqqq_rejim.py` | 🌐 Makro-5 + 🔬 Deney-5 motoru |
| `belge_lab.py` | 🧾 Belge-5 motoru |
| `rejim_lab.py` | 🧭 Rejim-5 motoru |
| `sarkac_lab.py` | 🔔 Sarkaç-14 motoru |
| `makro_grid.py` · `makro_grid18.py` | makro kombinasyon aramaları (252 ve 8568) |
| `dd_lab.py` | maksimum düşüş çözümü araştırması |
| `veri.py` | FMP indirme katmanı (tek veri noktası) |
| `server.py` · `backtest.html` | dashboard |
| `docs/superpowers/specs/` | tasarım notları |

## Bilinen sınırlar

- Test **2010'da başlıyor**; TQQQ daha eski değil. 2000 ve 2008 çöküşleri bu
  veride yok.
- **Çok sayıda varyant denendi.** Gerçek beklenti bu tablodaki rakamların
  altındadır.
- Usta-5'in faktör seti dış kaynaklı bir belgeden geliyor ve o belge kendi
  içinde 24 alternatif denediğini yazıyor → **seçim yanlılığı devralınmıştır.**
- Usta-5, 2010-2015 penceresinde QQQ al-tut'un altında (0,82 vs 1,08); sebebi
  QQQE'nin 2012-03-21'de başlaması ve skorun o dönem dört faktörle koşması.
- FRED serileri geriye dönük **revize edilir**; bugünkü değerler o gün
  yayımlanan rakamlar değildir. Gerçek-zamanlı vintage (ALFRED) kullanılmadı.
- Vergi ve ETF ihraççı riski modellenmedi.
