#!/usr/bin/env python3
"""Live, read-only smoke checks for Niche Scout external integrations."""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import aiohttp

from collectors import appstore, github, hackernews, producthunt, reddit, stackoverflow


CHECKS = {
    "reddit": reddit.collect,
    "hackernews": hackernews.collect,
    "github": github.collect,
    "stackoverflow": stackoverflow.collect,
    "appstore": appstore.collect,
    "producthunt": producthunt.collect,
}


async def check_collector(name, collector) -> dict:
    if name == "producthunt" and not os.getenv("PRODUCTHUNT_TOKEN"):
        return {"status": "unconfigured", "count": 0, "detail": "PRODUCTHUNT_TOKEN"}
    try:
        rows = await asyncio.wait_for(collector("teleprompter"), timeout=50)
        return {"status": "ok" if rows else "empty", "count": len(rows), "detail": ""}
    except Exception as exc:
        return {"status": "error", "count": 0, "detail": str(exc)[:200]}


async def check_telegram() -> dict:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_REPORT_CHAT_ID")
    if not token or not chat_id:
        return {"status": "unconfigured", "detail": "bot token or report chat"}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f"https://api.telegram.org/bot{token}/getChat",
                params={"chat_id": chat_id}, timeout=15,
            ) as response:
                data = await response.json()
                if response.status >= 400 or not data.get("ok"):
                    raise RuntimeError(str(data)[:200])
        return {"status": "ok", "detail": ""}
    except Exception as exc:
        return {"status": "error", "detail": str(exc)[:200]}


async def main() -> int:
    rows = await asyncio.gather(*(check_collector(*item) for item in CHECKS.items()))
    checks = dict(zip(CHECKS, rows))
    checks["telegram"] = await check_telegram()
    payload = {"checked_at": datetime.now(UTC).isoformat(), "checks": checks}
    output = Path("reports/integration-health-latest.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 1 if any(row["status"] == "error" for row in checks.values()) else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

