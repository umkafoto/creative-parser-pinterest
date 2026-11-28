#!/usr/bin/env python3
"""Проверка установки: всё ли на месте, чтобы делать креативы.
  python3 pipeline/doctor.py            # всё, включая пробный запрос к Claude (~10 с)
  python3 pipeline/doctor.py --fast     # без запроса к Claude
Ничего не меняет и никуда не отправляет cookies — только читает их локально (имена, не значения)."""
import json, os, shutil, stat, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT

OK, BAD, WARN = '  ✅', '  ❌', '  ⚠️ '
fails = 0


def say(mark, text, fix=None):
    global fails
    print(f'{mark} {text}' + (f'\n       → {fix}' if fix else ''))
    if mark == BAD:
        fails += 1


def run(cmd, **kw):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=kw.pop('timeout', 30), cwd=ROOT, **kw)
    except (OSError, subprocess.TimeoutExpired):
        return None


def cookies_file():
    for p in [os.environ.get('PINTEREST_COOKIES'), '.secrets/pinterest_cookies.txt', '.secrets/pinterest_cookies.json',
              'secrets/pinterest_cookies.txt']:
        if p and os.path.exists(os.path.join(ROOT, p)):
            return os.path.join(ROOT, p)


def cookie_names(path):
    text = open(path, encoding='utf-8', errors='replace').read()
    out = {}
    if text.strip().startswith('['):
        for c in json.loads(text):
            if 'pinterest.' in c.get('domain', ''):
                out[c['name']] = (c.get('value', ''), c.get('expirationDate'))
    else:
        for line in text.splitlines():
            line = line[10:] if line.startswith('#HttpOnly_') else line
            if not line.strip() or line.startswith('#'):
                continue
            f = line.split('\t')
            if len(f) >= 7 and 'pinterest.' in f[0]:
                out[f[5]] = (f[6].strip(), float(f[4]) if f[4].strip().isdigit() else None)
    return out


def main():
    fast = '--fast' in sys.argv
    print('Программы')
    v = sys.version_info
    say(OK if v >= (3, 9) else BAD, f'Python {v.major}.{v.minor}', None if v >= (3, 9) else 'нужен Python 3.9+: brew install python')
    for p in ('ffmpeg', 'ffprobe'):
        say(OK if shutil.which(p) else BAD, p, None if shutil.which(p) else 'brew install ffmpeg')
    r = run(['node', '--version'])
    nv = int(r.stdout.strip().lstrip('v').split('.')[0]) if r and r.returncode == 0 else 0
    say(OK if nv >= 18 else BAD, f'Node.js {r.stdout.strip() if r else "—"}', None if nv >= 18 else 'brew install node (нужна 18+)')
    r = run(['node', '-e', "import('playwright').then(p=>{const f=p.chromium.executablePath();"
                           "console.log(require('fs').existsSync(f)?'ok':'nobrowser')}).catch(()=>console.log('nomodule'))",
             '--input-type=commonjs'])
    st = r.stdout.strip() if r else 'nomodule'
    say(OK if st == 'ok' else BAD, 'Playwright + Chromium' if st == 'ok' else
        ('Playwright не установлен' if st == 'nomodule' else 'Chromium для Playwright не скачан'),
        None if st == 'ok' else ('npm install' if st == 'nomodule' else 'npx playwright install chromium'))
    say(OK if shutil.which('swiftc') else WARN, 'swiftc (macOS Vision: текст в кадре и где люди)' if shutil.which('swiftc')
        else 'swiftc не найден — текст и лица в кадре проверит только Claude (менее надёжно)', None if shutil.which('swiftc')
        else 'xcode-select --install')
    claude = shutil.which('claude')
    say(OK if claude else BAD, 'Claude Code (claude)', None if claude else
        'установить Claude Code (https://claude.com/claude-code) и один раз запустить claude, чтобы войти по подписке')

    print('\nCookies Pinterest')
    f = cookies_file()
    if not f:
        say(BAD, 'файл cookies не найден', 'экспортируй cookies в .secrets/pinterest_cookies.txt (см. SETUP.md, шаг 3)')
    else:
        rel = os.path.relpath(f, ROOT)
        try:
            names = cookie_names(f)
        except (ValueError, KeyError, OSError) as e:
            names = {}
            say(BAD, f'{rel}: не читается ({e})', 'экспортируй заново в формате Netscape (cookies.txt) или JSON')
        if names:
            auth = names.get('_auth', ('', None))[0] == '1'
            say(OK if auth else BAD, f'{rel}: {len(names)} cookies Pinterest, вход {"есть" if auth else "НЕ найден"}',
                None if auth else 'войди в pinterest.com в браузере и экспортируй cookies ещё раз')
            exp = names.get('_pinterest_sess', ('', None))[1]
            if exp:
                days = (exp - time.time()) / 86400
                say(OK if days > 3 else WARN, f'сессия действует ещё {days:.0f} дн.', None if days > 3 else 'скоро обнови cookies')
        mode = stat.S_IMODE(os.stat(f).st_mode)
        say(OK if not mode & 0o077 else WARN, f'права на файл {oct(mode)}', None if not mode & 0o077 else f'chmod 600 "{rel}"')
        r = run(['git', 'check-ignore', '-q', f])
        if r is not None and r.returncode == 0:
            say(OK, 'файл cookies не попадёт в git (.gitignore)')
        elif r is not None and r.returncode == 1:
            say(BAD, 'файл cookies НЕ в .gitignore — его можно случайно закоммитить', 'держи cookies только в .secrets/')
    r = run(['git', 'ls-files'])
    leaked = [x for x in (r.stdout.split('\n') if r and r.returncode == 0 else []) if any(k in x.lower() for k in ('cookie', '.secrets', 'secret'))
              and not x.endswith('.example')]
    say(OK if not leaked else BAD, 'в git нет файлов с cookies/секретами' if not leaked else f'в git лежат: {leaked}',
        None if not leaked else 'git rm --cached <файл>, затем смени пароль Pinterest (cookies станут недействительны)')
    if os.environ.get('ANTHROPIC_API_KEY'):
        say(WARN, 'ANTHROPIC_API_KEY задан в окружении — конвейер его игнорирует и работает только по подписке')

    if claude and not fast:
        print('\nClaude по подписке (пробный запрос)')
        from claude_sub import ask, LimitReached
        try:
            t = time.time()
            res = ask('Сколько будет 2+2? Ответь числом.', {'type': 'object', 'required': ['n'], 'properties': {'n': {'type': 'integer'}}},
                      tools=(), minutes=2)
            say(OK if res.get('n') == 4 else WARN, f'Claude отвечает ({time.time() - t:.0f} с)')
        except LimitReached as e:
            say(WARN, f'лимит подписки исчерпан: {e}', 'подожди сброса лимита')
        except Exception as e:
            say(BAD, f'Claude не отвечает: {str(e)[:150]}', 'запусти claude в терминале и войди в аккаунт с подпиской (Pro/Max)')

    print('\n' + ('Всё готово — можно делать креативы (SETUP.md, шаг 4).' if not fails else f'Проблем: {fails} — исправь отмеченные ❌.'))
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
