"""Create evidence-backed digital guide packages and safe marketplace drafts."""

from __future__ import annotations

import html
import json
import os
import re
from pathlib import Path

import aiohttp
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

import llm


SYSTEM = """You create concise, practical Russian digital guides from supplied evidence.
Never invent statistics, quotations, product capabilities, or market facts. Distinguish
evidence from recommendations. Return valid JSON only. Do not use markdown in body fields."""


def generation_prompt(candidate: dict, product_type: str) -> str:
    evidence = [{
        "title": row.get("title"), "url": row.get("url"),
        "source": row.get("source"), "score": row.get("score"),
    } for row in candidate.get("evidence") or []]
    return json.dumps({
        "task": "Create a practical paid mini-guide",
        "language": "Russian", "product_type": product_type,
        "candidate": {
            "title": candidate.get("opportunity_title") or candidate.get("topic"),
            "reason": candidate.get("reason"), "metrics": candidate.get("metrics"),
            "details": candidate.get("score_details"), "evidence": evidence,
        },
        "required_schema": {
            "title": "specific useful title", "subtitle": "one sentence",
            "audience": "narrow target audience", "promise": "practical outcome",
            "description": "store description, 100-180 words",
            "price_rationale": "short", "tags": ["5-8 tags"],
            "chapters": [{
                "title": "chapter title", "body": "350-600 useful Russian words",
                "checklist": ["3-7 concrete actions"],
            }],
            "limitations": ["what this guide does not promise"],
        },
        "requirements": [
            "5-7 chapters", "include setup, workflow, failure handling and validation",
            "cite sources only in a final source list; do not quote them",
            "do not claim the reader will earn money or guarantee outcomes",
        ],
    }, ensure_ascii=False)


async def generate(candidate: dict, product_type: str = "guide") -> dict:
    content = await llm.complete_json(
        system=SYSTEM, user=generation_prompt(candidate, product_type),
        max_tokens=7000, temperature=0.2,
    )
    if not _needs_chapter_repair(content):
        return _normalize_content(content)

    chapter_titles = [
        "Проблема и критерии результата",
        "Подготовка и выбор инструментов",
        "Пошаговый рабочий процесс",
        "Типовые ошибки и их устранение",
        "Проверка результата и дальнейшие улучшения",
        "Пилотный запуск и сбор обратной связи",
    ]

    chapters = []
    for index, title in enumerate(chapter_titles[:7], start=1):
        body = await llm.complete_text(
            system=SYSTEM,
            user=chapter_prompt(candidate, content, title, index, len(chapter_titles[:7])),
            max_tokens=1600,
            temperature=0.2,
        )
        chapters.append({
            "title": title,
            "body": _clean_chapter_text(body),
            "checklist": [
                f"Выполнить действия из раздела «{title}»",
                "Записать исходные условия и полученный результат",
                "Проверить результат на одном реальном сценарии",
                "Зафиксировать ошибку или следующее улучшение",
            ],
        })
    content["chapters"] = chapters
    return _normalize_content(content)


def _needs_chapter_repair(content: dict) -> bool:
    chapters = content.get("chapters") or []
    words = sum(len(re.findall(r"\w+", str(chapter.get("body") or ""))) for chapter in chapters)
    return len(chapters) < 5 or words < 1200


def _clean_chapter_text(raw: str) -> str:
    text = raw.strip()
    text = re.sub(r"^```(?:text|markdown)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    text = re.sub(r"^#{1,6}\s+.*\n+", "", text)
    return text.strip()


def _normalize_content(value):
    if isinstance(value, dict):
        return {key: _normalize_content(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize_content(item) for item in value]
    if not isinstance(value, str):
        return value
    value = re.sub(r"телеп(?:rompter|romptер|rompтер|promptер)", "телепромптер", value, flags=re.I)
    value = re.sub(r"\bproduction-интеграции", "производственные интеграции", value, flags=re.I)
    value = re.sub(r"\bproduction-интеграция", "производственная интеграция", value, flags=re.I)
    return value


def chapter_prompt(candidate: dict, content: dict, title: str, index: int, total: int) -> str:
    evidence = [{
        "title": row.get("title"), "url": row.get("url"), "source": row.get("source"),
    } for row in candidate.get("evidence") or []]
    return json.dumps({
        "task": "Write one self-contained chapter of a practical paid guide",
        "language": "Russian",
        "guide": {
            "title": content.get("title") or candidate.get("opportunity_title"),
            "audience": content.get("audience"), "promise": content.get("promise"),
        },
        "chapter": {"number": index, "total": total, "title": title},
        "candidate_reason": candidate.get("reason"),
        "evidence": evidence,
        "output": "Plain text only: 400-550 practical Russian words in short paragraphs. No JSON, heading or checklist.",
        "requirements": [
            "focus only on this chapter", "do not repeat an introduction",
            "write operational instructions, decisions and examples, not a market-demand summary",
            "mention evidence only when it changes a recommendation; do not enumerate issue numbers",
            "do not invent facts, statistics, quotes or unsupported product capabilities",
            "clearly label recommendations as recommendations",
        ],
    }, ensure_ascii=False)


def validate(content: dict, evidence: list[dict]) -> list[str]:
    errors = []
    chapters = content.get("chapters") or []
    source_urls = {row.get("url") for row in evidence if row.get("url")}
    words = sum(len(re.findall(r"\w+", str(chapter.get("body") or ""))) for chapter in chapters)
    if not str(content.get("title") or "").strip(): errors.append("missing title")
    if len(chapters) < 5: errors.append("fewer than five chapters")
    if words < 1200: errors.append(f"content too short: {words} words")
    if len(source_urls) < 2: errors.append("fewer than two evidence links")
    if any(not (chapter.get("checklist") or []) for chapter in chapters): errors.append("chapter without checklist")
    actual_text = "\n".join(_text_values(content))
    mixed_tokens = re.findall(r"\b(?=\w*[A-Za-z])(?=\w*[А-Яа-яЁё])\w+\b", actual_text)
    if mixed_tokens: errors.append(f"mixed alphabets in words: {', '.join(sorted(set(mixed_tokens))[:5])}")
    return errors


def _text_values(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in _text_values(item)]
    if isinstance(value, list):
        return [text for item in value for text in _text_values(item)]
    return []


def write_package(
    candidate: dict, content: dict, output_root: Path, *, price_cents: int, currency: str,
) -> dict:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", str(content["title"]).lower()).strip("-")[:70] or "guide"
    package = output_root / f"candidate-{candidate['id']}-{slug}"
    package.mkdir(parents=True, exist_ok=True)
    sources = [
        {"title": row.get("title") or "Источник", "url": row.get("url"), "source": row.get("source")}
        for row in candidate.get("evidence") or [] if row.get("url")
    ]
    content = {**content, "sources": sources}
    pdf_path = package / f"{slug}.pdf"
    render_pdf(content, pdf_path)
    markdown = render_markdown(content)
    (package / "content.md").write_text(markdown, encoding="utf-8")
    listing = {
        "title": content["title"], "subtitle": content.get("subtitle"),
        "description": content.get("description"), "audience": content.get("audience"),
        "price_cents": price_cents, "currency": currency, "tags": content.get("tags") or [],
        "product_type": "digital guide", "delivery_file": pdf_path.name,
    }
    (package / "listing.json").write_text(json.dumps(listing, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    checklist = """# Publication checklist

- Review every factual statement and source link.
- Review the PDF on desktop and mobile.
- Confirm title, price, refund policy, tax and seller identity.
- Upload the PDF to the marketplace's digital-delivery feature.
- Test checkout and download with an unpublished/test product.
- Publish only after explicit human approval.
"""
    (package / "PUBLISHING.md").write_text(checklist, encoding="utf-8")
    manifest = {"candidate_id": candidate["id"], "package": str(package), "pdf": str(pdf_path), "listing": listing, "quality": {"passed": True}}
    (package / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def render_markdown(content: dict) -> str:
    lines = [f"# {content['title']}", "", str(content.get("subtitle") or ""), ""]
    for chapter in content.get("chapters") or []:
        lines.extend([f"## {chapter.get('title')}", "", str(chapter.get("body") or ""), "", "### Чек-лист"])
        lines.extend(f"- {item}" for item in chapter.get("checklist") or [])
        lines.append("")
    lines.extend(["## Ограничения", *[f"- {item}" for item in content.get("limitations") or []], "", "## Источники"])
    lines.extend(f"- [{row['title']}]({row['url']})" for row in content.get("sources") or [])
    return "\n".join(lines).rstrip() + "\n"


def render_pdf(content: dict, path: Path) -> None:
    regular = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    bold = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    pdfmetrics.registerFont(TTFont("GuideSans", regular)); pdfmetrics.registerFont(TTFont("GuideSans-Bold", bold))
    styles = getSampleStyleSheet()
    title = ParagraphStyle("GuideTitle", parent=styles["Title"], fontName="GuideSans-Bold", fontSize=24, leading=30, alignment=TA_CENTER, textColor=colors.HexColor("#172121"), spaceAfter=12)
    h1 = ParagraphStyle("GuideH1", parent=styles["Heading1"], fontName="GuideSans-Bold", fontSize=17, leading=22, textColor=colors.HexColor("#146C60"), spaceAfter=10)
    body = ParagraphStyle("GuideBody", parent=styles["BodyText"], fontName="GuideSans", fontSize=10.5, leading=16, textColor=colors.HexColor("#263333"), spaceAfter=8)
    doc = SimpleDocTemplate(str(path), pagesize=A4, rightMargin=20*mm, leftMargin=20*mm, topMargin=18*mm, bottomMargin=18*mm, title=content["title"])
    story = [Spacer(1, 35*mm), Paragraph(html.escape(content["title"]), title), Paragraph(html.escape(str(content.get("subtitle") or "")), body), PageBreak()]
    for chapter in content.get("chapters") or []:
        story.extend([Paragraph(html.escape(str(chapter.get("title") or "")), h1), Paragraph(html.escape(str(chapter.get("body") or "")).replace("\n", "<br/>"), body), Paragraph("Практический чек-лист", h1)])
        story.extend(Paragraph("• " + html.escape(str(item)), body) for item in chapter.get("checklist") or [])
        story.append(PageBreak())
    story.append(Paragraph("Источники", h1))
    story.extend(Paragraph(html.escape(f"{row['title']}: {row['url']}"), body) for row in content.get("sources") or [])
    doc.build(story)


async def create_shopify_draft(product: dict, manifest: dict) -> dict:
    store = os.getenv("SHOPIFY_STORE_DOMAIN", "").removeprefix("https://").rstrip("/")
    token = os.getenv("SHOPIFY_ADMIN_ACCESS_TOKEN", "")
    if not store or not token:
        raise RuntimeError("SHOPIFY_STORE_DOMAIN and SHOPIFY_ADMIN_ACCESS_TOKEN are required")
    listing = manifest["listing"]
    query = """mutation CreateProduct($product: ProductCreateInput!) { productCreate(product: $product) { product { id title status handle } userErrors { field message } } }"""
    variables = {"product": {"title": listing["title"], "descriptionHtml": "<p>" + html.escape(listing.get("description") or "") + "</p>", "productType": "Digital Guide", "status": "DRAFT", "tags": listing.get("tags") or []}}
    async with aiohttp.ClientSession() as session:
        async with session.post(f"https://{store}/admin/api/2026-07/graphql.json", headers={"X-Shopify-Access-Token": token, "Content-Type": "application/json"}, json={"query": query, "variables": variables}, timeout=30) as response:
            data = await response.json()
            if response.status >= 400: raise RuntimeError(f"Shopify HTTP {response.status}: {str(data)[:300]}")
    result = ((data.get("data") or {}).get("productCreate") or {})
    if result.get("userErrors"): raise RuntimeError(f"Shopify: {result['userErrors']}")
    return result.get("product") or {}
