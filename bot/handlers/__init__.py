"""تسجيل كل الهاندلرز في مكان واحد."""

from __future__ import annotations

from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from bot.handlers import admin, commands, menu, router


def register(app: Application) -> None:
    app.add_handler(CommandHandler("start", commands.on_start))
    app.add_handler(CommandHandler("reset", commands.on_reset))
    app.add_handler(CommandHandler("model", commands.on_model))
    app.add_handler(CommandHandler("help", commands.on_help))
    app.add_handler(CommandHandler("admin", admin.on_command))
    app.add_handler(CallbackQueryHandler(admin.on_callback, pattern=r"^adm:"))
    app.add_handler(CallbackQueryHandler(menu.on_callback, pattern=r"^(menu|soon|dl|model|chat):"))
    app.add_handler(MessageHandler(filters.ALL, router.on_message))
