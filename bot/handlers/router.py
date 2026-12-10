"""توزيع رسائل المستخدم: لينك فيديو → تحميل، أي نص تاني → الذكاء الاصطناعي."""

from __future__ import annotations

import re

from bot import access, db, downloads, menus
from bot.handlers import chat

URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)

NON_TEXT_AR = "ابعتلي رسالة نصية أو لينك فيديو 🙏\nالصوت والصور هيتفتحوا في تحديث جاي."


async def on_message(update, context) -> None:
    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return

    db.touch_user(user.id, user.username, user.first_name)
    reason = access.check(user.id)
    if reason != "ok":
        await message.reply_text(access.denial_text(reason))
        return

    text = (message.text or "").strip()
    kind, url = downloads.classify(text, URL_RE)
    if kind == "youtube":
        await message.reply_text(menus.YOUTUBE_AR)
        return
    if kind and url:
        if not db.service_on("downloads"):
            await message.reply_text(menus.SERVICE_OFF_AR)
            return
        await downloads.handle_link(message, url)
        return

    if not text:
        await message.reply_text(NON_TEXT_AR)
        return

    if not db.service_on("ai"):
        await message.reply_text(menus.SERVICE_OFF_AR)
        return
    await chat.reply(message, user, text)
