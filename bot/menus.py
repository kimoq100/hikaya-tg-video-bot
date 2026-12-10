"""نصوص ولوحات القوائم.

كل القوائم Inline وبتتعدل في نفس الرسالة (editMessageText)، وكل شاشة فيها
زرار رجوع واضح بيرجع مستوى واحد لفوق.
"""

from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from bot import ai, config, db

WELCOME_AR = "أهلاً كريم 👋\nاختار من تحت، أو ابعتلي اللينك على طول."

DOWNLOAD_AR = "تحميل من فين؟"
AI_AR = "ابعتلي سؤالك وأنا أرد عليك 🤖\nاختيارات تحت لو حبيت."
RESET_AR = "تم، بدأنا من الأول ✅"
CHATS_AR = "سجل المحادثات 💬\nدوس على أي محادثة تفتحها، أو ابدأ واحدة جديدة."
SETTINGS_AR = "الإعدادات ⚙️"

YOUTUBE_AR = "يوتيوب مش مدعوم هنا 🙏 ابعتلي لينك تيك توك أو إنستجرام أو فيسبوك بس."
DOWNLOADING_AR = "بجيب الفيديو... ⏳"
FAIL_AR = "معلش، مقدرتش أحمّل الفيديو ده 😕\nاتأكد إن اللينك شغال والحساب عام، وجرب تاني."
TOO_BIG_AR = "الفيديو أكبر من 50 ميجا، وتيليجرام مش بيقبل حجم ده من البوت."
SERVICE_OFF_AR = "الخدمة دي مقفولة دلوقتي. جرب تاني بعدين أو كلم المسؤول."
NOT_CONFIGURED_AR = "الذكاء الاصطناعي مش متظبط على السيرفر."
PLANNED_AR = "القسم ده لسه بيتجهز، وهيتفتح في تحديث جاي 🙏"

FEATURES = [
    ("تيك توك", "dl:tiktok"),
    ("إنستجرام", "dl:instagram"),
    ("فيسبوك", "dl:facebook"),
    ("يوتيوب؟", "dl:youtube"),
]

FEATURE_TEXT = {
    "dl:tiktok": "ابعتلي لينك تيك توك وأنا أرجّعلك الفيديو ملف.",
    "dl:instagram": "ابعتلي لينك إنستجرام (ريل أو فيديو) وأنا أرجّعلك الفيديو ملف.",
    "dl:facebook": "ابعتلي لينك فيسبوك (ريل أو فيديو) وأنا أرجّعلك الفيديو ملف.",
    "dl:youtube": "يوتيوب مش مدعوم هنا 🙏 التحميل شغال على تيك توك وإنستجرام وفيسبوك بس.",
}

# الأقسام اللي لسه مش مبنية: الاسم + اللي هتعمله في المراحل الجاية (من وثيقة المتطلبات).
PLANNED_SECTIONS: dict[str, tuple[str, list[str]]] = {
    "voice": ("المحادثة الصوتية 🎙", [
        "تحويل الرسايل الصوتية لنص",
        "ردود صوتية بصوت مسموع",
        "تحويل النص لكلام",
    ]),
    "images": ("تحليل الصور وإنشاء الصور 🖼", [
        "تحليل صورة والإجابة عن أسئلة فيها",
        "إنشاء صور بالذكاء الاصطناعي",
        "استخراج النص من الصور (OCR)",
    ]),
    "files": ("الملفات والمستندات 📄", [
        "قراءة PDF و Word وتحليل المحتوى",
        "تلخيص المستندات الطويلة",
        "تصدير المحادثات TXT و PDF",
    ]),
    "tools": ("الأدوات الذكية 🧰", [
        "صور ↔ PDF، ضغط الصور، تحويل JPG/PNG",
        "QR Code وكلمات مرور قوية",
        "تحويل الوحدات وحسابات التاريخ والعمر",
    ]),
    "content": ("التصميم وكتابة المحتوى ✍️", [
        "منشورات وإعلانات ودعوات أفراح",
        "كابشن وأفكار محتوى وسيناريوهات فيديو",
        "أفكار شعارات وهوية بصرية",
    ]),
    "search": ("البحث على الإنترنت 🔎", [
        "بحث ذكي وتلخيص النتائج",
        "ربط مزود بحث وتشغيله أو إيقافه من لوحة المسؤول",
    ]),
    "translate": ("الترجمة والتلخيص 🌐", [
        "ترجمة بين اللغات",
        "تلخيص النصوص الطويلة",
    ]),
    "reminders": ("المهام والتذكيرات ⏰", [
        "تذكير بتاريخ ووقت محددين",
        "عرض وتعديل وحذف التذكيرات",
        "تنبيهات المواعيد",
    ]),
    "workspace": ("مساحة العمل الشخصية 🗂", [
        "رفع الملفات وتنظيمها",
        "ملاحظات ومشاريع خاصة بيك",
        "حدود حجم ومساحة لكل مستخدم",
    ]),
}

ADMIN_AR = "لوحة تحكم المسؤول 🛠"


def _btn(label: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(label, callback_data=data)


def back_keyboard(target: str) -> InlineKeyboardMarkup:
    """زرار رجوع واحد بيرجع مستوى واحد لفوق."""
    return InlineKeyboardMarkup([[_btn("رجوع ↩️", target)]])


def welcome_text() -> str:
    return db.get_setting("welcome_text", WELCOME_AR) or WELCOME_AR


def main_keyboard(is_admin: bool) -> InlineKeyboardMarkup:
    rows = [
        [_btn("تحميل الفيديوهات 📥", "menu:dl"), _btn("الذكاء الاصطناعي 🤖", "menu:ai")],
        [_btn("المحادثة الصوتية 🎙", "soon:voice"), _btn("تحليل وإنشاء الصور 🖼", "soon:images")],
        [_btn("الملفات والمستندات 📄", "soon:files"), _btn("الأدوات الذكية 🧰", "soon:tools")],
        [_btn("التصميم وكتابة المحتوى ✍️", "soon:content"), _btn("البحث على الإنترنت 🔎", "soon:search")],
        [_btn("الترجمة والتلخيص 🌐", "soon:translate"), _btn("المهام والتذكيرات ⏰", "soon:reminders")],
        [_btn("مساحة العمل الشخصية 🗂", "soon:workspace"), _btn("سجل المحادثات 💬", "chat:list")],
        [_btn("الإعدادات ⚙️", "menu:settings")],
    ]
    if is_admin:
        rows.append([_btn("لوحة تحكم المسؤول 🛠", "adm:home")])
    return InlineKeyboardMarkup(rows)


def download_keyboard() -> InlineKeyboardMarkup:
    rows = [[_btn(label, data)] for label, data in FEATURES]
    rows.append([_btn("رجوع ↩️", "menu:main")])
    return InlineKeyboardMarkup(rows)


def ai_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [_btn("محادثة جديدة ✨", "chat:new"), _btn("سجل المحادثات 💬", "chat:list")],
        [_btn("مسح ذاكرة المحادثة 🧹", "chat:reset"), _btn("الموديل 🤖", "model:show")],
        [_btn("رجوع ↩️", "menu:main")],
    ])


def settings_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [_btn("الموديل 🤖", "model:show"), _btn("مسح ذاكرة المحادثة 🧹", "chat:reset")],
        [_btn("سجل المحادثات 💬", "chat:list")],
        [_btn("رجوع ↩️", "menu:main")],
    ])


def planned_text(key: str) -> str:
    title, items = PLANNED_SECTIONS.get(key, ("القسم ده", []))
    lines = [f"{title}", "", "اللي هيتعمل هنا:"]
    lines += [f"• {item}" for item in items]
    lines += ["", "لسه بيتجهز، وهتلاقيه هنا في تحديث جاي 🙏"]
    return "\n".join(lines)


def model_text(current: str) -> str:
    return f"الموديل الحالي: {ai.MODEL_LABELS.get(current, current)}\nاختار موديل تاني:"


def model_keyboard(current: str, back: str = "menu:main", prefix: str = "model") -> InlineKeyboardMarkup:
    rows = []
    for model_id, label in ai.MODELS:
        mark = "✅ " if model_id == current else ""
        rows.append([_btn(mark + label, f"{prefix}:{model_id}")])
    rows.append([_btn("رجوع ↩️", back)])
    return InlineKeyboardMarkup(rows)


def chats_text(user_id: int, active_id: int | None) -> str:
    rows = db.list_conversations(user_id)
    if not rows:
        return "مفيش محادثات محفوظة لحد دلوقتي.\nابعتلي أي رسالة وأنا أبدأ واحدة جديدة."
    lines = [CHATS_AR, ""]
    for conv in rows:
        mark = "• " if int(conv["id"]) == active_id else ""
        title = str(conv["title"])
        lines.append(f"{mark}{title} ({int(conv['msg_count'])} رسالة)")
    return "\n".join(lines)


def chats_keyboard(user_id: int, active_id: int | None) -> InlineKeyboardMarkup:
    rows = []
    for conv in db.list_conversations(user_id):
        label = str(conv["title"])[:28]
        if int(conv["id"]) == active_id:
            label = "✅ " + label
        rows.append([_btn(label, f"chat:open:{int(conv['id'])}")])
    rows.append([_btn("محادثة جديدة ✨", "chat:new")])
    rows.append([_btn("رجوع ↩️", "menu:main")])
    return InlineKeyboardMarkup(rows)
