#!/usr/bin/env node
// Текстовые слои шаблона hitoria — прозрачные PNG (Playwright, Inter + Noto Color Emoji), по скиллу song-ad-montage-hitoria.
// Отличие от скилла: шрифт заголовка сам уменьшается, пока каждая строка ТЗ влезает в одну строку и блок не уходит ниже safe-зоны.
//   node templates/hitoria/layers.mjs <spec.json> <out_dir>
// spec: {text:{headline, highlight[], sub, button, end_headline, end_highlight[], end_sub, end_button}, formats:{"9x16":{w,h,grad_from,block_top,safe}}}
// Выход: <out>/<формат>/{grad,blk,end}.png и fit.json (итоговые размеры и нижняя граница блока — для QA).
import { chromium } from 'playwright';
import fs from 'fs';
import path from 'path';
import { fileURLToPath, pathToFileURL } from 'url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const css = p => pathToFileURL(path.join(ROOT, 'node_modules', p)).href;
const [specPath, OUT] = process.argv.slice(2);
const spec = JSON.parse(fs.readFileSync(specPath, 'utf8'));
const T = spec.text;

const esc = s => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
function lines(text, hl) {                 // строки ТЗ -> <div class="ln">, выделенные фрагменты -> <span class="y">
  return text.split('\n').map(line => {
    let h = esc(line);
    for (const w of [...(hl || [])].sort((a, b) => b.length - a.length)) {
      const e = esc(w);
      if (e && h.toLowerCase().includes(e.toLowerCase())) {
        const i = h.toLowerCase().indexOf(e.toLowerCase());
        h = h.slice(0, i) + `<span class="y">${h.slice(i, i + e.length)}</span>` + h.slice(i + e.length);
      }
    }
    return `<div class="ln">${h}</div>`;
  }).join('');
}
const PLANE = '<svg width="1em" height="1em" viewBox="0 0 24 24"><circle cx="12" cy="12" r="12" fill="#1a1206"/><path d="M5.5 11.6l11.2-4.4c.5-.2 1 .1.8.9l-1.9 9c-.1.6-.5.8-1 .5l-2.9-2.1-1.4 1.3c-.2.2-.3.3-.6.3l.2-2.9 5.3-4.8c.2-.2 0-.3-.3-.1L8.4 13.4l-2.8-.9c-.6-.2-.6-.6.1-.9z" fill="#ffd76a"/></svg>';

const browser = await chromium.launch();
const fit = {};
try {
  for (const [name, f] of Object.entries(spec.formats)) {
    const page = await browser.newPage({ viewport: { width: f.w, height: f.h } });
    const padX = f.safe.left + 15, maxBottom = f.safe.bottom - 40;
    const head = `<link rel="stylesheet" href="${css('@fontsource/inter/500.css')}"><link rel="stylesheet" href="${css('@fontsource/inter/900.css')}">
<link rel="stylesheet" href="${css('@fontsource/noto-color-emoji/index.css')}"><style>
html,body{margin:0;width:${f.w}px;height:${f.h}px;background:transparent;font-family:Inter,'Noto Color Emoji',sans-serif}
.g{position:absolute;left:0;right:0;top:${f.grad_from}px;bottom:0;background:linear-gradient(rgba(0,0,0,0),rgba(0,0,0,.55) 35%,rgba(0,0,0,.7))}
.blk{position:absolute;left:${padX}px;right:${f.w - (f.safe.right - 15)}px;top:${f.block_top}px;text-align:center;color:#fff}
.h{font-weight:900;font-size:88px;line-height:1.03;letter-spacing:-1.5px;text-transform:uppercase;text-shadow:0 4px 22px rgba(0,0,0,.6)}
.ln{white-space:nowrap}.y{color:#ffd76a}
.s{margin-top:24px;font-weight:500;font-size:38px;line-height:1.3;color:#f3eadb;text-shadow:0 2px 10px rgba(0,0,0,.7)}
.btn{display:inline-flex;align-items:center;gap:18px;margin-top:34px;background:#ffd76a;color:#1a1206;font-weight:900;font-size:46px;padding:22px 46px 22px 26px;border-radius:999px;box-shadow:0 12px 40px rgba(0,0,0,.45)}
.btn svg{width:1.1em;height:1.1em}
.end{position:absolute;inset:0;background:radial-gradient(ellipse at 50% 40%,rgba(40,24,12,.78),rgba(12,7,4,.92));display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;color:#fff;padding:0 ${padX}px}
.end .h{font-size:96px}.end .s{font-size:44px}.end .btn{font-size:52px;margin-top:50px}</style>`;
    const layers = {
      grad: '<div class="g"></div>',
      blk: `<div class="blk"><div class="h">${lines(T.headline, T.highlight)}</div><div class="s">${lines(T.sub)}</div><div class="btn">${PLANE}${esc(T.button)}</div></div>`,
      end: `<div class="end"><div class="h">${lines(T.end_headline, T.end_highlight)}</div><div class="s">${lines(T.end_sub)}</div><div class="btn">${PLANE}${esc(T.end_button)}</div></div>`,
    };
    fs.mkdirSync(path.join(OUT, name), { recursive: true });
    fit[name] = {};
    for (const [k, html] of Object.entries(layers)) {
      await page.setContent(head + html);
      await page.evaluate(() => document.fonts.ready);
      await page.waitForTimeout(300);
      // подгонка: строки не переносятся и не шире блока; блок не ниже safe.bottom
      fit[name][k] = await page.evaluate(({ maxBottom, isEnd }) => {
        const box = document.querySelector(isEnd ? '.end' : '.blk');
        if (!box) return null;
        const h = box.querySelector('.h'), s = box.querySelector('.s');
        const inner = () => box.clientWidth - (isEnd ? parseFloat(getComputedStyle(box).paddingLeft) * 2 : 0);
        const widest = el => Math.max(...[...el.querySelectorAll('.ln')].map(l => l.scrollWidth));
        let hs = parseFloat(getComputedStyle(h).fontSize), ss = parseFloat(getComputedStyle(s).fontSize);
        while (widest(h) > inner() && hs > 40) { hs -= 2; h.style.fontSize = hs + 'px'; }
        while (widest(s) > inner() && ss > 26) { ss -= 1; s.style.fontSize = ss + 'px'; }
        const bottom = () => box.getBoundingClientRect().top + [...box.children].reduce((m, c) => Math.max(m, c.getBoundingClientRect().bottom - box.getBoundingClientRect().top), 0);
        if (!isEnd) while (bottom() > maxBottom && hs > 40) { hs -= 2; h.style.fontSize = hs + 'px'; }
        return { headline_px: hs, sub_px: ss, bottom: Math.round(bottom()), top: Math.round(box.getBoundingClientRect().top) };
      }, { maxBottom, isEnd: k === 'end' });
      await page.screenshot({ path: path.join(OUT, name, k + '.png'), omitBackground: true });
    }
    await page.close();
  }
} finally { await browser.close(); }
fs.writeFileSync(path.join(OUT, 'fit.json'), JSON.stringify(fit, null, 1));
console.log(JSON.stringify(fit));
