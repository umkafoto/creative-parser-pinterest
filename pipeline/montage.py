#!/usr/bin/env python3
"""Этапы 6–7: монтаж по шаблону (сейчас hitoria) из брифа + selection.json, затем QA-кадры и проверка Claude.
  python3 pipeline/montage.py --brief briefs/pilot_hit_mama.json --creative tz1 [--track song.m4a] [--start 14.3] [--no-qa]
Трек: --track, иначе track.file из брифа; без трека — тишина (черновик для проверки картинки).
Старт трека: --start, иначе ищется строка с именем в субтитрах Suno (за 0,25 с до неё), иначе 0.
Выход: output/<бриф>/<ролик>_<формат>.mp4 и output/<бриф>/<ролик>_qa.jpg; итог проверки — <ролик>_qa.json."""
import argparse, json, os, re, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from claude_sub import ask, LimitReached
from common import ROOT, OUTPUT, load_json, save_json, creative, workdir

QA_SCHEMA = {'type': 'object', 'required': ['ok', 'problems'], 'properties': {
    'ok': {'type': 'boolean'}, 'problems': {'type': 'array', 'items': {'type': 'string'}}}}
QA_PROMPT = """Проверь готовый рекламный ролик по контрольным кадрам (инструмент Read): {sheets}
В каждом файле — кадры на {times} с, слева направо: по одному кадру из середины каждого слота (это РАЗНЫЕ клипы), последний — финальная карточка.
Слоты: {slots}.
На 9:16 красные линии — границы безопасной зоны (текст должен быть между ними).
Требования: весь текст и кнопка между красными линиями; заголовок не больше 2 строк, текст читается; лица в клипах не закрыты текстом;
эмодзи цветные (не квадраты); на последних кадрах видна финальная карточка (затемнение, крупный заголовок, кнопка);
нет водяных знаков, чужого текста и логотипов в самих клипах; склейки — разные сцены, не повтор одного кадра; нет фиолетового.
Ожидаемый текст (так задумано, это не ошибка): на клипах — «{headline}» / «{sub}» / кнопка «{button}»; на финальной карточке — «{end}» / «{end_sub}» / кнопка «{end_button}».
ok = true, если всё в порядке. problems — конкретно по-русски: на каком кадре и что не так (пусто, если ok)."""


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
                    sel[str(s['n'])] = [{'sig': best, 'file': x['file'], 'score': g[best]['score'], 'why': g[best]['why'],
                                         'offset': round(max(0.0, min((g[best]['best'] - 0.5) / 6 * x['dur'] - 0.3, x['dur'] - (s['end'] - s['start']) - 0.05)), 2)}]
                    weak.append(s['n'])
    pick = dict(map(int, x.split('=')) for x in a.pick.split(',')) if a.pick else {}
    T, E = tpl['duration'], cr['slots'][-1]['start']          # финальная карточка — поверх последнего слота
    segs, missing = [], []
    for i, s in enumerate(cr['slots']):
        picks = sel.get(str(s['n'])) or []
        if not picks:
            missing.append(s['n']); continue
        p = picks[min(pick.get(s['n'], 1), len(picks)) - 1]
        end = T if i == len(cr['slots']) - 1 else s['end']
        segs.append((os.path.join(ROOT, p['file']), p['offset'], s['start'], end))
    if missing and not a.qa_only:
        sys.exit(f'нет клипов для слотов {missing} — сначала search.mjs / fetch.py / grade.py')

    track = a.track or cr['track'].get('file')
    S0 = a.start if a.start is not None else (track_start(track, cr['track'].get('name')) if track else 0.0)
    out_dir = os.path.join(OUTPUT, os.path.splitext(os.path.basename(a.brief))[0])
    os.makedirs(out_dir, exist_ok=True)

    lay_dir = workdir(a.brief, a.creative, 'layers')
    spec = os.path.join(lay_dir, 'spec.json')
    if not a.qa_only:
        save_json(spec, {'text': cr['text'], 'formats': {k: tpl['formats'][k] for k in cr['formats']}})
        subprocess.run(['node', os.path.join(ROOT, 'templates', cr['template'], 'layers.mjs'), spec, lay_dir], check=True, capture_output=True)
    fit = load_json(os.path.join(lay_dir, 'fit.json'))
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
        for f, o, s, e in segs:
            cmd += ['-ss', str(o), '-t', f'{e - s + 0.1:.3f}', '-i', f]
        for l, s, e in lay:
            cmd += ['-loop', '1', '-t', str(T), '-i', os.path.join(lay_dir, fmt, l + '.png')]
        if track:
            cmd += ['-ss', str(S0), '-t', str(T), '-i', track]
        else:
            cmd += ['-f', 'lavfi', '-t', str(T), '-i', 'anullsrc=r=44100:cl=stereo']
        fc = [f'[{i}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps=30,setsar=1,'
              f'trim=duration={e - s:.3f},setpts=PTS-STARTPTS[v{i}]' for i, (f, o, s, e) in enumerate(segs)]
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
        fc = ';'.join(f'[{i}:v]null{draw}[q{i}]' for i in range(len(frames))) + ';' + ''.join(f'[q{i}]' for i in range(len(frames))) + f'hstack=inputs={len(frames)}'
        subprocess.run(['ffmpeg', '-v', 'error', '-y', *inputs, '-filter_complex', fc, '-q:v', '3', sheet], check=True)
        sheets.append(sheet)

    print('готово:', *[os.path.relpath(x, ROOT) for x in results], sep='\n  ')
    print('трек:', f'{track} с {S0:.2f} с' if track else 'НЕТ — тишина (черновик)')
    if weak:
        print(f'ЧЕРНОВИК: в слотах {weak} стоят забракованные клипы (годных не нашлось)')
    print('подгонка текста:', json.dumps(fit, ensure_ascii=False))
    if a.no_qa:
        return 0
    t = cr['text']
    try:
        qa = ask(QA_PROMPT.format(sheets=', '.join(sheets), times=', '.join(map(str, qa_times)), slots='; '.join(f"{s['n']}: {s['start']}–{T if i == len(cr['slots']) - 1 else s['end']} с — {s['scene']}" for i, s in enumerate(cr['slots'])), headline=t['headline'].replace('\n', ' '),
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
