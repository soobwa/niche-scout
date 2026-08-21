"""
Telegram bot for niche-scout.

Commands:
  /scan <topic>   — collect data + analyze, generate product ideas
  /radar <topic>  — lightweight collect + classify + trend metrics
  /watch <topic>  — add a topic to daily monitoring
  /watchlist      — list watched topics
  /trends         — list recent radar/daily runs
  /ideas          — list latest ideas (sorted by score)
  /detail <id>    — full breakdown of one idea
  /sources <topic> — show top raw posts that led to ideas for a topic
  /help           — command reference
"""

import asyncio
import logging
from pathlib import Path
from telegram import KeyboardButton, ReplyKeyboardMarkup, Update
from telegram.helpers import escape_markdown
from telegram.ext import (
    Application, CommandHandler, ContextTypes,
)
from telegram.constants import ParseMode
from config import TELEGRAM_BOT_TOKEN, ALLOWED_USER_IDS
import database as db
import analyzer
import opportunities
import product_pipeline
import radar as radar_mod
from niche_scout_cli import (
    _build_scan_payload,
    _write_report,
    collect_posts,
    candidates_to_markdown,
    candidate_context_to_markdown,
    candidate_evaluation_to_markdown,
    radar_to_markdown,
    trends_to_markdown,
    watchlist_to_markdown,
)

logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ── Access control ────────────────────────────────────────────────────────────

def allowed(update: Update) -> bool:
    if not update.effective_user:
        return False
    if not ALLOWED_USER_IDS:
        return True  # open mode — no restriction
    return update.effective_user.id in ALLOWED_USER_IDS


def require_access(func):
    async def wrapper(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not allowed(update):
            await update.message.reply_text("Access denied.")
            return
        return await func(update, ctx)
    return wrapper


def md(value) -> str:
    return escape_markdown(str(value or ""), version=1)


# ── Type emoji map ────────────────────────────────────────────────────────────

TYPE_EMOJI = {
    "revive_oss": "🔄",
    "improve_paid": "💰",
    "new_niche": "🌱",
    "free_alternative": "🆓",
}

TYPE_LABEL = {
    "revive_oss": "Возрождение OSS",
    "improve_paid": "Улучшение платного инструмента",
    "new_niche": "Новая ниша",
    "free_alternative": "Бесплатная альтернатива",
}


# ── /help ─────────────────────────────────────────────────────────────────────

@require_access
async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    text = (
        "🔍 *Niche Scout* — поиск недооценённых продуктовых возможностей\n\n"
        "Команды:\n"
        "`/scan <topic>` — собрать публичные источники, затем сгенерировать идеи\n"
        "`/radar <topic>` — лёгкий мониторинг без полного синтеза\n"
        "`/watch <topic>` — добавить тему в ежедневный мониторинг\n"
        "`/watchlist` — список тем в мониторинге\n"
        "`/trends` — последние radar/daily запуски\n"
        "`/ideas` — последние найденные идеи\n"
        "`/candidates` — проекты, ожидающие решения\n"
        "`/approve <id>` — выбрать кандидата для подробной оценки\n"
        "`/reject <id>` — отклонить проект\n"
        "`/evaluate <id>` — оценить и документировать подтверждённый проект\n"
        "`/document <id>` — создать PRD после вердикта GO\n"
        "`/detail <id>` — полный разбор идеи\n"
        "`/sources <topic>` — исходные посты по теме\n\n"
        "Примеры:\n"
        "`/scan teleprompter app`\n"
        "`/radar teleprompter --sources github,stackoverflow,appstore`\n"
        "`/watch teleprompter --sources github,github_discussions,stackoverflow,hackernews,appstore --priority 8`"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)


def _parse_topic_options(args: list[str]) -> tuple[str, dict]:
    topic_parts = []
    options = {
        "sources": None,
        "priority": 5,
        "limit": 80,
        "full_scan": False,
    }
    i = 0
    while i < len(args):
        value = args[i]
        if value == "--sources" and i + 1 < len(args):
            options["sources"] = args[i + 1]
            i += 2
        elif value.startswith("--sources="):
            options["sources"] = value.split("=", 1)[1]
            i += 1
        elif value == "--priority" and i + 1 < len(args):
            options["priority"] = _safe_int(args[i + 1], 5)
            i += 2
        elif value.startswith("--priority="):
            options["priority"] = _safe_int(value.split("=", 1)[1], 5)
            i += 1
        elif value == "--limit" and i + 1 < len(args):
            options["limit"] = _safe_int(args[i + 1], 80)
            i += 2
        elif value.startswith("--limit="):
            options["limit"] = _safe_int(value.split("=", 1)[1], 80)
            i += 1
        elif value == "--full-scan":
            options["full_scan"] = True
            i += 1
        else:
            topic_parts.append(value)
            i += 1
    return " ".join(topic_parts).strip(), options


def _safe_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


async def _reply_plain(update: Update, text: str, reply_markup=None) -> None:
    chunks = []
    current = ""
    for paragraph in str(text).split("\n\n"):
        candidate = f"{current}\n\n{paragraph}".strip() if current else paragraph
        if current and len(candidate) > 3500:
            chunks.append(current)
            current = paragraph
        else:
            current = candidate
    if current:
        chunks.append(current)
    for index, chunk in enumerate(chunks or [""]):
        prefix = f"Часть {index + 1}/{len(chunks)}\n\n" if len(chunks) > 1 else ""
        await update.message.reply_text(
            prefix + chunk,
            disable_web_page_preview=True,
            reply_markup=reply_markup if index == len(chunks) - 1 else None,
        )


# ── /scan ─────────────────────────────────────────────────────────────────────

@require_access
async def cmd_scan(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    topic = " ".join(ctx.args).strip() if ctx.args else ""
    if not topic:
        await update.message.reply_text(
            "Формат: `/scan <topic>`\nПример: `/scan teleprompter`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    msg = await update.message.reply_text(
        f"🔍 Сканирую *{md(topic)}*...\n\n"
        "⏳ Собираю данные из Reddit, App Store, Hacker News, GitHub, Dev.to и Stack Overflow...",
        parse_mode=ParseMode.MARKDOWN,
    )

    try:
        all_posts, counts = await collect_posts(topic, None)
        counts_text = " · ".join(f"{name} {count}" for name, count in counts.items())

        await msg.edit_text(
            f"🔍 Сканирую *{md(topic)}*...\n\n"
            f"✅ Собрано: {md(counts_text)}\n"
            f"🧠 Анализирую {len(all_posts)} постов...",
            parse_mode=ParseMode.MARKDOWN,
        )

        if not all_posts:
            await msg.edit_text(
                f"⚠️ По теме *{md(topic)}* ничего не нашёл.\n"
                "Попробуй более широкую или другую формулировку.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        # Run classification + synthesis pipeline
        idea_ids = await analyzer.run_analysis(topic, all_posts)

        if not idea_ids:
            await msg.edit_text(
                f"⚠️ Анализ завершён, но сильных идей по *{md(topic)}* не найдено.\n"
                "Попробуй другую нишу.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        # Show results
        ideas = [await db.get_idea_by_id(i) for i in idea_ids]
        ideas = [i for i in ideas if i]

        lines = [f"✅ *Сканирование завершено:* `{md(topic)}`\n"]
        lines.append(f"Найдено идей: *{len(ideas)}*\n")
        for idea in ideas:
            emoji = TYPE_EMOJI.get(idea["type"], "💡")
            label = TYPE_LABEL.get(idea["type"], idea["type"])
            lines.append(
                f"{emoji} *#{idea['id']} — {md(idea['title'])}*\n"
                f"   _{md(label)}_ · Оценка: {idea['score']}/100\n"
                f"   {md(idea['summary'][:120])}...\n"
                f"   👉 /detail {idea['id']}\n"
            )

        await msg.edit_text(
            "\n".join(lines),
            parse_mode=ParseMode.MARKDOWN,
        )

    except Exception as e:
        logger.exception("Error in /scan")
        await msg.edit_text(f"❌ Error: {e}")


# ── /radar ────────────────────────────────────────────────────────────────────

@require_access
async def cmd_radar(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    topic, options = _parse_topic_options(ctx.args)
    if not topic:
        await update.message.reply_text(
            "Формат: `/radar <topic> [--sources github,gitlab,appstore] [--limit 80]`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    msg = await update.message.reply_text(f"⚙️ Radar: {topic}...")
    try:
        result = await radar_mod.run_topic(
            topic=topic,
            sources=options["sources"],
            collect_func=collect_posts,
            limit=options["limit"],
            relevance_threshold=7,
            synthesize_threshold=6,
            run_type="radar",
        )
        await msg.edit_text(
            radar_to_markdown(result)[:3900],
            disable_web_page_preview=True,
        )
    except Exception as exc:
        logger.exception("Error in /radar")
        await msg.edit_text(f"❌ Radar error: {exc}")


# ── /watch /unwatch /watchlist /trends ───────────────────────────────────────

@require_access
async def cmd_watch(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    topic, options = _parse_topic_options(ctx.args)
    if not topic:
        await update.message.reply_text(
            "Формат: `/watch <topic> [--sources github,appstore] [--priority 8] [--full-scan]`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return
    await db.add_watch_topic(
        topic=topic,
        sources=options["sources"],
        priority=options["priority"],
        cadence="daily",
        full_scan=options["full_scan"],
    )
    mode = "с auto-scan" if options["full_scan"] else "radar-only"
    await update.message.reply_text(
        f"✅ Добавил в watchlist: {topic}\n"
        f"priority={options['priority']} · mode={mode}\n"
        f"sources={options['sources'] or 'default'}"
    )


@require_access
async def cmd_unwatch(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    topic = " ".join(ctx.args).strip() if ctx.args else ""
    if not topic:
        await update.message.reply_text("Формат: `/unwatch <topic>`", parse_mode=ParseMode.MARKDOWN)
        return
    removed = await db.remove_watch_topic(topic)
    await update.message.reply_text(
        f"{'✅ Отключил' if removed else '⚠️ Не нашёл'}: {topic}"
    )


@require_access
async def cmd_watchlist(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    topics = await db.get_watch_topics(active_only=True)
    await _reply_plain(update, watchlist_to_markdown(topics))


@require_access
async def cmd_trends(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    limit = _safe_int(ctx.args[0], 10) if ctx.args else 10
    runs = await db.get_trend_runs(limit=limit)
    await _reply_plain(update, trends_to_markdown(runs))


@require_access
async def cmd_candidates(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    rows = await db.get_project_candidates(limit=20)
    await _reply_plain(update, candidates_to_markdown(rows))


@require_access
async def cmd_context(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ctx.args or not ctx.args[0].isdigit():
        await update.message.reply_text("Формат: /context <id>")
        return
    candidate_id = int(ctx.args[0])
    candidate = await db.get_project_candidate(candidate_id)
    if not candidate:
        await update.message.reply_text(f"Кандидат #{candidate_id} не найден.")
        return
    await _reply_plain(
        update,
        candidate_context_to_markdown(candidate),
        reply_markup=ReplyKeyboardMarkup(
            [[
                KeyboardButton(f"/confirm_evidence {candidate_id}"),
                KeyboardButton(f"/reject {candidate_id}"),
            ]],
            resize_keyboard=True,
            one_time_keyboard=True,
            input_field_placeholder="Подтвердите проверку evidence",
        ),
    )


async def _candidate_decision(update: Update, ctx: ContextTypes.DEFAULT_TYPE, status: str):
    if not ctx.args or not ctx.args[0].isdigit():
        command = "approve" if status == "approved" else "reject"
        await update.message.reply_text(f"Формат: /{command} <id>")
        return
    candidate_id = int(ctx.args[0])
    candidate = await db.get_project_candidate(candidate_id)
    if not candidate:
        await update.message.reply_text(f"Кандидат #{candidate_id} не найден.")
        return
    if status == "approved":
        gate = opportunities.candidate_approval_gate(candidate)
        if not gate["passed"]:
            blockers = "\n".join(f"- {item}" for item in gate["blockers"])
            await update.message.reply_text(
                f"Кандидат #{candidate_id} не прошёл повторную проверку evidence:\n{blockers}\n"
                "Он оставлен в очереди для исправления данных, предварительная оценка не запущена."
            )
            return
    if not await db.set_candidate_status(candidate_id, status):
        await update.message.reply_text(f"Кандидат #{candidate_id} не найден.")
        return
    lifecycle = await db.ensure_lifecycle(candidate_id)
    target_stage = "approved" if status == "approved" else "rejected"
    if product_pipeline.can_transition(lifecycle["stage"], target_stage):
        await db.update_lifecycle(candidate_id, target_stage)
    if status == "approved":
        evaluation = opportunities.evaluate_candidate(candidate)
        report = Path("reports") / f"candidate-{candidate_id}-evaluation.md"
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(candidate_evaluation_to_markdown(candidate, evaluation), encoding="utf-8")
        await db.save_candidate_evaluation(candidate_id, evaluation, str(report))
        await update.message.reply_text(
            candidate_evaluation_to_markdown(candidate, evaluation)[:3400]
            + f"\n\nПеред созданием ТЗ откройте источники и подтвердите: /confirm_evidence {candidate_id}"
        )
    else:
        await update.message.reply_text(f"Кандидат #{candidate_id} отклонён и останется в истории.")


@require_access
async def cmd_approve(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await _candidate_decision(update, ctx, "approved")


@require_access
async def cmd_reject(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await _candidate_decision(update, ctx, "rejected")


@require_access
async def cmd_confirm_evidence(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ctx.args or not ctx.args[0].isdigit():
        await update.message.reply_text("Формат: /confirm_evidence <id> [комментарий]")
        return
    candidate_id = int(ctx.args[0])
    notes = " ".join(ctx.args[1:])
    if not await db.confirm_candidate_evidence(candidate_id, notes):
        await update.message.reply_text("Сначала кандидат должен пройти предварительную оценку.")
        return
    await update.message.reply_text(
        f"Evidence кандидата #{candidate_id} подтверждены человеком. Следующий шаг: сформировать подробное ТЗ."
    )


@require_access
async def cmd_evaluate(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ctx.args or not ctx.args[0].isdigit():
        await update.message.reply_text("Формат: /evaluate <id>")
        return
    candidate_id = int(ctx.args[0])
    candidate = await db.get_project_candidate(candidate_id)
    if not candidate:
        await update.message.reply_text(f"Кандидат #{candidate_id} не найден.")
        return
    if candidate.get("status") != "approved":
        await update.message.reply_text(f"Сначала подтвердите проект: /approve {candidate_id}")
        return
    msg = await update.message.reply_text("Проверяю evidence и формирую вердикт...")
    try:
        evaluation = opportunities.evaluate_candidate(candidate)
        report = Path("reports") / f"candidate-{candidate_id}-evaluation.md"
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(candidate_evaluation_to_markdown(candidate, evaluation), encoding="utf-8")
        await db.save_candidate_evaluation(candidate_id, evaluation, str(report))
        await msg.edit_text(candidate_evaluation_to_markdown(candidate, evaluation)[:3900])
    except Exception as exc:
        logger.exception("Error in /evaluate")
        await msg.edit_text(f"Ошибка предварительной оценки: {exc}")


# ── /ideas ────────────────────────────────────────────────────────────────────

@require_access
async def cmd_ideas(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ideas = await db.get_ideas(limit=10)
    if not ideas:
        await update.message.reply_text(
            "Идей пока нет. Запусти `/scan <topic>`.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    lines = ["🗂 *Последние продуктовые возможности:*\n"]
    for idea in ideas:
        emoji = TYPE_EMOJI.get(idea["type"], "💡")
        label = TYPE_LABEL.get(idea["type"], idea["type"])
        lines.append(
            f"{emoji} *#{idea['id']}* · {md(idea['title'])}\n"
            f"   _{md(label)}_ · Оценка {idea['score']}/100 · Тема: `{md(idea['topic'])}`\n"
            f"   /detail {idea['id']}\n"
        )

    await update.message.reply_text(
        "\n".join(lines),
        parse_mode=ParseMode.MARKDOWN,
    )


# ── /detail ───────────────────────────────────────────────────────────────────

@require_access
async def cmd_detail(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ctx.args:
        await update.message.reply_text("Формат: `/detail <id>`", parse_mode=ParseMode.MARKDOWN)
        return
    try:
        idea_id = int(ctx.args[0])
    except ValueError:
        await update.message.reply_text("ID должен быть числом.")
        return

    idea = await db.get_idea_by_id(idea_id)
    if not idea:
        await update.message.reply_text(f"Идея #{idea_id} не найдена.")
        return

    emoji = TYPE_EMOJI.get(idea["type"], "💡")
    label = TYPE_LABEL.get(idea["type"], idea["type"])

    pains = "\n".join(f"   • {md(p)}" for p in idea["pain_points"])
    competitors = md(", ".join(idea["competitors"])) if idea["competitors"] else "-"

    text = (
        f"{emoji} *{md(idea['title'])}*\n"
        f"_{md(label)}_ · Оценка: *{idea['score']}/100*\n"
        f"Тема: `{md(idea['topic'])}` · Проанализировано постов: {idea['sources_count']}\n\n"
        f"*📋 Кратко*\n{md(idea['summary'])}\n\n"
        f"*🔥 Главные боли*\n{pains}\n\n"
        f"*🚀 Возможность*\n{md(idea['opportunity'])}\n\n"
        f"*🏆 Конкуренты*\n{competitors}\n\n"
        f"*⚡ +2% преимущество*\n_{md(idea['two_percent_edge'])}_\n\n"
        f"📅 Сгенерировано: {idea['created_at'][:10]}"
    )

    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)


# ── /sources ─────────────────────────────────────────────────────────────────

@require_access
async def cmd_sources(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    topic = " ".join(ctx.args).strip() if ctx.args else ""
    if not topic:
        await update.message.reply_text(
            "Формат: `/sources <topic>`", parse_mode=ParseMode.MARKDOWN
        )
        return

    posts = await db.get_sources_for_topic(topic, limit=12)
    if not posts:
        await update.message.reply_text(
            f"Данных по `{md(topic)}` нет. Сначала запусти `/scan {md(topic)}`.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    cat_emoji = {"Pain": "🔥", "Fear": "😨", "Need": "💡", "Objection": "🚫"}
    src_emoji = {
        "reddit": "🟠",
        "appstore": "📱",
        "hackernews": "🟡",
        "github": "🐙",
        "github_discussions": "🐙",
        "devto": "📝",
        "stackoverflow": "🔧",
        "gitlab": "🦊",
        "npm": "📦",
        "cratesio": "📦",
    }

    lines = [f"📊 *Лучшие источники по теме:* `{md(topic)}`\n"]
    for p in posts:
        ce = cat_emoji.get(p.get("category", ""), "•")
        se = src_emoji.get(p["source"], "•")
        score_str = f"↑{p['score']}" if p["score"] > 0 else ""
        url = p.get("url", "")
        title = md(p["title"][:60])
        if url:
            lines.append(f"{se} {ce} {title}\n{url} {score_str}")
        else:
            lines.append(f"{se} {ce} {title} {score_str}")

    await update.message.reply_text(
        "\n".join(lines),
        parse_mode=ParseMode.MARKDOWN,
        disable_web_page_preview=True,
    )


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    if not TELEGRAM_BOT_TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured")
    asyncio.run(db.init_db())
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("start", cmd_help))
    app.add_handler(CommandHandler("scan", cmd_scan))
    app.add_handler(CommandHandler("radar", cmd_radar))
    app.add_handler(CommandHandler("watch", cmd_watch))
    app.add_handler(CommandHandler("unwatch", cmd_unwatch))
    app.add_handler(CommandHandler("watchlist", cmd_watchlist))
    app.add_handler(CommandHandler("trends", cmd_trends))
    app.add_handler(CommandHandler("candidates", cmd_candidates))
    app.add_handler(CommandHandler("context", cmd_context))
    app.add_handler(CommandHandler("approve", cmd_approve))
    app.add_handler(CommandHandler("reject", cmd_reject))
    app.add_handler(CommandHandler("evaluate", cmd_evaluate))
    app.add_handler(CommandHandler("confirm_evidence", cmd_confirm_evidence))
    app.add_handler(CommandHandler("ideas", cmd_ideas))
    app.add_handler(CommandHandler("detail", cmd_detail))
    app.add_handler(CommandHandler("sources", cmd_sources))

    logger.info("Niche Scout bot started.")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
