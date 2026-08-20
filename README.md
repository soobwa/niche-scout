# Niche Scout

Open-source, operator-run product opportunity research from public APIs.

**Reddit access is disabled by default and is not currently approved.** It may
only be enabled after explicit written approval with a fixed subreddit scope.
See [Reddit Data Use](docs/REDDIT_DATA_USE.md) and [Privacy Policy](PRIVACY.md).

Telegram-бот для поиска недооценённых продуктовых ниш.
Собирает данные из App Store, Hacker News, GitHub, GitLab, npm, crates.io,
Dev.to и Stack Overflow. Reddit подключается только после письменного одобрения,
классифицирует их через LLM
и генерирует конкретные идеи — что возродить, улучшить или построить с нуля.

---

## Команды

| Команда | Описание |
|---|---|
| `/scan <topic>` | Запустить полный анализ ниши |
| `/radar <topic>` | Лёгкий мониторинг без полного синтеза |
| `/watch <topic>` | Добавить тему в ежедневный мониторинг |
| `/unwatch <topic>` | Отключить тему из мониторинга |
| `/watchlist` | Показать активные темы мониторинга |
| `/trends` | Последние radar/daily запуски |
| `/ideas` | Последние найденные возможности |
| `/detail <id>` | Подробный разбор идеи |
| `/sources <topic>` | Исходные посты, по которым строился анализ |

**Примеры:**
```text
/scan teleprompter app
/radar teleprompter --sources github,stackoverflow,appstore
/watch teleprompter --sources github,github_discussions,stackoverflow,hackernews,appstore --priority 8
```

---

## Установка на сервере

### 1. Клонируй/скопируй проект
```bash
cd ~/projects
# если через git:
# git clone ... niche-scout
# или просто скопируй папку
cd niche-scout
```

### 2. Создай виртуальное окружение и установи зависимости
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 3. Настрой переменные окружения
```bash
cp .env.example .env
nano .env   # или vim .env
```

Обязательно заполни:
- `TELEGRAM_BOT_TOKEN` — получить у @BotFather
- `ANTHROPIC_API_KEY` — тот же ключ что в Claude CLI (`cat ~/.claude` или `env | grep ANTHROPIC`)
- `ALLOWED_USER_IDS` — твой Telegram ID (узнать: @userinfobot)

Опционально (рекомендуется для лучших результатов):
- `REDDIT_ACCESS_APPROVED=true` + Reddit credentials — только после письменного одобрения Reddit Data API для этого use case
- `GITHUB_TOKEN` — github.com/settings/tokens (только public repo scope)
- `APPSTORE_COUNTRY` — страна App Store для отзывов, по умолчанию `us`

### 4. Запуск

**Быстрый тест:**
```bash
source venv/bin/activate
python bot.py
```

**Фоновый процесс (systemd):**
```bash
sudo nano /etc/systemd/system/niche-scout.service
```

```ini
[Unit]
Description=Niche Scout Telegram Bot
After=network.target

[Service]
User=YOUR_USER
WorkingDirectory=/home/YOUR_USER/projects/niche-scout
ExecStart=/home/YOUR_USER/projects/niche-scout/venv/bin/python bot.py
Restart=always
RestartSec=10
EnvironmentFile=/home/YOUR_USER/projects/niche-scout/.env

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable niche-scout
sudo systemctl start niche-scout
sudo systemctl status niche-scout
```

---

## Архитектура

```
collectors/
  reddit.py      — PRAW только после одобрения Reddit Data API
  gitlab.py      — заброшенные публичные проекты и открытые issues GitLab
  npm.py         — популярные npm-пакеты без свежих релизов
  cratesio.py    — востребованные, но давно не обновлявшиеся Rust crates
  appstore.py    — App Store поиск конкурентов + 1-3 star reviews
  hackernews.py  — Algolia HN API (бесплатно, без ключей)
  github.py      — GitHub REST API (заброшенные репо + feature requests)
  github_discussions.py — GitHub Discussions по релевантным репозиториям
  devto.py       — DEV API для developer-facing ниш
  stackoverflow.py — Stack Exchange API для API/integration/library gaps

analyzer.py      — LLM: классификация + последовательный синтез идей, evidence guardrails, детерминированный скоринг
radar.py         — лёгкий ежедневный мониторинг watchlist без полного синтеза
database.py      — SQLite: хранение постов, идей, watchlist и trend-runs
bot.py           — Telegram bot
niche_scout_cli.py — CLI для Paperclip/OpenClaw
config.py        — env-переменные
```

### Ежедневный radar и кандидаты

`daily` по умолчанию делает только лёгкий мониторинг watchlist: собирает новые
сигналы, классифицирует их и пишет историю в `trend_runs`. При подтверждённом
сигнале создаётся кандидат, который требует явного решения пользователя:

```bash
python niche_scout_cli.py --format md candidates --status pending
python niche_scout_cli.py --format md approve 12
python niche_scout_cli.py --format md evaluate 12
python niche_scout_cli.py --format md document 12
python niche_scout_cli.py --format md outcome 12 --result validated --interviews 5
python niche_scout_cli.py --format md trends --limit 20
python niche_scout_cli.py --format md health
```

Плановая отправка в Telegram происходит только для нового кандидата. Обычный
мониторинг и ошибки LLM сохраняются локально. Обновление внешних источников
запускается явно через `document <id> --refresh`.

`evaluate` выставляет `GO`, `ALPHA_GO`, `HOLD` или `REJECT` и формирует checklist.
`ALPHA_GO` разрешает узкий технический прототип без доказанной монетизации.
Полный PRD создаётся отдельной командой `document` после `GO` или `ALPHA_GO`. Кандидаты
строятся по конкретным problem-clusters, имеют прозрачный evidence score,
агрегаты новизны за 7/30 дней и отдельные оценки боли, спроса, переключения,
готовности платить и реализуемости.

### Типы находимых возможностей

| Тип | Описание |
|---|---|
| 🔄 `revive_oss` | Заброшенный open-source проект с живым спросом |
| 💰 `improve_paid` | Платный продукт, который можно сделать лучше/дешевле |
| 🌱 `new_niche` | Ниша без актуального решения |
| 🆓 `free_alternative` | Платный инструмент, который можно заменить бесплатным |

---

## Добавление новых источников

Создай `collectors/mynewsource.py` с функцией:

```python
async def collect(topic: str) -> list[dict]:
    # возвращает список постов в формате:
    return [{
        "source": "mysource",
        "external_id": "unique_id",
        "title": "...",
        "body": "...",
        "url": "...",
        "score": 42,
    }]
```

Затем добавь его в `niche_scout_cli.py` в `COLLECTORS` и, если нужно, в `bot.py`.

---

## Данные

SQLite база хранится в `data/niche_scout.db`. Можно открыть через:
```bash
sqlite3 data/niche_scout.db
.tables
SELECT * FROM ideas ORDER BY score DESC LIMIT 5;
```
