"""
Command-line entry point for Niche Scout.

Designed for Paperclip/OpenClaw agents: run a scan, persist results in SQLite,
and emit either JSON or Markdown that can be attached to a task or passed to
another agent as context.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterable

import analyzer
import config as app_config
import database as db
import digital_products
import notifier
import opportunities
import market_scout
import product_pipeline
import repository_momentum
import radar as radar_mod
import llm
import topic_relevance
from collectors import (
    appstore,
    devto,
    github,
    github_discussions,
    gitlab,
    hackernews,
    npm,
    producthunt,
    reddit,
    stackoverflow,
    cratesio,
    trustmrr,
    x,
)
from config import COLLECTOR_TIMEOUT_SECONDS, DEFAULT_SOURCES

COLLECTORS = {
    "reddit": reddit.collect,
    "appstore": appstore.collect,
    "ios": appstore.collect,
    "hackernews": hackernews.collect,
    "hn": hackernews.collect,
    "github": github.collect,
    "github_discussions": github_discussions.collect,
    "gh_discussions": github_discussions.collect,
    "gitlab": gitlab.collect,
    "npm": npm.collect,
    "cratesio": cratesio.collect,
    "crates": cratesio.collect,
    "devto": devto.collect,
    "stackoverflow": stackoverflow.collect,
    "so": stackoverflow.collect,
    "producthunt": producthunt.collect,
    "ph": producthunt.collect,
    "x": x.collect,
    "twitter": x.collect,
    "trustmrr": trustmrr.collect,
}

TYPE_LABELS = {
    "revive_oss": "Возрождение OSS",
    "improve_paid": "Улучшение платного инструмента",
    "new_niche": "Новая ниша",
    "free_alternative": "Бесплатная альтернатива",
}


async def scan_topic(args: argparse.Namespace) -> int:
    await db.init_db()
    _reset_runtime_status()
    posts, counts = await collect_posts(args.topic, args.sources)
    if args.limit and len(posts) > args.limit:
        posts = sorted(posts, key=lambda p: int(p.get("score") or 0), reverse=True)[:args.limit]

    print(f"Collected {len(posts)} unique posts: {counts}", file=sys.stderr)
    if not posts:
        payload = {"topic": args.topic, "sources": counts, "ideas": [], "posts": []}
        _emit(payload, args)
        return 2

    payload = await _build_scan_payload(
        topic=args.topic,
        posts=posts,
        counts=counts,
        source_limit=args.source_limit,
    )
    payload["llm_status"] = _runtime_status()
    _emit(payload, args)
    return 0 if payload.get("ideas") else 3


async def collect_only(args: argparse.Namespace) -> int:
    await db.init_db()
    _reset_runtime_status()
    posts, counts = await collect_posts(args.topic, args.sources)
    if args.limit and len(posts) > args.limit:
        posts = sorted(posts, key=lambda p: int(p.get("score") or 0), reverse=True)[:args.limit]
    payload = {
        "topic": args.topic,
        "created_at": _utc_now(),
        "sources": counts,
        "posts_collected": len(posts),
        "posts": posts,
    }
    _emit(payload, args)
    return 0


async def retry_classifications(args: argparse.Namespace) -> int:
    await db.init_db()
    _reset_runtime_status()
    rows = await db.get_pending_classification_retries(args.limit)
    completed = []
    failed = []
    for row in rows:
        try:
            labels = await analyzer.classify_batch_strict(row["posts"], row["topic"])
            labels = [
                (category, topic_relevance.adjust_relevance(row["topic"], post, relevance))
                for post, (category, relevance) in zip(row["posts"], labels)
            ]
            await db.complete_classification_retry(
                row["id"], row["topic"], row["posts"], labels
            )
            completed.append(row["id"])
        except Exception as exc:
            await db.fail_classification_retry(row["id"], exc)
            failed.append({"id": row["id"], "error": str(exc)[:240]})
    _emit({
        "classification_retries": {
            "selected": len(rows), "completed": completed, "failed": failed,
        },
        "llm_status": _runtime_status(),
    }, args)
    return 0 if not failed else 5


async def repo_momentum(args: argparse.Namespace) -> int:
    payload = await repository_momentum.scan()
    candidate_ids = []
    for item in payload["results"]:
        actionable = _momentum_actionable(item)
        if not actionable or int(item["score"]) < args.candidate_threshold:
            continue
        if len(candidate_ids) >= args.max_candidates:
            break
        kinds = ", ".join(item["kinds"])
        evidence = [{
            "source": item["platform"], "title": item["full_name"],
            "url": item["url"], "score": item["stars"], "relevance": 10,
            "body": item.get("description") or "",
        }] + [{
            "source": "github", "title": issue.get("title"), "url": issue.get("url"),
            "score": issue.get("comments", 0), "relevance": 9, "category": "Need",
        } for issue in item.get("top_issues") or []]
        candidate_id, is_new = await db.upsert_project_candidate(
            topic=f"repository momentum: {item['full_name']}",
            reason=(f"{item['stars']} звёзд; прирост {item['star_delta']} "
                    f"({item['star_delta_per_day']}/день); открытых issues {item['open_issues']}; "
                    f"сигналы: {kinds}"),
            evidence=evidence, trend_run_id=0,
            opportunity_key=f"repo:{item['platform']}:{item['repo_key']}",
            opportunity_title=f"{item['full_name']} · потенциал переупаковки",
            fingerprint=product_pipeline.fingerprint("repository-momentum", item["platform"], item["repo_key"]),
            metrics={
                "pain_score": min(10, round(item["open_issues"] / 10)),
                "demand_score": min(10, round(math.log10(max(10, item["stars"])) * 2.5)),
                "switching_score": min(10, round(item["star_delta_per_day"] / 3)),
                "payment_score": 0, "buildability_score": 6,
            },
            claims=[{"claim": f"Рост и незакрытый спрос: {kinds}", "supported": True, "evidence_count": 1}],
            score=int(item["score"]),
            score_details={
                "market_mode": "repository_momentum", "product_status": kinds,
                "product_description": item.get("description") or "",
                "why_attention": f"{item['stars']} stars; {item['stars_per_day']} stars/day since launch",
                "why_stalled": f"{item['open_issues']} open issues; last activity {item['stale_days']} days ago",
                "proposed_product": "Изучить top issues и узкий сегмент; не клонировать продукт целиком.",
                "benchmark_takeaway": "Взять доказанный core workflow и проверить более узкую переупаковку.",
                "feature_edge": "Определить после анализа наиболее поддержанных issues.",
                "next_test": "Проверить top issues, конкурентов, лицензию и причины роста.",
            },
        )
        if candidate_id:
            await db.ensure_lifecycle(candidate_id)
        if is_new:
            candidate_ids.append(candidate_id)
    payload["new_candidate_ids"] = candidate_ids
    envelope = {"repository_momentum": payload}
    if args.telegram and candidate_ids:
        rows = [await db.get_project_candidate(candidate_id) for candidate_id in candidate_ids]
        try:
            sent = await notifier.send_telegram_text(
                _discovery_telegram(rows), chat_id=args.telegram_chat_id,
                reply_markup=_candidate_command_keyboard(rows),
            )
            envelope["telegram"] = {"sent": True, "message_id": sent.get("result", {}).get("message_id")}
        except Exception as exc:
            envelope["telegram"] = {"sent": False, "error": str(exc)}
    elif args.telegram:
        envelope["telegram"] = {"sent": False, "reason": "no_new_candidates"}
    _emit(envelope, args)
    return _scheduled_exit_code(envelope, [])


def _momentum_actionable(item: dict) -> bool:
    issues = item.get("top_issues") or []
    has_supported_gap = sum(int(issue.get("comments") or 0) >= 3 for issue in issues) >= 3
    kinds = set(item.get("kinds") or [])
    if not has_supported_gap:
        return False
    return (
        ("popular_underbuilt" in kinds and int(item.get("stale_days") or 0) >= 120)
        or (
            {"star_burst", "fast_riser"}.issubset(kinds)
            and int(item.get("open_issues") or 0) >= 30
        )
    )


async def create_digital_product(args: argparse.Namespace) -> int:
    await db.init_db()
    _reset_runtime_status()
    candidate = await db.get_project_candidate(args.id)
    if not candidate:
        print(f"Candidate not found: {args.id}", file=sys.stderr)
        return 1
    if candidate.get("status") not in {"evaluated", "documented"}:
        print("Candidate must be evaluated or documented first", file=sys.stderr)
        return 2
    if candidate.get("verdict") not in {"GO", "ALPHA_GO"} and not args.force:
        print(f"Candidate verdict is {candidate.get('verdict')}; use --force only after review", file=sys.stderr)
        return 3
    content = await digital_products.generate(candidate, args.type)
    errors = digital_products.validate(content, candidate.get("evidence") or [])
    if errors:
        _emit({"digital_product": {"created": False, "quality_errors": errors}}, args)
        return 4
    manifest = digital_products.write_package(
        candidate, content, Path(args.output_root),
        price_cents=round(args.price * 100), currency=args.currency.upper(),
    )
    product_id = await db.save_digital_product(
        candidate_id=args.id, title=content["title"], product_type=args.type,
        price_cents=round(args.price * 100), currency=args.currency.upper(),
        package_path=manifest["package"], manifest=manifest,
    )
    manifest["digital_product_id"] = product_id
    Path(manifest["package"], "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    _emit({"digital_product": manifest, "llm_status": _runtime_status()}, args)
    return 0


async def purge_reddit(args: argparse.Namespace) -> int:
    await db.init_db()
    deleted = await db.purge_reddit_data(all_data=args.all)
    _emit({"reddit_purge": {"deleted": deleted, "scope": "all" if args.all else "expired"}}, args)
    return 0


async def publish_digital_product(args: argparse.Namespace) -> int:
    await db.init_db()
    product = await db.get_digital_product(args.id)
    if not product:
        print(f"Digital product not found: {args.id}", file=sys.stderr)
        return 1
    if not args.confirm_draft:
        print("Refusing marketplace API call without --confirm-draft", file=sys.stderr)
        return 2
    if args.platform != "shopify":
        print("This platform does not support safe API product creation; use the generated package", file=sys.stderr)
        return 3
    remote = await digital_products.create_shopify_draft(product, product["manifest"])
    await db.mark_digital_product_platform(
        args.id, platform="shopify", external_id=remote.get("id") or "",
        external_url="",
    )
    _emit({"digital_product_publish": {
        "id": args.id, "platform": "shopify", "status": "DRAFT",
        "external_id": remote.get("id"), "handle": remote.get("handle"),
        "next_action": "Attach the PDF in Digital Downloads, set price, test checkout, then publish manually.",
    }}, args)
    return 0


async def scout_market(args: argparse.Namespace) -> int:
    await db.init_db()
    _reset_runtime_status()
    posts, counts = await collect_posts(args.topic, args.sources)
    if posts:
        posts = await radar_mod._classify_and_save(args.topic, posts)
    saved = await db.get_posts_for_topic(args.topic, limit=args.limit)
    opportunities_found = market_scout.scout(
        args.mode, args.topic, saved, limit=args.result_limit
    )
    _emit({
        "topic": args.topic,
        "market_mode": args.mode,
        "sources": counts,
        "posts_collected": len(posts),
        "market_opportunities": opportunities_found,
        "llm_status": _runtime_status(),
    }, args)
    return 0 if opportunities_found else 3


async def discover_daily(args: argparse.Namespace) -> int:
    await db.init_db()
    _reset_runtime_status()
    cursor = int(await db.get_system_state("discovery_cursor", "0") or 0)
    topics, next_cursor = product_pipeline.rotate_topics(cursor, args.topics_per_day)
    results = []
    new_candidate_ids = []
    for topic in topics:
        radar_result = await radar_mod.run_topic(
            topic=topic,
            sources=args.sources,
            collect_func=collect_posts,
            limit=args.limit,
            relevance_threshold=args.relevance_threshold,
            synthesize_threshold=args.synthesize_threshold,
            run_type="discovery",
        )
        saved = await db.get_posts_for_topic(topic, limit=args.limit * 2)
        market_hits = []
        for mode in ("near-miss", "winners"):
            for hit in market_scout.scout(mode, topic, saved, limit=args.result_limit):
                hit["fingerprint"] = product_pipeline.fingerprint(
                    mode, topic, hit["product"]
                )
                hit_id, is_new_hit = await db.upsert_discovery_hit(hit)
                hit["id"] = hit_id
                hit["is_new"] = is_new_hit
                candidate_id = None
                candidate_is_new = False
                passes_gate, gate_blockers = market_scout.passes_candidate_gate(
                    hit, args.candidate_threshold
                )
                hit["candidate_gate"] = {
                    "passed": passes_gate,
                    "blockers": gate_blockers,
                }
                if passes_gate:
                    metrics = hit.get("metrics") or {}
                    candidate_id, candidate_is_new = await db.upsert_project_candidate(
                        topic=topic,
                        reason=hit.get("thesis") or "",
                        evidence=hit.get("evidence") or [],
                        trend_run_id=int(radar_result.get("id") or 0),
                        opportunity_key=f"market:{mode}:{hit['product'].lower()}",
                        opportunity_title=f"{hit['product']} · {mode}",
                        fingerprint=hit["fingerprint"],
                        metrics={
                            "pain_score": min(10, round(int(metrics.get("fixable_gap") or 0) / 2)),
                            "demand_score": min(10, round(int(metrics.get("remaining_demand") or 0) / 2)),
                            "switching_score": min(10, round(int(metrics.get("market_proof") or 0) / 2.5)),
                            "payment_score": min(10, int(metrics.get("monetization_signal") or 0)),
                            "buildability_score": min(10, int(metrics.get("buildability") or 0)),
                        },
                        claims=[{
                            "claim": hit.get("feature_edge"),
                            "supported": True,
                            "evidence_count": len(hit.get("evidence") or []),
                        }],
                        score=int(hit.get("score") or 0),
                        score_details={
                            "market_mode": mode,
                            "market_metrics": metrics,
                            "segment_wedge": hit.get("segment_wedge"),
                            "feature_edge": hit.get("feature_edge"),
                            "next_test": hit.get("next_test"),
                            "product_status": hit.get("product_status"),
                            "product_description": hit.get("product_description"),
                            "why_attention": hit.get("why_attention"),
                            "why_stalled": hit.get("why_stalled"),
                            "proposed_product": hit.get("proposed_product"),
                            "benchmark_takeaway": hit.get("benchmark_takeaway"),
                            "candidate_gate": hit.get("candidate_gate") or {},
                        },
                    )
                    if candidate_id:
                        await db.ensure_lifecycle(candidate_id)
                    if candidate_is_new:
                        new_candidate_ids.append(candidate_id)
                hit["candidate_id"] = candidate_id
                hit["candidate_is_new"] = candidate_is_new
                market_hits.append(hit)
        if radar_result.get("candidate_is_new") and radar_result.get("candidate_id"):
            await db.ensure_lifecycle(int(radar_result["candidate_id"]))
            new_candidate_ids.append(int(radar_result["candidate_id"]))
        results.append({
            "topic": topic,
            "lanes": product_pipeline.DISCOVERY_LANES,
            "radar": radar_result,
            "market_hits": market_hits,
        })
    await db.set_system_state("discovery_cursor", str(next_cursor))
    payload = {
        "discovery": {
            "topics": topics,
            "results": results,
            "new_candidate_ids": sorted(set(new_candidate_ids)),
            "next_cursor": next_cursor,
        },
        "llm_status": _runtime_status(),
    }
    candidates_rows = [
        await db.get_project_candidate(candidate_id)
        for candidate_id in sorted(set(new_candidate_ids))[:3]
    ]
    payload["discovery"]["new_candidates"] = [row for row in candidates_rows if row]
    if args.telegram and new_candidate_ids:
        text = _discovery_telegram(candidates_rows)
        try:
            sent = await notifier.send_telegram_text(
                text, chat_id=args.telegram_chat_id,
                reply_markup=_candidate_command_keyboard(candidates_rows),
            )
            payload["telegram"] = {
                "sent": True,
                "message_id": sent.get("result", {}).get("message_id"),
            }
        except Exception as exc:
            payload["telegram"] = {"sent": False, "error": str(exc)}
    elif args.telegram:
        payload["telegram"] = {"sent": False, "reason": "no_new_candidates"}
    _emit(payload, args)
    radar_results = [item.get("radar") or {} for item in results]
    return _scheduled_exit_code(payload, radar_results)


async def lifecycle(args: argparse.Namespace) -> int:
    await db.init_db()
    candidate = await db.get_project_candidate(args.id)
    if not candidate:
        print(f"Candidate not found: {args.id}", file=sys.stderr)
        return 1
    row = await db.ensure_lifecycle(args.id)
    _emit({"lifecycle": row, "candidate": candidate}, args)
    return 0


async def advance_stage(args: argparse.Namespace) -> int:
    await db.init_db()
    candidate = await db.get_project_candidate(args.id)
    if not candidate:
        print(f"Candidate not found: {args.id}", file=sys.stderr)
        return 1
    current = await db.ensure_lifecycle(args.id)
    if not product_pipeline.can_transition(current["stage"], args.stage):
        print(
            f"Invalid transition: {current['stage']} -> {args.stage}",
            file=sys.stderr,
        )
        return 2
    row = await db.update_lifecycle(
        args.id,
        args.stage,
        project_path=args.project_path,
        repository_url=args.repository_url,
        details={"note": args.note or ""},
    )
    _emit({"lifecycle": row, "candidate": candidate}, args)
    return 0


async def release_pack(args: argparse.Namespace) -> int:
    await db.init_db()
    candidate = await db.get_project_candidate(args.id)
    if not candidate:
        print(f"Candidate not found: {args.id}", file=sys.stderr)
        return 1
    lifecycle_row = await db.ensure_lifecycle(args.id)
    project_path = args.project_path or lifecycle_row.get("project_path")
    if not project_path:
        print("Project path is required", file=sys.stderr)
        return 2
    if lifecycle_row["stage"] != "beta" and not args.force:
        print("Candidate must be in beta stage; use --force only for deliberate exceptions", file=sys.stderr)
        return 3
    package = product_pipeline.release_package(
        candidate,
        project_path,
        Path(args.output_root),
    )
    row = await db.update_lifecycle(
        args.id,
        "release_ready",
        project_path=project_path,
        release_path=package["path"],
        details={"files": package["files"]},
    )
    _emit({"release_package": package, "lifecycle": row, "candidate": candidate}, args)
    return 0


async def publish_github(args: argparse.Namespace) -> int:
    await db.init_db()
    if not args.confirm_public:
        print("Refusing public publication without --confirm-public", file=sys.stderr)
        return 2
    candidate = await db.get_project_candidate(args.id)
    lifecycle_row = await db.get_lifecycle(args.id)
    if not candidate or not lifecycle_row:
        print("Candidate lifecycle not found", file=sys.stderr)
        return 1
    if lifecycle_row.get("stage") != "release_ready":
        print("Candidate must be release_ready", file=sys.stderr)
        return 3
    project = Path(lifecycle_row.get("project_path") or "").resolve()
    if not project.is_dir() or not (project / "README.md").exists():
        print("Project and README.md are required", file=sys.stderr)
        return 4
    risks = _publication_risks(project)
    if risks:
        print("Publication blocked:\n- " + "\n- ".join(risks), file=sys.stderr)
        return 5
    if subprocess.run(["gh", "auth", "status"], capture_output=True).returncode != 0:
        print("GitHub CLI is not authenticated", file=sys.stderr)
        return 6
    if not (project / ".git").exists():
        subprocess.run(["git", "init", "-b", "main"], cwd=project, check=True)
    subprocess.run(["git", "add", "."], cwd=project, check=True)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=project).returncode != 0:
        subprocess.run(["git", "commit", "-m", "Prepare public beta"], cwd=project, check=True)
    visibility = "--public" if args.public else "--private"
    subprocess.run([
        "gh", "repo", "create", args.repo, visibility,
        "--source", str(project), "--remote", "origin", "--push",
    ], cwd=project, check=True)
    repository_url = subprocess.check_output(
        ["gh", "repo", "view", args.repo, "--json", "url", "--jq", ".url"],
        text=True,
    ).strip()
    row = await db.update_lifecycle(
        args.id, "published", repository_url=repository_url,
        details={"visibility": "public" if args.public else "private"},
    )
    _emit({"lifecycle": row, "candidate": candidate}, args)
    return 0


async def collect_posts(topic: str, raw_sources: str | None) -> tuple[list[dict], dict]:
    await db.purge_reddit_data()
    sources = _parse_sources(raw_sources)
    print(f"Collecting topic: {topic}", file=sys.stderr)
    print(f"Sources: {', '.join(sources)}", file=sys.stderr)

    tasks = [
        asyncio.wait_for(COLLECTORS[source](topic), timeout=COLLECTOR_TIMEOUT_SECONDS)
        for source in sources
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    posts = []
    raw_counts = {}
    source_health = {}
    for source, result in zip(sources, results):
        if isinstance(result, Exception):
            raw_counts[source] = 0
            source_health[source] = {"status": "error", "count": 0, "detail": str(result)[:160]}
            print(f"Collector failed: {source}: {result}", file=sys.stderr)
            continue
        raw_counts[source] = len(result)
        missing_config = _missing_source_config(source)
        status = "unconfigured" if missing_config else ("ok" if result else "empty")
        source_health[source] = {
            "status": status,
            "count": len(result),
            "detail": missing_config or "",
        }
        posts.extend(result)
    deduped = _dedupe_posts(posts)
    accepted, rejected = topic_relevance.filter_posts(topic, deduped)
    counts = {source: 0 for source in sources}
    for post in accepted:
        source = str(post.get("source") or "unknown")
        counts[source] = counts.get(source, 0) + 1
    if rejected:
        print(
            f"Topic guard rejected {len(rejected)} of {len(deduped)} posts "
            f"(raw source counts: {raw_counts})",
            file=sys.stderr,
        )
    collect_posts.last_health = source_health
    return accepted, counts


collect_posts.last_health = {}


def _missing_source_config(source: str) -> str:
    requirements = {
        "reddit": (
            app_config.REDDIT_ACCESS_APPROVED
            and app_config.REDDIT_CLIENT_ID
            and app_config.REDDIT_CLIENT_SECRET
            and app_config.REDDIT_SUBREDDITS,
            "одобренный Reddit Data API доступ, credentials и REDDIT_SUBREDDITS",
        ),
        "producthunt": (app_config.PRODUCTHUNT_TOKEN, "PRODUCTHUNT_TOKEN"),
        "x": (app_config.X_BEARER_TOKEN, "X_BEARER_TOKEN"),
        "twitter": (app_config.X_BEARER_TOKEN, "X_BEARER_TOKEN"),
        "trustmrr": (app_config.TRUSTMRR_API_URL and app_config.TRUSTMRR_TOKEN, "TRUSTMRR_API_URL/TRUSTMRR_TOKEN"),
    }
    configured, name = requirements.get(source, (True, ""))
    return "" if configured else f"не настроен {name}"


async def list_ideas(args: argparse.Namespace) -> int:
    await db.init_db()
    ideas = await db.get_ideas(limit=args.limit)
    _emit({"ideas": ideas}, args)
    return 0


async def detail(args: argparse.Namespace) -> int:
    await db.init_db()
    idea = await db.get_idea_by_id(args.id)
    if not idea:
        print(f"Idea not found: {args.id}")
        return 1
    _emit({"ideas": [idea]}, args)
    return 0


async def candidates(args: argparse.Namespace) -> int:
    await db.init_db()
    rows = await db.get_project_candidates(status=args.status, limit=args.limit)
    _emit({"candidates": rows}, args)
    return 0


async def candidate_detail(args: argparse.Namespace) -> int:
    await db.init_db()
    row = await db.get_project_candidate(args.id)
    if not row:
        print(f"Candidate not found: {args.id}", file=sys.stderr)
        return 1
    lifecycle = await db.get_lifecycle(args.id)
    _emit({"candidate_detail": row, "candidate_lifecycle": lifecycle}, args)
    return 0


async def candidate_context(args: argparse.Namespace) -> int:
    await db.init_db()
    row = await db.get_project_candidate(args.id)
    if not row:
        print(f"Candidate not found: {args.id}", file=sys.stderr)
        return 1
    _emit({"candidate_context": row}, args)
    return 0


async def decide_candidate(args: argparse.Namespace) -> int:
    await db.init_db()
    status = "approved" if args.command == "approve" else "rejected"
    row = await db.get_project_candidate(args.id)
    if not row:
        print(f"Candidate not found: {args.id}", file=sys.stderr)
        return 1
    if status == "approved":
        gate = opportunities.candidate_approval_gate(row)
        if not gate["passed"]:
            _emit({"candidate": row, "approval_gate": gate}, args)
            return 4
    if not await db.set_candidate_status(args.id, status):
        print(f"Candidate not found: {args.id}", file=sys.stderr)
        return 1
    row = await db.get_project_candidate(args.id)
    await db.ensure_lifecycle(args.id)
    lifecycle_stage = "approved" if status == "approved" else "rejected"
    current_lifecycle = await db.get_lifecycle(args.id)
    if current_lifecycle and product_pipeline.can_transition(
        current_lifecycle["stage"], lifecycle_stage
    ):
        await db.update_lifecycle(args.id, lifecycle_stage)
    payload = {"candidate": row}
    if status == "approved":
        evaluation = opportunities.evaluate_candidate(row)
        report_path = _report_path(
            f"{row['topic']}-candidate-{args.id}-evaluation", "md"
        )
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            candidate_evaluation_to_markdown(row, evaluation), encoding="utf-8"
        )
        await db.save_candidate_evaluation(args.id, evaluation, str(report_path))
        row = await db.get_project_candidate(args.id)
        payload = {
            "candidate": row,
            "candidate_evaluation": evaluation,
            "report_path": str(report_path),
        }
    _emit(payload, args)
    return 0


async def confirm_evidence(args: argparse.Namespace) -> int:
    await db.init_db()
    if not await db.confirm_candidate_evidence(args.id, args.notes or ""):
        print("Candidate must be evaluated before evidence confirmation", file=sys.stderr)
        return 2
    row = await db.get_project_candidate(args.id)
    _emit({"candidate": row, "message": "evidence_confirmed"}, args)
    return 0


async def record_outcome(args: argparse.Namespace) -> int:
    await db.init_db()
    candidate = await db.get_project_candidate(args.id)
    if not candidate:
        print(f"Candidate not found: {args.id}", file=sys.stderr)
        return 1
    outcome_id = await db.save_candidate_outcome(
        args.id,
        result=args.result,
        interviews=args.interviews,
        registrations=args.registrations,
        preorders=args.preorders,
        notes=args.notes or "",
    )
    _emit({
        "message": "candidate_outcome_saved",
        "candidate_id": args.id,
        "outcome_id": outcome_id,
        "result": args.result,
        "interviews": args.interviews,
        "registrations": args.registrations,
        "preorders": args.preorders,
    }, args)
    return 0


async def evaluate_candidate(args: argparse.Namespace) -> int:
    await db.init_db()
    candidate = await db.get_project_candidate(args.id)
    if not candidate:
        print(f"Candidate not found: {args.id}", file=sys.stderr)
        return 1
    if candidate.get("status") != "approved":
        print("Approve candidate before evaluation", file=sys.stderr)
        return 2
    evaluation = opportunities.evaluate_candidate(candidate)
    payload = {"candidate_evaluation": evaluation, "candidate": candidate}
    report_path = _report_path(f"{candidate['topic']}-candidate-{args.id}-evaluation", "md")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(candidate_evaluation_to_markdown(candidate, evaluation), encoding="utf-8")
    await db.save_candidate_evaluation(args.id, evaluation, str(report_path))
    payload["report_path"] = str(report_path)
    _emit(payload, args)
    return 0


async def document_candidate(args: argparse.Namespace) -> int:
    await db.init_db()
    _reset_runtime_status()
    candidate = await db.get_project_candidate(args.id)
    if not candidate:
        print(f"Candidate not found: {args.id}", file=sys.stderr)
        return 1
    if candidate.get("status") != "evaluated":
        print("Evaluate candidate before documentation", file=sys.stderr)
        return 2
    if candidate.get("verdict") not in {"GO", "ALPHA_GO"} and not args.force:
        print(f"Candidate verdict is {candidate.get('verdict')}; use --force to document anyway", file=sys.stderr)
        return 5
    if not candidate.get("evidence_reviewed_at") and not args.force:
        print(f"Confirm source review first: confirm-evidence {args.id}", file=sys.stderr)
        return 6
    topic = candidate["topic"]
    posts = []
    if not args.refresh:
        posts = await db.get_posts_for_topic(topic, limit=args.limit)
        posts, _ = topic_relevance.filter_posts(topic, posts)
    if args.refresh or not posts:
        posts, counts = await collect_posts(topic, args.sources)
    else:
        counts = {}
        for post in posts:
            source = post.get("source") or "unknown"
            counts[source] = counts.get(source, 0) + 1
    if args.limit and len(posts) > args.limit:
        posts = sorted(posts, key=lambda p: int(p.get("score") or 0), reverse=True)[:args.limit]
    if not posts:
        print(f"No evidence found for candidate: {args.id}", file=sys.stderr)
        return 3
    if args.no_llm:
        ideas = await db.get_ideas_for_topic(topic, limit=30)
        if not ideas:
            print(f"No saved ideas for candidate: {args.id}", file=sys.stderr)
            return 4
        idea = _select_candidate_idea(candidate, ideas)
        idea["evidence"] = analyzer.evidence_for_idea(idea, posts, limit=8)
        idea["evidence_warnings"] = analyzer.validate_idea_evidence(idea, posts)
        idea["evidence_quality"] = analyzer.evidence_quality_for_idea(idea, posts)
        project_plan = analyzer.heuristic_project_plan(idea)
        project_plan.update({
            "idea_id": idea.get("id"),
            "idea_title": idea.get("title"),
            "idea_score": idea.get("score"),
        })
        payload = {
            "topic": topic,
            "created_at": _utc_now(),
            "sources": counts,
            "posts_collected": len(posts),
            "idea_ids": [idea.get("id")],
            "ideas": [idea],
            "project_plan": project_plan,
            "top_sources": _top_posts(posts, args.source_limit),
        }
    else:
        payload = await _build_scan_payload(
            topic=topic, posts=posts, counts=counts, source_limit=args.source_limit
        )
    payload["candidate_id"] = args.id
    payload["llm_status"] = _runtime_status()
    report_path = _write_report(payload, "md")
    await db.mark_candidate_documented(
        args.id, report_path=str(report_path), idea_ids=payload.get("idea_ids") or []
    )
    payload["report_path"] = str(report_path)
    _emit(payload, args)
    return 0


def _select_candidate_idea(candidate: dict, ideas: list[dict]) -> dict:
    reason_terms = set(re.findall(r"[a-zа-яё][a-zа-яё0-9_-]{3,}", str(candidate.get("reason") or "").lower()))
    def rank(idea: dict) -> tuple:
        text = " ".join(str(idea.get(key) or "") for key in (
            "title", "summary", "opportunity", "two_percent_edge"
        )).lower()
        overlap = sum(1 for term in reason_terms if term in text)
        quality = {"strong": 2, "medium": 1}.get(idea.get("evidence_quality"), 0)
        return overlap, quality, str(idea.get("created_at") or ""), int(idea.get("score") or 0)
    return max(ideas, key=rank)


async def plan(args: argparse.Namespace) -> int:
    await db.init_db()
    _reset_runtime_status()
    idea = None
    if args.idea_id:
        idea = await db.get_idea_by_id(args.idea_id)
        if not idea:
            print(f"Idea not found: {args.idea_id}", file=sys.stderr)
            return 1
        topic = idea.get("topic") or args.topic
    else:
        if not args.topic:
            print("Topic or --idea-id is required", file=sys.stderr)
            return 1
        topic = args.topic
        ideas = await db.get_ideas_for_topic(topic, limit=20)
        if ideas:
            idea = _select_plan_idea(ideas)
    if not idea:
        print(f"No saved ideas for topic: {topic}", file=sys.stderr)
        return 2

    posts = await db.get_posts_for_topic(topic, limit=args.limit)
    posts, _ = topic_relevance.filter_posts(topic, posts)
    if not posts:
        print(f"No saved posts for topic: {topic}", file=sys.stderr)
        return 3

    idea["evidence"] = analyzer.evidence_for_idea(idea, posts, limit=args.evidence_limit)
    idea["evidence_warnings"] = analyzer.validate_idea_evidence(idea, posts)
    idea["evidence_quality"] = analyzer.evidence_quality_for_idea(idea, posts)
    if args.no_llm:
        project_plan = analyzer.heuristic_project_plan(idea)
    else:
        project_plan = await analyzer.synthesize_project_plan(topic, idea, posts)
    project_plan["idea_id"] = idea.get("id")
    project_plan["idea_title"] = idea.get("title")
    project_plan["idea_score"] = idea.get("score")
    payload = {
        "topic": topic,
        "created_at": _utc_now(),
        "posts_collected": len(posts),
        "ideas": [idea],
        "project_plan": project_plan,
        "top_sources": analyzer.evidence_for_idea(idea, posts, limit=args.evidence_limit),
        "llm_status": _runtime_status(),
    }
    _emit(payload, args)
    return 0


async def translate_ideas(args: argparse.Namespace) -> int:
    await db.init_db()
    ideas = await db.get_ideas(limit=args.limit)
    translated = []
    skipped = []
    for idea in ideas:
        if args.only_english and not _looks_english(idea):
            skipped.append(idea.get("id"))
            continue
        translated_idea = await _translate_idea_to_russian(idea)
        await db.update_idea(
            int(idea["id"]),
            title=translated_idea.get("title") or idea.get("title", ""),
            summary=translated_idea.get("summary") or idea.get("summary", ""),
            pain_points=translated_idea.get("pain_points") or idea.get("pain_points", []),
            opportunity=translated_idea.get("opportunity") or idea.get("opportunity", ""),
            competitors=translated_idea.get("competitors") or idea.get("competitors", []),
            two_percent_edge=translated_idea.get("two_percent_edge") or idea.get("two_percent_edge", ""),
        )
        translated.append(idea.get("id"))
    _emit({
        "message": "ideas_translated",
        "translated": translated,
        "skipped": skipped,
    }, args)
    return 0


async def sources(args: argparse.Namespace) -> int:
    await db.init_db()
    rows = await db.get_sources_for_topic(args.topic, limit=args.limit)
    _emit({"topic": args.topic, "top_sources": rows}, args)
    return 0


async def watch(args: argparse.Namespace) -> int:
    await db.init_db()
    await db.add_watch_topic(
        topic=args.topic,
        sources=args.sources,
        priority=args.priority,
        cadence=args.cadence,
        full_scan=args.full_scan,
    )
    _emit({
        "message": "watch_topic_saved",
        "topic": args.topic,
        "sources": args.sources or ",".join(DEFAULT_SOURCES),
        "priority": args.priority,
        "cadence": args.cadence,
        "full_scan": args.full_scan,
    }, args)
    return 0


async def unwatch(args: argparse.Namespace) -> int:
    await db.init_db()
    removed = await db.remove_watch_topic(args.topic)
    _emit({"message": "watch_topic_disabled", "topic": args.topic, "removed": removed}, args)
    return 0 if removed else 1


async def watchlist(args: argparse.Namespace) -> int:
    await db.init_db()
    topics = await db.get_watch_topics(active_only=not args.all)
    _emit({"watch_topics": topics}, args)
    return 0


async def trends(args: argparse.Namespace) -> int:
    await db.init_db()
    runs = await db.get_trend_runs(limit=args.limit)
    _emit({"trend_runs": runs}, args)
    return 0


async def health(args: argparse.Namespace) -> int:
    await db.init_db()
    topics = await db.get_watch_topics(active_only=False)
    runs = await db.get_trend_runs(limit=5)
    latest_run = runs[0] if runs else None
    payload = {
        "health": {
            "db_path": os.getenv("DB_PATH", "data/niche_scout.db"),
            "db_exists": Path(os.getenv("DB_PATH", "data/niche_scout.db")).exists(),
            "watch_topics_total": len(topics),
            "watch_topics_active": len([t for t in topics if t.get("active")]),
            "latest_trend_run": latest_run,
            "env": {
                "llm_provider": os.getenv("LLM_PROVIDER", "auto"),
                "anthropic_key": bool(os.getenv("ANTHROPIC_API_KEY")),
                "openai_key": bool(os.getenv("OPENAI_API_KEY")),
                "openai_base_url": os.getenv("OPENAI_BASE_URL", ""),
                "openai_model": os.getenv("OPENAI_MODEL", ""),
                "fallback_key": bool(os.getenv("OPENAI_FALLBACK_API_KEY")),
                "fallback_base_url": os.getenv("OPENAI_FALLBACK_BASE_URL", ""),
                "fallback_model": os.getenv("OPENAI_FALLBACK_MODEL", ""),
                "fallback_models": os.getenv("OPENAI_FALLBACK_MODELS", ""),
                "github_token": bool(os.getenv("GITHUB_TOKEN")),
                "reddit_client": bool(
                    app_config.REDDIT_ACCESS_APPROVED
                    and app_config.REDDIT_CLIENT_ID
                    and app_config.REDDIT_CLIENT_SECRET
                    and app_config.REDDIT_SUBREDDITS
                ),
                "x_bearer_token": bool(os.getenv("X_BEARER_TOKEN")),
                "producthunt_token": bool(os.getenv("PRODUCTHUNT_TOKEN")),
                "trustmrr_api_url": bool(os.getenv("TRUSTMRR_API_URL")),
                "trustmrr_token": bool(os.getenv("TRUSTMRR_TOKEN")),
                "telegram_bot_token": bool(os.getenv("TELEGRAM_BOT_TOKEN")),
                "telegram_report_chat_id": bool(os.getenv("TELEGRAM_REPORT_CHAT_ID")),
            },
            "default_sources": DEFAULT_SOURCES,
        }
    }
    _emit(payload, args)
    env = payload["health"]["env"]
    return 0 if (env["anthropic_key"] or env["openai_key"]) else 2


async def radar(args: argparse.Namespace) -> int:
    await db.init_db()
    _reset_runtime_status()
    result = await radar_mod.run_topic(
        topic=args.topic,
        sources=args.sources,
        collect_func=collect_posts,
        limit=args.limit,
        relevance_threshold=args.relevance_threshold,
        synthesize_threshold=args.synthesize_threshold,
        run_type="radar",
    )
    _emit({"radar": result, "llm_status": _runtime_status()}, args)
    return 0


async def daily(args: argparse.Namespace) -> int:
    await db.init_db()
    _reset_runtime_status()
    result = await radar_mod.run_watchlist(
        collect_func=collect_posts,
        limit=args.limit,
        relevance_threshold=args.relevance_threshold,
        synthesize_threshold=args.synthesize_threshold,
        run_type=args.run_type,
    )
    result["title"] = args.title
    payload = {"daily": result, "llm_status": _runtime_status()}
    if args.auto_scan:
        payload["auto_scans"] = await _run_auto_scans(
            result,
            max_scans=args.max_full_scans,
            full_scan_limit=args.full_scan_limit,
            source_limit=args.full_scan_source_limit,
            force=args.force_auto_scan,
        )
        payload["llm_status"] = _runtime_status()
    should_send = (
        args.telegram_always
        or _should_notify_daily(result)
        or bool(payload.get("auto_scans"))
    )
    if args.telegram and should_send:
        text = daily_to_telegram_html(
            result,
            payload.get("auto_scans") or [],
            payload.get("llm_status"),
        )
        try:
            candidate_ids = [
                item.get("candidate_id") for item in result.get("results") or []
                if _daily_event_type(item) == "new_candidate" and item.get("candidate_id")
            ]
            sent = await notifier.send_telegram_text(
                text, chat_id=args.telegram_chat_id,
                reply_markup=_candidate_command_keyboard(candidate_ids),
            )
            payload["telegram"] = {
                "sent": True,
                "message_id": sent.get("result", {}).get("message_id"),
            }
        except Exception as exc:
            payload["telegram"] = {
                "sent": False,
                "reason": "send_failed",
                "error": str(exc),
            }
    elif args.telegram:
        payload["telegram"] = {"sent": False, "reason": "below_threshold"}
    _emit(payload, args)
    return _scheduled_exit_code(payload, result.get("results") or [])


async def _build_scan_payload(
    *,
    topic: str,
    posts: list[dict],
    counts: dict,
    source_limit: int,
) -> dict:
    idea_ids = await analyzer.run_analysis(topic, posts)
    ideas = [await db.get_idea_by_id(idea_id) for idea_id in idea_ids]
    ideas = [idea for idea in ideas if idea]
    for idea in ideas:
        idea["evidence"] = analyzer.evidence_for_idea(idea, posts, limit=5)
        idea["evidence_warnings"] = analyzer.validate_idea_evidence(idea, posts)
        idea["evidence_quality"] = analyzer.evidence_quality_for_idea(idea, posts)
    project_plan = None
    if ideas:
        best_idea = sorted(ideas, key=lambda item: int(item.get("score") or 0), reverse=True)[0]
        project_plan = await analyzer.synthesize_project_plan(topic, best_idea, posts)
        project_plan["idea_id"] = best_idea.get("id")
        project_plan["idea_title"] = best_idea.get("title")
        project_plan["idea_score"] = best_idea.get("score")
    return {
        "topic": topic,
        "created_at": _utc_now(),
        "sources": counts,
        "posts_collected": len(posts),
        "idea_ids": idea_ids,
        "ideas": ideas,
        "project_plan": project_plan,
        "top_sources": _top_posts(posts, source_limit),
    }


def _looks_english(idea: dict) -> bool:
    text = " ".join([
        str(idea.get("title") or ""),
        str(idea.get("summary") or ""),
        str(idea.get("opportunity") or ""),
        str(idea.get("two_percent_edge") or ""),
        " ".join(idea.get("pain_points") or []),
    ])
    latin = len(re.findall(r"[A-Za-z]", text))
    cyrillic = len(re.findall(r"[А-Яа-яЁё]", text))
    return latin > max(40, cyrillic * 2)


async def _translate_idea_to_russian(idea: dict) -> dict:
    payload = {
        "title": idea.get("title", ""),
        "summary": idea.get("summary", ""),
        "pain_points": idea.get("pain_points", []),
        "opportunity": idea.get("opportunity", ""),
        "competitors": idea.get("competitors", []),
        "two_percent_edge": idea.get("two_percent_edge", ""),
    }
    return await llm.complete_json(
        max_tokens=1200,
        temperature=0.1,
        system=(
            "Translate product opportunity fields into natural Russian. "
            "Keep product names, repository names, API/protocol names, and brand names in English. "
            "Return valid JSON only with the same keys: title, summary, pain_points, "
            "opportunity, competitors, two_percent_edge."
        ),
        user=json.dumps(payload, ensure_ascii=False),
    )


async def _run_auto_scans(
    daily_result: dict,
    *,
    max_scans: int,
    full_scan_limit: int,
    source_limit: int,
    force: bool = False,
) -> list[dict]:
    if max_scans <= 0:
        return []
    candidates = [
        item for item in daily_result.get("results") or []
        if item.get("full_scan_enabled") and (force or item.get("should_synthesize"))
    ]
    candidates = sorted(
        candidates,
        key=lambda item: (
            int(item.get("priority") or 0),
            int(item.get("high_relevance") or 0),
            int(item.get("new_posts") or 0),
        ),
        reverse=True,
    )[:max_scans]

    scans = []
    for item in candidates:
        topic = item.get("topic") or ""
        posts = await db.get_posts_for_topic(topic, limit=full_scan_limit)
        posts, _ = topic_relevance.filter_posts(topic, posts)
        if not posts:
            scans.append({"topic": topic, "status": "skipped", "reason": "no_saved_posts"})
            continue
        counts = {}
        for post in posts:
            source = post.get("source") or "unknown"
            counts[source] = counts.get(source, 0) + 1
        try:
            scan_payload = await _build_scan_payload(
                topic=topic,
                posts=posts,
                counts=counts,
                source_limit=source_limit,
            )
            report_path = _write_report(scan_payload, "md")
            scans.append({
                "topic": topic,
                "status": "completed",
                "report": str(report_path),
                "idea_ids": scan_payload.get("idea_ids", []),
                "ideas_count": len(scan_payload.get("ideas") or []),
                "project_plan": scan_payload.get("project_plan"),
            })
        except Exception as exc:
            scans.append({"topic": topic, "status": "failed", "error": str(exc)})
    return scans


def _parse_sources(raw: str | None) -> list[str]:
    values = [s.strip().lower() for s in (raw.split(",") if raw else DEFAULT_SOURCES)]
    sources = []
    for value in values:
        if not value:
            continue
        if value not in COLLECTORS:
            raise SystemExit(f"Unknown source '{value}'. Available: {', '.join(COLLECTORS)}")
        normalized = {
            "hn": "hackernews",
            "ios": "appstore",
            "so": "stackoverflow",
            "gh_discussions": "github_discussions",
            "crates": "cratesio",
            "ph": "producthunt",
            "twitter": "x",
        }.get(value, value)
        if normalized not in sources:
            sources.append(normalized)
    return sources


def _dedupe_posts(posts: Iterable[dict]) -> list[dict]:
    seen = set()
    unique = []
    for post in posts:
        key = (post.get("source"), post.get("external_id"))
        if key in seen:
            continue
        if not post.get("title"):
            continue
        seen.add(key)
        unique.append(post)
    return unique


def _top_posts(posts: Iterable[dict], limit: int) -> list[dict]:
    ranked = sorted(
        (post for post in posts if post.get("source") != "reddit"),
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
        }
        for post in ranked[:limit]
    ]


def _emit(payload: dict, args: argparse.Namespace) -> None:
    output = to_markdown(payload) if args.format == "md" else json.dumps(
        payload, ensure_ascii=False, indent=2
    )
    if args.output:
        path = Path(args.output)
    elif getattr(args, "save_report", False):
        path = _report_path(payload.get("topic", "niche-scout"), args.format)
    else:
        print(output)
        return

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(output, encoding="utf-8")
    print(str(path))


def _write_report(payload: dict, fmt: str = "md") -> Path:
    output = to_markdown(payload) if fmt == "md" else json.dumps(
        payload, ensure_ascii=False, indent=2
    )
    path = _report_path(payload.get("topic", "niche-scout"), fmt)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(output, encoding="utf-8")
    return path


def _should_notify_daily(payload: dict) -> bool:
    """Telegram is an action inbox, not a mirror of routine monitoring."""
    return any(_daily_event_type(item) for item in payload.get("results") or [])


def _scheduled_exit_code(payload: dict, radar_results: list[dict]) -> int:
    """Expose degraded scheduled runs to systemd without treating quiet days as errors."""
    telegram = payload.get("telegram") or {}
    if telegram.get("reason") == "send_failed" or telegram.get("error"):
        return 3
    if any(item.get("model_quality") == "degraded" for item in radar_results):
        return 4
    return 0


def _daily_event_type(item: dict) -> str | None:
    if bool(item.get("candidate_id")) and bool(item.get("candidate_is_new")):
        return "new_candidate"
    opportunity = item.get("opportunity") or {}
    if (
        bool(item.get("candidate_id"))
        and int(opportunity.get("new_signals") or 0) >= 2
        and int(opportunity.get("signal_velocity") or 0) >= 2
    ):
        return "reinforcement"
    return None


def _report_path(topic: str, fmt: str) -> Path:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", topic.lower()).strip("-") or "topic"
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return Path("reports") / f"{slug}-{stamp}.{fmt}"


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _reset_runtime_status() -> None:
    llm.reset_stats()
    analyzer.reset_runtime_stats()


def _runtime_status() -> dict:
    return {
        "llm": llm.get_stats(),
        "analyzer": analyzer.get_runtime_stats(),
    }


def _publication_risks(project: Path) -> list[str]:
    risks = []
    forbidden_names = {
        ".env", "beta-leads.jsonl", "state.json", "cert.pem", "key.pem",
        "niche_scout.db",
    }
    for path in project.rglob("*"):
        if not path.is_file() or ".git" in path.parts:
            continue
        if path.name in forbidden_names or path.suffix in {".pem", ".key", ".p12"}:
            risks.append(f"private file present: {path.relative_to(project)}")
    if not (project / ".gitignore").exists():
        risks.append(".gitignore is missing")
    return risks


def _discovery_telegram(rows: list[dict | None]) -> str:
    rows = [row for row in rows if row]
    lines = [
        "<b>Niche Scout: найдены новые кандидаты</b>",
        "",
        f"Требуют решения: {len(rows)}",
        "Ниже только гипотезы, прошедшие автоматическую проверку. /approve запускает предварительную оценку, а не разработку.",
    ]
    for row in rows[:3]:
        title = html_escape(row.get("opportunity_title") or row.get("topic") or "")
        details = row.get("score_details") or {}
        evidence = row.get("evidence") or []
        gate = opportunities.candidate_approval_gate(row)
        metrics = row.get("metrics") or {}
        mode = details.get("market_mode")
        kind = details.get("product_status") or {
            "near-miss": "Почти взлетевший продукт",
            "winners": "Успешный продукт для переупаковки",
        }.get(mode, "Подтвержденный спрос")
        lines.extend([
            "",
            f"<b>#{row.get('id')} · {title}</b>",
            f"Тип: {kind} · доказательность {int(row.get('score') or 0)}/100",
            ("<b>Метрики:</b> "
             f"боль {metrics.get('pain_score', 0)}/10 · спрос {metrics.get('demand_score', 0)}/10 · "
             f"переход {metrics.get('switching_score', 0)}/10 · оплата {metrics.get('payment_score', 0)}/10 · "
             f"MVP {metrics.get('buildability_score', 0)}/10"),
            f"<b>Прямые подтверждения:</b> {gate['direct_count']} из {gate['origins_count']} независимых origin",
            "<b>Описание кандидата:</b>",
            html_escape(_candidate_expanded_description(row, gate)),
        ])
        if details.get("benchmark_takeaway"):
            lines.append(f"<b>Что взять за ориентир:</b> {html_escape(details['benchmark_takeaway'])}")
        edge = details.get("feature_edge") or (row.get("claims") or [{}])[0].get("claim")
        if edge:
            lines.append(f"<b>Ключевая проверка:</b> {html_escape(edge)}")
        lines.extend([
            f"<b>Следующий шаг:</b> {html_escape(details.get('next_test') or 'провести предварительную оценку спроса и конкурентов')}",
            f"<b>Риски до решения:</b> {html_escape('; '.join(gate['blockers']) or 'критических автоматических блокеров нет')}",
            "<b>Источники:</b>",
            *[_telegram_evidence_link(item) for item in evidence[:3] if item.get("url")],
            "<b>Решение:</b>",
            f"• отдельный продукт: <code>/approve {row.get('id')}</code>",
            f"• не подходит: <code>/reject {row.get('id')}</code>",
            f"• подробный бриф для проверки и ИИ: <code>/context {row.get('id')}</code>",
        ])
    return "\n".join(lines)


def _candidate_expanded_description(row: dict, gate: dict | None = None) -> str:
    gate = gate or opportunities.candidate_approval_gate(row)
    details = row.get("score_details") or {}
    evidence = gate.get("direct_evidence") or row.get("evidence") or []
    title = row.get("opportunity_title") or row.get("topic") or "кандидат"
    segment = details.get("segment_wedge") or f"пользователей решений в категории «{row.get('topic') or title}»"
    problem = details.get("why_stalled") or row.get("reason") or "обнаружен повторяющийся незакрытый сценарий"
    solution = details.get("proposed_product") or (
        f"проверить узкий продукт, который закрывает сценарий «{title}», "
        "не копируя существующие решения целиком"
    )
    examples = [str(item.get("title") or "") for item in evidence[:2] if item.get("title")]
    proof = (
        f"Основание: {gate.get('direct_count', 0)} прямых сигналов из "
        f"{gate.get('origins_count', 0)} независимых источников"
    )
    if examples:
        proof += "; среди них: " + "; ".join(examples)
    return (
        f"Для кого: {segment}.\n"
        f"Проблема: {problem}.\n"
        f"Предварительная концепция: {solution}.\n"
        f"{proof}. До разработки нужно проверить конкурентов, платёжный спрос и самый узкий MVP."
    )


def _candidate_command_keyboard(rows_or_ids) -> dict | None:
    ids = []
    for item in rows_or_ids or []:
        candidate_id = item.get("id") if isinstance(item, dict) else item
        if candidate_id and candidate_id not in ids:
            ids.append(int(candidate_id))
    if not ids:
        return None
    keyboard = []
    for candidate_id in ids[:3]:
        keyboard.append([
            {"text": f"/context {candidate_id}"},
            {"text": f"/approve {candidate_id}"},
            {"text": f"/reject {candidate_id}"},
        ])
    return {
        "keyboard": keyboard,
        "resize_keyboard": True,
        "one_time_keyboard": True,
        "input_field_placeholder": "Выберите действие по кандидату",
    }


def candidate_context_to_markdown(row: dict) -> str:
    gate = opportunities.candidate_approval_gate(row)
    details = row.get("score_details") or {}
    metrics = row.get("metrics") or {}
    evidence = gate.get("direct_evidence") or row.get("evidence") or []
    metric_labels = {
        "pain_score": "сила боли", "demand_score": "спрос",
        "switching_score": "готовность сменить решение",
        "payment_score": "готовность платить", "buildability_score": "реализуемость MVP",
    }
    lines = [
        f"# Бриф кандидата #{row.get('id')}", "",
        f"## Что найдено", _candidate_expanded_description(row, gate), "",
        "## Продуктовая гипотеза",
        details.get("feature_edge") or row.get("reason") or "Требует формулировки.", "",
        "## Почему это может быть возможностью",
        f"- Почему продукт получил внимание: {details.get('why_attention') or 'требует конкурентного анализа'}",
        f"- Какой разрыв остался: {details.get('why_stalled') or row.get('reason') or 'требует уточнения'}",
        f"- Что предлагается сделать: {details.get('proposed_product') or 'определить после предварительной оценки'}",
        f"- Что взять у существующих решений: {details.get('benchmark_takeaway') or 'определить после анализа конкурентов'}", "",
        "## Оценка сигналов",
        f"- Общая доказательность: {int(row.get('score') or 0)}/100",
        *[f"- {metric_labels.get(key, key)}: {value}/10" for key, value in metrics.items()],
        f"- Прямых сигналов: {gate['direct_count']}",
        f"- Независимых источников: {gate['origins_count']}", "",
        "## Что пока неизвестно",
        "- размер и динамика рынка",
        "- основные конкуренты и их позиционирование",
        "- готовность аудитории платить",
        "- наиболее дешёвый канал привлечения",
        "- лицензии и ограничения исходных проектов", "",
        "## Доказательства для ручной проверки",
    ]
    for index, item in enumerate(evidence[:8], start=1):
        title = item.get("title") or "Источник"
        url = item.get("url") or ""
        lines.append(f"{index}. [{title}]({url})" if url else f"{index}. {title}")
    lines.extend([
        "", "## Задание для внешней ИИ-модели",
        "Проверь продуктовую гипотезу только по указанным данным и доступным актуальным источникам. "
        "Проведи анализ конкурентов, уточни целевой сегмент, предложи узкий MVP, модель монетизации, "
        "ключевые риски и тесты, которые могут опровергнуть гипотезу. Явно отделяй подтверждённые факты "
        "от предположений и не выдумывай отсутствующие данные.", "",
        "## Ваше действие",
        "1. Откройте минимум три ссылки выше.",
        "2. Проверьте, действительно ли они подтверждают одну и ту же проблему.",
        f"3. Если подтверждают: `/confirm_evidence {row.get('id')}`.",
        f"4. Если не подтверждают: `/reject {row.get('id')}`.",
    ])
    return "\n".join(lines).rstrip() + "\n"


def _telegram_evidence_link(item: dict) -> str:
    title = html_escape(str(item.get("title") or "Источник")[:110])
    url = html_escape(str(item.get("url") or ""))
    source = html_escape(str(item.get("source") or "source").title())
    return f'• <a href="{url}">{title}</a> ({source})'


def html_escape(value: str) -> str:
    return (
        str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )


def to_markdown(payload: dict) -> str:
    if "candidate_context" in payload:
        return candidate_context_to_markdown(payload["candidate_context"])
    if "approval_gate" in payload:
        gate = payload["approval_gate"]
        candidate = payload.get("candidate") or {}
        lines = [
            f"# Кандидат #{candidate.get('id')} не допущен к оценке", "",
            f"- Прямых сигналов: {gate.get('direct_count', 0)}",
            f"- Независимых origin: {gate.get('origins_count', 0)}",
            "- Причины:",
            *[f"  - {item}" for item in gate.get("blockers") or []],
            "",
            "Кандидат не утверждён. Нужны дополнительные прямые жалобы, запросы или возражения пользователей.",
        ]
        return "\n".join(lines) + "\n"
    if "reddit_purge" in payload:
        item = payload["reddit_purge"]
        return f"# Reddit data purge\n\n- Deleted rows: {item.get('deleted', 0)}\n- Scope: {item.get('scope')}\n"
    if "digital_product" in payload:
        item = payload["digital_product"]
        if not item.get("created", True):
            return "# Цифровой продукт не создан\n\n" + "\n".join(f"- {error}" for error in item.get("quality_errors") or []) + "\n"
        listing = item.get("listing") or {}
        return "\n".join([
            "# Цифровой продукт подготовлен", "",
            f"- ID: {item.get('digital_product_id')}", f"- Название: {listing.get('title')}",
            f"- Аудитория: {listing.get('audience')}",
            f"- Цена: {listing.get('price_cents', 0) / 100:.2f} {listing.get('currency')}",
            f"- PDF: {item.get('pdf')}", f"- Пакет: {item.get('package')}",
            "- Статус: draft; требуется проверка человеком",
        ]) + "\n"
    if "digital_product_publish" in payload:
        item = payload["digital_product_publish"]
        return "\n".join(["# Черновик товара создан", "", f"- Площадка: {item.get('platform')}", f"- Статус: {item.get('status')}", f"- External ID: {item.get('external_id')}", f"- Следующий шаг: {item.get('next_action')}"]) + "\n"
    if "repository_momentum" in payload:
        return repository_momentum_to_markdown(payload["repository_momentum"])
    if "discovery" in payload:
        return discovery_to_markdown(payload["discovery"])
    if "release_package" in payload:
        package = payload["release_package"]
        return (
            f"# Release package\n\n- Путь: {package.get('path')}\n"
            + "\n".join(f"- {name}" for name in package.get("files") or [])
            + "\n"
        )
    if "lifecycle" in payload:
        row = payload["lifecycle"]
        candidate = payload.get("candidate") or {}
        return (
            f"# Product pipeline #{row.get('candidate_id')}\n\n"
            f"- Проект: {candidate.get('opportunity_title') or candidate.get('topic')}\n"
            f"- Стадия: {row.get('stage')}\n"
            f"- Локальный путь: {row.get('project_path') or '-'}\n"
            f"- GitHub: {row.get('repository_url') or '-'}\n"
            f"- Release package: {row.get('release_path') or '-'}\n"
        )
    if "daily" in payload:
        return daily_to_markdown(
            payload["daily"],
            payload.get("auto_scans") or [],
            payload.get("telegram"),
            payload.get("llm_status"),
        )
    if "radar" in payload:
        return radar_to_markdown(payload["radar"], payload.get("llm_status"))
    if "watch_topics" in payload:
        return watchlist_to_markdown(payload["watch_topics"])
    if "trend_runs" in payload:
        return trends_to_markdown(payload["trend_runs"])
    if "health" in payload:
        return health_to_markdown(payload["health"])
    if "candidates" in payload:
        return candidates_to_markdown(payload["candidates"])
    if "candidate_detail" in payload:
        return candidate_detail_to_markdown(
            payload["candidate_detail"], payload.get("candidate_lifecycle")
        )
    if "market_opportunities" in payload:
        return market_opportunities_to_markdown(
            payload.get("market_mode", ""),
            payload.get("topic", ""),
            payload.get("market_opportunities") or [],
        )
    if "candidate" in payload:
        if "candidate_evaluation" in payload:
            return candidate_evaluation_to_markdown(payload["candidate"], payload["candidate_evaluation"])
        return candidates_to_markdown([payload["candidate"]])
    if payload.get("message"):
        message_labels = {
            "ideas_translated": "Идеи переведены",
            "watch_topic_saved": "Тема добавлена в наблюдение",
            "watch_topic_disabled": "Тема отключена",
            "candidate_outcome_saved": "Результат проверки кандидата сохранён",
        }
        lines = [f"# {message_labels.get(payload.get('message'), payload.get('message'))}", ""]
        for key, value in payload.items():
            if key != "message":
                lines.append(f"- {key}: {value}")
        return "\n".join(lines).rstrip() + "\n"

    topic = payload.get("topic", "")
    ideas = payload.get("ideas") or []
    lines = []
    if topic:
        lines.append(f"# Отчёт Niche Scout: {topic}")
        lines.append("")
    if payload.get("llm_status"):
        lines.extend(_llm_status_markdown(payload.get("llm_status")))
        lines.append("")
    if "sources" in payload:
        lines.append("## Сбор данных")
        lines.append(f"- Собрано постов: {payload.get('posts_collected', 0)}")
        for source, count in payload.get("sources", {}).items():
            lines.append(f"- {source}: {count}")
        lines.append("")

    if ideas:
        lines.append("## Продуктовые возможности")
        for idea in ideas:
            lines.append(f"### #{idea.get('id')} {idea.get('title')}")
            lines.append(f"- Тип: {TYPE_LABELS.get(idea.get('type'), idea.get('type'))}")
            lines.append(f"- Оценка: {idea.get('score')}/100")
            lines.append(f"- Тема: {idea.get('topic')}")
            if idea.get("evidence_quality"):
                lines.append(f"- Качество evidence: {_evidence_quality_label(idea.get('evidence_quality'))}")
            warnings = idea.get("evidence_warnings") or []
            if warnings:
                lines.append(f"- Evidence warnings: {', '.join(warnings)}")
            lines.append("")
            lines.append("**Краткое описание**")
            lines.append(str(idea.get("summary") or "").strip())
            lines.append("")
            lines.append("**Главные боли**")
            for point in idea.get("pain_points") or []:
                lines.append(f"- {point}")
            lines.append("")
            lines.append("**Возможность**")
            lines.append(str(idea.get("opportunity") or "").strip())
            lines.append("")
            lines.append("**Конкуренты**")
            competitors = idea.get("competitors") or []
            lines.append(", ".join(competitors) if competitors else "-")
            lines.append("")
            lines.append("**+2% преимущество**")
            lines.append(str(idea.get("two_percent_edge") or "").strip())
            lines.append("")
            evidence = idea.get("evidence") or []
            if evidence:
                lines.append("**Evidence**")
                for row in evidence:
                    title = row.get("title", "")
                    url = row.get("url") or ""
                    prefix = (
                        f"- [{row.get('source')}/{row.get('category')}/"
                        f"rel {row.get('relevance')}/score {row.get('score')}] "
                    )
                    lines.append(prefix + (f"[{title}]({url})" if url else title))
                lines.append("")
        project_plan = payload.get("project_plan")
        if project_plan:
            lines.append("## Подробное ТЗ на MVP")
            if project_plan.get("idea_title"):
                score = project_plan.get("idea_score")
                suffix = f" · score {score}/100" if score else ""
                lines.append(f"- Базовая идея: #{project_plan.get('idea_id')} {project_plan.get('idea_title')}{suffix}")
            if project_plan.get("product_thesis"):
                lines.append("")
                lines.append("**Тезис продукта**")
                lines.append(str(project_plan.get("product_thesis") or "").strip())
            _append_plan_section(lines, "Кому продаём", project_plan.get("target_users") or [])
            _append_plan_section(lines, "MVP", project_plan.get("mvp_scope") or [])
            _append_plan_section(lines, "Функциональные требования", project_plan.get("functional_requirements") or [])
            _append_plan_section(lines, "Нефункциональные требования", project_plan.get("non_functional_requirements") or [])
            _append_plan_section(lines, "Архитектура и границы компонентов", project_plan.get("architecture") or [])
            _append_plan_section(lines, "Модель данных", project_plan.get("data_model") or [])
            _append_plan_section(lines, "Критерии приёмки", project_plan.get("acceptance_criteria") or [])
            _append_plan_section(lines, "Не входит в MVP", project_plan.get("out_of_scope") or [])
            _append_plan_section(lines, "План реализации", project_plan.get("implementation_steps") or [])
            _append_plan_section(lines, "Валидация", project_plan.get("validation_plan") or [])
            _append_plan_section(lines, "Риски", project_plan.get("risks") or [])
            _append_plan_section(lines, "Следующие 72 часа", project_plan.get("next_72h") or [])
            handoff_prompt = _plan_handoff_prompt(payload, project_plan)
            if handoff_prompt:
                lines.append("")
                lines.append("**Handoff для coding CLI**")
                lines.append("```text")
                lines.append(handoff_prompt)
                lines.append("```")
            lines.append("")
    else:
        lines.append("Продуктовые возможности не сгенерированы.")
        lines.append("")

    top_sources = payload.get("top_sources") or []
    if top_sources:
        lines.append("## Лучшие evidence-ссылки")
        for row in top_sources:
            title = row.get("title", "")
            url = row.get("url") or ""
            source = row.get("source", "")
            category = row.get("category") or "-"
            score = row.get("score", 0)
            if url:
                lines.append(f"- [{source}/{category}/score {score}] [{title}]({url})")
            else:
                lines.append(f"- [{source}/{category}/score {score}] {title}")
    return "\n".join(lines).rstrip() + "\n"


def discovery_to_markdown(payload: dict) -> str:
    lines = [
        "# Ежедневный поиск продуктов", "",
        f"- Проверено категорий: {len(payload.get('topics') or [])}",
        f"- Новых кандидатов: {len(payload.get('new_candidate_ids') or [])}", "",
    ]
    for result in payload.get("results") or []:
        radar_item = result.get("radar") or {}
        hits = result.get("market_hits") or []
        lines.append(f"## {result.get('topic')}")
        lines.append("- Проверены линии: новый спрос · near-miss · успешные продукты")
        unavailable = [
            f"{name}={state.get('status')}"
            for name, state in (radar_item.get("source_health") or {}).items()
            if state.get("status") in {"error", "unconfigured", "empty"}
        ]
        if unavailable:
            lines.append(f"- Ограничения источников: {', '.join(unavailable)}")
        if radar_item.get("candidate_id"):
            marker = "новый" if radar_item.get("candidate_is_new") else "уже известен"
            lines.append(f"- Новый спрос: кандидат #{radar_item.get('candidate_id')} ({marker})")
        for hit in hits:
            lines.append(
                f"- {hit.get('mode')}: {hit.get('product')} · {hit.get('score')}/100"
                + (f" · кандидат #{hit.get('candidate_id')}" if hit.get("candidate_id") else "")
            )
        if not hits and not radar_item.get("candidate_id"):
            lines.append("- Кандидатов нет")
        lines.append("")
    for row in payload.get("new_candidates") or []:
        gate = opportunities.candidate_approval_gate(row)
        lines.extend([
            f"## Решение по кандидату #{row.get('id')}",
            f"- Продукт: {row.get('opportunity_title') or row.get('topic')}",
            f"- Гипотеза: {row.get('reason') or '-'}",
            f"- Evidence score: {row.get('score') or 0}/100",
            f"- Прямые сигналы: {gate['direct_count']} из {gate['origins_count']} origin",
            f"- Блокеры: {'; '.join(gate['blockers']) or 'нет'}",
            "- Следующий шаг: approve запускает предварительную оценку; reject сохраняет решение в истории.",
            f"- Подробный бриф: `context {row.get('id')}`", "",
        ])
    return "\n".join(lines).rstrip() + "\n"


def candidates_to_markdown(rows: list[dict]) -> str:
    if not rows:
        return "# Кандидаты в проекты\n\nНет кандидатов с выбранным статусом.\n"
    labels = {
        "pending": "ожидает решения",
        "approved": "подтверждён",
        "rejected": "отклонён",
        "evaluated": "предварительно оценён",
        "documented": "документирован",
    }
    lines = ["# Кандидаты в проекты", ""]
    for row in rows:
        title = row.get("opportunity_title") or row.get("topic")
        lines.append(f"## #{row.get('id')} {title}")
        lines.append(f"- Статус: {labels.get(row.get('status'), row.get('status'))}")
        if row.get("score"):
            lines.append(f"- Оценка evidence: {row.get('score')}/100")
        metrics = row.get("metrics") or {}
        if metrics:
            lines.append(
                "- Сигналы: "
                f"боль {metrics.get('pain_score', 0)}/10 · "
                f"спрос {metrics.get('demand_score', 0)}/10 · "
                f"переход {metrics.get('switching_score', 0)}/10 · "
                f"оплата {metrics.get('payment_score', 0)}/10 · "
                f"реализуемость {metrics.get('buildability_score', 0)}/10"
            )
        lines.append(f"- Основание: {row.get('reason') or '-'}")
        if row.get("report_path"):
            lines.append(f"- Документ: {row.get('report_path')}")
        status = row.get("status")
        if status == "pending":
            lines.append(f"- Решение: `approve {row.get('id')}` или `reject {row.get('id')}`")
        elif status == "approved":
            lines.append(f"- Следующий шаг: `evaluate {row.get('id')}`")
        elif status == "evaluated":
            lines.append(f"- Вердикт: {row.get('verdict') or '-'}")
            if row.get("verdict") in {"GO", "ALPHA_GO"}:
                lines.append(f"- Следующий шаг: `document {row.get('id')}`")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def candidate_detail_to_markdown(row: dict, lifecycle: dict | None = None) -> str:
    title = row.get("opportunity_title") or row.get("topic") or "Кандидат"
    metrics = row.get("metrics") or {}
    details = row.get("score_details") or {}
    evidence = row.get("evidence") or []
    origins = {topic_relevance.signal_origin(item) for item in evidence}
    decision_checks = [
        ("Evidence score не ниже 65/100", int(row.get("score") or 0) >= 65),
        ("Минимум два независимых origin", len(origins) >= 2),
        ("Спрос не ниже 7/10", int(metrics.get("demand_score") or 0) >= 7),
        ("Реализуемость не ниже 5/10", int(metrics.get("buildability_score") or 0) >= 5),
        (
            "Есть сигнал перехода или оплаты",
            int(metrics.get("switching_score") or 0) >= 4
            or int(metrics.get("payment_score") or 0) >= 3,
        ),
    ]
    decision_ready = all(passed for _, passed in decision_checks)
    lines = [
        f"# Кандидат #{row.get('id')}: {title}", "",
        f"- Статус: {row.get('status')}",
        f"- Стадия: {(lifecycle or {}).get('stage') or '-'}",
        f"- Evidence score: {row.get('score') or 0}/100",
        f"- Вердикт: {row.get('verdict') or 'ещё не оценён'}",
        f"- Основание: {row.get('reason') or '-'}", "",
        "## Краткая продуктовая оценка",
        f"- Что за продукт: {details.get('product_description') or '-'}",
        f"- Почему получил внимание: {details.get('why_attention') or '-'}",
        f"- Почему оставил возможность: {details.get('why_stalled') or '-'}",
        f"- Что взять за ориентир: {details.get('benchmark_takeaway') or '-'}",
        f"- Что предлагается проверить: {details.get('proposed_product') or '-'}", "",
        "## Рекомендация системы",
        (
            "- **APPROVE для предварительной оценки:** evidence достаточно, чтобы проверить "
            "конкурентов, сегмент и экономику. Это ещё не решение о разработке."
            if decision_ready else
            "- **HOLD:** evidence пока не проходит обязательные критерии; разработку не начинать."
        ),
        *[f"- [{'x' if passed else ' '}] {label}" for label, passed in decision_checks], "",
        "## Сигналы",
        f"- Боль: {metrics.get('pain_score', 0)}/10",
        f"- Спрос: {metrics.get('demand_score', 0)}/10",
        f"- Готовность перейти: {metrics.get('switching_score', 0)}/10",
        f"- Готовность платить: {metrics.get('payment_score', 0)}/10",
        f"- Реализуемость: {metrics.get('buildability_score', 0)}/10", "",
        "## Доказательства",
    ]
    if evidence:
        for item in evidence[:8]:
            source = str(item.get("source") or "source").title()
            title = item.get("title") or item.get("url") or "Источник"
            url = item.get("url") or ""
            lines.append(f"- [{title}]({url}) — {source}" if url else f"- {title} — {source}")
    else:
        lines.append("- Нет сохранённых доказательств")
    lines.extend(["", "## Следующий шаг"])
    status = row.get("status")
    if status == "pending":
        if decision_ready:
            lines.append(f"- `/approve {row.get('id')}` — запустить предварительную оценку и анализ конкурентов")
        lines.append(f"- `/reject {row.get('id')}` — закрыть кандидата")
    elif status == "evaluated" and row.get("verdict") in {"GO", "ALPHA_GO"}:
        lines.append(f"- Подготовить документацию: `/document {row.get('id')}`")
    elif status == "evaluated":
        lines.append("- Выполнить условия из отчёта оценки или оставить проект в архиве")
    else:
        lines.append("- Действий не требуется")
    if row.get("report_path"):
        lines.append(f"- Отчёт: `{row.get('report_path')}`")
    return "\n".join(lines).rstrip() + "\n"


def market_opportunities_to_markdown(mode: str, topic: str, rows: list[dict]) -> str:
    mode_label = {
        "winners": "Успешные продукты для переупаковки",
        "near-miss": "Продукты, которые почти взлетели",
    }.get(mode, mode)
    lines = [f"# {mode_label}: {topic}", ""]
    if not rows:
        return "\n".join(lines + [
            "Подходящих продуктов с подтверждённым разрывом пока не найдено.",
            "Это не означает отсутствия рынка: нужны дополнительные продуктовые источники.",
        ]) + "\n"
    for index, row in enumerate(rows, 1):
        lines.extend([
            f"## {index}. {row.get('product')} · {row.get('score')}/100 · {row.get('verdict')}",
            f"- Почему интересно: {row.get('thesis')}",
            f"- Для кого начать: {row.get('segment_wedge')}",
            f"- Как переупаковать: {row.get('repackage')}",
            f"- Что взять за ориентир: {row.get('benchmark_takeaway')}",
            f"- Главное улучшение: {row.get('feature_edge')}",
            f"- Не копировать: {row.get('do_not_copy')}",
            f"- Следующий тест: {row.get('next_test')}",
            "- Доказательства:",
        ])
        for post in row.get("evidence") or []:
            title, url = post.get("title", ""), post.get("url", "")
            lines.append(f"  - [{title}]({url})" if url else f"  - {title}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def repository_momentum_to_markdown(payload: dict) -> str:
    lines = [
        "# Niche Scout: динамика репозиториев", "",
        f"- Проверено репозиториев: {payload.get('repositories_checked', 0)}",
        f"- Новых кандидатов: {len(payload.get('new_candidate_ids') or [])}",
    ]
    health = payload.get("source_health") or {}
    lines.append("- Источники: " + ", ".join(
        f"{name}={item.get('status')}" for name, item in health.items()
    ))
    labels = {
        "star_burst": "резкий прирост звёзд", "fast_riser": "быстрый молодой проект",
        "popular_underbuilt": "популярный, но недоработанный", "benchmark": "успешный ориентир",
    }
    for index, item in enumerate(payload.get("results") or [], 1):
        kinds = ", ".join(labels.get(kind, kind) for kind in item.get("kinds") or [])
        lines.extend([
            "", f"## {index}. {item.get('full_name')} · {item.get('score')}/100",
            f"- Тип: {kinds}",
            f"- Что это: {item.get('description') or 'описание отсутствует'}",
            f"- Звёзды: {item.get('stars')} · прирост: +{item.get('star_delta')} "
            f"({item.get('star_delta_per_day')}/день) · с запуска: {item.get('stars_per_day')}/день",
            f"- Открытые issues: {item.get('open_issues')} · последняя активность: {item.get('stale_days')} дней назад",
            f"- Ссылка: {item.get('url')}",
            "- Решение: сначала изучить top issues, лицензию и конкурентов; не копировать проект целиком.",
        ])
        for issue in item.get("top_issues") or []:
            lines.append(f"  - Issue ({issue.get('comments', 0)} комментариев): [{issue.get('title')}]({issue.get('url')})")
    return "\n".join(lines).rstrip() + "\n"


def candidate_evaluation_to_markdown(candidate: dict, evaluation: dict) -> str:
    title = candidate.get("opportunity_title") or candidate.get("topic")
    lines = [
        f"# Предварительная оценка кандидата #{candidate.get('id')}", "",
        f"## {title}",
        f"- Вердикт: **{evaluation.get('verdict')}**",
        f"- Уверенность: {evaluation.get('confidence')}%",
        f"- Evidence score: {evaluation.get('score')}/100", "",
    ]
    blockers = evaluation.get("blockers") or []
    if blockers:
        lines.append("## Почему проект пока не GO")
        lines.extend(f"- {item}" for item in blockers)
        lines.append("")
    lines.append("## Checklist")
    for item in evaluation.get("checklist") or []:
        lines.append(f"- [{'x' if item.get('passed') else ' '}] {item.get('item')}")
    conditions = evaluation.get("conditions_to_go") or []
    if conditions:
        lines.extend(["", "## Условия перехода в GO"])
        lines.extend(f"- {item}" for item in conditions)
    if candidate.get("evidence_reviewed_at"):
        lines.extend(["", f"Следующий шаг: сформировать подробное ТЗ для кандидата #{candidate.get('id')}."])
    else:
        lines.extend([
            "", "## Решение от человека",
            "Откройте evidence-ссылки, проверьте соответствие выводам и подтвердите:",
            f"`/confirm_evidence {candidate.get('id')}`",
            "До этого подробное ТЗ заблокировано.",
        ])
    return "\n".join(lines).rstrip() + "\n"


def radar_to_markdown(item: dict, llm_status: dict | None = None) -> str:
    marker = "требуется решение" if item.get("candidate_id") else "наблюдение"
    lines = [
        f"# Niche Scout Radar: {item.get('topic', '')}",
        "",
        f"- Собрано постов: {item.get('posts_collected', 0)}",
        f"- Новых сигналов: {item.get('new_posts', 0)}",
        f"- Новых сильных сигналов: {item.get('new_high_relevance', 0)}",
        f"- Независимых origins новых сильных сигналов: {item.get('new_signal_origins', 0)}",
        f"- Качество классификации: {item.get('model_quality', 'unknown')} "
        f"(эвристика: {item.get('heuristic_classifications', 0)})",
        f"- Сильных сигналов: {item.get('high_relevance', 0)}",
        f"- Средняя релевантность: {item.get('avg_relevance', 0)}/10",
        f"- Статус: {marker}",
        f"- Вывод: {_daily_conclusion(item)}",
        f"- Следующий шаг: {_daily_action_text(item)}",
    ]
    if llm_status:
        lines.extend(_llm_status_markdown(llm_status))
    lines.append("")
    if item.get("sources"):
        lines.append("## Источники")
        for source, count in item["sources"].items():
            health = (item.get("source_health") or {}).get(source) or {}
            status = health.get("status") or "unknown"
            detail = f" — {health.get('detail')}" if health.get("detail") else ""
            lines.append(f"- {source}: {count} · {status}{detail}")
        lines.append("")
    keywords = _display_keywords(item.get("top_keywords") or [], limit=8)
    if keywords:
        lines.append("## Повторяющиеся сигналы")
        lines.append(", ".join(keywords))
        lines.append("")
    if item.get("top_sources"):
        lines.append("## Лучшие evidence-ссылки")
        for row in item["top_sources"]:
            new_mark = "new" if row.get("is_new") else "seen"
            title = row.get("title", "")
            url = row.get("url", "")
            line = (
                f"- [{new_mark}/{row.get('source')}/{row.get('category')}/"
                f"rel {row.get('relevance')}/score {row.get('score')}] "
            )
            lines.append(line + (f"[{title}]({url})" if url else title))
    return "\n".join(lines).rstrip() + "\n"


def daily_to_markdown(
    payload: dict,
    auto_scans: list[dict] | None = None,
    telegram_status: dict | None = None,
    llm_status: dict | None = None,
) -> str:
    title = payload.get("title") or "Niche Scout: ежедневный мониторинг спроса"
    pending = [item for item in payload.get("results") or [] if item.get("candidate_id")]
    lines = [
        f"# {title}",
        "",
        f"- Требуют решения: {len(pending)}",
        f"- Тем в наблюдении: {payload.get('topics_count', 0)}",
        f"- Время: {payload.get('created_at', '')}",
    ]
    if llm_status:
        lines.extend(_llm_status_markdown(llm_status))
    lines.append("")
    for item in payload.get("results") or []:
        marker = "ТРЕБУЕТСЯ РЕШЕНИЕ" if item.get("candidate_id") else "наблюдение"
        lines.append(f"## {item.get('topic')} — {marker}")
        lines.append(f"- Вывод: {_daily_conclusion(item)}")
        lines.append(f"- Новых сигналов: {item.get('new_posts', 0)}")
        lines.append(f"- Новых сильных сигналов: {item.get('new_high_relevance', 0)}")
        lines.append(f"- Независимых origins: {item.get('new_signal_origins', 0)}")
        lines.append(
            f"- Качество классификации: {item.get('model_quality', 'unknown')} "
            f"(эвристика: {item.get('heuristic_classifications', 0)})"
        )
        lines.append(f"- Сильных сигналов: {item.get('high_relevance', 0)}")
        lines.append(f"- Средняя релевантность: {item.get('avg_relevance', 0)}/10")
        lines.append(f"- Следующий шаг: {_daily_action_text(item)}")
        unhealthy = [
            f"{source}: {data.get('status')}"
            for source, data in (item.get("source_health") or {}).items()
            if data.get("status") in {"error", "unconfigured", "empty"}
        ]
        if unhealthy:
            lines.append(f"- Ограничения источников: {', '.join(unhealthy)}")
        keywords = _display_keywords(item.get("top_keywords") or [], limit=8)
        if keywords:
            lines.append(f"- Повторяющиеся сигналы: {', '.join(keywords)}")
        top = item.get("top_sources") or []
        if top:
            lines.append("- Лучшие источники:")
        for row in top[:5]:
            title = row.get("title", "")
            url = row.get("url", "")
            prefix = (
                f"  - [{_source_label(row.get('source'))} / "
                f"{_category_label(row.get('category'))} / рел. {row.get('relevance')}/10] "
            )
            lines.append(prefix + (f"[{title}]({url})" if url else title))
        lines.append("")
    if auto_scans:
        lines.append("## Полный анализ")
        for item in auto_scans:
            line = f"- {item.get('topic')} — {_scan_status_label(item.get('status'))}"
            if item.get("report"):
                line += f" ({item.get('report')})"
            if item.get("idea_ids"):
                line += f" идеи={item.get('idea_ids')}"
            if item.get("project_plan"):
                plan = item.get("project_plan") or {}
                line += f" план={plan.get('idea_title') or 'готов'}"
            if item.get("reason"):
                line += f" причина={item.get('reason')}"
            if item.get("error"):
                line += f" ошибка={item.get('error')}"
            lines.append(line)
        lines.append("")
    if telegram_status:
        lines.append("## Telegram")
        lines.append(f"- sent: {telegram_status.get('sent')}")
        if telegram_status.get("reason"):
            lines.append(f"- reason: {telegram_status.get('reason')}")
        if telegram_status.get("error"):
            lines.append(f"- error: {telegram_status.get('error')}")
        if telegram_status.get("message_id"):
            lines.append(f"- message_id: {telegram_status.get('message_id')}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def daily_to_telegram_html(
    payload: dict,
    auto_scans: list[dict] | None = None,
    llm_status: dict | None = None,
) -> str:
    title = payload.get("title") or "Niche Scout: ежедневный мониторинг спроса"
    events = [item for item in payload.get("results") or [] if _daily_event_type(item)]
    lines = [f"<b>{_html(title)}</b>", ""]
    new_count = sum(_daily_event_type(item) == "new_candidate" for item in events)
    reinforced = sum(_daily_event_type(item) == "reinforcement" for item in events)
    lines.append(f"Новых кандидатов: <b>{new_count}</b> · усилено известных: <b>{reinforced}</b>")
    lines.append("")
    if not events:
        lines.append("Новых кандидатов, прошедших обязательные критерии, нет.")
        lines.append("")
        for item in payload.get("results") or []:
            quality = "нормально" if item.get("model_quality") == "ok" else "нестабильно"
            lines.append(
                f"<b>{_html(item.get('topic'))}</b>: "
                f"сильных сигналов {int(item.get('high_relevance') or 0)}, "
                f"новых {int(item.get('new_high_relevance') or 0)}, "
                f"классификация — {quality}."
            )
        lines.append("")
        lines.append("Действие: продолжать мониторинг; ручного решения сейчас не требуется.")
        lines.append("")
    for item in events:
        candidate_id = item.get("candidate_id")
        opportunity = item.get("opportunity") or {}
        title = opportunity.get("title") or item.get("topic")
        lines.append(f"<b>Кандидат #{candidate_id}: {_html(title)}</b>")
        event_type = _daily_event_type(item)
        lines.append(
            "Статус: <b>нужно ваше решение</b>"
            if event_type == "new_candidate"
            else "Статус: <b>появились существенные новые подтверждения</b>"
        )
        if opportunity.get("score") is not None:
            lines.append(f"Оценка evidence: <b>{opportunity.get('score')}/100</b>")
        metrics = opportunity.get("metrics") or {}
        if metrics:
            lines.append(
                "Спрос: " + _html(
                    f"{metrics.get('demand_score', 0)}/10 · "
                    f"готовность перейти {metrics.get('switching_score', 0)}/10 · "
                    f"готовность платить {metrics.get('payment_score', 0)}/10"
                )
            )
        lines.append("Почему: " + _html(_daily_conclusion(item)))
        top = [row for row in (item.get("top_sources") or []) if row.get("is_new")]
        if top:
            lines.append("Новые подтверждения:")
        for row in top[:3]:
            title = _html(_short_title(row.get("title", ""), 105))
            url = row.get("url") or ""
            label = (
                f"{_source_label(row.get('source'))} · "
                f"{_category_label(row.get('category'))} · "
                f"рел. {row.get('relevance')}/10"
            )
            if url:
                lines.append(f"- <a href=\"{_html_attr(url)}\">{title}</a> ({_html(label)})")
            else:
                lines.append(f"- {title} ({_html(label)})")
        if event_type == "new_candidate":
            lines.append("Действие: " + _html(_daily_action_text(item)))
        else:
            lines.append("Действие: пересмотреть карточку кандидата; повторное одобрение не требуется")
        lines.append("")
    if auto_scans:
        lines.append("<b>Полный анализ</b>")
        for item in auto_scans:
            topic = _html(item.get("topic"))
            status = _html(_scan_status_label(item.get("status")))
            report = _html(item.get("report") or "")
            ideas = item.get("idea_ids") or []
            line = f"- {topic}: {status}"
            if ideas:
                line += " · идеи: " + _html(", ".join(str(i) for i in ideas))
            if item.get("project_plan"):
                plan = item.get("project_plan") or {}
                title = plan.get("idea_title") or "готов"
                next_steps = plan.get("next_72h") or []
                line += " · план: " + _html(str(title))
                if next_steps:
                    line += " · 72ч: " + _html(str(next_steps[0]))
            if report:
                line += f" · отчёт: {report}"
            if item.get("error"):
                line += " · ошибка: " + _html(item.get("error"))
            lines.append(line)
        lines.append("")
    return "\n".join(lines).strip()


def _source_label(source) -> str:
    return {
        "reddit": "Reddit",
        "appstore": "App Store",
        "hackernews": "Hacker News",
        "github": "GitHub",
        "github_discussions": "GitHub Discussions",
        "gitlab": "GitLab",
        "npm": "npm",
        "cratesio": "crates.io",
        "devto": "Dev.to",
        "stackoverflow": "Stack Overflow",
        "producthunt": "Product Hunt",
        "x": "X",
        "trustmrr": "TrustMRR",
    }.get(str(source or ""), str(source or "source"))


def _llm_status_markdown(status: dict) -> list[str]:
    return [f"- {_llm_status_line(status)}"]


def _llm_status_line(status: dict) -> str:
    llm_stats = status.get("llm") or {}
    analyzer_stats = status.get("analyzer") or {}
    parts = [
        "LLM",
        f"primary_ok={llm_stats.get('primary_ok', 0)}",
        f"primary_failed={llm_stats.get('primary_failed', 0)}",
        f"fallback_ok={llm_stats.get('fallback_ok', 0)}",
        f"fallback_failed={llm_stats.get('fallback_failed', 0)}",
        f"heuristic={analyzer_stats.get('heuristic_classifications', 0)}",
    ]
    model = llm_stats.get("last_model")
    if model:
        parts.append(f"model={model}")
    if analyzer_stats.get("batch_failures"):
        parts.append(f"batch_failures={analyzer_stats.get('batch_failures')}")
    if analyzer_stats.get("project_plan_fallbacks"):
        parts.append(f"plan_fallbacks={analyzer_stats.get('project_plan_fallbacks')}")
    return " · ".join(parts)


def _append_plan_section(lines: list[str], title: str, items: list) -> None:
    if not items:
        return
    lines.append("")
    lines.append(f"**{title}**")
    for item in items:
        lines.append(f"- {item}")


def _select_plan_idea(ideas: list[dict]) -> dict:
    def cyrillic_score(idea: dict) -> int:
        text = " ".join([
            str(idea.get("title") or ""),
            str(idea.get("summary") or ""),
            str(idea.get("opportunity") or ""),
            str(idea.get("two_percent_edge") or ""),
        ])
        return len(re.findall(r"[А-Яа-яЁё]", text))

    def quality_rank(value) -> int:
        return {"strong": 3, "medium": 2, "weak": 1}.get(str(value or ""), 0)

    return sorted(
        ideas,
        key=lambda idea: (
            -len(idea.get("evidence_warnings") or []),
            quality_rank(idea.get("evidence_quality")),
            cyrillic_score(idea),
            int(idea.get("score") or 0),
        ),
        reverse=True,
    )[0]


def _plan_handoff_prompt(payload: dict, project_plan: dict) -> str:
    topic = payload.get("topic") or ""
    ideas = payload.get("ideas") or []
    idea = ideas[0] if ideas else {}
    evidence = idea.get("evidence") or payload.get("top_sources") or []
    evidence_lines = []
    for row in evidence[:8]:
        evidence_lines.append(
            f"- {row.get('source')}/{row.get('category')} rel={row.get('relevance')} "
            f"score={row.get('score')}: {row.get('title')} {row.get('url') or ''}"
        )
    return "\n".join([
        "Ты сильная продуктово-техническая модель. На основе Niche Scout брифа ниже сделай детальный план реализации MVP.",
        "Не выдумывай факты вне evidence. Если данных не хватает, явно пометь как гипотезу.",
        "",
        f"Тема: {topic}",
        f"Идея: #{idea.get('id')} {idea.get('title')} (score {idea.get('score')}/100)",
        f"Тип: {idea.get('type')}",
        f"Summary: {idea.get('summary')}",
        f"Opportunity: {idea.get('opportunity')}",
        f"+2% edge: {idea.get('two_percent_edge')}",
        "",
        "Pain points:",
        *[f"- {point}" for point in (idea.get("pain_points") or [])],
        "",
        "Предварительный план:",
        json.dumps(project_plan, ensure_ascii=False, indent=2),
        "",
        "Evidence:",
        *evidence_lines,
        "",
        "Сделай: PRD, MVP scope, архитектуру, 2-недельный roadmap, риски, validation checklist.",
    ]).strip()


def _daily_action_text(item: dict) -> str:
    topic = str(item.get("topic") or "topic")
    new_posts = int(item.get("new_posts") or 0)
    new_high = int(item.get("new_high_relevance") or 0)
    origins = int(item.get("new_signal_origins") or 0)
    high = int(item.get("high_relevance") or 0)
    if item.get("candidate_id"):
        candidate_id = item["candidate_id"]
        return f"выбрать кандидата /approve {candidate_id} или отклонить /reject {candidate_id}"
    if item.get("model_quality") == "degraded":
        return "качество классификации снижено; шаг 2 заблокирован, повторить после восстановления LLM"
    if new_posts == 0:
        return "нового спроса нет; полный скан сегодня не нужен, держать в наблюдении"
    if new_high == 0:
        return "есть новые упоминания, но без сильного сигнала; только наблюдать"
    if new_high >= 3 and origins < 2:
        return "сильные сигналы сконцентрированы в одном origin; проверить вручную, полный скан пока не запускать"
    if high >= 20:
        return "сигнал накопленный, но свежих сильных мало; достаточно недельного полного анализа"
    return "сигнал слабый; только наблюдать"


def _daily_conclusion(item: dict) -> str:
    if item.get("candidate_id"):
        return (
            f"обнаружен устойчивый новый спрос: {item.get('new_high_relevance', 0)} "
            f"сильных сигналов из {item.get('new_signal_origins', 0)} независимых источников"
        )
    if item.get("model_quality") == "degraded":
        return "данных недостаточно для решения из-за сбоя классификации"
    if int(item.get("new_high_relevance") or 0) > 0:
        if int(item.get("new_signal_origins") or 0) >= 2:
            return "новые сигналы относятся к разным проблемам и пока не образуют один подтверждённый кластер"
        return "есть отдельные сильные сигналы, но подтверждения из независимых источников пока нет"
    return "новых подтверждений спроса нет"


def _evidence_quality_label(value) -> str:
    return {
        "strong": "сильное",
        "medium": "среднее",
        "weak": "слабое",
    }.get(str(value or ""), str(value or "-"))


def _category_label(category) -> str:
    return {
        "Pain": "боль",
        "Fear": "страх",
        "Need": "запрос",
        "Objection": "возражение",
    }.get(str(category or ""), str(category or "-"))


def _scan_status_label(status) -> str:
    return {
        "completed": "готово",
        "failed": "ошибка",
        "skipped": "пропущено",
    }.get(str(status or ""), str(status or "-"))


def _display_keywords(keywords: list[str], limit: int = 6) -> list[str]:
    noise = {
        "describe", "solution", "there", "some", "only", "hosted", "self",
        "service", "server", "application", "platform", "other", "more",
        "astralabe", "astrlabe", "client", "clients", "create", "created",
        "implement", "implementation", "question", "answer", "answered",
        "documentation", "docs", "example", "examples", "project", "projects",
        "please", "show", "build", "building", "open", "live",
        "know", "return", "link", "their", "people", "back", "doesn", "click",
        "iframe", "error", "scrollview",
    }
    result = []
    seen = set()
    for keyword in keywords:
        raw = str(keyword or "").strip().lower()
        if not raw or raw in noise:
            continue
        label = _keyword_label(raw)
        if label in seen:
            continue
        seen.add(label)
        result.append(label)
        if len(result) >= limit:
            break
    return result


def _keyword_label(keyword: str) -> str:
    return {
        "scroll": "прокрутка",
        "scrolling": "прокрутка",
        "autoscroll": "автопрокрутка",
        "control": "управление",
        "remote": "удалённое управление",
        "speed": "скорость",
        "sync": "синхронизация",
        "privacy": "приватность",
        "gdpr": "GDPR",
        "subscription": "подписка",
        "paywall": "paywall",
        "mirror": "зеркалирование",
        "mirroring": "зеркалирование",
        "offline": "офлайн",
        "local": "локальная обработка",
        "export": "экспорт",
        "import": "импорт",
        "api": "API",
        "integration": "интеграция",
        "analytics": "аналитика",
        "open-source": "open source",
        "opensource": "open source",
        "docker": "Docker",
        "deploy": "деплой",
        "dashboard": "дашборд",
        "latency": "задержка",
        "bug": "баги",
        "bugs": "баги",
        "crash": "краши",
        "crashes": "краши",
        "settings": "настройки",
        "content": "контент",
        "voice": "голос",
        "whisper": "Whisper",
    }.get(keyword, keyword)


def _short_title(title, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(title or "")).strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _html(value) -> str:
    return (
        str(value or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _html_attr(value) -> str:
    return _html(value).replace('"', "&quot;")


def watchlist_to_markdown(topics: list[dict]) -> str:
    lines = ["# Niche Scout: темы в наблюдении", ""]
    if not topics:
        lines.append("Watchlist пуст.")
        return "\n".join(lines) + "\n"
    for item in topics:
        status = "активна" if item.get("active") else "отключена"
        sources = item.get("sources") or ",".join(DEFAULT_SOURCES)
        mode = "полный анализ по расписанию" if item.get("full_scan") else "только radar"
        lines.append(
            f"- {item.get('topic')} [{status}] приоритет={item.get('priority')} "
            f"частота={item.get('cadence')} режим={mode} источники={sources}"
        )
    return "\n".join(lines).rstrip() + "\n"


def trends_to_markdown(runs: list[dict]) -> str:
    lines = ["# Niche Scout: история мониторинга", ""]
    if not runs:
        lines.append("Истории radar/daily пока нет.")
        return "\n".join(lines) + "\n"
    for item in runs:
        marker = "запустить полный анализ" if item.get("should_synthesize") else "наблюдать"
        lines.append(
            f"- #{item.get('id')} {item.get('created_at')} · {item.get('topic')} "
            f"({item.get('run_type')}) · {marker}"
        )
        lines.append(
            f"  новых={item.get('new_posts')} сильных={item.get('high_relevance')} "
            f"средняя={item.get('avg_relevance')}/10 собрано={item.get('posts_collected')}"
        )
        keywords = _display_keywords(item.get("top_keywords") or [], limit=8)
        if keywords:
            lines.append(f"  сигналы: {', '.join(keywords)}")
    return "\n".join(lines).rstrip() + "\n"


def health_to_markdown(item: dict) -> str:
    env = item.get("env") or {}
    latest = item.get("latest_trend_run") or {}
    recommendation = "запустить полный анализ" if latest.get("should_synthesize") else "наблюдать"
    lines = [
        "# Niche Scout: состояние",
        "",
        f"- База: {item.get('db_path')} ({'ok' if item.get('db_exists') else 'не найдена'})",
        f"- Темы в наблюдении: {item.get('watch_topics_active')}/{item.get('watch_topics_total')} активны",
        f"- Источники по умолчанию: {', '.join(item.get('default_sources') or [])}",
        "",
        "## Окружение",
        f"- LLM provider: {env.get('llm_provider')}",
        f"- Anthropic key: {_yes_no(env.get('anthropic_key'))}",
        f"- OpenAI-compatible key: {_yes_no(env.get('openai_key'))}",
        f"- OpenAI base URL: {env.get('openai_base_url') or '-'}",
        f"- OpenAI model: {env.get('openai_model') or '-'}",
        f"- Fallback key: {_yes_no(env.get('fallback_key'))}",
        f"- Fallback base URL: {env.get('fallback_base_url') or '-'}",
        f"- Fallback model: {env.get('fallback_model') or '-'}",
        f"- Fallback chain: {env.get('fallback_models') or '-'}",
        f"- GitHub token: {_yes_no(env.get('github_token'))}",
        f"- Reddit API: {_yes_no(env.get('reddit_client'))}",
        f"- X API token: {_yes_no(env.get('x_bearer_token'))}",
        f"- Product Hunt token: {_yes_no(env.get('producthunt_token'))}",
        f"- TrustMRR API URL: {_yes_no(env.get('trustmrr_api_url'))}",
        f"- TrustMRR token: {_yes_no(env.get('trustmrr_token'))}",
        f"- Telegram bot token: {_yes_no(env.get('telegram_bot_token'))}",
        f"- Telegram report chat: {_yes_no(env.get('telegram_report_chat_id'))}",
        "",
    ]
    if latest:
        lines.extend([
            "## Последний мониторинг",
            f"- #{latest.get('id')} {latest.get('created_at')} · {latest.get('topic')} ({latest.get('run_type')})",
            f"- новых={latest.get('new_posts')} сильных={latest.get('high_relevance')} средняя={latest.get('avg_relevance')}/10",
            f"- рекомендация: {recommendation}",
        ])
    else:
        lines.append("## Последний мониторинг\n- пока нет")
    return "\n".join(lines).rstrip() + "\n"


def _yes_no(value) -> str:
    return "да" if value else "нет"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Find underserved product opportunities.")
    parser.add_argument("--format", choices=["json", "md"], default="json")
    parser.add_argument("--output", help="Write result to this path")
    parser.add_argument("--save-report", action="store_true", help="Write result under reports/")
    sub = parser.add_subparsers(dest="command", required=True)

    scan = sub.add_parser("scan", help="Collect posts and generate ideas")
    scan.add_argument("topic")
    scan.add_argument("--sources", help="Comma-separated sources: appstore,hackernews,github,github_discussions,gitlab,npm,cratesio,devto,stackoverflow,producthunt,x,trustmrr; reddit requires approval")
    scan.add_argument("--limit", type=int, default=220, help="Max total posts sent to analysis")
    scan.add_argument("--source-limit", type=int, default=15)
    scan.set_defaults(func=scan_topic)

    collect = sub.add_parser("collect", help="Collect posts without LLM analysis")
    collect.add_argument("topic")
    collect.add_argument("--sources", help="Comma-separated sources: appstore,hackernews,github,github_discussions,gitlab,npm,cratesio,devto,stackoverflow,producthunt,x,trustmrr; reddit requires approval")
    collect.add_argument("--limit", type=int, default=100)
    collect.set_defaults(func=collect_only)

    retry_cmd = sub.add_parser(
        "retry-classifications",
        help="Reprocess a bounded number of queued LLM classification batches",
    )
    retry_cmd.add_argument("--limit", type=int, default=3)
    retry_cmd.set_defaults(func=retry_classifications)

    momentum_cmd = sub.add_parser(
        "repo-momentum", help="Find fast-growing and underbuilt GitHub/GitLab repositories"
    )
    momentum_cmd.add_argument("--candidate-threshold", type=int, default=75)
    momentum_cmd.add_argument("--max-candidates", type=int, default=3)
    momentum_cmd.add_argument("--telegram", action="store_true")
    momentum_cmd.add_argument("--telegram-chat-id")
    momentum_cmd.set_defaults(func=repo_momentum)

    digital_cmd = sub.add_parser("digital-product", help="Create an evidence-backed PDF guide package")
    digital_cmd.add_argument("id", type=int, help="Candidate ID")
    digital_cmd.add_argument("--type", choices=["guide", "mini-book", "checklist"], default="guide")
    digital_cmd.add_argument("--price", type=float, default=9.0)
    digital_cmd.add_argument("--currency", default="USD")
    digital_cmd.add_argument("--output-root", default="reports/digital-products")
    digital_cmd.add_argument("--force", action="store_true")
    digital_cmd.set_defaults(func=create_digital_product)

    reddit_purge_cmd = sub.add_parser("purge-reddit", help="Delete expired or all stored Reddit rows")
    reddit_purge_cmd.add_argument("--all", action="store_true", help="Delete all Reddit-derived rows")
    reddit_purge_cmd.set_defaults(func=purge_reddit)

    publish_digital_cmd = sub.add_parser("digital-publish", help="Create a marketplace draft after explicit approval")
    publish_digital_cmd.add_argument("id", type=int, help="Digital product ID")
    publish_digital_cmd.add_argument("--platform", choices=["shopify", "gumroad", "lemonsqueezy"], required=True)
    publish_digital_cmd.add_argument("--confirm-draft", action="store_true")
    publish_digital_cmd.set_defaults(func=publish_digital_product)

    scout_cmd = sub.add_parser("scout", help="Find winner-remix or near-miss products")
    scout_cmd.add_argument("mode", choices=["winners", "near-miss"])
    scout_cmd.add_argument("topic")
    scout_cmd.add_argument("--sources", help="Comma-separated product and complaint sources")
    scout_cmd.add_argument("--limit", type=int, default=300)
    scout_cmd.add_argument("--result-limit", type=int, default=5)
    scout_cmd.set_defaults(func=scout_market)

    discover_cmd = sub.add_parser(
        "discover-daily",
        help="Rotate product categories and search demand, near-miss and winner-remix lanes",
    )
    discover_cmd.add_argument("--topics-per-day", type=int, default=3)
    discover_cmd.add_argument(
        "--sources",
        default="github,github_discussions,gitlab,npm,cratesio,appstore,producthunt,hackernews,devto,stackoverflow",
        help="Comma-separated discovery sources",
    )
    discover_cmd.add_argument("--limit", type=int, default=100)
    discover_cmd.add_argument("--result-limit", type=int, default=3)
    discover_cmd.add_argument("--relevance-threshold", type=int, default=7)
    discover_cmd.add_argument("--synthesize-threshold", type=int, default=6)
    discover_cmd.add_argument("--candidate-threshold", type=int, default=65)
    discover_cmd.add_argument("--telegram", action="store_true")
    discover_cmd.add_argument("--telegram-chat-id")
    discover_cmd.set_defaults(func=discover_daily)

    list_cmd = sub.add_parser("ideas", help="List saved ideas")
    list_cmd.add_argument("--limit", type=int, default=10)
    list_cmd.set_defaults(func=list_ideas)

    detail_cmd = sub.add_parser("detail", help="Show one saved idea")
    detail_cmd.add_argument("id", type=int)
    detail_cmd.set_defaults(func=detail)

    candidates_cmd = sub.add_parser("candidates", help="List project candidates awaiting a decision")
    candidates_cmd.add_argument("--status", choices=["pending", "approved", "rejected", "evaluated", "documented"])
    candidates_cmd.add_argument("--limit", type=int, default=20)
    candidates_cmd.set_defaults(func=candidates)

    candidate_cmd = sub.add_parser("candidate", help="Show one project candidate")
    candidate_cmd.add_argument("id", type=int)
    candidate_cmd.set_defaults(func=candidate_detail)

    context_cmd = sub.add_parser("context", help="Create a readable candidate validation brief")
    context_cmd.add_argument("id", type=int)
    context_cmd.set_defaults(func=candidate_context)

    for command in ("approve", "reject"):
        decision_cmd = sub.add_parser(command, help=f"{command.title()} a project candidate")
        decision_cmd.add_argument("id", type=int)
        decision_cmd.set_defaults(func=decide_candidate)

    confirm_cmd = sub.add_parser("confirm-evidence", help="Confirm that saved evidence links were reviewed")
    confirm_cmd.add_argument("id", type=int)
    confirm_cmd.add_argument("--notes", default="")
    confirm_cmd.set_defaults(func=confirm_evidence)

    evaluate_cmd = sub.add_parser("evaluate", help="Assign GO/HOLD/REJECT to an approved candidate")
    evaluate_cmd.add_argument("id", type=int)
    evaluate_cmd.set_defaults(func=evaluate_candidate)

    document_cmd = sub.add_parser("document", help="Create a development-ready MVP specification after a GO verdict")
    document_cmd.add_argument("id", type=int)
    document_cmd.add_argument("--force", action="store_true")
    document_cmd.add_argument("--sources")
    document_cmd.add_argument("--limit", type=int, default=220)
    document_cmd.add_argument("--source-limit", type=int, default=15)
    document_cmd.add_argument("--refresh", action="store_true")
    document_cmd.add_argument("--no-llm", action="store_true")
    document_cmd.set_defaults(func=document_candidate)

    outcome_cmd = sub.add_parser("outcome", help="Record real validation results for a candidate")
    outcome_cmd.add_argument("id", type=int)
    outcome_cmd.add_argument("--result", required=True, choices=["validated", "invalidated", "inconclusive", "launched"])
    outcome_cmd.add_argument("--interviews", type=int, default=0)
    outcome_cmd.add_argument("--registrations", type=int, default=0)
    outcome_cmd.add_argument("--preorders", type=int, default=0)
    outcome_cmd.add_argument("--notes")
    outcome_cmd.set_defaults(func=record_outcome)

    lifecycle_cmd = sub.add_parser("pipeline", help="Show lifecycle stage for a candidate")
    lifecycle_cmd.add_argument("id", type=int)
    lifecycle_cmd.set_defaults(func=lifecycle)

    stage_cmd = sub.add_parser("stage", help="Advance a candidate through the product lifecycle")
    stage_cmd.add_argument("id", type=int)
    stage_cmd.add_argument("stage", choices=product_pipeline.STAGES)
    stage_cmd.add_argument("--project-path")
    stage_cmd.add_argument("--repository-url")
    stage_cmd.add_argument("--note")
    stage_cmd.set_defaults(func=advance_stage)

    release_cmd = sub.add_parser("release-pack", help="Generate GitHub and launch artifacts")
    release_cmd.add_argument("id", type=int)
    release_cmd.add_argument("--project-path")
    release_cmd.add_argument("--output-root", default="reports/releases")
    release_cmd.add_argument("--force", action="store_true")
    release_cmd.set_defaults(func=release_pack)

    publish_cmd = sub.add_parser("publish-github", help="Publish a release-ready project with gh")
    publish_cmd.add_argument("id", type=int)
    publish_cmd.add_argument("--repo", required=True, help="OWNER/REPOSITORY")
    publish_cmd.add_argument("--public", action="store_true")
    publish_cmd.add_argument("--confirm-public", action="store_true")
    publish_cmd.set_defaults(func=publish_github)

    # Deprecated evaluate options remain accepted for old integrations.
    evaluate_cmd.add_argument("--sources")
    evaluate_cmd.add_argument("--limit", type=int, default=220)
    evaluate_cmd.add_argument("--source-limit", type=int, default=15)
    evaluate_cmd.add_argument(
        "--refresh", action="store_true",
        help="Refresh external sources before evaluation instead of using saved evidence",
    )
    evaluate_cmd.add_argument(
        "--no-llm", action="store_true",
        help="Build the evaluation from saved ideas and a deterministic local plan",
    )

    plan_cmd = sub.add_parser("plan", help="Generate a step-2 implementation plan from saved data")
    plan_cmd.add_argument("topic", nargs="?")
    plan_cmd.add_argument("--idea-id", type=int)
    plan_cmd.add_argument("--limit", type=int, default=180)
    plan_cmd.add_argument("--evidence-limit", type=int, default=8)
    plan_cmd.add_argument("--no-llm", action="store_true", help="Build a deterministic local plan without calling an LLM")
    plan_cmd.set_defaults(func=plan)

    translate_cmd = sub.add_parser("translate-ideas", help="Translate saved ideas to Russian")
    translate_cmd.add_argument("--limit", type=int, default=20)
    translate_cmd.add_argument(
        "--only-english",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Skip ideas that already look mostly Russian",
    )
    translate_cmd.set_defaults(func=translate_ideas)

    sources_cmd = sub.add_parser("sources", help="Show source posts for a topic")
    sources_cmd.add_argument("topic")
    sources_cmd.add_argument("--limit", type=int, default=15)
    sources_cmd.set_defaults(func=sources)

    watch_cmd = sub.add_parser("watch", help="Add or update a watched topic")
    watch_cmd.add_argument("topic")
    watch_cmd.add_argument("--sources", help="Comma-separated sources for this topic")
    watch_cmd.add_argument("--priority", type=int, default=5)
    watch_cmd.add_argument("--cadence", choices=["daily", "weekly"], default="daily")
    watch_cmd.add_argument("--full-scan", action="store_true", help="Allow scheduled full scans later")
    watch_cmd.set_defaults(func=watch)

    unwatch_cmd = sub.add_parser("unwatch", help="Disable a watched topic")
    unwatch_cmd.add_argument("topic")
    unwatch_cmd.set_defaults(func=unwatch)

    watchlist_cmd = sub.add_parser("watchlist", help="List watched topics")
    watchlist_cmd.add_argument("--all", action="store_true", help="Include disabled topics")
    watchlist_cmd.set_defaults(func=watchlist)

    trends_cmd = sub.add_parser("trends", help="List recent radar/daily trend runs")
    trends_cmd.add_argument("--limit", type=int, default=20)
    trends_cmd.set_defaults(func=trends)

    health_cmd = sub.add_parser("health", help="Check local Niche Scout configuration")
    health_cmd.set_defaults(func=health)

    radar_cmd = sub.add_parser("radar", help="Lightweight collect + classify + trend metrics")
    radar_cmd.add_argument("topic")
    radar_cmd.add_argument("--sources", help="Comma-separated sources")
    radar_cmd.add_argument("--limit", type=int, default=120)
    radar_cmd.add_argument("--relevance-threshold", type=int, default=7)
    radar_cmd.add_argument("--synthesize-threshold", type=int, default=6)
    radar_cmd.set_defaults(func=radar)

    daily_cmd = sub.add_parser("daily", help="Run radar for all watched topics")
    daily_cmd.add_argument("--limit", type=int, default=120)
    daily_cmd.add_argument("--relevance-threshold", type=int, default=7)
    daily_cmd.add_argument("--synthesize-threshold", type=int, default=6)
    daily_cmd.add_argument("--title", default="Niche Scout: ежедневный мониторинг спроса")
    daily_cmd.add_argument("--run-type", default="daily")
    daily_cmd.add_argument("--telegram", action="store_true", help="Send digest to Telegram if signal thresholds are met")
    daily_cmd.add_argument("--telegram-always", action="store_true", help="Send a compact digest even when there are no actionable events")
    daily_cmd.add_argument("--telegram-chat-id", help="Override TELEGRAM_REPORT_CHAT_ID")
    daily_cmd.add_argument("--telegram-min-new", type=int, default=5)
    daily_cmd.add_argument("--telegram-min-high", type=int, default=4)
    daily_cmd.add_argument(
        "--auto-scan",
        action="store_true",
        help="Run limited full scans for watch topics marked --full-scan when radar says RUN FULL SCAN",
    )
    daily_cmd.add_argument("--max-full-scans", type=int, default=1)
    daily_cmd.add_argument("--full-scan-limit", type=int, default=160)
    daily_cmd.add_argument("--full-scan-source-limit", type=int, default=15)
    daily_cmd.add_argument(
        "--force-auto-scan",
        action="store_true",
        help="Run auto scans for full-scan watch topics even when no fresh trigger fired",
    )
    daily_cmd.set_defaults(func=daily)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return asyncio.run(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
