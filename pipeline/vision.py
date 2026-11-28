"""Локальное распознавание на кадрах (macOS Vision, tools/vision.swift): текст в кадре и где люди.
- scan / text_info — моменты клипа, где есть текст (субтитры, подписи, водяные знаки, надписи); кэш work/<бриф>/<ролик>/ocr.json.
- window — для отрезка, который пойдёт в ролик: весь текст и по какой высоте кадра головы героев.
На других ОС (нет swiftc) возвращает пусто — остаётся проверка Claude."""
import json, os, re, shutil, subprocess, tempfile

from common import ROOT, WORK, load_json, save_json

SRC = os.path.join(ROOT, 'tools', 'vision.swift')
BIN = os.path.join(WORK, 'bin', 'vision')
FPS = 2                      # кадров в секунду при проверке всего клипа
MIN_CONF = 0.5               # у Vision 0.3 — обычно шум текстур, 0.5–1 — настоящий текст
PAD = 0.5                    # окрестность кадра с текстом, которую нельзя брать в отрезок (до соседнего проверенного кадра)
MIN_FACE_W = 0.04            # лица уже этого (доля ширины) — люди вдали, не герои
MIN_BODY_H = 0.2             # фигуры ниже этого (доля высоты) — тоже
HEAD = 0.2                   # голова — верхняя часть фигуры (силуэты, люди спиной — лица Vision не найдёт)


def available():
    if not shutil.which('swiftc'):
        return False
    if not os.path.exists(BIN) or os.path.getmtime(BIN) < os.path.getmtime(SRC):
        os.makedirs(os.path.dirname(BIN), exist_ok=True)
        subprocess.run(['swiftc', '-O', SRC, '-o', BIN], check=True, capture_output=True, timeout=300)
    return True


def is_text(item):
    return item[1] >= MIN_CONF and len(re.sub(r'[\W_]', '', item[0])) >= 3


def _frames(f, d, fps, start=None, length=None):
    cut = (['-ss', f'{start:.3f}'] if start is not None else []) + ['-i', f] + (['-t', f'{length:.3f}'] if length else [])
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', *cut, '-vf', f'fps={fps}', '-q:v', '3', os.path.join(d, '%05d.jpg')],
                   check=True, timeout=300)
    return [os.path.join(d, x) for x in sorted(os.listdir(d))]


def _run(files, people=False):
    out = subprocess.run([BIN, *(['--people'] if people else []), *files], capture_output=True, text=True, timeout=900).stdout
    return [json.loads(x) for x in out.splitlines() if x.strip()]


def scan(f):
    """{"t": [моменты с текстом, с], "s": [что прочитано]} по всему клипу; None — распознавание недоступно."""
    if not available():
        return None
    with tempfile.TemporaryDirectory() as d:
        res = _run(_frames(f, d, FPS))
    times, seen = [], []
    for j in res:
        hits = [x[0] for x in j['t'] if is_text(x)]
        if hits:
            times.append(round((int(os.path.basename(j['f']).split('.')[0]) - 1) / FPS, 2))
            seen += [h for h in hits if h not in seen]
    return {'t': times, 's': seen[:8]}


def text_info(base, sig, f):
    """scan с кэшем на диске."""
    path = os.path.join(base, 'ocr.json')
    cache = load_json(path, {})
    if sig not in cache:
        r = scan(f if os.path.isabs(f) else os.path.join(ROOT, f))
        if r is None:
            return {'t': [], 's': []}
        cache = load_json(path, {})
        cache[sig] = r
        save_json(path, cache)
    return cache[sig]


def window(f, start, length, fps=5):
    """Отрезок, который пойдёт в ролик: {'text': [прочитанное], 'box': [верх, низ] голов героев по всему отрезку | None,
    'faces': есть ли лица (не только силуэты)}; None — распознавание недоступно."""
    if not available():
        return None
    with tempfile.TemporaryDirectory() as d:
        res = _run(_frames(f, d, fps, start, length), people=True)
    text, tops, bottoms, any_face = [], [], [], False
    for j in res:
        text += [x[0] for x in j['t'] if is_text(x) and x[0] not in text]
        for x, y, w, h in j.get('faces', []):
            if w >= MIN_FACE_W:
                tops.append(y); bottoms.append(y + h); any_face = True
        for x, y, w, h in j.get('people', []):
            if h >= MIN_BODY_H:
                tops.append(y); bottoms.append(y + HEAD * h)
    box = [round(max(0.0, min(tops)), 3), round(min(1.0, max(bottoms)), 3)] if tops else None
    return {'text': text[:8], 'box': box, 'faces': any_face}


def blocked(times):
    """Интервалы, где есть текст."""
    return [(t - PAD, t + PAD) for t in times]


def clean_run(times, dur):
    """Самый длинный кусок клипа без текста, с."""
    best, cur = 0.0, 0.0
    for a, b in sorted(blocked(times)):
        best = max(best, a - cur); cur = max(cur, b)
    return max(best, dur - cur)
