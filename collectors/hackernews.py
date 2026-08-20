"""
Hacker News collector via Algolia HN API.
No auth needed. Targets:
  - "Ask HN: Is there a tool that does X?"
  - "Ask HN: What's the best X?"
  - "Show HN: ..." posts with comments about alternatives
  - Threads complaining about existing tools
"""

import re

import aiohttp
from config import MAX_POSTS_PER_SOURCE, MIN_SCORE_THRESHOLD

ALGOLIA_URL = "https://hn.algolia.com/api/v1/search"

QUERY_TEMPLATES = [
    "Ask HN {topic} tool",
    "Ask HN {topic} alternative",
    "{topic} replacement",
    "{topic} open source alternative",
    "{topic} too expensive",
    "{topic} abandoned",
    "looking for {topic}",
    "{topic} recommendation",
]
GENERIC_TOPIC_TERMS = {
    "app", "apps", "tool", "tools", "open", "source", "alternative", "alternatives",
    "free", "paid", "software", "project", "projects",
    "self", "hosted", "selfhosted", "hosting",
}


def _topic_terms(topic: str) -> set[str]:
    return {
        w.lower()
        for w in re.findall(r"[a-zA-Z0-9]+", topic)
        if len(w) > 2 and w.lower() not in GENERIC_TOPIC_TERMS
    }


def _matches_topic(topic: str, title: str, text: str, url: str) -> bool:
    terms = _topic_terms(topic)
    if not terms:
        return True
    haystack = f"{title} {text} {url}".lower()
    return any(term in haystack for term in terms)


async def _search(session: aiohttp.ClientSession,
                  topic: str, query: str, tags: str = "story") -> list[dict]:
    params = {
        "query": query,
        "tags": tags,
        "hitsPerPage": 30,
        "numericFilters": f"points>={MIN_SCORE_THRESHOLD}",
    }
    try:
        async with session.get(
            ALGOLIA_URL, params=params,
            timeout=aiohttp.ClientTimeout(total=15)
        ) as r:
            if r.status != 200:
                return []
            data = await r.json()
            results = []
            for hit in data.get("hits", []):
                obj_id = hit.get("objectID", "")
                title = hit.get("title") or hit.get("story_title") or ""
                text = hit.get("story_text") or hit.get("comment_text") or ""
                url = hit.get("url") or f"https://news.ycombinator.com/item?id={obj_id}"
                score = hit.get("points") or hit.get("num_comments") or 0
                if not _matches_topic(topic, title, text, url):
                    continue
                results.append({
                    "source": "hackernews",
                    "external_id": f"hn_{obj_id}",
                    "title": title,
                    "body": text[:800],
                    "url": url,
                    "score": score,
                })
            return results
    except Exception:
        return []


async def collect(topic: str) -> list[dict]:
    posts = []
    async with aiohttp.ClientSession() as session:
        import asyncio
        tasks = []
        for template in QUERY_TEMPLATES:
            query = template.format(topic=topic)
            tasks.append(_search(session, topic, query, "story"))
            tasks.append(_search(session, topic, query, "comment"))

        results = await asyncio.gather(*tasks, return_exceptions=True)
        for r in results:
            if isinstance(r, list):
                posts.extend(r)

    # Deduplicate
    seen = set()
    unique = []
    for p in posts:
        if p["external_id"] not in seen and p["title"]:
            seen.add(p["external_id"])
            unique.append(p)

    return sorted(unique, key=lambda x: x["score"], reverse=True)[:MAX_POSTS_PER_SOURCE]
