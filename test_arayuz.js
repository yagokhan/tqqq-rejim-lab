/* test_arayuz.js — başsız arayüz testi.
 *
 * Sahte DOM + sahte Chart.js + GERÇEK API yanıtı ile backtest.html'in
 * script bloğunu çalıştırır. Yakaladığı hata türleri: render fonksiyonunun
 * patlaması, panel görünürlüğünün yanlış yönteme bağlanması, işlem
 * tablosunun eksik sütunla çizilmesi, detay grafiğinin açılmaması.
 *
 * ÖNEMLİ: `new Function(js)()` ÇALIŞMAZ — fonksiyon kapsamı yaratır ve
 * üst seviye bildirimler global olmaz. `vm.runInThisContext` gerekir.
 *
 * Kullanım:  PORT=8060 python3 server.py &   node test_arayuz.js
 */
const fs = require('fs'), vm = require('vm'), cp = require('child_process'), path = require('path');
const PORT = process.env.PORT || '8060';
const HTML = path.join(__dirname, 'backtest.html');
const YONTEMLER = ['belge'];

const html = fs.readFileSync(HTML, 'utf8');
const js = [...html.matchAll(/<script(?![^>]*src=)[^>]*>([\s\S]*?)<\/script>/g)].map(m => m[1]).join('\n');

const store = {};
let OPS = [];
function mk(id) {
  return {
    id, style: {}, dataset: {}, value: '', textContent: '', innerHTML: '',
    className: '', checked: false, disabled: false, title: '', children: [],
    appendChild(c) { if (c) c.parentElement = this; },
    addEventListener() {}, removeEventListener() {},
    scrollIntoView() {}, setAttribute() {}, getAttribute: () => null,
    insertAdjacentHTML() {}, focus() {}, click() {}, remove() {},
    querySelector: () => null, querySelectorAll: () => [], closest: () => null,
    _cls: new Set(),
    classList: {
      add(c) { this._o._cls.add(c); },
      remove(c) { this._o._cls.delete(c); },
      toggle(c, on) { const v = on === undefined ? !this._o._cls.has(c) : !!on;
                      v ? this._o._cls.add(c) : this._o._cls.delete(c); },
      contains(c) { return this._o._cls.has(c); },
    },
    getBoundingClientRect: () => ({ top: 0, left: 0, width: 0, height: 0 }),
    parentElement: { clientWidth: 900, clientHeight: 380 }, width: 900, height: 380,
    getContext() {
      return new Proxy({}, { get: (t, k) => {
        if (k === 'canvas') return { width: 900, height: 380 };
        if (k === 'measureText') return () => ({ width: 20 });
        if (k === 'createLinearGradient' || k === 'createPattern') return () => ({ addColorStop() {} });
        return (...a) => { if (k === 'fillText') OPS.push({ s: a[0], x: a[1], y: a[2] }); };
      }});
    },
  };
}
for (const m of html.matchAll(/id="([^"]+)"/g)) {
  const el = mk(m[1]);
  el.classList._o = el;          // classList sahibinin _cls kümesine yazsın
  store[m[1]] = el;
}

// <select>'lerin BAŞLANGIÇ değerini HTML'den al: `selected` varsa o, yoksa
// ilk seçenek (tarayıcı davranışı). Bunsuz her kontrol '' okunuyordu ve
// "varsayılan ayar canlıdan farklı" gibi sahte farklar üretiyordu.
for (const m of html.matchAll(/<select[^>]*id="([^"]+)"[^>]*>([\s\S]*?)<\/select>/g)) {
  const [, id, govde] = m;
  const secili = /<option[^>]*value="([^"]*)"[^>]*\bselected\b/.exec(govde);
  const ilk = /<option[^>]*value="([^"]*)"/.exec(govde);
  const v = secili ? secili[1] : (ilk ? ilk[1] : '');
  if (store[id]) {
    store[id].value = v;
    store[id].options = [...govde.matchAll(/<option[^>]*value="([^"]*)"[^>]*>([\s\S]*?)<\/option>/g)]
      .map(o => ({ value: o[1], textContent: o[2] }));
    Object.defineProperty(store[id], 'selectedIndex', {
      get(){ return Math.max(0, this.options.findIndex(o => o.value === String(this.value))); }
    });
  }
}

global.addEventListener = () => {}; global.removeEventListener = () => {};
global.window = global; global.self = global; global.devicePixelRatio = 1;
global.location = { search: '', href: 'http://x/backtest.html', hash: '', pathname: '/backtest.html' };
global.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
global.URLSearchParams = URLSearchParams;
global.requestAnimationFrame = cb => cb();
global.__charts = [];
global.Chart = function (cv, cfg) {
  // Grafik GERÇEKTEN kuruluyor mu? Eski test bunu ölçmüyordu ve
  // renderRejimCharts'ın eksik fonksiyona düşmesini kaçırdı: hata
  // `try{}catch{}` içinde yutuluyordu.
  const z = cfg && cfg.options && cfg.options.plugins && cfg.options.plugins.zoom;
  global.__charts.push({ id: cv && cv.id, tip: cfg && cfg.type,
                         seri: cfg && cfg.data && (cfg.data.datasets||[]).length,
                         zoom: !!(z && z.zoom && z.zoom.wheel && z.zoom.pinch) });
  return { destroy() {}, update() {}, data: {}, options: {}, resetZoom() {} };
};
global.Chart.register = () => {};
global.Chart.defaults = { font: {}, plugins: { legend: {} }, scale: {} };
global.__hist = null;
// URL'e göre yönlendirir: işlem grafiği için testin enjekte ettiği veri
// (__hist), diğer uç noktalar için GERÇEK sunucu. Tek bir sahte ile hem
// grafik yolu hem canlı-profil yolu sınanabilsin.
global.fetch = async (u, opt) => {
  const yol = String(u);
  if (yol.includes('/api/history/'))
    return { ok: true, status: 200, json: async () => global.__hist || {} };
  const url = yol.startsWith('http') ? yol : `http://127.0.0.1:${PORT}${yol}`;
  const veri = (opt && opt.method === 'POST') ? post(url, opt.body) : curl(url);
  return { ok: true, status: 200, json: async () => veri };
};
global.document = {
  getElementById: id => store[id] || (store[id] = mk(id)),
  querySelector: sel => { const m = /^#(.+)$/.exec(sel); return m ? (store[m[1]] || (store[m[1]] = mk(m[1]))) : mk('x'); },
  querySelectorAll: () => [], createElement: mk, addEventListener() {},
  body: { appendChild() {}, style: {} }, documentElement: mk('html'),
};
let __yukHata = null;
try { vm.runInThisContext(js); } catch (e) { __yukHata = e; }

const curl = u => JSON.parse(cp.execSync(`curl -sS "${u}"`, { maxBuffer: 1e8 }).toString());
const post = (u, b) => JSON.parse(cp.execSync(
  `curl -sS -X POST -H 'Content-Type: application/json' -d '${b}' "${u}"`, { maxBuffer: 1e8 }).toString());
const iso = x => { const m = String(x).match(/\d{4}-\d{2}-\d{2}/); return m ? m[0] : null; };
const shift = (s, n) => { const d = new Date(s + 'T00:00:00Z'); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); };

let hata = 0;
const ok = (kosul, mesaj) => { if (!kosul) { hata++; console.log('  ❌ ' + mesaj); } };

(async () => {
  console.log(`backtest.html + http://127.0.0.1:${PORT}\n`);
  // Script YÜKLENİRKEN patlarsa sonrası hiç tanımlanmaz; sessiz geçmesin.
  ok(!__yukHata, `script yüklenirken hata: ${__yukHata && __yukHata.message}`);

  // KAPSAM BEKÇİSİ: satır başında yazılmış her fonksiyon global olmalı.
  // renderBacktest'in kapanış süsü eksikti ve altı fonksiyon onun İÇİNE
  // gömülmüştü; sayfa çalışıyor görünüyordu çünkü hepsi aynı kapsamdan
  // çağrılıyordu, ama dışarıdan (yeni kod) erişilemiyorlardı.
  {
    const adlar = (js.match(/^function ([A-Za-z_$][\w$]*)/gm) || []).map(x => x.slice(9));
    const yok = adlar.filter(f => typeof global[f] !== 'function');
    ok(yok.length === 0, `global kapsama çıkmayan fonksiyon: ${yok.join(', ')} `
       + `— bir fonksiyonun kapanış süsü eksik olabilir`);
    console.log(`  kapsam: ${adlar.length} fonksiyon, ${adlar.length - yok.length} global`);
  }

  const veriler = {};
  for (const y of YONTEMLER) {
    const d = post(`http://127.0.0.1:${PORT}/api/${y}`, '{"period":"5y"}');
    ok(!d.error, `${y}: API hatası ${d.error || ''}`);
    if (d.error) continue;
    veriler[y] = d;
    global.__charts = [];
    store['errbox'].textContent = '';
    renderBacktest(d);
    const cfg = store['bt-cfgline'].textContent || '';
    const met = store['bt-metrics'].innerHTML || '';
    const tbl = store['bt-trades'].innerHTML || '';
    const poz = store['bt-pozisyonlar'].innerHTML || '';
    ok((poz.match(/<tr/g) || []).length === (d.pozisyonlar || []).length + 1 && poz.includes('Giriş koşulları'),
       `${y}: pozisyon detay tablosu eksik`);
    // DİP / NORMAL DAĞILIMI — seçilen aralığın kapanan pozisyonlarından
    {
      const dg = store['bt-poz-dagilim'].innerHTML || '';
      const kap = (d.pozisyonlar || []).filter(p => !p.acik);
      const say = t => kap.filter(p => p.tur === t).length;
      const hucre = id => (dg.match(new RegExp(`data-n="${id}">(\\d+)<`)) || [])[1];
      ok(dg.includes('Getiri dağılımı') && dg.includes('Çıkış nedeni') && dg.includes('Yıllara göre'),
         `${y}: dip/normal dağılım bölümleri eksik`);
      ok(+hucre('normal') === say('normal') && +hucre('dip') === say('dip')
         && +hucre('toplam') === kap.length,
         `${y}: dağılım sayıları pozisyonlarla uyuşmuyor (normal ${hucre('normal')}/${say('normal')}, dip ${hucre('dip')}/${say('dip')})`);
      const kova = t => [...dg.matchAll(new RegExp(`data-kova="${t}">(\\d+)<`, 'g'))].reduce((s, m) => s + +m[1], 0);
      ok(kova('normal') === say('normal') && kova('dip') === say('dip'),
         `${y}: getiri kovaları toplamı pozisyon sayısını tutmuyor`);
    }
    ok(cfg.length > 0, `${y}: başlık satırı boş`);
    ok(met.length > 0, `${y}: metrik kartları boş`);
    ok((tbl.match(/>Maks kâr</g) || []).length === 1 &&
       (tbl.match(/>Maks zarar</g) || []).length === 1,
       `${y}: MFE/MAE sütun BAŞLIKLARI eksik`);
    // GRAFİKLER: sermaye eğrisi + sinyal fiyat + osilatör = en az 3
    const c = global.__charts;
    ok(c.length >= 3, `${y}: yalnız ${c.length} grafik kuruldu (en az 3 olmalı) — ` +
       `bir render fonksiyonu hataya düşüp yutulmuş olabilir`);
    ok(c.some(x => x.id === 'eqchart'), `${y}: sermaye eğrisi çizilmedi`);
    ok(c.some(x => x.id === 'sigprice'), `${y}: sinyal fiyat grafiği çizilmedi`);
    ok(c.some(x => x.id === 'sigrsi'), `${y}: osilatör grafiği çizilmedi`);
    // Zoom: kurulan her grafikte tekerlek+pinch yapılandırması olmalı.
    // Eksikse telefonda grafik hiç yakınlaştırılamaz (sessiz kusur).
    const zsuz = c.filter(x => !x.zoom).map(x => x.id);
    ok(zsuz.length === 0, `${y}: zoom yapılandırması olmayan grafik: ${zsuz.join(', ')}`);
    // ── MaxDD NEREDE: metrik ↔ tablo işaretleri tutarlı mı ──
    // Bu ölçü günlük portföy değerinden gelir; tepesi/dibi bir işlemin
    // ORTASINA düşebilir. İşaretler sayılarla birebir uyuşmalı.
    const not = store['bt-dd-note'].innerHTML || '';
    const mm = d.metrics || {};
    ok(!!mm.dd_trough && !!mm.dd_peak, `${y}: metrics.dd_peak/dd_trough yok`);
    ok(not.includes(mm.dd_peak) && not.includes(mm.dd_trough),
       `${y}: çukur özeti satırı tarihleri göstermiyor`);
    const bekDip = d.trades.filter(t => t.dd_dip).length;
    const bekTepe = d.trades.filter(t => t.dd_tepe).length;
    const bekAra = d.trades.filter(t => t.dd_ara).length;
    ok((tbl.match(/ddb d"/g) || []).length === bekDip, `${y}: dip rozeti sayısı tutmuyor`);
    ok((tbl.match(/ddb t"/g) || []).length === bekTepe, `${y}: tepe rozeti sayısı tutmuyor`);
    ok((tbl.match(/class="ddrow"/g) || []).length === bekAra, `${y}: çukur satırı sayısı tutmuyor`);
    ok(bekDip <= 1 && bekTepe <= 1, `${y}: birden fazla tepe/dip işaretlenmiş`);
    // dip işaretli işlem GERÇEKTEN dip gününü kapsıyor mu
    for (const t of d.trades.filter(x => x.dd_dip))
      ok(iso(t.entry_date) <= mm.dd_trough && mm.dd_trough <= iso(t.exit_date),
         `${y}: dip rozeti yanlış işlemde (${t.entry_date}→${t.exit_date} ∌ ${mm.dd_trough})`);
    // panodaki max_dd ile çukur derinliği aynı sayı olmalı
    ok(Math.abs((mm.dd_span || 0) - (mm.max_dd || 0)) < 0.15,
       `${y}: dd_span ${mm.dd_span} ≠ max_dd ${mm.max_dd}`);

    const hataMetni = store['errbox'].textContent || '';
    ok(!hataMetni, `${y}: hata kutusu doldu → "${hataMetni.slice(0,90)}"`);
    console.log(`  ${y.padEnd(7)} ✓ ${c.length} grafik · çukur ${mm.dd_span}% ${mm.dd_peak}→${mm.dd_trough} (tepe:${bekTepe} dip:${bekDip} pencere:${bekAra} işlem)`);
  }

  // ── 🧾 Kâğıt takip sayfası ──
  // Sekme geçişi Qulla'dan kalma `tab-qs` yüzünden TypeError veriyordu;
  // burada hem geçiş hem sayfanın dolduğu sınanır.
  console.log('\nKâğıt takip sayfası:');
  {
    let patladi = null;
    try { showTab('bt'); } catch (e) { ok(false, `showTab('bt') çöktü: ${e.message}`); }
    // Gerçek kullanımda kullanıcı KÂĞIT sekmesindeyken satıra tıklar; test de
    // öyle dursun, yoksa görünürlük denetimi yanlış panelde ölçer.
    try { showTab('paper'); } catch (e) { patladi = e.message; }
    ok(!patladi, `showTab('paper') çöktü: ${patladi}`);
    ok($('panel-paper').classList.contains('hide') === false, 'kâğıt paneli açılmadı');
    ok($('panel-bt').classList.contains('hide') === true, 'backtest paneli gizlenmedi');

    const pd = curl(`http://127.0.0.1:${PORT}/api/paper`);
    ok(!pd.error, `/api/paper hatası: ${pd.error || ''}`);
    if (!pd.error) {
      global.__charts = [];
      store['errbox'].textContent = '';
      renderPaper(pd);
      ok((store['pp-metrics'].innerHTML || '').includes('Portföy'), 'metrik kartları boş');
      ok((store['pp-sinyal'].innerHTML || '').includes('rejim skoru'), 'sinyal kutusu boş');
      // Gerçek (manuel) işlemler kartı: her işlem tabloda, özet dolu, iki grafik de çizilmiş
      for (const x of pd.manuel.islemler) ok((store['pp-manuel-tablo'].innerHTML || '').includes(x.tarih), `manuel işlem tabloda yok: ${x.tarih}`);
      ok((store['pp-manuel-ozet'].innerHTML || '').includes('getiri'), 'manuel özet boş');
      ok(pd.manuel.seri.length === pd.equity.length, 'manuel eğri ile sermaye eğrisi aynı günleri taşımıyor');
      // Çıkış kriterleri: kural sayısı veriyle uyuşmalı, en yakın tetik görünmeli
      const sd = store['pp-skor-detay'].innerHTML || '';
      for (const f of pd.skor.faktorler) ok(sd.includes(f.olcum), `skor kartında ölçüm yok: ${f.ad}`);
      // Pozisyon varsa çıkış, nakitteyse giriş kartı dolu olmalı (ikisi birden değil)
      ok(!!pd.cikis !== !!pd.giris || (pd.giris && pd.giris.onizleme), 'cikis ve giris aynı anda dolu/boş');
      if (pd.giris) for (const g of pd.giris.gruplar) for (const k of g.kosullar) ok((store['pp-giris'].innerHTML||'').includes(k.cumle), `düz cümle kartta yok: ${k.ad}`);
      if (pd.giris) {
        const gh = store['pp-giris'].innerHTML || '';
        for (const g of pd.giris.gruplar) {
          ok(gh.includes(g.ad), `giriş yolu kartta yok: ${g.ad}`);
          for (const k of g.kosullar) ok(gh.includes(k.ad), `giriş şartı kartta yok: ${k.ad}`);
        }
        ok(gh.includes('class="ax"'), 'giriş kartında eksen yok');
      }
      if (pd.cikis) {
        const ch = store['pp-cikis'].innerHTML || '';
        for (const k of pd.cikis.kurallar)
          ok(ch.includes(k.ad), `çıkış kuralı kartta yok: ${k.ad}`);
        if (pd.cikis.en_yakin)
          ok(ch.includes(pd.cikis.en_yakin.ad), 'en yakın tetik gösterilmiyor');
        ok(ch.includes(pd.cikis.tp_kullanildi ? 'ikinci TP yok' : 'satılır'),
           'kâr satışı durumu yazmıyor');
        // dip pozisyonunda NORMAL kuralları görünmemeli (kural setleri farklı)
        if (pd.cikis.tur === 'dip')
          ok(!ch.includes('haftalık RSI <'), 'dip pozisyonunda normal kuralı sızmış');
      }
      ok((store['pp-trades'].innerHTML || '').includes('Maks kâr'), 'işlem tablosu boş');
      ok((store['pp-baslik'].textContent || '').includes('BELGE-5'), 'başlık yanlış');
      ok(Number(store['pp-trade-n'].textContent) === pd.trades.length, 'işlem sayacı tutmuyor');
      ok(global.__charts.some(x => x.id === 'pp-chart'), 'sermaye eğrisi çizilmedi');
      const ppz = global.__charts.filter(x => !x.zoom).map(x => x.id);
      ok(ppz.length === 0, `kâğıt sayfasında zoom'suz grafik: ${ppz.join(', ')}`);
      // Günlük K/Z: veriden gelmeli ve kartta görünmeli
      ok(pd.gunluk && pd.gunluk.tarih, '/api/paper içinde gunluk yok');
      // Piyasa AÇIKKEN kart canlıya dönmeli — sahte bir canli bloğuyla sına
      // (gerçek seans saatini bekleyemeyiz).
      {
        const sahte = JSON.parse(JSON.stringify(pd));
        sahte.canli = {fiyat: 70.27, saat_et: '11:45', tarih_et: '2026-08-26',
                       taban_gun: '2026-08-25', taban: 18960, varlik: 19100,
                       tutar: 140, yuzde: 0.7384};
        renderPaper(sahte);
        const h = store['pp-metrics'].innerHTML || '';
        ok(h.includes('CANLI') && h.includes('11:45'), 'piyasa açıkken CANLI kartı yok');
        renderPaper(pd);   // gerçek veriye geri dön
        ok(!(store['pp-metrics'].innerHTML || '').includes('CANLI'),
           'piyasa kapalıyken CANLI kartı kalmış');
      }
      if (pd.gunluk) {
        const beklenen = pd.gunluk.son - pd.gunluk.onceki;
        ok(Math.abs(pd.gunluk.tutar - beklenen) < 0.01,
           `gunluk.tutar ${pd.gunluk.tutar} ≠ son−önceki ${beklenen}`);
        ok((store['pp-metrics'].innerHTML || '').includes(pd.gunluk.tarih),
           'günlük K/Z kartı tarihi göstermiyor');
      }
      ok(!(store['errbox'].textContent || ''), `hata kutusu doldu: ${store['errbox'].textContent}`);
      // pano ile Telegram AYNI motordan beslenir: başlangıç ve defter uyuşmalı
      ok(pd.baslangic === '2026-11-05', `başlangıç ${pd.baslangic} (2026-11-05 olmalı)`);
      ok(pd.trades.length && pd.trades[0].entry_date === '2026-11-06', 'ilk işlem girişi 2026-11-06 olmalı');
      // Satıra tıklama yolu: açık pozisyonun exit_date'i "AÇIK (…)" biçiminde,
      // düz `new Date()` bunu Invalid time value yapardı.
      for (let i = 0; i < pd.trades.length; i++) {
        const t = pd.trades[i], g = iso(t.entry_date), c = iso(t.exit_date);
        global.__hist = curl(`http://127.0.0.1:${PORT}/api/history/${t.symbol}`
          + `?from=${shift(g, -60)}&to=${shift(c, 35)}`);
        OPS = []; store['bt-trade-chart-meta'].textContent = '';
        await showTrade(i);
        const meta = store['bt-trade-chart-meta'].textContent || '';
        ok(!meta.startsWith('Grafik verisi alınamadı'),
           `kâğıt işlem #${i} grafiği açılmadı: ${meta}`);
        // GÖRÜNÜRLÜK: grafik kartı panel-bt'nin içinde duruyor; kâğıt sekmesi
        // açıkken o panel gizli olduğundan grafik çizilse bile GÖRÜNMÜYORDU.
        const kart = store['bt-trade-chart-card'];
        ok(kart.style.display !== 'none', `kâğıt işlem #${i}: grafik kartı gizli`);
        ok(kart.parentElement && kart.parentElement.id === 'pp-grafik-yuva',
           `kâğıt işlem #${i}: grafik kartı görünür panele taşınmamış `
           + `(ebeveyn: ${kart.parentElement && kart.parentElement.id})`);
      }
      console.log(`  ✓ ${pd.yontem.ad} · ${pd.baslangic}→${pd.son_bar} · `
        + `$${Math.round(pd.metrics.son)} (${pd.metrics.roi.toFixed(1)}%) · `
        + `${pd.trades.length} işlem · ${global.__charts.length} grafik`);
    }
  }

  // ── 📡 Canlı takip profili ──
  // Amaç: panoda seçili ayarın Telegram'daki canlı takiple aynı olup
  // olmadığı hiç şüpheye yer bırakmadan görünsün.
  console.log('\nCanlı takip profili:');
  {
    const cd = curl(`http://127.0.0.1:${PORT}/api/canli`);
    ok(!cd.error, `/api/canli hatası: ${cd.error || ''}`);

    await canliAyariGetir();
    // 2026-11-09: panonun varsayılanı CANLI ayardır (her günün kapanışı);
    // açılışta hiç fark olmamalı.
    const varsayilan = canliFarklar();
    ok(Array.isArray(varsayilan), 'canliFarklar() dizi döndürmedi');
    ok(varsayilan.length === 0, `varsayılan ayar canlıdan farklı: `
       + varsayilan.map(x => x.ad).join(', '));
    // Rozet gerçek farkı yakalamalı: okumayı elle Cuma kapanışına çevir.
    $('blWmode').value = 'closed';
    const oncesi = canliFarklar();
    canliRozet();                      // tarayıcıda 'change' olayı çağırır
    ok(oncesi.length > 0, 'ayar değişti ama fark görünmüyor — rozet işe yaramaz');
    ok(oncesi.some(x => x.ad.includes('haftalık RSI')),
       `beklenen fark (haftalık RSI okuması) yok: ${oncesi.map(x => x.ad).join(', ')}`);
    ok((store['bl-canli-durum'].innerHTML || '').includes('FARKLI'),
       'fark varken rozet FARKLI demiyor');

    canliAyariYukle();
    const sonrasi = canliFarklar();
    ok(sonrasi.length === 0, `profil yüklendi ama hâlâ fark var: `
       + sonrasi.map(x => x.ad).join(', '));
    ok((store['bl-canli-durum'].innerHTML || '').includes('AYNI'),
       'fark yokken rozet AYNI demiyor');

    // ASIL GÜVENCE: profil yüklüyken üretilen istek canlı ayarla birebir olmalı
    const pay = buildBelgePayload();
    const bekle = {weekly_mode: 'developing', dolum: 'acilis', half_gain: 100,
                   half_sell: 50, tp_bekle: 'kapali', maliyet_bps: 5, nakit_faiz: true};
    for (const [k, v] of Object.entries(bekle))
      ok(pay[k] === v, `profil sonrası ${k}=${JSON.stringify(pay[k])}, beklenen ${JSON.stringify(v)}`);
    console.log(`  ✓ ${cd.emoji} ${cd.yontem} · ${Object.keys(cd.kontrol).length} ayar · `
      + `varsayılanda ${oncesi.length} fark, yüklendikten sonra 0`);
  }

  // Backtest sekmesine dön: kart geri taşınmalı (çift yönlü sınav).
  showTab('bt');
  {
    const d0 = veriler[YONTEMLER[0]];
    if (d0) {
      renderBacktest(d0);
      global.__hist = curl(`http://127.0.0.1:${PORT}/api/history/${d0.trades[0].symbol}`
        + `?from=${shift(iso(d0.trades[0].entry_date), -60)}`
        + `&to=${shift(iso(d0.trades[0].exit_date), 35)}`);
      await showTrade(0);
      const kart = store['bt-trade-chart-card'];
      ok(kart.parentElement && kart.parentElement.id === 'bt-grafik-yuva',
         `backtest sekmesinde kart geri taşınmamış (ebeveyn: `
         + `${kart.parentElement && kart.parentElement.id})`);
    }
  }

  console.log('\nİşlem detay grafiği (her yöntemin TÜM işlemleri):');
  for (const y of YONTEMLER) {
    const d = veriler[y]; if (!d) continue;
    renderBacktest(d);
    let bas = 0, fail = 0;
    for (let i = 0; i < d.trades.length; i++) {
      const t = d.trades[i], g = iso(t.entry_date), c = iso(t.exit_date);
      global.__hist = curl(`http://127.0.0.1:${PORT}/api/history/${t.symbol}?from=${shift(g, -60)}&to=${shift(c, 35)}`);
      OPS = []; store['bt-trade-chart-meta'].textContent = '';
      await showTrade(i);
      const meta = store['bt-trade-chart-meta'].textContent || '';
      if (meta.startsWith('Grafik verisi alınamadı')) { fail++; console.log(`    ${y} #${i}: ${meta}`); }
      else bas++;
    }
    ok(fail === 0, `${y}: ${fail} işlemin grafiği açılmadı`);
    console.log(`  ${y.padEnd(7)} ${bas}/${d.trades.length} işlem çizildi`);
  }

  // ── 🛡️ OPSİYON SİGORTASI: kapalıyken kart gizli, açıkken kart + 3. eğri ──
  {
    const d0 = post(`http://127.0.0.1:${PORT}/api/belge`, '{"period":"5y"}');
    global.__charts = []; renderBacktest(d0);
    ok(store['sg-kart'].style.display === 'none', 'sigorta: kapalıyken kart görünüyor');
    const eq0 = global.__charts.find(x => x.id === 'eqchart');
    const body = JSON.stringify({ period: '5y', sigorta: { hazir: 'put95_90', tetik: 'hep', tetik_esik: 50,
                                  skew: 'karma', iv_carpan: 1, spread: 4 } });
    const d = post(`http://127.0.0.1:${PORT}/api/belge`, body);
    ok(!d.error && d.sigorta, `sigorta: API bloğu yok ${d.error || ''}`);
    if (d.sigorta) {
      global.__charts = []; store['errbox'].textContent = ''; renderBacktest(d);
      ok(store['sg-kart'].style.display === '', 'sigorta: kart açılmadı');
      ok((store['sg-metrics'].innerHTML || '').includes('servet oranı'), 'sigorta: ölçüt kartları boş');
      ok(((store['sg-olay'].innerHTML || '').match(/<tr/g) || []).length >= 2, 'sigorta: olay tablosu boş');
      ok(((store['sg-yil'].innerHTML || '').match(/<tr/g) || []).length === d.sigorta.yillar.length + 1,
         'sigorta: yıllık tablo satır sayısı tutmuyor');
      const eq = global.__charts.find(x => x.id === 'eqchart');
      ok(eq && eq0 && eq.seri === eq0.seri + 1, 'sigorta: sermaye eğrisine sigortalı çizgi eklenmedi');
      ok(!(store['errbox'].textContent || ''), `sigorta: hata kutusu dolu: ${store['errbox'].textContent}`);
      // payload: arayüz seçimi API'ye doğru gidiyor mu
      store['sgHazir'].value = 'ozel'; store['sgTur'].value = 'spread';
      store['sgOtm'].value = '5'; store['sgAltOtm'].value = '20';
      const pl = buildBelgePayload();
      ok(pl.sigorta && pl.sigorta.hazir === 'ozel' && pl.sigorta.tur === 'spread' && pl.sigorta.alt_otm === 20,
         'sigorta: özel ayar payload\'a yansımıyor');
      store['sgHazir'].value = 'kapali';
      ok(!buildBelgePayload().sigorta, 'sigorta: kapalıyken payload\'da sigorta var');
      console.log(`  sigorta: kart + olay ${d.sigorta.olaylar.length} + yıl ${d.sigorta.yillar.length} + 3. eğri ✓`);
    }
  }
  console.log(hata ? `\n${hata} HATA` : '\nTÜM ARAYÜZ TESTLERİ GEÇTİ');
  process.exit(hata ? 1 : 0);
})();
