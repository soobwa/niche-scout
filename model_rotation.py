#!/usr/bin/env python3
"""Probe zero-cost model routes and atomically publish Niche Scout routing."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shlex
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiohttp


OPENROUTER_URL = "https://openrouter.ai/api/v1"
NVIDIA_URL = "https://integrate.api.nvidia.com/v1"
ROOT = Path(__file__).resolve().parent
DEFAULT_STATE = ROOT / "data/model-routing.json"
DEFAULT_ENV = ROOT / "data/model-routing.env"
OPENCLAW_CONFIG = Path(os.getenv("OPENCLAW_CONFIG", "/root/.openclaw/openclaw.json"))

# NVIDIA's catalog does not expose per-model prices. Restrict probes to the
# hosted Build/NIM endpoint and a reviewed allowlist; never use deployment APIs.
NVIDIA_ALLOWLIST = (
    "meta/llama-3.3-70b-instruct",
    "meta/llama-3.1-70b-instruct",
    "meta/llama-3.1-8b-instruct",
)
OPENROUTER_PREFER = (
    "nvidia/nemotron",
    "qwen",
    "openai/gpt-oss",
    "deepseek",
    "mistral",
    "llama",
    "gemma",
)


def load_credentials(path: Path = OPENCLAW_CONFIG) -> dict[str, str]:
    config = json.loads(path.read_text(encoding="utf-8"))
    env = config.get("env") or {}
    providers = (config.get("models") or {}).get("providers") or {}
    return {
        "nvidia": str(env.get("NVIDIA_API_KEY") or ""),
        "openrouter": str((providers.get("openrouter") or {}).get("apiKey") or ""),
    }


def is_zero_cost_openrouter(model: dict) -> bool:
    model_id = str(model.get("id") or "")
    pricing = model.get("pricing") or {}
    output = ((model.get("architecture") or {}).get("output_modalities") or ["text"])
    charge_keys = ("prompt", "completion", "request", "internal_reasoning")
    try:
        zero_price = all(float(pricing.get(key) or 0) == 0 for key in charge_keys)
    except (TypeError, ValueError):
        return False
    return model_id.endswith(":free") and zero_price and "text" in output


def rank_openrouter(models: list[dict], current: str = "", limit: int = 5) -> list[str]:
    free = [model for model in models if is_zero_cost_openrouter(model)]

    def score(model: dict) -> tuple:
        model_id = str(model.get("id") or "").lower()
        preference = next(
            (len(OPENROUTER_PREFER) - index for index, term in enumerate(OPENROUTER_PREFER) if term in model_id),
            0,
        )
        context = int(model.get("context_length") or 0)
        return (model_id == current, preference, min(context, 131072), int(model.get("created") or 0))

    ranked = sorted(free, key=score, reverse=True)
    selected = []
    groups = set()
    for model in ranked:
        model_id = str(model["id"])
        group = next((term for term in OPENROUTER_PREFER if term in model_id.lower()), model_id.split("/", 1)[0])
        if group in groups and len(ranked) > limit:
            continue
        groups.add(group)
        selected.append(model_id)
        if len(selected) >= limit:
            break
    return selected


async def fetch_openrouter_models(session: aiohttp.ClientSession, key: str) -> list[dict]:
    async with session.get(
        f"{OPENROUTER_URL}/models?output_modalities=text",
        headers={"Authorization": f"Bearer {key}"},
    ) as response:
        body = await response.text()
        if response.status >= 400:
            raise RuntimeError(f"OpenRouter catalog HTTP {response.status}: {body[:160]}")
        return (json.loads(body).get("data") or [])


async def probe(
    session: aiohttp.ClientSession,
    *, provider: str, base_url: str, key: str, model: str, timeout: int = 25,
) -> dict[str, Any]:
    started = time.monotonic()
    expected = [
        {"index": index, "category": category, "relevance": relevance}
        for index, (category, relevance) in enumerate((
            ("Pain", 9), ("Need", 8), ("Objection", 7), ("Fear", 8),
            ("Pain", 6), ("Need", 9), ("Objection", 5), ("Fear", 7),
            ("Pain", 8), ("Need", 6),
        ))
    ]
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "Return valid JSON only, without markdown."},
            {"role": "user", "content": "Return exactly this JSON array: " + json.dumps(expected)},
        ],
        "temperature": 0,
        "max_tokens": 500,
    }
    if provider == "openrouter":
        payload["reasoning"] = {"effort": "minimal", "exclude": True}
    try:
        async with session.post(
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json=payload,
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as response:
            raw = await response.text()
            if response.status >= 400:
                raise RuntimeError(f"HTTP {response.status}: {raw[:180]}")
            content = json.loads(raw).get("choices", [{}])[0].get("message", {}).get("content")
            parsed = json.loads(str(content).strip().removeprefix("```json").removesuffix("```").strip())
            if (
                not isinstance(parsed, list)
                or [item.get("index") for item in parsed] != list(range(len(expected)))
                or any(item.get("category") not in {"Pain", "Need", "Objection", "Fear"} for item in parsed)
            ):
                raise ValueError("JSON contract failed")
        return {
            "provider": provider, "model": model, "ok": True,
            "latency_ms": round((time.monotonic() - started) * 1000), "error": "",
        }
    except Exception as exc:
        message = str(exc).strip() or type(exc).__name__
        return {
            "provider": provider, "model": model, "ok": False,
            "latency_ms": round((time.monotonic() - started) * 1000),
            "error": message[:240],
        }


def choose_route(results: list[dict], previous: dict) -> dict | None:
    working_nvidia = [row for row in results if row["provider"] == "nvidia" and row["ok"]]
    working_openrouter = [row for row in results if row["provider"] == "openrouter" and row["ok"]]
    # Probe order is quality order. Latency is recorded for diagnostics but a
    # small model must not displace a healthy stronger model merely by speed.
    if working_nvidia:
        primary = working_nvidia[0]
        fallbacks = working_openrouter[:3]
    elif working_openrouter:
        primary = working_openrouter[0]
        fallbacks = working_openrouter[1:4]
    else:
        return None
    return {
        "primary": {"provider": primary["provider"], "model": primary["model"]},
        "fallbacks": [
            {"provider": row["provider"], "model": row["model"]}
            for row in fallbacks
        ],
        "previous_primary": (previous.get("route") or {}).get("primary"),
    }


def apply_primary_hysteresis(
    proposed: dict | None, results: list[dict], previous: dict, failures_required: int = 2
) -> tuple[dict | None, int]:
    """Keep a failed primary for one check to avoid rotation on transient outages."""
    previous_route = previous.get("route") or {}
    previous_primary = previous_route.get("primary") or {}
    if not previous_primary or not proposed:
        return proposed, 0
    current_result = next((
        row for row in results
        if row.get("provider") == previous_primary.get("provider")
        and row.get("model") == previous_primary.get("model")
    ), None)
    if current_result and current_result.get("ok"):
        return proposed, 0
    if not current_result:
        return proposed, int(previous.get("primary_failure_streak") or 0)
    streak = int(previous.get("primary_failure_streak") or 0) + 1
    if proposed.get("primary") != previous_primary and streak < failures_required:
        retained = dict(previous_route)
        retained["previous_primary"] = previous_primary
        return retained, streak
    return proposed, streak


def write_outputs(state_path: Path, env_path: Path, payload: dict) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_tmp = state_path.with_suffix(".tmp")
    state_tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    state_tmp.replace(state_path)

    route = payload["route"]
    primary = route["primary"]
    fallbacks = route.get("fallbacks") or []
    base = NVIDIA_URL if primary["provider"] == "nvidia" else OPENROUTER_URL
    key_var = "NVIDIA_API_KEY" if primary["provider"] == "nvidia" else "OPENROUTER_API_KEY"
    fallback_models = [item["model"] for item in fallbacks if item["provider"] == "openrouter"]
    lines = [
        "# Generated by model_rotation.py; contains no credentials.",
        f"export NICHE_SCOUT_PRIMARY_PROVIDER={shlex.quote(primary['provider'])}",
        f"export OPENAI_BASE_URL={shlex.quote(base)}",
        f"export OPENAI_MODEL={shlex.quote(primary['model'])}",
        f"export NICHE_SCOUT_PRIMARY_KEY_VAR={key_var}",
    ]
    if fallback_models:
        lines.extend([
            f"export OPENAI_FALLBACK_BASE_URL={shlex.quote(OPENROUTER_URL)}",
            f"export OPENAI_FALLBACK_MODEL={shlex.quote(fallback_models[0])}",
            f"export OPENAI_FALLBACK_MODELS={shlex.quote(','.join(fallback_models))}",
        ])
    env_tmp = env_path.with_suffix(".tmp")
    env_tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    env_tmp.replace(env_path)


async def run(args: argparse.Namespace) -> int:
    previous = {}
    if args.state.exists():
        try:
            previous = json.loads(args.state.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {}
    credentials = load_credentials(args.openclaw_config)
    results = []
    async with aiohttp.ClientSession() as session:
        if credentials["nvidia"]:
            for model in NVIDIA_ALLOWLIST:
                results.append(await probe(
                    session, provider="nvidia", base_url=NVIDIA_URL,
                    key=credentials["nvidia"], model=model, timeout=args.timeout,
                ))
        if credentials["openrouter"]:
            try:
                catalog = await fetch_openrouter_models(session, credentials["openrouter"])
                current = str(((previous.get("route") or {}).get("primary") or {}).get("model") or "")
                specific_limit = max(1, args.openrouter_probes - 1)
                candidates = rank_openrouter(catalog, current=current, limit=specific_limit)
                candidates.append("openrouter/free")
                for model in candidates:
                    results.append(await probe(
                        session, provider="openrouter", base_url=OPENROUTER_URL,
                        key=credentials["openrouter"], model=model, timeout=args.timeout,
                    ))
            except Exception as exc:
                results.append({"provider": "openrouter", "model": "catalog", "ok": False, "latency_ms": 0, "error": str(exc)[:240]})

    proposed = choose_route(results, previous)
    route, failure_streak = apply_primary_hysteresis(proposed, results, previous)
    old_route = previous.get("route")
    payload = {
        "checked_at": datetime.now(UTC).isoformat(),
        "route": route or previous.get("route"),
        "rotation_applied": bool(route and route.get("primary") != (old_route or {}).get("primary")),
        "primary_failure_streak": failure_streak,
        "results": results,
    }
    if not payload["route"]:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 2
    if not args.dry_run:
        write_outputs(args.state, args.env_file, payload)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if route else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV)
    parser.add_argument("--openclaw-config", type=Path, default=OPENCLAW_CONFIG)
    parser.add_argument("--timeout", type=int, default=25)
    parser.add_argument("--openrouter-probes", type=int, default=4)
    parser.add_argument("--dry-run", action="store_true")
    return asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
