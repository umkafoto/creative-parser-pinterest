# Creative parser · Pinterest → готовые креативы

Система, которая из **любого ТЗ** (и примера креатива) делает готовые к продакшену ролики:
**ТЗ → бриф (сцены + ключевые слова) → поиск видео в Pinterest → скачивание → фильтр → отбор Claude → монтаж по шаблону → QA Claude**.

Нейросеть — **Claude Code по подписке** (`claude -p`), не платный API: `pipeline/claude_sub.py`, как в Video_combain и channel-analytics.
Пилот — ТЗ «широкий посыл, формат hit_mama» (`tz/pilot_hit_mama.md` → `briefs/pilot_hit_mama.json`).

## Запуск

```bash
npm i && npx playwright install chromium          # один раз
python3 pipeline/run.py --tz tz/новое_тз.md [--ref пример.mp4]                      # всё: бриф + все ролики
python3 pipeline/run.py --brief briefs/pilot_hit_mama.json --creatives tz1 --track tz1=tracks/anya.m4a
python3 pipeline/run.py --brief briefs/pilot_hit_mama.json --until grade               # только подбор клипов
```

Каждый этап продолжает с места остановки (поиск помнит сделанные запросы, оценки копятся), перезапуск безопасен —
в том числе после лимита подписки. Без трека монтаж собирает черновик с тишиной.

## Этапы

| # | Скрипт | Что делает |
|---|--------|-----------|
| 0 | `pipeline/brief.py` | ТЗ (.md/.txt/.pdf/.docx или Google Doc по ссылке) + пример креатива → `briefs/<тз>.json`: ролики, тексты дословно, трек, слоты со сценами и запросами RU/EN |
| 2 | `pipeline/search.mjs` | Pinterest-поиск с фильтром «Видео» (Playwright + cookies), перехват `BaseSearchResource`: прямые mp4/HLS, размер, длительность; фильтр вертикали/длины → `candidates.json` |
| 3–4 | `pipeline/fetch.py` | Скачивание лучших по слоту, ffprobe, дубли по dHash, раскадровки по 6 кадров → `clips.json`, `sheets/` |
| 5 | `pipeline/grade.py` | Claude смотрит раскадровки: та ли сцена, лица, свет, водяные знаки/текст/кино → `grades.json`, `selection.json` (клип + момент начала). Мало годных → Claude придумывает новые запросы (`--refine`), донабор |
| 6–7 | `pipeline/montage.py` | Шаблон `templates/<имя>/` (текст-слои PNG с автоподгонкой шрифта) + ffmpeg → `output/<тз>/<ролик>_<формат>.mp4`; QA-кадры с линиями safe-зоны и проверка Claude |
| — | `pipeline/run.py` | Всё подряд, с донабором слабых слотов |

Настройки поиска и критерии отбора — `config/search.json`. Новый стиль монтажа = новая папка в `templates/`
(`template.json` — правила для брифа и раскладка, `layers.mjs` — текстовые слои).

## Секреты

- Cookies Pinterest — только локально: `.secrets/pinterest_cookies.txt` (Netscape) или `.json` (Cookie-Editor). В `.gitignore`.
- Вход Claude — обычный вход Claude Code на машине (или `CLAUDE_CODE_OAUTH_TOKEN` в окружении). `ANTHROPIC_API_KEY` намеренно игнорируется.
- Медиа и рабочие файлы (`work/`, `output/`, `*.mp4`, `*.m4a`) не коммитятся.

## Ограничения

- Без cookies Pinterest отдаёт только первую страницу выдачи (~25 пинов на запрос) и после ~100 поисков подряд временно отдаёт пустую выдачу: search.mjs делает паузу, затем останавливается (код 3), пустые запросы повторяются при следующем запуске.
- Редкие сцены (пилот, ТЗ 1, слот 1 «растерянно выбирает подарок у витрины») могут не найтись и после донабора — тогда montage.py --fill-weak собирает черновик, а сцену стоит упростить в брифе.
- Видео Pinterest — 720×1280 с низким битрейтом; в 1080×1920 немного мягче оригинала.
- Видео в Pinterest загружены пользователями и не лицензированы как сток — для платной рекламы это риск по авторским правам.
- «Похожие» у хороших пинов — следующий шаг, после cookies (без входа id пинов скрыты).
