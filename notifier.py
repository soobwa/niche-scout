"""
Notification helpers for reports.
"""

from __future__ import annotations

import aiohttp

from config import TELEGRAM_BOT_TOKEN, TELEGRAM_REPORT_CHAT_ID


async def send_telegram_text(
    text: str,
    *,
    chat_id: str | None = None,
    disable_preview: bool = True,
    reply_markup: dict | None = None,
) -> dict:
    token = TELEGRAM_BOT_TOKEN
    target = chat_id or TELEGRAM_REPORT_CHAT_ID
    if not token or not target:
        raise RuntimeError("TELEGRAM_BOT_TOKEN and TELEGRAM_REPORT_CHAT_ID are required")

    chunks = _split_telegram_text(text)
    sent = []
    async with aiohttp.ClientSession() as session:
        for index, chunk in enumerate(chunks, start=1):
            prefix = f"<b>Часть {index}/{len(chunks)}</b>\n\n" if len(chunks) > 1 else ""
            payload = {
                "chat_id": target,
                "text": prefix + chunk,
                "parse_mode": "HTML",
                "disable_web_page_preview": disable_preview,
            }
            if reply_markup and index == len(chunks):
                payload["reply_markup"] = reply_markup
            async with session.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json=payload,
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                data = await resp.json()
                if resp.status >= 400 or not data.get("ok"):
                    raise RuntimeError(f"Telegram send failed: {data}")
                sent.append(data)
    result = sent[0] if sent else {}
    if len(sent) > 1:
        result["chunks_sent"] = len(sent)
        result["chunk_message_ids"] = [
            item.get("result", {}).get("message_id")
            for item in sent
        ]
    return result


def _split_telegram_text(text: str, limit: int = 3400) -> list[str]:
    """Split long Telegram messages without silently truncating reports."""
    clean = str(text or "").strip()
    if not clean:
        return [""]
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for line in clean.splitlines():
        line_len = len(line) + 1
        if current and current_len + line_len > limit:
            chunks.append("\n".join(current).strip())
            current = []
            current_len = 0
        if line_len > limit:
            for start in range(0, len(line), limit):
                part = line[start:start + limit]
                if current:
                    chunks.append("\n".join(current).strip())
                    current = []
                    current_len = 0
                chunks.append(part)
            continue
        current.append(line)
        current_len += line_len
    if current:
        chunks.append("\n".join(current).strip())
    return chunks or [clean[:limit]]
