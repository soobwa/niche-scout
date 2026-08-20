#!/usr/bin/env bash
set -euo pipefail

NICHE_SCOUT_DIR="${NICHE_SCOUT_DIR:-/root/niche-scout}"
OPENCLAW_CONFIG="${OPENCLAW_CONFIG:-/root/.openclaw/openclaw.json}"
OPENCLAW_BRIDGE_ENV="${OPENCLAW_BRIDGE_ENV:-/opt/openclaw/bridge/tg-bridge.env}"
MODEL_ROUTING_STATE="${MODEL_ROUTING_STATE:-$NICHE_SCOUT_DIR/data/model-routing.json}"

if [[ ! -x "$NICHE_SCOUT_DIR/venv/bin/python" ]]; then
  echo "Niche Scout venv not found: $NICHE_SCOUT_DIR/venv" >&2
  exit 1
fi

if [[ -z "${ANTHROPIC_API_KEY:-}" && -z "${OPENAI_API_KEY:-}" && -f "$OPENCLAW_CONFIG" ]]; then
  eval "$("$NICHE_SCOUT_DIR/venv/bin/python" - "$OPENCLAW_CONFIG" "$MODEL_ROUTING_STATE" <<'PY'
import json
import shlex
import sys

cfg = json.load(open(sys.argv[1]))
env = cfg.get("env", {})
providers = cfg.get("models", {}).get("providers", {})
openrouter_key = providers.get("openrouter", {}).get("apiKey") or ""
nvidia_key = env.get("NVIDIA_API_KEY") or ""
openai_key = env.get("OPENAI_API_KEY") or ""
telegram_token = env.get("TELEGRAM_BOT_TOKEN") or ""
x_bearer_token = env.get("X_BEARER_TOKEN") or ""
producthunt_token = env.get("PRODUCTHUNT_TOKEN") or ""
trustmrr_api_url = env.get("TRUSTMRR_API_URL") or ""
trustmrr_token = env.get("TRUSTMRR_TOKEN") or ""
shopify_store = env.get("SHOPIFY_STORE_DOMAIN") or ""
shopify_token = env.get("SHOPIFY_ADMIN_ACCESS_TOKEN") or ""
try:
    route = (json.load(open(sys.argv[2])).get("route") or {})
except (OSError, ValueError):
    route = {}
primary = route.get("primary") or {}
fallbacks = route.get("fallbacks") or []
provider = primary.get("provider")
model = primary.get("model")
or_fallbacks = [
    item.get("model") for item in fallbacks
    if item.get("provider") == "openrouter" and item.get("model")
]

if provider == "nvidia" and model and nvidia_key:
    print("export LLM_PROVIDER=openai")
    print("export OPENAI_BASE_URL=https://integrate.api.nvidia.com/v1")
    print("export OPENAI_MODEL=" + shlex.quote(model))
    print("export OPENAI_API_KEY=" + shlex.quote(nvidia_key))
    if openrouter_key and or_fallbacks:
        print("export OPENAI_FALLBACK_BASE_URL=https://openrouter.ai/api/v1")
        print("export OPENAI_FALLBACK_MODEL=" + shlex.quote(or_fallbacks[0]))
        print("export OPENAI_FALLBACK_MODELS=" + shlex.quote(",".join(or_fallbacks)))
        print("export OPENAI_FALLBACK_API_KEY=" + shlex.quote(openrouter_key))
elif provider == "openrouter" and model and openrouter_key:
    print("export LLM_PROVIDER=openai")
    print("export OPENAI_BASE_URL=https://openrouter.ai/api/v1")
    print("export OPENAI_MODEL=" + shlex.quote(model))
    print("export OPENAI_API_KEY=" + shlex.quote(openrouter_key))
    if or_fallbacks:
        print("export OPENAI_FALLBACK_BASE_URL=https://openrouter.ai/api/v1")
        print("export OPENAI_FALLBACK_MODEL=" + shlex.quote(or_fallbacks[0]))
        print("export OPENAI_FALLBACK_MODELS=" + shlex.quote(",".join(or_fallbacks)))
        print("export OPENAI_FALLBACK_API_KEY=" + shlex.quote(openrouter_key))
elif nvidia_key:
    print("export LLM_PROVIDER=openai")
    print("export OPENAI_BASE_URL=https://integrate.api.nvidia.com/v1")
    print("export OPENAI_MODEL=meta/llama-3.3-70b-instruct")
    print("export OPENAI_API_KEY=" + shlex.quote(nvidia_key))
    if openrouter_key:
        print("export OPENAI_FALLBACK_BASE_URL=https://openrouter.ai/api/v1")
        print("export OPENAI_FALLBACK_MODEL=openrouter/free")
        print("export OPENAI_FALLBACK_MODELS=openrouter/free")
        print("export OPENAI_FALLBACK_API_KEY=" + shlex.quote(openrouter_key))
elif openrouter_key:
    print("export LLM_PROVIDER=openai")
    print("export OPENAI_BASE_URL=https://openrouter.ai/api/v1")
    print("export OPENAI_MODEL=openrouter/free")
    print("export OPENAI_API_KEY=" + shlex.quote(openrouter_key))
elif openai_key:
    print("export LLM_PROVIDER=openai")
    print("export OPENAI_API_KEY=" + shlex.quote(openai_key))
if telegram_token:
    print("export TELEGRAM_BOT_TOKEN=" + shlex.quote(telegram_token))
    print("export TELEGRAM_REPORT_CHAT_ID=${TELEGRAM_REPORT_CHAT_ID:-46699698}")
if x_bearer_token:
    print("export X_BEARER_TOKEN=" + shlex.quote(x_bearer_token))
if producthunt_token:
    print("export PRODUCTHUNT_TOKEN=" + shlex.quote(producthunt_token))
if trustmrr_api_url:
    print("export TRUSTMRR_API_URL=" + shlex.quote(trustmrr_api_url))
if trustmrr_token:
    print("export TRUSTMRR_TOKEN=" + shlex.quote(trustmrr_token))
if shopify_store:
    print("export SHOPIFY_STORE_DOMAIN=" + shlex.quote(shopify_store))
if shopify_token:
    print("export SHOPIFY_ADMIN_ACCESS_TOKEN=" + shlex.quote(shopify_token))
PY
  )"
fi

if [[ -z "${TELEGRAM_BOT_TOKEN:-}" && -f "$OPENCLAW_BRIDGE_ENV" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$OPENCLAW_BRIDGE_ENV"
  set +a
  if [[ -n "${MANAGER_BOT_TOKEN:-}" ]]; then
    export TELEGRAM_BOT_TOKEN="$MANAGER_BOT_TOKEN"
  fi
  if [[ -n "${MANAGER_CHAT_ID:-}" ]]; then
    export TELEGRAM_REPORT_CHAT_ID="${TELEGRAM_REPORT_CHAT_ID:-$MANAGER_CHAT_ID}"
  fi
fi

if [[ -z "${GITHUB_TOKEN:-}" ]] && command -v gh >/dev/null 2>&1; then
  GITHUB_TOKEN="$(gh auth token 2>/dev/null || true)"
  if [[ -n "$GITHUB_TOKEN" ]]; then
    export GITHUB_TOKEN
  fi
fi

cd "$NICHE_SCOUT_DIR"
