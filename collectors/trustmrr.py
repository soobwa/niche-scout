"""
TrustMRR collector.

The public source/API for "trustmrr" is not assumed here because deployments
can differ. Configure TRUSTMRR_API_URL to an endpoint that returns either:
- a JSON list of products/projects
- a JSON object with items/results/data/products

Expected optional fields: id, name/title, description/tagline, url, mrr,
revenue, votes, comments, category/tags.
"""

import re

import aiohttp

from config import MAX_POSTS_PER_SOURCE, TRUSTMRR_API_URL, TRUSTMRR_TOKEN


def _topic_terms(topic: str) -> set[str]:
    return {
        word.lower()
        for word in re.findall(r"[a-zA-Z0-9]+", topic)
        if len(word) > 2
    }


def _items(data):
    if isinstance(data, list):
        return data
    if not isinstance(data, dict):
        return []
    for key in ("items", "results", "data", "products", "projects", "startups"):
        value = data.get(key)
        if isinstance(value, list):
            return value
    return []


def _field(item: dict, *names: str) -> str:
    for name in names:
        value = item.get(name)
        if value is not None:
            return str(value)
    return ""


def _score(item: dict) -> int:
    total = 0
    for name, weight in (
        ("mrr", 1),
        ("monthly_revenue", 1),
        ("revenue", 1),
        ("votes", 1),
        ("upvotes", 1),
        ("comments", 3),
        ("reviews", 2),
    ):
        try:
            total += int(float(item.get(name) or 0)) * weight
        except (TypeError, ValueError):
            continue
    return min(total, 100000)


def _matches(topic: str, item: dict) -> bool:
    terms = _topic_terms(topic)
    if not terms:
        return True
    tags = item.get("tags") or item.get("categories") or []
    if isinstance(tags, list):
        tags = " ".join(str(tag) for tag in tags)
    haystack = " ".join([
        _field(item, "name", "title", "product_name"),
        _field(item, "description", "tagline", "summary"),
        str(tags),
    ]).lower()
    return any(term in haystack for term in terms)


async def collect(topic: str) -> list[dict]:
    if not TRUSTMRR_API_URL:
        return []

    headers = {}
    if TRUSTMRR_TOKEN:
        headers["Authorization"] = f"Bearer {TRUSTMRR_TOKEN}"

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                TRUSTMRR_API_URL,
                headers=headers,
                params={"q": topic},
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json(content_type=None)
    except Exception:
        return []

    posts = []
    for index, item in enumerate(_items(data)):
        if not isinstance(item, dict) or not _matches(topic, item):
            continue
        item_id = _field(item, "id", "slug", "uuid") or str(index)
        title = _field(item, "name", "title", "product_name") or "TrustMRR project"
        tagline = _field(item, "tagline", "description", "summary")
        score = _score(item)
        posts.append({
            "source": "trustmrr",
            "external_id": f"trustmrr_{item_id}",
            "title": f"[TrustMRR] {title}: {tagline[:100]}".strip(),
            "body": (
                f"TrustMRR project/startup signal. MRR: {_field(item, 'mrr', 'monthly_revenue')}. "
                f"Revenue: {_field(item, 'revenue')}. Votes: {_field(item, 'votes', 'upvotes')}. "
                f"Comments/reviews: {_field(item, 'comments', 'reviews')}. Description: {tagline[:900]}"
            ),
            "url": _field(item, "url", "website", "link"),
            "score": score,
        })

    return sorted(posts, key=lambda row: int(row.get("score") or 0), reverse=True)[:MAX_POSTS_PER_SOURCE]
