# Niche Scout — Agent Reference

## What this project does

Niche Scout is a market research tool that automatically finds undervalued product opportunities.
It uses public APIs such as Hacker News, GitHub, GitLab, npm, crates.io, App Store,
Dev.to, and Stack Overflow, then classifies user complaints and requests using an LLM,
then synthesizes structured product briefs — what to build, improve, revive, or undercut.

Reddit is disabled by default. It requires explicit written approval, OAuth credentials,
and a fixed subreddit allowlist. Reddit content is classified locally and never sent to an LLM.

The output is delivered through a Telegram bot with 4 commands:
- `/scan <topic>` — full pipeline: collect → classify → synthesize ideas
- `/ideas` — list generated opportunities sorted by score
- `/detail <id>` — full breakdown of one idea
- `/sources <topic>` — raw posts that drove the analysis

---

## File map

```
niche-scout/
├── CLAUDE.md              ← you are here
├── README.md              ← setup and deploy instructions
├── .env.example           ← copy to .env and fill in keys
├── requirements.txt       ← pip dependencies
│
├── config.py              ← reads all env vars, single source of truth
├── database.py            ← SQLite async layer (aiosqlite); tables: raw_posts, ideas
├── analyzer.py            ← Claude API: classify posts + synthesize product ideas
├── bot.py                 ← Telegram bot entry point (python-telegram-bot v20)
│
└── collectors/
    ├── __init__.py
    ├── reddit.py          ← approved OAuth/PRAW access only; no RSS fallback
    ├── hackernews.py      ← Algolia HN API, no auth required
    └── github.py          ← GitHub REST API: abandoned repos + feature-request issues
```

---

## Data flow

```
/scan teleprompter
       │
       ▼
collectors/ (parallel)
  approved collectors → list of {source, external_id, title, body, url, score}
  hackernews.py→ same format
  github.py    → same format (abandoned repos flagged as [Abandoned OSS])
       │
       ▼
analyzer.run_analysis(topic, all_posts)
  Step 1: classify each post → Pain | Fear | Need | Objection  (Claude, batches of 20)
  Step 2: save classified posts to raw_posts table in SQLite
  Step 3: build digest of top posts per category
  Step 4: generate 3 product ideas in parallel (Claude, different focus per call)
  Step 5: save ideas to ideas table
       │
       ▼
bot.py sends formatted results to Telegram
```

---

## Database schema

**raw_posts** — every collected post, deduplicated by (source, external_id)
```
id, source, external_id, topic, title, body, url, score, category, created_at
```

**ideas** — generated product opportunity briefs
```
id, topic, title, type, summary, pain_points (JSON), opportunity,
competitors (JSON), two_percent_edge, sources_count, score, created_at
```

Opportunity types:
- `revive_oss` — abandoned OSS project with live demand
- `improve_paid` — overpriced/hated paid tool to undercut
- `new_niche` — gap with no modern solution
- `free_alternative` — paid tool to replace with open-source

---

## Integration with hermes / openclaw

This project is designed to run standalone, but can be called from hermes or openclaw as a research step:

**Option A — shell call from hermes:**
```bash
cd /path/to/niche-scout
source venv/bin/activate
python -c "
import asyncio
from collectors import appstore, hackernews, github
from analyzer import run_analysis

async def main():
    topic = 'YOUR_TOPIC'
    posts = []
    for coro in [appstore.collect(topic), hackernews.collect(topic), github.collect(topic)]:
        posts.extend(await coro)
    ids = await run_analysis(topic, posts)
    print('idea_ids:', ids)

asyncio.run(main())
"
```

**Option B — query the database directly:**
```bash
sqlite3 data/niche_scout.db \
  "SELECT id, title, type, score, summary FROM ideas ORDER BY score DESC LIMIT 5;"
```

**Option C — trigger via Telegram bot:**
Send `/scan <topic>` to the bot. Results appear in chat within ~2 minutes.

---

## Environment variables (.env)

| Variable | Required | Description |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | ✅ | From @BotFather |
| `ANTHROPIC_API_KEY` | ✅ | Same key as Claude CLI |
| `ALLOWED_USER_IDS` | ✅ | Comma-separated Telegram user IDs |
| `REDDIT_ACCESS_APPROVED` | ⬜ | Must remain false until written approval |
| `REDDIT_CLIENT_ID` | ⬜ | Approved OAuth application only |
| `REDDIT_CLIENT_SECRET` | ⬜ | Approved OAuth application only |
| `REDDIT_SUBREDDITS` | ⬜ | Exact Reddit-approved community allowlist |
| `GITHUB_TOKEN` | ⬜ | 5000 req/hr vs 60 without |
| `CLAUDE_MODEL` | ⬜ | Default: `claude-opus-4-6` |
| `MAX_POSTS_PER_SOURCE` | ⬜ | Default: 150 |
| `MIN_SCORE_THRESHOLD` | ⬜ | Default: 5 (min upvotes to include) |

---

## Adding a new data source

1. Create `collectors/mysource.py` with one async function:

```python
async def collect(topic: str) -> list[dict]:
    return [{
        "source": "mysource",       # unique source name
        "external_id": "uniq_123",  # prevents duplicates in DB
        "title": "...",
        "body": "...",              # keep under 1000 chars
        "url": "https://...",
        "score": 42,                # upvotes / stars / reactions
    }]
```

2. Import and add to `bot.py` in `cmd_scan`:
```python
from collectors import mysource
# in cmd_scan:
my_posts = await mysource.collect(topic)
all_posts = appstore_posts + hn_posts + gh_posts + my_posts
```

Potential sources to add:
- **IndieHackers** — product discussions (`indiehackers.com/api/...`)
- **Product Hunt** — GraphQL API, old products with engagement
- **Stack Overflow** — "is there a library for X" questions (Stack Exchange API)
- **Dev.to** — articles tagged with tool names
- **Twitter/X** — needs paid API, skip for now

---

## Running and managing the bot

```bash
# Start
cd ~/projects/niche-scout
source venv/bin/activate
python bot.py

# As a background service (after systemd setup per README)
sudo systemctl start niche-scout
sudo systemctl status niche-scout
sudo journalctl -u niche-scout -f   # live logs
```

---

## Common tasks for the agent

**"Scan a new niche"**
→ No code needed. Send `/scan <topic>` to the bot.

**"Show me what was found for topic X"**
```bash
sqlite3 data/niche_scout.db \
  "SELECT id, title, score, two_percent_edge FROM ideas WHERE topic='X';"
```

**"Add Product Hunt as a source"**
→ Create `collectors/producthunt.py`, implement `collect(topic)`, import in `bot.py`.

**"Change the Claude model used for analysis"**
→ Set `CLAUDE_MODEL=claude-sonnet-4-6` in `.env` for faster/cheaper runs.

**"Integrate results into paperclip context"**
→ Query `data/niche_scout.db` ideas table and pass the JSON to paperclip as context input.

**"Run analysis without the bot"**
→ Use Option A shell call above. Results go to DB, readable via sqlite3.

---

## Key design decisions

- **No external queue / broker** — asyncio is enough at this scale; each `/scan` runs in ~90 seconds
- **SQLite over Postgres** — single-file, zero maintenance, sufficient for research tool
- **3 ideas per scan** — Claude generates them in parallel with different focus instructions to maximize variety
- **Batch classification of 20** — avoids rate limits while keeping analysis fast
- **RSS fallback for Reddit** — works without any credentials; PRAW adds upvote scores
