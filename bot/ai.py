"""FreeModel chat client (OpenAI-compatible API).

The key comes from AI_API_KEY and is never logged or sent to the chat.
لو الموديل المختار في صيانة أو مش متاح، بنجرب موديل تاني من نفس الخطة المجانية
من غير ما نضاعف رسايل المحادثة.
"""

from __future__ import annotations

import json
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

# ترتيب البدائل لو الموديل المختار مش شغال. الأول هو الافتراضي.
# اتظبطت بعد فحص حقيقي (scripts/model_check.py): Claude Haiku كان في صيانة
# وGLM-5.3 Flash رجّع 502 مؤقت، والتلاتة اللي تحت ردوا فعلًا.
FALLBACK_ORDER: list[str] = [
    "deepseek-v4.1-flash-1017",
    "grok-4.7",
    "gpt-6.2-astra",
    "glm-5.3-flash",
    "claude-haiku-5.5",
]

DEFAULT_MODEL = os.getenv("AI_MODEL", "").strip()
if DEFAULT_MODEL not in MODEL_IDS:
    DEFAULT_MODEL = FALLBACK_ORDER[0]

SYSTEM_PROMPT = os.getenv(
    "AI_SYSTEM_PROMPT",
    "انت مساعد كريم الشخصي على تليجرام. كريم مصور أفراح في أسيوط، وبيحب الردود القصيرة والمفيدة بالعامية المصرية. "
    "رد على طول من غير مقدمات، ولو السؤال محتاج تفاصيل اسأل سؤال واحد بس.",
).strip()

MAX_TOKENS = int(os.getenv("AI_MAX_TOKENS", "900") or 900)

UNAVAILABLE_AR = "الخدمة مشغولة دلوقتي، جرب تاني بعد شوية 🙏"
NOT_CONFIGURED_AR = "الذكاء الاصطناعي مش متظبط على السيرفر."

# كلمات بتدل إن المشكلة مؤقتة أو إن الموديل مش متاح، فنجرب اللي بعده
NEXT_MODEL_WORDS = (
    "maintenance",
    "unavailable",
    "overloaded",
    "temporarily",
    "try again",
    "capacity",
    "rate limit",
    "not available",
    "disabled",
    "paid model",
    "no longer",
)

RETRY_STATUS = {408, 409, 425, 429}


class AIError(Exception):
    """A failure the user should see as a short message."""


def configured() -> bool:
    return bool(API_KEY)


def attempt_order(model: str | None) -> list[str]:
    """الموديل المختار الأول، وبعده بدائل الخطة المجانية بالترتيب."""
    first = model if model in MODEL_IDS else DEFAULT_MODEL
    order = [first]
    order += [candidate for candidate in FALLBACK_ORDER if candidate != first]
    order += [candidate for candidate in MODEL_IDS if candidate not in order]
    return order


def try_next_model(status: int, message: str) -> bool:
    """هل الخطأ معناه نجرب موديل تاني؟"""
    if status in RETRY_STATUS or status >= 500 or status == 0:
        return True
    text = (message or "").lower()
    return any(word in text for word in NEXT_MODEL_WORDS)


def _parse(body: str) -> dict | None:
    idx = body.find("{")
    if idx < 0:
        return None
    try:
        return json.loads(body[idx:])
    except ValueError:
        return None


async def _ask(model: str, messages: list[dict], system: str, max_tokens: int) -> tuple[str | None, str, bool]:
    """محاولة واحدة. بيرجع (الرد، سبب الفشل، هل نجرب موديل تاني)."""
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": system}, *messages],
        "max_tokens": max_tokens,
        "stream": False,
    }
    headers = {"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=90) as client:
            response = await client.post(f"{BASE_URL}/chat/completions", headers=headers, json=payload)
    except httpx.HTTPError as exc:
        return None, f"network {type(exc).__name__}", True

    data = _parse(response.text)
    if response.status_code != 200:
        message = ""
        if isinstance(data, dict) and isinstance(data.get("error"), dict):
            message = str(data["error"].get("message") or "")
        if not message:
            message = response.text[:160]
        return None, f"HTTP {response.status_code}: {message[:160]}", try_next_model(response.status_code, message)

    if data is None:
        return None, "unreadable body", True
    if isinstance(data.get("error"), dict):
        message = str(data["error"].get("message") or "")
        return None, f"api error: {message[:160]}", try_next_model(200, message)
    try:
        text = str(data["choices"][0]["message"]["content"]).strip()
    except (KeyError, IndexError, TypeError):
        return None, "no reply in body", True
    if not text:
        return None, "empty reply", True
    return text, "", False


async def complete(
    messages: list[dict],
    model: str | None = None,
    instructions: str | None = None,
    max_tokens: int | None = None,
) -> str:
    """Send the conversation to FreeModel and return the reply text."""
    if not API_KEY:
        raise AIError(NOT_CONFIGURED_AR)
    system = SYSTEM_PROMPT
    if instructions:
        system = f"{system}\n\nتعليمات إضافية من صاحب الحساب: {instructions}"
    tokens = max_tokens or MAX_TOKENS
    chosen = model if model in MODEL_IDS else DEFAULT_MODEL

    for candidate in attempt_order(model):
        text, reason, retry = await _ask(candidate, messages, system, tokens)
        if text is not None:
            if candidate != chosen:
                log.info("ai: %s مش متاح، ردينا بـ %s", chosen, candidate)
            return text
        log.warning("ai: %s فشل (%s)", candidate, reason[:160])
        if not retry:
            break
    raise AIError(UNAVAILABLE_AR)
