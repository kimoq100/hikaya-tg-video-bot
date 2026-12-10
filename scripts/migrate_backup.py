"""نقل نسخة قاعدة البيانات من الفرع العام bot-data إلى التخزين الخاص.

بيقرا النسخة القديمة (مشفرة بمفتاح مشتق من توكن البوت)، بيفكها، بيعيد تشفيرها
بمفتاح مستقل (DB_KEY)، بيرفعها للباكت الخاص، بينزلها تاني، بيفكها، وبيتأكد إن
الملف رجع بالبايت وإن نفس عدد الصفوف. مش بيطبع أي محتوى محادثات — أرقام بس.

التشغيل: PYTHONPATH=. python scripts/migrate_backup.py
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

_spec = importlib.util.spec_from_file_location("db_persist", HERE / "db_persist.py")
dp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dp)

REPO = os.getenv("GITHUB_REPOSITORY", "").strip()
BRANCH = os.getenv("BOT_DB_BRANCH", "bot-data")
ENC_REL = "data/bot.db.enc"
TABLES = ("users", "conversations", "messages", "settings")


def log(message: str) -> None:
    print(f"[migrate] {message}", flush=True)


def counts(path: Path) -> tuple[str, dict[str, int]]:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        integrity = str(con.execute("PRAGMA integrity_check").fetchone()[0])
        numbers = {}
        for table in TABLES:
            try:
                numbers[table] = int(con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            except sqlite3.Error:
                numbers[table] = -1
        return integrity, numbers
    finally:
        con.close()


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch_old(work: Path) -> Path:
    url = os.getenv("BOT_DB_REMOTE", "").strip() or f"https://github.com/{REPO}.git"
    clone = subprocess.run(
        ["git", "clone", "--depth", "1", "--branch", BRANCH, url, str(work)],
        capture_output=True, text=True,
    )
    if clone.returncode != 0:
        raise SystemExit(f"مش قادر أقرا الفرع {BRANCH}: {clone.stderr.strip()[:200]}")
    enc = work / ENC_REL
    if not enc.exists():
        raise SystemExit("الفرع موجود من غير ملف قاعدة بيانات")
    return enc


def main() -> int:
    if not REPO:
        raise SystemExit("GITHUB_REPOSITORY مش موجود")
    if not dp._sb_ready():
        raise SystemExit("SUPABASE_URL أو SUPABASE_SERVICE_ROLE_KEY مش موجودين")

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "old"
        old_enc = fetch_old(work)
        log(f"النسخة القديمة: {old_enc.stat().st_size} بايت")

        old_db = Path(tmp) / "old.db"
        dp._openssl(True, old_enc, old_db, dp._key_old())
        integrity_old, counts_old = counts(old_db)
        log(f"النسخة القديمة: integrity={integrity_old} {counts_old}")
        if integrity_old != "ok":
            raise SystemExit("النسخة القديمة فيها مشكلة، مش هننقلها")

        new_enc = Path(tmp) / "new.enc"
        dp._openssl(False, old_db, new_enc, dp._key_new())
        log(f"النسخة المشفرة بالمفتاح المستقل: {new_enc.stat().st_size} بايت")

        status, body = dp._sb_call(
            "POST",
            f"/storage/v1/object/{dp.BUCKET}/{dp.OBJECT}",
            new_enc.read_bytes(),
            {"Content-Type": "application/octet-stream", "x-upsert": "true"},
        )
        if status not in (200, 201):
            raise SystemExit(f"الرفع للتخزين الخاص فشل: HTTP {status} {body[:160]}")
        log(f"اترفعت للتخزين الخاص ({dp.BUCKET}/{dp.OBJECT})")

        back_enc = Path(tmp) / "back.enc"
        status, body = dp._sb_call("GET", f"/storage/v1/object/{dp.BUCKET}/{dp.OBJECT}")
        if status != 200:
            raise SystemExit(f"تنزيل النسخة من التخزين الخاص فشل: HTTP {status}")
        back_enc.write_bytes(body)

        back_db = Path(tmp) / "back.db"
        dp._openssl(True, back_enc, back_db, dp._key_new())
        integrity_back, counts_back = counts(back_db)
        log(f"النسخة اللي رجعت: integrity={integrity_back} {counts_back}")

        same = sha(old_db) == sha(back_db)
        log(f"نفس الملف بالبايت: {'أيوه' if same else 'لأ'}")
        if integrity_back != "ok" or not same or counts_back != counts_old:
            raise SystemExit("التحقق فشل، الفرع القديم مش هيتمسح")
        log("التحقق نجح: النسخة الخاصة سليمة ومطابقة ✅")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
