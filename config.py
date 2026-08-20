import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# Telegram
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_REPORT_CHAT_ID = os.getenv("TELEGRAM_REPORT_CHAT_ID", "")
ALLOWED_USER_IDS = [
    int(x) for x in os.getenv("ALLOWED_USER_IDS", "").split(",") if x.strip()
]

# Anthropic
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-opus-4-6")

# OpenAI-compatible LLM endpoint. This lets the tool run inside OpenClaw with
# OpenAI, OpenRouter, NVIDIA NIM, Ollama, or any compatible gateway.
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", os.getenv("LLM_MODEL", "gpt-4.1-mini"))
OPENAI_FALLBACK_API_KEY = os.getenv("OPENAI_FALLBACK_API_KEY", "")
OPENAI_FALLBACK_BASE_URL = os.getenv("OPENAI_FALLBACK_BASE_URL", "").rstrip("/")
OPENAI_FALLBACK_MODEL = os.getenv("OPENAI_FALLBACK_MODEL", "")
OPENAI_FALLBACK_MODELS = [
    model.strip()
    for model in os.getenv("OPENAI_FALLBACK_MODELS", OPENAI_FALLBACK_MODEL).split(",")
    if model.strip()
]
LLM_REQUEST_TIMEOUT_SECONDS = int(os.getenv("LLM_REQUEST_TIMEOUT_SECONDS", "40"))
LLM_MAX_ATTEMPTS = max(1, int(os.getenv("LLM_MAX_ATTEMPTS", "1")))

# auto | anthropic | openai
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "auto").lower()

# Reddit access must be explicitly approved under Reddit's current policy.
REDDIT_CLIENT_ID = os.getenv("REDDIT_CLIENT_ID", "")
REDDIT_CLIENT_SECRET = os.getenv("REDDIT_CLIENT_SECRET", "")
REDDIT_USER_AGENT = os.getenv(
    "REDDIT_USER_AGENT",
    "linux:niche-scout:v1.0 (by /u/soobwa; contact eeweb.ru@gmail.com)",
)
REDDIT_ACCESS_APPROVED = os.getenv("REDDIT_ACCESS_APPROVED", "").lower() in {"1", "true", "yes"}
REDDIT_SUBREDDITS = [
    value.strip() for value in os.getenv("REDDIT_SUBREDDITS", "").split(",") if value.strip()
]
REDDIT_RETENTION_DAYS = max(1, min(30, int(os.getenv("REDDIT_RETENTION_DAYS", "30"))))

# GitHub (optional — raises rate limit from 60 to 5000 req/hr)
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")

# Startup/product discovery sources
X_BEARER_TOKEN = os.getenv("X_BEARER_TOKEN", "")
PRODUCTHUNT_TOKEN = os.getenv("PRODUCTHUNT_TOKEN", "")
TRUSTMRR_API_URL = os.getenv("TRUSTMRR_API_URL", "")
TRUSTMRR_TOKEN = os.getenv("TRUSTMRR_TOKEN", "")

# Database
PROJECT_ROOT = Path(__file__).resolve().parent
DB_PATH = os.getenv("DB_PATH", str(PROJECT_ROOT / "data" / "niche_scout.db"))

# Scout settings
MAX_POSTS_PER_SOURCE = int(os.getenv("MAX_POSTS_PER_SOURCE", "150"))
COLLECTOR_TIMEOUT_SECONDS = int(os.getenv("COLLECTOR_TIMEOUT_SECONDS", "45"))
MIN_SCORE_THRESHOLD = int(os.getenv("MIN_SCORE_THRESHOLD", "5"))  # min upvotes/points
MIN_GITHUB_OPEN_ISSUES = int(os.getenv("MIN_GITHUB_OPEN_ISSUES", "10"))
OUTPUT_LANGUAGE = os.getenv("OUTPUT_LANGUAGE", "ru").lower()
DEFAULT_SOURCES = [
    s.strip()
    for s in os.getenv("NICHE_SCOUT_SOURCES", "appstore,hackernews,github,github_discussions,gitlab,npm,cratesio,devto,stackoverflow").split(",")
    if s.strip()
]
