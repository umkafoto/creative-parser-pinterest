#!/usr/bin/env python3
"""Этапы 6–7: монтаж по шаблону (сейчас hitoria) из брифа + selection.json, затем QA-кадры и проверка Claude.
  python3 pipeline/montage.py --brief briefs/pilot_hit_mama.json --creative tz1 [--track song.m4a] [--start 14.3] [--no-qa]
Трек: --track, иначе track.file из брифа; без трека — тишина (черновик для проверки картинки).
Старт трека: --start, иначе ищется строка с именем в субтитрах Suno (за 0,25 с до неё), иначе 0.
Выход: output/<бриф>/<ролик>_<формат>.mp4 и output/<бриф>/<ролик>_qa.jpg; итог проверки — <ролик>_qa.json."""
import argparse, json, math, os, re, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from claude_sub import ask, LimitReached
from common import ROOT, OUTPUT, load_json, save_json, creative, workdir
from grade import offset_for
from vision import text_info, window

QA_SCHEMA = {'type': 'object', 'required': ['ok', 'problems'], 'properties': {
    'ok': {'type': 'boolean'}, 'problems': {'type': 'array', 'items': {'type': 'string'}}}}
QA_PROMPT = """Проверь готовый рекламный ролик по контрольным кадрам (инструмент Read): {sheets}
В каждом файле — кадры на {times} с, по строкам слева направо, сверху вниз: по одному кадру из середины каждого слота (это РАЗНЫЕ клипы),
последний — финальная карточка. Файлы — разные форматы одного ролика (кадрирование у форматов разное, это нормально).
Низ вертикального кадра специально затемнён градиентом — присмотрись, люди там могут быть.
Слоты: {slots}.
На 9:16 красные линии — границы безопасной зоны (текст должен быть между ними).
Требования: весь текст и кнопка между красными линиями; заголовок не больше 2 строк, текст читается; лица в клипах не закрыты текстом;
эмодзи цветные (не квадраты); на последних кадрах видна финальная карточка (затемнение, крупный заголовок, кнопка);
нет водяных знаков, чужого текста и логотипов в самих клипах; склейки — разные сцены, не повтор одного кадра; нет фиолетового.
Ожидаемый текст (так задумано, это не ошибка): на клипах — «{headline}» / «{sub}» / кнопка «{button}»; на финальной карточке — «{end}» / «{end_sub}» / кнопка «{end_button}».
ok = true, если всё в порядке. problems — конкретно по-русски: на каком кадре и что не так (пусто, если ok)."""


FACES_SCHEMA = {'type': 'object', 'required': ['items'], 'properties': {'items': {'type': 'array', 'items': {
    'type': 'object', 'required': ['id', 'faces', 'top', 'bottom', 'text'], 'properties': {
        'id': {'type': 'integer'}, 'faces': {'type': 'boolean'}, 'top': {'type': 'number'}, 'bottom': {'type': 'number'},
        'text': {'type': 'string'}}}}}}
FACES_PROMPT = """Для монтажа нужно знать, где по высоте кадра находятся лица. Каждый файл — 3 кадра ОДНОГО вертикального отрезка видео
(начало, середина, конец). Тонкие белые линии делят высоту на 10 равных частей (0.1, 0.2, … 0.9 сверху вниз).
Прочитай файлы (инструмент Read). Для каждого: faces — есть ли в кадре лица/головы главных героев (не мелкие фигуры вдали);
top и bottom — доли высоты (0 — верх кадра, 1 — низ), между которыми лежат ВСЕ головы героев на всех трёх кадрах
(верх самой высокой головы и низ подбородка самой нижней). Без лиц: faces = false, top = 0, bottom = 0.
text — любой текст в кадре на любом из трёх кадров: субтитры, подписи, водяные знаки, @ники, логотипы и надписи брендов,
вывески, надписи на одежде и упаковке — коротко, что именно и где; пустая строка, если текста нет совсем.
Файлы: {files}"""


def face_strip(f, offset, length, out):
    """3 кадра отрезка в ряд, с сеткой через 10 % высоты — Claude отмечает по ней, где лица."""
    if os.path.exists(out):
        return
    ins = sum((['-ss', f'{offset + length * k:.2f}', '-i', f] for k in (0.15, 0.5, 0.85)), [])
    fc = ';'.join(f'[{i}:v]scale=-2:640,drawgrid=w=iw:h=ih/10:t=1:color=white@0.6[g{i}]' for i in range(3)) + ';[g0][g1][g2]hstack=3'
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', *ins, '-filter_complex', fc, '-frames:v', '1', '-q:v', '4', out],
                   check=True, timeout=60)


def place(w, h, W, H, box, b0, b1, m=30, zmax=1.35):
    """Масштаб и сдвиг кадра по вертикали так, чтобы лица (box — доли высоты) оказались над текстом (b0 в px вывода);
    ниже текста не уводим — там самая тёмная часть градиента.
    Возвращает (zoom, Ws, Hs, y) или None, если и с приближением не выходит."""
    for i in range(int(round((zmax - 1) / 0.05)) + 1):
        z = 1 + 0.05 * i
        k = max(W / w, H / h) * z
        Ws, Hs = 2 * math.ceil(w * k / 2), 2 * math.ceil(h * k / 2)
        room, c = Hs - H, (Hs - H) / 2
        if not box:
            return z, Ws, Hs, round(c)
        ft, fb = box[0] * Hs, box[1] * Hs
        opts = []
        lo, hi = max(0, fb - b0 + m), min(room, ft)                  # лица над текстом
        if lo <= hi:
            opts.append(min(max(c, lo), hi))
        if opts:
            return z, Ws, Hs, round(min(opts, key=lambda y: abs(y - c)))
    return None


def faces_for(cands, base, lay_dir):
    """{key: {'box': [top, bottom] | None, 'text': ''}} для отрезков-кандидатов; кэш в segments.json.
    Сначала локально (macOS Vision, 5 кадров/с): текст в кадре и где головы героев. Затем Claude по 3 кадрам — вторая
    проверка на текст (логотипы без букв, неразборчивые надписи); положение лиц от Claude — только если Vision недоступен."""
    path = os.path.join(base, 'segments.json')
    cache = load_json(path, {})
    todo = [c for c in cands if c['key'] not in cache]
    if not todo:
        return cache
    loc = {c['key']: window(c['file'], c['offset'], c['len']) for c in todo}
    os.makedirs(os.path.join(lay_dir, 'faces'), exist_ok=True)
    files = []
    for i, c in enumerate(todo, 1):
        out = os.path.join(lay_dir, 'faces', c['key'].replace('@', '_') + '.jpg')
        face_strip(c['file'], c['offset'], c['len'], out)
        files.append(f'{i}. {out}')
    ai = {}
    try:
        res = ask(FACES_PROMPT.format(files='\n'.join(files)), FACES_SCHEMA, dirs=[os.path.join(lay_dir, 'faces')], model='sonnet')
        for it in res['items']:
            if 1 <= it['id'] <= len(todo):
                t, b = sorted((max(0.0, min(1.0, it['top'])), max(0.0, min(1.0, it['bottom']))))
                ai[todo[it['id'] - 1]['key']] = {'box': [t, b] if it['faces'] and b > t else None, 'text': it['text'].strip()}
    except LimitReached as e:
        print('вторая проверка отрезков пропущена — лимит подписки:', e)
    for c in todo:
        v, a = loc[c['key']], ai.get(c['key'], {})
        texts = ([f"OCR: {', '.join(v['text'][:3])}"] if v and v['text'] else []) + ([a['text']] if a.get('text') else [])
        cache[c['key']] = {'box': v['box'] if v else a.get('box'), 'text': '; '.join(texts)}
    save_json(path, cache)
    return cache


def track_start(track, name):
    """Suno вшивает тайминги строк субтитрами: ищем первую строку с именем."""
    srt = subprocess.run(['ffmpeg', '-v', 'error', '-i', track, '-map', '0:s:0', '-f', 'srt', '-'], capture_output=True, text=True).stdout
    for block in srt.split('\n\n'):
        m = re.search(r'(\d+):(\d+):(\d+)[,.](\d+) -->', block)
        if m and name and name.lower() in block.lower():
            t = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) + int(m[4]) / 1000
            return max(0.0, t - 0.25)
    return 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--brief', required=True); ap.add_argument('--creative', required=True)
    ap.add_argument('--track'); ap.add_argument('--start', type=float); ap.add_argument('--no-qa', action='store_true')
    ap.add_argument('--pick', help='слот=номер запасного клипа, напр. 3=2,5=1 (по умолчанию первый)')
    ap.add_argument('--qa-only', action='store_true', help='только проверка уже собранных роликов')
    ap.add_argument('--fill-weak', action='store_true', help='черновик: пустой слот заполнить лучшим из забракованных')
    ap.add_argument('--no-faces', action='store_true', help='без проверки отрезков Claude (лица, текст)')
    a = ap.parse_args()
    cr = creative(a.brief, a.creative)
    tpl = load_json(os.path.join(ROOT, 'templates', cr['template'], 'template.json'))
    base = workdir(a.brief, a.creative)
    sel = load_json(os.path.join(base, 'selection.json'), {})
    weak = []
    if a.fill_weak:
        info, grades = load_json(os.path.join(base, 'clips.json'), {}), load_json(os.path.join(base, 'grades.json'), {})
        for s in cr['slots']:
            g = grades.get(str(s['n']), {})
            if not sel.get(str(s['n'])) and g:
                best = max((k for k in g if info.get(k, {}).get('status') == 'ok'), key=lambda k: g[k]['score'], default=None)
                if best:
                    x = info[best]
                    off = offset_for(g[best]['best'], 6, x['dur'], s['end'] - s['start'], x['file'], text_info(base, best, x['file'])['t'])
                    sel[str(s['n'])] = [{'sig': best, 'file': x['file'], 'score': g[best]['score'], 'why': g[best]['why'],
                                         'offset': off if off is not None else 0.0}]
                    weak.append(s['n'])
    pick = dict(map(int, x.split('=')) for x in a.pick.split(',')) if a.pick else {}
    T, E = tpl['duration'], cr['slots'][-1]['start']          # финальная карточка — поверх последнего слота
    info = load_json(os.path.join(base, 'clips.json'), {})
    lay_dir = workdir(a.brief, a.creative, 'layers')
    spec = os.path.join(lay_dir, 'spec.json')
    if not a.qa_only:
        save_json(spec, {'text': cr['text'], 'formats': {k: tpl['formats'][k] for k in cr['formats']}})
        subprocess.run(['node', os.path.join(ROOT, 'templates', cr['template'], 'layers.mjs'), spec, lay_dir], check=True, capture_output=True)
    fit = load_json(os.path.join(lay_dir, 'fit.json'))

    # кандидаты по слотам: каждый отрезок проверяется на текст в кадре и где головы героев (чтобы не закрыть их текстом;
    # в финальном слоте лица не важны — там карточка)
    slots = []
    for i, s in enumerate(cr['slots']):
        end = T if i == len(cr['slots']) - 1 else s['end']
        cands = []
        for j, p in enumerate(sel.get(str(s['n'])) or [], 1):
            x = info.get(p['sig'], {})
            cands.append({**p, 'n': j, 'len': end - s['start'], 'file': os.path.join(ROOT, p['file']),
                          'w': p.get('w') or x.get('w'), 'h': p.get('h') or x.get('h'), 'key': f"{p['sig'][:12]}@{p['offset']}@{end - s['start']:.2f}"})
        slots.append((s, end, cands))
    check = [c for s, end, cs in slots for c in cs if s['n'] not in pick or c['n'] == pick[s['n']]]
    faces = faces_for(check, base, lay_dir) if check and not a.qa_only and not a.no_faces else {}

    segs, missing, used, report = [], [], set(), []
    for i, (s, end, cands) in enumerate(slots):
        if not cands:
            missing.append(s['n']); continue
        final = i == len(slots) - 1
        if s['n'] in pick:
            pool = [cands[min(pick[s['n']], len(cands)) - 1]]
        else:
            pool = [c for c in cands if c['sig'] not in used] or cands
        seen = {c['key']: faces.get(c['key']) or {} for c in cands}
        clean = [c for c in pool if not seen[c['key']].get('text')]
        textual = not clean                          # у всех текст — берём лучший, но громко помечаем
        pool = clean or pool
        if final and s['n'] not in pick:
            pool = pool[:1]                          # финальный: лучший по оценке, лица не важны (карточка)
        best = None
        for c in pool:
            box = None if final else seen[c['key']].get('box')
            crops, zmax, bad = {}, 1.0, False
            for fmt in cr['formats']:
                W, H = tpl['formats'][fmt]['w'], tpl['formats'][fmt]['h']
                blk = fit[fmt]['blk']
                r = place(c['w'] or W, c['h'] or H, W, H, box, blk['top'], blk['bottom']) if c['w'] else None
                if not r:
                    r, bad = place(c['w'] or W, c['h'] or H, W, H, None, 0, 0), bool(box)
                crops[fmt] = r
                zmax = max(zmax, r[0])
            eff = c['score'] - 8 * (zmax - 1) - (4 if bad else 0)
            if best is None or eff > best[0]:
                best = (eff, c, crops, zmax, bad, box)
        _, c, crops, zmax, bad, box = best
        used.add(c['sig'])
        segs.append((c['file'], c['offset'], s['start'], end, crops))
        report.append(f"слот {s['n']}: клип {c['n']} ({c['sig'][:8]}, оценка {c['score']})"
                      + ('' if final else f", лица {'нет' if not box else f'{box[0]:.2f}–{box[1]:.2f}'}")
                      + (f', приближение ×{zmax:.2f}' if zmax > 1 else '') + (' — ЛИЦА ПОД ТЕКСТОМ' if bad else '')
                      + (f" — ТЕКСТ В КАДРЕ: {seen[c['key']]['text']}" if textual else '')
                      + ''.join(f"\n    запасной {x['n']} ({x['sig'][:8]}) отброшен — текст: {seen[x['key']]['text']}"
                                for x in cands if seen[x['key']].get('text') and not textual))
    if missing and not a.qa_only:
        sys.exit(f'нет клипов для слотов {missing} — сначала search.mjs / fetch.py / grade.py')

    track = a.track or cr['track'].get('file')
    S0 = a.start if a.start is not None else (track_start(track, cr['track'].get('name')) if track else 0.0)
    out_dir = os.path.join(OUTPUT, os.path.splitext(os.path.basename(a.brief))[0])
    os.makedirs(out_dir, exist_ok=True)

    qa_times = [round((s['start'] + (T if i == len(cr['slots']) - 1 else s['end'])) / 2, 2) for i, s in enumerate(cr['slots'])]

    lay = [('grad', 0, E), ('blk', 0, E), ('end', E, T)]
    results = []
    for fmt in cr['formats']:
        W, H = tpl['formats'][fmt]['w'], tpl['formats'][fmt]['h']
        out = os.path.join(out_dir, f"{cr['id']}_{fmt}.mp4")
        results.append(out)
        if a.qa_only:
            continue
        cmd = ['ffmpeg', '-y', '-v', 'error']
        for f, o, s, e, _ in segs:
            cmd += ['-ss', str(o), '-t', f'{e - s + 0.1:.3f}', '-i', f]
        for l, s, e in lay:
            cmd += ['-loop', '1', '-t', str(T), '-i', os.path.join(lay_dir, fmt, l + '.png')]
        if track:
            cmd += ['-ss', str(S0), '-t', str(T), '-i', track]
        else:
            cmd += ['-f', 'lavfi', '-t', str(T), '-i', 'anullsrc=r=44100:cl=stereo']
        fc = [f'[{i}:v]scale={cp[fmt][1]}:{cp[fmt][2]},crop={W}:{H}:(iw-{W})/2:{cp[fmt][3]},fps=30,setsar=1,'
              f'trim=duration={e - s:.3f},setpts=PTS-STARTPTS[v{i}]' for i, (f, o, s, e, cp) in enumerate(segs)]
        fc.append(''.join(f'[v{i}]' for i in range(len(segs))) + f'concat=n={len(segs)}:v=1:a=0[o]')
        cur, k0 = 'o', len(segs)
        for j, (l, s, e) in enumerate(lay):
            fd = f',fade=in:st={s}:d=0.35:alpha=1' if l == 'end' else ''
            fc.append(f'[{k0 + j}:v]format=rgba{fd}[l{j}]')
            fc.append(f"[{cur}][l{j}]overlay=0:0:enable='between(t,{s},{e})'[x{j}]")
            cur = f'x{j}'
        cmd += ['-filter_complex', ';'.join(fc), '-map', f'[{cur}]', '-map', f'{k0 + len(lay)}:a', '-t', str(T),
                '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '19', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k',
                '-af', f'afade=in:d=0.15,afade=out:st={T - 0.8}:d=0.8', '-movflags', '+faststart', out]
        subprocess.run(cmd, check=True)

    # QA: кадры в моменты QA_TIMES, на 9:16 — красные линии safe-зоны
    sheets = []
    for fmt, out in zip(cr['formats'], results):
        sf = tpl['formats'][fmt]['safe']
        frames = []
        for i, t in enumerate(qa_times):
            fr = os.path.join(lay_dir, f'qa_{fmt}_{i}.png')
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', str(t), '-i', out, '-frames:v', '1', '-vf', 'scale=-2:960', fr], check=True)
            frames.append(fr)
        sheet = os.path.join(out_dir, f"{cr['id']}_{fmt}_qa.jpg")
        inputs = sum((['-i', f] for f in frames), [])
        sc = 960 / tpl['formats'][fmt]['h']
        draw = (f",drawbox=y={sf['top'] * sc:.0f}:w=iw:h=3:color=red:t=fill,drawbox=y={sf['bottom'] * sc:.0f}:w=iw:h=3:color=red:t=fill" if fmt == '9x16' else '')
        cols = 3                                    # сетка, а не одна строка: иначе после уменьшения кадры слишком мелкие
        fc = (';'.join(f'[{i}:v]null{draw}[q{i}]' for i in range(len(frames))) + ';' + ''.join(f'[q{i}]' for i in range(len(frames)))
              + f'concat=n={len(frames)}:v=1:a=0,tile={cols}x{-(-len(frames) // cols)}:padding=8:color=white')
        subprocess.run(['ffmpeg', '-v', 'error', '-y', *inputs, '-filter_complex', fc, '-q:v', '3', sheet], check=True)
        sheets.append(sheet)

    print('готово:', *[os.path.relpath(x, ROOT) for x in results], sep='\n  ')
    print('трек:', f'{track} с {S0:.2f} с' if track else 'НЕТ — тишина (черновик)')
    for r in report:
        print(' ', r)
    if weak:
        print(f'ЧЕРНОВИК: в слотах {weak} стоят забракованные клипы (годных не нашлось)')
    print('подгонка текста:', json.dumps(fit, ensure_ascii=False))
    if a.no_qa:
        return 0
    t = cr['text']
    try:
        qa = ask(QA_PROMPT.format(sheets=', '.join(sheets), times=', '.join(map(str, qa_times)), slots='; '.join(f"{s['n']}: {s['start']}–{T if i == len(cr['slots']) - 1 else s['end']} с — {s['scene']}"
                  + (' (с самого начала этого слота поверх уже идёт финальная карточка — так задумано, отдельного кадра с основным текстом здесь нет)'
                     if i == len(cr['slots']) - 1 else '') for i, s in enumerate(cr['slots'])), headline=t['headline'].replace('\n', ' '),
                                  sub=t['sub'].replace('\n', ' '), button=t['button'], end=t['end_headline'].replace('\n', ' '),
                                  end_sub=t['end_sub'].replace('\n', ' '), end_button=t['end_button']),
                 QA_SCHEMA, dirs=[out_dir], model='sonnet')
    except LimitReached as e:
        print('QA пропущен — лимит подписки:', e); return 0
    save_json(os.path.join(out_dir, f"{cr['id']}_qa.json"), qa)
    print('QA Claude:', 'OK' if qa['ok'] else 'ЕСТЬ ЗАМЕЧАНИЯ')
    for p in qa['problems']:
        print('  -', p)
    return 0 if qa['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
