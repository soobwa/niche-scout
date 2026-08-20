"""Deterministic discovery of winner-remix and near-miss product opportunities."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from urllib.parse import urlparse

from topic_relevance import signal_origin


COMPLAINT_TERMS = {
    "bug", "broken", "connect", "crash", "difficult", "error", "expensive",
    "hard to", "missing", "mobile", "paywall", "paywalled", "problem", "slow",
    "subscription", "unusable", "upload",
}
GAP_TERMS = {
    "alternative", "api", "export", "import", "integration", "looking for",
    "offline", "remote", "self-hosted",
}
FATAL_TERMS = {
    "fraud", "malware", "scam", "stolen", "security breach",
}
TERM_LABELS = {
    "alternative": "поиск альтернативы",
    "api": "доступ к API",
    "broken": "неработающие основные сценарии",
    "connect": "подключение аккаунтов",
    "crash": "вылеты приложения",
    "difficult": "сложный рабочий процесс",
    "error": "ошибки публикации",
    "expensive": "высокая цена",
    "export": "экспорт данных",
    "hard to": "сложность использования",
    "import": "импорт данных",
    "integration": "интеграции",
    "mobile": "мобильный сценарий",
    "offline": "работа без интернета",
    "remote": "удалённое управление",
    "self-hosted": "самостоятельное размещение",
    "slow": "медленная работа",
    "subscription": "подписка",
    "unusable": "невозможность нормально пользоваться",
    "upload": "загрузка медиа",
}


def scout(mode: str, topic: str, posts: list[dict], limit: int = 5) -> list[dict]:
    if mode not in {"winners", "near-miss"}:
        raise ValueError(f"Unsupported market mode: {mode}")

    posts = [post for post in posts if post.get("source") != "reddit"]
    groups: dict[str, list[dict]] = defaultdict(list)
    for post in posts:
        identity = product_identity(post)
        if identity:
            groups[identity].append(post)

    results = []
    for identity, evidence in groups.items():
        result = _evaluate(mode, topic, identity, evidence)
        if result:
            results.append(result)
    return sorted(results, key=lambda row: row["score"], reverse=True)[:limit]


def passes_candidate_gate(hit: dict, score_threshold: int = 65) -> tuple[bool, list[str]]:
    """Require decision-grade evidence instead of relying on the aggregate score."""
    metrics = hit.get("metrics") or {}
    evidence = hit.get("evidence") or []
    origins = {signal_origin(item) for item in evidence}
    blockers = []
    if int(hit.get("score") or 0) < score_threshold:
        blockers.append("score below threshold")
    if len(origins) < 2:
        blockers.append("fewer than two independent origins")
    if int(metrics.get("remaining_demand") or 0) < 6:
        blockers.append("remaining demand is weak")
    if int(metrics.get("fixable_gap") or 0) < 4:
        blockers.append("no concrete fixable gap")
    if int(metrics.get("buildability") or 0) < 4:
        blockers.append("MVP is not concrete enough")
    switching = any(
        term in f"{item.get('title', '')} {item.get('body', '')}".lower()
        for item in evidence
        for term in ("alternative", "switch", "replace", "refund", "abandoned")
    )
    if int(metrics.get("monetization_signal") or 0) < 3 and not switching:
        blockers.append("no payment or switching signal")
    if not str(hit.get("feature_edge") or "").strip():
        blockers.append("missing concrete product edge")
    return not blockers, blockers


def product_identity(post: dict) -> str | None:
    title = str(post.get("title") or "")
    url = str(post.get("url") or "")
    github = re.search(r"github\.com/([^/]+/[^/#?]+)", url)
    if github:
        return github.group(1).removesuffix(".git")
    patterns = (
        r"^\[Abandoned OSS\]\s+([^\s⭐]+)",
        r"^\[Product Hunt\]\s+([^:]+)",
        r"^\[TrustMRR\]\s+([^:]+)",
        r"^\[App Store [^\]]+\]\s+([^:]+)",
    )
    for pattern in patterns:
        match = re.search(pattern, title, re.I)
        if match:
            return match.group(1).strip()
    return None


def _evaluate(mode: str, topic: str, product: str, evidence: list[dict]) -> dict | None:
    combined = " ".join(
        f"{post.get('title', '')} {post.get('body', '')}".lower()
        for post in evidence
    )
    engagement = max((int(post.get("score") or 0) for post in evidence), default=0)
    categories = {str(post.get("category") or "") for post in evidence}
    sources = {str(post.get("source") or "") for post in evidence}
    complaints = sorted(term for term in COMPLAINT_TERMS if term in combined)
    gaps = sorted(term for term in GAP_TERMS if term in combined)
    abandoned = "[abandoned oss]" in combined
    fatal = sorted(term for term in FATAL_TERMS if term in combined)

    if not _evidence_is_product_specific(topic, product, evidence, abandoned):
        return None

    market_proof = min(25, round(math.log10(max(engagement, 1) + 1) * 8) + len(evidence) * 2)
    demand = min(20, len(evidence) * 3 + len(categories & {"Need", "Pain", "Objection"}) * 3)
    gap_score = min(20, len(gaps) * 3 + len(complaints) * 2)
    source_quality = min(15, len(sources) * 5 + (5 if "github" in sources else 0))
    buildability = min(10, sum(term in combined for term in ("api", "import", "export", "remote", "ui")) * 2)
    monetization = min(10, sum(term in combined for term in ("paid", "price", "subscription", "mrr", "revenue")) * 3)

    if mode == "winners":
        if abandoned or engagement < 100 or not (complaints or gaps):
            return None
        score = market_proof + demand + gap_score + source_quality + buildability + monetization
        thesis = (
            f"Рынок продукта {product} уже подтверждён вовлечённостью, но в данных есть "
            f"конкретный незакрытый разрыв: {_human_terms(gaps or complaints)}."
        )
        action = "Не копировать продукт целиком: выбрать один недообслуженный сегмент и проверить новый пакет ценности."
    else:
        if not abandoned and engagement < 30:
            return None
        if not (complaints or gaps or categories & {"Need", "Pain"}):
            return None
        score = market_proof + demand + gap_score + source_quality + buildability + (5 if abandoned else 0)
        thesis = (
            f"{product} получил заметное внимание, но оставил неудовлетворённый спрос. "
            f"Исправимый разрыв: {_human_terms(gaps or complaints)}."
        )
        action = "Проверить, можно ли возродить спрос узким MVP без наследования всей старой архитектуры."

    score = max(0, min(100, score - len(fatal) * 15))
    if score < 45:
        return None
    wedge = _wedge(gaps, complaints)
    positioning = _product_positioning(
        topic, product, evidence, abandoned, gaps, complaints
    )
    return {
        "mode": mode,
        "topic": topic,
        "product": product,
        "score": score,
        "verdict": "ПРОВЕРИТЬ" if score >= 65 else "НАБЛЮДАТЬ",
        "thesis": thesis,
        "segment_wedge": wedge,
        "repackage": f"Сфокусировать предложение на сценарии «{wedge.lower()}» и упростить первый результат.",
        "feature_edge": _feature_edge(gaps, complaints),
        **positioning,
        "do_not_copy": "Бренд, тексты, дизайн и полный набор функций исходного продукта.",
        "next_test": action,
        "metrics": {
            "market_proof": market_proof,
            "remaining_demand": demand,
            "fixable_gap": gap_score,
            "source_quality": source_quality,
            "buildability": buildability,
            "monetization_signal": monetization,
        },
        "evidence": sorted(
            evidence,
            key=lambda post: (int(post.get("relevance") or 0), int(post.get("score") or 0)),
            reverse=True,
        )[:6],
    }


def _wedge(gaps: list[str], complaints: list[str]) -> str:
    terms = gaps or complaints
    if not terms:
        return "один узкий рабочий процесс для конкретного сегмента"
    return f"{_term_label(terms[0])} без лишней настройки для узкого сегмента"


def _feature_edge(gaps: list[str], complaints: list[str]) -> str:
    if gaps:
        return f"Сделать «{_term_label(gaps[0])}» центральной функцией, а не второстепенной настройкой."
    if complaints:
        return f"Устранить подтверждённую проблему «{_term_label(complaints[0])}» в первом пользовательском сценарии."
    return "Сократить путь до первого полезного результата."


def _human_terms(terms: list[str]) -> str:
    return ", ".join(_term_label(term) for term in terms[:4]) if terms else "узкий продуктовый сценарий"


def _term_label(term: str) -> str:
    return TERM_LABELS.get(term, term)


def _product_positioning(
    topic: str,
    product: str,
    evidence: list[dict],
    abandoned: bool,
    gaps: list[str],
    complaints: list[str],
) -> dict:
    combined = " ".join(
        f"{item.get('title', '')} {item.get('body', '')}" for item in evidence
    )
    ratings = [int(value) for value in re.findall(r"Ratings count:\s*([\d,]+)", combined.replace(",", ""), re.I)]
    stars = [int(value) for value in re.findall(r"Stars:\s*([\d,]+)", combined.replace(",", ""), re.I)]
    audience = max(ratings + stars, default=0)
    average_match = re.search(r"Average rating:\s*(\d+(?:\.\d+)?)", combined, re.I)
    average = float(average_match.group(1)) if average_match else 0.0
    recurring_gap = _human_terms(complaints or gaps)

    if abandoned:
        status = "Почти взлетевший или заброшенный продукт"
        why_attention = (
            f"Проект собрал не менее {audience} публичных подтверждений интереса"
            if audience else
            f"Проект получил заметную вовлечённость и несколько связанных запросов"
        )
        why_stalled = (
            f"Разработка остановилась, а пользователи продолжают просить: {recurring_gap}."
        )
        benchmark_takeaway = (
            "Сохранить подтверждённый основной сценарий и существующую аудиторию, "
            "но не наследовать заброшенную архитектуру целиком."
        )
    elif ratings and average >= 4.0:
        status = "Успешный продукт с незакрытым сегментом"
        why_attention = (
            f"Продукт имеет рейтинг {average:.1f}/5 и не менее {audience} оценок, "
            f"то есть рынок и привычка платить уже существуют."
        )
        why_stalled = (
            f"Продукт в целом успешен, но повторяющиеся жалобы показывают слабое место: "
            f"{recurring_gap}. Это не провал всего продукта, а возможность забрать узкий сегмент."
        )
        benchmark_takeaway = (
            f"Взять за ориентир основной сценарий и модель оплаты продукта; "
            f"не копировать его целиком, а улучшить подтверждённое слабое место: {recurring_gap}."
        )
    else:
        status = "Продукт с подтверждённым вниманием и исправимым разрывом"
        why_attention = (
            f"Найдено {len(evidence)} связанных публичных сигналов"
            + (f" и не менее {audience} оценок/звёзд" if audience else "")
            + "."
        )
        why_stalled = f"Повторяющийся незакрытый разрыв: {recurring_gap}."
        benchmark_takeaway = (
            "Сохранить механику, которая уже получила внимание, и отдельно проверить "
            "готовность платить за исправленный сценарий."
        )

    proposed = (
        f"Проверить более узкий продукт в категории «{topic}», который делает "
        f"«{_wedge(gaps, complaints).lower()}» основным обещанием и первым рабочим сценарием."
    )
    return {
        "product_status": status,
        "product_description": (
            f"{product} — существующий продукт в категории «{topic}». "
            f"В анализе использовано {len(evidence)} связанных сигналов пользователей."
        ),
        "why_attention": why_attention,
        "why_stalled": why_stalled,
        "proposed_product": proposed,
        "benchmark_takeaway": benchmark_takeaway,
    }


def _evidence_is_product_specific(
    topic: str, product: str, evidence: list[dict], abandoned: bool
) -> bool:
    """Reject search-engine accidents and unsupported abandoned-repo claims."""
    # A single popular issue or launch post proves neither a recurring gap nor
    # a product opportunity. Require at least two product-specific signals.
    if len(evidence) < 2:
        return False
    if abandoned and str(evidence[0].get("source") or "") == "github":
        repo_urls = [str(item.get("url") or "") for item in evidence]
        has_issue = any("/issues/" in url for url in repo_urls)
        if not has_issue:
            return False

    topic_terms = {
        term for term in re.findall(r"[a-z0-9]+", topic.lower()) if len(term) >= 4
    }
    product_terms = {
        term for term in re.findall(r"[a-z0-9]+", product.lower()) if len(term) >= 4
    }
    concise = " ".join(
        f"{item.get('title', '')} {str(item.get('body') or '')[:1200]}".lower()
        for item in evidence
    )
    concise_terms = set(re.findall(r"[a-z0-9]+", concise))
    topic_match = topic_terms.intersection(concise_terms)
    product_topic_match = any(
        topic_term.endswith(product_term) or product_term.endswith(topic_term)
        for topic_term in topic_terms
        for product_term in product_terms
        if min(len(topic_term), len(product_term)) >= 6
    )
    if topic_terms and not topic_match and not product_topic_match:
        return False
    if not product_terms:
        return False
    return True
