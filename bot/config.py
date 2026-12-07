"""Configuration read from environment variables only.

The bot token is never written in the code and never sent in chat.
"""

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
ALLOWED_USER_IDS: set[int] = _ids("ALLOWED_USER_IDS")
ADMIN_ID: int = _int("ADMIN_ID", 0)             # only this Telegram user can open /admin
# Private by default: with no explicit allow-list, only the admin account may use the bot.
if not ALLOWED_USER_IDS and ADMIN_ID:
    ALLOWED_USER_IDS = {ADMIN_ID}
# Defaults used until the admin changes them in the panel (values live in the database).
DEFAULT_MAX_MB: int = _int("MAX_MB", 40)
DEFAULT_MAX_DURATION_MIN: int = _int("MAX_DURATION_MIN", 20)
DEFAULT_CONCURRENT: int = _int("MAX_CONCURRENT", 2)
DEFAULT_COOLDOWN: int = _int("USER_COOLDOWN_SEC", 5)
MAX_MB = DEFAULT_MAX_MB
MAX_DURATION_MIN = DEFAULT_MAX_DURATION_MIN
TELEGRAM_UPLOAD_LIMIT: int = _int("TELEGRAM_UPLOAD_LIMIT_MB", 50) * 1024 * 1024
COOKIES_FILE: str = os.getenv("COOKIES_FILE", "").strip()
PORT: int = _int("PORT", 0)
PUBLIC_URL: str = os.getenv("PUBLIC_URL", "").strip().rstrip("/")
KEEPALIVE_SEC: int = _int("KEEPALIVE_SEC", 600)

BASE_DIR = Path(__file__).resolve().parent.parent
COOKIES_PATH = str(BASE_DIR / COOKIES_FILE) if COOKIES_FILE and not os.path.isabs(COOKIES_FILE) else COOKIES_FILE

WELCOME_AR = (
    "أهلاً 👋\n"
    "ابعتلي لينك فيديو من تيك توك أو إنستجرام أو يوتيوب (أو فيسبوك/إكس) "
    "وأنا أنزّله وأبعتهولك هنا.\n\n"
    "ملاحظات:\n"
    f"• أقصى حجم بعد الضغط {MAX_MB} ميجا (حد تليجرام للبوتات 50 ميجا).\n"
    f"• أقصى مدة {MAX_DURATION_MIN} دقيقة.\n"
    "• فيديوهات خاصة أو محتاجة تسجيل دخول مش هتشتغل."
)

NOT_A_LINK_AR = (
    "مفيش لينك في الرسالة. ابعتلي لينك الفيديو على طول، مثال:\n"
    "https://www.tiktok.com/@user/video/123456"
)

NOT_ALLOWED_AR = "البوت ده مش متاح لك."

HELP_AR = WELCOME_AR + "\n\n/start أو /help لعرض الرسالة دي."
