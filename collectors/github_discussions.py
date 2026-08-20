"""
GitHub Discussions collector.

Uses GitHub GraphQL and requires GITHUB_TOKEN. Discussions are useful because
they often contain product requests and workflow complaints that never become
issues. Without a token this collector returns an empty list.
"""

import asyncio
import re

import aiohttp

from config import GITHUB_TOKEN, MAX_POSTS_PER_SOURCE

GRAPHQL_URL = "https://api.github.com/graphql"
REST_URL = "https://api.github.com"

GENERIC_TOPIC_TERMS = {
    "app", "apps", "tool", "tools", "open", "source", "alternative", "alternatives",
    "free", "paid", "software", "project", "projects",
}


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
    }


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


async def _search_repositories(session: aiohttp.ClientSession, topic: str) -> list[dict]:
    query = f"{topic} stars:>50"
    params = {"q": query, "sort": "stars", "order": "desc", "per_page": 8}
    try:
        async with session.get(
            f"{REST_URL}/search/repositories",
            headers=_headers(),
            params=params,
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            if resp.status not in (200, 206):
                return []
            data = await resp.json()
    except Exception:
        return []

    repos = []
    for repo in data.get("items", []):
        if _matches_topic(topic, repo.get("full_name", ""), repo.get("description", "")):
            repos.append(repo)
    return repos


async def _repo_discussions(session: aiohttp.ClientSession, owner: str, name: str, topic: str) -> list[dict]:
    query = """
    query($owner: String!, $name: String!) {
      repository(owner: $owner, name: $name) {
        discussions(first: 12, orderBy: {field: UPDATED_AT, direction: DESC}) {
          nodes {
            id
            number
            title
            bodyText
            url
            upvoteCount
            comments { totalCount }
            updatedAt
          }
        }
      }
    }
    """
    try:
        async with session.post(
            GRAPHQL_URL,
            headers=_headers(),
            json={"query": query, "variables": {"owner": owner, "name": name}},
            timeout=aiohttp.ClientTimeout(total=20),
        ) as resp:
            if resp.status != 200:
                return []
            data = await resp.json()
    except Exception:
        return []

    discussions = data.get("data", {}).get("repository", {}).get("discussions", {}).get("nodes") or []
    posts = []
    for item in discussions:
        title = item.get("title") or ""
        body = item.get("bodyText") or ""
        if not _matches_topic(topic, title, body):
            continue
        comments = int((item.get("comments") or {}).get("totalCount") or 0)
        upvotes = int(item.get("upvoteCount") or 0)
        posts.append({
            "source": "github_discussions",
            "external_id": f"gh_discussion_{item.get('id')}",
            "title": f"[Discussion] {owner}/{name} #{item.get('number')}: {title}",
            "body": body[:900],
            "url": item.get("url", ""),
            "score": upvotes + comments,
        })
    return posts


async def collect(topic: str) -> list[dict]:
    if not GITHUB_TOKEN:
        return []

    posts = []
    async with aiohttp.ClientSession() as session:
        repos = await _search_repositories(session, topic)
        tasks = []
        for repo in repos:
            full_name = repo.get("full_name", "")
            if "/" not in full_name:
                continue
            owner, name = full_name.split("/", 1)
            tasks.append(_repo_discussions(session, owner, name, topic))
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, list):
                posts.extend(result)

    seen = set()
    unique = []
    for post in posts:
        if post["external_id"] in seen:
            continue
        seen.add(post["external_id"])
        unique.append(post)
    return sorted(unique, key=lambda p: p["score"], reverse=True)[:MAX_POSTS_PER_SOURCE]
