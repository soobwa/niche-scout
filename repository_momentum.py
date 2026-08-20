"""Detect fast-growing, proven, and underbuilt public code repositories."""

from __future__ import annotations

import asyncio
import math
from datetime import UTC, datetime, timedelta

import aiohttp

import database as db
from config import GITHUB_TOKEN


GITHUB_API = "https://api.github.com"
GITLAB_API = "https://gitlab.com/api/v4"


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    except ValueError:
        return None


async def collect_github(session: aiohttp.ClientSession) -> list[dict]:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    recent = (datetime.now(UTC) - timedelta(days=120)).date().isoformat()
    queries = [
        (f"created:>={recent} stars:>50 archived:false fork:false", "stars"),
        ("stars:>1000 archived:false fork:false", "updated"),
    ]
    rows = []
    for query, sort in queries:
        async with session.get(
            f"{GITHUB_API}/search/repositories", headers=headers,
            params={"q": query, "sort": sort, "order": "desc", "per_page": 50},
            timeout=30,
        ) as response:
            body = await response.json()
            if response.status not in {200, 206}:
                raise RuntimeError(f"GitHub {response.status}: {str(body)[:180]}")
            for item in body.get("items") or []:
                rows.append({
                    "platform": "github", "repo_key": str(item["id"]),
                    "full_name": item["full_name"], "url": item["html_url"],
                    "description": item.get("description") or "",
                    "stars": item.get("stargazers_count") or 0,
                    "forks": item.get("forks_count") or 0,
                    "open_issues": item.get("open_issues_count") or 0,
                    "created_at": item.get("created_at"), "pushed_at": item.get("pushed_at"),
                    "language": item.get("language") or "",
                })
    return _dedupe(rows)


async def collect_gitlab(session: aiohttp.ClientSession) -> list[dict]:
    async with session.get(
        f"{GITLAB_API}/projects",
        params={"visibility": "public", "order_by": "star_count", "sort": "desc", "per_page": 100},
        timeout=30,
    ) as response:
        body = await response.json()
        if response.status != 200:
            raise RuntimeError(f"GitLab {response.status}: {str(body)[:180]}")
    return [{
        "platform": "gitlab", "repo_key": str(item["id"]),
        "full_name": item.get("path_with_namespace") or item.get("name"),
        "url": item.get("web_url") or "", "description": item.get("description") or "",
        "stars": item.get("star_count") or 0, "forks": item.get("forks_count") or 0,
        "open_issues": item.get("open_issues_count") or 0,
        "created_at": item.get("created_at"), "pushed_at": item.get("last_activity_at"),
        "language": "",
    } for item in body]


async def fetch_github_issues(session: aiohttp.ClientSession, full_name: str) -> list[dict]:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    async with session.get(
        f"{GITHUB_API}/repos/{full_name}/issues", headers=headers,
        params={"state": "open", "sort": "comments", "direction": "desc", "per_page": 10},
        timeout=20,
    ) as response:
        if response.status != 200:
            return []
        rows = await response.json()
    return [{
        "title": item.get("title") or "Issue", "url": item.get("html_url") or "",
        "comments": item.get("comments") or 0,
    } for item in rows if "pull_request" not in item][:5]


def _dedupe(rows: list[dict]) -> list[dict]:
    return list({(row["platform"], row["repo_key"]): row for row in rows}.values())


def evaluate(repo: dict, previous: dict | None, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    stars = int(repo.get("stars") or 0)
    issues = int(repo.get("open_issues") or 0)
    created = _dt(repo.get("created_at"))
    pushed = _dt(repo.get("pushed_at"))
    age_days = max(1, (now - created).days) if created else 9999
    stale_days = max(0, (now - pushed).days) if pushed else 9999
    stars_per_day = stars / age_days
    previous_stars = int((previous or {}).get("stars") or stars)
    previous_at = _dt((previous or {}).get("captured_at"))
    interval = max(1, (now - previous_at).total_seconds() / 86400) if previous_at else 0
    delta = max(0, stars - previous_stars)
    delta_per_day = delta / interval if interval else 0
    growth_pct = (delta / max(1, previous_stars)) * 100 if previous else 0

    kinds = []
    if previous and delta_per_day >= 10 and (delta >= 20 or growth_pct >= 5):
        kinds.append("star_burst")
    if age_days <= 120 and stars >= 300 and stars_per_day >= 4:
        kinds.append("fast_riser")
    if stars >= 1000 and issues >= 30 and (issues / max(stars, 1) >= 0.01 or stale_days >= 180):
        kinds.append("popular_underbuilt")
    if stars >= 10000 and stale_days <= 90:
        kinds.append("benchmark")

    score = min(100, round(
        min(35, math.log10(max(10, stars)) * 7)
        + min(25, delta_per_day * 1.5)
        + min(20, math.log1p(stars_per_day) * 3.5)
        + min(15, math.log1p(issues) * 2)
        + (5 if stale_days >= 180 else 0)
    ))
    return {
        **repo, "kinds": kinds, "score": score, "age_days": age_days,
        "stale_days": stale_days, "stars_per_day": round(stars_per_day, 2),
        "star_delta": delta, "star_delta_per_day": round(delta_per_day, 2),
        "growth_pct": round(growth_pct, 2),
    }


async def scan() -> dict:
    await db.init_db()
    async with aiohttp.ClientSession() as session:
        results = await asyncio.gather(
            collect_github(session), collect_gitlab(session), return_exceptions=True,
        )
    health = {}
    repositories = []
    for platform, result in zip(("github", "gitlab"), results):
        if isinstance(result, Exception):
            health[platform] = {"status": "error", "detail": str(result)[:180]}
        else:
            health[platform] = {"status": "ok" if result else "empty", "count": len(result)}
            repositories.extend(result)
    evaluated = []
    for repo in repositories:
        previous = await db.save_repository_snapshot(repo)
        item = evaluate(repo, previous)
        if item["kinds"]:
            evaluated.append(item)
    evaluated.sort(key=lambda item: (item["score"], item["stars"]), reverse=True)
    async with aiohttp.ClientSession() as session:
        enrich = [item for item in evaluated[:10] if item["platform"] == "github" and item["open_issues"]]
        issue_rows = await asyncio.gather(*(
            fetch_github_issues(session, item["full_name"]) for item in enrich
        ), return_exceptions=True)
    for item, issues in zip(enrich, issue_rows):
        item["top_issues"] = [] if isinstance(issues, Exception) else issues
    return {
        "created_at": datetime.now(UTC).isoformat(), "source_health": health,
        "repositories_checked": len(repositories), "results": evaluated[:15],
    }
