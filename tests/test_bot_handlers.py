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


def _info(**kw):
    return {"title": "عنوان", "description": "وصف الفيديو\nسطر تاني #مصر #fun", "tags": ["tiktok", "fun"], **kw}


def test_caption_messages_copyable_hashtags_and_limit():
    msgs = botmod.build_caption_messages(_info())
    joined = "\n".join(msgs)
    assert "<code>وصف الفيديو" in joined and "#مصر" in joined and "#tiktok" in joined
    assert joined.count("#fun") >= 1
    long = botmod.build_caption_messages(_info(description=("سطر طويل <&> " * 40 + "\n") * 120))
    assert len(long) > 2 and all(len(m) <= 4096 for m in long)
    assert botmod.build_caption_messages({"title": "", "description": "", "tags": []}) == []
    assert all(len(p) <= 3500 for p in botmod.split_text("x" * 10000))
    assert all(len(__import__("html").escape(p)) <= 3500 for p in botmod.split_text("<&>" * 5000))


def test_caption_command_with_link_and_without(monkeypatch):
    ctx = make_context()
    ctx.args = ["https://www.tiktok.com/@x/video/1"]

    async def fake_probe(url):
        return _info()

    monkeypatch.setattr(botmod.downloader, "probe", fake_probe)
    update, message = make_update("/caption x")
    update.effective_message.reply_to_message = None
    run(botmod.cmd_caption(update, ctx))
    sent = [c.args[0] for c in message.reply_text.await_args_list]
    assert any("<code>" in m for m in sent)
    # no link: asks for one, then the next plain link message returns the caption
    ctx2 = make_context()
    ctx2.args = []
    update, message = make_update("/caption")
    update.effective_message.reply_to_message = None
    run(botmod.cmd_caption(update, ctx2))
    assert "await_caption" in ctx2.user_data
    update2, message2 = make_update("https://www.instagram.com/reel/abc")
    run(botmod.on_message(update2, ctx2))
    assert any("<code>" in c.args[0] for c in message2.reply_text.await_args_list)
    assert "await_caption" not in ctx2.user_data


def test_caption_respects_ban_platform_and_feature(monkeypatch):
    called = []

    async def fake_probe(url):
        called.append(url)
        return _info()

    monkeypatch.setattr(botmod.downloader, "probe", fake_probe)
    ctx = make_context()
    st = ctx.application.bot_data["store"]
    ctx.args = ["https://www.tiktok.com/@x/video/1"]
    update, message = make_update("/caption")
    update.effective_message.reply_to_message = None
    run(st.set_platform("tiktok", False, 1))
    run(botmod.cmd_caption(update, ctx))
    assert not called and "TikTok" in message.reply_text.await_args.args[0]
    run(st.set_platform("tiktok", True, 1))
    run(st.set_feature("caption", False, 1))
    run(botmod.cmd_caption(update, ctx))
    assert not called
    run(st.set_feature("caption", True, 1))
    run(st.set_ban(42, True, 1))
    run(botmod.cmd_caption(update, ctx))
    assert not called and "محظور" in message.reply_text.await_args.args[0]


def test_caption_in_command_menu():
    assert "caption" in [c.command for c in botmod.USER_COMMANDS]


def test_shortcuts_help_and_button():
    import re
    for cmd in ("/start", "/help", "/caption", "/mydownloads", "/me", "/id"):
        assert cmd in botmod.SHORTCUTS_AR
        assert "<code>" + cmd in botmod.SHORTCUTS_AR  # each has an example
    assert len(botmod.SHORTCUTS_AR) < 4000
    # menu button exists and the callback sends the section
    kb = botmod.main_menu(features={})
    assert any(b.callback_data == "menu:shortcuts" for row in kb.inline_keyboard for b in row)
    ctx = make_context()
    q_update, message = make_update("x")
    q = MagicMock()
    q.data = "menu:shortcuts"
    q.answer = AsyncMock()
    q.message = message
    q_update.callback_query = q
    run(botmod.on_callback(q_update, ctx))
    assert "طريقة استخدام الاختصارات" in message.reply_text.await_args.args[0]
    # /help text mentions the shortcuts and carries the button
    update, m2 = make_update("/help")
    run(botmod.cmd_help(update, ctx))
    assert "الاختصارات" in m2.reply_text.await_args.args[0]
    assert m2.reply_text.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data == "menu:shortcuts"
    # every command in the Telegram menu is explained
    for c in botmod.USER_COMMANDS:
        assert "/" + c.command in botmod.SHORTCUTS_AR
