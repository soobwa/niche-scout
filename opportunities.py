"""Deterministic opportunity clustering and evidence scoring."""

from __future__ import annotations

import hashlib
import math
import re
from collections import defaultdict

from topic_relevance import adjust_relevance, signal_origin


CLUSTERS = {
    "remote_control": {
        "label": "Удалённое управление и production-интеграции",
        "terms": ("remote control", "remote controlling", "rest api", "websocket", "bitfocus", "companion", "master-slave", "multi-instance", "osc", "mos protocol"),
    },
    "pricing_paywall": {
        "label": "Подписка, paywall и скрытые платежи",
        "terms": ("subscription", "paywall", "paywalled", "too expensive", "pricing", "charged", "refund", "ads even", "force you into subscribing"),
    },
    "reliability": {
        "label": "Стабильность и критические ошибки",
        "terms": ("crash", "crashes", "bug", "bugs", "broken", "doesn't work", "does not work", "unstable", "disconnect", "restart", "glitch", "freez", "stuck"),
    },
    "sync_collaboration": {
        "label": "Синхронизация и совместная работа",
        "terms": ("sync", "synchroniz", "multiple devices", "multi-device", "collaboration", "shared script", "live cue"),
    },
    "integrations_api": {
        "label": "API и интеграции",
        "terms": (" api", "integration", "webhook", "plugin", "extension", "protocol"),
    },
    "privacy_self_hosting": {
        "label": "Приватность и self-hosting",
        "terms": ("privacy", "self-hosted", "self hosted", "local-first", "local first", "own server", "camera or mic", "tracking"),
    },
    "usability_customization": {
        "label": "UX и настройка рабочего процесса",
        "terms": ("font", "resize", "margin", "mirror", "mirroring", "scroll speed", "autoscroll", "auto-scroll", "customiz", "interface", "not efficient"),
    },
    "performance_scalability": {
        "label": "Производительность и масштабирование",
        "terms": ("slow", "performance", "latency", "scalab", "high cpu", "memory", "clickhouse"),
    },
    "data_portability": {
        "label": "Импорт, экспорт и переносимость данных",
        "terms": ("export", "import", "migration", "portability", "backup", "restore", "csv", "json"),
    },
}

DEMAND_TERMS = ("looking for", "need", "wish", "feature request", "is there", "please add", "support for", "alternative to")
SWITCHING_TERMS = ("alternative", "switch", "replace", "uninstall", "refund", "paywall", "removed features", "abandoned")
PAYMENT_TERMS = ("paid", "price", "pricing", "subscription", "buy", "purchase", "charged", "refund", "premium")
BUILDABLE_TERMS = ("api", "integration", "support", "import", "export", "remote", "control", "font", "sync", "deploy")


def cluster_posts(topic: str, posts: list[dict]) -> list[dict]:
    grouped: dict[str, list[dict]] = defaultdict(list)
    for post in posts:
        key, strength = classify_cluster(post)
        if key:
            enriched = dict(post)
            enriched["cluster"] = key
            enriched["cluster_strength"] = strength
            grouped[key].append(enriched)

    opportunities = []
    for key, cluster_posts_ in grouped.items():
        origins = {signal_origin(post) for post in cluster_posts_}
        metrics = score_dimensions(cluster_posts_)
        label = CLUSTERS[key]["label"]
        evidence = sorted(
            cluster_posts_,
            key=lambda post: (
                int(post.get("cluster_strength") or 0),
                int(post.get("relevance") or 0),
                math.log1p(max(0, int(post.get("score") or 0))),
            ),
            reverse=True,
        )
        scoring = score_opportunity(cluster_posts_, metrics, len(origins))
        opportunities.append({
            "key": key,
            "title": f"{topic}: {label}",
            "label": label,
            "fingerprint": opportunity_fingerprint(topic, key),
            "signals_count": len(cluster_posts_),
            "origins_count": len(origins),
            "metrics": metrics,
            "score": scoring["score"],
            "score_components": scoring["components"],
            "score_penalties": scoring["penalties"],
            "evidence": [_evidence_row(post) for post in evidence[:8]],
            "claims": [{
                "claim": _claim_for_cluster(topic, key),
                "support_count": len(cluster_posts_),
                "origin_count": len(origins),
                "evidence": [_evidence_row(post) for post in evidence[:5]],
                "status": "supported" if len(cluster_posts_) >= 3 and len(origins) >= 2 else "hypothesis",
            }],
        })
    return sorted(
        opportunities,
        key=lambda item: (
            item["score"],
            item["metrics"]["demand_score"],
            item["origins_count"],
            item["signals_count"],
            item["metrics"]["pain_score"],
        ),
        reverse=True,
    )


def semantic_dedupe(posts: list[dict], threshold: float = 0.86) -> list[dict]:
    """Collapse near-identical evidence while preserving the strongest record."""
    ranked = sorted(
        posts,
        key=lambda post: (int(post.get("relevance") or 0), int(post.get("score") or 0)),
        reverse=True,
    )
    kept: list[dict] = []
    signatures: list[set[str]] = []
    for post in ranked:
        signature = _signature(post)
        duplicate = False
        if len(signature) >= 5:
            for previous in signatures:
                similarity = len(signature & previous) / max(1, len(signature | previous))
                if similarity >= threshold:
                    duplicate = True
                    break
        if not duplicate:
            kept.append(post)
            signatures.append(signature)
    return kept


def select_actionable_opportunity(topic: str, posts: list[dict]) -> dict | None:
    for opportunity in cluster_posts(topic, posts):
        if opportunity["signals_count"] >= 3 and opportunity["origins_count"] >= 2:
            return opportunity
    return None


def is_direct_demand_evidence(topic: str, post: dict, threshold: int = 7) -> bool:
    """Return true only for evidence that can support an approval decision."""
    category = str(post.get("category") or "")
    if category not in {"Pain", "Fear", "Need", "Objection"}:
        return False
    relevance = adjust_relevance(topic, post, int(post.get("relevance") or 0))
    if relevance < threshold:
        return False
    return classify_cluster(post)[0] is not None


def candidate_approval_gate(candidate: dict) -> dict:
    """Revalidate stored evidence before spending LLM or human review time."""
    topic = str(candidate.get("topic") or "")
    evidence = candidate.get("evidence") or []
    mode = (candidate.get("score_details") or {}).get("market_mode")
    if mode == "repository_momentum":
        direct = [
            item for item in evidence
            if str(item.get("source") or "") in {"github", "github_discussions", "gitlab"}
            and str(item.get("category") or "") in {"Pain", "Need", "Objection"}
            and int(item.get("score") or 0) >= 3
        ]
    else:
        direct = [item for item in evidence if is_direct_demand_evidence(topic, item)]
    origins = {signal_origin(item) for item in direct}
    metrics = candidate.get("metrics") or {}
    blockers = []
    if len(direct) < 3:
        blockers.append(f"только {len(direct)} прямых сигналов спроса; требуется минимум 3")
    minimum_origins = 1 if mode == "repository_momentum" else 2
    if len(origins) < minimum_origins:
        blockers.append(
            f"только {len(origins)} независимых источников; требуется минимум {minimum_origins}"
        )
    if int(metrics.get("demand_score") or 0) < 7:
        blockers.append("оценка спроса ниже 7/10")
    if int(metrics.get("buildability_score") or 0) < 5:
        blockers.append("MVP недостаточно конкретен для быстрой проверки")
    return {
        "passed": not blockers,
        "blockers": blockers,
        "direct_evidence": direct,
        "direct_count": len(direct),
        "origins_count": len(origins),
        "origins": sorted(origins),
    }


def classify_cluster(post: dict) -> tuple[str | None, int]:
    text = _text(post)
    title = str(post.get("title") or "").lower()
    ranked = []
    for key, config in CLUSTERS.items():
        title_hits = sum(1 for term in config["terms"] if term in title)
        body_hits = sum(1 for term in config["terms"] if term in text)
        # One incidental word in a long review is not enough to support a
        # product claim. Accept a direct title match or two distinct body terms.
        if title_hits or body_hits >= 2:
            ranked.append((title_hits * 3 + body_hits, key))
    if not ranked:
        return None, 0
    hits, key = max(ranked)
    return key, hits


def score_dimensions(posts: list[dict]) -> dict:
    total = max(1, len(posts))
    pain = sum(post.get("category") == "Pain" for post in posts)
    demand = sum(post.get("category") == "Need" or _contains(post, DEMAND_TERMS) for post in posts)
    switching = sum(_contains(post, SWITCHING_TERMS) for post in posts)
    payment = sum(_contains(post, PAYMENT_TERMS) for post in posts)
    buildable = sum(_contains(post, BUILDABLE_TERMS) for post in posts)
    return {
        "pain_score": _ratio_score(pain, total),
        "demand_score": _ratio_score(demand, total),
        "switching_score": _ratio_score(switching, total),
        "payment_score": _ratio_score(payment, total),
        "buildability_score": _ratio_score(buildable, total),
    }


def score_opportunity(posts: list[dict], metrics: dict, origins_count: int) -> dict:
    """Transparent 100-point score; no LLM-provided numbers are accepted."""
    sources_count = len({post.get("source") for post in posts if post.get("source")})
    avg_relevance = sum(int(post.get("relevance") or 0) for post in posts) / max(1, len(posts))
    avg_engagement = sum(math.log1p(max(0, int(post.get("score") or 0))) for post in posts) / max(1, len(posts))
    has_freshness_markers = any("_is_new" in post for post in posts)
    fresh_count = sum(bool(post.get("_is_new")) for post in posts)
    freshness_ratio = (
        fresh_count / len(posts)
        if has_freshness_markers
        else 1.0
    )
    objection_or_pain = sum(post.get("category") in {"Pain", "Objection"} for post in posts) / max(1, len(posts))
    components = {
        "demand": round(metrics["demand_score"] / 10 * 25, 1),
        "evidence_diversity": round(min(1.0, origins_count / 4) * 20, 1),
        "recency": round(freshness_ratio * 15, 1),
        "engagement": round(min(1.0, avg_engagement / 4) * 10, 1),
        "competitor_weakness": round(objection_or_pain * 10, 1),
        "buildability": round(metrics["buildability_score"] / 10 * 10, 1),
        "monetization": round(metrics["payment_score"] / 10 * 10, 1),
    }
    penalties = []
    if sources_count <= 1:
        penalties.append({"reason": "только один тип источника", "points": 10})
    if origins_count <= 1:
        penalties.append({"reason": "только один независимый origin", "points": 15})
    if all(post.get("category") == "Need" for post in posts):
        penalties.append({"reason": "только feature requests без подтверждённой боли", "points": 10})
    if avg_relevance < 7:
        penalties.append({"reason": "низкая средняя релевантность", "points": 10})
    score = round(sum(components.values()) - sum(item["points"] for item in penalties))
    return {"score": max(0, min(100, score)), "components": components, "penalties": penalties}


def evaluate_candidate(candidate: dict) -> dict:
    metrics = candidate.get("metrics") or {}
    score = int(candidate.get("score") or 0)
    claims = candidate.get("claims") or []
    supported_claims = sum(claim.get("status") == "supported" for claim in claims)
    demand = int(metrics.get("demand_score") or 0)
    payment = int(metrics.get("payment_score") or 0)
    buildability = int(metrics.get("buildability_score") or 0)
    blockers = []
    if demand < 7:
        blockers.append("спрос ниже 7/10")
    if supported_claims < 1:
        blockers.append("нет тезиса с прямым подтверждением")
    if payment < 3:
        blockers.append("нет достаточных признаков готовности платить")
    if buildability < 5:
        blockers.append("MVP недостаточно конкретен для быстрой реализации")
    alpha_blockers = [
        blocker for blocker in blockers
        if "готовности платить" not in blocker
    ]
    if score >= 75 and not blockers:
        verdict = "GO"
    elif score >= 70 and demand >= 7 and buildability >= 5 and not alpha_blockers:
        verdict = "ALPHA_GO"
    elif score >= 50 and demand >= 5 and supported_claims:
        verdict = "HOLD"
    else:
        verdict = "REJECT"
    confidence = min(95, max(25, score + supported_claims * 3 - len(blockers) * 4))
    checklist = [
        {"item": "Минимум три прямых evidence", "passed": any(int(c.get("support_count") or 0) >= 3 for c in claims)},
        {"item": "Минимум два независимых origin", "passed": any(int(c.get("origin_count") or 0) >= 2 for c in claims)},
        {"item": "Спрос не ниже 7/10", "passed": demand >= 7},
        {"item": "Признаки готовности платить не ниже 3/10", "passed": payment >= 3},
        {"item": "Реализуемость MVP не ниже 5/10", "passed": buildability >= 5},
        {"item": "Все сохранённые evidence-ссылки проверены человеком", "passed": bool(candidate.get("evidence_reviewed_at"))},
        {"item": "Проведено минимум пять интервью", "passed": False},
    ]
    conditions = []
    if verdict != "GO":
        conditions.extend(blockers)
        conditions.extend([
            item["item"] for item in checklist
            if not item["passed"] and (
                "человеком" in item["item"] or "интервью" in item["item"]
            )
        ])
    return {
        "verdict": verdict,
        "confidence": confidence,
        "score": score,
        "blockers": blockers,
        "conditions_to_go": list(dict.fromkeys(conditions)),
        "checklist": checklist,
    }


def opportunity_fingerprint(topic: str, cluster_key: str) -> str:
    normalized = re.sub(r"[^a-z0-9а-яё]+", "-", f"{topic}-{cluster_key}".lower()).strip("-")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]


def _ratio_score(count: int, total: int) -> int:
    return min(10, round((count / total) * 10 + min(2, math.log2(count + 1))))


def _claim_for_cluster(topic: str, key: str) -> str:
    return f"Пользователям в нише «{topic}» требуется решение проблемы: {CLUSTERS[key]['label'].lower()}."


def _evidence_row(post: dict) -> dict:
    return {
        "source": post.get("source", ""),
        "external_id": post.get("external_id", ""),
        "category": post.get("category", ""),
        "title": post.get("title", ""),
        "url": post.get("url", ""),
        "score": post.get("score", 0),
        "relevance": post.get("relevance", 0),
        "origin": signal_origin(post),
    }


def _contains(post: dict, terms: tuple[str, ...]) -> bool:
    text = _text(post)
    return any(term in text for term in terms)


def _text(post: dict) -> str:
    return " ".join((str(post.get("title") or ""), str(post.get("body") or ""))).lower()


def _signature(post: dict) -> set[str]:
    stop = {"this", "that", "with", "from", "have", "does", "your", "about", "the", "and", "for", "not", "but", "app", "tool"}
    return {
        word for word in re.findall(r"[a-zа-яё0-9]{3,}", _text(post))
        if word not in stop
    }
