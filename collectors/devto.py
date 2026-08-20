"""
Dev.to collector.

Uses the public DEV articles API. This is weaker than Reddit for complaints,
but useful for developer-facing niches because posts often mention tool gaps,
alternatives, migrations, and project choices.
"""

import re

import aiohttp

from config import MAX_POSTS_PER_SOURCE

DEVTO_API = "https://dev.to/api/articles"


def _tag_from_topic(topic: str) -> str:
    words = re.findall(r"[a-zA-Z0-9]+", topic.lower())
    if not words:
        return "productivity"
    return words[0][:30]


async def collect(topic: str) -> list[dict]:
    tag = _tag_from_topic(topic)
    params = {
        "tag": tag,
        "top": 180,
        "per_page": min(MAX_POSTS_PER_SOURCE, 100),
    }
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                DEVTO_API,
                params=params,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json()
    except Exception:
        return []

    topic_terms = {w.lower() for w in re.findall(r"[a-zA-Z0-9]+", topic) if len(w) > 2}
    posts = []
    for article in data:
        title = article.get("title") or ""
        description = article.get("description") or ""
        tags = article.get("tag_list") or []
        haystack = " ".join([title, description, " ".join(tags)]).lower()
        if topic_terms and not any(term in haystack for term in topic_terms):
            continue
        reactions = int(article.get("positive_reactions_count") or 0)
        comments = int(article.get("comments_count") or 0)
        posts.append({
            "source": "devto",
            "external_id": f"devto_{article.get('id')}",
            "title": title,
            "body": description[:800],
            "url": article.get("url", ""),
            "score": reactions + comments,
        })

    return sorted(posts, key=lambda p: p["score"], reverse=True)[:MAX_POSTS_PER_SOURCE]
