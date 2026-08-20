"""GitLab public projects and open issues via the official REST API."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import aiohttp

from config import MAX_POSTS_PER_SOURCE

API = "https://gitlab.com/api/v4"


def _days_since(value: str | None) -> int:
    if not value:
        return 9999
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return max(0, (datetime.now(UTC) - parsed.astimezone(UTC)).days)
    except ValueError:
        return 9999


async def _projects(session: aiohttp.ClientSession, topic: str) -> tuple[list[dict], list[dict]]:
    params = {
        "search": topic, "visibility": "public", "simple": "true",
        "order_by": "star_count", "sort": "desc", "per_page": 30,
    }
    async with session.get(f"{API}/projects", params=params, timeout=20) as response:
        if response.status != 200:
            return []
        rows = await response.json()
    results = []
    for item in rows:
        stars = int(item.get("star_count") or 0)
        stale_days = _days_since(item.get("last_activity_at"))
        open_issues = int(item.get("open_issues_count") or 0)
        if (stars < 10 and open_issues < 3) or stale_days < 365:
            continue
        results.append({
            "source": "gitlab", "external_id": f"gl_repo_{item['id']}",
            "title": f"[Undermaintained GitLab] {item.get('path_with_namespace')} ⭐{stars}",
            "body": (
                f"{item.get('description') or ''} | Stars: {stars} | "
                f"Open issues: {open_issues} | "
                f"Last activity: {item.get('last_activity_at') or 'unknown'} | "
                f"Stale days: {stale_days}"
            ),
            "url": item.get("web_url") or "", "score": stars,
        })
    return results, rows[:12]


async def _project_issues(
    session: aiohttp.ClientSession, topic: str, projects: list[dict]
) -> list[dict]:
    async def fetch(project: dict) -> list[dict]:
        params = {
            "search": topic, "state": "opened", "order_by": "updated_at",
            "sort": "desc", "per_page": 10,
        }
        async with session.get(
            f"{API}/projects/{project['id']}/issues", params=params, timeout=15
        ) as response:
            return await response.json() if response.status == 200 else []

    groups = await asyncio.gather(*(fetch(project) for project in projects))
    rows = [item for group in groups for item in group]
    return [{
        "source": "gitlab", "external_id": f"gl_issue_{item['id']}",
        "title": f"[GitLab Gap] {item.get('title') or 'Issue'}",
        "body": (item.get("description") or "")[:900],
        "url": item.get("web_url") or "",
        "score": int(item.get("user_notes_count") or 0) + int(item.get("upvotes") or 0),
    } for item in rows]


async def collect(topic: str) -> list[dict]:
    async with aiohttp.ClientSession(headers={"User-Agent": "NicheScout/1.0"}) as session:
        project_posts, projects = await _projects(session, topic)
        issue_posts = await _project_issues(session, topic, projects)
    unique = {item["external_id"]: item for item in project_posts + issue_posts}
    return sorted(unique.values(), key=lambda item: item["score"], reverse=True)[:MAX_POSTS_PER_SOURCE]
