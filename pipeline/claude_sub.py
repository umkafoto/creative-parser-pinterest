"""Claude Code по подписке (`claude -p`), не платный API — как в Video_combain/slides/grade_library.py и channel-analytics.
Ответ строго по JSON-схеме. Картинки/файлы Claude читает сам инструментом Read из разрешённых папок."""
import json, os, re, subprocess

# Убираем переменные родительской сессии Claude Code (иначе вложенный claude -p ведёт себя как дочерний агент),
# токен входа по подписке оставляем: на машинах без окна входа без него «Not logged in».
CLEAN_ENV = {k: v for k, v in os.environ.items()
             if k == 'CLAUDE_CODE_OAUTH_TOKEN' or not re.match(r'^CLAUDE(CODE|_CODE_|_PID|_EFFORT|_AGENT)', k)}
CLEAN_ENV.pop('ANTHROPIC_API_KEY', None)      # только подписка
CLEAN_ENV['PATH'] = '/opt/homebrew/bin:/usr/local/bin:' + os.environ.get('PATH', '')


class LimitReached(Exception):
    """Кончился лимит подписки — остановиться и продолжить позже тем же запуском."""


def _fail_text(t):
    try:
        j = json.loads(t)
        if isinstance(j, dict) and j.get('result'):
            return str(j['result'])
    except ValueError:
        pass
    return t


def ask(prompt, schema, dirs=(), model='sonnet', minutes=10, tools=('Read',)):
    """Один запрос claude -p. dirs — папки, откуда Claude может читать файлы (первая же — рабочая)."""
    cmd = ['claude', '-p', prompt, '--no-session-persistence', '--output-format', 'json',
           '--json-schema', json.dumps(schema, ensure_ascii=False), '--model', model]
    if tools:
        cmd += ['--allowedTools', ','.join(tools)]
    for d in dirs:
        cmd += ['--add-dir', os.path.abspath(d)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=minutes * 60, env=CLEAN_ENV,
                       cwd=os.path.abspath(dirs[0]) if dirs else None, stdin=subprocess.DEVNULL)
    text = _fail_text(r.stdout or r.stderr)
    if r.returncode:
        if re.search(r'usage limit|rate limit|limit reached|429', text, re.I):
            raise LimitReached(text[:200])
        raise RuntimeError(f'claude -p: {text[:300]}')
    outer = json.loads(r.stdout)
    if outer.get('is_error'):
        raise RuntimeError(f'claude -p: {str(outer.get("result"))[:300]}')
    return outer.get('structured_output') or json.loads(outer['result'])
