"""FreeModel chat client (OpenAI-compatible API).

The key comes from AI_API_KEY and is never logged or sent to the chat.
"""

from __future__ import annotations

import logging
import os

import httpx

log = logging.getLogger("bot.ai")

BASE_URL = os.getenv("AI_BASE_URL", "https://freemodel.in/v1").strip().rstrip("/")
API_KEY = os.getenv("AI_API_KEY", "").strip()

# The five models the free plan allows; FreeModel answers 403 for the rest.
MODELS: list[tuple[str, str]] = [
    ("claude-haiku-5.5", "Claude Haiku 5.5"),
    ("gpt-6.2-astra", "GPT-6.2 Astra"),
    ("grok-4.7", "Grok 4.7"),
    ("glm-5.3-flash", "GLM-5.3 Flash"),
    ("deepseek-v4.1-flash-1017", "DeepSeek V4.1 Flash"),
]
MODEL_IDS = [model_id for model_id, _ in MODELS]
MODEL_LABELS = dict(MODELS)

DEFAULT_MODEL = os.getenv("AI_MODEL", "").strip()
if DEFAULT_MODEL not in MODEL_IDS:
    DEFAULT_MODEL = "claude-haiku-5.5"

SYSTEM_PROMPT = os.getenv(
    "AI_SYSTEM_PROMPT",
    "انت مساعد كريم الشخصي على تليجرام. كريم مصور أفراح في أسيوط، وبيحب الردود القصيرة والمفيدة بالعامية المصرية. "
    "رد على طول من غير مقدمات، ولو السؤال محتاج تفاصيل اسأل سؤال واحد بس.",
).strip()

MAX_TOKENS = int(os.getenv("AI_MAX_TOKENS", "900") or 900)


class AIError(Exception):
    """A failure the user should see as a short message."""


def configured() -> bool:
    return bool(API_KEY)


def _parse(body: str) -> dict:
    idx = body.find("{")
    if idx < 0:
        raise AIError("رد غير مفهوم من السيرفر، جرب تاني.")
    try:
        import json

        return json.loads(body[idx:])
    except ValueError as exc:
        raise AIError("رد غير مفهوم من السيرفر، جرب تاني.") from exc


async def complete(
    messages: list[dict],
    model: str | None = None,
    instructions: str | None = None,
    max_tokens: int | None = None,
) -> str:
    """Send the conversation to FreeModel and return the reply text."""
    if not API_KEY:
        raise AIError("مفتاح الذكاء الاصطناعي مش متظبط على السيرفر.")
    system = SYSTEM_PROMPT
    if instructions:
        system = f"{system}\n\nتعليمات إضافية من صاحب الحساب: {instructions}"
    payload = {
        "model": model or DEFAULT_MODEL,
        "messages": [{"role": "system", "content": system}, *messages],
        "max_tokens": max_tokens or MAX_TOKENS,
        "stream": False,
    }
    headers = {"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=90) as client:
            response = await client.post(f"{BASE_URL}/chat/completions", headers=headers, json=payload)
    except httpx.HTTPError as exc:
        log.warning("ai request failed: %s", type(exc).__name__)
        raise AIError("مش قادر أوصل لخدمة الذكاء الاصطناعي دلوقتي، جرب تاني.") from exc

    data = _parse(response.text)
    if isinstance(data.get("error"), dict):
        message = str(data["error"].get("message") or "خطأ غير معروف")
        log.warning("ai error: %s", message[:200])
        if "paid model" in message.lower():
            raise AIError("الموديل ده مش متاح في الخطة المجانية، اختار موديل تاني بـ /model.")
        raise AIError(f"خدمة الذكاء الاصطناعي ردت بخطأ: {message[:120]}")
    try:
        return str(data["choices"][0]["message"]["content"]).strip()
    except (KeyError, IndexError, TypeError) as exc:
        raise AIError("مفيش رد من الموديل، جرب تاني.") from exc
