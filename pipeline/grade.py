#!/usr/bin/env python3
"""Этап 5: Claude Code по подписке смотрит раскадровки клипов и отбирает лучшие под каждый слот брифа.
  python3 pipeline/grade.py --brief briefs/pilot_hit_mama.json --creative tz1 [--slots 3,5] [--model sonnet]
Оценки копятся в grades.json (каждый клип в слоте — один раз, повторный запуск берёт только новые).
Итог — selection.json: по слоту ранжированный список клипов с моментом (offset), откуда резать.
Если на слот годных меньше min_ok_per_slot — Claude по причинам отказов придумывает новые запросы и дописывает их
в бриф (slot.queries.extra) — дальше снова search.mjs + fetch.py (это делает run.py)."""
import argparse, os, re, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from claude_sub import ask, LimitReached
from common import ROOT, load_json, save_json, creative, workdir
from vision import text_info, blocked

SCHEMA = {'type': 'object', 'required': ['items'], 'properties': {'items': {'type': 'array', 'items': {
    'type': 'object', 'required': ['n', 'ok', 'score', 'best', 'why'],
    'properties': {'n': {'type': 'integer'}, 'ok': {'type': 'boolean'},
                   'score': {'type': 'integer', 'minimum': 1, 'maximum': 10},
                   'best': {'type': 'integer', 'minimum': 1}, 'why': {'type': 'string'}}}}}}

PROMPT = """Ты отбираешь живые видеоклипы (b-roll) для рекламного ролика. Ролик: «{title}» — {idea}
Нужна сцена для слота {n} ({len:.1f} с): {scene}
{last}
Каждый файл ниже — раскадровка ОДНОГО вертикального клипа: {frames} кадров слева направо, равномерно по времени.
Прочитай каждый файл (инструмент Read) и оцени клип.

ok = false, если: сцена не та; {reject}; {avoid}.
Главное действие сцены (кто и что делает) обязательно должно быть в клипе: если его нет (например, нужен танец, а пара просто
готовит ужин) — score не выше 5, даже если атмосфера похожа.
score 1–10 — насколько клип хорош именно для этой сцены: 9–10 — точно та сцена, лица видны, эмоция, тёплый красивый свет,
кадр чистый и современный; 6–8 — подходит, но слабее; 1–5 — едва подходит. Для ok = false — 1–3.
Желательно: {look}.
best — номер кадра раскадровки (1–{frames}), с которого лучше всего начать нарезку ({len:.1f} с): самый выразительный момент,
лицо не обрезано, нет надписей.
why — коротко по-русски: что в кадре и почему такая оценка.

Файлы:
{files}"""

REFINE_SCHEMA = {'type': 'object', 'required': ['en', 'ru'], 'properties': {
    'en': {'type': 'array', 'items': {'type': 'string'}}, 'ru': {'type': 'array', 'items': {'type': 'string'}}}}
REFINE = """Робот ищет видео в Pinterest для сцены: «{scene}» (ролик «{title}»). По запросам {queries} годных клипов мало.
Почему отбраковали найденное: {why}
Придумай 4 новых запроса на английском и 2 на русском, которые с большей вероятностью дадут именно такие вертикальные видео
(короткие визуальные фразы, как подписывают видео в Pinterest; без повторов старых; без aesthetic/cinematic)."""


def text_zone(cr):
    """Где на вертикальном кадре ляжет текст (из шаблона) — чтобы Claude предпочитал клипы, где лица не там."""
    tpl = load_json(os.path.join(ROOT, 'templates', cr.get('template', ''), 'template.json'), {})
    f = tpl.get('formats', {}).get('9x16')
    if not f or 'block_top' not in f:
        return ''
    a, b = round(100 * f['block_top'] / f['h']), round(100 * (f['safe']['bottom'] - 50) / f['h'])
    return (f'Текст ролика ляжет полосой на {a}–{b} % высоты кадра (сверху вниз), лица под ним будут закрыты. '
            f'Если лица героев в лучший момент выше {a} % или ниже {b} % высоты — +1 к оценке; если ровно в этой полосе — −1.')


def slot_len(s):
    return s['end'] - s['start']


def cuts(f):
    """Моменты склеек внутри клипа (ffmpeg scdet)."""
    r = subprocess.run(['ffmpeg', '-nostdin', '-v', 'info', '-i', f, '-vf', 'scale=160:-2,scdet=threshold=10', '-an', '-f', 'null', '-'],
                       capture_output=True, text=True, timeout=120)
    return [float(x) for x in re.findall(r'lavfi\.scd\.time: ([0-9.]+)', r.stderr)]


def offset_for(best, frames, dur, need, f=None, text_t=()):
    """Начало отрезка длиной need: без текста в кадре (text_t — моменты с текстом) — обязательно; по возможности
    без склейки внутри (иначе в слот попадает соседний план — другая сцена); ближе всего к лучшему кадру раскадровки.
    None — чистого от текста отрезка такой длины в клипе нет."""
    tb = (best - 0.5) / frames * dur
    cs = cuts(os.path.join(ROOT, f) if f and not os.path.isabs(f) else f) if f else []
    bad = blocked(text_t)
    best_o = None
    for i in range(int(max(0.0, dur - need - 0.05) / 0.05) + 1):
        o = i * 0.05
        e = o + need
        if any(a < e and b > o for a, b in bad):
            continue
        key = (any(o + 0.05 < c < e - 0.05 for c in cs), abs(o + need / 2 - tb))
        if best_o is None or key < best_o[0]:
            best_o = (key, o)
    return None if best_o is None else round(best_o[1], 2)


def grade_slot(cr, slot, info, grades, cfg, model, base):
    g = grades.setdefault(str(slot['n']), {})
    todo = [s for s, x in info.items() if x['status'] == 'ok' and slot['n'] in x['slots'] and s not in g]
    b, frames = cfg['grade']['batch'], cfg['grade']['frames']
    for at in range(0, len(todo), b):
        chunk = todo[at:at + b]
        files = '\n'.join(f'{i}. {os.path.join(ROOT, info[s]["sheet"])} (клип {info[s]["dur"]:.1f} с)' for i, s in enumerate(chunk, 1))
        last = 'Это последний слот — под финальной карточкой: нужен самый тёплый момент, кадр будет затемнён и поверх ляжет текст.' \
            if slot is cr['slots'][-1] else text_zone(cr)
        prompt = PROMPT.format(title=cr['title'], idea=cr.get('idea', ''), n=slot['n'], len=slot_len(slot), scene=slot['scene'], last=last,
                               frames=frames, reject='; '.join(cfg['reject']), avoid='; '.join(cr.get('avoid', [])),
                               look='; '.join(cr.get('look') or cfg['look']), files=files)
        res = ask(prompt, SCHEMA, dirs=[os.path.join(base, 'sheets')], model=model)
        for it in res['items']:
            if 1 <= it['n'] <= len(chunk):
                s = chunk[it['n'] - 1]
                g[s] = {'ok': it['ok'], 'score': it['score'], 'best': min(max(it['best'], 1), frames), 'why': it['why'][:160]}
        save_json(os.path.join(base, 'grades.json'), grades)
        print(f"  слот {slot['n']}: оценено {min(at + b, len(todo))}/{len(todo)}")


def select(cr, info, grades, cfg, base):
    """Лучшие по каждому слоту; клип, ставший первым выбором в одном слоте, в других — только в запас.
    Отрезок берётся только без текста в кадре (OCR); если такого нет — клип пропускается."""
    sel, used = {}, set()
    for slot in sorted(cr['slots'], key=lambda s: s is not cr['slots'][-1]):     # сначала финальный слот — самый важный кадр
        g = grades.get(str(slot['n']), {})
        ranked = sorted((s for s, x in g.items() if x['ok'] and info.get(s, {}).get('status') == 'ok'),
                        key=lambda s: (s in used, -g[s]['score']))
        picks = []
        for s in ranked:
            if len(picks) >= cfg['keep_per_slot']:
                break
            x = info[s]
            tx = text_info(base, s, x['file'])
            off = offset_for(g[s]['best'], cfg['grade']['frames'], x['dur'], slot_len(slot), x['file'], tx['t'])
            if off is None:
                print(f"  слот {slot['n']}: {s[:8]} пропущен — текст в кадре: {', '.join(tx['s'][:3])}")
                continue
            picks.append({'sig': s, 'file': x['file'], 'score': g[s]['score'], 'why': g[s]['why'], 'link': x.get('link'),
                          'offset': off, 'dur': x['dur'], 'w': x.get('w'), 'h': x.get('h')})
        if picks:
            used.add(picks[0]['sig'])
        sel[str(slot['n'])] = picks
    return sel


def refine(brief_path, cr, slot, grades, model):
    g = grades.get(str(slot['n']), {})
    why = '; '.join(x['why'] for x in g.values() if not x['ok'])[:1500] or 'клипов почти не нашлось'
    q = slot['queries']
    old = q['en'] + q['ru'] + q.get('extra', [])
    res = ask(REFINE.format(scene=slot['scene'], title=cr['title'], queries=old, why=why), REFINE_SCHEMA, model=model, tools=())
    new = [x for x in res['en'] + res['ru'] if x not in old]
    brief = load_json(brief_path)
    for c in brief['creatives']:
        if c['id'] == cr['id']:
            for s in c['slots']:
                if s['n'] == slot['n']:
                    s['queries'].setdefault('extra', []).extend(new)
    save_json(brief_path, brief)
    return new


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--brief', required=True); ap.add_argument('--creative', required=True)
    ap.add_argument('--slots'); ap.add_argument('--model'); ap.add_argument('--refine', action='store_true',
                                                                           help='для слабых слотов дописать новые запросы в бриф')
    a = ap.parse_args()
    cfg = load_json(os.path.join(ROOT, 'config', 'search.json'))
    model = a.model or cfg['grade']['model']
    cr = creative(a.brief, a.creative)
    base = workdir(a.brief, a.creative)
    info = load_json(os.path.join(base, 'clips.json'), {})
    grades = load_json(os.path.join(base, 'grades.json'), {})
    only = {int(x) for x in a.slots.split(',')} if a.slots else None
    weak = []
    try:
        for slot in cr['slots']:
            if only and slot['n'] not in only:
                continue
            grade_slot(cr, slot, info, grades, cfg, model, base)
            n_ok = sum(1 for x in grades.get(str(slot['n']), {}).values() if x['ok'])
            if n_ok < cfg['min_ok_per_slot']:
                weak.append(slot)
    except LimitReached as e:
        print(f'лимит подписки, стоп: {e}; продолжить позже тем же запуском')
    sel = select(cr, info, grades, cfg, base)
    save_json(os.path.join(base, 'selection.json'), sel)
    for slot in cr['slots']:
        picks = sel.get(str(slot['n']), [])
        print(f"слот {slot['n']} «{slot['scene'][:50]}»: " + (', '.join(f"{p['sig'][:8]}={p['score']}" for p in picks) or 'НЕТ'))
        if picks:
            print(f"    лучший: {picks[0]['why']}")
    if weak:
        print('мало годных клипов в слотах:', [s['n'] for s in weak])
        if a.refine:
            for s in weak:
                print(f"  слот {s['n']}: новые запросы {refine(a.brief, cr, s, grades, model)}")
    return 1 if weak else 0


if __name__ == '__main__':
    sys.exit(main())
