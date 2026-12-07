"""Configuration read from environment variables only.

The bot token is never written in the code and never sent in chat.
"""

from __future__ import annotations

import os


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
ALLOWED_USER_IDS: set[int] = _ids("ALLOWED_USER_IDS")
# Private by default: with no explicit allow-list, only the admin account may use the bot.
if not ALLOWED_USER_IDS and ADMIN_ID:
    ALLOWED_USER_IDS = {ADMIN_ID}

NOT_ALLOWED_AR = "البوت ده مش متاح لك."
