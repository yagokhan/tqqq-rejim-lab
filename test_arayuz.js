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
const YONTEMLER = ['usta', 'belge', 'makro', 'deney', 'rejim', 'sarkac'];

const html = fs.readFileSync(HTML, 'utf8');
const js = [...html.matchAll(/<script(?![^>]*src=)[^>]*>([\s\S]*?)<\/script>/g)].map(m => m[1]).join('\n');

const store = {};
let OPS = [];
function mk(id) {
  return {
    id, style: {}, dataset: {}, value: '', textContent: '', innerHTML: '',
    className: '', checked: false, disabled: false, title: '', children: [],
    appendChild() {}, addEventListener() {}, removeEventListener() {},
    scrollIntoView() {}, setAttribute() {}, getAttribute: () => null,
    insertAdjacentHTML() {}, focus() {}, click() {}, remove() {},
    querySelector: () => null, querySelectorAll: () => [], closest: () => null,
    classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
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
for (const m of html.matchAll(/id="([^"]+)"/g)) store[m[1]] = mk(m[1]);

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
  global.__charts.push({ id: cv && cv.id, tip: cfg && cfg.type,
                         seri: cfg && cfg.data && (cfg.data.datasets||[]).length });
  return { destroy() {}, update() {}, data: {}, options: {} };
};
global.Chart.register = () => {};
global.Chart.defaults = { font: {}, plugins: { legend: {} }, scale: {} };
global.__hist = null;
global.fetch = async () => ({ ok: true, status: 200, json: async () => global.__hist || {} });
global.document = {
  getElementById: id => store[id] || (store[id] = mk(id)),
  querySelector: sel => { const m = /^#(.+)$/.exec(sel); return m ? (store[m[1]] || (store[m[1]] = mk(m[1]))) : mk('x'); },
  querySelectorAll: () => [], createElement: mk, addEventListener() {},
  body: { appendChild() {}, style: {} }, documentElement: mk('html'),
};
vm.runInThisContext(js);

const curl = u => JSON.parse(cp.execSync(`curl -sS "${u}"`, { maxBuffer: 1e8 }).toString());
const post = (u, b) => JSON.parse(cp.execSync(
  `curl -sS -X POST -H 'Content-Type: application/json' -d '${b}' "${u}"`, { maxBuffer: 1e8 }).toString());
const iso = x => { const m = String(x).match(/\d{4}-\d{2}-\d{2}/); return m ? m[0] : null; };
const shift = (s, n) => { const d = new Date(s + 'T00:00:00Z'); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); };

let hata = 0;
const ok = (kosul, mesaj) => { if (!kosul) { hata++; console.log('  ❌ ' + mesaj); } };

(async () => {
  console.log(`backtest.html + http://127.0.0.1:${PORT}\n`);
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

  console.log('\nPanel görünürlüğü:');
  const paneller = YONTEMLER.map(y => y + '-params');
  for (const y of YONTEMLER) {
    store['method'].value = y;
    onMethodChange();
    const gorunen = paneller.filter(id => store[id] && store[id].style.display === '');
    ok(gorunen.length === 1 && gorunen[0] === y + '-params', `${y}: panel ${gorunen.join(',') || 'yok'}`);
    console.log(`  ${y.padEnd(7)} → ${gorunen.join(', ') || '(yok)'}`);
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

  console.log(hata ? `\n${hata} HATA` : '\nTÜM ARAYÜZ TESTLERİ GEÇTİ');
  process.exit(hata ? 1 : 0);
})();
