"""فحص سريع للمرحلة الأولى من غير تيليجرام: قوائم، قاعدة بيانات، وذاكرة بعد restart.

التشغيل: python tests/test_phase1.py
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

TMP = Path(tempfile.mkdtemp(prefix="karim-test-"))
os.environ["BOT_DB_PATH"] = str(TMP / "bot.db")
os.environ["ADMIN_ID"] = "111"
os.environ["TELEGRAM_BOT_TOKEN"] = "123:test"

from bot import access, ai, db, downloads, menus  # noqa: E402
from bot.handlers import admin, chat, commands, menu, router  # noqa: E402

REAL_COMPLETE = ai.complete

ADMIN = 111
GUEST = 222
sent: list[str] = []
edits: list[str] = []
alerts: list[str] = []


class FakeUser:
    def __init__(self, uid):
        self.id = uid
        self.username = f"user{uid}"
        self.first_name = f"مستخدم {uid}"


class FakeChat:
    async def send_action(self, *a, **k):
        return None


class FakeMessage:
    def __init__(self, text=None):
        self.text = text
        self.chat = FakeChat()

    async def reply_text(self, text, **k):
        sent.append(text)
        return FakeMessage()

    async def edit_text(self, text, **k):
        sent.append(text)


class FakeQuery:
    def __init__(self, data, user):
        self.data = data
        self.from_user = user
        self.message = FakeMessage()

    async def answer(self, text=None, **k):
        if text:
            alerts.append(text)

    async def edit_message_text(self, text, **k):
        edits.append(text)


class FakeUpdate:
    def __init__(self, user, message=None, query=None):
        self.effective_user = user
        self.effective_message = message
        self.callback_query = query


class FakeContext:
    class bot:
        @staticmethod
        async def send_message(**k):
            return None


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


def press(data, user=ADMIN):
    person = FakeUser(user)
    run(menu.on_callback(FakeUpdate(person, query=FakeQuery(data, person)), FakeContext()))
    return edits[-1] if edits else ""


def check(label, condition):
    print(("✅" if condition else "❌"), label)
    if not condition:
        raise SystemExit(f"failed: {label}")


async def fake_complete(messages, model=None, instructions=None, max_tokens=None):
    return "رد تجريبي على: " + messages[-1]["content"]


def main() -> None:
    db.connect()

    # ١) القائمة الرئيسية فيها كل أقسام الوثيقة
    kb = menus.main_keyboard(is_admin=True)
    buttons = [b.text for row in kb.inline_keyboard for b in row]
    check("القائمة فيها تحميل + ذكاء اصطناعي + سجل + إعدادات + لوحة المسؤول", len(buttons) == 5)
    check("لوحة المسؤول ظاهرة للمسؤول", "لوحة تحكم المسؤول 🛠" in buttons)
    check("لوحة المسؤول مخفية عن غير المسؤول",
          all("لوحة تحكم" not in b.text for row in menus.main_keyboard(False).inline_keyboard for b in row))

    # ٢) /start
    run(commands.on_start(FakeUpdate(FakeUser(ADMIN), FakeMessage("/start")), FakeContext()))
    check("الترحيب بالمصري", "أهلاً كريم" in sent[-1])

    # ٣) التنقل والقوائم المتداخلة
    check("قسم التحميل", "تحميل من فين؟" in press("menu:dl"))
    check("شرح تيك توك", "تيك توك" in press("dl:tiktok"))
    check("مفيش أقسام فاضية في القائمة",
          not any((b.callback_data or "").startswith("soon:")
                  for row in menus.main_keyboard(True).inline_keyboard for b in row))
    check("رجوع للرئيسية", "أهلاً كريم" in press("menu:main"))

    # ٤) الذكاء الاصطناعي + الذاكرة في قاعدة البيانات
    ai.complete = fake_complete
    run(router.on_message(FakeUpdate(FakeUser(ADMIN), FakeMessage("ازيك يا بوت")), FakeContext()))
    check("رد الذكاء الاصطناعي", "رد تجريبي" in sent[-1])
    conv = db.active_conversation(ADMIN)
    check("الرسايل اتحفظت", len(db.recent_messages(int(conv["id"]), 10)) == 2)
    check("عنوان المحادثة اتسمى من أول رسالة", "ازيك" in str(conv["title"]))

    # ٥) الذاكرة بتفضل بعد restart
    db.close()
    db.connect()
    check("الذاكرة فضلت بعد restart", len(db.recent_messages(int(conv["id"]), 10)) == 2)

    # ٦) /reset بيمسح الذاكرة
    run(commands.on_reset(FakeUpdate(FakeUser(ADMIN), FakeMessage("/reset")), FakeContext()))
    check("الذاكرة اتمسحت", db.recent_messages(int(conv["id"]), 10) == [])

    # ٧) يوتيوب مرفوض، واللينكات بتتصنف صح
    import re
    pattern = re.compile(r"https?://[^\s<>\"']+")
    check("يوتيوب مرفوض", downloads.classify("https://youtu.be/x", pattern)[0] == "youtube")
    check("تيك توك مقروء", downloads.classify("شوف https://www.tiktok.com/@a/video/1", pattern)[0] == "tiktok")
    check("إنستجرام مقروء", downloads.classify("https://instagram.com/reel/x", pattern)[0] == "instagram")

    # ٨) وضع خاص: غير المسؤول ممنوع
    check("وضع خاص افتراضي", db.get_setting("access_mode") == "private")
    sent.clear()
    run(commands.on_start(FakeUpdate(FakeUser(GUEST), FakeMessage("/start")), FakeContext()))
    check("غير المسؤول بياخد رفض", sent[-1] == "البوت ده مش متاح لك.")

    # ٩) وضع عام + الصيانة
    db.set_setting("access_mode", "public")
    check("وضع عام: مسموح", access.allowed(GUEST))
    db.set_setting("maintenance", "on")
    check("الصيانة بتمنع المستخدم", not access.allowed(GUEST))
    check("الصيانة مش بتمنع المسؤول", access.allowed(ADMIN))
    db.set_setting("maintenance", "off")

    # ١٠) وضع الموافقة
    db.set_setting("access_mode", "approval")
    check("بموافقة: مستني", access.check(GUEST) == "pending")
    db.set_user_approved(GUEST, True)
    check("بعد الموافقة: مسموح", access.allowed(GUEST))
    db.set_setting("access_mode", "private")

    # ١١) لوحة المسؤول
    run(admin.on_callback(FakeUpdate(FakeUser(ADMIN), query=FakeQuery("adm:home", FakeUser(ADMIN))), FakeContext()))
    check("لوحة المسؤول فيها إحصائيات", "الرسائل:" in edits[-1])
    run(admin.on_callback(FakeUpdate(FakeUser(ADMIN), query=FakeQuery("adm:mode", FakeUser(ADMIN))), FakeContext()))
    check("وضع الإتاحة بيتغير", db.get_setting("access_mode") == "public")
    db.set_setting("access_mode", "private")
    before = db.service_on("ai")
    run(admin.on_callback(FakeUpdate(FakeUser(ADMIN), query=FakeQuery("adm:svc:ai", FakeUser(ADMIN))), FakeContext()))
    check("تشغيل/إيقاف الخدمة", db.service_on("ai") != before)
    db.set_setting("service.ai", "on")
    alerts.clear()
    run(admin.on_callback(FakeUpdate(FakeUser(GUEST), query=FakeQuery("adm:home", FakeUser(GUEST))), FakeContext()))
    check("غير المسؤول ممنوع من اللوحة", bool(alerts) and "مسؤول" in alerts[-1])

    # ١٢) الموديل في صيانة: بنجرب بديل من غير رسايل مكررة
    order = ai.attempt_order("claude-haiku-5.5")
    check("الموديل المختار أول واحد في الترتيب", order[0] == "claude-haiku-5.5")
    check("الترتيب فيه كل موديلات الخطة مرة واحدة", sorted(order) == sorted(ai.MODEL_IDS))
    check("الافتراضي موديل مسموح", ai.DEFAULT_MODEL in ai.MODEL_IDS)
    check("كلام الصيانة معناه نجرب بديل",
          ai.try_next_model(200, "Model is currently undergoing scheduled maintenance"))
    check("HTTP 503 معناه نجرب بديل", ai.try_next_model(503, ""))
    check("مفتاح غلط مش بيجرب بدائل", not ai.try_next_model(401, "invalid api key"))

    calls = []

    async def fake_ask(model, messages, system, tokens):
        calls.append(model)
        if model == "claude-haiku-5.5":
            return None, "maintenance", True
        return "رد من " + model, "", False

    real_ask, real_key, real_complete_fn = ai._ask, ai.API_KEY, ai.complete
    ai._ask, ai.API_KEY, ai.complete = fake_ask, "test-key", REAL_COMPLETE
    try:
        out = run(ai.complete([{"role": "user", "content": "اهلا"}], model="claude-haiku-5.5"))
    finally:
        ai._ask, ai.API_KEY, ai.complete = real_ask, real_key, real_complete_fn
    check("الرد جه من الموديل البديل", out.startswith("رد من ") and "claude-haiku-5.5" not in out)
    check("جرّب موديلين بس", len(calls) == 2)

    # ١٣) خدمة مقفولة
    db.set_setting("service.ai", "off")
    sent.clear()
    run(router.on_message(FakeUpdate(FakeUser(ADMIN), FakeMessage("سؤال")), FakeContext()))
    check("خدمة مقفولة بتوضح للمستخدم", "مقفولة" in sent[-1])
    db.set_setting("service.ai", "on")

    print("\nكل الفحوصات نجحت ✅")
    db.close()


if __name__ == "__main__":
    main()
