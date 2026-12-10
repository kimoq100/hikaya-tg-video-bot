"""KARIM AI BOT V2 — المرحلة الأولى.

نقطة التشغيل: القوائم المتداخلة، تحميل الفيديوهات، شات الذكاء الاصطناعي،
قاعدة بيانات SQLite بذاكرة لكل مستخدم، ووضع مسؤول واحد.

Run:  TELEGRAM_BOT_TOKEN=xxxx ADMIN_ID=123 AI_API_KEY=xxxx python -m bot.bot
فحص سريع من غير تشغيل: python -m bot.bot --selfcheck
"""

from __future__ import annotations

import logging
import sys

from telegram import BotCommand, BotCommandScopeChat
from telegram.ext import Application

from bot import config, db
from bot.handlers import register

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot")


async def post_init(app: Application) -> None:
    """قائمة الأوامر اللي بتظهر جوه تيليجرام."""
    commands = [
        BotCommand("start", "القائمة"),
        BotCommand("reset", "مسح ذاكرة المحادثة"),
        BotCommand("model", "تغيير الموديل"),
        BotCommand("help", "المساعدة"),
    ]
    try:
        await app.bot.set_my_commands(commands)
        if config.ADMIN_ID:
            await app.bot.set_my_commands(
                [*commands, BotCommand("admin", "لوحة تحكم المسؤول")],
                scope=BotCommandScopeChat(chat_id=config.ADMIN_ID),
            )
    except Exception as exc:  # مش هنوقف البوت عشان قائمة الأوامر
        log.warning("set_my_commands failed: %s", type(exc).__name__)


def build_app() -> Application:
    app = (
        Application.builder()
        .token(config.BOT_TOKEN or "0:selfcheck")
        .post_init(post_init)
        .build()
    )
    register(app)
    return app


def selfcheck() -> int:
    """يتأكد إن قاعدة البيانات والهاندلرز بيتبنوا من غير ما يشغل polling."""
    db.connect()
    build_app()
    log.info("selfcheck ok: db + %d handlers", sum(len(v) for v in build_app().handlers.values()))
    db.close()
    return 0


def main() -> None:
    if "--selfcheck" in sys.argv:
        raise SystemExit(selfcheck())
    if not config.BOT_TOKEN:
        raise SystemExit("TELEGRAM_BOT_TOKEN مش متظبط. حطّه في متغيرات البيئة، ومتحطوش في الكود ولا في الشات.")
    db.connect()
    log.info("bot starting (%s)", config.BOT_VERSION)
    build_app().run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
