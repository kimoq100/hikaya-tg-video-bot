"""التنقل بين القوائم: تعديل نفس الرسالة، وزرار رجوع بيرجع مستوى واحد لفوق."""

from __future__ import annotations

import logging

from telegram.error import BadRequest

from bot import access, ai, db, menus

log = logging.getLogger("bot.menu")


async def edit(query, text: str, keyboard) -> None:
    """يعدل رسالة القائمة، ومش بيعمل حاجة لو النص هو هو."""
    try:
        await query.edit_message_text(text, reply_markup=keyboard)
    except BadRequest as exc:
        if "not modified" not in str(exc).lower():
            log.warning("menu edit failed: %s", str(exc)[:120])
    except Exception as exc:
        log.warning("menu edit failed: %s", type(exc).__name__)


async def on_callback(update, context) -> None:
    query = update.callback_query
    if not query:
        return
    user = query.from_user
    db.touch_user(user.id, user.username, user.first_name)
    reason = access.check(user.id)
    if reason != "ok":
        await query.answer(access.denial_text(reason), show_alert=True)
        return
    data = query.data or ""
    await query.answer()

    admin = access.is_admin(user.id)

    if data == "menu:main":
        await edit(query, menus.welcome_text(), menus.main_keyboard(admin))
        return
    if data == "menu:dl":
        await edit(query, menus.DOWNLOAD_AR, menus.download_keyboard())
        return
    if data == "menu:ai":
        await edit(query, menus.AI_AR, menus.ai_keyboard())
        return
    if data == "menu:settings":
        await edit(query, menus.SETTINGS_AR, menus.settings_keyboard())
        return

    if data.startswith("soon:"):
        await edit(query, menus.planned_text(data.split(":", 1)[1]), menus.back_keyboard("menu:main"))
        return

    if data.startswith("dl:"):
        text = menus.FEATURE_TEXT.get(data)
        if text:
            await edit(query, text, menus.back_keyboard("menu:dl"))
        return

    if data == "model:show":
        current = _current_model(user.id)
        await edit(query, menus.model_text(current), menus.model_keyboard(current))
        return
    if data.startswith("model:"):
        model_id = data.split(":", 1)[1]
        if model_id in ai.MODEL_IDS:
            db.set_user_model(user.id, model_id)
        current = _current_model(user.id)
        await edit(query, menus.model_text(current), menus.model_keyboard(current))
        return

    if data == "chat:new":
        db.new_conversation(user.id)
        await edit(query, menus.AI_AR, menus.ai_keyboard())
        return
    if data == "chat:list":
        active = db.active_conversation(user.id)
        await edit(
            query,
            menus.chats_text(user.id, int(active["id"])),
            menus.chats_keyboard(user.id, int(active["id"])),
        )
        return
    if data.startswith("chat:open:"):
        conv_id = data.rsplit(":", 1)[-1]
        if conv_id.isdigit():
            db.switch_conversation(user.id, int(conv_id))
        active = db.active_conversation(user.id)
        await edit(
            query,
            f"فتحنا: {active['title']} ✅\nابعت رسالتك وأنا أكمل من هنا.",
            menus.back_keyboard("menu:ai"),
        )
        return
    if data == "chat:reset":
        active = db.active_conversation(user.id)
        db.clear_conversation(int(active["id"]))
        await edit(query, menus.RESET_AR, menus.back_keyboard("menu:ai"))
        return


def _current_model(user_id: int) -> str:
    user = db.get_user(user_id)
    model = str(user["model"]) if user is not None and user["model"] else db.get_setting("ai.model")
    return model if model in ai.MODEL_IDS else ai.DEFAULT_MODEL
