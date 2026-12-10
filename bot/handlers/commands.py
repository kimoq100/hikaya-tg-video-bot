"""الأوامر: /start /reset /model /help."""

from __future__ import annotations

import logging

from bot import access, ai, config, db, menus

log = logging.getLogger("bot.commands")

HELP_AR = (
    "اللي أقدر أعمله دلوقتي:\n"
    "• تحميل فيديوهات تيك توك وإنستجرام وفيسبوك: ابعت اللينك على طول.\n"
    "• شات ذكاء اصطناعي: ابعت أي سؤال وأنا أرد.\n\n"
    "الأوامر:\n"
    "/start القائمة\n"
    "/reset مسح ذاكرة المحادثة الحالية\n"
    "/model تغيير الموديل\n"
    "/help المساعدة"
)


def _touch(user) -> None:
    db.touch_user(user.id, user.username, user.first_name)


async def _denied(message, user, context) -> bool:
    _touch(user)  # بنسجل أي حد بيكلم البوت، عشان المسؤول يقدر يوافق عليه بعدين
    reason = access.check(user.id)
    if reason == "ok":
        return False
    await message.reply_text(access.denial_text(reason))
    if reason == "pending" and access.is_admin(user.id) is False:
        try:
            await context.bot.send_message(
                chat_id=config.ADMIN_ID,
                text=f"طلب استخدام جديد: {user.first_name or ''} (ID: {user.id})",
            )
        except Exception:
            pass
    return True


async def on_start(update, context) -> None:
    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return
    if await _denied(message, user, context):
        return
    await message.reply_text(menus.welcome_text(), reply_markup=menus.main_keyboard(access.is_admin(user.id)))


async def on_reset(update, context) -> None:
    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return
    if await _denied(message, user, context):
        return
    conv = db.active_conversation(user.id)
    db.clear_conversation(int(conv["id"]))
    await message.reply_text(menus.RESET_AR)


async def on_model(update, context) -> None:
    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return
    if await _denied(message, user, context):
        return
    row = db.get_user(user.id)
    current = str(row["model"]) if row is not None and row["model"] else db.get_setting("ai.model")
    if current not in ai.MODEL_IDS:
        current = ai.DEFAULT_MODEL
    await message.reply_text(menus.model_text(current), reply_markup=menus.model_keyboard(current))


async def on_help(update, context) -> None:
    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return
    if await _denied(message, user, context):
        return
    await message.reply_text(HELP_AR)
