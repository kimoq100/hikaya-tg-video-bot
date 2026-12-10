"""تأكيد إن الذكاء الاصطناعي شغال بعد كل نشر، برسالة تجريبية قصيرة.

مش بيقرا أي محتوى محادثات ومش بيطبع المفتاح.

التشغيل: PYTHONPATH=. python scripts/ai_ping.py
"""

from __future__ import annotations

import asyncio
import sys

from bot import ai

PROMPT = "اكتب كلمة واحدة: تمام"


async def main() -> int:
    if not ai.configured():
        print("[ping] AI_API_KEY مش موجود")
        return 2
    try:
        text = await ai.complete([{"role": "user", "content": PROMPT}], max_tokens=16)
    except ai.AIError as exc:
        print(f"[ping] FAIL: {exc}")
        return 1
    print(f"[ping] OK من {ai.DEFAULT_MODEL}: {text[:40]}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
