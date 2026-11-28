#!/usr/bin/env node
// Этап 2: поиск видео в Pinterest по запросам брифа. Браузер Playwright (+ cookies, если есть), фильтр «Видео»,
// ответы внутреннего API BaseSearchResource перехватываются — из них берутся прямые ссылки на mp4/HLS, размеры, длительность.
//   node pipeline/search.mjs --brief briefs/pilot_hit_mama.json --creative tz1 [--slots 1,3] [--max-queries 3] [--headful]
// Cookies: .secrets/pinterest_cookies.txt (Netscape) или .json (массив из Cookie-Editor); путь можно задать PINTEREST_COOKIES.
// Результат: work/<бриф>/<ролик>/candidates.json — дописывается; уже сделанные запросы повторно не ищутся.
import { chromium } from 'playwright';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const arg = (k, d) => { const i = process.argv.indexOf('--' + k); return i < 0 ? d : (process.argv[i + 1] && !process.argv[i + 1].startsWith('--') ? process.argv[i + 1] : true); };
const briefPath = arg('brief'), cid = arg('creative');
if (!briefPath || !cid) { console.error('usage: search.mjs --brief <json> --creative <id> [--slots 1,2] [--max-queries N] [--headful]'); process.exit(2); }
const brief = JSON.parse(fs.readFileSync(briefPath, 'utf8'));
const cr = brief.creatives.find(c => c.id === cid);
if (!cr) { console.error('нет ролика', cid); process.exit(2); }
const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, 'config/search.json'), 'utf8'));
const onlySlots = arg('slots') ? String(arg('slots')).split(',').map(Number) : null;
const maxQ = +arg('max-queries', 0);
const dir = path.join(ROOT, 'work', path.basename(briefPath, '.json'), cid);
fs.mkdirSync(dir, { recursive: true });
const candPath = path.join(dir, 'candidates.json');
const state = fs.existsSync(candPath) ? JSON.parse(fs.readFileSync(candPath, 'utf8')) : { done: {}, pins: {} };
// пустая выдача — почти всегда временный лимит Pinterest, а не «ничего нет»: такие запросы повторяем
for (const [k, v] of Object.entries(state.done)) if (!v.results) delete state.done[k];
const save = () => { fs.writeFileSync(candPath + '.tmp', JSON.stringify(state, null, 1)); fs.renameSync(candPath + '.tmp', candPath); };
const readJson = (p, d) => { try { return JSON.parse(fs.readFileSync(p, 'utf8')); } catch { return d; } };
const sleep = ms => new Promise(r => setTimeout(r, ms));
const jitter = () => sleep(1000 * (cfg.delay_s[0] + Math.random() * (cfg.delay_s[1] - cfg.delay_s[0])));

// ---------- cookies ----------
function loadCookies() {
  const cands = [process.env.PINTEREST_COOKIES, '.secrets/pinterest_cookies.txt', '.secrets/pinterest_cookies.json', 'secrets/pinterest_cookies.txt']
    .filter(Boolean).map(p => path.resolve(ROOT, p));
  const file = cands.find(p => fs.existsSync(p));
  if (!file) return { cookies: [], file: null };
  const text = fs.readFileSync(file, 'utf8');
  let cookies = [];
  if (text.trim().startsWith('[')) {
    cookies = JSON.parse(text).map(c => ({ name: c.name, value: c.value, domain: c.domain, path: c.path || '/',
      expires: c.expirationDate ? Math.floor(c.expirationDate) : -1, httpOnly: !!c.httpOnly, secure: !!c.secure,
      sameSite: ({ no_restriction: 'None', lax: 'Lax', strict: 'Strict' })[c.sameSite] || 'Lax' }));
  } else {
    for (let line of text.split('\n')) {
      let httpOnly = false;
      if (line.startsWith('#HttpOnly_')) { httpOnly = true; line = line.slice(10); }
      if (!line.trim() || line.startsWith('#')) continue;
      const [domain, , p, secure, exp, name, ...v] = line.split('\t');
      if (!name) continue;
      cookies.push({ name, value: v.join('\t').trim(), domain, path: p, secure: secure === 'TRUE', httpOnly, expires: +exp || -1, sameSite: 'Lax' });
    }
  }
  return { cookies: cookies.filter(c => /pinterest\./.test(c.domain)), file };
}

// ---------- разбор пина ----------
function videoLists(o, out = []) {          // все video_list внутри пина (обычные пины и idea/story-пины)
  if (!o || typeof o !== 'object') return out;
  if (o.video_list && typeof o.video_list === 'object') out.push(o.video_list);
  for (const v of Object.values(o)) if (v && typeof v === 'object') videoLists(v, out);
  return out;
}
function parsePin(r) {
  const lists = videoLists(r);
  if (!lists.length) return null;
  const vars = lists.flatMap(l => Object.entries(l).map(([k, v]) => ({ k, ...v }))).filter(v => v && v.url);
  if (!vars.length) return null;
  const mp4 = vars.filter(v => /\.mp4(\?|$)/.test(v.url)).sort((a, b) => (b.height || 0) - (a.height || 0))[0];
  const hls = vars.find(v => /\.m3u8/.test(v.url));
  const best = mp4 || hls;
  const sig = (best.url.match(/([0-9a-f]{32})/) || [])[1] || best.url;
  const img = r.images && (r.images.orig || r.images['736x'] || r.images['474x'] || Object.values(r.images)[0]);
  return {
    sig, pin: r.id, w: best.width, h: best.height, dur: (best.duration || 0) / 1000,
    mp4: mp4 ? mp4.url : null, hls: hls ? hls.url : null, thumb: img ? img.url : null,
    title: (r.grid_title || r.title || '').trim(), desc: (r.description || r.closeup_unified_description || '').trim().slice(0, 300),
    link: r.id && !String(r.id).startsWith('e1_') ? `https://www.pinterest.com/pin/${r.id}/` : null,
  };
}
const fits = p => {
  const f = cfg.filter, ar = p.h / p.w;
  return p.w && p.h && ar >= f.min_aspect && ar <= f.max_aspect && p.h >= f.min_height && p.dur >= f.min_duration_s && p.dur <= f.max_duration_s;
};

// ---------- запросы ----------
// Запросы слота: из брифа (en, ru) + варианты с модификаторами; extra — донабор от grade.py --refine.
// --max-queries режет только основные, донабор идёт всегда (ради него и перезапуск).
function queriesFor(slot) {
  const out = [];
  const isRu = q => /[а-яё]/i.test(q);
  for (const lang of ['en', 'ru']) {
    const mods = cfg.modifiers[lang] || [];
    slot.queries[lang].forEach((q, i) => {
      out.push(q);
      for (let j = 1; j < cfg.variants_per_query && mods.length; j++) out.push(`${q} ${mods[(i + j - 1) % mods.length]}`);
    });
  }
  const base = maxQ ? out.slice(0, maxQ) : out;
  const extra = (slot.queries.extra || []).flatMap(q => {
    const mods = cfg.modifiers[isRu(q) ? 'ru' : 'en'] || [];
    return cfg.variants_per_query > 1 && mods.length ? [q, `${q} ${mods[0]}`] : [q];
  });
  return [...new Set([...base, ...extra])];
}

let HOST = 'https://www.pinterest.com';      // с cookies — домен аккаунта (ru.pinterest.com и т.п.), иначе csrftoken не уйдёт

// Открыть страницу и собрать результаты внутреннего ресурса (поиск — BaseSearchResource, «Похожие» — RelatedModulesResource)
async function collect(page, url, resource, limit) {
  const batches = [];
  const onResp = async r => {
    if (!r.url().includes(`/resource/${resource}/get`)) return;
    try {
      const d = (await r.json()).resource_response?.data;
      batches.push(Array.isArray(d) ? d : (d?.results || []));
    } catch { /* не JSON */ }
  };
  page.on('response', onResp);
  try {
    await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 45000 });
    await page.waitForTimeout(4000);
    let seen = 0, idle = 0;
    for (let i = 0; i < cfg.max_scrolls && batches.flat().length < limit && idle < 2; i++) {
      await page.mouse.wheel(0, 5000);
      await page.waitForTimeout(2200);
      const n = batches.flat().length;
      idle = n === seen ? idle + 1 : 0; seen = n;
    }
  } finally { page.off('response', onResp); }
  return batches.flat();
}

// «Похожие» у лучших клипов (оценка Claude >= related_min_score): самый точный источник — Pinterest сам подбирает близкие видео
function relatedTasks(slot) {
  const grades = readJson(path.join(dir, 'grades.json'), {})[String(slot.n)] || {};
  const clips = readJson(path.join(dir, 'clips.json'), {});
  return Object.entries(grades)
    .filter(([sig, g]) => g.ok && g.score >= (cfg.related_min_score || 7) && clips[sig]?.pin && !String(clips[sig].pin).startsWith('e1_'))
    .sort((a, b) => b[1].score - a[1].score).slice(0, cfg.related_per_slot || 2)
    .map(([sig]) => ({ label: `related:${clips[sig].pin}`, url: `${HOST}/pin/${clips[sig].pin}/`, resource: 'RelatedModulesResource', limit: cfg.related_pins || 60 }));
}

// ---------- main ----------
const { cookies, file } = loadCookies();
const browser = await chromium.launch({ headless: !arg('headful') });
const ctx = await browser.newContext({ locale: 'en-US', viewport: { width: 1366, height: 900 },
  userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36' });
if (cookies.length) await ctx.addCookies(cookies);
const page = await ctx.newPage();
const logged = cookies.some(c => c.name === '_auth' && c.value === '1');
const sub = cookies.map(c => c.domain.replace(/^\./, '')).find(d => /^[a-z]{2}\.pinterest\.com$/.test(d));
if (sub) HOST = 'https://' + sub;
console.log(file ? `cookies: ${path.relative(ROOT, file)} (${cookies.length} шт., вход: ${logged ? 'да' : 'нет — проверь экспорт'}, ${HOST})` : 'cookies нет — без входа (только первая страница выдачи)');

let total = 0, empty = 0, paused = false, blocked = false;
try {
  outer:
  for (const slot of cr.slots) {
    if (onlySlots && !onlySlots.includes(slot.n)) continue;
    const tasks = queriesFor(slot).map(q => ({ label: q, url: HOST + '/search/videos/?q=' + encodeURIComponent(q) + '&rs=typed',
      resource: 'BaseSearchResource', limit: cfg.pins_per_query }));
    if (logged) tasks.push(...relatedTasks(slot));          // без входа id пинов скрыты — «Похожие» недоступны
    const extra = new Set(slot.queries.extra || []);
    const have = () => Object.values(state.pins).filter(p => p.slots.includes(slot.n)).length;
    let skipped = 0;
    for (const t of tasks) {
      const q = t.label, key = `${slot.n}|${q}`;
      if (state.done[key]) continue;
      // базовых запросов хватит: лимит Pinterest бережём для донабора (extra) и «Похожих»
      const targeted = q.startsWith('related:') || extra.has(q) || [...extra].some(x => q.startsWith(x + ' '));
      if (!targeted && cfg.enough_per_slot && have() >= cfg.enough_per_slot) { skipped++; continue; }
      let res;
      try { res = await collect(page, t.url, t.resource, t.limit); }
      catch (e) { console.log(`  слот ${slot.n} «${q}»: ошибка ${e.message.slice(0, 120)}`); continue; }
      if (!res.length) {
        empty++;
        console.log(`  слот ${slot.n} «${q}»: пустая выдача (${empty} подряд)`);
        if (empty >= 3 && !paused) { console.log('  похоже на лимит Pinterest — пауза 90 с'); paused = true; empty = 0; await sleep(90000); }
        else if (empty >= 3) { blocked = true; break outer; }
        continue;
      }
      empty = 0;
      let found = 0, fit = 0, fresh = 0;
      for (const r of res) {
        const p = parsePin(r);
        if (!p) continue;
        found++;
        if (!fits(p)) continue;
        fit++;
        const old = state.pins[p.sig];
        if (!old) { state.pins[p.sig] = { ...p, slots: [slot.n], queries: [q] }; fresh++; }
        else {
          if (!old.slots.includes(slot.n)) old.slots.push(slot.n);
          if (!old.queries.includes(q)) old.queries.push(q);
          for (const k of ['title', 'desc', 'link', 'mp4']) if (!old[k] && p[k]) old[k] = p[k];
        }
      }
      state.done[key] = { at: new Date().toISOString(), results: res.length, video: found, fit, fresh };
      total += fresh;
      save();
      console.log(`  слот ${slot.n} «${q}»: пинов ${res.length}, видео ${found}, подходят ${fit}, новых ${fresh}`);
      await jitter();
    }
    if (skipped) console.log(`  слот ${slot.n}: кандидатов уже ${have()} — пропущено базовых запросов: ${skipped}`);
  }
} finally {
  await browser.close();
}
const bySlot = {};
for (const p of Object.values(state.pins)) for (const s of p.slots) bySlot[s] = (bySlot[s] || 0) + 1;
console.log(`новых клипов: ${total}; всего кандидатов: ${Object.keys(state.pins).length}; по слотам: ${JSON.stringify(bySlot)}`);
console.log(candPath);
if (blocked) {
  console.log(`СТОП: Pinterest перестал отдавать выдачу (лимит${logged ? '' : ' без входа — помогут cookies'}). Перезапусти позже — продолжит с этого места.`);
  process.exit(3);
}
