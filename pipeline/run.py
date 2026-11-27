#!/usr/bin/env python3
"""Весь конвейер одной командой: ТЗ -> бриф -> поиск Pinterest -> скачивание -> отбор Claude (с донабором) -> монтаж -> QA.
  python3 pipeline/run.py --tz tz/pilot_hit_mama.md                         # бриф + все ролики
  python3 pipeline/run.py --brief briefs/pilot_hit_mama.json --creatives tz1 --track tz1=tracks/anya.m4a
  python3 pipeline/run.py --brief ... --until grade                          # без монтажа (нет треков)
Каждый этап продолжает с места остановки, так что перезапуск безопасен (в т.ч. после лимита подписки)."""
import argparse, os, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT, load_json

STAGES = ['brief', 'search', 'fetch', 'grade', 'montage']
P = lambda *x: os.path.join(ROOT, 'pipeline', *x)


def sh(cmd, ok=(0,)):
    print('$', ' '.join(os.path.basename(c) if c == sys.executable else os.path.relpath(c, ROOT) if os.path.isabs(c) else c
                        for c in cmd), flush=True)
    r = subprocess.run(cmd, cwd=ROOT)
    if r.returncode not in ok:
        sys.exit(f'этап упал: код {r.returncode}')
    return r.returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--tz'); ap.add_argument('--ref', nargs='*', default=[]); ap.add_argument('--brief')
    ap.add_argument('--creatives', help='id через запятую (по умолчанию все)')
    ap.add_argument('--track', action='append', default=[], help='id=путь к треку, можно несколько раз')
    ap.add_argument('--max-queries', type=int, default=0, help='ограничить запросов на слот (для быстрых проб)')
    ap.add_argument('--rounds', type=int, default=2, help='сколько раз донабирать слабые слоты')
    ap.add_argument('--until', choices=STAGES, default='montage')
    a = ap.parse_args()
    last = STAGES.index(a.until)

    brief = a.brief
    if a.tz:
        out = subprocess.run([sys.executable, '-I', P('brief.py'), a.tz, *(['--ref', *a.ref] if a.ref else [])],
                             cwd=ROOT, capture_output=True, text=True)
        print(out.stdout, out.stderr, sep='')
        if out.returncode:
            sys.exit('бриф не составлен')
        brief = out.stdout.strip().splitlines()[0]
    if not brief:
        sys.exit('нужен --tz или --brief')
    tracks = dict(x.split('=', 1) for x in a.track)
    ids = a.creatives.split(',') if a.creatives else [c['id'] for c in load_json(brief)['creatives']]
    mq = ['--max-queries', str(a.max_queries)] if a.max_queries else []

    for cid in ids:
        print(f'\n===== {cid} =====')
        common = ['--brief', brief, '--creative', cid]
        for rnd in range(a.rounds + 1):
            if last >= 1:
                sh(['node', P('search.mjs'), *common, *mq], ok=(0, 3))      # 3 — лимит Pinterest: идём дальше с тем, что есть
            if last >= 2:
                sh([sys.executable, '-I', P('fetch.py'), *common])
            if last < 3:
                break
            weak = sh([sys.executable, '-I', P('grade.py'), *common, *(['--refine'] if rnd < a.rounds else [])], ok=(0, 1))
            if not weak:
                break
            print(f'-- донабор, раунд {rnd + 1}')
        if last >= 4:
            sh([sys.executable, '-I', P('montage.py'), *common, *(['--track', tracks[cid]] if cid in tracks else [])], ok=(0, 1))


if __name__ == '__main__':
    main()
