"""
App Store collector via Apple's public iTunes Search API and review RSS JSON.

This source is useful for mobile/consumer/productivity niches where Reddit is
thin but users leave detailed 1-3 star complaints on competing apps.
"""

import asyncio
import html
import os
import re

import aiohttp

from config import MAX_POSTS_PER_SOURCE

SEARCH_API = "https://itunes.apple.com/search"
REVIEWS_API = "https://itunes.apple.com/{country}/rss/customerreviews/page=1/id={app_id}/sortby=mostrecent/json"

COUNTRY = os.getenv("APPSTORE_COUNTRY", "us").lower()
MAX_APPS = int(os.getenv("APPSTORE_MAX_APPS", "8"))
MAX_REVIEWS_PER_APP = int(os.getenv("APPSTORE_MAX_REVIEWS_PER_APP", "8"))

COMPLAINT_TERMS = {
    "bug", "bugs", "broken", "crash", "crashes", "expensive", "subscription",
    "ads", "ad", "privacy", "slow", "lag", "missing", "feature", "update",
    "login", "sync", "export", "import", "offline", "refund", "unusable",
    "hard", "confusing", "annoying", "limited", "paywall", "locked",
}


def _clean(value: str) -> str:
    text = html.unescape(value or "")
    return re.sub(r"\s+", " ", text).strip()


def _entry_value(value) -> str:
    if isinstance(value, dict):
        return str(value.get("label") or "")
    return str(value or "")


def _topic_terms(topic: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[a-zA-Z0-9]+", topic) if len(w) > 2}


def _review_quality(title: str, body: str, rating: int, topic_terms: set[str]) -> int:
    text = f"{title} {body}".lower()
    score = 0
    if rating and rating <= 3:
        score += 3
    if any(term in text for term in COMPLAINT_TERMS):
        score += 3
    if topic_terms and any(term in text for term in topic_terms):
        score += 2
    if len(body) > 120:
        score += 1
    return score


async def _search_apps(session: aiohttp.ClientSession, topic: str) -> list[dict]:
    params = {
        "term": topic,
        "country": COUNTRY,
        "media": "software",
        "entity": "software",
        "limit": min(MAX_APPS, 20),
    }
    try:
        async with session.get(
            SEARCH_API,
            params=params,
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            if resp.status != 200:
                return []
            data = await resp.json(content_type=None)
    except Exception:
        return []

    return data.get("results") or []


async def _reviews_for_app(session: aiohttp.ClientSession, app: dict, topic_terms: set[str]) -> list[dict]:
    app_id = app.get("trackId")
    if not app_id:
        return []

    url = REVIEWS_API.format(country=COUNTRY, app_id=app_id)
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            if resp.status != 200:
                return []
            data = await resp.json(content_type=None)
    except Exception:
        return []

    entries = data.get("feed", {}).get("entry") or []
    if isinstance(entries, dict):
        entries = [entries]

    app_name = app.get("trackName") or ""
    posts = []
    for entry in entries:
        review_id = _entry_value(entry.get("id", {})).strip()
        title = _clean(_entry_value(entry.get("title")))
        body = _clean(_entry_value(entry.get("content")))
        rating_raw = _entry_value(entry.get("im:rating"))
        try:
            rating = int(rating_raw)
        except ValueError:
            rating = 0
        if not body or rating > 3:
            continue
        quality = _review_quality(title, body, rating, topic_terms)
        if quality < 4:
            continue
        posts.append({
            "source": "appstore",
            "external_id": f"appstore_review_{app_id}_{review_id or title[:60]}",
            "title": f"[App Store {rating}★] {app_name}: {title}",
            "body": (
                f"App: {app_name}. Rating: {rating}/5. "
                f"Average rating: {app.get('averageUserRating', 0)}. "
                f"Ratings count: {app.get('userRatingCount', 0)}. "
                f"Price: {app.get('formattedPrice') or app.get('price')}. "
                f"Review: {body}"
            )[:1200],
            "url": app.get("trackViewUrl") or "",
            "score": quality + max(0, 5 - rating),
        })

    return posts[:MAX_REVIEWS_PER_APP]


def _app_listing_post(app: dict, topic_terms: set[str]) -> dict | None:
    name = app.get("trackName") or ""
    description = _clean(app.get("description") or "")
    haystack = f"{name} {description}".lower()
    if topic_terms and not any(term in haystack for term in topic_terms):
        return None

    rating_count = int(app.get("userRatingCount") or 0)
    avg_rating = float(app.get("averageUserRating") or 0)
    if rating_count < 20:
        return None
    if avg_rating >= 4.6:
        return None

    return {
        "source": "appstore",
        "external_id": f"appstore_app_{app.get('trackId')}",
        "title": f"[App Store competitor] {name} ({avg_rating:.1f}★, {rating_count} ratings)",
        "body": (
            f"App Store listing for {name}. Average rating: {avg_rating:.1f}/5. "
            f"Ratings count: {rating_count}. Price: {app.get('formattedPrice') or app.get('price')}. "
            f"Seller: {app.get('sellerName')}. Description: {description[:700]}"
        )[:1200],
        "url": app.get("trackViewUrl") or "",
        "score": min(100, int(rating_count ** 0.5) + max(0, round((4.6 - avg_rating) * 10))),
    }


async def collect(topic: str) -> list[dict]:
    topic_terms = _topic_terms(topic)
    async with aiohttp.ClientSession() as session:
        apps = await _search_apps(session, topic)
        tasks = [_reviews_for_app(session, app, topic_terms) for app in apps[:MAX_APPS]]
        review_results = await asyncio.gather(*tasks, return_exceptions=True)

    posts = []
    for app in apps[:MAX_APPS]:
        listing = _app_listing_post(app, topic_terms)
        if listing:
            posts.append(listing)

    for result in review_results:
        if isinstance(result, list):
            posts.extend(result)

    seen = set()
    unique = []
    for post in posts:
        key = post.get("external_id")
        if key in seen:
            continue
        seen.add(key)
        unique.append(post)

    return sorted(unique, key=lambda p: int(p.get("score") or 0), reverse=True)[:MAX_POSTS_PER_SOURCE]
