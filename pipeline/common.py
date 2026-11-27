"""Общие пути и хелперы."""
import json, os, re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.path.join(ROOT, 'work')          # скачанное и промежуточное (в .gitignore)
OUTPUT = os.path.join(ROOT, 'output')      # готовые ролики (в .gitignore)


def load_json(p, default=None):
    if default is not None and not os.path.exists(p):
        return default
    with open(p, encoding='utf-8') as f:
        return json.load(f)


def save_json(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(p + '.tmp', p)


def slugify(s):
    s = re.sub(r'[^\w-]+', '_', s.lower()).strip('_')
    return s or 'brief'


def creative(brief_path, cid):
    b = load_json(brief_path)
    for c in b['creatives']:
        if c['id'] == cid:
            return c
    raise SystemExit(f'в {brief_path} нет ролика {cid}; есть: {[c["id"] for c in b["creatives"]]}')


def workdir(brief_path, cid, *sub):
    d = os.path.join(WORK, os.path.splitext(os.path.basename(brief_path))[0], cid, *sub)
    os.makedirs(d, exist_ok=True)
    return d
