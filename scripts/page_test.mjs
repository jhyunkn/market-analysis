// Browser smoke test of the published page: loads it in headless Chromium the way a reader would and fails if the
// page throws errors, a data file does not load, a key section is empty, values like "undefined" or "NaN" show up,
// or the layout overflows a phone screen. Usage: node scripts/page_test.mjs [url]   (needs the playwright package)
import { chromium } from 'playwright';

const url = process.argv[2] || 'https://jhyunkn.github.io/market-analysis/';
const problems = [];
const browser = await chromium.launch();

async function load(width) {
  const page = await browser.newPage({ viewport: { width, height: 900 } });
  page.on('pageerror', (e) => problems.push(`${width}px: page error: ${e.message}`));
  // A momentary GitHub Pages 503 is retried by the page; it counts only if the same file never loaded.
  const failed = new Map(), loaded = new Set(); let blips = 0;
  page.on('console', (m) => { if (m.type() !== 'error') return; if (/status of 50\d/.test(m.text())) { blips++; return; } problems.push(`${width}px: console error: ${m.text().slice(0, 200)}`); });
  page.on('response', (r) => { if (!/\/data\/[^?]+\.json/.test(r.url())) return; const f = r.url().split('?')[0].split('/').pop();
    if (r.status() < 400) loaded.add(f); else if (r.status() >= 500) failed.set(f, r.status()); else problems.push(`${width}px: ${f} returned ${r.status()}`); });
  page.__checkBlips = () => { for (const [f, st] of failed) if (!loaded.has(f)) problems.push(`${width}px: ${f} returned ${st} and never loaded`); };
  await page.goto(url + (url.includes('?') ? '&' : '?') + 't=' + Date.now(), { waitUntil: 'networkidle', timeout: 60000 });
  await page.waitForTimeout(3000);
  return page;
}

const page = await load(1280);
const text = async (sel) => (await page.locator(sel).first().innerText().catch(() => '')).trim();
const body = await page.locator('body').innerText();
for (const bad of ['undefined', 'NaN', '[object Object]', 'Infinity']) if (body.includes(bad)) problems.push(`page text contains "${bad}"`);
const raw = body.match(/\d\.\d{6,}/); if (raw) problems.push(`unrounded number on the page: ${raw[0]}`);
const negZero = body.match(/[−-]0(\.0+)?%/); if (negZero) problems.push(`"${negZero[0]}" on the page (should read 0%)`);
{ // Contribution card math: never sells, spends exactly the contribution, fills the biggest dollar gap first.
  const al = await page.evaluate(() => window.__mmAllocate && [window.__mmAllocate([{ t: 60, b: 52000 }, { t: 40, b: 30000 }], 1000), window.__mmAllocate([{ t: 50, b: 0 }, { t: 50, b: 0 }], 1001), window.__mmAllocate([{ t: 90, b: 100 }, { t: 10, b: 900 }], 100)]);
  if (!al) problems.push('contribution card missing (__mmAllocate)');
  else if (JSON.stringify(al.map((x) => x.give)) !== '[[0,1000],[501,500],[100,0]]') problems.push('contribution card math wrong: ' + JSON.stringify(al.map((x) => x.give))); }
const failedParts = await page.locator('.drawfail').count(); if (failedParts) problems.push(`${failedParts} part(s) of the page could not be drawn (see console errors)`);
if (/failed to load/i.test(await text('[data-draw=freshness]'))) problems.push('freshness line says data failed to load');
for (const d of ['rtread', 'desksum', 'livestrip', 'stread', 'stbeat', 'valread', 'cyread']) {
  const t = d === 'desksum' ? ((await page.locator('[data-draw=desksum]').first().textContent().catch(() => '')) || '').trim() : await text(`[data-draw=${d}]`);
  if (!t || t === '—' || /^Loading/.test(t)) problems.push(`section "${d}" is empty`);
}
const items = await page.locator('[data-draw=rtlong] .rtitem, [data-draw=rtshort] .rtitem').count();
if (!items && !/No stock passes/.test(await text('[data-draw=rtlong]'))) problems.push('no stock ratings listed');
const rows = await page.locator('#oltable tbody tr').count();
if (rows < 100) problems.push(`stock table has only ${rows} rows`);
const ratedRows = await page.locator('[data-draw=rttable] tbody tr').count();
if (ratedRows < 100) problems.push(`ratings table has only ${ratedRows} rows`);
if (items) {
  await page.locator('[data-draw=rtlong] .rtitem, [data-draw=rtshort] .rtitem').first().click();
  await page.waitForTimeout(1500);
  if (!/Long-term rating/i.test(await text('[data-draw=olrate]'))) problems.push('clicking a rated stock did not show its rating card');
}

// Dec 22 2026: the "Add to a stock?" card was blank until a search, so the reader could not find it; it must list stocks up front
if (!(await page.locator('#addcard .addchip').count()) && !/No stock|Loading/.test(await text('#addcard'))) problems.push('the "Add to a stock?" card shows no stocks before a search');
// Contradictions found in the Dec 13 2026 review: each check reads what a visitor sees, not the data behind it.
const tq = await text('[data-draw=enzone]');
if (/yes/i.test(tq.split('\n')[1] || tq) && /Timing:.*is out/.test(tq)) problems.push('TQQQ price card says "yes" while the trend rule it cites is out');
const picks = await page.evaluate(async () => { const d = await (await fetch('data/outlook_summary.json?t=' + Date.now())).json();
  const rows = d.rows.filter((r) => r.price);
  const deep = rows.filter((r) => r.dd_52w_pct < -40).slice(0, 2), thin = rows.filter((r) => r.analysts != null && r.analysts < 3 && r.upside_to_mean_pct > 100).slice(0, 1), pin = rows.filter((r) => r.pinned).slice(0, 1);
  return [...deep, ...thin, ...pin].map((r) => ({ s: r.symbol, dd: r.dd_52w_pct, pinned: !!r.pinned, thin: r.analysts < 3 })); });
for (const p of picks) {
  // the search answers "should I add?" on Today first; its link opens the full stock section
  await page.fill('#q', p.s); await page.getByRole('button', { name: 'Show', exact: true }).click(); await page.waitForTimeout(800);
  const ans = await text('#addcard .addans b'), why = await text('#addcard .addnext');
  if (!/^(Add|Wait|Don't add|Not applicable|Not enough data)/.test(ans) || !why) problems.push(`${p.s}: the "Add to a stock?" card gives no answer ("${ans}")`);
  if (p.pinned && !/^Not applicable/.test(ans)) problems.push(`${p.s}: pinned to a takeover price but the add card says "${ans}"`);
  if (/^Wait/.test(ans) && !/Turns to Add if/.test(why)) problems.push(`${p.s}: "Wait" without saying what would change it`);
  await page.locator('#addcard .addlink').click(); await page.waitForTimeout(1500);
  const head = await text('[data-draw=olsummary], #fan');
  if (p.dd < -15 && /near its high/i.test(head)) problems.push(`${p.s} is ${p.dd}% below its high but the page says "near its high"`);
  if (p.pinned && !(await text('[data-draw=oldeal]'))) problems.push(`${p.s} looks pinned to a takeover price but shows no takeover note`);
  const tsig = await page.locator('[data-draw=oltechsig] tbody tr').count(), tread = await text('[data-draw=oltech]');
  if (tsig !== 14 || !/RSI|crypto|No daily/.test(tread) || (!/crypto|No daily/.test(tread) && !/Signals in the last 2 weeks/.test(await text('[data-draw=oltechfired]')))) problems.push(`${p.s}: technical check shows ${tsig} signals ("${tread.slice(0, 50)}")`);
  if (!(await text('[data-draw=olstreet]'))) problems.push(`${p.s}: street view is empty`);
  const ddRows = await page.locator('[data-draw=oldeep] tbody tr').count();
  if (ddRows < 3 || !/What would change the picture/.test(await text('[data-draw=oldeepnote]'))) problems.push(`${p.s}: full check shows ${ddRows} areas`);
  const bzRows = await page.locator('[data-draw=olbuy] tbody tr').count(), bzRead = await text('[data-draw=olbuyread]');
  if (p.pinned ? !/Not applicable/.test(bzRead) : (bzRows !== 5 || !/Even odds/.test(bzRead))) problems.push(`${p.s}: buy price vs time shows ${bzRows} rows ("${bzRead.slice(0, 60)}")`);
  if (p.thin && /\d+% buy of \d/.test(await text('#fan')) && !/not counted/.test(await text('#fan'))) problems.push(`${p.s}: a target from under 3 analysts is shown as if it counts`);
}

// open the folded background sections too, so their charts and lazily loaded data get exercised
await page.evaluate(() => document.querySelectorAll('.bggroup').forEach((g) => window.maOpenGroup && window.maOpenGroup(g.id)));
await page.waitForTimeout(5000);
// press every button and fold, and step through every dropdown: any error they raise is caught by the console listener above
const clicked = await page.evaluate(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms)); let k = 0;
  for (const el of [...document.querySelectorAll('button, summary')]) { if (el.id === 'themebtn') continue; el.click(); k++; await sleep(15); }
  for (const s of [...document.querySelectorAll('select')]) for (const o of [...s.options].slice(0, 3)) { s.value = o.value; s.dispatchEvent(new Event('change', { bubbles: true })); await sleep(100); }
  document.querySelectorAll('.bggroup').forEach((g) => window.maOpenGroup && window.maOpenGroup(g.id)); return k; });
if (clicked < 50) problems.push(`only ${clicked} buttons found to press`);
await page.waitForTimeout(3000);
for (const d of ['mhgauges', 'strip']) if (!((await page.locator(`[data-draw=${d}]`).first().textContent().catch(() => '')) || '').trim() && !(await page.locator(`[data-draw=${d}] svg`).count())) problems.push(`background section "${d}" is empty after opening`);

// accessibility: serious or critical WCAG A/AA problems (axe-core, when installed next to playwright)
try {
  const { createRequire } = await import('node:module'); const fs = await import('node:fs');
  const axePath = createRequire(import.meta.url.startsWith('file:') ? process.cwd() + '/' : import.meta.url).resolve('axe-core/axe.min.js');
  await page.evaluate(() => document.querySelectorAll('details').forEach((d) => { d.open = true; }));
  await page.addScriptTag({ content: fs.readFileSync(axePath, 'utf8') });
  const bad = await page.evaluate(async () => (await axe.run(document, { runOnly: ['wcag2a', 'wcag2aa'] })).violations.filter((v) => v.impact === 'serious' || v.impact === 'critical').map((v) => `${v.id} (${v.nodes.length}): ${v.nodes[0].target.join(' ')}`));
  bad.forEach((b) => problems.push('accessibility: ' + b));
} catch (e) { if (!/Cannot find module/.test(String(e))) problems.push('accessibility check failed to run: ' + String(e).slice(0, 120)); }

const phone = await load(390);
const over = await phone.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
if (over > 1) problems.push(`page is ${over}px wider than a 390px phone screen`);
// Dec 22 2026: the TQQQ chart's phone legend spilled out of its fixed-height box and printed over the links below it
for (const w of [phone, page]) { const spill = await w.evaluate(() => [...document.querySelectorAll('.chart')].filter((c) => c.offsetParent).flatMap((c) => { const cb = c.getBoundingClientRect();
  return [...c.children].filter((k) => !k.classList.contains('tip') && getComputedStyle(k).position !== 'absolute' && k.getBoundingClientRect().height && k.getBoundingClientRect().bottom > cb.bottom + 2).map(() => c.dataset.draw); }));
  if (spill.length) problems.push(`chart content spills out of its box onto the text below: ${[...new Set(spill)].join(', ')}`); }

// Acceptance tests for Today in brief, on the real data files with only the dates and one rule flag changed:
//  - missed-refresh day: the contribution is still sized, the extra-buy card refuses a verdict and names the stale input, nothing is logged
//  - fresh-data day: a rule that won its backtest but has a thin live record says "Research only" (never a buy)
//  - stale positions: the card asks for a refresh instead of sizing; and the scorecard arithmetic on a fixed example
{
  const base = url.replace(/[?#].*$/, '').replace(/\/?$/, '/');
  const entry0 = await (await fetch(base + 'data/tqqq_entry.json?t=' + Date.now())).json(), asof = entry0.rows[0].now.asof;
  const plus = (iso, n) => new Date(new Date(iso + 'T00:00:00Z').getTime() + n * 864e5).toISOString().slice(0, 10);
  const scenario = async (label, { today, expected, beats, posAsof, inputs }) => {
    const pg = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    pg.on('pageerror', (e) => problems.push(`${label}: page error: ${e.message}`));
    await pg.addInitScript(([t, p]) => { window.__mmToday = t; try { if (!sessionStorage.getItem('seeded')) { localStorage.clear(); sessionStorage.setItem('seeded', '1'); }
      localStorage.setItem('ma-mymoney', JSON.stringify({ rows: [{ n: 'Stocks', t: 60, b: 5500, c: null }, { n: 'Bonds', t: 40, b: 4500, c: null }], amt: 1000, asof: p, day: 1 })); } catch (e) { /* */ } }, [today, posAsof]);
    await pg.route('**/data/tqqq_entry.json*', async (route) => { const r = await route.fetch(), j = await r.json(), row = j.rows[0];
      row.now.would_buy_today = ['dip10']; row.rules.dip10.beats_monthly = beats; row.now.tbill_month = today.slice(0, 7); row.now.tbill_pct = row.now.tbill_pct ?? 4.3; row.live_since = plus(today, -20);
      await route.fulfill({ response: r, json: j }); });
    await pg.route('**/data/health.json*', async (route) => { const r = await route.fetch(), j = await r.json(), h = j.rows[0];
      h.expected_session = expected; h.datasets = { ...(h.datasets || {}), tqqq_lab: asof, tqqq_entry: asof }; if (inputs) { h.inputs = inputs; h.problems = []; h.ok = true; } await route.fulfill({ response: r, json: j }); });
    await pg.goto(base + '?t=' + Date.now(), { waitUntil: 'networkidle', timeout: 60000 }); await pg.waitForTimeout(2500);
    const tiles = await pg.locator('.brief .btile').allInnerTexts();
    return { pg, tiles, call: await pg.evaluate(() => window.__mmCall && window.__mmCall()) };
  };
  { // missed refresh: the TQQQ prices are a session behind
    const { pg, tiles, call } = await scenario('missed-refresh day', { today: plus(asof, 1), expected: plus(asof, 1), beats: true, posAsof: plus(asof, 1) });
    const t = tiles.join('\n');
    if (!/Where it goes:\s*\$1,000 → Stocks \$1,000/.test(t) || !/Stocks 59\.1%/.test(t)) problems.push('missed-refresh day: contribution not sized correctly: ' + (tiles[0] || '').replace(/\s+/g, ' ').slice(0, 160));
    if (!/Can't assess/.test(tiles[1] || '') || !/TQQQ and QQQ prices/.test(tiles[1] || '')) problems.push('missed-refresh day: extra-buy card does not refuse and name the stale input: ' + (tiles[1] || '').replace(/\s+/g, ' ').slice(0, 160));
    if (/Research only|Evidence/.test(tiles[1] || '')) problems.push('missed-refresh day: extra-buy card still gives a verdict');
    await pg.evaluate(() => { document.getElementById('mymoney').open = true; const b = document.querySelector('.mmsave'); if (b) b.click(); });
    const logged = await pg.evaluate(() => JSON.parse(localStorage.getItem('ma-decisions') || '[]').length), dis = await pg.evaluate(() => document.querySelector('.mmsave')?.disabled);
    if (logged || !dis || !call || call.kind !== 'cant') problems.push(`missed-refresh day: a call could be logged (logged ${logged}, button disabled ${dis}, kind ${call && call.kind})`);
    await pg.close();
  }
  { // fresh data, a rule that won its backtest, 20 days of live record
    const { pg, tiles } = await scenario('fresh-data day', { today: asof, expected: asof, beats: true, posAsof: asof });
    if (!/Research only/.test(tiles[1] || '') || /Evidence-backed|Can't assess/.test(tiles[1] || '')) problems.push('fresh-data day: thin live record does not say "Research only": ' + (tiles[1] || '').replace(/\s+/g, ' ').slice(0, 160));
    await pg.evaluate(() => { document.getElementById('mymoney').open = true; document.querySelector('.mmsave').click(); });
    const L = await pg.evaluate(() => JSON.parse(localStorage.getItem('ma-decisions') || '[]'));
    if (L.length !== 1 || !L[0].terms || L[0].terms.amt !== 1000 || L[0].terms.end !== plus(asof, 90) || L[0].terms.fee !== 0.001) problems.push('fresh-data day: logged call is missing its frozen terms: ' + JSON.stringify(L).slice(0, 200));
    const sc = await pg.evaluate(() => { const W = [['2026-01-09', 0, 52, 45, 50], ['2026-02-06', 0, 61, 58, 60], ['2026-04-03', 0, 71, 40, 70]].map((r) => [...r, 0, 0, 0]);
      return window.__mmScore({ d: '2026-01-02', terms: { d: '2026-01-02', amt: 1000, px: 50, fee: 0.001, tbill: 4, regular: '2026-02-01', end: '2026-04-02' } }, { cols: ['date', 'open', 'high', 'low', 'close', 'volume', 'ma50', 'ma200'], weeks: W }); });
    // extra buy: 1000*0.999/50*70 = 1398.60; plan: 1000*(1+0.04*30/365) = 1003.29 in T-bills, *0.999/60*70 = 1169.33; worst: 40 low after a 61 high = -34.4%
    if (!sc || sc.state !== 'miss' || Math.abs(sc.diff - 229.27) > 0.05 || Math.abs(sc.worst + 0.3443) > 0.001) problems.push('scorecard arithmetic wrong: ' + JSON.stringify(sc));
    await pg.close();
  }
  { // an input stopped at its source while every file rebuilt on time (FRED, Dec 2026): say which, mark only the panels using it
    const inp = (key, label, last, ok, panels, extra = {}) => ({ key, label, last, ok, panels, age_days: 9, limit_days: 4, estimated: false, note: null, ...extra });
    const inputs = [inp('treasury', 'Treasury yields', asof, true, ['regime', 'ahead']), inp('credit', 'High-yield credit spread', plus(asof, -8), false, ['regime', 'drivers', 'market'], { estimated: true, note: 'carried forward as an estimate from bond-fund prices' }),
      inp('sentiment', 'Consumer sentiment', '2026-10-01', false, ['regime'])];
    const { pg, tiles } = await scenario('stopped input', { today: asof, expected: asof, beats: false, posAsof: asof, inputs });
    const st = await pg.evaluate(() => { const s = document.getElementById('topstale'), b = (id) => document.querySelector(`#${id} h2 .pbadge`)?.textContent || '';
      return { shown: !s.hidden, text: s.textContent, regime: b('regime'), strategy: b('strategy'), glance: [...document.querySelectorAll('.glance .grow')].map((a) => a.textContent) }; });
    if (!st.shown || !/Prices and decisions are current/.test(st.text) || !/High-yield credit spread: official figure from/.test(st.text) || !/Consumer sentiment: latest is the October reading/.test(st.text)) problems.push('stopped input: the status line does not name the inputs: ' + st.text.slice(0, 200));
    if (st.regime !== 'Partly behind' || st.strategy !== 'Current') problems.push(`stopped input: badges wrong (Macro "${st.regime}", Strategy lab "${st.strategy}")`);
    if (st.glance.length !== 6 || !/Partly behind/.test(st.glance.find((g) => g.startsWith('Background')) || '') || st.glance.some((g) => /Not available right now/.test(g) && !g.startsWith('Background'))) problems.push('stopped input: research at a glance is incomplete: ' + st.glance.map((g) => g.slice(0, 60)).join(' | '));
    if (/Can't assess/.test(tiles[1] || '')) problems.push('stopped input: a research input behind must not block the extra-buy check');
    // backup round trip: restore a saved file into a fresh browser
    await pg.evaluate(() => { localStorage.removeItem('ma-mymoney'); document.getElementById('mymoney').open = true; });
    await pg.locator('.mmbackup input[type=file]').setInputFiles({ name: 'b.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify({ kind: 'market-analysis backup', v: 1, saved: asof + 'T12:00:00Z',
      mymoney: { rows: [{ n: 'Growth', t: 100, b: 2000, c: null }], amt: 500, asof, day: 3 }, decisions: [{ d: asof, at: asof + 'T13:00:00Z', kind: 'noreason' }] })) });
    await pg.waitForTimeout(500);
    const rb = await pg.evaluate(() => ({ mm: JSON.parse(localStorage.getItem('ma-mymoney') || 'null'), n: JSON.parse(localStorage.getItem('ma-decisions') || '[]').length, tile: document.querySelector('.brief .btile')?.textContent || '' }));
    if (!rb.mm || rb.mm.rows[0].n !== 'Growth' || rb.n < 1 || !/Growth \$500/.test(rb.tile)) problems.push('backup restore did not bring back holdings and the log: ' + JSON.stringify(rb).slice(0, 200));
    await pg.close();
  }
  { // positions snapshot a month old
    const { pg, tiles } = await scenario('stale positions', { today: asof, expected: asof, beats: false, posAsof: plus(asof, -30) });
    if (!/Refresh positions before sizing/.test(tiles[0] || '')) problems.push('stale positions: the card sized the contribution anyway: ' + (tiles[0] || '').replace(/\s+/g, ' ').slice(0, 120));
    if (!/No reason to deviate/.test(tiles[1] || '')) problems.push('a failed rule should give "No reason to deviate": ' + (tiles[1] || '').replace(/\s+/g, ' ').slice(0, 120));
    await pg.close();
  }
}

page.__checkBlips(); phone.__checkBlips();
await browser.close();
if (problems.length) { console.log(`page test: ${problems.length} problem(s)\n- ` + [...new Set(problems)].join('\n- ')); process.exit(1); }
console.log(`page test: ok (${rows} stocks, ${ratedRows} rated, ${items} on the Strong lists)`);
