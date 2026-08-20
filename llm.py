"""
LLM adapter for Niche Scout.

Supports Anthropic Messages API and OpenAI-compatible chat completions.
OpenAI-compatible mode is the platform-friendly default for OpenClaw because
the same code can point to OpenAI, OpenRouter, NVIDIA NIM, Ollama, or a local
gateway by changing environment variables.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import aiohttp

from config import (
    ANTHROPIC_API_KEY,
    CLAUDE_MODEL,
    LLM_PROVIDER,
    LLM_MAX_ATTEMPTS,
    LLM_REQUEST_TIMEOUT_SECONDS,
    OPENAI_API_KEY,
    OPENAI_BASE_URL,
    OPENAI_FALLBACK_API_KEY,
    OPENAI_FALLBACK_BASE_URL,
    OPENAI_FALLBACK_MODELS,
    OPENAI_MODEL,
)


class LLMConfigError(RuntimeError):
    pass


CALL_STATS = {
    "primary_ok": 0,
    "primary_failed": 0,
    "fallback_ok": 0,
    "fallback_failed": 0,
    "last_provider": "",
    "last_model": "",
    "last_error": "",
    "primary_last_error": "",
    "fallback_last_error": "",
}


def reset_stats() -> None:
    for key in CALL_STATS:
        CALL_STATS[key] = 0 if key.endswith(("ok", "failed")) else ""


def get_stats() -> dict:
    return dict(CALL_STATS)


def provider_name() -> str:
    if LLM_PROVIDER in {"anthropic", "openai"}:
        return LLM_PROVIDER
    if ANTHROPIC_API_KEY:
        return "anthropic"
    if OPENAI_API_KEY:
        return "openai"
    raise LLMConfigError(
        "No LLM credentials configured. Set ANTHROPIC_API_KEY or OPENAI_API_KEY."
    )


async def complete_text(
    *,
    system: str,
    user: str,
    max_tokens: int = 1000,
    temperature: float = 0.2,
) -> str:
    provider = provider_name()
    if provider == "anthropic":
        try:
            from anthropic import AsyncAnthropic
        except ImportError as exc:
            raise LLMConfigError("anthropic package is not installed") from exc

        client = AsyncAnthropic(api_key=ANTHROPIC_API_KEY)
        msg = await client.messages.create(
            model=CLAUDE_MODEL,
            max_tokens=max_tokens,
            temperature=temperature,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        return msg.content[0].text.strip()

    if not OPENAI_API_KEY:
        raise LLMConfigError("OPENAI_API_KEY is required for OpenAI-compatible mode")

    try:
        text = await _complete_openai_compatible(
            api_key=OPENAI_API_KEY,
            base_url=OPENAI_BASE_URL,
            model=OPENAI_MODEL,
            system=system,
            user=user,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        CALL_STATS["primary_ok"] += 1
        CALL_STATS["last_provider"] = "openai-compatible-primary"
        CALL_STATS["last_model"] = OPENAI_MODEL
        CALL_STATS["last_error"] = ""
        CALL_STATS["primary_last_error"] = ""
        return text
    except Exception as exc:
        CALL_STATS["primary_failed"] += 1
        CALL_STATS["last_error"] = str(exc)[:240]
        CALL_STATS["primary_last_error"] = str(exc)[:240]
        if not (OPENAI_FALLBACK_API_KEY and OPENAI_FALLBACK_BASE_URL and OPENAI_FALLBACK_MODELS):
            raise

    last_exc = None
    for fallback_model in OPENAI_FALLBACK_MODELS:
        try:
            text = await _complete_openai_compatible(
                api_key=OPENAI_FALLBACK_API_KEY,
                base_url=OPENAI_FALLBACK_BASE_URL,
                model=fallback_model,
                system=system,
                user=user,
                max_tokens=max_tokens,
                temperature=temperature,
            )
            CALL_STATS["fallback_ok"] += 1
            CALL_STATS["last_provider"] = "openai-compatible-fallback"
            CALL_STATS["last_model"] = fallback_model
            CALL_STATS["fallback_last_error"] = ""
            return text
        except Exception as exc:
            last_exc = exc
            CALL_STATS["fallback_failed"] += 1
            CALL_STATS["last_error"] = str(exc)[:240]
            CALL_STATS["fallback_last_error"] = str(exc)[:240]
    if last_exc:
        raise last_exc
    raise RuntimeError("No fallback models configured")


async def _complete_openai_compatible(
    *,
    api_key: str,
    base_url: str,
    model: str,
    system: str,
    user: str,
    max_tokens: int,
    temperature: float,
) -> str:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if "openrouter.ai" in base_url:
        if model != "openrouter/free" and not model.endswith(":free"):
            raise LLMConfigError(f"Paid OpenRouter model is not allowed: {model}")
        payload["reasoning"] = {"effort": "minimal", "exclude": True}
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    retryable = {429, 500, 502, 503, 504}
    async with aiohttp.ClientSession() as session:
        for attempt in range(LLM_MAX_ATTEMPTS):
            async with session.post(
                f"{base_url}/chat/completions",
                headers=headers,
                json=payload,
                timeout=aiohttp.ClientTimeout(total=LLM_REQUEST_TIMEOUT_SECONDS),
            ) as resp:
                text = await resp.text()
                if resp.status < 400:
                    data = json.loads(text)
                    content = data.get("choices", [{}])[0].get("message", {}).get("content")
                    if not isinstance(content, str) or not content.strip():
                        raise RuntimeError("LLM returned empty content")
                    return content.strip()
                if resp.status not in retryable or attempt == LLM_MAX_ATTEMPTS - 1:
                    raise RuntimeError(f"LLM request failed: HTTP {resp.status}: {text[:500]}")
                retry_after = resp.headers.get("Retry-After")
                try:
                    delay = min(8.0, float(retry_after)) if retry_after else 1.5 * (attempt + 1)
                except ValueError:
                    delay = 1.5 * (attempt + 1)
            await asyncio.sleep(delay)
    raise RuntimeError("LLM request failed after retries")


def parse_json(raw: str) -> Any:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("LLM returned empty JSON content")
    cleaned = raw.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        try:
            # Some OpenAI-compatible free models emit literal newlines inside
            # JSON strings. Python can safely decode those in non-strict mode.
            return json.loads(cleaned, strict=False)
        except json.JSONDecodeError:
            pass

    # Be tolerant of short prefaces or trailing notes from weaker models.
    obj_match = re.search(r"(\{.*\})", cleaned, flags=re.S)
    arr_match = re.search(r"(\[.*\])", cleaned, flags=re.S)
    matches = [m for m in (obj_match, arr_match) if m]
    if not matches:
        raise
    matches.sort(key=lambda m: m.start())
    return json.loads(matches[0].group(1), strict=False)


async def complete_json(**kwargs: Any) -> Any:
    raw = await complete_text(**kwargs)
    return parse_json(raw)
