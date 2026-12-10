"""KARIM BOT - TikTok / Instagram video downloader.

Feature 1: send a TikTok or Instagram link, get the video back as a file.
YouTube is refused on purpose. Anything else keeps the greeting.

Run:  TELEGRAM_BOT_TOKEN=xxxx ADMIN_ID=123 python -m bot.bot
"""

from __future__ import annotations

import asyncio
import logging
import re
import tempfile
from pathlib import Path
from urllib.parse import urlparse

from telegram import BotCommandScopeChat, Update
from telegram.ext import Application, ContextTypes, MessageHandler, filters

from bot import config

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot")

HELLO = (
    "أهلاً كريم 👋\n"
    "ابعتلي لينك تيك توك أو إنستجرام وأنا أحمّلك الفيديو."
)

YOUTUBE_AR = "يوتيوب مش مدعوم هنا 🙏 ابعتلي لينك تيك توك أو إنستجرام بس."
DOWNLOADING_AR = "بجيب الفيديو... ⏳"
FAIL_AR = "معلش، مقدرتش أحمّل الفيديو ده 😕\nاتأكد إن اللينك شغال والحساب عام، وجرب تاني."
TOO_BIG_AR = "الفيديو أكبر من 50 ميجا، وتليجرام مش بيقبل حجم ده من البوت."

# Telegram Bot API refuses uploads above 50 MB.
MAX_UPLOAD_BYTES = 50 * 1024 * 1024

TIKTOK_DOMAINS = ("tiktok.com", "tiktokv.com")
INSTAGRAM_DOMAINS = ("instagram.com", "instagr.am")
YOUTUBE_DOMAINS = ("youtube.com", "youtu.be", "youtube-nocookie.com")

URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


class TooBig(Exception):
    """The video is over the Telegram upload limit."""


def is_allowed(user) -> bool:
    allowed = config.ALLOWED_USER_IDS
    return not allowed or user.id in allowed


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def _in(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def classify(text: str) -> tuple[str | None, str | None]:
    """Return (kind, url) for the first TikTok, Instagram or YouTube link in text."""
    for match in URL_RE.findall(text or ""):
        host = _host(match)
        if _in(host, TIKTOK_DOMAINS):
            return "tiktok", match
        if _in(host, INSTAGRAM_DOMAINS):
            return "instagram", match
        if _in(host, YOUTUBE_DOMAINS):
            return "youtube", match
    return None, None


def _download(url: str, outdir: Path) -> Path:
    """Download one video into outdir with yt-dlp. Blocking: runs in a thread."""
    import yt_dlp

    opts = {
        "outtmpl": str(outdir / "%(id).40s.%(ext)s"),
        "format": "bv*+ba/b",
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "restrictfilenames": True,
        "retries": 2,
        "socket_timeout": 30,
        "max_filesize": MAX_UPLOAD_BYTES,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True) or {}

    for item in info.get("requested_downloads") or []:
        path = item.get("filepath")
        if path and Path(path).is_file():
            return Path(path)

    files = [
        p for p in outdir.iterdir()
        if p.is_file() and p.suffix not in {".part", ".ytdl", ".json"}
    ]
    if files:
        return max(files, key=lambda p: p.stat().st_size)

    size = info.get("filesize") or info.get("filesize_approx") or 0
    if size and size > MAX_UPLOAD_BYTES:
        raise TooBig(str(size))
    raise RuntimeError("yt-dlp produced no file")


async def _send_video(message, path: Path) -> None:
    if path.stat().st_size > MAX_UPLOAD_BYTES:
        await message.reply_text(TOO_BIG_AR)
        return
    with path.open("rb") as fh:
        await message.reply_document(
            document=fh,
            filename=path.name,
            caption="تم ✅",
            supports_streaming=True,
            read_timeout=120,
            write_timeout=600,
        )


async def _safe_edit(message, text: str) -> None:
    try:
        await message.edit_text(text)
    except Exception:  # the status message may be gone or unchanged
        pass


async def _handle_link(message, url: str) -> None:
    status = await message.reply_text(DOWNLOADING_AR)
    loop = asyncio.get_running_loop()
    try:
        with tempfile.TemporaryDirectory(prefix="kimo-") as tmp:
            path = await loop.run_in_executor(None, _download, url, Path(tmp))
            await _send_video(message, path)
    except TooBig:
        await _safe_edit(status, TOO_BIG_AR)
    except Exception as exc:
        log.warning("download failed: %s: %s", type(exc).__name__, str(exc)[:300])
        await _safe_edit(status, FAIL_AR)
    else:
        try:
            await status.delete()
        except Exception:
            pass


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return
    if not is_allowed(user):
        await message.reply_text(config.NOT_ALLOWED_AR)
        return

    kind, url = classify(message.text or "")
    if kind == "youtube":
        await message.reply_text(YOUTUBE_AR)
        return
    if kind in ("tiktok", "instagram") and url:
        await _handle_link(message, url)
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
    log.info("bot starting (TikTok/Instagram download)")
    build_app().run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
