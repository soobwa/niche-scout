"""Rust crates adoption and maintenance signals from crates.io's public API."""

from __future__ import annotations

import math
from datetime import UTC, datetime

import aiohttp

from config import MAX_POSTS_PER_SOURCE

API = "https://crates.io/api/v1/crates"


def _stale_days(value: str | None) -> int:
    try:
        parsed = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
        return max(0, (datetime.now(UTC) - parsed.astimezone(UTC)).days)
    except ValueError:
        return 9999


async def collect(topic: str) -> list[dict]:
    headers = {"User-Agent": "NicheScout/1.0 (product research; contact via repository)"}
    params = {"q": topic, "sort": "downloads", "per_page": 50, "page": 1}
    async with aiohttp.ClientSession(headers=headers) as session:
        async with session.get(API, params=params, timeout=20) as response:
            if response.status != 200:
                return []
            rows = (await response.json()).get("crates") or []
    results = []
    for item in rows:
        downloads = int(item.get("downloads") or 0)
        recent = int(item.get("recent_downloads") or 0)
        stale_days = _stale_days(item.get("updated_at"))
        if (downloads < 10_000 and recent < 1_000) or stale_days < 365:
            continue
        name = item.get("id") or item.get("name") or ""
        results.append({
            "source": "cratesio", "external_id": f"crate_{name}",
            "title": f"[Undermaintained crate] {name} · {recent:,} recent downloads",
            "body": (
                f"{item.get('description') or ''} | Total downloads: {downloads} | "
                f"Recent downloads: {recent} | Updated: {item.get('updated_at') or 'unknown'} | "
                f"Stale days: {stale_days} | Repository: {item.get('repository') or 'unknown'}"
            ),
            "url": f"https://crates.io/crates/{name}",
            "score": min(100, round(math.log10(max(1, recent)) * 18 + (15 if stale_days >= 365 else 0))),
        })
    return sorted(results, key=lambda item: item["score"], reverse=True)[:MAX_POSTS_PER_SOURCE]
