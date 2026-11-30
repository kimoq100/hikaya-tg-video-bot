"""Admin panel (/admin). Only config.ADMIN_ID may use it.

The Telegram user id is checked on EVERY command, button press and text input,
never only when the panel opens. Anyone else is silently ignored.
"""

from __future__ import annotations

import asyncio
import html
import io
import json
import shutil
import tempfile
import time
from pathlib import Path

from telegram import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, RetryAfter
from telegram.ext import ContextTypes

from bot import config, downloader, store as storemod

STATE_TTL = 300
PAGE = 8
HTML = ParseMode.HTML


def is_admin(update: Update) -> bool:
    user = update.effective_user
    chat = update.effective_chat
    if not (user and config.ADMIN_ID and user.id == config.ADMIN_ID):
        return False
    return chat is None or chat.type == "private"


def _st(ctx) -> storemod.Store:
    return ctx.application.bot_data["store"]


def _e(x) -> str:
    return html.escape(str(x if x is not None else "-"))


def _set_state(ctx, kind: str, **data) -> None:
    ctx.user_data["adm_state"] = {"kind": kind, "ts": time.time(), **data}


def _get_state(ctx):
    s = ctx.user_data.get("adm_state")
    if s and time.time() - s["ts"] > STATE_TTL:
        ctx.user_data.pop("adm_state", None)  # stale input sessions are dropped
        return None
    return s


def _back(to="adm:home", label="⬅️ رجوع"):
    return [Btn(label, callback_data=to)]


# ------------------------------------------------------------------ views
async def view_home(ctx):
    st = _st(ctx)
    s = await st.stats()
    on = await st.setting("bot_enabled")
    text = (
        "👑 <b>ADMIN PANEL</b>\nKARIM DOWNLOADER\n"
        f"{'🟢 خدمة التحميل: شغالة' if on else '🔴 خدمة التحميل: متوقفة'}\n"
        f"👥 المستخدمون: {s['users']}\n📥 التحميلات: {s['total']}\n"
        f"💾 التخزين: {'دائم (Supabase)' if st.persistent else '⚠️ مؤقت (في الذاكرة)'}\n\n"
        "اختر القسم المطلوب:"
    )
    kb = Kb([
        [Btn("📊 الإحصائيات", callback_data="adm:stats"), Btn("👥 المستخدمون", callback_data="adm:users:0")],
        [Btn("📢 إذاعة الرسائل", callback_data="adm:bc"), Btn("🚫 الحظر وفك الحظر", callback_data="adm:bans")],
        [Btn("⚙️ الإعدادات", callback_data="adm:set"), Btn("🧩 إدارة المميزات", callback_data="adm:feat")],
        [Btn("🌐 إدارة المواقع", callback_data="adm:plat"), Btn("📥 الطابور", callback_data="adm:queue")],
        [Btn("📋 السجلات والأخطاء", callback_data="adm:logs"), Btn("🧹 تنظيف الملفات", callback_data="adm:clean")],
        [Btn("💾 النسخ الاحتياطي", callback_data="adm:backup"), Btn("🔄 تحديث", callback_data="adm:home")],
        [Btn("❌ إغلاق", callback_data="adm:close")],
    ])
    return text, kb


async def view_stats(ctx):
    s = await _st(ctx).stats()
    top = "\n".join(f"  • {storemod.PLATFORMS.get(k, k)}: {v}" for k, v in s["top"]) or "  لا يوجد بعد"
    text = (
        "📊 <b>الإحصائيات</b>\n"
        f"👥 إجمالي المستخدمين: {s['users']}\n🆕 مستخدمون جدد اليوم: {s['new_today']}\n"
        f"📥 تحميلات اليوم: {s['today']}\n📥 آخر 7 أيام: {s['d7']}\n📥 آخر 30 يوم: {s['d30']}\n"
        f"📦 إجمالي التحميلات: {s['total']}\n"
        f"✅ ناجحة: {s['ok']} ({s['ok_pct']}%)\n❌ فاشلة: {s['bad']} ({s['bad_pct']}%)\n"
        f"🏆 أكثر المواقع استخداماً:\n{top}\n"
        f"🕒 آخر تحديث: {storemod.to_cairo(storemod.db.now_iso())} (القاهرة)"
    )
    return text, Kb([[Btn("🔄 تحديث", callback_data="adm:stats")], _back()])


async def view_users(ctx, page: int, banned_only: bool = False):
    rows, total = await _st(ctx).list_users(page * PAGE, PAGE, banned_only)
    head = "🚫 <b>المحظورون</b>" if banned_only else "👥 <b>المستخدمون</b>"
    lines = [f"{head} ({total})"]
    kb = []
    for r in rows:
        name = r.get("first_name") or r.get("username") or str(r["telegram_id"])
        flag = "🚫 " if r.get("is_banned") else ""
        kb.append([Btn(f"{flag}{name} · {r['telegram_id']}"[:60], callback_data=f"adm:u:{r['telegram_id']}")])
    if not rows:
        lines.append("لا يوجد.")
    tag = "banned" if banned_only else "users"
    nav = []
    if page > 0:
        nav.append(Btn("◀️", callback_data=f"adm:{tag}:{page - 1}"))
    if (page + 1) * PAGE < total:
        nav.append(Btn("▶️", callback_data=f"adm:{tag}:{page + 1}"))
    if nav:
        kb.append(nav)
    if not banned_only:
        kb.append([Btn("🔎 بحث بالـ ID", callback_data="adm:usearch")])
    kb.append(_back())
    return "\n".join(lines), Kb(kb)


async def view_user(ctx, tg: int):
    st = _st(ctx)
    u = await st.get_user(tg)
    if not u:
        return "المستخدم مش موجود.", Kb([_back("adm:users:0")])
    ok, bad = await st.user_counts(tg)
    text = (
        "👤 <b>مستخدم</b>\n"
        f"الاسم: {_e(u.get('first_name'))}\nUsername: @{_e(u.get('username'))}\n"
        f"ID: <code>{tg}</code>\nالتسجيل: {storemod.to_cairo(u.get('registered_at'))}\n"
        f"✅ {ok}  ❌ {bad}\nالحالة: {'🚫 محظور' if u.get('is_banned') else '🟢 نشط'}"
    )
    btn = Btn("✅ فك الحظر", callback_data=f"adm:unban:{tg}") if u.get("is_banned") else Btn("🚫 حظر", callback_data=f"adm:ban:{tg}")
    return text, Kb([[btn], _back("adm:users:0")])


async def view_bans(ctx):
    return "🚫 <b>الحظر وفك الحظر</b>", Kb([
        [Btn("🚫 حظر بالـ ID", callback_data="adm:banask"), Btn("✅ فك حظر بالـ ID", callback_data="adm:unbanask")],
        [Btn("📋 قائمة المحظورين", callback_data="adm:banned:0")], _back()])


async def view_settings(ctx):
    st = _st(ctx)
    await st.refresh(True)
    lines = ["⚙️ <b>الإعدادات</b>"]
    kb = []
    for key, label in storemod.SETTING_LABELS.items():
        val = st._settings[key]
        shown = ("شغالة" if val else "متوقفة") if key == "bot_enabled" else _e(val)
        lines.append(f"• {label}: <b>{shown}</b>")
        kb.append([Btn(f"✏️ {label}", callback_data=f"adm:sedit:{key}")])
    kb.append(_back())
    return "\n".join(lines), Kb(kb)


async def view_toggle(ctx, kind: str):
    st = _st(ctx)
    await st.refresh(True)
    kb = []
    if kind == "feat":
        title = "🧩 <b>إدارة المميزات</b>\n(🔒 = لسه مش متنفذة، تفضل متوقفة)"
        for k, (label, done) in storemod.FEATURES.items():
            if done:
                on = st._features.get(k, False)
                kb.append([Btn(f"{'🟢' if on else '🔴'} {label}", callback_data=f"adm:ft:{k}")])
            else:
                kb.append([Btn(f"🔒 {label} (قريباً)", callback_data="adm:locked")])
    else:
        title = "🌐 <b>إدارة المواقع</b>"
        for k, label in storemod.PLATFORMS.items():
            kb.append([Btn(f"{'🟢' if st._platforms.get(k, True) else '🔴'} {label}", callback_data=f"adm:pt:{k}")])
    kb.append(_back())
    return title, Kb(kb)


async def view_queue(ctx):
    reg = ctx.application.bot_data["registry"]
    jobs_ = sorted(reg.jobs.values(), key=lambda j: j.created)
    lines = [f"📥 <b>الطابور</b>\nجارية: {len(reg.running())} · منتظرة: {len(reg.waiting())}"]
    kb = []
    for j in jobs_:
        age = int(time.time() - (j.started or j.created))
        lines.append(f"#{j.id} · {'▶️' if j.state == 'running' else '⏳'} · <code>{j.user_id}</code> · "
                     f"{storemod.PLATFORMS.get(j.platform, j.platform)} · {'🎵' if j.mode == 'audio' else '🎬'} · {age}s")
        kb.append([Btn(f"⛔ إلغاء #{j.id}", callback_data=f"adm:qc:{j.id}")])
    if not jobs_:
        lines.append("مفيش عمليات دلوقتي.")
    kb += [[Btn("🔄 تحديث", callback_data="adm:queue")], _back()]
    return "\n".join(lines), Kb(kb)


async def view_logs_menu(ctx):
    return "📋 <b>السجلات والأخطاء</b>", Kb([
        [Btn("❌ الأخطاء", callback_data="adm:log:err"), Btn("📥 التحميلات", callback_data="adm:log:dl")],
        [Btn("🚫 الحظر", callback_data="adm:log:ban"), Btn("📢 الإذاعات", callback_data="adm:log:bc")],
        [Btn("⚙️ تغييرات الإعدادات", callback_data="adm:log:set")], _back()])


async def view_log(ctx, kind: str):
    st = _st(ctx)
    lines = []
    if kind == "err":
        for r in await st.logs("bot_errors"):
            lines.append(f"{storemod.to_cairo(r.get('created_at'))} · {_e(r.get('error_type'))} · {_e(r.get('platform'))} · {_e(r.get('safe_message'))[:80]}")
        title = "❌ آخر الأخطاء"
    elif kind == "dl":
        rows, _ = await st.recent_downloads(None, 0, 10)
        for r in rows:
            lines.append(f"{storemod.to_cairo(r.get('created_at'))} · {'✅' if r['status'] == 'success' else '❌'} · "
                         f"{_e(r.get('platform'))} · {_e(r.get('media_type'))} · <code>{r['telegram_id']}</code>")
        title = "📥 آخر التحميلات"
    elif kind == "ban":
        for r in await st.logs("admin_logs", action_in=("ban", "unban")):
            lines.append(f"{storemod.to_cairo(r.get('created_at'))} · {_e(r['action'])} · <code>{r.get('target_telegram_id')}</code>")
        title = "🚫 سجل الحظر"
    elif kind == "bc":
        for r in await st.logs("broadcasts"):
            lines.append(f"#{r['id']} {storemod.to_cairo(r.get('created_at'))} · {_e(r.get('status'))} · "
                         f"{r.get('sent_count')}/{r.get('total_recipients')} (فشل {r.get('failed_count')})")
        title = "📢 سجل الإذاعات"
    else:
        for r in await st.logs("admin_logs", action_in=("setting", "feature", "platform")):
            lines.append(f"{storemod.to_cairo(r.get('created_at'))} · {_e(r['action'])} · {_e(r.get('details'))}")
        title = "⚙️ تغييرات الإعدادات"
    return f"<b>{title}</b>\n" + ("\n".join(lines) or "فاضي."), Kb([_back("adm:logs")])


def _tmp_dirs():
    base = Path(tempfile.gettempdir())
    return [p for p in base.glob("tgvid_*") if p.is_dir()]


def _dir_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


async def view_clean(ctx):
    dirs = _tmp_dirs()
    size = sum(_dir_size(d) for d in dirs)
    return (f"🧹 <b>تنظيف الملفات</b>\nمجلدات مؤقتة: {len(dirs)}\nالمساحة: {downloader.human_size(size)}\n"
            "التنظيف بيمسح المجلدات المؤقتة بس (مش قاعدة البيانات)."), Kb([[Btn("🧹 نظّف دلوقتي", callback_data="adm:cleanrun")], _back()])


def run_cleanup(active: bool) -> tuple[int, int]:
    min_age = 1800 if active else 120
    n = freed = 0
    for d in _tmp_dirs():
        if time.time() - d.stat().st_mtime < min_age:
            continue
        freed += _dir_size(d)
        shutil.rmtree(d, ignore_errors=True)
        n += 1
    return n, freed


async def view_bc_menu(ctx):
    return ("📢 <b>إذاعة الرسائل</b>\nهتعاين الرسالة وتأكد قبل ما أبعتها لأي حد. المحظورين مستبعدين."), Kb([
        [Btn("📝 رسالة نصية", callback_data="adm:bct"), Btn("🖼️ صورة", callback_data="adm:bcp")], _back()])


# ------------------------------------------------------------------ handlers
async def _show(q, text, kb):
    try:
        await q.edit_message_text(text, parse_mode=HTML, reply_markup=kb)
    except BadRequest:  # "message is not modified"
        pass


async def cmd_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        return  # silent for everyone else
    context.user_data.pop("adm_state", None)
    text, kb = await view_home(context)
    await update.effective_message.reply_text(text, parse_mode=HTML, reply_markup=kb)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q:
        return
    if not is_admin(update):
        return  # no answer, nothing executed
    await q.answer()
    st = _st(context)
    admin_id = update.effective_user.id
    parts = (q.data or "").split(":")
    act = parts[1] if len(parts) > 1 else "home"
    arg = parts[2] if len(parts) > 2 else ""

    if act == "home":
        context.user_data.pop("adm_state", None)
        await _show(q, *await view_home(context))
    elif act == "close":
        context.user_data.pop("adm_state", None)
        await q.edit_message_text("تم الإغلاق ✅")
    elif act == "stats":
        await _show(q, *await view_stats(context))
    elif act in ("users", "banned"):
        await _show(q, *await view_users(context, int(arg or 0), act == "banned"))
    elif act == "u":
        await _show(q, *await view_user(context, int(arg)))
    elif act in ("ban", "unban"):
        tg = int(arg)
        if act == "ban" and tg == config.ADMIN_ID:
            await q.answer("مينفعش تحظر نفسك", show_alert=True)
            return
        await st.set_ban(tg, act == "ban", admin_id)
        await _show(q, *await view_user(context, tg))
    elif act == "bans":
        await _show(q, *await view_bans(context))
    elif act in ("usearch", "banask", "unbanask"):
        _set_state(context, {"usearch": "search", "banask": "ban", "unbanask": "unban"}[act])
        await _show(q, "ابعت الـ Telegram ID (أرقام بس) ✍️", Kb([_back()]))
    elif act == "set":
        await _show(q, *await view_settings(context))
    elif act == "sedit":
        if arg not in storemod.SETTING_LABELS:
            return
        if arg == "bot_enabled":
            cur = await st.setting("bot_enabled")
            context.user_data["adm_pending"] = {"key": arg, "value": not cur, "ts": time.time()}
            await _show(q, f"⚠️ تغيير <b>{storemod.SETTING_LABELS[arg]}</b>\nالحالي: {'شغالة' if cur else 'متوقفة'}\n"
                           f"الجديد: {'متوقفة' if cur else 'شغالة'}\n(لوحة الأدمن هتفضل شغالة)",
                        Kb([[Btn("✅ تأكيد", callback_data="adm:sapply"), Btn("إلغاء", callback_data="adm:set")]]))
        else:
            _set_state(context, "setting", key=arg)
            rng = storemod.SETTING_RANGES.get(arg)
            hint = f"رقم من {rng[0]} إلى {rng[1]}" if rng else "نص (حتى 500 حرف)"
            await _show(q, f"✏️ <b>{storemod.SETTING_LABELS[arg]}</b>\nالقيمة الحالية: <b>{_e(await st.setting(arg))}</b>\nابعت القيمة الجديدة ({hint}):",
                        Kb([_back("adm:set")]))
    elif act == "sapply":
        p = context.user_data.pop("adm_pending", None)
        if not p or time.time() - p["ts"] > STATE_TTL:
            await _show(q, "انتهت صلاحية التأكيد.", Kb([_back("adm:set")]))
            return
        await st.set_setting(p["key"], p["value"], admin_id)
        await _show(q, *await view_settings(context))
    elif act in ("feat", "plat"):
        await _show(q, *await view_toggle(context, act))
    elif act == "ft" and arg in storemod.FEATURES:
        await st.refresh(True)
        await st.set_feature(arg, not st._features.get(arg, False), admin_id)
        await _show(q, *await view_toggle(context, "feat"))
    elif act == "pt" and arg in storemod.PLATFORMS:
        await st.refresh(True)
        await st.set_platform(arg, not st._platforms.get(arg, True), admin_id)
        await _show(q, *await view_toggle(context, "plat"))
    elif act == "locked":
        await q.answer("الميزة دي لسه متنفذتش", show_alert=True)
    elif act == "queue":
        await _show(q, *await view_queue(context))
    elif act == "qc":
        context.application.bot_data["registry"].cancel(int(arg))
        await st.admin_log(admin_id, "cancel_job", None, arg)
        await asyncio.sleep(0.5)
        await _show(q, *await view_queue(context))
    elif act == "logs":
        await _show(q, *await view_logs_menu(context))
    elif act == "log":
        await _show(q, *await view_log(context, arg))
    elif act == "clean":
        await _show(q, *await view_clean(context))
    elif act == "cleanrun":
        active = bool(context.application.bot_data["registry"].running())
        n, freed = run_cleanup(active)
        await st.admin_log(admin_id, "cleanup", None, f"{n} dirs")
        await _show(q, f"🧹 اتمسح {n} مجلد، ورجع {downloader.human_size(freed)}.", Kb([_back()]))
    elif act == "backup":
        data = json.dumps(await st.export_all(), ensure_ascii=False, indent=1, default=str).encode()
        await q.message.reply_document(
            document=io.BytesIO(data), filename=f"karim-downloader-backup-{time.strftime('%Y%m%d-%H%M')}.json",
            caption=("💾 نسخة احتياطية من قاعدة البيانات (بدون أي مفاتيح أو أسرار).\n"
                     "احفظها: الملف ده محفوظ في شات تليجرام بتاعك. البيانات الأصلية كمان على Supabase."))
        await st.admin_log(admin_id, "backup", None, f"{len(data)} bytes")
    elif act == "bc":
        await _show(q, *await view_bc_menu(context))
    elif act in ("bct", "bcp"):
        _set_state(context, "bc_text" if act == "bct" else "bc_photo")
        await _show(q, "ابعت نص الرسالة ✍️" if act == "bct" else "ابعت الصورة (ممكن مع وصف) 🖼️", Kb([_back("adm:bc", "إلغاء")]))
    elif act == "bcgo":
        await _bc_confirm(update, context)
    elif act == "bcno":
        context.user_data.pop("adm_bc", None)
        await _show(q, "اتلغت الإذاعة. ماتبعتش حاجة.", Kb([_back()]))
    elif act == "bcstop":
        b = context.application.bot_data.get("broadcast")
        if b:
            b["cancel"] = True
        await q.answer("بوقف الإذاعة…")


# --- text / photo input -----------------------------------------------------
async def on_admin_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Returns True if the admin's text was consumed by an active input session."""
    if not is_admin(update):
        return False
    state = _get_state(context)
    if not state:
        return False
    st = _st(context)
    msg = update.effective_message
    text = (msg.text or "").strip()
    kind = state["kind"]
    admin_id = update.effective_user.id

    if kind in ("search", "ban", "unban"):
        if not text.isdigit():
            await msg.reply_text("أرقام بس. ابعت الـ ID تاني أو /admin للرجوع.")
            return True
        tg = int(text)
        context.user_data.pop("adm_state", None)
        if kind == "search":
            t, kb = await view_user(context, tg)
        else:
            if kind == "ban" and tg == config.ADMIN_ID:
                await msg.reply_text("مينفعش تحظر نفسك.")
                return True
            if not await st.get_user(tg):
                await msg.reply_text("المستخدم ده مش موجود (لازم يكون استخدم البوت قبل كده).")
                return True
            await st.set_ban(tg, kind == "ban", admin_id)
            t, kb = await view_user(context, tg)
        await msg.reply_text(t, parse_mode=HTML, reply_markup=kb)
        return True

    if kind == "setting":
        key = state["key"]
        if key == "maintenance_message":
            if not text:
                return True
            new = text[:500]
        else:
            lo, hi = storemod.SETTING_RANGES[key]
            if not text.lstrip("-").isdigit() or not lo <= int(text) <= hi:
                await msg.reply_text(f"القيمة لازم تكون رقم من {lo} إلى {hi}.")
                return True
            new = int(text)
        context.user_data["adm_pending"] = {"key": key, "value": new, "ts": time.time()}
        context.user_data.pop("adm_state", None)
        await msg.reply_text(
            f"⚠️ تغيير <b>{storemod.SETTING_LABELS[key]}</b>\nالحالي: <b>{_e(await st.setting(key))}</b>\nالجديد: <b>{_e(new)}</b>",
            parse_mode=HTML, reply_markup=Kb([[Btn("✅ تأكيد", callback_data="adm:sapply"), Btn("إلغاء", callback_data="adm:set")]]))
        return True

    if kind == "bc_text":
        if not text:
            return True
        context.user_data["adm_bc"] = {"kind": "text", "text": text[:4000], "ts": time.time()}
        context.user_data.pop("adm_state", None)
        await _bc_preview(update, context)
        return True
    if kind == "bc_photo":
        await msg.reply_text("المطلوب صورة. ابعتها أو /admin للإلغاء.")
        return True
    return False


async def on_admin_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        return
    state = _get_state(context)
    if not state or state["kind"] != "bc_photo":
        return
    msg = update.effective_message
    context.user_data["adm_bc"] = {"kind": "photo", "file_id": msg.photo[-1].file_id,
                                   "text": (msg.caption or "")[:1000], "ts": time.time()}
    context.user_data.pop("adm_state", None)
    await _bc_preview(update, context)


async def _bc_send(bot, chat_id: int, draft: dict):
    if draft["kind"] == "photo":
        return await bot.send_photo(chat_id, draft["file_id"], caption=draft["text"] or None)
    return await bot.send_message(chat_id, draft["text"])


async def _bc_preview(update, context) -> None:
    st = _st(context)
    draft = context.user_data["adm_bc"]
    audience = await st.audience()
    draft["count"] = len(audience)
    await update.effective_message.reply_text("👀 معاينة الرسالة:")
    await _bc_send(context.bot, update.effective_user.id, draft)
    await update.effective_message.reply_text(
        f"👥 عدد المستلمين المتوقع: <b>{len(audience)}</b> (من غير المحظورين)\n⚠️ مش هتتبعت لحد غير بعد ما تأكد.",
        parse_mode=HTML, reply_markup=Kb([[Btn("✅ إرسال للكل", callback_data="adm:bcgo"), Btn("❌ إلغاء", callback_data="adm:bcno")]]))


async def _bc_confirm(update, context) -> None:
    q = update.callback_query
    draft = context.user_data.pop("adm_bc", None)
    if not draft or time.time() - draft["ts"] > 1800:
        await _show(q, "انتهت صلاحية الإذاعة. ابدأ من جديد.", Kb([_back("adm:bc")]))
        return
    running = context.application.bot_data.get("broadcast")
    if running and not running.get("done"):
        await _show(q, "في إذاعة شغالة دلوقتي. استنى لما تخلص.", Kb([_back()]))
        return
    st = _st(context)
    audience = await st.audience()
    row = await st.new_broadcast(draft["kind"], draft.get("text") or "[photo]", len(audience))
    state = {"id": row["id"], "cancel": False, "done": False, "sent": 0, "failed": 0, "total": len(audience)}
    context.application.bot_data["broadcast"] = state
    await st.admin_log(update.effective_user.id, "broadcast", None, f"#{row['id']} to {len(audience)}")
    await _show(q, f"📤 بدأت الإذاعة #{row['id']} لـ {len(audience)} مستخدم…",
                Kb([[Btn("⛔ إيقاف", callback_data="adm:bcstop")]]))
    asyncio.create_task(run_broadcast(context.application, update.effective_user.id, q.message, draft, audience, state))


async def run_broadcast(app, admin_id: int, panel_msg, draft: dict, audience: list[int], state: dict) -> None:
    st: storemod.Store = app.bot_data["store"]
    bot = app.bot
    bid = state["id"]
    done = await st.broadcast_done_ids(bid)  # never repeat a recipient already sent to
    last_edit = time.monotonic()
    try:
        for tg in audience:
            if state["cancel"]:
                break
            if tg in done:
                continue
            status, err = "sent", None
            for attempt in range(2):
                try:
                    await _bc_send(bot, tg, draft)
                    break
                except RetryAfter as exc:
                    await asyncio.sleep(exc.retry_after + 1)
                    if attempt == 1:
                        status, err = "failed", "retry_after"
                except Forbidden:
                    status, err = "failed", "blocked_bot"
                    break
                except BadRequest as exc:
                    status, err = "failed", "bad_request"
                    break
                except Exception as exc:
                    status, err = "failed", type(exc).__name__
                    break
            state["sent" if status == "sent" else "failed"] += 1
            await st.record_recipient(bid, tg, status, err)
            await asyncio.sleep(0.06)  # stay far below Telegram's ~30 msg/s limit
            if time.monotonic() - last_edit > 5:
                last_edit = time.monotonic()
                try:
                    await panel_msg.edit_text(
                        f"📤 إذاعة #{bid}: {state['sent'] + state['failed']}/{state['total']} (فشل {state['failed']})",
                        reply_markup=Kb([[Btn("⛔ إيقاف", callback_data="adm:bcstop")]]))
                except Exception:
                    pass
        final = "cancelled" if state["cancel"] else "completed"
    except Exception as exc:
        final = "failed"
        await st.safe_error("broadcast", type(exc).__name__)
    state["done"] = True
    await st.update_broadcast(bid, sent_count=state["sent"], failed_count=state["failed"], status=final,
                              completed_at=storemod.db.now_iso())
    try:
        await bot.send_message(admin_id, f"📢 إذاعة #{bid} {'خلصت ✅' if final == 'completed' else 'وقفت ⛔' if final == 'cancelled' else 'فشلت ❌'}\n"
                                         f"اتبعتت: {state['sent']} · فشلت: {state['failed']} (من {state['total']})")
    except Exception:
        pass
