"""Telegram video downloader bot.

Run:  TELEGRAM_BOT_TOKEN=xxxx python -m bot.bot
"""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from telegram import Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot import config, downloader, keepalive  # noqa: E402

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO
)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot")

_last_request: dict[int, float] = {}


class ProgressReporter:
    """Throttled progress updates from the download thread into the chat."""

    def __init__(self, message, loop: asyncio.AbstractEventLoop):
        self.message = message
        self.loop = loop
        self.last = 0.0
        self.last_text = ""

    def __call__(self, data: dict) -> None:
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


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(config.WELCOME_AR, disable_web_page_preview=True)


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(config.HELP_AR, disable_web_page_preview=True)


async def cmd_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user:
        await update.effective_message.reply_text(f"ID بتاعك: {user.id}")


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if not message or not user:
        return

    if config.ALLOWED_USER_IDS and user.id not in config.ALLOWED_USER_IDS:
        await message.reply_text(config.NOT_ALLOWED_AR)
        return

    url = downloader.first_url(message.text or "")
    if not url:
        await message.reply_text(config.NOT_A_LINK_AR, disable_web_page_preview=True)
        return

    now = time.monotonic()
    if now - _last_request.get(user.id, 0.0) < config.USER_COOLDOWN_SEC:
        await message.reply_text("استنى شوية بين كل فيديو والتاني 🙏")
        return
    _last_request[user.id] = now

    sem: asyncio.Semaphore = context.application.bot_data["sem"]
    status = await message.reply_text("ثانية… بشوف اللينك ⏳")

    async with sem:
        reporter = ProgressReporter(status, asyncio.get_running_loop())
        try:
            result = await downloader.download(
                url,
                max_mb=config.MAX_MB,
                max_duration_min=config.MAX_DURATION_MIN,
                on_progress=reporter,
                cookies_file=config.COOKIES_PATH or None,
            )
        except downloader.TooLong as exc:
            await status.edit_text(f"⏱️ {exc}")
            return
        except downloader.TooLarge as exc:
            await status.edit_text(f"📦 {exc}")
            return
        except downloader.InvalidLink as exc:
            await status.edit_text(f"🔗 {exc}")
            return
        except downloader.DownloadError as exc:
            await status.edit_text(f"❌ {exc}")
            return
        except Exception:
            log.exception("unexpected download failure for %s", url)
            await status.edit_text("حصلت مشكلة غير متوقعة. جرّب تاني بعد شوية.")
            return

        try:
            size = result.size
            if size > config.TELEGRAM_UPLOAD_LIMIT:
                await status.edit_text(
                    f"الملف {downloader.human_size(size)}، وده أكبر من حد تليجرام "
                    f"({downloader.human_size(config.TELEGRAM_UPLOAD_LIMIT)})."
                )
                return

            caption = result.title.strip()[:900]
            if result.webpage_url:
                caption = f"{caption}\n{result.webpage_url}"
            await status.edit_text(f"بنرفع… ({downloader.human_size(size)})")
            await context.bot.send_chat_action(message.chat_id, ChatAction.UPLOAD_VIDEO)

            with open(result.path, "rb") as handle:
                if result.is_video:
                    await message.reply_video(
                        video=handle,
                        caption=caption[:1024],
                        supports_streaming=True,
                        duration=result.duration,
                        width=result.width,
                        height=result.height,
                        read_timeout=600,
                        write_timeout=600,
                    )
                else:
                    await message.reply_document(
                        document=handle,
                        caption=caption[:1024],
                        read_timeout=600,
                        write_timeout=600,
                    )
            await status.delete()
        finally:
            result.cleanup()


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.exception("handler error", exc_info=context.error)


def _start_health_server(port: int) -> None:
    """Free hosts (Render/Railway) need an open port; this keeps them happy."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = b"ok"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # silence access logs
            return

    server = HTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log.info("health server listening on :%s", port)


def main() -> None:
    if not config.BOT_TOKEN:
        raise SystemExit(
            "TELEGRAM_BOT_TOKEN مش متظبط. حطّه في متغيرات البيئة على السيرفر، "
            "ومتحطوش في الكود ولا في الشات."
        )
    if config.PORT:
        _start_health_server(config.PORT)
    if config.PUBLIC_URL:
        keepalive.start(config.PUBLIC_URL, config.KEEPALIVE_SEC)

    app = Application.builder().token(config.BOT_TOKEN).build()
    app.bot_data["sem"] = asyncio.Semaphore(config.MAX_CONCURRENT)
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("id", cmd_id))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_message))
    app.add_error_handler(on_error)

    log.info("bot starting (max %s MB, %s min)", config.MAX_MB, config.MAX_DURATION_MIN)
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)


if __name__ == "__main__":
    main()
