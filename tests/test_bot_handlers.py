"""Handler tests with fake Telegram updates: no network, no real bot, in-memory storage."""

import asyncio
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from bot import bot as botmod, db, downloader, jobs, store as storemod


def make_update(text: str, user_id: int = 42):
    update = MagicMock()
    message = MagicMock()
    message.text = text
    message.chat_id = user_id
    message.reply_text = AsyncMock(return_value=MagicMock(edit_text=AsyncMock(), delete=AsyncMock()))
    update.effective_message = message
    update.effective_user = MagicMock(id=user_id, username="u", first_name="U")
    update.effective_chat = MagicMock(type="private")
    return update, message


def make_context(store=None):
    context = MagicMock()
    context.application.bot_data = {"store": store or storemod.Store(db.MemoryBackend()),
                                    "registry": jobs.Registry()}
    context.user_data = {}
    context.bot.send_chat_action = AsyncMock()
    return context


def _result(size_mb: float = 1.0):
    workdir = Path(tempfile.mkdtemp(prefix="tgvid_test_"))
    video = workdir / "clip.mp4"
    video.write_bytes(b"\0" * int(size_mb * 1024 * 1024))
    return downloader.DownloadResult(path=video, title="تجربة", webpage_url="https://example.com/v",
                                     duration=10, width=720, height=1280, workdir=workdir)


def _direct(context):
    context.user_data["mode"] = "video"


def run(coro):
    return asyncio.run(coro)


def test_no_link_gets_help():
    update, message = make_update("مفيش لينك هنا")
    run(botmod.on_message(update, make_context()))
    assert "لينك" in message.reply_text.await_args.args[0]


def test_video_sent_cleaned_and_logged(monkeypatch):
    update, message = make_update("بص https://www.tiktok.com/@x/video/1")
    message.reply_video = AsyncMock()
    result = _result()
    ctx = make_context()
    _direct(ctx)

    async def fake_download(*a, **k):
        return result

    monkeypatch.setattr(botmod.downloader, "download", fake_download)
    monkeypatch.setattr(botmod, "_last_request", {})
    run(botmod.on_message(update, ctx))
    message.reply_video.assert_awaited_once()
    assert not result.workdir.exists()
    rows = ctx.application.bot_data["store"].b.tables["downloads"]
    assert rows[0]["status"] == "success" and rows[0]["platform"] == "tiktok"


def test_oversized_file_refused_even_if_download_returned_it(monkeypatch):
    update, message = make_update("https://example.com/video")
    message.reply_video = AsyncMock()
    result = _result(size_mb=41)  # default limit is 40 MB
    ctx = make_context()
    _direct(ctx)

    async def fake_download(*a, **k):
        return result

    monkeypatch.setattr(botmod.downloader, "download", fake_download)
    monkeypatch.setattr(botmod, "_last_request", {})
    run(botmod.on_message(update, ctx))
    message.reply_video.assert_not_awaited()
    assert "40" in message.reply_text.return_value.edit_text.await_args.args[0]
    assert not result.workdir.exists()


def test_download_error_is_explained(monkeypatch):
    update, message = make_update("https://example.com/private")
    ctx = make_context()
    _direct(ctx)

    async def fake_download(*a, **k):
        raise downloader.DownloadError("الفيديو ده محتاج تسجيل دخول")

    monkeypatch.setattr(botmod.downloader, "download", fake_download)
    monkeypatch.setattr(botmod, "_last_request", {})
    run(botmod.on_message(update, ctx))
    assert "تسجيل دخول" in message.reply_text.return_value.edit_text.await_args.args[0]


def test_cooldown_blocks_second_request(monkeypatch):
    monkeypatch.setattr(botmod, "_last_request", {42: __import__("time").monotonic()})
    update, message = make_update("https://example.com/a")
    ctx = make_context()
    _direct(ctx)
    run(botmod.on_message(update, ctx))
    assert "استنى" in message.reply_text.await_args.args[0]


def test_banned_user_cannot_download_by_link_or_callback(monkeypatch):
    ctx = make_context()
    st = ctx.application.bot_data["store"]
    update, message = make_update("https://www.tiktok.com/@x/video/1")
    _direct(ctx)
    run(st.touch_user(update.effective_user))
    run(st.set_ban(42, True, 1))
    called = []
    monkeypatch.setattr(botmod.downloader, "download", AsyncMock(side_effect=lambda *a, **k: called.append(1)))
    monkeypatch.setattr(botmod, "_last_request", {})
    run(botmod.on_message(update, ctx))
    assert not called and "محظور" in message.reply_text.await_args.args[0]
    # unban restores access
    run(st.set_ban(42, False, 1))
    assert run(botmod.gate(ctx, update.effective_user, "https://www.tiktok.com/@x/video/1", "video_download")) is None


def test_disabled_platform_feature_and_service_block_every_path():
    ctx = make_context()
    st = ctx.application.bot_data["store"]
    user = MagicMock(id=7)
    run(st.set_platform("tiktok", False, 1))
    assert "TikTok" in run(botmod.gate(ctx, user, "https://www.tiktok.com/@x/video/1", "video_download"))
    assert run(botmod.gate(ctx, user, "https://youtu.be/abc", "video_download")) is None
    run(st.set_feature("audio_download", False, 1))
    assert "متوقفة" in run(botmod.gate(ctx, user, "https://youtu.be/abc", "audio_download"))
    run(st.set_setting("bot_enabled", False, 1))
    assert "صيانة" in run(botmod.gate(ctx, user, None, None))


def test_unimplemented_features_cannot_be_enabled():
    st = storemod.Store(db.MemoryBackend())
    run(st.set_feature("trim", True, 1))
    assert run(st.feature("trim")) is False


def test_platform_detection():
    d = storemod.detect_platform
    assert d("https://vm.tiktok.com/abc") == "tiktok"
    assert d("https://www.instagram.com/reel/x") == "instagram"
    assert d("https://fb.watch/x") == "facebook"
    assert d("https://youtu.be/x") == "youtube"
    assert d("https://example.com/x") == "other"
    assert d("https://nottiktok.com/x") == "other"


def test_command_menu_admin_only_for_admin_chat(monkeypatch):
    monkeypatch.setattr(botmod.config, "ADMIN_ID", 1000)
    bot = MagicMock()
    bot.set_my_commands = AsyncMock()
    run(botmod.register_commands(bot))
    calls = bot.set_my_commands.await_args_list
    assert len(calls) == 2
    default_cmds, chat_cmds = calls[0].args[0], calls[1].args[0]
    assert "admin" not in [c.command for c in default_cmds]
    assert "admin" in [c.command for c in chat_cmds]
    assert calls[1].kwargs["scope"].chat_id == 1000
    assert {"start", "help", "id", "mydownloads", "me"} <= {c.command for c in default_cmds}


def test_me_and_mydownloads_commands():
    ctx = make_context()
    update, message = make_update("/me")
    run(botmod.cmd_me(update, ctx))
    assert "حسابي" in message.reply_text.await_args.args[0]
    update, message = make_update("/mydownloads")
    run(botmod.cmd_mydownloads(update, ctx))
    assert "تحميلات" in message.reply_text.await_args.args[0]
