"""
Reddit collector.
- Uses PRAW (official API) if credentials are set in .env
- Falls back to anonymous RSS if not
Targets: posts + top comments about pain points / feature requests / alternatives
"""

import asyncio
import aiohttp
import xml.etree.ElementTree as ET
from config import (
    REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET,
    REDDIT_USER_AGENT, MAX_POSTS_PER_SOURCE, MIN_SCORE_THRESHOLD
)

# Subreddits known for product discussions and complaints
PRODUCT_SUBREDDITS = [
    "SaaS", "Entrepreneur", "startups", "SideProject",
    "productivity", "software", "webdev", "programming",
    "smallbusiness", "Indiehackers", "nocode", "selfhosted",
    "opensource", "MachineLearning", "artificial",
]

# Search templates that surface pain points and gaps
SEARCH_TEMPLATES = [
    "{topic} alternative",
    "{topic} replacement",
    "looking for {topic} tool",
    "{topic} open source",
    "free {topic}",
    "{topic} too expensive",
    "{topic} abandoned",
    "{topic} problem",
    "best {topic}",
    "{topic} recommendation",
]


async def _fetch_rss(session: aiohttp.ClientSession,
                     subreddit: str, query: str) -> list[dict]:
    """Fetch posts via Reddit RSS search (no auth needed)."""
    url = (
        f"https://www.reddit.com/r/{subreddit}/search.rss"
        f"?q={aiohttp.helpers.quote(query)}&sort=relevance&limit=25"
    )
    headers = {"User-Agent": REDDIT_USER_AGENT}
    posts = []
    try:
        async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as r:
            if r.status != 200:
                return []
            text = await r.text()
            root = ET.fromstring(text)
            ns = {"atom": "http://www.w3.org/2005/Atom"}
            for entry in root.findall("atom:entry", ns):
                title_el = entry.find("atom:title", ns)
                link_el = entry.find("atom:link", ns)
                summary_el = entry.find("atom:summary", ns)
                title = title_el.text if title_el is not None else ""
                link = link_el.get("href", "") if link_el is not None else ""
                body = summary_el.text if summary_el is not None else ""
                # Extract post id from link
                parts = link.rstrip("/").split("/")
                ext_id = f"reddit_{parts[-1]}" if parts else link
                posts.append({
                    "source": "reddit",
                    "external_id": ext_id,
                    "title": title,
                    "body": (body or "")[:1000],
                    "url": link,
                    "score": 1,  # RSS doesn't provide score
                })
    except Exception:
        pass
    return posts


async def _fetch_praw(topic: str, query: str) -> list[dict]:
    """Fetch via PRAW (official API) — returns richer data with upvote count."""
    try:
        import praw
        reddit = praw.Reddit(
            client_id=REDDIT_CLIENT_ID,
            client_secret=REDDIT_CLIENT_SECRET,
            user_agent=REDDIT_USER_AGENT,
            check_for_async=False,
        )
        results = []
        for submission in reddit.subreddit("all").search(
            query, sort="relevance", time_filter="year", limit=30
        ):
            if submission.score < MIN_SCORE_THRESHOLD:
                continue
            # Also grab top comments for richer signal
            submission.comments.replace_more(limit=0)
            comments_text = " | ".join(
                c.body[:200]
                for c in submission.comments.list()[:5]
                if hasattr(c, "body")
            )
            results.append({
                "source": "reddit",
                "external_id": f"reddit_{submission.id}",
                "title": submission.title,
                "body": (submission.selftext or "")[:800] + " " + comments_text,
                "url": f"https://reddit.com{submission.permalink}",
                "score": submission.score,
            })
        return results
    except Exception:
        return []


async def collect(topic: str) -> list[dict]:
    """Main entry point. Returns list of post dicts."""
    posts = []

    if REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET:
        # Use official API — iterate search templates
        tasks = []
        for template in SEARCH_TEMPLATES[:6]:  # limit API calls
            query = template.format(topic=topic)
            tasks.append(asyncio.to_thread(_fetch_praw_sync, query))
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for r in results:
            if isinstance(r, list):
                posts.extend(r)
    else:
        # Fall back to anonymous RSS across key subreddits
        async with aiohttp.ClientSession() as session:
            tasks = []
            for sub in PRODUCT_SUBREDDITS[:8]:
                for template in SEARCH_TEMPLATES[:3]:
                    query = template.format(topic=topic)
                    tasks.append(_fetch_rss(session, sub, query))
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for r in results:
                if isinstance(r, list):
                    posts.extend(r)

    # Deduplicate by external_id
    seen = set()
    unique = []
    for p in posts:
        if p["external_id"] not in seen:
            seen.add(p["external_id"])
            unique.append(p)

    return unique[:MAX_POSTS_PER_SOURCE]


def _fetch_praw_sync(query: str) -> list[dict]:
    """Synchronous wrapper used with asyncio.to_thread."""
    try:
        import praw
        reddit = praw.Reddit(
            client_id=REDDIT_CLIENT_ID,
            client_secret=REDDIT_CLIENT_SECRET,
            user_agent=REDDIT_USER_AGENT,
            check_for_async=False,
        )
        results = []
        for submission in reddit.subreddit("all").search(
            query, sort="relevance", time_filter="year", limit=25
        ):
            if submission.score < MIN_SCORE_THRESHOLD:
                continue
            submission.comments.replace_more(limit=0)
            comments_text = " | ".join(
                c.body[:200]
                for c in submission.comments.list()[:5]
                if hasattr(c, "body")
            )
            results.append({
                "source": "reddit",
                "external_id": f"reddit_{submission.id}",
                "title": submission.title,
                "body": (submission.selftext or "")[:800] + " " + comments_text,
                "url": f"https://reddit.com{submission.permalink}",
                "score": submission.score,
            })
        return results
    except Exception:
        return []
