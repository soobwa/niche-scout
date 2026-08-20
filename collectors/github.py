"""
GitHub collector — finds abandoned repos that still have demand.
Signal: repos with 100+ stars, last commit > 1 year ago, open issues > 10.
These are prime candidates to fork/revive/rebuild.
Also searches issues for pain points and feature requests.
"""

import asyncio
import re

import aiohttp
from datetime import UTC, datetime, timedelta
from config import GITHUB_TOKEN, MAX_POSTS_PER_SOURCE, MIN_GITHUB_OPEN_ISSUES

GITHUB_API = "https://api.github.com"
STALE_CUTOFF = (datetime.now(UTC) - timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%SZ")
GENERIC_TOPIC_TERMS = {
    "app", "apps", "tool", "tools", "open", "source", "alternative", "alternatives",
    "free", "paid", "software", "project", "projects",
}


def _headers() -> dict:
    h = {"Accept": "application/vnd.github+json"}
    if GITHUB_TOKEN:
        h["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    return h


def _topic_terms(topic: str) -> set[str]:
    return {
        w.lower()
        for w in re.findall(r"[a-zA-Z0-9]+", topic)
        if len(w) > 2 and w.lower() not in GENERIC_TOPIC_TERMS
    }


def _matches_topic(topic: str, *values: str) -> bool:
    terms = _topic_terms(topic)
    if not terms:
        return True
    haystack = " ".join(v or "" for v in values).lower()
    return any(term in haystack for term in terms)


async def _search_repos(session: aiohttp.ClientSession, topic: str, query: str) -> list[dict]:
    """Search for abandoned repos matching a topic."""
    # GitHub search: stars > 100, pushed before stale cutoff
    full_query = f"{query} stars:>100 pushed:<{STALE_CUTOFF[:10]}"
    params = {
        "q": full_query,
        "sort": "stars",
        "order": "desc",
        "per_page": 15,
    }
    try:
        async with session.get(
            f"{GITHUB_API}/search/repositories",
            headers=_headers(),
            params=params,
            timeout=aiohttp.ClientTimeout(total=15),
        ) as r:
            if r.status not in (200, 206):
                return []
            data = await r.json()
            results = []
            for repo in data.get("items", []):
                pushed = repo.get("pushed_at", "")
                stars = repo.get("stargazers_count", 0)
                open_issues = repo.get("open_issues_count", 0)
                if open_issues < MIN_GITHUB_OPEN_ISSUES:
                    continue
                description = repo.get("description") or ""
                if not _matches_topic(topic, repo.get("full_name", ""), description, repo.get("html_url", "")):
                    continue
                results.append({
                    "source": "github",
                    "external_id": f"gh_repo_{repo['id']}",
                    "title": f"[Abandoned OSS] {repo['full_name']} ⭐{stars}",
                    "body": (
                        f"{description} | "
                        f"Stars: {stars} | Open issues: {open_issues} | "
                        f"Last push: {pushed[:10]} | "
                        f"Language: {repo.get('language', 'unknown')}"
                    ),
                    "url": repo.get("html_url", ""),
                    "score": stars,
                })
            return results
    except Exception:
        return []


async def _search_issues(session: aiohttp.ClientSession, topic: str, query: str) -> list[dict]:
    """Search GitHub issues for feature requests and pain points."""
    full_query = f"{query} is:issue is:open label:enhancement"
    params = {
        "q": full_query,
        "sort": "reactions",
        "order": "desc",
        "per_page": 20,
    }
    try:
        async with session.get(
            f"{GITHUB_API}/search/issues",
            headers=_headers(),
            params=params,
            timeout=aiohttp.ClientTimeout(total=15),
        ) as r:
            if r.status not in (200, 206):
                return []
            data = await r.json()
            results = []
            for issue in data.get("items", []):
                reactions = issue.get("reactions", {}).get("total_count", 0)
                body = (issue.get("body") or "")[:600]
                if not _matches_topic(
                    topic,
                    issue.get("title", ""),
                    body,
                    issue.get("html_url", ""),
                    issue.get("repository_url", ""),
                ):
                    continue
                results.append({
                    "source": "github",
                    "external_id": f"gh_issue_{issue['id']}",
                    "title": f"[Feature Gap] {issue['title']}",
                    "body": body,
                    "url": issue.get("html_url", ""),
                    "score": reactions + issue.get("comments", 0),
                })
            return results
    except Exception:
        return []


async def collect(topic: str) -> list[dict]:
    posts = []
    async with aiohttp.ClientSession() as session:
        tasks = [
            _search_repos(session, topic, topic),
            _search_repos(session, topic, f"{topic} tool"),
            _search_repos(session, topic, f"{topic} app"),
            _search_issues(session, topic, topic),
            _search_issues(session, topic, f"{topic} feature request"),
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for r in results:
            if isinstance(r, list):
                posts.extend(r)

    # Deduplicate
    seen = set()
    unique = []
    for p in posts:
        if p["external_id"] not in seen:
            seen.add(p["external_id"])
            unique.append(p)

    return sorted(unique, key=lambda x: x["score"], reverse=True)[:MAX_POSTS_PER_SOURCE]
