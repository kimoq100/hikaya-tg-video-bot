"""الإعدادات: من متغيرات البيئة بس، ومفيش أي سر مكتوب في الكود."""

from __future__ import annotations

import os
from pathlib import Path


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


def _ids(name: str) -> set[int]:
    raw = os.getenv(name, "")
    out: set[int] = set()
    for chunk in raw.replace(";", ",").split(","):
        chunk = chunk.strip()
        if chunk.lstrip("-").isdigit():
            out.add(int(chunk))
    return out


BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
ADMIN_ID: int = _int("ADMIN_ID", 0)
# قائمة سماح إضافية (اختياري): لو حبيت تفتح البوت لناس معينة من غير ما تغير وضع الإتاحة.
ALLOWED_USER_IDS: set[int] = _ids("ALLOWED_USER_IDS")

# مكان قاعدة البيانات. على GitHub Actions بيتعملها نسخة على فرع bot-data وبترجع في أول كل جوب.
DB_PATH = Path(os.getenv("BOT_DB_PATH", "data/bot.db"))
DB_BRANCH = os.getenv("BOT_DB_BRANCH", "bot-data")

BOT_VERSION = "2.0 — المرحلة الأولى"

NOT_ALLOWED_AR = "البوت ده مش متاح لك."
