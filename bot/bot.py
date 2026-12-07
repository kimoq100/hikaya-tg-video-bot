"""KARIM DOWNLOADER - Telegram video/audio downloader bot with an admin panel.

Run:  TELEGRAM_BOT_TOKEN=xxxx ADMIN_ID=123 python -m bot.bot
"""

from __future__ import annotations

import asyncio
import html
import logging
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from telegram import BotCommand, BotCommandScopeChat, BotCommandScopeDefault
from telegram import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb, Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          MessageHandler, filters)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot import admin, ai, config, downloader, jobs, keepalive, stickers, store as storemod  # noqa: E402

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot")

_last_request: dict[int, float] = {}
PENDING_TTL = 1800


def S(context) -> storemod.Store:
    return context.application.bot_data["store"]


def R(context) -> jobs.Registry:
    return context.application.bot_data["registry"]


# ---------------------------------------------------------------- UI helpers
def main_menu(store_: storemod.Store | None = None, features: dict | None = None) -> Kb:
    f = features or {}
    rows = []
    row = []
    if f.get("video_download", True):
        row.append(Btn("🎬 تحميل فيديو", callback_data="menu:video"))
    if f.get("audio_download", True):
        row.append(Btn("🎵 تحميل صوت", callback_data="menu:audio"))
    if row:
        rows.append(row)
    rows.append([Btn("🧩 ملصق من صورة", callback_data="menu:sticker"),
                 Btn("🤖 اسأل الذكاء الاصطناعي", callback_data="menu:ai")])
    row = []
    if f.get("caption", True):
        rows.append([Btn("📝 نسخ الوصف", callback_data="menu:caption")])
    if f.get("history", True):
        row.append(Btn("📚 تحميلاتي", callback_data="hist:0"))
    row.append(Btn("👤 حسابي", callback_data="menu:me"))
    rows.append(row)
    rows.append([Btn("ℹ️ المساعدة", callback_data="menu:help"), Btn("📢 مشاركة البوت", callback_data="menu:share")])
    rows.append([Btn("⌨️ طريقة استخدام الاختصارات", callback_data="menu:shortcuts")])
    return Kb(rows)


async def features_map(store_: storemod.Store) -> dict:
    return {k: await store_.feature(k) for k in storemod.FEATURES}


WELCOME = (
    "🍎 <b>KARIM DOWNLOADER</b>\n"
    "أهلاً بيك 👋\n"
    "حمّل الفيديوهات والصوت بسهولة من مواقع التواصل.\n"
    "ابعت رابط الفيديو أو اختار الخدمة المطلوبة من الأزرار."
)


SHORTCUTS_AR = (
    "⌨️ <b>طريقة استخدام الاختصارات</b>\n"
    "الاختصارات هي أوامر بتبدأ بـ / . اكتب / في الشات وهتظهرلك القائمة، أو دوس على الأمر.\n\n"
    "▶️ <b>/start</b>\nبيفتح القائمة الرئيسية بالأزرار.\nمثال: ابعت <code>/start</code>\n\n"
    "ℹ️ <b>/help</b>\nشرح البوت والحدود (الحجم والمدة) وطريقة الاستخدام.\nمثال: ابعت <code>/help</code>\n\n"
    "📝 <b>/caption</b>\nبيجيبلك وصف الفيديو والهاشتاجات في نص تنسخه بضغطة.\n"
    "مثال: <code>/caption https://www.tiktok.com/@user/video/123</code>\n"
    "أو ابعت <code>/caption</code> لوحده وبعدها ابعت اللينك.\n\n"
    "📚 <b>/mydownloads</b>\nآخر تحميلاتك (الناجحة والفاشلة) مع التاريخ والمنصة.\nمثال: ابعت <code>/mydownloads</code>\n\n"
    "👤 <b>/me</b>\nحسابك: الـ ID وأول استخدام وعدد تحميلاتك.\nمثال: ابعت <code>/me</code>\n\n"
    "🆔 <b>/id</b>\nبيقولك الـ Telegram ID بتاعك.\nمثال: ابعت <code>/id</code>\n\n"
    "🔘 <b>أزرار القائمة الرئيسية</b>\n"
    "• 🎬 تحميل فيديو / 🎵 تحميل صوت: دوس عليه وبعدها ابعت اللينك.\n"
    "• 📝 نسخ الوصف: دوس عليه وابعت اللينك.\n"
    "• 📚 تحميلاتي و 👤 حسابي: زي /mydownloads و /me.\n"
    "• 📢 مشاركة البوت: بتبعت البوت لصاحبك.\n\n"
    "💡 أسرع طريقة: ابعت لينك الفيديو على طول وهيطلعلك اختيار فيديو أو صوت."
)


def help_text(max_mb: int, max_min: int) -> str:
    return (
        "ℹ️ <b>المساعدة</b>\n"
        "ابعت لينك من تيك توك، إنستجرام، فيسبوك أو يوتيوب وأنا أنزّله.\n\n"
        f"• أقصى حجم للملف: {max_mb} ميجا\n"
        f"• أقصى مدة: {max_min} دقيقة\n"
        "• الفيديوهات الخاصة أو اللي محتاجة تسجيل دخول مش هتشتغل.\n"
        "• لو الفيديو كبير هجرّب جودة أقل أو أضغطه، ولو لسه كبير هقولك.\n\n"
        "⌨️ <b>الاختصارات</b>\n"
        "/start القائمة · /help المساعدة · /caption وصف الفيديو · /mydownloads تحميلاتي · /me حسابي · /id الـ ID\n"
        "مثال: <code>/caption https://www.tiktok.com/@user/video/123</code>\n"
        "دوس على «طريقة استخدام الاختصارات» تحت لشرح كل واحد بمثال."
    )


class ProgressReporter:
    """Throttled progress updates from the download thread into the chat."""

    def __init__(self, message, loop: asyncio.AbstractEventLoop, job: jobs.Job | None = None):
        self.message = message
        self.loop = loop
        self.job = job
        self.last = 0.0
        self.last_text = ""

    def __call__(self, data: dict) -> None:
        if self.job and self.job.cancelled:
            raise jobs.Cancelled()
        if data.get("status") != "downloading":
            return
        now = time.monotonic()
        if now - self.last < 3:
            return
        self.last = now
        total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
        done = data.get("downloaded_bytes") or 0
        if not total:
            return
        pct = max(0, min(100, int(done * 100 / total)))
        text = f"بنزّل… {pct}% ({downloader.human_size(done)} / {downloader.human_size(total)})"
        if text == self.last_text:
            return
        self.last_text = text
        asyncio.run_coroutine_threadsafe(self._edit(text), self.loop)

    async def _edit(self, text: str) -> None:
        try:
            await self.message.edit_text(text)
        except Exception:  # flood control, message deleted, etc. - never fatal
            pass


# ---------------------------------------------------------------- gate
async def gate(context, user, url: str | None, feature: str | None) -> str | None:
    """Every download path goes through here: ban, service switch, feature, platform."""
    st = S(context)
    await st.refresh()
    if await st.is_banned(user.id):
        return "🚫 حسابك محظور من استخدام البوت."
    if not await st.setting("bot_enabled"):
        return "🛠️ " + str(await st.setting("maintenance_message"))
    if feature and not await st.feature(feature):
        return "⛔ الميزة دي متوقفة حالياً."
    if url:
        plat = storemod.detect_platform(url)
        if not await st.platform_enabled(plat):
            return f"⛔ التحميل من {storemod.PLATFORMS[plat]} متوقف حالياً."
    return None


# ---------------------------------------------------------------- commands
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user:
        await S(context).touch_user(user)
    f = await features_map(S(context))
    await update.effective_message.reply_text(WELCOME, parse_mode=ParseMode.HTML, reply_markup=main_menu(features=f))


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    st = S(context)
    await update.effective_message.reply_text(
        help_text(await st.setting("max_file_size_mb"), await st.setting("max_duration_minutes")),
        parse_mode=ParseMode.HTML, reply_markup=Kb([[Btn("⌨️ طريقة استخدام الاختصارات", callback_data="menu:shortcuts")]]))


async def cmd_shortcuts(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(SHORTCUTS_AR, parse_mode=ParseMode.HTML)


async def cmd_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user:
        await update.effective_message.reply_text(f"ID بتاعك: {user.id}")


async def cmd_me(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user:
        return
    st = S(context)
    row = await st.touch_user(user)
    ok, bad = await st.user_counts(user.id)
    await update.effective_message.reply_text(
        "👤 <b>حسابي</b>\n"
        f"🆔 Telegram ID: <code>{user.id}</code>\n"
        f"📅 أول استخدام: {storemod.to_cairo(row.get('registered_at'))}\n"
        f"✅ تحميلات ناجحة: {ok}\n❌ تحميلات فاشلة: {bad}",
        parse_mode=ParseMode.HTML)


async def cmd_mydownloads(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user:
        return
    st = S(context)
    await st.touch_user(user)
    if not await st.feature("history"):
        await update.effective_message.reply_text("⛔ الميزة دي متوقفة حالياً.")
        return
    rows, total = await st.recent_downloads(user.id, 0, 5)
    if not rows:
        await update.effective_message.reply_text("📚 مفيش تحميلات لسه.")
        return
    lines = [f"{'✅' if r['status'] == 'success' else '❌'} {storemod.to_cairo(r.get('created_at'))} · "
             f"{html.escape(str(r.get('platform') or '-'))} · {'🎵' if r.get('media_type') == 'audio' else '🎬'}"
             for r in rows]
    nav = [Btn("التالي ▶️", callback_data="hist:1")] if total > 5 else []
    await update.effective_message.reply_text(
        f"📚 <b>تحميلاتي</b> ({total})\n" + "\n".join(lines), parse_mode=ParseMode.HTML,
        reply_markup=Kb([nav]) if nav else None)


HASHTAG_RE = __import__("re").compile(r"#[^\s#.,;:!?()\[\]{}\"']+", __import__("re").UNICODE)
CHUNK = 3500  # well under Telegram's 4096-char message limit even after HTML escaping


def split_text(text: str, size: int = CHUNK) -> list[str]:
    """Split so each part, AFTER HTML escaping, still fits one message."""
    def esc(x: str) -> int:
        return len(html.escape(x))

    parts: list[str] = []
    cur = ""
    for line in text.split("\n"):
        while esc(line) > size:
            if cur:
                parts.append(cur)
                cur = ""
            cut = len(line)
            while esc(line[:cut]) > size:
                cut = int(cut * 0.8)
            parts.append(line[:cut])
            line = line[cut:]
        if cur and esc(cur) + esc(line) + 1 > size:
            parts.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        parts.append(cur)
    return parts


def build_caption_messages(info: dict) -> list[str]:
    """Return ready-to-send HTML messages: each text block in <code> so a tap copies it."""
    title = (info.get("title") or "").strip()
    desc = (info.get("description") or "").strip()
    main = desc if desc else title
    tags = []
    for t in HASHTAG_RE.findall(f"{title}\n{desc}"):
        if t not in tags:
            tags.append(t)
    for t in info.get("tags") or []:
        t = "#" + t.strip().lstrip("#").replace(" ", "_")
        if len(t) > 1 and t not in tags:
            tags.append(t)
    if not main:
        return []
    out = []
    parts = split_text(main)
    for i, part in enumerate(parts):
        head = "📝 <b>الوصف</b>" + (f" ({i + 1}/{len(parts)})" if len(parts) > 1 else "") + " · اضغط على النص لنسخه\n"
        out.append(head + f"<code>{html.escape(part)}</code>")
    if title and desc and title != desc:
        out.insert(0, "🏷️ <b>العنوان</b>\n" + f"<code>{html.escape(title[:1500])}</code>")
    if tags:
        out.append("#️⃣ <b>الهاشتاجات</b>\n" + f"<code>{html.escape(' '.join(tags)[:3500])}</code>")
    if len(out) > 8:
        out = out[:7] + ["✂️ الوصف طويل جداً، اتعرض الجزء الأول بس."]
    return out


async def send_caption(message, user, context, url: str) -> None:
    block = await gate(context, user, url, "caption")
    if block:
        await message.reply_text(block)
        return
    status = await message.reply_text("ثانية… بجيب الوصف ⏳")
    try:
        info = await downloader.probe(url)
    except downloader.DownloadError as exc:
        await status.edit_text(f"❌ {exc}")
        return
    except Exception as exc:
        await S(context).safe_error("caption", type(exc).__name__, user.id, storemod.detect_platform(url))
        await status.edit_text("حصلت مشكلة. جرّب تاني بعد شوية.")
        return
    msgs = build_caption_messages(info)
    if not msgs:
        await status.edit_text("الفيديو ده معندوش وصف أو عنوان متاح.")
        return
    await status.delete()
    for m in msgs:
        await message.reply_text(m, parse_mode=ParseMode.HTML, disable_web_page_preview=True)


async def cmd_caption(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, user = update.effective_message, update.effective_user
    if not message or not user:
        return
    st = S(context)
    row = await st.touch_user(user)
    if row.get("is_banned"):
        await message.reply_text("🚫 حسابك محظور من استخدام البوت.")
        return
    text = " ".join(context.args or [])
    if not downloader.first_url(text) and getattr(message, "reply_to_message", None):
        text = getattr(message.reply_to_message, "text", None) or ""
    url = downloader.first_url(text)
    if not url:
        if not await st.feature("caption"):
            await message.reply_text("⛔ الميزة دي متوقفة حالياً.")
            return
        context.user_data["await_caption"] = time.time()
        await message.reply_text("📝 ابعت لينك الفيديو وأنا هجيبلك الوصف والهاشتاجات.")
        return
    await send_caption(message, user, context, url)


USER_COMMANDS = [
    BotCommand("start", "ابدأ واعرض القائمة الرئيسية"),
    BotCommand("help", "طريقة الاستخدام والحدود"),
    BotCommand("caption", "نسخ وصف الفيديو من لينك"),
    BotCommand("mydownloads", "آخر تحميلاتي"),
    BotCommand("me", "حسابي وإحصائياتي"),
    BotCommand("id", "اعرف الـ ID بتاعك"),
    BotCommand("sticker", "صورة أو فيديو → ملصق"),
    BotCommand("model", "تغيير موديل الذكاء الاصطناعي"),
    BotCommand("reset", "مسح محادثة الذكاء الاصطناعي"),
]
ADMIN_COMMANDS = USER_COMMANDS + [BotCommand("admin", "لوحة تحكم الأدمن")]


async def register_commands(bot) -> None:
    """Slash-command menu. /admin is listed only in the admin's own chat."""
    await bot.set_my_commands(USER_COMMANDS, scope=BotCommandScopeDefault())
    if config.ADMIN_ID:
        await bot.set_my_commands(ADMIN_COMMANDS, scope=BotCommandScopeChat(config.ADMIN_ID))


async def post_init(app: Application) -> None:
    try:
        await register_commands(app.bot)
    except Exception as exc:  # never block startup on the menu
        log.warning("set_my_commands failed: %s", type(exc).__name__)


# ---------------------------------------------------------------- messages
async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if not message or not user:
        return
    if admin.is_admin(update) and await admin.on_admin_text(update, context):
        return  # consumed as admin input

    if not is_allowed(user):
        await message.reply_text(config.NOT_ALLOWED_AR)
        return

    st = S(context)
    row = await st.touch_user(user)
    if row.get("is_banned"):
        await message.reply_text("🚫 حسابك محظور من استخدام البوت.")
        return

    url = downloader.first_url(message.text or "")
    if not url:
        await ai_reply(message, user, context, message.text or "")
        return

    block = await gate(context, user, url, None)
    if block:
        await message.reply_text(block)
        return

    awaiting = context.user_data.pop("await_caption", None) if context.user_data is not None else None
    if awaiting and time.time() - awaiting < 600:
        await send_caption(message, user, context, url)
        return

    awaiting = context.user_data.pop("await_caption", None) if context.user_data is not None else None
    if awaiting and time.time() - awaiting < 600:
        await send_caption(message, user, context, url)
        return

    feats = await features_map(st)
    mode = context.user_data.get("mode") if hasattr(context, "user_data") and context.user_data is not None else None
    can_v, can_a = feats.get("video_download"), feats.get("audio_download")
    if not can_v and not can_a:
        await message.reply_text("⛔ التحميل متوقف حالياً.")
        return
    if mode == "audio" and not can_a:
        mode = None
    if mode == "video" and not can_v:
        mode = None
    if not mode and can_v and not can_a:
        mode = "video"
    if not mode and can_a and not can_v:
        mode = "audio"
    if not mode:
        pend = context.application.bot_data.setdefault("pending", {})
        for k in [k for k, v in pend.items() if time.time() - v[2] > PENDING_TTL]:
            pend.pop(k, None)
        token = uuid.uuid4().hex[:10]
        pend[token] = (user.id, url, time.time())
        rows = [[]]
        if can_v:
            rows[0].append(Btn("🎬 فيديو", callback_data=f"dl:v:{token}"))
        if can_a:
            rows[0].append(Btn("🎵 صوت", callback_data=f"dl:a:{token}"))
        extra = []
        if feats.get("video_info"):
            extra.append(Btn("ℹ️ معلومات", callback_data=f"dl:i:{token}"))
        if feats.get("thumbnail"):
            extra.append(Btn("🖼️ الغلاف", callback_data=f"dl:t:{token}"))
        if extra:
            rows.append(extra)
        await message.reply_text("اختار المطلوب 👇", reply_markup=Kb(rows))
        return
    await start_download(message, user, context, url, mode)


STICKER_PROMPT = (
    "🧩 ابعتلي صورة أو مقطع فيديو قصير (لحد ٣ ثواني) وأنا أعمله ملصق وأبعتهولك."
)
CHAT_HISTORY: dict[int, list[dict]] = {}


def is_allowed(user) -> bool:
    """Private by default: with no allow-list set, only the admin account gets in."""
    allowed = config.ALLOWED_USER_IDS
    return not allowed or user.id in allowed


async def ai_reply(message, user, context, text: str) -> None:
    """Answer a plain-text message with the FreeModel chat model."""
    if not ai.configured():
        await message.reply_text(config.NOT_A_LINK_AR, disable_web_page_preview=True)
        return
    history = CHAT_HISTORY.setdefault(user.id, [])
    history.append({"role": "user", "content": text[:4000]})
    model = context.user_data.get("model") if context.user_data is not None else None
    await message.chat.send_action(ChatAction.TYPING)
    try:
        answer = await ai.complete(history[-2 * ai.HISTORY_TURNS:], model=model)
    except ai.AIError as exc:
        history.pop()
        await message.reply_text(f"🤖 {exc}")
        return
    history.append({"role": "assistant", "content": answer})
    del history[:-2 * ai.HISTORY_TURNS]
    for chunk in split_text(answer):
        await message.reply_text(chunk)


async def _sticker_wanted(context) -> bool:
    data = context.user_data
    if data is None:
        return False
    started = data.pop("await_sticker", 0)
    return bool(started) and time.time() - started < 600


async def _make_and_send_sticker(update, context, animated: bool) -> None:
    message = update.effective_message
    media = None
    if message.photo:
        media = message.photo[-1]
    elif message.animation:
        media, animated = message.animation, True
    elif message.video:
        media, animated = message.video, True
    elif message.document and (message.document.mime_type or "").startswith("image/"):
        media = message.document
    if media is None:
        await message.reply_text("ابعتلي صورة أو فيديو وأنا أعمله ملصق.")
        return
    if (getattr(media, "file_size", 0) or 0) > 20 * 1024 * 1024:
        await message.reply_text("الملف كبير أوي. ابعت صورة أصغر أو مقطع أقصر.")
        return
    await message.chat.send_action(ChatAction.UPLOAD_PHOTO)
    try:
        tg_file = await context.bot.get_file(media.file_id)
        with tempfile.TemporaryDirectory(prefix="sticker-src-") as td:
            src = Path(td) / "input"
            await tg_file.download_to_drive(str(src))
            out = await stickers.make_sticker(src, animated=animated)
            with out.open("rb") as fh:
                await message.reply_sticker(sticker=fh)
    except stickers.StickerError as exc:
        await message.reply_text(f"معلش، {exc}")
    except Exception as exc:  # noqa: BLE001
        log.warning("sticker failed: %s", type(exc).__name__)
        await message.reply_text("حصلت مشكلة وأنا بعمل الملصق. جرب تاني.")


async def on_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user and not is_allowed(user):
        await update.effective_message.reply_text(config.NOT_ALLOWED_AR)
        return
    if await _sticker_wanted(context):
        await _make_and_send_sticker(update, context, animated=False)
        return
    # Photos otherwise only matter as broadcast content, and only from the admin.
    if admin.is_admin(update):
        await admin.on_admin_photo(update, context)


async def on_media(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user and not is_allowed(user):
        await update.effective_message.reply_text(config.NOT_ALLOWED_AR)
        return
    if await _sticker_wanted(context):
        await _make_and_send_sticker(update, context, animated=True)


async def cmd_sticker(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if context.user_data is not None:
        context.user_data["await_sticker"] = time.time()
    await update.effective_message.reply_text(STICKER_PROMPT)


async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user:
        CHAT_HISTORY.pop(user.id, None)
    await update.effective_message.reply_text("تمام ✅ مسحت المحادثة.")


async def cmd_model(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    current = (context.user_data.get("model") if context.user_data is not None else None) or ai.DEFAULT_MODEL
    rows = [[Btn(("✅ " if m == current else "") + m, callback_data=f"model:{m}")] for m in ai.MODELS]
    await update.effective_message.reply_text(
        f"🤖 الموديل الحالي: {current}\nاختار موديل تاني:",
        reply_markup=Kb(rows),
    )


# ---------------------------------------------------------------- download
async def start_download(message, user, context, url: str, mode: str) -> None:
    st = S(context)
    feature = "audio_download" if mode == "audio" else "video_download"
    block = await gate(context, user, url, feature)
    if block:
        await message.reply_text(block)
        return

    cooldown = await st.setting("cooldown_seconds")
    now = time.monotonic()
    if now - _last_request.get(user.id, 0.0) < cooldown:
        await message.reply_text("استنى شوية بين كل فيديو والتاني 🙏")
        return
    _last_request[user.id] = now

    platform = storemod.detect_platform(url)
    reg = R(context)
    job = reg.add(jobs.Job(user_id=user.id, platform=platform, mode=mode))
    status = await message.reply_text("ثانية… بشوف اللينك ⏳")
    try:
        while True:  # wait for a free slot (limit is live-editable from the panel)
            if job.cancelled:
                await status.edit_text("⛔ اتلغى الطلب.")
                return
            if len(reg.running()) < await st.setting("max_concurrent_downloads"):
                break
            await status.edit_text("في طابور انتظار ⏳ هبدأ أول ما يبقى في مكان…")
            await asyncio.sleep(2)
        job.state, job.started = "running", time.time()
        await _run(message, user, context, status, url, mode, platform, job)
    finally:
        reg.remove(job)


async def _run(message, user, context, status, url, mode, platform, job) -> None:
    st = S(context)
    max_mb = await st.setting("max_file_size_mb")
    max_min = await st.setting("max_duration_minutes")
    media = "audio" if mode == "audio" else "video"
    reporter = ProgressReporter(status, asyncio.get_running_loop(), job)
    try:
        result = await downloader.download(
            url, mode=mode, max_mb=max_mb, max_duration_min=max_min,
            on_progress=reporter, cookies_file=config.COOKIES_PATH or None)
    except jobs.Cancelled:
        await status.edit_text("⛔ الأدمن لغى العملية.")
        return
    except downloader.TooLong as exc:
        await st.log_download(user.id, platform, media, "failed", error_code="too_long")
        await status.edit_text(f"⏱️ {exc}")
        return
    except downloader.TooLarge as exc:
        await st.log_download(user.id, platform, media, "failed", error_code="too_large")
        await status.edit_text(f"📦 {exc}")
        return
    except downloader.InvalidLink as exc:
        await st.log_download(user.id, platform, media, "failed", error_code="invalid_link")
        await status.edit_text(f"🔗 {exc}")
        return
    except downloader.DownloadError as exc:
        await st.log_download(user.id, platform, media, "failed", error_code="download_error")
        await st.safe_error("download_error", str(exc), user.id, platform)
        await status.edit_text(f"❌ {exc}")
        return
    except Exception as exc:
        if job.cancelled:
            await status.edit_text("⛔ الأدمن لغى العملية.")
            return
        log.exception("unexpected download failure")
        await st.log_download(user.id, platform, media, "failed", error_code="unexpected")
        await st.safe_error("unexpected", type(exc).__name__, user.id, platform)
        await status.edit_text("حصلت مشكلة غير متوقعة. جرّب تاني بعد شوية.")
        return

    try:
        if job.cancelled:
            await status.edit_text("⛔ الأدمن لغى العملية.")
            return
        size = result.size
        limit = int(max_mb) * 1024 * 1024
        if size > limit or size > config.TELEGRAM_UPLOAD_LIMIT:  # final guard before every send
            await st.log_download(user.id, platform, media, "failed", size=size, error_code="too_large")
            await status.edit_text(
                "⚠️ حجم الملف أكبر من المسموح!\n"
                f"📦 حجم الملف: {downloader.human_size(size)}\n"
                f"📦 الحد الأقصى: {max_mb} MB\n"
                "جرّب اختيار جودة أقل.")
            return
        caption = result.title.strip()[:900]
        if result.webpage_url:
            caption = f"{caption}\n{result.webpage_url}"
        await status.edit_text(f"بنرفع… ({downloader.human_size(size)})")
        await context.bot.send_chat_action(
            message.chat_id, ChatAction.UPLOAD_VOICE if mode == "audio" else ChatAction.UPLOAD_VIDEO)
        try:
            with open(result.path, "rb") as handle:
                if mode == "audio":
                    await message.reply_audio(audio=handle, caption=caption[:1024], title=result.title[:60],
                                              duration=result.duration, read_timeout=600, write_timeout=600)
                elif result.is_video:
                    await message.reply_video(video=handle, caption=caption[:1024], supports_streaming=True,
                                              duration=result.duration, width=result.width, height=result.height,
                                              read_timeout=600, write_timeout=600)
                else:
                    await message.reply_document(document=handle, caption=caption[:1024],
                                                 read_timeout=600, write_timeout=600)
        except Exception as exc:
            await st.log_download(user.id, platform, media, "failed", size=size, error_code="send_failed")
            await st.safe_error("send_failed", type(exc).__name__, user.id, platform)
            await status.edit_text("التحميل خلص بس الرفع فشل. جرّب تاني.")
            return
        await st.log_download(user.id, platform, media, "success", quality=str(result.height or ""),
                              size=size, duration=result.duration)
        await status.delete()
    finally:
        result.cleanup()


# ---------------------------------------------------------------- callbacks
async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    user = update.effective_user
    if not q or not user:
        return
    data = q.data or ""
    st = S(context)
    row = await st.touch_user(user)
    if row.get("is_banned"):
        await q.answer("🚫 حسابك محظور", show_alert=True)
        return
    if not is_allowed(user):
        await q.answer("البوت ده مش متاح لك.", show_alert=True)
        return
    await q.answer()
    msg = q.message
    kind, _, rest = data.partition(":")

    if kind == "model":
        if context.user_data is not None:
            context.user_data["model"] = rest
        await msg.reply_text(f"✅ الموديل بقى {rest}")
        return

    if kind == "menu":
        if rest in ("video", "audio"):
            feat = "video_download" if rest == "video" else "audio_download"
            if not await st.feature(feat):
                await msg.reply_text("⛔ الميزة دي متوقفة حالياً.")
                return
            context.user_data["mode"] = rest
            await msg.reply_text("تمام ✅ ابعت لينك الفيديو." if rest == "video" else "تمام ✅ ابعت لينك الفيديو وهطلّعلك الصوت MP3.")
        elif rest == "caption":
            if not await st.feature("caption"):
                await msg.reply_text("⛔ الميزة دي متوقفة حالياً.")
                return
            context.user_data["await_caption"] = time.time()
            await msg.reply_text("📝 ابعت لينك الفيديو وأنا هجيبلك الوصف والهاشتاجات.")
        elif rest == "sticker":
            if context.user_data is not None:
                context.user_data["await_sticker"] = time.time()
            await msg.reply_text(STICKER_PROMPT)
        elif rest == "ai":
            await msg.reply_text(
                "🤖 ابعتلي أي سؤال أو كلام وأنا أرد عليك.\n/reset بيمسح المحادثة · /model بيغيّر الموديل"
                if ai.configured() else "🤖 الشات لسه مش متظبط على السيرفر."
            )
        elif rest == "shortcuts":
            await msg.reply_text(SHORTCUTS_AR, parse_mode=ParseMode.HTML)
        elif rest == "help":
            await msg.reply_text(help_text(await st.setting("max_file_size_mb"), await st.setting("max_duration_minutes")),
                                 parse_mode=ParseMode.HTML, reply_markup=Kb([[Btn(
                                     "⌨️ طريقة استخدام الاختصارات", callback_data="menu:shortcuts")]]))
        elif rest == "me":
            ok, bad = await st.user_counts(user.id)
            await msg.reply_text(
                "👤 <b>حسابي</b>\n"
                f"🆔 Telegram ID: <code>{user.id}</code>\n"
                f"📅 أول استخدام: {storemod.to_cairo(row.get('registered_at'))}\n"
                f"✅ تحميلات ناجحة: {ok}\n❌ تحميلات فاشلة: {bad}",
                parse_mode=ParseMode.HTML)
        elif rest == "share":
            link = f"https://t.me/{context.bot.username}"
            await msg.reply_text("📢 شارك البوت مع صحابك:", reply_markup=Kb([[Btn(
                "مشاركة", url=f"https://t.me/share/url?url={link}&text=بوت تحميل فيديوهات مجاني")]]))
    elif kind == "hist":
        if not await st.feature("history"):
            await msg.reply_text("⛔ الميزة دي متوقفة حالياً.")
            return
        page = max(0, int(rest) if rest.isdigit() else 0)
        rows, total = await st.recent_downloads(user.id, page * 5, 5)
        if not rows:
            text = "📚 مفيش تحميلات لسه."
        else:
            lines = [f"{'✅' if r['status'] == 'success' else '❌'} {storemod.to_cairo(r.get('created_at'))} · "
                     f"{html.escape(str(r.get('platform') or '-'))} · {'🎵' if r.get('media_type') == 'audio' else '🎬'}"
                     for r in rows]
            text = f"📚 <b>تحميلاتي</b> ({total})\n" + "\n".join(lines)
        nav = []
        if page > 0:
            nav.append(Btn("◀️ السابق", callback_data=f"hist:{page - 1}"))
        if (page + 1) * 5 < total:
            nav.append(Btn("التالي ▶️", callback_data=f"hist:{page + 1}"))
        await msg.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=Kb([nav]) if nav else None)
    elif kind == "dl":
        action, _, token = rest.partition(":")
        entry = context.application.bot_data.get("pending", {}).get(token)
        if not entry or entry[0] != user.id or time.time() - entry[2] > PENDING_TTL:
            await msg.reply_text("الطلب ده قديم. ابعت اللينك تاني.")
            return
        url = entry[1]
        if action in ("v", "a"):
            await start_download(msg, user, context, url, "video" if action == "v" else "audio")
        elif action in ("i", "t"):
            feat = "video_info" if action == "i" else "thumbnail"
            block = await gate(context, user, url, feat)
            if block:
                await msg.reply_text(block)
                return
            try:
                info = await downloader.probe(url)
            except downloader.DownloadError as exc:
                await msg.reply_text(f"❌ {exc}")
                return
            if action == "i":
                dur = info.get("duration")
                lines = [f"ℹ️ <b>{html.escape(info.get('title') or '-')}</b>",
                         f"🌐 المنصة: {storemod.PLATFORMS[storemod.detect_platform(url)]}"]
                if dur:
                    lines.append(f"⏱️ المدة: {int(dur) // 60}:{int(dur) % 60:02d}")
                if info.get("heights"):
                    lines.append("🎞️ الجودات: " + ", ".join(f"{h}p" for h in info["heights"][-5:]))
                if info.get("size"):
                    lines.append(f"📦 الحجم التقريبي: {downloader.human_size(info['size'])}")
                await msg.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
            else:
                thumb = info.get("thumbnail")
                if not thumb:
                    await msg.reply_text("مفيش صورة غلاف متاحة للفيديو ده.")
                    return
                try:
                    await msg.reply_photo(photo=thumb)
                except Exception:
                    await msg.reply_text("مقدرتش أجيب صورة الغلاف.")


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.error("handler error: %s", type(context.error).__name__, exc_info=context.error)
    try:
        await S(context).safe_error("handler", type(context.error).__name__)
    except Exception:
        pass


def _start_health_server(port: int) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = b"ok"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            return

    server = HTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()


def build_app(store_: storemod.Store | None = None) -> Application:
    app = Application.builder().token(config.BOT_TOKEN).concurrent_updates(True).post_init(post_init).build()
    app.bot_data["store"] = store_ or storemod.Store()
    app.bot_data["registry"] = jobs.Registry()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("id", cmd_id))
    app.add_handler(CommandHandler("caption", cmd_caption))
    app.add_handler(CommandHandler("me", cmd_me))
    app.add_handler(CommandHandler("mydownloads", cmd_mydownloads))
    app.add_handler(CommandHandler("sticker", cmd_sticker))
    app.add_handler(CommandHandler("model", cmd_model))
    app.add_handler(CommandHandler("reset", cmd_reset))
    app.add_handler(CommandHandler("admin", admin.cmd_admin))
    app.add_handler(CallbackQueryHandler(admin.on_callback, pattern=r"^adm:"))
    app.add_handler(CallbackQueryHandler(on_callback, pattern=r"^(menu|hist|dl):"))
    app.add_handler(MessageHandler(filters.PHOTO, on_photo))
    app.add_handler(MessageHandler(filters.VIDEO | filters.ANIMATION | filters.Document.IMAGE, on_media))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_message))
    app.add_error_handler(on_error)
    return app


def main() -> None:
    if not config.BOT_TOKEN:
        raise SystemExit("TELEGRAM_BOT_TOKEN مش متظبط. حطّه في متغيرات البيئة، ومتحطوش في الكود ولا في الشات.")
    if config.PORT:
        _start_health_server(config.PORT)
    if config.PUBLIC_URL:
        keepalive.start(config.PUBLIC_URL, config.KEEPALIVE_SEC)
    if not config.ADMIN_ID:
        log.warning("ADMIN_ID not set: the admin panel is disabled")
    app = build_app()
    log.info("bot starting (default max %s MB, admin %s)", config.DEFAULT_MAX_MB,
             "set" if config.ADMIN_ID else "off")
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)


if __name__ == "__main__":
    main()
