"""Reddit collector for explicitly approved Data API access only."""

import asyncio
from config import (
    REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET,
    REDDIT_USER_AGENT, REDDIT_ACCESS_APPROVED,
    REDDIT_SUBREDDITS, MAX_POSTS_PER_SOURCE, MIN_SCORE_THRESHOLD,
)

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


async def collect(topic: str) -> list[dict]:
    """Collect through PRAW only after Reddit has approved this use case."""
    if not REDDIT_ACCESS_APPROVED:
        return []
    if not (REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET and REDDIT_SUBREDDITS):
        return []
    posts = []
    tasks = [
        asyncio.to_thread(_fetch_praw_sync, subreddit, template.format(topic=topic))
        for subreddit in REDDIT_SUBREDDITS
        for template in SEARCH_TEMPLATES[:3]
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for result in results:
        if isinstance(result, list):
            posts.extend(result)

    # Deduplicate by external_id
    seen = set()
    unique = []
    for p in posts:
        if p["external_id"] not in seen:
            seen.add(p["external_id"])
            unique.append(p)

    return unique[:MAX_POSTS_PER_SOURCE]


def _fetch_praw_sync(subreddit: str, query: str) -> list[dict]:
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
        for submission in reddit.subreddit(subreddit).search(
            query, sort="relevance", time_filter="month", limit=25
        ):
            if submission.score < MIN_SCORE_THRESHOLD:
                continue
            results.append({
                "source": "reddit",
                "external_id": f"reddit_{submission.id}",
                "title": submission.title,
                "body": (submission.selftext or "")[:800],
                "url": f"https://reddit.com{submission.permalink}",
                "score": submission.score,
            })
        return results
    except Exception:
        return []
