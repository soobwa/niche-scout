"""
Claude-powered analyzer.

Step 1 — classify: labels each post as Pain / Fear / Need / Objection
Step 2 — synthesize: generates a structured product opportunity brief
"""

import asyncio
import json
import logging
import math
import re

from database import save_classification_retry, save_post, save_idea
from llm import complete_json
from config import OUTPUT_LANGUAGE
from topic_relevance import adjust_relevance

logger = logging.getLogger(__name__)

RUNTIME_STATS = {
    "batch_failures": 0,
    "single_failures": 0,
    "heuristic_classifications": 0,
    "project_plan_fallbacks": 0,
    "classification_retries": 0,
    "circuit_open": 0,
}


def reset_runtime_stats() -> None:
    for key in RUNTIME_STATS:
        RUNTIME_STATS[key] = 0


def get_runtime_stats() -> dict:
    return dict(RUNTIME_STATS)

# ── Classification ──────────────────────────────────────────────────────────

CLASSIFY_SYSTEM = """You are a product researcher evaluating signals for one explicit research topic.
Classify the given post into exactly ONE category:
- Pain: user describes a problem, frustration, or thing that doesn't work
- Fear: user expresses worry about privacy, lock-in, cost, reliability
- Need: user describes something they are looking for or wish existed
- Objection: user explains why they haven't bought or switched to existing solutions

Reply with a single JSON object: {"category": "Pain|Fear|Need|Objection", "relevance": 0-10}
relevance = how useful this post is specifically for the supplied RESEARCH TOPIC.
Keyword collisions and adjacent domains must score 0-2. Example: Azure Synapse
Analytics is not evidence for self-hosted web analytics; generic scrolling code
is not evidence for teleprompter demand.
No explanation, just JSON."""

CLASSIFY_BATCH_SYSTEM = """You are a product researcher evaluating signals for one explicit research topic.
Classify each post into exactly ONE category:
- Pain: user describes a problem, frustration, or thing that doesn't work
- Fear: user expresses worry about privacy, lock-in, cost, reliability
- Need: user describes something they are looking for or wish existed
- Objection: user explains why they haven't bought or switched to existing solutions

Return a valid JSON array only. Each item must be:
{"index": 0, "category": "Pain|Fear|Need|Objection", "relevance": 0-10}

Relevance is to the supplied RESEARCH TOPIC, not general product research value.
Keyword collisions and adjacent domains must score 0-2. Do not return indices
that are absent from the input and return exactly one item per input index.
Use the index from the input. No markdown, no explanation."""


async def classify_post(title: str, body: str, topic: str = "") -> tuple[str, int]:
    """Returns (category, relevance_score)."""
    text = f"RESEARCH TOPIC: {topic}\n\nTitle: {title}\n\nBody: {(body or '')[:500]}"
    try:
        data = await complete_json(
            max_tokens=60,
            system=CLASSIFY_SYSTEM,
            user=text,
        )
        return _clean_category(data.get("category")), _clean_relevance(data.get("relevance"))
    except Exception as exc:
        logger.warning("Single post classification failed: %s", exc)
        RUNTIME_STATS["single_failures"] += 1
        RUNTIME_STATS["heuristic_classifications"] += 1
        return _heuristic_classify(title, body)


async def classify_batch(posts: list[dict], topic: str = "") -> list[tuple[str, int]]:
    """Classify posts, recursively shrinking malformed batches before fallback."""
    # Reddit content is never sent to a third-party LLM. Its limited metadata is
    # classified locally under the documented Reddit data-use policy.
    if any(post.get("source") == "reddit" for post in posts):
        results = []
        non_reddit = [post for post in posts if post.get("source") != "reddit"]
        remote_labels = await classify_batch(non_reddit, topic) if non_reddit else []
        remote_iter = iter(remote_labels)
        for post in posts:
            if post.get("source") == "reddit":
                RUNTIME_STATS["heuristic_classifications"] += 1
                category, relevance = _heuristic_classify(post.get("title", ""), post.get("body", ""))
                results.append((category, min(5, relevance)))
            else:
                results.append(next(remote_iter))
        return results
    if RUNTIME_STATS["circuit_open"]:
        await save_classification_retry(topic, posts, "LLM circuit breaker open")
        RUNTIME_STATS["classification_retries"] += 1
        RUNTIME_STATS["heuristic_classifications"] += len(posts)
        return [_heuristic_classify(p.get("title", ""), p.get("body", "")) for p in posts]
    try:
        return await _classify_batch_llm(posts, topic)
    except Exception as exc:
        logger.warning("Batch classification failed: %s", exc)
        RUNTIME_STATS["batch_failures"] += 1
        return await _classify_smaller_batches(posts, topic, exc)


async def _classify_smaller_batches(
    posts: list[dict], topic: str, original_exc: Exception
) -> list[tuple[str, int]]:
    """Retry down to small batches so one malformed response does not poison ten posts."""
    if len(posts) <= 5:
        return await _queue_and_heuristic(topic, posts, original_exc)
    midpoint = len(posts) // 2
    results = []
    for part in (posts[:midpoint], posts[midpoint:]):
        try:
            results.extend(await _classify_batch_llm(part, topic))
        except Exception as exc:
            results.extend(await _classify_smaller_batches(part, topic, exc))
    return results


async def _classify_batch_llm(posts: list[dict], topic: str) -> list[tuple[str, int]]:
    payload = [
        {
            "index": i,
            "source": p.get("source", ""),
            "title": p.get("title", "")[:300],
            "body": (p.get("body") or "")[:700],
            "score": p.get("score", 0),
        }
        for i, p in enumerate(posts)
    ]
    last_count = 0
    for attempt in range(2):
        retry_note = (
            "\nSTRICT RETRY: return exactly one item for every input index 0 through "
            f"{len(posts) - 1}." if attempt else ""
        )
        data = await complete_json(
            max_tokens=max(500, len(posts) * 80),
            system=CLASSIFY_BATCH_SYSTEM,
            user=(
                f"RESEARCH TOPIC: {topic}\n\nPOSTS:\n"
                + json.dumps(payload, ensure_ascii=False)
                + retry_note
            ),
        )
        by_index = {}
        for item in data if isinstance(data, list) else []:
            index = int(item.get("index", -1))
            if not 0 <= index < len(posts):
                continue
            by_index[index] = (
                _clean_category(item.get("category")),
                _clean_relevance(item.get("relevance")),
            )
        last_count = len(by_index)
        if last_count == len(posts):
            return [by_index[i] for i in range(len(posts))]
    raise ValueError(f"batch returned {last_count} of {len(posts)} valid items")


async def classify_batch_strict(posts: list[dict], topic: str = "") -> list[tuple[str, int]]:
    """Classify a retry batch without creating another retry row or using heuristics."""
    if any(post.get("source") == "reddit" for post in posts):
        return await classify_batch(posts, topic)
    results = []
    for index in range(0, len(posts), 10):
        results.extend(await _classify_batch_llm(posts[index:index + 10], topic))
    return results


async def _queue_and_heuristic(topic: str, posts: list[dict], exc: Exception) -> list[tuple[str, int]]:
    await save_classification_retry(topic, posts, str(exc))
    RUNTIME_STATS["classification_retries"] += 1
    RUNTIME_STATS["heuristic_classifications"] += len(posts)
    if RUNTIME_STATS["classification_retries"] >= 2:
        RUNTIME_STATS["circuit_open"] = 1
    return [_heuristic_classify(p.get("title", ""), p.get("body", "")) for p in posts]


def _heuristic_classify(title: str, body: str) -> tuple[str, int]:
    """Cheap fallback when LLM credentials are absent or temporarily unavailable."""
    text = f"{title} {body}".lower()
    pain_terms = {
        "bug", "bugs", "broken", "crash", "crashes", "does not work", "doesn't work",
        "unusable", "slow", "lag", "glitch", "error", "issue", "problem", "unstable",
        "annoying", "confusing", "hard to", "missing", "removed", "paywalled",
    }
    fear_terms = {
        "privacy", "private", "lock-in", "vendor lock", "security", "reliable",
        "reliability", "afraid", "worry", "concern", "offline", "local data",
    }
    objection_terms = {
        "expensive", "subscription", "price", "pricing", "paid", "paywall",
        "refund", "ads", "advertise", "uninstall", "switch", "alternative",
    }
    need_terms = {
        "looking for", "need", "wish", "feature request", "is there", "support",
        "integration", "api", "export", "import", "sync", "remote", "control",
    }

    scores = {
        "Pain": sum(1 for term in pain_terms if term in text),
        "Fear": sum(1 for term in fear_terms if term in text),
        "Objection": sum(1 for term in objection_terms if term in text),
        "Need": sum(1 for term in need_terms if term in text),
    }
    category = max(scores, key=scores.get)
    hits = scores[category]
    if hits == 0:
        category = "Need"
    relevance = min(8, 3 + hits + (1 if len(text) > 350 else 0))
    if "rating: 1/5" in text or "1★" in text:
        relevance = max(relevance, 7)
    return category, relevance


# ── Synthesis ────────────────────────────────────────────────────────────────

SYNTHESIZE_SYSTEM = """You are a senior product strategist and market researcher.

Given a collection of real user posts and product/startup signals (from Reddit,
App Store, Hacker News, GitHub, Dev.to, Stack Overflow, Product Hunt, X,
TrustMRR, and related public sources),
your job is to identify ONE specific product opportunity that is undervalued,
underserved, or ready to be disrupted.

Evidence discipline:
- Base every claim on the provided posts.
- Do not introduce technologies, integrations, competitors, or features unless
  they appear in the evidence or are a direct minimal implementation of a
  requested feature.
- Do not make claims about a competitor's license, pricing, privacy, or platform
  support unless the evidence explicitly supports that claim.
- Do not name specific implementation providers such as Whisper, OpenAI,
  Pipewire, Spout, or Syphon unless they appear in the evidence. Use generic
  wording like "local speech recognition" or "video output integration" instead.
- Prefer specific repeated signals over broad speculative product ideas.
- If evidence is thin, narrow the opportunity instead of inventing scope.

Focus on opportunities of these types (pick the most fitting):
- revive_oss: an abandoned open-source project with clear user demand
- improve_paid: a paid product users hate — can be made better or cheaper
- new_niche: a gap where no good modern solution exists
- free_alternative: a paid tool that could be replaced with a free/open-source one

Reply with a valid JSON object ONLY — no markdown, no explanation:
{
  "title": "Short catchy opportunity name",
  "type": "revive_oss | improve_paid | new_niche | free_alternative",
  "summary": "2-3 sentence description of the opportunity",
  "pain_points": ["top pain 1", "top pain 2", "top pain 3"],
  "opportunity": "What specifically you should build and why now",
  "competitors": ["competitor 1", "competitor 2"],
  "two_percent_edge": "The ONE thing competitors do wrong that you can fix"
}"""

PROJECT_PLAN_SYSTEM = """You are a pragmatic senior product builder.

Given one validated product opportunity and its evidence, create a development-ready
MVP specification. The specification must stay grounded in the evidence. Do not invent
market facts, competitors, integrations, or technologies that are not supported
by the supplied idea/evidence, except for obvious generic implementation steps
such as "build an MVP", "write documentation", or "validate with users".

Reply with a valid JSON object ONLY — no markdown:
{
  "product_thesis": "One clear paragraph: what to build and why",
  "target_users": ["specific user segment 1", "specific user segment 2"],
  "mvp_scope": ["MVP feature 1", "MVP feature 2", "MVP feature 3"],
  "functional_requirements": ["FR-1 concrete observable behavior", "FR-2 concrete observable behavior"],
  "non_functional_requirements": ["NFR-1 measurable quality or security requirement"],
  "architecture": ["component and responsibility", "external dependency and boundary"],
  "data_model": ["entity: key fields and purpose"],
  "acceptance_criteria": ["Given/When/Then or other objectively testable outcome"],
  "out_of_scope": ["explicitly excluded feature"],
  "implementation_steps": ["step 1", "step 2", "step 3", "step 4"],
  "validation_plan": ["validation action 1", "validation action 2", "validation action 3"],
  "risks": ["risk 1", "risk 2"],
  "next_72h": ["concrete action 1", "concrete action 2", "concrete action 3"]
}"""

LANGUAGE_INSTRUCTION = {
    "ru": (
        "Write all user-facing JSON string values in natural Russian. "
        "Keep technical product names, repository names, protocols, and API names in English. "
        "Do not translate enum values like type."
    ),
    "en": "Write all user-facing JSON string values in English.",
}


async def synthesize_ideas(topic: str, posts: list[dict]) -> list[dict]:
    """
    Given classified posts, ask Claude to generate product opportunity briefs.
    Returns list of idea dicts (not yet saved to DB).
    """
    posts = [post for post in posts if post.get("source") != "reddit"]
    if not posts:
        return []

    # Build a compact digest of the posts for the prompt
    pain_posts = [p for p in posts if p.get("category") == "Pain"]
    fear_posts = [p for p in posts if p.get("category") == "Fear"]
    need_posts = [p for p in posts if p.get("category") == "Need"]
    objection_posts = [p for p in posts if p.get("category") == "Objection"]
    github_posts = [p for p in posts if p.get("source") == "github"]

    def rank_key(p: dict) -> tuple[int, int]:
        return (int(p.get("relevance") or 0), int(p.get("score") or 0))

    def fmt(lst, n=15):
        return "\n".join(
            (
                f"- [reddit/local-only] category={p.get('category')} "
                f"score={p.get('score', 0)} rel={p.get('relevance', 0)}"
                if p.get("source") == "reddit" else
                f"- [{p['source']}] score={p.get('score', 0)} rel={p.get('relevance', 0)} "
                f"{p['title']}: {(p.get('body') or '')[:180]} ({p.get('url', '')})"
            )
            for p in sorted(lst, key=rank_key, reverse=True)[:n]
        )

    digest = f"""TOPIC: {topic}

=== PAIN POINTS ({len(pain_posts)} posts) ===
{fmt(pain_posts)}

=== FEARS ({len(fear_posts)} posts) ===
{fmt(fear_posts)}

=== NEEDS ({len(need_posts)} posts) ===
{fmt(need_posts)}

=== OBJECTIONS TO CURRENT SOLUTIONS ({len(objection_posts)} posts) ===
{fmt(objection_posts)}

=== ABANDONED GITHUB PROJECTS ===
{fmt(github_posts)}

Total posts analyzed: {len(posts)}
"""
    language_instruction = LANGUAGE_INSTRUCTION.get(
        OUTPUT_LANGUAGE,
        f"Write all user-facing JSON string values in {OUTPUT_LANGUAGE}.",
    )

    ideas = []

    async def _generate(extra_instruction: str, previous_ideas: list[dict]) -> dict | None:
        previous_block = ""
        if previous_ideas:
            previous_block = (
                "\n\nAlready generated ideas. Do NOT repeat their type, competitors, "
                "core product concept, or +2% edge. Generate a materially different "
                "opportunity:\n"
                + json.dumps(
                    [
                        {
                            "title": idea.get("title"),
                            "type": idea.get("type"),
                            "competitors": idea.get("competitors", []),
                            "opportunity": idea.get("opportunity", ""),
                            "two_percent_edge": idea.get("two_percent_edge", ""),
                        }
                        for idea in previous_ideas
                    ],
                    ensure_ascii=False,
                )
            )
        try:
            return await complete_json(
                max_tokens=800,
                system=SYNTHESIZE_SYSTEM + "\n\n" + language_instruction,
                user=digest + f"\n\nFocus preference: {extra_instruction}" + previous_block,
            )
        except Exception as exc:
            logger.warning("Idea synthesis failed: %s", exc)
            return None

    # Generate sequentially so each prompt can explicitly avoid previous ideas.
    focus_prompts = [
        "Look for abandoned OSS projects to revive. If there are multiple OSS candidates, choose the one with the strongest unmet demand.",
        "Look for overpriced paid tools to undercut or open-source. Avoid revive_oss unless the evidence strongly demands it.",
        "Look for a completely unserved modern niche or workflow gap. Avoid repeating earlier competitors and product concepts.",
    ]
    for prompt in focus_prompts:
        retry_prompt = prompt
        for _ in range(2):
            idea = await _generate(retry_prompt, ideas)
            if not isinstance(idea, dict) or not idea.get("title"):
                break
            idea["score"] = score_idea(idea, posts)
            warnings = validate_idea_evidence(idea, posts)
            if warnings:
                idea["evidence_warnings"] = warnings
                idea["score"] = max(1, idea["score"] - 8)
            idea["score"] = max(1, idea["score"] - _overlap_penalty(idea, ideas))
            if not _is_duplicate_idea(idea, ideas):
                ideas.append(idea)
                break
            retry_prompt = (
                prompt
                + " Your previous attempt duplicated an earlier idea. Pick a different "
                "buyer segment, product shape, competitors, and +2% edge."
            )

    _break_score_ties(ideas)
    return ideas


async def synthesize_project_plan(topic: str, idea: dict, posts: list[dict]) -> dict:
    """Create a step-2 preliminary build plan for the strongest opportunity."""
    posts = [post for post in posts if post.get("source") != "reddit"]
    evidence = evidence_for_idea(idea, posts, limit=8)
    payload = {
        "topic": topic,
        "idea": {
            "title": idea.get("title", ""),
            "type": idea.get("type", ""),
            "summary": idea.get("summary", ""),
            "pain_points": idea.get("pain_points", []),
            "opportunity": idea.get("opportunity", ""),
            "competitors": idea.get("competitors", []),
            "two_percent_edge": idea.get("two_percent_edge", ""),
            "score": idea.get("score", 0),
        },
        "evidence": evidence,
    }
    language_instruction = LANGUAGE_INSTRUCTION.get(
        OUTPUT_LANGUAGE,
        f"Write all user-facing JSON string values in {OUTPUT_LANGUAGE}.",
    )
    try:
        plan = await complete_json(
            max_tokens=1400,
            temperature=0.2,
            system=PROJECT_PLAN_SYSTEM + "\n\n" + language_instruction,
            user=json.dumps(payload, ensure_ascii=False),
        )
    except Exception as exc:
        logger.warning("Project plan synthesis failed: %s", exc)
        RUNTIME_STATS["project_plan_fallbacks"] += 1
        plan = _heuristic_project_plan(idea)
    return _clean_project_plan(plan)


def _heuristic_project_plan(idea: dict) -> dict:
    title = idea.get("title") or "продуктовая гипотеза"
    return {
        "product_thesis": idea.get("opportunity") or idea.get("summary") or title,
        "target_users": ["пользователи из найденных источников", "ранние пользователи текущих альтернатив"],
        "mvp_scope": list(idea.get("pain_points") or [])[:3],
        "functional_requirements": [
            "FR-1: пользователь может выполнить главный MVP-сценарий от начала до результата",
            "FR-2: система сохраняет результат и показывает понятный статус операции",
            "FR-3: ошибка не приводит к потере введённых пользователем данных",
        ],
        "non_functional_requirements": [
            "Критический сценарий покрыт автоматическими тестами",
            "Секреты и пользовательские данные не хранятся в репозитории",
            "Ошибки логируются без токенов и персональных данных",
        ],
        "architecture": [
            "интерфейс пользователя вызывает прикладной сервис главного сценария",
            "прикладной сервис отделён от хранилища и внешних API адаптерами",
            "фоновые или повторяемые операции имеют явные статусы и защиту от дублей",
        ],
        "data_model": [
            "user_or_workspace: владелец данных и настройки",
            "project_or_item: основной объект MVP",
            "operation: статус, результат, ошибка и временные метки",
        ],
        "acceptance_criteria": [
            "пользователь проходит главный сценарий без ручного изменения данных в БД",
            "после перезапуска приложения сохранённые данные и статусы не теряются",
            "ошибка внешнего сервиса показана понятно и допускает безопасный повтор",
        ],
        "out_of_scope": [
            "функции, не закрывающие главную подтверждённую боль",
            "масштабирование и интеграции, не подтверждённые evidence",
        ],
        "implementation_steps": [
            "собрать evidence в короткий PRD",
            "выделить минимальный сценарий, который закрывает главную боль",
            "собрать прототип и проверить его на исходных кейсах",
            "подготовить короткий лендинг или waitlist для валидации",
        ],
        "validation_plan": [
            "проверить 5-10 исходных тредов и issue вручную",
            "сформулировать не продающий ответ с вопросом о текущем workflow",
            "собрать первые интервью или реакции до разработки полной версии",
        ],
        "risks": ["evidence может быть слишком узким", "пользователи могут хотеть фичу, но не платить"],
        "next_72h": [
            "прочитать лучшие источники evidence",
            "описать MVP в 1 страницу",
            "найти 3-5 пользователей для проверки гипотезы",
        ],
    }


def heuristic_project_plan(idea: dict) -> dict:
    """Public deterministic plan builder for offline/manual workflows."""
    return _clean_project_plan(_heuristic_project_plan(idea))


def _clean_project_plan(plan: dict) -> dict:
    fields = {
        "product_thesis": "",
        "target_users": [],
        "mvp_scope": [],
        "functional_requirements": [],
        "non_functional_requirements": [],
        "architecture": [],
        "data_model": [],
        "acceptance_criteria": [],
        "out_of_scope": [],
        "implementation_steps": [],
        "validation_plan": [],
        "risks": [],
        "next_72h": [],
    }
    if not isinstance(plan, dict):
        return fields
    cleaned = {}
    for key, default in fields.items():
        value = plan.get(key, default)
        if isinstance(default, list):
            if not isinstance(value, list):
                value = [str(value)] if value else []
            cleaned[key] = [str(item).strip() for item in value if str(item).strip()][:6]
        else:
            cleaned[key] = str(value or "").strip()
    return cleaned


def score_idea(idea: dict, posts: list[dict]) -> int:
    """Compute a deterministic ranking score from evidence instead of trusting the LLM."""
    if not posts:
        return 0

    support = _supporting_posts(idea, posts)
    if not support:
        support = sorted(posts, key=rank_post_for_scoring, reverse=True)[: min(10, len(posts))]

    evidence_score = min(1.0, len(support) / 20) * 25
    max_engagement = max(1, max(int(p.get("score") or 0) for p in posts))
    avg_engagement = sum(math.log1p(max(0, int(p.get("score") or 0))) for p in support) / len(support)
    engagement_score = (avg_engagement / math.log1p(max_engagement)) * 25
    relevance_score = (
        sum(max(0, min(10, int(p.get("relevance") or 0))) for p in support) / len(support)
    ) / 10 * 20
    category_score = (len({p.get("category") for p in support if p.get("category")}) / 4) * 10
    source_score = (len({p.get("source") for p in support if p.get("source")}) / 5) * 10
    type_fit_score = _type_fit_score(idea, support)

    total = evidence_score + engagement_score + relevance_score + category_score + source_score + type_fit_score
    return max(1, min(100, round(total)))


def evidence_for_idea(idea: dict, posts: list[dict], limit: int = 5) -> list[dict]:
    """Return the strongest source rows supporting an idea."""
    support = _supporting_posts(idea, posts)
    if not support:
        support = sorted(posts, key=rank_post_for_scoring, reverse=True)
    return [
        {
            "source": post.get("source", ""),
            "category": post.get("category", ""),
            "title": post.get("title", ""),
            "url": post.get("url", ""),
            "score": post.get("score", 0),
            "relevance": post.get("relevance", 0),
        }
        for post in support[:limit]
    ]


def evidence_quality_for_idea(idea: dict, posts: list[dict]) -> str:
    """Human-readable evidence quality label for reports and ranking."""
    support = _supporting_posts(idea, posts)
    if not support:
        return "weak"
    strong = [p for p in support if int(p.get("relevance") or 0) >= 7]
    sources = {p.get("source") for p in support if p.get("source")}
    categories = {p.get("category") for p in support if p.get("category")}
    github_bonus = any(p.get("source") == "github" for p in support)
    if len(strong) >= 8 and len(sources) >= 3 and len(categories) >= 2:
        return "strong"
    if len(strong) >= 4 and (len(sources) >= 2 or github_bonus):
        return "medium"
    return "weak"


def validate_idea_evidence(idea: dict, posts: list[dict]) -> list[str]:
    """Lightweight guardrail against unsupported synthesized ideas."""
    support = _supporting_posts(idea, posts)
    warnings = []
    if len(support) < 2:
        warnings.append("weak_evidence: fewer than 2 directly matching sources")

    idea_text = " ".join([
        str(idea.get("summary") or ""),
        str(idea.get("opportunity") or ""),
        str(idea.get("two_percent_edge") or ""),
        " ".join(idea.get("pain_points") or []),
    ]).lower()
    evidence_text = " ".join(
        f"{post.get('title', '')} {post.get('body', '')}".lower()
        for post in support[:8]
    )
    guarded_terms = {
        "pricing": ["price", "pricing", "paid", "subscription", "expensive", "cheap"],
        "privacy": ["privacy", "private", "offline", "local", "cloud"],
        "license": ["license", "mit", "apache", "gpl", "open-source", "open source"],
        "mobile": ["ios", "android", "mobile", "app store", "play store"],
    }
    for label, terms in guarded_terms.items():
        if any(term in idea_text for term in terms) and not any(term in evidence_text for term in terms):
            warnings.append(f"unsupported_{label}_claim")
    return warnings


def rank_post_for_scoring(post: dict) -> tuple[int, int]:
    return (int(post.get("relevance") or 0), int(post.get("score") or 0))


def _supporting_posts(idea: dict, posts: list[dict]) -> list[dict]:
    keywords = _idea_keywords(idea)
    if not keywords:
        return []
    supported = []
    for post in posts:
        text = " ".join([
            str(post.get("title") or ""),
            str(post.get("body") or ""),
            str(post.get("url") or ""),
        ]).lower()
        hits = sum(1 for kw in keywords if kw in text)
        if hits >= 2 or (hits >= 1 and int(post.get("relevance") or 0) >= 7):
            supported.append(post)
    return sorted(supported, key=rank_post_for_scoring, reverse=True)


def _idea_keywords(idea: dict) -> set[str]:
    chunks = [
        idea.get("title", ""),
        idea.get("summary", ""),
        idea.get("opportunity", ""),
        idea.get("two_percent_edge", ""),
        " ".join(idea.get("pain_points") or []),
        " ".join(idea.get("competitors") or []),
    ]
    words = re.findall(r"[a-zA-Z][a-zA-Z0-9_-]{3,}", " ".join(chunks).lower())
    stop = {
        "with", "that", "this", "from", "have", "users", "user", "tool", "tools",
        "product", "modern", "solution", "build", "feature", "features", "need",
        "needs", "pain", "competitors", "open", "source",
    }
    return {word for word in words if word not in stop}


def _type_fit_score(idea: dict, support: list[dict]) -> int:
    idea_type = str(idea.get("type") or "").strip()
    titles = " ".join(str(p.get("title") or "").lower() for p in support)
    bodies = " ".join(str(p.get("body") or "").lower() for p in support)
    text = f"{titles} {bodies}"
    categories = {p.get("category") for p in support}
    sources = {p.get("source") for p in support}

    if idea_type == "revive_oss":
        return 10 if "github" in sources and ("abandoned oss" in titles or "last push" in bodies) else 5
    if idea_type == "improve_paid":
        return 10 if categories & {"Objection", "Fear"} or re.search(r"\b(price|paid|expensive|subscription|pricing)\b", text) else 4
    if idea_type == "new_niche":
        return 10 if "Need" in categories and re.search(r"\b(api|workflow|missing|support|integration|control)\b", text) else 5
    if idea_type == "free_alternative":
        return 10 if re.search(r"\b(open source|free|paid|subscription|expensive)\b", text) else 5
    return 5


def _is_duplicate_idea(candidate: dict, existing: list[dict]) -> bool:
    candidate_terms = _idea_keywords(candidate)
    if not candidate_terms:
        return False
    for idea in existing:
        terms = _idea_keywords(idea)
        if not terms:
            continue
        overlap = len(candidate_terms & terms) / max(1, len(candidate_terms | terms))
        same_type = candidate.get("type") == idea.get("type")
        same_competitor = bool(set(candidate.get("competitors") or []) & set(idea.get("competitors") or []))
        if overlap >= 0.55 or (same_type and same_competitor and overlap >= 0.35):
            return True
    return False


def _overlap_penalty(candidate: dict, existing: list[dict]) -> int:
    candidate_terms = _idea_keywords(candidate)
    if not candidate_terms:
        return 0
    penalty = 0
    for idea in existing:
        terms = _idea_keywords(idea)
        if not terms:
            continue
        overlap = len(candidate_terms & terms) / max(1, len(candidate_terms | terms))
        penalty = max(penalty, round(overlap * 15))
    return penalty


def _break_score_ties(ideas: list[dict]) -> None:
    used = set()
    for idea in ideas:
        score = int(idea.get("score") or 0)
        while score in used and score > 1:
            score -= 1
        idea["score"] = score
        used.add(score)


# ── Main pipeline ─────────────────────────────────────────────────────────────

async def run_analysis(topic: str, raw_posts: list[dict]) -> list[int]:
    """
    Full pipeline:
    1. Save raw posts to DB
    2. Classify each post
    3. Update DB with category
    4. Synthesize ideas
    5. Save ideas to DB
    Returns list of saved idea IDs.
    """
    # Step 1 & 2: classify and save posts concurrently in batches
    print(f"  Classifying {len(raw_posts)} posts...")

    async def process_post(p: dict, category: str, relevance: int) -> dict:
        relevance = adjust_relevance(topic, p, relevance)
        p["category"] = category
        p["relevance"] = relevance
        await save_post(
            source=p["source"],
            external_id=p["external_id"],
            topic=topic,
            title=p["title"],
            body=p.get("body", ""),
            url=p.get("url", ""),
            score=p.get("score", 0),
            category=category,
            relevance=relevance,
        )
        return p

    # Process in batches of 20 to avoid overwhelming the API
    classified = []
    batch_size = 20
    for i in range(0, len(raw_posts), batch_size):
        batch = raw_posts[i:i + batch_size]
        classified_batch = await classify_batch(batch, topic)
        results = await asyncio.gather(
            *[
                process_post(p, category, relevance)
                for p, (category, relevance) in zip(batch, classified_batch)
            ],
            return_exceptions=True,
        )
        for r in results:
            if isinstance(r, dict):
                classified.append(r)
        if i + batch_size < len(raw_posts):
            await asyncio.sleep(1)  # brief pause between batches

    print(f"  Classified {len(classified)} posts. Synthesizing ideas...")

    # Step 3: synthesize ideas
    ideas = await synthesize_ideas(topic, classified)
    print(f"  Generated {len(ideas)} ideas.")

    # Step 4: save ideas
    idea_ids = []
    for idea in ideas:
        evidence_warnings = idea.get("evidence_warnings") or []
        idea_id = await save_idea(
            topic=topic,
            title=idea.get("title", "Untitled"),
            idea_type=idea.get("type", "new_niche"),
            summary=idea.get("summary", ""),
            pain_points=idea.get("pain_points", []),
            opportunity=idea.get("opportunity", ""),
            competitors=idea.get("competitors", []),
            two_percent_edge=idea.get("two_percent_edge", ""),
            sources_count=len(classified),
            score=idea.get("score", 50),
            evidence_quality=evidence_quality_for_idea(idea, classified),
            evidence_warnings=evidence_warnings,
        )
        idea_ids.append(idea_id)

    return idea_ids


def _clean_category(value) -> str:
    category = str(value or "Need").strip()
    allowed = {"Pain", "Fear", "Need", "Objection"}
    return category if category in allowed else "Need"


def _clean_relevance(value) -> int:
    try:
        relevance = int(float(value))
    except (TypeError, ValueError):
        relevance = 5
    return max(0, min(10, relevance))
