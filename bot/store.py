"""Domain layer on top of the storage backend: users, downloads, settings, flags, logs."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from bot import config, db

try:
    from zoneinfo import ZoneInfo

    CAIRO = ZoneInfo("Africa/Cairo")
except Exception:  # tz database missing
    CAIRO = timezone(timedelta(hours=2))

DEFAULT_SETTINGS: dict[str, Any] = {
    "max_file_size_mb": config.DEFAULT_MAX_MB,
    "max_duration_minutes": config.DEFAULT_MAX_DURATION_MIN,
    "cooldown_seconds": config.DEFAULT_COOLDOWN,
    "max_concurrent_downloads": config.DEFAULT_CONCURRENT,
    "bot_enabled": True,
    "maintenance_message": "البوت واقف للصيانة دلوقتي. جرّب بعد شوية 🙏",
}
# (min, max) for numeric settings
SETTING_RANGES = {
    "max_file_size_mb": (1, 50),
    "max_duration_minutes": (1, 180),
    "cooldown_seconds": (0, 600),
    "max_concurrent_downloads": (1, 5),
}
SETTING_LABELS = {
    "max_file_size_mb": "أقصى حجم للملف (ميجا)",
    "max_duration_minutes": "أقصى مدة للفيديو (دقيقة)",
    "cooldown_seconds": "الفترة بين الطلبات (ثانية)",
    "max_concurrent_downloads": "التحميلات المتزامنة",
    "bot_enabled": "خدمة التحميل",
    "maintenance_message": "رسالة الصيانة",
}

# feature_key -> (label, implemented)
FEATURES: dict[str, tuple[str, bool]] = {
    "video_download": ("تحميل الفيديو", True),
    "audio_download": ("تحميل الصوت", True),
    "thumbnail": ("صورة الغلاف", True),
    "video_info": ("معلومات الفيديو", True),
    "history": ("سجل التحميلات", True),
    "caption": ("نسخ وصف الفيديو", True),
    "trim": ("قص الفيديو", False),
    "compress": ("ضغط الفيديو", False),
    "frame_extract": ("استخراج صورة من الفيديو", False),
    "convert": ("تحويل الصيغ", False),
    "multi_links": ("تحميل عدة روابط", False),
}
PLATFORMS: dict[str, str] = {
    "youtube": "YouTube",
    "tiktok": "TikTok",
    "instagram": "Instagram",
    "facebook": "Facebook",
    "other": "مواقع أخرى",
}

_PLATFORM_HOSTS = {
    "youtube": ("youtube.com", "youtu.be", "youtube-nocookie.com"),
    "tiktok": ("tiktok.com",),
    "instagram": ("instagram.com", "instagr.am"),
    "facebook": ("facebook.com", "fb.watch", "fb.com", "fb.me"),
}


def detect_platform(url: str) -> str:
    from urllib.parse import urlparse

    host = (urlparse(url).hostname or "").lower()
    for key, hosts in _PLATFORM_HOSTS.items():
        if any(host == h or host.endswith("." + h) for h in hosts):
            return key
    return "other"


def cairo_midnight_utc(days_back: int = 0) -> str:
    now = datetime.now(CAIRO)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days_back)
    return start.astimezone(timezone.utc).isoformat()


def to_cairo(iso: Optional[str]) -> str:
    if not iso:
        return "-"
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(CAIRO).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return str(iso)[:16]


class Store:
    CACHE_TTL = 30

    def __init__(self, backend=None) -> None:
        self.b = backend or db.make_backend()
        self.persistent = getattr(self.b, "persistent", False)
        self._settings: dict[str, Any] = dict(DEFAULT_SETTINGS)
        self._features: dict[str, bool] = {k: v[1] for k, v in FEATURES.items()}
        self._platforms: dict[str, bool] = {k: True for k in PLATFORMS}
        self._loaded: Optional[float] = None
        self._banned: set[int] = set()

    # ---------- cached configuration ----------
    async def refresh(self, force: bool = False) -> None:
        if not force and self._loaded is not None and time.monotonic() - self._loaded < self.CACHE_TTL:
            return
        self._loaded = time.monotonic()  # avoid hammering the DB when it is down
        try:
            rows, _ = await self.b.select("settings")
            s = dict(DEFAULT_SETTINGS)
            for r in rows:
                k, v = r["setting_key"], r.get("setting_value")
                if k in DEFAULT_SETTINGS and v is not None:
                    s[k] = self._coerce(k, v)
            self._settings = s
            rows, _ = await self.b.select("feature_flags")
            f = {k: v[1] for k, v in FEATURES.items()}
            for r in rows:
                if r["feature_key"] in FEATURES:
                    f[r["feature_key"]] = bool(r["enabled"])
            self._features = f
            rows, _ = await self.b.select("platform_settings")
            p = {k: True for k in PLATFORMS}
            for r in rows:
                if r["platform_key"] in PLATFORMS:
                    p[r["platform_key"]] = bool(r["enabled"])
            self._platforms = p
        except Exception as exc:  # keep last known values
            await self.safe_error("db_refresh", str(exc))

    @staticmethod
    def _coerce(key: str, value: Any) -> Any:
        default = DEFAULT_SETTINGS[key]
        if isinstance(default, bool):
            return str(value).lower() in ("1", "true", "yes", "on")
        if isinstance(default, int):
            try:
                n = int(value)
            except (TypeError, ValueError):
                return default
            lo, hi = SETTING_RANGES[key]
            return max(lo, min(hi, n))
        return str(value)

    async def setting(self, key: str) -> Any:
        await self.refresh()
        return self._settings[key]

    async def feature(self, key: str) -> bool:
        await self.refresh()
        return FEATURES[key][1] and self._features.get(key, False)

    async def platform_enabled(self, key: str) -> bool:
        await self.refresh()
        return self._platforms.get(key, True)

    async def set_setting(self, key: str, value: Any, admin_id: int) -> None:
        value = self._coerce(key, value) if key != "maintenance_message" else str(value)[:500]
        await self.b.upsert("settings", {"setting_key": key, "setting_value": str(value),
                                         "updated_at": db.now_iso(), "updated_by": admin_id}, "setting_key")
        self._settings[key] = value
        await self.admin_log(admin_id, "setting", None, f"{key}={str(value)[:80]}")

    async def set_feature(self, key: str, enabled: bool, admin_id: int) -> None:
        if not FEATURES[key][1]:
            enabled = False
        await self.b.upsert("feature_flags", {"feature_key": key, "enabled": enabled,
                                              "updated_at": db.now_iso(), "updated_by": admin_id}, "feature_key")
        self._features[key] = enabled
        await self.admin_log(admin_id, "feature", None, f"{key}={'on' if enabled else 'off'}")

    async def set_platform(self, key: str, enabled: bool, admin_id: int) -> None:
        await self.b.upsert("platform_settings", {"platform_key": key, "enabled": enabled,
                                                  "updated_at": db.now_iso(), "updated_by": admin_id}, "platform_key")
        self._platforms[key] = enabled
        await self.admin_log(admin_id, "platform", None, f"{key}={'on' if enabled else 'off'}")

    # ---------- users ----------
    async def touch_user(self, user) -> dict:
        """Register on first sight, refresh name, and return the row (with is_banned)."""
        row = {"telegram_id": user.id, "username": getattr(user, "username", None),
               "first_name": getattr(user, "first_name", None)}
        try:
            rows, _ = await self.b.select("users", eq={"telegram_id": user.id}, limit=1)
            if rows:
                cur = rows[0]
                if cur.get("username") != row["username"] or cur.get("first_name") != row["first_name"]:
                    await self.b.update("users", {"telegram_id": user.id}, row)
                    cur.update(row)
                return cur
            return await self.b.insert("users", {**row, "registered_at": db.now_iso(), "is_banned": False})
        except Exception as exc:
            await self.safe_error("touch_user", str(exc))
            return {**row, "is_banned": user.id in self._banned}

    async def is_banned(self, telegram_id: int) -> bool:
        try:
            rows, _ = await self.b.select("users", eq={"telegram_id": telegram_id}, limit=1)
            return bool(rows and rows[0].get("is_banned"))
        except Exception:
            return telegram_id in self._banned

    async def get_user(self, telegram_id: int) -> Optional[dict]:
        rows, _ = await self.b.select("users", eq={"telegram_id": telegram_id}, limit=1)
        return rows[0] if rows else None

    async def list_users(self, offset: int, limit: int, banned_only: bool = False):
        eq = {"is_banned": True} if banned_only else {}
        return await self.b.select("users", eq=eq, order="registered_at", desc=True,
                                   limit=limit, offset=offset, count=True)

    async def set_ban(self, telegram_id: int, banned: bool, admin_id: int) -> bool:
        n = await self.b.update("users", {"telegram_id": telegram_id}, {
            "is_banned": banned, "banned_at": db.now_iso() if banned else None,
            "banned_by": admin_id if banned else None})
        if n:
            (self._banned.add if banned else self._banned.discard)(telegram_id)
            await self.admin_log(admin_id, "ban" if banned else "unban", telegram_id, None)
        return bool(n)

    async def user_counts(self, telegram_id: int) -> tuple[int, int]:
        _, ok = await self.b.select("downloads", eq={"telegram_id": telegram_id, "status": "success"}, limit=1, count=True)
        _, bad = await self.b.select("downloads", eq={"telegram_id": telegram_id, "status": "failed"}, limit=1, count=True)
        return ok, bad

    # ---------- downloads / logs ----------
    async def log_download(self, telegram_id: int, platform: str, media_type: str, status: str,
                           quality: Optional[str] = None, size: Optional[int] = None,
                           duration: Optional[int] = None, error_code: Optional[str] = None) -> None:
        try:
            await self.b.insert("downloads", {
                "telegram_id": telegram_id, "platform": platform, "media_type": media_type,
                "quality": quality, "status": status, "file_size_bytes": size,
                "duration_seconds": duration, "error_code": error_code, "created_at": db.now_iso()})
        except Exception as exc:
            await self.safe_error("log_download", str(exc))

    async def recent_downloads(self, telegram_id: Optional[int], offset: int, limit: int):
        eq = {"telegram_id": telegram_id} if telegram_id else {}
        return await self.b.select("downloads", eq=eq, order="created_at", desc=True,
                                   limit=limit, offset=offset, count=True)

    async def safe_error(self, error_type: str, message: str, telegram_id: Optional[int] = None,
                         platform: Optional[str] = None) -> None:
        import logging

        logging.getLogger("store").warning("%s: %s", error_type, message[:200])
        try:
            await self.b.insert("bot_errors", {"telegram_id": telegram_id, "platform": platform,
                                               "error_type": error_type[:60],
                                               "safe_message": _scrub(message)[:300],
                                               "created_at": db.now_iso()})
        except Exception:
            pass

    async def admin_log(self, admin_id: int, action: str, target: Optional[int], details: Optional[str]) -> None:
        try:
            await self.b.insert("admin_logs", {"admin_telegram_id": admin_id, "action": action,
                                               "target_telegram_id": target,
                                               "details": _scrub(details or "")[:300],
                                               "created_at": db.now_iso()})
        except Exception:
            pass

    async def logs(self, table: str, limit: int = 10, action_in: Optional[tuple] = None):
        rows, _ = await self.b.select(table, order="created_at", desc=True, limit=limit * 4 if action_in else limit)
        if action_in:
            rows = [r for r in rows if r.get("action") in action_in][:limit]
        return rows

    # ---------- stats ----------
    async def stats(self) -> dict:
        b = self.b
        _, users = await b.select("users", limit=1, count=True)
        _, new_today = await b.select("users", gte={"registered_at": cairo_midnight_utc()}, limit=1, count=True)
        _, today = await b.select("downloads", gte={"created_at": cairo_midnight_utc()}, limit=1, count=True)
        _, d7 = await b.select("downloads", gte={"created_at": cairo_midnight_utc(6)}, limit=1, count=True)
        _, d30 = await b.select("downloads", gte={"created_at": cairo_midnight_utc(29)}, limit=1, count=True)
        _, total = await b.select("downloads", limit=1, count=True)
        _, ok = await b.select("downloads", eq={"status": "success"}, limit=1, count=True)
        _, bad = await b.select("downloads", eq={"status": "failed"}, limit=1, count=True)
        recent, _ = await b.select("downloads", order="created_at", desc=True, limit=3000)
        tops: dict[str, int] = {}
        for r in recent:
            if r.get("status") == "success":
                tops[r.get("platform") or "other"] = tops.get(r.get("platform") or "other", 0) + 1
        attempts = ok + bad
        return {
            "users": users, "new_today": new_today, "today": today, "d7": d7, "d30": d30,
            "total": total, "ok": ok, "bad": bad,
            "ok_pct": round(ok * 100 / attempts) if attempts else 0,
            "bad_pct": round(bad * 100 / attempts) if attempts else 0,
            "top": sorted(tops.items(), key=lambda kv: -kv[1])[:5],
        }

    async def export_all(self) -> dict:
        out: dict[str, Any] = {"exported_at": db.now_iso()}
        for t in ("users", "settings", "feature_flags", "platform_settings", "admin_logs",
                  "bot_errors", "broadcasts"):
            out[t], _ = await self.b.select(t, limit=5000)
        out["downloads"], _ = await self.b.select("downloads", order="created_at", desc=True, limit=5000)
        return out

    # ---------- broadcasts ----------
    async def new_broadcast(self, kind: str, content: str, total: int) -> dict:
        return await self.b.insert("broadcasts", {"message_type": kind, "content_reference": content[:500],
                                                  "total_recipients": total, "sent_count": 0, "failed_count": 0,
                                                  "status": "running", "created_at": db.now_iso()})

    async def broadcast_done_ids(self, bid: int) -> set[int]:
        rows, _ = await self.b.select("broadcast_recipients", eq={"broadcast_id": bid, "status": "sent"})
        return {r["telegram_id"] for r in rows}

    async def record_recipient(self, bid: int, tg: int, status: str, error: Optional[str] = None) -> None:
        try:
            await self.b.upsert("broadcast_recipients", {"broadcast_id": bid, "telegram_id": tg, "status": status,
                                                         "error_code": error, "sent_at": db.now_iso()},
                                "broadcast_id,telegram_id")
        except Exception:
            await self.b.insert("broadcast_recipients", {"broadcast_id": bid, "telegram_id": tg, "status": status,
                                                         "error_code": error, "sent_at": db.now_iso()})

    async def update_broadcast(self, bid: int, **values) -> None:
        await self.b.update("broadcasts", {"id": bid}, values)

    async def audience(self) -> list[int]:
        ids: list[int] = []
        offset = 0
        while True:  # paginate, never load everything at once
            rows, _ = await self.b.select("users", eq={"is_banned": False}, order="id", desc=False,
                                          limit=500, offset=offset)
            ids += [r["telegram_id"] for r in rows]
            if len(rows) < 500:
                return ids
            offset += 500


def _scrub(text: str) -> str:
    """Remove anything that looks like a token or key before storing text."""
    import re

    text = re.sub(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b", "[token]", text)
    text = re.sub(r"eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_.-]+", "[jwt]", text)
    text = re.sub(r"(?i)(key|token|secret|password|apikey)=\S+", r"\1=[hidden]", text)
    return text
