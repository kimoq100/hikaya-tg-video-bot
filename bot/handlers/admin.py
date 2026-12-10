"""لوحة تحكم المسؤول: وضع الإتاحة، الصيانة، الخدمات، الموديل، والإحصائيات.

المسؤول واحد بس (ADMIN_ID)، ومفيش أي حد تاني بيوصل للوحة.
"""

from __future__ import annotations

import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from bot import access, ai, config, db, menus
from bot.handlers.menu import edit

log = logging.getLogger("bot.admin")

ADMIN_ONLY_AR = "اللوحة دي للمسؤول بس."


def _btn(label: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(label, callback_data=data)


def panel_text() -> str:
    stats = db.stats()
    mode = db.get_setting("access_mode")
    maint = "شغال" if db.get_setting("maintenance") != "on" else "صيانة ⛔"
    kb = stats["db_bytes"] / 1024
    return (
        "لوحة تحكم المسؤول 🛠\n\n"
        f"الإصدار: {config.BOT_VERSION}\n"
        f"وضع الإتاحة: {access.MODE_LABELS_AR.get(mode, mode)}\n"
        f"الحالة: {maint}\n"
        f"الموديل: {ai.MODEL_LABELS.get(db.get_setting('ai.model'), db.get_setting('ai.model'))}\n\n"
        f"المستخدمين: {stats['users']}\n"
        f"المحادثات: {stats['conversations']}\n"
        f"الرسائل: {stats['messages']}\n"
        f"قاعدة البيانات: {kb:.0f} كيلو بايت"
    )


def panel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [_btn("وضع الإتاحة 👥", "adm:mode"), _btn("وضع الصيانة 🚧", "adm:maint")],
        [_btn("الخدمات 🧩", "adm:services"), _btn("الموديل 🤖", "adm:model")],
        [_btn("رجوع ↩️", "menu:main")],
    ])


def services_text() -> str:
    lines = ["الخدمات 🧩", ""]
    for key, label in db.BUILT_SERVICES.items():
        mark = "✅ شغالة" if db.service_on(key) else "⛔ مقفولة"
        lines.append(f"• {label}: {mark}")
    lines += ["", "قيد التجهيز (هتظهر هنا لما تتبني):"]
    lines += [f"• {label}" for label in db.PLANNED_SERVICES.values()]
    return "\n".join(lines)


def services_keyboard() -> InlineKeyboardMarkup:
    rows = [
        [_btn(("⛔ " if db.service_on(key) else "✅ ") + label, f"adm:svc:{key}")]
        for key, label in db.BUILT_SERVICES.items()
    ]
    rows.append([_btn("رجوع ↩️", "adm:home")])
    return InlineKeyboardMarkup(rows)


async def on_command(update, context) -> None:
    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return
    if not access.is_admin(user.id):
        await message.reply_text(ADMIN_ONLY_AR)
        return
    await message.reply_text(panel_text(), reply_markup=panel_keyboard())


async def on_callback(update, context) -> None:
    query = update.callback_query
    if not query:
        return
    if not access.is_admin(query.from_user.id):
        await query.answer(ADMIN_ONLY_AR, show_alert=True)
        return
    data = query.data or ""
    await query.answer()

    if data == "adm:home":
        await edit(query, panel_text(), panel_keyboard())
        return

    if data == "adm:mode":
        modes = access.ACCESS_MODES
        current = db.get_setting("access_mode")
        nxt = modes[(modes.index(current) + 1) % len(modes)] if current in modes else "private"
        db.set_setting("access_mode", nxt)
        await edit(query, panel_text(), panel_keyboard())
        return

    if data == "adm:maint":
        new = db.toggle_setting("maintenance")
        await edit(query, "الصيانة اتقفلت ⛔" if new == "on" else "الصيانة اتشغلت ✅", panel_keyboard())
        return

    if data == "adm:services":
        await edit(query, services_text(), services_keyboard())
        return

    if data.startswith("adm:svc:"):
        key = data.rsplit(":", 1)[-1]
        if key in db.BUILT_SERVICES:
            db.toggle_setting(f"service.{key}")
        await edit(query, services_text(), services_keyboard())
        return

    if data == "adm:model":
        current = db.get_setting("ai.model")
        await edit(query, "موديل البوت لكل المستخدمين:", menus.model_keyboard(current, back="adm:home", prefix="adm:setmodel"))
        return

    if data.startswith("adm:setmodel:"):
        model_id = data.rsplit(":", 1)[-1]
        if model_id in ai.MODEL_IDS:
            db.set_setting("ai.model", model_id)
        await edit(
            query,
            "موديل البوت لكل المستخدمين:",
            menus.model_keyboard(db.get_setting("ai.model"), back="adm:home", prefix="adm:setmodel"),
        )
        return
