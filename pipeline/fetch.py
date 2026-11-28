#!/usr/bin/env python3
"""Этапы 3–4: скачать лучших кандидатов по каждому слоту, проверить ffprobe, убрать дубли (dHash), сделать раскадровки.
  python3 pipeline/fetch.py --brief briefs/pilot_hit_mama.json --creative tz1 [--per-slot 12]
Порядок кандидатов в слоте: сколько запросов его нашли (чем больше — тем вероятнее по теме), затем разрешение.
Файлы: work/<бриф>/<ролик>/clips/<sig>.mp4, sheets/<sig>.jpg; сведения — clips.json."""
import argparse, json, os, re, subprocess, sys, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT, load_json, save_json, creative, workdir
from vision import text_info, clean_run

UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'


def _get(url, tmp):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Referer': 'https://www.pinterest.com/'})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, 'wb') as f:
        while chunk := r.read(1 << 16):
            f.write(chunk)


def mp4_urls(p):
    """Прямые mp4: из пина, иначе соседний адрес HLS-ролика (videos/mc/720p/<hash>.mp4 — у Pinterest это максимум, ~3–4 Мбит/с)."""
    urls = [p['mp4']] if p.get('mp4') else []
    m = re.search(r'/videos/\w+/hls/((?:[0-9a-f]{2}/){3}[0-9a-f]{32})', p.get('hls') or '')
    if m:
        urls.append(f'https://v1.pinimg.com/videos/mc/720p/{m.group(1)}.mp4')
    return urls


def hls_best(master, tmp):
    """HLS запасным путём: явно самый крупный вариант + отдельная аудиодорожка (иначе ffmpeg мешает варианты и бьёт поток)."""
    req = urllib.request.Request(master, headers={'User-Agent': UA})
    text = urllib.request.urlopen(req, timeout=30).read().decode()
    base = master.rsplit('/', 1)[0] + '/'
    best, area, lines = None, -1, text.splitlines()
    for i, ln in enumerate(lines):
        m = re.search(r'RESOLUTION=(\d+)x(\d+)', ln)
        if m and i + 1 < len(lines) and int(m[1]) * int(m[2]) > area:
            area, best = int(m[1]) * int(m[2]), urllib.parse.urljoin(base, lines[i + 1].strip())
    audio = re.search(r'TYPE=AUDIO[^\n]*URI="([^"]+)"', text)
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-user_agent', UA, '-i', best or master]
    if audio:
        cmd += ['-user_agent', UA, '-i', urllib.parse.urljoin(base, audio[1]), '-map', '0:v:0', '-map', '1:a:0']
    subprocess.run(cmd + ['-c', 'copy', '-f', 'mp4', tmp], check=True, timeout=180, capture_output=True)


def download(p, out):
    if os.path.exists(out) and os.path.getsize(out) > 10000:
        return True
    tmp = out + '.part'
    for url in mp4_urls(p):
        try:
            _get(url, tmp)
            os.replace(tmp, out)
            return True
        except Exception:
            pass
    try:
        if not p.get('hls'):
            raise RuntimeError('нет ни mp4, ни HLS')
        hls_best(p['hls'], tmp)
        os.replace(tmp, out)
        return True
    except Exception as e:
        print(f'  не скачался {p["sig"][:10]}: {str(e)[:100]}')
        if os.path.exists(tmp):
            os.remove(tmp)
        return False


def probe(f):
    r = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height:format=duration',
                        '-of', 'json', f], capture_output=True, text=True)
    try:
        j = json.loads(r.stdout)
        s = j['streams'][0]
        return {'w': s['width'], 'h': s['height'], 'dur': float(j['format']['duration'])}
    except (ValueError, KeyError, IndexError):
        return None


def dhash(f, t):
    """64-битный разностный хэш кадра — ловит одно и то же видео, перезалитое под другим адресом."""
    raw = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-ss', f'{t:.2f}', '-i', f, '-frames:v', '1',
                          '-vf', 'scale=9:8,format=gray', '-f', 'rawvideo', '-'], capture_output=True).stdout
    if len(raw) < 72:
        return None
    return sum(1 << i for i in range(64) if raw[(i // 8) * 9 + i % 8] > raw[(i // 8) * 9 + i % 8 + 1])


def sheet(f, dur, out, n):
    """n кадров равномерно по длительности в одну строку; кадр k снят на ((k-0.5)/n)*dur секунде."""
    if os.path.exists(out):
        return
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', f, '-vf',
                    f'fps={n}/{dur:.3f},scale=-2:480,tile={n}x1:padding=6:color=white', '-frames:v', '1', '-q:v', '4', out],
                   check=True, timeout=120)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--brief', required=True); ap.add_argument('--creative', required=True)
    ap.add_argument('--per-slot', type=int); ap.add_argument('--slots')
    a = ap.parse_args()
    cfg = load_json(os.path.join(ROOT, 'config', 'search.json'))
    per = a.per_slot or cfg['download_per_slot']
    nfr = cfg['grade']['frames']
    cr = creative(a.brief, a.creative)
    base = workdir(a.brief, a.creative)
    clips_dir, sheets_dir = workdir(a.brief, a.creative, 'clips'), workdir(a.brief, a.creative, 'sheets')
    cand = load_json(os.path.join(base, 'candidates.json'), {'pins': {}})['pins']
    info_path = os.path.join(base, 'clips.json')
    info = load_json(info_path, {})
    grades = load_json(os.path.join(base, 'grades.json'), {})
    only = {int(x) for x in a.slots.split(',')} if a.slots else None

    want = {}
    for slot in cr['slots']:
        if only and slot['n'] not in only:
            continue
        pool = [p for p in cand.values() if slot['n'] in p['slots']]
        pool.sort(key=lambda p: (-(len(p['queries']) + 2 * any(q.startswith('related:') for q in p['queries'])), -(p['h'] or 0), -(p['dur'] or 0)))
        # «живые» кандидаты слота: скачаны и не забракованы Claude в этом слоте; забракованные не занимают место
        g = grades.get(str(slot['n']), {})
        ok_have = [s for s, x in info.items() if slot['n'] in x['slots'] and x.get('status') == 'ok' and g.get(s, {}).get('ok', True)]
        for p in pool:
            if len(ok_have) >= per:
                break
            if p['sig'] in info and info[p['sig']].get('status') != 'ok':
                continue                       # уже отбракован раньше (не скачался, дубль, не вертикальный)
            if not g.get(p['sig'], {}).get('ok', True):
                continue                       # Claude забраковал его для этого слота
            want[p['sig']] = p
            if p['sig'] not in ok_have:
                ok_have.append(p['sig'])
    todo = [p for s, p in want.items() if s not in info]
    print(f'к скачиванию {len(todo)} (уже есть {len(want) - len(todo)})')

    with ThreadPoolExecutor(4) as ex:
        done = list(ex.map(lambda p: (p, download(p, os.path.join(clips_dir, p['sig'] + '.mp4'))), todo))

    hashes = {s: x['hash'] for s, x in info.items() if x.get('hash') is not None and x.get('status') == 'ok'}
    for p, ok in done:
        f = os.path.join(clips_dir, p['sig'] + '.mp4')
        rec = {'slots': p['slots'], 'queries': p['queries'], 'pin': p.get('pin'), 'link': p.get('link'), 'title': p.get('title', ''),
               'file': os.path.relpath(f, ROOT)}
        meta = probe(f) if ok else None
        if not meta:
            rec['status'] = 'download_failed'
        else:
            rec.update(meta)
            ar = meta['h'] / meta['w']
            if ar < cfg['filter']['min_aspect'] or meta['dur'] < cfg['filter']['min_duration_s']:
                rec['status'] = 'not_vertical_or_short'
            elif meta['h'] < cfg['filter']['min_height']:
                rec['status'] = 'low_res'              # в выдаче заявлено больше, а скачалось мелкое
            else:
                h = dhash(f, min(1.0, meta['dur'] / 2))
                dup = next((s for s, hh in hashes.items() if h is not None and bin(h ^ hh).count('1') <= 6), None)
                if dup:
                    rec['status'] = 'duplicate'; rec['dup_of'] = dup
                    info[dup]['slots'] = sorted(set(info[dup]['slots']) | set(p['slots']))
                elif clean_run(text_info(base, p['sig'], f)['t'], meta['dur']) < cfg['filter']['min_clean_s']:
                    rec['status'] = 'text'             # субтитры/надписи почти всё время — Claude его даже не показываем
                else:
                    rec['status'] = 'ok'; rec['hash'] = h; hashes[p['sig']] = h
                    sheet(f, meta['dur'], os.path.join(sheets_dir, p['sig'] + '.jpg'), nfr)
                    rec['sheet'] = os.path.relpath(os.path.join(sheets_dir, p['sig'] + '.jpg'), ROOT)
        if rec['status'] != 'ok' and os.path.exists(f):
            os.remove(f)
        info[p['sig']] = rec
    for x in info.values():                        # скачанные раньше, до проверки разрешения
        if x.get('status') == 'ok' and x.get('h', 1e9) < cfg['filter']['min_height']:
            x['status'] = 'low_res'
    for s, x in info.items():                      # слоты могли пополниться новыми запросами
        if s in cand:
            x['slots'] = sorted(set(x['slots']) | set(cand[s]['slots']))
    save_json(info_path, info)
    stat = {}
    for x in info.values():
        stat[x['status']] = stat.get(x['status'], 0) + 1
    print('итог:', stat)
    for slot in cr['slots']:
        print(f"  слот {slot['n']}: готово {sum(1 for x in info.values() if x['status'] == 'ok' and slot['n'] in x['slots'])}")


if __name__ == '__main__':
    main()
