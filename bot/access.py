"""مين مسموح له يستخدم البوت.

وضع الإتاحة محفوظ في قاعدة البيانات (settings.access_mode):
  private  → المسؤول بس (الافتراضي دلوقتي)
  public   → أي مستخدم شغال
  approval → أي مستخدم يبعت طلب، والمسؤول يوافق
"""

from __future__ import annotations

from bot import config, db

DENIED_BLOCKED_AR = "حسابك متوقف دلوقتي. كلم المسؤول لو في مشكلة."
DENIED_MAINTENANCE_AR = "البوت في الصيانة دلوقتي، هرجع قريب 🙏"
DENIED_PENDING_AR = "طلبك وصل للمسؤول، وهنرد عليك أول ما يتوافق عليه 🙏"

ACCESS_MODES = ("private", "public", "approval")
MODE_LABELS_AR = {
    "private": "خاص (المسؤول بس)",
    "public": "عام (أي حد)",
    "approval": "بموافقة المسؤول",
}


def is_admin(user_id: int) -> bool:
    return bool(config.ADMIN_ID) and user_id == config.ADMIN_ID


def check(user_id: int) -> str:
    """يرجّع 'ok' لو مسموح، أو سبب الرفض: blocked / maintenance / private / pending."""
    if is_admin(user_id):
        return "ok"
    if config.ALLOWED_USER_IDS and user_id in config.ALLOWED_USER_IDS:
        return "ok"

    user = db.get_user(user_id)
    if user is not None and str(user["status"]) == "blocked":
        return "blocked"
    if db.get_setting("maintenance") == "on":
        return "maintenance"

    mode = db.get_setting("access_mode")
    if mode == "private":
        return "private"
    if mode == "public":
        return "ok"
    if user is not None and int(user["approved"] or 0):
        return "ok"
    return "pending"


def denial_text(reason: str) -> str:
    if reason == "blocked":
        return DENIED_BLOCKED_AR
    if reason == "maintenance":
        return DENIED_MAINTENANCE_AR
    if reason == "pending":
        return DENIED_PENDING_AR
    return db.get_setting("denied_text", config.NOT_ALLOWED_AR) or config.NOT_ALLOWED_AR


def allowed(user_id: int) -> bool:
    return check(user_id) == "ok"
