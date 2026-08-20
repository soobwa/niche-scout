"""
Stack Overflow collector via the public Stack Exchange API.

This source is most useful for technical niches where Reddit/HN are sparse:
integration gaps, missing APIs, library searches, automation problems, and
workflow blockers that show up as developer questions.
"""

import asyncio
import html
import re

import aiohttp

from config import MAX_POSTS_PER_SOURCE

STACKEXCHANGE_API = "https://api.stackexchange.com/2.3/search/advanced"

QUERY_TEMPLATES = [
    "{topic}",
    "{topic} api",
    "{topic} integration",
    "{topic} automation",
    "{topic} control",
    "{topic} library",
    "{topic} alternative",
    "{topic} open source",
]

TECHNICAL_SIGNAL_TERMS = {
    "api", "integration", "automation", "control", "remote", "library", "sync",
    "protocol", "websocket", "obs", "midi", "plugin", "extension", "mirror",
    "mirrored", "flipped", "flip", "pdf", "ppt", "slides", "scroll", "latency",
}

GENERIC_TOPIC_TERMS = {
    "app", "apps", "tool", "tools", "open", "source", "alternative", "alternatives",
    "free", "paid", "software", "project", "projects", "self", "hosted",
    "selfhosted", "hosting",
}


def _clean_html(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", value or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _topic_terms(topic: str) -> set[str]:
    return {
        w.lower()
        for w in re.findall(r"[a-zA-Z0-9]+", topic)
        if len(w) > 2 and w.lower() not in GENERIC_TOPIC_TERMS
    }


def _quality(post: dict, terms: set[str]) -> int:
    title = str(post.get("title") or "").lower()
    body = str(post.get("body") or "").lower()
    score = 0
    if terms and any(term in title for term in terms):
        score += 3
    if terms and any(term in body for term in terms):
        score += 1
    if any(term in title or term in body for term in TECHNICAL_SIGNAL_TERMS):
        score += 2
    if int(post.get("score") or 0) > 0:
        score += 1
    return score


async def _search(session: aiohttp.ClientSession, query: str) -> list[dict]:
    params = {
        "site": "stackoverflow",
        "q": query,
        "sort": "votes",
        "order": "desc",
        "pagesize": 30,
        "filter": "withbody",
    }
    try:
        async with session.get(
            STACKEXCHANGE_API,
            params=params,
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            if resp.status != 200:
                return []
            data = await resp.json()
    except Exception:
        return []

    results = []
    for item in data.get("items", []):
        question_id = item.get("question_id")
        if not question_id:
            continue
        title = html.unescape(item.get("title") or "")
        body = _clean_html(item.get("body") or "")
        tags = item.get("tags") or []
        score = int(item.get("score") or 0)
        answer_count = int(item.get("answer_count") or 0)
        body_prefix = (
            f"Tags: {', '.join(tags)} | Answers: {answer_count} | "
            f"Answered: {bool(item.get('is_answered'))}. "
        )
        results.append({
            "source": "stackoverflow",
            "external_id": f"so_{question_id}",
            "title": f"[Stack Overflow] {title}",
            "body": (body_prefix + body)[:900],
            "url": item.get("link", ""),
            "score": score + answer_count,
        })
    return results


async def collect(topic: str) -> list[dict]:
    terms = _topic_terms(topic)
    posts = []
    async with aiohttp.ClientSession() as session:
        tasks = [_search(session, template.format(topic=topic)) for template in QUERY_TEMPLATES]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, list):
                posts.extend(result)

    seen = set()
    unique = []
    for post in posts:
        if post["external_id"] in seen:
            continue
        haystack = f"{post.get('title', '')} {post.get('body', '')}".lower()
        if terms and not any(term in haystack for term in terms):
            continue
        quality = _quality(post, terms)
        if quality < 3:
            continue
        seen.add(post["external_id"])
        unique.append(post)

    return sorted(unique, key=lambda p: (_quality(p, terms), p["score"]), reverse=True)[:MAX_POSTS_PER_SOURCE]
