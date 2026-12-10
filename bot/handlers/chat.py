"""شات الذكاء الاصطناعي: ذاكرة كل مستخدم محفوظة في قاعدة البيانات."""

from __future__ import annotations

import logging

from bot import ai, db, menus

log = logging.getLogger("bot.chat")

DEFAULT_TITLE = "محادثة جديدة"


async def reply(message, user, text: str) -> None:
    """يضيف رسالة المستخدم للذاكرة، يبعت السياق للموديل، ويحفظ الرد."""
    conv = db.active_conversation(user.id)
    conv_id = int(conv["id"])
    db.add_message(conv_id, user.id, "user", text)
    if str(conv["title"]) == DEFAULT_TITLE:
        db.rename_conversation(conv_id, text.strip().replace("\n", " ")[:40] or DEFAULT_TITLE)

    row = db.get_user(user.id)
    model = str(row["model"]) if row is not None and row["model"] else db.get_setting("ai.model")
    if model not in ai.MODEL_IDS:
        model = ai.DEFAULT_MODEL
    instructions = str(row["instructions"]) if row is not None and row["instructions"] else None

    limit = max(db.get_int("ai.history_messages", 16), 8)
    history = db.recent_messages(conv_id, limit)

    try:
        await message.chat.send_action("typing")
    except Exception:
        pass

    try:
        answer = await ai.complete(
            history,
            model=model,
            instructions=instructions,
            max_tokens=db.get_int("ai.max_tokens", 900),
        )
    except ai.AIError as exc:
        await message.reply_text(str(exc))
        return

    answer = answer or "…"
    db.add_message(conv_id, user.id, "assistant", answer)
    await message.reply_text(answer)
