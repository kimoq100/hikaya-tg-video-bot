"""Handler tests with a fake Telegram update: no network, no real bot."""

import asyncio
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from bot import bot as botmod, config, downloader


def make_update(text: str, user_id: int = 42):
    update = MagicMock()
    message = MagicMock()
    message.text = text
    message.chat_id = user_id
    message.reply_text = AsyncMock(return_value=MagicMock(edit_text=AsyncMock(), delete=AsyncMock()))
    update.effective_message = message
    update.effective_user = MagicMock(id=user_id)
    return update, message


def make_context():
    context = MagicMock()
    context.application.bot_data = {"sem": asyncio.Semaphore(1)}
    context.bot.send_chat_action = AsyncMock()
    return context


def _result(tmp: Path, size_mb: float = 1.0):
    workdir = Path(tempfile.mkdtemp(prefix="tgvid_test_"))
    video = workdir / "clip.mp4"
    video.write_bytes(b"\0" * int(size_mb * 1024 * 1024))
    return downloader.DownloadResult(
        path=video, title="تجربة", webpage_url="https://example.com/v", duration=10,
        width=720, height=1280, workdir=workdir,
    )


def test_no_link_gets_help(monkeypatch):
    update, message = make_update("مفيش لينك هنا")
    asyncio.run(botmod.on_message(update, make_context()))
    message.reply_text.assert_awaited()
    assert "لينك" in message.reply_text.await_args.args[0]


def test_video_is_sent_and_temp_files_cleaned(monkeypatch):
    update, message = make_update("بص https://www.tiktok.com/@x/video/1")
    message.reply_video = AsyncMock()
    message.reply_document = AsyncMock()
    result = _result(Path("/tmp"))
    workdir = result.workdir

    async def fake_download(*args, **kwargs):
        return result

    monkeypatch.setattr(botmod.downloader, "download", fake_download)
    monkeypatch.setattr(botmod, "_last_request", {})

    asyncio.run(botmod.on_message(update, make_context()))

    message.reply_video.assert_awaited_once()
    kwargs = message.reply_video.await_args.kwargs
    assert kwargs["caption"].startswith("تجربة")
    assert "https://example.com/v" in kwargs["caption"]
    assert kwargs["supports_streaming"] is True
    assert not workdir.exists(), "temp workdir should be removed after sending"


def test_oversized_file_is_refused_not_sent(monkeypatch):
    update, message = make_update("https://example.com/video")
    message.reply_video = AsyncMock()
    result = _result(Path("/tmp"), size_mb=51)
    workdir = result.workdir

    async def fake_download(*args, **kwargs):
        return result

    monkeypatch.setattr(botmod.downloader, "download", fake_download)
    monkeypatch.setattr(botmod, "_last_request", {})

    asyncio.run(botmod.on_message(update, make_context()))

    message.reply_video.assert_not_awaited()
    assert not workdir.exists()


def test_download_error_is_explained(monkeypatch):
    update, message = make_update("https://example.com/private")

    async def fake_download(*args, **kwargs):
        raise downloader.DownloadError("الفيديو ده محتاج تسجيل دخول")

    monkeypatch.setattr(botmod.downloader, "download", fake_download)
    monkeypatch.setattr(botmod, "_last_request", {})

    asyncio.run(botmod.on_message(update, make_context()))
    status = message.reply_text.return_value
    assert "تسجيل دخول" in status.edit_text.await_args.args[0]


def test_cooldown_blocks_second_request(monkeypatch):
    monkeypatch.setattr(botmod, "_last_request", {42: __import__("time").monotonic()})
    update, message = make_update("https://example.com/a")
    asyncio.run(botmod.on_message(update, make_context()))
    assert "استنى" in message.reply_text.await_args.args[0]
