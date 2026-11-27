#!/usr/bin/env python3
"""Этап 0: ТЗ (+ пример креатива) -> бриф JSON. Claude Code по подписке читает файлы сам (Read).
  python3 pipeline/brief.py tz/pilot_hit_mama.md                       -> briefs/pilot_hit_mama.json
  python3 pipeline/brief.py tz.pdf --ref example.mp4 --template hitoria
  python3 pipeline/brief.py https://docs.google.com/document/d/<id>/edit   (документ должен быть открыт по ссылке)
ТЗ: .md/.txt/.pdf/.docx или ссылка на Google Doc. --ref: видео/картинки примера креатива (кадры уходят Claude)."""
import argparse, json, os, re, subprocess, sys, tempfile, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from claude_sub import ask, LimitReached
from common import ROOT, load_json, save_json, slugify

STR = {'type': 'string'}
ARR = {'type': 'array', 'items': STR}
SCHEMA = {'type': 'object', 'required': ['creatives'], 'properties': {'creatives': {'type': 'array', 'items': {
    'type': 'object',
    'required': ['id', 'title', 'idea', 'template', 'formats', 'text', 'track', 'look', 'avoid', 'slots'],
    'properties': {
        'id': STR, 'title': STR, 'idea': STR, 'template': STR, 'formats': ARR,
        'text': {'type': 'object', 'required': ['headline', 'highlight', 'sub', 'button', 'end_headline', 'end_highlight', 'end_sub', 'end_button'],
                 'properties': {'headline': STR, 'highlight': ARR, 'sub': STR, 'button': STR,
                                'end_headline': STR, 'end_highlight': ARR, 'end_sub': STR, 'end_button': STR}},
        'track': {'type': 'object', 'required': ['hint', 'name', 'chorus'], 'properties': {'hint': STR, 'name': STR, 'chorus': STR}},
        'look': ARR, 'avoid': ARR,
        'slots': {'type': 'array', 'items': {'type': 'object', 'required': ['n', 'start', 'end', 'scene', 'queries'], 'properties': {
            'n': {'type': 'integer'}, 'start': {'type': 'number'}, 'end': {'type': 'number'}, 'scene': STR,
            'queries': {'type': 'object', 'required': ['en', 'ru'], 'properties': {'en': ARR, 'ru': ARR}}}}}}}}}}

PROMPT = """Ты продюсер рекламных видеокреативов. Прочитай ТЗ (инструмент Read) и составь бриф для автоматической сборки роликов.
Клипы для роликов робот будет искать в Pinterest (фильтр «Видео») по твоим запросам, затем монтировать по шаблону.

ТЗ: {tz}
{ref}
Шаблон монтажа (если ТЗ не требует иного — бери его): {template}
Общие правила отбора клипов: подходит — {look}; не подходит — {reject}.

Как заполнять:
- creatives — по одному на каждый ролик из ТЗ (id короткий латиницей: tz1, tz2… или по смыслу).
- text — тексты ДОСЛОВНО из ТЗ, если они там есть (не переписывай). Переносы строк — через \\n, как в ТЗ.
  highlight / end_highlight — фрагменты заголовка, которые выделяются цветом (точно как они написаны в headline, тем же регистром).
  Если текстов в ТЗ нет — придумай по правилам шаблона, тон тёплый, без кликбейта.
- track: hint — стиль/вокал из ТЗ, name — имя, которое звучит в треке, chorus — текст припева, если дан.
- look — что обязательно в кадре для этого ролика (свет, эмоции, люди); avoid — что запрещено.
- slots — сцены по порядку с таймингом в секундах (start/end); последний слот — под финальной карточкой.
  scene — что в кадре, конкретно и визуально.
  queries.en — 3–5 запросов на английском, queries.ru — 2–3 на русском. Если в ТЗ запросы даны — возьми их дословно
  и добавь свои. Запросы — короткие визуальные фразы, как люди подписывают видео в Pinterest (2–5 слов: кто + действие + антураж),
  без абстракций («счастье», «любовь») и без модификаторов aesthetic/cinematic (их добавит робот).
"""


def read_tz(src, tmp):
    """Вернуть путь к файлу ТЗ, который Claude прочтёт Read'ом (.md/.txt/.pdf)."""
    m = re.search(r'docs\.google\.com/document/d/([\w-]+)', src)
    if m:
        out = os.path.join(tmp, 'tz.md')
        try:
            urllib.request.urlretrieve(f'https://docs.google.com/document/d/{m.group(1)}/export?format=md', out)
        except Exception as e:
            sys.exit(f'Google Doc не скачать ({e}). Открой доступ по ссылке или экспортируй ТЗ в .md/.pdf и передай файлом.')
        return out
    if src.lower().endswith(('.docx', '.doc', '.rtf', '.odt')):
        out = os.path.join(tmp, 'tz.txt')
        subprocess.run(['textutil', '-convert', 'txt', '-output', out, src], check=True)
        return out
    return os.path.abspath(src)


def ref_frames(paths, tmp):
    """Пример креатива -> кадры. Видео: 8 кадров по длительности; картинки — как есть."""
    out = []
    for i, p in enumerate(paths):
        if p.lower().endswith(('.mp4', '.mov', '.webm', '.m4v')):
            sheet = os.path.join(tmp, f'ref{i}.jpg')
            dur = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', p],
                                       capture_output=True, text=True).stdout or 8)
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', p, '-vf', f'fps=8/{dur:.2f},scale=-2:480,tile=8x1',
                            '-frames:v', '1', sheet], check=True)
            out.append(sheet)
        else:
            out.append(os.path.abspath(p))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('tz'); ap.add_argument('--ref', nargs='*', default=[]); ap.add_argument('--template', default='hitoria')
    ap.add_argument('--out'); ap.add_argument('--model', default='sonnet')
    a = ap.parse_args()
    tpl = load_json(os.path.join(ROOT, 'templates', a.template, 'template.json'))
    rules = load_json(os.path.join(ROOT, 'config', 'search.json'))
    with tempfile.TemporaryDirectory() as tmp:
        tz = read_tz(a.tz, tmp)
        refs = ref_frames(a.ref, tmp)
        ref = ('Пример креатива (раскадровка, кадры слева направо по времени): ' + ', '.join(refs) +
               ' — посмотри стиль кадров, ритм и текст.') if refs else ''
        dirs = [tmp] + sorted({os.path.dirname(x) for x in [tz] + refs} - {tmp})
        prompt = PROMPT.format(tz=tz, ref=ref, template=json.dumps(tpl, ensure_ascii=False),
                               look='; '.join(rules['look']), reject='; '.join(rules['reject']))
        try:
            res = ask(prompt, SCHEMA, dirs=dirs, model=a.model, minutes=15)
        except LimitReached as e:
            sys.exit(f'лимит подписки: {e}')
    name = slugify(os.path.splitext(os.path.basename(a.tz.rstrip('/')))[0]) if not a.tz.startswith('http') else 'gdoc_' + re.search(r'/d/([\w-]{6})', a.tz).group(1)
    out = a.out or os.path.join(ROOT, 'briefs', name + '.json')
    brief = {'source': a.tz, 'refs': a.ref, **res}
    for c in brief['creatives']:
        c['track']['file'] = None          # путь к треку проставляется вручную / этапом монтажа
    save_json(out, brief)
    print(out)
    for c in brief['creatives']:
        print(f"  {c['id']}: {c['title']} — {len(c['slots'])} слотов, запросов {sum(len(s['queries']['en']) + len(s['queries']['ru']) for s in c['slots'])}")


if __name__ == '__main__':
    main()
