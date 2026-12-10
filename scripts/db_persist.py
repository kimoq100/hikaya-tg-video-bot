"""حفظ قاعدة البيانات في تخزين خاص واسترجاعها.

في وضع "supabase" النسخة بتتخزن مشفرة في باكت خاص (bot-backups) بمفتاح مستقل
(DB_KEY) مش مشتق من توكن البوت، ومفيش أي كتابة على الريبو.

وفي وضع "git" (القديم) النسخة كانت بتتحفظ على فرع bot-data في الريبو العام
بمفتاح مشتق من توكن البوت — سايبينه للقراءة وقت النقل بس.

الاستخدام:
    python scripts/db_persist.py restore   # قبل تشغيل البوت
    python scripts/db_persist.py save      # كل شوية وعند الخروج
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DB = Path(os.getenv("BOT_DB_PATH", "data/bot.db"))
STORE = os.getenv("BOT_DB_STORE", "git").strip().lower() or "git"
BRANCH = os.getenv("BOT_DB_BRANCH", "bot-data")
REPO = os.getenv("GITHUB_REPOSITORY", "").strip()
TOKEN = os.getenv("GH_TOKEN", "").strip()
WORK = Path(os.getenv("BOT_DB_WORK", "/tmp/bot-data-repo"))
ENC_REL = "data/bot.db.enc"
HASH_FILE = Path("/tmp/bot-db-last.sha")
STATE_FILE = Path("/tmp/bot-db-restore.json")
LOCK_FILE = Path("/tmp/bot-db-persist.lock")
KEY_ENV = "BOT_DB_KEY"

NOT_FOUND_WORDS = ("not_found", "not found", "does not exist", "no such object", "notfound")

SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
BUCKET = os.getenv("BOT_DB_BUCKET", "bot-backups").strip()
OBJECT = os.getenv("BOT_DB_OBJECT", "bot.db.enc").strip()

GIT_ID = ["-c", "user.name=karim-ai-bot", "-c", "user.email=bot@users.noreply.github.com"]


def log(message: str) -> None:
    print(f"[db] {message}", flush=True)


def _key_new() -> str:
    """المفتاح المستقل للتخزين الخاص (مش مشتق من توكن البوت)."""
    secret = os.getenv("DB_KEY", "").strip()
    if not secret:
        raise SystemExit("DB_KEY مش موجود، مش هينفع نشفر النسخة الخاصة")
    return hashlib.sha256(("karim-bot-db-v1:" + secret).encode()).hexdigest()


def _key_old() -> str:
    """مفتاح النسخة القديمة على الفرع العام (توكن البوت)."""
    secret = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not secret:
        raise SystemExit("TELEGRAM_BOT_TOKEN مش موجود، مش هينفع نقرا النسخة القديمة")
    return hashlib.sha256(("karim-ai-bot-v2:" + secret).encode()).hexdigest()


def _openssl(decrypt: bool, src: Path, dst: Path, passphrase: str) -> None:
    args = ["openssl", "enc"]
    if decrypt:
        args.append("-d")
    args += ["-aes-256-cbc", "-pbkdf2", "-salt", "-pass", f"env:{KEY_ENV}", "-in", str(src), "-out", str(dst)]
    env = {**os.environ, KEY_ENV: passphrase}
    subprocess.run(args, check=True, capture_output=True, env=env)


# ---------- التخزين الخاص (Supabase Storage) ----------

def _sb_call(method: str, path: str, data: bytes | None = None,
             headers: dict | None = None) -> tuple[int, bytes]:
    head = {"apikey": SUPABASE_KEY, "Authorization": f"Bearer {SUPABASE_KEY}"}
    if headers:
        head.update(headers)
    request = urllib.request.Request(SUPABASE_URL + path, method=method, data=data, headers=head)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except Exception as exc:
        return 0, str(exc).encode()


def _orphan_name() -> str:
    """اسم ثابت لكل تشغيل، مختلف بين التشغيلات، عشان مفيش نسختين يكتبوا فوق بعض."""
    run_id = os.getenv("GITHUB_RUN_ID", "").strip()
    if not run_id:
        run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"-{os.getpid()}"
    return f"{OBJECT}.orphan-run{run_id}"


def _state_write(restored: bool, remote_present: bool) -> None:
    STATE_FILE.write_text(json.dumps({"restored": restored, "remote_present": remote_present}), encoding="utf-8")


def _state_read() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _sb_ready() -> bool:
    return bool(SUPABASE_URL and SUPABASE_KEY)


def _sb_auth_ok() -> bool:
    """يتأكد إن المفتاح شغال فعلًا، عشان ما نفسرش غياب النسخة من رفض صلاحيات."""
    status, _ = _sb_call("GET", f"/storage/v1/bucket/{BUCKET}")
    return status == 200


def _sb_download(dst: Path) -> tuple[bool, bool]:
    """بيرجع (اتنزلت؟، في نسخة موجودة؟).

    الغياب مش بيتأكد غير لو الرد نفسه بيقول not found والمفتاح شغال.
    أي 400/404 غامض أو مشكوك فيه = نسخة موجودة (منكتبش فوقها).
    """
    status, body = _sb_call("GET", f"/storage/v1/object/{BUCKET}/{OBJECT}")
    if status == 200:
        dst.write_bytes(body)
        return True, True
    text = body.decode("utf-8", "replace").lower()
    looks_missing = status in (400, 404) and any(word in text for word in NOT_FOUND_WORDS)
    if looks_missing and _sb_auth_ok():
        log("مفيش نسخة في التخزين الخاص (الرد نفسه بيقول not found والمفتاح شغال)")
        return False, False
    log(f"حالة النسخة مش مؤكدة (HTTP {status}) — هنعاملها كموجودة ومش هنكتب فوقها")
    return False, True


def _sb_upload(src: Path, target: str | None = None) -> bool:
    status, body = _sb_call(
        "POST",
        f"/storage/v1/object/{BUCKET}/{target or OBJECT}",
        src.read_bytes(),
        {"Content-Type": "application/octet-stream", "x-upsert": "true"},
    )
    if status in (200, 201):
        return True
    log(f"رفع النسخة الخاصة فشل: HTTP {status} {body[:160]}")
    return False


def _supabase_restore() -> bool:
    if not _sb_ready():
        raise SystemExit("SUPABASE_URL أو SUPABASE_SERVICE_ROLE_KEY مش موجودين")
    DB.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        enc = Path(tmp) / "bot.db.enc"
        downloaded, present = _sb_download(enc)
        if not downloaded:
            # مش هنرفع فوق أي نسخة موجودة لو مقدرناش ننزلها
            _state_write(False, present)
            return False
        try:
            _openssl(True, enc, DB, _key_new())
        except subprocess.CalledProcessError as exc:
            DB.unlink(missing_ok=True)
            log(f"فك تشفير النسخة الخاصة فشل، هنبدأ بقاعدة بيانات فاضية: {str(exc)[:200]}")
            _state_write(False, True)
            return False
    HASH_FILE.write_text(_sha(DB), encoding="utf-8")
    _state_write(True, True)
    log(f"رجّعنا قاعدة البيانات من التخزين الخاص ({DB.stat().st_size} بايت)")
    return True


def _supabase_save() -> int:
    if not DB.exists():
        log("مفيش قاعدة بيانات لسه")
        return 0
    if not _sb_ready():
        raise SystemExit("SUPABASE_URL أو SUPABASE_SERVICE_ROLE_KEY مش موجودين")
    LOCK_FILE.touch(exist_ok=True)
    with LOCK_FILE.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            log("فيه عملية حفظ شغالة، هنستنى المرة الجاية")
            return 0
        with tempfile.TemporaryDirectory() as tmp:
            snap = Path(tmp) / "snap.db"
            enc = Path(tmp) / "snap.enc"
            _snapshot(snap)
            digest = _sha(snap)
            if HASH_FILE.exists() and HASH_FILE.read_text(encoding="utf-8").strip() == digest:
                log("مفيش تغيير في قاعدة البيانات")
                return 0
            _openssl(False, snap, enc, _key_new())
            state = _state_read()
            # ممنوع نكتب فوق النسخة الأصلية إلا لو اتأكدنا إنها اترجعت فعلًا
            # أو إننا متأكدين إن مفيش نسخة موجودة أصلًا. أي حالة مش معروفة = منكتبش فوقها.
            safe_to_overwrite = bool(state.get("restored")) or state.get("remote_present") is False
            if safe_to_overwrite:
                ok = _sb_upload(enc)
            else:
                target = _orphan_name()
                log(f"مش هنرفع فوق {OBJECT} (الاسترجاع مش مؤكد) — هنرفع نسخة منفصلة {target}")
                ok = _sb_upload(enc, target)
            if not ok:
                return 1
            HASH_FILE.write_text(digest, encoding="utf-8")
            log(f"اترفعت نسخة للتخزين الخاص ({DB.stat().st_size} بايت)")
            return 0


# ---------- فرع bot-data (الوضع القديم، للقراءة وقت النقل بس) ----------

def _repo_url() -> str:
    override = os.getenv("BOT_DB_REMOTE", "").strip()
    if override:  # للتجربة المحلية على ريبو وهمي
        return override
    if not REPO:
        raise SystemExit("GITHUB_REPOSITORY مش موجود")
    if TOKEN:
        return f"https://x-access-token:{TOKEN}@github.com/{REPO}.git"
    return f"https://github.com/{REPO}.git"


def _git(args: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *GIT_ID, *args],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        check=check,
    )


def _snapshot(dst: Path) -> None:
    """نسخة متسقة من قاعدة البيانات وهي شغالة (sqlite backup)."""
    src = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    out = sqlite3.connect(str(dst))
    try:
        with out:
            src.backup(out)
    finally:
        src.close()
        out.close()


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ensure_work() -> None:
    if (WORK / ".git").exists():
        _git(["remote", "set-url", "origin", _repo_url()], cwd=WORK, check=False)
        return
    if WORK.exists():
        shutil.rmtree(WORK)
    fetched = _git(["clone", "--depth", "1", "--branch", BRANCH, _repo_url(), str(WORK)], check=False)
    if fetched.returncode == 0:
        return
    WORK.mkdir(parents=True, exist_ok=True)
    _git(["init"], cwd=WORK)
    _git(["checkout", "--orphan", BRANCH], cwd=WORK, check=False)
    _git(["remote", "add", "origin", _repo_url()], cwd=WORK)


def _git_restore() -> bool:
    if not REPO and not os.getenv("BOT_DB_REMOTE"):
        log("مفيش GITHUB_REPOSITORY — هنبدأ بقاعدة بيانات فاضية")
        return False
    _ensure_work()
    fetched = _git(["fetch", "--depth", "1", _repo_url(), BRANCH], cwd=WORK, check=False)
    if fetched.returncode != 0:
        log("مفيش نسخة محفوظة على الفرع، هنبدأ من الأول")
        return False
    DB.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".enc", delete=False) as tmp:
        enc_path = Path(tmp.name)
        show = subprocess.run(
            ["git", *GIT_ID, "show", f"FETCH_HEAD:{ENC_REL}"],
            cwd=str(WORK),
            stdout=tmp,
            stderr=subprocess.PIPE,
        )
    if show.returncode != 0:
        enc_path.unlink(missing_ok=True)
        log("الفرع موجود من غير ملف قاعدة بيانات")
        return False
    try:
        _openssl(True, enc_path, DB, _key_old())
        HASH_FILE.write_text(_sha(DB), encoding="utf-8")
    except subprocess.CalledProcessError as exc:
        DB.unlink(missing_ok=True)
        log(f"فك التشفير فشل، هنبدأ بقاعدة بيانات فاضية: {str(exc)[:200]}")
        return False
    finally:
        enc_path.unlink(missing_ok=True)
    log(f"رجّعنا قاعدة البيانات من الفرع القديم ({DB.stat().st_size} بايت)")
    return True


def _git_save() -> int:
    if not DB.exists():
        log("مفيش قاعدة بيانات لسه")
        return 0
    LOCK_FILE.touch(exist_ok=True)
    with LOCK_FILE.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            log("فيه عملية حفظ شغالة، هنستنى المرة الجاية")
            return 0

        with tempfile.TemporaryDirectory() as tmp:
            snap = Path(tmp) / "snap.db"
            enc = Path(tmp) / "snap.enc"
            _snapshot(snap)
            _openssl(False, snap, enc, _key_old())
            digest = _sha(snap)
            if HASH_FILE.exists() and HASH_FILE.read_text(encoding="utf-8").strip() == digest:
                log("مفيش تغيير في قاعدة البيانات")
                return 0

            _ensure_work()
            target = WORK / ENC_REL
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(enc, target)
            _git(["add", "-f", ENC_REL], cwd=WORK)
            status = _git(["status", "--porcelain"], cwd=WORK)
            if not status.stdout.strip():
                HASH_FILE.write_text(digest, encoding="utf-8")
                log("مفيش تغيير يستاهل الرفع")
                return 0
            amended = _git(["commit", "--amend", "-m", "bot database (encrypted)"], cwd=WORK, check=False)
            if amended.returncode != 0:
                _git(["commit", "-m", "bot database (encrypted)"], cwd=WORK)
            pushed = _git(["push", "--force", "origin", f"HEAD:refs/heads/{BRANCH}"], cwd=WORK, check=False)
            if pushed.returncode != 0:
                log(f"الرفع فشل: {pushed.stderr.strip()[:300]}")
                return 1
            HASH_FILE.write_text(digest, encoding="utf-8")
            log(f"اترفعت نسخة ({DB.stat().st_size} بايت)")
            return 0


def restore() -> int:
    if STORE == "supabase":
        if _supabase_restore():
            return 0
        # جسر وقت النقل بس: لو التخزين الخاص لسه فاضي نقرا الفرع القديم مرة واحدة
        log("هنحاول نقرا من الفرع القديم مرة واحدة")
        _git_restore()
        return 0
    _git_restore()
    return 0


def save() -> int:
    if STORE == "supabase":
        return _supabase_save()
    return _git_save()


def main() -> int:
    action = sys.argv[1] if len(sys.argv) > 1 else "save"
    if action == "restore":
        return restore()
    if action == "save":
        return save()
    if action == "info":
        print(json.dumps({"store": STORE, "bucket": BUCKET, "object": OBJECT, "db": str(DB)}))
        return 0
    print("استخدم: restore أو save")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
