"""FreeModel chat client (OpenAI-compatible API).

Base URL and key come from environment variables only; the key is never logged.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Iterable

import httpx

log = logging.getLogger("ai")

BASE_URL = os.getenv("AI_BASE_URL", "https://freemodel.in/v1").strip().rstrip("/")
API_KEY = os.getenv("AI_API_KEY", "").strip()
DEFAULT_MODEL = os.getenv("AI_MODEL", "claude-haiku-5.5").strip()
MODELS: tuple[str, ...] = tuple(
    m.strip() for m in os.getenv(
        "AI_MODELS",
        "claude-haiku-5.5,gpt-6-luna,glm-5.3-flash,deepseek-v4.1-flash-1017,gpt-6.2-astra",
    ).split(",") if m.strip()
)

SYSTEM_PROMPT = os.getenv(
    "AI_SYSTEM_PROMPT",
    "انت مساعد كريم الشخصي على تليجرام. كريم مصور أفراح في أسيوط، بيحب الردود القصيرة والمفيدة بالعامية المصرية. "
    "رد على طول من غير مقدمات، ولو السؤال محتاج تفاصيل اسأل سؤال واحد بس. استخدم عربي مصري بسيط، "
    "وأضف إنجليزي بس لو المصطلح مفيش له مقابل.",
).strip()

MAX_TOKENS = int(os.getenv("AI_MAX_TOKENS", "900") or 900)
HISTORY_TURNS = int(os.getenv("AI_HISTORY_TURNS", "8") or 8)


class AIError(Exception):
    """User-facing AI failure."""


def configured() -> bool:
    return bool(API_KEY)


def _payload(body: str) -> dict:
    idx = body.find("{")
    if idx < 0:
        raise AIError("رد غير مفهوم من السيرفر.")
    try:
        return json.loads(body[idx:])
    except json.JSONDecodeError as exc:
        raise AIError("رد غير مفهوم من السيرفر.") from exc


async def complete(messages: Iterable[dict], model: str | None = None) -> str:
    """Send the conversation and return the assistant's reply text."""
    if not API_KEY:
        raise AIError("مفتاح الذكاء الاصطناعي مش متظبط على السيرفر.")
    payload = {
        "model": model or DEFAULT_MODEL,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}, *messages],
        "max_tokens": MAX_TOKENS,
        "stream": False,
    }
    headers = {"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=90) as client:
            resp = await client.post(f"{BASE_URL}/chat/completions", headers=headers, json=payload)
    except httpx.HTTPError as exc:
        log.warning("ai request failed: %s", type(exc).__name__)
        raise AIError("مش قادر أوصل لخدمة الذكاء الاصطناعي دلوقتي.") from exc
    data = _payload(resp.text)
    if isinstance(data.get("error"), dict):
        msg = str(data["error"].get("message") or "خطأ غير معروف")
        raise AIError(f"خدمة الذكاء الاصطناعي ردت بخطأ: {msg[:120]}")
    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise AIError("مفيش رد من الموديل، جرب تاني.") from exc
    text = (text or "").strip()
    if not text:
        raise AIError("الموديل رجّع رد فاضي، جرب تاني.")
    return text
