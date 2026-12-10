"""قاعدة البيانات: المستخدمين، المحادثات، الرسائل، والإعدادات.

ملف SQLite واحد (data/bot.db) عشان ذاكرة كل مستخدم ومحادثاته تفضل موجودة بعد
أي إعادة تشغيل. اتصال واحد محمي بقفل، لأن الهاندلرز بتشتغل في أكتر من thread.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from bot import config

log = logging.getLogger("bot.db")

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT,
    first_name TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    approved INTEGER NOT NULL DEFAULT 0,
    model TEXT,
    instructions TEXT,
    active_conversation_id INTEGER,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conv_user ON conversations(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conversation_id, id);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

# كل المفاتيح اللي المراحل الجاية هتحتاجها موجودة من دلوقتي، عشان أي مرحلة
# تانية تقرا منها على طول من غير ما تغير الكود.
DEFAULT_SETTINGS: dict[str, str] = {
    # الوصول
    "access_mode": "private",          # private | public | approval
    "maintenance": "off",              # on | off
    "welcome_text": "أهلاً كريم 👋\nاختار من تحت، أو ابعتلي اللينك على طول.",
    "denied_text": config.NOT_ALLOWED_AR,
    # الخدمات (on/off) — بتظهر في لوحة المسؤول
    "service.downloads": "on",
    "service.ai": "on",
    "service.voice": "off",
    "service.images": "off",
    "service.files": "off",
    "service.tools": "off",
    "service.content": "off",
    "service.search": "off",
    "service.translate": "off",
    "service.reminders": "off",
    "service.workspace": "off",
    # الذكاء الاصطناعي
    "ai.model": "claude-haiku-5.5",
    "ai.history_messages": "16",       # آخر ١٦ رسالة (٨ تبادلات) على الأقل
    "ai.max_tokens": "900",
    # التحميل
    "downloads.max_mb": "50",
    # الاشتراكات والحدود (مراحل جاية)
    "limits.ai_per_day": "0",          # ٠ = بدون حد
    "limits.downloads_per_day": "0",
    "limits.requests_per_minute": "0",
}

# الخدمات اللي اتبنت فعلًا في المرحلة الأولى.
BUILT_SERVICES: dict[str, str] = {
    "downloads": "تحميل الفيديوهات",
    "ai": "الذكاء الاصطناعي",
}

PLANNED_SERVICES: dict[str, str] = {
    "voice": "المحادثة الصوتية",
    "images": "تحليل وإنشاء الصور",
    "files": "الملفات والمستندات",
    "tools": "الأدوات الذكية",
    "content": "التصميم وكتابة المحتوى",
    "search": "البحث على الإنترنت",
    "translate": "الترجمة والتلخيص",
    "reminders": "المهام والتذكيرات",
    "workspace": "مساحة العمل الشخصية",
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    """يفتح الاتصال مرة واحدة ويهيّئ الجداول والإعدادات الافتراضية."""
    global _conn
    with _lock:
        if _conn is not None and path is None:
            return _conn
        target = Path(path) if path is not None else config.DB_PATH
        if str(target) != ":memory:":
            target.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(target), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.executescript(SCHEMA)
        _seed_settings(conn)
        conn.commit()
        if path is None:
            _conn = conn
        log.info("database ready: %s", target)
        return conn


def _seed_settings(conn: sqlite3.Connection) -> None:
    stamp = now()
    for key, value in DEFAULT_SETTINGS.items():
        conn.execute(
            "INSERT OR IGNORE INTO settings(key, value, updated_at) VALUES (?, ?, ?)",
            (key, value, stamp),
        )


def _db() -> sqlite3.Connection:
    return connect()


def close() -> None:
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None


# ---------------------------------------------------------------- الإعدادات

def get_setting(key: str, default: str | None = None) -> str:
    with _lock:
        row = _db().execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if row is not None:
        return str(row["value"])
    if default is not None:
        return default
    return DEFAULT_SETTINGS.get(key, "")


def get_int(key: str, default: int = 0) -> int:
    try:
        return int(get_setting(key, str(default)))
    except (TypeError, ValueError):
        return default


def set_setting(key: str, value: str) -> None:
    with _lock:
        conn = _db()
        conn.execute(
            "INSERT INTO settings(key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (key, str(value), now()),
        )
        conn.commit()


def toggle_setting(key: str, on: str = "on", off: str = "off") -> str:
    new = off if get_setting(key) == on else on
    set_setting(key, new)
    return new


def service_on(name: str) -> bool:
    return get_setting(f"service.{name}", "off") == "on"


def all_settings() -> dict[str, str]:
    with _lock:
        rows = _db().execute("SELECT key, value FROM settings").fetchall()
    return {str(r["key"]): str(r["value"]) for r in rows}


# ------------------------------------------------------------------ المستخدمين

def touch_user(user_id: int, username: str | None = None, first_name: str | None = None) -> sqlite3.Row:
    """يضيف المستخدم أول مرة أو بيحدّث آخر نشاط."""
    stamp = now()
    with _lock:
        conn = _db()
        conn.execute(
            "INSERT INTO users(id, username, first_name, created_at, last_seen_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET username = excluded.username, "
            "first_name = excluded.first_name, last_seen_at = excluded.last_seen_at",
            (user_id, username, first_name, stamp, stamp),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return row


def _ensure_row(conn: sqlite3.Connection, user_id: int) -> None:
    """يتأكد إن للمستخدم صف، عشان أوامر المسؤول تشتغل على أي حساب."""
    stamp = now()
    conn.execute(
        "INSERT OR IGNORE INTO users(id, created_at, last_seen_at) VALUES (?, ?, ?)",
        (user_id, stamp, stamp),
    )


def get_user(user_id: int) -> sqlite3.Row | None:
    with _lock:
        return _db().execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def set_user_status(user_id: int, status: str) -> None:
    with _lock:
        conn = _db()
        _ensure_row(conn, user_id)
        conn.execute("UPDATE users SET status = ? WHERE id = ?", (status, user_id))
        conn.commit()


def set_user_approved(user_id: int, approved: bool) -> None:
    with _lock:
        conn = _db()
        _ensure_row(conn, user_id)
        conn.execute("UPDATE users SET approved = ? WHERE id = ?", (1 if approved else 0, user_id))
        conn.commit()


def set_user_model(user_id: int, model: str | None) -> None:
    with _lock:
        conn = _db()
        _ensure_row(conn, user_id)
        conn.execute("UPDATE users SET model = ? WHERE id = ?", (model, user_id))
        conn.commit()


def set_user_instructions(user_id: int, text: str | None) -> None:
    with _lock:
        conn = _db()
        _ensure_row(conn, user_id)
        conn.execute("UPDATE users SET instructions = ? WHERE id = ?", (text, user_id))
        conn.commit()


def count_users() -> int:
    with _lock:
        return int(_db().execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"])


# ---------------------------------------------------------------- المحادثات

def new_conversation(user_id: int, title: str = "محادثة جديدة") -> sqlite3.Row:
    stamp = now()
    with _lock:
        conn = _db()
        cur = conn.execute(
            "INSERT INTO conversations(user_id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (user_id, title, stamp, stamp),
        )
        conv_id = int(cur.lastrowid or 0)
        conn.execute("UPDATE users SET active_conversation_id = ? WHERE id = ?", (conv_id, user_id))
        conn.commit()
        return conn.execute("SELECT * FROM conversations WHERE id = ?", (conv_id,)).fetchone()


def conversation(conv_id: int) -> sqlite3.Row | None:
    with _lock:
        return _db().execute("SELECT * FROM conversations WHERE id = ?", (conv_id,)).fetchone()


def active_conversation(user_id: int) -> sqlite3.Row:
    """المحادثة المفتوحة للمستخدم، ولو مفيش بيعمل واحدة جديدة."""
    user = get_user(user_id)
    if user is not None and user["active_conversation_id"]:
        conv = conversation(int(user["active_conversation_id"]))
        if conv is not None and int(conv["user_id"]) == user_id:
            return conv
    return new_conversation(user_id)


def switch_conversation(user_id: int, conv_id: int) -> sqlite3.Row | None:
    conv = conversation(conv_id)
    if conv is None or int(conv["user_id"]) != user_id:
        return None
    with _lock:
        conn = _db()
        conn.execute("UPDATE users SET active_conversation_id = ? WHERE id = ?", (conv_id, user_id))
        conn.commit()
    return conv


def list_conversations(user_id: int, limit: int = 8) -> list[sqlite3.Row]:
    with _lock:
        rows = _db().execute(
            "SELECT c.*, (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS msg_count "
            "FROM conversations c WHERE c.user_id = ? ORDER BY c.pinned DESC, c.updated_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return list(rows)


def rename_conversation(conv_id: int, title: str) -> None:
    with _lock:
        conn = _db()
        conn.execute("UPDATE conversations SET title = ? WHERE id = ?", (title[:60], conv_id))
        conn.commit()


def clear_conversation(conv_id: int) -> int:
    with _lock:
        conn = _db()
        cur = conn.execute("DELETE FROM messages WHERE conversation_id = ?", (conv_id,))
        conn.commit()
    return int(cur.rowcount or 0)


# ------------------------------------------------------------------ الرسائل

def add_message(conv_id: int, user_id: int, role: str, content: str) -> None:
    stamp = now()
    with _lock:
        conn = _db()
        conn.execute(
            "INSERT INTO messages(conversation_id, user_id, role, content, created_at) VALUES (?, ?, ?, ?, ?)",
            (conv_id, user_id, role, content, stamp),
        )
        conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (stamp, conv_id))
        conn.commit()


def recent_messages(conv_id: int, limit: int = 16) -> list[dict]:
    """آخر رسائل المحادثة بالترتيب الصح، عشان تتبعت للموديل كسياق."""
    with _lock:
        rows = _db().execute(
            "SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY id DESC LIMIT ?",
            (conv_id, limit),
        ).fetchall()
    return [{"role": str(r["role"]), "content": str(r["content"])} for r in reversed(rows)]


def count_messages() -> int:
    with _lock:
        return int(_db().execute("SELECT COUNT(*) AS c FROM messages").fetchone()["c"])


def count_conversations() -> int:
    with _lock:
        return int(_db().execute("SELECT COUNT(*) AS c FROM conversations").fetchone()["c"])


def stats() -> dict[str, int]:
    size = 0
    try:
        if config.DB_PATH.exists():
            size = config.DB_PATH.stat().st_size
    except OSError:
        size = 0
    return {
        "users": count_users(),
        "conversations": count_conversations(),
        "messages": count_messages(),
        "db_bytes": size,
    }
