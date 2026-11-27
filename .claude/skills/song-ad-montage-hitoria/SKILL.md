---
name: "song-ad-montage-hitoria"
description: "Монтаж рекламного ролика «песня в подарок» в формате Hitoria: 4–6 живых клипов, статичный текст в безопасной зоне, трек Suno, финальная карточка; 9:16 и 4:5."
---

# Монтаж рекламы «песня в подарок» (формат Hitoria)

Используй, когда пользователь даёт трек (обычно .m4a из Suno) и b-roll клипы и просит смонтировать рекламный ролик для Meta. Результат — два файла: 9:16 (1080×1920) и 4:5 (1080×1350), по ~15 сек.

## Формат ролика

- 0–~12 с: 4–6 живых клипов по 2–2,6 с, склейки встык. Поверх — ОДИН статичный текстовый блок, не меняется весь ролик.
- Последние ~3 с: финальная карточка — тёмная тёплая подложка поверх последнего клипа + крупный CTA.
- Звук: трек Suno, кусок, где звучит ИМЯ героя (обычно припев).

Текстовый блок: заголовок капсом (макс. 2 строки, ключевые слова жёлтым) → подзаголовок мелко (2 строки) → жёлтая кнопка-пилюля с иконкой-самолётиком «Переходи в бот ›».
Финальная карточка: «Подари маме / песню ❤️» → «Пробная версия — бесплатно» → кнопка «Переходи в Telegram-бот ›».

Без аватарок и логотипов сверху. Цвета не фиолетовые: белый текст, акцент #ffd76a, кнопка #ffd76a с текстом #1a1206, под текстом мягкое затемнение.

## Безопасные зоны

- 9:16: весь текст только в зоне y 270–1250 px, x 65–1015 px. Сверху — ник и прогресс-бар, снизу — интерфейс Reels. Ниже 1250 — только видео.
- 4:5: отступ 60–80 px от краёв.
- Если заголовок уходит в 3 строки и кнопка ниже 1250 — сокращай заголовок.
- Лица не должны закрываться текстом: подбирай кадр или сдвигай crop.

Раскладка: 9:16 — затемнение от y=560, блок с y=780 (заголовок 88 px, подзаголовок 38 px, кнопка 46 px) до ~1210; 4:5 — затемнение от y=600, блок с y=830.

## Тексты (русский, тон СНГ)

- «29 ноября — День матери ⏰» / «Ещё успеешь подарить маме песню с её именем. Демо-трек — бесплатно»
- «Сделай песню про маму ❤️» / «Песня с её именем и открыткой. Демо-трек — в подарок»
- «Подарок маме — песня о ней 🎁» / «Расскажи про маму — и получи трек с её именем за 5 минут»

Правила: ирония и тепло, без кликбейта («ЭТО» капсом, «не поверил глазам»). Проверяй «ё», запятые, тире.

## Трек

1. Suno вшивает тайминги строк: `ffmpeg -i track.m4a -map 0:s:0 -f srt -`. Полный текст: `ffprobe track.m4a` → metadata lyrics.
2. Бери кусок, где звучит имя; начинай на 0,2–0,3 с раньше строки с именем.
3. afade in 0.15 с в начале, afade out 0.8 с в конце.

## Подбор клипов

1. Сделай контакт-лист каждого клипа: `ffmpeg -i clip.mp4 -vf "fps=1/2,scale=-2:200,tile=13x1" -frames:v 1 sheet.jpg`
2. Для каждого слота выбери выразительный момент (-ss offset): объятия, улыбка, реакция, крупный план.
3. Последний клип (под финальной карточкой) — самый тёплый момент.

## Техника

Текстовые слои — прозрачные PNG через Playwright (шрифт Inter). Для цветных эмодзи: `npm i @fontsource/noto-color-emoji@5.1.0`, подключить его index.css через <link> (file://).

### layers.js

```js
const {chromium}=require('playwright');const fs=require('fs');
const EM='file:///ПУТЬ/node_modules/@fontsource/noto-color-emoji/index.css';
const plane='<svg width="46" height="46" viewBox="0 0 24 24"><circle cx="12" cy="12" r="12" fill="#1a1206"/><path d="M5.5 11.6l11.2-4.4c.5-.2 1 .1.8.9l-1.9 9c-.1.6-.5.8-1 .5l-2.9-2.1-1.4 1.3c-.2.2-.3.3-.6.3l.2-2.9 5.3-4.8c.2-.2 0-.3-.3-.1L8.4 13.4l-2.8-.9c-.6-.2-.6-.6.1-.9z" fill="#ffd76a"/></svg>';
const F=[{n:'916',H:1920,hd:780,g0:560},{n:'45',H:1350,hd:830,g0:600}];
const L=JSON.parse(process.argv[2]);for(const k in L)L[k]=L[k].replace('{{plane}}',plane);
const OUT=process.argv[3];
(async()=>{const b=await chromium.launch();
for(const f of F){const p=await b.newPage({viewport:{width:1080,height:f.H}});
const css=`<link rel="stylesheet" href="${EM}"><style>html,body{margin:0;width:1080px;height:${f.H}px;background:transparent;font-family:Inter,'Noto Color Emoji',sans-serif}
.g{position:absolute;left:0;right:0;top:${f.g0}px;bottom:0;background:linear-gradient(rgba(0,0,0,0),rgba(0,0,0,.55) 35%,rgba(0,0,0,.7))}
.blk{position:absolute;left:80px;right:80px;top:${f.hd}px;text-align:center;color:#fff}
.h{font-weight:900;font-size:88px;line-height:1.03;letter-spacing:-1.5px;text-transform:uppercase;text-shadow:0 4px 22px rgba(0,0,0,.6)}
.h .y{color:#ffd76a}
.s{margin-top:24px;font-weight:500;font-size:38px;line-height:1.3;color:#f3eadb;text-shadow:0 2px 10px rgba(0,0,0,.7)}
.btn{display:inline-flex;align-items:center;gap:18px;margin-top:34px;background:#ffd76a;color:#1a1206;font-weight:900;font-size:46px;padding:22px 46px 22px 26px;border-radius:999px;box-shadow:0 12px 40px rgba(0,0,0,.45)}
.end{position:absolute;inset:0;background:radial-gradient(ellipse at 50% 40%,rgba(40,24,12,.78),rgba(12,7,4,.92));display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;color:#fff;padding:0 90px}
.end .h{font-size:96px}.end .s{font-size:44px}.end .btn{font-size:52px;margin-top:50px}</style>`;
fs.mkdirSync(OUT+f.n,{recursive:true});
for(const k in L){await p.setContent(css+L[k]);await p.waitForTimeout(800);await p.screenshot({path:`${OUT}${f.n}/${k}.png`,omitBackground:true});}}
await b.close();})();
```

### build.py

```python
import subprocess,json
def make(name,head,sub,endh,track,S0,segs,T=15.0,E=11.9):
    # segs: [(путь_клипа, offset_в_клипе, start, end), ...]; end последнего = T
    blk=f'<div class="blk"><div class="h">{head}</div><div class="s">{sub}</div><div class="btn">{{{{plane}}}}Переходи в бот ›</div></div>'
    end=f'<div class="end"><div class="h">{endh}</div><div class="s">Пробная версия — бесплатно</div><div class="btn">{{{{plane}}}}Переходи в Telegram-бот ›</div></div>'
    L={'grad':'<div class="g"></div>','blk':blk,'end':end}
    subprocess.run(['node','layers.js',json.dumps(L),'L_'+name],check=True)
    lay=[("grad",0,E),("blk",0,E),("end",E,T)]
    for n,H,suf in [("916",1920,"9x16"),("45",1350,"4x5")]:
        cmd=["ffmpeg","-y","-v","error"]
        for f,o,s,e in segs: cmd+=["-ss",str(o),"-t",str(e-s+0.1),"-i",f]
        for l,s,e in lay: cmd+=["-loop","1","-t",str(T),"-i",f"L_{name}{n}/{l}.png"]
        cmd+=["-ss",str(S0),"-t",str(T),"-i",track]
        fc=[f"[{i}:v]scale=1080:{H}:force_original_aspect_ratio=increase,crop=1080:{H},fps=30,setsar=1,trim=duration={e-s:.3f},setpts=PTS-STARTPTS[v{i}]" for i,(f,o,s,e) in enumerate(segs)]
        fc.append("".join(f"[v{i}]" for i in range(len(segs)))+f"concat=n={len(segs)}:v=1:a=0[o]");cur="o";k0=len(segs)
        for j,(l,s,e) in enumerate(lay):
            fd=f",fade=in:st={s}:d=0.35:alpha=1" if l=="end" else ""
            fc.append(f"[{k0+j}:v]format=rgba{fd}[l{j}]");fc.append(f"[{cur}][l{j}]overlay=0:0:enable='between(t,{s},{e})'[x{j}]");cur=f"x{j}"
        cmd+=["-filter_complex",";".join(fc),"-map",f"[{cur}]","-map",f"{k0+len(lay)}:a","-t",str(T),"-c:v","libx264","-preset","veryfast","-crf","19","-pix_fmt","yuv420p","-c:a","aac","-b:a","192k","-af",f"afade=in:d=0.15,afade=out:st={T-0.8}:d=0.8","-movflags","+faststart",f"{name}_{suf}.mp4"]
        subprocess.run(cmd,check=True)

# пример
make("mama1",'29 ноября —<br><span class="y">День матери</span> ⏰','Ещё успеешь подарить маме песню<br>с её именем. Демо-трек — бесплатно',
     'Подари маме<br><span class="y">песню</span> ❤️','track.m4a',14.3,
     [("c1.mp4",0.2,0,2.6),("c2.mp4",0,2.6,5.2),("c3.mp4",4,5.2,7.6),("c1.mp4",5.0,7.6,10.0),("c4.mp4",12,10.0,15.0)])
```

## Проверка перед отправкой

1. Вытащи 6 кадров (1, 4, 6.5, 9, 11, 13.5 с) из обоих форматов, склей в контакт-лист; на 9:16 нарисуй красные линии y=270 и y=1250.
2. Проверь: текст внутри зоны, кнопка не ниже 1250, лица не закрыты, эмодзи цветные, заголовок ≤ 2 строк, финальная карточка видна, имя звучит.
3. Исправь и только потом отправляй. Отчёт короткий: клипы по слотам, кусок трека, одна оговорка если есть.

## Серия вариаций

Для 2–3 вариаций меняй сразу: заголовок + подзаголовок, кусок или трек, набор кадров (другие offset в длинных клипах), текст финальной карточки. Если новых клипов нет — скажи, что ролики будут похожи, и попроси 3–4 новых клипа.