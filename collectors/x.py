"""
X/Twitter collector via the official API v2 recent search endpoint.

Requires X_BEARER_TOKEN. This source is optional because X API access and
pricing are restrictive. It only reads public recent posts and does not post.
"""

import re
from urllib.parse import quote

import aiohttp

from config import MAX_POSTS_PER_SOURCE, X_BEARER_TOKEN

SEARCH_URL = "https://api.x.com/2/tweets/search/recent"

QUERY_TEMPLATES = [
    '"{topic}" ("alternative" OR "too expensive" OR "paywall" OR "subscription") -is:retweet lang:en',
    '"{topic}" ("looking for" OR "wish there was" OR "need a tool" OR "feature request") -is:retweet lang:en',
    '"{topic}" ("broken" OR "buggy" OR "abandoned" OR "does not work" OR "missing") -is:retweet lang:en',
]


def _clean_topic(topic: str) -> str:
    return re.sub(r"\s+", " ", topic or "").strip()[:80]


async def _search(session: aiohttp.ClientSession, query: str) -> list[dict]:
    params = {
        "query": query,
        "max_results": min(100, max(10, MAX_POSTS_PER_SOURCE)),
        "tweet.fields": "created_at,public_metrics,author_id,lang",
    }
    headers = {"Authorization": f"Bearer {X_BEARER_TOKEN}"}
    try:
        async with session.get(
            SEARCH_URL,
            headers=headers,
            params=params,
            timeout=aiohttp.ClientTimeout(total=20),
        ) as resp:
            if resp.status != 200:
                return []
            data = await resp.json()
    except Exception:
        return []

    posts = []
    for item in data.get("data") or []:
        metrics = item.get("public_metrics") or {}
        likes = int(metrics.get("like_count") or 0)
        replies = int(metrics.get("reply_count") or 0)
        reposts = int(metrics.get("retweet_count") or 0)
        quotes = int(metrics.get("quote_count") or 0)
        score = likes + replies * 3 + reposts * 2 + quotes * 2
        text = item.get("text") or ""
        if len(text) < 30:
            continue
        tweet_id = item.get("id")
        posts.append({
            "source": "x",
            "external_id": f"x_{tweet_id}",
            "title": f"[X] {text[:110]}",
            "body": (
                f"X post. Likes: {likes}. Replies: {replies}. Reposts: {reposts}. "
                f"Quotes: {quotes}. Created: {item.get('created_at')}. Text: {text}"
            )[:1200],
            "url": f"https://x.com/i/web/status/{tweet_id}",
            "score": score,
        })
    return posts


async def collect(topic: str) -> list[dict]:
    if not X_BEARER_TOKEN:
        return []
    clean_topic = _clean_topic(topic)
    if not clean_topic:
        return []

    async with aiohttp.ClientSession() as session:
        results = []
        for template in QUERY_TEMPLATES:
            query = template.format(topic=clean_topic)
            results.extend(await _search(session, query))

    seen = set()
    unique = []
    for post in results:
        if post["external_id"] in seen:
            continue
        seen.add(post["external_id"])
        unique.append(post)

    return sorted(unique, key=lambda row: int(row.get("score") or 0), reverse=True)[:MAX_POSTS_PER_SOURCE]
