"""Admin panel tests: access control, settings, broadcast flow."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from bot import admin, config, db, jobs, store as storemod

ADMIN = 1000


@pytest.fixture(autouse=True)
def _admin_id(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_ID", ADMIN)


def run(c):
    return asyncio.run(c)


def ctx():
    c = MagicMock()
    c.application.bot_data = {"store": storemod.Store(db.MemoryBackend()), "registry": jobs.Registry()}
    c.user_data = {}
    c.application.bot = c.bot
    c.bot.send_message = AsyncMock()
    c.bot.send_photo = AsyncMock()
    return c


def upd(user_id, text="/admin", data=None):
    u = MagicMock()
    u.effective_user = MagicMock(id=user_id)
    u.effective_chat = MagicMock(type="private")
    m = MagicMock()
    m.text = text
    m.reply_text = AsyncMock()
    m.reply_document = AsyncMock()
    u.effective_message = m
    if data:
        q = MagicMock()
        q.data = data
        q.answer = AsyncMock()
        q.edit_message_text = AsyncMock()
        q.message = m
        u.callback_query = q
    else:
        u.callback_query = None
    return u


def test_only_admin_opens_panel_others_get_no_reply():
    c = ctx()
    stranger = upd(5)
    run(admin.cmd_admin(stranger, c))
    stranger.effective_message.reply_text.assert_not_awaited()
    boss = upd(ADMIN)
    run(admin.cmd_admin(boss, c))
    boss.effective_message.reply_text.assert_awaited()


def test_admin_disabled_without_admin_id(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_ID", 0)
    u = upd(0)
    run(admin.cmd_admin(u, ctx()))
    u.effective_message.reply_text.assert_not_awaited()


def test_group_chat_is_not_admin():
    u = upd(ADMIN)
    u.effective_chat.type = "group"
    assert not admin.is_admin(u)


@pytest.mark.parametrize("data", ["adm:ban:77", "adm:set", "adm:ft:history", "adm:cleanrun", "adm:bcgo", "adm:backup"])
def test_non_admin_callbacks_do_nothing(data):
    c = ctx()
    st = c.application.bot_data["store"]
    run(st.touch_user(MagicMock(id=77, username="x", first_name="x")))
    u = upd(5, data=data)
    run(admin.on_callback(u, c))
    u.callback_query.answer.assert_not_awaited()
    u.callback_query.edit_message_text.assert_not_awaited()
    assert not run(st.is_banned(77))
    assert not run(st.stats())["ok"]


def test_admin_can_ban_and_unban():
    c = ctx()
    st = c.application.bot_data["store"]
    run(st.touch_user(MagicMock(id=77, username="x", first_name="x")))
    run(admin.on_callback(upd(ADMIN, data="adm:ban:77"), c))
    assert run(st.is_banned(77))
    run(admin.on_callback(upd(ADMIN, data="adm:unban:77"), c))
    assert not run(st.is_banned(77))


def test_setting_change_validates_confirms_and_persists():
    c = ctx()
    st = c.application.bot_data["store"]
    run(admin.on_callback(upd(ADMIN, data="adm:sedit:max_file_size_mb"), c))
    bad = upd(ADMIN, "999")
    assert run(admin.on_admin_text(bad, c))
    assert run(st.setting("max_file_size_mb")) == 40  # out of range: unchanged
    ok = upd(ADMIN, "30")
    run(admin.on_admin_text(ok, c))
    assert run(st.setting("max_file_size_mb")) == 40  # still waiting for confirmation
    run(admin.on_callback(upd(ADMIN, data="adm:sapply"), c))
    assert run(st.setting("max_file_size_mb")) == 30
    # survives a "restart": a new Store on the same backend reads it back
    st2 = storemod.Store(st.b)
    assert run(st2.setting("max_file_size_mb")) == 30


def test_input_session_expires():
    c = ctx()
    run(admin.on_callback(upd(ADMIN, data="adm:usearch"), c))
    c.user_data["adm_state"]["ts"] -= 1000
    assert run(admin.on_admin_text(upd(ADMIN, "123"), c)) is False


def test_stats_percentages_no_division_by_zero():
    st = storemod.Store(db.MemoryBackend())
    s = run(st.stats())
    assert s["ok_pct"] == 0 and s["bad_pct"] == 0
    run(st.log_download(1, "youtube", "video", "success"))
    run(st.log_download(1, "youtube", "video", "failed"))
    run(st.log_download(1, "tiktok", "video", "success"))
    s = run(st.stats())
    assert s["total"] == 3 and s["ok_pct"] == 67 and s["bad_pct"] == 33
    assert s["top"][0] == ("youtube", 1) or s["top"][0][1] == 1


def test_broadcast_needs_confirmation_skips_banned_and_never_repeats():
    c = ctx()
    st = c.application.bot_data["store"]
    for i in (1, 2, 3):
        run(st.touch_user(MagicMock(id=i, username="u", first_name="u")))
    run(st.set_ban(3, True, ADMIN))
    run(admin.on_callback(upd(ADMIN, data="adm:bct"), c))
    pre = upd(ADMIN, "أهلاً يا جماعة")
    assert run(admin.on_admin_text(pre, c))
    c.bot.send_message.assert_awaited()  # preview goes only to the admin
    assert {call.args[0] for call in c.bot.send_message.await_args_list} == {ADMIN}
    c.bot.send_message.reset_mock()
    assert c.user_data["adm_bc"]["count"] == 2

    async def go():
        u = upd(ADMIN, data="adm:bcgo")
        await admin.on_callback(u, c)
        await asyncio.sleep(0.6)
        return u

    run(go())  # (asyncio.run closes the loop; wait inside it)
    sent = [call.args[0] for call in c.bot.send_message.await_args_list]
    assert sorted(x for x in sent if x != ADMIN) == [1, 2]
    # resume: same broadcast id must not resend to recipients already marked sent
    b = c.application.bot_data["broadcast"]
    done = run(st.broadcast_done_ids(b["id"]))
    assert done == {1, 2}


def test_cleanup_only_removes_old_temp_dirs(tmp_path, monkeypatch):
    import os, tempfile, time

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    old = tmp_path / "tgvid_old"; old.mkdir(); (old / "a").write_bytes(b"x" * 10)
    os.utime(old, (time.time() - 5000, time.time() - 5000))
    new = tmp_path / "tgvid_new"; new.mkdir()
    keep = tmp_path / "database"; keep.mkdir()
    n, freed = admin.run_cleanup(active=False)
    assert n == 1 and not old.exists() and new.exists() and keep.exists()


def test_no_secrets_in_logs():
    st = storemod.Store(db.MemoryBackend())
    run(st.safe_error("x", "failed with token=123456789:ABCdefGHIjklMNOpqrSTUvwxYZ0123456789 and key=abc"))
    msg = st.b.tables["bot_errors"][0]["safe_message"]
    assert "ABCdef" not in msg and "key=abc" not in msg
