"""فحص مكان النسخ الاحتياطي الخاص (Supabase Storage) ببيانات وهمية بس.

بيتأكد إن المشروع متاح، وإن فيه باكت خاص، وإن الرفع والتنزيل شغالين،
وإن أي حد من غير مفتاح مش قادر يقرأ الملف. مش بيلمس أي بيانات محادثات.

التشغيل: python scripts/storage_check.py
"""

from __future__ import annotations

import json
import os
import secrets
import sys
import urllib.error
import urllib.request

BUCKET = os.getenv("BOT_BACKUP_BUCKET", "bot-backups")
BASE = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
FAILED = False


def log(message: str) -> None:
    print(f"[check] {message}", flush=True)


def fail(message: str) -> None:
    global FAILED
    FAILED = True
    log("FAIL " + message)


def call(path: str, method: str = "GET", data: bytes | None = None,
         headers: dict | None = None, auth: bool = True) -> tuple[int, bytes]:
    head = {}
    if auth:
        head.update({"apikey": KEY, "Authorization": f"Bearer {KEY}"})
    if headers:
        head.update(headers)
    request = urllib.request.Request(BASE + path, method=method, data=data, headers=head)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except Exception as exc:  # الشبكة أو الدي إن إس
        return 0, str(exc).encode()


def main() -> int:
    if not BASE or not KEY:
        log("SUPABASE_URL أو SUPABASE_SERVICE_ROLE_KEY مش موجودين")
        return 2
    host = BASE.split("//", 1)[-1]
    project = host.split(".")[0]
    log(f"المشروع: {project[:4]}***  (الباقي مخفي)")

    status, body = call("/storage/v1/bucket")
    log(f"قراءة الباكتات: {status}")
    if status != 200:
        fail(f"مش قادر أقرا الباكتات: {body[:200]}")
        return 1
    buckets = json.loads(body.decode() or "[]")
    names = [b.get("name") or b.get("id") for b in buckets]
    log(f"عدد الباكتات: {len(names)}")

    status, body = call(f"/storage/v1/bucket/{BUCKET}")
    if status == 200:
        info = json.loads(body.decode() or "{}")
        log(f"الباكت {BUCKET} موجود، public={info.get('public')}")
        if info.get("public"):
            fail("الباكت عام! لازم يكون خاص")
    else:
        payload = json.dumps({"id": BUCKET, "name": BUCKET, "public": False}).encode()
        status, body = call("/storage/v1/bucket", "POST", payload,
                            {"Content-Type": "application/json"})
        log(f"إنشاء باكت خاص: {status}")
        if status not in (200, 201):
            fail(f"مش قادر أنشئ الباكت: {body[:200]}")
            return 1

    status, body = call(f"/storage/v1/bucket/{BUCKET}")
    info = json.loads(body.decode() or "{}") if status == 200 else {}
    if info.get("public") is not False:
        fail(f"الباكت مش مؤكد إنه خاص: public={info.get('public')}")

    name = f"checks/dummy-{secrets.token_hex(4)}.bin"
    payload = secrets.token_bytes(2048)
    status, body = call(f"/storage/v1/object/{BUCKET}/{name}", "POST", payload,
                        {"Content-Type": "application/octet-stream", "x-upsert": "true"})
    log(f"رفع ملف وهمي: {status}")
    if status not in (200, 201):
        fail(f"الرفع فشل: {body[:200]}")
        return 1

    status, body = call(f"/storage/v1/object/{BUCKET}/{name}")
    log(f"تنزيل الملف تاني: {status}")
    if status != 200 or body != payload:
        fail("الملف اللي رجع مش مطابق")
    else:
        log("الملف رجع مطابق بالبايت")

    status, _ = call(f"/storage/v1/object/{BUCKET}/{name}", auth=False)
    log(f"محاولة قراءة من غير مفتاح (لازم ترفض): {status}")
    if status in (200, 206):
        fail("الملف مقروء من غير مفتاح!")
    status, _ = call(f"/storage/v1/object/public/{BUCKET}/{name}", auth=False)
    log(f"محاولة قراءة بالمسار العام (لازم ترفض): {status}")
    if status in (200, 206):
        fail("الملف مقروء من المسار العام!")

    status, _ = call(f"/storage/v1/object/{BUCKET}/{name}", "DELETE")
    log(f"مسح الملف الوهمي: {status}")

    log("النتيجة: " + ("نجح ✅" if not FAILED else "فيه فشل ❌"))
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(main())
