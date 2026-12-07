"""KARIM BOT - minimal skeleton.

No commands, no features. It greets the owner and waits for the first feature
to be added one at a time.

Run:  TELEGRAM_BOT_TOKEN=xxxx ADMIN_ID=123 python -m bot.bot
"""

from __future__ import annotations

import logging

from telegram import BotCommandScopeChat, Update
from telegram.ext import Application, ContextTypes, MessageHandler, filters

from bot import config

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot")

HELLO = (
    "أهلاً كريم 👋\n"
    "البوت رجع من الأول، من غير أي مميزات.\n"
    "قولي أول حاجة تحب نضيفها وأنا أظبطها لوحدها."
)


def is_allowed(user) -> bool:
    allowed = config.ALLOWED_USER_IDS
    return not allowed or user.id in allowed


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return
    if not is_allowed(user):
        await message.reply_text(config.NOT_ALLOWED_AR)
        return
    await message.reply_text(HELLO)


async def post_init(app: Application) -> None:
    """Leave the slash-command menu empty, for everyone and for the admin chat."""
    try:
        await app.bot.delete_my_commands()
        if config.ADMIN_ID:
            await app.bot.delete_my_commands(scope=BotCommandScopeChat(chat_id=config.ADMIN_ID))
    except Exception as exc:  # never block startup on the menu
        log.warning("delete_my_commands failed: %s", type(exc).__name__)


def build_app() -> Application:
    app = Application.builder().token(config.BOT_TOKEN).post_init(post_init).build()
    app.add_handler(MessageHandler(filters.ALL, on_message))
    return app


def main() -> None:
    if not config.BOT_TOKEN:
        raise SystemExit("TELEGRAM_BOT_TOKEN مش متظبط. حطّه في متغيرات البيئة، ومتحطوش في الكود ولا في الشات.")
    log.info("bot starting (minimal, no features)")
    build_app().run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
