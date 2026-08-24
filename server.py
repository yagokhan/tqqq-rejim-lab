#!/usr/bin/env python3
"""TQQQ Rejim Lab — minimal API + statik sunucu.

Altı yöntemin tamamı aynı yanıt sözleşmesini kullanır → arayüzde ortak render.
Veri çekme ve alım-satım mantığı motorlarda; bu sunucu yalnız yönlendirir.

  POST /api/sarkac              → sarkac_lab.run_api(params)  (🔔 Sarkaç-14)
  POST /api/rejim               → rejim_lab.run_api(params)   (🧭 Rejim-5)
  POST /api/makro               → tqqq_rejim.run_api(params)  (🌐 Makro-5)
  POST /api/deney               → tqqq_rejim.run_api(macro_set="deney")  (🔬 Deney-5)
  POST /api/belge               → belge_lab.run_api(params)   (🧾 Belge-5)
  POST /api/usta                → master_lab.run_api(params)  (🏆 Usta-5)
  GET  /api/history/<SYM>       → işlem detay grafiği için günlük OHLCV
  GET  /                        → backtest.html (statik)

Yanıt zenginleştirmesi: her işleme MFE (görülen maks kâr) ve MAE (maks zarar)
eklenir — bkz. `_islem_uclari`. Tek yerde hesaplanır ki işlem tablosu ile
mum grafiği aynı sayıyı göstersin.

FMP anahtarı: env FMP_API_KEY · ~/.portfolio_keys.json (FMP_API_KEY).
Çalıştırma:  PORT=8060 python3 server.py
"""
import datetime
import http.server
import json
import os
import sys
import urllib.parse

PORT = int(os.environ.get("PORT", "8060"))
# Bağlanılacak arayüz. Varsayılan 0.0.0.0 (LAN'dan da erişilir); yalnız bu
# makineden erişilsin istiyorsan HOST=127.0.0.1 ver.
HOST = os.environ.get("HOST", "0.0.0.0")
DIRECTORY = os.path.dirname(os.path.abspath(__file__))
if DIRECTORY not in sys.path:
    sys.path.insert(0, DIRECTORY)


def _json_safe(o):
    """inf/-inf/NaN → None; dict/list içinde özyinelemeli."""
    import math
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: _json_safe(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_json_safe(v) for v in o]
    return o


def _html_mtime():
    """backtest.html'in DİSKTEKİ değişiklik zamanı (epoch sn).

    Tarayıcıdaki sekme sayfayı yüklediği andaki sürümü tutar; dosya sonradan
    değişirse sekme eskir ve kullanıcı "çalışmıyor" görür (eski JS koşar).
    Sayfa bu değeri kendi Last-Modified'ıyla karşılaştırıp uyarır."""
    try:
        return int(os.path.getmtime(os.path.join(DIRECTORY, "backtest.html")))
    except Exception:
        return 0


def _load_keys():
    """env > .env > ~/.portfolio_keys.json (mevcut env'i ezmez)."""
    envf = os.path.join(DIRECTORY, ".env")
    if os.path.exists(envf):
        try:
            for line in open(envf):
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
        except Exception:
            pass
    kp = os.path.expanduser("~/.portfolio_keys.json")
    if os.path.exists(kp):
        try:
            for k, v in (json.load(open(kp)) or {}).items():
                if k and v and not os.environ.get(k):
                    os.environ[k] = str(v)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# İŞLEM UÇLARI (MFE/MAE) — "işlem sırasında görülen maks kâr / maks zarar"
# ---------------------------------------------------------------------------
# Tek yerde hesaplanır ki İŞLEM TABLOSU ile MUM GRAFİĞİ aynı sayıyı göstersin.
# Tanım: pozisyonun tutulduğu takvim aralığında (giriş ve çıkış GÜNLERİ dahil)
# günlük YÜKSEK/DÜŞÜK'ten ölçülen en iyi/en kötü fiyatın giriş fiyatına oranı.
# Gün içi dolum saati bilinmediği için giriş/çıkış barları tamamen sayılır —
# standart MFE/MAE tanımı budur ve arayüzde de böyle yazar.
_UC_CACHE = {}          # (sembol, baslangic, bitis) -> {tarih: (yuksek, dusuk)}


def _uc_tarih(x):
    """'2020-03-23' veya 'AÇIK (2026-08-21)' → '2020-03-23'."""
    import re
    m = re.search(r"(\d{4}-\d{2}-\d{2})", str(x or ""))
    return m.group(1) if m else None


def _uc_barlar(sym, bas, bit, key):
    anahtar = (sym, bas, bit)
    if anahtar not in _UC_CACHE:
        import veri as s2      # bu deponun veri katmanı
        df = s2._fmp_daily_one(sym, key, bas, bit)
        # DİKKAT: FMP çerçevesinde sütunlar BÜYÜK harf (s2.OHLCV =
        # ['Open','High','Low','Close','Volume']). Küçük harfle erişmek
        # KeyError verir ve sessizce None'a düşerdi.
        _KO, _KY, _KD, _KC, _KV = s2.OHLCV
        _UC_CACHE[anahtar] = (None if df is None or df.empty else
                              {i.strftime("%Y-%m-%d"): (float(h), float(lo))
                               for i, h, lo in zip(df.index, df[_KY], df[_KD])})
    return _UC_CACHE[anahtar]


def _islem_uclari(trades):
    """Her işleme `mfe_pct` (görülen maks kâr %) ve `mae_pct` (maks zarar %) ekler.

    Veri alınamazsa alanlar None kalır — tablo yine çalışır, o sütunlar '—'
    gösterir. Sessizce yanlış sayı yazmaktansa boş bırakılır."""
    if not trades:
        return trades
    try:
        import veri as s2      # bu deponun veri katmanı
        key = s2._fmp_key()
        if not key:
            return trades
    except Exception:
        return trades

    pencere = {}                       # sembol başına TEK indirme
    for t in trades:
        g, c = _uc_tarih(t.get("entry_date")), _uc_tarih(t.get("exit_date"))
        sym = (t.get("symbol") or "").upper()
        if sym and g and c:
            a, z = pencere.get(sym, (g, c))
            pencere[sym] = (min(a, g), max(z, c))

    veri = {}
    if pencere:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(8, len(pencere))) as ex:
            isler = {sym: ex.submit(_uc_barlar, sym, a, z, key)
                     for sym, (a, z) in pencere.items()}
            for sym, f in isler.items():
                try:
                    veri[sym] = f.result()
                except Exception as e:
                    # Sessizce yutma: bu except bir kez 'high'/'High' sütun
                    # hatasını gizlemişti. Log'a yaz, alan None kalsın.
                    print(f"[MFE] {sym} uçları alınamadı: {e}", file=sys.stderr)
                    veri[sym] = None

    for t in trades:
        t["mfe_pct"] = None
        t["mae_pct"] = None
        bars = veri.get((t.get("symbol") or "").upper())
        g, c = _uc_tarih(t.get("entry_date")), _uc_tarih(t.get("exit_date"))
        giris = t.get("entry")
        if not (bars and g and c and giris and float(giris) > 0):
            continue
        gunler = [d for d in bars if g <= d <= c]
        if not gunler:
            continue
        e = float(giris)
        t["mfe_pct"] = round((max(bars[d][0] for d in gunler) / e - 1) * 100, 2)
        t["mae_pct"] = round((min(bars[d][1] for d in gunler) / e - 1) * 100, 2)
    return trades


def _cukur_isaretle(res):
    """En derin çukurun (MaxDD) NEREDE yaşandığını işaretler.

    MaxDD, öz sermaye eğrisinin GÜNLÜK piyasa değeri üzerinden ölçülür; açık
    pozisyonun gerçekleşmemiş zararı da içindedir. Bu yüzden çukurun tepesi de
    dibi de bir işlemin ORTASINA düşebilir ve tablo tek başına bakıldığında
    tutarsız görünür — dip, satırda KÂRLI görünen bir işlemin içinde olabilir.
    Tablo bunu kendi başına gösteremiyordu; bayraklar o boşluğu kapatır.

    `metrics`e çukurun tarih/tutarları, her işleme `dd_tepe` / `dd_dip` /
    `dd_ara` bayrakları eklenir. Eğri yoksa hiçbir şey eklenmez (alan yokluğu
    arayüzde sessizce "işaret yok" demektir; yanlış işaretten iyidir).
    """
    eq = res.get("equity") or []
    zirve_t = zirve_v = None
    en_dip = 0.0
    tepe_t = tepe_v = dip_t = dip_v = None
    for nokta in eq:
        try:
            d = str(nokta["date"])
            v = float(nokta["equity"])
        except (KeyError, TypeError, ValueError):
            continue
        if zirve_v is None or v > zirve_v:
            zirve_t, zirve_v = d, v
        if zirve_v and zirve_v > 0:
            dd = (v / zirve_v - 1) * 100
            if dd < en_dip:
                en_dip = dd
                tepe_t, tepe_v, dip_t, dip_v = zirve_t, zirve_v, d, v
    if dip_t is None:                       # hiç düşüş yok (ya da eğri boş)
        return res

    m = res.setdefault("metrics", {})
    m["dd_peak"] = tepe_t
    m["dd_peak_eq"] = round(tepe_v, 0)
    m["dd_trough"] = dip_t
    m["dd_trough_eq"] = round(dip_v, 0)
    m["dd_span"] = round(en_dip, 1)
    try:
        m["dd_days"] = (datetime.date.fromisoformat(dip_t)
                        - datetime.date.fromisoformat(tepe_t)).days
    except ValueError:
        m["dd_days"] = None

    for t in res.get("trades") or []:
        g, c = _uc_tarih(t.get("entry_date")), _uc_tarih(t.get("exit_date"))
        t["dd_tepe"] = t["dd_dip"] = t["dd_ara"] = False
        if not (g and c):
            continue
        t["dd_tepe"] = g <= tepe_t <= c     # zirve günü bu işlemin içinde
        t["dd_dip"] = g <= dip_t <= c       # dip günü bu işlemin içinde
        t["dd_ara"] = c >= tepe_t and g <= dip_t   # çukur penceresine değiyor
    return res


_load_keys()


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=DIRECTORY, **kw)

    def end_headers(self):
        # Tarayıcı eski HTML/JS'i önbellekten çalıştırmasın diye no-cache.
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()

    def do_GET(self):
        if self.path == "/" or self.path == "":
            self.path = "/backtest.html"
            return super().do_GET()
        if self.path.startswith("/api/history/"):
            return self.handle_history()
        return super().do_GET()

    def do_POST(self):
        if self.path.startswith("/api/sarkac"):
            return self.handle_sarkac()
        if self.path.startswith("/api/rejim"):
            return self.handle_rejim()
        if self.path.startswith("/api/makro"):
            return self.handle_makro()
        if self.path.startswith("/api/usta"):
            return self.handle_usta()
        if self.path.startswith("/api/belge"):
            return self.handle_belge()
        if self.path.startswith("/api/deney"):
            return self.handle_makro(macro_set="deney")
        self.send_json(404, {"error": "not found"})

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()


    # ---- /api/sarkac ----  🔔 Sarkaç-14: QQQ RSI salınımıyla TQQQ al-sat
    def handle_sarkac(self):
        """Qulla-21 ile AYNI yanıt sözleşmesi döner (config/metrics/equity/
        monthly/trades) — backtest.html'in render kodu ortak."""
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n < 0 or n > 200_000:
                return self.send_json(400, {"error": "invalid body length"})
            body = self.rfile.read(n).decode("utf-8") if n else "{}"
            params = json.loads(body) if body.strip() else {}
        except Exception as e:
            return self.send_json(400, {"error": f"invalid JSON: {e}"})
        try:
            import sarkac_lab
            res = sarkac_lab.run_api(params)
            res["trades"] = _islem_uclari(res.get("trades"))   # MFE/MAE
            _cukur_isaretle(res)                               # MaxDD nerede
            res["ui_mtime"] = _html_mtime()          # bayat sekme tespiti
            self.send_json(200, res)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.send_json(502, {"error": str(e)})

    # ---- /api/rejim ----  🧭 Rejim-5: QQQ rejim skoruyla TQQQ al-sat
    def handle_rejim(self):
        """Sarkaç ile AYNI yanıt sözleşmesi (config/metrics/equity/monthly/
        trades/chart). Parametre doğrulaması lab tarafında; ValueError kullanıcı
        hatasıdır (400), diğerleri sunucu hatası (502)."""
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n < 0 or n > 200_000:
                return self.send_json(400, {"error": "invalid body length"})
            body = self.rfile.read(n).decode("utf-8") if n else "{}"
            params = json.loads(body) if body.strip() else {}
        except Exception as e:
            return self.send_json(400, {"error": f"invalid JSON: {e}"})
        try:
            import rejim_lab
            res = rejim_lab.run_api(params)
            res["trades"] = _islem_uclari(res.get("trades"))   # MFE/MAE
            _cukur_isaretle(res)                               # MaxDD nerede
            res["ui_mtime"] = _html_mtime()          # bayat sekme tespiti
            self.send_json(200, res)
        except ValueError as e:
            self.send_json(400, {"error": str(e)})
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.send_json(502, {"error": str(e)})

    # ---- /api/makro ----  🌐 Makro-5: FMP/FRED makro rejim skoruyla TQQQ al-sat
    def handle_makro(self, macro_set="canli"):
        """Kuralları KİLİTLİ yöntem (şartnameye harfiyen sadık, sıfır maliyet).
        Yanıt sözleşmesi 🧭 Rejim-5 ile aynı → arayüzde ortak render.

        İLK İSTEK YAVAŞ olabilir: makro seriler ilk çağrıda indirilip
        diske yazılır; sonraki istekler bellekten gelir."""
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n < 0 or n > 200_000:
                return self.send_json(400, {"error": "invalid body length"})
            body = self.rfile.read(n).decode("utf-8") if n else "{}"
            params = json.loads(body) if body.strip() else {}
        except Exception as e:
            return self.send_json(400, {"error": f"invalid JSON: {e}"})
        try:
            import tqqq_rejim
            # faktör seti ROTAYA bağlıdır, gövdeden gelemez — iki yöntem
            # arayüzde ayrı görünüyor, uçları da ayrı kalsın
            params["macro_set"] = macro_set
            res = tqqq_rejim.run_api(params)
            res["trades"] = _islem_uclari(res.get("trades"))   # MFE/MAE
            _cukur_isaretle(res)                               # MaxDD nerede
            res["ui_mtime"] = _html_mtime()
            self.send_json(200, res)
        except ValueError as e:
            self.send_json(400, {"error": str(e)})
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.send_json(502, {"error": str(e)})

    # ---- /api/belge ----  🧾 Belge-5: belgedeki yöntemin birebir uygulaması
    def handle_belge(self):
        """Kuralları Makro-5 ile aynı; motor farkları belgeden: ertesi gün
        açılış dolumu · 5 bps · nakde bono faizi · hesaplanabilir payda ·
        5 gün yumuşatma · KRE/GEN/DOL/REE/LİK faktörleri."""
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n < 0 or n > 200_000:
                return self.send_json(400, {"error": "invalid body length"})
            body = self.rfile.read(n).decode("utf-8") if n else "{}"
            params = json.loads(body) if body.strip() else {}
        except Exception as e:
            return self.send_json(400, {"error": f"invalid JSON: {e}"})
        try:
            import belge_lab
            res = belge_lab.run_api(params)
            res["trades"] = _islem_uclari(res.get("trades"))   # MFE/MAE
            _cukur_isaretle(res)                               # MaxDD nerede
            res["ui_mtime"] = _html_mtime()
            self.send_json(200, res)
        except ValueError as e:
            self.send_json(400, {"error": str(e)})
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.send_json(502, {"error": str(e)})

    # ---- /api/usta ----  🏆 Usta-5: ölçümle seçilmiş bileşenlerin birleşimi
    def handle_usta(self):
        """Kurallar Makro-5 ile aynı; skor Belge-5'in piyasa faktörleri;
        tek EK kural günlük oynaklık hedefleme. Nakde bono faizi, 5 bps
        maliyet. Seçim gerekçeleri master_lab.py başlığında ölçümleriyle."""
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n < 0 or n > 200_000:
                return self.send_json(400, {"error": "invalid body length"})
            body = self.rfile.read(n).decode("utf-8") if n else "{}"
            params = json.loads(body) if body.strip() else {}
        except Exception as e:
            return self.send_json(400, {"error": f"invalid JSON: {e}"})
        try:
            import master_lab
            res = master_lab.run_api(params)
            res["trades"] = _islem_uclari(res.get("trades"))   # MFE/MAE
            _cukur_isaretle(res)                               # MaxDD nerede
            res["ui_mtime"] = _html_mtime()
            self.send_json(200, res)
        except ValueError as e:
            self.send_json(400, {"error": str(e)})
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.send_json(502, {"error": str(e)})



    # ---- /api/history/<SYM>?range=2y  → işlem grafiği için günlük OHLCV ----
    def handle_history(self):
        parts = self.path.split("?", 1)
        sym = urllib.parse.unquote(parts[0].split("/api/history/", 1)[1]).upper().strip()
        q = urllib.parse.parse_qs(parts[1]) if len(parts) > 1 else {}
        rng = (q.get("range", ["2y"])[0] or "2y")
        frm = (q.get("from", [""])[0] or "").strip()   # ISO: işlemin gerçek penceresi (range'i ezer)
        to = (q.get("to", [""])[0] or "").strip()
        if not sym:
            return self.send_json(400, {"error": "symbol gerekli"})
        try:
            import veri as s2      # bu deponun veri katmanı
            key = s2._fmp_key()
            if not key:
                return self.send_json(502, {"error": "FMP_API_KEY yok"})
            # from/to verilirse onu kullan (işlem tarihlerini garanti kapsar); yoksa period'tan türet
            start = frm if frm else s2._period_to_start(rng, 10)
            dl_end = to if to else None
            df = s2._fmp_daily_one(sym, key, start, dl_end)  # motorla AYNI veri kaynağı (FMP /stable)
            if df is None or df.empty:
                return self.send_json(404, {"error": f"{sym} için veri yok"})
            bars = [{"date": idx.strftime("%Y-%m-%d"),
                     "open": float(o), "high": float(h), "low": float(lo),
                     "close": float(c), "volume": float(v)}
                    for idx, (o, h, lo, c, v) in zip(df.index, df[s2.OHLCV].itertuples(index=False))]
            self.send_json(200, {"symbol": sym, "bars": bars})
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.send_json(502, {"error": str(e)})

    # ---- yardımcılar ----
    def send_json(self, code, data):
        # JSON'da Infinity/-Infinity/NaN YOKTUR. Python bunları sessizce
        # "Infinity"/"NaN" diye yazar (json modülü kendi okurken de kabul eder),
        # ama tarayıcının JSON.parse'ı REDDEDER → sayfada "Unexpected token 'I'".
        # Kaynak tipik olarak sıfıra bölme: zarar eden işlem yoksa
        # profit_factor = kâr/0 = inf. Burada tek noktadan temizlenir ki hiçbir
        # uç nokta bu tuzağa düşmesin; allow_nan=False de ikinci bir bekçidir.
        r = json.dumps(_json_safe(data), ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", len(r))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(r)

    def send_html(self, code, html):
        r = html.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", len(r))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(r)

    def log_message(self, fmt, *args):
        if args and "/api/" in str(args[0]):
            super().log_message(fmt, *args)


def main():
    if not os.environ.get("FMP_API_KEY"):
        print("UYARI: FMP_API_KEY yok. env / .env / ~/.portfolio_keys.json ile ayarla.", file=sys.stderr)
    with http.server.ThreadingHTTPServer((HOST, PORT), Handler) as httpd:
        nerede = "yalnız bu makine" if HOST.startswith("127.") else "LAN'dan da erişilebilir"
        print(f"TQQQ Rejim Lab → http://localhost:{PORT}/  ({HOST}:{PORT} · {nerede})", flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nkapatıldı.")


if __name__ == "__main__":
    main()
