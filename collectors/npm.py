"""npm packages with measurable adoption and maintenance signals."""

from __future__ import annotations

import asyncio
import math
from datetime import UTC, datetime
from urllib.parse import quote

import aiohttp

from config import MAX_POSTS_PER_SOURCE

SEARCH_API = "https://registry.npmjs.org/-/v1/search"
DOWNLOAD_API = "https://api.npmjs.org/downloads/point/last-month"


def _stale_days(value: str | None) -> int:
    try:
        parsed = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
        return max(0, (datetime.now(UTC) - parsed.astimezone(UTC)).days)
    except ValueError:
        return 9999


async def _downloads(session: aiohttp.ClientSession, name: str) -> int:
    async with session.get(f"{DOWNLOAD_API}/{quote(name, safe='@')}", timeout=15) as response:
        if response.status != 200:
            return 0
        return int((await response.json()).get("downloads") or 0)


async def collect(topic: str) -> list[dict]:
    async with aiohttp.ClientSession(headers={"User-Agent": "NicheScout/1.0"}) as session:
        async with session.get(SEARCH_API, params={"text": topic, "size": 30}, timeout=20) as response:
            if response.status != 200:
                return []
            objects = (await response.json()).get("objects") or []
        counts = await asyncio.gather(*(_downloads(session, row["package"]["name"]) for row in objects))
    results = []
    for row, downloads in zip(objects, counts):
        package = row.get("package") or {}
        name = package.get("name") or ""
        stale_days = _stale_days(package.get("date"))
        popularity = float((row.get("score") or {}).get("detail", {}).get("popularity") or 0)
        if downloads < 1000 or stale_days < 365:
            continue
        results.append({
            "source": "npm", "external_id": f"npm_{name}",
            "title": f"[Undermaintained npm] {name} · {downloads:,} downloads/month",
            "body": (
                f"{package.get('description') or ''} | Version: {package.get('version') or '?'} | "
                f"Monthly downloads: {downloads} | Last release: {package.get('date') or 'unknown'} | "
                f"Stale days: {stale_days} | Popularity: {popularity:.2f}"
            ),
            "url": (package.get("links") or {}).get("npm") or f"https://www.npmjs.com/package/{name}",
            "score": min(100, round(math.log10(max(1, downloads)) * 16 + (15 if stale_days >= 365 else 0))),
        })
    return sorted(results, key=lambda item: item["score"], reverse=True)[:MAX_POSTS_PER_SOURCE]
