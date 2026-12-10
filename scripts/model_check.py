"""فحص موديلات FreeModel على الخطة المجانية برسالة تجريبية قصيرة.

بيطبع لكل موديل: الحالة، وهل رجّع رد ولا لأ. مش بيقرا أي محتوى محادثات
ومش بيطبع المفتاح.

التشغيل: python scripts/model_check.py
"""

from __future__ import annotations

import asyncio
import sys

import httpx

from bot import ai

PROMPT = "اكتب كلمة واحدة: تمام"


async def check(model_id: str) -> tuple[bool, str]:
    payload = {
        "model": model_id,
        "messages": [{"role": "user", "content": PROMPT}],
        "max_tokens": 16,
        "stream": False,
    }
    headers = {"Authorization": f"Bearer {ai.API_KEY}", "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(f"{ai.BASE_URL}/chat/completions", headers=headers, json=payload)
    except Exception as exc:  # الشبكة
        return False, f"network {type(exc).__name__}"
    body = response.text
    if response.status_code != 200:
        return False, f"HTTP {response.status_code}: {body[:140]}"
    try:
        import json

        data = json.loads(body[body.find("{"):])
        text = str(data["choices"][0]["message"]["content"]).strip()
    except Exception:
        return False, f"bad body: {body[:140]}"
    return True, f"reply={text[:40]}"


async def main() -> int:
    if not ai.API_KEY:
        print("[model] AI_API_KEY مش موجود")
        return 2
    working = []
    for model_id, label in ai.MODELS:
        ok, note = await check(model_id)
        print(f"[model] {model_id} | {label} | {'OK' if ok else 'FAIL'} | {note}", flush=True)
        if ok:
            working.append(model_id)
    print(f"[model] الشغال: {', '.join(working) if working else 'مفيش ولا واحد'}", flush=True)
    return 0 if working else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
