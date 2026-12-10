"""فحص النسخة الخاصة: بتنزل؟ بتتفك بمفتاح DB_KEY؟ سليمة؟ (قراءة بس)

بيطبع حجم النسخة ووقت آخر تحديث وعدد الصفوف — مش أي محتوى محادثات.
مش بيرفع ولا بيمسح أي حاجة.

التشغيل: PYTHONPATH=. python scripts/backup_verify.py
"""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

_spec = importlib.util.spec_from_file_location("db_persist", HERE / "db_persist.py")
dp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dp)

TABLES = ("users", "conversations", "messages", "settings")


def log(message: str) -> None:
    print(f"[verify] {message}", flush=True)


def main() -> int:
    if not dp._sb_ready():
        raise SystemExit("SUPABASE_URL أو SUPABASE_SERVICE_ROLE_KEY مش موجودين")
    url = f"{dp.SUPABASE_URL}/storage/v1/object/{dp.BUCKET}/{dp.OBJECT}"
    request = urllib.request.Request(
        url, headers={"apikey": dp.SUPABASE_KEY, "Authorization": f"Bearer {dp.SUPABASE_KEY}"}
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = response.read()
            updated = response.headers.get("Last-Modified") or response.headers.get("last-modified") or "غير معروف"
    except urllib.error.HTTPError as exc:
        log(f"مش قادر أنزل النسخة: HTTP {exc.code}")
        return 1
    log(f"النسخة: {len(body)} بايت، آخر تحديث: {updated}")

    with tempfile.TemporaryDirectory() as tmp:
        enc = Path(tmp) / "backup.enc"
        enc.write_bytes(body)
        db_file = Path(tmp) / "backup.db"
        try:
            dp._openssl(True, enc, db_file, dp._key_new())
        except Exception as exc:
            log(f"فك التشفير بمفتاح DB_KEY فشل: {type(exc).__name__}")
            return 1
        con = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
        try:
            integrity = str(con.execute("PRAGMA integrity_check").fetchone()[0])
            numbers = {}
            for table in TABLES:
                try:
                    numbers[table] = int(con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                except sqlite3.Error:
                    numbers[table] = -1
        finally:
            con.close()
    log(f"integrity={integrity} {numbers}")
    if integrity != "ok":
        return 1
    log("النسخة الخاصة سليمة ومقروءة بمفتاحها ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
