"""
Product Hunt collector via the official GraphQL API.

This source is useful for startup/product discovery: launches with upvotes,
comments, taglines, and product URLs. It requires PRODUCTHUNT_TOKEN.
"""

import re

import aiohttp

from config import MAX_POSTS_PER_SOURCE, PRODUCTHUNT_TOKEN

API_URL = "https://api.producthunt.com/v2/api/graphql"

QUERY = """
query SearchPosts($query: String!) {
  posts(first: 30, order: VOTES, search: $query) {
    edges {
      node {
        id
        name
        tagline
        description
        url
        website
        votesCount
        commentsCount
        createdAt
        topics { edges { node { name } } }
      }
    }
  }
}
"""


def _topic_terms(topic: str) -> set[str]:
    return {
        word.lower()
        for word in re.findall(r"[a-zA-Z0-9]+", topic)
        if len(word) > 2
    }


def _matches(topic: str, post: dict) -> bool:
    terms = _topic_terms(topic)
    if not terms:
        return True
    topics = post.get("topics", {}).get("edges", []) or []
    topic_names = " ".join((edge.get("node") or {}).get("name", "") for edge in topics)
    haystack = " ".join([
        post.get("name") or "",
        post.get("tagline") or "",
        post.get("description") or "",
        topic_names,
    ]).lower()
    return any(term in haystack for term in terms)


async def collect(topic: str) -> list[dict]:
    if not PRODUCTHUNT_TOKEN:
        return []

    headers = {
        "Authorization": f"Bearer {PRODUCTHUNT_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {"query": QUERY, "variables": {"query": topic}}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                API_URL,
                headers=headers,
                json=payload,
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json()
    except Exception:
        return []

    edges = (((data.get("data") or {}).get("posts") or {}).get("edges") or [])
    posts = []
    for edge in edges:
        item = edge.get("node") or {}
        if not item.get("id") or not _matches(topic, item):
            continue
        votes = int(item.get("votesCount") or 0)
        comments = int(item.get("commentsCount") or 0)
        if votes < 10 and comments < 2:
            continue
        posts.append({
            "source": "producthunt",
            "external_id": f"ph_{item.get('id')}",
            "title": f"[Product Hunt] {item.get('name')}: {item.get('tagline') or ''}".strip(),
            "body": (
                f"Product Hunt launch. Votes: {votes}. Comments: {comments}. "
                f"Created: {item.get('createdAt')}. Website: {item.get('website') or ''}. "
                f"Description: {(item.get('description') or item.get('tagline') or '')[:900]}"
            ),
            "url": item.get("url") or item.get("website") or "",
            "score": votes + comments * 3,
        })

    return sorted(posts, key=lambda row: int(row.get("score") or 0), reverse=True)[:MAX_POSTS_PER_SOURCE]
