"""
Lightweight monitoring for watched niches.

Radar runs collect + classify + trend scoring without full idea synthesis by
default. It is designed for daily cron/timer execution; full scans should only
run when the radar finds enough fresh signal.
"""

from __future__ import annotations

import asyncio
import re
from collections import Counter
from datetime import UTC, datetime

import analyzer
import database as db
import opportunities
from topic_relevance import adjust_relevance, is_topic_relevant, signal_origin

STOPWORDS = {
    "about", "after", "again", "against", "also", "with", "without", "that",
    "this", "these", "those", "from", "into", "your", "have", "has", "was",
    "were", "what", "when", "where", "which", "while", "would", "could",
    "should", "using", "user", "users", "tool", "tools", "app", "apps",
    "feature", "features", "request", "support", "github", "stack",
    "overflow", "reddit", "need", "needs", "issue", "problem",
    "about", "after", "apple", "both", "button", "called", "currently", "first",
    "here", "html", "meteor", "page", "powerpoint", "question", "really",
    "screen", "text", "time", "want", "window",
    "answer", "answered", "answers", "code", "data", "display", "file",
    "function", "google", "http", "https", "javascript", "like", "line",
    "tags", "true", "false",
    "store", "review", "reviews", "rating", "ratings", "average", "count",
    "price", "seller", "free", "paid", "star", "stars", "iphone", "ipad",
    "video", "videos", "record", "recording", "make", "made", "they", "them",
    "because", "every", "work", "works", "used", "very", "just", "even",
    "does", "more", "then", "once", "read", "reading", "note", "notes",
    "there", "some", "only", "other", "than", "such", "many", "most", "much",
    "well", "will", "can", "cannot", "cant", "into", "onto", "over", "under",
    "service", "application", "platform", "server", "hosted", "self",
    "describe", "solution",
    "type", "value", "pixel", "point", "year", "never", "related", "please",
}


async def run_topic(
    topic: str,
    sources: str | None,
    collect_func,
    *,
    limit: int = 120,
    relevance_threshold: int = 7,
    synthesize_threshold: int = 6,
    run_type: str = "radar",
) -> dict:
    posts, counts = await collect_func(topic, sources)
    source_health = dict(getattr(collect_func, "last_health", {}) or {})
    posts = opportunities.semantic_dedupe(posts)
    if limit and len(posts) > limit:
        posts = sorted(posts, key=lambda p: int(p.get("score") or 0), reverse=True)[:limit]

    heuristic_before = int(analyzer.get_runtime_stats().get("heuristic_classifications") or 0)
    classified = await _classify_and_save(topic, posts)
    heuristic_after = int(analyzer.get_runtime_stats().get("heuristic_classifications") or 0)
    heuristic_classifications = max(0, heuristic_after - heuristic_before)
    new_posts = [post for post in classified if post.get("_is_new")]
    high_relevance = [
        post for post in classified
        if _is_strong_signal(topic, post, relevance_threshold)
    ]
    new_high_relevance = [
        post for post in new_posts
        if _is_strong_signal(topic, post, relevance_threshold)
    ]
    avg_relevance = (
        sum(int(post.get("relevance") or 0) for post in classified) / len(classified)
        if classified else 0
    )
    non_reddit = [post for post in classified if post.get("source") != "reddit"]
    top_sources = _top_sources(non_reddit, limit=10)
    top_keywords = _top_keywords(topic, high_relevance or non_reddit, limit=12)
    new_signal_origins = {signal_origin(post) for post in new_high_relevance}
    model_quality_ok = _model_quality_ok(heuristic_classifications, len(classified))
    cluster_runs = opportunities.cluster_posts(topic, high_relevance)
    for cluster in cluster_runs:
        previous = await db.get_latest_opportunity_run(cluster["fingerprint"])
        windows = await db.get_opportunity_window_stats(cluster["fingerprint"])
        cluster["new_signals"] = sum(
            bool(post.get("_is_new")) and opportunities.classify_cluster(post)[0] == cluster["key"]
            for post in high_relevance
        )
        cluster["signal_velocity"] = cluster["new_signals"] - int(
            (previous or {}).get("new_signals") or 0
        )
        cluster["trend_windows"] = windows
        cluster["rolling_new_30d"] = windows["new_30d"] + cluster["new_signals"]
        await db.save_opportunity_run(
            topic=topic,
            fingerprint=cluster["fingerprint"],
            opportunity_key=cluster["key"],
            signals_count=cluster["signals_count"],
            origins_count=cluster["origins_count"],
            new_signals=cluster["new_signals"],
            score=cluster["score"],
        )
    opportunity = _select_rolling_candidate(cluster_runs)
    should_synthesize = bool(opportunity) and model_quality_ok

    run_id = await db.save_trend_run(
        topic=topic,
        run_type=run_type,
        sources=",".join(counts.keys()),
        posts_collected=len(classified),
        new_posts=len(new_posts),
        high_relevance=len(high_relevance),
        avg_relevance=round(avg_relevance, 2),
        top_keywords=top_keywords,
        top_sources=top_sources,
        should_synthesize=should_synthesize,
        source_health=source_health,
    )
    candidate_id = None
    candidate_is_new = False
    if should_synthesize:
        approval_gate = opportunities.candidate_approval_gate({
            "topic": topic,
            "evidence": opportunity["evidence"],
            "metrics": opportunity["metrics"],
        })
        if not approval_gate["passed"]:
            should_synthesize = False
            opportunity["approval_gate"] = approval_gate
    if should_synthesize:
        outcome_adjustment = await db.get_outcome_adjustment(opportunity["key"])
        opportunity["outcome_adjustment"] = outcome_adjustment
        opportunity["score"] = max(0, min(100, opportunity["score"] + outcome_adjustment))
        candidate_id, candidate_is_new = await db.upsert_project_candidate(
            topic=topic,
            reason=(
                f"{opportunity['signals_count']} согласованных сигналов кластера "
                f"из {opportunity['origins_count']} независимых источников"
            ),
            evidence=opportunity["evidence"],
            trend_run_id=run_id,
            opportunity_key=opportunity["key"],
            opportunity_title=opportunity["title"],
            fingerprint=opportunity["fingerprint"],
            metrics=opportunity["metrics"],
            claims=opportunity["claims"],
            score=opportunity["score"],
            score_details={
                "components": opportunity["score_components"],
                "penalties": opportunity["score_penalties"],
                "outcome_adjustment": outcome_adjustment,
                "trend_windows": opportunity.get("trend_windows") or {},
            },
        )
    await db.touch_watch_topic(topic)

    return {
        "id": run_id,
        "topic": topic,
        "created_at": _utc_now(),
        "sources": counts,
        "source_health": source_health,
        "posts_collected": len(classified),
        "new_posts": len(new_posts),
        "new_high_relevance": len(new_high_relevance),
        "new_signal_origins": len(new_signal_origins),
        "heuristic_classifications": heuristic_classifications,
        "model_quality": "ok" if model_quality_ok else "degraded",
        "high_relevance": len(high_relevance),
        "avg_relevance": round(avg_relevance, 2),
        "top_keywords": top_keywords,
        "top_sources": top_sources,
        "should_synthesize": should_synthesize,
        "candidate_id": candidate_id,
        "candidate_is_new": candidate_is_new,
        "opportunity": opportunity,
    }


async def run_watchlist(
    collect_func,
    *,
    limit: int = 120,
    relevance_threshold: int = 7,
    synthesize_threshold: int = 6,
    run_type: str = "daily",
) -> dict:
    topics = await db.get_watch_topics(active_only=True)
    results = []
    for item in topics:
        result = await run_topic(
            topic=item["topic"],
            sources=item.get("sources"),
            collect_func=collect_func,
            limit=limit,
            relevance_threshold=relevance_threshold,
            synthesize_threshold=synthesize_threshold,
            run_type=run_type,
        )
        result["priority"] = item.get("priority", 5)
        result["cadence"] = item.get("cadence", "daily")
        result["full_scan_enabled"] = bool(item.get("full_scan"))
        results.append(result)

    return {
        "created_at": _utc_now(),
        "topics_count": len(topics),
        "results": results,
    }


async def _classify_and_save(topic: str, posts: list[dict]) -> list[dict]:
    classified = []
    batch_size = 20
    for i in range(0, len(posts), batch_size):
        batch = posts[i:i + batch_size]
        labels = await analyzer.classify_batch(batch, topic)
        for post, (category, relevance) in zip(batch, labels):
            relevance = adjust_relevance(topic, post, relevance)
            post["category"] = category
            post["relevance"] = relevance
            inserted_id = await db.save_post(
                source=post["source"],
                external_id=post["external_id"],
                topic=topic,
                title=post["title"],
                body=post.get("body", ""),
                url=post.get("url", ""),
                score=post.get("score", 0),
                category=category,
                relevance=relevance,
            )
            post["_is_new"] = bool(inserted_id)
            classified.append(post)
        if i + batch_size < len(posts):
            await asyncio.sleep(1)
    return classified


def _top_sources(posts: list[dict], limit: int) -> list[dict]:
    ranked = sorted(
        posts,
        key=lambda p: (int(p.get("relevance") or 0), int(p.get("score") or 0)),
        reverse=True,
    )
    return [
        {
            "source": post.get("source", ""),
            "category": post.get("category", ""),
            "title": post.get("title", ""),
            "url": post.get("url", ""),
            "score": post.get("score", 0),
            "relevance": post.get("relevance", 0),
            "is_new": bool(post.get("_is_new")),
        }
        for post in ranked[:limit]
    ]


def _should_synthesize(new_high_relevance: list[dict], threshold: int) -> bool:
    minimum_strong = max(3, threshold // 2)
    origins = {signal_origin(post) for post in new_high_relevance}
    return len(new_high_relevance) >= minimum_strong and len(origins) >= 2


def _is_strong_signal(topic: str, post: dict, threshold: int = 7) -> bool:
    """Require a concrete product problem, not merely a high LLM score."""
    if int(post.get("relevance") or 0) < threshold:
        return False
    if post.get("category") not in {"Pain", "Need", "Objection", "Fear"}:
        return False
    if not is_topic_relevant(topic, post):
        return False
    cluster, strength = opportunities.classify_cluster(post)
    return bool(cluster) and int(strength or 0) > 0


def _select_rolling_candidate(cluster_runs: list[dict]) -> dict | None:
    candidates = [
        cluster for cluster in cluster_runs
        if int(cluster.get("new_signals") or 0) > 0
        and int(cluster.get("rolling_new_30d") or 0) >= 3
        and int(cluster.get("origins_count") or 0) >= 2
        and int(cluster.get("score") or 0) >= 65
        and int((cluster.get("metrics") or {}).get("demand_score") or 0) >= 7
        and int((cluster.get("metrics") or {}).get("buildability_score") or 0) >= 5
        and (
            int((cluster.get("metrics") or {}).get("switching_score") or 0) >= 4
            or int((cluster.get("metrics") or {}).get("payment_score") or 0) >= 3
        )
    ]
    return max(
        candidates,
        key=lambda cluster: (cluster["score"], cluster["rolling_new_30d"]),
        default=None,
    )


def _model_quality_ok(heuristic_classifications: int, total: int) -> bool:
    if total <= 0:
        return True
    return heuristic_classifications / total <= 0.10


def _top_keywords(topic: str, posts: list[dict], limit: int) -> list[str]:
    counter = Counter()
    topic_terms = {
        word.lower()
        for word in re.findall(r"[a-zA-Z][a-zA-Z0-9_-]{3,}", topic)
    }
    for post in posts:
        text = f"{post.get('title', '')} {post.get('body', '')}".lower()
        for word in re.findall(r"[a-zA-Z][a-zA-Z0-9_-]{3,}", text):
            if word not in STOPWORDS and word not in topic_terms:
                counter[word] += 1
    return [word for word, _ in counter.most_common(limit)]


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
